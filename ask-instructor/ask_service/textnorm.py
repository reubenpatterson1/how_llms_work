import re

LEAD_IN = "The slides don't cover that, but in general: "

_LEAD_IN_RE = re.compile(r"^\s*the\s+slides\s+don['\u2019]t\s+cover\s+that,\s*but\s+in\s+general\s*:?\s*", re.I)

_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2212"), "-")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().translate(_DASHES)).strip()
