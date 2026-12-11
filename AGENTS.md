# AGENTS.md — LinkedIn Publisher Project (`C:\Projects\linkedin-agent`)

## Project Overview
This workspace (`C:\Projects\linkedin-agent`) contains the Python modules and CLI scripts invoked by **Hermes Agent** to manage LinkedIn content pillars, topic deduplication, draft storage, accompanying image generation, and personal LinkedIn publishing[cite: 1, 2].

- **Orchestrator & Approval Gate:** Hermes Agent (`%LOCALAPPDATA%\hermes`) handles Telegram interaction, drafting, sending both draft text and generated preview images to Telegram, and human approval[cite: 1, 2].
- **Scope of This Workspace:** Deterministic database operations (`db.py`), non-chat workflow helpers (`workflow.py`), connection tests (`test_db.py`), local image card generation (`generate_image.py`), and LinkedIn publishing (`post_to_linkedin.py`)[cite: 1, 2].

---

## Environment & Secrets Rules
- **NEVER hardcode credentials, tokens, usernames, or local user paths**[cite: 1].
- Load environment variables from `HERMES_ENV_FILE` if set; otherwise default to `%LOCALAPPDATA%\hermes\.env`[cite: 1].
- Required environment variables in `%LOCALAPPDATA%\hermes\.env`[cite: 1]:
  - `DATABASE_URL` — Neon PostgreSQL connection string (`?sslmode=require`)[cite: 1, 5]
  - `LINKEDIN_ACCESS_TOKEN` — OAuth2 Bearer token (`w_member_social`, `openid`, `profile`)[cite: 1, 12]
  - `LINKEDIN_AUTHOR_URN` — Personal profile URN formatted as `urn:li:person:<sub>`[cite: 1, 12]
- Use the local virtual environment (`C:\Projects\linkedin-agent\.venv`) when installing dependencies or running scripts[cite: 1].

---

## PostgreSQL Schema (Neon)
Do not alter table definitions unless explicitly instructed[cite: 1]. Keep all queries parameterized (`%s`) using `psycopg` (`psycopg[binary]`)[cite: 1].

### 1. `content_pillars`
- `id` (`SERIAL PRIMARY KEY`)[cite: 5]
- `pillar_name` (`TEXT NOT NULL UNIQUE`)[cite: 5]
- `angle_instructions` (`TEXT NOT NULL`)[cite: 5]
- `active` (`BOOLEAN NOT NULL DEFAULT TRUE`)[cite: 5]
- `created_at` (`TIMESTAMPTZ NOT NULL DEFAULT NOW()`)[cite: 5]

### 2. `linkedin_posts`
- `id` (`SERIAL PRIMARY KEY`)[cite: 5]
- `pillar_id` (`INTEGER REFERENCES content_pillars(id) ON DELETE SET NULL`)[cite: 5]
- `topic` (`TEXT NOT NULL`)[cite: 5]
- `draft_text` (`TEXT NOT NULL`)[cite: 5]
- `status` (`TEXT NOT NULL DEFAULT 'pending'`) — allowed values: `'pending'`, `'approved'`, `'rejected'`, `'published'`[cite: 5]
- `published_at` (`TIMESTAMPTZ`)[cite: 5]
- `created_at` (`TIMESTAMPTZ NOT NULL DEFAULT NOW()`)[cite: 5]

---

## Architecture & Module Boundaries
1. **`db.py`**
   - Single source of truth for PostgreSQL connection handling and CRUD helpers (`get_active_pillars`, `get_recent_posts`, `insert_post_record`, `mark_post_published`, `check_connection`)[cite: 1].
   - All other scripts must import DB functions from `db.py` rather than opening raw connections directly[cite: 1].
2. **`workflow.py`**
   - Handles non-chat workflow helpers: loading active pillars and recent topics (`load_topic_context`), enforcing the mandatory closing line (`This post is generated and posted by agent.`), saving `'pending'` drafts to `linkedin_posts` (`create_pending_draft`), and resolving draft image paths (`drafts/draft_<id>.png`)[cite: 1].
3. **`test_db.py`**
   - Safe read-only diagnostic script to verify Neon connectivity, SSL, cold-start wake-up, and table counts without mutating data[cite: 1].
4. **`generate_image.py`**
   - Generates a clean, readable 1200×627 LinkedIn visual card/diagram locally using `matplotlib` or `Pillow` (free/offline, zero API quota dependency) and saves it to `C:\Projects\linkedin-agent\drafts\draft_<id>.png` (creating `drafts/` if missing)[cite: 2].
   - Must support a standalone test run (e.g., generating `drafts\draft_<id>.png`) without touching LinkedIn or PostgreSQL[cite: 2].
5. **`post_to_linkedin.py`**
   - Publishes an approved post to `https://api.linkedin.com/rest/posts` using `LINKEDIN_ACCESS_TOKEN` and `LINKEDIN_AUTHOR_URN` (`urn:li:person:<sub>`)[cite: 1, 2].
   - Supports an optional image attachment (`--image`, e.g., `drafts\draft_<id>.png`):
     1. Call `POST https://api.linkedin.com/rest/images?action=initializeUpload` with `{"initializeUploadRequest": {"owner": LINKEDIN_AUTHOR_URN}}` to obtain `uploadUrl` and `image` URN (`urn:li:image:...`)[cite: 2].
     2. Upload the binary `.png` file via `PUT` to `uploadUrl`[cite: 2].
     3. Create the post via `POST https://api.linkedin.com/rest/posts` with `content: {"media": {"id": image_urn}}` (or omit `content` for text-only posts)[cite: 2].
   - Must **never** publish automatically during tests unless explicitly executed with a live `--publish` flag/command, and must only call `mark_post_published(post_id)` from `db.py` after LinkedIn returns HTTP `201 Created`[cite: 1, 2].

---

## Coding Conventions & Guardrails
- Target Python 3.12.10 with clear type hints, concise functions, and `pathlib.Path` for file paths[cite: 1].
- Keep dependencies minimal (`psycopg[binary]`, `python-dotenv`, `requests` or `httpx`, `matplotlib` or `Pillow`).
- Never print or log secret values (`DATABASE_URL`, `LINKEDIN_ACCESS_TOKEN`)[cite: 1].
- Every LinkedIn post draft saved or published must end on its own line with:
  `This post is generated and posted by agent.`[cite: 1]