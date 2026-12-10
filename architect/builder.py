"""Wave-parallel build orchestrator for Stage 3 of the architect.

Reads a build-package YAML produced by Decompose, wraps each component prompt
with type/language-specific shape examples, dispatches to local Ollama wave-by-wave,
post-processes output, writes files into a workspace, and assembles the project skeleton.
"""

import ast
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any
import yaml
import requests

from .route_contract import ASSUMED_PREFIX, assumed_route_paths, derive_assumed_routes, has_real_routes, upstream_fact_lines


@dataclass
class BuildPackage:
    metadata: dict
    spec: dict
    waves: list[list[dict]]
    language: str
    spec_slug: str  # K8s/DNS-safe slug derived from metadata.name; used as the resource-name root
    secret_env: list[str] = field(default_factory=list)
    assumed_routes: list[str] = field(default_factory=list)
    route_owner: str | None = None


_SLUG_RE = re.compile(r"[^a-z0-9-]+")


_TS_ERROR = "Unsupported language 'typescript' in tech_stack; supported: Python (Flask) or JavaScript (Node/Express)"
_EXPLICIT_LANG_RE = re.compile(r"\blanguage\b\s*[:=\-]\s*([A-Za-z.+#]+)", re.IGNORECASE)
_PY_TOKENS = {"python", "py", "python3"}
_JS_TOKENS = {"javascript", "js", "node", "nodejs", "node.js"}
_PY_RE = re.compile(r"\b(python3?|flask|django|fastapi)\b", re.IGNORECASE)
_JS_RE = re.compile(r"\b(javascript|node(?:\.js|js)?|express)\b|(?<![\w.])js\b", re.IGNORECASE)
_TS_RE = re.compile(r"\btypescript\b", re.IGNORECASE)


def _detect_language(tech_stack_lines: list[str]) -> str:
    for line in tech_stack_lines:
        m = _EXPLICIT_LANG_RE.search(line)
        if not m:
            continue
        token = m.group(1).lower()
        if token in _PY_TOKENS:
            return "python"
        if token in _JS_TOKENS:
            return "javascript"
        raise ValueError(
            f"Unsupported language '{token}' in tech_stack; supported: Python (Flask) or JavaScript (Node/Express)"
        )
    joined = " ".join(tech_stack_lines)
    py = _PY_RE.search(joined)
    js = _JS_RE.search(joined)
    if py and js:
        return "python" if py.start() < js.start() else "javascript"
    if py:
        return "python"
    if js:
        return "javascript"
    if _TS_RE.search(joined):
        raise ValueError(_TS_ERROR)
    raise ValueError(
        f"Could not detect a programming language in tech_stack {tech_stack_lines!r}. "
        "Add a line such as 'Python 3 with Flask' or 'JavaScript (Node/Express)' to the Tech Stack section."
    )


def _slugify(name: str) -> str:
    """Produce a K8s/DNS-safe slug: lowercase, hyphenated, no leading/trailing hyphens."""
    s = _SLUG_RE.sub("-", name.lower()).strip("-")
    if not s:
        raise ValueError(f"name slugifies to empty string: {name!r}")
    return s[:40]  # K8s name limit is 63; leave headroom for run-suffix


_OBJECTIVE_RE = re.compile(r"Objective:\s*(.+)", re.IGNORECASE)


def _derive_name_from_purpose(purpose_lines: list[str]) -> str | None:
    """Best-effort name derivation when metadata.name is absent.

    Looks for an 'Objective:' line in the spec's purpose and extracts the first
    few significant words. e.g. 'Objective: Ship a team task tracker for ...'
    -> 'team-task-tracker'.
    """
    skip_words = {"a", "an", "the", "build", "ship", "create", "make", "for", "of", "to", "and", "or"}
    for line in purpose_lines:
        m = _OBJECTIVE_RE.search(str(line))
        if not m:
            continue
        words = re.findall(r"[A-Za-z][A-Za-z0-9]*", m.group(1).lower())
        kept = [w for w in words if w not in skip_words][:4]
        if kept:
            return "-".join(kept)
    return None


_CREDENTIAL_SEGMENTS = {
    "KEY", "APIKEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "PWD",
    "APPID", "CREDENTIAL", "CREDENTIALS",
}
_NOT_CREDENTIAL_NAMES = {"YOUR_API_KEY", "EXAMPLE_API_KEY"}
_SECRET_MARKER_RE = re.compile(
    r"\bSecret env var:\s*(?:([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*)\b|(none)\b)"
)
_GENERIC_SECRET_NAMES = {"API_KEY", "APIKEY", "SECRET_KEY", "TOKEN", "KEY", "PASSWORD", "SECRET"}
_API_KEY_LIKE_RE = re.compile(r"(?:^|_)(?:API_?KEY|APIKEY|APPID|API_?TOKEN)$")
_UPPER_SNAKE_RE = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")


def _is_credential_name(n: str) -> bool:
    up = n.upper()
    if up in _NOT_CREDENTIAL_NAMES:
        return False
    return any(seg in _CREDENTIAL_SEGMENTS for seg in up.split("_"))


def _secret_env_names(spec: dict, dag: dict) -> list[str]:
    texts: list[str] = []
    for items in (spec or {}).values():
        if isinstance(items, list):
            texts.extend(str(x) for x in items)
    for comp in (dag or {}).values():
        if not isinstance(comp, dict):
            continue
        texts.extend(str(x) for x in (comp.get("constraints") or []))
        if comp.get("prompt"):
            texts.append(str(comp["prompt"]))
    markers: list[str] = []
    any_marker = False
    for text in texts:
        for m in _SECRET_MARKER_RE.finditer(text):
            any_marker = True
            if m.group(1) and m.group(1).lower() != "none":
                markers.append(m.group(1))
    if any_marker:
        return list(dict.fromkeys(markers))
    found: list[str] = []
    for text in texts:
        for tok in _UPPER_SNAKE_RE.findall(text):
            if _is_credential_name(tok) and tok not in _GENERIC_SECRET_NAMES:
                found.append(tok)
    return list(dict.fromkeys(found))


def parse_build_package(path: str) -> BuildPackage:
    with open(path, "r") as f:
        data = yaml.safe_load(f)

    metadata = data.get("metadata", {})
    spec = data.get("spec", {})
    backfill = derive_assumed_routes(spec)
    if backfill:
        spec = {**spec, "api": [*(spec.get("api") or []), *backfill]}
        print(f"[Builder] API section names no routes; added {len(backfill)} assumed route line(s)",
              file=sys.stderr)
    api_lines = [str(x) for x in (spec.get("api") or [])]
    assumed = [] if has_real_routes(api_lines) else [x for x in api_lines if x.startswith(ASSUMED_PREFIX)]
    name = metadata.get("name") or _derive_name_from_purpose(spec.get("purpose", [])) or "app"

    dag = data.get("dag") or {}
    waves_dict: dict[int, list[dict]] = {}
    for component_id, comp in dag.items():
        comp_with_id = {**comp, "id": component_id}
        waves_dict.setdefault(comp["wave"], []).append(comp_with_id)

    waves = [waves_dict[w] for w in sorted(waves_dict.keys())]
    language = _detect_language(spec.get("tech_stack", []))

    return BuildPackage(
        metadata=metadata,
        spec=spec,
        waves=waves,
        language=language,
        spec_slug=_slugify(name),
        secret_env=_secret_env_names(spec, dag),
        assumed_routes=assumed,
    )


_TEMPLATE_DIR = os.path.join(os.path.dirname(__file__), "builder_templates")


def _load_shape_template(component_type: str, language: str) -> str:
    candidate = os.path.join(_TEMPLATE_DIR, f"{component_type}_{language}.txt")
    if not os.path.exists(candidate):
        # Fall back to service template for the language
        candidate = os.path.join(_TEMPLATE_DIR, f"service_{language}.txt")
    with open(candidate, "r") as f:
        return f.read().strip()


_LANG_TO_RUNTIME = {"javascript": "Node 20", "python": "Python 3.12", "typescript": "Node 20"}

# Spec channels a handler sees verbatim, in this order.
_HANDLER_SPEC_SECTIONS = [
    ("purpose", "Purpose"),
    ("api", "API"),
    ("error_handling", "Error Handling"),
    ("data_model", "Data Model"),
    ("security", "Security"),
    ("performance", "Performance"),
]
# Intake auto-fill / dismissal lines carry no build information.
_SPEC_NOISE_PREFIXES = ("PoC scope —", "Not required / out of scope")
# Decompose prompt lines that ask for cross-file imports. Python component files are named with
# hyphens and loaded one by one by the shim, so a component can never import another.
_PROMPT_IMPORT_LINE_PREFIXES = ("Depends on (import, do not implement):", "Dependencies:")

_PY_FILE_RULES = [
    "The app shell loads this file on its own. Other generated files cannot be imported. Do not import project modules, and do not write mock, fake, stub, placeholder or hard-coded stand-in classes or data for them. Implement everything this file needs directly with the allowed packages.",
    'No `if __name__ == "__main__":` block, no example usage, no TODO comments.',
    "Read environment variables inside functions at request time, never at import time. Never log, return or render a secret.",
    "If this file calls the OpenWeather API (api.openweathermap.org), the request must include units=imperial (as a query-string parameter or a params entry) unless the spec names different units. Label temperatures with the matching unit symbol (°F for imperial, °C for metric) and wind speed in mph for imperial.",
]
_PY_HANDLER_RULES = [
    "The app shell already serves GET /healthz. Do not define it.",
    "Implement every other route in the API section in this one Blueprint named `bp`. A route that serves an HTML page returns the whole page as an inline Python string (no render_template, no template or static files).",
    "Return exactly the JSON fields and status codes the spec lists. Copy UI labels, button text and error messages from the spec exactly, with the same capitalisation.",
    "In page JavaScript, put GET parameters in the URL query string as the shape does; a GET fetch() has no body.",
    "Never build HTML pages with f-strings. If the page needs a value, use a plain triple-quoted string with a marker and .replace(); JavaScript template literals like ${x} must not appear inside f-strings.",
    "Pages must show values from the API response exactly as returned: do not convert units or rescale numbers in browser JavaScript; if the field is named temp_f it is already degrees Fahrenheit.",
]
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


def _spec_excerpt(spec: dict) -> str:
    lines: list[str] = []
    for key, title in _HANDLER_SPEC_SECTIONS:
        items = [str(x) for x in (spec.get(key) or []) if not str(x).startswith(_SPEC_NOISE_PREFIXES)]
        if items:
            lines.append(f"{title}:")
            lines.extend(f"- {x}" for x in items)
    return "\n".join(lines)


def wrap_prompt(
    component: dict,
    language: str,
    runtime: str,
    allowed_packages: list[str],
    target_relpath: str,
    spec: dict | None = None,
    secret_names: list[str] | None = None,
    route_role: str | None = None,
    owner_relpath: str | None = None,
) -> str:
    shape = _load_shape_template(component["type"], language)
    if secret_names:
        shape = shape.replace("<SECRET_ENV_VAR>", secret_names[0])
    constraints_block = "\n".join(f"- {c}" for c in component.get("constraints", []))
    if not constraints_block:
        constraints_block = "- (none)"

    component_prompt = component.get("prompt", "").strip()
    extra = ""
    if language == "python":
        component_prompt = "\n".join(
            line for line in component_prompt.split("\n")
            if not line.startswith(_PROMPT_IMPORT_LINE_PREFIXES)
        ).strip()
        component_type = component.get("type")
        # Test files must reach the code under test, so they do not get the no-imports rule.
        rules = ([] if component_type == "test" else _PY_FILE_RULES[:1]) + _PY_FILE_RULES[1:]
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
        extra += "Rules for this file:\n" + "\n".join(f"- {r}" for r in rules) + "\n\n"

    if secret_names:
        accessor = (f"process.env.{secret_names[0]}" if language == "javascript"
                    else f"os.environ.get('{secret_names[0]}')")
        extra += (
            "External API credential: read it only from this environment variable, "
            "spelled exactly: " + ", ".join(secret_names) + ". Use " + accessor
            + " and no other variable name for the API key.\n\n"
        )

    return (
        "You are generating one source file. Output the file CONTENTS ONLY — "
        "no markdown fences, no prose, no explanation, no comments outside the code. "
        "The first character of your response must be the first character of the file.\n\n"
        f"Target file: {target_relpath}\n"
        f"Runtime: {runtime}\n"
        f"Allowed packages (already installed): {', '.join(allowed_packages) if allowed_packages else '(none)'}\n\n"
        "File shape (structure only; replace every name, URL, field and <UPPER_CASE> token with what the spec says):\n"
        f"{shape}\n\n"
        f"Component purpose: {component.get('id', 'unnamed')} ({component.get('type', 'unknown')})\n"
        f"Architecture constraints:\n{constraints_block}\n\n"
        f"Original component prompt: {component_prompt}\n\n"
        f"{extra}"
        f"Produce {target_relpath} now."
    )


class PostProcessError(Exception):
    """Raised when LLM output cannot be cleaned into usable code."""


_FENCE_RE = re.compile(r"```(?:[a-zA-Z0-9_+-]*)?\s*\n(.*?)\n```", re.DOTALL)


# gemma4:e4b sometimes emits a literal "<unusedNN>" vocab token (a normal-type token, so Ollama
# detokenizes it as text) just before end-of-turn. Build run b6cb0a5da5c8 ended 3 of 6 Python
# files with "<unused56>", which made them fail to import. Remove it anywhere in the output.
_GEMMA_UNUSED_TOKEN_RE = re.compile(r"<unused\d+>")


def post_process_output(raw: str) -> str:
    text = _GEMMA_UNUSED_TOKEN_RE.sub("", raw or "").strip()
    if not text:
        raise PostProcessError("LLM returned empty output")

    # If fenced anywhere, take the first fenced block
    fence_match = _FENCE_RE.search(text)
    if fence_match:
        return fence_match.group(1).strip() + "\n"

    # No fence — heuristic: if it starts with code-like content (import/from/class/function/const/let/var/def),
    # accept as-is. Otherwise it's prose and we error.
    code_starters = (
        "import ", "from ", "export ", "const ", "let ", "var ", "function ",
        "class ", "def ", "async ", "#!", "//", "/*", "@", "public ", "private ",
    )
    first_nonblank = next((line for line in text.splitlines() if line.strip()), "")
    if first_nonblank.lstrip().startswith(code_starters):
        return text + "\n"

    raise PostProcessError(
        f"LLM output looks like prose, not code. First line: {first_nonblank[:80]!r}"
    )


# Mirrors the plan's Task 2.2 Step 5 stub grep (plus the single-quote form of the old template's
# stub), so a component that passes this check passes that grep.
_STUB_MARKER_RE = re.compile(r"""\{["']result["']: ?["']value["']\}|TODO|placeholder""")

# The HTML hint attribute on a text box is not stub code, but the local model writes it on every
# retry. Drop it from <input>/<textarea> tags so the stub check below never sees it.
_HTML_PLACEHOLDER_ATTR_RE = re.compile(
    r"""(<(?:input|textarea)\b[^<>]*?)\s+placeholder\s*=\s*(\\?["'])(?:(?!\2).)*?\2""",
    re.IGNORECASE | re.DOTALL,
)


def strip_html_placeholder_attrs(code: str) -> str:
    """Remove placeholder="..." attributes from <input> and <textarea> tags in `code`."""
    previous = None
    while previous != code:
        previous = code
        code = _HTML_PLACEHOLDER_ATTR_RE.sub(r"\1", code)
    return code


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
_BP_DEF_RE = re.compile(r"^bp\s*(?::[^=\n]+)?=\s*Blueprint\(", re.MULTILINE)
_BP_DECORATOR_PATH_RE = re.compile(
    r"""@bp\.(?:get|post|put|patch|delete|route)\(\s*[fFrRbB]?(['"])([^'"]*)\1""")
_URL_PREFIX_RE = re.compile(r"""Blueprint\([^)]*?url_prefix\s*=\s*[fFrRbB]?['"]([^'"]*)['"]""", re.DOTALL)
_ROUTE_DECORATOR_RE = re.compile(r"@\w+\.(?:get|post|put|patch|delete|route)\(")
_EXTERNAL_CALL_RE = re.compile(r"\brequests\.(?:get|post|put|patch|delete|request)\(|\burllib\.request\.|\bhttpx\.")


def find_js_template_in_fstring(source: str) -> list[int]:
    """Line numbers of f-strings that hold HTML/JS and a JavaScript template literal `${...}`."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    lines: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.JoinedStr):
            continue
        text = "".join(v.value for v in node.values
                       if isinstance(v, ast.Constant) and isinstance(v.value, str))
        if "<script" not in text and "`" not in text:
            continue
        for a, b in zip(node.values, node.values[1:]):
            if (isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.endswith("$")
                    and isinstance(b, ast.FormattedValue)):
                lines.add(node.lineno)
                break
    return sorted(lines)


_PCT_SPEC_RE = re.compile(r"%(?:\([^)]*\))?[#0\- +]*(?:\*|\d+)?(?:\.(?:\*|\d+))?[hlL]?[diouxXeEfFgGcrsa%]")


def find_bad_percent_format(source: str) -> list[int]:
    """Line numbers of `"<text>" % value` expressions whose string literal holds a % that is not a valid
    format specifier, so Python raises when the expression runs (typically HTML/CSS/JS text such as
    '100%' or  + '%' next to a %s)."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    lines: set[int] = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod)):
            continue
        left = node.left
        if not (isinstance(left, ast.Constant) and isinstance(left.value, str)):
            continue
        if "%" in re.sub(_PCT_SPEC_RE, "", left.value):
            lines.add(node.lineno)
    return sorted(lines)


_OWM_UNITS_RE = re.compile(r"""units["']?\s*[=:]""")


def find_openweather_without_units(source: str) -> bool:
    """True when the source calls the OpenWeather host but never sets a units parameter (URL query or
    params dict), so the API returns Kelvin and m/s."""
    return "api.openweathermap.org" in source and not _OWM_UNITS_RE.search(source)


_ENV_READ_RES = [
    re.compile(r"""(?:os\.)?environ\.get\(\s*['"](\w+)['"]"""),
    re.compile(r"""(?:os\.)?environ\[\s*['"](\w+)['"]\s*\]"""),
    re.compile(r"""\bgetenv\(\s*['"](\w+)['"]"""),
    re.compile(r"""process\.env\.(\w+)"""),
    re.compile(r"""process\.env\[\s*['"](\w+)['"]\s*\]"""),
]


def _check_env_reads(code: str, language: str, secret_names: list[str] | None) -> str | None:
    reads: list[str] = []
    for rx in _ENV_READ_RES:
        reads.extend(rx.findall(code))
    credential_reads = [n for n in reads if _is_credential_name(n)]
    if not secret_names:
        if credential_reads:
            print(f"[Builder] warning: code reads credential variable(s) {credential_reads} "
                  "but the spec declares none", file=sys.stderr)
        return None
    for bad in credential_reads:
        if bad in secret_names:
            continue
        up = bad.upper()
        if not (_API_KEY_LIKE_RE.search(up) or up in ("API_KEY", "KEY")):
            print(f"[Builder] warning: code reads undeclared credential variable {bad!r}",
                  file=sys.stderr)
            continue
        accessor = (f"process.env.{secret_names[0]}" if language == "javascript"
                    else f"os.environ.get('{secret_names[0]}')")
        return (f"it reads the environment variable {bad!r}, which the spec does not declare; "
                f"the spec's credential variable(s): {', '.join(secret_names)}. "
                f"Read it with {accessor} and use no other name for the API key")
    return None


def _find_example_marker(code: str, spec_text: str) -> str | None:
    for label, rx, exempt in _EXAMPLE_MARKERS:
        if not rx.search(code):
            continue
        if exempt is not None and exempt.search(spec_text or ""):
            continue
        return label
    m = _PLACEHOLDER_RE.search(code)
    return m.group(0) if m else None


def _norm_route_path(path: str) -> str:
    return path[:-1] if len(path) > 1 and path.endswith("/") else (path or "/")


def _check_route_owner(code: str, paths: list[str], secret_names: list[str] | None) -> str | None:
    if not _BP_DEF_RE.search(code):
        return ("the file must create the Flask blueprint at module level as "
                "`bp = Blueprint('app_routes', __name__)`; the app shell registers only module-level "
                "Blueprint objects")
    found = {_norm_route_path(m.group(2)) for m in _BP_DECORATOR_PATH_RE.finditer(code)}
    pm = _URL_PREFIX_RE.search(code)
    if pm:
        prefix = pm.group(1)
        found |= {_norm_route_path(prefix + ("" if f == "/" else f)) for f in list(found)}
    missing = [p for p in paths if _norm_route_path(p) not in found]
    if missing:
        return (f"these routes from the API section are not defined: {', '.join(missing)}; this file owns "
                f"every route, so add a decorator such as @bp.get('{missing[0]}') for each one")
    if secret_names and _EXTERNAL_CALL_RE.search(code):
        reads = {n for rx in _ENV_READ_RES for n in rx.findall(code)}
        if not reads & set(secret_names):
            return ("it calls an external API but never reads the declared credential variable; read it "
                    f"inside the route function with os.environ.get('{secret_names[0]}')")
    return None


def validate_generated_code(code: str, language: str, secret_names: list[str] | None = None, *,
                            check_examples: bool = False, spec_text: str = "",
                            route_owner_paths: list[str] | None = None,
                            forbid_routes: bool = False) -> str | None:
    """Return None if `code` is acceptable, else a one-line reason. Python gets syntax/stub checks;
    both languages get the credential env-var check. Keyword-only, Python-only checks: `check_examples`
    rejects text copied from the example file shapes (markers are exempt when `spec_text` uses the
    same noun); `route_owner_paths` (not None) requires a module-level `bp` and a decorator for every
    listed path; `forbid_routes` rejects any route decorator (for non-owner handlers)."""
    if language != "python":
        m = _PLACEHOLDER_RE.search(code)
        if m:
            return (f"it contains the unreplaced template token {m.group(0)!r}; replace every "
                    "<UPPER_CASE> token with what the spec says")
        return _check_env_reads(code, language, secret_names)
    try:
        ast.parse(code)
    except (SyntaxError, ValueError) as e:
        return f"SyntaxError: {getattr(e, 'msg', str(e))} (line {getattr(e, 'lineno', '?')})"
    flagged = find_js_template_in_fstring(code)
    if flagged:
        return (f"Line {flagged[0]}: HTML/JavaScript is inside an f-string and uses a JavaScript template "
                "literal ${...}. Python reads ${x} as a Python variable x, so the page raises NameError "
                "when served. Do not build HTML with f-strings. Use a plain (non-f) triple-quoted string "
                "with a marker such as __CITY__ and call .replace('__CITY__', value), and use normal "
                "single braces in the JavaScript.")
    bad_pct = find_bad_percent_format(code)
    if bad_pct:
        return (f"Line {bad_pct[0]}: a string is formatted with the % operator but its text contains a literal % "
                "(for example '100%' in CSS or '%' in JavaScript), so Python raises an error when the page is served. "
                "Do not use % formatting or .format() to build HTML. Use a plain triple-quoted string with a marker such as "
                "__OPTIONS__ and call .replace('__OPTIONS__', value), and write % normally in the text.")
    if find_openweather_without_units(code):
        return ("the OpenWeather request has no units parameter, so it returns temperature in Kelvin and wind in m/s. Add units=imperial to the request (for example params={..., 'units': 'imperial'} or &units=imperial in the URL), or the units the spec names, and label the values with the matching unit.")
    m = _STUB_MARKER_RE.search(code)
    if m:
        found = m.group(0)
        if found == "placeholder":
            return ("the word 'placeholder' is forbidden anywhere in the file: not in code, not in "
                    "comments, not in docstrings, not in strings, and not as an HTML placeholder= "
                    "attribute (set the default with value= instead). Write no comments that describe "
                    "missing or assumed data. If the spec fixes a list (for example a set of cities), "
                    "define it directly as a constant in the file")
        if found == "TODO":
            return ("the text 'TODO' is forbidden anywhere in the file, including names such as TODOS "
                    "and titles; rename it")
        return f"it contains the forbidden text {found!r} (no TODOs, placeholders or stub values)"
    if forbid_routes and _ROUTE_DECORATOR_RE.search(code):
        return "This file must not define HTTP routes; the route owner serves them."
    if check_examples:
        found = _find_example_marker(code, spec_text)
        if found:
            return (f"it contains {found!r}, which comes from the example file shape, not from the spec; "
                    "replace every example name, URL and <UPPER_CASE> token with what the spec says")
    if route_owner_paths is not None:
        r = _check_route_owner(code, route_owner_paths, secret_names)
        if r:
            return r
    return _check_env_reads(code, language, secret_names)


class OllamaError(Exception):
    """Raised when Ollama returns an error or is unreachable."""


class OllamaClient:
    def __init__(self, base_url: str, model: str, timeout: int = 180):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def generate(self, prompt: str) -> str:
        try:
            r = requests.post(
                f"{self.base_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                    # Disable gemma4 hidden reasoning (as Decompose does since 1580c6c): it adds
                    # hundreds of unseen tokens per call inside the box's 4096-token context.
                    "think": False,
                    "options": {"temperature": 0.1},
                },
                timeout=self.timeout,
            )
            r.raise_for_status()
        except requests.RequestException as e:
            raise OllamaError(f"Ollama request failed: {e}") from e
        body = r.json()
        print(
            f"[Builder] Ollama {self.model}: done_reason={body.get('done_reason')} "
            f"eval_count={body.get('eval_count')} prompt_eval_count={body.get('prompt_eval_count')}",
            file=sys.stderr,
        )
        return body.get("response", "")


_DOCKERFILE_JS = """FROM node:20-alpine
WORKDIR /app
COPY package.json ./
RUN npm install --omit=dev
COPY src ./src
EXPOSE {port}
CMD ["node", "src/app-server.js"]
"""

_DOCKERFILE_PY = """FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY src ./src
ENV PYTHONUNBUFFERED=1
EXPOSE {port}
CMD ["python", "src/app.py"]
"""


_APP_SERVER_SHIM_JS = '''// Auto-generated entry point. Built by architect.builder.assemble_project
// because the build-package's components didn't include an `app-server`.
// Mounts any default-exported Express routers from sibling files.
import express from 'express';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const app = express();
const PORT = process.env.PORT || __PORT__;

// Always-on healthcheck — guarantees the K8s liveness probe passes
// even if no generated handler provided one.
app.get('/healthz', (req, res) => res.status(200).json({status: 'ok'}));

// Auto-mount any default-exported routers from sibling files.
// Routers are functions; models/configs/services that aren't routers get skipped.
const files = fs.readdirSync(__dirname).filter(f => f.endsWith('.js') && f !== 'app-server.js');
for (const f of files) {
  try {
    const mod = await import('./' + f);
    if (mod.default && typeof mod.default === 'function') {
      app.use('/', mod.default);
      console.log('mounted /', f);
    }
  } catch (e) {
    console.warn('skip', f, e.message);
  }
}

// Fallback root response if no handler claimed it
app.get('/', (req, res) => res.type('html').send(
  '<!DOCTYPE html><html><head><meta charset="utf-8"><title>Hello World</title></head>' +
  '<body style="font-family:sans-serif;text-align:center;margin-top:4rem;background:#0f172a;color:#e2e8f0;">' +
  '<h1>Hello, World!</h1><div id="clock"></div>' +
  '<script>function tick(){document.getElementById("clock").textContent=new Date().toLocaleTimeString()};tick();setInterval(tick,1000)</script>' +
  '</body></html>'
));

app.listen(PORT, () => console.log(`app-server listening on :${PORT}`));
'''


_APP_SERVER_SHIM_PY = '''"""Auto-generated entry point. Built by architect.builder.assemble_project
because the build-package's components didn't include an `app-server`.

The Python Dockerfile CMD is fixed at `python src/app.py`, but decompose-output
build-packages emit Flask *Blueprint fragments* (`bp = Blueprint(...)` plus
`@bp.get(...)` handlers) with no `Flask(__name__)` and no `app.run(...)`, so
without this file the container dies at once with
`python: can't open file '/app/src/app.py'`.

This shim creates the Flask app, auto-registers every module-level Blueprint
found in sibling `src/*.py` files, and always serves `/healthz` so the K8s
healthcheck passes even when no generated component provided one.
"""
import importlib.util
import os
import re
import sys

from flask import Blueprint, Flask, jsonify

_HERE = os.path.dirname(os.path.abspath(__file__))
# Sibling modules may import each other by module name. `python src/app.py` already
# puts src on sys.path; be explicit so in-process loading behaves identically.
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

# Keep __pycache__ out of src/: architect.deployer scans every file under src/ as
# text, and a .pyc there makes derive_healthcheck_path() fail on decode.
sys.dont_write_bytecode = True

app = Flask(__name__)
# Read PORT without dict.get() on purpose: architect.deployer's route scraper treats
# any `.get('literal')` as an HTTP route, so os.environ.get('PORT') would become a
# bogus healthcheck candidate in the rendered deploy YAML.
PORT = int(os.environ["PORT"]) if "PORT" in os.environ else __PORT__


# Always-on healthcheck - guarantees the K8s probe passes even if no generated
# handler provided one. Declared with @app.get (not @app.route) so that
# architect.deployer.derive_healthcheck_path() can discover it.
@app.get("/healthz")
def _healthz():
    return jsonify({"status": "ok"}), 200


# A module-level `<name>.run(` in a component (app.run/asyncio.run/uvicorn.run) would
# block this loop forever and the app would never start listening. Skip those files.
_MODULE_LEVEL_RUN = re.compile(r"^\\w+\\.run\\(", re.MULTILINE)


def _load_module(path, mod_name):
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise ImportError("no loader for " + path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


# Auto-register any module-level Flask Blueprint from sibling files. Blueprints are
# Blueprint instances; models/configs/services that are not blueprints get skipped.
_seen_blueprints = set()
for _fname in sorted(os.listdir(_HERE)):
    if not _fname.endswith(".py") or _fname == "app.py" or _fname.startswith("_"):
        continue
    _path = os.path.join(_HERE, _fname)
    _mod_name = "_arch_component_" + re.sub(r"[^0-9A-Za-z_]", "_", _fname[:-3])
    try:
        with open(_path, "r") as _f:
            _source = _f.read()
        if _MODULE_LEVEL_RUN.search(_source):
            print("skip " + _fname + ": module-level .run() would block startup", file=sys.stderr)
            continue
        _module = _load_module(_path, _mod_name)
    except Exception as _exc:
        print("skip " + _fname + ": " + repr(_exc), file=sys.stderr)
        continue
    for _attr, _obj in vars(_module).items():
        if not isinstance(_obj, Blueprint) or id(_obj) in _seen_blueprints:
            continue
        _seen_blueprints.add(id(_obj))
        try:
            try:
                app.register_blueprint(_obj)
            except ValueError:
                app.register_blueprint(_obj, name=_mod_name + "_" + _attr)
            print("registered blueprint " + _obj.name + " from " + _fname, file=sys.stderr)
        except Exception as _exc:
            print("skip blueprint " + _attr + " in " + _fname + ": " + repr(_exc), file=sys.stderr)

# Fallback root response if no generated blueprint claimed "/".
if not any(_rule.rule == "/" for _rule in app.url_map.iter_rules()):

    @app.get("/")
    def _root():
        return (
            '<!DOCTYPE html><html><head><meta charset="utf-8"><title>Hello World</title></head>'
            '<body style="font-family:sans-serif;text-align:center;margin-top:4rem;background:#0f172a;color:#e2e8f0;">'
            '<h1>Hello, World!</h1><div id="clock"></div>'
            '<script>function tick(){document.getElementById("clock").textContent=new Date().toLocaleTimeString()};tick();setInterval(tick,1000)</script>'
            '</body></html>'
        )


if __name__ == "__main__":
    # host=0.0.0.0 is required: Flask defaults to 127.0.0.1, which is unreachable
    # from outside the container network namespace.
    app.run(host="0.0.0.0", port=PORT)
'''


def assemble_project(workspace: str, language: str, port: int, packages: list[str],
                     secret_names: list[str] | None = None) -> None:
    if language == "javascript":
        with open(os.path.join(workspace, "Dockerfile"), "w") as f:
            f.write(_DOCKERFILE_JS.format(port=port))
        deps = {pkg: "*" for pkg in packages}
        pkg_json = {
            "name": "architect-build",
            "version": "0.1.0",
            "type": "module",
            "scripts": {"start": "node src/app-server.js"},
            "dependencies": deps,
        }
        with open(os.path.join(workspace, "package.json"), "w") as f:
            json.dump(pkg_json, f, indent=2)
        # Write app-server.js shim ONLY if the build agent didn't already generate one.
        # Decompose-output build-packages typically don't include an `app-server` component,
        # so the Dockerfile's `node src/app-server.js` CMD has nothing to run without this.
        os.makedirs(os.path.join(workspace, "src"), exist_ok=True)
        shim_path = os.path.join(workspace, "src", "app-server.js")
        if not os.path.exists(shim_path):
            with open(shim_path, "w") as f:
                f.write(_APP_SERVER_SHIM_JS.replace("__PORT__", str(port)))
    elif language == "python":
        with open(os.path.join(workspace, "Dockerfile"), "w") as f:
            f.write(_DOCKERFILE_PY.format(port=port))
        with open(os.path.join(workspace, "requirements.txt"), "w") as f:
            f.write("\n".join(packages) + "\n")
        # Write app.py shim ONLY if the build agent didn't already generate one.
        # Decompose-output build-packages emit Flask Blueprint fragments with no
        # Flask app and no app.run(), so the Dockerfile's `python src/app.py` CMD
        # has nothing to run without this.
        os.makedirs(os.path.join(workspace, "src"), exist_ok=True)
        shim_path = os.path.join(workspace, "src", "app.py")
        if not os.path.exists(shim_path):
            with open(shim_path, "w") as f:
                f.write(_APP_SERVER_SHIM_PY.replace("__PORT__", str(port)))
    else:
        raise ValueError(f"Unsupported language for assembly: {language}")

    if secret_names:
        with open(os.path.join(workspace, ".env.example"), "w") as f:
            f.write("".join(f"{n}=\n" for n in secret_names))


_LANG_TO_EXT = {"javascript": "js", "python": "py", "typescript": "ts"}
_LANG_TO_PORT = {"javascript": 3000, "python": 3000, "typescript": 3000}
_DEFAULT_PACKAGES_BY_LANG = {
    "javascript": ["express", "node-fetch", "dotenv"],
    "python": ["flask", "requests"],
    "typescript": ["express", "node-fetch", "dotenv"],
}


def read_credential_names(src_dir: str) -> list[str]:
    """Credential-shaped env var names read by the .py/.js files under src_dir."""
    names: list[str] = []
    if not os.path.isdir(src_dir):
        return names
    for root, _, files in os.walk(src_dir):
        for fn in sorted(files):
            if not fn.endswith((".py", ".js")):
                continue
            try:
                with open(os.path.join(root, fn), "r") as f:
                    code = f.read()
            except (OSError, UnicodeDecodeError):
                continue
            for rx in _ENV_READ_RES:
                for n in rx.findall(code):
                    if _is_credential_name(n) and n.upper() != "PORT":
                        names.append(n)
    return list(dict.fromkeys(names))


def _allowed_packages(language: str, component: dict) -> list[str]:
    packages = list(_DEFAULT_PACKAGES_BY_LANG[language])
    if language == "python" and component.get("type") == "test":
        packages.append("pytest")
    return packages


def _requirements_for(package: BuildPackage) -> list[str]:
    packages = list(_DEFAULT_PACKAGES_BY_LANG[package.language])
    if package.language == "python" and any(c.get("type") == "test" for wave in package.waves for c in wave):
        packages.append("pytest")
    return packages


def _safe_filename(component_id: str) -> str:
    """Slugify a component_id for use as a filename. Decompose may emit names like
    'city entity with name-model' that don't work as ESM import paths.
    """
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", component_id).strip("-").lower()
    return s or "component"


_ROUTE_OWNER_ID = "app-routes"
_ROUTE_OWNER_PROMPT = (
    "Build a handler component named `AppRoutes`.\n"
    "Purpose: Serves every HTTP route of the application, including the GET / HTML page."
)


def _assign_route_owner(package: BuildPackage) -> None:
    """Python packages whose API section holds only ASSUMED ROUTE lines get exactly one handler that
    owns every route: always a synthetic `app-routes` handler; every existing handler is role other."""
    if package.language != "python" or not package.assumed_routes:
        return
    owner_wave = package.waves[-1][0]["wave"] if package.waves else 0
    for wave in package.waves:
        for c in [c for c in wave if c.get("type") == "handler"]:
            wave.remove(c)
            print(f"[Builder] dropped handler {c['id']}: route owner {_ROUTE_OWNER_ID} serves all routes",
                  file=sys.stderr)
    comp = {
        "id": _ROUTE_OWNER_ID,
        "name": "AppRoutes",
        "type": "handler",
        "wave": owner_wave,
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


def _validation_context(package: BuildPackage, component: dict) -> str:
    parts = [str(x) for items in package.spec.values() if isinstance(items, list) for x in items]
    parts.append(str(component.get("prompt", "")))
    return "\n".join(parts)


def _build_component(
    component: dict,
    package: BuildPackage,
    workspace: str,
    ollama: OllamaClient,
    runtime: str,
    emit,
) -> dict:
    component_id = component["id"]
    ext = _LANG_TO_EXT[package.language]
    target_relpath = f"src/{_safe_filename(component_id)}.{ext}"
    target_path = os.path.join(workspace, target_relpath)
    os.makedirs(os.path.dirname(target_path), exist_ok=True)

    role = None
    if package.route_owner is not None and component.get("type") == "handler":
        role = "owner" if component_id == package.route_owner else "other"
    owner_relpath = f"src/{_safe_filename(package.route_owner)}.{ext}" if role == "other" else None
    max_attempts = _MAX_ATTEMPTS if component.get("type") == "handler" else _MAX_ATTEMPTS_NON_HANDLER
    owner_paths = assumed_route_paths(package.assumed_routes) if role == "owner" else None
    spec_text = _validation_context(package, component)

    emit("build:component:start", {"component_id": component_id})
    started = time.time()
    wrapped = wrap_prompt(
        component,
        language=package.language,
        runtime=runtime,
        allowed_packages=_allowed_packages(package.language, component),
        target_relpath=target_relpath,
        spec=package.spec,
        secret_names=package.secret_env,
        route_role=role,
        owner_relpath=owner_relpath,
    )
    prompt = wrapped
    reason = ""
    for attempt in range(1, max_attempts + 1):
        try:
            raw = ollama.generate(prompt)
        except OllamaError as e:
            emit("build:component:error", {"component_id": component_id, "error": str(e), "attempts": attempt})
            return {"component_id": component_id, "ok": False, "error": str(e)}
        try:
            cleaned = strip_html_placeholder_attrs(post_process_output(raw))
            reason = validate_generated_code(
                cleaned, package.language, package.secret_env,
                check_examples=component.get("type") != "test", spec_text=spec_text,
                route_owner_paths=owner_paths,
                forbid_routes=(role == "other")) or ""
        except PostProcessError as e:
            reason = str(e)
        if not reason:
            with open(target_path, "w") as f:
                f.write(cleaned)
            duration_ms = int((time.time() - started) * 1000)
            emit(
                "build:component:done",
                {"component_id": component_id, "file_path": target_relpath,
                 "duration_ms": duration_ms, "attempts": attempt},
            )
            return {"component_id": component_id, "ok": True}
        print(f"[Builder] {component_id}: attempt {attempt} rejected: {reason}", file=sys.stderr)
        prompt = (
            wrapped + "\n\nYour previous output was rejected: " + reason
            + ". Output the complete corrected file now, following every instruction above."
        )
    emit("build:component:error", {"component_id": component_id, "error": reason, "attempts": max_attempts})
    return {"component_id": component_id, "ok": False, "error": reason}


def run_build(
    package_path: str,
    workspace: str,
    ollama: OllamaClient,
    emit,
    runtime: str | None = None,
) -> dict:
    package = parse_build_package(package_path)
    _assign_route_owner(package)
    if runtime is None:
        runtime = _LANG_TO_RUNTIME[package.language]
    started = time.time()
    start_payload = {
        "total_components": sum(len(w) for w in package.waves),
        "total_waves": len(package.waves),
    }
    if package.assumed_routes:
        start_payload["assumed_routes"] = list(package.assumed_routes)
    emit("build:start", start_payload)

    max_par = max(1, package.metadata.get("max_parallelism", 1))
    component_durations: list[int] = []

    for wave_idx, components in enumerate(package.waves):
        wave_started = time.time()
        emit(
            "build:wave:start",
            {"wave_index": wave_idx, "components": [c["id"] for c in components]},
        )
        with ThreadPoolExecutor(max_workers=max_par) as ex:
            futures = [
                ex.submit(_build_component, c, package, workspace, ollama, runtime, emit)
                for c in components
            ]
            for f in as_completed(futures):
                f.result()
        wave_dur_ms = int((time.time() - wave_started) * 1000)
        component_durations.append(wave_dur_ms)
        emit("build:wave:done", {"wave_index": wave_idx, "duration_ms": wave_dur_ms})

    # Project assembly (best-effort — if any wave produced files, assemble)
    src_dir = os.path.join(workspace, "src")
    if os.path.isdir(src_dir) and any(os.scandir(src_dir)):
        assemble_project(
            workspace,
            language=package.language,
            port=_LANG_TO_PORT[package.language],
            packages=_requirements_for(package),
            secret_names=package.secret_env,
        )

    total_ms = int((time.time() - started) * 1000)
    emit("build:complete", {"duration_ms": total_ms})
    return {"workspace": workspace, "duration_ms": total_ms}
