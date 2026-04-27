# Abacus AI Multitool

Complete data portability and cleanup toolkit for Abacus.AI. Export every conversation and file to open formats, then clean your account when done.

Originally an export-only utility, the project now bundles five independent CLI tools covering export, targeted deletion, full-account wipe, and post-export analysis into an Obsidian-ready vault.

## What it does

| Script | Purpose |
|---|---|
| `scripts/export.py` | Export all ChatLLM Teams conversations → HTML + Markdown + JSON |
| `scripts/export_tech.py` | Export Technical ML platform project conversations |
| `scripts/delete.py` | Safely delete exported conversations (with filters and confirmation) |
| `scripts/nuke.py` | Wipe all conversations, or everything the API allows (`--wipe-all`) |
| `scripts/analyze.py` | Turn the export dir into an Obsidian vault — indexes, entity notes, cross-chat wikilinks |

## Quick Start

```cmd
pip install -r requirements.txt

copy .env.example .env
# edit .env and fill in ABACUS_API_KEY and DEPLOYMENT_ID

python scripts/export.py --output output
```

## Requirements

- Python 3.10+
- `requests`, `python-dotenv`

```cmd
pip install -r requirements.txt
```

## Setup

Copy `.env.example` to `.env` and fill in your values:

```
ABACUS_API_KEY=your-api-key-here
DEPLOYMENT_ID=your-deployment-id-here
```

Optional — map your ChatLLM project IDs to human-readable folder names.
Without this the raw IDs are used as folder names (still fully functional):

```
CHATLLM_PROJECTS={"abc123": "My Folder", "def456": "Another Folder"}
```

To find your project IDs: run `export.py --dry-run` once, then check the
folder names in the output. The raw IDs are the `chatllmProjectId` values
Abacus assigns to each project folder in the UI. There is no API endpoint
that returns human names directly — mapping them requires a manual lookup
from the Abacus UI.

---

## scripts/export.py — ChatLLM Teams export

Exports every conversation across all your ChatLLM project folders.

```cmd
# Full export
python scripts/export.py --output output

# Dry run — see project structure without writing files
python scripts/export.py --dry-run

# Export a specific project only
python scripts/export.py --output output --project "My Folder"

# Re-render already-fetched conversations (no new API calls for content)
python scripts/export.py --output output --no-attachments
```

### Options

```
--api-key KEY            Abacus.AI API key (or ABACUS_API_KEY env var)
--deployment-id ID       Deployment ID (or DEPLOYMENT_ID env var)
--output DIR             Output directory (default: output)
--delay SECONDS          Delay between API calls (default: 0.35)
--project FOLDER ...     Export only these folder names
--no-resume              Re-fetch even if chat.json already exists
--no-attachments         Skip all attachment downloads
--no-user-attachments    Skip user-uploaded files only
--no-bot-attachments     Skip AI-generated files only
--force-attachments      Re-download even if already on disk
--no-html                Skip HTML rendering
--no-markdown            Skip Markdown rendering
--no-index               Skip global index generation
--dry-run                Print summary, write nothing
--verbose / -v           Debug-level logging
```

### Output structure

```
output/
  account.json                          ← account name, email, export date
  index.json                            ← machine-readable index
  index.md                              ← Obsidian-compatible index
  My Folder/
    2025-01-15__Conversation title__a1b2c3d4/
      chat.html                         ← self-contained, no external deps
      chat.md                           ← YAML front-matter, Obsidian-ready
      chat.json                         ← raw parsed data
      attachments/
        document.pdf
      missing_attachments.txt           ← only if bot files were expired
  _no_project/                          ← conversations with no folder
  logs/
    20250115_120000_full.log
    errors.log
```

---

## scripts/export_tech.py — ML Platform export

Exports conversations from Technical ML platform projects (custom model
deployments, agents, etc.). Automatically skips the ChatLLM Teams project
to avoid duplicating what `export.py` already covers.

```cmd
# Dry run
python scripts/export_tech.py --dry-run

# Full export
python scripts/export_tech.py --output output/tech_projects
```

### Output structure

```
output/tech_projects/
  index.json
  index.md
  ProjectName/
    DeploymentName/
      2025-01-15__Conversation title__a1b2c3d4/
        chat.html
        chat.md
        chat.json
        attachments/
```

---

## scripts/delete.py — Safe targeted deletion

Deletes conversations that have already been exported (confirmed by
`chat.json` on disk). Dry-runs by default — requires `--confirm` to act.

```cmd
# Preview what would be deleted
python scripts/delete.py --dry-run

# Delete all exported conversations
python scripts/delete.py --confirm

# Delete a specific project only
python scripts/delete.py --confirm --project "My Folder"

# Delete conversations older than 90 days
python scripts/delete.py --confirm --older-than 90

# Skip the interactive prompt (for scripting)
python scripts/delete.py --confirm --yes
```

---

## scripts/nuke.py — Full wipe

Deletes everything without checking for exports first.

```cmd
# Preview
python scripts/nuke.py --dry-run

# Delete all conversations across all projects
python scripts/nuke.py --confirm

# Delete everything the API allows:
# conversations + deployments + ML projects + connectors + external apps
python scripts/nuke.py --confirm --wipe-all
```

Default confirmation word: `NUKE`
With `--wipe-all` confirmation word: `WIPE ALL`

---

## scripts/analyze.py — Obsidian vault builder

Three analysis layers, each building on the last:

**L1 (mechanical, always runs):** enriches every `chat.md` frontmatter
with tags / message counts / word counts, builds four global index
notes under `_index/`.

**L2 (entity graph, always runs):** extracts recurring proper nouns,
writes one note per entity in `_entities/`, appends bidirectional
wikilinks to every chat.md. Entity threshold auto-scales to 3% of
vault size so large and small vaults stay manageable.

**L3 (LLM summarization, opt-in):** calls the Anthropic API
(`claude-haiku-4-5` by default) for each chat — produces a 3-bullet
summary, 3-5 topic tags, conversation type, and detected language.
Writes `_topics/<topic>.md` cluster notes. Results cached in
`_index/summaries.json` so re-runs only process new chats.
Requires `ANTHROPIC_API_KEY` in `.env`.

```cmd
# L1 + L2 only
python scripts/analyze.py --vault output

# Preview without writing anything
python scripts/analyze.py --vault output --dry-run

# L1 + L2 + L3 (LLM summaries)
python scripts/analyze.py --vault output --summarize

# L3 on a single project folder (quick test)
python scripts/analyze.py --vault "output\My Project" --summarize

# Use a different model (e.g. future DeepSeek support)
python scripts/analyze.py --vault output --summarize --model claude-haiku-4-5-20251001
```

### Options

```
--vault DIR          Output dir to analyze (default: output)
--min-chats N        Entity threshold — overrides auto-scaling
--dry-run            Compute without writing
--summarize          Enable L3 LLM summarization
--api-key KEY        Anthropic API key (or ANTHROPIC_API_KEY in .env)
--model ID           LLM model (default: claude-haiku-4-5-20251001)
--delay SECONDS      Pause between API calls (default: 0.2)
--no-resume          Re-summarize chats already in the cache
--verbose / -v       Debug logging
```

### What gets written

```
output/
  _index/
    all.md              ← table of every chat (date, project, msgs, words)
    by_project.md       ← grouped by source folder
    by_date.md          ← grouped by year
    by_entity.md        ← entity → chat-count, sorted descending
    summaries.json      ← L3 cache (only with --summarize)
  _entities/
    Acme Corp.md        ← one note per recurring entity
    Alto Adige.md
    ...
  _topics/              ← L3 only
    Business Plan.md    ← cluster note listing all chats on that topic
    Fiscal Compliance.md
    ...
  My Project/
    2026-01-12__.../chat.md
      ├── frontmatter   ← tags, messages, words, type, language, topics
      └── ## Links      ← summary bullets + topic/entity wikilinks
```

### Cost estimate (L3)

`claude-haiku-4-5` at default settings: ~$0.40 for 567 chats
(~800 avg input tokens × $0.80/MTok + ~150 output × $4.00/MTok).

### Going further: `breferrari/obsidian-mind`

For a full AI-coding-agent memory layer over the same vault, see
[breferrari/obsidian-mind](https://github.com/breferrari/obsidian-mind).
It adds slash commands, lifecycle hooks, and optional QMD semantic
search on top of any Obsidian vault. The output of `analyze.py` is
compatible: install obsidian-mind into a fresh folder, then move the
contents of `output/` into it. The topic/entity notes and enriched
frontmatter will surface naturally in obsidian-mind's graph and search.

---

## Architecture

```
multitool/
  client.py          REST wrapper (requests only, no Abacus SDK)
  projects.py        ChatLLM project ID → folder name mapping
  conversations.py   Fetch and parse ChatLLM conversations
  renderer.py        HTML + Markdown rendering
  attachments.py     Download user and AI-generated attachments
  index.py           Index generation (ChatLLM + tech projects)
  analyzer.py        Post-export Obsidian vault builder (L1 + L2 + L3 hooks)
  summarizer.py      L3 LLM summarization via Anthropic API

scripts/
  export.py          ChatLLM Teams export CLI
  export_tech.py     ML platform projects export CLI
  delete.py          Safe targeted deletion
  nuke.py            Full account wipe
  analyze.py         Obsidian vault analysis CLI
```

---

## What is NOT supported (API limitations)

The following features are not accessible via API key. They require a
browser session token or are simply not exposed by the Abacus public API.
Sources: [abacusai/api-python SDK](https://github.com/abacusai/api-python),
direct API probing.

| Feature | Why |
|---|---|
| ChatLLM project folder names (ID → name) | No public endpoint. `ChatllmProject.name` exists in the SDK data model but no listing method is wrapped. Manual lookup from UI required. |
| Delete ChatLLM project folders | `deleteChatllmProject` returns 404 — not implemented in the API. Empty folders persist in the UI after nuking conversations. |
| Project-level files | Files uploaded to a project folder (not a conversation) are inaccessible. `listVerticalFiles` returns 404. The `VerticalFilesResult` class exists in the SDK but has no public endpoint. |
| Custom Instructions & Skills | Stored on `ChatllmProject` and `AgentSkill` data objects in the SDK, but no `getChatllmProject` or `listAgentSkills` endpoint exists publicly. |
| Shared conversations | `shareType` field exists on conversation stubs but no `listSharedConversations` endpoint is available. |
| Expired AI-generated files | Once a bot-generated file URL expires on `cdn.abacus.ai`, it is permanently unrecoverable. No regeneration endpoint exists. |
| DeepAgent artifact download | `downloadDeploymentConversationArtifacts` endpoint exists but only works for active agent sessions; artifacts are not available after completion. |
| Scheduled / daemon agent runs | `DaemonTaskConversation` data class exists in SDK but no public listing endpoint is available. |
| Usage and billing data | No API endpoint found. |
| Account deletion | UI only — no API endpoint. |
| Notebook history | All probed endpoints return 404. |

---

## License

Free to use and modify for personal or commercial use.
