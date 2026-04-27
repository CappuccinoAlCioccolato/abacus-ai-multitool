"""
L3: LLM-powered per-chat summarization.

Calls the Anthropic API (claude-haiku-4-5 by default) to produce:
  - 3-bullet summary of what was discussed
  - 3-5 topic tags (consistent across chats, English or original language)
  - conversation type: business | technical | personal | creative | other
  - detected language: it | en | mixed | other

Results are returned as ChatSummary objects keyed by conversation_id,
then fed into analyzer.analyze_vault() to:
  - enrich chat.md frontmatter (type, language, topics)
  - append summary bullets to the ## Links block
  - write _topics/<topic>.md cluster notes

Cost estimate at default model (claude-haiku-4-5):
  ~$0.80/MTok input, ~$4.00/MTok output.
  567 chats × avg 800 input tokens ≈ $0.36 in + $0.05 out ≈ $0.40 total.

DeepSeek support: set model="deepseek/deepseek-chat" and point
base_url at the DeepSeek OpenAI-compatible endpoint. The same JSON
schema prompt works across providers.
"""

from __future__ import annotations

import json
import logging
import os
import pathlib
import re
import time
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-haiku-4-5-20251001"
TOPICS_DIR_NAME = "_topics"

# Keep prompts under this character limit to control cost on long chats.
MAX_CHAT_CHARS = 6000


@dataclass
class ChatSummary:
    conversation_id: str
    summary: list[str]           # 3 bullets, max ~15 words each
    topics: list[str]            # 3-5 short topic labels
    conv_type: str               # business | technical | personal | creative | other
    language: str                # it | en | mixed | other


# ------------------------------------------------------------------ #
# Prompt                                                               #
# ------------------------------------------------------------------ #

_SYSTEM = """\
You are a concise conversation analyst. Given a chat transcript, return
a JSON object with exactly these keys:

{
  "summary": ["bullet 1", "bullet 2", "bullet 3"],
  "topics":  ["Topic A", "Topic B", "Topic C"],
  "type":    "business",
  "language": "it"
}

Rules:
- summary: exactly 3 short bullets (≤15 words each) capturing the main
  points. Write in the same language as the conversation.
- topics: 3 to 5 short labels (2-4 words each) describing the themes.
  Use consistent, reusable labels across conversations (e.g.
  "Business Plan", "Fiscal Compliance", "Email Writing", "LLM Tools").
  Capitalise each word. Prefer English labels for better cross-chat
  clustering unless the topic is a proper noun in another language.
- type: one of business | technical | personal | creative | other.
- language: one of it | en | mixed | other.

Return only the JSON object — no prose, no markdown fences.\
"""


def _truncate(text: str, max_chars: int = MAX_CHAT_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    half = max_chars // 2
    return text[:half] + "\n\n[... truncated ...]\n\n" + text[-half:]


def _chat_text_for_prompt(body_clean: str) -> str:
    """Strip frontmatter and the analyzer sentinel block."""
    # frontmatter is already stripped by body_clean; strip sentinel too.
    sentinel = "<!-- analyzer:start -->"
    cut = body_clean.find(sentinel)
    if cut >= 0:
        body_clean = body_clean[:cut]
    return _truncate(body_clean.strip())


# ------------------------------------------------------------------ #
# Anthropic client                                                    #
# ------------------------------------------------------------------ #


def _parse_json_response(raw: str) -> dict:
    """Parse JSON from model response, tolerating markdown fences."""
    raw = raw.strip()
    # Strip ```json ... ``` or ``` ... ``` fences
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-z]*\n?", "", raw)
        raw = re.sub(r"\n?```$", "", raw)
        raw = raw.strip()
    return json.loads(raw)


def _call_anthropic(
    text: str,
    model: str,
    client,
) -> ChatSummary | None:
    try:
        msg = client.messages.create(
            model=model,
            max_tokens=400,
            system=_SYSTEM,
            messages=[{"role": "user", "content": text}],
        )
        if not msg.content:
            logger.warning("LLM returned empty content (stop_reason=%s)", msg.stop_reason)
            return None
        raw = msg.content[0].text.strip()
        if not raw:
            logger.warning("LLM returned empty text block")
            return None
        logger.debug("LLM raw response: %s", raw[:200])
        data = _parse_json_response(raw)
        return ChatSummary(
            conversation_id="",   # filled in by caller
            summary=data.get("summary", [])[:3],
            topics=[t for t in data.get("topics", [])[:5] if t],
            conv_type=data.get("type", "other"),
            language=data.get("language", "other"),
        )
    except Exception as exc:
        logger.warning("LLM call failed: %s", exc)
        return None


# ------------------------------------------------------------------ #
# Public API                                                          #
# ------------------------------------------------------------------ #


def summarize_vault(
    chats,                          # list[ChatMeta] from analyzer
    *,
    api_key: str | None = None,
    model: str = DEFAULT_MODEL,
    delay: float = 0.2,
    resume: bool = True,
    cache_path: pathlib.Path | None = None,
) -> dict[str, ChatSummary]:
    """Summarize every chat via the Anthropic API.

    Returns a dict keyed by conversation_id.

    Args:
        chats:       ChatMeta list from analyzer.analyze_vault().
        api_key:     Anthropic API key (falls back to ANTHROPIC_API_KEY env var).
        model:       Model ID. Defaults to claude-haiku-4-5-20251001.
        delay:       Seconds between API calls (rate-limit headroom).
        resume:      If True, skip chats already present in cache_path.
        cache_path:  JSON file used to persist progress across runs.
                     Defaults to <vault>/_index/summaries.json.
    """
    try:
        import anthropic
    except ImportError:
        raise ImportError(
            "The 'anthropic' package is required for L3 summarization.\n"
            "Install it with:  pip install anthropic"
        )

    key = api_key or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise ValueError(
            "No Anthropic API key found. Set ANTHROPIC_API_KEY in .env "
            "or pass --api-key to analyze.py."
        )

    client = anthropic.Anthropic(api_key=key)

    # Load cache
    results: dict[str, dict] = {}
    if cache_path and resume and cache_path.exists():
        try:
            results = json.loads(cache_path.read_text(encoding="utf-8"))
            logger.info("Loaded %d cached summaries from %s",
                        len(results), cache_path)
        except Exception as exc:
            logger.warning("Could not read summary cache: %s", exc)

    summaries: dict[str, ChatSummary] = {
        cid: _dict_to_summary(cid, d) for cid, d in results.items()
    }

    todo = [c for c in chats if c.conversation_id not in summaries]
    logger.info("Summarizing %d chats (model=%s, %d cached)",
                len(todo), model, len(summaries))

    for i, chat in enumerate(todo, 1):
        text = _chat_text_for_prompt(chat.body_clean)
        if not text.strip():
            continue

        logger.info("[%d/%d] %s", i, len(todo), chat.title)
        s = _call_anthropic(text, model, client)
        if s:
            s.conversation_id = chat.conversation_id
            summaries[chat.conversation_id] = s
            results[chat.conversation_id] = _summary_to_dict(s)
            # Persist after every call so progress survives interruption.
            if cache_path:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_text(
                    json.dumps(results, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
        time.sleep(delay)

    logger.info("Summarization complete: %d/%d succeeded",
                len(summaries), len(chats))
    return summaries


# ------------------------------------------------------------------ #
# Cache helpers                                                        #
# ------------------------------------------------------------------ #


def _summary_to_dict(s: ChatSummary) -> dict:
    return {
        "summary": s.summary,
        "topics": s.topics,
        "type": s.conv_type,
        "language": s.language,
    }


def _dict_to_summary(cid: str, d: dict) -> ChatSummary:
    return ChatSummary(
        conversation_id=cid,
        summary=d.get("summary", []),
        topics=d.get("topics", []),
        conv_type=d.get("type", "other"),
        language=d.get("language", "other"),
    )
