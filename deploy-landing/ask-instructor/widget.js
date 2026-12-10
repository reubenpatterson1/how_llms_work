export const LIMITS = {
  minHoldMs: 400,
  maxRecordMs: 30000,
  maxChars: 500,
  historyTurns: 3,
  replyTimeoutMs: 45000,
  wordDelayMs: 60,
  hintMs: 1800,
  recheckMs: 30000,
  greetingFallbackMs: 8000,
}

export const TEXT = {
  open: 'Ask the instructor',
  title: 'Ask the instructor',
  sub: (label) => `AI assistant · answers come from the ${label} slides`,
  greeting: "Go ahead and ask your question and I'll respond in this chat window.",
  intro: (label) => `Ask about anything in ${label}. Questions and answers are saved for the instructor to review. Recordings are not kept.`,
  placeholder: 'Hold the mic and speak, or type here',
  typeOnly: 'Type your question',
  shortPress: 'Keep the button down while you speak.',
  discarded: 'Thrown away. Nothing was sent.',
  answering: 'Answering…',
  listening: (s) => `Listening 0:${String(s).padStart(2, '0')} · let go to send`,
  micBlocked: 'The microphone is blocked for this site. You can still type your question.',
  notReady: 'The assistant is starting up. Try again in a few minutes.',
  chip: (c) => `Slide ${c.number} · ${c.title}`,
}

export function errorMessage(code) {
  if (code === 'no_speech') return "I didn't catch that. Hold the button and try again."
  if (code === 'rate') return "You've reached the limit for now. Try again later."
  if (code === 'not_ready') return TEXT.notReady
  return 'Something went wrong on my side. Please ask again.'
}

export function readStage(doc) {
  const el = doc.querySelector('.pipeline-counter')
  if (!el) return 1
  const m = /^\s*(\d+)\s*\/\s*\d+/.exec(el.textContent)
  if (!m) return 1
  const k = parseInt(m[1], 10)
  return k >= 1 ? k : 1
}

export function panelWidth(windowWidth) {
  return Math.min(520, Math.max(360, Math.round(windowWidth * 0.28)))
}

export function pickMime(isSupported) {
  for (const type of ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4']) {
    if (isSupported(type)) return type
  }
  return ''
}

export function createApi({ fetch, invite, module, timeoutMs = LIMITS.replyTimeoutMs }) {
  async function call(url, init) {
    const ctl = new AbortController()
    const timer = setTimeout(() => ctl.abort(), timeoutMs)
    try {
      const res = await fetch(url, { ...init, signal: ctl.signal })
      if (res.status === 204) return { ok: true, data: null }
      if (res.status >= 200 && res.status < 300) {
        try {
          return { ok: true, data: await res.json() }
        } catch {
          return { ok: false, error: 'failed' }
        }
      }
      let error = 'failed'
      try {
        const body = await res.json()
        if (body && typeof body.error === 'string' && body.error) error = body.error
      } catch {
        // no usable body
      }
      return { ok: false, error }
    } catch {
      return { ok: false, error: 'failed' }
    } finally {
      clearTimeout(timer)
    }
  }

  const getHeaders = { 'X-Ask-Invite': invite }
  const postHeaders = (type) => ({ 'X-Ask-Invite': invite, 'X-Requested-With': 'ask-instructor', 'Content-Type': type })

  return {
    me() {
      return call('/api/ask/me?module=' + encodeURIComponent(module), { headers: getHeaders, cache: 'no-store' })
    },
    log(params) {
      const q = new URLSearchParams()
      for (const [k, v] of Object.entries(params || {})) {
        if (v !== undefined && v !== null && v !== '') q.append(k, v)
      }
      const qs = q.toString()
      return call('/api/ask/log' + (qs ? '?' + qs : ''), { headers: getHeaders, cache: 'no-store' })
    },
    transcribe(blob) {
      return call('/api/ask/transcribe?module=' + encodeURIComponent(module), {
        method: 'POST',
        headers: postHeaders(blob.type),
        body: blob,
      })
    },
    answer(payload) {
      return call('/api/ask/answer', {
        method: 'POST',
        headers: postHeaders('application/json'),
        body: JSON.stringify({ ...payload, module }),
      })
    },
    feedback(id, rating) {
      return call('/api/ask/feedback', {
        method: 'POST',
        headers: postHeaders('application/json'),
        body: JSON.stringify({ id, rating }),
      })
    },
  }
}

export function createHold({ start, stop, cancel, onState, now = Date.now, setTimer = setTimeout, clearTimer = clearTimeout }) {
  let state = 'idle'
  let startedAt = 0
  let timer = null

  function clear() {
    if (timer !== null) {
      clearTimer(timer)
      timer = null
    }
  }

  function press() {
    if (state !== 'idle') return
    start()
    startedAt = now()
    state = 'recording'
    onState('recording')
    timer = setTimer(release, LIMITS.maxRecordMs)
  }

  function release() {
    if (state !== 'recording') return
    clear()
    const short = now() - startedAt < LIMITS.minHoldMs
    state = 'idle'
    if (short) {
      cancel()
      onState('short')
    } else {
      stop()
    }
    onState('idle')
  }

  function cancelHold() {
    if (state !== 'recording') return
    clear()
    state = 'idle'
    cancel()
    onState('discarded')
    onState('idle')
  }

  function setEnabled(enabled) {
    if (enabled) {
      if (state !== 'disabled') return
      state = 'idle'
      onState('idle')
      return
    }
    if (state === 'disabled') return
    if (state === 'recording') {
      clear()
      cancel()
    }
    state = 'disabled'
    onState('disabled')
  }

  return {
    press,
    release,
    cancel: cancelHold,
    setEnabled,
    get state() { return state },
  }
}

export function createChat() {
  const turns = []
  return {
    add(turn) { turns.push(turn) },
    history() {
      return turns.slice(-LIMITS.historyTurns).map((t) => ({ question: t.question, answer: t.answer }))
    },
    turns,
  }
}
