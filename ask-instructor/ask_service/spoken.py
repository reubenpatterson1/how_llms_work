"""Deterministic checks on the spoken rewrite of an answer."""
import json
import re
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Callable, Sequence

from .textnorm import _LEAD_IN_RE, _norm

MIN_WORDS = 8
MAX_WORDS = 60
FORMAT_CHARS = "[](){}<>`*#|\\"
SOURCE_TALK_RE = re.compile(r"\b(slides?|course|instructor)\b", re.I)
WAIT_RE = re.compile(r"\bwait\b", re.I)
HTTP_CAPS_RE = re.compile(r"\bHTTPS?\b(?!\s*[:/.;])")
DIGIT_RE = re.compile(r"\d+(?:[.,]\d+)*")
NUMBER_WORDS: dict[str, int] = {
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "hundred": 100, "thousand": 1000, "million": 1000000, "billion": 1000000000,
}
TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9.+/-]*")
STARTERS = frozenset(
    "The, This, That, These, Those, It, Its, It's, So, And, But, Or, If, When, What, Why, How, Where, Which, "
    "You, Your, You'll, You're, We, Our, They, Their, A, An, In, On, For, With, Then, Now, Here, There, Each, "
    "Every, Instead, Also, Once, Because, To, At, By, As, Think, Basically, Most, Some, Many, Another, After, "
    "Before, First, Next, Finally, Just, Over, One".split(", ")
)
ALWAYS_OK = frozenset({"I", "I'm", "I'd", "I'll", "OK", "Okay"})
PLAIN_OPENER_RE = re.compile(r"[A-Z][a-z]+(?:-[a-z]+)*")

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_NEWLINE_RE = re.compile(r"\s*[\r\n]+\s*")
_NUMBER_WORD_RE = re.compile(r"\b(" + "|".join(NUMBER_WORDS) + r")\b", re.I)
_WORD_RE = re.compile(r"[a-z]+")
_SIMPLE_NUMBER_WORDS = {w: v for w, v in NUMBER_WORDS.items() if v < 100}
_ANY_NUMBER_RE = re.compile(r"\b(?:one|zero|" + "|".join(NUMBER_WORDS) + r")\b|\d+(?:[.,]\d+)*", re.I)
_JOINER = "[\\s\\-\u2010-\u2015]+"
_JOINER_RE = re.compile(_JOINER)
_QUALIFIER_AFTER_RE = re.compile(
    _JOINER + r"(?:(?:point|dozens?|half|halves|thirds?|quarters?|first|second|fourth|fifth|sixth|seventh|eighth|ninth)\b"
    r"|and" + _JOINER + r"a\b)", re.I)
_POINT_BEFORE_RE = re.compile(r"\bpoint" + _JOINER + "$", re.I)


def words(text: str) -> list[str]:
    return [w for w in text.split() if any(c.isalnum() for c in w)]


def sentences(text: str) -> list[str]:
    return [s for s in _SENTENCE_SPLIT_RE.split(text) if s.strip()]


def num_value(token: str) -> str:
    s = token.replace(",", "")
    try:
        return format(Decimal(s).normalize(), "f")
    except InvalidOperation:
        return s


def shorten(body: str) -> tuple[str, bool] | None:
    parts = sentences(body)
    if len(words(body)) <= MAX_WORDS:
        return body, False
    while len(parts) > 1 and len(words(" ".join(parts))) > MAX_WORDS:
        parts.pop()
    if len(words(" ".join(parts))) > MAX_WORDS:
        return None
    return " ".join(parts), True


@dataclass(frozen=True)
class Checks:
    status: str | None
    body: str
    shortened: bool


def _tokens(text: str) -> list[str]:
    return [m.group(0).rstrip(".") for m in TOKEN_RE.finditer(text)]


def _numbers_ok(body: str, written: str) -> bool:
    digits = {num_value(t) for t in DIGIT_RE.findall(written)}
    ms = list(_ANY_NUMBER_RE.finditer(written))
    for i, m in enumerate(ms):
        w = m.group(0).lower()
        if w not in _SIMPLE_NUMBER_WORDS:
            continue
        before = i > 0 and _JOINER_RE.fullmatch(written[ms[i - 1].end():m.start()])
        after = i + 1 < len(ms) and _JOINER_RE.fullmatch(written[m.end():ms[i + 1].start()])
        qualified = _QUALIFIER_AFTER_RE.match(written, m.end()) or _POINT_BEFORE_RE.search(written, 0, m.start())
        if not before and not after and not qualified:
            digits.add(num_value(str(_SIMPLE_NUMBER_WORDS[w])))
    if any(num_value(t) not in digits for t in DIGIT_RE.findall(body)):
        return False
    written_words = set(_WORD_RE.findall(written.lower()))
    for m in _NUMBER_WORD_RE.finditer(body):
        w = m.group(1).lower()
        if w not in written_words and num_value(str(NUMBER_WORDS[w])) not in digits:
            return False
    return True


def _names_ok(body: str, reference: str) -> bool:
    ref = {t.lower() for t in _tokens(reference)}
    for sent in sentences(body):
        for i, m in enumerate(TOKEN_RE.finditer(sent)):
            tok = m.group(0).rstrip(".")
            initial = i == 0
            upper = tok[0].isupper()
            plain_opener = initial and PLAIN_OPENER_RE.fullmatch(tok) is not None and sent[m.end():m.end() + 1] not in ("'", "’")
            flagged = (
                any(c.isupper() for c in tok[1:])
                or any(c.isdigit() for c in tok)
                or (upper and not initial)
                or (initial and upper and tok not in STARTERS and not plain_opener)
            )
            known = tok.lower() in ref or (len(tok) > 2 and tok.endswith("s") and tok[:-1].lower() in ref)
            if flagged and tok not in ALWAYS_OK and not known:
                return False
    return True


_TYPOGRAPHIC = frozenset("\u2019\u2018\u201c\u201d\u2013\u2014\u2026\u00b0")


def _non_speakable(body: str) -> bool:
    return any(not (" " <= c <= "~" or c in _TYPOGRAPHIC) for c in body)


def run_checks(body: str, written: str, reference: str) -> Checks:
    body = _NEWLINE_RE.sub(" ", body).strip()
    if _non_speakable(body) or any(c in body for c in FORMAT_CHARS) or "://" in body or "http" in HTTP_CAPS_RE.sub("", body).lower() or "www." in body.lower():
        return Checks("check_format", body, False)
    short = shorten(body)
    if short is None:
        return Checks("check_cap", body, False)
    body, shortened = short
    if len(words(body)) < MIN_WORDS:
        return Checks("check_cap", body, shortened)
    if SOURCE_TALK_RE.search(body) or (WAIT_RE.search(body) and not WAIT_RE.search(written)):
        return Checks("check_source_talk", body, shortened)
    if not _numbers_ok(body, written):
        return Checks("check_numbers", body, shortened)
    if not _names_ok(body, reference):
        return Checks("check_names", body, shortened)
    return Checks(None, body, shortened)


def check_canary(text: str, canaries: Sequence[str]) -> bool:
    t = " " + re.sub(r"[^a-z0-9]+", " ", _norm(text)).strip() + " "
    needles = (re.sub(r"[^a-z0-9]+", " ", _norm(c)).strip() for c in canaries)
    return any(n and f" {n} " in t for n in needles)


REWRITE_SYSTEM = (
    "You turn a written answer into what a friendly teacher would say out loud to one learner. "
    "Use only facts from the written answer; you may leave details out, but add no new facts, names, numbers, "
    "examples or claims. Write 40 to 55 words in 2 to 4 short sentences of plain spoken English. "
    "Write every number exactly as the written answer writes it, digits as digits and words as words, "
    "and never count items yourself or state a number the written answer does not. "
    "No lists, headings, symbols, code, links or parentheses. "
    "Do not mention slides, the course, the instructor, or where the information comes from, "
    "and do not say whether anything is covered. "
    "Do not greet, and do not use filler words such as um, uh or umm."
)
REWRITE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["spoken"],
                  "properties": {"spoken": {"type": "string"}}}
REWRITE_SCHEMA_NAME = "spoken_answer"
REWRITE_TEMPERATURE = 0.3
REWRITE_MAX_TOKENS = 200
REWRITE_TIMEOUT = 4.0
RETRY_CAP_NOTE = "Your last version had {n} words. Write at most 50 words."
RETRY_JSON_NOTE = "Reply with valid JSON."
JUDGE_PROMPT = ("Does SPOKEN state anything that WRITTEN does not support, or contradict WRITTEN? "
                "Answer faithful=false if so.")
JUDGE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["faithful"],
                "properties": {"faithful": {"type": "boolean"}}}
JUDGE_SCHEMA_NAME = "faithful_check"
JUDGE_MAX_TOKENS = 8
JUDGE_TIMEOUT = 1.5
OPENER = "That's not something the slides cover, but in general, "
UMM = "Umm, "
CHUNK_MODE = "one"
FIRST_CHUNK_MIN_WORDS = 6
CHUNK_MAX_WORDS = 30
MAX_CHUNKS = 5
MAX_RENDER_CHARS = 600


def written_body(written: str, basis: str) -> str:
    if basis == "general":
        return _LEAD_IN_RE.sub("", written, count=1).strip()
    return written


def _request(model: str, messages: list, temperature: float, max_tokens: int, name: str, schema: dict) -> dict:
    return {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "top_p": 0.95,
        "top_k": 64,
        "max_tokens": max_tokens,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": name, "schema": schema, "strict": True}},
    }


def rewrite_body(model: str, written: str, basis: str, note: str | None = None) -> dict:
    user = "WRITTEN ANSWER:\n" + written_body(written, basis) + ("\n\n" + note if note else "")
    messages = [{"role": "system", "content": REWRITE_SYSTEM}, {"role": "user", "content": user}]
    return _request(model, messages, REWRITE_TEMPERATURE, REWRITE_MAX_TOKENS, REWRITE_SCHEMA_NAME, REWRITE_SCHEMA)


def judge_body(model: str, written: str, spoken: str) -> dict:
    user = "WRITTEN:\n" + _LEAD_IN_RE.sub("", written, count=1).strip() + "\n\nSPOKEN:\n" + spoken
    messages = [{"role": "system", "content": JUDGE_PROMPT}, {"role": "user", "content": user}]
    return _request(model, messages, 0, JUDGE_MAX_TOKENS, JUDGE_SCHEMA_NAME, JUDGE_SCHEMA)


def _parse_obj(content: str) -> dict | None:
    try:
        obj = json.loads(content)
    except (ValueError, TypeError):
        return None
    return obj if isinstance(obj, dict) else None


def parse_spoken(content: str) -> str | None:
    obj = _parse_obj(content)
    if obj is None or not isinstance(obj.get("spoken"), str):
        return None
    return obj["spoken"]


def parse_faithful(content: str) -> bool | None:
    obj = _parse_obj(content)
    if obj is None or not isinstance(obj.get("faithful"), bool):
        return None
    return obj["faithful"]


@dataclass(frozen=True)
class Rewrite:
    body: str | None
    retried: bool
    status: str | None
    ms: int


def rewrite(chat: Callable[[dict, float], str], model: str, written: str, basis: str,
            clock: Callable[[], float] = time.monotonic) -> Rewrite:
    t0 = clock()

    def done(body: str | None, retried: bool, status: str | None) -> Rewrite:
        return Rewrite(body, retried, status, int((clock() - t0) * 1000))

    try:
        body = parse_spoken(chat(rewrite_body(model, written, basis), REWRITE_TIMEOUT))
    except Exception:
        return done(None, False, "rewrite_failed")
    if body is None:
        note = RETRY_JSON_NOTE
    elif len(words(body)) > MAX_WORDS:
        note = RETRY_CAP_NOTE.format(n=len(words(body)))
    else:
        return done(body, False, None)
    try:
        body = parse_spoken(chat(rewrite_body(model, written, basis, note), REWRITE_TIMEOUT))
    except Exception:
        return done(None, True, "rewrite_failed")
    if body is None:
        return done(None, True, "rewrite_failed")
    return done(body, True, None)


def umm_wanted(speech_id: str) -> bool:
    return int(speech_id[:8], 16) % 3 == 0


def assemble(body: str, basis: str, speech_id: str) -> str:
    parts = sentences(body)
    if umm_wanted(speech_id) and parts:
        i = 1 if len(parts) > 1 else 0
        parts[i] = UMM + parts[i]
    text = " ".join(parts)
    return OPENER + text if basis == "general" else text


def chunk(text: str, mode: str = CHUNK_MODE) -> list[str]:
    parts = sentences(text)
    if mode == "one":
        return [" ".join(parts)]
    n = len(parts)
    for i in range(1, n + 1):
        if len(words(" ".join(parts[:i]))) >= FIRST_CHUNK_MIN_WORDS:
            n = i
            break
    out = [" ".join(parts[:n])]
    rest = parts[n:]
    if not rest:
        return out
    if mode == "two":
        return out + [" ".join(rest)]
    groups: list[list[str]] = []
    count = 0
    for sent in rest:
        w = len(words(sent))
        if groups and count + w <= CHUNK_MAX_WORDS:
            groups[-1].append(sent)
            count += w
        else:
            groups.append([sent])
            count = w
    out += [" ".join(g) for g in groups]
    if len(out) > MAX_CHUNKS:
        out = out[:MAX_CHUNKS - 1] + [" ".join(out[MAX_CHUNKS - 1:])]
    return out


@dataclass(frozen=True)
class Prepared:
    status: str | None
    spoken: str | None
    shortened: bool
    chunks: tuple[str, ...]
    body_words: int


def prepare(body: str, written: str, reference: str, basis: str, speech_id: str,
            canaries: Sequence[str], mode: str = CHUNK_MODE) -> Prepared:
    checks = run_checks(body, written, reference)
    n = len(words(checks.body))
    if checks.status is not None:
        return Prepared(checks.status, checks.body, checks.shortened, (), n)
    text = assemble(checks.body, basis, speech_id)
    if check_canary(text, canaries):
        return Prepared("check_canary", None, checks.shortened, (), n)
    return Prepared(None, text, checks.shortened, tuple(chunk(text, mode)), n)
