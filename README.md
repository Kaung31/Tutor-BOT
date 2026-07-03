# Vibe Tutor

A Telegram bot that ingests a vibe-coded project (public GitHub/GitLab repo or a
zip), builds a persistent understanding of it, and tutors the user on how and why
their own project works.

## How it works

```
Telegram (aiogram)  →  Core service  →  SQLite + filesystem
                        ├── ingestion: clone → filter → analyst LLM → brief + course
                        └── tutor: one tool-calling loop (get_file, search_code, …)
```

Two LLM roles only: a strong **analyst** (once per project) and a fast **tutor**
(per message). The project brief is injected into every tutor turn (prompt-cached),
so answers start from a full map; raw code is fetched on demand.

## Run

```bash
cp .env.example .env        # fill BOT_TOKEN and ANTHROPIC_API_KEY
pip install -e ".[dev]"     # Python 3.11–3.12 recommended (some deps lack 3.14 wheels)
python -m app.main          # long-polling
```

Or Docker:

```bash
docker build -t vibe-tutor .
docker run --env-file .env -v "$PWD/data:/app/data" vibe-tutor
```

## Test

```bash
pytest        # filter + path-guard unit tests
```

## Bot commands

`/start` · paste a repo URL or `/learn <url>` · `/lessons` · `/refresh` ·
`/projects` · `/progress` · `/help`. Upload a `.zip` for private repos, or
`pdf/md/txt/docx` docs to enrich the analysis (then `/refresh`).

## Layout

- `app/config.py` — settings (`.env`)
- `app/storage/` — SQLite (WAL) + per-project filesystem, path-traversal guard
- `app/llm/client.py` — Anthropic wrapper: retries, usage logging, prompt caching
- `app/core/ingestion/` — cloner, filters, doc collector, analyst, pipeline
- `app/core/tutor/` — agent loop, tools, prompts
- `app/adapters/telegram/` — bot, handlers, rendering (HTML + plain-text fallback)

The dependency rule: `adapters` may import `core`; `core` never imports `adapters`.

## Deferred to v2

Embeddings/AST chunking, web-research tier, GitHub OAuth (private repos), web UI,
structured quizzes/spaced-repetition, i18n — each bolts onto an existing seam.
