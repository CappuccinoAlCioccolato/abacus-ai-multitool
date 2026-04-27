"""
Download attachments for a conversation.

User-uploaded files:  msg["doc_infos"][].docId  → GET /getDocstoreDocument
AI-generated files:   msg["bot_attachments"][].attachmentUrl  → direct CDN GET

Both are saved under <conv_dir>/attachments/<filename>.
Filenames are sanitised.  If a file already exists it is skipped (resume).
Missing/expired attachmentUrls are warned and skipped.
"""

import logging
import pathlib
import re

from .client import AbacusClient

logger = logging.getLogger(__name__)

_SAFE_RE = re.compile(r'[\\/:*?"<>|]')


def _safe_filename(name: str) -> str:
    return _SAFE_RE.sub("_", name).strip() or "attachment"


def _write_file(dest: pathlib.Path, data: bytes, force: bool) -> bool:
    """Write bytes to dest. Returns True if written, False if skipped."""
    if dest.exists() and not force:
        logger.debug("Skip (exists): %s", dest.name)
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return True


def download_user_attachments(
    client: AbacusClient,
    conv: dict,
    conv_dir: pathlib.Path,
    force: bool = False,
) -> list[str]:
    """Download files from doc_infos in USER messages.

    Returns list of downloaded filenames.
    """
    att_dir = conv_dir / "attachments"
    downloaded: list[str] = []

    for msg in conv.get("history", []):
        if str(msg.get("role", "")).upper() != "USER":
            continue
        for doc in msg.get("doc_infos", []):
            doc_id = doc.get("docId", "")
            filename = _safe_filename(doc.get("filename") or doc_id)
            dest = att_dir / filename
            if dest.exists() and not force:
                logger.debug("Skip user attachment (exists): %s", filename)
                continue
            logger.info("Downloading user attachment: %s (%s)", filename, doc_id)
            try:
                data = client.get_docstore_document(doc_id)
                _write_file(dest, data, force)
                downloaded.append(filename)
            except Exception as exc:
                logger.error("Failed to download %s (%s): %s", filename, doc_id, exc)

    return downloaded


def download_bot_attachments(
    client: AbacusClient,
    conv: dict,
    conv_dir: pathlib.Path,
    force: bool = False,
) -> list[str]:
    """Download AI-generated files from bot_attachments in BOT messages.

    Files without an attachmentUrl (expired) are warned and skipped.
    Returns list of downloaded filenames.
    """
    att_dir = conv_dir / "attachments"
    downloaded: list[str] = []
    missing_manifest: list[str] = []

    for msg in conv.get("history", []):
        if str(msg.get("role", "")).upper() != "BOT":
            continue
        for att in msg.get("bot_attachments", []):
            filename = _safe_filename(att.get("filename") or att.get("attachmentId") or "bot_file")
            url = att.get("attachmentUrl", "")
            dest = att_dir / filename
            if not url:
                logger.warning(
                    "Skipping bot attachment '%s' in conv %s: no attachmentUrl (expired)",
                    filename,
                    conv.get("conversation_id", "?"),
                )
                missing_manifest.append(filename)
                continue
            if dest.exists() and not force:
                logger.debug("Skip bot attachment (exists): %s", filename)
                continue
            logger.info("Downloading bot attachment: %s", filename)
            try:
                data = client.download_url(url)
                _write_file(dest, data, force)
                downloaded.append(filename)
            except Exception as exc:
                logger.error("Failed to download %s from %s: %s", filename, url, exc)

    # Write missing-attachments manifest if any expired files were found
    if missing_manifest:
        manifest_path = conv_dir / "missing_attachments.txt"
        existing = set(manifest_path.read_text(encoding="utf-8").splitlines()) if manifest_path.exists() else set()
        all_missing = sorted(existing | set(missing_manifest))
        manifest_path.write_text("\n".join(all_missing) + "\n", encoding="utf-8")

    return downloaded


def download_all_attachments(
    client: AbacusClient,
    conv: dict,
    conv_dir: pathlib.Path,
    force: bool = False,
    include_user: bool = True,
    include_bot: bool = True,
) -> dict[str, list[str]]:
    """Download both user and bot attachments.

    Returns {"user": [...], "bot": [...]} with downloaded filenames.
    """
    result: dict[str, list[str]] = {"user": [], "bot": []}
    if include_user:
        result["user"] = download_user_attachments(client, conv, conv_dir, force)
    if include_bot:
        result["bot"] = download_bot_attachments(client, conv, conv_dir, force)
    return result
