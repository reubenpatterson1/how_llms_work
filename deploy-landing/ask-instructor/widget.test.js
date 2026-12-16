// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach } from 'vitest'
import {
  LIMITS, TEXT, errorMessage, readStage, panelWidth, pickMime, createApi, createHold, createChat,
  subText, introText, answerExtras, mount,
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
