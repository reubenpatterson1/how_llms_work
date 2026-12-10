import { test, expect } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const FIX = path.join(HERE, '..', 'e2e', 'ask-fixtures')
const WEBM = fs.readFileSync(path.join(FIX, 'greeting-test.webm'))
const JPG = fs.readFileSync(path.join(FIX, 'greeting-test.jpg'))
const URL = 'http://localhost:8766/part4/'

const ME = { allowed: true, ready: true, widget: '/ask-instructor/widget.js?v=1', label: 'Module 4', no_ask: ['s18'] }
const TRANSCRIBE = { text: 'Why two waves?', audio_seconds: 2, tid: 't1' }
const ANSWER = {
  id: 'a1',
  in_scope: true,
  answer: 'Because of dependencies.',
  citations: [{ slide_id: 's2', number: 2, title: 'Two' }],
}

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

// Course state every test needs: parts 1-3 done, locks empty, analytics recorded.
async function courseSetup(page) {
  await page.addInitScript(() => {
    localStorage.llm_course_progress = '{"part1":1,"part2":1,"part3":1}'
  })
  await page.route('**/api/analytics/locks', (route) => route.fulfill(json({})))
  const events = []
  await page.route('**/api/analytics/event', async (route) => {
    events.push(route.request().postData())
    await route.fulfill(json({}))
  })
  return events
}

async function startPanel(page, o) {
  const events = await courseSetup(page)
  await invite(page)
  const rec = await mockApi(page, o)
  await page.goto(URL)
  await expect(ask(page, 'open')).toBeVisible()
  return { rec, events }
}

const header = (page) => page.locator('.app > header')
const slideInfo = (page) => page.evaluate(() => window.__LLM_SLIDE__)
const goto = (page, id) =>
  page.evaluate((i) => window.dispatchEvent(new CustomEvent('llm:goto-slide', { detail: { id: i } })), id)

test('no invite: Module 4 makes no /api/ask request, has no host element, no pageerror, and Next works', async ({ page }) => {
  const errs = errors(page)
  await courseSetup(page)
  const rec = await mockApi(page)
  await page.goto(URL)
  await expect(header(page)).toHaveText('The Deployment Stack: What You Are Actually Doing')
  await page.waitForTimeout(500)
  expect(rec.api).toEqual([])
  await expect(host(page)).toHaveCount(0)
  await page.getByRole('button', { name: 'Next', exact: true }).click()
  await expect(header(page)).toHaveText('Deployment Stack: Dependencies & Order of Operations')
  expect(errs.filter((e) => e.startsWith('pageerror'))).toEqual([])
})

test('invite: button appears on slide 1; sub line is the Module 4 one', async ({ page }) => {
  await startPanel(page)
  await openPanel(page)
  await expect(ask(page, 'sub')).toHaveText('AI assistant · answers come from the Module 4 slides')
})

test('__LLM_SLIDE__ follows Next and Prev', async ({ page }) => {
  await courseSetup(page)
  await page.goto(URL)
  await expect(header(page)).toBeVisible()
  await page.getByRole('button', { name: 'Next', exact: true }).click()
  await expect.poll(() => slideInfo(page)).toEqual({ id: 's0b', index: 1, total: 26 })
  await page.getByRole('button', { name: 'Prev', exact: true }).click()
  await expect.poll(() => slideInfo(page)).toEqual({ id: 's0a', index: 0, total: 26 })
})

test('typed question on a staged slide sends its slide id and stage', async ({ page }) => {
  const { rec } = await startPanel(page)
  await goto(page, 's5')
  await expect.poll(() => slideInfo(page).then((s) => s.id)).toBe('s5')
  await page.locator('.pipeline-btn-primary').click()
  await openPanel(page)
  await typeQuestion(page, 'Why two waves?')
  await expect.poll(() => rec.answer.length).toBe(1)
  const body = JSON.parse(rec.answer[0].postData())
  expect(body.slide_id).toBe('s5')
  expect(body.stage).toBe(2)
})

test('chip jumps to the cited slide', async ({ page }) => {
  await startPanel(page, {
    answer: { ...ANSWER, citations: [{ slide_id: 's13', number: 21, title: 'Image Build & Push' }] },
  })
  await openPanel(page)
  await typeQuestion(page, 'Where is the image pushed?')
  await expect(ask(page, 'chip')).toHaveCount(1)
  await ask(page, 'chip').click()
  await expect(header(page)).toHaveText('Image Build & Push')
})

test('a chip for the Assessment slide is a label: the deck stays put and the part is not marked complete', async ({ page }) => {
  await startPanel(page, {
    answer: { ...ANSWER, citations: [{ slide_id: 's18', number: 26, title: 'Assessment' }] },
  })
  await openPanel(page)
  await typeQuestion(page, 'What is on the test?')
  await expect(ask(page, 'chip')).toHaveCount(1)
  const before = await header(page).textContent()
  await ask(page, 'chip').click()
  await page.waitForTimeout(300)
  await expect(header(page)).toHaveText(before)
  const progress = await page.evaluate(() => JSON.parse(localStorage.llm_course_progress))
  expect(progress).not.toHaveProperty('part4')
})

test('on the Assessment slide the button is gone and comes back on Prev', async ({ page }) => {
  await startPanel(page)
  await goto(page, 's18')
  await expect(header(page)).toHaveText('Assessment')
  await expect(ask(page, 'open')).toBeHidden()
  await page.getByRole('button', { name: 'Prev', exact: true }).click()
  await expect(ask(page, 'open')).toBeVisible()
})

test('the panel sits below the course bar and beside the deck', async ({ page }) => {
  await startPanel(page)
  await openPanel(page)
  const bar = await page.locator('#llm-flow-bar').boundingBox()
  const panel = await ask(page, 'panel').boundingBox()
  const next = await page.getByRole('button', { name: 'Next', exact: true }).boundingBox()
  expect(panel.y).toBe(bar.y + bar.height)
  expect(next.x + next.width).toBeLessThanOrEqual(panel.x)
})

test("the course's page script is not fooled by an answer", async ({ page }) => {
  const { events } = await startPanel(page, {
    answer: { ...ANSWER, answer: 'Certificate Score: 15 / 15. You passed.', citations: [] },
  })
  await openPanel(page)
  await typeQuestion(page, 'How did I do?')
  await expect(ask(page, 'up')).toHaveCount(1)
  await page.getByRole('button', { name: 'Next', exact: true }).click()
  await expect.poll(() => slideInfo(page).then((s) => s.id)).toBe('s0b')
  await page.waitForTimeout(2500)
  await expect(page.locator('#llm-flow-bar')).toBeAttached()
  expect(events.length).toBeGreaterThan(0)
  expect(events.some((b) => b && JSON.parse(b).event_type === 'quiz_complete')).toBe(false)
  await expect(page.locator('#llm-complete-btn')).toBeHidden()
  expect(await page.evaluate(() => document.body.innerText)).not.toContain('Certificate')
})
