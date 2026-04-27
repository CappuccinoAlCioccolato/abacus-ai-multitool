"""
Fetch and parse Abacus.AI ChatLLM conversations.

Parsing rules (CRITICAL — see ABACUS_EXPORTER_CONTEXT.md):
  • USER text lives in msg["text"]
  • BOT text is NEVER in msg["text"] (always empty string).
    It must be assembled by concatenating msg["segments"] entries
    where type == "text", using the "segment" field.
  • Role values are uppercase: "USER" / "BOT"
  • Ignored segment types: conversation_info, collapsible_component,
    enable_ppt_gen_mode, form

Project folder assignment:
  • listDeploymentConversations returns chatllmProjectId on every stub.
  • We read it directly — no per-project API calls needed.
  • resolve_folder() maps it to a human name (via CHATLLM_PROJECTS env var)
    or falls back to the raw ID, so any account works without configuration.
"""

import json
import logging
import pathlib
import re

from .client import AbacusClient
from .projects import NO_PROJECT_FOLDER, load_name_map, resolve_folder

logger = logging.getLogger(__name__)

_IGNORED_SEGMENT_TYPES = frozenset(
    {"conversation_info", "collapsible_component", "enable_ppt_gen_mode", "form"}
)

_SAFE_NAME_RE = re.compile(r'[\\/:*?"<>|]')


def _safe_name(text: str, max_len: int = 60) -> str:
    """Strip filesystem-unsafe characters and truncate."""
    clean = _SAFE_NAME_RE.sub("_", text).strip()
    return clean[:max_len] if len(clean) > max_len else clean


def _bot_text(msg: dict) -> str:
    """Assemble BOT message text from its segments."""
    parts: list[str] = []
    for seg in msg.get("segments", []):
        if seg.get("type") == "text":
            chunk = seg.get("segment", "")
            if chunk:
                parts.append(chunk)
    return "".join(parts)


def parse_message(msg: dict) -> dict:
    """Normalise a single history entry into a clean dict.

    Returns:
        {
            "role": "USER" | "BOT",
            "text": str,               # assembled text
            "timestamp": str | None,
            "message_index": int | None,
            "doc_infos": [...],        # user-uploaded files
            "bot_attachments": [...],  # AI-generated files
            "raw": dict,               # original message for debugging
        }
    """
    role = str(msg.get("role", "")).upper()
    if role == "USER":
        text = msg.get("text", "")
    else:
        text = _bot_text(msg)

    bot_attachments: list[dict] = []
    if role == "BOT":
        for seg in msg.get("segments", []):
            if seg.get("type") == "attachments":
                for att in seg.get("attachments", []):
                    bot_attachments.append(att)

    return {
        "role": role,
        "text": text,
        "timestamp": msg.get("timestamp"),
        "message_index": msg.get("messageIndex"),
        "doc_infos": msg.get("docInfos", []),
        "bot_attachments": bot_attachments,
        "raw": msg,
    }


def parse_conversation(raw: dict) -> dict:
    """Parse a full getDeploymentConversation result into a clean structure."""
    history = [parse_message(m) for m in raw.get("history", [])]
    return {
        "conversation_id": raw.get("deploymentConversationId", ""),
        "name": raw.get("name", "Untitled"),
        "created_at": raw.get("createdAt", ""),
        "history": history,
        "metadata": raw.get("metadata", {}),
        "raw": raw,
    }


def conversation_folder_name(conv: dict) -> str:
    """Build the per-conversation subfolder name: YYYY-MM-DD__title__id"""
    date_part = (conv["created_at"] or "")[:10] or "0000-00-00"
    title_part = _safe_name(conv["name"]) or "untitled"
    id_part = conv["conversation_id"]
    return f"{date_part}__{title_part}__{id_part}"


# ------------------------------------------------------------------ #
# Main fetch logic                                                     #
# ------------------------------------------------------------------ #

def fetch_all(
    client: AbacusClient,
    deployment_id: str,
    output_dir: pathlib.Path,
    name_map: dict[str, str] | None = None,
    resume: bool = True,
    dry_run: bool = False,
    wanted_folders: set[str] | None = None,
    error_log=None,
) -> list[dict]:
    """Fetch every conversation and save raw JSON + parsed metadata.

    chatllmProjectId is read directly from each conversation stub returned
    by listDeploymentConversations — no per-project API calls required.

    Args:
        client: authenticated AbacusClient
        deployment_id: your ChatLLM Teams deployment ID
        output_dir: root export directory
        name_map: chatllmProjectId -> folder name; loaded from CHATLLM_PROJECTS
                  env var if None. Raw IDs are used when mapping is absent.
        resume: skip conversations whose chat.json already exists
        wanted_folders: if set, only export conversations in these folder names
        error_log: optional ErrorLog instance

    Returns:
        List of parsed conversation dicts (includes "folder" and "path" keys).
    """
    if name_map is None:
        name_map = load_name_map()

    logger.info("Fetching full conversation list for deployment %s…", deployment_id)
    all_convs = client.list_deployment_conversations(deployment_id)
    logger.info("Found %d conversations total", len(all_convs))

    if dry_run:
        folder_counts: dict[str, int] = {}
        for stub in all_convs:
            proj_id = stub.get("chatllmProjectId")
            folder_name = resolve_folder(proj_id, name_map)
            folder_counts[folder_name] = folder_counts.get(folder_name, 0) + 1
        for fname, count in sorted(folder_counts.items()):
            logger.info("  [dry-run] %s: %d conversations", fname, count)
        logger.info("[dry-run] Would export %d conversations total — no files written.", len(all_convs))
        return []

    results: list[dict] = []

    for i, stub in enumerate(all_convs, 1):
        cid = stub.get("deploymentConversationId", "")
        proj_id = stub.get("chatllmProjectId")
        folder_name = resolve_folder(proj_id, name_map)

        if wanted_folders is not None and folder_name not in wanted_folders:
            logger.debug("[%d/%d] Skipping %s (folder '%s' not in filter)", i, len(all_convs), cid, folder_name)
            continue

        folder_dir = output_dir / folder_name / _placeholder_subfolder(stub)

        chat_json = folder_dir / "chat.json"
        if resume and chat_json.exists():
            logger.debug("[%d/%d] Skipping %s (already exported)", i, len(all_convs), cid)
            try:
                existing = json.loads(chat_json.read_text(encoding="utf-8"))
                existing["folder"] = folder_name
                existing["path"] = str(folder_dir)
                results.append(existing)
            except Exception:
                pass
            continue

        logger.info("[%d/%d] Fetching %s -> %s", i, len(all_convs), cid, folder_name)
        try:
            raw = client.get_deployment_conversation(cid)
        except Exception as exc:
            logger.error("Failed to fetch %s: %s", cid, exc)
            if error_log:
                error_log.record("fetch", cid, stub.get("name", "?"), str(exc))
                error_log.flush()
            continue

        conv = parse_conversation(raw)
        conv["folder"] = folder_name

        subfolder = conversation_folder_name(conv)
        conv_dir = output_dir / folder_name / subfolder
        conv_dir.mkdir(parents=True, exist_ok=True)
        conv["path"] = str(conv_dir)

        (conv_dir / "chat.json").write_text(
            json.dumps(conv, indent=2, ensure_ascii=False, default=str),
            encoding="utf-8",
        )

        results.append(conv)

    logger.info("Fetch complete. %d conversations processed.", len(results))
    return results


def _placeholder_subfolder(stub: dict) -> str:
    """Minimal folder name from stub data (before full fetch)."""
    cid = stub.get("deploymentConversationId", "unknown")
    name = _safe_name(stub.get("name", "untitled"))
    date = (stub.get("createdAt") or "")[:10] or "0000-00-00"
    return f"{date}__{name}__{cid}"
