# Spoken intro before the video answer

Date: 2026-12-23. Status: **approved by the owner, including all six clips**. Size: small change. Base: `origin/main` at `b7a23d9`.

## Intent

The owner wants to remove the silent wait before the talking-face answer. Today a learner with "Play answers automatically" on waits 5-6 s: text after about 1.5 s, speech about 4 s later. After this change they hear the instructor after about 1.5 s, and the intro runs straight into the answer.

## Approaches

1. **Silent face from the moment of sending.** Smallest change, but the wait to hear the instructor stays 5-6 s.
2. **Silent face, then a pre-made spoken intro. Picked by the owner.** Small change of pose possible at the cut; none was noticeable in the sample frames.
3. **As 2, with the live answer continuing from the intro's last frame.** No cut at all, but it changes the video worker. Can be added later.

The owner watched samples of 2 and chose long intros (about 4 s) built on "Let me walk through that with you at a high level", with variations.

## The lines

1. That's a skilled question. Let me walk through that with you at a high level, one piece at a time.
2. Got it. Let me walk through that with you at a high level.
3. I'm glad you asked that. Let me take you through it at a high level.
4. Okay, let's look at that together. I'll walk you through it at a high level.
5. Okay we can discuss this, let me walk through it with you at a high level.
6. Let's dig into that one. Here's the high-level version, we can get into the details after if you want.

The owner wrote lines 2-6 and approved line 1. They play in random order, and none repeats until all six have played. The browser remembers its place, so moving to another part doesn't restart the rotation. Clips of all six exist, 3.1-4.6 s each.

## What learners get

- **On sending:** the silent face appears at once, above the usual dots, if video is available. If the reply has no video (off-topic, an error, video busy), the face goes away and the text shows as today.
- **When the reply arrives with a video on its way, and auto-play is on:** an intro plays while the text appears. A clip shorter than 4 s starts late enough to end 4 s after the reply, when the answer is usually ready, so any leftover silence comes before the intro and not after it. For line 2 that is about 1 s. An off-topic question never gets an intro.
- **Then the answer:** it starts when the intro ends. If it isn't ready, the silent face shows until it is. If it is ready early, it waits, so the intro is never cut off mid-word. For line 6, the longest, that wait is usually about half a second.
- **Stop, a new question, the mic or closing the panel** ends the intro at once. Stop also cancels auto-play for that answer.
- **Auto-play off (the default, unchanged):** no intro and no sound until Listen is pressed.
- The caption "AI-generated video of the instructor" stays on screen during the intro.

## How it works

- **Clips:** made in advance with the live voice, face model and encoder settings, 3.1-4.6 s each. Several takes per line; the speech recognizer checks the words. **The owner has approved all six.**
- **Ask service:** keeps the clips in its private data folder, never in git or the public site folder. It serves them through the existing `/video` route, to the same invites as the silent loop, and `/me` says how many there are. With no clips there, the intro is skipped; that is also the off switch.
- **Widget:** loads the silent loop, then one intro ahead of time (about 400 KB). A clip that hasn't loaded or won't play is skipped.
- **Unchanged:** the video worker, the relay and the voice service.

## Two fixes included

- **Fast first question:** a question sent before the silent loop has loaded gets no video at all. The widget will ask for video anyway and show the face once the loop arrives.
- **Play log:** automatic video plays are never recorded in the question log. They will be.

## Known limits

- About 1 in 40 spoken answers fails a wording check after the intro has started. The learner hears the intro and gets the text only.
- When several people ask at once, the silent face fills a longer gap after the intro.

## Non-goals

Turning auto-play on by default; intros for voice-only answers or Listen clicks; lines that change with the question.

## Done when

- On the live site, five questions asked one at a time in Chrome with auto-play on: in at least four, speech starts within 3 s of sending and the gap between intro and answer is under 1 s.
- Owner check in Chrome and Safari.
- The existing test suites pass, with new tests for each behaviour above.

Release: about 2 s of ask-service restart, plus a new widget version. Rollback: remove the clips, or restore the previous container and widget.
