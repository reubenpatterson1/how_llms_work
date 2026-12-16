# rules.txt edit draft

This is an edit instruction, not a file. `rules.txt` lives only on the ask host and is not in this repo; it has not been read for this draft. The user applies the edit on the host.

## The contract (spec section 8.4, verbatim)

- **R1.** It contains `{answer_policy}` exactly once, where today's "answer only from the SOURCES / decline" rule sits. The old sentence that forbids outside knowledge is removed, because the policy now governs it. The new image refuses to start (`RuntimeError`) if `{answer_policy}` is missing.
- **R2.** `{label}` (now always `course`) appears only in phrases that read correctly with that word, for example "the {label} slides".
- **R3.** If the rules describe citations, they say to cite bracketed ids exactly as written, including the part prefix.
- **R4.** Everything else (scope, secrecy, injection handling) is unchanged. Canaries are unchanged.

## Steps

1. Replace the sentence that says to answer only from the SOURCES or decline, and any sentence forbidding outside knowledge, with a line holding only `{answer_policy}`.
2. Check that every `{label}` reads correctly as `course`.
3. If the rules describe citations, use `Cite slides by their bracketed id exactly as written, including the part prefix, for example [part4/s5].`
4. Change nothing else; canaries are unchanged.
5. Save as `<data>/staging/rules.txt` only. The R3 `--tokenize` run validates it, because `load_runtime` refuses a file without exactly one `{answer_policy}`.
