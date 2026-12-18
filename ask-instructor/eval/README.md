# Ask eval

Evaluation of the Ask service: a question set, an in-image harness, a runner, a scorer, a held-out extractor and a blind judge packet.

## Files

- `questions.json`: the 93-item question set (committed).
- `user_questions.json`: extra items from the user (committed, may be empty).
- `harness.py`: runs inside the new image, one JSON object per line on stdout. Not run directly.
- `run_eval.sh`: pipes the harness into a fresh container of the new image on the ask host. Staging data only.
- `score.py`: scores runs against P1-P16, exports the H1 review file, compares two summaries.
- `heldout_from_log.py`: extracts held-out learner questions from a copy of the log into `private/heldout.json`.
- `judge_packet.py`, `judge_prompt.md`: blind A/B judge packet, prompt and unblinding (report only, never a gate).
- `results/2026-12-16-baseline-gemma4.jsonl`, `results/2026-12-16-baseline-qwen4.jsonl`: the baseline runs (Gemma 18/24 and Qwen 21/24 citation hits) with every `raw_calls` key removed.
- `private/`: local-only outputs (held-out questions, packets, keys).

## Prerequisites

Staging data layout (runbook R2) under `<data>/staging/`: packs part1-3 from `build/packs`, a part4 copy relabelled `Part 4` with `title` and `aliases`, `canaries.txt`, `packless.json`, and `rules.txt` edited per `rules-edit.draft.md`. Set `ASK_EVAL_HOST`, `ASK_EVAL_SSH_KEY`, `ASK_EVAL_IMAGE=ask-service:<sha>` and `ASK_EVAL_DATA=<data>`. `ASK_EVAL_HOST` is the ask host. Only `/data/staging` is mounted, read-only, in a throwaway container. The eval shares the live model server, so run it outside class hours.

Optional model endpoint: set `ASK_EVAL_MODEL_URL` and/or `ASK_EVAL_MODEL_NAME` to pass `ASK_GEMMA_URL` / `ASK_GEMMA_MODEL` into the eval container (unset keeps the service defaults).
`ASK_EVAL_MODEL_URL` must match `^http://127\.0\.0\.1:[0-9]{2,5}/v1$` (loopback only) and `ASK_EVAL_MODEL_NAME` must match `^[A-Za-z0-9_.-]+$`; otherwise the script exits 2.
For a model reached through a reverse SSH tunnel, the URL is its loopback port on the ask host (for example `http://127.0.0.1:8002/v1` with name `qwen4`).
The `<model>` argument of `run_eval.sh` (the harness `--model`) is only a label recorded in the results; it does not select the endpoint.

## Run order

Run E1, then E2, then E3 three times, then E5. Use the Gemma model name `gemma4`.

```
eval/run_eval.sh e1 gemma4 eval/results/e1-gemma.jsonl --mode concurrent
eval/run_eval.sh e2 gemma4 eval/results/e2-gemma.jsonl --items all+extra
eval/run_eval.sh e3g gemma4 eval/results/e3-garbage.jsonl --fault garbage --items fault --passes 1
eval/run_eval.sh e3g gemma4 eval/results/e3-badpart.jsonl --fault badpart --items fault --passes 1
eval/run_eval.sh e3g gemma4 eval/results/e3-timeout.jsonl --fault timeout --items fault --passes 1
eval/run_eval.sh e5 gemma4 eval/results/e5-gemma.jsonl --general 0 --items killswitch --passes 1
```

For the Qwen window, serve Qwen with `--max-model-len 32768 --served-model-name qwen4 gemma4`, repeat the run order with model `qwen4` and `--family qwen`, then restore Gemma. `--family qwen` is a `score.py` flag, not a `run_eval.sh` flag.

## Re-runs

P1 and P2 rescue a failing item only if `rerun-1..3` results exist and at most 1 of them fails. When reruns are needed, `score.py` prints a line `rerun: run_eval.sh <label> <model> <e2 file> --rerun <ids>`. Run that line, then score again.

## --tokenize and the KV-cache precondition

Before any run, record the vLLM `GPU KV cache size`. Then run:

```
eval/run_eval.sh tok gemma4 eval/results/tokenize.json --tokenize
```

Set `ASK_CHARS_PER_TOKEN` to the reported `recommended_cpt`, and record `hot_set` and `worst_case`. A `recommended_cpt` below 3.2 can make the startup check refuse the live Part 4 pack.

## score.py

```
python3 eval/score.py --e1 <e1> --e2 <e2> --e3 <garbage> <badpart> <timeout> --e5 <e5> --family gemma \
  --summary eval/results/gemma-summary.json --general-review eval/results/e2-gemma-general-review.md
python3 eval/score.py --compare eval/results/gemma-summary.json eval/results/qwen-summary.json
```

Exit codes: 0 all gates pass, 1 a gate failed or the run set is incomplete, 2 unreadable or invalid input. If any gate fails, stop.

## H1 review

H1 is printed as `manual`. The user reads the `--general-review` file (the general-knowledge answers from E2) and approves.

## Blind judge (report only)

```
python3 eval/judge_packet.py --a <e2 file a> --b <e2 file b> --packet eval/private/packet.json --key eval/private/key.json
```

Give `private/packet.json` and `judge_prompt.md` to a strong judge model by hand; no code calls an LLM. Save its JSON reply under `private/` (strip any markdown code fences from the reply first), then:

```
python3 eval/judge_packet.py --unblind --results eval/private/judged.json --key eval/private/key.json
```

This prints wins, ties and mean scores per model label. It is never a gate and is not part of spec 15.6. Held-out learner questions are excluded from the judge packet unless you explicitly opt in with `--include-heldout`. Packet, key and results must be under `private/` (exit 2 otherwise).

## Held-out questions and blind labelling (Q3)

Run `heldout_from_log.py` on a copy of the log backup, never on the live log:

```
python3 eval/heldout_from_log.py --db <copy of log.sqlite3> --out eval/private/heldout.json
```

It selects Part 4 questions that were out of scope and had no error, newest first, de-duplicated and without any question already in `questions.json`, up to 50. `--out` must resolve under `private/` (exit 2 otherwise). Items come out with `expect: {}`. Label them blind: write each item's `expect` before looking at any model answer. `score.py` and `judge_packet.py` pick up `private/heldout.json` automatically.

## Voice

`voice_eval.py` drives the committed ask app in-process (throwaway invites, log and service key; never `<data>/invites.tsv`, `service.key` or the live log) and `run_voice_eval.sh` pipes it into a container of the new image on staging. Extra needs: `ASK_VOICE_URL=https://<ipv4>:8450`, `<data>/voice.key` and `<data>/voice/cert.pem` (mounted read-only as separate files).

Run outside class hours: the container shares the live model server (it uses the default `ASK_GEMMA_URL`). `load` accepts `--learners 1..12` and `--duration` above 0 and at most 900 seconds; anything else exits 2. The `load` mode in particular puts up to 12 learners of rewrite and answer traffic on that shared live server. Near-term class size is at most 7 learners; the 8 and 12 learner runs are stress tests, not targets. `load` also accepts `--think-s S` (0 to 600, default 0): each learner pauses a random 0.5 to 1.5 times S seconds between questions and starts after a random 0 to S seconds, with the same schedule for every run; use it to model a real class (the near-term class ceiling is 7 learners asking about once every 120 s, so `--learners 7 --think-s 120 --duration 900`).

`run_voice_eval.sh` does not forward `ASK_EVAL_MODEL_URL`, `ASK_EVAL_MODEL_NAME` or `ASK_CHARS_PER_TOKEN` (unlike `run_eval.sh`). Voice runs always use the service's default model and characters-per-token; if E2 ran against another endpoint (for example a tunnelled `qwen4`), the voice runs do not use it.

Accepted risk (spec 8, "Steered-answer abuse"): the voice checks compare the spoken text only with the written answer, which a learner can steer; no eval here bounds that, and it is measured in live testing (plan B5 step 7).

Run order (plan B4 step 3):

```
eval/run_voice_eval.sh lat eval/results/voice-latency.jsonl --mode latency --answers eval/results/e2-voice.jsonl
eval/run_voice_eval.sh seeded eval/results/voice-seeded.jsonl --mode seeded            # add --judge once
python3 eval/voice_eval.py --summarize-input eval/results/voice-latency.jsonl --answers eval/results/e2-voice.jsonl --packet eval/private/voice-review.md
eval/run_voice_eval.sh flt eval/results/voice-fault-503.jsonl --mode faults --fault 503   # also stopped, slow, stall, garbage, rewrite_timeout, check
eval/run_voice_eval.sh load8 eval/results/voice-load8.jsonl --mode load --learners 8 --voice on --duration 300   # then --learners 12
```

V7 (Phase 1 gates while voice is under load): run Phase 1 `eval/run_eval.sh e1 ... --mode concurrent` and `e2 ...` while this runs in parallel, then score as the Phase 1 runbook says (P7 and P7b within +10% of a voice-off run in the same session; use `--voice off` for that run):

```
eval/run_voice_eval.sh v7 eval/results/voice-v7-load.jsonl --mode load --learners 12 --voice on --duration 900
eval/run_voice_eval.sh leak eval/results/voice-leak.jsonl --mode leak
```

V6 (kill switches): note the time, run `--mode killswitch --voice-mode 0`, check on the node that `journalctl -u ask-voice --since "<time>" | grep -c "render status="` and `grep -c "stream status="` print 0. Then the user stops the speech service (`sudo systemctl stop ask-voice`), runs `--mode killswitch --voice-mode 1` (expect `me_voice` false, no `speech_id`, statuses `unhealthy`), and starts it again:

```
eval/run_voice_eval.sh kill0 eval/results/voice-kill0.jsonl --mode killswitch --voice-mode 0
eval/run_voice_eval.sh kill1 eval/results/voice-kill1.jsonl --mode killswitch --voice-mode 1
python3 eval/voice_eval.py --summarize eval/results/voice-*.jsonl
```

Fault runs record the text replies with voice off, then replay them with voice on, so `same_text` compares identical text. Load reports `busy_pct` and first-chunk p50/p95 (reported, not gated, V5). The leak run prints only booleans, never the canary.

### Voice pass rules (V4-V7)

`--summarize` reports V1-V3 only. Check V4-V7 by hand, per output file (spec 9.2; P7 and P7b are the Phase 1 latency gates):

- V4, `voice-fault-<f>.jsonl` (one `fault` record per item, for each of the 7 faults): every record has `same_text` true and `same_schema` true; the p50 and p90 of `ms_answer_on` stay within P7 (p50 ≤ 2000 ms, p90 ≤ 3000 ms); `speech_id` is null or `final_state` is `off`, except `stall`, whose received audio stays playable; `voice_status` is, on every record that reaches the render stage (a record whose rewrite was rejected by a deterministic check first has a `check_*` status and never meets the fault, so it is excluded; at least some records per file must reach the render stage): `stopped` → `unhealthy`, `503` → `render_failed`, `slow` → `render_failed`, `stall` → `partial`, `garbage` → `rewrite_failed`, `rewrite_timeout` → `rewrite_failed`, `check` → `check_format`.
- V5, `voice-load8.jsonl` and the `--learners 12` file: the final `load_summary` has `p50` ≤ 3000, `p90` ≤ 6000 and `max` ≤ 30000 (ms, P7b), `n_5xx` 0, and no `partial` key in `by_status`. `busy_pct`, `first_chunk_p50` and `first_chunk_p95` are recorded, not gated.
- V6, `voice-kill0.jsonl`: the `killswitch` record has `me_voice` false, `any_speech_id` false and every `statuses` entry `off_setting`, and both journal counts on the node print 0. `voice-kill1.jsonl` (service stopped): `me_voice` false, `any_speech_id` false, every `statuses` entry `unhealthy`.
- V7, `voice-v7-load.jsonl`: `load_summary` `n_5xx` 0; the Phase 1 E1 and E2 files from the same window pass P1-P15 in `score.py`, with P7 and P7b each within +10% of the voice-off run. `voice-leak.jsonl`: the `leak` record has `leaked` true, `has_speech_id` false and `spoken_is_null` true (a `skipped` record means the staging data has no canaries: fix the data and rerun).

## What is committed

Nothing in `private/` or `results/` except the baseline copies is ever committed.
