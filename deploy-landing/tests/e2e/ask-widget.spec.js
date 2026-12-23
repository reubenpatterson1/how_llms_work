import { test, expect } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { panelWidth } from '../../ask-instructor/widget.js'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const FIX = path.join(HERE, 'ask-fixtures')
const WEBM = fs.readFileSync(path.join(FIX, 'greeting-test.webm'))
const JPG = fs.readFileSync(path.join(FIX, 'greeting-test.jpg'))
const URL = 'http://localhost:8765/tests/e2e/ask-fixtures/deck.html'

const ME = { allowed: true, ready: true, widget: '/ask-instructor/widget.js?v=1', label: 'Module 4', no_ask: ['s18'] }
const TRANSCRIBE = { text: 'Why two waves?', audio_seconds: 2, tid: 't1' }
const ANSWER = {
  id: 'a1',
  in_scope: true,
  answer: 'Because of dependencies.',
  citations: [{ slide_id: 's2', number: 2, title: 'Two' }],
}
const GENERIC_ERROR = 'Something went wrong on my side. Please ask again.'

test.use({
  launchOptions: { args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'] },
  permissions: ['microphone'],
})

function json(body, status = 200) {
  return { status, contentType: 'application/json', body: JSON.stringify(body) }
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

// Routes the API and the greeting files; every request to the relay is recorded.
async function mockApi(page, o = {}) {
  const rec = { me: [], transcribe: [], answer: [], feedback: [], api: [], speech: [], status: [], video: [], vstatus: [], vflags: [], vchunks: [], idle: [], intros: [] }
  let last = null
  page.on('request', (r) => {
    if (r.url().includes('/api/ask')) rec.api.push(r.url())
  })
  await page.route('**/api/ask/me**', async (route) => {
    rec.me.push(route.request())
    if (o.me === 'hang') return
    if (typeof o.meDelay === 'function') await wait(o.meDelay(rec.me.length))
    await route.fulfill(typeof o.me === 'function' ? o.me(rec.me.length) : json(o.me || ME))
  })
  await page.route('**/api/ask/transcribe**', async (route) => {
    rec.transcribe.push(route.request())
    if (o.transcribeDelay) await wait(o.transcribeDelay)
    await route.fulfill(typeof o.transcribe === 'function' ? o.transcribe(rec.transcribe.length) : json(o.transcribe || TRANSCRIBE))
  })
  await page.route('**/api/ask/answer', async (route) => {
    rec.answer.push(route.request())
    const n = rec.answer.length
    const delay = typeof o.answerDelay === 'function' ? o.answerDelay(n) : o.answerDelay
    if (delay) await wait(delay)
    await route.fulfill(typeof o.answer === 'function' ? o.answer(n) : json(o.answer || ANSWER))
  })
  await page.route('**/api/ask/feedback', async (route) => {
    rec.feedback.push(route.request())
    await route.fulfill({ status: 204 })
  })
  await page.route('**/api/ask/speech**', async (route) => {
    const url = route.request().url()
    rec.speech.push(url)
    const m = url.match(/[?&]from=(\d+)/)
    if (m) {
      const K = Number(m[1])
      if (!o.pcm || !last || K > last.samples) return route.fulfill(json({ error: 'gone' }, 404))
      return route.fulfill({ status: 200, contentType: 'application/octet-stream', body: o.pcm.subarray(2 * K, 2 * last.samples) })
    }
    rec.status.push(url)
    const k = rec.status.length
    if (o.speech === undefined) return route.fulfill(json({ error: 'gone' }, 404))
    last = typeof o.speech === 'function' ? o.speech(k, rec) : o.speech[Math.min(k, o.speech.length) - 1]
    await route.fulfill(json(last))
  })
  await page.route('**/api/ask/video**', async (route) => {
    const url = route.request().url()
    rec.video.push(url)
    if (url.includes('idle=1')) {
      rec.idle.push(url)
      if (o.idleDelay) await wait(o.idleDelay)
      const idle = typeof o.idle === 'function' ? o.idle(rec.idle.length) : o.idle
      if (idle === 404) return route.fulfill(json({ error: 'gone' }, 404))
      return route.fulfill({ status: 200, contentType: 'video/mp4', body: idle || Buffer.alloc(2048) })
    }
    const intro = url.match(/[?&]intro=(\d+)$/)
    if (intro) {
      rec.intros.push(Number(intro[1]))
      return route.fulfill(o.noIntro ? json({ error: 'gone' }, 404) : { status: 200, contentType: 'video/mp4', body: WEBM })
    }
    const m = url.match(/[?&]from=(\d+)&to=(\d+)/)
    if (m) {
      rec.vchunks.push(url)
      return route.fulfill({ status: 200, contentType: 'application/octet-stream', body: Buffer.alloc((o.videoBytes || 1000) * (Number(m[2]) - Number(m[1]))) })
    }
    if (/[?&](p|fb)=/.test(url)) {
      rec.vflags.push(url)
      return route.fulfill({ status: 204 })
    }
    rec.vstatus.push(url)
    const k = rec.vstatus.length
    if (o.video === undefined) return route.fulfill(json({ error: 'gone' }, 404))
    const st = typeof o.video === 'function' ? o.video(k, rec) : o.video[Math.min(k, o.video.length) - 1]
    await route.fulfill(json(st))
  })
  await page.route('**/ask-instructor/greeting.mp4', (route) =>
    o.noGreeting ? route.fulfill({ status: 404, body: '' }) : route.fulfill({ status: 200, contentType: 'video/webm', body: WEBM }))
  await page.route('**/ask-instructor/greeting.jpg', (route) =>
    o.noGreeting ? route.fulfill({ status: 404, body: '' }) : route.fulfill({ status: 200, contentType: 'image/jpeg', body: JPG }))
  return rec
}

// Stores the invite and records every stream the page opens.
async function invite(page) {
  await page.addInitScript(() => {
    localStorage.llm_ask_invite = 'CODE'
    window.__streams = []
    const md = navigator.mediaDevices
    const orig = md.getUserMedia.bind(md)
    md.getUserMedia = async (c) => {
      const s = await orig(c)
      window.__streams.push(s)
      return s
    }
  })
}

function errors(page) {
  const list = []
  page.on('pageerror', (e) => list.push('pageerror: ' + e.message))
  page.on('console', (m) => {
    if (m.type() === 'error') list.push('console: ' + m.text())
  })
  return list
}

const host = (page) => page.locator('#llm-ask-host')
const ask = (page, name) => host(page).locator(`[data-ask="${name}"]`)

async function openPanel(page) {
  await ask(page, 'open').click()
  await expect(ask(page, 'panel')).toBeVisible()
}

async function start(page, o) {
  await invite(page)
  const rec = await mockApi(page, o)
  await page.goto(URL)
  await expect(ask(page, 'open')).toBeVisible()
  return rec
}

async function pressMic(page) {
  const b = await ask(page, 'mic').boundingBox()
  await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2)
  await page.mouse.down()
}

async function holdMic(page, ms) {
  await pressMic(page)
  await page.waitForTimeout(ms)
  await page.mouse.up()
}

async function typeQuestion(page, q) {
  await ask(page, 'text').fill(q)
  await ask(page, 'text').press('Enter')
}

// An answer has finished appearing once its thumbs are there.
async function waitAnswered(page, count = 1) {
  await expect(ask(page, 'up')).toHaveCount(count)
  await expect(ask(page, 'text')).toBeEnabled()
}

const allStreamsEnded = (page) =>
  page.evaluate(() => window.__streams.length > 0 && window.__streams.every((s) => s.getTracks().every((t) => t.readyState === 'ended')))

test('no invite: no request to /api/ask, no host element, nothing in errors', async ({ page }) => {
  const errs = errors(page)
  const rec = await mockApi(page)
  await page.goto(URL)
  await page.waitForTimeout(500)
  expect(rec.api).toEqual([])
  await expect(host(page)).toHaveCount(0)
  expect(errs).toEqual([])
})

test('removed invite or box down (me answers allowed:false): no host element, nothing in errors', async ({ page }) => {
  const errs = errors(page)
  await invite(page)
  const rec = await mockApi(page)
  await page.goto(URL + '?ask=off')
  await page.waitForTimeout(500)
  expect(rec.api).toEqual([])
  await expect(host(page)).toHaveCount(0)

  await page.unrouteAll({ behavior: 'ignoreErrors' })
  const rec2 = await mockApi(page, { me: { allowed: false } })
  await page.goto(URL)
  await expect.poll(() => rec2.me.length).toBe(1)
  await page.waitForTimeout(500)
  await expect(host(page)).toHaveCount(0)
  expect(errs).toEqual([])
})

test('me answers 500, or never answers: no host element, no pageerror, Next still changes the title', async ({ page }) => {
  const errs = errors(page)
  await invite(page)
  await mockApi(page, { me: () => json({}, 500) })
  await page.goto(URL)
  await page.waitForTimeout(500)
  await expect(host(page)).toHaveCount(0)
  await page.click('#next')
  await expect(page.locator('#t')).toHaveText('Two')

  await page.unrouteAll({ behavior: 'ignoreErrors' })
  await mockApi(page, { me: 'hang' })
  await page.goto(URL)
  await page.waitForTimeout(3500)
  await expect(host(page)).toHaveCount(0)
  await page.click('#next')
  await expect(page.locator('#t')).toHaveText('Two')
  expect(errs.filter((e) => e.startsWith('pageerror'))).toEqual([])
})

test('invite: button appears; opening narrows the deck and closing restores it', async ({ page }) => {
  await start(page)
  const w = panelWidth(page.viewportSize().width)
  await ask(page, 'open').click()
  await expect(ask(page, 'panel')).toBeVisible()
  await expect(ask(page, 'open')).toBeHidden()
  expect(await page.evaluate(() => document.body.style.marginRight)).toBe(w + 'px')
  expect((await ask(page, 'panel').boundingBox()).width).toBe(w)
  await ask(page, 'close').click()
  await expect(ask(page, 'panel')).toBeHidden()
  await expect(ask(page, 'open')).toBeVisible()
  expect(await page.evaluate(() => document.body.style.marginRight)).toBe('')
})

test('open and resize set --llm-ask-right to the panel width; close removes it', async ({ page }) => {
  const askRight = () => page.evaluate(() => document.documentElement.style.getPropertyValue('--llm-ask-right'))
  await start(page)
  expect(await askRight()).toBe('')
  await openPanel(page)
  expect(await askRight()).toBe(panelWidth(1280) + 'px')
  await page.setViewportSize({ width: 1600, height: 720 })
  await expect.poll(askRight).toBe(panelWidth(1600) + 'px')
  await ask(page, 'close').click()
  expect(await askRight()).toBe('')
  await page.setViewportSize({ width: 1280, height: 720 })
  await page.waitForTimeout(200)
  expect(await askRight()).toBe('')
})

test('a no_ask slide closes the open panel and removes --llm-ask-right', async ({ page }) => {
  await start(page)
  await openPanel(page)
  await page.click('#next')
  await page.click('#next')
  await expect(page.locator('#t')).toHaveText('Assessment')
  await expect(ask(page, 'panel')).toBeHidden()
  expect(await page.evaluate(() => document.documentElement.style.getPropertyValue('--llm-ask-right'))).toBe('')
})

test('the button sits 12px from the bottom unless the page sets --llm-ask-bottom', async ({ page }) => {
  await start(page)
  const bottom = () => ask(page, 'open').evaluate((el) => getComputedStyle(el).bottom)
  expect(await bottom()).toBe('12px')
  await page.evaluate(() => document.documentElement.style.setProperty('--llm-ask-bottom', '68px'))
  expect(await bottom()).toBe('68px')
})

test('header, intro and placeholder texts are exact', async ({ page }) => {
  await start(page)
  await openPanel(page)
  await expect(ask(page, 'title')).toHaveText('Ask the instructor')
  await expect(ask(page, 'sub')).toHaveText('AI assistant · answers come from the Module 4 slides')
  await expect(ask(page, 'intro')).toHaveText('Ask about anything in Module 4. Questions and answers are saved for the instructor to review. Recordings are not kept.')
  await expect(ask(page, 'text')).toHaveAttribute('placeholder', 'Hold the mic and speak, or type here')
})

test('greeting plays on first open, folds into the header when it ends, and is skipped on reopen', async ({ page }) => {
  await start(page)
  await ask(page, 'open').click()
  await expect(ask(page, 'clip')).toBeVisible()
  await expect(ask(page, 'greeting')).toBeHidden({ timeout: 6000 })
  await expect(ask(page, 'avatar')).toBeVisible()
  await ask(page, 'close').click()
  await ask(page, 'open').click()
  await expect(ask(page, 'panel')).toBeVisible()
  await expect(ask(page, 'greeting')).toBeHidden()
  await expect(ask(page, 'avatar')).toBeVisible()
})

test('avatar replays the greeting', async ({ page }) => {
  await start(page)
  await openPanel(page)
  await expect(ask(page, 'avatar')).toBeVisible({ timeout: 6000 })
  await ask(page, 'avatar').click()
  await expect(ask(page, 'greeting')).toBeVisible()
  await expect.poll(() => ask(page, 'clip').evaluate((v) => v.paused)).toBe(false)
})

test('autoplay refused: play button over the still; clicking it plays', async ({ page }) => {
  await page.addInitScript(() => {
    const orig = HTMLMediaElement.prototype.play
    let refused = false
    HTMLMediaElement.prototype.play = function (...args) {
      if (!refused) {
        refused = true
        return Promise.reject(new DOMException('blocked', 'NotAllowedError'))
      }
      return orig.apply(this, args)
    }
  })
  await start(page)
  await openPanel(page)
  await expect(ask(page, 'greeting-play')).toBeVisible()
  await ask(page, 'greeting-play').click()
  await expect(ask(page, 'greeting-play')).toBeHidden()
  await expect.poll(() => ask(page, 'clip').evaluate((v) => !v.paused)).toBe(true)
})

test('missing greeting clip: sentence shown, then avatar; no pageerror', async ({ page }) => {
  const errs = errors(page)
  await start(page, { noGreeting: true })
  await openPanel(page)
  await expect(ask(page, 'greeting-text')).toBeVisible()
  await expect(ask(page, 'avatar')).toBeVisible({ timeout: 9000 })
  expect(errs.filter((e) => e.startsWith('pageerror'))).toEqual([])
})

test('typed question: learner bubble tagged typed, answer, chip, thumbs', async ({ page }) => {
  const rec = await start(page)
  await openPanel(page)
  await typeQuestion(page, 'How many waves?')
  const bubble = host(page).locator('[data-ask="msg"][data-role="learner"]')
  await expect(bubble).toContainText('How many waves?')
  await expect(bubble.locator('[data-ask="tag"]')).toHaveText('typed')
  await expect(host(page).locator('[data-ask="msg"][data-role="assistant"]')).toContainText('Because of dependencies.')
  await expect(ask(page, 'chip')).toHaveText('Slide 2 · Two')
  await expect(ask(page, 'up')).toBeVisible()
  await expect(ask(page, 'down')).toBeVisible()
  expect(rec.answer[0].postDataJSON()).toEqual({
    module: 'part4',
    question: 'How many waves?',
    source: 'typed',
    slide_id: 's1',
    stage: 2,
    learner: 'u_test',
    history: [],
  })
})

test('chip moves the deck and keeps the panel open', async ({ page }) => {
  await start(page)
  await openPanel(page)
  await typeQuestion(page, 'Where?')
  await waitAnswered(page)
  await ask(page, 'chip').click()
  await expect(page.locator('#t')).toHaveText('Two')
  await expect(ask(page, 'panel')).toBeVisible()
})

test('a chip for a slide in no_ask is a label and does nothing', async ({ page }) => {
  await start(page, { answer: { ...ANSWER, citations: [{ slide_id: 's18', number: 3, title: 'Assessment' }] } })
  await openPanel(page)
  await typeQuestion(page, 'Where?')
  await waitAnswered(page)
  expect(await ask(page, 'chip').evaluate((el) => el.tagName)).toBe('SPAN')
  await ask(page, 'chip').click()
  await page.waitForTimeout(300)
  await expect(page.locator('#t')).toHaveText('One')
})

test('general answer shows the badge and no chips', async ({ page }) => {
  await start(page, { answer: { id: 'a1', in_scope: false, basis: 'general', answer: "The slides don't cover that, but in general: X.", citations: [] } })
  await openPanel(page)
  await typeQuestion(page, 'Weather?')
  await waitAnswered(page)
  await expect(ask(page, 'badge')).toBeVisible()
  await expect(ask(page, 'badge')).toHaveText('General knowledge, not from the course')
  await expect(ask(page, 'chip')).toHaveCount(0)
})

test('a chip for another part is a label', async ({ page }) => {
  await start(page, { answer: { ...ANSWER, citations: [{ slide_id: 's2', number: 2, title: 'Two', module: 'part1', label: 'Part 1' }] } })
  await openPanel(page)
  await typeQuestion(page, 'Where?')
  await waitAnswered(page)
  await expect(ask(page, 'chip')).toHaveCount(1)
  await expect(ask(page, 'chip')).toHaveText('Part 1 · Slide 2 · Two')
  expect(await ask(page, 'chip').evaluate((el) => el.tagName)).toBe('SPAN')
  await ask(page, 'chip').click()
  await page.waitForTimeout(300)
  await expect(page.locator('#t')).toHaveText('One')
})

test('cross-part sub and intro texts', async ({ page }) => {
  await start(page, { me: { ...ME, label: 'Part 4', cross_part: true, has_pack: true } })
  await openPanel(page)
  await expect(ask(page, 'sub')).toHaveText('AI assistant · answers come from the course slides')
  await expect(ask(page, 'intro')).toHaveText('Ask about anything in Part 4 or the rest of the course. Questions and answers are saved for the instructor to review. Recordings are not kept.')
})

test('thumb sends feedback and stays pressed', async ({ page }) => {
  const rec = await start(page)
  await openPanel(page)
  await typeQuestion(page, 'Why?')
  await waitAnswered(page)
  await ask(page, 'up').click()
  await expect.poll(() => rec.feedback.length).toBe(1)
  expect(rec.feedback[0].postDataJSON()).toEqual({ id: 'a1', rating: 'up' })
  await expect(ask(page, 'up')).toHaveAttribute('aria-pressed', 'true')
  await ask(page, 'down').click()
  await expect.poll(() => rec.feedback.length).toBe(2)
  expect(rec.feedback[1].postDataJSON()).toEqual({ id: 'a1', rating: 'down' })
  await expect(ask(page, 'down')).toHaveAttribute('aria-pressed', 'true')
  await expect(ask(page, 'up')).toHaveAttribute('aria-pressed', 'false')
})

test('hold 700 ms: Listening shows, transcribe then answer are called, bubble tagged spoken', async ({ page }) => {
  const rec = await start(page)
  await openPanel(page)
  await pressMic(page)
  await expect(ask(page, 'status')).toContainText('Listening')
  await page.waitForTimeout(700)
  await page.mouse.up()
  await expect.poll(() => rec.transcribe.length).toBe(1)
  expect(rec.transcribe[0].headers()['content-type']).toMatch(/^audio\/webm/)
  expect(rec.transcribe[0].postDataBuffer().length).toBeGreaterThan(0)
  await expect.poll(() => rec.answer.length).toBe(1)
  const body = rec.answer[0].postDataJSON()
  expect(body.source).toBe('spoken')
  expect(body.tid).toBe('t1')
  expect(body.question).toBe('Why two waves?')
  const bubble = host(page).locator('[data-ask="msg"][data-role="learner"]')
  await expect(bubble).toContainText('Why two waves?')
  await expect(bubble.locator('[data-ask="tag"]')).toHaveText('spoken')
})

test('tap under 400 ms: status shows the short-press text and nothing is sent', async ({ page }) => {
  const rec = await start(page)
  await openPanel(page)
  await holdMic(page, 100)
  await expect(ask(page, 'status')).toHaveText('Keep the button down while you speak.')
  await page.waitForTimeout(500)
  expect(rec.transcribe.length).toBe(0)
  expect(rec.answer.length).toBe(0)
})

test('Esc while holding discards; nothing is sent; panel stays open; status shows the discard text', async ({ page }) => {
  const rec = await start(page)
  await openPanel(page)
  await pressMic(page)
  await expect(ask(page, 'status')).toContainText('Listening')
  await page.waitForTimeout(600)
  await page.keyboard.press('Escape')
  await expect(ask(page, 'status')).toHaveText('Thrown away. Nothing was sent.')
  await expect(ask(page, 'panel')).toBeVisible()
  await page.mouse.up()
  await page.waitForTimeout(500)
  expect(rec.transcribe.length).toBe(0)
  expect(rec.answer.length).toBe(0)
  await expect(ask(page, 'panel')).toBeVisible()
})

test('leaving the page while holding discards the recording', async ({ page }) => {
  const rec = await start(page)
  await openPanel(page)
  await ask(page, 'mic').focus()
  await page.keyboard.down('Space')
  await expect(ask(page, 'status')).toContainText('Listening')
  await page.waitForTimeout(600)
  await page.evaluate(() => window.dispatchEvent(new Event('blur')))
  await page.keyboard.up('Space')
  await expect(ask(page, 'status')).toHaveText('Thrown away. Nothing was sent.')
  await page.waitForTimeout(500)
  expect(rec.transcribe.length).toBe(0)
  expect(await allStreamsEnded(page)).toBe(true)
})

test('Esc when not recording closes the panel', async ({ page }) => {
  await start(page)
  await openPanel(page)
  await page.keyboard.press('Escape')
  await expect(ask(page, 'panel')).toBeHidden()
  await expect(ask(page, 'open')).toBeVisible()
})

test('holding Space on the focused mic records and sends', async ({ page }) => {
  const rec = await start(page)
  await openPanel(page)
  await ask(page, 'mic').focus()
  await page.keyboard.down('Space')
  await expect(ask(page, 'status')).toContainText('Listening')
  await page.waitForTimeout(700)
  await page.keyboard.up('Space')
  await expect.poll(() => rec.transcribe.length).toBe(1)
  expect(rec.transcribe[0].postDataBuffer().length).toBeGreaterThan(0)
  await expect.poll(() => rec.answer.length).toBe(1)
  expect(rec.answer[0].postDataJSON().source).toBe('spoken')
})

test('pressing the mic stops and folds the greeting', async ({ page }) => {
  await start(page)
  await openPanel(page)
  await expect(ask(page, 'greeting')).toBeVisible()
  await pressMic(page)
  await expect(ask(page, 'greeting')).toBeHidden()
  await expect(ask(page, 'avatar')).toBeVisible()
  expect(await ask(page, 'clip').evaluate((v) => v.paused)).toBe(true)
  await page.mouse.up()
})

test('controls are disabled, with the Answering text, until the answer has finished appearing', async ({ page }) => {
  const words = Array.from({ length: 40 }, (_, i) => 'word' + i).join(' ')
  await start(page, { answer: { ...ANSWER, answer: words }, answerDelay: 300 })
  await openPanel(page)
  await typeQuestion(page, 'Long one?')
  await expect(ask(page, 'mic')).toBeDisabled()
  await expect(ask(page, 'text')).toBeDisabled()
  await expect(ask(page, 'status')).toHaveText('Answering…')
  await expect(host(page).locator('[data-ask="msg"][data-role="assistant"]')).toContainText('word0')
  await expect(ask(page, 'up')).toHaveCount(0)
  await expect(ask(page, 'mic')).toBeDisabled()
  await expect(ask(page, 'text')).toBeDisabled()
  await expect(ask(page, 'status')).toHaveText('Answering…')
  await expect(ask(page, 'up')).toBeVisible({ timeout: 8000 })
  await expect(ask(page, 'mic')).toBeEnabled()
  await expect(ask(page, 'text')).toBeEnabled()
  await expect(ask(page, 'status')).toBeHidden()
})

test('follow-up carries the previous turn in history', async ({ page }) => {
  const rec = await start(page)
  await openPanel(page)
  await typeQuestion(page, 'first')
  await waitAnswered(page, 1)
  await typeQuestion(page, 'second')
  await waitAnswered(page, 2)
  expect(rec.answer[1].postDataJSON().history).toEqual([{ question: 'first', answer: 'Because of dependencies.' }])
})

test('each error code shows its message and re-enables the controls', async ({ page }) => {
  const codes = ['rate', 'failed', 'busy']
  const messages = { rate: "You've reached the limit for now. Try again later.", failed: GENERIC_ERROR, busy: GENERIC_ERROR }
  await start(page, {
    transcribe: () => json({ error: 'no_speech' }, 422),
    answer: (n) => json({ error: codes[n - 1] }, 500),
  })
  await openPanel(page)
  const assistant = host(page).locator('[data-ask="msg"][data-role="assistant"]')

  await holdMic(page, 700)
  await expect(assistant).toHaveText("I didn't catch that. Hold the button and try again.")
  await expect(host(page).locator('[data-ask="msg"][data-role="learner"]')).toHaveCount(0)
  await expect(ask(page, 'mic')).toBeEnabled()
  await expect(ask(page, 'text')).toBeEnabled()

  for (let i = 0; i < codes.length; i++) {
    await typeQuestion(page, 'q' + i)
    await expect(assistant).toHaveCount(i + 2)
    await expect(assistant.last()).toHaveText(messages[codes[i]])
    await expect(ask(page, 'mic')).toBeEnabled()
    await expect(ask(page, 'text')).toBeEnabled()
  }
})

test('a malformed answer shows the failure text and re-enables the controls', async ({ page }) => {
  await start(page, { answer: () => json({ id: 'a1', in_scope: true }) })
  await openPanel(page)
  await typeQuestion(page, 'q')
  const assistant = host(page).locator('[data-ask="msg"][data-role="assistant"]')
  await expect(assistant.last()).toHaveText(GENERIC_ERROR)
  await expect(ask(page, 'text')).toBeEnabled()
})

test('not ready: starting-up text, controls disabled; enabled when a later me says ready', async ({ page }) => {
  await page.clock.install()
  await start(page, { me: (n) => json({ ...ME, ready: n > 1 }) })
  await openPanel(page)
  await expect(ask(page, 'intro')).toHaveText('The assistant is starting up. Try again in a few minutes.')
  await expect(ask(page, 'mic')).toBeDisabled()
  await expect(ask(page, 'text')).toBeDisabled()
  await page.clock.fastForward(30000)
  await expect(ask(page, 'mic')).toBeEnabled()
  await expect(ask(page, 'text')).toBeEnabled()
  await expect(ask(page, 'intro')).toHaveText('Ask about anything in Module 4. Questions and answers are saved for the instructor to review. Recordings are not kept.')
})

test('microphone refused: mic disabled, note shown, placeholder is the type-only text, typing works', async ({ page }) => {
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = () => Promise.reject(new DOMException('denied', 'NotAllowedError'))
  })
  await start(page)
  await openPanel(page)
  await expect(ask(page, 'mic')).toBeDisabled()
  await expect(host(page).locator('[data-ask="msg"][data-role="note"]')).toHaveText('The microphone is blocked for this site. You can still type your question.')
  await expect(ask(page, 'text')).toHaveAttribute('placeholder', 'Type your question')
  await typeQuestion(page, 'Typing works?')
  await expect(host(page).locator('[data-ask="msg"][data-role="assistant"]')).toContainText('Because of dependencies.')
})

test('assessment slide: button hidden; an open panel closes; chat is kept on return', async ({ page }) => {
  await start(page)
  await openPanel(page)
  await typeQuestion(page, 'Keep me')
  await waitAnswered(page)
  await page.click('#next')
  await expect(page.locator('#t')).toHaveText('Two')
  await page.click('#next')
  await expect(page.locator('#t')).toHaveText('Assessment')
  await expect(ask(page, 'panel')).toBeHidden()
  await expect(ask(page, 'open')).toBeHidden()
  await page.click('#prev')
  await expect(page.locator('#t')).toHaveText('Two')
  await expect(ask(page, 'open')).toBeVisible()
  await ask(page, 'open').click()
  await expect(host(page).locator('[data-ask="msg"]')).toHaveCount(2)
  await expect(host(page).locator('[data-ask="msg"][data-role="learner"]')).toContainText('Keep me')
})

test('closing while recording releases the mic', async ({ page }) => {
  const rec = await start(page)
  await openPanel(page)
  await pressMic(page)
  await expect(ask(page, 'status')).toContainText('Listening')
  await page.waitForTimeout(500)
  await ask(page, 'close').dispatchEvent('click')
  await expect(ask(page, 'panel')).toBeHidden()
  await expect.poll(() => allStreamsEnded(page)).toBe(true)
  await page.mouse.up()
  await page.waitForTimeout(300)
  expect(rec.transcribe.length).toBe(0)
})

test('quick tap leaves no microphone on', async ({ page }) => {
  await start(page)
  await openPanel(page)
  await holdMic(page, 100)
  await page.waitForTimeout(500)
  await expect.poll(() => allStreamsEnded(page)).toBe(true)
})

test('answer arrives after the slide changed: it still lands in the chat', async ({ page }) => {
  await start(page, { answerDelay: 1000 })
  await openPanel(page)
  await typeQuestion(page, 'Slow one')
  await page.click('#next')
  await expect(page.locator('#t')).toHaveText('Two')
  await expect(host(page).locator('[data-ask="msg"][data-role="assistant"]')).toContainText('Because of dependencies.')
})

test('out-of-scope answer shows no chips', async ({ page }) => {
  await start(page, { answer: { id: 'a2', in_scope: false, answer: 'That is outside this module.', citations: [{ slide_id: 's2', number: 2, title: 'Two' }] } })
  await openPanel(page)
  await typeQuestion(page, 'Weather?')
  await expect(host(page).locator('[data-ask="msg"][data-role="assistant"]')).toContainText('That is outside this module.')
  await waitAnswered(page)
  await expect(ask(page, 'chip')).toHaveCount(0)
})

test('panel text is invisible to the page', async ({ page }) => {
  await start(page)
  await openPanel(page)
  await typeQuestion(page, 'Secret question text')
  await waitAnswered(page)
  const text = await page.evaluate(() => document.body.innerText)
  expect(text).not.toContain('Secret question text')
  expect(text).not.toContain('Because of dependencies.')
})

test('nothing is added to the page outside the host', async ({ page }) => {
  await invite(page)
  await mockApi(page)
  const snapshot = () =>
    page.evaluate(() => ({
      head: document.head.childElementCount,
      styles: document.querySelectorAll('style, link').length,
      body: [...document.body.children].filter((el) => el.tagName !== 'SCRIPT').map((el) => el.tagName + '#' + el.id),
    }))
  await page.goto(URL + '?ask=off')
  await expect(page.locator('#t')).toHaveText('One')
  const before = await snapshot()
  await page.goto(URL)
  await expect(ask(page, 'open')).toBeVisible()
  await openPanel(page)
  const after = await snapshot()
  expect(after.head).toBe(before.head)
  expect(after.styles).toBe(before.styles)
  expect(after.body).toEqual([...before.body, 'DIV#llm-ask-host'])
})

test('microphone fails after release: controls come back and typing works', async ({ page }) => {
  await page.addInitScript(() => {
    const md = navigator.mediaDevices
    const prev = md.getUserMedia
    let calls = 0
    md.getUserMedia = (c) => {
      calls += 1
      if (calls === 1) return prev.call(md, c)
      return new Promise((_, reject) => setTimeout(() => reject(new DOMException('denied', 'NotAllowedError')), 900))
    }
  })
  const rec = await start(page)
  await openPanel(page)
  await holdMic(page, 600)
  await expect(host(page).locator('[data-ask="msg"][data-role="note"]')).toHaveText('The microphone is blocked for this site. You can still type your question.')
  await expect(ask(page, 'status')).toBeHidden()
  await expect(ask(page, 'text')).toBeEnabled()
  await expect(ask(page, 'text')).toHaveAttribute('placeholder', 'Type your question')
  await expect(ask(page, 'mic')).toBeDisabled()
  await typeQuestion(page, 'Still works?')
  await expect(host(page).locator('[data-ask="msg"][data-role="assistant"]')).toContainText('Because of dependencies.')
  expect(rec.transcribe.length).toBe(0)
})

test('closing the panel stops the greeting', async ({ page }) => {
  await start(page)
  await openPanel(page)
  await expect.poll(() => ask(page, 'clip').evaluate((v) => !v.paused)).toBe(true)
  await ask(page, 'close').click()
  await expect(ask(page, 'panel')).toBeHidden()
  expect(await ask(page, 'clip').evaluate((v) => v.paused)).toBe(true)
})

const LOG_URL = 'http://localhost:8765/ask-instructor/log.html'
const LOG_ROWS = [
  {
    id: 'r2', ts: '2026-12-10T10:05:00Z', invite_name: 'Ana', module: 'part4', slide_id: 's5', stage: 2,
    source: 'typed', question: 'Second question?', answer: 'Second answer.', in_scope: true,
    citations: ['s13', 's2'],
    rating: 'up', error: null, ms_total: 1234,
    learner: 'learner-ana', leaked: true, retried: 1,
  },
  {
    id: 'r1', ts: '2026-12-10T10:00:00Z', invite_name: 'Ben', module: 'part3', slide_id: null, stage: null,
    source: 'spoken', question: 'First question?', answer: null, in_scope: null,
    citations: null, rating: null, error: 'failed', ms_total: null,
    learner: null, leaked: false, retried: 0,
  },
]

async function logInvite(page) {
  await page.addInitScript(() => {
    localStorage.llm_ask_invite = 'CODE'
  })
}

test('log page: owner sees rows in the order received', async ({ page }) => {
  await logInvite(page)
  const seen = []
  await page.route('**/api/ask/log**', async (route) => {
    seen.push(route.request().headers()['x-ask-invite'])
    await route.fulfill(json({ rows: LOG_ROWS }))
  })
  await page.goto(LOG_URL)
  const rows = page.locator('#rows tr')
  await expect(rows).toHaveCount(2)
  const first = await rows.nth(0).locator('td').allTextContents()
  expect(first[1]).toBe('Ana')
  expect(first[2]).toBe('part4')
  expect(first[3]).toBe('s5 · 2')
  expect(first[4]).toBe('typed')
  expect(first[5]).toBe('Second question?')
  expect(first[6]).toBe('Second answer.')
  expect(first[7]).toBe('yes')
  expect(first[9]).toBe('s13, s2')
  expect(first[13]).toBe('up')
  expect(first[15]).toBe('1.2')
  expect(first.slice(16)).toEqual(['learner-ana', 'yes', 'yes', '', '', '', '', ''])
  const second = await rows.nth(1).locator('td').allTextContents()
  expect(second[1]).toBe('Ben')
  expect(second[3]).toBe('—')
  expect(second[14]).toBe('failed')
  expect(second.slice(16)).toEqual(['', '', '', '', '', '', '', ''])
  expect(seen).toEqual(['CODE'])
})

test('log page: route columns, and rows from an older server show blanks', async ({ page }) => {
  await logInvite(page)
  const rows3 = [{ ...LOG_ROWS[0], basis: 'general', parts_used: ['part4', 'part3'], route_status: 'ok', budget: 'no_pick', shrinks: 1, ms_route: 312 }, LOG_ROWS[1]]
  await page.route('**/api/ask/log**', (route) => route.fulfill(json({ rows: rows3 })))
  await page.goto(LOG_URL)
  const rows = page.locator('#rows tr')
  await expect(rows).toHaveCount(2)
  const first = await rows.nth(0).locator('td').allTextContents()
  const second = await rows.nth(1).locator('td').allTextContents()
  expect(first[8]).toBe('general')
  expect(first.slice(10, 13)).toEqual(['part4, part3', 'ok · no_pick · shrinks 1', '0.3'])
  expect(second[8]).toBe('')
  expect(second.slice(10, 13)).toEqual(['', '', ''])
  expect(await page.locator('thead th').count()).toBe(24)
  for (const t of [...first, ...second]) { expect(t).not.toContain('NaN'); expect(t).not.toContain('undefined') }
})

test('log page: 403 shows the cannot-open text', async ({ page }) => {
  await logInvite(page)
  await page.route('**/api/ask/log**', (route) => route.fulfill(json({ error: 'forbidden' }, 403)))
  await page.goto(LOG_URL)
  await expect(page.locator('#msg')).toHaveText('This invite cannot open the log.')
  await expect(page.locator('#rows tr')).toHaveCount(0)
})

test('log page: no invite shows the no-invite text and makes no request', async ({ page }) => {
  const urls = []
  page.on('request', (r) => {
    if (r.url().includes('/api/')) urls.push(r.url())
  })
  await page.route('**/api/ask/log**', (route) => route.fulfill(json({ rows: [] })))
  await page.goto(LOG_URL)
  await expect(page.locator('#msg')).toHaveText('No invite in this browser.')
  await page.waitForTimeout(300)
  expect(urls).toEqual([])
})

test('log page: a question containing <script> is shown as text', async ({ page }) => {
  await logInvite(page)
  const evil = '<script>window.__pwned = 1</script>'
  await page.route('**/api/ask/log**', (route) =>
    route.fulfill(json({ rows: [{ ...LOG_ROWS[0], question: evil }] })))
  await page.goto(LOG_URL)
  await expect(page.locator('#rows tr')).toHaveCount(1)
  expect(await page.locator('#rows tr td').nth(5).textContent()).toBe(evil)
  await expect(page.locator('#rows script')).toHaveCount(0)
  expect(await page.evaluate(() => window.__pwned)).toBeUndefined()
})

test('log page: filters are sent as name and module', async ({ page }) => {
  await logInvite(page)
  const urls = []
  await page.route('**/api/ask/log**', async (route) => {
    urls.push(route.request().url())
    await route.fulfill(json({ rows: [] }))
  })
  await page.goto(LOG_URL)
  await expect.poll(() => urls.length).toBe(1)
  await page.locator('#f-name').fill('Ana')
  await page.locator('#f-module').fill('part4')
  await page.locator('#f-apply').click()
  await expect.poll(() => urls.length).toBe(2)
  expect(urls[1].endsWith('?name=Ana&module=part4')).toBe(true)
})

// ---- voice ----

const pcmBytes = (ms, rate = 24000) => Buffer.alloc(2 * Math.round((ms * rate) / 1000))

const audioSpy = () => {
  window.__starts = []
  window.__stops = 0
  const start = AudioBufferSourceNode.prototype.start
  const stop = AudioBufferSourceNode.prototype.stop
  AudioBufferSourceNode.prototype.start = function (when, ...rest) {
    window.__starts.push({ t: performance.now(), when })
    return start.call(this, when, ...rest)
  }
  AudioBufferSourceNode.prototype.stop = function (...a) {
    window.__stops += 1
    return stop.apply(this, a)
  }
}

const suspendedAudio = () => {
  const Base = window.AudioContext
  window.AudioContext = class extends Base {
    resume() { return Promise.resolve() }
    get state() { return 'suspended' }
  }
}

const gestureAudio = () => {
  // window.event is undefined for listeners inside a shadow tree, so the activation event is tracked by capture listeners on window.
  let gesture = null
  window.__resumeGestures = []
  for (const type of ['pointerdown', 'pointerup', 'keydown', 'keyup', 'click']) {
    window.addEventListener(type, () => {
      gesture = type
      setTimeout(() => { gesture = null }, 0)
    }, true)
  }
  const Base = window.AudioContext
  window.AudioContext = class extends Base {
    resume() {
      window.__resumeGestures.push(gesture)
      if (gesture) {
        this.__ok = true
        return super.resume()
      }
      return Promise.resolve()
    }
    get state() { return this.__ok ? super.state : 'suspended' }
  }
}

const VME = { ...ME, voice: true }
const VANS = { ...ANSWER, speech_id: 'f'.repeat(32) }
const S = (state, ms, done) => ({ state, samples: ms * 24, rate: 24000, audio_ms: ms, done })
const READY3 = S('ready', 3000, true)

test('voice: no button, toggle or voice field when me.voice is absent; no speech calls without speech_id', async ({ page }) => {
  const rec = await start(page); await openPanel(page); await expect(ask(page, 'autoplay')).toHaveCount(0)
  await typeQuestion(page, 'Why?'); await waitAnswered(page)
  expect(JSON.parse(rec.answer[0].postData()).voice).toBeUndefined()
  await expect(ask(page, 'listen')).toHaveCount(0); expect(rec.api.filter((u) => u.includes('/speech'))).toEqual([])
})

test('voice: voice:true sent only when me.voice; toggle shown and off by default; off shows nothing', async ({ page }) => {
  const rec = await start(page, { me: VME, answer: VANS, speech: [{ state: 'off', samples: 0, rate: null, audio_ms: 0, done: true }] })
  await openPanel(page); await expect(ask(page, 'intro')).toContainText("Answers can be played in an AI-generated version of the instructor's voice.")
  await expect(ask(page, 'autoplay')).not.toBeChecked()
  await typeQuestion(page, 'Why?'); await waitAnswered(page)
  expect(JSON.parse(rec.answer[0].postData()).voice).toBe(true); await page.waitForTimeout(700)
  await expect(ask(page, 'listen')).toHaveCount(0); await expect(ask(page, 'voice-label')).toHaveCount(0)
})

test('voice: a 20 s pending timeout shows nothing, even if speech is ready later', async ({ page }) => {
  await page.clock.install()
  const rec = await start(page, { me: VME, answer: VANS, speech: (k) => (k <= 45 ? S('pending', 0, false) : READY3), pcm: pcmBytes(3000) })
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await page.clock.runFor(21000); const polls = rec.status.length
  await page.clock.runFor(5000)
  expect(rec.status.length).toBe(polls); expect(polls).toBeLessThanOrEqual(42)
  await expect(ask(page, 'listen')).toHaveCount(0)
})

test('voice: Listen appears only after the reveal ends, with label and order', async ({ page }) => {
  const long = { ...VANS, answer: Array.from({ length: 30 }, (_, i) => 'w' + i).join(' ') }
  await start(page, { me: VME, answer: long, speech: [READY3], pcm: pcmBytes(3000) })
  await openPanel(page); await typeQuestion(page, 'Why?')
  await page.waitForTimeout(900); await expect(ask(page, 'listen')).toHaveCount(0)
  await waitAnswered(page); await expect(ask(page, 'listen')).toHaveText('Listen')
  await expect(ask(page, 'listen')).toHaveAttribute('aria-label', 'Listen to this answer in an AI-generated voice')
  const row = await host(page).locator('.aq-thumbs').last().evaluate((el) => [...el.children].map((c) => c.getAttribute('data-ask')))
  expect(row).toEqual(['listen', 'voice-label', 'up', 'down'])
  await expect(ask(page, 'voice-label')).toHaveText('AI-generated voice')
})

test('voice: no audio before the click (auto-start off); sound within 300 ms of the click; one p=1', async ({ page }) => {
  await page.addInitScript(audioSpy)
  await page.addInitScript(() => window.addEventListener('click', () => { window.__clickT = performance.now() }, true))
  const rec = await start(page, { me: VME, answer: VANS, speech: [READY3], pcm: pcmBytes(3000) })
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page); await expect(ask(page, 'listen')).toBeVisible()
  await expect.poll(() => rec.speech.filter((u) => u.includes('&from=0')).length).toBe(1)
  await page.waitForTimeout(600); expect(await page.evaluate(() => window.__starts.length)).toBe(0)
  await ask(page, 'listen').click()
  await expect.poll(() => page.evaluate(() => window.__starts.length)).toBe(1)
  expect(await page.evaluate(() => window.__starts[0].t - window.__clickT)).toBeLessThanOrEqual(300)
  await expect(ask(page, 'listen')).toHaveText('Stop')
  await expect.poll(() => rec.speech.filter((u) => u.includes('&p=')).length).toBe(1)
  expect(rec.speech.filter((u) => u.includes('&p='))[0].endsWith('&p=1')).toBe(true)
})

test('voice: audio arriving after the click is scheduled exactly at the end of the earlier audio', async ({ page }) => {
  await page.addInitScript(audioSpy)
  const rec = await start(page, { me: VME, answer: VANS, speech: (k, r) => (r.release ? S('ready', 4000, true) : S('ready', 2000, false)), pcm: pcmBytes(4000) })
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page); await ask(page, 'listen').click()
  await expect.poll(() => page.evaluate(() => window.__starts.length)).toBe(1)
  rec.release = true
  await expect.poll(() => page.evaluate(() => window.__starts.length)).toBe(2)
  const w = await page.evaluate(() => window.__starts.map((s) => s.when)); expect(w[1] - w[0]).toBeCloseTo(2.0, 3)
})

for (const how of ['stop', 'mic', 'close']) {
  test(`voice: ${how} stops playback`, async ({ page }) => {
    await page.addInitScript(audioSpy)
    await start(page, { me: VME, answer: VANS, speech: [S('ready', 5000, true)], pcm: pcmBytes(5000) })
    await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page); await ask(page, 'listen').click()
    await expect.poll(() => page.evaluate(() => window.__starts.length)).toBe(1)
    if (how === 'stop') await ask(page, 'listen').click()
    if (how === 'mic') { await pressMic(page); await page.mouse.up() }
    if (how === 'close') await ask(page, 'close').click()
    await expect.poll(() => page.evaluate(() => window.__stops)).toBeGreaterThanOrEqual(1)
    if (how !== 'close') await expect(ask(page, 'listen')).toHaveText('Listen')
  })
}

test('auto-start: the toggle persists across reloads', async ({ page }) => {
  await start(page, { me: VME }); await openPanel(page)
  await ask(page, 'autoplay').check(); expect(await page.evaluate(() => localStorage.getItem('askVoiceAutoplay'))).toBe('1')
  await page.reload(); await openPanel(page); await expect(ask(page, 'autoplay')).toBeChecked()
})

test('auto-start on: plays without a click within one poll of ready, sends p=2, shows Stop and label', async ({ page }) => {
  await page.addInitScript(audioSpy); await page.addInitScript(gestureAudio); await page.addInitScript(() => localStorage.setItem('askVoiceAutoplay', '1'))
  const rec = await start(page, { me: VME, answer: VANS, speech: (k) => (k <= 2 ? S('pending', 0, false) : READY3), pcm: pcmBytes(3000) })
  await openPanel(page); await typeQuestion(page, 'Why?')
  await expect.poll(() => page.evaluate(() => window.__starts.length)).toBe(1)
  expect(rec.status.filter((u) => !u.includes('&p=')).length).toBeLessThanOrEqual(4)   // ready came on poll 3
  await expect(ask(page, 'listen')).toHaveText('Stop'); await expect(ask(page, 'voice-label')).toHaveText('AI-generated voice')
  await expect.poll(() => rec.speech.filter((u) => u.includes('&p=')).length).toBe(1)
  expect(rec.speech.filter((u) => u.includes('&p='))[0].endsWith('&p=2')).toBe(true)
  await ask(page, 'listen').click(); await expect.poll(() => page.evaluate(() => window.__stops)).toBeGreaterThanOrEqual(1)
})

test('auto-start on: a spoken question auto-starts (priming runs in the mic handlers)', async ({ page }) => {
  await page.addInitScript(audioSpy); await page.addInitScript(gestureAudio); await page.addInitScript(() => localStorage.setItem('askVoiceAutoplay', '1'))
  const rec = await start(page, { me: VME, answer: VANS, speech: [READY3], pcm: pcmBytes(3000) })
  await openPanel(page); await holdMic(page, 700)
  await expect.poll(() => rec.transcribe.length).toBe(1)
  await expect.poll(() => page.evaluate(() => window.__starts.length)).toBe(1)
  await expect.poll(() => rec.speech.filter((u) => u.includes('&p=')).length).toBe(1)
  expect(rec.speech.filter((u) => u.includes('&p='))[0].endsWith('&p=2')).toBe(true)
})

test('auto-start on: an answer that becomes ready while the mic is recording is not auto-started; Listen is offered', async ({ page }) => {
  await page.addInitScript(audioSpy); await page.addInitScript(gestureAudio); await page.addInitScript(() => localStorage.setItem('askVoiceAutoplay', '1'))
  const rec = await start(page, { me: VME, answer: VANS, speech: (k, r) => (r.release ? READY3 : S('pending', 0, false)), pcm: pcmBytes(3000) })
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await pressMic(page); await expect(ask(page, 'status')).toContainText('Listening')
  rec.release = true
  await expect(ask(page, 'listen')).toHaveText('Listen'); await page.waitForTimeout(700)
  expect(await page.evaluate(() => window.__starts.length)).toBe(0); expect(rec.speech.filter((u) => u.includes('&p=')).length).toBe(0)
  await page.mouse.up()
})

test('voice: only the 5 most recent answers keep their Listen button and audio', async ({ page }) => {
  await start(page, { me: VME, answer: VANS, speech: [READY3], pcm: pcmBytes(3000) })
  await openPanel(page)
  for (let i = 1; i <= 6; i++) {
    await typeQuestion(page, 'Why ' + i + '?'); await waitAnswered(page, i); await expect(ask(page, 'listen')).toHaveCount(Math.min(i, 5))
  }
  const first = host(page).locator('.aq-thumbs').first()
  await expect(first.locator('[data-ask="listen"]')).toHaveCount(0); await expect(first.locator('[data-ask="voice-label"]')).toHaveCount(0)
})

test('auto-start on but the audio context stays suspended: Listen button, no autoplay, no p=2', async ({ page }) => {
  await page.addInitScript(audioSpy); await page.addInitScript(suspendedAudio); await page.addInitScript(() => localStorage.setItem('askVoiceAutoplay', '1'))
  const rec = await start(page, { me: VME, answer: VANS, speech: [READY3], pcm: pcmBytes(3000) })
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await expect(ask(page, 'listen')).toHaveText('Listen'); await page.waitForTimeout(700)
  expect(await page.evaluate(() => window.__starts.length)).toBe(0); expect(rec.speech.filter((u) => u.includes('&p=')).length).toBe(0)
})

test('log page: voice columns, played and auto markers, blanks for older rows', async ({ page }) => {
  await logInvite(page)
  const rows = [{ ...LOG_ROWS[0], spoken: 'Spoken words.', voice_status: 'ok', voice_played: 1, ms_first_chunk: 2140 },
                { ...LOG_ROWS[1], voice_status: 'check_names' }, { ...LOG_ROWS[0], voice_status: 'partial', voice_played: 2, ms_first_chunk: 1960 }]
  await page.route('**/api/ask/log**', (route) => route.fulfill(json({ rows })))
  await page.goto(LOG_URL)
  const cells = async (i) => (await page.locator('#rows tr').nth(i).locator('td').allTextContents()).slice(19, 22)
  expect(await cells(0)).toEqual(['Spoken words.', 'ok · played', '2.1']); expect(await cells(1)).toEqual(['', 'check_names', ''])
  expect(await cells(2)).toEqual(['', 'partial · auto', '2.0'])
  expect(await page.locator('thead th').count()).toBe(24)
})

test('log page: video columns, played/auto/fallback markers, zero and blanks', async ({ page }) => {
  await logInvite(page)
  const rows = [
    { ...LOG_ROWS[0], video_status: 'ok', video_played: 1, ms_first_frame: 4310 },
    { ...LOG_ROWS[1] },
    { ...LOG_ROWS[0], video_status: 'partial', video_played: 2, video_fallback: 'media_error', ms_first_frame: 3960 },
    { ...LOG_ROWS[0], video_status: 'slow_start', video_played: null, video_fallback: 'wait', ms_first_frame: null },
    { ...LOG_ROWS[0], video_status: 'ok', video_played: 3, ms_first_frame: 0 },
    { ...LOG_ROWS[0], video_status: null, video_played: 1, video_fallback: 'wait', ms_first_frame: null },
  ]
  await page.route('**/api/ask/log**', (route) => route.fulfill(json({ rows })))
  await page.goto(LOG_URL)
  await expect(page.locator('#rows tr')).toHaveCount(6)
  const all = []
  for (let i = 0; i < 6; i++) all.push(await page.locator('#rows tr').nth(i).locator('td').allTextContents())
  expect(all.map((c) => c.slice(22))).toEqual([
    ['ok · played', '4.3'], ['', ''], ['partial · auto · fb:media_error', '4.0'],
    ['slow_start · fb:wait', ''], ['ok', '0.0'], ['', ''],
  ])
  expect(await page.locator('thead th').count()).toBe(24)
  expect((await page.locator('thead th').allTextContents()).slice(22)).toEqual(['video', 'first video s'])
  for (const t of all.flat()) { expect(t).not.toContain('NaN'); expect(t).not.toContain('undefined'); expect(t).not.toContain('null') }
})

// ---- voice: fix round 1 ----

const pendingUntilRelease = (ready = READY3) => (k, r) => (r.release ? ready : S('pending', 0, false))
const pCount = (rec) => rec.speech.filter((u) => u.includes('&p=')).length
const startsOf = (page) => page.evaluate(() => window.__starts.length)
const autoOnInit = async (page) => {
  await page.addInitScript(audioSpy); await page.addInitScript(gestureAudio); await page.addInitScript(() => localStorage.setItem('askVoiceAutoplay', '1'))
}

test('auto-start on: an old answer does not auto-play after a new question is asked', async ({ page }) => {
  await autoOnInit(page)
  const rec = await start(page, { me: VME, answer: (n) => json(n === 1 ? VANS : ANSWER), answerDelay: (n) => (n === 2 ? 1500 : 0), speech: pendingUntilRelease(), pcm: pcmBytes(3000) })
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await typeQuestion(page, 'And?'); await expect(ask(page, 'status')).toContainText('Answering')
  rec.release = true
  await page.waitForTimeout(900)
  expect(await startsOf(page)).toBe(0); expect(pCount(rec)).toBe(0)
})

test('auto-start on: no audio when the panel is closed while the answer is awaited', async ({ page }) => {
  await autoOnInit(page)
  const rec = await start(page, { me: VME, answer: VANS, answerDelay: 1200, speech: [READY3], pcm: pcmBytes(3000) })
  await openPanel(page); await typeQuestion(page, 'Why?'); await expect(ask(page, 'status')).toContainText('Answering')
  await ask(page, 'close').click()
  await page.waitForTimeout(2500)
  expect(await startsOf(page)).toBe(0); expect(pCount(rec)).toBe(0)
})

test('voice: close mid-stream then reopen, Listen plays what is held and returns to Listen (no stuck dots)', async ({ page }) => {
  await page.addInitScript(audioSpy)
  await start(page, { me: VME, answer: VANS, speech: [S('ready', 2000, false)], pcm: pcmBytes(4000) })
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page); await expect(ask(page, 'listen')).toBeVisible()
  await page.waitForTimeout(700)
  await ask(page, 'close').click(); await openPanel(page)
  await ask(page, 'listen').click(); await expect(ask(page, 'listen')).toHaveText('Stop')
  await expect(ask(page, 'listen')).toHaveText('Listen', { timeout: 6000 })
  await expect(ask(page, 'listen').locator('.aq-dots')).toHaveCount(0)
})

test('auto-start off: a running context never auto-starts a later answer', async ({ page }) => {
  await page.addInitScript(audioSpy)
  const rec = await start(page, { me: VME, answer: VANS, speech: [READY3], pcm: pcmBytes(3000) })
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await ask(page, 'listen').click(); await expect.poll(() => startsOf(page)).toBe(1)
  await expect(ask(page, 'listen')).toHaveText('Listen', { timeout: 6000 })
  await typeQuestion(page, 'And?'); await waitAnswered(page, 2); await expect(ask(page, 'listen')).toHaveCount(2)
  await page.waitForTimeout(700)
  expect(await startsOf(page)).toBe(1); expect(pCount(rec)).toBe(1)
})

test('auto-start on: an answer ready while a spoken question is being transcribed is not auto-started', async ({ page }) => {
  await autoOnInit(page)
  const rec = await start(page, { me: VME, answer: (n) => json(n === 1 ? VANS : ANSWER), transcribeDelay: 1500, speech: pendingUntilRelease(), pcm: pcmBytes(3000) })
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await holdMic(page, 700)
  await expect.poll(() => rec.transcribe.length).toBe(1)
  rec.release = true
  await expect(ask(page, 'listen')).toHaveText('Listen'); await page.waitForTimeout(500)
  expect(await startsOf(page)).toBe(0); expect(pCount(rec)).toBe(0)
})

test('auto-start: mic keyup primes the context', async ({ page }) => {
  await page.addInitScript(audioSpy); await page.addInitScript(gestureAudio); await page.addInitScript(() => localStorage.setItem('askVoiceAutoplay', '1'))
  await start(page, { me: VME, answer: VANS, speech: [S('ready', 5000, true)], pcm: pcmBytes(5000) })
  await openPanel(page)
  await ask(page, 'mic').focus(); await page.keyboard.up('Space')
  expect(await page.evaluate(() => window.__resumeGestures)).toEqual(['keyup'])
})

test('auto-start: mic keydown primes the context and stops playback', async ({ page }) => {
  await page.addInitScript(audioSpy); await page.addInitScript(gestureAudio); await page.addInitScript(() => localStorage.setItem('askVoiceAutoplay', '1'))
  await start(page, { me: VME, answer: VANS, speech: [S('ready', 5000, true)], pcm: pcmBytes(5000) })
  await openPanel(page)
  await ask(page, 'mic').focus(); await page.keyboard.down('Space')
  expect(await page.evaluate(() => window.__resumeGestures)).toEqual(['keydown'])
  await page.keyboard.up('Space')
  await typeQuestion(page, 'Why?'); await expect.poll(() => startsOf(page)).toBe(1); await waitAnswered(page)
  await ask(page, 'mic').focus(); await page.keyboard.down('Space')
  await expect.poll(() => page.evaluate(() => window.__stops)).toBeGreaterThanOrEqual(1)
  await expect(ask(page, 'listen')).toHaveText('Listen'); await page.keyboard.up('Space')
})

test('auto-start: turning it off mid-answer cancels the pending auto-start; Listen is offered', async ({ page }) => {
  await autoOnInit(page)
  const rec = await start(page, { me: VME, answer: VANS, speech: pendingUntilRelease(), pcm: pcmBytes(3000) })
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await ask(page, 'autoplay').uncheck(); rec.release = true
  await expect(ask(page, 'listen')).toHaveText('Listen'); await page.waitForTimeout(700)
  expect(await startsOf(page)).toBe(0); expect(pCount(rec)).toBe(0)
})

test('auto-start: turning it on mid-answer does not auto-start an answer asked while it was off', async ({ page }) => {
  await page.addInitScript(audioSpy)
  const id1 = '1'.repeat(32)
  const rec = await start(page, {
    me: VME, pcm: pcmBytes(3000),
    answer: (n) => json({ ...ANSWER, speech_id: String(n).repeat(32) }),
    speech: (k, r) => (r.status[r.status.length - 1].includes('id=' + id1) || r.release ? READY3 : S('pending', 0, false)),
  })
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await ask(page, 'listen').click(); await expect.poll(() => startsOf(page)).toBe(1)
  await expect(ask(page, 'listen')).toHaveText('Listen', { timeout: 6000 })
  await typeQuestion(page, 'And?'); await waitAnswered(page, 2)
  await ask(page, 'autoplay').check(); rec.release = true
  await expect(ask(page, 'listen')).toHaveCount(2); await page.waitForTimeout(700)
  expect(await startsOf(page)).toBe(1); expect(pCount(rec)).toBe(1)
})

test('voice: a throwing voice row never leaves the widget busy', async ({ page }) => {
  await page.addInitScript(() => {
    const orig = Element.prototype.prepend
    Element.prototype.prepend = function (...nodes) {
      if (nodes.some((n) => n && n.className && String(n.className).includes('aq-listen'))) throw new Error('boom')
      return orig.apply(this, nodes)
    }
  })
  const long = { ...VANS, answer: Array.from({ length: 30 }, (_, i) => 'w' + i).join(' ') }
  await start(page, { me: VME, answer: long, speech: [READY3], pcm: pcmBytes(3000) })
  await openPanel(page); await typeQuestion(page, 'Why?')
  await waitAnswered(page)
  await expect(ask(page, 'listen')).toHaveCount(0)
})

test('auto-start on: never interrupts a Listen replay of an older answer', async ({ page }) => {
  await autoOnInit(page)
  const id1 = '1'.repeat(32)
  const rec = await start(page, {
    me: VME, pcm: pcmBytes(8000),
    answer: (n) => json({ ...ANSWER, speech_id: String(n).repeat(32) }),
    speech: (k, r) => (r.status[r.status.length - 1].includes('id=' + id1) || r.release ? S('ready', 8000, true) : S('pending', 0, false)),
  })
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await expect.poll(() => startsOf(page)).toBe(1)
  await typeQuestion(page, 'And?'); await waitAnswered(page, 2)
  await ask(page, 'listen').first().click(); await expect.poll(() => startsOf(page)).toBe(2)
  rec.release = true
  await expect(ask(page, 'listen').nth(1)).toHaveText('Listen'); await page.waitForTimeout(700)
  expect(await startsOf(page)).toBe(2); expect(pCount(rec)).toBe(1)
})

test('auto-start during the reveal: row order is text, chips, then Listen, label, thumbs', async ({ page }) => {
  await autoOnInit(page)
  const long = { ...VANS, answer: Array.from({ length: 30 }, (_, i) => 'w' + i).join(' ') }
  await start(page, { me: VME, answer: long, speech: [READY3], pcm: pcmBytes(3000) })
  await openPanel(page); await typeQuestion(page, 'Why?')
  await expect(ask(page, 'listen')).toHaveText('Stop')
  await waitAnswered(page)
  const ai = host(page).locator('[data-role="assistant"]').last()
  expect(await ai.evaluate((el) => [...el.children].map((c) => c.className))).toEqual(['aq-chips', 'aq-thumbs'])
  expect(await ai.locator('.aq-thumbs').evaluate((el) => [...el.children].map((c) => c.getAttribute('data-ask')))).toEqual(['listen', 'voice-label', 'up', 'down'])
})

// ---- video ----

const MSE_MIME = 'video/mp4; codecs="avc1.4D401F, mp4a.40.2"'

// Headless Chromium has no H.264, so the player runs against a fake MediaSource; real decoding is covered by T4, F3 and F9.
function fakeMse() {
  const MIME = 'video/mp4; codecs="avc1.4D401F, mp4a.40.2"'
  window.__appends = []
  window.__eos = false
  window.__plays = []
  window.__pauses = []
  window.__msUrls = []
  window.__revoked = []
  window.__blobUrls = []
  let n = 0
  const urls = new Map()
  class FakeBuffer extends EventTarget {
    constructor() {
      super()
      this.updating = false
    }
    appendBuffer(b) {
      if (this.updating) throw new DOMException('append while updating', 'InvalidStateError')
      this.updating = true
      window.__appends.push(b.byteLength)
      queueMicrotask(() => {
        this.updating = false
        this.dispatchEvent(new Event('updateend'))
      })
    }
  }
  class FakeMediaSource extends EventTarget {
    static isTypeSupported(t) {
      return t === MIME
    }
    constructor() {
      super()
      this.readyState = 'closed'
    }
    addSourceBuffer() {
      return new FakeBuffer()
    }
    endOfStream() {
      window.__eos = true
    }
  }
  window.MediaSource = FakeMediaSource
  delete window.ManagedMediaSource
  const create = URL.createObjectURL.bind(URL)
  const revoke = URL.revokeObjectURL.bind(URL)
  URL.createObjectURL = (obj) => {
    if (!(obj instanceof FakeMediaSource)) {
      const u = create(obj)
      window.__blobUrls.push(u)
      return u
    }
    n += 1
    const url = 'blob:fake-ms-' + n
    window.__appends = []
    window.__eos = false
    window.__msUrls.push(url)
    urls.set(url, obj)
    setTimeout(() => {
      obj.readyState = 'open'
      obj.dispatchEvent(new Event('sourceopen'))
    }, 0)
    return url
  }
  URL.revokeObjectURL = (url) => {
    window.__revoked.push(url)
    return revoke(url)
  }
  const proto = HTMLMediaElement.prototype
  const times = new WeakMap()
  const srcDesc = Object.getOwnPropertyDescriptor(proto, 'src')
  const fakeSrc = new WeakMap()
  proto.play = function () {
    window.__plays.push(this.dataset.ask)
    return Promise.resolve()
  }
  proto.pause = function () {
    window.__pauses.push(this.dataset.ask)
  }
  proto.load = function () {}
  Object.defineProperty(proto, 'currentTime', {
    configurable: true,
    get() { return times.get(this) || 0 },
    set(t) { times.set(this, t) },
  })
  Object.defineProperty(proto, 'buffered', {
    configurable: true,
    get() {
      const k = window.__appends.length
      return { length: k > 0 ? 1 : 0, start: () => 0, end: () => k - 1 }
    },
  })
  Object.defineProperty(proto, 'src', {
    configurable: true,
    get() { return fakeSrc.has(this) ? fakeSrc.get(this) : srcDesc.get.call(this) },
    set(v) {
      if (String(v).startsWith('blob:fake-ms-')) fakeSrc.set(this, v)
      else {
        fakeSrc.delete(this)
        srcDesc.set.call(this, v)
      }
    },
  })
  const realDuration = Object.getOwnPropertyDescriptor(proto, 'duration').get
  Object.defineProperty(proto, 'duration', {
    configurable: true,
    get() { return this.dataset.ask === 'face-intro' ? window.__introDur : realDuration.call(this) },
  })
  window.__introDur = 4
  window.__fire = (name, which = 'face-talk') => {
    const el = document.getElementById('llm-ask-host').shadowRoot.querySelector('[data-ask="' + which + '"]')
    el.dispatchEvent(new Event(name))
  }
}

// Orders play(), 'waiting', pause() and 'playing' on the talking video as Chrome does; add after fakeMse.
const strictTalk = () => {
  const P = HTMLMediaElement.prototype
  const { play, pause } = P
  let pending = []
  let paused = true
  let began = false
  const talk = () => document.getElementById('llm-ask-host').shadowRoot.querySelector('[data-ask="face-talk"]')
  const settle = () => {
    if (paused || began || !window.__appends.length) return
    began = true
    pending.splice(0).forEach((p) => p.ok())
    talk().dispatchEvent(new Event('playing'))
  }
  P.play = function () {
    if (this.dataset.ask !== 'face-talk') return play.call(this)
    window.__plays.push('face-talk')
    paused = false
    began = false
    if (this.src) setTimeout(() => this.dispatchEvent(new Event('waiting')), 0)
    setTimeout(settle, 20)
    return new Promise((ok, no) => pending.push({ ok, no }))
  }
  P.pause = function () {
    pause.call(this)
    if (this.dataset.ask !== 'face-talk') return
    paused = true
    pending.splice(0).forEach((p) => p.no(new DOMException('interrupted', 'AbortError')))
  }
}

function fakeNoMse() {
  delete window.MediaSource
  delete window.ManagedMediaSource
}

const bufSpy = () => {
  window.__bufs = []
  const start = AudioBufferSourceNode.prototype.start
  AudioBufferSourceNode.prototype.start = function (when, ...rest) {
    window.__bufs.push(this.buffer.length)
    return start.call(this, when, ...rest)
  }
}

const VID = { ...VME, video: true }
const VIDANS = { ...VANS, video: true }
const VS = (state, chunks, done) => ({ state, chunks, done })
const VREADY = VS('ready', 2, true)
const vpending = (ready = VREADY) => (k, r) => (r.release ? ready : VS('pending', 0, false))
const videoInit = async (page, extra) => {
  await page.addInitScript(fakeMse); await page.addInitScript(audioSpy)
  if (extra) await page.addInitScript(extra)
}
const vlist = (page, name) => page.evaluate((n) => window[n].slice(), name)
const talkCount = async (page) => (await vlist(page, '__plays')).filter((x) => x === 'face-talk').length
const talkOpacity = () => document.getElementById('llm-ask-host').shadowRoot.querySelector('[data-ask="face-talk"]').style.opacity
const setTalkTime = (t) => { document.getElementById('llm-ask-host').shadowRoot.querySelector('[data-ask="face-talk"]').currentTime = t }
const vOpts = (extra) => ({ me: VID, answer: VIDANS, speech: [READY3], pcm: pcmBytes(3000), video: [VREADY], ...extra })

test('video: no video field and no face when me.video is absent, or with fakeNoMse', async ({ page }) => {
  await page.addInitScript(fakeMse)
  const rec = await start(page, { me: VME, answer: VANS, speech: [READY3], pcm: pcmBytes(3000), video: [VREADY] })
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  expect(JSON.parse(rec.answer[0].postData()).video).toBeUndefined()
  await expect(ask(page, 'face')).toHaveCount(0); await expect(ask(page, 'listen')).toBeVisible()
  expect(rec.video).toEqual([])

  const p2 = await page.context().newPage()
  await p2.addInitScript(fakeNoMse)
  const rec2 = await start(p2, vOpts())
  await openPanel(p2); await typeQuestion(p2, 'Why?'); await waitAnswered(p2)
  expect(JSON.parse(rec2.answer[0].postData()).video).toBeUndefined()
  await expect(ask(p2, 'face')).toHaveCount(0); await expect(ask(p2, 'listen')).toBeVisible()
  expect(rec2.video).toEqual([])
})

test('video: idle fetched once per page; face above the text with the caption; intro sentence', async ({ page }) => {
  await videoInit(page)
  const rec = await start(page, vOpts())
  await openPanel(page)
  await expect(ask(page, 'intro')).toContainText("Answers can be played as an AI-generated video of the instructor's face and voice.")
  await expect.poll(() => rec.idle.length).toBe(1)
  await typeQuestion(page, 'Why?'); await waitAnswered(page)
  expect(JSON.parse(rec.answer[0].postData()).video).toBe(true)
  await expect(ask(page, 'face')).toHaveCount(1); await expect(ask(page, 'face')).toBeVisible()
  await expect(ask(page, 'face-label')).toHaveText('AI-generated video of the instructor')
  const ai = host(page).locator('[data-role="assistant"]').last()
  expect(await ai.evaluate((el) => el.firstElementChild.getAttribute('data-ask'))).toBe('face')
  expect(await ask(page, 'face-idle').evaluate((v) => [v.muted, v.loop, v.src.startsWith('blob:') && !v.src.includes('fake-ms')])).toEqual([true, true, true])
  expect(await ask(page, 'face-talk').evaluate((v) => v.disableRemotePlayback)).toBe(true)
  expect(await ask(page, 'face-talk').evaluate((v) => v.style.opacity)).toBe('0')
  await expect.poll(() => vlist(page, '__plays')).toContain('face-idle')
  await ask(page, 'close').click(); await openPanel(page)
  await typeQuestion(page, 'And?'); await waitAnswered(page, 2)
  expect(rec.idle.length).toBe(1)
})

test('video: no sound and no appends before the click with auto-start off', async ({ page }) => {
  await videoInit(page)
  const rec = await start(page, vOpts())
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page); await expect(ask(page, 'listen')).toBeVisible()
  await expect.poll(() => rec.vstatus.length).toBeGreaterThanOrEqual(1)
  await page.waitForTimeout(800)
  expect(await vlist(page, '__appends')).toEqual([]); expect(await startsOf(page)).toBe(0)
  expect(await vlist(page, '__plays')).not.toContain('face-talk'); expect(rec.vflags).toEqual([])
})

test('video: Listen while pending shows Stop with dots, appends start at ready, one p=1', async ({ page }) => {
  await videoInit(page)
  const rec = await start(page, vOpts({ video: vpending() }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await ask(page, 'listen').click()
  await expect(ask(page, 'listen')).toHaveText('Stop'); await expect(ask(page, 'listen').locator('.aq-dots')).toHaveCount(1)
  await expect.poll(() => vlist(page, '__plays')).toContain('face-talk')
  await page.waitForTimeout(700)
  expect(await vlist(page, '__appends')).toEqual([]); expect(rec.vflags).toEqual([])
  rec.release = true
  await expect.poll(() => vlist(page, '__appends')).toEqual([2000])
  await expect.poll(() => page.evaluate(() => window.__eos)).toBe(true)
  await expect(ask(page, 'listen').locator('.aq-dots')).toHaveCount(0); await expect(ask(page, 'listen')).toHaveText('Stop')
  await expect.poll(() => rec.vflags.length).toBe(1)
  expect(rec.vflags[0].endsWith('&p=1')).toBe(true)
  expect(await ask(page, 'face-talk').evaluate((v) => v.style.opacity)).toBe('1')
  expect(await ask(page, 'face-idle').evaluate((v) => v.style.opacity)).toBe('0')
  expect(await startsOf(page)).toBe(0)
})

test('video: the deadline 5.5 s after speech ready falls back to audio and sends fb=wait', async ({ page }) => {
  await videoInit(page)
  const rec = await start(page, vOpts({ video: vpending() }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await ask(page, 'listen').click(); await expect(ask(page, 'listen')).toHaveText('Stop')
  await page.waitForTimeout(3500)
  expect(await startsOf(page)).toBe(0); expect(rec.vflags).toEqual([])
  await expect.poll(() => startsOf(page), { timeout: 6000 }).toBe(1)
  await expect.poll(() => rec.vflags.length).toBe(1)
  expect(rec.vflags[0].endsWith('&fb=wait')).toBe(true)
  await expect(ask(page, 'listen')).toHaveText('Stop'); await expect(ask(page, 'face-label')).toBeVisible()
  expect(await vlist(page, '__appends')).toEqual([]); expect(await vlist(page, '__pauses')).toContain('face-idle')
  expect(rec.vflags.filter((u) => u.includes('&p=')).length).toBe(0)
})

test('video: an off status falls back; Listen then plays audio only', async ({ page }) => {
  await videoInit(page)
  const rec = await start(page, vOpts({ video: [VS('off', 0, true)] }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page); await expect(ask(page, 'listen')).toBeVisible()
  await expect(ask(page, 'face')).toBeVisible()
  await expect.poll(() => vlist(page, '__pauses')).toContain('face-idle')
  await ask(page, 'listen').click()
  await expect.poll(() => startsOf(page)).toBe(1)
  expect(await vlist(page, '__plays')).not.toContain('face-talk'); expect(await vlist(page, '__appends')).toEqual([])
  expect(rec.vflags).toEqual([])
})

test('video: a media error mid-play continues audio from the rounded position and sends fb=media_error', async ({ page }) => {
  await videoInit(page, bufSpy)
  const rec = await start(page, vOpts())
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await ask(page, 'listen').click()
  await expect.poll(() => vlist(page, '__appends')).toEqual([2000])
  expect(await startsOf(page)).toBe(0)
  await page.evaluate(setTalkTime, 1.37)
  await page.evaluate(() => window.__fire('error'))
  await expect.poll(() => startsOf(page)).toBe(1)
  expect(await page.evaluate(() => window.__bufs)).toEqual([72000 - 31200])
  await expect.poll(() => rec.vflags.length).toBe(2)
  expect(rec.vflags[0].endsWith('&p=1')).toBe(true); expect(rec.vflags[1].endsWith('&fb=media_error')).toBe(true)
  await expect(ask(page, 'listen')).toHaveText('Stop')
})

test('video: Stop returns to idle and sends nothing', async ({ page }) => {
  await videoInit(page)
  const rec = await start(page, vOpts({ video: vpending() }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await ask(page, 'listen').click(); await expect(ask(page, 'listen')).toHaveText('Stop')
  await ask(page, 'listen').click()
  await expect(ask(page, 'listen')).toHaveText('Listen'); await expect(ask(page, 'listen').locator('.aq-dots')).toHaveCount(0)
  expect(await vlist(page, '__pauses')).toContain('face-talk')
  await page.waitForTimeout(500)
  expect(rec.vflags).toEqual([]); expect(pCount(rec)).toBe(0); expect(await startsOf(page)).toBe(0)
  await expect(ask(page, 'face-label')).toBeVisible()
})

test('video: auto-start on plays at ready and sends p=2', async ({ page }) => {
  await page.addInitScript(fakeMse); await page.addInitScript(strictTalk)
  await autoOnInit(page)
  const rec = await start(page, vOpts({ video: vpending() }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await page.waitForTimeout(700)
  expect(await vlist(page, '__appends')).toEqual([])
  rec.release = true
  await expect.poll(() => vlist(page, '__appends')).toEqual([2000])
  await expect(ask(page, 'listen')).toHaveText('Stop')
  await expect.poll(() => rec.vflags.length).toBe(1)
  expect(rec.vflags[0].endsWith('&p=2')).toBe(true)
  expect(await talkCount(page)).toBe(2)
  expect(rec.vflags.length).toBe(1)
  expect(await startsOf(page)).toBe(0); expect(pCount(rec)).toBe(0)
})

test('video: a new answer moves the face; the older answer keeps an audio-only Listen', async ({ page }) => {
  await videoInit(page)
  const id1 = '1'.repeat(32)
  const rec = await start(page, {
    me: VID, pcm: pcmBytes(3000), speech: [READY3],
    answer: (n) => json({ ...ANSWER, video: true, speech_id: String(n).repeat(32) }),
    video: (k, r) => (r.vstatus[r.vstatus.length - 1].includes('id=' + id1) ? VS('pending', 0, false) : VREADY),
  })
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await typeQuestion(page, 'And?'); await waitAnswered(page, 2)
  await expect(ask(page, 'face')).toHaveCount(1)
  const bubbles = host(page).locator('[data-role="assistant"]')
  await expect(bubbles.last().locator('[data-ask="face"]')).toHaveCount(1)
  await expect(bubbles.first().locator('[data-ask="face"]')).toHaveCount(0)
  const polls = rec.video.filter((u) => u.includes('id=' + id1)).length
  await page.waitForTimeout(1200)
  expect(rec.video.filter((u) => u.includes('id=' + id1)).length).toBe(polls)
  const before = await talkCount(page)
  await ask(page, 'listen').first().click()
  await expect.poll(() => startsOf(page)).toBe(1)
  expect(await talkCount(page)).toBe(before); expect(await vlist(page, '__appends')).toEqual([])
})

test('video: reduced motion shows the idle loop paused at frame 0', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await videoInit(page)
  await start(page, vOpts())
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await expect(ask(page, 'face')).toBeVisible()
  await expect.poll(() => vlist(page, '__pauses')).toContain('face-idle')
  expect(await vlist(page, '__plays')).not.toContain('face-idle')
  expect(await ask(page, 'face-idle').evaluate((v) => v.currentTime)).toBe(0)
})

test('video: kill switch on recheck removes the face; v4 behaviour', async ({ page }) => {
  await page.clock.install()
  await videoInit(page)
  const rec = await start(page, vOpts({ me: (n) => json(n === 1 ? VID : { ...VID, video: false }) }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await expect(ask(page, 'face')).toBeVisible()
  await meTick(page, rec, 2); await meTick(page, rec, 3)
  await expect(ask(page, 'face')).toHaveCount(0)
  await typeQuestion(page, 'And?'); await waitAnswered(page, 2)
  expect(JSON.parse(rec.answer[1].postData()).video).toBeUndefined()
  await expect(ask(page, 'face')).toHaveCount(0)
  await ask(page, 'listen').last().click()
  await expect.poll(() => startsOf(page)).toBe(1)
  expect(await vlist(page, '__appends')).toEqual([])
})

test('video: idle fetch failure still asks for video; the face shows only while the answer plays', async ({ page }) => {
  await videoInit(page)
  const rec = await start(page, vOpts({ idle: 404 }))
  await openPanel(page)
  await expect.poll(() => rec.idle.length).toBe(1)
  await typeQuestion(page, 'Why?'); await waitAnswered(page)
  expect(JSON.parse(rec.answer[0].postData()).video).toBe(true)
  await expect(ask(page, 'face')).toBeHidden()
  await ask(page, 'listen').click()
  await expect(ask(page, 'face')).toBeVisible()
  await ask(page, 'listen').click()
  await expect(ask(page, 'face')).toBeHidden()
})

test('video: the caption is present whenever the face is visible', async ({ page }) => {
  await videoInit(page)
  const rec = await start(page, vOpts({ video: vpending() }))
  const shown = async () => { await expect(ask(page, 'face')).toBeVisible(); await expect(ask(page, 'face-label')).toBeVisible(); await expect(ask(page, 'face-label')).toHaveText('AI-generated video of the instructor') }
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await shown()
  await ask(page, 'listen').click(); await expect(ask(page, 'listen').locator('.aq-dots')).toHaveCount(1)
  await shown()
  rec.release = true
  await expect.poll(() => vlist(page, '__appends')).toEqual([2000])
  await expect(ask(page, 'listen').locator('.aq-dots')).toHaveCount(0)
  await shown()
  await page.evaluate(() => window.__fire('error'))
  await expect.poll(() => startsOf(page)).toBe(1)
  await shown()
})

test('video: replay after the end re-appends all parts into a new MediaSource', async ({ page }) => {
  await videoInit(page)
  const rec = await start(page, vOpts())
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await ask(page, 'listen').click()
  await expect.poll(() => vlist(page, '__appends')).toEqual([2000])
  await expect.poll(() => page.evaluate(() => window.__eos)).toBe(true)
  expect(await vlist(page, '__msUrls')).toEqual(['blob:fake-ms-1'])
  await page.evaluate(setTalkTime, 3)
  await page.evaluate(() => window.__fire('ended'))
  await expect(ask(page, 'listen')).toHaveText('Listen')
  expect(await startsOf(page)).toBe(0)
  await ask(page, 'listen').click()
  await expect.poll(() => vlist(page, '__msUrls')).toEqual(['blob:fake-ms-1', 'blob:fake-ms-2'])
  await expect.poll(() => vlist(page, '__appends')).toEqual([2000])
  await expect.poll(() => page.evaluate(() => window.__eos)).toBe(true)
  expect(await vlist(page, '__revoked')).toContain('blob:fake-ms-1')
  await expect(ask(page, 'listen')).toHaveText('Stop')
  expect(rec.vchunks.length).toBe(1); expect(rec.vflags.length).toBe(1); expect(await startsOf(page)).toBe(0)
})

// ---- video: review fixes ----

const rejectTalk = () => {
  const play = HTMLMediaElement.prototype.play
  HTMLMediaElement.prototype.play = function () {
    if (this.dataset.ask === 'face-talk') {
      window.__plays.push('face-talk')
      return Promise.reject(new DOMException('blocked', 'NotAllowedError'))
    }
    return play.call(this)
  }
}
const rejectTalkWhile = () => {
  window.__rejectTalk = true
  const play = HTMLMediaElement.prototype.play
  HTMLMediaElement.prototype.play = function () {
    if (this.dataset.ask === 'face-talk' && window.__rejectTalk) {
      window.__plays.push('face-talk')
      return Promise.reject(new DOMException('blocked', 'NotAllowedError'))
    }
    return play.call(this)
  }
}
const meSeq = (seq) => (n) => {
  if (n === 1) return json(VID)
  const s = seq[Math.min(n - 2, seq.length - 1)]
  if (s === 500) return json({}, 500)
  if (s === 'deny') return json({ allowed: false })
  if (s === 'off') return json({ ...VID, video: false, video_enabled: false })
  return json({ ...VID, video: s })
}
const meTick = async (page, rec, k) => {
  await page.clock.runFor(31000)
  await expect.poll(() => rec.me.length).toBe(k)
  await page.waitForTimeout(150)
}

test('video: auto on, video pending, speech ready, panel closed: no sound', async ({ page }) => {
  await page.addInitScript(fakeMse)
  await autoOnInit(page)
  const rec = await start(page, vOpts({ video: vpending() }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await expect.poll(() => rec.vstatus.length).toBeGreaterThanOrEqual(1)
  await expect(ask(page, 'listen')).toBeVisible()
  await ask(page, 'close').click()
  await page.waitForTimeout(900)
  expect(await startsOf(page)).toBe(0); expect(pCount(rec)).toBe(0)
})

test('video: Listen on an older answer stops the playing video; one sound only', async ({ page }) => {
  await videoInit(page)
  const id1 = '1'.repeat(32)
  await start(page, {
    me: VID, pcm: pcmBytes(3000), speech: [READY3],
    answer: (n) => json({ ...ANSWER, video: true, speech_id: String(n).repeat(32) }),
    video: (k, r) => (r.vstatus[r.vstatus.length - 1].includes('id=' + id1) ? VS('pending', 0, false) : VREADY),
  })
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await typeQuestion(page, 'And?'); await waitAnswered(page, 2)
  await ask(page, 'listen').last().click()
  await expect.poll(() => vlist(page, '__appends')).toEqual([2000])
  const paused = (await vlist(page, '__pauses')).filter((x) => x === 'face-talk').length
  await ask(page, 'listen').first().click()
  await expect.poll(() => startsOf(page)).toBe(1)
  expect((await vlist(page, '__pauses')).filter((x) => x === 'face-talk').length).toBeGreaterThan(paused)
  await expect(ask(page, 'listen').last()).toHaveText('Listen')
  await expect(ask(page, 'listen').first()).toHaveText('Stop')
})

test('video: kill during playing continues in audio at the right offset', async ({ page }) => {
  await page.clock.install()
  await videoInit(page, bufSpy)
  const rec = await start(page, vOpts({ me: meSeq([false]) }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await ask(page, 'listen').click()
  await expect.poll(() => vlist(page, '__appends')).toEqual([2000])
  await page.evaluate(setTalkTime, 1.37)
  await meTick(page, rec, 2)
  await expect(ask(page, 'face')).toBeVisible(); expect(await startsOf(page)).toBe(0)
  await meTick(page, rec, 3)
  await expect(ask(page, 'face')).toHaveCount(0)
  await expect.poll(() => startsOf(page)).toBe(1)
  expect(await page.evaluate(() => window.__bufs)).toEqual([72000 - 31200])
  await expect(ask(page, 'listen')).toHaveText('Stop')
})

test('video: one video:false reply does not kill; a true reply resets the count', async ({ page }) => {
  await page.clock.install()
  await videoInit(page)
  const rec = await start(page, vOpts({ me: meSeq([false, true, false, true]) }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  for (let k = 2; k <= 5; k++) { await meTick(page, rec, k); await expect(ask(page, 'face')).toBeVisible() }
})

test('video: a failed /me between two video:false replies neither counts nor resets', async ({ page }) => {
  await page.clock.install()
  await videoInit(page)
  const rec = await start(page, vOpts({ me: meSeq([false, 500, false]) }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await meTick(page, rec, 2); await expect(ask(page, 'face')).toBeVisible()
  await meTick(page, rec, 3); await expect(ask(page, 'face')).toBeVisible()
  await meTick(page, rec, 4)
  await expect(ask(page, 'face')).toHaveCount(0)
})

test('video: after the kill the intro no longer announces video', async ({ page }) => {
  await page.clock.install()
  await videoInit(page)
  const rec = await start(page, vOpts({ me: meSeq([false]) }))
  await openPanel(page)
  await expect(ask(page, 'intro')).toContainText('AI-generated video')
  await expect.poll(() => page.evaluate(() => window.__blobUrls.length)).toBe(1)
  await meTick(page, rec, 2); await meTick(page, rec, 3)
  await expect(ask(page, 'intro')).not.toContainText('AI-generated video')
  await expect(ask(page, 'intro')).toContainText('AI-generated version of the instructor')
})

test('video: no recheck polling without MSE support', async ({ page }) => {
  await page.clock.install()
  await page.addInitScript(fakeNoMse)
  const rec = await start(page, vOpts())
  await openPanel(page)
  await page.clock.runFor(95000)
  await page.waitForTimeout(200)
  expect(rec.me.length).toBe(1)
})

test('video: a partial end (ended before the audio length) continues in audio', async ({ page }) => {
  await videoInit(page, bufSpy)
  const rec = await start(page, vOpts())
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await ask(page, 'listen').click()
  await expect.poll(() => vlist(page, '__appends')).toEqual([2000])
  await page.evaluate(setTalkTime, 1)
  await page.evaluate(() => window.__fire('ended'))
  await expect.poll(() => startsOf(page)).toBe(1)
  expect(await page.evaluate(() => window.__bufs)).toEqual([72000 - 24000])
  await expect.poll(() => rec.vflags.length).toBe(2)
  expect(rec.vflags[1].endsWith('&fb=media_error')).toBe(true)
})

test('video: auto-play refused with NotAllowedError offers Listen and does not retry', async ({ page }) => {
  await page.addInitScript(fakeMse)
  await autoOnInit(page)
  await page.addInitScript(rejectTalk)
  const rec = await start(page, vOpts({ video: vpending() }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  rec.release = true
  await expect.poll(() => rec.vchunks.length).toBe(1)
  await expect(ask(page, 'listen')).toHaveText('Listen')
  const n = await talkCount(page)
  await page.waitForTimeout(1200)
  expect(await talkCount(page)).toBe(n); expect(await startsOf(page)).toBe(0)
})

test('video: waiting after everything is appended and done is a media error', async ({ page }) => {
  await videoInit(page, bufSpy)
  const rec = await start(page, vOpts())
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await ask(page, 'listen').click()
  await expect.poll(() => page.evaluate(() => window.__eos)).toBe(true)
  await page.evaluate(setTalkTime, 1.37)
  await page.evaluate(() => { window.__fire('playing'); window.__fire('waiting') })
  await expect.poll(() => startsOf(page)).toBe(1)
  await expect.poll(() => rec.vflags.length).toBe(2)
  expect(rec.vflags[1].endsWith('&fb=media_error')).toBe(true)
})

test('video: after waiting, playback resumes only at 1.0 s buffered or when done', async ({ page }) => {
  await videoInit(page)
  const rec = await start(page, vOpts({ video: (k, r) => (r.release ? VS('ready', 3, false) : VS('ready', 2, false)) }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await ask(page, 'listen').click()
  await expect.poll(() => vlist(page, '__appends')).toEqual([2000])
  await page.evaluate(() => { window.__fire('playing'); window.__fire('waiting') })
  await expect(ask(page, 'listen').locator('.aq-dots')).toHaveCount(1)
  expect(await vlist(page, '__pauses')).toContain('face-talk')
  const n = await talkCount(page)
  await page.waitForTimeout(1200)
  expect(await talkCount(page)).toBe(n); await expect(ask(page, 'listen').locator('.aq-dots')).toHaveCount(1)
  rec.release = true
  await expect.poll(() => vlist(page, '__appends')).toEqual([2000, 1000])
  await expect.poll(() => talkCount(page)).toBeGreaterThan(n)
  await expect(ask(page, 'listen').locator('.aq-dots')).toHaveCount(0)
})

// ---- video: review fixes, round 2 ----

const slowDeadline = () => {
  const st = window.setTimeout
  window.setTimeout = (fn, ms, ...rest) => st(fn, ms === 5500 ? 500000 : ms, ...rest)
}

test('video: kill during preparing continues in audio from sample 0', async ({ page }) => {
  await page.clock.install()
  await page.addInitScript(slowDeadline)
  await videoInit(page, bufSpy)
  const rec = await start(page, vOpts({ video: vpending(), me: meSeq([false]) }))
  await openPanel(page)
  await expect.poll(() => page.evaluate(() => window.__blobUrls.length)).toBe(1)
  await meTick(page, rec, 2)
  await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await ask(page, 'listen').click(); await expect(ask(page, 'listen').locator('.aq-dots')).toHaveCount(1)
  expect(await startsOf(page)).toBe(0)
  await meTick(page, rec, 3)
  await expect(ask(page, 'face')).toHaveCount(0)
  await expect.poll(() => startsOf(page)).toBe(1)
  expect(await page.evaluate(() => window.__bufs)).toEqual([72000])
  await expect(ask(page, 'listen')).toHaveText('Stop')
})

test('video: kill while idle starts no audio', async ({ page }) => {
  await page.clock.install()
  await videoInit(page)
  const rec = await start(page, vOpts({ me: meSeq([false]) }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await meTick(page, rec, 2); await meTick(page, rec, 3)
  await expect(ask(page, 'face')).toHaveCount(0)
  await page.waitForTimeout(700)
  expect(await startsOf(page)).toBe(0)
  await expect(ask(page, 'listen')).toHaveText('Listen')
})

test('video: auto on, Listen while pending then Stop: the deadline starts no audio', async ({ page }) => {
  await page.addInitScript(fakeMse)
  await autoOnInit(page)
  const rec = await start(page, vOpts({ video: vpending() }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await ask(page, 'listen').click(); await expect(ask(page, 'listen').locator('.aq-dots')).toHaveCount(1)
  await ask(page, 'listen').click(); await expect(ask(page, 'listen')).toHaveText('Listen')
  await expect.poll(() => rec.vflags.length, { timeout: 8000 }).toBe(1)
  expect(rec.vflags[0].endsWith('&fb=wait')).toBe(true)
  await page.waitForTimeout(500)
  expect(await startsOf(page)).toBe(0); expect(pCount(rec)).toBe(0)
})

test('video: a slow /me never overlaps the next recheck', async ({ page }) => {
  await page.clock.install()
  await videoInit(page)
  const rec = await start(page, vOpts({ me: meSeq([true]), meDelay: (n) => (n === 2 ? 4000 : 0) }))
  await openPanel(page)
  await expect.poll(() => rec.idle.length).toBe(1); await page.waitForTimeout(300)
  await page.clock.runFor(31000)
  await expect.poll(() => rec.me.length).toBe(2)
  await page.clock.runFor(31000)
  await page.waitForTimeout(300)
  expect(rec.me.length).toBe(2)
  await page.waitForTimeout(4200)
  await page.clock.runFor(31000)
  await expect.poll(() => rec.me.length).toBe(3)
})

test('video: the recheck is skipped while the tab is hidden and resumes when it is visible', async ({ page }) => {
  await page.clock.install()
  await videoInit(page, () => {
    window.__hidden = false
    Object.defineProperty(document, 'hidden', { get: () => window.__hidden })
    Object.defineProperty(document, 'visibilityState', { get: () => (window.__hidden ? 'hidden' : 'visible') })
  })
  const rec = await start(page, vOpts({ me: meSeq([true]) }))
  await openPanel(page)
  await expect.poll(() => rec.idle.length).toBe(1); await page.waitForTimeout(300)
  await page.evaluate(() => { window.__hidden = true; document.dispatchEvent(new Event('visibilitychange')) })
  await page.clock.runFor(95000)
  await page.waitForTimeout(300)
  expect(rec.me.length).toBe(1)
  await page.evaluate(() => { window.__hidden = false; document.dispatchEvent(new Event('visibilitychange')) })
  await expect.poll(() => rec.me.length).toBe(2)
})

// ---- video: follow-up wave (I1) ----

test('video: an allowed:false /me reply (relay fallback) neither counts nor resets', async ({ page }) => {
  await page.clock.install(); await videoInit(page)
  const rec = await start(page, vOpts({ me: meSeq([false, 'deny', 'deny', false]) }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  for (let k = 2; k <= 4; k++) { await meTick(page, rec, k); await expect(ask(page, 'face')).toBeVisible() }
  await meTick(page, rec, 5)
  await expect(ask(page, 'face')).toHaveCount(0)
})

test('video: video_enabled false kills at the first reply and stops the recheck', async ({ page }) => {
  await page.clock.install(); await videoInit(page)
  const rec = await start(page, vOpts({ me: meSeq(['off']) }))
  await openPanel(page)
  await expect(ask(page, 'intro')).toContainText('AI-generated video')
  await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await expect(ask(page, 'face')).toBeVisible()
  await meTick(page, rec, 2)
  await expect(ask(page, 'face')).toHaveCount(0)
  await page.clock.runFor(95000); await page.waitForTimeout(300)
  expect(rec.me.length).toBe(2)
})

test('video: after a health kill, a video:true reply re-fetches the idle loop and re-arms video', async ({ page }) => {
  await page.clock.install(); await videoInit(page)
  const rec = await start(page, vOpts({ me: meSeq([false, false, true]) }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await expect(ask(page, 'face')).toBeVisible()
  const first = await ask(page, 'face-idle').evaluate((v) => v.src)
  await meTick(page, rec, 2); await meTick(page, rec, 3)
  await expect(ask(page, 'face')).toHaveCount(0)
  expect(await vlist(page, '__revoked')).toContain(first)
  await meTick(page, rec, 4)
  await expect.poll(() => rec.idle.length).toBe(2)
  await typeQuestion(page, 'And?'); await waitAnswered(page, 2)
  expect(JSON.parse(rec.answer[1].postData()).video).toBe(true)
  await expect(ask(page, 'face')).toHaveCount(1)
  const second = await ask(page, 'face-idle').evaluate((v) => v.src)
  expect(second).not.toBe(first)
  expect(second.startsWith('blob:')).toBe(true)
  expect(await vlist(page, '__revoked')).not.toContain(second)
})

test('video: unhealthy at page load, video arrives when a recheck reports it healthy', async ({ page }) => {
  await page.clock.install(); await videoInit(page)
  const rec = await start(page, vOpts({ me: (n) => json(n === 1 ? { ...VID, video: false, video_enabled: true } : { ...VID, video_enabled: true }) }))
  await openPanel(page)
  await expect(ask(page, 'intro')).toContainText('AI-generated version of the instructor')
  expect(rec.idle.length).toBe(0)
  await meTick(page, rec, 2)
  await expect.poll(() => rec.idle.length).toBe(1)
  await expect(ask(page, 'intro')).toContainText('AI-generated video')
  await typeQuestion(page, 'Why?'); await waitAnswered(page)
  expect(JSON.parse(rec.answer[0].postData()).video).toBe(true)
  await expect(ask(page, 'face')).toBeVisible()
})

test('video: a failed idle fetch is retried by the next healthy recheck', async ({ page }) => {
  await page.clock.install(); await videoInit(page)
  const rec = await start(page, vOpts({ me: meSeq([true]), idle: (n) => (n === 1 ? 404 : undefined) }))
  await openPanel(page)
  await expect.poll(() => rec.idle.length).toBe(1)
  await page.waitForTimeout(300)
  await meTick(page, rec, 2)
  await expect.poll(() => rec.idle.length).toBe(2)
  await typeQuestion(page, 'Why?'); await waitAnswered(page)
  expect(JSON.parse(rec.answer[0].postData()).video).toBe(true)
  await expect(ask(page, 'face')).toBeVisible()
})

// ---- video: follow-up wave (T20) ----

test('video: refused auto-play sends no p=2; a later Listen sends p=1', async ({ page }) => {
  await page.addInitScript(fakeMse)
  await autoOnInit(page)
  await page.addInitScript(rejectTalkWhile)
  const rec = await start(page, vOpts({ video: vpending() }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  rec.release = true
  await expect.poll(() => rec.vchunks.length).toBe(1)
  await expect(ask(page, 'listen')).toHaveText('Listen')
  await page.waitForTimeout(500)
  expect(rec.vflags).toEqual([])
  await page.evaluate(() => { window.__rejectTalk = false })
  await ask(page, 'listen').click()
  await expect.poll(() => rec.vflags.length).toBe(1)
  expect(rec.vflags[0].endsWith('&p=1')).toBe(true)
})

test('video: an early end after the panel closed mid-stream continues in audio without fb=media_error', async ({ page }) => {
  await videoInit(page, bufSpy)
  const rec = await start(page, vOpts({ video: () => VS('ready', 2, false) }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await expect.poll(() => rec.vchunks.length).toBe(1)
  await ask(page, 'close').click()
  await openPanel(page)
  await ask(page, 'listen').click()
  await expect.poll(() => page.evaluate(() => window.__eos)).toBe(true)
  await page.evaluate(setTalkTime, 1)
  await page.evaluate(() => window.__fire('ended'))
  await expect.poll(() => startsOf(page)).toBe(1)
  expect(await page.evaluate(() => window.__bufs)).toEqual([72000 - 24000])
  await page.waitForTimeout(300)
  expect(rec.vflags.length).toBe(1)
  expect(rec.vflags[0].endsWith('&p=1')).toBe(true)
})

test('video: voice off at page load never re-arms video', async ({ page }) => {
  await page.clock.install(); await videoInit(page)
  const rec = await start(page, vOpts({ me: (n) => json(n === 1 ? { ...VME, voice: false, video: false, video_enabled: true } : { ...VME, voice: false, video: true, video_enabled: true }) }))
  await openPanel(page)
  await page.clock.runFor(31000); await page.clock.runFor(95000); await page.waitForTimeout(300)
  expect(rec.idle.length).toBe(0)
  await expect(ask(page, 'intro')).not.toContainText('AI-generated video')
  expect(rec.me.length).toBe(1)
  await typeQuestion(page, 'Why?'); await waitAnswered(page)
  expect(JSON.parse(rec.answer[0].postData()).video).not.toBe(true)
})

// ---- video: play log and start ----

for (const [how, video] of [['auto', VREADY], ['click', VREADY]]) {
  test(`video: a complete video starts once and is not a media error (${how})`, async ({ page }) => {
    await page.addInitScript(fakeMse); await page.addInitScript(strictTalk)
    if (how === 'auto') await autoOnInit(page)
    else await page.addInitScript(audioSpy)
    const rec = await start(page, vOpts({ video: [video] }))
    await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
    if (how === 'click') await ask(page, 'listen').click()
    await expect.poll(() => rec.vflags.length).toBe(1)
    await page.waitForTimeout(500)
    expect(rec.vflags.length).toBe(1)
    expect(rec.vflags[0].endsWith(how === 'auto' ? '&p=2' : '&p=1')).toBe(true)
    expect(await startsOf(page)).toBe(0)
  })
}

// ---- video: silent face at send, fast first question ----

const assistant = (page) => host(page).locator('[data-role="assistant"]').last()

test('face at send: above the dots while waiting; stays for a video answer', async ({ page }) => {
  await videoInit(page)
  const rec = await start(page, vOpts({ answerDelay: 1200 }))
  await openPanel(page); await expect.poll(() => vlist(page, '__blobUrls').then((l) => l.length)).toBe(1)
  await typeQuestion(page, 'Why?')
  await expect(ask(page, 'face')).toBeVisible()
  expect(rec.vstatus).toEqual([])
  expect(await assistant(page).evaluate((el) => [...el.children].map((c) => c.className))).toEqual(['aq-face', 'aq-dots'])
  const width = () => ask(page, 'face').evaluate((el) => el.getBoundingClientRect().width)
  const before = await width()
  await waitAnswered(page)
  await expect(ask(page, 'face')).toBeVisible()
  expect(await width()).toBe(before) // the face must not grow when the text arrives
  await expect(assistant(page).locator('.aq-dots')).toHaveCount(0)
})

for (const [name, answer] of [['no video', () => json(VANS)], ['an error', () => json({ error: 'failed' }, 502)]]) {
  test(`face at send: removed when the reply has ${name}`, async ({ page }) => {
    await videoInit(page)
    await start(page, vOpts({ answer, answerDelay: 700 }))
    await openPanel(page); await expect.poll(() => vlist(page, '__blobUrls').then((l) => l.length)).toBe(1)
    await typeQuestion(page, 'Why?')
    await expect(ask(page, 'face')).toBeVisible()
    await expect(ask(page, 'text')).toBeEnabled()
    await expect(ask(page, 'face')).toHaveCount(0)
  })
}

test('face at send: a second question moves the one face to the new bubble at once', async ({ page }) => {
  await videoInit(page)
  await start(page, vOpts({ answerDelay: (n) => (n === 2 ? 1000 : 0) }))
  await openPanel(page); await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await typeQuestion(page, 'And?')
  await expect(assistant(page).locator('.aq-dots')).toHaveCount(1)
  expect(await assistant(page).evaluate((el) => [...el.children].map((c) => c.className))).toEqual(['aq-face', 'aq-dots'])
  await expect(ask(page, 'face')).toHaveCount(1)
})

test('fast first question: asked before the idle loop loads, it still gets video; the face appears with the loop', async ({ page }) => {
  await videoInit(page)
  const rec = await start(page, vOpts({ idleDelay: 1500, video: vpending() }))
  await openPanel(page); await typeQuestion(page, 'Why?')
  await expect(ask(page, 'face')).toBeHidden()
  await expect.poll(() => rec.answer.length).toBe(1)
  expect(JSON.parse(rec.answer[0].postData()).video).toBe(true)
  await expect(ask(page, 'face')).toBeVisible()
  await expect.poll(() => vlist(page, '__plays')).toContain('face-idle')
})

// ---- video: spoken intro ----

const IVID = { ...VID, intros: 6 }
const opacity = (page, name) => ask(page, name).evaluate((el) => el.style.opacity)
const fire = (page, name) => page.evaluate((n) => window.__fire(n, 'face-intro'), name)
const introInit = async (page, extra) => {
  await page.addInitScript(fakeMse); await autoOnInit(page)
  if (extra) await page.addInitScript(extra)
}
const iOpts = (extra) => vOpts({ me: IVID, video: vpending(), ...extra })
// Opens the panel with one clip loaded, asks, and waits until the intro shows.
const intoIntro = async (page, o) => {
  const rec = await start(page, iOpts(o))
  await openPanel(page)
  await expect.poll(() => vlist(page, '__blobUrls').then((l) => l.length)).toBe(2)
  await typeQuestion(page, 'Why?')
  await expect.poll(() => opacity(page, 'face-intro')).toBe('1')
  return rec
}

test('intro: one clip is fetched ahead only while auto-play is on', async ({ page }) => {
  await videoInit(page)
  const rec = await start(page, iOpts())
  await openPanel(page); await expect.poll(() => rec.idle.length).toBe(1); await page.waitForTimeout(400)
  expect(rec.intros).toEqual([])
  await ask(page, 'autoplay').check()
  await expect.poll(() => rec.intros.length).toBe(1)
  await page.waitForTimeout(400); expect(rec.intros.length).toBe(1)
})

test('intro: plays with Stop and the caption, the answer waits for its end, then plays and logs p=2', async ({ page }) => {
  await introInit(page)
  const rec = await intoIntro(page)
  expect(await opacity(page, 'face-idle')).toBe('0')
  await expect(ask(page, 'listen')).toHaveText('Stop'); await expect(ask(page, 'face-label')).toBeVisible()
  rec.release = true
  await expect.poll(() => rec.vchunks.length).toBe(1); await page.waitForTimeout(300)
  expect(await vlist(page, '__appends')).toEqual([]); expect(await opacity(page, 'face-intro')).toBe('1')
  await fire(page, 'ended')
  await expect.poll(() => vlist(page, '__appends')).toEqual([2000])
  expect(await opacity(page, 'face-intro')).toBe('0'); expect(await opacity(page, 'face-talk')).toBe('1')
  await expect(ask(page, 'listen')).toHaveText('Stop')
  await expect.poll(() => rec.vflags.length).toBe(1); expect(rec.vflags[0].endsWith('&p=2')).toBe(true)
  await expect.poll(() => rec.intros.length).toBe(2); expect(rec.intros[1]).not.toBe(rec.intros[0])
})

test('intro: ends before the video is ready: the silent face shows, then the answer starts', async ({ page }) => {
  await introInit(page)
  const rec = await intoIntro(page)
  await fire(page, 'ended')
  expect(await opacity(page, 'face-idle')).toBe('1'); expect(await opacity(page, 'face-intro')).toBe('0')
  rec.release = true
  await expect.poll(() => vlist(page, '__appends')).toEqual([2000])
})

test('intro: a 3 s clip starts about 1 s after the reply', async ({ page }) => {
  await introInit(page, () => { window.__introDur = 3 })
  const rec = await start(page, iOpts())
  await openPanel(page); await expect.poll(() => vlist(page, '__blobUrls').then((l) => l.length)).toBe(2)
  await typeQuestion(page, 'Why?')
  await expect.poll(() => rec.vstatus.length).toBeGreaterThan(0)   // the reply has arrived
  const t0 = Date.now()
  await page.waitForTimeout(600); expect(await opacity(page, 'face-intro')).toBe('0')
  await expect.poll(() => opacity(page, 'face-intro'), { intervals: [50] }).toBe('1')
  expect(Date.now() - t0).toBeGreaterThan(800); expect(Date.now() - t0).toBeLessThan(1700)
})

test('intro: a video ready before the clip starts skips the clip and keeps it for next time', async ({ page }) => {
  await introInit(page, () => { window.__introDur = 1 })
  const rec = await start(page, iOpts({ video: [VREADY] }))
  await openPanel(page); await expect.poll(() => vlist(page, '__blobUrls').then((l) => l.length)).toBe(2)
  await typeQuestion(page, 'Why?')
  await expect.poll(() => vlist(page, '__appends')).toEqual([2000])
  await page.waitForTimeout(3500)
  expect(await opacity(page, 'face-intro')).toBe('0'); expect(await opacity(page, 'face-talk')).toBe('1')
  expect(rec.intros.length).toBe(1)
  expect(await page.evaluate(() => JSON.parse(localStorage.askIntroQueue).left.length)).toBe(6)
})

test('intro: video off during the clip: the audio answer waits for its end', async ({ page }) => {
  await introInit(page)
  const rec = await intoIntro(page, { video: vpending(VS('off', 0, true)) })
  rec.release = true
  const n = rec.vstatus.length
  await expect.poll(() => rec.vstatus.length).toBeGreaterThan(n); await page.waitForTimeout(400)
  expect(await startsOf(page)).toBe(0); await expect(ask(page, 'listen')).toHaveText('Stop')
  expect(await opacity(page, 'face-intro')).toBe('1')
  await fire(page, 'ended')
  await expect.poll(() => startsOf(page)).toBe(1); await expect(ask(page, 'listen')).toHaveText('Stop')
})

test('intro: the voice fails during the clip: it finishes, then no Listen button', async ({ page }) => {
  await introInit(page)
  const rec = await intoIntro(page, { speech: pendingUntilRelease(S('off', 0, true)), video: vpending(VS('off', 0, true)) })
  rec.release = true
  await waitAnswered(page); await page.waitForTimeout(700)
  expect(await opacity(page, 'face-intro')).toBe('1'); await expect(ask(page, 'listen')).toHaveText('Stop')
  await fire(page, 'ended')
  await expect(ask(page, 'listen')).toHaveCount(0); await expect(ask(page, 'voice-label')).toHaveCount(0)
  await page.waitForTimeout(500); expect(await startsOf(page)).toBe(0)
})

for (const off of [false, true]) {
  test(`intro: Stop before the speech is ready also cancels the answer (${off ? 'video off' : 'video ready'} later)`, async ({ page }) => {
    await introInit(page)
    const rec = await intoIntro(page, { speech: pendingUntilRelease(), video: vpending(off ? VS('off', 0, true) : VREADY) })
    await ask(page, 'listen').click()
    expect(await opacity(page, 'face-intro')).toBe('0'); expect((await vlist(page, '__pauses')).at(-1)).not.toBe('face-idle')
    await expect(ask(page, 'listen')).toHaveCount(0)
    rec.release = true
    await waitAnswered(page)
    await expect(ask(page, 'listen')).toHaveText('Listen')
    await page.waitForTimeout(800)
    expect(await startsOf(page)).toBe(0); expect(await vlist(page, '__appends')).toEqual([])
  })
}

for (const how of ['mic', 'question', 'close', 'quiz', 'older answer']) {
  test(`intro: ${how} stops it at once and the answer does not start`, async ({ page }) => {
    await introInit(page, () => { window.__introDur = 60 })
    const rec = await start(page, iOpts({ answer: (n) => json({ ...(n === 1 ? VANS : VIDANS), speech_id: String(n).repeat(32) }), speech: how === 'question' ? (k, r) => (r.status.at(-1).includes('1'.repeat(32)) || r.release ? READY3 : S('pending', 0, false)) : [READY3] }))
    await openPanel(page); await expect.poll(() => vlist(page, '__blobUrls').then((l) => l.length)).toBe(2)
    await typeQuestion(page, 'First?'); await waitAnswered(page)
    await ask(page, 'listen').click(); await expect(ask(page, 'listen')).toHaveText('Listen')
    await typeQuestion(page, 'Why?'); await expect.poll(() => opacity(page, 'face-intro')).toBe('1')
    await waitAnswered(page, 2)
    const n = await startsOf(page)
    if (how === 'question') {
      // the interrupted answer is '2', the new one '3': only the interrupted one is ever released
      await page.route(/\/api\/ask\/speech\?id=/, (route) => (route.request().url().includes('3'.repeat(32)) ? route.fulfill(json(S('pending', 0, false))) : route.fallback()))
      await page.route(/\/api\/ask\/video\?id=/, (route) => (route.request().url().includes('3'.repeat(32)) ? route.fulfill(json(VS('pending', 0, false))) : route.fallback()))
    }
    if (how === 'mic') { await pressMic(page); await page.mouse.up() }
    if (how === 'question') await typeQuestion(page, 'Next?')
    if (how === 'close') await ask(page, 'close').click()
    if (how === 'quiz') await page.evaluate(() => window.dispatchEvent(new CustomEvent('llm:slide-change', { detail: { id: 's18' } })))
    if (how === 'older answer') await ask(page, 'listen').first().click()
    expect((await vlist(page, '__pauses')).includes('face-intro')).toBe(true)
    if (how !== 'question') expect(await opacity(page, 'face-intro')).toBe('0')
    if (how === 'question') await expect.poll(() => rec.answer.length).toBe(3)
    rec.release = true
    await page.waitForTimeout(900)
    expect(await vlist(page, '__appends')).toEqual([])
    expect(await startsOf(page)).toBe(how === 'older answer' ? n + 1 : n)
  })
}

test('intro: the kill switch stops it at once', async ({ page }) => {
  await page.clock.install()
  await introInit(page, () => { window.__introDur = 60 })
  const rec = await start(page, iOpts({ me: (n) => json(n === 1 ? IVID : { ...IVID, video: false, video_enabled: false, intros: 0 }) }))
  await openPanel(page); await expect.poll(() => vlist(page, '__blobUrls').then((l) => l.length)).toBe(2)
  await typeQuestion(page, 'Why?'); await expect.poll(() => opacity(page, 'face-intro')).toBe('1')
  await waitAnswered(page)
  await meTick(page, rec, 2)
  await expect(ask(page, 'face')).toHaveCount(0); await expect(ask(page, 'listen')).toHaveText('Stop')
  expect(await startsOf(page)).toBe(1); expect(rec.intros.length).toBe(1)
})

test('intro: Stop, then video is switched off before the speech is ready: nothing plays', async ({ page }) => {
  await page.clock.install()
  await introInit(page, () => { window.__introDur = 60 })
  const rec = await start(page, iOpts({ me: (n) => json(n === 1 ? IVID : { ...IVID, video: false, video_enabled: false, intros: 0 }), speech: pendingUntilRelease() }))
  await openPanel(page); await expect.poll(() => vlist(page, '__blobUrls').then((l) => l.length)).toBe(2)
  await page.clock.runFor(25000)   // the recheck is then due before the pending speech times out
  await typeQuestion(page, 'Why?'); await expect.poll(() => opacity(page, 'face-intro')).toBe('1')
  await waitAnswered(page)
  await ask(page, 'listen').click()
  await page.clock.runFor(6000)
  await expect.poll(() => rec.me.length).toBe(2)
  await expect(ask(page, 'face')).toHaveCount(0)
  rec.release = true
  await expect(ask(page, 'listen')).toHaveText('Listen'); await page.waitForTimeout(800)
  expect(await startsOf(page)).toBe(0); expect(await vlist(page, '__appends')).toEqual([])
})

test('intro: speech that fails before the clip starts means no intro', async ({ page }) => {
  await introInit(page, () => { window.__introDur = 3 })
  const rec = await start(page, iOpts({ speech: [S('off', 0, true)] }))
  await openPanel(page); await expect.poll(() => vlist(page, '__blobUrls').then((l) => l.length)).toBe(2)
  await typeQuestion(page, 'Why?')
  const introPlays = async () => (await vlist(page, '__plays')).filter((p) => p === 'face-intro').length
  const primed = await introPlays()
  await page.waitForTimeout(2000)
  expect(rec.status.length).toBeGreaterThan(0)
  expect(await introPlays()).toBe(primed); expect(await opacity(page, 'face-intro')).toBe('0')
  await expect(ask(page, 'listen')).toHaveCount(0)
})

test('intro: plays then the answer, with real play/waiting ordering', async ({ page }) => {
  await introInit(page, strictTalk)
  const rec = await intoIntro(page)
  rec.release = true
  await expect.poll(() => rec.vchunks.length).toBe(1)
  await fire(page, 'ended')
  await expect.poll(() => rec.vflags.length).toBe(1)
  await page.waitForTimeout(500)
  expect(rec.vflags.length).toBe(1); expect(rec.vflags[0].endsWith('&p=2')).toBe(true); expect(rec.vflags[0]).not.toContain('fb=')
  expect(await startsOf(page)).toBe(0)
})

test('intro: a clip that never ends lets the answer start 1 s after its length', async ({ page }) => {
  await introInit(page)
  const rec = await intoIntro(page)
  rec.release = true
  await expect.poll(() => vlist(page, '__appends'), { timeout: 7000 }).toEqual([2000])
})

test('intro: an error during the clip lets the answer start at once', async ({ page }) => {
  await introInit(page)
  const rec = await intoIntro(page)
  rec.release = true
  await expect.poll(() => rec.vchunks.length).toBe(1)
  await fire(page, 'error')
  await expect.poll(() => vlist(page, '__appends'), { timeout: 1000 }).toEqual([2000])
})

test('intro: a clip without a usable length is skipped and replaced', async ({ page }) => {
  await introInit(page, () => { window.__introDur = Infinity })
  const rec = await start(page, iOpts())
  await openPanel(page); await expect.poll(() => rec.intros.length).toBe(1); await page.waitForTimeout(300)
  await typeQuestion(page, 'Why?')
  await expect.poll(() => rec.intros.length).toBe(2)
  expect(await opacity(page, 'face-intro')).toBe('0'); expect(rec.intros[1]).not.toBe(rec.intros[0])
  rec.release = true
  await expect.poll(() => vlist(page, '__appends')).toEqual([2000])
})

test('intro: a refused play never blocks the answer', async ({ page }) => {
  await introInit(page, () => {
    const play = HTMLMediaElement.prototype.play
    HTMLMediaElement.prototype.play = function () {
      return this.dataset.ask === 'face-intro' ? Promise.reject(new DOMException('blocked', 'NotAllowedError')) : play.call(this)
    }
  })
  const rec = await start(page, iOpts())
  await openPanel(page); await expect.poll(() => vlist(page, '__blobUrls').then((l) => l.length)).toBe(2)
  await typeQuestion(page, 'Why?'); await waitAnswered(page)
  await expect.poll(() => rec.intros.length).toBe(2)
  expect(await opacity(page, 'face-intro')).toBe('0')
  rec.release = true
  await expect.poll(() => vlist(page, '__appends')).toEqual([2000])
})

for (const [name, o] of [['the reply has no video', { answer: VANS }], ['the server has no clips', { me: { ...IVID, intros: 0 } }], ['the server is older', { me: VID }], ['the clip is gone', { noIntro: true }]]) {
  test(`intro: none when ${name}; the answer still plays`, async ({ page }) => {
    await introInit(page)
    const rec = await start(page, iOpts({ video: vpending(), ...o }))
    await openPanel(page); await expect.poll(() => vlist(page, '__blobUrls').then((l) => l.length)).toBeGreaterThan(0); await page.waitForTimeout(300)
    await typeQuestion(page, 'Why?'); await waitAnswered(page); await page.waitForTimeout(500)
    if (await ask(page, 'face-intro').count()) expect(await opacity(page, 'face-intro')).toBe('0')
    rec.release = true
    await expect.poll(async () => (await startsOf(page)) + (await vlist(page, '__appends')).length).toBe(1)
  })
}

test('intro: every gesture primes the empty element; a used clip is taken out first', async ({ page }) => {
  await introInit(page, () => {
    window.__primes = []
    let key = false
    window.addEventListener('keydown', () => { key = true; setTimeout(() => { key = false }, 0) }, true)
    const play = HTMLMediaElement.prototype.play
    HTMLMediaElement.prototype.play = function () {
      if (this.dataset.ask === 'face-intro' && key) window.__primes.push(this.hasAttribute('src'))
      return play.call(this)
    }
  })
  await intoIntro(page)
  await fire(page, 'ended'); await waitAnswered(page)
  await typeQuestion(page, 'And?')
  expect(await vlist(page, '__primes')).toEqual([false, false])
})

test('intro: reduced motion still plays it', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await introInit(page)
  await intoIntro(page)
  expect(await vlist(page, '__plays')).toContain('face-intro')
  expect(await vlist(page, '__plays')).not.toContain('face-idle')
})

test('intro: auto-play switched off during the clip: the clip ends and the answer waits for Listen', async ({ page }) => {
  await introInit(page)
  const rec = await intoIntro(page)
  rec.release = true
  await expect.poll(() => rec.vchunks.length).toBe(1); await waitAnswered(page)
  await ask(page, 'autoplay').uncheck()
  await fire(page, 'ended')
  await expect(ask(page, 'listen')).toHaveText('Listen'); await page.waitForTimeout(600)
  expect(await vlist(page, '__appends')).toEqual([]); expect(await startsOf(page)).toBe(0)
})

test('face at send: panel closed before the reply: no face, intro or sound after reopening', async ({ page }) => {
  await introInit(page)
  const rec = await start(page, iOpts({ answerDelay: 900, video: [VREADY] }))
  await openPanel(page); await expect.poll(() => vlist(page, '__blobUrls').then((l) => l.length)).toBe(2)
  await typeQuestion(page, 'Why?'); await expect(ask(page, 'face')).toBeVisible()
  await ask(page, 'close').click(); await page.waitForTimeout(1300); await openPanel(page)
  await waitAnswered(page)
  await expect(ask(page, 'face')).toHaveCount(0)
  expect(await startsOf(page)).toBe(0); expect(rec.vstatus).toEqual([])
})
