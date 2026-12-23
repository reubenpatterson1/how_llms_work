# Ask the instructor on Parts 1-3 (shared loader)

Date: 2026-12-23. Status: approved by the owner 2026-12-23. Google sign-in is paused until January 2027; invite codes stay until then. Size: small change. Base: `origin/main` at `e2b7f10`.

Follows Appendix B of `2026-12-16-ask-all-parts-design.md`, which deferred this work.

## Intent

The owner asked for "the Ask the Instructor option on every module and slide as it is on module 4". Parts 4 and 5 have it. Parts 1-3 don't, although their content packs are already loaded in the ask service. Google sign-in is planned next, and everyone who signs in will then get the widget, so this change should not have to be redone for it.

## What learners get

- The same button and panel as Module 4 on every slide of Parts 1, 2 and 3: typed and spoken questions, and text, voice and video answers.
- Until sign-in is live, only browsers holding an invite see it, as on Module 4 today. An invite opened once already works on every part, because it is stored for the whole site.
- It stays hidden on the quiz slides (`quiz` in Parts 1 and 2, `assessment` in Part 3), as on Module 4.

Closed, on Parts 1-3 (the button sits above the navigation bar):

    |                                      ( Ask ) |
    | [Previous]     o o o o o o  3/25      [Next] |

Open (the bar shrinks, so Next stays visible):

    |                              | Ask the       |
    |   slide                      | instructor    |
    |                              |               |
    | [Previous]  o o o o  [Next]  | [mic] [type]  |

## Approaches

| | Trade-off |
| --- | --- |
| **A. One shared loader file (owner's choice)** | All five parts are republished once. Sign-in later changes shared files only. |
| B. Copy Module 4's embedded code into each part | Fewer parts to publish now, but all five are rebuilt again for sign-in. |
| C. Wait for sign-in | One release, but Parts 1-3 wait for the Google admin. |

## Design

1. **Shared loader.** `deploy-landing/ask-instructor/loader.js` holds the code now in `loader.snippet.html`, with the same behaviour. The snippet file is deleted. Each of the five `index.html` files gets a small block that adds `/ask-instructor/loader.js?t=<current time>`; in Parts 4 and 5 it replaces the embedded copy.
   - **Why the time stamp:** the site tells browsers to keep `.js` files for 7 days without checking. That caused the stale widget on 2026-12-23. The time stamp means every page load gets the current loader, with no web-server change. The file is about 1 KB.
2. **Arrow keys.** Parts 1-3 ignore arrow keys typed in the widget or any text field, using Part 5's existing guard.
3. **Open panel over the navigation bar.** The widget publishes its width as `--llm-ask-right` on the page while open and removes it on close. The fixed bars in Parts 1-3 use `right: var(--llm-ask-right, 0px)`.
4. **Closed button over "Next".** The button is fixed 12px from the bottom right, which covers Part 1's Next button. Its position becomes `bottom: var(--llm-ask-bottom, 12px)`, and Parts 1-3 set 68px. Parts 4 and 5 don't change.
5. **Widget version.** `ASK_WIDGET_VERSION` goes from 5 to 6, so browsers fetch the changed widget. This restarts the ask container (about 2 seconds on 2026-12-23).

## Not included

- Google sign-in, the intro clip, and starting the silent face video earlier. Each gets its own design.
- The course home page, the Refresher, and the unlinked Parts 6 and 7.
- Any change to slide content, course progress or module locks (`flow-through.js`, `MODULES`, `__LLM_MODULE_ID__` and the completion flags stay as they are).

## Tests (all must pass before publishing)

- **Loader:** the existing loader tests run against `loader.js`. A new check confirms all five pages use the shared block and none has an embedded copy.
- **Widget:** the width value is set on open and resize, and removed on close and on a quiz slide.
- **Browser, on built Parts 1-3:** no invite means no ask request; with an invite the widget appears; arrow keys typed in it don't change the slide; Next can be clicked with the panel open and closed; the widget is hidden on the quiz slide; there are no page errors.
- The existing Part 4, Part 5, widget and deck suites still pass.

## Publishing (only after the owner says go)

1. Back up `ask-instructor/` and `part1` to `part5` on the course host.
2. Publish `loader.js` and `widget.js`, then set the widget version to 6, then publish the five parts.
3. Check live: each part loads, earlier progress is kept, and one question asked on each of Parts 1-3 is answered from that part's slides with video.

Rollback: restore the backed-up folders and the previous ask container.

## My calls (the owner can change any of these)

- The 68px button position on Parts 1-3, which sits slightly higher than on Module 4.
- The time stamp instead of a web-server caching change.
- Keeping the widget off quiz slides, the home page and the Refresher.
