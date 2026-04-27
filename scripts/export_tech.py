#!/usr/bin/env python3
"""
Abacus.AI Technical ML Platform project exporter.

Discovers all ML platform projects and their deployments via the API,
then exports any ChatLLM conversations found under each deployment.

Output structure:
    output/tech_projects/
        <project_name>/
            <deployment_name>/
                <conv_folder>/
                    chat.json
                    chat.html
                    chat.md
                    attachments/

This script is intentionally separate from scripts/export.py so it
never touches the main output/ folder.

Usage:
    python scripts/export_tech.py [options]

Required env vars (or pass on command line):
    ABACUS_API_KEY    — your Abacus.AI API key

Quick start:
    set ABACUS_API_KEY=your_key
    python scripts/export_tech.py --dry-run
    python scripts/export_tech.py --output output/tech_projects
"""

import argparse
import json
import logging
import os
import pathlib
import re
import sys
from datetime import datetime

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=pathlib.Path(__file__).resolve().parent.parent / ".env")
except ImportError:
    pass

from multitool.attachments import download_all_attachments
from multitool.client import AbacusClient
from multitool.index import build_tech_index
from multitool.renderer import render_html as _rhtml, render_markdown as _rmd


# ------------------------------------------------------------------ #
# Helpers                                                             #
# ------------------------------------------------------------------ #

def _slugify(text: str, max_len: int = 60) -> str:
    """Convert arbitrary text to a safe folder name."""
    text = text.strip()
    text = re.sub(r'[\\/:*?"<>|]', "_", text)   # illegal path chars
    text = re.sub(r"\s+", "_", text)
    text = re.sub(r"_+", "_", text)
    return text[:max_len].strip("_") or "unnamed"


def _setup_logging(verbose: bool, logs_dir: pathlib.Path | None) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    fmt = "%(asctime)s %(levelname)-8s %(message)s"
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]

    if logs_dir is not None:
        logs_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        handlers.append(
            logging.FileHandler(logs_dir / f"{ts}_tech_export.log", encoding="utf-8")
        )
        err_h = logging.FileHandler(logs_dir / "errors.log", encoding="utf-8")
        err_h.setLevel(logging.WARNING)
        handlers.append(err_h)

    logging.basicConfig(level=level, format=fmt, datefmt="%H:%M:%S", handlers=handlers)


# ------------------------------------------------------------------ #
# Args                                                                #
# ------------------------------------------------------------------ #

def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Export Abacus.AI Technical ML platform projects to HTML + Markdown.",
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
        help="Your ChatLLM Teams deployment ID — the project owning this deployment "
             "will be skipped entirely (already exported by scripts/export.py)",
    )
    p.add_argument(
        "--output",
        default="output/tech_projects",
        type=pathlib.Path,
        help="Root output directory for tech projects",
    )
    p.add_argument(
        "--delay",
        type=float,
        default=0.35,
        help="Seconds between API calls",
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
        "--dry-run",
        action="store_true",
        help="Discover projects/deployments/conversations but write nothing to disk",
    )
    p.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Debug-level logging",
    )
    return p.parse_args(argv)


# ------------------------------------------------------------------ #
# Core export logic                                                   #
# ------------------------------------------------------------------ #

def export_tech_projects(
    client: AbacusClient,
    output_dir: pathlib.Path,
    chatllm_deployment_id: str | None = None,
    resume: bool = True,
    render_html: bool = True,
    render_md: bool = True,
    dl_attachments: bool = True,
    dry_run: bool = False,
) -> dict:
    """
    Discover all ML platform projects and their deployments, then export
    any ChatLLM conversations found.

    Returns a stats dict.
    """
    logger = logging.getLogger(__name__)
    stats = {
        "projects": 0,
        "deployments": 0,
        "conversations": 0,
        "rendered": 0,
        "render_errors": 0,
        "att_user": 0,
        "att_bot": 0,
        "att_errors": 0,
        "skipped": 0,
    }

    # 1. Discover projects
    logger.info("Fetching ML platform projects…")
    try:
        projects = client.list_projects()
    except Exception as exc:
        logger.error("Failed to list projects: %s", exc)
        return stats

    if not projects:
        logger.info("No ML platform projects found (or API key has no access).")
        return stats

    logger.info("Found %d project(s).", len(projects))
    stats["projects"] = len(projects)

    for project in projects:
        project_id = project.get("projectId") or project.get("id", "unknown")
        project_name = project.get("name") or project_id
        project_slug = _slugify(project_name)
        project_dir = output_dir / project_slug

        logger.info("-- Project: %s  (id=%s)", project_name, project_id)

        # 2. Discover deployments for this project
        try:
            deployments = client.list_deployments(project_id)
        except Exception as exc:
            logger.warning("  Failed to list deployments for %s: %s", project_name, exc)
            continue

        if not deployments:
            logger.info("  No deployments found.")
            continue

        # Skip the entire project that owns the ChatLLM Teams deployment —
        # those conversations are already handled by scripts/export.py
        if chatllm_deployment_id:
            dep_ids = {d.get("deploymentId") or d.get("id") for d in deployments}
            if chatllm_deployment_id in dep_ids:
                logger.info(
                    "-- [SKIP project] %s — contains ChatLLM Teams deployment (%s)",
                    project_name, chatllm_deployment_id,
                )
                continue

        stats["deployments"] += len(deployments)

        for deployment in deployments:
            dep_id = (
                deployment.get("deploymentId")
                or deployment.get("id")
                or "unknown"
            )
            dep_name = deployment.get("name") or dep_id
            dep_slug = _slugify(dep_name)
            dep_dir = project_dir / dep_slug

            logger.info("  -- Deployment: %s  (id=%s)", dep_name, dep_id)

            # 3. List conversations for this deployment
            try:
                conv_stubs = client.list_deployment_conversations(dep_id)
            except Exception as exc:
                logger.warning(
                    "    Failed to list conversations for deployment %s: %s",
                    dep_name, exc,
                )
                continue

            if not conv_stubs:
                logger.info("    No conversations — skipping (no folder created).")
                continue

            logger.info("    Found %d conversation(s).", len(conv_stubs))
            stats["conversations"] += len(conv_stubs)

            for stub in conv_stubs:
                conv_id = stub.get("deploymentConversationId") or stub.get("conversationId", "unknown")
                conv_name = stub.get("name") or stub.get("title") or conv_id
                conv_slug = _slugify(conv_name)
                conv_dir = dep_dir / conv_slug

                if dry_run:
                    logger.info("    [DRY-RUN] Would export: %s", conv_name)
                    continue

                # Resume: skip if already exported
                json_path = conv_dir / "chat.json"
                if resume and json_path.exists():
                    logger.info("    [SKIP] %s (already exported)", conv_name)
                    stats["skipped"] += 1
                    continue

                # 4. Fetch full conversation
                try:
                    conv_full = client.get_deployment_conversation(conv_id)
                except Exception as exc:
                    logger.warning("    Failed to fetch %s: %s", conv_name, exc)
                    stats["render_errors"] += 1
                    continue

                # Enrich stub with full data and path info
                conv_full.setdefault("name", conv_name)
                conv_full.setdefault("deploymentConversationId", conv_id)
                conv_full["path"] = str(conv_dir)

                # Only create folder when we actually have data to write
                conv_dir.mkdir(parents=True, exist_ok=True)
                json_path.write_text(
                    json.dumps(conv_full, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )

                # 5. Render HTML + Markdown
                if render_html or render_md:
                    try:
                        if render_html:
                            _rhtml(conv_full, conv_dir / "chat.html")
                        if render_md:
                            _rmd(conv_full, conv_dir / "chat.md")
                        stats["rendered"] += 1
                    except Exception as exc:
                        logger.warning("    Render failed for %s: %s", conv_name, exc)
                        stats["render_errors"] += 1
                        continue

                # 6. Download attachments
                if dl_attachments:
                    try:
                        result = download_all_attachments(
                            client=client,
                            conv=conv_full,
                            conv_dir=conv_dir,
                            force=False,
                            include_user=True,
                            include_bot=True,
                        )
                        stats["att_user"] += len(result.get("user", []))
                        stats["att_bot"] += len(result.get("bot", []))
                    except Exception as exc:
                        logger.warning("    Attachment error for %s: %s", conv_name, exc)
                        stats["att_errors"] += 1

    return stats


# ------------------------------------------------------------------ #
# Entry point                                                         #
# ------------------------------------------------------------------ #

def main(argv=None) -> int:
    args = parse_args(argv)

    output_dir = args.output.resolve()
    logs_dir = output_dir / "logs" if not args.dry_run else None

    _setup_logging(args.verbose, logs_dir)
    logger = logging.getLogger(__name__)

    if not args.api_key:
        logger.error("No API key provided. Set ABACUS_API_KEY env var or use --api-key.")
        return 1

    if not args.dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)

    logger.info("Output directory : %s", output_dir)
    logger.info("Dry-run          : %s", args.dry_run)
    logger.info("Resume mode      : %s", not args.no_resume)

    client = AbacusClient(api_key=args.api_key, delay=args.delay)

    # Fallback: re-read from env in case load_dotenv ran after argparse default was evaluated
    chatllm_id = args.deployment_id or os.environ.get("DEPLOYMENT_ID")
    if chatllm_id:
        logger.info("ChatLLM Teams ID : %s (project will be skipped)", chatllm_id)
    else:
        logger.warning("No DEPLOYMENT_ID set — ChatLLM Teams project will NOT be filtered out.")

    stats = export_tech_projects(
        client=client,
        output_dir=output_dir,
        chatllm_deployment_id=chatllm_id,
        resume=not args.no_resume,
        render_html=not args.no_html,
        render_md=not args.no_markdown,
        dl_attachments=not args.no_attachments,
        dry_run=args.dry_run,
    )

    if not args.dry_run:
        logger.info("Building tech projects index...")
        build_tech_index(output_dir)

    logger.info("=" * 60)
    logger.info("TECH EXPORT %s", "COMPLETE (DRY RUN)" if args.dry_run else "COMPLETE")
    logger.info("  Projects found          : %d", stats["projects"])
    logger.info("  Deployments found       : %d", stats["deployments"])
    logger.info("  Conversations found     : %d", stats["conversations"])
    if not args.dry_run:
        logger.info("  Rendered successfully   : %d", stats["rendered"])
        logger.info("  Render errors           : %d", stats["render_errors"])
        logger.info("  Skipped (resume)        : %d", stats["skipped"])
        logger.info("  User attachments DL     : %d", stats["att_user"])
        logger.info("  Bot attachments DL      : %d", stats["att_bot"])
        logger.info("  Attachment errors       : %d", stats["att_errors"])
    logger.info("=" * 60)

    return 0


if __name__ == "__main__":
    sys.exit(main())
