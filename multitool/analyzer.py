"""
Analyze exported chat.md files and produce an Obsidian-ready vault.

L1 (mechanical): walk chat.md files, enrich frontmatter (tags, message
counts, word counts), build global indexes by project / date / size.

L2 (entity graph): extract recurring entities (people, companies,
products) using stopword-filtered capitalized-phrase heuristics, write
one note per entity in `_entities/`, append a non-destructive
`## Links` section to each chat.md with the wikilinks Obsidian needs to
surface connections.

Idempotent: a sentinel marker delimits the analyzer's appended section,
so re-running the analyzer rewrites it cleanly.
"""

from __future__ import annotations

import logging
import pathlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Iterable

logger = logging.getLogger(__name__)

SENTINEL_START = "<!-- analyzer:start -->"
SENTINEL_END = "<!-- analyzer:end -->"

# Folders the analyzer creates and manages itself.
INDEX_DIR_NAME = "_index"
ENTITIES_DIR_NAME = "_entities"

# Minimum fraction of chats an entity must appear in to be promoted.
# Scales automatically: 3% of vault keeps the graph manageable at any size
# (15 chats → floor of 3; 567 chats → ~17). Override with --min-chats.
ENTITY_THRESHOLD_PCT = 0.03
MIN_CHATS_FOR_ENTITY = 3  # absolute floor

# Single-word entities must clear this length unless they are all-caps
# acronyms (PMI, IVA, PDF) — anything shorter is almost always a verb.
MIN_SINGLE_WORD_LEN = 5


# ------------------------------------------------------------------ #
# Stopwords (EN + IT)                                                  #
# ------------------------------------------------------------------ #
# Capitalized at sentence start or all-uppercase acronyms slip through
# the regex; the stopword filter removes the most common false positives.

_STOPWORDS = {
    # English — articles, prepositions, common verbs/adverbs
    "the", "a", "an", "and", "or", "but", "if", "in", "on", "at", "to",
    "for", "of", "with", "by", "from", "as", "is", "are", "was", "were",
    "be", "been", "being", "have", "has", "had", "do", "does", "did",
    "will", "would", "should", "could", "may", "might", "must", "shall",
    "can", "this", "that", "these", "those", "i", "you", "he", "she",
    "it", "we", "they", "what", "which", "who", "when", "where", "why",
    "how", "all", "any", "both", "each", "few", "more", "most", "other",
    "some", "such", "no", "not", "only", "own", "same", "so", "than",
    "too", "very", "just", "then", "now", "yes", "ok", "okay", "thanks",
    "please", "hello", "hi", "user", "bot", "system", "assistant",
    "here", "there", "also", "however", "therefore", "because", "while",
    "during", "before", "after", "above", "below", "between", "through",
    "great", "good", "perfect", "sure", "fine", "well", "best", "better",
    "right", "wrong", "true", "false", "indeed", "certainly", "exactly",
    "note", "tip", "warning", "important", "key", "main", "primary",
    "first", "second", "third", "next", "last", "final", "another",
    "many", "much", "every", "either", "neither",
    # Italian — articles, prepositions, conjunctions
    "il", "lo", "la", "i", "gli", "le", "un", "una", "uno", "di", "del",
    "della", "dello", "dei", "degli", "delle", "da", "dal", "dalla",
    "dallo", "dai", "dagli", "dalle", "in", "nel", "nella", "nello",
    "nei", "negli", "nelle", "su", "sul", "sulla", "sullo", "sui",
    "sugli", "sulle", "con", "per", "tra", "fra", "e", "ed", "o", "od",
    "ma", "se", "che", "chi", "cui", "non", "ne", "ci", "vi", "li",
    "mi", "ti", "si", "lo",
    # Italian — verb conjugations (essere, avere, fare, etc.)
    "ho", "hai", "ha", "abbiamo", "avete", "hanno", "avevo", "aveva",
    "avremo", "avrei", "avrebbe", "avere", "avendo", "avuto",
    "sono", "sei", "siamo", "siete", "era", "eravamo", "erano",
    "fui", "fummo", "essere", "essendo", "stato", "stata", "stati",
    "state", "sarò", "sarà", "saranno", "sarebbe",
    "fa", "fanno", "fai", "facevo", "faceva", "facciamo", "fare",
    "fatto", "fatta", "facendo",
    "puoi", "può", "posso", "possiamo", "potete", "possono", "potrebbe",
    "potremmo", "potresti", "potrei", "poter", "potere",
    "vuoi", "voglio", "vuole", "vogliamo", "volete", "vogliono",
    "vorrei", "vorrebbe", "volere",
    "deve", "devi", "devo", "dovrei", "dovrebbe", "dovremmo", "dovere",
    "metti", "metto", "mette", "mettere",
    "vai", "vado", "va", "andare", "andato", "andiamo",
    "vedi", "vedo", "vede", "vedere", "visto",
    # Italian — pronouns, demonstratives
    "questo", "questa", "questi", "queste", "quello", "quella",
    "quelli", "quelle", "quel", "quei", "quegli", "tale", "tali",
    "stesso", "stessa", "stessi", "stesse", "ciò", "ciascuno",
    # Italian — adverbs, sentence-starters (very common false positives)
    "anche", "ancora", "sempre", "mai", "ora", "adesso", "poi", "qui",
    "qua", "là", "dove", "quando", "come", "perché", "cosa",
    "verso", "fino", "dopo", "prima", "senza", "sotto", "sopra",
    "molto", "molti", "molte", "poco", "poca", "pochi", "poche",
    "tanto", "tanti", "tante", "tutto", "tutta", "tutti", "tutte",
    "quindi", "tuttavia", "inoltre", "infatti", "invece", "comunque",
    "perciò", "pertanto", "dunque", "ovvero", "cioè", "almeno",
    "già", "ormai", "appena", "soltanto", "soprattutto", "specialmente",
    "ottimo", "ottima", "perfetto", "perfetta", "bene", "male",
    "bravo", "brava", "buono", "buona", "ecco", "certo", "certamente",
    "vero", "veramente", "sicuro", "sicuramente", "facile", "difficile",
    "importante", "essenziale", "fondamentale", "necessario",
    "possibile", "impossibile", "probabile",
    "nuovo", "nuova", "nuovi", "nuove", "vecchio", "vecchia", "ultimo",
    "ultima", "primo", "prima", "secondo", "seconda", "terzo",
    "alcuni", "alcune", "qualche", "ognuno", "ogni", "ciascuna",
    # Italian — common imperatives/responses (sentence-starters)
    "verifica", "controlla", "considera", "ricorda", "ricordati",
    "presta", "fai", "vai", "prendi", "prova", "scegli", "decidi",
    "scrivi", "leggi", "guarda", "ascolta", "pensa", "rifletti",
    "assicurati", "concentriamoci", "concentrati", "iniziamo",
    "cominciamo", "vediamo", "vedremo", "vediamoli", "facciamo",
    "andiamo", "procediamo", "proviamo", "iniziando", "partendo",
    "usa", "utilizza", "scegli", "modifica", "aggiungi", "rimuovi",
    "salva", "carica", "apri", "chiudi",
    "sto", "stai", "sta", "stiamo", "stanno",
    "no", "sì", "si", "ciao", "grazie", "prego", "salve",
    "ah", "oh", "eh",
    # Common chat/structural noise
    "user", "bot", "assistant", "system",
    "tabella", "elenco", "lista", "esempio", "nota", "punto",
    "passaggio", "passo", "fase", "step", "sezione", "parte",
    "capitolo", "paragrafo", "inizio", "fine", "introduzione",
    "conclusione", "riassunto", "dettaglio", "informazione",
    "informazioni", "domanda", "risposta", "richiesta",
    "analisi", "ricerca", "verifica", "controllo",
    # Italian — generic concept words that are nouns but rarely
    # carry distinguishing semantic content for entity extraction.
    "crea", "cerca", "oppure", "obiettivo", "obiettivi", "piano",
    "piani", "struttura", "strutture", "consiglio", "consigli",
    "sviluppo", "successivamente", "successivo", "successiva",
    "soluzione", "soluzioni", "metodo", "metodi", "modo", "modi",
    "tipo", "tipi", "categoria", "categorie", "settore", "settori",
    "ambito", "ambiti", "campo", "campi", "area", "aree", "zona",
    "zone", "regione", "regioni", "città", "paese", "paesi",
    "azienda", "aziende", "impresa", "imprese", "attività",
    "servizio", "servizi", "prodotto", "prodotti", "progetto",
    "progetti", "programma", "programmi", "documento", "documenti",
    "file", "cartella", "cartelle", "pagina", "pagine",
    "tema", "temi", "argomento", "argomenti", "aspetto", "aspetti",
    "caso", "casi", "situazione", "situazioni", "condizione",
    "condizioni", "esempio", "esempi", "scelta", "scelte",
    "opzione", "opzioni", "alternativa", "alternative",
    "dato", "dati", "valore", "valori", "numero", "numeri",
    "totale", "totali", "media", "medie", "massimo", "minimo",
    "anno", "anni", "mese", "mesi", "giorno", "giorni", "data",
    "date", "tempo", "tempi", "ora", "ore", "momento", "momenti",
    "periodo", "periodi",
    "uomo", "uomini", "donna", "donne", "persona", "persone",
    "gruppo", "gruppi", "team", "membro", "membri", "cliente",
    "clienti", "fornitore", "fornitori", "partner",
    "rispondi", "spiega", "descrivi", "elenca", "indica", "fornisci",
    "include", "includi", "esclude", "escludi", "consenti",
    "permetti", "evita", "evitare", "bisogna", "occorre", "serve",
    "servono", "richiede", "richiedono",
    "esiste", "esistono", "presenta", "presentano", "rappresenta",
    "rappresentano", "comprende", "comprendono", "contiene",
    "contengono",
    "nella", "nello", "sulla", "sullo", "fra", "infine",
    "successivo", "precedente", "attuale", "futuro", "passato",
    "iniziale", "finale", "intero", "intera", "interi", "intere",
    "completo", "completa", "completi", "complete",
    "principale", "principali", "secondario", "secondaria",
    "generale", "generali", "specifico", "specifica", "specifici",
    "specifiche", "particolare", "particolari", "comune", "comuni",
    "singolo", "singola", "diverso", "diversa", "diversi", "diverse",
    "differente", "differenti", "uguale", "uguali",
    "grande", "grandi", "piccolo", "piccola", "piccoli", "piccole",
    "alto", "alta", "alti", "alte", "basso", "bassa", "bassi", "basse",
    "lungo", "lunga", "corto", "corta", "ampio", "ampia",
    "aiuto", "supporto", "guida", "manuale",
    "ciò", "cui", "ove", "laddove", "qualora",
    # Abacus UI streaming markers that leak into bot text.
    "processing", "processingsearching", "processingwriting",
    "processingreading", "executing", "analyzing", "thinking",
    "searching", "writing", "loading",
}


# ------------------------------------------------------------------ #
# Data classes                                                         #
# ------------------------------------------------------------------ #


@dataclass
class ChatMeta:
    path: pathlib.Path           # absolute path to chat.md
    rel_path: str                # path relative to vault root, no .md
    title: str
    date: str                    # YYYY-MM-DD or ""
    conversation_id: str
    project: str
    word_count: int
    user_msgs: int
    bot_msgs: int
    has_attachments: bool
    body: str                    # full file content (may include sentinel block)
    body_clean: str              # body with prior sentinel block stripped
    frontmatter: str             # raw YAML between --- markers
    entities: list[str] = field(default_factory=list)


@dataclass
class AnalysisResult:
    chats: list[ChatMeta]
    entity_to_chats: dict[str, list[ChatMeta]]
    by_project: dict[str, list[ChatMeta]]
    by_year: dict[str, list[ChatMeta]]


# ------------------------------------------------------------------ #
# Parsing                                                              #
# ------------------------------------------------------------------ #


_FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---\n?", re.DOTALL)
_FRONTMATTER_FIELD_RE = re.compile(r"^([a-zA-Z_]+):\s*(.*)$", re.MULTILINE)
_HEADING_RE = re.compile(r"^##\s+(USER|BOT)\b", re.MULTILINE)


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str, str]:
    """Return (fields, raw_yaml_block, body_after_frontmatter)."""
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}, "", text
    raw = m.group(1)
    fields = {}
    for fm in _FRONTMATTER_FIELD_RE.finditer(raw):
        key = fm.group(1).strip()
        val = fm.group(2).strip().strip('"').strip("'")
        fields[key] = val
    return fields, raw, text[m.end():]


def _strip_sentinel_block(text: str) -> str:
    """Remove a previously-appended analyzer block, if present."""
    start = text.find(SENTINEL_START)
    if start < 0:
        return text.rstrip() + "\n"
    return text[:start].rstrip() + "\n"


def _count_messages(body: str) -> tuple[int, int]:
    user = bot = 0
    for m in _HEADING_RE.finditer(body):
        if m.group(1) == "USER":
            user += 1
        else:
            bot += 1
    return user, bot


def _word_count(text: str) -> int:
    return len(re.findall(r"\b\w+\b", text))


def _strip_message_text(body: str) -> str:
    """Remove timestamp lines and attachment markers — keep prose only."""
    body = re.sub(r"^##\s+(USER|BOT).*$", "", body, flags=re.MULTILINE)
    body = re.sub(r"📎\s*\[\[.*?\]\]", "", body)
    body = re.sub(r"📎\s*~~.*?~~.*$", "", body, flags=re.MULTILINE)
    return body


# ------------------------------------------------------------------ #
# Entity extraction (L2)                                              #
# ------------------------------------------------------------------ #

# Match a capitalized phrase: one or more capitalized words, optionally
# joined by lowercase connectors (di, of, della, the, &, ...). Captures
# multi-word names like "Fondo di Garanzia", "Yerba Mate", "Resto al Sud".
_ENTITY_RE = re.compile(
    r"\b(?:[A-ZÀ-Ý][\wÀ-ÿ'’-]{2,}"
    r"(?:\s+(?:di|del|della|dello|dei|delle|degli|al|alla|ai|alle|"
    r"da|dalla|dal|of|the|de|la|le|el|für|von|und|and|&)\s+)?)+"
    r"(?:\s+[A-ZÀ-Ý][\wÀ-ÿ'’-]{2,})*\b"
)


def _extract_entities(text: str) -> list[str]:
    """Pull capitalized phrases that look like proper nouns.

    Filters: minimum 3 chars, not pure stopwords, not all-numeric.
    Returns deduplicated list preserving first-seen order.
    """
    text = _strip_message_text(text)
    seen: dict[str, None] = {}
    for m in _ENTITY_RE.finditer(text):
        phrase = m.group(0).strip()
        if len(phrase) < 3:
            continue
        # All-uppercase single-word acronyms are kept (e.g. "PMI", "ISEE").
        words = phrase.split()
        if all(w.lower() in _STOPWORDS for w in words):
            continue
        # Reject phrases that are 100% lowercase connectors after split
        # (the connector regex sometimes captures trailing fragments).
        if not any(w[0].isupper() for w in words):
            continue
        # Strip trailing single connector words.
        while words and words[-1].lower() in _STOPWORDS:
            words.pop()
        if not words:
            continue
        phrase = " ".join(words)
        if len(phrase) < 3:
            continue
        # Single-word entities: keep only if all-caps acronym or long
        # enough to be unlikely as a sentence-start verb/adverb.
        if len(words) == 1:
            w = words[0]
            if not w.isupper() and len(w) < MIN_SINGLE_WORD_LEN:
                continue
        seen[phrase] = None
    return list(seen.keys())


# ------------------------------------------------------------------ #
# Vault traversal                                                     #
# ------------------------------------------------------------------ #


def _is_chat_md(path: pathlib.Path) -> bool:
    return path.name == "chat.md"


def _vault_relative(path: pathlib.Path, vault: pathlib.Path) -> str:
    rel = path.relative_to(vault).with_suffix("")
    return rel.as_posix()


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _clean_field(value: str, kind: str = "") -> str:
    """Reject obviously-corrupt frontmatter values from prior bad writes."""
    v = value.strip()
    if not v or v.endswith(":") or ":" in v and kind in {"date", "conversation_id"}:
        return ""
    if kind == "date" and not _DATE_RE.match(v):
        return ""
    return v


def _read_chat(path: pathlib.Path, vault: pathlib.Path) -> ChatMeta | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        logger.warning("Skipping %s: %s", path, exc)
        return None

    fields, raw_fm, body = _parse_frontmatter(text)
    body_clean = _strip_sentinel_block(body)
    user_n, bot_n = _count_messages(body_clean)

    return ChatMeta(
        path=path,
        rel_path=_vault_relative(path, vault),
        title=fields.get("title", path.parent.name) or path.parent.name,
        date=_clean_field(fields.get("date", ""), "date"),
        conversation_id=_clean_field(fields.get("conversation_id", ""),
                                     "conversation_id"),
        project=_clean_field(fields.get("project", "")) or path.parent.parent.name,
        word_count=_word_count(_strip_message_text(body_clean)),
        user_msgs=user_n,
        bot_msgs=bot_n,
        has_attachments=(path.parent / "attachments").is_dir(),
        body=text,
        body_clean=raw_fm and f"---\n{raw_fm}\n---\n{body_clean}" or body_clean,
        frontmatter=raw_fm,
    )


def _gather_chats(vault: pathlib.Path) -> list[ChatMeta]:
    chats: list[ChatMeta] = []
    for path in sorted(vault.rglob("chat.md")):
        # Skip anything under analyzer-managed dirs (defensive — chat.md
        # shouldn't end up there, but rglob doesn't know that).
        rel = path.relative_to(vault).parts
        if rel and rel[0] in {INDEX_DIR_NAME, ENTITIES_DIR_NAME, "logs"}:
            continue
        meta = _read_chat(path, vault)
        if meta is not None:
            chats.append(meta)
    return chats


# ------------------------------------------------------------------ #
# Index writers                                                       #
# ------------------------------------------------------------------ #


def _wikilink(rel_path: str, label: str | None = None) -> str:
    """Obsidian wikilink to a path-relative note. Uses | alias when label given."""
    if label and label != rel_path:
        return f"[[{rel_path}|{label}]]"
    return f"[[{rel_path}]]"


def _safe_filename(name: str) -> str:
    """Sanitize an entity name for use as a filename on Windows + macOS."""
    cleaned = re.sub(r'[<>:"/\\|?*]+', "", name).strip()
    return cleaned[:120] or "entity"


def _project_label(project: str) -> str:
    """Markdown-safe italic label for a project — strips leading
    underscores that would otherwise render as bold-italic mess."""
    return project.lstrip("_") or "no project"


def _write_index_files(result: AnalysisResult, vault: pathlib.Path) -> None:
    idx_dir = vault / INDEX_DIR_NAME
    idx_dir.mkdir(parents=True, exist_ok=True)

    # by_project.md
    lines = ["# Index — by project", ""]
    for project in sorted(result.by_project):
        chats = result.by_project[project]
        lines.append(f"## {project}  _({len(chats)} chats)_")
        lines.append("")
        for c in sorted(chats, key=lambda x: x.date, reverse=True):
            lines.append(f"- {c.date or '----'} — {_wikilink(c.rel_path, c.title)}")
        lines.append("")
    (idx_dir / "by_project.md").write_text("\n".join(lines), encoding="utf-8")

    # by_date.md  (year-grouped, descending)
    lines = ["# Index — by year", ""]
    for year in sorted(result.by_year, reverse=True):
        chats = result.by_year[year]
        lines.append(f"## {year}  _({len(chats)} chats)_")
        lines.append("")
        for c in sorted(chats, key=lambda x: x.date, reverse=True):
            lines.append(f"- {c.date or '----'} — {_wikilink(c.rel_path, c.title)}  _{_project_label(c.project)}_")
        lines.append("")
    (idx_dir / "by_date.md").write_text("\n".join(lines), encoding="utf-8")

    # all.md  (one big table)
    lines = ["# Index — all chats", "",
             "| Date | Project | Title | Msgs | Words |", "|---|---|---|---|---|"]
    for c in sorted(result.chats, key=lambda x: x.date, reverse=True):
        lines.append(
            f"| {c.date or '----'} | {c.project} | {_wikilink(c.rel_path, c.title)} "
            f"| {c.user_msgs + c.bot_msgs} | {c.word_count} |"
        )
    (idx_dir / "all.md").write_text("\n".join(lines), encoding="utf-8")

    # by_entity.md
    lines = ["# Index — by entity", "",
             f"_Entities mentioned in ≥{MIN_CHATS_FOR_ENTITY} chats._", ""]
    sorted_entities = sorted(
        result.entity_to_chats.items(), key=lambda kv: (-len(kv[1]), kv[0])
    )
    for entity, chats in sorted_entities:
        ent_path = f"{ENTITIES_DIR_NAME}/{_safe_filename(entity)}"
        lines.append(f"- {_wikilink(ent_path, entity)} _({len(chats)})_")
    (idx_dir / "by_entity.md").write_text("\n".join(lines), encoding="utf-8")


def _write_entity_notes(result: AnalysisResult, vault: pathlib.Path) -> None:
    ent_dir = vault / ENTITIES_DIR_NAME
    ent_dir.mkdir(parents=True, exist_ok=True)

    for entity, chats in result.entity_to_chats.items():
        fname = _safe_filename(entity) + ".md"
        path = ent_dir / fname
        lines = [
            "---",
            f'title: "{entity}"',
            "type: entity",
            f"chat_count: {len(chats)}",
            "---",
            "",
            f"# {entity}",
            "",
            f"Mentioned in {len(chats)} chats.",
            "",
            "## Chats",
            "",
        ]
        for c in sorted(chats, key=lambda x: x.date, reverse=True):
            lines.append(f"- {c.date or '----'} — {_wikilink(c.rel_path, c.title)}  _{_project_label(c.project)}_")
        path.write_text("\n".join(lines), encoding="utf-8")


# ------------------------------------------------------------------ #
# Append per-chat Links section                                       #
# ------------------------------------------------------------------ #


def _build_links_block(
    chat: ChatMeta,
    promoted: set[str],
    summary: "ChatSummary | None" = None,
) -> str:
    """Build the analyzer-managed section appended to chat.md."""
    chat_entities = [e for e in chat.entities if e in promoted]

    lines = [
        "",
        SENTINEL_START,
        "## Links",
        "",
    ]

    # L3: summary block
    if summary:
        from multitool.summarizer import TOPICS_DIR_NAME
        lines.append(f"**Type:** {summary.conv_type}  •  **Language:** {summary.language}")
        lines.append("")
        if summary.summary:
            lines.append("**Summary:**")
            for bullet in summary.summary:
                lines.append(f"- {bullet}")
            lines.append("")
        if summary.topics:
            lines.append("**Topics:** " + " ".join(
                _wikilink(f"{TOPICS_DIR_NAME}/{_safe_filename(t)}", t)
                for t in summary.topics
            ))
            lines.append("")

    if chat_entities:
        lines.append("**Entities:** " + " ".join(
            _wikilink(f"{ENTITIES_DIR_NAME}/{_safe_filename(e)}", e)
            for e in chat_entities
        ))
        lines.append("")

    lines.append(
        f"**Stats:** {chat.user_msgs + chat.bot_msgs} messages "
        f"({chat.user_msgs} user / {chat.bot_msgs} bot), {chat.word_count} words"
        f"{'  •  📎 attachments' if chat.has_attachments else ''}"
    )
    lines.append("")
    lines.append(SENTINEL_END)
    lines.append("")
    return "\n".join(lines)


def _rewrite_chat_with_links(
    chat: ChatMeta,
    promoted: set[str],
    summaries: "dict[str, ChatSummary]",
) -> None:
    """Rewrite chat.md: clean prior sentinel block, append fresh one."""
    fields, raw_fm, body = _parse_frontmatter(chat.body)
    body_clean = _strip_sentinel_block(body)

    # Update frontmatter: add tags + counts (preserving existing fields).
    project_tag = re.sub(r"\s+", "-", chat.project).lower() if chat.project else ""
    year = chat.date[:4] if _DATE_RE.match(chat.date) else ""

    # Sanitize incoming fields — skip values that look corrupt from
    # earlier rewrites or from upstream renderers that emitted empty
    # values (e.g., tech_projects exports without created_at).
    new_fields: dict[str, str] = {}
    for k, v in fields.items():
        cleaned = _clean_field(v, k)
        if cleaned:
            new_fields[k] = cleaned

    new_fields["title"] = chat.title
    if chat.date:
        new_fields["date"] = chat.date
    if chat.project:
        new_fields["project"] = chat.project
    if chat.conversation_id:
        new_fields["conversation_id"] = chat.conversation_id
    new_fields["messages"] = str(chat.user_msgs + chat.bot_msgs)
    new_fields["words"] = str(chat.word_count)
    tags = []
    if project_tag:
        tags.append(f"project/{project_tag}")
    if year:
        tags.append(f"year/{year}")
    if tags:
        new_fields["tags"] = "[" + ", ".join(tags) + "]"

    # L3 summary data into frontmatter
    summary = summaries.get(chat.conversation_id) if summaries else None
    if summary:
        new_fields["type"] = summary.conv_type
        new_fields["language"] = summary.language
        if summary.topics:
            new_fields["topics"] = "[" + ", ".join(summary.topics) + "]"

    fm_lines = ["---"]
    # Stable field order
    order = ["title", "date", "project", "conversation_id", "messages",
             "words", "type", "language", "topics", "tags"]
    written: set[str] = set()
    for k in order:
        if k in new_fields:
            v = new_fields[k]
            if k == "title":
                v = f'"{v}"'
            fm_lines.append(f"{k}: {v}")
            written.add(k)
    for k, v in new_fields.items():
        if k in written:
            continue
        fm_lines.append(f"{k}: {v}")
    fm_lines.append("---")

    new_body = "\n".join(fm_lines) + "\n" + body_clean
    new_body += _build_links_block(chat, promoted, summary)
    chat.path.write_text(new_body, encoding="utf-8")


# ------------------------------------------------------------------ #
# Public API                                                          #
# ------------------------------------------------------------------ #


def analyze_vault(
    vault: pathlib.Path,
    *,
    write: bool = True,
    min_chats_for_entity: int | None = None,
    summaries: dict[str, "ChatSummary"] | None = None,
) -> AnalysisResult:
    """Run L1 + L2 analysis over the export vault.

    `write=False` produces an AnalysisResult without touching files —
    useful for the --dry-run mode of scripts/analyze.py.

    `min_chats_for_entity=None` (default) auto-scales to 3% of vault
    size, floored at MIN_CHATS_FOR_ENTITY.

    `summaries` is an optional dict keyed by conversation_id produced
    by L3 summarization; when supplied the data is written into
    frontmatter and used to build `_topics/` cluster notes.
    """
    vault = vault.resolve()
    chats = _gather_chats(vault)
    logger.info("Loaded %d chat.md files from %s", len(chats), vault)

    # Auto-scale threshold: 3% of vault, floored at MIN_CHATS_FOR_ENTITY.
    if min_chats_for_entity is None:
        min_chats_for_entity = max(
            MIN_CHATS_FOR_ENTITY,
            round(len(chats) * ENTITY_THRESHOLD_PCT),
        )
    logger.info("Entity threshold : %d chats (%.0f%% of %d)",
                min_chats_for_entity,
                100 * min_chats_for_entity / max(len(chats), 1),
                len(chats))

    # First pass: per-chat entity extraction
    for chat in chats:
        chat.entities = _extract_entities(chat.body_clean)

    # Promote entities seen in ≥ N chats
    entity_chats: dict[str, list[ChatMeta]] = defaultdict(list)
    for chat in chats:
        for e in chat.entities:
            entity_chats[e].append(chat)
    promoted = {e: cs for e, cs in entity_chats.items()
                if len(cs) >= min_chats_for_entity}
    logger.info("Found %d entities in ≥%d chats (from %d candidates)",
                len(promoted), min_chats_for_entity, len(entity_chats))

    # Trim each chat's entity list to promoted only (so wikilinks resolve)
    promoted_set = set(promoted)
    for chat in chats:
        chat.entities = [e for e in chat.entities if e in promoted_set]

    by_project: dict[str, list[ChatMeta]] = defaultdict(list)
    by_year: dict[str, list[ChatMeta]] = defaultdict(list)
    for chat in chats:
        by_project[chat.project or "_no_project"].append(chat)
        if chat.date:
            by_year[chat.date[:4]].append(chat)

    result = AnalysisResult(
        chats=chats,
        entity_to_chats=promoted,
        by_project=dict(by_project),
        by_year=dict(by_year),
    )

    if write:
        _write_index_files(result, vault)
        _write_entity_notes(result, vault)
        for chat in chats:
            _rewrite_chat_with_links(chat, promoted_set, summaries or {})
        if summaries:
            _write_topic_notes(result, summaries, vault)
        logger.info(
            "Wrote %d index files, %d entity notes, rewrote %d chat.md files%s",
            4, len(promoted), len(chats),
            f", {len(_collect_topics(summaries))} topic notes" if summaries else "",
        )

    return result


def _collect_topics(summaries: dict[str, "ChatSummary"]) -> set[str]:
    topics: set[str] = set()
    for s in summaries.values():
        topics.update(s.topics)
    return topics


def _write_topic_notes(
    result: AnalysisResult,
    summaries: dict[str, "ChatSummary"],
    vault: pathlib.Path,
) -> None:
    from multitool.summarizer import TOPICS_DIR_NAME
    topics_dir = vault / TOPICS_DIR_NAME
    topics_dir.mkdir(parents=True, exist_ok=True)

    topic_to_chats: dict[str, list[ChatMeta]] = defaultdict(list)
    for chat in result.chats:
        s = summaries.get(chat.conversation_id)
        if s:
            for t in s.topics:
                topic_to_chats[t].append(chat)

    for topic, chats in sorted(topic_to_chats.items()):
        fname = _safe_filename(topic) + ".md"
        lines = [
            "---",
            f'title: "{topic}"',
            "type: topic",
            f"chat_count: {len(chats)}",
            "---",
            "",
            f"# {topic}",
            "",
            f"Discussed in {len(chats)} chats.",
            "",
            "## Chats",
            "",
        ]
        for c in sorted(chats, key=lambda x: x.date, reverse=True):
            s = summaries.get(c.conversation_id)
            bullets = ""
            if s and s.summary:
                bullets = " — " + s.summary[0]
            lines.append(
                f"- {c.date or '----'} — {_wikilink(c.rel_path, c.title)}"
                f"  _{_project_label(c.project)}_{bullets}"
            )
        (topics_dir / fname).write_text("\n".join(lines), encoding="utf-8")
