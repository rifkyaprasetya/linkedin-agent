# LinkedIn Agent

Python scripts that let [Hermes Agent](https://github.com/NousResearch/hermes-agent) draft, illustrate and publish posts to a personal LinkedIn profile, with a human approving every post in Telegram.

[Overview](#overview) • [How it works](#how-it-works) • [Getting started](#getting-started) • [Usage](#usage) • [Project layout](#project-layout) • [Status](#status)

## Overview

Hermes handles the chat and the writing. This repository holds the deterministic parts it calls:

- **Content pillars and topics** stored in Neon PostgreSQL, with duplicate-topic checks.
- **Draft quality rules** that make posts read like a person wrote them: 2 to 3 emoji, no stock AI phrases, a varied post shape, and a real first-person moment instead of an invented one.
- **Hand-drawn style images** rendered offline with Pillow (notebook, sticky notes, comparison, flow, quote). The agent decides per post whether an image helps.
- **A strict approval gate.** Drafts are saved as `pending` and published only after the user approves a specific row ID.
- **Pillar proposals.** On request, the agent suggests new content pillars in Telegram and saves one only after the user replies "add N".

Every post ends with the line `This post is generated and posted by agent.`

## How it works

```mermaid
flowchart LR
    U[User in Telegram] -->|"draft a post"| H[Hermes Agent]
    H -->|workflow.py context| DB[(Neon PostgreSQL)]
    H -->|check-draft / create-draft| DB
    H -->|generate_image.py| IMG[drafts/draft_id.png]
    H -->|draft + image + row ID| U
    U -->|"approve 12"| H
    H -->|post_to_linkedin.py --publish| LI[LinkedIn API]
    LI -->|201 Created| DB
```

1. `workflow.py context` loads the active pillars, recent posts and the voice guide (`content/voice.md`).
2. Hermes writes a draft, then runs `check-draft` until it passes the rules in `draft_quality.py`.
3. `create-draft` saves the draft as `pending` and refuses drafts that fail the check or repeat a recent topic.
4. If the post calls for an image, `generate_image.py` renders it from a small JSON spec.
5. Hermes sends the draft, image and row ID to Telegram for review.
6. On approval, `post_to_linkedin.py` publishes the post and marks the row `published` once LinkedIn returns `201 Created`.

## Getting started

### Prerequisites

- Windows with Python 3.12
- [Hermes Agent](https://github.com/NousResearch/hermes-agent) set up with Telegram
- A [Neon](https://neon.tech) PostgreSQL database containing the `content_pillars` and `linkedin_posts` tables (see [AGENTS.md](AGENTS.md))
- A LinkedIn app with the `w_member_social`, `openid` and `profile` scopes

### Install

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### Configure

Secrets are read from `%LOCALAPPDATA%\hermes\.env`, or from the file named in `HERMES_ENV_FILE`:

```dotenv
DATABASE_URL=postgresql://...?sslmode=require
LINKEDIN_ACCESS_TOKEN=...
LINKEDIN_AUTHOR_URN=urn:li:person:<sub>
# LINKEDIN_PUBLISHING_ENABLED=true   # publishing lock: leave unset during the trial
```

> [!IMPORTANT]
> `post_to_linkedin.py --publish` refuses to run unless `LINKEDIN_PUBLISHING_ENABLED=true` is set. Only you set it, so an approval in Telegram cannot post anything until you switch publishing on.

> [!CAUTION]
> Never commit this file or print its values. The repository's `.gitignore` already excludes `.env` files.

Link the Hermes skill to this repository, so that edits here are live in Hermes:

```powershell
cmd /c mklink /J "%LOCALAPPDATA%\hermes\skills\linkedin-publisher" "%CD%\hermes\skills\linkedin-publisher"
```

Then check that everything is reachable:

```powershell
.venv\Scripts\python.exe check_db.py                      # Neon connectivity, read-only
.venv\Scripts\python.exe post_to_linkedin.py --check-auth  # LinkedIn token and author URN
```

## Usage

Most of the time you talk to Hermes in Telegram:

| You send | What happens |
| --- | --- |
| `Dry-run: draft a LinkedIn post` | A new draft from a pillar, saved as `pending` and sent to you with its row ID |
| `Draft a post about <topic>. Real example: <what happened>` | A draft built around your own story |
| `approve 12` / `reject 12` | Publishes or rejects draft 12 |
| `reject 5 7 8` / `reject all pending` | Rejects several drafts, or every pending one |
| `2 17`, or just `2` | Approve (1), reject (2) or edit (3) draft 17; a bare number works only when one draft is pending |
| `review 16` | Resends pending draft 16 with its image |
| `suggest new pillars` | 1 to 3 pillar proposals; nothing is saved until you reply `add N` |

> [!TIP]
> Give the agent a real example. It never invents personal stories, so without one it writes general practitioner advice and asks you for a moment it can use.

The scripts can also be run directly. Each `workflow.py` subcommand prints one JSON line:

```powershell
.venv\Scripts\python.exe workflow.py context --no-guide
.venv\Scripts\python.exe workflow.py check-draft --text-file draft.txt
.venv\Scripts\python.exe workflow.py create-draft --topic "Retries vs recovery" --pillar-id 1 --text-file draft.txt
.venv\Scripts\python.exe workflow.py show 12
.venv\Scripts\python.exe workflow.py list-pillars
.venv\Scripts\python.exe workflow.py add-pillar --name "Automation Testing & QA" --angle "..."
.venv\Scripts\python.exe workflow.py pause-pillar 4

.venv\Scripts\python.exe generate_image.py --samples      # one image per style in drafts\samples\
.venv\Scripts\python.exe generate_image.py --draft-id 12 --spec drafts\draft_12.json

.venv\Scripts\python.exe post_to_linkedin.py --post-id 12                   # dry run, shows the escaped text
.venv\Scripts\python.exe post_to_linkedin.py --post-id 12 --publish --json  # real post, prints post_url
.venv\Scripts\python.exe post_to_linkedin.py --post-id 12 --sync-db         # mark published from the local record
```

Run any script with `--help` to see all its options.

Run the offline tests (no Neon, no LinkedIn, no real drafts) with:

```powershell
.venv\Scripts\python.exe -m pytest
```

> [!IMPORTANT]
> `post_to_linkedin.py` only publishes with `--publish`. Without it, it prints what it would send.
> Before posting it verifies the token, re-checks the draft, and waits for the image to finish processing.
> Once LinkedIn accepts a post it writes `drafts/draft_<id>.published.json` and never sends that row again.

## Project layout

```text
workflow.py            Hermes CLI: context, drafts, review decisions, pillars
generate_image.py      Hermes CLI: offline hand-drawn image renderer (1200x627)
post_to_linkedin.py    Hermes CLI: LinkedIn publishing with optional image upload
check_db.py            Read-only Neon diagnostics
db.py                  PostgreSQL connection and CRUD helpers (the only module that opens connections)
draft_quality.py       Pure checks for the voice rules (emoji, phrases, length, structure)
draft_files.py         Names of every file in drafts/
config.py              Loads the Hermes env file
tests/                 Offline pytest suite
content/voice.md       Voice guide: tone, emoji, post shapes, image rubric
hermes/skills/linkedin-publisher/   The Hermes skill (junctioned into Hermes)
assets/fonts/          Open Font License handwriting fonts (Caveat, Patrick Hand)
drafts/                Generated images, specs and publish records (git-ignored)
```

[AGENTS.md](AGENTS.md) has the database schema, module boundaries and coding rules.

## Status

Drafting, quality checks, images, the Telegram review loop and pillar proposals all work end to end in dry runs.

> [!WARNING]
> Publishing is blocked until the LinkedIn access token is replaced. The current token is rejected with `401 INVALID_ACCESS_TOKEN`. Reject test drafts rather than approving them.

Still to do:

- [ ] Replace the LinkedIn token and verify it with `--check-auth`
- [ ] After the trial, set `LINKEDIN_PUBLISHING_ENABLED=true` in the Hermes `.env`: until then `--publish` refuses to run
- [x] Publishing hardening: escaping, UTF-8 output, approved-text only, auth check first, image readiness, retries, duplicate-post guard, `--json`
- [ ] First live publish: confirm the escaping and API version `202601` against LinkedIn (set `LINKEDIN_API_VERSION` if it was retired)
- [ ] Scheduled drafts with `hermes cron`, delivered to Telegram for approval
- [x] `requirements.txt` and an offline pytest suite
