#!/usr/bin/env python3
"""
Analyze an exported chat vault and turn it into an Obsidian-ready folder.

L1 (mechanical): enriches chat.md frontmatter with tags, message counts,
word counts, and writes per-project / per-year / global indexes under
`_index/`.

L2 (entity graph): extracts recurring proper nouns, writes one note per
entity in `_entities/`, and appends a non-destructive `## Links` block
to every chat.md so Obsidian's graph view connects them.

L3 (LLM summarization): calls the Anthropic API to produce a 3-bullet
summary, topic tags, conversation type, and language for each chat.
Writes _topics/<topic>.md cluster notes. Enabled with --summarize.
Results are cached in _index/summaries.json so re-runs only process
new chats.

Idempotent: re-running rewrites the analyzer-managed sections cleanly
without touching conversation content.

Usage:
    python scripts/analyze.py --vault output
    python scripts/analyze.py --vault output --dry-run
    python scripts/analyze.py --vault output --summarize
    python scripts/analyze.py --vault output --summarize --model claude-haiku-4-5-20251001
"""

from __future__ import annotations

import argparse
import logging
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=pathlib.Path(__file__).resolve().parent.parent / ".env")
except ImportError:
    pass

from multitool.analyzer import analyze_vault
from multitool.summarizer import DEFAULT_MODEL


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Analyze exported chat.md files into an Obsidian vault.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument(
        "--vault",
        default="output",
        type=pathlib.Path,
        help="Root of the exported vault (the output dir from export.py)",
    )
    p.add_argument(
        "--min-chats",
        type=int,
        default=None,
        help="Entity promotion threshold (default: auto-scales to 3%% of vault size)",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute the analysis without writing any files",
    )
    # L3
    p.add_argument(
        "--summarize",
        action="store_true",
        help="Run L3: call the Anthropic API to summarize each chat",
    )
    p.add_argument(
        "--api-key",
        default=os.environ.get("ANTHROPIC_API_KEY"),
        help="Anthropic API key (or set ANTHROPIC_API_KEY in .env)",
    )
    p.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help="LLM model ID for summarization",
    )
    p.add_argument(
        "--delay",
        type=float,
        default=0.2,
        help="Seconds between API calls during summarization",
    )
    p.add_argument(
        "--no-resume",
        action="store_true",
        help="Re-summarize chats already in the cache",
    )
    p.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Debug-level logging",
    )
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-8s %(message)s",
        datefmt="%H:%M:%S",
    )
    logger = logging.getLogger(__name__)

    vault = args.vault.resolve()
    if not vault.is_dir():
        logger.error("Vault directory does not exist: %s", vault)
        return 1

    logger.info("Vault            : %s", vault)
    if args.min_chats:
        logger.info("Min chats/entity : %d (manual)", args.min_chats)
    else:
        logger.info("Min chats/entity : auto (3%% of vault, floor 3)")
    logger.info("Dry run          : %s", args.dry_run)
    logger.info("L3 summarize     : %s", args.summarize)

    # L1 + L2 — build the structural result (needed for L3 chat list too)
    result = analyze_vault(
        vault=vault,
        write=not args.dry_run,
        min_chats_for_entity=args.min_chats,
    )

    # L3 — LLM summarization
    summaries = {}
    if args.summarize and not args.dry_run:
        from multitool.summarizer import summarize_vault
        cache_path = vault / "_index" / "summaries.json"
        try:
            summaries = summarize_vault(
                result.chats,
                api_key=args.api_key,
                model=args.model,
                delay=args.delay,
                resume=not args.no_resume,
                cache_path=cache_path,
            )
        except (ImportError, ValueError) as exc:
            logger.error("L3 summarization failed: %s", exc)
            return 1

        # Re-run write phase with summaries to update chat.md + _topics/
        analyze_vault(
            vault=vault,
            write=True,
            min_chats_for_entity=args.min_chats,
            summaries=summaries,
        )

    logger.info("=" * 60)
    logger.info("ANALYSIS COMPLETE%s", " (DRY RUN)" if args.dry_run else "")
    logger.info("  Chats analyzed     : %d", len(result.chats))
    logger.info("  Projects           : %d", len(result.by_project))
    logger.info("  Years              : %d", len(result.by_year))
    logger.info("  Promoted entities  : %d", len(result.entity_to_chats))
    if summaries:
        from collections import Counter
        types = Counter(s.conv_type for s in summaries.values())
        langs = Counter(s.language for s in summaries.values())
        all_topics: set[str] = set()
        for s in summaries.values():
            all_topics.update(s.topics)
        logger.info("  Summaries written  : %d", len(summaries))
        logger.info("  Unique topics      : %d", len(all_topics))
        logger.info("  Types  : %s", dict(types.most_common()))
        logger.info("  Languages: %s", dict(langs.most_common()))
    logger.info("=" * 60)

    if result.entity_to_chats:
        logger.info("Top 15 entities by chat count:")
        for entity, chats in sorted(
            result.entity_to_chats.items(), key=lambda kv: -len(kv[1])
        )[:15]:
            logger.info("  %3d  %s", len(chats), entity)

    return 0


if __name__ == "__main__":
    sys.exit(main())
