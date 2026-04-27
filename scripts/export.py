#!/usr/bin/env python3
"""
Abacus.AI ChatLLM conversation exporter — main CLI entry point.

Usage:
    python scripts/export.py [options]

Required env vars (or pass on command line):
    ABACUS_API_KEY    — your Abacus.AI API key
    DEPLOYMENT_ID     — deployment ID

Quick start:
    set ABACUS_API_KEY=your_key
    python scripts/export.py --output output

See python scripts/export.py --help for full options.
"""

import argparse
import logging
import os
import pathlib
import sys
from datetime import datetime

# Allow running from repo root without installing the package
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

# Load .env file if present
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from multitool.attachments import download_all_attachments
from multitool.client import AbacusClient
from multitool.conversations import fetch_all
from multitool.index import build_index
from multitool.projects import load_name_map
from multitool.renderer import render_conversation


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Export Abacus.AI ChatLLM conversations to HTML + Markdown.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument(
        "--api-key",
        default=os.environ.get("ABACUS_API_KEY"),
        help="Abacus.AI API key (or set ABACUS_API_KEY env var)",
    )
    p.add_argument(
        "--deployment-id",
        default=os.environ.get("DEPLOYMENT_ID"),
        help="Deployment ID for your ChatLLM Teams deployment",
    )
    p.add_argument(
        "--output",
        default="output",
        type=pathlib.Path,
        help="Root output directory",
    )
    p.add_argument(
        "--delay",
        type=float,
        default=0.35,
        help="Seconds between API calls (rate-limit headroom)",
    )
    p.add_argument(
        "--project",
        metavar="FOLDER_NAME",
        nargs="+",
        help="Export only these project folder names (skip _no_project and others)",
    )
    p.add_argument(
        "--no-resume",
        action="store_true",
        help="Re-export conversations that already have chat.json",
    )
    p.add_argument(
        "--no-attachments",
        action="store_true",
        help="Skip all attachment downloads",
    )
    p.add_argument(
        "--no-user-attachments",
        action="store_true",
        help="Skip user-uploaded file downloads",
    )
    p.add_argument(
        "--no-bot-attachments",
        action="store_true",
        help="Skip AI-generated file downloads",
    )
    p.add_argument(
        "--no-html",
        action="store_true",
        help="Skip HTML rendering",
    )
    p.add_argument(
        "--no-markdown",
        action="store_true",
        help="Skip Markdown rendering",
    )
    p.add_argument(
        "--no-index",
        action="store_true",
        help="Skip global index generation",
    )
    p.add_argument(
        "--force-attachments",
        action="store_true",
        help="Re-download attachments even if already on disk",
    )
    p.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Debug-level logging",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and parse conversations but write nothing to disk",
    )
    return p.parse_args(argv)


def _run_mode(args: argparse.Namespace) -> str:
    """Derive a short label for the current run, used in log filenames."""
    if args.dry_run:
        return "dryrun"
    doing_render = not args.no_html or not args.no_markdown
    doing_attachments = not args.no_attachments
    if doing_render and doing_attachments:
        return "full"
    if doing_render:
        return "render"
    if doing_attachments:
        return "attachments"
    return "index_only"


def setup_logging(
    verbose: bool,
    logs_dir: pathlib.Path | None = None,
    run_mode: str = "run",
) -> pathlib.Path | None:
    """Configure logging with three destinations:

    1. stdout  — all levels (INFO+ normally, DEBUG if verbose)
    2. logs/<timestamp>_<mode>.log  — full run log, all levels
    3. errors.log  — WARNING and ERROR only, appended across runs

    Returns the path of the timestamped run log (or None for dry-run).
    """
    level = logging.DEBUG if verbose else logging.INFO
    fmt = "%(asctime)s %(levelname)-8s %(message)s"
    datefmt = "%H:%M:%S"

    stdout_stream = open(sys.stdout.fileno(), "w", encoding="utf-8", closefd=False)
    handlers: list[logging.Handler] = [logging.StreamHandler(stdout_stream)]
    run_log_path: pathlib.Path | None = None

    if logs_dir is not None:
        logs_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        run_log_path = logs_dir / f"{ts}_{run_mode}.log"

        # Full run log — captures everything
        full_handler = logging.FileHandler(run_log_path, encoding="utf-8")
        full_handler.setLevel(logging.DEBUG)
        handlers.append(full_handler)

        # errors.log — WARNING and ERROR only
        errors_handler = logging.FileHandler(logs_dir / "errors.log", encoding="utf-8")
        errors_handler.setLevel(logging.WARNING)
        handlers.append(errors_handler)

    logging.basicConfig(level=level, format=fmt, datefmt=datefmt, handlers=handlers)
    return run_log_path


class ErrorLog:
    """Records structured ERROR entries; delegates to the logging system."""

    def __init__(self) -> None:
        self._count = 0

    def record(self, stage: str, conv_id: str, name: str, error: str) -> None:
        self._count += 1
        logging.getLogger(__name__).error(
            "[%s] %s | %s | %s", stage.upper(), conv_id, name, error
        )

    def flush(self) -> None:
        pass  # logging handlers write immediately

    @property
    def count(self) -> int:
        return self._count


def main(argv=None) -> int:
    args = parse_args(argv)

    output_dir = args.output.resolve()
    if not args.dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)

    mode = _run_mode(args)
    logs_dir = output_dir / "logs" if not args.dry_run else None
    run_log = setup_logging(args.verbose, logs_dir, run_mode=mode)
    logger = logging.getLogger(__name__)
    error_log = ErrorLog()

    if not args.api_key:
        logger.error("No API key provided. Set ABACUS_API_KEY env var or use --api-key.")
        return 1

    if not args.deployment_id:
        logger.error("No deployment ID provided. Set DEPLOYMENT_ID env var or use --deployment-id.")
        return 1

    logger.info("Output directory : %s", output_dir)
    logger.info("Deployment ID    : %s", args.deployment_id)
    logger.info("Run mode         : %s", mode)
    logger.info("Resume mode      : %s", not args.no_resume)
    if run_log:
        logger.info("Run log          : logs/%s", run_log.name)
        logger.info("Errors log       : logs/errors.log")

    client = AbacusClient(api_key=args.api_key, delay=args.delay)

    # Write account metadata once at export root
    if not args.dry_run:
        try:
            import json as _json
            user = client.get_user()
            account = {
                "name": user.get("name"),
                "email": user.get("email"),
                "account_created_at": user.get("createdAt"),
                "exported_at": datetime.now().isoformat(),
            }
            (output_dir / "account.json").write_text(
                _json.dumps(account, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            logger.info("Account          : %s (%s)", account["name"], account["email"])
        except Exception as exc:
            logger.warning("Could not fetch account info: %s", exc)

    # Load optional chatllmProjectId -> folder name mapping from env var.
    # If not set, raw project IDs are used as folder names automatically.
    name_map = load_name_map()

    # --project filter: only export conversations in these folder names
    wanted_folders: set[str] | None = set(args.project) if args.project else None

    # Fetch all conversations (skips already-exported if resume=True)
    conversations = fetch_all(
        client=client,
        deployment_id=args.deployment_id,
        output_dir=output_dir,
        name_map=name_map,
        resume=not args.no_resume,
        dry_run=args.dry_run,
        wanted_folders=wanted_folders,
        error_log=error_log,
    )

    # Render + download attachments
    render_html = not args.no_html
    render_md = not args.no_markdown
    dl_attachments = not args.no_attachments
    dl_user = dl_attachments and not args.no_user_attachments
    dl_bot = dl_attachments and not args.no_bot_attachments

    total = len(conversations)
    stats = {"rendered": 0, "render_errors": 0, "att_user": 0, "att_bot": 0, "att_errors": 0}

    from multitool.renderer import render_html as _rhtml, render_markdown as _rmd

    for i, conv in enumerate(conversations, 1):
        conv_dir = pathlib.Path(conv["path"])
        cid = conv.get("conversation_id", "?")
        name = conv.get("name", "?")
        logger.info("[%d/%d] Rendering: %s", i, total, name)

        if args.dry_run:
            continue

        # Render HTML + Markdown
        if render_html or render_md:
            try:
                if render_html:
                    _rhtml(conv, conv_dir / "chat.html")
                if render_md:
                    _rmd(conv, conv_dir / "chat.md")
                stats["rendered"] += 1
            except Exception as exc:
                stats["render_errors"] += 1
                if error_log:
                    error_log.record("render", cid, name, str(exc))
                    error_log.flush()
                continue  # skip attachments for this conv if render failed

        # Download attachments
        if dl_user or dl_bot:
            try:
                result = download_all_attachments(
                    client=client,
                    conv=conv,
                    conv_dir=conv_dir,
                    force=args.force_attachments,
                    include_user=dl_user,
                    include_bot=dl_bot,
                )
                stats["att_user"] += len(result.get("user", []))
                stats["att_bot"] += len(result.get("bot", []))
            except Exception as exc:
                stats["att_errors"] += 1
                if error_log:
                    error_log.record("attachments", cid, name, str(exc))
                    error_log.flush()

    # Global index
    if not args.no_index and not args.dry_run:
        logger.info("Building global index…")
        build_index(conversations, output_dir)

    # ---- Final summary ----
    logger.info("=" * 60)
    logger.info("EXPORT COMPLETE")
    logger.info("  Conversations processed : %d", total)
    logger.info("  Rendered successfully   : %d", stats["rendered"])
    logger.info("  Render errors           : %d", stats["render_errors"])
    logger.info("  User attachments DL     : %d", stats["att_user"])
    logger.info("  Bot attachments DL      : %d", stats["att_bot"])
    logger.info("  Attachment errors       : %d", stats["att_errors"])
    if run_log:
        logger.info("  Run log                 : logs/%s", run_log.name)
        logger.info("  Errors log              : logs/errors.log")
    logger.info("=" * 60)

    return 0


if __name__ == "__main__":
    sys.exit(main())
