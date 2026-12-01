"""Derive an assumed PoC route contract from a dense spec (pure, stdlib only).

When a spec's API section names no real routes, a minimal contract is derived from the Purpose:
a GET / page and one JSON endpoint. Heuristics (all deterministic, no LLM):

- Resource noun: the word before app/page/site/demo/dashboard/tool/service/tracker/viewer/lookup/
  finder/portal, skipping adjectives and stack words, singularized (fallback `data`).
- Input control: the first Purpose-then-API line naming a dropdown/select/picker, or a text
  input/field/box (fallback text input).
- Query parameter: plural noun after a count, else `<noun> name`, else the word before a
  preposition (fallback `q`).
- JSON keys: the list after sees/shows/displays/presents/returns.
- 500 clause when a `Secret env var:` is declared; 502 clause when an upstream is hinted.
"""

import re

ASSUMED_PREFIX = "ASSUMED ROUTE: "
SHELL_PATHS = ("/healthz",)

_NOISE_PREFIXES = ("PoC scope —", "Not required / out of scope")
_NOISE_SUBSTRING = "[partially specified"

_ROUTE_RE = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\s+(/[^\s,;)\"']*)")
_BARE_API_RE = re.compile(r"(?:^|[\s:(])(/api/[^\s,;)\"']*)")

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
_NEGATED_UPSTREAM_RE = re.compile(
    r"\b(?:no|without|zero|not\s+using|never\s+calls?)\s+(?:any\s+)?(?:external|third[- ]party|upstream)"
    r"(?:\s+\w+)?",
    re.IGNORECASE,
)


def _has_upstream_hint(line) -> bool:
    return bool(_UPSTREAM_HINT_RE.search(_NEGATED_UPSTREAM_RE.sub(" ", str(line))))


def _clean(items) -> list[str]:
    kept: list[str] = []
    for x in items or []:
        s = str(x).strip()
        if not s or s.startswith(_NOISE_PREFIXES) or _NOISE_SUBSTRING in s:
            continue
        kept.append(s)
    return kept


def _route_path(raw: str) -> str:
    return raw.split("?", 1)[0].rstrip(".:") or "/"


def _singular(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("ches", "shes", "xes", "sses")):
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    return word


def _is_plural(tok) -> bool:
    return (len(tok) >= 4 and tok.endswith("s") and not tok.endswith("ss")
            and tok not in _NOT_PLURAL and tok not in _NOUN_SKIP)


def _tokens(line) -> list[str]:
    return re.findall(r"[a-z]+|\d+", line.lower())


def _count_value(tok) -> int | None:
    return int(tok) if tok.isdigit() else _NUMBER_WORDS.get(tok)


def _count_phrase(tokens) -> tuple[int, str, str] | None:
    for i in range(len(tokens)):
        n = _count_value(tokens[i])
        if n is None or n < 2:
            continue
        for j in range(i + 1, min(i + 4, len(tokens))):
            if _is_plural(tokens[j]):
                return (n, _singular(tokens[j]), " ".join(tokens[i + 1:j + 1]))
    return None


def _resource_noun(purpose) -> str:
    for line in purpose:
        for m in _APP_NOUN_RE.finditer(line):
            cand = m.group(1).lower()
            if cand not in _NOUN_SKIP and not cand.isdigit():
                return _singular(cand)
    return _FALLBACK_NOUN


def _input(scope) -> tuple[str | None, str, int | None, str | None]:
    control = None
    param = None
    count = None
    plural_phrase = None
    input_line = None
    for line in scope:
        if _SELECT_RE.search(line):
            control, input_line = "select", line
            break
        if _TEXT_RE.search(line):
            control, input_line = "text", line
            break
    if input_line is not None:
        toks = _tokens(input_line)
        cp = _count_phrase(toks)
        if cp:
            count, param, plural_phrase = cp
        if param is None:
            for k in range(1, len(toks)):
                if toks[k] in ("name", "names") and toks[k - 1] not in _PARAM_SKIP:
                    param = _singular(toks[k - 1])
                    break
        if param is None:
            for k in range(1, len(toks)):
                if (toks[k] in _PARAM_PREPOSITIONS and toks[k - 1] not in _PARAM_SKIP
                        and not toks[k - 1].isdigit()):
                    param = _singular(toks[k - 1])
                    break
    if param is None:
        param = _FALLBACK_PARAM
    if count is None and control == "select":
        for line in scope:
            cp = _count_phrase(_tokens(line))
            if cp and cp[1] == param:
                count, plural_phrase = cp[0], cp[2]
                break
    return control, param, count, plural_phrase


def _fields(scope) -> list[str]:
    for line in scope:
        m = _DISPLAY_RE.search(line)
        if not m:
            continue
        segment = _FIELD_CUT_RE.split(m.group(1), maxsplit=1)[0]
        fields: list[str] = []
        for item in _FIELD_SPLIT_RE.split(segment):
            words = [w for w in re.findall(r"[a-z][a-z0-9]*", item.lower()) if w not in _FIELD_SKIP]
            if words:
                f = "_".join(words)
                if f not in fields:
                    fields.append(f)
        if fields:
            return fields[:_MAX_FIELDS]
    return []


def _all_lines(spec) -> list[str]:
    lines: list[str] = []
    for value in (spec or {}).values():
        if isinstance(value, list):
            lines.extend(_clean(value))
    return lines


def is_real_route_line(line) -> bool:
    s = str(line)
    if s.startswith(ASSUMED_PREFIX):
        return False
    return (any(_route_path(m.group(2)) not in SHELL_PATHS for m in _ROUTE_RE.finditer(s))
            or any(_route_path(m.group(1)) not in SHELL_PATHS for m in _BARE_API_RE.finditer(s)))


def has_real_routes(api_lines) -> bool:
    return any(is_real_route_line(x) for x in api_lines or [])


def assumed_route_paths(lines) -> list[str]:
    paths: list[str] = []
    for line in lines:
        if not str(line).startswith(ASSUMED_PREFIX):
            continue
        for m in _ROUTE_RE.finditer(str(line)):
            p = _route_path(m.group(2))
            if p not in SHELL_PATHS and p not in paths:
                paths.append(p)
    return paths


def upstream_fact_lines(spec: dict) -> list[str]:
    facts: list[str] = []
    for line in _all_lines(spec):
        if line.startswith(ASSUMED_PREFIX) or line.startswith("Secret env var:"):
            continue
        if _has_upstream_hint(line) and line not in facts:
            facts.append(line)
    return facts


def derive_assumed_routes(spec: dict) -> list[str]:
    spec = spec or {}
    api_raw = [str(x) for x in (spec.get("api") or [])]
    if any(x.startswith(ASSUMED_PREFIX) for x in api_raw) or has_real_routes(api_raw):
        return []
    purpose = _clean(spec.get("purpose"))
    if not purpose:
        return []
    scope = purpose + _clean(api_raw)
    noun = _resource_noun(purpose)
    control, param, count, plural_phrase = _input(scope)
    fields = _fields(scope)
    every = _all_lines(spec)
    has_secret = any(_SECRET_LINE_RE.search(x) for x in every)
    has_upstream = has_secret or any(_has_upstream_hint(x) for x in every)
    if control == "select":
        choices = f"exactly {count} {plural_phrase}" if count else f"{param} options"
        control_part = f'a dropdown (<select id="{param}">) of {choices}'
        trigger = "choosing an option"
    else:
        control_part = f'a text input (<input id="{param}">) and a submit button'
        trigger = "submitting the input"
    human = [f.replace("_", " ") for f in fields]
    if len(human) >= 2:
        shows = ", ".join(human[:-1]) + " and " + human[-1]
    elif len(human) == 1:
        shows = human[0]
    else:
        shows = "the result"
    if control is None:
        query = f"/api/{noun}"
        page = f"{ASSUMED_PREFIX}GET / returns an HTML page that calls GET {query} on load and shows {shows}."
    else:
        query = f"/api/{noun}?{param}=<name>"
        page = f"{ASSUMED_PREFIX}GET / returns an HTML page with {control_part}; {trigger} calls GET {query} and shows {shows}."
    if len(fields) >= 2:
        json_part = "with JSON keys " + ", ".join(f'"{f}"' for f in fields)
    elif len(fields) == 1:
        json_part = f'with JSON key "{fields[0]}"'
    else:
        json_part = f"with a JSON object describing the {noun}"
    api = f"{ASSUMED_PREFIX}GET {query} returns status 200 {json_part}"
    if "temperature" in fields:
        api += " with temperature in degrees Celsius (metric units)"
    if control is not None:
        api += f'; a missing or empty {param} returns 400 with JSON {{"error": "{param} is required"}}'
    if has_secret:
        api += '; a missing API key returns 500 with JSON {"error": "API key not configured"}'
    if has_upstream:
        api += '; an upstream failure returns 502 with JSON {"error": "upstream unavailable"}'
    api += "."
    return [page, api]
