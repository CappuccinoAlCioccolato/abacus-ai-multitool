#!/usr/bin/env python3
"""
Abacus.AI ChatLLM conversation deleter.

SAFETY RULES (all enforced by default):
  1. Only deletes conversations that have a chat.json on disk (export confirmed).
  2. Shows a full list of what will be deleted before doing anything.
  3. Requires typing 'DELETE' to confirm, unless --yes is passed.
  4. Dry-run by default — pass --confirm to enable actual deletion.
  5. Every deletion is written to a deletion log.

Usage:
    python scripts/delete.py --dry-run              # show what would be deleted
    python scripts/delete.py --confirm              # delete with confirmation prompt
    python scripts/delete.py --confirm --yes        # delete without prompt (scripting)

Filters:
    --project FOLDER ...    only delete conversations in these project folders
    --older-than N          only delete conversations older than N days

Required env vars (or pass on command line):
    ABACUS_API_KEY    — your Abacus.AI API key
    DEPLOYMENT_ID     — your ChatLLM Teams deployment ID
"""

import argparse
import json
import logging
import os
import pathlib
import sys
import time
from datetime import datetime, timezone, timedelta

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=pathlib.Path(__file__).resolve().parent.parent / ".env")
except ImportError:
    pass

from multitool.client import AbacusClient
from multitool.projects import load_name_map, resolve_folder


# ------------------------------------------------------------------ #
# Helpers                                                             #
# ------------------------------------------------------------------ #

def _scan_exported_ids(output_dir: pathlib.Path) -> set[str]:
    """Walk output_dir and collect every conversation ID that has a chat.json."""
    exported: set[str] = set()
    for chat_json in output_dir.rglob("chat.json"):
        try:
            data = json.loads(chat_json.read_text(encoding="utf-8"))
            cid = data.get("conversation_id") or data.get("deploymentConversationId")
            if cid:
                exported.add(cid)
        except Exception:
            pass
    return exported


def _parse_iso(dt_str: str) -> datetime | None:
    """Parse ISO 8601 date string to timezone-aware datetime."""
    if not dt_str:
        return None
    try:
        # Handle both 'Z' suffix and '+00:00'
        dt_str = dt_str.replace("Z", "+00:00")
        return datetime.fromisoformat(dt_str)
    except ValueError:
        return None


# ------------------------------------------------------------------ #
# Args                                                                #
# ------------------------------------------------------------------ #

def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Delete Abacus.AI ChatLLM conversations (exported ones only by default).",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument(
        "--api-key",
        default=os.environ.get("ABACUS_API_KEY"),
        help="Abacus.AI API key",
    )
    p.add_argument(
        "--deployment-id",
        default=os.environ.get("DEPLOYMENT_ID"),
        help="ChatLLM Teams deployment ID",
    )
    p.add_argument(
        "--output",
        default="output",
        type=pathlib.Path,
        help="Root export directory (used to verify which conversations are exported)",
    )
    p.add_argument(
        "--project",
        metavar="FOLDER_NAME",
        nargs="+",
        help="Only delete conversations in these project folder names",
    )
    p.add_argument(
        "--older-than",
        type=int,
        metavar="DAYS",
        help="Only delete conversations older than this many days",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be deleted without deleting anything (default behavior without --confirm)",
    )
    p.add_argument(
        "--confirm",
        action="store_true",
        help="Enable actual deletion (without this flag, always dry-runs)",
    )
    p.add_argument(
        "--yes", "-y",
        action="store_true",
        help="Skip the interactive confirmation prompt (requires --confirm)",
    )
    p.add_argument(
        "--exported-only",
        action="store_true",
        default=True,
        help="Only delete conversations that have a chat.json on disk (default: True)",
    )
    p.add_argument(
        "--include-unexported",
        action="store_true",
        help="Also delete conversations that have NOT been exported (dangerous)",
    )
    p.add_argument(
        "--delay",
        type=float,
        default=0.5,
        help="Seconds between delete API calls",
    )
    p.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Debug-level logging",
    )
    return p.parse_args(argv)


# ------------------------------------------------------------------ #
# Core                                                                #
# ------------------------------------------------------------------ #

def main(argv=None) -> int:
    args = parse_args(argv)

    # Logging
    level = logging.DEBUG if args.verbose else logging.INFO
    fmt = "%(asctime)s %(levelname)-8s %(message)s"
    stdout_handler = logging.StreamHandler(
        open(sys.stdout.fileno(), "w", encoding="utf-8", closefd=False)
    )
    handlers: list[logging.Handler] = [stdout_handler]
    logging.basicConfig(level=level, format=fmt, datefmt="%H:%M:%S", handlers=handlers)
    logger = logging.getLogger(__name__)

    # Validation
    deployment_id = args.deployment_id or os.environ.get("DEPLOYMENT_ID")
    api_key = args.api_key or os.environ.get("ABACUS_API_KEY")

    if not api_key:
        logger.error("No API key. Set ABACUS_API_KEY or use --api-key.")
        return 1
    if not deployment_id:
        logger.error("No deployment ID. Set DEPLOYMENT_ID or use --deployment-id.")
        return 1

    output_dir = args.output.resolve()
    dry_run = not args.confirm
    include_unexported = args.include_unexported

    if dry_run:
        logger.info("DRY-RUN mode (pass --confirm to enable actual deletion)")
    else:
        logger.warning("DELETION MODE ENABLED — conversations will be permanently deleted")

    # Step 1: scan exported IDs
    logger.info("Scanning exported conversations in %s ...", output_dir)
    exported_ids = _scan_exported_ids(output_dir) if output_dir.is_dir() else set()
    logger.info("Found %d exported conversation IDs on disk.", len(exported_ids))

    # Step 2: fetch all conversation stubs from API
    client = AbacusClient(api_key=api_key, delay=args.delay)
    name_map = load_name_map()

    logger.info("Fetching conversation list from API...")
    try:
        stubs = client.list_deployment_conversations(deployment_id)
    except Exception as exc:
        logger.error("Failed to list conversations: %s", exc)
        return 1
    logger.info("API returned %d conversations.", len(stubs))

    # Step 3: apply filters
    wanted_folders = set(args.project) if args.project else None
    cutoff_date: datetime | None = None
    if args.older_than:
        cutoff_date = datetime.now(timezone.utc) - timedelta(days=args.older_than)
        logger.info("Age filter: older than %d days (before %s)", args.older_than, cutoff_date.date())

    to_delete: list[dict] = []
    skipped_not_exported = 0
    skipped_folder = 0
    skipped_age = 0

    for stub in stubs:
        cid = stub.get("deploymentConversationId", "")
        name = stub.get("name") or stub.get("title") or "Untitled"
        proj_id = stub.get("chatllmProjectId")
        folder = resolve_folder(proj_id, name_map)
        created_str = stub.get("createdAt") or stub.get("created_at") or ""
        created_dt = _parse_iso(created_str)

        # Filter: project folder
        if wanted_folders and folder not in wanted_folders:
            skipped_folder += 1
            continue

        # Filter: age
        if cutoff_date and created_dt and created_dt >= cutoff_date:
            skipped_age += 1
            continue

        # Filter: export check
        if not include_unexported and cid not in exported_ids:
            skipped_not_exported += 1
            continue

        to_delete.append({
            "id": cid,
            "name": name,
            "folder": folder,
            "created_at": created_str[:10],
        })

    # Step 4: summary
    logger.info("")
    logger.info("=" * 60)
    logger.info("DELETION PLAN")
    logger.info("  To delete        : %d", len(to_delete))
    logger.info("  Skipped (folder) : %d", skipped_folder)
    logger.info("  Skipped (age)    : %d", skipped_age)
    logger.info("  Skipped (no export on disk) : %d", skipped_not_exported)
    logger.info("=" * 60)

    if not to_delete:
        logger.info("Nothing to delete.")
        return 0

    # Print list
    logger.info("")
    logger.info("Conversations marked for deletion:")
    for c in sorted(to_delete, key=lambda x: (x["folder"], x["created_at"])):
        logger.info("  [%s] %s — %s", c["folder"], c["created_at"], c["name"])

    if dry_run:
        logger.info("")
        logger.info("DRY-RUN complete. Run with --confirm to delete these %d conversations.", len(to_delete))
        return 0

    # Step 5: confirmation
    if not args.yes:
        logger.info("")
        try:
            answer = input(f"Type DELETE to permanently remove {len(to_delete)} conversations: ")
        except (EOFError, KeyboardInterrupt):
            logger.info("Aborted.")
            return 1
        if answer.strip() != "DELETE":
            logger.info("Aborted (typed '%s', expected 'DELETE').", answer.strip())
            return 1

    # Step 6: delete + log
    log_path = output_dir / "logs" / f"deleted_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    deleted: list[dict] = []
    errors: list[dict] = []

    for i, conv in enumerate(to_delete, 1):
        cid = conv["id"]
        logger.info("[%d/%d] Deleting: %s (%s)", i, len(to_delete), conv["name"], cid)
        try:
            client.delete_deployment_conversation(cid)
            deleted.append({**conv, "deleted_at": datetime.now(timezone.utc).isoformat()})
        except Exception as exc:
            logger.error("  FAILED to delete %s: %s", cid, exc)
            errors.append({**conv, "error": str(exc)})
        time.sleep(args.delay)

    # Write deletion log
    log_data = {
        "deleted_at": datetime.now(timezone.utc).isoformat(),
        "total_deleted": len(deleted),
        "total_errors": len(errors),
        "deleted": deleted,
        "errors": errors,
    }
    log_path.write_text(json.dumps(log_data, indent=2, ensure_ascii=False), encoding="utf-8")

    logger.info("")
    logger.info("=" * 60)
    logger.info("DELETION COMPLETE")
    logger.info("  Deleted          : %d", len(deleted))
    logger.info("  Errors           : %d", len(errors))
    logger.info("  Log              : %s", log_path)
    logger.info("=" * 60)

    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
