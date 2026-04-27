"""
Global index generation.

ChatLLM export:
  build_index(conversations, output_dir)  — called by scripts/export.py with in-memory list
  Produces: output/index.json, output/index.md

Tech projects export:
  build_tech_index(tech_dir)  — called by scripts/export_tech.py, scans disk
  Produces: output/tech_projects/index.json, output/tech_projects/index.md
"""

import json
import logging
import pathlib

logger = logging.getLogger(__name__)


def _count_attachments(conv_dir: pathlib.Path) -> int:
    att_dir = conv_dir / "attachments"
    if not att_dir.is_dir():
        return 0
    return sum(1 for f in att_dir.iterdir() if f.is_file())


def _count_messages(conv: dict) -> tuple[int, int]:
    """Return (user_count, bot_count)."""
    user = sum(1 for m in conv.get("history", []) if str(m.get("role","")).upper() == "USER")
    bot = sum(1 for m in conv.get("history", []) if str(m.get("role","")).upper() == "BOT")
    return user, bot


def build_index(conversations: list[dict], output_dir: pathlib.Path) -> None:
    """Write index.json and index.md into output_dir.

    Args:
        conversations: list of parsed conv dicts (each has "folder" and "path").
        output_dir: root export directory.
    """
    entries: list[dict] = []

    for conv in conversations:
        cid = conv.get("conversation_id", "")
        name = conv.get("name", "Untitled")
        created = (conv.get("created_at") or "")[:10]
        folder = conv.get("folder", "_no_project")
        conv_dir = pathlib.Path(conv.get("path", ""))

        att_count = _count_attachments(conv_dir) if conv_dir.is_dir() else 0
        user_msgs, bot_msgs = _count_messages(conv)

        # Relative path from output_dir for linking
        try:
            rel = conv_dir.relative_to(output_dir)
        except ValueError:
            rel = conv_dir

        entries.append({
            "conversation_id": cid,
            "name": name,
            "created_at": created,
            "project": folder,
            "messages_user": user_msgs,
            "messages_bot": bot_msgs,
            "attachments": att_count,
            "path": str(rel).replace("\\", "/"),
        })

    # Sort: project folder, then date desc
    entries.sort(key=lambda e: (e["project"], e["created_at"] or ""), reverse=False)

    # ---- index.json ----
    json_path = output_dir / "index.json"
    json_path.write_text(
        json.dumps({"total": len(entries), "conversations": entries}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    logger.info("Wrote %s (%d entries)", json_path.name, len(entries))

    # ---- index.md ----
    _write_markdown_index(entries, output_dir / "index.md")
    logger.info("Wrote index.md")


def _write_markdown_index(entries: list[dict], path: pathlib.Path) -> None:
    lines = [
        "---",
        "title: Abacus.AI ChatLLM Export Index",
        "---",
        "",
        "# Abacus.AI ChatLLM Export Index",
        "",
        f"**Total conversations:** {len(entries)}",
        "",
    ]

    # Group by project
    by_project: dict[str, list[dict]] = {}
    for e in entries:
        by_project.setdefault(e["project"], []).append(e)

    for project, convs in sorted(by_project.items()):
        lines.append(f"## {project} ({len(convs)})")
        lines.append("")
        lines.append("| Date | Title | Msgs | Attachments |")
        lines.append("|------|-------|------|-------------|")
        for c in sorted(convs, key=lambda x: x["created_at"] or "", reverse=True):
            rel_path = c["path"]
            msgs = c["messages_user"] + c["messages_bot"]
            atts = c["attachments"]
            link = f"[{c['name']}]({rel_path}/chat.md)"
            lines.append(f"| {c['created_at']} | {link} | {msgs} | {atts} |")
        lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")


# ------------------------------------------------------------------ #
# Tech projects index                                                 #
# ------------------------------------------------------------------ #

def build_tech_index(tech_dir: pathlib.Path) -> None:
    """Scan tech_dir for chat.json files and write index.json + index.md.

    Expected structure:
        tech_dir/<project_slug>/<deployment_slug>/<conv_slug>/chat.json
    """
    if not tech_dir.is_dir():
        logger.warning("tech_dir does not exist: %s", tech_dir)
        return

    entries: list[dict] = []

    for conv_json in sorted(tech_dir.rglob("chat.json")):
        conv_dir = conv_json.parent
        # Derive project / deployment from path relative to tech_dir
        try:
            parts = conv_dir.relative_to(tech_dir).parts
        except ValueError:
            continue

        if len(parts) < 3:
            continue  # unexpected depth

        project_slug, deployment_slug = parts[0], parts[1]

        try:
            conv = json.loads(conv_json.read_text(encoding="utf-8"))
        except Exception:
            continue

        name = conv.get("name") or conv.get("title") or conv_dir.name
        created = (conv.get("created_at") or conv.get("createdAt") or "")[:10]
        att_count = _count_attachments(conv_dir)
        user_msgs, bot_msgs = _count_messages(conv)

        try:
            rel = conv_dir.relative_to(tech_dir)
        except ValueError:
            rel = conv_dir

        entries.append({
            "name": name,
            "created_at": created,
            "project": project_slug,
            "deployment": deployment_slug,
            "messages_user": user_msgs,
            "messages_bot": bot_msgs,
            "attachments": att_count,
            "path": str(rel).replace("\\", "/"),
        })

    entries.sort(key=lambda e: (e["project"], e["deployment"], e["created_at"] or ""))

    # index.json
    json_path = tech_dir / "index.json"
    json_path.write_text(
        json.dumps({"total": len(entries), "conversations": entries}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    logger.info("Wrote %s (%d entries)", json_path, len(entries))

    # index.md
    _write_tech_markdown_index(entries, tech_dir / "index.md")
    logger.info("Wrote tech index.md")


def _write_tech_markdown_index(entries: list[dict], path: pathlib.Path) -> None:
    lines = [
        "---",
        "title: Abacus.AI Tech Projects Export Index",
        "---",
        "",
        "# Abacus.AI Tech Projects Export Index",
        "",
        f"**Total conversations:** {len(entries)}",
        "",
    ]

    # Group by project, then deployment
    by_project: dict[str, dict[str, list[dict]]] = {}
    for e in entries:
        by_project.setdefault(e["project"], {}).setdefault(e["deployment"], []).append(e)

    for project, deployments in sorted(by_project.items()):
        total = sum(len(v) for v in deployments.values())
        lines.append(f"## {project} ({total})")
        lines.append("")
        for deployment, convs in sorted(deployments.items()):
            lines.append(f"### {deployment} ({len(convs)})")
            lines.append("")
            lines.append("| Date | Title | Msgs | Attachments |")
            lines.append("|------|-------|------|-------------|")
            for c in sorted(convs, key=lambda x: x["created_at"] or "", reverse=True):
                msgs = c["messages_user"] + c["messages_bot"]
                link = f"[{c['name']}]({c['path']}/chat.md)"
                lines.append(f"| {c['created_at']} | {link} | {msgs} | {c['attachments']} |")
            lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")
