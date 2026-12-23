import { test, expect } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const FIX = path.join(HERE, '..', 'e2e', 'ask-fixtures')
const WEBM = fs.readFileSync(path.join(FIX, 'greeting-test.webm'))
const JPG = fs.readFileSync(path.join(FIX, 'greeting-test.jpg'))
const URL = 'http://localhost:8767/part5/'

const ME = {
  allowed: true,
  ready: true,
  widget: '/ask-instructor/widget.js?v=2',
  label: 'Part 5',
  no_ask: ['quiz'],
  has_pack: false,
  cross_part: true,
}
const TRANSCRIBE = { text: 'Why two waves?', audio_seconds: 2, tid: 't1' }
const ANSWER = {
  id: 'a1',
  in_scope: true,
  answer: 'Because of dependencies.',
  citations: [{ slide_id: 's5', number: 11, title: "The Build Agent's Pipeline", module: 'part4', label: 'Part 4' }],
}
const INTRO =
  "Ask about anything from the earlier parts of the course. Answers don't use this part's slides yet. Questions and answers are saved for the instructor to review. Recordings are not kept."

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
  const rec = { me: [], transcribe: [], answer: [], feedback: [], api: [] }
  page.on('request', (r) => {
    if (r.url().includes('/api/ask')) rec.api.push(r.url())
  })
  await page.route('**/api/ask/me**', async (route) => {
    rec.me.push(route.request())
    if (o.me === 'hang') return
    await route.fulfill(typeof o.me === 'function' ? o.me(rec.me.length) : json(o.me || ME))
  })
  await page.route('**/api/ask/transcribe**', async (route) => {
    rec.transcribe.push(route.request())
    await route.fulfill(typeof o.transcribe === 'function' ? o.transcribe(rec.transcribe.length) : json(o.transcribe || TRANSCRIBE))
  })
  await page.route('**/api/ask/answer', async (route) => {
    rec.answer.push(route.request())
    const n = rec.answer.length
    if (o.answerDelay) await wait(o.answerDelay)
    await route.fulfill(typeof o.answer === 'function' ? o.answer(n) : json(o.answer || ANSWER))
  })
  await page.route('**/api/ask/feedback', async (route) => {
    rec.feedback.push(route.request())
    await route.fulfill({ status: 204 })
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

async function typeQuestion(page, q) {
  await ask(page, 'text').fill(q)
  await ask(page, 'text').press('Enter')
}

// Course state every test needs: parts 1-4 done, locks as given, analytics recorded.
async function courseSetup(page, locks = {}) {
  await page.addInitScript(() => {
    localStorage.llm_course_progress = '{"part1":1,"part2":1,"part3":1,"part4":1}'
  })
  await page.route('**/api/analytics/locks', (route) => route.fulfill(json(locks)))
  await page.route('**/api/analytics/event', (route) => route.fulfill(json({})))
}

async function startPanel(page, o) {
  await courseSetup(page)
  await invite(page)
  const rec = await mockApi(page, o)
  await page.goto(URL)
  await expect(ask(page, 'open')).toBeVisible()
  return { rec }
}

const slideInfo = (page) => page.evaluate(() => window.__LLM_SLIDE__)

test('no invite: Part 5 makes no /api/ask request', async ({ page }) => {
  await courseSetup(page)
  const rec = await mockApi(page)
  await page.goto(URL)
  await expect(page.locator('#root')).not.toBeEmpty()
  await page.waitForTimeout(500)
  expect(rec.api).toEqual([])
})

test('invite: the widget mounts with the Part 5 sub line and the packless intro', async ({ page }) => {
  await startPanel(page)
  await openPanel(page)
  await expect(ask(page, 'sub')).toHaveText('AI assistant · answers come from the course slides')
  await expect(ask(page, 'intro')).toHaveText(INTRO)
})

test('__LLM_SLIDE__ follows Next and Previous', async ({ page }) => {
  await courseSetup(page)
  await page.goto(URL)
  await expect.poll(() => slideInfo(page)).toEqual({ id: 'p5-title', index: 0, total: 25 })
  await page.getByRole('button', { name: /Next/ }).click()
  await expect.poll(() => slideInfo(page)).toEqual({ id: 'p5-where', index: 1, total: 25 })
  await page.getByRole('button', { name: /Prev/ }).click()
  await expect.poll(() => slideInfo(page)).toEqual({ id: 'p5-title', index: 0, total: 25 })
})

test('arrow keys in the widget input do not move the deck; arrow keys on the deck do', async ({ page }) => {
  await startPanel(page)
  await openPanel(page)
  await ask(page, 'text').focus()
  await page.keyboard.press('ArrowRight')
  await page.keyboard.press('ArrowRight')
  await page.waitForTimeout(200)
  expect((await slideInfo(page)).index).toBe(0)
  await page.mouse.click(10, 300)
  await page.keyboard.press('ArrowRight')
  await expect.poll(() => slideInfo(page).then((s) => s.index)).toBe(1)
})

test('arrow keys move the deck straight after the X button closes the panel', async ({ page }) => {
  await startPanel(page)
  const start = (await slideInfo(page)).index
  await openPanel(page)
  await ask(page, 'close').click()
  await page.keyboard.press('ArrowRight')
  await expect.poll(() => slideInfo(page).then((s) => s.index)).toBe(start + 1)
  await page.waitForTimeout(200)
  expect((await slideInfo(page)).index).toBe(start + 1)
})

test('a chip citing another part is a label (SPAN) with the part name', async ({ page }) => {
  await startPanel(page)
  await openPanel(page)
  await typeQuestion(page, 'Why two waves?')
  await expect(ask(page, 'chip')).toHaveCount(1)
  expect(await ask(page, 'chip').evaluate((el) => el.tagName)).toBe('SPAN')
  await expect(ask(page, 'chip')).toHaveText("Part 4 \u00b7 Slide 11 \u00b7 The Build Agent's Pipeline")
})

test('after Next the answer request carries the Part 5 slide id and module', async ({ page }) => {
  const { rec } = await startPanel(page)
  await page.getByRole('button', { name: /Next/ }).click()
  await expect.poll(() => slideInfo(page).then((s) => s.id)).toBe('p5-where')
  await openPanel(page)
  await typeQuestion(page, 'Where do I start?')
  await expect.poll(() => rec.answer.length).toBe(1)
  const body = JSON.parse(rec.answer[0].postData())
  expect(body.slide_id).toBe('p5-where')
  expect(body.module).toBe('part5')
})

test('locked Part 5: the lock page shows and no widget host is created', async ({ page }) => {
  const errs = []
  page.on('pageerror', (e) => errs.push(e.message))
  await courseSetup(page, { part5: true })
  await invite(page)
  await mockApi(page)
  await page.goto(URL)
  await expect(page.getByText('Module Locked')).toBeVisible()
  await page.waitForTimeout(1000)
  await expect(host(page)).toHaveCount(0)
  expect(errs).toEqual([])
})
