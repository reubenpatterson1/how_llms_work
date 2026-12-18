import json, sys, time, re, urllib.request, numpy as np, soundfile as sf
from faster_qwen3_tts import FasterQwen3TTS
items = json.load(open(sys.argv[1])); ref = sys.argv[2]; reftxt = open(sys.argv[3]).read().strip(); outdir = sys.argv[4]
SYS = ("You turn a written course answer into what a friendly, experienced instructor would say out loud to one learner. "
 "Rules: speak in first person, in plain conversational English with contractions. Do NOT repeat the written text word for word; "
 "rephrase it naturally, keeping every technical fact accurate and adding nothing new. Aim for 40 to 75 spoken words, in 3 to 5 short sentences. "
 "No lists, no markdown, no symbols, no slide numbers, no mention of sources or citations. "
 "If the basis is 'general', open with a natural version of: 'That's not something the slides cover, but in general...' and keep it brief. "
 "Spell out anything awkward to say (write 'K V cache' for KV cache, 'low-rank adaptation, or LoRA' only the first time). "
 "Reply with only the words to be spoken.")
UMM = (" Include exactly one natural thinking filler, written as 'Umm,', at a spot where a person would pause to gather a thought, such as before an explanation. Never inside a technical term.")
def rewrite(it, umm):
    body = {"model": "qwen4", "temperature": 0.5, "chat_template_kwargs": {"enable_thinking": False}, "max_tokens": 2500,
            "messages": [{"role": "system", "content": SYS + (UMM if umm else "")},
                         {"role": "user", "content": f"Learner's question: {it['question']}\nBasis: {it['basis']}\nWritten answer: {it['answer']}"}]}
    req = urllib.request.Request("http://127.0.0.1:8002/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    t = time.time(); r = json.load(urllib.request.urlopen(req, timeout=120)); dt = time.time() - t
    txt = (r["choices"][0]["message"].get("content") or "").strip()
    txt = re.sub(r"[*_`#]", "", txt).replace("\n", " ")
    return txt, dt
scripts = {}
for n, it in enumerate(items):
    scripts[it["id"]], dt = rewrite(it, n % 3 == 0); print(it["id"], "rewrite_s", round(dt, 1), len(scripts[it["id"]].split()), "words", flush=True)
m = FasterQwen3TTS.from_pretrained("Qwen/Qwen3-TTS-12Hz-1.7B-Base", device="cuda", local_files_only=True)
m.warmup()
rows = []
for it in items:
    text = scripts[it["id"]]; t0 = time.time(); first = None; chunks = []; sr = 24000
    for audio, sr, info in m.generate_voice_clone_streaming(text=text, language="English", ref_audio=ref, ref_text=reftxt, instruct="Speak warmly and expressively, like a friendly teacher in conversation, at a relaxed, unhurried pace with clear pauses between sentences and natural rises and falls in pitch."):
        if first is None: first = time.time() - t0
        chunks.append(np.asarray(audio).reshape(-1))
    wall = time.time() - t0; a = np.concatenate(chunks); dur = len(a) / sr
    sf.write(f"{outdir}/{it['id']}.wav", a, sr)
    rows.append({"id": it["id"], "basis": it["basis"], "question": it["question"], "written": it["answer"], "spoken": text,
                 "first_chunk_s": round(first, 2), "wall_s": round(wall, 2), "audio_s": round(dur, 2), "speed_x": round(dur / wall, 2)})
    print(it["id"], rows[-1]["first_chunk_s"], rows[-1]["audio_s"], rows[-1]["speed_x"], flush=True)
json.dump(rows, open(f"{outdir}/report.json", "w"), indent=1)
