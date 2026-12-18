import subprocess, sys, time
from pathlib import Path
import pytest
from ask_service import checks, textnorm
from ask_service.spoken import STARTERS, Checks, check_canary, num_value, run_checks, sentences, words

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
    assert len(STARTERS) == 58 and "It's" in STARTERS and "Finally" in STARTERS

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
                 "The KV cache keeps tokens warm so gpt2 answers quickly.", "Triton keeps the KV cache warm so prefill is quick."]:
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

def test_checks_p95_under_50ms():
    written = ("The KV cache stores keys and values for 2 layers. " * 30)[:1200]
    ref = written + "\n" + "\n".join(["Slide text about caches, prefill and 8000 tokens. " * 30] * 3)
    body = "The KV cache stores keys and values so prefill is quick. " * 4
    times = []
    for _ in range(1000):
        t = time.perf_counter(); run_checks(body, written, ref); check_canary(body, ["SENTINEL-CANARY-ALPHA"] * 20)
        times.append(time.perf_counter() - t)
    assert sorted(times)[949] < 0.050
