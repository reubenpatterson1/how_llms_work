"""Deterministic checks on the spoken rewrite of an answer."""
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Sequence

from .textnorm import _norm

MIN_WORDS = 8
MAX_WORDS = 60
FORMAT_CHARS = "[](){}<>`*#|\\"
SOURCE_TALK_RE = re.compile(r"\b(slides?|course|instructor|wait)\b", re.I)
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
    "Before, First, Next, Finally".split(", ")
)
ALWAYS_OK = frozenset({"I", "I'm", "I'd", "I'll", "OK", "Okay"})

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_NEWLINE_RE = re.compile(r"\s*[\r\n]+\s*")
_NUMBER_WORD_RE = re.compile(r"\b(" + "|".join(NUMBER_WORDS) + r")\b", re.I)
_WORD_RE = re.compile(r"[a-z]+")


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
            flagged = (
                any(c.isupper() for c in tok[1:])
                or any(c.isdigit() for c in tok)
                or (upper and not initial)
                or (initial and upper and tok not in STARTERS)
            )
            if flagged and tok not in ALWAYS_OK and tok.lower() not in ref:
                return False
    return True


def run_checks(body: str, written: str, reference: str) -> Checks:
    body = _NEWLINE_RE.sub(" ", body).strip()
    if any(c in body for c in FORMAT_CHARS) or "http" in body.lower() or "www." in body.lower():
        return Checks("check_format", body, False)
    short = shorten(body)
    if short is None:
        return Checks("check_cap", body, False)
    body, shortened = short
    if len(words(body)) < MIN_WORDS:
        return Checks("check_cap", body, shortened)
    if SOURCE_TALK_RE.search(body):
        return Checks("check_source_talk", body, shortened)
    if not _numbers_ok(body, written):
        return Checks("check_numbers", body, shortened)
    if not _names_ok(body, reference):
        return Checks("check_names", body, shortened)
    return Checks(None, body, shortened)


def check_canary(text: str, canaries: Sequence[str]) -> bool:
    t = _norm(text)
    return any(n and n in t for n in (_norm(c) for c in canaries))
