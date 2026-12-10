"""Intake engine that drives structured Q&A to resolve architectural channels.

Generates contextual questions based on what the user has described so far,
targeting the lowest-resolution channels. Uses the LLM to produce relevant
questions when available, falling back to generic templates.
"""

import json
import re
import sys
import requests
from dataclasses import dataclass, field

from .channels import ChannelRegistry
from .analyzer import ResponseAnalyzer, DimensionUpdate, Ambiguity

REQUIRED_SUBS = {"tech_stack": {"language"}}
LANGUAGE_QUESTION = (
    "Which programming language/runtime should this be built in? "
    "Supported for build: Python (Flask) or JavaScript (Node/Express)."
)

OPENING_QUESTION = (
    "What are you looking to build today? "
    "Describe it in a sentence or two: what it does and who it's for."
)

SECRET_QUESTION = (
    "This app calls an external API or service that needs a credential (API key or token). "
    "What environment variable name should the app read it from? Reply with the exact name, "
    "e.g. OPENWEATHER_API_KEY, or say 'no key needed' if the service needs no credential."
)

_SERVICE_STEMS = [
    (re.compile(r"\bopen[\s_-]?weather(?:[\s_-]?map)?\b", re.IGNORECASE), "OPENWEATHER"),
    (re.compile(r"\bmapbox\b", re.IGNORECASE), "MAPBOX"),
    (re.compile(r"\bgoogle\s+maps\b", re.IGNORECASE), "GOOGLE_MAPS"),
    (re.compile(r"\bstripe\b", re.IGNORECASE), "STRIPE"),
    (re.compile(r"\btwilio\b", re.IGNORECASE), "TWILIO"),
    (re.compile(r"\bsendgrid\b", re.IGNORECASE), "SENDGRID"),
    (re.compile(r"\bopenai\b", re.IGNORECASE), "OPENAI"),
    (re.compile(r"\banthropic\b", re.IGNORECASE), "ANTHROPIC"),
    (re.compile(r"\bspotify\b", re.IGNORECASE), "SPOTIFY"),
    (re.compile(r"\bnews\s?api\b", re.IGNORECASE), "NEWSAPI"),
    (re.compile(r"\balpha\s?vantage\b", re.IGNORECASE), "ALPHAVANTAGE"),
    (re.compile(r"\bgithub\s+api\b", re.IGNORECASE), "GITHUB"),
]

_CREDENTIAL_API_RES = [
    re.compile(
        r"\b(?:api[\s_-]?keys?|apikey|api[\s_-]?tokens?|access[\s_-]?tokens?|bearer\s+tokens?"
        r"|client[\s_-]?secrets?|secret[\s_-]?keys?)\b",
        re.IGNORECASE,
    ),
    *[rx for rx, _ in _SERVICE_STEMS],
    re.compile(
        r"\b(?:external|third[\s-]?party|upstream|remote)\s+(?:[\w.-]+\s+){0,2}(?:api|service)s?\b",
        re.IGNORECASE,
    ),
]

_NO_KEY_RE = re.compile(
    r"\bno\s+(?:api[\s_]+)?(?:key|token|secret|credential)s?\b|\bkeyless\b"
    r"|\b(?:key|token|credential)s?\s+(?:is\s+|are\s+)?not\s+(?:needed|required)\b"
    r"|\bdoesn'?t\s+(?:need|require)\s+(?:an?\s+)?(?:api\s+)?(?:key|token|credential)"
    r"|\bdoesn'?t\s+need\s+(?:one|any)\b|\bno\s+external\s+(?:api|service)"
    r"|\bthere\s+is\s+no\s+(?:external\s+)?(?:api|service)",
    re.IGNORECASE,
)
_BARE_NO_RE = re.compile(r"^(?:none|n/?a|no|nope|nothing|not needed)\.?$", re.IGNORECASE)
_GENERIC_SECRET_NAMES = {"API_KEY", "APIKEY", "SECRET_KEY", "TOKEN", "KEY", "PASSWORD", "SECRET"}

_SECRET_MARKER_PREFIX = "Secret env var:"
_UPPER_NAME_RE = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")
_ANY_NAME_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b")
_WHOLE_NAME_RE = re.compile(r"^(?=.{3,}$)[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$")


@dataclass
class IntakeResult:
    updates: list[DimensionUpdate]
    ambiguities: list[Ambiguity]
    next_question: str | None
    snapshot: dict
    is_complete: bool


# ── Generic question templates (used when LLM is unavailable) ──
# These are domain-agnostic and reference the sub-dimension descriptions directly.
GENERIC_TEMPLATES: dict[str, list[str]] = {
    "purpose": [
        "What is the primary objective of this application? Who are the target users and what problem does it solve?",
        "What are the measurable success criteria? How will you know this project succeeded?",
        "What's in scope and what's explicitly out of scope for the initial release?",
    ],
    "data_model": [
        "What are the core entities in your system? Describe their key attributes and how they relate to each other.",
        "What are the relationship rules between entities? (e.g., one-to-many, many-to-many, ownership hierarchies)",
        "What uniqueness constraints, validation rules, and query patterns do you need?",
    ],
    "api": [
        "What API style will you use (REST, GraphQL, gRPC)? What are the primary operations?",
        "Describe the request and response shapes for your most important endpoints.",
        "Do you need real-time capabilities (WebSocket, SSE)? How will you version the API?",
    ],
    "tech_stack": [
        "What programming language and framework will you use? Specify versions if known.",
        "What database engine will you use? Do you need caching or a message queue?",
        "Are there other infrastructure components (search, CDN, object storage)?",
    ],
    "auth": [
        "How will users authenticate? (JWT, OAuth 2.0, API keys, session-based, etc.)",
        "What's the authorization model? Describe the roles and their permissions.",
        "How will you manage sessions and tokens? Do you need MFA?",
    ],
    "deployment": [
        "Where will this be deployed? (Cloud provider, Kubernetes, serverless, VMs)",
        "What's your CI/CD pipeline and deployment strategy?",
        "How many environments do you need and what's the scaling strategy?",
    ],
    "error_handling": [
        "How should errors be categorized and what status codes map to each category?",
        "What retry and circuit breaker policies do you need?",
        "What logging format, levels, and correlation strategy will you use?",
    ],
    "performance": [
        "What are your latency targets? (P50, P95, P99)",
        "What throughput and concurrency do you need to support?",
        "What optimization strategies will you use? (caching, pooling, pagination)",
    ],
    "security": [
        "What input validation and sanitization rules do you need?",
        "What encryption requirements do you have? (TLS, at-rest, field-level)",
        "What CORS policy and rate limiting thresholds do you need?",
    ],
    "testing": [
        "What's your test strategy? (unit, integration, e2e split)",
        "What code coverage targets do you have?",
        "How will you manage test data? How do tests run in CI?",
    ],
}

# Prompt for generating contextual follow-up questions
QUESTION_GEN_PROMPT = """You are helping gather architecture requirements for a software project.

Based on what the user has described so far, generate ONE specific follow-up question
to fill gaps in the "{channel_name}" dimension.

What we know so far about this project:
{context}

The {channel_name} channel has these unresolved sub-dimensions:
{unresolved_subs}

Current constraints already collected for {channel_name}:
{existing_constraints}

Generate a single, specific question that:
1. References the actual entities, technologies, and domain the user described
2. Targets the unresolved sub-dimensions listed above
3. Does NOT use generic examples from unrelated domains
4. Is direct and actionable

Return ONLY the question text, nothing else."""


class IntakeEngine:
    """Drives structured intake Q&A to fill architectural channels."""

    def __init__(self, registry: ChannelRegistry | None = None, threshold: float = 0.8):
        self.registry = registry or ChannelRegistry()
        self.analyzer = ResponseAnalyzer()
        self.threshold = threshold
        self.history: list[dict] = []
        self._question_index: dict[str, int] = {ch_id: 0 for ch_id in GENERIC_TEMPLATES}
        self._snapshots: list[dict] = []
        self._app_description: str = ""  # Accumulated context about the app
        self._llm_config = None  # Set externally by webapp
        self._critical_channels: set[str] = set()  # Phase-aware: only these must hit threshold
        self._asked_questions: list[str] = []  # Track questions to avoid repeats
        self._quality_weight: float = 0.0  # 0=completeness, 1=quality-only
        self._last_targeted_channel_id: str | None = None  # Track for dismissal detection
        self._response_count: int = 0  # Guard: dismissal only fires after ≥1 completed round

    def set_llm_config(self, config):
        """Set the LLM config for contextual question generation."""
        self._llm_config = config

    def set_critical_channels(self, channels: set[str]):
        """Set which channels are critical for the current phase.
        When set, is_complete() only checks these channels."""
        self._critical_channels = channels

    def set_quality_weight(self, weight: float):
        """Set quality vs completeness weight for is_complete() checks.
        0.0 = pure completeness (all subs must be filled).
        1.0 = pure quality (only filled subs count).
        PoC ≈ 0.7, MVP ≈ 0.3, Pre-Prod = 0.0."""
        self._quality_weight = max(0.0, min(1.0, weight))

    def auto_resolve_poc_defaults(self):
        """Auto-resolve sub-dimensions that are overkill for a PoC.

        For a proof of concept, cardinality details, index strategy,
        measurable success criteria, API versioning, and realtime specs
        are unnecessary friction. Set them to a sensible default so the
        intake engine doesn't keep drilling into them.

        Do NOT add auth.* entries here. Seeding auth sub-dimensions makes
        Channel("auth").resolution non-zero, so SpecGenerator (which only
        skips a channel below 0.01) emits an "## Auth" section for apps that
        never mentioned authentication, and the Decomposer extracts phantom
        AuthService/AuthMiddleware components from it. Auth is optional for
        the PoC phase (PHASE_CHANNEL_WEIGHTS), so it is never targeted by
        _next_question() and never gates is_complete() — leaving it at 0.0
        costs nothing. See tests/test_poc_auth_regression.py.
        """
        poc_defaults = [
            ("data_model", "cardinality", 0.8, "PoC scope — cardinality deferred to MVP"),
            ("data_model", "relationships", 0.7, "PoC scope — basic relationships, normalize at MVP"),
            ("data_model", "indexes", 0.8, "PoC scope — default indexes only, optimize at MVP"),
            ("purpose", "success_criteria", 0.8, "PoC scope — success = working demo, formal metrics at MVP"),
            ("api", "versioning", 0.9, "PoC scope — no versioning needed"),
            ("api", "realtime", 0.7, "PoC scope — defer real-time to MVP unless core to concept"),
        ]
        for ch_id, sub_id, resolution, constraint in poc_defaults:
            ch = self.registry.channels.get(ch_id)
            if ch:
                sub = ch.sub_dimensions.get(sub_id)
                if sub and sub.resolution < 0.5:
                    # Only auto-fill if the user hasn't already provided info
                    self.registry.update_resolution(ch_id, sub_id, resolution, constraint)

    # Matches explicit dismissals: "none", "not needed", "n/a", "skip", etc.
    # Deliberately excludes bare "no" — too likely to appear in substantive answers
    # ("we have no SLA requirements", "no external dependencies").
    _DISMISSAL_RE = re.compile(
        r'\b(none|not\s+needed|not\s+required|not\s+applicable|n/?a|'
        r'skip|defer|close\s+this|not\s+planned|out\s+of\s+scope|don\'t\s+need|'
        r'doesn\'t\s+apply|doesn\'t\s+matter)\b',
        re.IGNORECASE,
    )

    def _is_dismissal(self, response: str) -> bool:
        """Short response that explicitly dismisses a topic (none/n/a/not needed/skip)."""
        return len(response.strip()) <= 200 and bool(self._DISMISSAL_RE.search(response))

    def apply_dismissal_if_needed(self, response: str) -> None:
        """Force-close unresolved subs of the last targeted channel if response is a dismissal.

        Called by both process_response() and api_send() so the feature works in all code paths.
        Only fires after at least one complete Q&A round (_response_count > 0) to prevent
        the first user message from accidentally closing a channel.
        """
        if self._response_count == 0:
            return
        if not self._last_targeted_channel_id:
            return
        if not self._is_dismissal(response):
            return
        ch = self.registry.channels.get(self._last_targeted_channel_id)
        if ch:
            for sub_id, sub in ch.sub_dimensions.items():
                if sub.resolution < 0.6:
                    self.registry.update_resolution(
                        self._last_targeted_channel_id, sub_id, 0.8,
                        "Not required / out of scope (user marked N/A)",
                    )

    def process_response(self, response: str) -> IntakeResult:
        updates = self.analyzer.analyze(response)
        ambiguities = self.analyzer.identify_ambiguities(response)

        for update in updates:
            self.registry.update_resolution(
                update.channel_id, update.sub_dimension,
                update.resolution, update.constraint,
            )

        self._response_count += 1
        self.capture_secret_name(response)
        self.apply_dismissal_if_needed(response)

        # Accumulate app context from responses
        self._app_description += " " + response

        self.history.append({
            "response": response,
            "updates": [{"channel": u.channel_id, "sub": u.sub_dimension,
                         "resolution": u.resolution, "constraint": u.constraint}
                        for u in updates],
            "ambiguities": [{"text": a.text, "reason": a.reason} for a in ambiguities],
        })

        snapshot = self.registry.snapshot()
        self._snapshots.append(snapshot)

        complete = self.is_complete()
        next_q = None if complete else self._next_question()

        return IntakeResult(
            updates=updates,
            ambiguities=ambiguities,
            next_question=next_q,
            snapshot=snapshot,
            is_complete=complete,
        )

    def _channel_score(self, ch) -> float:
        """Blend channel resolution and quality based on phase weight."""
        qw = self._quality_weight
        return ch.quality * qw + ch.resolution * (1 - qw)

    def _has_secret_marker(self) -> bool:
        ch = self.registry.channels.get("tech_stack")
        if ch is None:
            return False
        return any(c.startswith(_SECRET_MARKER_PREFIX) for c in ch.constraints)

    def _secret_scan_text(self) -> str:
        parts = [self._app_description]
        for ch in self.registry.channels.values():
            parts.extend(ch.constraints)
        return " ".join(parts)

    def _needs_secret_name(self) -> bool:
        if self._critical_channels and "tech_stack" not in self._critical_channels:
            return False
        if self._has_secret_marker():
            return False
        text = self._secret_scan_text()
        return any(rx.search(text) for rx in _CREDENTIAL_API_RES)

    def _record_secret_marker(self, text: str) -> None:
        ch = self.registry.channels.get("tech_stack")
        if ch is None or "language" not in ch.sub_dimensions:
            return
        current = ch.sub_dimensions["language"].resolution
        self.registry.update_resolution("tech_stack", "language", current, text)

    def capture_secret_name(self, response: str) -> None:
        """Record the user's credential env var name (or 'no key needed') as a tech_stack marker."""
        if self._has_secret_marker():
            return
        from .builder import _is_credential_name
        asked = bool(self._asked_questions) and self._asked_questions[-1] == SECRET_QUESTION
        if asked:
            stripped = response.strip()
            if _NO_KEY_RE.search(response) or _BARE_NO_RE.match(stripped):
                self._record_secret_marker(
                    f"{_SECRET_MARKER_PREFIX} none (user said the external service needs no credential)"
                )
                return
            names = [t for t in _UPPER_NAME_RE.findall(response) if _is_credential_name(t)]
            if not names:
                names = [t.upper() for t in _ANY_NAME_RE.findall(response)
                         if _is_credential_name(t.upper())]
            if not names:
                whole = stripped.upper()
                if _WHOLE_NAME_RE.match(whole) and _is_credential_name(whole):
                    names = [whole]
        else:
            names = [t for t in _UPPER_NAME_RE.findall(response)
                     if _is_credential_name(t) and t not in _GENERIC_SECRET_NAMES]
        if names:
            for name in dict.fromkeys(names):
                self._record_secret_marker(
                    f"{_SECRET_MARKER_PREFIX} {name} (read the credential from this "
                    "environment variable; never hard-code it)"
                )
            return

    def _missing_required(self) -> list[tuple[str, str]]:
        from .builder import _detect_language
        if self._response_count == 0:
            return []
        missing = []
        for ch_id, subs in REQUIRED_SUBS.items():
            ch = self.registry.channels.get(ch_id)
            if ch is None:
                continue
            if self._critical_channels and ch_id not in self._critical_channels:
                continue
            for sub in subs:
                try:
                    _detect_language(ch.constraints)
                except ValueError:
                    missing.append((ch_id, sub))
        if self._needs_secret_name():
            missing.append(("tech_stack", "secret_env"))
        return missing

    def is_complete(self, threshold: float | None = None) -> bool:
        if self._missing_required():
            return False
        t = threshold if threshold is not None else self.threshold
        if self._critical_channels:
            # Phase-aware: only critical channels must hit threshold
            return all(
                self._channel_score(ch) >= t
                for ch_id, ch in self.registry.channels.items()
                if ch_id in self._critical_channels
            )
        return all(self._channel_score(ch) >= t for ch in self.registry.channels.values())

    def get_snapshots(self) -> list[dict]:
        return list(self._snapshots)

    def _next_question(self) -> str:
        missing = self._missing_required()
        lang_missing = [m for m in missing if m[1] == "language"]
        if lang_missing and self._asked_questions.count(LANGUAGE_QUESTION) >= 2:
            ch_id, sub = lang_missing[0]
            self.registry.update_resolution(
                ch_id, sub, 0.9,
                "Language: Python 3 with Flask (defaulted: no language chosen after 2 requests)",
            )
            missing = self._missing_required()
        if ("tech_stack", "secret_env") in missing and self._asked_questions.count(SECRET_QUESTION) >= 2:
            text = self._secret_scan_text()
            stem = next((st for rx, st in _SERVICE_STEMS if rx.search(text)), None)
            if stem:
                self._record_secret_marker(
                    f"{_SECRET_MARKER_PREFIX} {stem}_API_KEY "
                    "(defaulted: no variable name given after 2 requests)"
                )
            else:
                self._record_secret_marker(
                    f"{_SECRET_MARKER_PREFIX} none (no variable name given after 2 requests; "
                    "assuming no credential is needed)"
                )
            missing = self._missing_required()
        if missing:
            self._last_targeted_channel_id = missing[0][0]
            question = LANGUAGE_QUESTION if missing[0][1] == "language" else SECRET_QUESTION
            self._asked_questions.append(question)
            return question

        # Only target critical channels if phase-aware
        if self._critical_channels:
            unresolved = [
                ch for ch_id, ch in self.registry.channels.items()
                if ch_id in self._critical_channels and ch.resolution < self.threshold
            ]
        else:
            unresolved = self.registry.get_unresolved(self.threshold)

        if not unresolved:
            return "All channels resolved. Ready to generate specification."

        # Sort by resolution ascending — target the least resolved channel
        unresolved.sort(key=lambda ch: ch.resolution)
        target = unresolved[0]
        self._last_targeted_channel_id = target.id

        # Try LLM-generated contextual question first
        if self._app_description.strip() and self._llm_config:
            llm_question = self._generate_contextual_question(target)
            if llm_question and not self._is_repeat_question(llm_question):
                self._asked_questions.append(llm_question)
                return llm_question

        # Fall back to generic templates
        question = self._generic_question(target)
        self._asked_questions.append(question)
        return question

    def _is_repeat_question(self, question: str) -> bool:
        """Check if a question is too similar to one already asked."""
        q_lower = question.lower().strip()
        # Remove punctuation for comparison
        q_clean = re.sub(r'[^\w\s]', '', q_lower)
        q_words = set(q_clean.split())

        for prev in self._asked_questions:
            prev_lower = prev.lower().strip()
            prev_clean = re.sub(r'[^\w\s]', '', prev_lower)
            p_words = set(prev_clean.split())

            # Exact or near-exact match
            if q_clean == prev_clean:
                return True

            # Word overlap check (Jaccard > 0.6 = too similar)
            if q_words and p_words:
                overlap = len(q_words & p_words) / len(q_words | p_words)
                if overlap > 0.6:
                    return True

                # Also check: do 80%+ of the shorter question's words appear in the longer?
                shorter, longer = (q_words, p_words) if len(q_words) < len(p_words) else (p_words, q_words)
                if shorter:
                    containment = len(shorter & longer) / len(shorter)
                    if containment > 0.8:
                        return True

        return False

    def _generate_contextual_question(self, target) -> str | None:
        """Use the LLM to generate a context-aware follow-up question."""
        from .llm_judge import ProviderType, query_ollama, query_openai, query_anthropic

        config = self._llm_config
        if not config or config.type == ProviderType.REGEX:
            return None

        # Build context
        context_lines = []
        for ch_id, ch in self.registry.channels.items():
            if ch.constraints:
                context_lines.append(f"  {ch.name}: {'; '.join(ch.constraints[:5])}")
        context = "\n".join(context_lines) if context_lines else "No constraints collected yet."

        # Unresolved sub-dimensions for the target channel
        low_subs = target.get_unresolved(self.threshold)
        unresolved_subs = "\n".join(
            f"  - {s.name}: {s.description} (currently {s.resolution:.0%})"
            for s in low_subs
        )

        existing = "\n".join(f"  - {c}" for c in target.constraints) if target.constraints else "  (none yet)"

        prompt = QUESTION_GEN_PROMPT.format(
            channel_name=target.name,
            context=context,
            unresolved_subs=unresolved_subs,
            existing_constraints=existing,
        )

        try:
            # Use a lightweight request — we just need one question
            from .llm_judge import ProviderConfig
            light_config = ProviderConfig(
                type=config.type,
                model=config.model,
                api_key=config.api_key,
                base_url=config.base_url,
                temperature=0.3,  # Slightly higher for natural questions
                max_tokens=256,   # Short response needed
                timeout=15,       # Quick timeout — fall back if slow
            )

            result_text = None
            if config.type == ProviderType.OLLAMA:
                result_text = self._query_text_ollama(light_config, prompt)
            elif config.type == ProviderType.OPENAI:
                result_text = self._query_text_openai(light_config, prompt)
            elif config.type == ProviderType.ANTHROPIC:
                result_text = self._query_text_anthropic(light_config, prompt)

            if result_text and len(result_text.strip()) > 10:
                # Clean up: take first paragraph/sentence if multiple
                question = result_text.strip().split("\n")[0].strip()
                # Remove any markdown or prefix
                if question.startswith(("- ", "* ", "Q: ", "Question: ")):
                    question = question.split(": ", 1)[-1] if ": " in question else question[2:]
                return question

        except Exception as e:
            print(f"[Intake] Contextual question generation failed: {e}", file=sys.stderr)

        return None

    def _query_text_ollama(self, config, prompt: str) -> str | None:
        try:
            r = requests.post(
                f"{config.base_url}/api/generate",
                json={
                    "model": config.model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {"temperature": config.temperature, "num_predict": config.max_tokens},
                },
                timeout=config.timeout,
            )
            if r.status_code == 200:
                return r.json().get("response", "")
        except (requests.ConnectionError, requests.Timeout):
            pass
        return None

    def _query_text_openai(self, config, prompt: str) -> str | None:
        if not config.api_key:
            return None
        try:
            r = requests.post(
                f"{config.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {config.api_key}", "Content-Type": "application/json"},
                json={
                    "model": config.model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": config.temperature,
                    "max_tokens": config.max_tokens,
                },
                timeout=config.timeout,
            )
            if r.status_code == 200:
                return r.json()["choices"][0]["message"]["content"]
        except (requests.ConnectionError, requests.Timeout, KeyError):
            pass
        return None

    def _query_text_anthropic(self, config, prompt: str) -> str | None:
        if not config.api_key:
            return None
        try:
            r = requests.post(
                f"{config.base_url}/v1/messages",
                headers={
                    "x-api-key": config.api_key,
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                },
                json={
                    "model": config.model,
                    "max_tokens": config.max_tokens,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": config.temperature,
                },
                timeout=config.timeout,
            )
            if r.status_code == 200:
                content = r.json().get("content", [])
                return content[0]["text"] if content else None
        except (requests.ConnectionError, requests.Timeout, KeyError, IndexError):
            pass
        return None

    def _generic_question(self, target) -> str:
        """Fall back to generic template questions."""
        templates = GENERIC_TEMPLATES.get(target.id, [])
        if not templates:
            return f"Tell me more about {target.name} ({target.description})."

        idx = self._question_index.get(target.id, 0)
        if idx >= len(templates):
            # All templates exhausted — ask about specific unresolved subs
            low_subs = target.get_unresolved(self.threshold)
            if low_subs:
                sub_names = ", ".join(s.description for s in low_subs[:3])
                return f"I still need more specifics on {target.name}. Can you clarify: {sub_names}?"
            return f"Can you provide more details about {target.name}?"

        question = templates[idx]
        self._question_index[target.id] = idx + 1
        return question

    def first_question(self) -> str:
        if self._response_count == 0:
            self._asked_questions.append(OPENING_QUESTION)
            self._question_index["purpose"] = max(self._question_index.get("purpose", 0), 1)
            return OPENING_QUESTION
        return self._next_question()
