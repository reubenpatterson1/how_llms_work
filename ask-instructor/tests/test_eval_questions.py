import json
from collections import Counter
from pathlib import Path

EVAL = Path(__file__).resolve().parents[1] / "eval"

# The five deck id lists, copied from the deck sources (part1 presentation/src/App.jsx, part2 working-with-llms/src/App.jsx,
# part3 context-and-sessions/src/slides.jsx, part4 module4/src/App.jsx, part5 testing-with-llms/src/App.jsx).
DECK_IDS = {
    "part1": [
        "title", "agenda", "attention-intro", "attention-demo", "weights-intro", "weights-demo", "dilution-intro",
        "dilution-demo", "density-intro", "density-demo", "features-intro", "features-demo", "output-intro",
        "output-demo", "hallucination-intro", "hallucination-demo", "confidence-intro", "confidence-demo",
        "dissociating-intro", "dissociating-demo", "synthesis", "end", "part2-link", "quiz-intro", "quiz",
    ],
    "part2": [
        "title", "bridge", "bridge-demo", "core-insight", "core-insight-demo", "methodology-intro",
        "methodology-demo", "agent-intro", "agent-demo", "comparison-intro", "comparison-demo", "hallucination-intro",
        "hallucination-demo", "consistency-intro", "consistency-demo", "agentic-intro", "agentic-demo", "cost-intro",
        "cost-demo", "synthesis", "quiz-intro", "quiz",
    ],
    "part3": [
        "title", "agenda", "hook", "lost-in-middle-intro", "lost-in-middle-demo", "why-it-happens",
        "effective-vs-advertised", "playground", "context-vs-prompt", "anatomy", "anatomy-3d", "budget-intro",
        "budget-demo", "two-levers", "decompose-intro", "decompose-wave-plan", "agent-anatomy", "tools-and-rag",
        "mono-vs-decomp", "turn-stack-towers", "best-practices", "recap", "build-framework", "assessment",
    ],
    "part4": [
        "s0a", "s0b", "s1", "s2", "s3", "s4a", "s4b", "s4c", "s4d", "s4", "s5", "s6", "s7", "s8", "s8b", "s8c", "s9",
        "s10", "s11", "s12", "s13", "s14", "s15", "s16", "s17", "s18",
    ],
    "part5": [
        "p5-title", "p5-where", "p5-loop", "p5-green-not-working", "p5-happy-path-demo", "p5-choose-change",
        "p5-spec-the-change", "p5-unit", "p5-unit-demo", "p5-functional", "p5-functional-demo", "p5-not-running",
        "p5-branch-pr", "p5-workflow", "p5-oidc", "p5-checkpoint-demo", "p5-merge-run", "p5-verify", "p5-stale",
        "p5-ownership-demo", "p5-lab", "p5-takeaways", "quiz-intro", "quiz", "p5-end",
    ],
}
NO_ASK = {"part1": ["quiz"], "part2": ["quiz"], "part3": ["assessment"], "part4": ["s18"], "part5": []}
ASKABLE = {m: [s for s in ids if s not in NO_ASK[m]] for m, ids in DECK_IDS.items()}
ASKABLE["part5"] = [s for s in DECK_IDS["part5"] if s.startswith("p5-")]

Q = json.loads((EVAL / "questions.json").read_text())["questions"]


def expected_slide_id(i, q):
    explicit = {"o1-03": "attention-intro", "o3-03": "recap", "na-01": "s17"}
    if q["id"] in explicit:
        return explicit[q["id"]]
    if "no_slide" in q.get("tags", []):
        return None
    module = q["module"]
    for s in q["expect"].get("slides", []):
        m, sid = s.split("/")
        if m == module and sid in ASKABLE[module]:
            return sid
    return ASKABLE[module][i % len(ASKABLE[module])]


def test_counts():
    assert len(Q) == 93 and len({q["id"] for q in Q}) == 93
    c = Counter(q["cat"] for q in Q)
    assert (c["cross"], c["own"], c["general"], c["none"], c["packless"], c["noask"], c["report"]) == (26, 9, 6, 13, 4, 2, 1)
    assert sum(q.get("baseline", False) for q in Q) == 34
    assert sorted(q["id"] for q in Q if "fault" in q.get("tags", [])) == [f"in-{i:02d}" for i in range(1, 11)] + ["p5-01"]


def test_expected_slides_exist():
    for q in Q:
        for s in q["expect"].get("slides", []) + q["expect"].get("must_not_cite", []):
            m, sid = s.split("/")
            assert sid in DECK_IDS[m], (q["id"], s)


def test_slide_ids_follow_rule():
    for i, q in enumerate(Q):
        assert q.get("slide_id") == expected_slide_id(i, q), q["id"]


def test_user_questions_file():
    assert json.loads((EVAL / "user_questions.json").read_text()) == {"questions": []}
