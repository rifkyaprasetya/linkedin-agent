# AGENTS.md — LinkedIn Publisher Project (`C:\Projects\linkedin-agent`)

## Project Overview
This workspace (`C:\Projects\linkedin-agent`) contains the Python modules and CLI scripts invoked by **Hermes Agent** to manage LinkedIn content pillars, topic deduplication, draft storage, accompanying image generation, and personal LinkedIn publishing[cite: 1, 2].

- **Orchestrator & Approval Gate:** Hermes Agent (`%LOCALAPPDATA%\hermes`) handles Telegram interaction, drafting, sending both draft text and generated preview images to Telegram, and human approval[cite: 1, 2].
- **Scope of This Workspace:** Deterministic database operations (`db.py`), non-chat workflow helpers (`workflow.py`), connection diagnostics (`check_db.py`), local image card generation (`generate_image.py`), and LinkedIn publishing (`post_to_linkedin.py`)[cite: 1, 2].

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
### Layout
- Top-level modules stay at the repo root: Hermes calls the CLI scripts (`workflow.py`, `generate_image.py`, `post_to_linkedin.py`, `check_db.py`) by path. Shared modules (`config.py`, `db.py`, `draft_quality.py`, `draft_files.py`) are imported by them and never import a CLI script.
- `tests/`: offline pytest suite (`.venv\Scripts\python.exe -m pytest`). Fixtures in `tests/conftest.py` block database connections and HTTP requests and redirect `drafts/` to a temporary folder, so tests never touch Neon, LinkedIn or real drafts. Dependencies are in `requirements.txt`.
- `content/voice.md`: the voice guide (voice, 2 to 3 emoji, post shapes, image decision). Single source of truth for drafting style; `workflow.py context` hands it to Hermes.
- `hermes/skills/linkedin-publisher/`: the Hermes skill that drives drafting and approval. `%LOCALAPPDATA%\hermes\skills\linkedin-publisher` is a directory junction to this folder, so edits here are live in Hermes, and Hermes's curator edits show up in git.
- `assets/fonts/`: OFL handwriting fonts (Caveat, Patrick Hand) with their licences, used by `generate_image.py`.
- `drafts/`: generated files, git-ignored; `draft_files.py` owns every name in it (`draft_<id>.png`, `draft_<id>.json`, `draft_<id>.published.json`, `samples/`, `draft_work.txt`).

### Modules
0. **`config.py`** and **`draft_files.py`**
   - `config.py` loads the env file once (`load_env`) and reads required variables (`require_env`), naming the env file in errors but never printing values.
   - `draft_files.py` is the single source of truth for paths in `drafts/`; no other module builds those file names.
1. **`db.py`**
   - Single source of truth for PostgreSQL connection handling and CRUD helpers (`get_active_pillars`, `get_all_pillars`, `add_pillar`, `set_pillar_active`, `get_recent_posts`, `get_post`, `get_pending_post_ids`, `insert_post_record`, `update_pending_draft`, `set_review_status`, `approve_post`, `reject_post`, `mark_post_published`, `check_connection`).
   - Review decisions follow `REVIEW_TRANSITIONS`: `pending` → `approved`/`rejected`, `approved` → `rejected`. Only `mark_post_published` sets `published`. Only `pending` drafts can be edited.
   - All other scripts must import DB functions from `db.py` rather than opening raw connections directly[cite: 1].
2. **`workflow.py`**
   - Non-chat workflow helpers and the Hermes CLI. Subcommands (`context`, `check-topic`, `check-draft`, `create-draft`, `update-draft`, `show`, `approve`, `reject`, `list-pillars`, `add-pillar`, `pause-pillar`, `resume-pillar`) print one JSON line; `--help` lists their options. Running it with no subcommand prints a read-only preview.
   - `reject` takes one or more ids, or `--all-pending`; a bulk run reports `rejected` and `failed` ids and exits 1 if any row failed. Hermes runs bulk actions through these subcommands, because an inline script needs the user's approval in Telegram.
   - `add-pillar` refuses names that match or closely resemble an existing pillar, and refuses to exceed `MAX_ACTIVE_PILLARS` (6) active pillars. Pillars are paused, never deleted. Hermes adds a pillar only after the user approves its proposal in Telegram.
   - `create-draft` and `update-draft` refuse drafts that fail `draft_quality` unless `--skip-quality-check` is passed; `create-draft` also refuses recently covered topics unless `--allow-duplicate`.
3. **`draft_quality.py`**
   - Pure functions (no DB, no network) that enforce the measurable rules of `content/voice.md`: closing line, 2 to 3 emoji, banned AI phrases, hashtag and length limits, and repeated structure across the last two posts. Owns `MANDATORY_CLOSING_LINE` and `ensure_footer`.
4. **`check_db.py`**
   - Safe read-only diagnostic script to verify Neon connectivity, SSL, cold-start wake-up, and table counts without mutating data[cite: 1].
5. **`generate_image.py`**
   - Renders a 1200×627 hand-drawn style image offline with Pillow (styles: `notebook`, `sticky`, `compare`, `flow`, `quote`) from a JSON spec, and saves it to `drafts/draft_<id>.png`. The draft id seeds the wobble, tilt and colours, so each post looks different and a re-render is identical. No footer on the image.
   - `--samples` renders one image per style to `drafts/samples/` without touching LinkedIn or PostgreSQL.
6. **`post_to_linkedin.py`** (publishing; change only when explicitly asked)
   - Publishes an approved post to `https://api.linkedin.com/rest/posts` using `LINKEDIN_ACCESS_TOKEN` and `LINKEDIN_AUTHOR_URN` (`urn:li:person:<sub>`)[cite: 1, 2].
   - Supports an optional image attachment (`--image`, e.g., `drafts\draft_<id>.png`):
     1. Call `POST https://api.linkedin.com/rest/images?action=initializeUpload` with `{"initializeUploadRequest": {"owner": LINKEDIN_AUTHOR_URN}}` to obtain `uploadUrl` and `image` URN (`urn:li:image:...`)[cite: 2].
     2. Upload the binary `.png` file via `PUT` to `uploadUrl`[cite: 2].
     3. Create the post via `POST https://api.linkedin.com/rest/posts` with `content: {"media": {"id": image_urn}}` (or omit `content` for text-only posts)[cite: 2].
   - Publishing lock: `--publish` raises `PublishingLocked` unless the env file sets `LINKEDIN_PUBLISHING_ENABLED=true`, which only the user sets; dry runs and `--check-auth` still work, and the dry run reports `publishing_enabled`.
   - Hardening: verifies the token (`/v2/userinfo`) before uploading; refuses `--text` together with `--post-id`; re-runs the draft quality check (`--skip-quality-check` to override); escapes LinkedIn "little text" reserved characters (hashtags become the `{hashtag|\#|tag}` template); waits for the uploaded image to be `AVAILABLE`; retries 429/5xx with backoff (post creation only on 429); `LINKEDIN_API_VERSION` overrides the default version; `--json` prints one line with `post_url`.
   - Writes `drafts/draft_<id>.published.json` as soon as LinkedIn returns 201 and refuses to publish that row again; `--sync-db` marks the row published from that record without contacting LinkedIn. `mark_post_published` only updates `approved` rows.
   - Must **never** publish automatically during tests unless explicitly executed with a live `--publish` flag/command, and must only call `mark_post_published(post_id)` from `db.py` after LinkedIn returns HTTP `201 Created`[cite: 1, 2].

---

## Coding Conventions & Guardrails
- Target Python 3.12.10 with clear type hints, concise functions, and `pathlib.Path` for file paths[cite: 1].
- Keep dependencies minimal (`psycopg[binary]`, `python-dotenv`, `requests` or `httpx`, `matplotlib` or `Pillow`).
- Never print or log secret values (`DATABASE_URL`, `LINKEDIN_ACCESS_TOKEN`)[cite: 1].
- Every LinkedIn post draft saved or published must end on its own line with:
  `This post is generated and posted by agent.`[cite: 1]