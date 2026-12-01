# Build Route Ownership: Assumed Route Contract, Route Owner, Stricter Validation, Neutral Templates

- Date: 2026-11-30
- Branch / worktree: `build-routes` at `/Users/reubenpatterson/LLM_Presentation/.worktrees/build-routes` (base `origin/main` bf78908)
- Scope: `architect/` Decompose -> Build stages only. No deploy-flow changes. No Part 5 lock or unlock-gate files touched.
- Executor contract: implement exactly what is written. Every name, string, regex and test below is normative. If something here is ambiguous, stop and ask; do not choose.

---

## 1. Problem (verified against code at bf78908)

Live build workspace `242b0ec31010` (model `gemma4:e4b`) for the PoC weather spec (dropdown of 10 cities; current temperature/conditions/humidity/wind from OpenWeather; `/healthz`; no DB/login/cache; secret env var `OPENWEATHER_API_KEY`) produced an app serving an "Item lookup" page that calls `api.example.com`.

Root causes, each confirmed by reading the code:

1. **The handler prompt tells the model to copy an unrelated example.** `wrap_prompt` (`architect/builder.py:274-288`) inserts the shape template under `"File shape (mimic this exactly):\n"`. `handler_python.txt` is a complete Item-lookup app (`Blueprint('items')`, `https://api.example.com/v1/items`, `name`/`price`, `<h1>Item lookup</h1>`). `builder.py:242-243` rewrites `EXAMPLE_API_KEY|API_KEY` to the declared secret, so a verbatim copy also passes the env-var check. No `middleware_python.txt` exists, so `_load_shape_template` (`builder.py:181-187`) falls back to `service_python.txt` (`get_thing`, `api.example.com/thing`). `model_python.txt` teaches `class Thing`. The JS templates have the same problem (`router.get('/path')` + `{ result: 'value' }`, `class Thing`, `getThing`).
2. **Validation cannot see it.** `validate_generated_code` (`builder.py:392-418`) checks only Python syntax, JS template literals inside f-strings, `TODO`/`placeholder`/`{"result": "value"}`, and credential env-var names. Confirmed: the old template with `EXAMPLE_API_KEY` replaced by `OPENWEATHER_API_KEY` returns `None` (accepted). `_build_component` (`builder.py:758-785`) allows `_MAX_ATTEMPTS = 2`.
3. **The handler has no routes to implement.** The package's `spec.api` is `["/healthz endpoint", "PoC scope — no versioning needed", "PoC scope — defer real-time to MVP unless core to concept"]`. `_spec_excerpt` drops the `PoC scope —` lines (`builder.py:202,225`). `_PY_HANDLER_RULES` says the shell already serves `/healthz` and "Implement every other route in the API section", so there is nothing to implement and the model copies the template. Only `type == "handler"` gets the spec excerpt (`builder.py:258-262`). Every Python file is told it cannot import other files (`builder.py:208`). The `src/app.py` shim registers only module-level `Blueprint` objects (`builder.py:582-611`). The decomposer makes one handler per API resource (`decomposer.py:101`, `decompose_patterns.py:78-88,199-219`), so a spec with no routes gets no route-carrying handler. In the reproduction package (`.playwright-mcp/build-package-mvp.yaml`), the only handler is `health-handler`.

### 1.1 Resolved gap (a): where `API: /healthz endpoint` came from

- No code anywhere in `architect/*.py` emits the literal `/healthz endpoint` (grep confirmed). The only code that writes API lines is `IntakeEngine.auto_resolve_poc_defaults` (`intake.py:212-224`), and it writes only the two `PoC scope —` lines.
- The intake judge prompt (`llm_judge.py:64-123`) extracts `"constraint": "<quote or close paraphrase of what the user said>"` and forbids inferring anything. The learner's message mentioned `/healthz`, so the judge recorded `api.endpoints = "/healthz endpoint"`. That is correct behavior for the judge.
- `SpecGenerator.generate` (`spec_generator.py:31-36`) writes each constraint verbatim as `- <constraint>` under `## API`. `WavePlan.to_build_package` (`wave_plan.py:229-246`) copies the dense spec's lines into `spec:` verbatim. The decomposer adds nothing to `spec`.
- **Conclusion:** the line comes from intake extraction and is passed through faithfully. Intake is not the right place for the fix. It extracts only what was said, by design. The PoC phase completes at quality weight 0.7 (`PHASE_QUALITY_WEIGHT`), so it does not force route detail. Uploaded specs (`/api/decompose` with `spec_text`) skip intake entirely. Making intake ask for routes would change the intake flow and stay nondeterministic. The fix belongs at Decompose, with a Build-time backfill (Section 4). An intake follow-up question for routes is listed as a future option in Section 13. It is not part of this change.

### 1.2 Resolved gap (b): the decomposer LLM path in webapp

`/api/decompose` (`webapp.py:886-934`) calls `run_decompose_programmatic(spec_text, registry, phase, llm_config=_global_config)` -> `DecompositionEngine.decompose(spec)` (`decomposer.py:163-197`). That method always runs `sections = parse_spec(spec)` first. Then `_extract_components` tries the LLM (`_extract_via_llm`) and falls back to `PatternComponentExtractor.extract(sections)` (regex). Both paths return through the same `decompose()` body. The route returns `plan.to_dict()`, `plan.to_markdown()` and `plan.to_build_package(spec_text)` with the same `spec_text` the engine parsed. So a contract computed in `decompose()` from `sections` covers both the LLM and regex paths and reaches all three outputs. This was checked by running the regex path on the reproduction spec: it yields `auth-service`, `deployment-config`, `auth-middleware` (no handler at all; the phantom auth comes from the known "no login" issue and is out of scope).

---

## 2. Success criteria

1. For the reproduction spec, Decompose output (wave-plan JSON, markdown, build-package YAML `spec.api`, and a new UI card) contains exactly these two lines. They are visible before the learner builds.
   - `ASSUMED ROUTE: GET / returns an HTML page with a dropdown (<select id="city">) of exactly 10 major cities; choosing an option calls GET /api/weather?city=<name> and shows temperature, conditions, humidity and wind.`
   - `ASSUMED ROUTE: GET /api/weather?city=<name> returns status 200 with JSON keys "temperature", "conditions", "humidity", "wind"; a missing or empty city returns 400 with JSON {"error": "city is required"}; a missing API key returns 500 with JSON {"error": "API key not configured"}; an upstream failure returns 502 with JSON {"error": "upstream unavailable"}.`
2. Building that package (or the old package without those lines; Build backfills them) creates one Python route owner, `src/app-routes.py`. Its prompt holds the full spec excerpt with the assumed lines, the upstream facts, the secret env var name, and route-owner rules.
3. A route-owner file that copies the example template (`api.example.com`, `Blueprint('items')`) is rejected and retried, up to 3 attempts for handlers.
4. A verbatim copy of any Python shape template fails validation.
5. Packages whose `spec.api` already holds real routes produce the same decompose YAML bytes, the same prompts (apart from the intentional template/label change in Fix 4, which applies to every package), and the same handler roles as today.
6. Test suite: baseline `339 passed, 2 failed` (the 2 failures are `test_analyzer.py::TestAmbiguityDetection::test_detects_simple` and `::test_detects_etc`). After the change: `403 passed, 2 failed`, with the same two failures and no others. 403 = 339 + 64 new tests (Section 10). If the count differs, the new-test list was not implemented as specified.

---

## 3. Design overview (all decisions final)

| Concern | Decision |
|---|---|
| Where the contract is computed | One new pure module, `architect/route_contract.py` (stdlib `re` only, no LLM, no I/O). |
| Where it is injected (visible) | `DecompositionEngine.decompose` computes it from `parse_spec` sections and stores it on `WavePlan.assumed_routes`. `to_build_package` appends the lines to `spec.api`; `to_markdown` adds `## Assumed Routes`; `to_dict` adds `assumed_routes`; `decompose.html` shows an "Assumed Routes" card. This covers the LLM and regex paths (Section 1.2). |
| Old / hand-authored packages | `parse_build_package` calls the same function as an idempotent backfill. It returns `[]` when real routes or `ASSUMED ROUTE:` lines already exist. This is a safety net for YAML produced before this change and for uploaded YAML. Visibility for the backfill case: a stderr log line and a new `assumed_routes` key in the `build:start` event payload, added only when the list is non-empty. |
| Why not only one of the two | Decompose-only would leave existing packages (including the live reproduction YAML) broken. Build-only would hide the contract from the learner until the build runs, which violates the visibility requirement. Both call one function, so the logic exists in exactly one place. |
| Route-owner activation | Python only. Active iff the parsed package's `spec.api` contains at least one `ASSUMED ROUTE:` line and `has_real_routes(spec.api)` is `False`. |
| Route-owner choice | The first component, in wave order then YAML order, with `type == "handler"` and no `health` (case-insensitive) in its `id` or `name`. If there is none, synthesize handler `app-routes` (name `AppRoutes`) and append it to the last wave. Chosen in `run_build`, not `parse_build_package`, so the deploy routes (which call `parse_build_package`) never see a mutated DAG. |
| Other handlers in owner mode | Built with a prompt that says they must define no routes (`bp = Blueprint('<id_with_underscores>', __name__)`, no decorators). They get no spec excerpt. |
| Validation | `validate_generated_code` gains keyword-only parameters, so all existing call sites and tests behave identically: `check_examples` (default `False`), `spec_text` (default `""`), `route_owner_paths` (default `None`). `_build_component` turns on example checks for every non-test component and route-owner checks for the owner only. |
| Attempts | `_MAX_ATTEMPTS = 3` for `type == "handler"` components (every language). New `_MAX_ATTEMPTS_NON_HANDLER = 2` for all other types. Reason: two existing tests pin 2 attempts for a service (`test_two_rejected_outputs_fail_component_without_writing_file`, `test_replay_strips_token_and_rejects_stub_text`), and the new checks target handlers. See open question Q3. |
| Retry feedback | Unchanged mechanism (`builder.py:780-783`). Each retry prompt is the original wrapped prompt + `"\n\nYour previous output was rejected: " + reason + ". Output the complete corrected file now, following every instruction above."`. It is not cumulative. New reasons are written to read correctly inside that sentence (no trailing period). |
| Templates | Every name, URL and field in all 8 templates becomes an `<UPPER_CASE>` token. Add `middleware_python.txt`. Relabel the shape. The secret rewrite becomes a plain replace of `<SECRET_ENV_VAR>`. |
| JS | Templates get the same neutralization (the same leakage exists). Contract lines are added to the YAML for JS too (decompose is language-agnostic). Route-owner mode and the new validation checks are **Python only**. JS handlers get no spec excerpt today, and adding one is out of scope. |
| Out of scope | A composition wave that generates `app.py`; intake changes; deploy changes; JS route ownership; real-route packages with zero handlers; the phantom-auth regex issue. |

---

## 4. New module: `architect/route_contract.py`

Create this file. It imports only `re`. All names below are exact. Public names have no leading underscore.

### 4.1 Constants (verbatim)

```python
ASSUMED_PREFIX = "ASSUMED ROUTE: "
SHELL_PATHS = ("/healthz",)

_NOISE_PREFIXES = ("PoC scope —", "Not required / out of scope")
_NOISE_SUBSTRING = "[partially specified"

_ROUTE_RE = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\s+(/[^\s,;)\"']*)")

_APP_NOUN_RE = re.compile(
    r"\b([a-z][a-z0-9]*)\s+(?:web\s+)?(?:app|application|page|site|website|demo|dashboard|tool|"
    r"service|tracker|viewer|lookup|finder|portal)\b",
    re.IGNORECASE,
)
_NOUN_SKIP = {
    "a", "an", "the", "simple", "small", "basic", "single", "one", "web", "demo", "training",
    "my", "our", "new", "little", "quick", "tiny", "sample", "test", "static", "landing", "home",
    "this", "that", "html", "python", "flask", "node", "javascript", "express", "rest", "public",
    "internal",
}
_FALLBACK_NOUN = "data"
_FALLBACK_PARAM = "q"

_SELECT_RE = re.compile(r"\b(?:drop-?down|select\s+(?:box|list|menu)|picker|pick\s+list)\b", re.IGNORECASE)
_TEXT_RE = re.compile(
    r"\b(?:text\s+(?:input|field|box)|input\s+(?:field|box)|search\s+box|"
    r"types?\s+(?:in\s+)?(?:a|an|the)|enters?\s+(?:a|an|the))\b",
    re.IGNORECASE,
)
_NUMBER_WORDS = {
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
}
_NOT_PLURAL = {"this", "its", "has", "was", "does", "plus", "yes", "series", "news", "status", "always"}
_PARAM_PREPOSITIONS = {"from", "in", "via", "using", "into", "with", "on"}
_PARAM_SKIP = {
    "a", "an", "the", "one", "it", "them", "that", "this", "these", "those", "user", "users",
    "value", "values", "option", "options", "something", "anything",
}

_DISPLAY_RE = re.compile(r"\b(?:sees?|shows?|displays?|presents?|returns?)\s+(.+)", re.IGNORECASE)
_FIELD_CUT_RE = re.compile(
    r"[.;:()]|\s(?:for|from|in|of|with|on|at|via|using|when|if|by|to|that|which|after|before|once)\s",
    re.IGNORECASE,
)
_FIELD_SPLIT_RE = re.compile(r",|&|\band\b|\bor\b|\bplus\b", re.IGNORECASE)
_FIELD_SKIP = {
    "the", "a", "an", "current", "its", "their", "his", "her", "our", "your", "today", "todays",
    "live", "latest", "selected", "chosen", "some", "all", "also", "then",
}
_MAX_FIELDS = 8

_SECRET_LINE_RE = re.compile(r"\bSecret env var:\s*(?!none\b)[A-Z][A-Z0-9_]*")
_UPSTREAM_HINT_RE = re.compile(
    r"https?://|\bupstream\b|\bexternal\b|\bthird[- ]party\b|"
    r"\b(?!(?:rest|flask|web|json|http|the|a|an|our|its|this|public|internal|local)\b)[a-z][a-z0-9-]*\s+api\b",
    re.IGNORECASE,
)
```

### 4.2 Private helpers (exact behavior)

- `_clean(items) -> list[str]`: for each `x` in `items or []`, `s = str(x).strip()`. Skip it if `s` is empty, if `s.startswith(_NOISE_PREFIXES)`, or if `_NOISE_SUBSTRING in s`. Return the kept strings in order.
- `_route_path(raw: str) -> str`: `raw.split("?", 1)[0].rstrip(".:") or "/"`.
- `_singular(word: str) -> str`, rules in order:
  1. If `word.endswith("ies") and len(word) > 4`, return `word[:-3] + "y"`.
  2. If `word.endswith(("ches", "shes", "xes", "sses"))`, return `word[:-2]`.
  3. If `word.endswith("s") and not word.endswith("ss") and len(word) > 3`, return `word[:-1]`.
  4. Otherwise return `word`.
- `_is_plural(tok) -> bool`: `len(tok) >= 4 and tok.endswith("s") and not tok.endswith("ss") and tok not in _NOT_PLURAL and tok not in _NOUN_SKIP`.
- `_tokens(line) -> list[str]`: `re.findall(r"[a-z]+|\d+", line.lower())`.
- `_count_value(tok) -> int | None`: `int(tok)` if `tok.isdigit()`, else `_NUMBER_WORDS.get(tok)`.
- `_count_phrase(tokens) -> tuple[int, str, str] | None`: for each index `i`, take `n = _count_value(tokens[i])` and skip it if `n is None or n < 2`. Then for `j` in `range(i + 1, min(i + 4, len(tokens)))`, at the first `_is_plural(tokens[j])` return `(n, _singular(tokens[j]), " ".join(tokens[i + 1:j + 1]))`. If no `i` succeeds, return `None`. Example: `"user picks one of 10 major cities from a dropdown"`. `one` is skipped because its value is below 2 (and `of`/`10`/`major` would not be plural anyway). `10` succeeds and returns `(10, "city", "major cities")`.
- `_resource_noun(purpose) -> str`: for each line, then for each `_APP_NOUN_RE.finditer(line)` match, take `cand = m.group(1).lower()`. Return `_singular(cand)` for the first `cand` not in `_NOUN_SKIP` and not all digits. If nothing matches, return `_FALLBACK_NOUN`.
- `_input(scope) -> tuple[str | None, str, int | None, str | None]` returns `(control, param, count, plural_phrase)`:
  1. Find the input line: the first line (in `scope` order) where `_SELECT_RE` matches (`control = "select"`) or, failing that on the same line, `_TEXT_RE` matches (`control = "text"`). Lines are checked one at a time, and the first line with either match wins.
  2. If an input line was found, with `toks = _tokens(input_line)`:
     a. `cp = _count_phrase(toks)`. If found, set `count, param, plural_phrase = cp`.
     b. If `param` is still None: for `k` from 1, if `toks[k] in ("name", "names")` and `toks[k-1] not in _PARAM_SKIP`, set `param = _singular(toks[k-1])` and stop.
     c. If `param` is still None: for `k` from 1, if `toks[k] in _PARAM_PREPOSITIONS` and `toks[k-1] not in _PARAM_SKIP` and `not toks[k-1].isdigit()`, set `param = _singular(toks[k-1])` and stop.
  3. If `param` is None, set `param = _FALLBACK_PARAM`.
  4. If `count is None and control == "select"`: scan every `scope` line in order. At the first `cp = _count_phrase(_tokens(line))` with `cp[1] == param`, set `count = cp[0]`, `plural_phrase = cp[2]` and stop.
- `_fields(scope) -> list[str]`: for each line with a `_DISPLAY_RE` match, take `segment = _FIELD_CUT_RE.split(m.group(1), maxsplit=1)[0]`. For each `item` in `_FIELD_SPLIT_RE.split(segment)`, take `words = [w for w in re.findall(r"[a-z][a-z0-9]*", item.lower()) if w not in _FIELD_SKIP]`. If `words` is non-empty, `f = "_".join(words)`; append `f` if it is not already present. Return `fields[:_MAX_FIELDS]` from the first line that yields at least one field. If no line does, return `[]`.
- `_all_lines(spec) -> list[str]`: for each value in `(spec or {}).values()` that is a list, extend with `_clean(value)`. Dict iteration order is preserved.

### 4.3 Public functions (exact signatures)

```python
def is_real_route_line(line) -> bool
def has_real_routes(api_lines) -> bool
def assumed_route_paths(lines) -> list[str]
def upstream_fact_lines(spec: dict) -> list[str]
def derive_assumed_routes(spec: dict) -> list[str]
```

- `is_real_route_line(line)`: `s = str(line)`. Return `False` if `s.startswith(ASSUMED_PREFIX)`. Otherwise return `True` iff any `_ROUTE_RE.finditer(s)` match has `_route_path(m.group(2)) not in SHELL_PATHS`.
- `has_real_routes(api_lines)`: `any(is_real_route_line(x) for x in api_lines or [])`.
- `assumed_route_paths(lines)`: for each line starting with `ASSUMED_PREFIX`, for each `_ROUTE_RE` match, take `p = _route_path(m.group(2))`. Append `p` if it is not in `SHELL_PATHS` and not already present. Order is preserved.
- `upstream_fact_lines(spec)`: for each `line` in `_all_lines(spec)`, skip lines starting with `ASSUMED_PREFIX` or `"Secret env var:"`. Append the line if `_UPSTREAM_HINT_RE.search(line)` matches and it is not already present.
- `derive_assumed_routes(spec)`. Pure: never mutates `spec`.
  1. `spec = spec or {}`; `api_raw = [str(x) for x in (spec.get("api") or [])]`.
  2. If any `api_raw` line starts with `ASSUMED_PREFIX`, or `has_real_routes(api_raw)`, return `[]`.
  3. `purpose = _clean(spec.get("purpose"))`. If it is empty, return `[]`. (With no purpose text there is nothing to derive from, so behavior stays exactly as today.)
  4. `scope = purpose + _clean(api_raw)`.
  5. `noun = _resource_noun(purpose)`; `control, param, count, plural_phrase = _input(scope)`; `fields = _fields(scope)`.
  6. `every = _all_lines(spec)`; `has_secret = any(_SECRET_LINE_RE.search(x) for x in every)`; `has_upstream = has_secret or any(_UPSTREAM_HINT_RE.search(x) for x in every)`.
  7. Control text:
     - If `control == "select"`: `choices = f"exactly {count} {plural_phrase}" if count else f"{param} options"`; `control_part = f'a dropdown (<select id="{param}">) of {choices}'`; `trigger = "choosing an option"`.
     - Otherwise (text or None): `control_part = f'a text input (<input id="{param}">) and a submit button'`; `trigger = "submitting the input"`.
  8. `human = [f.replace("_", " ") for f in fields]`. `shows` is `", ".join(human[:-1]) + " and " + human[-1]` if `len(human) >= 2`, `human[0]` if there is one, and `"the result"` if there are none.
  9. `query = f"/api/{noun}?{param}=<name>"`.
  10. `page = f"{ASSUMED_PREFIX}GET / returns an HTML page with {control_part}; {trigger} calls GET {query} and shows {shows}."`
  11. `json_part` is `"with JSON keys " + ", ".join(f'"{f}"' for f in fields)` if there are 2 or more fields, `f'with JSON key "{fields[0]}"'` if there is 1, and `f"with a JSON object describing the {noun}"` if there are none.
  12. `api = f"{ASSUMED_PREFIX}GET {query} returns status 200 {json_part}; " + f'a missing or empty {param} returns 400 with JSON {{"error": "{param} is required"}}'`. Then, if `has_secret`, append `'; a missing API key returns 500 with JSON {"error": "API key not configured"}'`. Then, if `has_upstream`, append `'; an upstream failure returns 502 with JSON {"error": "upstream unavailable"}'`. Then append `"."`.
  13. Return `[page, api]`.

### 4.4 Heuristics summary (for the docstring and the learner-facing explanation)

| Piece | Source | Rule | Fallback |
|---|---|---|---|
| Resource noun `N` | Purpose lines | The word before `app/page/site/demo/dashboard/tool/service/tracker/viewer/lookup/finder/portal` (optional `web` between), skipping adjectives/stack words, singularized | `data` |
| Input control | First Purpose-then-API line naming a dropdown/select/picker, or a text input/field/box / "types a" / "enters a" | Dropdown -> `<select>`, otherwise text input | text input |
| Query param `P` | The input line | 1) plural noun within 3 words after a count ("10 major cities" -> `city`); 2) `<noun> name`; 3) word before from/in/via/using/into/with/on | `q` |
| Option count | Input line, else any scope line whose counted noun equals `P` | Count number + the words up to the noun ("10 major cities") | "`<P>` options" |
| JSON keys | First line with sees/shows/displays/presents/returns | List after the verb, cut at the first preposition/punctuation, split on `,`/and/or/&/plus, determiners dropped, snake_case | "a JSON object describing the `N`" |
| 500 clause | Any spec line with `Secret env var: <NAME>` (not `none`) | Adds missing-key 500 | omitted |
| 502 clause | Secret declared, or any line with a URL / upstream / external / third-party / `<word> API` (except REST/Flask/web/json/http/determiners) | Adds upstream-failure 502 | omitted |

The learner sees the exact lines (Section 5.4) and can edit them in the YAML before building. An edited line that still starts with `ASSUMED ROUTE: ` is used as the contract. Deleting all of them and adding real `GET /...` lines turns route-owner mode off.

---

## 5. Decompose changes (Fix 1, visibility)

### 5.1 `architect/wave_plan.py`

- `WavePlan`: add the field `assumed_routes: list[str] = field(default_factory=list)` as the **last** field (after `metrics`), so existing keyword constructions still work.
- `WavePlan.to_dict()`: add the key `"assumed_routes": list(self.assumed_routes)` after `"metrics"`.
- `WavePlan.to_markdown()`: after the wave loop and **before** the `if self.interfaces:` block, insert:
  ```python
  if self.assumed_routes:
      lines.append("## Assumed Routes")
      for r in self.assumed_routes:
          lines.append(f"- {r}")
      lines.append("")
  ```
- `WavePlan.to_build_package()`: in the `# ── Dense Spec` loop, track `api_insert_at: int | None = None` (initialized before the loop):
  - After appending the channel header line (`lines.append(f"  {current_channel}:")`), if `current_channel == "api"`, set `api_insert_at = len(lines)`.
  - After appending a constraint line (`lines.append(f"    - \"{_yaml_escape(stripped[2:])}\"")`), if `current_channel == "api"`, set `api_insert_at = len(lines)`.
  - After the loop and **before** the existing `lines.append("")` that ends the spec block:
    ```python
    if self.assumed_routes:
        assumed_yaml = [f"    - \"{_yaml_escape(r)}\"" for r in self.assumed_routes]
        if api_insert_at is None:
            lines.append("  api:")
            lines.extend(assumed_yaml)
        else:
            lines[api_insert_at:api_insert_at] = assumed_yaml
    ```
  - Output is byte-identical when `assumed_routes` is empty.

### 5.2 `architect/decomposer.py`

- Add the import `from .route_contract import derive_assumed_routes`.
- In `DecompositionEngine.decompose`, after `sections = parse_spec(spec)` (Step 1), add:
  ```python
  assumed_routes = derive_assumed_routes(sections)
  if assumed_routes:
      print(f"[Decomposer] API section names no routes; assumed {len(assumed_routes)} PoC route line(s)",
            file=sys.stderr)
  ```
- Pass `assumed_routes=assumed_routes` to the returned `WavePlan(...)`.
- Do **not** feed the assumed lines into component extraction (the LLM prompt and regex extraction stay unchanged).

### 5.3 `architect/webapp.py`

No change. `/api/decompose` already returns `plan.to_dict()` (now including `assumed_routes`), `plan.to_markdown()` and `plan.to_build_package(spec_text)`.

### 5.4 `architect/templates/decompose.html` (learner visibility)

1. Insert this card immediately **before** the `<!-- Interface contracts -->` card (after the "First Principles" card):
   ```html
         <!-- Assumed routes (shown only when the spec's API section named no routes) -->
         <div class="card" id="assumed-routes-card" style="display:none;">
           <div class="card-title" style="margin-bottom: 12px;">◇ Assumed Routes</div>
           <div style="font-size: 12px; color: var(--text-dim); margin-bottom: 8px; line-height: 1.5;">
             Your spec's API section names no routes, so this minimal PoC contract was assumed from the Purpose. It is in the build package under <code style="color:var(--cyan);">spec.api</code>; edit it there before building if it is wrong.
           </div>
           <pre id="assumed-routes-content" style="font-size: 11px; color: var(--orange); font-family: 'IBM Plex Mono', monospace;
             white-space: pre-wrap; word-break: break-word; margin: 0; line-height: 1.6; max-height: 300px; overflow-y: auto;"></pre>
         </div>
   ```
2. In `renderResults(data)`, immediately after the `// Interface contracts` block, insert:
   ```javascript
       // Assumed routes
       const assumed = (wave_plan.assumed_routes || []);
       const assumedCard = document.getElementById('assumed-routes-card');
       if (assumed.length > 0) {
         assumedCard.style.display = 'block';
         document.getElementById('assumed-routes-content').textContent = assumed.join('\n\n');
       } else {
         assumedCard.style.display = 'none';
       }
   ```
   Use `textContent`, never `innerHTML`, because the lines contain `<select id="city">`.

---

## 6. Build changes

### 6.1 `architect/builder.py`: imports and dataclass

- Add `from .route_contract import ASSUMED_PREFIX, assumed_route_paths, derive_assumed_routes, has_real_routes, upstream_fact_lines`. A relative import is safe: every caller already loads the module as part of the package (`webapp.py:34` `from . import builder`, `intake.py:340,369` `from .builder import ...`, tests `from architect.builder import ...`). `route_contract` imports only `re`, so there is no import cycle.
- `BuildPackage`: add two fields after `secret_env`, in this order: `assumed_routes: list[str] = field(default_factory=list)` and `route_owner: str | None = None`.

### 6.2 `parse_build_package` (backfill)

After `spec = data.get("spec", {})` and before `name = ...`, insert:
```python
backfill = derive_assumed_routes(spec)
if backfill:
    spec = {**spec, "api": [*(spec.get("api") or []), *backfill]}
    print(f"[Builder] API section names no routes; added {len(backfill)} assumed route line(s)",
          file=sys.stderr)
api_lines = [str(x) for x in (spec.get("api") or [])]
assumed = [] if has_real_routes(api_lines) else [x for x in api_lines if x.startswith(ASSUMED_PREFIX)]
```
Pass `assumed_routes=assumed` to `BuildPackage(...)`. `secret_env=_secret_env_names(spec, dag)` uses the (possibly backfilled) `spec`. The result is unchanged because assumed lines contain no `UPPER_SNAKE` tokens.

### 6.3 Route owner assignment (Fix 2)

Add these module-level items near `_safe_filename`:
```python
_ROUTE_OWNER_ID = "app-routes"
_ROUTE_OWNER_PROMPT = (
    "Build a handler component named `AppRoutes`.\n"
    "Purpose: Serves every HTTP route of the application, including the GET / HTML page."
)


def _assign_route_owner(package: BuildPackage) -> None:
    """Python packages whose API section holds only ASSUMED ROUTE lines get exactly one handler that
    owns every route. Prefer an existing non-health handler; otherwise add an `app-routes` handler."""
    if package.language != "python" or not package.assumed_routes:
        return
    for wave in package.waves:
        for comp in wave:
            if (comp.get("type") == "handler"
                    and "health" not in str(comp.get("id", "")).lower()
                    and "health" not in str(comp.get("name", "")).lower()):
                package.route_owner = comp["id"]
                print(f"[Builder] route owner: {package.route_owner}", file=sys.stderr)
                return
    comp = {
        "id": _ROUTE_OWNER_ID,
        "name": "AppRoutes",
        "type": "handler",
        "wave": package.waves[-1][0]["wave"] if package.waves else 0,
        "complexity": "medium",
        "constraints": [],
        "prompt": _ROUTE_OWNER_PROMPT,
    }
    if package.waves:
        package.waves[-1].append(comp)
    else:
        package.waves.append([comp])
    package.route_owner = _ROUTE_OWNER_ID
    print(f"[Builder] route owner: {package.route_owner} (added)", file=sys.stderr)
```

In `run_build`, immediately after `package = parse_build_package(package_path)`, call `_assign_route_owner(package)`. Change the `build:start` payload to:
```python
start_payload = {
    "total_components": sum(len(w) for w in package.waves),
    "total_waves": len(package.waves),
}
if package.assumed_routes:
    start_payload["assumed_routes"] = list(package.assumed_routes)
emit("build:start", start_payload)
```

### 6.4 `wrap_prompt` (Fix 2 prompt text, Fix 4 label and secret rewrite)

New signature (two keyword parameters added at the end; both default to today's behavior):
```python
def wrap_prompt(component, language, runtime, allowed_packages, target_relpath,
                spec=None, secret_names=None, route_role: str | None = None,
                owner_relpath: str | None = None) -> str:
```
`route_role` is `None` (default, today's behavior), `"owner"`, or `"other"`. It only has an effect when `language == "python"` and `component["type"] == "handler"`.

Changes:

1. Replace `builder.py:242-243` (`if secret_names: shape = re.sub(r"\b(?:EXAMPLE_API_KEY|API_KEY)\b", secret_names[0], shape)`) with:
   ```python
   if secret_names:
       shape = shape.replace("<SECRET_ENV_VAR>", secret_names[0])
   ```
2. Replace the literal `"File shape (mimic this exactly):\n"` with:
   `"File shape (structure only; replace every name, URL, field and <UPPER_CASE> token with what the spec says):\n"`
3. Replace the `if component_type == "handler":` block (`builder.py:258-262`) with:
   ```python
   if component_type == "handler" and route_role == "owner":
       rules = rules + _PY_ROUTE_OWNER_RULES
       excerpt = _spec_excerpt(spec or {})
       if excerpt:
           extra += "Application spec (this file must implement all of it):\n" + excerpt + "\n\n"
       extra += _upstream_facts_block(spec or {}, secret_names)
   elif component_type == "handler" and route_role == "other":
       rules = rules + _py_route_other_rules(owner_relpath or "", component.get("id", "component"))
   elif component_type == "handler":
       rules = rules + _PY_HANDLER_RULES
       excerpt = _spec_excerpt(spec or {})
       if excerpt:
           extra += "Application spec (this file must implement all of it):\n" + excerpt + "\n\n"
   ```
   The `elif component_type == "handler":` branch is byte-for-byte the old behavior.

New module-level definitions, placed right after `_PY_HANDLER_RULES`:
```python
_PY_ROUTE_OWNER_RULES = [
    "The app shell already serves GET /healthz. Do not define it.",
    "This file is the route owner: every HTTP route in the API section, including the GET / HTML page, "
    "lives in this one file, in one Blueprint created at module level as "
    "`bp = Blueprint('app_routes', __name__)`. No other generated file serves routes, and this file must "
    "not rely on any other generated file.",
    "Lines that start with ASSUMED ROUTE are the route contract: implement each one exactly, with the same "
    "method, path, query parameter name, JSON keys, status codes and error messages. A route that serves an "
    "HTML page returns the whole page as an inline Python string (no render_template, no template or static "
    "files).",
    "If the page offers a fixed list of choices (for example a dropdown of exactly N items), write that list "
    "in this file as one module-level Python list with exactly N entries, taken from the spec or, if the "
    "spec names none, chosen to fit its wording, and build the <option> elements from that list.",
] + _PY_HANDLER_RULES[2:]


def _py_route_other_rules(owner_relpath: str, component_id: str) -> list[str]:
    blueprint_name = re.sub(r"[^0-9A-Za-z_]", "_", component_id)
    return [
        "The app shell already serves GET /healthz. Do not define it.",
        f"Every HTTP route, including GET /, is served by {owner_relpath}. This file must not define any "
        f"route: create `bp = Blueprint('{blueprint_name}', __name__)` at module level, add no @bp route "
        "decorators, and keep only the helper code this component's purpose needs.",
    ]


def _upstream_facts_block(spec: dict, secret_names: list[str] | None) -> str:
    facts = upstream_fact_lines(spec)
    if facts:
        return "Upstream API facts from the spec:\n" + "\n".join(f"- {f}" for f in facts) + "\n\n"
    if secret_names:
        return ("Upstream API facts from the spec:\n- The spec names no upstream URL. The credential "
                f"variable {secret_names[0]} identifies the provider: call that provider's public HTTPS "
                "API with the requests package.\n\n")
    return ""
```

Resulting owner prompt layout (top to bottom): fixed header → `Target file` / `Runtime` / `Allowed packages` → relabelled shape (handler template, `<SECRET_ENV_VAR>` replaced) → `Component purpose` → `Architecture constraints` → `Original component prompt` → `Application spec (...)` (Purpose, API including both `ASSUMED ROUTE` lines, Error Handling, Data Model, Security, Performance; noise removed) → `Upstream API facts from the spec:` → `Rules for this file:` (the 3 `_PY_FILE_RULES` + `_PY_ROUTE_OWNER_RULES`) → `External API credential: ...` (unchanged, when a secret is declared) → `Produce src/app-routes.py now.`

Interaction with the shell's `/healthz` text: the owner and other rules both keep `"The app shell already serves GET /healthz. Do not define it."` as their first handler rule. Because `SHELL_PATHS` excludes `/healthz` from `assumed_route_paths`, validation never requires a `/healthz` decorator.

### 6.5 Validation (Fix 3)

Constants, placed next to `_STUB_MARKER_RE`:
```python
_MAX_ATTEMPTS = 3  # handler components: first try + two retries with the rejection reason appended
_MAX_ATTEMPTS_NON_HANDLER = 2  # every other component type: first try + one retry

_TEMPLATE_PLACEHOLDERS = (
    "BUTTON_TEXT", "DEFAULT_VALUE", "ERROR_MESSAGE", "FIELD_1", "FIELD_2", "FUNCTION_NAME",
    "MODEL_NAME", "PAGE_TITLE", "PARAM", "RESOURCE", "ROUTE_PATH", "SECRET_ENV_VAR",
    "UPSTREAM_FIELD_1", "UPSTREAM_FIELD_2", "UPSTREAM_KEY_PARAM", "UPSTREAM_PARAM",
    "UPSTREAM_URL_FROM_SPEC", "VALUE_1",
)
_PLACEHOLDER_RE = re.compile("<(?:" + "|".join(_TEMPLATE_PLACEHOLDERS) + ")>")
# (label, pattern, exemption): a marker is skipped when its exemption pattern matches the spec text.
_EXAMPLE_MARKERS = [
    ("example.com", re.compile(r"example\.com", re.IGNORECASE), re.compile(r"example\.com", re.IGNORECASE)),
    ("EXAMPLE_API_KEY", re.compile(r"\bEXAMPLE_API_KEY\b"), None),
    ("/api/items", re.compile(r"""['"]/api/items\b"""), re.compile(r"\bitems?\b", re.IGNORECASE)),
    ("Item lookup", re.compile(r"\bitem lookup\b", re.IGNORECASE), re.compile(r"\bitems?\b", re.IGNORECASE)),
    ("get_thing", re.compile(r"\bget_thing\b"), None),
    ("class Thing", re.compile(r"\bclass\s+Thing\b"), re.compile(r"\bthings?\b", re.IGNORECASE)),
]
_BP_DEF_RE = re.compile(r"^bp\s*=\s*Blueprint\(", re.MULTILINE)
_EXTERNAL_CALL_RE = re.compile(r"\brequests\.(?:get|post|put|patch|delete|request)\(|\burllib\.request\.|\bhttpx\.")
```

Marker-list decisions (match rules are case-sensitive unless marked IGNORECASE above):
- **Excluded on purpose:** `Blueprint('items'` and `get_item`. The blueprint name is cosmetic (routes still register correctly), and the recorded good answer `tests/fixtures/build_run1/weather-handler-v2.py.txt` keeps `bp = Blueprint('items', __name__)`. Rejecting it would fail a correct file and break `test_builder_weather_run1_replay.py`.
- **Exemptions:** `example.com` is allowed when the spec text mentions `example.com` (for example CORS origins in a real spec). `/api/items` and `Item lookup` are allowed when the spec mentions `item`/`items`. `class Thing` is allowed when the spec mentions `thing`/`things`.
- Placeholders: any exact `<TOKEN>` from `_TEMPLATE_PLACEHOLDERS` is rejected, with no exemption.

New helpers:
```python
def _find_example_marker(code: str, spec_text: str) -> str | None:
    for label, rx, exempt in _EXAMPLE_MARKERS:
        if not rx.search(code):
            continue
        if exempt is not None and exempt.search(spec_text or ""):
            continue
        return label
    m = _PLACEHOLDER_RE.search(code)
    return m.group(0) if m else None


def _check_route_owner(code: str, paths: list[str], secret_names: list[str] | None) -> str | None:
    if not _BP_DEF_RE.search(code):
        return ("the file must create the Flask blueprint at module level as "
                "`bp = Blueprint('app_routes', __name__)`; the app shell registers only module-level "
                "Blueprint objects")
    missing = [p for p in paths if not re.search(
        r"""@bp\.(?:get|post|put|patch|delete|route)\(\s*['"]""" + re.escape(p) + r"""['"]""", code)]
    if missing:
        return (f"these routes from the API section are not defined: {', '.join(missing)}; this file owns "
                f"every route, so add a decorator such as @bp.get('{missing[0]}') for each one")
    if secret_names and _EXTERNAL_CALL_RE.search(code):
        reads = {n for rx in _ENV_READ_RES for n in rx.findall(code)}
        if not reads & set(secret_names):
            return ("it calls an external API but never reads the declared credential variable; read it "
                    f"inside the route function with os.environ.get('{secret_names[0]}')")
    return None
```

New `validate_generated_code` (backward compatible: the existing positional parameters and their behavior are unchanged):
```python
def validate_generated_code(code: str, language: str, secret_names: list[str] | None = None, *,
                            check_examples: bool = False, spec_text: str = "",
                            route_owner_paths: list[str] | None = None) -> str | None:
```
Python check order:
1. syntax
2. f-string JS
3. stub markers (all three unchanged)
4. **new:** if `check_examples`: `found = _find_example_marker(code, spec_text)`. If found, return
   `f"it contains {found!r}, which comes from the example file shape, not from the spec; replace every example name, URL and <UPPER_CASE> token with what the spec says"`.
5. **new:** if `route_owner_paths is not None`: `r = _check_route_owner(code, route_owner_paths, secret_names)`. If `r`, return `r`.
6. `_check_env_reads` (unchanged)

Non-Python is unchanged: it returns `_check_env_reads(...)` immediately and ignores the new keywords. Update the docstring to describe the new keywords.

### 6.6 `_build_component`

Add the helper:
```python
def _validation_context(package: BuildPackage, component: dict) -> str:
    parts = [str(x) for items in package.spec.values() if isinstance(items, list) for x in items]
    parts.append(str(component.get("prompt", "")))
    return "\n".join(parts)
```
Changes inside `_build_component`:
```python
role = None
if package.route_owner is not None and component.get("type") == "handler":
    role = "owner" if component_id == package.route_owner else "other"
owner_relpath = f"src/{_safe_filename(package.route_owner)}.{ext}" if role == "other" else None
max_attempts = _MAX_ATTEMPTS if component.get("type") == "handler" else _MAX_ATTEMPTS_NON_HANDLER
owner_paths = assumed_route_paths(package.assumed_routes) if role == "owner" else None
spec_text = _validation_context(package, component)
```
- Pass `route_role=role, owner_relpath=owner_relpath` to `wrap_prompt`.
- Loop `for attempt in range(1, max_attempts + 1):`.
- Validate with `validate_generated_code(cleaned, package.language, package.secret_env, check_examples=component.get("type") != "test", spec_text=spec_text, route_owner_paths=owner_paths) or ""`.
- The final error emit uses `"attempts": max_attempts`.
- The retry-prompt construction is unchanged.

---

## 7. Templates (Fix 4): exact new contents

Write each file exactly as shown, with a single trailing newline. (`_load_shape_template` strips leading and trailing whitespace.)

### 7.1 `architect/builder_templates/handler_python.txt`
```
import os

import requests
from flask import Blueprint, jsonify, request

bp = Blueprint('<RESOURCE>', __name__)

UPSTREAM_URL = '<UPSTREAM_URL_FROM_SPEC>'


@bp.get('/api/<RESOURCE>')
def get_<RESOURCE>():
    value = request.args.get('<PARAM>', '').strip()
    if not value:
        return jsonify({'error': '<PARAM> is required'}), 400
    api_key = os.environ.get('<SECRET_ENV_VAR>')
    if not api_key:
        return jsonify({'error': '<SECRET_ENV_VAR> not set'}), 500
    try:
        upstream = requests.get(UPSTREAM_URL, params={'<UPSTREAM_PARAM>': value, '<UPSTREAM_KEY_PARAM>': api_key}, timeout=5)
    except requests.RequestException:
        return jsonify({'error': 'upstream unavailable'}), 502
    if upstream.status_code == 404:
        return jsonify({'error': '<RESOURCE> not found'}), 404
    if upstream.status_code != 200:
        return jsonify({'error': 'upstream unavailable'}), 502
    data = upstream.json()
    return jsonify({'<FIELD_1>': data['<UPSTREAM_FIELD_1>'], '<FIELD_2>': data['<UPSTREAM_FIELD_2>']}), 200


# Only when the spec's API section lists a GET / page:
@bp.get('/')
def index():
    return PAGE


PAGE = """<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title><PAGE_TITLE></title></head>
<body>
  <h1><PAGE_TITLE></h1>
  <input id="<PARAM>" type="text" value="<DEFAULT_VALUE>">
  <button id="go"><BUTTON_TEXT></button>
  <div id="result"></div>
  <script>
    async function lookUp() {
      const value = document.getElementById('<PARAM>').value.trim();
      const result = document.getElementById('result');
      const res = await fetch('/api/<RESOURCE>?<PARAM>=' + encodeURIComponent(value));
      const data = await res.json();
      if (res.ok) {
        result.textContent = data.<FIELD_1> + ': ' + data.<FIELD_2>;
      } else {
        result.textContent = data.error;
      }
    }
    document.getElementById('go').addEventListener('click', lookUp);
    lookUp();
  </script>
</body>
</html>
"""
```

### 7.2 `architect/builder_templates/service_python.txt`
```
import os
import requests
from datetime import datetime, timezone

def <FUNCTION_NAME>():
    response = requests.get('<UPSTREAM_URL_FROM_SPEC>', timeout=10)
    response.raise_for_status()
    data = response.json()
    return {'<FIELD_1>': data['<UPSTREAM_FIELD_1>'], '<FIELD_2>': data['<UPSTREAM_FIELD_2>'], 'fetched_at': datetime.now(timezone.utc).isoformat()}
```

### 7.3 `architect/builder_templates/model_python.txt`
```
from dataclasses import dataclass

@dataclass
class <MODEL_NAME>:
    <FIELD_1>: str
    <FIELD_2>: str
```

### 7.4 `architect/builder_templates/config_python.txt`
```
import os

class Config:
    PORT = int(os.environ.get('PORT', 3000))
    API_KEY = os.environ.get('<SECRET_ENV_VAR>')

config = Config()
```
(When a secret is declared, `wrap_prompt` replaces the token, so a verbatim config copy reads the right variable and passes. That is acceptable because a correct config is exactly that file. With no secret declared, the token stays and the copy is rejected.)

### 7.5 NEW `architect/builder_templates/middleware_python.txt`
```
from flask import jsonify


def <FUNCTION_NAME>(<PARAM>):
    if not <PARAM>:
        return jsonify({'error': '<ERROR_MESSAGE>'}), 400
    return None
```
Decision: add the template rather than skipping middleware components. It produces an inert helper module: no `Blueprint`, so the shim loads and ignores it, and it has no request hooks that could block routes. Skipping would change the DAG semantics and the build events.

### 7.6 `architect/builder_templates/handler_javascript.txt`
```
import express from 'express';

const router = express.Router();

router.get('<ROUTE_PATH>', async (req, res) => {
  res.status(200).json({ <FIELD_1>: <VALUE_1> });
});

export default router;
```

### 7.7 `architect/builder_templates/model_javascript.txt`
```
export class <MODEL_NAME> {
  constructor({ <FIELD_1>, <FIELD_2> }) {
    this.<FIELD_1> = <FIELD_1>;
    this.<FIELD_2> = <FIELD_2>;
  }
}

export default <MODEL_NAME>;
```

### 7.8 `architect/builder_templates/service_javascript.txt`
```
import fetch from 'node-fetch';

export async function <FUNCTION_NAME>() {
  // call upstream, transform, return shaped object
  return { <FIELD_1>: 0, <FIELD_2>: '', fetchedAt: new Date().toISOString() };
}

export default <FUNCTION_NAME>;
```

### 7.9 `architect/builder_templates/config_javascript.txt`
```
import 'dotenv/config';

export const config = {
  port: parseInt(process.env.PORT ?? '3000', 10),
  apiKey: process.env.<SECRET_ENV_VAR>,
};

export default config;
```

Existing JS assertions that still hold: `"express.Router()"` (handler), `"node-fetch"` (service fallback), and `"EXAMPLE_API_KEY" not in out`.

---

## 8. Intentional re-baseline: `architect/tests/test_builder_handler_prompt.py`

Fix 4 changes every prompt's shape label and the handler shape. Exactly two existing tests change. No other existing test may be edited.

1. `test_python_handler_shape_is_complete_and_has_no_stub_markers`: replace its body with:
   ```python
   p = _prompt("weather-handler")
   shape = p.split("File shape (structure only; replace every name, URL, field and <UPPER_CASE> token "
                   "with what the spec says):\n", 1)[1].split("\n\nComponent purpose:", 1)[0]
   assert "@bp.get('/')" in shape
   assert "@bp.get('/api/<RESOURCE>')" in shape
   assert "fetch('/api/<RESOURCE>?<PARAM>=' + encodeURIComponent(value))" in shape
   assert "timeout=5" in shape
   for marker in ("TODO", "placeholder", "'result': 'value'", "example.com", "items", "Item"):
       assert marker not in shape
   ```
2. `test_handler_prompt_matches_validated_prompt_bytes`: re-baseline the golden SHA with this procedure.
   - **Step 0, before any code edit:** save the old prompt with
     `python -c "from architect.tests.test_builder_handler_prompt import _prompt,_augmented_spec,_pkg; open('<scratchpad>/old_prompt.txt','w').write(_prompt('weather-handler', spec=_augmented_spec(_pkg())))"`.
     `<scratchpad>` is the session scratchpad directory, not the repo.
   - **After all builder and template edits:** write the new prompt the same way to `<scratchpad>/new_prompt.txt` and run `diff old_prompt.txt new_prompt.txt`. The diff must touch only (a) the `File shape (...)` label line and (b) lines inside the shape body. Any other difference is a regression in the default handler path: stop and report it.
   - Compute `hashlib.sha256(new_prompt.encode("utf-8")).hexdigest()` and set `VALIDATED_PROMPT_SHA256` to it.
   - Directly above the constant, add this comment (verbatim):
     `# Re-baselined 2026-11-30 (build-route-ownership spec, Fix 4: neutral handler template + relabelled shape).`
     `# The 2026-10-26 gemma4:e4b box validation in the module docstring applied to the previous bytes.`

---

## 9. Fixtures (new files)

Directory: `architect/tests/fixtures/build_routes_mvp/`

The code blocks under numbered items below are indented 3 spaces only because of Markdown list nesting. The file content is the block with those 3 leading spaces removed from every line. Check each file against the sha256 given.

1. `build-package.yaml`: a byte-for-byte copy of `/Users/reubenpatterson/LLM_Presentation/.playwright-mcp/build-package-mvp.yaml` (untracked in the main checkout). Its sha256 must be `24f69b5d0f628c62ad5f3c431d70f2af4417a0b17fa54e9a05bf30717583fee8`. It contains env-var names only, no credential values.
2. `spec.md`: exactly the following. sha256 `38a5e4126235a816f29977291cbd773b977b22a6c2aa0d8df6989521ccfde8d2` (the file ends with one newline after the last line).
   ```
   # Dense Architecture Specification
   # Density Score: 0.500

   ## Purpose
   # Resolution: 60.0%

   - simple weather web app for a training demo
   - user picks one of 10 major cities from a dropdown
   - PoC scope — success = working demo, formal metrics at MVP
   - sees the current temperature, conditions, humidity and wind

   ## Data Model
   # Resolution: 76.7%

   - PoC scope — basic relationships, normalize at MVP
   - PoC scope — cardinality deferred to MVP
   - PoC scope — default indexes only, optimize at MVP

   ## API
   # Resolution: 50.0%

   - /healthz endpoint
   - PoC scope — no versioning needed
   - PoC scope — defer real-time to MVP unless core to concept

   ## Tech Stack
   # Resolution: 60.0%

   - Python
   - Secret env var: OPENWEATHER_API_KEY (read the credential from this environment variable; never hard-code it)
   - Flask
   - No database

   ## Auth
   # Resolution: 50.0%

   - no login

   ## Deployment
   # Resolution: 30.0%

   - should run on one container

   ## Implementation Rules

   - Every architectural decision MUST trace to a constraint above
   ```
3. `app-routes-template-copy.py.txt` (replay of the bad build: what the model returned when it copied the template after the secret rewrite). Generate it **before editing templates**:
   `git show bf78908:architect/builder_templates/handler_python.txt | sed 's/EXAMPLE_API_KEY/OPENWEATHER_API_KEY/g' > architect/tests/fixtures/build_routes_mvp/app-routes-template-copy.py.txt`
   Expected sha256 `d0cad8f9503da40f95ddcc5ed9d31ab6aa47ed9127bb125299161e20619b15db`. It contains `bp = Blueprint('items', __name__)`, `https://api.example.com/v1/items` and `<h1>Item lookup</h1>`. The **old** validator accepts it (verified); the new one must reject it.
4. `app-routes-good.py.txt` (sha256 `029953f22ae72a9cf78b1ce8033274aa08ac9c083a0d7bddc3dc19dd6df5b657`, one trailing newline after the closing `"""`): exactly this content. It is a reference route owner, verified against the real `_APP_SERVER_SHIM_PY`: it registers, `/healthz` returns 200, `/` returns 200 with `<select id="city">` and 10 `<option`, a missing city returns 400, a missing key returns 500, an upstream 401 returns 502, and a mocked 200 returns the 4 keys.
   ```python
   import os

   import requests
   from flask import Blueprint, jsonify, request

   bp = Blueprint('app_routes', __name__)

   OPENWEATHER_URL = 'https://api.openweathermap.org/data/2.5/weather'

   CITIES = [
       'London', 'New York', 'Tokyo', 'Paris', 'Sydney',
       'Cairo', 'Mumbai', 'Toronto', 'Berlin', 'Mexico City',
   ]


   @bp.get('/api/weather')
   def get_weather():
       city = request.args.get('city', '').strip()
       if not city:
           return jsonify({'error': 'city is required'}), 400
       api_key = os.environ.get('OPENWEATHER_API_KEY')
       if not api_key:
           return jsonify({'error': 'API key not configured'}), 500
       try:
           upstream = requests.get(
               OPENWEATHER_URL,
               params={'q': city, 'appid': api_key, 'units': 'metric'},
               timeout=5,
           )
       except requests.RequestException:
           return jsonify({'error': 'upstream unavailable'}), 502
       if upstream.status_code != 200:
           return jsonify({'error': 'upstream unavailable'}), 502
       data = upstream.json()
       return jsonify({
           'temperature': data['main']['temp'],
           'conditions': data['weather'][0]['description'],
           'humidity': data['main']['humidity'],
           'wind': data['wind']['speed'],
       }), 200


   @bp.get('/')
   def index():
       options = ''.join('<option value="' + c + '">' + c + '</option>' for c in CITIES)
       return PAGE.replace('__OPTIONS__', options)


   PAGE = """<!DOCTYPE html>
   <html>
   <head><meta charset="utf-8"><title>Weather</title></head>
   <body>
     <h1>Current weather</h1>
     <select id="city">__OPTIONS__</select>
     <div id="result"></div>
     <script>
       async function show() {
         const city = document.getElementById('city').value;
         const result = document.getElementById('result');
         const res = await fetch('/api/weather?city=' + encodeURIComponent(city));
         const data = await res.json();
         if (res.ok) {
           result.textContent = 'Temperature: ' + data.temperature + ', conditions: ' + data.conditions
             + ', humidity: ' + data.humidity + ', wind: ' + data.wind;
         } else {
           result.textContent = data.error;
         }
       }
       document.getElementById('city').addEventListener('change', show);
       show();
     </script>
   </body>
   </html>
   """
   ```

Shared test constants (define in each new test module that needs them, or in `test_route_contract.py` and import from there):
```python
EXPECTED_MVP = [
    'ASSUMED ROUTE: GET / returns an HTML page with a dropdown (<select id="city">) of exactly 10 major cities; choosing an option calls GET /api/weather?city=<name> and shows temperature, conditions, humidity and wind.',
    'ASSUMED ROUTE: GET /api/weather?city=<name> returns status 200 with JSON keys "temperature", "conditions", "humidity", "wind"; a missing or empty city returns 400 with JSON {"error": "city is required"}; a missing API key returns 500 with JSON {"error": "API key not configured"}; an upstream failure returns 502 with JSON {"error": "upstream unavailable"}.',
]
```
Any test that sets an API key environment variable uses only the literal `dummy-test-value`.

---

## 10. Test plan (64 new tests; exact names and assertions)

Running the suite rewrites `architect/test_results.json` (via `test_e2e.py`). Restore it with `git checkout -- architect/test_results.json` before committing; it is not part of this change.

### 10.1 `architect/tests/test_route_contract.py` (15 tests)

1. `test_weather_mvp_package_yields_exact_contract`: load `build_routes_mvp/build-package.yaml` with `yaml.safe_load`; `derive_assumed_routes(data["spec"]) == EXPECTED_MVP`.
2. `test_dropdown_count_found_on_another_line`: spec from `fixtures/poc_no_language_build_package.yaml` gives exactly:
   - `'ASSUMED ROUTE: GET / returns an HTML page with a dropdown (<select id="city">) of exactly 10 largest cities; choosing an option calls GET /api/weather?city=<name> and shows weather.'`
   - `'ASSUMED ROUTE: GET /api/weather?city=<name> returns status 200 with JSON key "weather"; a missing or empty city returns 400 with JSON {"error": "city is required"}; an upstream failure returns 502 with JSON {"error": "upstream unavailable"}.'`
3. `test_text_input_contract`: `{"purpose": ["A stock quote page", "user enters a ticker symbol in a text box", "sees the price and change"], "tech_stack": ["Python"]}` gives exactly:
   - `'ASSUMED ROUTE: GET / returns an HTML page with a text input (<input id="symbol">) and a submit button; submitting the input calls GET /api/quote?symbol=<name> and shows price and change.'`
   - `'ASSUMED ROUTE: GET /api/quote?symbol=<name> returns status 200 with JSON keys "price", "change"; a missing or empty symbol returns 400 with JSON {"error": "symbol is required"}.'`
4. `test_fallback_noun_param_and_fields`: `{"purpose": ["internal tool"]}` gives exactly:
   - `'ASSUMED ROUTE: GET / returns an HTML page with a text input (<input id="q">) and a submit button; submitting the input calls GET /api/data?q=<name> and shows the result.'`
   - `'ASSUMED ROUTE: GET /api/data?q=<name> returns status 200 with a JSON object describing the data; a missing or empty q returns 400 with JSON {"error": "q is required"}.'`
5. `test_real_route_specs_yield_nothing` (parametrized, 3 cases; ids `run1`, `hello`, `t4`): `fixtures/build_run1/build-package.yaml` spec; `architect/examples/hello-world-build-package.yaml` spec; `parse_spec(open(fixtures/weather_t4_spec.md).read())`. Each gives `[]`.
6. `test_no_purpose_yields_nothing` (parametrized, 3 cases; ids `no_purpose`, `noise_only`, `partial_only`):
   - `{"api": ["/healthz endpoint"], "tech_stack": ["Python"]}`
   - `{"purpose": ["PoC scope — success = working demo, formal metrics at MVP"], "api": []}`
   - `{"purpose": ["Objective: [partially specified, 90%]"]}`
   Each gives `[]`.
7. `test_existing_assumed_lines_are_not_duplicated`: `{"purpose": ["weather app"], "api": ["ASSUMED ROUTE: GET / returns x"]}` gives `[]`.
8. `test_has_real_routes_ignores_shell_and_assumed_lines`: `has_real_routes(["GET /healthz returns 200.", "/healthz endpoint"]) is False`; `has_real_routes(["GET / serves the page"]) is True`; `has_real_routes([EXPECTED_MVP[0]]) is False`; `has_real_routes(None) is False`.
9. `test_assumed_route_paths`: `assumed_route_paths(EXPECTED_MVP + ["GET /x real"]) == ["/", "/api/weather"]`.
10. `test_upstream_fact_lines`: for the build_run1 spec, the result includes `"External dependency: OpenWeather API using URL format: https://api.openweathermap.org/data/2.5/weather?q=<city>&appid=<key>&units=imperial"`; for the MVP fixture spec, the result `== []`.
11. `test_derivation_is_pure_and_deterministic`: `spec = copy.deepcopy(mvp_spec)`; `a = derive_assumed_routes(spec)`; `b = derive_assumed_routes(spec)`; `a == b == EXPECTED_MVP` and `spec == mvp_spec`.

### 10.2 `architect/tests/test_decompose_assumed_routes.py` (8 tests)

`MD = (FIX / "build_routes_mvp" / "spec.md").read_text()`.

1. `test_regex_path_sets_assumed_routes`: `DecompositionEngine(phase=ProjectPhase.POC).decompose(MD).assumed_routes == EXPECTED_MVP`.
2. `test_llm_path_sets_same_assumed_routes`: `monkeypatch.setitem(QUERY_FUNCTIONS, ProviderType.OLLAMA, fake)`, where `fake(cfg, prompt, system_prompt=None, **kw)` returns `{"components": [{"id": "health-handler", "name": "HealthHandler", "type": "handler", "description": "d", "channels": ["api"], "constraints": ["/healthz endpoint"], "interfaces_provided": [], "interfaces_consumed": [], "complexity": "low"}], "dependencies": []}`. Engine: `DecompositionEngine(phase=ProjectPhase.POC, llm_config=ProviderConfig(type=ProviderType.OLLAMA, model="gemma4:e4b", base_url="http://ollama.invalid"))`. Assert `engine.method_used == "ollama:gemma4:e4b"` and `plan.assumed_routes == EXPECTED_MVP`.
3. `test_build_package_lists_assumed_routes_under_api`: `api = yaml.safe_load(plan.to_build_package(MD))["spec"]["api"]`; `api[0] == "/healthz endpoint"`, `api[-2:] == EXPECTED_MVP`, `len(api) == 5`.
4. `test_build_package_only_inserts_assumed_lines`: `pkg = plan.to_build_package(MD)` (regex POC); `kept = "\n".join(l for l in pkg.split("\n") if "ASSUMED ROUTE:" not in l)`; `sha256(kept) == "dacea3c31fe63bb5a750c953325c430d421d92c97cf2f1179334db7a851eb781"` (the bf78908 output, verified deterministic across `PYTHONHASHSEED` 1-3).
5. `test_spec_with_routes_package_is_byte_identical`: `t4 = fixtures/weather_t4_spec.md` text; `sha256(DecompositionEngine(phase=ProjectPhase.POC).decompose(t4).to_build_package(t4)) == "23b30358e1a79b600a57b56e3a47ae7bbdf42fe3297f44e48b60ea869b8c4982"` and `plan.assumed_routes == []`. **Executor:** before editing any code, run this computation at bf78908 and confirm both SHAs in tests 4 and 5. If either differs, stop and report.
6. `test_spec_without_api_section_gets_api_key`: `md = "# Dense Architecture Specification\n\n## Purpose\n- simple weather web app for a training demo\n- user picks one of 10 major cities from a dropdown\n- sees the current temperature, conditions, humidity and wind\n\n## Tech Stack\n- Python\n"`. The package's `yaml.safe_load(...)["spec"]["api"]` has length 2, both entries start with `"ASSUMED ROUTE: "`, and `api[1]` does **not** contain `"500"` (no secret declared). `"502"` is also absent (no upstream hint).
7. `test_markdown_and_dict_show_assumed_routes`: `"## Assumed Routes\n- " + EXPECTED_MVP[0]` is in `plan.to_markdown()`; `plan.to_dict()["assumed_routes"] == EXPECTED_MVP`; `json.dumps(plan.to_dict())` does not raise.
8. `test_api_decompose_route_returns_assumed_routes`: `monkeypatch.setattr(webapp, "_global_config", ProviderConfig(type=ProviderType.REGEX))`; `webapp.app.config["TESTING"] = True`; POST `/api/decompose` with `{"spec_text": MD, "phase": "poc", "sid": uuid.uuid4().hex}`. Assert status 200, `body["wave_plan"]["assumed_routes"] == EXPECTED_MVP`, `EXPECTED_MVP[0].replace('"', '\\"') in body["build_package"]`, and `"## Assumed Routes" in body["markdown"]`.

### 10.3 `architect/tests/test_builder_validate_examples.py` (27 tests)

`COPY` = template-copy fixture text, `GOOD` = good-owner fixture text, `S = ["OPENWEATHER_API_KEY"]`.

1. `test_template_copy_rejected_names_example_com`: `r = validate_generated_code(COPY, "python", S, check_examples=True)`; `r.startswith("it contains 'example.com', which comes from the example file shape")`.
2. `test_example_checks_are_opt_in`: `validate_generated_code(COPY, "python", S) is None` (this documents backward compatibility and the original bug).
3. `test_each_marker_rejected` (parametrized, 7 cases, `(code, label)`):
   - `("U = 'https://api.example.com/v1'\n", "example.com")`
   - `("K = 'EXAMPLE_API_KEY'\n", "EXAMPLE_API_KEY")`
   - `("U = '/api/items'\n", "/api/items")`
   - `("T = 'Item lookup'\n", "Item lookup")`
   - `("def get_thing():\n    return 1\n", "get_thing")`
   - `("class Thing:\n    pass\n", "class Thing")`
   - `("N = '<RESOURCE>'\n", "<RESOURCE>")`

   Assert `repr(label)` is in `validate_generated_code(code, "python", None, check_examples=True)`.
4. `test_noun_markers_exempt_when_spec_uses_noun` (parametrized, 3 cases, `(code, spec_text)`):
   - `("U = '/api/items'\n", "GET /api/items lists items")`
   - `("T = 'Item lookup'\n", "an item catalogue")`
   - `("class Thing:\n    pass\n", "tracks things")`

   Each gives `None`.
5. `test_blueprint_named_items_is_accepted`: `validate_generated_code("from flask import Blueprint\nbp = Blueprint('items', __name__)\n", "python", None, check_examples=True) is None`.
6. `test_route_owner_requires_bp`: `validate_generated_code("x = 1\n", "python", None, route_owner_paths=["/"])` contains `"bp = Blueprint('app_routes', __name__)"`.
7. `test_route_owner_requires_every_route`: code `"from flask import Blueprint\nbp = Blueprint('app_routes', __name__)\n\n\n@bp.get('/')\ndef index():\n    return 'x'\n"` with paths `["/", "/api/weather"]`: the reason contains `"not defined: /api/weather"` and `"@bp.get('/api/weather')"`.
8. `test_route_owner_accepts_route_decorator_variants`: code `"from flask import Blueprint\nbp = Blueprint('app_routes', __name__)\n\n\n@bp.route('/', methods=['GET'])\ndef index():\n    return 'x'\n\n\n@bp.route(\"/api/weather\")\ndef w():\n    return 'y'\n"` with paths `["/", "/api/weather"]` gives `None`.
9. `test_route_owner_requires_secret_read_when_calling_upstream`: code
   `"import requests\nfrom flask import Blueprint\nbp = Blueprint('app_routes', __name__)\n\n\n@bp.get('/')\ndef index():\n    return 'x'\n\n\n@bp.get('/api/weather')\ndef w():\n    return requests.get('https://u.invalid', timeout=5).text\n"`
   with paths `["/", "/api/weather"]`. With `S`, the reason contains `"os.environ.get('OPENWEATHER_API_KEY')"`. With `secret_names=None`, the result is `None`.
10. `test_route_owner_checks_off_when_paths_none`: `validate_generated_code("x = 1\n", "python", None, check_examples=True) is None`.
11. `test_good_owner_fixture_passes_all_checks`: `validate_generated_code(GOOD, "python", S, check_examples=True, spec_text="", route_owner_paths=["/", "/api/weather"]) is None`.
12. `test_template_placeholders_match_set`: for every `*.txt` in `architect/builder_templates`, every `re.findall(r"<([A-Z][A-Z0-9_]*)>", text)` token is in `builder._TEMPLATE_PLACEHOLDERS`.
13. `test_templates_have_no_old_example_names`: no template text contains any of `"example.com"`, `"get_thing"`, `"getThing"`, `"class Thing"`, `"/api/items"`, `"Item lookup"`, `"EXAMPLE_API_KEY"`, `"'result': 'value'"`, `"result: 'value'"`, `"'/path'"`.
14. `test_verbatim_python_template_copies_fail` (parametrized, 5 cases: `handler`, `service`, `model`, `config`, `middleware`): `validate_generated_code(_load_shape_template(t, "python"), "python", None, check_examples=True) is not None`.
15. `test_middleware_python_template_is_used`: `_load_shape_template("middleware", "python") == open(builder_templates/middleware_python.txt).read().strip()` and `"requests.get" not in` it.

### 10.4 `architect/tests/test_builder_route_owner.py` (14 tests)

Copy the `_isolate_imports` autouse fixture and the `_client(ws)` helper from `test_builder_weather_run1_replay.py`. Scripted client:
```python
class _ByTarget:
    def __init__(self, outputs):  # outputs: {target_relpath: [str, ...]}; missing targets get "import os\n"
        self.outputs = {k: list(v) for k, v in outputs.items()}
        self.prompts = {}
    def generate(self, prompt):
        target = re.search(r"^Target file: (\S+)$", prompt, re.M).group(1)
        self.prompts.setdefault(target, []).append(prompt)
        queue = self.outputs.get(target)
        return queue.pop(0) if queue else "import os\n"
```
`HEALTH_OK = "from flask import Blueprint\n\nbp = Blueprint('health_handler', __name__)\n"`. MVP builds use `FIX/"build_routes_mvp"/"build-package.yaml"` and set `src/health-handler.py: [HEALTH_OK]`.

1. `test_parse_backfills_assumed_routes`: `pkg = parse_build_package(MVP)`; `pkg.spec["api"][0] == "/healthz endpoint"`; `pkg.spec["api"][-2:] == EXPECTED_MVP`; `pkg.assumed_routes == EXPECTED_MVP`; `pkg.route_owner is None` (assignment happens only in `run_build`); `pkg.secret_env == ["OPENWEATHER_API_KEY"]`.
2. `test_parse_leaves_real_route_package_unchanged`: `pkg = parse_build_package(build_run1)`; `pkg.assumed_routes == []`; `pkg.spec["api"] == yaml.safe_load(open(build_run1))["spec"]["api"]`.
3. `test_parse_does_not_duplicate_assumed_lines`: write a tmp YAML equal to the MVP data with `spec.api` extended by `EXPECTED_MVP` (via `yaml.safe_dump`). Parse it: `len(pkg.spec["api"]) == 5` and `pkg.assumed_routes == EXPECTED_MVP`.
4. `test_run_build_synthesizes_app_routes_owner`: run with `{"src/app-routes.py": [GOOD], "src/health-handler.py": [HEALTH_OK]}`. Assert:
   - the `build:start` payload `total_components == 8`
   - `(ws/"src"/"app-routes.py").read_text() == GOOD`
   - the `build:component:done` payload for `app-routes` has `attempts == 1`
   - `len(client.prompts["src/app-routes.py"]) == 1`
5. `test_owner_prompt_sections_in_order`: from test 4's app-routes prompt `p`. Assert these are in `p`:
   - `"- " + EXPECTED_MVP[0]`
   - `"- " + EXPECTED_MVP[1]`
   - `"Upstream API facts from the spec:\n- The spec names no upstream URL. The credential variable OPENWEATHER_API_KEY identifies the provider"`
   - `"- Lines that start with ASSUMED ROUTE are the route contract"`
   - `"- The app shell already serves GET /healthz. Do not define it.\n"`

   Also assert `p.index("Application spec (this file must implement all of it):") < p.index("Upstream API facts from the spec:") < p.index("Rules for this file:") < p.index("External API credential:")`. Finally assert `"Implement every other route in the API section" not in p` and `p.endswith("Produce src/app-routes.py now.")`.
6. `test_other_handler_prompt_defers_routes`: the health-handler prompt `h` from the same build contains `"Every HTTP route, including GET /, is served by src/app-routes.py."` and `"bp = Blueprint('health_handler', __name__)"`. It does not contain `"Application spec (this file must implement all of it):"` and does not contain `"ASSUMED ROUTE"`.
7. `test_owner_prefers_non_health_handler`: inline YAML:
   ```yaml
   metadata: {name: w, max_parallelism: 1}
   spec:
     purpose: ["simple weather web app", "user picks one of 10 major cities from a dropdown"]
     api: ["/healthz endpoint"]
     tech_stack: ["Python 3.12"]
   dag:
     health-handler: {type: handler, wave: 0, constraints: [], prompt: "p"}
     weather-handler: {type: handler, wave: 1, constraints: [], prompt: "p"}
   ```
   Paths must be `["/", "/api/weather"]` for that spec. Run with outputs `{"src/weather-handler.py": [GOOD], "src/health-handler.py": [HEALTH_OK]}`. Assert `total_components == 2`, `src/app-routes.py` does not exist, and `"Lines that start with ASSUMED ROUTE are the route contract" in client.prompts["src/weather-handler.py"][0]`.
8. `test_template_copy_is_rejected_and_retried`: MVP build with `{"src/app-routes.py": [COPY, COPY, GOOD], ...}`. With `ps = client.prompts["src/app-routes.py"]`, assert:
   - `len(ps) == 3`
   - `ps[1] == ps[0] + "\n\nYour previous output was rejected: it contains 'example.com', which comes from the example file shape, not from the spec; replace every example name, URL and <UPPER_CASE> token with what the spec says. Output the complete corrected file now, following every instruction above."`
   - `ps[2] == ps[1]` (the retry prompt is not cumulative, and the reason is the same)
   - the file equals GOOD
   - the done payload has `attempts == 3`
9. `test_owner_fails_after_three_rejections`: `{"src/app-routes.py": [COPY, COPY, COPY], ...}`. One `build:component:error` for `app-routes` with `attempts == 3` and `"example.com" in error`; `src/app-routes.py` does not exist; the last event is `build:complete`.
10. `test_built_owner_serves_contract`: MVP build with GOOD, then `c = _client(ws)`. Assert:
    - `c.get("/healthz").status_code == 200`
    - `/` gives 200, and the HTML contains `'<select id="city">'`, has `count("<option") == 10`, and does not contain `'id="clock"'`
    - `/api/weather` gives `(400, {"error": "city is required"})`
    - `/api/weather?city=London` with no key gives 500
    - with `monkeypatch.setenv("OPENWEATHER_API_KEY", "dummy-test-value")` and `patch("requests.get", return_value=_resp(401, {"cod": 401}))`: `(502, {"error": "upstream unavailable"})`
    - with a mocked 200 `{"main": {"temp": 11.2, "humidity": 81}, "weather": [{"description": "light rain"}], "wind": {"speed": 4.1}}`: the JSON equals `{"temperature": 11.2, "conditions": "light rain", "humidity": 81, "wind": 4.1}`

    `_resp` is copied from the replay test.
11. `test_javascript_package_gets_no_route_owner`: inline YAML like test 7 but `tech_stack: ["Language: JavaScript (ES2022)"]` and only `weather-handler`. `parse_build_package(...).assumed_routes` has length 2. `run_build` with a MagicMock returning `"```javascript\nconsole.log('ok');\n```"` makes exactly 1 generate call, the prompt does not contain `"Rules for this file:"`, and `src/app-routes.js` does not exist.
12. `test_handler_attempt_budget_is_three`: inline Python package without purpose, `dag: {h-handler: {type: handler, wave: 0, constraints: [], prompt: "p"}}`. Outputs `["def f(:\n", "def f(:\n", "import os\n"]` give 3 prompts and done `attempts == 3`.
13. `test_default_role_prompt_unchanged_by_new_kwargs`: for the build_run1 `weather-handler` component, `wrap_prompt(comp, "python", "Python 3.12", ["flask", "requests"], "src/weather-handler.py", spec=pkg.spec) == wrap_prompt(..., route_role=None, owner_relpath=None)`.
14. `test_build_start_event_lists_assumed_routes`: the MVP build's `build:start` payload has `["assumed_routes"] == EXPECTED_MVP`. A build_run1 build (all outputs `"import os\n"`) has a `build:start` payload without the key `"assumed_routes"`.

### 10.5 Existing tests

All existing tests must pass unmodified, except the two in Section 8. Specifically re-verify:
- `test_builder_weather_run1_replay.py`: `weather-handler-v2` is accepted on the first try, and service/test still get 2 attempts.
- `test_builder_handler_prompt.py::test_run_build_defaults_runtime_from_language`: still 6 prompts.
- `test_builder_validate_retry.py`: all tests.
- `test_builder_python_shim.py::test_run_build_python_writes_shim_and_dockerfile`: no purpose, so no owner.
- `test_secret_env_gate.py::test_wrap_prompt_credentials`.
- `test_wrap_prompt.py` (all four).
- `test_fstring_js_check.py`.

---

## 11. Edge cases (required behavior)

| Case | Behavior |
|---|---|
| `spec.api` has a real route (`GET /`, `GET /api/x`, any verb + non-`/healthz` path) | No assumed lines anywhere; no route owner; default handler prompts. Example checks still run (with exemptions); handlers get 3 attempts. |
| `spec.api` has only `/healthz` lines or prose | Contract derived when Purpose has non-noise text. |
| No Purpose text (missing, only `PoC scope —`, only `[partially specified`) | `[]`. Behavior identical to today (known limitation: the original failure mode remains for such specs). |
| No `## API` section at all | Decompose adds an `api:` key holding the assumed lines; Build backfill adds `spec["api"]`. |
| YAML already holds `ASSUMED ROUTE:` lines (learner-edited) | Not duplicated; the edited lines are the contract; `assumed_route_paths` reads the paths from them. |
| YAML holds both `ASSUMED ROUTE:` lines and real routes | `has_real_routes` wins: `assumed_routes == []`, no owner, and the ASSUMED lines are passed through as ordinary API lines. |
| JS stack | Assumed lines added at Decompose/backfill; no owner; prompts unchanged apart from Fix 4; JS validation unchanged. |
| Python, no handler, or only health handlers | Synthesized `app-routes` handler appended to the last wave (or a new wave 0 when the DAG is empty). |
| Several non-health handlers | The first in wave/YAML order owns the routes; the rest get the "other" rules. |
| Spec names the cities | They are in the Purpose/API excerpt; the owner rule says to take the list from the spec. |
| Spec gives only a count ("10 major cities") | The owner chooses the names; the rule requires exactly N entries in one module-level list (Q1). |
| Spec has no upstream URL but declares a secret | Upstream facts fallback line names the variable as the provider hint (Q2). |
| Deploy routes (`/deploy`, `/deploy/render`) | Call `parse_build_package` only: the backfill touches the in-memory `spec` only; owner assignment never runs there; deploy output unchanged. |

---

## 12. Files to change (complete list)

| File | Change |
|---|---|
| `architect/route_contract.py` | NEW (Section 4) |
| `architect/wave_plan.py` | `assumed_routes` field, `to_dict`, `to_markdown`, `to_build_package` (Section 5.1) |
| `architect/decomposer.py` | import + compute + pass (Section 5.2) |
| `architect/templates/decompose.html` | card + render JS (Section 5.4) |
| `architect/builder.py` | Sections 6.1-6.6 |
| `architect/builder_templates/*.txt` | 8 rewritten + `middleware_python.txt` new (Section 7) |
| `architect/tests/test_builder_handler_prompt.py` | the 2 intentional re-baselines (Section 8) |
| `architect/tests/fixtures/build_routes_mvp/*` | 4 new fixtures (Section 9) |
| `architect/tests/test_route_contract.py`, `test_decompose_assumed_routes.py`, `test_builder_validate_examples.py`, `test_builder_route_owner.py` | NEW (Section 10) |

Not touched: `webapp.py`, `deployer.py`, `intake.py`, `llm_judge.py`, `decompose_patterns.py`, `build.html`, deploy templates, any course module / `deploy-landing` / unlock-gate / Part 5 lock file.

---

## 13. Acceptance KPIs

1. `python -m pytest architect/tests -q` gives **403 passed, 2 failed**, and the only failures are `test_analyzer.py::TestAmbiguityDetection::test_detects_simple` and `::test_detects_etc`.
2. `derive_assumed_routes(<reproduction spec>) == EXPECTED_MVP` (exact string equality).
3. Byte identity: the weather_t4 package SHA `23b30358…4982` is unchanged. The MVP package minus its ASSUMED lines has SHA `dacea3c3…b781`. The golden-prompt diff touches only the shape label and body.
4. All 5 Python templates, copied verbatim, are rejected; the replay copy is rejected with the `example.com` reason and retried; the owner gets at most 3 attempts.
5. `git diff --stat` lists only the files in Section 12, and `architect/test_results.json` is restored.

Future (not in this change): an intake follow-up question asking for routes and an upstream URL when `api.endpoints` has no verb+path; a composition wave that generates `app.py`; JS route ownership.

---

## 14. Live verification plan (no real key, ever)

Run on the architect host that serves the course (EC2 `i-0ce74e74a6d36f20b` via SSM, Ollama `gemma4:e4b`), after deploying this branch and restarting the architect service.

1. Open `/architect/decompose`, paste the contents of `architect/tests/fixtures/build_routes_mvp/spec.md` into "Upload Spec", phase **PoC**, and click Run Decompose. Expect the "Assumed Routes" card with exactly the two `EXPECTED_MVP` lines. Download the build package and confirm `spec.api` ends with the same two lines.
2. Build A (new package): paste the downloaded YAML on `/architect/build` and start it. Build B (old package, backfill path): POST `/architect/build/start` with `{"package_text": <contents of build_routes_mvp/build-package.yaml>}`.
3. For each run, `GET /architect/build/status?run=<id>`:
   - `build:start` payload has `assumed_routes` (2 lines) and `total_components` = DAG size + 1 when no non-health handler exists.
   - `app-routes` reaches `build:component:done` with `attempts <= 3`.
   - Record the attempts and any rejection reasons from the service log (`[Builder] app-routes: attempt N rejected: ...`).
4. On the host, in `architect/workspaces/<id>/`:
   - `grep -nE -i "example\.com|get_thing|class Thing|item lookup|/api/items|<RESOURCE>" src/app-routes.py` prints nothing.
   - `grep -n "bp = Blueprint" src/app-routes.py` prints a match.
5. Run the built app locally on the host with a dummy key only:
   ```bash
   cd architect/workspaces/<id>
   OPENWEATHER_API_KEY=dummy-not-a-real-key PORT=3999 python src/app.py &
   curl -s -o /dev/null -w '%{http_code}\n' localhost:3999/healthz          # expect 200
   curl -s localhost:3999/ | grep -c '<option'                             # expect 10
   curl -s localhost:3999/ | grep -o '<select id="city"'                   # expect a match
   curl -s -w '\n%{http_code}\n' 'localhost:3999/api/weather'              # expect JSON error, 400
   curl -s -w '\n%{http_code}\n' 'localhost:3999/api/weather?city=London'  # expect JSON {"error": ...} with 4xx/5xx (502 per contract; OpenWeather rejects the dummy key with 401)
   kill %1
   ```
   Pass: `/healthz` 200; `/` is the generated page, not the "Hello, World!" fallback and not "Item lookup"; both `/api/weather` calls return a JSON body with an `error` key and a non-200 status. Never export or paste a real key; never run the k8s deploy for this check (deploy flow is unchanged and out of scope).
6. Record the per-run attempt counts and pass/fail in the PR description. A failure in step 3 or 4 with `gemma4:e4b` after 3 attempts is a model-capability finding to report, not a reason to loosen validation.

---

## 15. Open questions (only the user can answer)

- **Q1 (city names):** the reproduction spec says "10 major cities" without naming them. As specified, the route owner (LLM) chooses the 10 names, and nothing records them in the spec. Accept this for the PoC, or should the contract or intake capture an explicit list?
- **Q2 (upstream URL):** the reproduction package has no OpenWeather URL anywhere; only the env-var name `OPENWEATHER_API_KEY` points to the provider. As specified, the owner infers the provider from that name. Accept, or should Decompose also emit an `ASSUMED UPSTREAM:` line (that would need a vendor table, i.e. hard-coding, which the brief disallows)?
- **Q3 (attempt budget):** the brief said "raise `_MAX_ATTEMPTS` to 3". This spec applies 3 to handler components and keeps 2 for the other types, because two existing tests pin 2 attempts for services and the brief also requires existing tests to stay green. If a global 3 is wanted, those two tests (`test_builder_validate_retry.py::test_two_rejected_outputs_fail_component_without_writing_file`, `test_builder_weather_run1_replay.py::test_replay_strips_token_and_rejects_stub_text`) must also be re-baselined (attempt counts 2 -> 3, scripted outputs extended).
