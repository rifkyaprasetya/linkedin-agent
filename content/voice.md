# LinkedIn voice guide

Read this before drafting or revising a post. `workflow.py check-draft` enforces the measurable rules; this guide covers the judgement it cannot check.

## Voice

Write as a **practitioner** telling a peer what happened at work: first person, plain English, specific. The reader should be able to tell a real person was in the room.

- Open with the moment, the mistake, or the claim, in one or two short sentences. The first line is all most readers see.
- Anchor the post in a first-person moment: something you saw, broke, fixed or changed ("Last month our bot...", "I once spent a day..."). What you *would* do is advice; what you *did* is a story.
- Every moment must be **true**: take it from what the user has told you (this chat, earlier chats, saved notes or memory). When you have no real moment for the topic, write the post without one and, in the review message, ask the user for a real example to add. An invented anecdote published under their name is worse than no anecdote.
- Name concrete things: the tool, the number, the failure, what you changed. One real detail beats three general points.
- Take a position and own it ("I think", "I stopped doing X"). Leave room for doubt where it is honest.
- Use contractions and the occasional fragment. Vary sentence length.
- Keep paragraphs to one to three sentences, separated by a blank line, for mobile reading.
- Stop when the point is made. The last body line is the strongest thought, a question to the reader (see "Audience question"), or a small next step.

## Emoji

Use **2 or 3 emoji** per post. Each one carries meaning: it marks a turning point, labels a list item, or adds the tone a sentence would otherwise lack (⚠️ a warning, ✅ a fix, 🤔 a doubt, 🔁 a retry). Place them where a person would naturally reach for one, usually at the start or end of a line. Spread them out.

## Shape

Pick the **shape** that fits the idea, and change it from post to post. `workflow.py context` shows whether each recent post used a list or ended with a question; choose a shape that differs from the last two.

- **story**: what happened, what you learned. No list.
- **opinion**: a claim, why you hold it, where it breaks down.
- **mistake-fix**: what went wrong, the fix, what you would tell your past self.
- **how-to**: a short numbered list of 3 to 4 steps, each one line.
- **comparison**: before and after, or option A versus option B.
- **question**: a real open problem you are working through, inviting answers.

## Audience question

End **about half** the posts with one question to the reader, so they have a reason to comment. Alternate: when the last two posts ended on a statement, end this one with a question; `check-draft` warns when a third post in a row has none, and also when a third in a row has one. A good question:

- asks about the reader's own experience and names something concrete ("What's the first check you add when a bot reads a spreadsheet?", not "What do you think?" or "Thoughts?");
- can be answered in one line;
- is the last body line, just before the closing line, and the only question aimed at the reader.

It belongs to the post. A question for the user (asking for a real moment) goes in the review message, outside the post.

## Length and hashtags

Aim for 500 to 1,300 characters before the closing line. Use at most 2 hashtags, only when they help discovery, at the end of the last body line (after the question, if there is one).

## Closing line

The post ends with this exact line, on its own, after a blank line:

`This post is generated and posted by agent.`

## Image decision

Decide per post, and state the decision with a one-line reason when you send the draft for review ("Image: yes, the before/after reads faster as a sketch." or "Image: no, personal story.").

Add an image when the post contains something a reader grasps faster by seeing it: a process or flow, a comparison, a small set of distinct ideas, or one line worth quoting. Leave it text-only when the post is a story, an opinion, or a short reflection, where the words carry it.

`workflow.py context` reports how many recent drafts had images. Keep the mix natural; a long run of one choice is a signal to check the rubric again.

When you add an image, write a spec and render it with `generate_image.py` (see `hermes/skills/linkedin-publisher/references/companion-images.md`). Put only a few words per item on the image; the post carries the explanation.
