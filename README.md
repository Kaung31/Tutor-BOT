# Vibe Tutor

Paste a GitHub repo into Telegram and get a personal tutor that explains your own code back to you — grounded in your actual files, not generic advice.

![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![License](https://img.shields.io/badge/license-TODO-lightgrey)

<!-- TODO: record a short GIF — paste a repo URL, wait for "ready", tap "Start lesson 1", ask one question -->

## Overview

People who build projects with AI coding tools ("vibe coding") end up with something that runs but that they don't understand. Vibe Tutor reads a repo once — clone, filter, one LLM analysis pass — and turns that into a permanent brief and a lesson course. After that, every answer the bot gives is tied to a real file path or a real line of your code, not a guess.

## Features

- Ingests any public GitHub/GitLab repo by URL, or a `.zip` for private ones
- Filters out `node_modules`, lockfiles, binaries, and anything your `.gitignore` already excludes before analysis
- Generates a project brief (architecture, stack, file map, doc-to-code links) and a 4–8 lesson course, once per project
- Tutor replies are grounded via tool calls (`get_file`, `search_code`, `list_files`) instead of guessing what your code does
- Tracks lesson progress per user and resumes where you left off
- `/refresh` re-ingests after you keep coding, carrying progress forward for lessons that still exist
- `/delete` actually removes the repo copy, brief, and chat history — not just a status flag
- Accepts uploaded docs (`pdf`/`md`/`txt`/`docx`) to fold into the analysis alongside the code

## Tech stack

| Tech | Used for |
|---|---|
| Python 3.11+ | Runtime |
| aiogram 3.x | Telegram bot framework, async, long-polling |
| Anthropic SDK | The two LLM roles — analyst and tutor |
| GitPython | Shallow (`--depth 1`) repo cloning |
| aiosqlite | Async SQLite storage, WAL mode |
| pydantic-settings | Loads and validates `.env` config |
| pypdf / mammoth | Extract text from uploaded `.pdf` / `.docx` docs |
| ripgrep (subprocess) | Powers the `search_code` tool, falls back to pure Python |
| pytest / pytest-asyncio | Test suite |

## Getting started

### Prerequisites

- Python 3.11 or 3.12 (aiogram and pydantic-core don't yet ship 3.14 wheels)
- `git`
- A Telegram bot token — message [@BotFather](https://t.me/BotFather) on Telegram, `/newbot`
- An Anthropic API key — [console.anthropic.com](https://console.anthropic.com)

### Installation

```bash
git clone https://github.com/Kaung31/Tutor-BOT.git
cd Tutor-BOT
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Then open `.env` and fill in `BOT_TOKEN` and `ANTHROPIC_API_KEY`.

### Environment variables

| Variable | What it's for | Where to get it |
|---|---|---|
| `BOT_TOKEN` | Telegram bot token | @BotFather → `/newbot` |
| `ANTHROPIC_API_KEY` | Anthropic API key | console.anthropic.com → API Keys |
| `ANALYST_MODEL` | Model for the one-time ingestion pass | default `claude-opus-4-8` |
| `TUTOR_MODEL` | Model for per-message tutor replies | default `claude-haiku-4-5-20251001` |
| `DAILY_TOKEN_BUDGET` | Per-user daily token cap | default `200000` |
| `MAX_REPO_MB` | Reject repos over this size after cloning | default `200` |
| `CLONE_TIMEOUT_S` | Git clone timeout, seconds | default `120` |
| `INGEST_WATCHDOG_S` | Max ingestion time before marking failed | default `300` |
| `DATA_DIR` | Where the SQLite db and project files live | default `data` |

### Run

```bash
python -m app.main
```

No port to open — it's long-polling, not a web server. Open Telegram, find the bot you registered with BotFather, and message it directly.

## Usage

Paste a repo URL (or use `/learn <url>`):

```
You:  https://github.com/octocat/Hello-World
Bot:  📖 Reading your project — this takes a minute or two…
Bot:  ✅ Hello-World is ready.
      This is a minimal example repo with a single README.
      📚 5 lessons: Understanding your Hello-World
      [Start lesson 1]  [Ask me anything]
```

Ask anything, anytime — it answers from the brief and your actual files:

```
You:  why does this project use SQLite instead of Postgres?
Bot:  Your README doesn't say — in app/storage/db.py it's aiosqlite with
      WAL mode enabled. Generally, SQLite is the right call for a
      single-process app: no server to run, one file to back up...
```

Changed your code since ingestion? Re-read it without losing progress:

```
You:  /refresh
Bot:  🔄 Re-reading Hello-World…
```

## Project structure

```
Tutor-BOT/
├── app/
│   ├── adapters/telegram/   # aiogram bot, handlers, message rendering — no business logic
│   ├── core/
│   │   ├── ingestion/       # clone → filter → doc collect → analyst LLM pass
│   │   └── tutor/           # tool-calling agent, tools, prompt builders
│   ├── storage/             # SQLite (WAL) + per-project filesystem, path-traversal guard
│   ├── llm/                 # Anthropic client wrapper: retries, caching, usage logging
│   ├── config.py            # pydantic-settings, reads .env
│   └── main.py              # entrypoint, starts long-polling
├── tests/                   # filters, path guard, reset/delete/context-trim
├── data/                    # runtime: SQLite db + per-project files (gitignored)
├── Dockerfile
└── pyproject.toml
```

## How it works

One Telegram adapter, one core service, exactly two LLM roles. Send a repo URL and the ingestion pipeline clones it, strips noise (`node_modules`, lockfiles, anything over 200KB), and runs a single strong-model pass — the "analyst" — that writes a project brief and a course outline to disk. Every tutor reply after that injects the brief into the system prompt (cached, so repeat reads are cheap) and calls tools like `get_file` and `search_code` on demand rather than guessing. There's no separate router agent — the same tool-calling loop handles a plain question and a `[Start lesson 3]` tap; the model decides which tools to call either way.

`adapters` can import `core`; `core` never imports `adapters` — that's what keeps Telegram swappable for a web UI later without touching ingestion or the tutor.

## Roadmap / known limitations

- No vector search yet — fine for typical vibe-coded repos (20–80 files), will need chunking for anything bigger
- Private repos require a manual `.zip` upload — no GitHub OAuth flow
- Telegram only — no web UI (the adapter is already decoupled from `core`, so this is additive, not a rewrite)
- Long-polling only, no webhook mode
- No CI configured yet

## License

No `LICENSE` file yet.
<!-- TODO: pick a license — MIT is the common default for solo/portfolio projects -->

## Contact

<!-- TODO: your name -->
<!-- TODO: github.com/your-username -->
<!-- TODO: linkedin.com/in/your-profile -->
