import json
from pathlib import Path

import pytest
from PIL import Image

from build_pack import build_pack
from ask_service.app import Deps, create_app
from ask_service.config import Settings
from ask_service.invites import InviteStore
from ask_service.limits import Limiter
from ask_service.logdb import LogDB
from ask_service.packs import load_pack
from ask_service.runtime import Packless, build_runtime
from ask_service.stt import Heard

SLIDES = [
    ("s0a", "The Deployment Stack", 1, "Stack text"),
    ("s5", "The Build Agent's Pipeline", 2,
     "--- stage 1 ---\nParse text\n--- stage 2 ---\nWrap Prompt text\n"),
    ("s18", "Assessment", 1, "Pass threshold: 11/15.\n"),
]

P3_SLIDES = [("anatomy", "Anatomy of the Window", 1, "Anatomy text"),
             ("s0a", "Shared Id Slide", 1, "Shared text"),
             ("assessment", "Assessment", 1, "10 questions.\n")]


def make_captures(root, module, label, slides, no_ask=(), title="", aliases=()):
    root = Path(root)
    root.mkdir(parents=True)
    (root / "capture.json").write_text(json.dumps({
        "commit": "abc123",
        "captured_at": "2026-01-01T00:00:00Z",
        "slides": [s[0] for s in slides],
        "module": module,
        "label": label,
        "title": title,
        "aliases": list(aliases),
        "no_ask": list(no_ask),
    }))
    for i, (sid, stitle, stages, text) in enumerate(slides):
        d = root / sid
        d.mkdir()
        (d / "meta.json").write_text(json.dumps({
            "slide_id": sid, "index": i, "title": stitle, "stages": stages,
            "scale": 2, "width": 1920, "heights": [1080] * stages,
        }))
        (d / "text.txt").write_text(text)
        for n in range(1, stages + 1):
            Image.new("RGB", (1920, 1080), (10, 20, 30)).save(d / f"stage{n}.png")
    return root


@pytest.fixture
def captures_dir(tmp_path):
    return make_captures(tmp_path / "captures", "part4", "Module 4", SLIDES, no_ask=["s18"])


@pytest.fixture
def built_pack(captures_dir, tmp_path):
    out = tmp_path / "packs" / "part4"
    build_pack(captures_dir, out)
    return out


@pytest.fixture
def P(built_pack):
    return load_pack(built_pack)


@pytest.fixture
def captures_dir3(tmp_path):
    return make_captures(tmp_path / "captures3", "part3", "Part 3", P3_SLIDES, no_ask=["assessment"],
                         title="Context & Sessions", aliases=["Module 3"])


@pytest.fixture
def built_pack3(captures_dir3, tmp_path):
    out = tmp_path / "packs" / "part3"
    build_pack(captures_dir3, out)
    return out


@pytest.fixture
def P3(built_pack3):
    return load_pack(built_pack3)


class FakeGemma:
    def __init__(self, replies):
        self.replies = list(replies)
        self.bodies = []
        self.timeouts = []
        self.is_ready = True

    def chat(self, body, timeout=None):
        self.bodies.append(body)
        self.timeouts.append(timeout)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def ready(self):
        return self.is_ready


OK = json.dumps({"basis": "slides", "answer": "Two waves.", "citations": ["part4/s5"]})
PICK = json.dumps({"slide_id": "part4/s0a", "stage": 1})


def ROUTE(*parts):
    return json.dumps({"parts": list(parts)})


class FakeTranscriber:
    def __init__(self):
        self.raises = None
        self.calls = 0
        self.terms = None

    def warm(self):
        pass

    def transcribe(self, audio, terms):
        self.calls += 1
        self.terms = terms
        if self.raises is not None:
            raise self.raises
        return Heard("Why two waves?", 6.0)


K = "k" * 32

RULES = "Rules for {label}.\n{answer_policy}\n"


@pytest.fixture
def settings(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    return Settings(data_dir=data, gemma_url="http://g/v1", gemma_model="gemma4",
                    widget_version="1", second_image=True, stt="off")


@pytest.fixture
def runtime(settings, P):
    return build_runtime(settings, RULES, (), {"part4": P}, {})


@pytest.fixture
def runtime2(settings, P, P3):
    return build_runtime(settings, RULES, (), {"part3": P3, "part4": P},
                         {"part5": Packless("part5", "Part 5", "Testing & CI/CD with LLMs", "part4", ("quiz",))})


def _make_deps(settings, runtime):
    data = settings.data_dir
    (data / "invites.tsv").write_text("TESTER\tAna\ttester\nOWNER\tOwner\towner\n")
    return Deps(settings=settings, runtime=runtime, invites=InviteStore(data / "invites.tsv"),
                limiter=Limiter(), gemma=FakeGemma([]), transcriber=FakeTranscriber(),
                logdb=LogDB(data / "log.sqlite3"), key=K)


@pytest.fixture
def deps(settings, runtime):
    return _make_deps(settings, runtime)


@pytest.fixture
def deps2(settings, runtime2):
    return _make_deps(settings, runtime2)


@pytest.fixture
def client(deps):
    return create_app(deps).test_client()


@pytest.fixture
def client2(deps2):
    return create_app(deps2).test_client()
