# DocSync Assistant

A local support chatbot grounded in OptiSigns help articles. Zendesk → Python Markdown and SHA-256 sync → Gemini File Search → Express REST API → React/Tailwind UI.

## Setup

Use Python 3.12, Node.js 22.12+ with npm, and Docker for container runs. The frontend browser tests use a local Chrome/Chromium installation. Copy root `.env.sample` to `.env`. Set `GEMINI_API_KEY`, `GEMINI_MODEL`, and `GEMINI_FILE_SEARCH_STORE` from your existing Gemini configuration. Keep `GEMINI_LIVE_ENABLED=0` for offline-provider testing and enable it deliberately for live chat. For standalone development, copy each app's env sample and set the frontend's public API base to the local backend URL ending in `/api`.

Create and activate a virtual environment with `python -m venv pipeline/.venv`, then install dependencies from the repository root.

```sh
python -m pip install -r pipeline/requirements-dev.txt
npm --prefix backend ci
npm --prefix frontend ci
python -m pipeline.main --dry-run
```

Start the servers in separate terminals using `npm --prefix backend start` and `npm --prefix frontend run dev`. Open the Vite URL printed in the terminal. Add `-- --mode mock` to the frontend command for a standalone UI demo. Chat history is browser-local.

## Sync and test

`SYNC_SCRAPE_LIMIT` bounds discovery. Set `SYNC_AUTO_ENABLED=1`, leave `SYNC_ARTICLE_IDS` empty, and set a positive `SYNC_MAX_MUTATING_ARTICLES` to enable automatic writes. The default cap is zero. Run `python -m pipeline.main` for delta sync, or set exact IDs with automatic mode off. Deferred work and pending operations persist in `pipeline/.gemini-upload`. Legacy records awaiting a baseline are skipped in automatic mode.

Gemini indexing uses 500-token chunks with 100-token overlap. The original 31 documents were indexed. Their chunk count is [estimated at 203–329](reports/step-07-chunking.md).

```sh
docker compose --env-file .env.sample --profile jobs build
docker compose --env-file .env.sample up -d backend frontend
docker compose --env-file .env.sample run --rm pipeline
python -m pytest -q
npm --prefix backend test
npm --prefix frontend test
npm --prefix frontend run build
```

Compose starts static Caddy on port 8081 and Express on 5001, both bound to loopback. The bundle defaults to `/api` at build time. Route that path to Express using the host reverse proxy. Back up and migrate pipeline state into its named volume before live sync.

[Live UI screenshot](screenshots/01-chatbot-citation.png) · [Local pipeline audit](reports/step-15-final-review.md)  
Hosted app, public daily-job logs, and AI Studio screenshot pending.

