#!/usr/bin/env python3
"""
Abacus.AI — NUKE: wipe conversations and optionally the entire account.

Two modes:
  default       Delete all conversations across every project/deployment.
  --wipe-all    Additionally delete deployments, ML projects, external
                applications, and connectors. This is as close to a full
                account wipe as the public API allows.

SAFETY:
  - Dry-run by default (pass --confirm to enable actual deletion)
  - Default nuke requires typing 'NUKE' to confirm
  - --wipe-all requires typing 'WIPE ALL' to confirm (harder to misfire)
  - Every deletion is logged to output/logs/nuke_<timestamp>.json

Usage:
    python scripts/nuke.py --dry-run            # preview conversations only
    python scripts/nuke.py --dry-run --wipe-all # preview full wipe
    python scripts/nuke.py --confirm            # delete all conversations
    python scripts/nuke.py --confirm --wipe-all # delete everything possible

Required env vars:
    ABACUS_API_KEY
"""

import argparse
import json
import logging
import os
import pathlib
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=pathlib.Path(__file__).resolve().parent.parent / ".env")
except ImportError:
    pass

from multitool.client import AbacusClient


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Wipe Abacus.AI conversations and optionally all platform resources.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("--api-key", default=os.environ.get("ABACUS_API_KEY"))
    p.add_argument("--delay", type=float, default=0.5, help="Seconds between API calls")
    p.add_argument("--output", default="output", type=pathlib.Path, help="Directory for deletion log")
    p.add_argument("--dry-run", action="store_true", help="Preview without deleting")
    p.add_argument("--confirm", action="store_true", help="Enable actual deletion")
    p.add_argument("--yes", "-y", action="store_true", help="Skip confirmation prompt")
    p.add_argument(
        "--wipe-all",
        action="store_true",
        help="Also delete deployments, ML projects, external apps, and connectors",
    )
    p.add_argument("--verbose", "-v", action="store_true")
    return p.parse_args(argv)


# ------------------------------------------------------------------ #
# Helpers                                                             #
# ------------------------------------------------------------------ #

def _delete_many(client, items, delete_fn, label, logger, dry_run):
    deleted, errors = [], []
    for item in items:
        name = item.get("name") or item.get("id", "?")
        item_id = item.get("id", "?")
        if dry_run:
            logger.info("  [DRY-RUN] Would delete %s: %s", label, name)
            continue
        logger.info("  Deleting %s: %s", label, name)
        try:
            delete_fn(item_id)
            deleted.append(item)
        except Exception as exc:
            logger.error("  FAILED %s %s: %s", label, item_id, exc)
            errors.append({**item, "error": str(exc)})
        time.sleep(client.delay)
    return deleted, errors


def main(argv=None) -> int:
    args = parse_args(argv)

    api_key = args.api_key or os.environ.get("ABACUS_API_KEY")
    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-8s %(message)s",
        datefmt="%H:%M:%S",
        stream=open(sys.stdout.fileno(), "w", encoding="utf-8", closefd=False),
    )
    logger = logging.getLogger(__name__)

    if not api_key:
        logger.error("No API key. Set ABACUS_API_KEY or use --api-key.")
        return 1

    dry_run = not args.confirm
    wipe_all = args.wipe_all

    if dry_run:
        logger.info("DRY-RUN mode (pass --confirm to enable actual deletion)")
    elif wipe_all:
        logger.warning("WIPE-ALL MODE — conversations, projects, deployments, apps, connectors")
    else:
        logger.warning("NUKE MODE — ALL conversations will be permanently deleted")

    client = AbacusClient(api_key=api_key, delay=args.delay)

    # ---------------------------------------------------------------- #
    # Step 1: Collect all conversations                                 #
    # ---------------------------------------------------------------- #
    logger.info("Discovering all projects and conversations...")
    try:
        projects = client.list_projects()
    except Exception as exc:
        logger.error("Failed to list projects: %s", exc)
        return 1

    all_convs: list[dict] = []
    project_records: list[dict] = []
    deployment_records: list[dict] = []

    for project in projects:
        project_id = project.get("projectId") or project.get("id", "?")
        project_name = project.get("name") or project_id
        project_records.append({"id": project_id, "name": project_name})

        try:
            deployments = client.list_deployments(project_id)
        except Exception as exc:
            logger.warning("  Failed to list deployments for %s: %s", project_name, exc)
            continue

        for dep in deployments:
            dep_id = dep.get("deploymentId") or dep.get("id", "?")
            dep_name = dep.get("name") or dep_id
            deployment_records.append({"id": dep_id, "name": dep_name, "project": project_name})

            try:
                stubs = client.list_deployment_conversations(dep_id)
            except Exception as exc:
                logger.warning("    Failed to list conversations for %s: %s", dep_name, exc)
                continue

            for stub in stubs:
                cid = stub.get("deploymentConversationId", "")
                name = stub.get("name") or "Untitled"
                if cid:
                    all_convs.append({
                        "id": cid,
                        "name": name,
                        "created_at": (stub.get("createdAt") or "")[:10],
                        "project": project_name,
                        "deployment": dep_name,
                    })

    # ---------------------------------------------------------------- #
    # Step 2: Collect wipe-all resources                               #
    # ---------------------------------------------------------------- #
    ext_apps: list[dict] = []
    connectors: list[dict] = []

    if wipe_all:
        try:
            raw_apps = client.list_external_applications()
            ext_apps = [
                {"id": a.get("externalApplicationId"), "name": a.get("name"), "type": "external_app"}
                for a in raw_apps if not a.get("isSystemCreated")
            ]
        except Exception as exc:
            logger.warning("Could not list external applications: %s", exc)

        for list_fn, id_key, label in [
            (client.list_application_connectors, "applicationConnectorId", "application"),
            (client.list_database_connectors,    "databaseConnectorId",    "database"),
            (client.list_file_connectors,        "bucket",                 "file"),
            (client.list_streaming_connectors,   "streamingConnectorId",   "streaming"),
        ]:
            try:
                for c in list_fn():
                    connectors.append({
                        "id": c.get(id_key) or c.get("name"),
                        "name": c.get("name") or c.get("service"),
                        "type": f"{label}_connector",
                        "_id_key": id_key,
                        "_delete_fn": label,
                    })
            except Exception as exc:
                logger.warning("Could not list %s connectors: %s", label, exc)

    # ---------------------------------------------------------------- #
    # Summary                                                           #
    # ---------------------------------------------------------------- #
    logger.info("")
    logger.info("=" * 60)
    logger.info("PLAN")
    logger.info("  Conversations : %d", len(all_convs))
    for pname in sorted({c["project"] for c in all_convs}):
        count = sum(1 for c in all_convs if c["project"] == pname)
        logger.info("    %-38s %d", pname, count)
    if wipe_all:
        logger.info("  Deployments   : %d", len(deployment_records))
        logger.info("  ML projects   : %d", len(project_records))
        logger.info("  External apps : %d (user-created only)", len(ext_apps))
        logger.info("  Connectors    : %d", len(connectors))
        for c in connectors:
            logger.info("    [%s] %s", c["type"], c["name"])
    logger.info("=" * 60)

    if dry_run:
        logger.info("DRY-RUN complete. Pass --confirm to execute.")
        return 0

    # ---------------------------------------------------------------- #
    # Confirmation                                                      #
    # ---------------------------------------------------------------- #
    if not args.yes:
        confirm_word = "WIPE ALL" if wipe_all else "NUKE"
        prompt = (
            f"Type '{confirm_word}' to permanently delete "
            f"{len(all_convs)} conversations"
        )
        if wipe_all:
            prompt += (
                f" + {len(deployment_records)} deployments"
                f" + {len(project_records)} projects"
                f" + {len(ext_apps)} apps"
                f" + {len(connectors)} connectors"
            )
        prompt += ": "
        try:
            answer = input(prompt)
        except (EOFError, KeyboardInterrupt):
            logger.info("Aborted.")
            return 1
        if answer.strip() != confirm_word:
            logger.info("Aborted.")
            return 1

    # ---------------------------------------------------------------- #
    # Execute                                                           #
    # ---------------------------------------------------------------- #
    log_dir = args.output.resolve() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"nuke_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"

    results: dict = {"conversations": {}, "deployments": {}, "projects": {},
                     "external_apps": {}, "connectors": {}}
    total_errors = 0

    # 1. Conversations first
    conv_deleted, conv_errors = [], []
    for i, conv in enumerate(all_convs, 1):
        logger.info("[%d/%d] Deleting conv: [%s] %s", i, len(all_convs), conv["project"], conv["name"])
        try:
            client.delete_deployment_conversation(conv["id"])
            conv_deleted.append({**conv, "deleted_at": datetime.now(timezone.utc).isoformat()})
        except Exception as exc:
            logger.error("  FAILED %s: %s", conv["id"], exc)
            conv_errors.append({**conv, "error": str(exc)})
        time.sleep(args.delay)

    results["conversations"] = {"deleted": len(conv_deleted), "errors": len(conv_errors)}
    total_errors += len(conv_errors)

    if wipe_all:
        # 2. Connectors
        delete_fn_map = {
            "application": client.delete_application_connector,
            "database":    client.delete_database_connector,
            "file":        client.delete_file_connector,
            "streaming":   client.delete_streaming_connector,
        }
        conn_deleted, conn_errors = [], []
        for c in connectors:
            fn_key = c["_delete_fn"]
            logger.info("  Deleting connector [%s]: %s", c["type"], c["name"])
            try:
                delete_fn_map[fn_key](c["id"])
                conn_deleted.append(c)
            except Exception as exc:
                logger.error("  FAILED connector %s: %s", c["id"], exc)
                conn_errors.append({**c, "error": str(exc)})
            time.sleep(args.delay)
        results["connectors"] = {"deleted": len(conn_deleted), "errors": len(conn_errors)}
        total_errors += len(conn_errors)

        # 3. External apps (user-created only)
        app_deleted, app_errors = [], []
        for app in ext_apps:
            logger.info("  Deleting external app: %s", app["name"])
            try:
                client.delete_external_application(app["id"])
                app_deleted.append(app)
            except Exception as exc:
                logger.error("  FAILED app %s: %s", app["id"], exc)
                app_errors.append({**app, "error": str(exc)})
            time.sleep(args.delay)
        results["external_apps"] = {"deleted": len(app_deleted), "errors": len(app_errors)}
        total_errors += len(app_errors)

        # 4. Deployments (before projects)
        dep_deleted, dep_errors = [], []
        for dep in deployment_records:
            logger.info("  Deleting deployment: %s", dep["name"])
            try:
                client.delete_deployment(dep["id"])
                dep_deleted.append(dep)
            except Exception as exc:
                logger.error("  FAILED deployment %s: %s", dep["id"], exc)
                dep_errors.append({**dep, "error": str(exc)})
            time.sleep(args.delay)
        results["deployments"] = {"deleted": len(dep_deleted), "errors": len(dep_errors)}
        total_errors += len(dep_errors)

        # 5. Projects last
        proj_deleted, proj_errors = [], []
        for proj in project_records:
            logger.info("  Deleting project: %s", proj["name"])
            try:
                client.delete_project(proj["id"])
                proj_deleted.append(proj)
            except Exception as exc:
                logger.error("  FAILED project %s: %s", proj["id"], exc)
                proj_errors.append({**proj, "error": str(exc)})
            time.sleep(args.delay)
        results["projects"] = {"deleted": len(proj_deleted), "errors": len(proj_errors)}
        total_errors += len(proj_errors)

    # ---------------------------------------------------------------- #
    # Log                                                               #
    # ---------------------------------------------------------------- #
    log_path.write_text(
        json.dumps({
            "wiped_at": datetime.now(timezone.utc).isoformat(),
            "wipe_all": wipe_all,
            "summary": results,
            "conv_deleted": conv_deleted,
            "conv_errors": conv_errors,
        }, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    logger.info("")
    logger.info("=" * 60)
    logger.info("NUKE COMPLETE")
    for key, val in results.items():
        if val:
            logger.info("  %-20s deleted=%d errors=%d", key, val.get("deleted", 0), val.get("errors", 0))
    logger.info("  Log: %s", log_path)
    logger.info("=" * 60)

    return 0 if not total_errors else 1


if __name__ == "__main__":
    sys.exit(main())
