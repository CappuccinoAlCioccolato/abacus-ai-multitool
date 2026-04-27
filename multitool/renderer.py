"""
Render parsed conversations to HTML and Markdown.

HTML: self-contained file with inline CSS, no external dependencies.
Markdown: Obsidian-compatible, with YAML front-matter.
"""

import html as _html
import pathlib


# ------------------------------------------------------------------ #
# HTML                                                                 #
# ------------------------------------------------------------------ #

_HTML_CSS = """\
body{font-family:system-ui,sans-serif;max-width:860px;margin:40px auto;
     padding:0 20px;background:#fff;color:#1a1a1a;line-height:1.6}
h1{font-size:1.4rem;margin-bottom:4px}
.meta{color:#666;font-size:.85rem;margin-bottom:24px}
.msg{margin-bottom:20px;padding:14px 18px;border-radius:8px;white-space:pre-wrap;
     word-break:break-word}
.USER{background:#e8f0fe;border-left:4px solid #4285f4}
.BOT{background:#f0f4f0;border-left:4px solid #34a853}
.role{font-weight:700;font-size:.8rem;letter-spacing:.05em;margin-bottom:6px;
      text-transform:uppercase;color:#555}
.attachments{margin-top:10px;font-size:.85rem}
.attachments a{color:#1a73e8;text-decoration:none}
.attachments a:hover{text-decoration:underline}
.ts{color:#aaa;font-size:.75rem;float:right}
"""


def _esc(text: str) -> str:
    return _html.escape(text or "")


def _attachment_links_html(attachments: list[dict], folder: pathlib.Path) -> str:
    """Render links to downloaded attachments (relative paths)."""
    if not attachments:
        return ""
    parts = ["<div class='attachments'><strong>Attachments:</strong><ul>"]
    for att in attachments:
        filename = att.get("filename") or att.get("name") or "file"
        rel_path = pathlib.Path("attachments") / filename
        parts.append(f"<li><a href='{_esc(str(rel_path))}'>{_esc(filename)}</a></li>")
    parts.append("</ul></div>")
    return "\n".join(parts)


def render_html(conv: dict, output_path: pathlib.Path) -> None:
    """Write a self-contained HTML file for a conversation."""
    title = _esc(conv.get("name", "Untitled"))
    created = _esc(conv.get("created_at", "")[:10])
    folder = output_path.parent

    messages_html: list[str] = []
    for msg in conv.get("history", []):
        role = msg.get("role", "")
        text = _esc(msg.get("text", ""))
        ts = _esc(str(msg.get("timestamp") or ""))
        ts_span = f"<span class='ts'>{ts}</span>" if ts else ""

        # user-uploaded files
        doc_infos = msg.get("doc_infos", [])
        user_atts = [{"filename": d.get("filename", d.get("docId", ""))} for d in doc_infos]
        # bot-generated files
        bot_atts = msg.get("bot_attachments", [])

        atts_html = _attachment_links_html(user_atts + bot_atts, folder)

        messages_html.append(
            f"<div class='msg {_esc(role)}'>"
            f"<div class='role'>{_esc(role)}{ts_span}</div>"
            f"{text}"
            f"{atts_html}"
            f"</div>"
        )

    body = "\n".join(messages_html)
    cid = _esc(conv.get("conversation_id", ""))
    html = (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        f"<title>{title}</title>\n"
        f"<style>{_HTML_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        f"<h1>{title}</h1>\n"
        f'<div class="meta">Created: {created} &nbsp;|&nbsp; ID: {cid}</div>\n'
        f"{body}\n"
        "</body>\n"
        "</html>\n"
    )

    output_path.write_text(html, encoding="utf-8")


# ------------------------------------------------------------------ #
# Markdown                                                             #
# ------------------------------------------------------------------ #

def _md_escape_frontmatter(value: str) -> str:
    return value.replace('"', '\\"')


def render_markdown(conv: dict, output_path: pathlib.Path) -> None:
    """Write an Obsidian-compatible Markdown file for a conversation."""
    name = conv.get("name", "Untitled")
    created = (conv.get("created_at") or "")[:10]
    cid = conv.get("conversation_id", "")
    folder = conv.get("folder", "")

    lines: list[str] = [
        "---",
        f'title: "{_md_escape_frontmatter(name)}"',
        f"date: {created}",
        f"conversation_id: {cid}",
        f"project: {folder}",
        "---",
        "",
        f"# {name}",
        "",
    ]

    for msg in conv.get("history", []):
        role = msg.get("role", "")
        text = msg.get("text", "")
        ts = msg.get("timestamp") or ""

        heading = f"## {role}"
        if ts:
            heading += f"  _{ts}_"
        lines.append(heading)
        lines.append("")

        if text:
            lines.append(text)
            lines.append("")

        # user uploads
        for doc in msg.get("doc_infos", []):
            fn = doc.get("filename") or doc.get("docId", "")
            lines.append(f"📎 [[attachments/{fn}]]")
        # bot attachments
        for att in msg.get("bot_attachments", []):
            fn = att.get("filename") or "attachment"
            url = att.get("attachmentUrl", "")
            if url:
                lines.append(f"📎 [[attachments/{fn}]]")
            else:
                lines.append(f"📎 ~~{fn}~~ _(expired)_")
        lines.append("")

    output_path.write_text("\n".join(lines), encoding="utf-8")


# ------------------------------------------------------------------ #
# Convenience wrapper                                                  #
# ------------------------------------------------------------------ #

def render_conversation(conv: dict, conv_dir: pathlib.Path) -> None:
    """Write chat.html and chat.md into conv_dir."""
    render_html(conv, conv_dir / "chat.html")
    render_markdown(conv, conv_dir / "chat.md")
