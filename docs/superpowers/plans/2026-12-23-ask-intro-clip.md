# Spoken Intro Before the Video Answer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** With auto-play on, a learner hears the instructor about 1.5-2.5 s after asking: the silent face shows at send, a pre-made intro plays when the reply arrives, and the video answer follows it.

**Architecture:** The ask service reads numbered clips from its private data folder at start and serves them through the existing `/video` route. The widget keeps one clip loaded ahead, plays it in a third `<video>` stacked between the idle and talking ones, and holds the answer until the clip ends. The clip's state lives on the current video answer (`v`), so everything that ends an answer also ends its intro.

**Tech Stack:** Python 3.12 and Flask (service), plain browser JavaScript (widget), pytest, vitest + jsdom, Playwright (Chromium).

**Spec:** `docs/superpowers/specs/2026-12-23-ask-intro-clip-design.md`

## Global Constraints

- Work only in `/Users/reubenpatterson/LLM_Presentation/.worktrees/ask-intro-clip` (branch `ask-intro-clip`), called `$W` below. Start every shell command block with `W=/Users/reubenpatterson/LLM_Presentation/.worktrees/ask-intro-clip`.
- The intro clips hold the owner's face and voice. Never copy them into this worktree, never commit them, never use them in a test.
- Do not change `ask-video/`, the voice service, `architect/ask_relay.py`, `flow-through.js` or any part's `index.html`.
- No new setting. No clips in the folder means no intro; that is the off switch.
- Exact values: clip folder `<data_dir>/video/intro/`, files `1.mp4` to `N.mp4`, at most 1,048,576 bytes each (`IDLE_MAX`); route `/video?intro=<n>`; `/me` field `intros`; element `data-ask="face-intro"`; storage key `askIntroQueue`; `introEndMs: 4000`, `introLoadMs: 1000`, `introGraceMs: 1000`; fades stay 150 ms.
- In `widget.js`, `setIntro`, `introText`, `$('intro')`, `TEXT.intro` and `TEXT.videoIntro` are the panel's opening **sentence**. They are unrelated to this feature; leave them alone.
- Commit by explicit path, never `git add -A`. No push, no publish, no `git stash`. Do not commit `node_modules/`, `dist/` or lockfiles. End each commit message with `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.
- If a result differs from "Expected", stop and report. Do not weaken a test.

## What is wrong with video starts today (Task 2)

Reproduced in Chrome with a real H.264 stream. `play()` on an empty MediaSource always queues a `waiting` event. The widget's `waiting` handler treats that first event as a stall and pauses the element. Three things follow:

1. The pause rejects the first `play()` promise with `AbortError`. The restart goes through `playQuiet`, so `autoPlayed()` never runs and `p=2` is never sent.
2. Play and pause then repeat until a frame is decoded (78 `play()` calls in one start).
3. If the whole answer is already rendered when it starts, the handler takes its "everything appended and done" branch: a false `media_error`, and the learner gets audio only. It happened in 3 of 3 runs. Holding the answer until an intro ends would make this common, so Task 2 must land before Task 5.

The cure for all three is to ignore `waiting` until the element has fired `playing` once for the current MediaSource. The original promise then resolves.

## How the intro is allowed to play with sound in Safari

WebKit lifts its autoplay restrictions from an element when `play()` is called on it inside a user gesture. `HTMLMediaElement::play()` does this before it looks for a source, and the lift stays when `src` changes later. So the intro element is primed **with no source**: in each gesture, `play()` then `pause()`. An empty element cannot make a sound. The clip is held as a blob URL and only set as `src` when the reply arrives. A used clip stays in the element (so its last frame can fade) and is removed at the start of the next priming. The `talk` element already works this way.

Playwright's WebKit does not enforce the gesture rule, so no automated test can prove this part. The owner's Safari check at release does.

## Review Focus

Each is covered by a test in the task named.

1. The whole answer is already rendered when the intro ends, or when Listen is clicked: it plays as video, not as an audio fallback (Task 2).
2. The learner presses Stop during the intro, before the speech is ready: nothing starts later, and Listen is offered (Task 5).
3. A clip is refused, broken, has no usable length or never ends: the answer still starts (Task 5).
4. The learner closes the panel while waiting, then reopens it: no leftover face and no sound (Task 5).
5. Browser storage is blocked, full or holds junk: the rotation still works for the page (Task 4).

## File map

| File | Change |
| --- | --- |
| `ask-instructor/ask_service/video.py` | Load and hand out the clips |
| `ask-instructor/ask_service/app.py` | `intros` in `/me`; `/video?intro=<n>` |
| `ask-instructor/README.md` | One data-folder line, one `/me` phrase |
| `ask-instructor/tests/test_video.py`, `test_app.py` | Service tests |
| `deploy-landing/ask-instructor/widget.js` | All widget changes |
| `deploy-landing/ask-instructor/widget.test.js` | Unit tests |
| `deploy-landing/tests/e2e/ask-widget.spec.js` | Browser tests and fakes |

## Running the tests here

| Suite | Command, from `$W/deploy-landing` unless noted | Port | Today |
| --- | --- | --- | --- |
| Service | from `$W/ask-instructor`: `python3 -m pytest -q` (about 1 min) | none | 721 passed, 3 skipped |
| Unit | `npx vitest run` | none | 145 passed |
| Widget | `npm run test:e2e` (about 4 min; run in the background or with a 600000 ms timeout) | 8765 | 125 passed |
| Part 4, Part 5, Parts 1-3 | `npm run test:part4`, `test:part5`, `test:decks` | 8766, 8767, 8768 | 9, 8, 24 passed |

`test:e2e` **reuses** any server already on 8765, which may serve another session's tree. Before each widget run:

```bash
for pid in $(lsof -nP -iTCP:8765 -sTCP:LISTEN -t); do lsof -a -p $pid -d cwd -Fn | grep ^n; done
```

Expected: nothing, or exactly `n$W/deploy-landing`. On any other path, stop and report. Never kill a process you did not start, never run two widget runs at once, and do not edit `widget.js` during a run. The other three suites refuse to start if their port is taken; report that too.

---

### Task 1: The service serves the clips

**Files:**
- Modify: `ask-instructor/ask_service/video.py` (`VideoService.__init__`, after `idle_for` ~415, `build_video` ~452)
- Modify: `ask-instructor/ask_service/app.py` (`me()` ~125, `video()` ~375)
- Modify: `ask-instructor/README.md`
- Test: `ask-instructor/tests/test_video.py`, `ask-instructor/tests/test_app.py`

**Interfaces:**
- Produces: `load_intros(folder: Path) -> list[bytes]`; `VideoService.intros: list[bytes]` (empty until `build_video` sets it); `VideoService.intro_count(invite) -> int`; `VideoService.intro_for(invite, n: int) -> bytes | None`; `/me` field `"intros": int`, always present; `GET /video?intro=<n>`.

- [ ] **Step 1: Snapshot**

```bash
cd $W && mkdir -p .claude/snapshots
tar czf .claude/snapshots/pre-ask-intro-clip.tgz --exclude=node_modules --exclude=dist --exclude=.git --exclude=.claude .
git status --short
```

Expected: no changed tracked file.

- [ ] **Step 2: Write the failing tests**

In `test_app.py`:
- Add `"intros": 0` to the three exact `/me` dicts (`test_me`, `test_me_packless`, `test_phase2_unchanged_when_video_off`).
- `FakeVideo` gains a constructor argument `intros=0` and:

```python
    def intro_count(self, inv): self._maybe("intro_count"); return self.intros
    def intro_for(self, inv, n): self.calls.append(("intro", inv.name, n)); return b"INTRO" if inv.name == "Ana" and n <= self.intros else None
```

- Add `test_me_intros(deps, caplog)`: `intros` is 6 for `FakeVideo(intros=6)`, 6 for `FakeVideo(intros=6, avail=False)`, 0 for `FakeVideo()`. With `FakeVideo(intros=6, raising=("intro_count",))`, `(j["video"], j["intros"]) == (True, 0)` and `"secret"` is not logged.
- Add `test_video_intro_route(deps)` with `FakeVideo(intros=6)`:

| Request | Expected |
| --- | --- |
| `/video?intro=6` as Ana | 200, `video/mp4`, `b"INTRO"`, `Cache-Control: no-store`; `calls == [("intro", "Ana", 6)]` |
| no `X-Ask-Key` | 401 |
| `intro=7`; owner invite; unknown invite; `deps.video = None` | 404 `{"error": "gone"}` |
| `intro=` each of `0`, `01`, `-1`, `+1`, `1.0`, `100`, `x`, empty, `1%0A`, `%D9%A1`, `../1` | 404 `{"error": "gone"}`, and `intro_for` never called |
| `intro=x&id=<VID>` | 404 (a bad `intro` never falls through to the status route) |

In `test_video.py`, before `# ---- worker client ----`:
- `test_load_intros_consecutive_from_one(tmp_path, caplog)`: a missing folder gives `[]`. `1.mp4`, `2.mp4`, `4.mp4` and `notes.txt` give clips 1 and 2 only. Adding a `3.mp4` of exactly `V.IDLE_MAX` bytes gives 4 clips. Then a `3.mp4` of `IDLE_MAX + 1` bytes ends the list at 2; an empty `2.mp4` ends it at 1; `1.mp4` as a folder gives `[]`. Warnings, exactly: `intro clip 3.mp4 is empty or over 1048576 bytes`, `intro clip 2.mp4 is empty or over 1048576 bytes`, `intro clip 1.mp4 unreadable: IsADirectoryError`.
- `test_intros_follow_enabled_for()`: with `mk("owner")` and no clips, count 0 and clip `None`. With `s.intros = [b"one", b"two"]`, `cl.ok = False` and `vo.avail = False`: count is 2 for `OWN` and 0 for `ANA`; `intro_for(OWN, n)` for n in 0, 1, 2, 3, -1 is `None, b"one", b"two", None, None`; `intro_for(ANA, 1) is None`.
- In `test_build_video_refusals`, at the end: `svc.intros == []`; after writing `video/intro/1.mp4` with `b"one"`, `build_video(good, vo, db).intros == [b"one"]`.

- [ ] **Step 3: Run; they must fail**

Run: `cd $W/ask-instructor && python3 -m pytest -q tests/test_app.py tests/test_video.py`
Expected: failures naming `intros`, `intro_count` or `load_intros`.

- [ ] **Step 4: Implement**

- `load_intros`: count up from 1, reading at most `IDLE_MAX + 1` bytes per file. Stop silently at `FileNotFoundError`; stop with the warnings above on any other `OSError`, an empty file or one over `IDLE_MAX`. Log `intro clips loaded: %d` at info level. It never raises.
- `intro_count` returns `len(self.intros)` if `enabled_for(invite)`, else 0. It ignores worker health on purpose: a page loaded while the worker is briefly down must still learn the count.
- `intro_for` returns the clip for `1 <= n <= intro_count(invite)`, else `None`.
- `build_video` sets `service.intros = load_intros(settings.data_dir / "video" / "intro")` before it returns the service.
- `me()`: start with `intros = 0`; set it in the existing `try`, **after** the `video_ok` line, so a failure here cannot switch video off.
- `video()`: directly after the `idle` block, if `intro` is in the query, `re.fullmatch(r"[1-9][0-9]?", intro)` must match; serve the bytes as `video/mp4`, otherwise `_error("gone", 404)`.
- `README.md`, data folder list, after the `voice/cert.pem` line: ``- `video/intro/1.mp4`, `2.mp4`, ... - optional, read at start. Short spoken intros the widget plays before a video answer; numbered from 1 without gaps, at most 1 MiB each. Private media: never commit them.``
- `README.md`, `GET /me` line, after the `video_enabled` description: ``, and `intros` (always present; how many intro clips this invite can fetch from `GET /video?intro=<n>`, 0 when video is switched off for it)``.

- [ ] **Step 5: Run; all must pass**

Run the Step 3 command (167 passed), then `python3 -m pytest -q` (725 passed, 3 skipped).

- [ ] **Step 6: Commit** the five files: `ask service: serve the spoken intro clips`

---

### Task 2: A video start is not a stall

**Files:**
- Modify: `deploy-landing/ask-instructor/widget.js` (`getFace` ~988, `openMs` ~1050, `startVideo` ~1265)
- Test: `deploy-landing/tests/e2e/ask-widget.spec.js`

**Interfaces:**
- Produces: `cur.started: boolean` on the video state object; the test init script `strictTalk`, used after `fakeMse`.

- [ ] **Step 1: Install**

```bash
cd $W/deploy-landing && npm ci && git -C $W status --short
npx vitest run
```

Expected: no changed tracked file; 145 passed.

- [ ] **Step 2: Write the failing tests**

Today's fake `play()` always succeeds, which hid the bug. Add this after `fakeMse`:

```js
// Orders play(), 'waiting', pause() and 'playing' on the talking video as Chrome does; add after fakeMse.
const strictTalk = () => {
  const P = HTMLMediaElement.prototype
  const { play, pause } = P
  let pending = []
  let paused = true
  let began = false
  const talk = () => document.getElementById('llm-ask-host').shadowRoot.querySelector('[data-ask="face-talk"]')
  const settle = () => {
    if (paused || began || !window.__appends.length) return
    began = true
    pending.splice(0).forEach((p) => p.ok())
    talk().dispatchEvent(new Event('playing'))
  }
  P.play = function () {
    if (this.dataset.ask !== 'face-talk') return play.call(this)
    window.__plays.push('face-talk')
    paused = false
    began = false
    if (this.src) setTimeout(() => this.dispatchEvent(new Event('waiting')), 0)
    setTimeout(settle, 20)
    return new Promise((ok, no) => pending.push({ ok, no }))
  }
  P.pause = function () {
    pause.call(this)
    if (this.dataset.ask !== 'face-talk') return
    paused = true
    pending.splice(0).forEach((p) => p.no(new DOMException('interrupted', 'AbortError')))
  }
}
```

- `video: auto-start on plays at ready and sends p=2`: add `strictTalk` after `fakeMse`; change `toBeGreaterThanOrEqual(2)` on `talkCount` to `toBe(2)` (one priming, one start). This is the test that reproduces the missing `p=2`.
- New, for `how` in `auto`, `click`: ``video: a complete video starts once and is not a media error (${how})``. `fakeMse`, `strictTalk`, then `autoOnInit` (auto) or `audioSpy` (click); `vOpts()` with `video: [VREADY]`; ask, wait for the answer, click Listen in the click case. After one flag has arrived and 500 ms more: exactly one flag, ending `&p=2` (auto) or `&p=1` (click), and `startsOf` is 0.
- `video: waiting after everything is appended and done is a media error` and `video: after waiting, playback resumes only at 1.0 s buffered or when done`: fire `playing` just before `waiting`. A stall is only possible after a start.

- [ ] **Step 3: Run; three must fail** (port check first)

Run: `npx playwright test ask-widget --timeout 15000 -g "complete video|auto-start on plays at ready|waiting after everything|after waiting"`
Expected: 3 failed (the `p=2` test and both "complete video" tests), 2 passed.

- [ ] **Step 4: Implement**

- `cur.started` starts as `false` in `startVideo`; `openMs` sets it to `false`.
- New `playing` listener on `talk`: if `v` exists and `v.fs.name === 'playing'`, set `v.started = true`.
- The `waiting` listener returns early when `!cur.started`.

Nothing else changes; `tryVideoAuto`'s promise handler now resolves and sends `p=2`.

- [ ] **Step 5: Run; all must pass**

The Step 3 command: 5 passed. Then `npm run test:e2e`: 127 passed.

- [ ] **Step 6: Commit** both files: `ask widget: a video start is not a stall (fixes the play log and a false media error)`

---

### Task 3: Silent face at send, fast first question

**Files:**
- Modify: `deploy-landing/ask-instructor/widget.js` (`wantVideo` ~930, `loadIdle` ~949, `fade` and `attachFace` ~1011-1031 and `fade`'s callers, `ask()` ~1715)
- Test: `deploy-landing/tests/e2e/ask-widget.spec.js`

**Interfaces:**
- Produces: `showFace(name)` with `'idle' | 'talk'` (replaces `fade(on)`; Task 5 adds `'intro'`); `face.shown`; `attachFace(ai)`; `detachFace()`; `startIdle()`. `wantVideo()` no longer needs `idleUrl`.

- [ ] **Step 1: Write the failing tests**

In `mockApi`, the idle branch waits `o.idleDelay` ms first when it is set. In the tests, `assistant(page)` is the last `[data-role="assistant"]`, and "loop loaded" means `__blobUrls` has 1 entry.

| Test name | Setup | Assert |
| --- | --- | --- |
| `video: idle fetch failure still asks for video; the face shows only while the answer plays` (replaces `video: idle fetch failure means no face and no video field`) | `vOpts({ idle: 404 })` | payload `video` is `true`; face hidden; Listen: visible; Stop: hidden |
| `face at send: above the dots while waiting; stays for a video answer` | loop loaded, `answerDelay: 1200` | face visible while `rec.vstatus` is empty; the bubble's child classes are exactly `['aq-face', 'aq-dots']`; after the answer: face visible, no dots in the bubble |
| ``face at send: removed when the reply has ${name}`` for `no video` (`json(VANS)`) and `an error` (502) | loop loaded, `answerDelay: 700` | face visible, then count 0 once the input is enabled |
| `face at send: a second question moves the one face to the new bubble at once` | second answer delayed 1000 ms | while dots show, the new bubble's child classes are `['aq-face', 'aq-dots']`; one face in the panel |
| `fast first question: asked before the idle loop loads, it still gets video; the face appears with the loop` | `idleDelay: 1500`, `video: vpending()` | face hidden at first; payload `video` is `true`; then face visible and `__plays` contains `face-idle` |

- [ ] **Step 2: Run; six must fail** (port check first)

Run: `npx playwright test ask-widget --timeout 8000 -g "idle fetch failure|at send|fast first"`
Expected: 6 failed.

- [ ] **Step 3: Implement**

- `wantVideo()` returns `me.video === true && videoSupported(win)`. `primeIfAuto` and the request payload both use it, so an early first question is primed and asks for video.
- `showFace(name)` stores `face.shown`, gives the named element opacity 1 and the other 0, and sets `face.el.hidden = name === 'idle' && idleUrl === null` (no empty box while the loop is missing). Replace every `fade(true)` with `showFace('talk')` and `fade(false)` with `showFace('idle')`.
- `startIdle()` is today's second half of `attachFace`: set the `src` if `!idleSet`, then play, or pause at frame 0 for reduced motion. Also pause at frame 0 when `v` is in `fallback`, as today.
- `attachFace(ai)`: prepend only if the face is not already the bubble's first child, `showFace('idle')`, and `startIdle()` if `idleUrl !== null`.
- `detachFace()`: if there is a face, pause the idle video and remove `face.el`.
- `loadIdle` on success, if a face exists: `idleSet = false`; `startIdle()` if `face.el.isConnected`; `showFace(face.shown)`; `scrollDown()`.
- `ask()` at send, after `setBusy(true)`: `teardownVideo()` (moved here from the reply), add the bubble and dots, `attachFace(ai)` if `wantVideo()`, `scrollDown()`. For a spoken question this is when the transcript is in, which is when the dots appear today.
- `ask()` at the reply: on an error, `detachFace()` before setting the text. On success, remove only the dots element; `ai.textContent = ''` would take the face out. Before `if (sid && isOpen)`, call `detachFace()` unless `sid && isOpen && r.data.video === true && wantVideo()`.

- [ ] **Step 4: Run; all must pass**

The Step 2 command: 6 passed. `npm run test:e2e`: 132 passed. `npx vitest run`: 145 passed.

- [ ] **Step 5: Commit** both files: `ask widget: silent face at send; the first question no longer loses its video`

---

### Task 4: Rotation, start delay and clip request

**Files:**
- Modify: `deploy-landing/ask-instructor/widget.js` (`LIMITS`, `createApi`, after `autoplaySetting`)
- Test: `deploy-landing/ask-instructor/widget.test.js`

**Interfaces:**
- Produces, exported: `introDelay(clipMs, elapsedMs) -> ms`; `introRotation(storage, random = Math.random) -> { peek(count) -> n, played(n, count) }`; `LIMITS.introEndMs`, `introLoadMs`, `introGraceMs`. On the API object: `videoIntro(n)`, same result shape as `videoIdle()`.

- [ ] **Step 1: Write the failing tests**

- Extend the video limits test with the three values, and `status with p or fb, chunks, idle` with `videoIntro(3)`: URL `/api/ask/video?intro=3`, `ArrayBuffer` result, same headers as the rest.
- `introDelay`, five cases: `(3080, 0) -> 920`, `(3080, 100) -> 820`, `(4000, 0) -> 0`, `(4560, 0) -> 0`, `(3990, 500) -> 0`.
- `introRotation`, where `take` means `peek` then `played`:

| Test name | Assert |
| --- | --- |
| `plays all six before any repeats, in every round, and never the same clip twice in a row` | 200 fresh rotations, 18 takes each: every block of 6 holds 1-6; no two neighbours are equal |
| `peek does not use a clip up; a new page continues the round` | two peeks agree; 3 takes, then 3 on a new rotation with the same storage, together hold 1-6; the only key is `askIntroQueue` |
| `starts a new round when the count changes; one clip repeats` | after 2 takes at count 6, 3 takes at count 3 hold 1-3; count 1 gives 1, 1, 1 |
| `broken stored value %s starts a new round`, 8 cases | empty, `{`, `null`, `7`, `[]`, `{"count":6,"left":[9]}`, `{"count":6,"left":[1,1]}`, `{"count":6,"left":"x"}`: 6 takes hold 1-6 |
| `storage that %s: the round still works in this page`, 3 cases | throws on read and write; is `null`; reads `null` and throws on write: 6 takes hold 1-6 |

- [ ] **Step 2: Run; they must fail**

Run: `npx vitest run`
Expected: FAIL, `introDelay is not a function` and `introRotation is not a function`.

- [ ] **Step 3: Implement**

- `introDelay` is `Math.max(0, LIMITS.introEndMs - clipMs - elapsedMs)`.
- The stored value is `{"count": N, "left": [numbers still to play, in order], "last": last number played or null}`. A value is valid when `count` matches and `left` is an array of distinct integers from 1 to `count`.
- Read storage on every call, because another tab may have moved on. Fall back to an in-memory copy when storage throws or holds nothing. Every save updates both; a failed write is ignored.
- `peek`: if valid and `left` is not empty, return `left[0]`. Otherwise make a full Fisher-Yates shuffle; if it starts with `last` and `count > 1`, swap its first and last entries; save and return `left[0]`.
- `played`: remove `n` from `left`, set `last = n`, save. If the stored value is invalid, save an empty `left`.

- [ ] **Step 4: Run; all must pass**

`npx vitest run`: 164 passed.

- [ ] **Step 5: Commit** both files: `ask widget: intro rotation, start delay and clip request`

---

### Task 5: Play the intro and hold the answer

**Files:**
- Modify: `deploy-landing/ask-instructor/widget.js` (`primeIfAuto`, the video face section, `setIntro`'s checkbox handler, `ask()`, `ensureVoiceRow`)
- Test: `deploy-landing/tests/e2e/ask-widget.spec.js`

**Interfaces:**
- Consumes: `showFace`, `attachFace`, `detachFace` (Task 3); `introDelay`, `introRotation`, `api.videoIntro`, `LIMITS.intro*` (Task 4); `me.intros` (Task 1; missing on an older service and treated as 0).
- Produces: `introClip: null | { n, url }` (the one clip loaded ahead); `cur.intro: null | { clip, phase, at, timer }`.

**Clip states**

| `phase` | Entered when | Ends when |
| --- | --- | --- |
| `loading` | `startVideo` ends, a clip is loaded and `mayAuto(cur)`; `src` is set | `loadedmetadata` with a finite length above 0: `waiting`. Bad length, `error`, or 1000 ms: discard the clip |
| `waiting` | the length is known; timer of `introDelay(clipMs, ms since startIntro)` | the timer: `playing`, or drop if `mayAuto` is now false. If the answer can start first, drop the clip and start the answer |
| `playing` | `face.intro.play()` is called | `ended`, `error`, a rejected `play()`, or clip length + 1000 ms: finish, then start the answer |

A clip counts as played when `playing` begins, or when it is discarded as bad. A clip dropped in `loading` or `waiting` for any other reason stays loaded for the next question.

- [ ] **Step 1: Extend the fakes**

- `mockApi`: record `rec.intros` (numbers) for URLs matching `/[?&]intro=(\d+)$/`, before the `from`/`to` branch. Reply with the existing `WEBM` fixture as `video/mp4`, or 404 `{"error":"gone"}` when `o.noIntro` is set.
- `fakeMse`: `window.__introDur = 4`, and a `duration` getter that returns it for `face-intro` and the real value for everything else. `__fire(name, which = 'face-talk')` picks the element.
- Helpers: `IVID = { ...VID, intros: 6 }`. `iOpts(extra)` = `vOpts({ me: IVID, video: vpending(), ...extra })`. `introInit(page, extra)` = `fakeMse`, `autoOnInit`, then `extra`. `opacity(page, name)` reads the inline opacity. `fire(page, name)` fires on `face-intro`. `intoIntro(page, o)` = `start` with `iOpts(o)`, open the panel, wait until `__blobUrls` has 2 entries (loop and clip), ask, wait until `face-intro` has opacity `'1'`, return `rec`.

- [ ] **Step 2: Write the failing tests**

"Answer starts" means `__appends` becomes `[2000]`. "Two blobs" means waiting for the loop and the clip before asking.

| Test name | Setup | Assert |
| --- | --- | --- |
| `intro: one clip is fetched ahead only while auto-play is on` | `videoInit` (auto-play off) | no intro request; ticking the box makes exactly one |
| `intro: plays with Stop and the caption, the answer waits for its end, then plays and logs p=2` | `intoIntro` | idle opacity `'0'`, button `Stop`, caption visible. Release the video: no appends, intro still shown. Fire `ended`: answer starts, intro `'0'`, talk `'1'`, button `Stop`, one flag `&p=2`; a second, different clip number is fetched |
| `intro: ends before the video is ready: the silent face shows, then the answer starts` | `intoIntro`, fire `ended` | idle `'1'`, intro `'0'`; release: answer starts |
| `intro: a 3 s clip starts about 1 s after the reply` | `__introDur = 3`, two blobs; time from the first video status request | hidden at 600 ms; shown between 800 and 1700 ms |
| `intro: a video ready before the clip starts skips the clip and keeps it for next time` | `__introDur = 1`, `video: [VREADY]`, two blobs | answer starts; 3.5 s later intro `'0'`, talk `'1'`, one intro request, 6 numbers in `left` |
| `intro: video off during the clip: the audio answer waits for its end` | `intoIntro` with `vpending(VS('off', 0, true))`, release | after the next status and 400 ms: no audio, button `Stop`, intro shown. Fire `ended`: one audio start, `Stop` |
| `intro: the voice fails during the clip: it finishes, then no Listen button` | speech and video both turn `off` on release | after the text: intro shown, `Stop`. Fire `ended`: no `listen`, no `voice-label`, no audio |
| ``intro: Stop before the speech is ready also cancels the answer (${...} later)`` for `video ready` and `video off` | speech `pendingUntilRelease()` | click Stop: intro `'0'`, no `listen`. Release: button `Listen`, no audio, no appends |
| ``intro: ${how} stops it at once and the answer does not start`` for `mic`, `question`, `close`, `quiz`, `older answer` | `__introDur = 60`; answer 1 is `VANS` (click it to stop its audio), answer 2 is `VIDANS`, ids `'1'` and `'2'` repeated 32 times; intro shown and text done | `__pauses` has `face-intro`; intro `'0'` (not checked for `question`, where the face moves on). Release (not for `question`), 900 ms: no appends, no new audio, except one start for `older answer`. `quiz` dispatches `llm:slide-change` with id `s18` |
| `intro: the kill switch stops it at once` | `page.clock.install()`, `__introDur = 60`, second `/me` has video, `video_enabled` and `intros` off; `meTick(page, rec, 2)` | no face, button `Listen`, no audio, one intro request in total |
| `intro: a clip that never ends lets the answer start 1 s after its length` | `intoIntro`, release, no `ended` | answer starts within 7 s |
| `intro: an error during the clip lets the answer start at once` | `intoIntro`, release, chunks fetched, fire `error` | answer starts within 1 s |
| `intro: a clip without a usable length is skipped and replaced` | `__introDur = Infinity` | intro stays `'0'`; a second, different number is fetched; release: answer starts |
| `intro: a refused play never blocks the answer` | `play()` on `face-intro` rejects with `NotAllowedError` | intro `'0'`; a second clip is fetched; release: answer starts |
| ``intro: none when ${name}; the answer still plays`` for `the reply has no video` (`answer: VANS`), `the server has no clips` (`intros: 0`), `the server is older` (`me: VID`), `the clip is gone` (`noIntro: true`) | ask, wait for the text and 500 ms | intro `'0'` or no such element; release: exactly one of audio start or append |
| `intro: every gesture primes the empty element; a used clip is taken out first` | record `hasAttribute('src')` at each `face-intro` `play()` made inside a `keydown`; one full intro, then a second question | `[false, false]` |
| `intro: reduced motion still plays it` | `reducedMotion: 'reduce'`, `intoIntro` | `__plays` has `face-intro` and not `face-idle` |
| `intro: auto-play switched off during the clip: the clip ends and the answer waits for Listen` | `intoIntro`, release, untick the box, fire `ended` | button `Listen`; no appends, no audio |
| `face at send: panel closed before the reply: no face, intro or sound after reopening` | `answerDelay: 900`, `[VREADY]`; close while waiting, reopen after 1300 ms | no face, no audio, no video status request |

- [ ] **Step 3: Run; they must fail** (port check first)

Run: `npx playwright test ask-widget --timeout 8000 -g "intro: |at send: panel"`
Expected: 23 failed, 4 passed (the four "none when" tests, which guard Steps 4 and 5).

- [ ] **Step 4: Element, loading and priming**

- `getFace`: create `intro` like `talk` (label, `playsinline`, `disableRemotePlayback`, opacity 0), with `data-ask="face-intro"` and `preload = 'auto'`; not muted, no loop. Order in the box: `idle, intro, talk`. Listeners: `loadedmetadata` to `armIntro()`; `ended` and `error` to `finishIntro(v)`. `showFace` now also accepts `'intro'`.
- `primeIfAuto`, inside `if (wantVideo())`: if `intro` has a `src` attribute, remove it and call `intro.load()`. Then `playQuiet(el); el.pause()` for `intro` and `talk`.
- `async loadIntro()`: return if a request is running, `introClip` is set, `!videoOn`, `!videoSupported(win)`, `!auto.get()`, or `!(me.intros > 0)`. Fetch `n = rotation.peek(me.intros)`. A non-empty body becomes `introClip = { n, url }` (blob URL, `video/mp4`). `r.error === 'gone'` calls `rotation.played(n, me.intros)`, so a removed clip cannot block the rotation. Other failures leave it queued. No retry loop.
- Call `loadIntro()` after a successful `loadIdle`, when the auto-play box changes, in `ask()` right after `teardownVideo()`, and after a clip is used up.

- [ ] **Step 5: Playback**

- Split `autoOk`. `mayAuto(cur)` is today's condition without the `e.status.state === 'ready'` part. `autoOk(cur)` is `!introPlaying(cur) && cur.entry.status.state === 'ready' && mayAuto(cur)`. Both starts of an answer already go through `autoOk`, so this one line holds them.
- `introPlaying(cur)`: true only in phase `playing`.
- `startIntro(cur)`: called last in `startVideo`. `armIntro()` and `playIntro(cur, ms)` follow the state table. When `playing` begins: record the clip as played, set `introClip = null`, `ensureVoiceRow(cur.ai, cur.entry).setText(TEXT.stop)`, `showFace('intro')`, `play()`. A late rejection acts only if `cur.intro` is still the same object.
- `dropIntro(cur, bad)`: ends any phase without starting the answer; does nothing if there is no intro. Clear `cur.intro` first (so late events are ignored), then the timer, then pause. If the clip was playing: `showFace('idle')`, and the button goes back to `Listen` if the speech is `ready`; otherwise call `dropVoiceRow(cur.ai)`. A used-up or `bad` clip gets its blob URL revoked and `loadIntro()` called. Leave the element's `src` in place so the last frame can fade.
- `finishIntro(cur)`: if `v === cur` and it has an intro: `dropIntro(cur, true)`, then `fallbackAuto(cur)` when `cur.fs.name === 'fallback'`, else `tryVideoAuto(cur)`.
- `fallbackAuto(cur)`: if `autoOk(cur)`, set `cur.how = 'auto'` and play the audio. This is the code now at the end of `enter`'s `fallback` branch; use it there too.
- `dropVoiceRow(ai)`: delete the `voiceUi` entry, remove the `listen` and `voice-label` elements, and remove the `.aq-thumbs` box if it is then empty.

Call sites:

| Where | Change |
| --- | --- |
| `tryVideoAuto`, once its checks pass | `dropIntro(cur)` |
| `enter`, `fallback` | while a clip is playing, leave the face and the button alone; otherwise `dropIntro(cur)`, then as today |
| `teardownVideo`, before `v = null` | `dropIntro(cur)` |
| `videoListen`, after its stop branch | `dropIntro(cur)` |
| `stopAll` | `userStopped = true` also when `introPlaying(v)`; then `dropIntro(v)`. A clip that has not started does not set it |
| Listen button | first check: same entry and `introPlaying(v)` calls `stopAll()`. The last branch becomes `stopAll()` then `player.play(...)`, so an older answer's Listen also ends the intro |
| `onReady`, when `v.entry === entry` | `maybeListen()`; then in `fallback` call `fallbackAuto(v)`, otherwise `startDeadline(v)` and `tryVideoAuto(v)`; return. Before this, the fallback path ignored `userStopped` |

New question, mic, close, quiz slide and kill switch all reach `stopAll` or `teardownVideo` already; add nothing for them.

- [ ] **Step 6: Run; all must pass**

The Step 3 command without `--timeout 8000`: 27 passed. `npm run test:e2e`: 159 passed. `npx vitest run`: 164 passed.

- [ ] **Step 7: Commit** both files: `ask widget: spoken intro before the video answer`

---

### Task 6: Full check on the final commit

No file changes.

- [ ] **Step 1: Install and build the five parts**

```bash
cd $W
for d in presentation working-with-llms module4 testing-with-llms; do (cd $d && npm ci && npm run build) || break; done
(cd context-and-sessions && npm install --no-save && npm run build)
```

Expected: five builds succeed. `context-and-sessions` needs `npm install --no-save`: `npm ci` refuses its lockfile.

- [ ] **Step 2: Run every suite** (port check first)

| Command | Expected |
| --- | --- |
| `python3 -m pytest -q`, from `$W/ask-instructor` | 725 passed, 3 skipped |
| `npx vitest run` | 164 passed |
| `npm run test:e2e` | 159 passed |
| `npm run test:part4` | 9 passed |
| `npm run test:part5` | 8 passed |
| `npm run test:decks` | 24 passed |

- [ ] **Step 3: Check the scope**

```bash
cd $W && git status --short
git diff --stat b7a23d9 -- ask-video architect deploy-landing/flow-through.js '*index.html' '*package-lock.json'
git diff --name-only b7a23d9 | grep -E '\.(mp4|wav|webm|jpg|png)$'
```

Expected: no changed tracked file; the last two commands print nothing.

---

## Known limits (report, do not fix)

- A page that is already open when the clips are removed can still play the one clip it holds.
- The 5.5 s video deadline still counts from speech ready, also while an intro plays.
- Two tabs open at once can play the same clip.
- As today, the box can be empty for a moment between the fade and the answer's first frame. The owner should look for this at the cut.

## Release (owner-gated)

Not a task for the implementer. Only after the owner says publish, and after the Opus review of the whole branch.

1. Back up the published `ask-instructor/` folder on the course host. Keep the running ask container, renamed, for rollback.
2. Copy the six approved clips into `<data>/video/intro/` on the ask host as `1.mp4` to `6.mp4`, readable by the container. Compare checksums with the approved files.
3. Publish `widget.js`. It works with the old service (test: "the server is older").
4. Build the ask-service image from the merged commit. Start it with the same settings as now, except `ASK_WIDGET_VERSION` from 6 to 7. About 2 s of restart. Its log must say `intro clips loaded: 6`.
5. Check that `/me` has `"intros": 6` for an invited learner, `/video?intro=1` returns `video/mp4`, `/video?intro=7` returns 404, and neither works without a valid invite.
6. Chrome, auto-play on, fresh page. Paste this in the console, then ask five questions about the slides, one at a time:

```js
(() => {
  const r = document.getElementById('llm-ask-host').shadowRoot
  let sent = 0, end = 0
  r.addEventListener('keydown', (e) => { if (e.key === 'Enter') sent = performance.now() }, true)
  for (const n of ['playing', 'ended']) r.addEventListener(n, (e) => {
    const k = e.target.dataset.ask, t = performance.now()
    if (k === 'face-intro' && n === 'playing') console.log('send to speech, ms', Math.round(t - sent))
    if (k === 'face-intro' && n === 'ended') end = t
    if (k === 'face-talk' && n === 'playing' && end) { console.log('gap, ms', Math.round(t - end)); end = 0 }
  }, true)
})()
```

   Pass: in at least four of five, "send to speech" is under 3000 and "gap" is under 1000. The question log shows the videos as auto-played.
7. Also in Chrome: an off-topic question gets no intro; Stop during an intro ends it and nothing plays after; with auto-play off there is no intro.
8. The owner checks Chrome and Safari: typed and spoken questions, sound on the very first intro, and the cut from intro to answer.

**Rollback.** Intro only: move the `intro` folder away and restart the ask container. Everything: restore the backed-up `widget.js` and the previous container (widget version 6).
