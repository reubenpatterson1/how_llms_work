import subprocess, sys, time
from pathlib import Path
import pytest
from ask_service import checks, textnorm
from ask_service.spoken import REWRITE_SYSTEM, STARTERS, Checks, check_canary, num_value, run_checks, sentences, words

W = "The router picks 2 parts and the KV cache keeps 8,000 tokens warm for vLLM."
REF = W + "\nKV cache reuse speeds up prefill."

def test_textnorm_is_the_single_source():
    assert checks._norm is textnorm._norm and checks.LEAD_IN is textnorm.LEAD_IN and checks._LEAD_IN_RE is textnorm._LEAD_IN_RE

def test_spoken_is_stdlib_only():
    code = "import sys\nfor m in ('PIL','flask','werkzeug','requests','numpy'): sys.modules[m] = None\nimport ask_service.spoken"
    r = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr

def test_words_and_sentences():
    assert words("Hi -- there 2 , x") == ["Hi", "there", "2", "x"]
    assert sentences("A b.  C d?\nE!") == ["A b.", "C d?", "E!"]
    assert len(STARTERS) == 61 and "It's" in STARTERS and "Finally" in STARTERS

@pytest.mark.parametrize("body", ["See [this] now please, friend, it is fine here.", "Use `code` here in the shell today, it is fine.",
    "Read the http page now and then later on today.", "Go to www.example.org for the full details today.",
    "A | B are both used by the router here today.", "This has a back\\slash in the text today, ok.", "So # marks a heading in many places here."])
def test_c1_format(body):
    assert run_checks(body, W, REF).status == "check_format"

def test_c2_length_and_shortening():
    assert run_checks("Too short to say.", W, REF).status == "check_cap"
    s1, s2 = " ".join(["word"] * 40) + ".", " ".join(["more"] * 25) + "."
    assert run_checks(s1 + "\n" + s2, "word more", "word more") == Checks(None, s1, True)
    assert run_checks(" ".join(["word"] * 61) + ".", "word", "word").status == "check_cap"
    sixty = " ".join(["word"] * 59) + " end."
    assert (run_checks(sixty, "word end", "word end").status, run_checks(sixty, "word end", "word end").shortened) == (None, False)

def test_c3_source_talk():
    assert run_checks("Wait, actually the slides do touch on this point here.", W, REF).status == "check_source_talk"
    assert run_checks("The router is waiting for the KV cache to warm up here.", W, REF).status is None

def test_c4_numbers():
    assert run_checks("The router picks 2 parts and keeps 8000 tokens warm for you.", W, REF).status is None
    assert run_checks("The router picks 3 parts and keeps the tokens warm for you.", W, REF).status == "check_numbers"
    assert run_checks("The router picks two parts and keeps the tokens warm for you.", W, REF).status is None
    assert run_checks("The router picks five parts and keeps the tokens warm for you.", W, REF).status == "check_numbers"
    assert run_checks("The router picks one of the parts and keeps the tokens warm.", W, REF).status is None

def test_c4_normalisation():
    w = "Use 3.0 GB, 1,000 rows and 50% of the time."
    assert run_checks("You use 3 gigabytes, 1000 rows and 50 percent of the time.", w, w).status is None
    assert run_checks("You use twenty five rows here for the whole time.", "Use 25 rows.", "Use 25 rows.").status == "check_numbers"
    assert (num_value("1,000"), num_value("3.0"), num_value("100"), num_value("1.5.3")) == ("1000", "3", "100", "1.5.3")

def test_c5_names():
    assert run_checks("The KV cache keeps tokens warm so vLLM answers quickly.", W, REF).status is None
    for body in ["The KV cache keeps tokens warm so Triton answers quickly.", "The KV cache keeps tokens warm so llamaCpp answers fast.",
                 "The KV cache keeps tokens warm so gpt2 answers quickly."]:
        assert run_checks(body, W, REF).status == "check_names", body
    assert run_checks("The KV cache keeps tokens warm so gpt4 answers quickly.", W, REF).status == "check_numbers"   # C4 runs before C5
    assert run_checks("Basically the KV cache keeps tokens warm for you, OK.", W, REF).status is None

def test_c5_trailing_period_and_apostrophes():
    assert run_checks("The tokens stay warm thanks to the KV cache and vLLM.", W, REF).status is None
    assert run_checks("It's simple: the KV cache keeps tokens warm for you.", W, REF).status is None
    assert run_checks("Don't worry, the KV cache keeps tokens warm for you.", W, REF).status == "check_names"

def test_first_failure_wins():
    assert run_checks("Wait, see [the] slides for this point today, friend.", W, REF).status == "check_format"

def test_c6_canary():
    assert check_canary("so the SENTINEL–CANARY–ALPHA appears", ["sentinel-canary-alpha"]) is True
    assert check_canary("nothing here at all", ["SENTINEL-CANARY-ALPHA", ""]) is False

def test_c6_canary_punctuation_variants():
    can = ["quiet orchard lantern"]
    for t in ["a quiet, orchard lantern here", "a quiet-orchard-lantern here", "quiet. Orchard lantern is it"]:
        assert check_canary(t, can) is True
    for t in ["quiet lantern in the orchard", "the quiet old orchard lantern", "quiet orchard lanterns", "xquiet orchard lantern"]:
        assert check_canary(t, can) is False

def test_c1_non_latin_is_format():
    assert run_checks("The KV cache keeps tokens warm, said Ру́бен Иванов on ТВ today.", W, REF).status == "check_format"
    assert run_checks("The KV cache keeps tokens warm \u2014 it\u2019s \u201Csimple\u201D \u2013 for you\u2026", W, REF).status is None

def test_checks_p95_under_50ms():
    written = ("The KV cache stores keys and values for 2 layers. " * 30)[:1200]
    ref = written + "\n" + "\n".join(["Slide text about caches, prefill and 8000 tokens. " * 30] * 3)
    body = "The KV cache stores keys and values so prefill is quick. " * 4
    times = []
    for _ in range(1000):
        t = time.perf_counter(); run_checks(body, written, ref); check_canary(body, ["SENTINEL-CANARY-ALPHA"] * 20)
        times.append(time.perf_counter() - t)
    assert sorted(times)[949] < 0.050


import json
from ask_service.prompt import _body
from ask_service.spoken import (OPENER, REWRITE_SCHEMA, REWRITE_SYSTEM, assemble, chunk, judge_body, parse_faithful,
                                prepare, rewrite, rewrite_body, umm_wanted)
from ask_service.checks import LEAD_IN

class Chat:
    def __init__(self, *replies): self.replies, self.bodies, self.timeouts = list(replies), [], []
    def __call__(self, body, timeout):
        self.bodies.append(body); self.timeouts.append(timeout); r = self.replies.pop(0)
        if isinstance(r, Exception): raise r
        return r

U, N = "0" * 32, "00000001" + "0" * 24

def test_rewrite_body_matches_prompt_body():
    msgs = [{"role": "system", "content": REWRITE_SYSTEM}, {"role": "user", "content": "WRITTEN ANSWER:\nCaches keep keys."}]
    assert rewrite_body("gemma4", LEAD_IN + "Caches keep keys.", "general") == _body("gemma4", msgs, 0.3, 200, "spoken_answer", REWRITE_SCHEMA)
    assert rewrite_body("m", "A.", "slides", "Reply with valid JSON.")["messages"][1]["content"] == "WRITTEN ANSWER:\nA.\n\nReply with valid JSON."
    assert REWRITE_SYSTEM.startswith("You turn a written answer into what a friendly teacher would say out loud")
    assert REWRITE_SYSTEM.endswith("Do not greet, and do not use filler words such as um, uh or umm.")

def test_rewrite_retry_on_invalid_json_once():
    c = Chat("nope", json.dumps({"spoken": "Fine words."}))
    r = rewrite(c, "m", "W.", "slides")
    assert (r.body, r.retried, r.status, c.timeouts) == ("Fine words.", True, None, [4.0, 4.0])
    assert c.bodies[1]["messages"][1]["content"].endswith("\n\nReply with valid JSON.")
    assert rewrite(Chat("nope", "[]"), "m", "W.", "slides").status == "rewrite_failed"

def test_rewrite_retry_on_cap_once():
    long = " ".join(["word"] * 70) + "."
    c = Chat(json.dumps({"spoken": long}), json.dumps({"spoken": long}))
    r = rewrite(c, "m", "W.", "slides")
    assert (r.body, r.retried, len(c.bodies)) == (long, True, 2)
    assert c.bodies[1]["messages"][1]["content"].endswith("Your last version had 70 words. Write at most 50 words.")

def test_rewrite_no_retry_otherwise():
    c = Chat(json.dumps({"spoken": "Hi [there]."})); r = rewrite(c, "m", "W.", "slides")
    assert (r.body, r.retried, len(c.bodies)) == ("Hi [there].", False, 1)
    c = Chat(RuntimeError("down")); assert (rewrite(c, "m", "W.", "slides").status, len(c.bodies)) == ("rewrite_failed", 1)

def test_judge_body_and_parse():
    b = judge_body("m", LEAD_IN + "Caches help.", "Caches help a lot.")
    assert (b["max_tokens"], b["temperature"], b["response_format"]["json_schema"]["name"]) == (8, 0, "faithful_check")
    assert b["messages"][1]["content"] == "WRITTEN:\nCaches help.\n\nSPOKEN:\nCaches help a lot."
    assert (parse_faithful('{"faithful": true}'), parse_faithful('{"faithful": "no"}'), parse_faithful("x")) == (True, None, None)

def test_umm_and_assembly():
    assert umm_wanted(U) and not umm_wanted(N) and umm_wanted("00000003" + "f" * 24)
    assert assemble("A is B. C is D.", "slides", U) == "A is B. Umm, C is D."
    assert assemble("A is B.", "slides", U) == "Umm, A is B."
    assert assemble("A is B. C is D.", "general", N) == OPENER + "A is B. C is D."
    assert assemble("A is B.", "general", U) == OPENER + "Umm, A is B."
    assert assemble("A is B. C is D. E is F.", "slides", U).count("Umm") == 1

def s(n, w="word"): return " ".join([w] * (n - 1) + [w + "."])

def test_chunk_modes():
    t = " ".join([s(3), s(4), s(10), s(12), s(20)])
    assert chunk(t) == [t]                                   # default CHUNK_MODE is "one" (R33)
    assert chunk(t, "groups") == [s(3) + " " + s(4), s(10) + " " + s(12), s(20)]
    assert chunk(s(40), "groups") == [s(40)]
    assert chunk(" ".join([s(8), s(35), s(5)]), "groups") == [s(8), s(35), s(5)]
    assert chunk(t, "two") == [s(3) + " " + s(4), " ".join([s(10), s(12), s(20)])]
    assert chunk(t, "one") == [t]
    c = chunk(" ".join([s(6)] + [s(16)] * 6), "groups")
    assert len(c) == 5 and c[4] == " ".join([s(16)] * 3)

W2 = "The KV cache keeps tokens warm. It speeds up prefill."

def test_prepare_paths():
    p = prepare("The KV cache keeps tokens warm. It speeds up prefill a lot.", W2, W2, "general", U, [])
    assert p.status is None and p.spoken == OPENER + "The KV cache keeps tokens warm. Umm, It speeds up prefill a lot."
    assert p.chunks == (p.spoken,)                           # "one": the whole text, opener and Umm included
    assert prepare("The KV cache keeps tokens warm. It speeds up prefill a lot.", W2, W2, "general", U, [], "groups").chunks[0] == OPENER + "The KV cache keeps tokens warm."
    assert p.body_words == 12
    bad = prepare("Wait, the slides do cover this one after all.", W2, W2, "slides", N, [])
    assert (bad.status, bad.spoken, bad.chunks) == ("check_source_talk", "Wait, the slides do cover this one after all.", ())
    leak = prepare("The KV cache keeps tokens warm near the quiet orchard lantern.", W2, W2, "slides", N, ["quiet orchard lantern"])
    assert (leak.status, leak.spoken, leak.chunks) == ("check_canary", None, ())

def test_model_opener_is_rejected_not_doubled():
    p = prepare("That's not something the slides cover, but in general, caches help a lot here.", W2, W2, "general", N, [])
    assert p.status == "check_source_talk"


R37_CASES = [
    # A: number words two..ninety in the written text justify digits
    ("The pipeline has 4 stages and each stage makes 4 artifacts in turn.", "The pipeline has four stages that make four artifacts.", None),
    ("The pipeline has 5 stages and each stage makes 5 artifacts in turn.", "The pipeline has four stages that make four artifacts.", "check_numbers"),
    ("The server handles 200 requests every second in total today.", "The server handles two hundred requests every second.", "check_numbers"),
    ("The server handles 2 requests every second in total today.", "The server handles two hundred requests every second.", "check_numbers"),
    ("The server handles 100 requests every second in total today.", "The server handles two hundred requests every second.", "check_numbers"),
    ("It keeps 25 rows in the table for the whole time.", "It keeps twenty-five rows in the table.", "check_numbers"),
    ("It keeps 5 rows in the table for the whole time.", "It keeps twenty-five rows in the table.", "check_numbers"),
    ("It keeps 1000 rows in the table for the whole time.", "It keeps four thousand rows in the table.", "check_numbers"),
    ("It keeps 1 row in the table for the whole time here.", "It keeps one row in the table.", "check_numbers"),
    # B: all-caps HTTP/HTTPS without : or / is not a link
    ("It polls the ingress until it gets an HTTP 200 response back.", "It polls the ingress until it gets an HTTP 200 response.", None),
    ("It uses HTTPS everywhere and the router picks 2 parts too.", "It uses HTTPS everywhere and the router picks two parts.", None),
    ("Visit http://example.org for more on this topic today.", "Visit the site.", "check_format"),
    ("Visit HTTP://example.org for more on this topic today.", "Visit the site.", "check_format"),
    ("Visit HTTPS://example.org for more on this topic today.", "Visit the site.", "check_format"),
    # C: the degree sign is speakable
    ("For Chicago it showed 39.6\u00b0F with scattered clouds that day.", "Chicago was 39.6\u00b0F with scattered clouds.", None),
    ("For Chicago it showed 41.0\u00b0F with scattered clouds that day.", "Chicago was 39.6\u00b0F with scattered clouds.", "check_numbers"),
    # D: Just, Over, One are sentence starters
    ("Just remember the KV cache keeps tokens warm for vLLM here.", "Remember the KV cache keeps tokens warm for vLLM here.", None),
    ("Over time the KV cache keeps tokens warm for vLLM here too.", "Remember the KV cache keeps tokens warm for vLLM here.", None),
    ("One example is that the router picks 2 parts for each question.", "The router picks two parts for each question, for example.", None),
    # E: a plural is known when its singular is in the reference
    ("Many teams run several vLLMs so the KV cache stays warm here.", "Remember the KV cache keeps tokens warm for vLLM here.", None),
    ("Many teams run several Tritons so the KV cache stays warm here.", "Remember the KV cache keeps tokens warm for vLLM here.", "check_names"),
    # F: wait is source talk only when the written answer lacks it
    ("Wave 1 has 2 components that have to wait for Wave 0 first.", "Wave 1 has two components that wait for Wave 0.", None),
    ("Wave 1 has 2 components that have to wait for Wave 0 first.", "Wave 1 has two components that depend on Wave 0.", "check_source_talk"),
    ("Wait, actually Wave 1 has 2 components that depend on Wave 0.", "Wave 1 has two components that depend on Wave 0.", "check_source_talk"),
    ("Wave 1 waits on Wave 0, and the slides show 2 components there.", "Wave 1 has two components that wait for Wave 0.", "check_source_talk"),
]

@pytest.mark.parametrize("body,written,status", R37_CASES)
def test_r37_relaxed_checks(body, written, status):
    assert run_checks(body, written, written).status == status

def test_r37_rewrite_prompt_number_sentence():
    assert "Write every number exactly as the written answer writes it, digits as digits and words as words, and never count items yourself or state a number the written answer does not. " in REWRITE_SYSTEM
    assert "Write numbers as digits exactly as they appear" not in REWRITE_SYSTEM


R37_REVIEW_CASES = [
    ("We run 2 replicas in the cluster for sure.", "We run two dozen replicas in the cluster.", "check_numbers"),
    ("It takes 2 seconds to finish the whole job.", "It takes two and a half seconds to finish.", "check_numbers"),
    ("It takes 2 seconds to finish the whole job.", "It takes two point five seconds to finish.", "check_numbers"),
    ("It takes 5 seconds to finish the whole job.", "It takes two point five seconds to finish.", "check_numbers"),
    ("It uses 2 of the memory here today for it.", "It uses two-thirds of the memory here today.", "check_numbers"),
    ("We have 3 of the memory free now for sure.", "three-quarters of the memory is free now.", "check_numbers"),
    ("It is 20 in the list overall now for sure.", "It is twenty-first in the list overall now.", "check_numbers"),
    ("It handles 2 requests per second here in total.", "two\u00a0hundred requests per second here", "check_numbers"),
    ("It keeps 5 rows in the table for the whole time.", "twenty\u2013five rows in the table", "check_numbers"),
    ("The pipeline has 4 stages and each stage makes 4 artifacts in turn.", "The pipeline has four stages that make four artifacts.", None),
    # B: link lookahead and "://"
    ("It answers with HTTP ://evil.org and nothing else here today.", "It answers with HTTP.", "check_format"),
    ("It answers with HTTP;//evil.org and nothing else here today.", "It answers with HTTP.", "check_format"),
    ("It answers with HTTPS.example.com and nothing else here today.", "It answers with HTTPS.", "check_format"),
    ("See evil://x.org for more on this topic today please.", "See the site.", "check_format"),
    ("It polls the ingress until it gets an HTTP 200 response back.", "It polls the ingress until it gets an HTTP 200 response.", None),
    # accented and plus-minus text stays rejected
    ("Ella est\u00e1 aqu\u00ed y habla de la cola de mensajes ahora mismo.", "She talks about the queue.", "check_format"),
    ("It keeps about 5 \u00b1 1 rows in the table for the whole time.", "It keeps about five rows in the table.", "check_format"),
    # E: length > 2 is required for the plural rule
    ("Many teams run several Xs so the cache stays warm here today.", "X keeps the cache warm for many teams.", "check_names"),
    # F: waiting is not wait
    ("Wave 1 has 2 components that have to wait for Wave 0 first.", "Wave 1 has two components that are waiting for Wave 0.", "check_source_talk"),
]

@pytest.mark.parametrize("body,written,status", R37_REVIEW_CASES)
def test_r37_review_cases(body, written, status):
    assert run_checks(body, written, written).status == status

LIVE_W = ('The main occupants of the window are system prompts, chat history, tool outputs, attachments, and retrieved documents. As a session grows, these pile up and dilute attention. Every token you include is a vote against every other token.')
LIVE_B = ("The biggest thing that causes attention deficits is all the context that piles up beyond your actual prompt. Things like system prompts, chat history, tool outputs, attachments, and retrieved documents all compete for attention. As a session grows, your single constraint's share of attention can collapse dramatically, because every token is a vote against every other token.")

# The last three None cases record the accepted residual (R39): single-word sentence-initial invented names pass.
R39_CASES = [
    (LIVE_B, LIVE_W, None),
    ('So the decompose process produced 9 components across 2 waves. That approach ended up saving 78% of the time. Pretty efficient way to break things down.', 'Decompose produced 9 components across 2 waves, resulting in a 78% time saving.', None),
    ("Think about it this way. If you try to feed a dense spec all at once, you blow past the model's effective context length. Splitting into scoped sessions keeps each agent working in a tight 8-32k token window.", "A dense spec should be split into a wave plan because a single session will exceed the model's effective context length. Each agent works in a small context window (8-32k tokens).", None),
    ('So the workflow first builds the Docker image and then pushes it to the registry. After that, it automatically applies the Helm chart. Everything happens in sequence without any manual steps.', 'The GitHub Actions workflow builds the Docker image, pushes it to the registry, and then applies the Helm chart automatically.', None),
    ('Self-attention means the KV cache keeps tokens warm for vLLM here.', W, None),
    ('Alice said the KV cache keeps tokens warm for vLLM here today.', W, None),
    ('Nvidia ships chips so the KV cache keeps tokens warm for vLLM.', W, None),
    ('Triton keeps the KV cache warm so prefill is quick.', W, None),
    ("Mohammed's team keeps the KV cache warm for vLLM here today.", W, 'check_names'),
    ('Mohammed’s team keeps the KV cache warm for vLLM here today.', W, 'check_names'),
    ('Evil Corp keeps the KV cache warm for vLLM here today, friend.', W, 'check_names'),
    ('Pretty Little Liars keeps the KV cache warm for vLLM here today.', W, 'check_names'),
    ('NVIDIA keeps the KV cache warm for vLLM here today, friend.', W, 'check_names'),
    ('OpenAI keeps the KV cache warm for vLLM here today, friend.', W, 'check_names'),
    ('Node.js keeps the KV cache warm for vLLM here today, friend.', W, 'check_names'),
    ('R keeps the KV cache warm for vLLM here today, my friend.', W, 'check_names'),
    ('Coca-Cola keeps the KV cache warm for vLLM here today, friend.', W, 'check_names'),
    ('Alice and Bob keep the KV cache warm for vLLM here today.', W, 'check_names'),
    ('The KV cache keeps tokens warm for vLLM here, like Redis does too.', W, 'check_names'),
    ('The KV cache keeps tokens warm here. Redis2 does this for vLLM.', W, 'check_names'),
]


@pytest.mark.parametrize("body,written,status", R39_CASES)
def test_r39_plain_openers(body, written, status):
    assert run_checks(body, written, written).status == status
