# LinkedIn companion images

Use this when the image decision for a draft is yes, or when the user asks for an image.

Images are rendered by `generate_image.py`: offline, 1200x627, hand-drawn look (paper texture, handwriting fonts, wobbly lines). Each draft id gets its own hand, so images vary between posts.

## Steps

1. **Pick the style** that matches what the reader should see, and skim the existing `drafts/draft_*.json` specs first so the new style differs from recent posts:
   - `flow`: a process, 2 to 5 `points`, optional `highlight` (index) and `caption`.
   - `compare`: before/after or A versus B; `left` and `right`, each a `label` plus 1 to 4 `points`. Negative state on the left, positive on the right — the renderer fixes those cues by position.
   - `sticky`: 2 to 4 separate ideas as `points`; make each card self-contained, keeping its label and descriptor together because adjacent cards may not read as a group.
   - `notebook`: a short list of 2 to 4 takeaways as `points`, optional `highlight`.
   - `quote`: one line worth remembering as `quote`, optional small line as `caption`.
   Vary the style across recent posts.

2. **Write the spec** to `drafts/draft_<id>.json`. Use a short `title` (70 characters or fewer) and a few words per item, taken from the draft without adding claims or numbers it does not make. Optional: `"highlight": <index>` marks one point or step with a marker stroke; `caption` adds a small line (flow, quote).

   ```json
   {"style": "flow", "title": "How a failed queue item should move",
    "points": ["Fail", "Classify the error", "Back off and retry", "Hand to a person"],
    "highlight": 1}
   ```

   The `style` field tells the renderer which keys to read: `points` for `flow`, `sticky` and `notebook`; `left` and `right` for `compare`; `quote` for `quote`. A key that does not fit that style is not drawn, so keep each spec to its own keys.

3. **Render:** `generate_image.py --draft-id <id> --spec drafts/draft_<id>.json`. It prints `{"ok": true, "path": ...}` or `{"ok": false, "error": ...}`; on an error, fix the spec and re-run. Add `--seed <n>` for a different look of the same spec. Use the exact path the user gives instead, via `--output <path>`, when they give one.

4. **Inspect** the PNG before sending: text legible on a phone, nothing clipped, and the visual meaning matches the post. Check that icons, colors, and labels agree; for `compare`, put the negative state on the left (red X) and the positive state on the right (green check), swapping spec sides when needed because the renderer fixes those cues by position. Inspect with `vision_analyze` only. If it fails, stop inspecting: use no other tool (OCR, extra scripts), rely on the `ok` result from `generate_image.py`, send the review, and add "(image not checked)" to the Image line. The renderer already enforces size, fonts and item limits.

5. **Deliver** the full post text and the image together in Telegram, using the `MEDIA:` attachment directive with the absolute PNG path written as a Windows drive path with forward slashes, starting at the drive letter: `MEDIA:C:/Projects/linkedin-agent/drafts/draft_<id>.png`. A leading slash (`/C:/...`) or a Git Bash path (`/c/...`) does not resolve on Windows, and the image is silently dropped. In a scheduled (cron) run, put the `MEDIA:` line at the end of the final response. Report the exact error if delivery fails; claim success only after a success signal.

Rendering writes to a temporary file and then replaces the target, so a failed render never destroys an existing image.
