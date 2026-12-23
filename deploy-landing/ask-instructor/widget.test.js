// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach } from 'vitest'
import {
  setCaptureSession,
  LIMITS, TEXT, errorMessage, readStage, panelWidth, pickMime, createApi, createHold, createChat,
  subText, introText, answerExtras, mount,
  pcmToInt16, autoplaySetting, streamSpeech, createPlayer,
  VIDEO_MIME, videoSupported, streamVideo, faceReducer, fallbackSample,
  videoCheck, videoEnabled, introDelay, introRotation,
} from './widget.js'

afterEach(() => { vi.useRealTimers() })

describe('texts', () => {
  it('error messages', () => { expect(errorMessage('no_speech')).toBe("I didn't catch that. Hold the button and try again."); expect(errorMessage('rate')).toBe("You've reached the limit for now. Try again later."); expect(errorMessage('not_ready')).toBe(TEXT.notReady); for (const c of ['failed', 'busy', 'too_long', 'not_here', undefined]) expect(errorMessage(c)).toBe('Something went wrong on my side. Please ask again.') })
  it('listening counter', () => { expect(TEXT.listening(4)).toBe('Listening 0:04 · let go to send'); expect(TEXT.listening(30)).toBe('Listening 0:30 · let go to send') })
  it('labels', () => { expect(TEXT.sub('Module 4')).toBe('AI assistant · answers come from the Module 4 slides'); expect(TEXT.chip({ number: 9, title: 'Decompose Output' })).toBe('Slide 9 · Decompose Output'); expect(TEXT.intro('Module 4')).toBe('Ask about anything in Module 4. Questions and answers are saved for the instructor to review. Recordings are not kept.') })
  it('limits', () => { expect(LIMITS).toMatchObject({ minHoldMs: 400, maxRecordMs: 30000, maxChars: 500, historyTurns: 3, replyTimeoutMs: 45000 }) })
})

describe('readStage', () => {
  const docWith = (html) => { const d = document.implementation.createHTMLDocument('t'); d.body.innerHTML = html; return d }
  it('parses "3 / 5" as 3', () => { expect(readStage(docWith('<div class="pipeline-counter">3 / 5</div>'))).toBe(3) })
  it('is 1 without a counter', () => { expect(readStage(docWith('<p>x</p>'))).toBe(1) })
  it('is 1 for junk text', () => { expect(readStage(docWith('<div class="pipeline-counter">soon</div>'))).toBe(1) })
})

describe('panelWidth', () => { it.each([[1000, 360], [1500, 420], [2400, 520]])('%i -> %i', (w, p) => expect(panelWidth(w)).toBe(p)) })

describe('pickMime', () => {
  it('prefers webm with opus', () => { expect(pickMime(() => true)).toBe('audio/webm;codecs=opus') })
  it('falls back to mp4 when only mp4 is supported', () => { expect(pickMime((t) => t === 'audio/mp4')).toBe('audio/mp4') })
  it("is '' when nothing is supported", () => { expect(pickMime(() => false)).toBe('') })
})

const reply = (status, body) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => { if (body === undefined) throw new Error('no json'); return body },
})
const mk = (fetch) => createApi({ fetch, invite: 'inv', module: 'part4' })

describe('createApi', () => {
  it('me: GET /api/ask/me?module=part4 with the invite header and cache no-store', async () => {
    const fetch = vi.fn(async () => reply(200, { a: 1 }))
    const r = await mk(fetch).me()
    expect(r).toEqual({ ok: true, data: { a: 1 } })
    const [url, opts] = fetch.mock.calls[0]
    expect(url).toBe('/api/ask/me?module=part4')
    expect(opts.headers).toEqual({ 'X-Ask-Invite': 'inv' })
    expect(opts.cache).toBe('no-store')
    expect(opts.signal).toBeDefined()
  })
  it('transcribe: POST the blob to /api/ask/transcribe?module=part4 with its type and both headers', async () => {
    const fetch = vi.fn(async () => reply(200, { text: 'hi' }))
    const blob = new Blob(['x'], { type: 'audio/webm' })
    const r = await mk(fetch).transcribe(blob)
    expect(r).toEqual({ ok: true, data: { text: 'hi' } })
    const [url, opts] = fetch.mock.calls[0]
    expect(url).toBe('/api/ask/transcribe?module=part4')
    expect(opts.method).toBe('POST')
    expect(opts.body).toBe(blob)
    expect(opts.headers).toEqual({ 'X-Ask-Invite': 'inv', 'X-Requested-With': 'ask-instructor', 'Content-Type': 'audio/webm' })
  })
  it('answer: adds module, sends JSON to /api/ask/answer with both headers', async () => {
    const fetch = vi.fn(async () => reply(200, { answer: 'ok' }))
    const r = await mk(fetch).answer({ question: 'q' })
    expect(r).toEqual({ ok: true, data: { answer: 'ok' } })
    const [url, opts] = fetch.mock.calls[0]
    expect(url).toBe('/api/ask/answer')
    expect(opts.method).toBe('POST')
    expect(opts.headers).toEqual({ 'X-Ask-Invite': 'inv', 'X-Requested-With': 'ask-instructor', 'Content-Type': 'application/json' })
    expect(JSON.parse(opts.body)).toEqual({ question: 'q', module: 'part4' })
  })
  it('feedback: POST {id, rating}; a 204 gives { ok: true, data: null }', async () => {
    const fetch = vi.fn(async () => reply(204))
    const r = await mk(fetch).feedback('abc', 1)
    expect(r).toEqual({ ok: true, data: null })
    const [url, opts] = fetch.mock.calls[0]
    expect(url).toBe('/api/ask/feedback')
    expect(opts.method).toBe('POST')
    expect(opts.headers['X-Requested-With']).toBe('ask-instructor')
    expect(JSON.parse(opts.body)).toEqual({ id: 'abc', rating: 1 })
  })
  it('log: params become the query string', async () => {
    const fetch = vi.fn(async () => reply(204))
    await mk(fetch).log({ name: 'Ana', module: 'part4', skip: undefined, none: null, empty: '' })
    const [url, opts] = fetch.mock.calls[0]
    expect(url).toBe('/api/ask/log?name=Ana&module=part4')
    expect(opts.cache).toBe('no-store')
    expect(opts.headers).toEqual({ 'X-Ask-Invite': 'inv' })
  })
  it('non-2xx gives the body error', async () => {
    expect(await mk(vi.fn(async () => reply(429, { error: 'busy' }))).me()).toEqual({ ok: false, error: 'busy' })
    expect(await mk(vi.fn(async () => reply(500))).me()).toEqual({ ok: false, error: 'failed' })
  })
  it('network error, non-JSON 200 body and timeout all give failed', async () => {
    expect(await mk(vi.fn(async () => { throw new Error('net') })).me()).toEqual({ ok: false, error: 'failed' })
    expect(await mk(vi.fn(async () => reply(200))).me()).toEqual({ ok: false, error: 'failed' })
    vi.useFakeTimers()
    let signal
    const fetch = vi.fn((url, opts) => {
      signal = opts.signal
      return new Promise((_, reject) => opts.signal.addEventListener('abort', () => reject(new Error('aborted'))))
    })
    const p = mk(fetch).me()
    await vi.advanceTimersByTimeAsync(45000)
    expect(await p).toEqual({ ok: false, error: 'failed' })
    expect(signal.aborted).toBe(true)
  })
})

describe('createHold', () => {
  const setup = () => {
    vi.useFakeTimers()
    const t = { v: 0 }
    const states = []
    const start = vi.fn(), stop = vi.fn(), cancel = vi.fn()
    const hold = createHold({ start, stop, cancel, onState: (s) => states.push(s), now: () => t.v, setTimer: setTimeout, clearTimer: clearTimeout })
    return { t, states, start, stop, cancel, hold }
  }
  it('short press cancels and reports short', () => {
    const { t, states, stop, cancel, hold } = setup()
    hold.press(); t.v = 399; hold.release()
    expect(cancel).toHaveBeenCalledTimes(1)
    expect(stop).not.toHaveBeenCalled()
    expect(states).toEqual(['recording', 'short', 'idle'])
    expect(hold.state).toBe('idle')
  })
  it('release at 400 ms sends', () => {
    const { t, states, start, stop, cancel, hold } = setup()
    hold.press(); t.v = 400; hold.release()
    expect(start).toHaveBeenCalledTimes(1)
    expect(stop).toHaveBeenCalledTimes(1)
    expect(cancel).not.toHaveBeenCalled()
    expect(states).toEqual(['recording', 'idle'])
  })
  it('sends by itself at 30 s', () => {
    const { t, stop, hold } = setup()
    hold.press(); t.v = 30000
    vi.advanceTimersByTime(30000)
    expect(stop).toHaveBeenCalledTimes(1)
    expect(hold.state).toBe('idle')
  })
  it('cancel discards', () => {
    const { states, stop, cancel, hold } = setup()
    hold.press(); hold.cancel()
    expect(states).toEqual(['recording', 'discarded', 'idle'])
    expect(cancel).toHaveBeenCalledTimes(1)
    expect(stop).not.toHaveBeenCalled()
  })
  it('press is ignored while recording or disabled; release and cancel are ignored when idle', () => {
    const { states, start, stop, cancel, hold } = setup()
    hold.release(); hold.cancel()
    expect(states).toEqual([])
    hold.press(); hold.press()
    expect(start).toHaveBeenCalledTimes(1)
    hold.cancel()
    hold.setEnabled(false)
    expect(hold.state).toBe('disabled')
    const n = states.length
    hold.press(); hold.release(); hold.cancel()
    expect(start).toHaveBeenCalledTimes(1)
    expect(states.length).toBe(n)
    expect(stop).not.toHaveBeenCalled()
    expect(cancel).toHaveBeenCalledTimes(1)
  })
  it('setEnabled(false) during a recording cancels it; setEnabled(true) returns to idle', () => {
    const { states, stop, cancel, hold } = setup()
    hold.press(); hold.setEnabled(false)
    expect(cancel).toHaveBeenCalledTimes(1)
    expect(stop).not.toHaveBeenCalled()
    expect(hold.state).toBe('disabled')
    hold.setEnabled(true)
    expect(hold.state).toBe('idle')
    expect(states).toEqual(['recording', 'disabled', 'idle'])
    hold.setEnabled(true)
    expect(states).toEqual(['recording', 'disabled', 'idle'])
  })
})

describe('createChat', () => {
  it('history keeps the last three turns in order', () => {
    const chat = createChat()
    for (let i = 1; i <= 5; i++) chat.add({ question: 'q' + i, answer: 'a' + i, extra: i })
    expect(chat.turns.length).toBe(5)
    expect(chat.history()).toEqual([
      { question: 'q3', answer: 'a3' }, { question: 'q4', answer: 'a4' }, { question: 'q5', answer: 'a5' },
    ])
  })
})

describe('cross-part texts', () => {
  it('sub, intro, chipPart, badge', () => {
    expect(subText({ label: 'Part 4' })).toBe('AI assistant · answers come from the Part 4 slides')
    expect(subText({ label: 'Part 4', cross_part: true })).toBe('AI assistant · answers come from the course slides')
    expect(introText({ label: 'Part 4' })).toBe(TEXT.intro('Part 4'))
    expect(introText({ label: 'Part 4', cross_part: true })).toBe('Ask about anything in Part 4 or the rest of the course. Questions and answers are saved for the instructor to review. Recordings are not kept.')
    expect(introText({ label: 'Part 5', cross_part: true, has_pack: false })).toBe("Ask about anything from the earlier parts of the course. Answers don't use this part's slides yet. Questions and answers are saved for the instructor to review. Recordings are not kept.")
    expect(TEXT.chipPart({ label: 'Part 1', number: 3, title: 'Attention' })).toBe('Part 1 · Slide 3 · Attention')
    expect(TEXT.badge).toBe('General knowledge, not from the course')
    expect(LIMITS).toMatchObject({ replyTimeoutMs: 45000, answerTimeoutMs: 55000 })
  })
})
describe('answer timeout', () => {
  it('answer aborts at 55 s, other calls at 45 s', async () => {
    vi.useFakeTimers()
    const sig = []
    const fetch = vi.fn((u, o) => { sig.push(o.signal); return new Promise((_, rej) => o.signal.addEventListener('abort', () => rej(new Error('a')))) })
    const api = mk(fetch); const a = api.answer({ question: 'q' }); const m = api.me()
    await vi.advanceTimersByTimeAsync(45000)
    expect([sig[0].aborted, sig[1].aborted]).toEqual([false, true])
    await vi.advanceTimersByTimeAsync(10000)
    expect(sig[0].aborted).toBe(true)
    expect(await a).toEqual({ ok: false, error: 'failed' }); expect(await m).toEqual({ ok: false, error: 'failed' })
  })
})
describe('answerExtras', () => {
  const d = () => document.implementation.createHTMLDocument('t')
  it('old server data renders as v1', () => {
    const box = answerExtras(d(), window, { in_scope: true, citations: [{ slide_id: 's5', number: 2, title: 'T' }, { slide_id: 's18', number: 26, title: 'Assessment' }] }, 'part4', ['s18'])
    expect(box.className).toBe('aq-chips')
    expect([...box.children].map((c) => [c.tagName, c.dataset.slide, c.textContent])).toEqual([['BUTTON', 's5', 'Slide 2 · T'], ['SPAN', 's18', 'Slide 26 · Assessment']])
  })
  it('another part: span with data-module; same part with module: button', () => {
    const box = answerExtras(d(), window, { in_scope: true, citations: [{ slide_id: 'anatomy', number: 10, title: 'Anatomy', module: 'part3', label: 'Part 3' }, { slide_id: 's5', number: 2, title: 'T', module: 'part4', label: 'Part 4' }] }, 'part4', [])
    expect([box.children[0].tagName, box.children[0].dataset.module, box.children[0].textContent]).toEqual(['SPAN', 'part3', 'Part 3 · Slide 10 · Anatomy'])
    expect(box.children[1].tagName).toBe('BUTTON')
  })
  it('general: badge only', () => {
    const el = answerExtras(d(), window, { basis: 'general', in_scope: false, citations: [{ slide_id: 's5', number: 2, title: 'T' }] }, 'part4', [])
    expect([el.className, el.dataset.ask, el.textContent]).toEqual(['aq-badge', 'badge', 'General knowledge, not from the course'])
  })
  it('declined or no citations: null', () => {
    expect(answerExtras(d(), window, { in_scope: false, citations: [{ slide_id: 's5', number: 2, title: 'T' }] }, 'part4', [])).toBeNull()
    expect(answerExtras(d(), window, { in_scope: true, citations: [] }, 'part4', [])).toBeNull()
  })
  it('a same-part button dispatches llm:goto-slide', () => {
    const spy = vi.fn(); window.addEventListener('llm:goto-slide', spy)
    answerExtras(d(), window, { in_scope: true, citations: [{ slide_id: 's5', number: 2, title: 'T' }] }, 'part4', []).children[0].click()
    expect(spy.mock.calls[0][0].detail).toEqual({ id: 's5' })
  })
})
describe('mount', () => {
  it('does nothing without #root', () => {
    const doc = document.implementation.createHTMLDocument('t')
    expect(mount(doc, window, { me: { label: 'Part 5' }, invite: 'i', module: 'part5' })).toBeUndefined()
    expect(doc.getElementById('llm-ask-host')).toBeNull()
  })
})

describe('fix round 1', () => {
  it('packless intro wins over cross_part', () => {
    expect(introText({ label: 'Part 5', has_pack: false, cross_part: false })).toBe(TEXT.introPackless)
  })
  it('cross-part citation without label falls back to module', () => {
    expect(TEXT.chipPart({ module: 'part1', number: 3, title: 'A' })).toBe('part1 · Slide 3 · A')
  })
})

describe('voice texts', () => {
  it('texts, intro and limits', () => {
    expect([TEXT.listen, TEXT.stop, TEXT.voiceLabel, TEXT.listenAria, TEXT.autoplay]).toEqual(['Listen', 'Stop', 'AI-generated voice', 'Listen to this answer in an AI-generated voice', 'Play answers automatically'])
    expect(introText({ label: 'Module 4', voice: true })).toBe(TEXT.intro('Module 4') + " Answers can be played in an AI-generated version of the instructor's voice.")
    expect(introText({ label: 'Module 4' })).toBe(TEXT.intro('Module 4'))
    expect(LIMITS).toMatchObject({ speechPollMs: 500, speechPendingLimitMs: 20000, speechStreamLimitMs: 60000, speechTimeoutMs: 6000, speechMaxFails: 3, startLeadMs: 50, resumeBufferMs: 1000, voiceRate: 24000, voiceKeepAnswers: 5 })
  })
})

describe('speech api', () => {
  it('status with optional p; slices as ArrayBuffer by sample offset', async () => {
    const buf = new ArrayBuffer(4)
    const fetch = vi.fn(async (url) => url.includes('&from=') ? { ok: true, status: 200, arrayBuffer: async () => buf } : reply(200, { state: 'pending' }))
    const api = mk(fetch)
    expect(await api.speech('ab c')).toEqual({ ok: true, data: { state: 'pending' } })
    await api.speech('x', 2)
    expect(await api.speechSlice('x', 48000)).toEqual({ ok: true, data: buf })
    expect(fetch.mock.calls.map((c) => c[0])).toEqual(['/api/ask/speech?id=ab%20c', '/api/ask/speech?id=x&p=2', '/api/ask/speech?id=x&from=48000'])
    expect(fetch.mock.calls[0][1]).toMatchObject({ headers: { 'X-Ask-Invite': 'inv' }, cache: 'no-store' })
    expect(await mk(vi.fn(async () => reply(404, { error: 'gone' }))).speechSlice('x', 9)).toEqual({ ok: false, error: 'gone' })
  })
})

const pcm = (vals) => { const b = new ArrayBuffer(vals.length * 2); const d = new DataView(b); vals.forEach((v, i) => d.setInt16(2 * i, v, true)); return b }

describe('pcmToInt16 and autoplaySetting', () => {
  it('reads little-endian int16', () => { const a = pcmToInt16(pcm([0, 16384, -32768])); expect(a).toBeInstanceOf(Int16Array); expect(Array.from(a)).toEqual([0, 16384, -32768]) })
  it('defaults off, persists, survives a throwing storage', () => {
    const store = new Map(); const s = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) }
    expect(autoplaySetting(s).get()).toBe(false)
    autoplaySetting(s).set(true); expect(store.get('askVoiceAutoplay')).toBe('1'); expect(autoplaySetting(s).get()).toBe(true)
    const bad = { getItem() { throw new Error('x') }, setItem() { throw new Error('x') } }
    const a = autoplaySetting(bad); expect(a.get()).toBe(false); a.set(true); expect(a.get()).toBe(true)
    expect(autoplaySetting(null).get()).toBe(false)
  })
})

describe('streamSpeech', () => {
  const st = (state, samples, done = false) => ({ ok: true, data: { state, samples, rate: 24000, audio_ms: Math.floor(samples / 24), done } })
  const run = (statuses, slice = async (id, from) => ({ ok: true, data: pcm(new Array(100).fill(1)) })) => {
    vi.useFakeTimers(); let i = 0; const seen = []; const data = []
    const entry = { id: 'x', status: { state: 'pending', samples: 0, rate: null, audio_ms: 0, done: false }, rate: null, slices: [], held: 0, playedSent: false }
    const api = { speech: vi.fn(async () => statuses[Math.min(i++, statuses.length - 1)]), speechSlice: vi.fn(slice) }
    streamSpeech({ api, entry, intervalMs: 500, pendingLimitMs: 20000, limitMs: 60000, onUpdate: (s) => seen.push(s), onData: () => data.push(entry.held),
      setTimer: setTimeout, clearTimer: clearTimeout, now: Date.now })
    return { api, entry, seen, data }
  }
  it('fetches slices from the held offset and stops when done and complete', async () => {
    const r = run([st('pending', 0), st('ready', 100), st('ready', 200, true)])
    await vi.advanceTimersByTimeAsync(3000)
    expect(r.api.speechSlice.mock.calls.map((c) => c[1])).toEqual([0, 100]); expect(r.data).toEqual([100, 200])
    expect(r.api.speech).toHaveBeenCalledTimes(3); expect(r.entry.rate).toBe(24000)
  })
  it('pending past 20 s becomes off; a failed slice after audio ends as ready and done', async () => {
    let r = run([st('pending', 0)]); await vi.advanceTimersByTimeAsync(21000)
    expect(r.seen.at(-1)).toEqual({ state: 'off', samples: 0, rate: null, audio_ms: 0, done: true })
    let n = 0
    r = run([st('ready', 100), st('ready', 200)], async () => (n++ === 0 ? { ok: true, data: pcm(new Array(100).fill(1)) } : { ok: false, error: 'gone' }))
    await vi.advanceTimersByTimeAsync(2000)
    expect(r.seen.at(-1)).toEqual({ state: 'ready', samples: 100, rate: 24000, audio_ms: 4, done: true })
  })
  it('one failed request is retried on the next tick; three in a row end the loop', async () => {
    const bad = { ok: false, error: 'timeout' }
    let r = run([st('ready', 100), bad, st('ready', 200, true)]); await vi.advanceTimersByTimeAsync(3000)
    expect(r.data).toEqual([100, 200]); expect(r.seen.at(-1)).toMatchObject({ samples: 200, done: true })
    r = run([st('ready', 100), bad, bad, bad, st('ready', 200, true)]); await vi.advanceTimersByTimeAsync(3000)
    expect(r.seen.at(-1)).toEqual({ state: 'ready', samples: 100, rate: 24000, audio_ms: 4, done: true }); expect(r.api.speech).toHaveBeenCalledTimes(4)
  })
  it('applies a status only once its slice is held', async () => {
    let n = 0
    const r = run([st('ready', 100), st('ready', 100, true)], async () => (n++ === 0 ? { ok: false, error: 'timeout' } : { ok: true, data: pcm(new Array(100).fill(1)) }))
    await vi.advanceTimersByTimeAsync(2000)
    expect(r.seen.length).toBe(1); expect(r.seen[0]).toMatchObject({ state: 'ready', samples: 100, done: true }); expect(r.entry.held).toBe(100)
  })
})

describe('streamSpeech hardening', () => {
  const st = (state, samples, done = false) => ({ ok: true, data: { state, samples, rate: 24000, audio_ms: Math.floor(samples / 24), done } })
  const mkRun = (speech, slice = async () => ({ ok: true, data: pcm(new Array(100).fill(1)) }), cb = {}) => {
    vi.useFakeTimers(); const seen = []; const data = []
    const entry = { id: 'x', status: { state: 'pending', samples: 0, rate: null, audio_ms: 0, done: false }, rate: null, slices: [], held: 0, playedSent: false }
    const api = { speech: vi.fn(speech), speechSlice: vi.fn(slice) }
    const h = streamSpeech({ api, entry, intervalMs: 500, pendingLimitMs: 20000, limitMs: 60000,
      onUpdate: (s) => { seen.push(s); if (cb.onUpdate) cb.onUpdate(s) }, onData: () => { data.push(entry.held); if (cb.onData) cb.onData() },
      setTimer: setTimeout, clearTimer: clearTimeout, now: Date.now })
    return { api, entry, seen, data, h }
  }
  it('stop() while a status request is pending ends everything', async () => {
    let release; const r = mkRun(() => new Promise((res) => { release = res }))
    await vi.advanceTimersByTimeAsync(0); r.h.stop(); release(st('ready', 100)); await vi.advanceTimersByTimeAsync(5000)
    expect(r.api.speech).toHaveBeenCalledTimes(1); expect(r.api.speechSlice).not.toHaveBeenCalled(); expect(r.seen).toEqual([]); expect(r.data).toEqual([])
  })
  it('stop() while a slice request is pending applies nothing', async () => {
    let release; const r = mkRun(async () => st('ready', 100), () => new Promise((res) => { release = res }))
    await vi.advanceTimersByTimeAsync(0); r.h.stop(); release({ ok: true, data: pcm(new Array(100).fill(1)) }); await vi.advanceTimersByTimeAsync(5000)
    expect(r.api.speech).toHaveBeenCalledTimes(1); expect(r.seen).toEqual([]); expect(r.data).toEqual([]); expect(r.entry.held).toBe(0)
  })
  it('stop() while a timer is waiting cancels the next tick', async () => {
    const r = mkRun(async () => st('ready', 0))
    await vi.advanceTimersByTimeAsync(100); expect(r.api.speech).toHaveBeenCalledTimes(1); const n = r.seen.length
    expect(vi.getTimerCount()).toBe(1); r.h.stop(); expect(vi.getTimerCount()).toBe(0); await vi.advanceTimersByTimeAsync(5000)
    expect(r.api.speech).toHaveBeenCalledTimes(1); expect(r.seen.length).toBe(n)
  })
  it('a gone status ends the loop at once', async () => {
    const r = mkRun(async () => ({ ok: false, error: 'gone' })); await vi.advanceTimersByTimeAsync(3000)
    expect(r.api.speech).toHaveBeenCalledTimes(1); expect(r.seen.at(-1)).toEqual({ state: 'off', samples: 0, rate: null, audio_ms: 0, done: true })
  })
  it('a success resets the failure count: bad, ok, bad, ok, bad does not end the loop', async () => {
    const bad = { ok: false, error: 'timeout' }
    const r = mkRun(vi.fn().mockResolvedValueOnce(bad).mockResolvedValueOnce(st('ready', 0)).mockResolvedValueOnce(bad).mockResolvedValueOnce(st('ready', 0)).mockResolvedValueOnce(bad).mockResolvedValue(st('ready', 100, true)))
    await vi.advanceTimersByTimeAsync(5000)
    expect(r.seen.at(-1)).toMatchObject({ state: 'ready', samples: 100, done: true }); expect(r.entry.held).toBe(100)
  })
  it('a throwing onUpdate or a null 2xx body still ends with done', async () => {
    const seen2 = []
    let r = mkRun(async () => st('ready', 0), undefined, { onUpdate: (s) => { seen2.push(s); if (seen2.length === 1) throw new Error('boom') } })
    await vi.advanceTimersByTimeAsync(2000)
    expect(seen2.at(-1)).toMatchObject({ done: true }); expect(r.api.speech).toHaveBeenCalledTimes(1)
    r = mkRun(async () => st('ready', 100), undefined, { onData: () => { throw new Error('boom') } })
    await vi.advanceTimersByTimeAsync(2000)
    expect(r.seen.at(-1)).toMatchObject({ done: true })
    r = mkRun(async () => ({ ok: true, data: null })); await vi.advanceTimersByTimeAsync(2000)
    expect(r.seen.at(-1)).toEqual({ state: 'off', samples: 0, rate: null, audio_ms: 0, done: true })
  })
})

function fakeCtx(state = 'suspended') {
  const ctx = { currentTime: 0, state, started: [], sources: [], destination: {}, resume: vi.fn(async () => { ctx.state = 'running' }),
    createBuffer: (ch, n, rate) => { const d = new Float32Array(n); return { length: n, sampleRate: rate, duration: n / rate, getChannelData: () => d } },
    createBufferSource() { const s = { connect: vi.fn(), start: vi.fn((t) => ctx.started.push(t)), stop: vi.fn(), onended: null, buffer: null }; ctx.sources.push(s); return s } }
  return ctx
}
const ui = () => ({ texts: [], waiting: [], setText(t) { this.texts.push(t) }, setWaiting(w) { this.waiting.push(w) } })
const entryWith = (secs, done) => { const n = Math.round(secs * 24000); return { id: 'x', status: { state: 'ready', samples: n, rate: 24000, audio_ms: secs * 1000, done }, rate: 24000, slices: n ? [new Int16Array(n).fill(16384, 0, 1).fill(-32768, 1, 2)] : [], held: n, playedSent: false } }
const add = (e, secs) => { const n = Math.round(secs * 24000); e.slices.push(new Int16Array(n).fill(8192)); e.held += n; e.status = { ...e.status, samples: e.held } }

describe('createPlayer', () => {
  it('schedules held audio at currentTime + 50 ms, then later slices exactly at the end time; p sent once', async () => {
    const ctx = fakeCtx(); const api = { speech: vi.fn(async () => ({ ok: true, data: {} })) }
    const p = createPlayer({ api, makeContext: () => ctx, setTimer: setTimeout, clearTimer: clearTimeout }); const u = ui()
    const e = entryWith(2, false)
    await p.play(e, u, 'click'); expect(ctx.resume).toHaveBeenCalled(); expect(ctx.started).toEqual([0.05]); expect(u.texts.at(-1)).toBe('Stop')
    add(e, 1.5); p.onData(e); expect(ctx.started.length).toBe(2); expect(ctx.started[1]).toBeCloseTo(2.05, 6)
    expect(api.speech.mock.calls).toEqual([['x', 1]])
    p.stop(); await p.play(e, ui(), 'click'); expect(api.speech).toHaveBeenCalledTimes(1)
  })
  it('auto-start sends p=2', async () => {
    const ctx = fakeCtx('running'); const api = { speech: vi.fn(async () => ({ ok: true, data: {} })) }
    const p = createPlayer({ api, makeContext: () => ctx, setTimer: setTimeout, clearTimer: clearTimeout })
    await p.play(entryWith(2, true), ui(), 'auto'); expect(api.speech.mock.calls).toEqual([['x', 2]])
  })
  it('underrun waits with dots and resumes at >= 1000 ms buffered; finishes when done', async () => {
    const ctx = fakeCtx('running'); const p = createPlayer({ api: { speech: vi.fn(async () => ({})) }, makeContext: () => ctx, setTimer: setTimeout, clearTimer: clearTimeout })
    const u = ui(); const e = entryWith(2, false); await p.play(e, u, 'click')
    ctx.currentTime = 2.1; ctx.sources[0].onended(); expect(u.waiting.at(-1)).toBe(true)
    add(e, 0.5); p.onData(e); expect(ctx.started).toEqual([0.05])
    add(e, 0.6); p.onData(e); expect(ctx.started.length).toBe(2); expect(ctx.started[1]).toBeCloseTo(2.15, 6); expect(u.waiting.at(-1)).toBe(false)
    e.status = { ...e.status, done: true }; ctx.sources.at(-1).onended(); expect(u.texts.at(-1)).toBe('Listen'); expect(p.playingId).toBe(null)
  })
  it('stop stops every source and resets; prime creates the context once and resumes it', async () => {
    const ctx = fakeCtx(); const make = vi.fn(() => ctx)
    const p = createPlayer({ api: { speech: vi.fn(async () => ({})) }, makeContext: make, setTimer: setTimeout, clearTimer: clearTimeout })
    p.prime(); expect(ctx.resume).toHaveBeenCalledTimes(1); await Promise.resolve(); expect(p.running).toBe(true)
    const u = ui(); await p.play(entryWith(1, true), u, 'click'); p.stop()
    expect(ctx.sources.every((s) => s.stop.mock.calls.length === 1)).toBe(true); expect(u.texts.at(-1)).toBe('Listen'); expect(make).toHaveBeenCalledTimes(1)
  })
  it('audio arriving after the end time stalls with dots and, with enough held, resumes in the same call', async () => {
    const ctx = fakeCtx('running'); const p = createPlayer({ api: { speech: vi.fn(async () => ({})) }, makeContext: () => ctx, setTimer: setTimeout, clearTimer: clearTimeout })
    const u = ui(); const e = entryWith(2, false); await p.play(e, u, 'click')
    ctx.currentTime = 2.5; add(e, 1.2); p.onData(e)
    expect(u.waiting.slice(-2)).toEqual([true, false]); expect(ctx.started.length).toBe(2); expect(ctx.started[1]).toBeCloseTo(2.55, 6)
  })
  it('resumes any non-running state; a context that stays suspended resets the button and sends no p', async () => {
    const ctx = fakeCtx('interrupted'); const p = createPlayer({ api: { speech: vi.fn(async () => ({})) }, makeContext: () => ctx, setTimer: setTimeout, clearTimer: clearTimeout })
    p.prime(); expect(ctx.resume).toHaveBeenCalledTimes(1)
    const stuck = fakeCtx('suspended'); stuck.resume = vi.fn(async () => {}); const api = { speech: vi.fn(async () => ({})) }
    const q = createPlayer({ api, makeContext: () => stuck, setTimer: setTimeout, clearTimer: clearTimeout }); const u = ui()
    await q.play(entryWith(1, true), u, 'click')
    expect(stuck.resume).toHaveBeenCalled(); expect(stuck.started).toEqual([]); expect(u.texts.at(-1)).toBe('Listen'); expect(api.speech).not.toHaveBeenCalled(); expect(q.playingId).toBe(null)
  })
  it('prime never throws and sets the audio session to playback when it exists', () => {
    const boom = createPlayer({ api: {}, makeContext: () => { throw new Error('no audio') }, setTimer: setTimeout, clearTimer: clearTimeout })
    expect(() => boom.prime()).not.toThrow(); expect(boom.running).toBe(false)
    const nav = { audioSession: { type: 'auto' } }
    createPlayer({ api: {}, makeContext: () => fakeCtx('running'), setTimer: setTimeout, clearTimer: clearTimeout, nav }).prime(); expect(nav.audioSession.type).toBe('playback')
    const bad = { get audioSession() { throw new Error('x') } }
    expect(() => createPlayer({ api: {}, makeContext: () => fakeCtx('running'), setTimer: setTimeout, clearTimer: clearTimeout, nav: bad }).prime()).not.toThrow()
  })
  it('setCaptureSession sets play-and-record and never throws', () => {
    const nav = { audioSession: { type: 'playback' } }
    setCaptureSession(nav); expect(nav.audioSession.type).toBe('play-and-record')
    expect(() => setCaptureSession(null)).not.toThrow()
    expect(() => setCaptureSession({})).not.toThrow()
    const bad = { get audioSession() { throw new Error('x') } }
    expect(() => setCaptureSession(bad)).not.toThrow()
  })
  it('a buffer failure resets the button', async () => {
    const ctx = fakeCtx('running'); ctx.createBuffer = () => { throw new Error('bad') }
    const p = createPlayer({ api: { speech: vi.fn(async () => ({})) }, makeContext: () => ctx, setTimer: setTimeout, clearTimer: clearTimeout })
    const u = ui(); await p.play(entryWith(1, true), u, 'click'); expect(u.texts.at(-1)).toBe('Listen'); expect(ctx.started).toEqual([])
  })
})

describe('createPlayer fixes', () => {
  it('copies only the new slice, scaled by 1/32768', async () => {
    const ctx = fakeCtx('running'); const p = createPlayer({ api: { speech: vi.fn(async () => ({})) }, makeContext: () => ctx, setTimer: setTimeout, clearTimer: clearTimeout })
    const e = entryWith(2, false); await p.play(e, ui(), 'click')
    const first = ctx.sources[0].buffer.getChannelData(0); expect(first[0]).toBe(0.5); expect(first[1]).toBe(-1); expect(first.length).toBe(48000)
    add(e, 0.001); p.onData(e)
    const second = ctx.sources[1].buffer.getChannelData(0); expect(second.length).toBe(24); expect(Array.from(second)).toEqual(new Array(24).fill(0.25))
  })
  it('an underrun followed by done with nothing left clears the dots and the button', async () => {
    const ctx = fakeCtx('running'); const p = createPlayer({ api: { speech: vi.fn(async () => ({})) }, makeContext: () => ctx, setTimer: setTimeout, clearTimer: clearTimeout })
    const u = ui(); const e = entryWith(2, false); await p.play(e, u, 'click')
    ctx.currentTime = 2.1; ctx.sources[0].onended(); expect(u.waiting.at(-1)).toBe(true)
    e.status = { ...e.status, done: true }; p.onData(e)
    expect(u.waiting.at(-1)).toBe(false); expect(u.texts.at(-1)).toBe('Listen'); expect(p.playingId).toBe(null)
  })
  it('finish releases the recorded sources', async () => {
    const ctx = fakeCtx('running'); const p = createPlayer({ api: { speech: vi.fn(async () => ({})) }, makeContext: () => ctx, setTimer: setTimeout, clearTimer: clearTimeout })
    const u = ui(); const e = entryWith(1, true); await p.play(e, u, 'click')
    ctx.sources[0].onended(); expect(u.texts.at(-1)).toBe('Listen')
    p.stop(); expect(ctx.sources[0].stop).not.toHaveBeenCalled()
  })
})

describe('video texts and intro', () => {
  it('texts, mime, limits and intro', () => {
    expect(TEXT.videoLabel).toBe('AI-generated video of the instructor')
    expect(TEXT.videoIntro).toBe("Answers can be played as an AI-generated video of the instructor's face and voice.")
    expect(VIDEO_MIME).toBe('video/mp4; codecs="avc1.4D401F, mp4a.40.2"')
    expect(LIMITS).toMatchObject({ videoPollMs: 500, videoTimeoutMs: 6000, videoMaxFails: 3, videoLimitMs: 60000, videoDeadlineMs: 5500, videoFadeMs: 150, introEndMs: 4000, introLoadMs: 1000, introGraceMs: 1000 })
    expect(introText({ label: 'Module 4', video: true })).toBe(TEXT.intro('Module 4') + ' ' + TEXT.videoIntro)
    expect(introText({ label: 'Module 4', video: false, voice: true })).toBe(TEXT.intro('Module 4') + ' ' + TEXT.voiceIntro)
    expect(introText({ label: 'Module 4' })).toBe(TEXT.intro('Module 4'))
  })
})

describe('videoSupported', () => {
  const M = (v) => ({ isTypeSupported: vi.fn(() => v) })
  it('prefers ManagedMediaSource and needs exactly true', () => {
    const mms = M(true); const ms = M(false)
    expect(videoSupported({ ManagedMediaSource: mms, MediaSource: ms })).toBe(true)
    expect(mms.isTypeSupported).toHaveBeenCalledWith(VIDEO_MIME); expect(ms.isTypeSupported).not.toHaveBeenCalled()
    expect(videoSupported({ MediaSource: M(true) })).toBe(true)
    expect(videoSupported({ MediaSource: M(false) })).toBe(false)
    expect(videoSupported({ MediaSource: M('probably') })).toBe(false)
    expect(videoSupported({ MediaSource: { isTypeSupported() { throw new Error('x') } } })).toBe(false)
    expect(videoSupported({})).toBe(false)
    expect(videoSupported(undefined)).toBe(false)
  })
})

describe('video api urls and headers', () => {
  it('status with p or fb, chunks, idle', async () => {
    const buf = new ArrayBuffer(4)
    const fetch = vi.fn(async (url) => (url.includes('&from=') || url.includes('idle=1') || url.includes('intro=')) ? { ok: true, status: 200, arrayBuffer: async () => buf } : reply(200, { state: 'pending' }))
    const api = mk(fetch)
    expect(await api.video('ab c')).toEqual({ ok: true, data: { state: 'pending' } })
    await api.video('x', { p: 2 }); await api.video('x', { fb: 'wait' })
    expect(await api.videoChunks('x', 2, 5)).toEqual({ ok: true, data: buf })
    expect(await api.videoIdle()).toEqual({ ok: true, data: buf })
    expect(await api.videoIntro(3)).toEqual({ ok: true, data: buf })
    expect(fetch.mock.calls.map((c) => c[0])).toEqual(['/api/ask/video?id=ab%20c', '/api/ask/video?id=x&p=2', '/api/ask/video?id=x&fb=wait', '/api/ask/video?id=x&from=2&to=5', '/api/ask/video?idle=1', '/api/ask/video?intro=3'])
    for (const c of fetch.mock.calls) expect(c[1]).toMatchObject({ headers: { 'X-Ask-Invite': 'inv' }, cache: 'no-store' })
  })
})

describe('streamVideo', () => {
  const vs = (state, chunks, done = false) => ({ ok: true, data: { state, chunks, done } })
  const buf = () => new ArrayBuffer(8)
  const run = (statuses, chunksFn = async () => ({ ok: true, data: buf() })) => {
    vi.useFakeTimers(); let i = 0; const seen = []
    const entry = { id: 'x', parts: [], count: 0, status: { state: 'pending', chunks: 0, done: false } }
    const api = { video: vi.fn(async () => statuses[Math.min(i++, statuses.length - 1)]), videoChunks: vi.fn(chunksFn) }
    const h = streamVideo({ api, entry, intervalMs: 500, limitMs: 60000, onUpdate: (s) => seen.push(s), setTimer: setTimeout, clearTimer: clearTimeout, now: Date.now })
    return { api, entry, seen, h }
  }
  it('applies status only after chunks are held', async () => {
    let n = 0
    const r = run([vs('ready', 2), vs('ready', 2, true)], async () => (n++ === 0 ? { ok: false, error: 'timeout' } : { ok: true, data: buf() }))
    await vi.advanceTimersByTimeAsync(2000)
    expect(r.seen.length).toBe(1); expect(r.seen[0]).toMatchObject({ chunks: 2, done: true })
    expect(r.entry.count).toBe(2); expect(r.entry.parts.length).toBe(1)
    expect(r.api.videoChunks.mock.calls.map((c) => c.slice(1))).toEqual([[0, 2], [0, 2]])
  })
  it('fetches the next range and stops on done when complete', async () => {
    const r = run([vs('pending', 0), vs('ready', 2), vs('ready', 5, true)])
    await vi.advanceTimersByTimeAsync(3000)
    expect(r.api.videoChunks.mock.calls.map((c) => c.slice(1))).toEqual([[0, 2], [2, 5]])
    expect(r.api.video).toHaveBeenCalledTimes(3); expect(r.entry.count).toBe(5)
  })
  it('stops on off, gone, 3 failures and the 60 s cap', async () => {
    let r = run([vs('off', 0, true)]); await vi.advanceTimersByTimeAsync(2000)
    expect(r.seen).toEqual([{ state: 'off', chunks: 0, done: true }]); expect(r.api.video).toHaveBeenCalledTimes(1)
    r = run([vs('ready', 2), { ok: false, error: 'gone' }]); await vi.advanceTimersByTimeAsync(2000)
    expect(r.seen.at(-1)).toEqual({ state: 'ready', chunks: 2, done: true })
    r = run([{ ok: false, error: 'gone' }]); await vi.advanceTimersByTimeAsync(2000)
    expect(r.seen.at(-1)).toEqual({ state: 'off', chunks: 0, done: true })
    const bad = { ok: false, error: 'timeout' }
    r = run([vs('ready', 1), bad, bad, bad, vs('ready', 3, true)]); await vi.advanceTimersByTimeAsync(4000)
    expect(r.seen.at(-1)).toEqual({ state: 'off', chunks: 1, done: true }); expect(r.api.video).toHaveBeenCalledTimes(4)
    r = run([vs('pending', 0)]); await vi.advanceTimersByTimeAsync(61000)
    expect(r.seen.at(-1)).toEqual({ state: 'off', chunks: 0, done: true })
    r = run([vs('ready', 3)]); await vi.advanceTimersByTimeAsync(61000)
    expect(r.seen.at(-1)).toEqual({ state: 'ready', chunks: 3, done: true })
  })
  it('stop halts the loop', async () => {
    const r = run([vs('pending', 0)]); await vi.advanceTimersByTimeAsync(600); r.h.stop()
    const n = r.api.video.mock.calls.length; await vi.advanceTimersByTimeAsync(5000)
    expect(r.api.video).toHaveBeenCalledTimes(n)
  })
})

describe('faceReducer transition table', () => {
  const S = (name, ready = false) => ({ name, ready })
  it.each([
    [S('hidden'), 'video', S('idle')],
    [S('hidden'), 'listen', S('hidden')],
    [S('hidden'), 'auto', S('hidden')],
    [S('hidden'), 'ready', S('hidden')],
    [S('hidden'), 'off', S('hidden')],
    [S('hidden'), 'kill', S('hidden')],
    [S('idle'), 'listen', S('preparing')],
    [S('idle'), 'auto', S('preparing')],
    [S('idle', true), 'listen', S('playing', true)],
    [S('idle', true), 'auto', S('playing', true)],
    [S('idle'), 'ready', S('idle', true)],
    [S('preparing'), 'ready', S('playing', true)],
    [S('idle'), 'deadline', S('fallback')],
    [S('preparing'), 'deadline', S('fallback')],
    [S('idle'), 'off', S('fallback')],
    [S('preparing'), 'off', S('fallback')],
    [S('playing'), 'off', S('fallback')],
    [S('playing'), 'media-error', S('fallback')],
    [S('playing'), 'ended', S('idle')],
    [S('preparing'), 'stop', S('idle')],
    [S('playing'), 'stop', S('idle')],
    [S('idle'), 'stop', S('idle')],
    [S('idle'), 'kill', S('hidden')],
    [S('preparing'), 'kill', S('hidden')],
    [S('playing'), 'kill', S('hidden')],
    [S('fallback'), 'kill', S('hidden')],
    [S('fallback'), 'ready', S('fallback')],
    [S('fallback'), 'video', S('fallback')],
    [S('fallback'), 'listen', S('fallback')],
    [S('fallback'), 'stop', S('fallback')],
  ])('%j + %s -> %j', (from, ev, to) => {
    const out = faceReducer(from, ev)
    expect(out.name).toBe(to.name); expect(!!out.ready).toBe(to.ready)
  })
})

describe('player.play starts from fromSample', () => {
  it('starts mid-buffer and waits when fromSample equals held', async () => {
    let ctx = fakeCtx(); let api = { speech: vi.fn(async () => ({ ok: true, data: {} })) }
    let p = createPlayer({ api, makeContext: () => ctx, setTimer: setTimeout, clearTimer: clearTimeout })
    let e = entryWith(2, false); let u = ui()
    await p.play(e, u, 'click', 24000)
    expect(ctx.sources.length).toBe(1); expect(ctx.sources[0].buffer.length).toBe(24000)
    ctx = fakeCtx(); p = createPlayer({ api, makeContext: () => ctx, setTimer: setTimeout, clearTimer: clearTimeout })
    e = entryWith(2, false); u = ui()
    await p.play(e, u, 'click', e.held)
    expect(ctx.sources.length).toBe(0); expect(u.waiting.at(-1)).toBe(true)
    ctx = fakeCtx(); p = createPlayer({ api, makeContext: () => ctx, setTimer: setTimeout, clearTimer: clearTimeout })
    e = entryWith(1, false); u = ui()
    await p.play(e, u, 'click', 999999)
    expect(ctx.sources.length).toBe(0); expect(u.waiting.at(-1)).toBe(true)
  })
})

describe('fallbackSample', () => {
  it('rounds down to 100 ms', () => {
    expect(fallbackSample(1.37, 24000)).toBe(31200)
    expect(fallbackSample(0, 24000)).toBe(0)
  })
})

describe('videoCheck and videoEnabled', () => {
  it.each([
    [undefined, 'ignore'], [{ ok: false, error: 'failed' }, 'ignore'], [{ ok: true, data: null }, 'ignore'],
    [{ ok: true, data: { allowed: false } }, 'ignore'], [{ ok: true, data: { allowed: 'true', video: true } }, 'ignore'],
    [{ ok: true, data: { allowed: true, video: true } }, 'healthy'], [{ ok: true, data: { allowed: true, video: false } }, 'unhealthy'],
    [{ ok: true, data: { allowed: true } }, 'unhealthy'], [{ ok: true, data: { allowed: true, video: false, video_enabled: true } }, 'unhealthy'],
    [{ ok: true, data: { allowed: true, video: true, video_enabled: true } }, 'healthy'],
    [{ ok: true, data: { allowed: true, video: false, video_enabled: false } }, 'disabled'],
    [{ ok: true, data: { allowed: true, video: true, video_enabled: false } }, 'disabled'],
  ])('videoCheck(%j) is %s', (r, want) => { expect(videoCheck(r)).toBe(want) })
  it.each([
    [{ video_enabled: true, video: false }, true], [{ video_enabled: false, video: true }, false], [{ video: true }, true],
    [{ video: false }, false], [{}, false], [{ video_enabled: 'yes', video: false }, false],
  ])('videoEnabled(%j) is %s', (me, want) => { expect(videoEnabled(me)).toBe(want) })
})

describe('introDelay', () => {
  it.each([[3080, 0, 920], [3080, 100, 820], [4000, 0, 0], [4560, 0, 0], [3990, 500, 0]])('clip %i ms, %i ms gone -> %i', (clip, gone, want) => { expect(introDelay(clip, gone)).toBe(want) })
})

describe('introRotation', () => {
  const store = (init = {}) => ({ data: { ...init }, getItem(k) { return k in this.data ? this.data[k] : null }, setItem(k, v) { this.data[k] = String(v) } })
  const take = (rot, count, times) => Array.from({ length: times }, () => { const n = rot.peek(count); rot.played(n, count); return n })

  it('plays all six before any repeats, in every round, and never the same clip twice in a row', () => {
    for (let seed = 0; seed < 200; seed++) {
      const seq = take(introRotation(store()), 6, 18)
      for (const at of [0, 6, 12]) expect([...seq.slice(at, at + 6)].sort()).toEqual([1, 2, 3, 4, 5, 6])
      for (let i = 1; i < seq.length; i++) expect(seq[i]).not.toBe(seq[i - 1])
    }
  })
  it('peek does not use a clip up; a new page continues the round', () => {
    const s = store(); const a = introRotation(s)
    expect(a.peek(6)).toBe(a.peek(6))
    const first = take(a, 6, 3); const rest = take(introRotation(s), 6, 3)
    expect([...first, ...rest].sort()).toEqual([1, 2, 3, 4, 5, 6])
    expect(Object.keys(s.data)).toEqual(['askIntroQueue'])
  })
  it('starts a new round when the count changes; one clip repeats', () => {
    const s = store(); take(introRotation(s), 6, 2)
    expect(take(introRotation(s), 3, 3).sort()).toEqual([1, 2, 3])
    expect(take(introRotation(store()), 1, 3)).toEqual([1, 1, 1])
  })
  it.each(['', '{', 'null', '7', '[]', '{"count":6,"left":[9]}', '{"count":6,"left":[1,1]}', '{"count":6,"left":"x"}'])('broken stored value %s starts a new round', (bad) => {
    expect(take(introRotation(store({ askIntroQueue: bad })), 6, 6).sort()).toEqual([1, 2, 3, 4, 5, 6])
  })
  it.each([['throws', { getItem() { throw new Error('x') }, setItem() { throw new Error('x') } }], ['is null', null], ['cannot be written', { getItem: () => null, setItem() { throw new Error('full') } }]])('storage that %s: the round still works in this page', (_n, s) => {
    expect(take(introRotation(s), 6, 6).sort()).toEqual([1, 2, 3, 4, 5, 6])
  })
})
