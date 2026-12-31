---
name: linkedin-publisher
description: LinkedIn drafts and their Telegram review. Use when the user asks for a post or draft; names a draft by number ("review 18", "rework 17", "draft 13"); answers a review with 1, 2 or 3, or approve, reject or edit, with or without a row ID; says "reject all pending"; or asks to propose, add, pause or resume content pillars.
---

# LinkedIn publisher

Run LinkedIn project commands with the configured Python environment from the project root. Read the project root, interpreter, and credentials-file location from MEMORY.md; never print secrets. Parse each `workflow.py` result, stop on errors, and report the returned error text.

Do every database action with one plain `workflow.py` subcommand (`workflow.py --help` lists them; `show <id>` reads a row). An inline script (`python -c`, a loop over subprocesses) makes Hermes stop and ask the user to approve it, and the request expires if they miss the card. When no subcommand fits, tell the user instead of scripting around it.

## Drafting a post

1. **Load context.** Run `workflow.py context`. It returns the active pillars, recent posts (topic, whether each used a list or ended with a question, whether it had an image), `image_stats`, and `voice_guide`. Read `voice_guide` in full; it is the source of truth for voice, emoji, post shapes and the image decision. Done when you have picked a pillar and a topic whose theme differs from every post in `recent_posts` and from drafts proposed earlier in this chat. Compare themes, not wording: "A retry count is not a recovery strategy" and "An agent needs a tool-call budget" share the retry theme, so pick another.

   If the user names a numbered draft (for example, "draft 13"), check whether that row already exists before creating anything. If it exists, retrieve its saved text, status, and image path and present the existing draft rather than inserting a duplicate; ask whether the user means a new draft if the requested number is already occupied. Always report the ID returned by `create-draft`; never predict the next ID because another process may create rows concurrently.

2. **Write the draft** as a practitioner, in English, following `voice_guide`: 2 to 3 emoji that differ from the last post's `emoji_used` (`emoji_names` in `context`), a shape that differs from the last two posts, an audience question as the last body line when the last two posts ended on a statement (`ends_with_question` in `context`), ending with the exact closing line `This post is generated and posted by agent.` on its own line.

3. **Humanize.** Apply the `humanizer` skill to the draft, keeping the facts, the emoji and the closing line.

4. **Check.** Save the text as UTF-8 to `drafts/draft_work.txt` (git-ignored; overwrite it each time) and run `workflow.py check-draft --text-file <file>`. Revise and re-check until `quality.passed` is true and you have addressed each warning or can say why it does not apply. Done when the check passes.

5. **Save.** Run `workflow.py create-draft --topic "<topic>" --pillar-id <id> --text-file <file>`. It re-runs the check and refuses a failing draft. Record the returned `post.id`. Do this for every draft sent for review, including a "dry-run" (dry-run means no publishing); skip it only when the user says read-only or do not write to the database.

6. **Decide on an image** with the rubric in `voice_guide`. An explicit user request for an image overrides a text-only rubric decision: render and attach one. For yes, follow `references/companion-images.md` to render `drafts/draft_<id>.png`. Write the decision as one line: `Image: yes, <reason>` or `Image: no, <reason>`.

7. **Send for review** to the user's Telegram chat as one clean message in this layout, with the PNG attached when there is one:

   ```
   📝 Draft <id> · <topic>
   Image: <yes or no, and why, e.g. "no, opinion post">
   ━━━━━━━━━━━━━━━━

   <the full draft text exactly as saved, as plain text>

   ━━━━━━━━━━━━━━━━
   Reply: 1 Approve · 2 Reject · 3 Edit · draft <id>
   ❓ For you: <one question asking for a real first-person moment; only when the draft has none>
   ```

   The two separator lines fence the post: everything between them is the LinkedIn post, everything outside is for the user. Copy the separator exactly as shown: 16 × `━`, no more, so it fits on one phone line. A question to the audience is part of the post and stays inside the separators; only the `❓ For you:` line asks the user something. The draft is plain message text so it reads like the LinkedIn post: no code block, no quote block, no added bold or italics. Leave out validation details unless a warning needs the user's input. Send it as your reply, with the `MEDIA:` line last, so Telegram shows the draft first and the image right after it. In a live chat the review message is your whole reply; add nothing before or after it. If delivery fails, report the exact error, leave the row pending, and say review delivery is still undone.

## Review actions: 1 Approve, 2 Reject, 3 Edit

Every review message offers the same three actions for one named draft, through its reply line; the user answers by typing. Review messages carry no buttons: the `clarify` tool is for questions, never for review actions.

- **"review N"**: run `workflow.py show N` and check `status` before resending. A review message is only valid for a `pending` row: if it is still `pending`, resend it exactly as saved, in the step 7 layout: the saved text, and the image only when `image_exists` is true. `image_path` is where an image would go and is present for every row, so it does not mean the draft has one. A resend changes nothing: no new image decision, no rendering, no text edits; changes come through "3 Edit". Before sending, run `workflow.py check-draft --post-id N --text-file <file with the saved text>` and add the `❓ For you:` line when it warns that the draft has no first-person moment. Write the Image line from what exists ("Image: yes, attached" or "Image: no"). If it is `rejected` or `published`, it is terminal — do not resend an approval request, because `approve` and `update-draft` reject those statuses; tell the user the row's status and offer a fresh draft on a different topic (the exact topic is blocked as a duplicate) or a rework of the idea. Never send "1 Approve · 2 Reject · 3 Edit" for a row that cannot move.
- **Which draft.** A typed choice with a row ID (`2 17`) applies to that row. Scheduled drafts arrive from a separate session, so this chat's history does not show every draft sent: for a bare `1`, `2` or `3`, run `workflow.py context --no-guide` and look at the pending rows in `recent_posts`, unless the verdict lands inside a review message that names one draft, in which case that draft is the target. Act only when exactly one row is pending, and name it in the reply ("Rejected draft 17"). Otherwise ask which row ID, listing the pending ones. With zero pending rows there is nothing to act on: say so, ask which row or whether they want a fresh draft, and never send an action command for a `rejected` or `published` row.
- **The full pending list.** When the user asks which rows are pending or new (not for an action), `context`'s `recent_posts` is capped at the most recent ~15 rows and there is no list subcommand: also `show` every id outside that window, newest first. Ids are not contiguous — a gap returns `ok: false` with `No linkedin_posts row with id N`, not an empty row. Report what the sweep found and say that the recent window alone is not the full set.
- **1 Approve:** while the "Trial mode" section below exists, 1 Approve only notes the verdict: reply "Noted for the trial, draft <id> stays pending" and run no command. After "trial over", it is an explicit approval of that row ID under the approval gate.
- **2 Reject:** run `workflow.py reject <id>`. Ask for a reason in one line; it is optional.
- **3 Edit:** ask what to change, or for a real story to add, then follow "Revising a pending draft", and send the revised draft as a new review message with the actions again.

## Revising a pending draft

Write the new text to a file, run `workflow.py check-draft --post-id <id> --text-file <file>` until it passes, then `workflow.py update-draft <id> --text-file <file>` (add `--topic "<new topic>"` if the topic changed). Keep the voice and the closing line. If the image no longer matches, re-render it. Resend the draft for approval.

To replace one draft with a new one, save and verify the new draft first, then run `workflow.py reject <old id>` and delete only its image file. If the user's request to delete or replace is ambiguous, ask which draft they mean first. Published rows are never changed or deleted.

## Proposing a new pillar (on request only)

Propose pillars only when the user asks (for example "suggest new pillars"). A pillar is a theme with an angle; post topics are chosen inside it.

1. **Survey.** Run `workflow.py list-pillars` (all pillars, active and paused, plus `active` and `max_active`) and `workflow.py context --no-guide` for recent topics. Done when you know every existing pillar name and angle.
2. **Propose** 1 to 3 pillars in Telegram, numbered, each with: a name of at most 60 characters, an angle of 1 to 2 sentences in the style of the existing angles (at most 400 characters), one line on how it differs from the current pillars, and 2 example post topics. Make each one distinct from every existing pillar, paused ones included, and from the other proposals in the same message. Keep each within the user's practitioner background (RPA, automation, AI workflows), so every proposal is something they can write about from experience. If `active` equals `max_active`, say so and ask which pillar to pause first. Nothing is saved at this step. Done when the proposal message is delivered.
3. **Wait for the user's reply.** "add N" saves proposal N; "edit N: ..." means revise and propose again; "skip" means save nothing.
4. **Save** on "add N" only: run `workflow.py add-pillar --name "<name>" --angle "<angle>"` with the exact approved wording, and reply with the new pillar id. If it fails, report the exact `error`. A `DuplicatePillarError` means the name is too close to an existing pillar; propose a different name rather than passing `--allow-similar`, unless the user confirms the overlap is intended. A `PillarLimitError` means 6 pillars are active; ask which one to pause.

Pause a pillar with `workflow.py pause-pillar <id>` and bring one back with `workflow.py resume-pillar <id>`, each only on the user's explicit request. Pillars are paused, never deleted.

## Trial mode (active until the user says "trial over")

The user is reviewing one week of scheduled drafts before publishing goes live. While this section exists it overrides the approval gate below:

- "approve N", "good N" or similar: reply that the verdict is noted for the trial and the row stays pending. Run neither `workflow.py approve` nor `post_to_linkedin.py`.
- "reject N" (with or without a reason): reject it as the approval gate below describes (one row, several, or all pending) and repeat the reason back so it can shape later drafts.
- A real story or example for draft N: revise it with "Revising a pending draft" and resend it.
- "trial over": reply that publishing will use the approval gate from the next approval on, and remind the user that they must set the LinkedIn token and `LINKEDIN_PUBLISHING_ENABLED=true` in the Hermes env file first.

## Approval gate (strict)

- Publishing waits for the user's explicit approval of a specific row ID in Telegram ("approve N", or 1/Approve on a draft's review actions).
- On approval: run `workflow.py approve <id>`, then `post_to_linkedin.py --post-id <id> --publish --json`. It verifies the token, uploads `drafts/draft_<id>.png` when that file exists, publishes, and marks the row published. On `"ok": true`, send the user the `post_url`. On `"ok": false`, report the exact `error` and run nothing else. A `PublishingLocked` error means the user has not switched publishing on: say "Publishing is locked; draft <id> stays approved until you turn it on", never offer to retry, and never edit the env file; the message says what to do (for example replace the token, or run `--sync-db` when LinkedIn accepted the post but the database update failed). Never re-run `--publish` for a row after a failure that says the post was already sent.
- On rejection, run `workflow.py reject <id>` only when the user has identified the row. If the user says only "reject" or the target is otherwise ambiguous, ask for the row ID; never infer which pending draft to reject.
  - Several rows in one command: `workflow.py reject 5 7 8`.
  - "reject all pending" (the user's words): `workflow.py reject --all-pending`. Use this built-in command instead of enumerating IDs from `context`, whose post list is recent-limited and can omit older pending rows. If the user also wants a fresh draft, create it only after the command returns `ok: true` with `failed: []`; otherwise report the failures and pause.
  - A bulk result lists `rejected` and `failed` IDs; report both. `"ok": false` means at least one row failed; the others were still rejected.
- Run `post_to_linkedin.py` with `--publish` only after that explicit approval; without `--publish` it is a harmless dry run.
- In replies, name files by their file name (`draft_20.png`), never by a full local path.
