export const LIMITS = {
  minHoldMs: 400,
  maxRecordMs: 30000,
  maxChars: 500,
  historyTurns: 3,
  replyTimeoutMs: 45000,
  answerTimeoutMs: 55000,
  wordDelayMs: 60,
  hintMs: 1800,
  recheckMs: 30000,
  greetingFallbackMs: 8000,
  speechPollMs: 500,
  speechPendingLimitMs: 20000,
  speechStreamLimitMs: 60000,
  speechTimeoutMs: 6000,
  speechMaxFails: 3,
  startLeadMs: 50,
  resumeBufferMs: 1000,
  voiceRate: 24000,
  voiceKeepAnswers: 5,
  videoPollMs: 500,
  videoTimeoutMs: 6000,
  videoMaxFails: 3,
  videoLimitMs: 60000,
  videoDeadlineMs: 5500,
  videoFadeMs: 150,
  introEndMs: 4000,
  introLoadMs: 1000,
  introGraceMs: 1000,
}

export const VIDEO_MIME = 'video/mp4; codecs="avc1.4D401F, mp4a.40.2"'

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
  subCross: 'AI assistant · answers come from the course slides',
  introCross: (label) => `Ask about anything in ${label} or the rest of the course. Questions and answers are saved for the instructor to review. Recordings are not kept.`,
  introPackless: "Ask about anything from the earlier parts of the course. Answers don't use this part's slides yet. Questions and answers are saved for the instructor to review. Recordings are not kept.",
  chipPart: (c) => `${c.label ?? c.module} · Slide ${c.number} · ${c.title}`,
  badge: 'General knowledge, not from the course',
  listen: 'Listen',
  stop: 'Stop',
  voiceLabel: 'AI-generated voice',
  listenAria: 'Listen to this answer in an AI-generated voice',
  voiceIntro: "Answers can be played in an AI-generated version of the instructor's voice.",
  autoplay: 'Play answers automatically',
  videoLabel: 'AI-generated video of the instructor',
  videoIntro: "Answers can be played as an AI-generated video of the instructor's face and voice.",
}

export function subText(me) {
  return me.cross_part ? TEXT.subCross : TEXT.sub(me.label)
}

export function introText(me) {
  const base = me.has_pack === false ? TEXT.introPackless : me.cross_part ? TEXT.introCross(me.label) : TEXT.intro(me.label)
  if (me.video === true) return base + ' ' + TEXT.videoIntro
  return me.voice === true ? base + ' ' + TEXT.voiceIntro : base
}

export function videoSupported(win) {
  try {
    const M = win.ManagedMediaSource || win.MediaSource
    return M.isTypeSupported(VIDEO_MIME) === true
  } catch {
    return false
  }
}

export function videoEnabled(me) {
  return typeof me.video_enabled === 'boolean' ? me.video_enabled : me.video === true
}

// One /me recheck reply for video: 'ignore' (failed request or the relay's allowed:false
// fallback), 'disabled' (switched off for this invite), 'healthy' or 'unhealthy'.
export function videoCheck(r) {
  if (!(r && r.ok && r.data && r.data.allowed === true)) return 'ignore'
  if (r.data.video_enabled === false) return 'disabled'
  return r.data.video === true ? 'healthy' : 'unhealthy'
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

export function setCaptureSession(nav) {
  try { if (nav && nav.audioSession) nav.audioSession.type = 'play-and-record' } catch { /* not supported */ }
}

export function createApi({ fetch, invite, module, timeoutMs = LIMITS.replyTimeoutMs, answerTimeoutMs = LIMITS.answerTimeoutMs }) {
  async function call(url, init, ms = timeoutMs, as = 'json') {
    const ctl = new AbortController()
    const timer = setTimeout(() => ctl.abort(), ms)
    try {
      const res = await fetch(url, { ...init, signal: ctl.signal })
      if (res.status === 204) return { ok: true, data: null }
      if (res.status >= 200 && res.status < 300) {
        try {
          return { ok: true, data: as === 'binary' ? await res.arrayBuffer() : await res.json() }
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
      }, answerTimeoutMs)
    },
    speech(id, p) {
      return call('/api/ask/speech?id=' + encodeURIComponent(id) + (p ? '&p=' + p : ''), { headers: getHeaders, cache: 'no-store' }, LIMITS.speechTimeoutMs)
    },
    speechSlice(id, from) {
      return call('/api/ask/speech?id=' + encodeURIComponent(id) + '&from=' + from, { headers: getHeaders, cache: 'no-store' }, LIMITS.speechTimeoutMs, 'binary')
    },
    video(id, extra) {
      const tail = extra && extra.p ? '&p=' + extra.p : extra && extra.fb ? '&fb=' + encodeURIComponent(extra.fb) : ''
      return call('/api/ask/video?id=' + encodeURIComponent(id) + tail, { headers: getHeaders, cache: 'no-store' }, LIMITS.videoTimeoutMs)
    },
    videoChunks(id, from, to) {
      return call('/api/ask/video?id=' + encodeURIComponent(id) + '&from=' + from + '&to=' + to, { headers: getHeaders, cache: 'no-store' }, LIMITS.videoTimeoutMs, 'binary')
    },
    videoIdle() {
      return call('/api/ask/video?idle=1', { headers: getHeaders, cache: 'no-store' }, LIMITS.videoTimeoutMs, 'binary')
    },
    videoIntro(n) {
      return call('/api/ask/video?intro=' + n, { headers: getHeaders, cache: 'no-store' }, LIMITS.videoTimeoutMs, 'binary')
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
    timer = setTimer(release, LIMITS.maxRecordMs)
    onState('recording')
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
      state = 'disabled'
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

export function pcmToInt16(buf) {
  const out = new Int16Array(buf.byteLength >> 1)
  const view = new DataView(buf)
  for (let i = 0; i < out.length; i++) out[i] = view.getInt16(2 * i, true)
  return out
}

export function autoplaySetting(storage) {
  const key = 'askVoiceAutoplay'
  let value = null
  return {
    get() {
      if (value !== null) return value
      try {
        return !!storage && storage.getItem(key) === '1'
      } catch {
        return false
      }
    },
    set(on) {
      value = !!on
      try {
        storage.setItem(key, on ? '1' : '0')
      } catch {
        // storage unavailable; the in-session value still applies
      }
    },
  }
}

export function introDelay(clipMs, elapsedMs) {
  return Math.max(0, LIMITS.introEndMs - clipMs - elapsedMs)
}

export function introRotation(storage, random = Math.random) {
  const key = 'askIntroQueue'
  let mem = null

  function valid(q, count) {
    return !!q && q.count === count && Array.isArray(q.left) && new Set(q.left).size === q.left.length &&
      q.left.every((n) => Number.isInteger(n) && n >= 1 && n <= count)
  }

  function read() {
    try {
      return JSON.parse(storage.getItem(key)) || mem
    } catch {
      return mem
    }
  }

  function save(q) {
    mem = q
    try {
      storage.setItem(key, JSON.stringify(q))
    } catch {
      // storage unavailable; the in-session queue still applies
    }
  }

  return {
    peek(count) {
      const q = read()
      if (valid(q, count) && q.left.length > 0) return q.left[0]
      const left = Array.from({ length: count }, (_, i) => i + 1)
      for (let i = count - 1; i > 0; i--) {
        const j = Math.floor(random() * (i + 1))
        ;[left[i], left[j]] = [left[j], left[i]]
      }
      const last = q ? q.last : null
      if (count > 1 && left[0] === last) [left[0], left[count - 1]] = [left[count - 1], left[0]]
      save({ count, left, last })
      return left[0]
    },
    played(n, count) {
      const q = read()
      save({ count, left: valid(q, count) ? q.left.filter((k) => k !== n) : [], last: n })
    },
  }
}

export function streamSpeech({ api, entry, intervalMs, pendingLimitMs, limitMs, onUpdate, onData, setTimer, clearTimer, now }) {
  const start = now()
  let stopped = false
  let timer = null
  let fails = 0

  function halt() {
    stopped = true
    if (timer !== null) clearTimer(timer)
    timer = null
  }

  function fail() {
    const status = {
      state: entry.held > 0 ? 'ready' : 'off',
      samples: entry.held,
      rate: entry.rate,
      audio_ms: entry.rate ? Math.floor((entry.held * 1000) / entry.rate) : 0,
      done: true,
    }
    entry.status = status
    halt()
    onUpdate(status)
  }

  function failed() {
    fails += 1
    if (fails >= LIMITS.speechMaxFails) fail()
  }

  async function step() {
    timer = null
    if (stopped) return
    const r = await api.speech(entry.id)
    if (stopped) return
    if (!r.ok) {
      if (r.error === 'gone') fail()
      else failed()
    } else if (r.data.state === 'off') {
      entry.status = r.data
      halt()
      onUpdate(r.data)
    } else {
      let proceed = true
      if (r.data.samples > entry.held) {
        const s = await api.speechSlice(entry.id, entry.held)
        if (stopped) return
        if (!s.ok) {
          if (s.error === 'gone') fail()
          else failed()
          proceed = false
        } else {
          const f = pcmToInt16(s.data)
          if (f.length) {
            entry.slices.push(f)
            entry.held += f.length
            entry.rate = r.data.rate
            onData(entry)
          }
        }
      }
      if (proceed) {
        fails = 0
        entry.status = r.data
        onUpdate(r.data)
        if (r.data.done && entry.held >= r.data.samples) halt()
      }
    }
    if (stopped) return
    const elapsed = now() - start
    if (entry.status.state === 'pending' && elapsed >= pendingLimitMs) return fail()
    if (elapsed >= limitMs) return fail()
    timer = setTimer(tick, intervalMs)
  }

  async function tick() {
    try {
      await step()
    } catch {
      if (!stopped) {
        try {
          fail()
        } catch {
          // the listener itself threw; nothing more to report
        }
      }
    }
  }

  tick()
  return { stop: halt }
}

export function streamVideo({ api, entry, intervalMs, limitMs, onUpdate, setTimer, clearTimer, now }) {
  const start = now()
  let stopped = false
  let timer = null
  let fails = 0

  function halt() {
    stopped = true
    if (timer !== null) clearTimer(timer)
    timer = null
  }

  function fail() {
    const status = { state: entry.count > 1 ? 'ready' : 'off', chunks: entry.count, done: true }
    entry.status = status
    halt()
    onUpdate(status)
  }

  function failed() {
    fails += 1
    if (fails >= LIMITS.videoMaxFails) fail()
  }

  async function step() {
    timer = null
    if (stopped) return
    const r = await api.video(entry.id)
    if (stopped) return
    if (!r.ok) {
      if (r.error === 'gone') fail()
      else failed()
    } else if (r.data.state === 'off') {
      entry.status = r.data
      halt()
      onUpdate(r.data)
    } else {
      let proceed = true
      if (r.data.chunks > entry.count) {
        const c = await api.videoChunks(entry.id, entry.count, r.data.chunks)
        if (stopped) return
        if (!c.ok) {
          if (c.error === 'gone') fail()
          else failed()
          proceed = false
        } else {
          entry.parts.push(c.data)
          entry.count = r.data.chunks
        }
      }
      if (proceed) {
        fails = 0
        entry.status = r.data
        onUpdate(r.data)
        if (r.data.done && entry.count >= r.data.chunks) halt()
      }
    }
    if (stopped) return
    if (now() - start >= limitMs) return fail()
    timer = setTimer(tick, intervalMs)
  }

  async function tick() {
    try {
      await step()
    } catch {
      if (!stopped) {
        try {
          fail()
        } catch {
          // the listener itself threw; nothing more to report
        }
      }
    }
  }

  tick()
  return { stop: halt }
}

export function faceReducer(state, event) {
  const { name, ready } = state
  if (event === 'kill') return { name: 'hidden', ready }
  if (name === 'hidden') return event === 'video' ? { name: 'idle', ready } : state
  if (name === 'fallback') return state
  if (event === 'listen' || event === 'auto') {
    return name === 'idle' ? { name: ready ? 'playing' : 'preparing', ready } : state
  }
  if (event === 'ready') {
    if (name === 'idle') return { name: 'idle', ready: true }
    if (name === 'preparing') return { name: 'playing', ready: true }
    return state
  }
  if (event === 'deadline') return name === 'idle' || name === 'preparing' ? { name: 'fallback', ready } : state
  if (event === 'off') return { name: 'fallback', ready }
  if (event === 'media-error') return name === 'playing' ? { name: 'fallback', ready } : state
  if (event === 'ended') return name === 'playing' ? { name: 'idle', ready } : state
  if (event === 'stop') return name === 'preparing' || name === 'playing' ? { name: 'idle', ready } : state
  return state
}

export function fallbackSample(currentTimeS, rate) {
  return Math.floor(currentTimeS * 10) * (rate / 10)
}

export function createPlayer({ api, makeContext, setTimer, clearTimer, nav = null }) {
  let ctx = null
  let playingId = null
  let generation = 0
  let sources = []
  let stalled = false
  let next = 0
  let scheduled = 0
  let current = null
  let ui = null

  function session() {
    try {
      if (nav && nav.audioSession) nav.audioSession.type = 'playback'
    } catch {
      // not supported
    }
  }

  function ensure() {
    if (!ctx) ctx = makeContext()
  }

  function stop() {
    generation += 1
    for (const src of sources) {
      try {
        src.stop()
      } catch {
        // already stopped
      }
    }
    sources = []
    stalled = false
    if (ui) {
      ui.setText(TEXT.listen)
      ui.setWaiting(false)
    }
    playingId = null
  }

  function prime() {
    try {
      ensure()
      session()
      if (ctx.state !== 'running') ctx.resume().catch(() => {})
    } catch {
      // never throw into the text path
    }
  }

  function finish() {
    stalled = false
    sources = []
    ui.setWaiting(false)
    ui.setText(TEXT.listen)
    playingId = null
  }

  function scheduleAvailable() {
    const entry = current
    const n = entry.held - scheduled
    const buf = ctx.createBuffer(1, n, entry.rate)
    const out = buf.getChannelData(0)
    let base = 0
    let o = 0
    for (const sl of entry.slices) {
      const end = base + sl.length
      if (end > scheduled) {
        for (let i = Math.max(scheduled, base); i < end; i++) out[o++] = sl[i - base] / 32768
      }
      base = end
    }
    const src = ctx.createBufferSource()
    src.buffer = buf
    src.connect(ctx.destination)
    src.start(next)
    next += n / entry.rate
    scheduled = entry.held
    sources.push(src)
    src.onended = () => ended(src)
  }

  function ended(src) {
    try {
      if (sources[sources.length - 1] !== src) return
      const entry = current
      if (scheduled >= entry.held && entry.status.done) finish()
      else if (scheduled >= entry.held) {
        stalled = true
        ui.setWaiting(true)
      }
    } catch {
      stop()
    }
  }

  function onData(entry) {
    if (playingId === null || playingId !== entry.id) return
    try {
      if (!stalled && scheduled < entry.held) {
        if (next >= ctx.currentTime + 0.02) {
          scheduleAvailable()
          return
        }
        stalled = true
        ui.setWaiting(true)
      }
      if (stalled) {
        if (entry.status.done && scheduled >= entry.held) {
          finish()
        } else if (((entry.held - scheduled) * 1000) / entry.rate >= LIMITS.resumeBufferMs || entry.status.done) {
          next = ctx.currentTime + LIMITS.startLeadMs / 1000
          scheduleAvailable()
          stalled = false
          ui.setWaiting(false)
        }
      }
    } catch {
      stop()
    }
  }

  async function play(entry, ui2, how, fromSample = 0) {
    stop()
    ui = ui2
    const gen = generation
    try {
      ensure()
      session()
      if (ctx.state !== 'running') {
        const p = ctx.resume()
        try {
          await p
        } catch {
          // handled by the state check below
        }
        if (gen !== generation) return
        if (ctx.state !== 'running') {
          stop()
          return
        }
      }
      current = entry
      playingId = entry.id
      ui.setText(TEXT.stop)
      if (!entry.playedSent) {
        entry.playedSent = true
        try {
          Promise.resolve(api.speech(entry.id, how === 'auto' ? 2 : 1)).catch(() => {})
        } catch {
          // best effort
        }
      }
      next = ctx.currentTime + LIMITS.startLeadMs / 1000
      scheduled = Math.min(fromSample, entry.held)
      if (entry.held > scheduled) scheduleAvailable()
      else {
        stalled = true
        ui.setWaiting(true)
      }
    } catch {
      stop()
    }
  }

  return {
    prime,
    play,
    onData,
    stop,
    get playingId() {
      return playingId
    },
    get running() {
      return !!ctx && ctx.state === 'running'
    },
  }
}

const MIC_PATH = 'M12 14a3 3 0 0 0 3-3V6a3 3 0 0 0-6 0v5a3 3 0 0 0 3 3zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.9V21h2v-3.1A7 7 0 0 0 19 11h-2z'

const PANEL_CSS = `
*{box-sizing:border-box}
[hidden]{display:none!important}
.aq-pop{position:absolute;background:#101a30;border:1px solid #2b3c62;box-shadow:0 calc(1.5 * var(--u)) calc(4 * var(--u)) rgba(0,0,0,.55);display:flex;flex-direction:column;overflow:hidden;color:#c9d4e5;font-family:-apple-system,BlinkMacSystemFont,"Helvetica Neue",Arial,sans-serif;text-align:left}
.aq-ph{display:flex;align-items:center;gap:calc(.8 * var(--u));padding:calc(.9 * var(--u)) calc(1.2 * var(--u));border-bottom:1px solid #1f2c4a}
.aq-ph b{font-size:calc(1.25 * var(--u));color:#e8eefb}
.aq-tag{font-size:calc(.78 * var(--u));color:#8fa0bd;display:block;margin-top:calc(.15 * var(--u))}
.aq-x{margin-left:auto;font-size:calc(1.5 * var(--u));color:#8fa0bd}
.aq-vid{background:#000 url(/ask-instructor/greeting.jpg) center/cover;border-radius:calc(.9 * var(--u));aspect-ratio:1/1;position:relative;border:1px solid #2b3c62}
.aq-say{font-size:calc(.9 * var(--u));line-height:1.5;color:#aebbd0;margin-top:calc(.7 * var(--u))}
.aq-greet{overflow:hidden;max-height:calc(30 * var(--u));padding:calc(1 * var(--u)) calc(1.2 * var(--u));border-bottom:1px solid #1f2c4a;transition:max-height .6s ease,padding .6s ease,opacity .5s ease}
.aq-greet.tucked{max-height:0;padding-top:0;padding-bottom:0;opacity:0;border-bottom-color:transparent}
.aq-chat{flex:1;display:flex;flex-direction:column;gap:calc(.8 * var(--u));padding:calc(1.1 * var(--u)) calc(1.2 * var(--u));overflow:hidden;min-height:0}
.aq-chat.live{overflow-y:auto;scrollbar-width:thin}
.aq-empty{margin:auto;text-align:center;font-size:calc(.9 * var(--u));line-height:1.6;color:#62718d;max-width:80%}
.aq-me{align-self:flex-end;max-width:84%;background:#2f6fe4;color:#fff;border-radius:calc(1 * var(--u)) calc(1 * var(--u)) calc(.25 * var(--u)) calc(1 * var(--u));padding:calc(.65 * var(--u)) calc(.95 * var(--u));font-size:calc(1.05 * var(--u));line-height:1.45}
.aq-me small{display:block;font-size:calc(.7 * var(--u));opacity:.8;margin-bottom:calc(.15 * var(--u))}
.aq-ai{align-self:flex-start;max-width:92%;background:#16233f;border:1px solid #263657;color:#dbe4f3;border-radius:calc(1 * var(--u)) calc(1 * var(--u)) calc(1 * var(--u)) calc(.25 * var(--u));padding:calc(.7 * var(--u)) calc(.95 * var(--u));font-size:calc(1.05 * var(--u));line-height:1.5}
.aq-sys{align-self:center;max-width:92%;text-align:center;font-size:calc(.9 * var(--u));line-height:1.5;color:#f2c38b;background:#2a2010;border:1px solid #5a4420;border-radius:calc(.7 * var(--u));padding:calc(.6 * var(--u)) calc(.9 * var(--u))}
.aq-chips{display:flex;flex-wrap:wrap;gap:calc(.4 * var(--u));margin-top:calc(.55 * var(--u))}
.aq-badge{display:inline-block;margin-top:calc(.55 * var(--u));font-size:calc(.7 * var(--u));color:#fbbf24;border:1px solid #92400e;border-radius:calc(2 * var(--u));padding:calc(.15 * var(--u)) calc(.6 * var(--u));background:#2a1a05}
.aq-chip{font-size:calc(.75 * var(--u));color:#9cc0ff;border:1px solid #2f4677;border-radius:calc(2 * var(--u));padding:calc(.2 * var(--u)) calc(.7 * var(--u));background:#0f1a31}
.aq-in{display:flex;align-items:center;gap:calc(.7 * var(--u));padding:calc(.9 * var(--u)) calc(1.2 * var(--u));border-top:1px solid #1f2c4a}
.aq-mic{width:calc(3.2 * var(--u));height:calc(3.2 * var(--u));border-radius:50%;background:#3b82f6;display:flex;align-items:center;justify-content:center;flex:none;position:relative}
.aq-mic svg{width:calc(1.5 * var(--u));height:calc(1.5 * var(--u));fill:#fff;pointer-events:none}
button.aq-mic{border:0;padding:0;margin:0;cursor:pointer;touch-action:none;-webkit-user-select:none;user-select:none;font:inherit}
button.aq-mic:focus-visible{outline:calc(.2 * var(--u)) solid #9cc0ff;outline-offset:calc(.3 * var(--u))}
.aq-mic.rec{background:#e5484d}
.aq-mic.rec::before{content:"";position:absolute;inset:calc(-.45 * var(--u));border-radius:50%;border:calc(.2 * var(--u)) solid #e5484d;animation:aqpulse 1.1s ease-out infinite}
@keyframes aqpulse{from{transform:scale(.85);opacity:.9}to{transform:scale(1.35);opacity:0}}
.aq-mic.off{background:#2a3655;cursor:default}
.aq-mic.off svg{fill:#7f8ea8}
.aq-txt{flex:1;min-width:0;border:1px solid #2b3c62;background:#0c1528;border-radius:calc(.6 * var(--u));padding:calc(.7 * var(--u)) calc(.9 * var(--u));font-size:calc(.9 * var(--u));color:#7f8ea8}
.aq-txt.rec{display:flex;align-items:center;gap:calc(.6 * var(--u));color:#ffc9cb;border-color:#7a2a2e;background:#1d1116}
.aq-txt.hint{color:#c9d4e5}
.aq-dot{width:calc(.7 * var(--u));height:calc(.7 * var(--u));border-radius:50%;background:#e5484d;flex:none}
.aq-bars{display:flex;align-items:center;gap:calc(.2 * var(--u));height:calc(1.3 * var(--u));margin-left:auto}
.aq-bars i{width:calc(.22 * var(--u));height:30%;background:#ff8f93;border-radius:calc(1 * var(--u));animation:aqbar .6s ease-in-out infinite alternate}
.aq-bars i:nth-child(2){animation-delay:.12s}.aq-bars i:nth-child(3){animation-delay:.3s}.aq-bars i:nth-child(4){animation-delay:.05s}.aq-bars i:nth-child(5){animation-delay:.22s}
@keyframes aqbar{from{height:20%}to{height:100%}}
.aq-dots{display:inline-flex;gap:calc(.3 * var(--u));align-items:center;height:calc(1.2 * var(--u))}
.aq-dots i{width:calc(.45 * var(--u));height:calc(.45 * var(--u));border-radius:50%;background:currentColor;opacity:.35;animation:aqdot 1s infinite}
.aq-dots i:nth-child(2){animation-delay:.15s}.aq-dots i:nth-child(3){animation-delay:.3s}
@keyframes aqdot{0%,60%,100%{opacity:.3}30%{opacity:1}}
.aq-av{width:calc(3.2 * var(--u));height:calc(3.2 * var(--u));border-radius:50%;background:#000 url(/ask-instructor/greeting.jpg) center/cover;border:1px solid #2b3c62;flex:none;cursor:pointer}
.aq-av.gone{display:none}
button.aq-av{padding:0}
.aq-pop{position:fixed;right:0;bottom:0;z-index:99998;border-width:0 0 0 1px}
.aq-open{position:fixed;right:16px;bottom:var(--llm-ask-bottom,12px);z-index:99998;background:#3b82f6;color:#fff;font:600 14px -apple-system,BlinkMacSystemFont,"Helvetica Neue",Arial,sans-serif;padding:10px 16px;border:0;border-radius:999px;cursor:pointer}
button.aq-x{background:none;border:0;padding:0;cursor:pointer;font-family:inherit;line-height:1}
.aq-greet{transition:max-height .6s ease,padding .6s ease,opacity .5s ease,visibility 0s}
.aq-greet.tucked{visibility:hidden;transition:max-height .6s ease,padding .6s ease,opacity .5s ease,visibility 0s .6s}
.aq-vidwrap{position:relative;width:62%;margin:0 auto}
.aq-vid{display:block;width:100%;object-fit:cover}
.aq-playbtn{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);width:calc(3.2 * var(--u));height:calc(3.2 * var(--u));border-radius:50%;border:0;background:rgba(0,0,0,.6);color:#fff;font-size:calc(1.4 * var(--u));cursor:pointer;padding:0}
.aq-say{padding:0}
input.aq-txt{font-family:inherit;outline:none;color:#c9d4e5}
input.aq-txt::placeholder{color:#7f8ea8}
input.aq-txt:focus{border-color:#4a68a8}
input.aq-txt:disabled{opacity:.6}
button.aq-chip{font-family:inherit;cursor:pointer}
.aq-thumbs{display:flex;gap:calc(.4 * var(--u));margin-top:calc(.55 * var(--u))}
.aq-thumb{background:none;border:1px solid #2f4677;border-radius:calc(2 * var(--u));color:#9cc0ff;cursor:pointer;font-size:calc(.9 * var(--u));padding:calc(.15 * var(--u)) calc(.6 * var(--u))}
.aq-thumb[aria-pressed="true"]{background:#2f6fe4;color:#fff}
.aq-empty:has(+ .aq-auto){margin-bottom:0}
.aq-empty + .aq-auto{margin-bottom:auto}
.aq-vlabel{align-self:center;font-size:calc(.7 * var(--u));color:#8fa0bd}
.aq-listen .aq-dots{margin-left:calc(.3 * var(--u))}
.aq-auto{margin:0 auto;display:flex;align-items:center;gap:calc(.3 * var(--u));font-size:calc(.7 * var(--u));color:#8fa0bd}
.aq-face{width:min(320px,100%);margin-bottom:calc(.55 * var(--u))}
.aq-ai:has(> .aq-face:not([hidden])){width:100%}
.aq-fbox{position:relative;width:100%;aspect-ratio:1}
.aq-fbox video{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;border-radius:calc(.8 * var(--u));transition:opacity 150ms}
.aq-fcap{font-size:calc(.75 * var(--u));color:#9cc0ff;text-align:center;margin-top:calc(.2 * var(--u))}
`

const PANEL_HTML = `
<button type="button" class="aq-open" data-ask="open"></button>
<aside class="aq-pop" data-ask="panel" hidden>
  <div class="aq-ph">
    <button type="button" class="aq-av gone" data-ask="avatar" aria-label="Replay the greeting"></button>
    <div><b data-ask="title"></b><span class="aq-tag" data-ask="sub"></span></div>
    <button type="button" class="aq-x" data-ask="close" aria-label="Close">×</button>
  </div>
  <div class="aq-greet" data-ask="greeting">
    <div class="aq-vidwrap">
      <video class="aq-vid" data-ask="clip" src="/ask-instructor/greeting.mp4" poster="/ask-instructor/greeting.jpg" playsinline preload="auto"></video>
      <button type="button" class="aq-playbtn" data-ask="greeting-play" aria-label="Play the greeting" hidden>▶</button>
    </div>
    <div class="aq-say" data-ask="greeting-text"></div>
  </div>
  <div class="aq-chat live" data-ask="chat"><div class="aq-empty" data-ask="intro"></div></div>
  <div class="aq-in">
    <button type="button" class="aq-mic" data-ask="mic" aria-label="Hold to talk"><svg viewBox="0 0 24 24"><path d="${MIC_PATH}"/></svg></button>
    <input type="text" class="aq-txt" data-ask="text" maxlength="500" aria-label="Type your question">
    <span class="aq-txt" data-ask="status" hidden></span>
  </div>
</aside>
`

export function answerExtras(doc, win, data, module, noAsk) {
  if (data.basis === 'general') {
    const badge = doc.createElement('div')
    badge.className = 'aq-badge'
    badge.setAttribute('data-ask', 'badge')
    badge.textContent = TEXT.badge
    return badge
  }
  const citations = data.citations
  if (data.in_scope === false || !Array.isArray(citations) || citations.length === 0) return null
  const blockedIds = Array.isArray(noAsk) ? noAsk : []
  const box = doc.createElement('div')
  box.className = 'aq-chips'
  for (const c of citations) {
    if (!c.module || c.module === module) {
      const blocked = blockedIds.includes(c.slide_id)
      const chip = doc.createElement(blocked ? 'span' : 'button')
      if (!blocked) chip.type = 'button'
      chip.className = 'aq-chip'
      chip.setAttribute('data-ask', 'chip')
      chip.setAttribute('data-slide', c.slide_id)
      chip.textContent = TEXT.chip(c)
      if (!blocked) {
        chip.addEventListener('click', () => {
          win.dispatchEvent(new win.CustomEvent('llm:goto-slide', { detail: { id: c.slide_id } }))
        })
      }
      box.appendChild(chip)
    } else {
      const chip = doc.createElement('span')
      chip.className = 'aq-chip'
      chip.setAttribute('data-ask', 'chip')
      chip.setAttribute('data-slide', c.slide_id)
      chip.setAttribute('data-module', c.module)
      chip.textContent = TEXT.chipPart(c)
      box.appendChild(chip)
    }
  }
  return box
}

export function mount(doc, win, boot) {
  if (!doc.getElementById('root')) return
  let me = boot.me
  const api = createApi({ fetch: win.fetch.bind(win), invite: boot.invite, module: boot.module })
  let storage = null
  try { storage = win.localStorage } catch (e) {}
  const auto = autoplaySetting(storage)
  const player = createPlayer({
    api,
    makeContext: () => {
      try {
        return new win.AudioContext({ sampleRate: LIMITS.voiceRate })
      } catch (e) {
        return new win.AudioContext()
      }
    },
    setTimer: win.setTimeout.bind(win),
    clearTimer: win.clearTimeout.bind(win),
    nav: win.navigator,
  })
  const fetchers = new Set()
  let latest = null
  const voiced = []
  let transcribing = false
  const chat = createChat()

  const host = doc.createElement('div')
  host.id = 'llm-ask-host'
  doc.body.appendChild(host)
  const root = host.attachShadow({ mode: 'open' })
  root.innerHTML = '<style>' + PANEL_CSS + '</style>' + PANEL_HTML
  const $ = (name) => root.querySelector('[data-ask="' + name + '"]')

  const openBtn = $('open')
  const panel = $('panel')
  const avatar = $('avatar')
  const closeBtn = $('close')
  const greeting = $('greeting')
  const clip = $('clip')
  const clipWrap = clip.parentNode
  const playBtn = $('greeting-play')
  const chatEl = $('chat')
  const mic = $('mic')
  const input = $('text')
  const status = $('status')

  openBtn.textContent = TEXT.open
  $('title').textContent = TEXT.title
  $('sub').textContent = subText(me)
  $('greeting-text').textContent = '"' + TEXT.greeting + '"'
  input.placeholder = TEXT.placeholder

  let ready = me.ready === true
  let busy = false
  let micBlocked = false
  let isOpen = false
  let firstOpenDone = false
  let prevMargin = ''
  let clipFailed = false
  let fallbackTimer = null
  let recheckTimer = null
  let hintTimer = null
  let tickTimer = null
  let statusKind = null
  let listenSpan = null
  let recStartedAt = 0
  let session = null

  function primeIfAuto() {
    if (!auto.get()) return
    if (me.voice === true) player.prime()
    if (wantVideo()) {
      const { intro, talk } = getFace()
      if (intro.hasAttribute('src')) {
        intro.removeAttribute('src')
        intro.load()
      }
      for (const el of [intro, talk]) {
        playQuiet(el)
        el.pause()
      }
    }
  }

  function micBusy() {
    return hold.state === 'recording' || transcribing
  }

  // ---- video face ----

  let idleUrl = null
  let face = null
  let v = null
  let closing = false
  let videoOn = videoEnabled(me) && me.voice === true
  let idleBusy = false
  const rotation = introRotation(storage)
  let introClip = null
  let introBusy = false

  function wantVideo() {
    return me.video === true && videoSupported(win)
  }

  function reducedMotion() {
    try {
      return win.matchMedia('(prefers-reduced-motion: reduce)').matches
    } catch {
      return false
    }
  }

  function playQuiet(el) {
    try {
      const p = el.play()
      if (p && typeof p.catch === 'function') p.catch(() => {})
    } catch {
      // a refused or unsupported play is handled by the caller's fallback
    }
  }

  async function loadIdle() {
    if (idleBusy || idleUrl !== null) return
    idleBusy = true
    try {
      const r = await api.videoIdle()
      if (!(r.ok && r.data && r.data.byteLength > 0) || !videoOn || idleUrl !== null) return
      idleUrl = win.URL.createObjectURL(new win.Blob([r.data], { type: 'video/mp4' }))
      if (face) {
        face.idleSet = false
        if (face.el.isConnected) startIdle()
        showFace(face.shown)
        scrollDown()
      }
    } catch {
      // no idle loop yet; the next healthy recheck tries again
    } finally {
      idleBusy = false
    }
    loadIntro()
  }

  async function loadIntro() {
    if (introBusy || introClip || !videoOn || !videoSupported(win) || !auto.get() || !(me.intros > 0)) return
    introBusy = true
    const n = rotation.peek(me.intros)
    try {
      const r = await api.videoIntro(n)
      if (r.ok && r.data && r.data.byteLength > 0) introClip = { n, url: win.URL.createObjectURL(new win.Blob([r.data], { type: 'video/mp4' })) }
      else if (r.error === 'gone') rotation.played(n, me.intros)
    } catch {
      // no clip yet; the next question tries again
    } finally {
      introBusy = false
    }
  }

  function getFace() {
    if (face) return face
    const el = doc.createElement('div')
    el.className = 'aq-face'
    el.setAttribute('data-ask', 'face')
    const box = doc.createElement('div')
    box.className = 'aq-fbox'
    const idle = doc.createElement('video')
    idle.setAttribute('data-ask', 'face-idle')
    idle.setAttribute('aria-label', TEXT.videoLabel)
    for (const a of ['muted', 'loop', 'playsinline']) idle.setAttribute(a, '')
    idle.muted = true
    idle.loop = true
    idle.playsInline = true
    idle.style.opacity = '1'
    idle.addEventListener('error', () => {})
    const intro = doc.createElement('video')
    intro.setAttribute('data-ask', 'face-intro')
    intro.setAttribute('aria-label', TEXT.videoLabel)
    intro.setAttribute('playsinline', '')
    intro.playsInline = true
    intro.preload = 'auto'
    intro.disableRemotePlayback = true
    intro.style.opacity = '0'
    intro.addEventListener('loadedmetadata', () => armIntro())
    for (const name of ['ended', 'error']) intro.addEventListener(name, () => finishIntro(v))
    const talk = doc.createElement('video')
    talk.setAttribute('data-ask', 'face-talk')
    talk.setAttribute('aria-label', TEXT.videoLabel)
    talk.setAttribute('playsinline', '')
    talk.playsInline = true
    talk.disableRemotePlayback = true
    talk.style.opacity = '0'
    talk.addEventListener('waiting', () => {
      const cur = v
      if (!cur || cur.fs.name !== 'playing' || !cur.started) return
      if (cur.vent.status.done && cur.next >= cur.vent.parts.length && !cur.appending) {
        dispatch('media-error')
        return
      }
      cur.stalled = true
      const ui = voiceUi.get(cur.ai)
      if (ui) ui.setWaiting(true)
      talk.pause()
      checkResume(cur)
    })
    talk.addEventListener('playing', () => {
      if (v && v.fs.name === 'playing') v.started = true
    })
    talk.addEventListener('error', () => dispatch('media-error'))
    talk.addEventListener('ended', () => {
      const cur = v
      if (!cur || cur.fs.name !== 'playing') return
      dispatch(talk.currentTime * 1000 < cur.entry.status.audio_ms - 500 ? 'media-error' : 'ended')
    })
    box.append(idle, intro, talk)
    const label = doc.createElement('div')
    label.className = 'aq-fcap'
    label.setAttribute('data-ask', 'face-label')
    label.textContent = TEXT.videoLabel
    el.append(box, label)
    face = { el, idle, intro, talk, idleSet: false, shown: 'idle' }
    return face
  }

  function showFace(name) {
    face.shown = name
    for (const n of ['idle', 'intro', 'talk']) face[n].style.opacity = n === name ? '1' : '0'
    face.el.hidden = name === 'idle' && idleUrl === null
  }

  function attachFace(ai) {
    const f = getFace()
    if (ai.firstChild !== f.el) ai.prepend(f.el)
    showFace('idle')
    if (idleUrl !== null) startIdle()
  }

  function detachFace() {
    if (!face) return
    face.idle.pause()
    face.el.remove()
  }

  function startIdle() {
    const f = face
    if (!f.idleSet) {
      f.idle.src = idleUrl
      f.idleSet = true
    }
    if (reducedMotion() || (v && v.fs.name === 'fallback')) {
      f.idle.pause()
      f.idle.currentTime = 0
    } else {
      playQuiet(f.idle)
    }
  }

  // ---- spoken intro (cur.intro: null, or { clip, phase: 'loading' | 'waiting' | 'playing', at, timer }) ----

  function introPlaying(cur) {
    return !!cur && cur.intro !== null && cur.intro.phase === 'playing'
  }

  function startIntro(cur) {
    if (!introClip || !mayAuto(cur)) return
    cur.intro = { clip: introClip, phase: 'loading', at: Date.now(), timer: win.setTimeout(() => finishIntro(cur), LIMITS.introLoadMs) }
    face.intro.src = introClip.url
  }

  function armIntro() {
    const cur = v
    const it = cur && cur.intro
    if (!it || it.phase !== 'loading') return
    const ms = face.intro.duration * 1000
    if (!(ms > 0 && ms < Infinity)) {
      finishIntro(cur)
      return
    }
    it.phase = 'waiting'
    win.clearTimeout(it.timer)
    it.timer = win.setTimeout(() => playIntro(cur, ms), introDelay(ms, Date.now() - it.at))
  }

  function playIntro(cur, ms) {
    const it = cur.intro
    if (!mayAuto(cur) || cur.entry.status.state === 'off') {
      dropIntro(cur)
      return
    }
    it.phase = 'playing'
    it.timer = win.setTimeout(() => finishIntro(cur), ms + LIMITS.introGraceMs)
    spendIntro(it)
    ensureVoiceRow(cur.ai, cur.entry).setText(TEXT.stop)
    showFace('intro')
    let p = null
    try {
      p = face.intro.play()
    } catch {
      finishIntro(cur)
    }
    if (p && typeof p.catch === 'function') p.catch(() => { if (cur.intro === it) finishIntro(cur) })
  }

  function dropIntro(cur, bad) {
    const it = cur.intro
    if (!it) return
    const played = it.phase === 'playing'
    cur.intro = null
    win.clearTimeout(it.timer)
    face.intro.pause()
    if (bad && !played) spendIntro(it)
    if (played) {
      showFace('idle')
      if (cur.entry.status.state === 'ready') voiceUi.get(cur.ai).setText(TEXT.listen)
      else dropVoiceRow(cur.ai)
    }
    if (introClip !== it.clip) {
      win.URL.revokeObjectURL(it.clip.url)
      loadIntro()
    }
  }

  function spendIntro(it) {
    rotation.played(it.clip.n, me.intros)
    introClip = null
  }

  function finishIntro(cur) {
    if (!cur || v !== cur || !cur.intro) return
    dropIntro(cur, true)
    if (cur.fs.name === 'fallback') fallbackAuto(cur)
    else tryVideoAuto(cur)
  }

  function flag(cur, extra) {
    Promise.resolve(api.video(cur.entry.id, extra)).catch(() => {})
  }

  function releaseMs(cur) {
    if (cur.url) {
      win.URL.revokeObjectURL(cur.url)
      cur.url = null
    }
    cur.ms = null
    cur.sb = null
    cur.appending = false
    if (face) {
      face.talk.removeAttribute('src')
      face.talk.load()
    }
  }

  function openMs(cur) {
    releaseMs(cur)
    const M = win.ManagedMediaSource || win.MediaSource
    const ms = new M()
    cur.ms = ms
    cur.next = 0
    cur.eos = false
    cur.stalled = false
    cur.started = false
    cur.broken = false
    ms.addEventListener('sourceopen', () => {
      if (v !== cur || cur.ms !== ms || cur.sb) return
      try {
        const sb = ms.addSourceBuffer(VIDEO_MIME)
        sb.addEventListener('updateend', () => {
          if (v !== cur || cur.sb !== sb) return
          cur.appending = false
          pump(cur)
          checkResume(cur)
        })
        cur.sb = sb
      } catch {
        cur.broken = true
        if (cur.fs.name === 'playing') dispatch('media-error')
        return
      }
      pump(cur)
    })
    cur.url = win.URL.createObjectURL(ms)
    face.talk.src = cur.url
  }

  function pump(cur) {
    if (v !== cur || cur.fs.name !== 'playing' || !cur.sb || cur.appending) return
    const parts = cur.vent.parts
    if (cur.next < parts.length) {
      cur.appending = true
      try {
        cur.sb.appendBuffer(parts[cur.next])
        cur.next += 1
      } catch {
        cur.appending = false
        dispatch('media-error')
      }
    } else if (cur.vent.status.done && !cur.eos) {
      cur.eos = true
      try {
        cur.ms.endOfStream()
      } catch {
        // the browser already closed the stream
      }
    }
  }

  function bufferedAhead() {
    const b = face.talk.buffered
    return b && b.length ? b.end(b.length - 1) - face.talk.currentTime : 0
  }

  function checkResume(cur) {
    if (v !== cur || !cur.stalled || cur.fs.name !== 'playing') return
    const done = cur.vent.status.done && cur.next >= cur.vent.parts.length
    if (!done && bufferedAhead() < LIMITS.resumeBufferMs / 1000) return
    cur.stalled = false
    const ui = voiceUi.get(cur.ai)
    if (ui) ui.setWaiting(false)
    playQuiet(face.talk)
  }

  function mayAuto(cur) {
    const e = cur.entry
    return cur.autoOn && auto.get() && isOpen && !closing && !cur.userStopped && player.running && player.playingId === null && v === cur && e === latest && !e.playedSent && !cur.played && !micBusy()
  }

  function autoOk(cur) {
    return !introPlaying(cur) && cur.entry.status.state === 'ready' && mayAuto(cur)
  }

  function fallbackAuto(cur) {
    if (!autoOk(cur)) return
    cur.how = 'auto'
    player.play(cur.entry, ensureVoiceRow(cur.ai, cur.entry), 'auto')
  }

  function autoPlayed(cur) {
    if (v !== cur || cur.flagged || cur.how !== 'auto') return
    cur.flagged = true
    flag(cur, { p: 2 })
  }

  function tryVideoAuto(cur) {
    if (v !== cur || cur.autoTried || cur.fs.name !== 'idle' || !cur.fs.ready || !autoOk(cur)) return
    dropIntro(cur)
    cur.autoTried = true
    cur.how = 'auto'
    cur.wantPlay = true
    ensureVoiceRow(cur.ai, cur.entry)
    openMs(cur)
    let p = null
    let threw = false
    try {
      p = face.talk.play()
    } catch {
      threw = true // handled as a media error by the element
    }
    dispatch('auto')
    if (p && typeof p.then === 'function') {
      p.then(() => autoPlayed(cur), (e) => {
        if (v === cur && e && e.name === 'NotAllowedError') dispatch('stop')
      })
    } else if (!threw) {
      autoPlayed(cur)
    }
  }

  function startDeadline(cur) {
    if (cur.fs.ready || cur.deadline !== null) return
    cur.deadline = win.setTimeout(() => {
      if (v === cur && !cur.fs.ready) dispatch('deadline')
    }, LIMITS.videoDeadlineMs)
  }

  function applyVideoStatus(cur, st, noAuto) {
    if (v !== cur) return
    if (st.state === 'off') {
      dispatch('off')
    } else if (st.state === 'ready' && !cur.fs.ready) {
      win.clearTimeout(cur.deadline)
      dispatch('ready')
      if (!noAuto) tryVideoAuto(cur)
    }
    pump(cur)
    checkResume(cur)
  }

  function dispatch(ev) {
    const cur = v
    if (!cur) return
    const from = cur.fs.name
    cur.fs = faceReducer(cur.fs, ev)
    if (cur.fs.name !== from) enter(cur, ev)
  }

  function enter(cur, ev) {
    const to = cur.fs.name
    const ui = voiceUi.get(cur.ai) || null
    if (to === 'preparing') {
      if (ui) {
        ui.setText(TEXT.stop)
        ui.setWaiting(true)
      }
    } else if (to === 'playing') {
      showFace('talk')
      if (ui) {
        ui.setText(TEXT.stop)
        ui.setWaiting(false)
      }
      cur.stalled = false
      cur.played = true
      if (!cur.flagged && cur.how !== 'auto') {
        cur.flagged = true
        flag(cur, { p: 1 })
      }
      if (cur.broken) dispatch('media-error')
      else pump(cur)
    } else if (to === 'idle') {
      face.talk.pause()
      showFace('idle')
      cur.stalled = false
      cur.wantPlay = false
      if (ui) {
        ui.setText(TEXT.listen)
        ui.setWaiting(false)
      }
    } else if (to === 'fallback') {
      const fromSample = ev === 'media-error' && cur.entry.rate ? fallbackSample(face.talk.currentTime, cur.entry.rate) : 0
      face.talk.pause()
      releaseMs(cur)
      face.idle.pause()
      face.idle.currentTime = 0
      if (!introPlaying(cur)) {
        dropIntro(cur)
        showFace('idle')
      }
      win.clearTimeout(cur.deadline)
      cur.fetcher.stop()
      fetchers.delete(cur.fetcher)
      cur.stalled = false
      if (ui && !introPlaying(cur)) {
        ui.setText(TEXT.listen)
        ui.setWaiting(false)
      }
      if (ev === 'deadline') flag(cur, { fb: 'wait' })
      else if (ev === 'media-error' && !(cur.vent.truncated && cur.next >= cur.vent.parts.length)) flag(cur, { fb: 'media_error' })
      if (cur.wantPlay && ui) {
        player.play(cur.entry, ui, cur.how, fromSample)
      } else if (ev !== 'media-error') {
        fallbackAuto(cur)
      }
    } else if (to === 'hidden') {
      teardownVideo()
    }
  }

  function teardownVideo() {
    const cur = v
    if (!cur) return
    dropIntro(cur)
    v = null
    win.clearTimeout(cur.deadline)
    cur.fetcher.stop()
    fetchers.delete(cur.fetcher)
    const ui = voiceUi.get(cur.ai)
    if (ui && (cur.fs.name === 'preparing' || cur.fs.name === 'playing')) {
      ui.setText(TEXT.listen)
      ui.setWaiting(false)
    }
    if (face) {
      face.talk.pause()
      releaseMs(cur)
      showFace('idle')
      face.el.remove()
    }
  }

  function startVideo(ai, entry, autoOn) {
    teardownVideo()
    attachFace(ai)
    const vent = { id: entry.id, parts: [], count: 0, truncated: false, status: { state: 'pending', chunks: 0, done: false } }
    const cur = {
      ai, entry, vent, autoOn,
      fs: faceReducer({ name: 'hidden', ready: false }, 'video'),
      fetcher: null, deadline: null, userStopped: false, how: 'click', wantPlay: false, stalled: false, played: false, flagged: false, autoTried: false, started: false, intro: null,
      ms: null, sb: null, url: null, next: 0, appending: false, eos: false, broken: false,
    }
    v = cur
    cur.fetcher = streamVideo({
      api,
      entry: vent,
      intervalMs: LIMITS.videoPollMs,
      limitMs: LIMITS.videoLimitMs,
      onUpdate: (st) => applyVideoStatus(cur, st, false),
      setTimer: win.setTimeout.bind(win),
      clearTimer: win.clearTimeout.bind(win),
      now: Date.now,
    })
    fetchers.add(cur.fetcher)
    startIntro(cur)
  }

  function videoListen(cur) {
    const name = cur.fs.name
    if (name === 'preparing' || name === 'playing') {
      stopAll()
      return
    }
    dropIntro(cur)
    player.stop()
    player.prime()
    cur.how = 'click'
    cur.wantPlay = true
    openMs(cur)
    playQuiet(face.talk)
    dispatch('listen')
  }

  function stopAll() {
    player.stop()
    if (v) {
      if (introPlaying(v) || v.fs.name === 'preparing' || v.fs.name === 'playing') v.userStopped = v.entry.stopped = true
      dropIntro(v)
      face.talk.pause()
      dispatch('stop')
    }
  }

  function kill() {
    const cur = v
    const ui = cur ? voiceUi.get(cur.ai) : null
    let resume = null
    if (cur && ui && (cur.fs.name === 'playing' || cur.fs.name === 'preparing')) {
      const from = cur.fs.name === 'playing' && cur.entry.rate ? fallbackSample(face.talk.currentTime, cur.entry.rate) : 0
      resume = { entry: cur.entry, how: cur.how, from }
    } else if (introPlaying(cur) && cur.entry.status.state === 'ready' && mayAuto(cur)) resume = { entry: cur.entry, how: 'auto', from: 0 }
    if (idleUrl) {
      win.URL.revokeObjectURL(idleUrl)
      idleUrl = null
    }
    if (v) dispatch('kill')
    else if (face) face.el.remove()
    if (face) {
      face.idle.removeAttribute('src')
      face.idleSet = false
    }
    setIntro()
    if (resume) player.play(resume.entry, ui, resume.how, resume.from)
  }

  // ---- layout, open, close ----

  function layout() {
    const w = panelWidth(win.innerWidth)
    const bar = doc.getElementById('llm-flow-bar')
    const top = bar ? Math.max(0, Math.round(bar.getBoundingClientRect().bottom)) : 0
    panel.style.top = top + 'px'
    panel.style.width = w + 'px'
    panel.style.setProperty('--u', w / 28 + 'px')
    doc.body.style.marginRight = w + 'px'
    doc.documentElement.style.setProperty('--llm-ask-right', w + 'px')
  }

  function stopTracks(stream) {
    if (stream) for (const t of stream.getTracks()) t.stop()
  }

  // ---- intro, messages ----

  function setIntro() {
    const el = $('intro')
    if (el) el.textContent = ready ? introText(me) : TEXT.notReady
    if (el && ready && me.voice === true && !$('autoplay')) {
      const label = doc.createElement('label')
      label.className = 'aq-auto'
      const box = doc.createElement('input')
      box.type = 'checkbox'
      box.setAttribute('data-ask', 'autoplay')
      box.checked = auto.get()
      box.addEventListener('change', () => {
        auto.set(box.checked)
        loadIntro()
      })
      label.append(box, ' ' + TEXT.autoplay)
      el.after(label)
    }
  }
  setIntro()

  function scrollDown() {
    chatEl.scrollTop = chatEl.scrollHeight
  }

  function dotsEl() {
    const d = doc.createElement('span')
    d.className = 'aq-dots'
    for (let i = 0; i < 3; i++) d.appendChild(doc.createElement('i'))
    return d
  }

  function addMsg(role) {
    const intro = $('intro')
    if (intro) intro.remove()
    const el = doc.createElement('div')
    el.className = role === 'learner' ? 'aq-me' : role === 'assistant' ? 'aq-ai' : 'aq-sys'
    el.setAttribute('data-ask', 'msg')
    el.setAttribute('data-role', role)
    chatEl.appendChild(el)
    scrollDown()
    return el
  }

  function fillLearner(el, text, tag) {
    el.replaceChildren()
    const small = doc.createElement('small')
    small.setAttribute('data-ask', 'tag')
    small.textContent = tag
    el.appendChild(small)
    el.appendChild(doc.createTextNode(text))
  }

  function addAssistantText(text) {
    addMsg('assistant').textContent = text
    scrollDown()
  }

  // ---- status line ----

  function setStatus(kind, text) {
    win.clearTimeout(hintTimer)
    statusKind = kind
    if (!kind) {
      status.hidden = true
      input.hidden = false
      return
    }
    status.className = 'aq-txt ' + (kind === 'rec' ? 'rec' : 'hint')
    status.replaceChildren()
    if (kind === 'rec') {
      const dot = doc.createElement('span')
      dot.className = 'aq-dot'
      listenSpan = doc.createElement('span')
      const bars = doc.createElement('span')
      bars.className = 'aq-bars'
      for (let i = 0; i < 5; i++) bars.appendChild(doc.createElement('i'))
      status.append(dot, listenSpan, bars)
      listenSpan.textContent = TEXT.listening(0)
    } else {
      status.textContent = text
    }
    status.hidden = false
    input.hidden = true
  }

  function flash(text) {
    setStatus('hint', text)
    hintTimer = win.setTimeout(() => {
      if (statusKind === 'hint') setStatus(null)
    }, LIMITS.hintMs)
  }

  function startTicker() {
    stopTicker()
    recStartedAt = Date.now()
    tickTimer = win.setInterval(() => {
      if (listenSpan) listenSpan.textContent = TEXT.listening(Math.floor((Date.now() - recStartedAt) / 1000))
    }, 200)
  }

  function stopTicker() {
    if (tickTimer !== null) {
      win.clearInterval(tickTimer)
      tickTimer = null
    }
  }

  // ---- greeting ----

  function fold() {
    win.clearTimeout(fallbackTimer)
    greeting.classList.add('tucked')
    avatar.classList.remove('gone')
    playBtn.hidden = true
  }

  function foldGreeting() {
    clip.pause()
    fold()
  }

  function startFallback() {
    win.clearTimeout(fallbackTimer)
    fallbackTimer = win.setTimeout(fold, LIMITS.greetingFallbackMs)
  }

  function playClip() {
    const p = clip.play()
    if (p && typeof p.catch === 'function') {
      p.catch((e) => {
        if (e && e.name === 'NotAllowedError' && !clipFailed) playBtn.hidden = false
      })
    }
  }

  clip.addEventListener('ended', fold)
  clip.addEventListener('playing', () => { playBtn.hidden = true })
  clip.addEventListener('error', () => {
    clipFailed = true
    clipWrap.hidden = true
    playBtn.hidden = true
    if (firstOpenDone) startFallback()
  })
  playBtn.addEventListener('click', () => {
    playBtn.hidden = true
    playClip()
  })
  avatar.addEventListener('click', () => {
    greeting.classList.remove('tucked')
    avatar.classList.add('gone')
    if (clipFailed) {
      startFallback()
      return
    }
    clip.currentTime = 0
    playClip()
  })

  // ---- microphone ----

  function applyMicRefused() {
    if (micBlocked) return
    micBlocked = true
    win.clearTimeout(hintTimer)
    if (statusKind === 'hint') setStatus(null)
    addMsg('note').textContent = TEXT.micBlocked
    input.placeholder = TEXT.typeOnly
    syncControls()
  }

  function probeMic() {
    let p
    try {
      setCaptureSession(win.navigator)
      p = win.navigator.mediaDevices.getUserMedia({ audio: true })
    } catch {
      applyMicRefused()
      return
    }
    Promise.resolve(p).then(stopTracks, applyMicRefused)
  }

  function recStart() {
    const s = { stream: null, recorder: null, chunks: [], failed: false }
    session = s
    s.pending = (async () => {
      setCaptureSession(win.navigator)
      const stream = await win.navigator.mediaDevices.getUserMedia({ audio: true })
      s.stream = stream
      try {
        const mimeType = pickMime((t) => win.MediaRecorder.isTypeSupported(t))
        const opts = { audioBitsPerSecond: 64000 }
        if (mimeType) opts.mimeType = mimeType
        const rec = new win.MediaRecorder(stream, opts)
        rec.ondataavailable = (e) => {
          if (e.data && e.data.size) s.chunks.push(e.data)
        }
        s.recorder = rec
        rec.start()
      } catch (err) {
        stopTracks(stream)
        throw err
      }
    })()
    s.pending.catch(() => {
      s.failed = true
      if (session === s) hold.cancel()
      applyMicRefused()
    })
  }

  async function recFinish(s, send) {
    try {
      await s.pending
    } catch {
      if (send) {
        transcribing = false
        setBusy(false)
      }
      return
    }
    const rec = s.recorder
    const stopped = new Promise((resolve) => {
      rec.onstop = resolve
    })
    const active = rec.state !== 'inactive'
    if (active) rec.stop()
    stopTracks(s.stream)
    if (!send) return
    if (active) await stopped
    askSpoken(new Blob(s.chunks, { type: rec.mimeType }))
  }

  const hold = createHold({
    start: recStart,
    stop: () => {
      const s = session
      session = null
      transcribing = true
      setBusy(true)
      recFinish(s, true)
    },
    cancel: () => {
      const s = session
      session = null
      if (s) recFinish(s, false)
    },
    onState: (state) => {
      if (state === 'recording') {
        foldGreeting()
        mic.classList.add('rec')
        setStatus('rec')
        startTicker()
      } else if (state === 'short') {
        flash(TEXT.shortPress)
      } else if (state === 'discarded') {
        flash(TEXT.discarded)
      } else {
        // 'idle' or 'disabled'
        mic.classList.remove('rec')
        stopTicker()
        if (statusKind === 'rec') setStatus(null)
      }
    },
  })

  // ---- controls ----

  function syncControls() {
    const canTalk = ready && !busy && !micBlocked
    mic.disabled = !canTalk
    mic.classList.toggle('off', !canTalk)
    input.disabled = !(ready && !busy)
    hold.setEnabled(canTalk)
  }

  function setBusy(on) {
    busy = on
    if (on) setStatus('answering', TEXT.answering)
    else if (statusKind === 'answering') setStatus(null)
    syncControls()
  }
  syncControls()

  mic.addEventListener('pointerdown', (e) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return
    stopAll()
    primeIfAuto()
    e.preventDefault()
    try {
      mic.setPointerCapture(e.pointerId)
    } catch {
      // capture is optional
    }
    mic.focus()
    hold.press()
  })
  mic.addEventListener('pointerup', () => {
    primeIfAuto()
    hold.release()
  })
  mic.addEventListener('pointercancel', () => hold.cancel())
  mic.addEventListener('lostpointercapture', () => hold.release())
  mic.addEventListener('blur', () => hold.cancel())
  win.addEventListener('blur', () => hold.cancel())
  doc.addEventListener('visibilitychange', () => {
    if (doc.visibilityState === 'hidden') hold.cancel()
    else if (isOpen && ready && recheckTimer !== null) {
      startRecheck()
      recheckTick()
    }
  })
  mic.addEventListener('contextmenu', (e) => e.preventDefault())
  mic.addEventListener('keydown', (e) => {
    if ((e.key === ' ' || e.key === 'Enter') && !e.repeat) {
      e.preventDefault()
      stopAll()
      primeIfAuto()
      hold.press()
    }
  })
  mic.addEventListener('keyup', (e) => {
    if (e.key === ' ' || e.key === 'Enter') {
      e.preventDefault()
      primeIfAuto()
      hold.release()
    }
  })

  // ---- questions ----

  function readLearner() {
    try {
      return win.localStorage.getItem('llm_user_id') || ''
    } catch {
      return ''
    }
  }

  async function askSpoken(blob) {
    const bubble = addMsg('learner')
    bubble.appendChild(dotsEl())
    let r = await api.transcribe(blob)
    transcribing = false
    if (r.ok && !(typeof r.data?.text === 'string' && r.data.text)) r = { ok: false, error: 'failed' }
    if (!r.ok) {
      bubble.remove()
      addAssistantText(errorMessage(r.error))
      setBusy(false)
      return
    }
    fillLearner(bubble, r.data.text, 'spoken')
    scrollDown()
    ask(r.data.text, 'spoken', r.data.tid)
  }

  function askTyped(question) {
    foldGreeting()
    setBusy(true)
    fillLearner(addMsg('learner'), question, 'typed')
    ask(question, 'typed')
  }

  async function ask(question, source, tid) {
    stopAll()
    latest = null
    const autoOn = auto.get()
    primeIfAuto()
    foldGreeting()
    setBusy(true)
    teardownVideo()
    loadIntro()
    const ai = addMsg('assistant')
    const dots = dotsEl()
    ai.appendChild(dots)
    if (wantVideo()) attachFace(ai)
    scrollDown()
    let r = await api.answer({
      question,
      source,
      slide_id: win.__LLM_SLIDE__?.id,
      stage: readStage(doc),
      learner: readLearner(),
      history: chat.history(),
      tid,
      ...(me.voice === true ? { voice: true } : {}),
      ...(wantVideo() ? { video: true } : {}),
    })
    if (r.ok && typeof r.data?.answer !== 'string') r = { ok: false, error: 'failed' }
    if (!r.ok) {
      detachFace()
      ai.textContent = errorMessage(r.error)
      scrollDown()
      setBusy(false)
      return
    }
    const answer = r.data.answer
    const words = answer.split(' ')
    let n = 0
    dots.remove()
    const textNode = doc.createTextNode('')
    ai.appendChild(textNode)

    const sid = typeof r.data.speech_id === 'string' && r.data.speech_id ? r.data.speech_id : null
    let entry = null
    let revealDone = false
    let readyFired = false

    function maybeListen() {
      if (entry && !entry.dropped && revealDone && entry.status.state === 'ready') ensureVoiceRow(ai, entry)
    }

    function onReady() {
      if (entry.dropped) return
      if (v && v.entry === entry) {
        maybeListen()
        if (v.fs.name === 'fallback') {
          fallbackAuto(v)
          return
        }
        startDeadline(v)
        tryVideoAuto(v)
        return
      }
      if (autoOn && !entry.stopped && auto.get() && isOpen && player.running && player.playingId === null && entry === latest && !entry.playedSent && !micBusy()) {
        const ui = ensureVoiceRow(ai, entry)
        player.play(entry, ui, 'auto')
      } else {
        maybeListen()
      }
    }

    if (!(sid && isOpen && r.data.video === true && wantVideo())) detachFace()
    if (sid && isOpen) {
      entry = { id: sid, status: { state: 'pending', samples: 0, rate: null, audio_ms: 0, done: false }, rate: null, slices: [], held: 0, playedSent: false }
      latest = entry
      if (r.data.video === true && wantVideo()) startVideo(ai, entry, autoOn)
      const f = streamSpeech({
        api,
        entry,
        intervalMs: LIMITS.speechPollMs,
        pendingLimitMs: LIMITS.speechPendingLimitMs,
        limitMs: LIMITS.speechStreamLimitMs,
        onUpdate: (st) => {
          player.onData(entry)
          if (st.state === 'ready' && !readyFired) {
            readyFired = true
            onReady()
          }
        },
        onData: () => player.onData(entry),
        setTimer: win.setTimeout.bind(win),
        clearTimer: win.clearTimeout.bind(win),
        now: Date.now,
      })
      fetchers.add(f)
      voiced.push({ entry, fetcher: f, ai })
      while (voiced.length > LIMITS.voiceKeepAnswers) {
        const old = voiced.shift()
        old.fetcher.stop()
        fetchers.delete(old.fetcher)
        old.entry.slices = []
        old.entry.held = 0
        old.entry.dropped = true
        for (const name of ['listen', 'voice-label']) {
          const el = old.ai.querySelector('[data-ask="' + name + '"]')
          if (el) el.remove()
        }
      }
    }

    const reveal = win.setInterval(() => {
      n += 1
      textNode.data = words.slice(0, n).join(' ')
      scrollDown()
      if (n < words.length) return
      win.clearInterval(reveal)
      const extra = answerExtras(doc, win, r.data, boot.module, me.no_ask)
      if (extra) ai.appendChild(extra)
      revealDone = true
      addThumbs(ai, r.data.id)
      try {
        maybeListen()
      } catch {
        // the voice row must never leave the widget busy
      }
      chat.add({ question, answer })
      scrollDown()
      setBusy(false)
    }, LIMITS.wordDelayMs)
  }

  function thumbsRow(ai) {
    let box = ai.querySelector('.aq-thumbs')
    if (!box) {
      box = doc.createElement('div')
      box.className = 'aq-thumbs'
    }
    return box
  }

  const voiceUi = new WeakMap()

  function dropVoiceRow(ai) {
    voiceUi.delete(ai)
    for (const el of ai.querySelectorAll('[data-ask="listen"],[data-ask="voice-label"]')) el.remove()
    const box = ai.querySelector('.aq-thumbs')
    if (box && !box.firstChild) box.remove()
  }

  function ensureVoiceRow(ai, entry) {
    if (voiceUi.has(ai)) return voiceUi.get(ai)
    const box = thumbsRow(ai)
    const btn = doc.createElement('button')
    btn.type = 'button'
    btn.className = 'aq-thumb aq-listen'
    btn.setAttribute('data-ask', 'listen')
    btn.setAttribute('aria-label', TEXT.listenAria)
    const label = doc.createTextNode(TEXT.listen)
    btn.appendChild(label)
    let dots = null
    const ui = {
      setText(t) {
        label.data = t
      },
      setWaiting(on) {
        if (on && !dots) {
          dots = dotsEl()
          btn.appendChild(dots)
        } else if (!on && dots) {
          dots.remove()
          dots = null
        }
      },
    }
    btn.addEventListener('click', () => {
      if (v && v.entry === entry && introPlaying(v)) stopAll()
      else if (v && v.entry === entry && v.fs.name !== 'fallback') videoListen(v)
      else if (player.playingId === entry.id) player.stop()
      else {
        stopAll()
        player.play(entry, ui, 'click')
      }
    })
    const tag = doc.createElement('span')
    tag.className = 'aq-vlabel'
    tag.setAttribute('data-ask', 'voice-label')
    tag.textContent = TEXT.voiceLabel
    box.prepend(btn, tag)
    ai.appendChild(box)
    voiceUi.set(ai, ui)
    return ui
  }

  function addThumbs(ai, id) {
    const box = thumbsRow(ai)
    const up = doc.createElement('button')
    const down = doc.createElement('button')
    for (const [el, name, label, glyph, rating] of [
      [up, 'up', 'Good answer', '👍', 'up'],
      [down, 'down', 'Bad answer', '👎', 'down'],
    ]) {
      el.type = 'button'
      el.className = 'aq-thumb'
      el.setAttribute('data-ask', name)
      el.setAttribute('aria-label', label)
      el.setAttribute('aria-pressed', 'false')
      el.textContent = glyph
      el.addEventListener('click', () => {
        api.feedback(id, rating)
        up.setAttribute('aria-pressed', rating === 'up' ? 'true' : 'false')
        down.setAttribute('aria-pressed', rating === 'down' ? 'true' : 'false')
      })
      box.appendChild(el)
    }
    ai.appendChild(box)
  }

  input.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' || e.isComposing) return
    const q = input.value.trim()
    if (q.length < 1 || q.length > LIMITS.maxChars) return
    e.preventDefault()
    input.value = ''
    askTyped(q)
  })

  // ---- not-ready recheck ----

  let meBusy = false
  let meMisses = 0

  function stopRecheck() {
    if (recheckTimer !== null) {
      win.clearInterval(recheckTimer)
      recheckTimer = null
    }
  }

  function recheckWanted() {
    return !ready || (videoOn && videoSupported(win))
  }

  async function recheckTick() {
    if (meBusy || (ready && doc.hidden)) return
    meBusy = true
    try {
      const r = await api.me()
      const verdict = videoCheck(r)
      if (verdict === 'ignore') return
      if (videoOn && verdict === 'disabled') {
        videoOn = false
        meMisses = 0
        if (me.video === true || idleUrl !== null) {
          me = { ...me, video: false }
          kill()
        }
      } else if (videoOn && verdict === 'healthy') {
        meMisses = 0
        if (idleUrl === null) await loadIdle()
        if (me.video !== true && idleUrl !== null && videoOn) {
          me = { ...me, video: true }
          setIntro()
        }
      } else if (videoOn && verdict === 'unhealthy' && me.video === true) {
        meMisses += 1
        if (meMisses >= 2) {
          meMisses = 0
          me = { ...me, video: false }
          kill()
        }
      }
      if (!ready && r.data.ready === true) {
        ready = true
        setIntro()
        syncControls()
      }
      if (!recheckWanted()) stopRecheck()
    } finally {
      meBusy = false
    }
  }

  function startRecheck() {
    stopRecheck()
    meMisses = 0
    if (!recheckWanted()) return
    recheckTimer = win.setInterval(recheckTick, LIMITS.recheckMs)
  }

  // ---- open / close ----

  function open() {
    if (isOpen) return
    isOpen = true
    prevMargin = doc.body.style.marginRight
    panel.hidden = false
    layout()
    openBtn.hidden = true
    if (!firstOpenDone) {
      firstOpenDone = true
      if (me.video === true && videoSupported(win)) loadIdle()
      playClip()
      probeMic()
      if (clipFailed) startFallback()
    }
    mic.focus()
    startRecheck()
  }

  function close(focusOpen) {
    stopAll()
    meMisses = 0
    for (const f of fetchers) f.stop()
    fetchers.clear()
    for (const v of voiced) {
      const e = v.entry
      if (!e.dropped && !e.status.done) e.status = { ...e.status, state: e.held > 0 ? 'ready' : 'off', samples: e.held, done: true }
    }
    if (v && !v.vent.status.done) {
      const st = { state: v.vent.count > 1 ? 'ready' : 'off', chunks: v.vent.count, done: true }
      v.vent.status = st
      v.vent.truncated = true
      closing = true
      try {
        applyVideoStatus(v, st, true)
      } finally {
        closing = false
      }
    }
    if (!isOpen) return
    hold.cancel()
    foldGreeting()
    isOpen = false
    stopRecheck()
    doc.body.style.marginRight = prevMargin
    doc.documentElement.style.removeProperty('--llm-ask-right')
    panel.hidden = true
    openBtn.hidden = false
    if (focusOpen) openBtn.focus()
  }

  openBtn.addEventListener('click', open)
  closeBtn.addEventListener('click', () => close(true))
  win.addEventListener('resize', () => {
    if (isOpen) layout()
  })
  doc.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || !isOpen) return
    if (hold.state === 'recording') hold.cancel()
    else close(true)
  })

  // ---- slides where questions are off ----

  function onSlide(id) {
    const blocked = Array.isArray(me.no_ask) && me.no_ask.includes(id)
    if (blocked) {
      close(false)
      openBtn.hidden = true
    } else if (!isOpen) {
      openBtn.hidden = false
    }
  }

  win.addEventListener('llm:slide-change', (e) => onSlide(e.detail && e.detail.id))
  if (win.__LLM_SLIDE__) onSlide(win.__LLM_SLIDE__.id)
}

if (typeof window !== 'undefined' && window.__LLM_ASK__ && !window.__LLM_ASK_MOUNTED__) { window.__LLM_ASK_MOUNTED__ = true; mount(document, window, window.__LLM_ASK__) }
