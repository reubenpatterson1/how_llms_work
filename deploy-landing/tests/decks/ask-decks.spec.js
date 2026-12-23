import { test, expect } from '@playwright/test'

const PARTS = [
  ['part1', 'Part 1', 'quiz'],
  ['part2', 'Part 2', 'quiz'],
  ['part3', 'Part 3', 'assessment'],
]
const WIDTHS = [1280, 1024]

const json = (body) => ({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
const ask = (page, name) => page.locator('#llm-ask-host').locator(`[data-ask="${name}"]`)
const slide = (page) => page.evaluate(() => window.__LLM_SLIDE__)
const button = (page, name) => page.getByRole('button', { name, exact: true })
const askRight = (page) => page.evaluate(() => document.documentElement.style.getPropertyValue('--llm-ask-right'))

// Opens a part with every earlier part done; returns the ask requests and page errors seen.
async function openPart(page, [part, label, quizId], { invited = true, query = '' } = {}) {
  const seen = { ask: [], errors: [] }
  page.on('pageerror', (e) => seen.errors.push(e.message))
  page.on('request', (r) => { if (r.url().includes('/api/ask')) seen.ask.push(r.url()) })
  await page.addInitScript((withInvite) => {
    localStorage.llm_course_progress = '{"part1":1,"part2":1,"part3":1}'
    if (withInvite) localStorage.llm_ask_invite = 'CODE'
  }, invited)
  await page.route('**/api/analytics/**', (route) => route.fulfill(json({})))
  await page.route('**/api/ask/me**', (route) =>
    route.fulfill(json({ allowed: true, ready: true, widget: '/ask-instructor/widget.js?v=6', label, no_ask: [quizId] })))
  await page.route('**/ask-instructor/greeting.*', (route) => route.fulfill({ status: 404, body: '' }))
  await page.goto(`http://localhost:8768/${part}/${query}`)
  await expect.poll(() => slide(page).then((s) => s && s.index)).toBe(0)
  return seen
}

for (const p of PARTS) {
  const [part, label, quizId] = p

  test(`${part}: no invite means no ask request and no widget`, async ({ page }) => {
    const loader = page.waitForResponse((r) => r.url().includes('/ask-instructor/loader.js?t='))
    const seen = await openPart(page, p, { invited: false })
    expect((await loader).status()).toBe(200)
    await page.waitForTimeout(500)
    expect(seen.ask).toEqual([])
    await expect(page.locator('#llm-ask-host')).toHaveCount(0)
    expect(seen.errors).toEqual([])
  })

  test(`${part}: an ?ask= link stores the invite, cleans the address and shows the widget`, async ({ page }) => {
    const seen = await openPart(page, p, { invited: false, query: '?ask=CODE' })
    await expect(ask(page, 'open')).toBeVisible()
    expect(await page.evaluate(() => localStorage.llm_ask_invite)).toBe('CODE')
    expect(await page.evaluate(() => location.search)).toBe('')
    expect(seen.ask[0]).toContain(`/api/ask/me?module=${part}`)
  })

  test(`${part}: arrow keys in the widget do not move the deck; arrow keys on the deck do`, async ({ page }) => {
    const seen = await openPart(page, p)
    await ask(page, 'open').click()
    await expect(ask(page, 'sub')).toContainText(label)
    await ask(page, 'text').focus()
    for (const key of ['ArrowRight', 'ArrowDown']) await page.keyboard.press(key)
    await ask(page, 'close').focus()
    await page.keyboard.press('ArrowRight')
    await page.waitForTimeout(200)
    expect((await slide(page)).index).toBe(0)
    await ask(page, 'close').click()
    await page.keyboard.press('ArrowRight')
    await expect.poll(() => slide(page).then((s) => s.index)).toBe(1)
    await page.evaluate(() => document.body.appendChild(document.createElement('input')).focus())
    await page.keyboard.press('ArrowRight')
    await page.waitForTimeout(200)
    expect((await slide(page)).index).toBe(1)
    expect(seen.errors).toEqual([])
  })

  test(`${part}: arrow keys work straight after Escape closes the panel`, async ({ page }) => {
    const seen = await openPart(page, p)
    await ask(page, 'open').click()
    await page.keyboard.press('Escape')
    await expect(ask(page, 'panel')).toBeHidden()
    await page.keyboard.press('ArrowRight')
    await expect.poll(() => slide(page).then((s) => s.index)).toBe(1)
    expect(seen.errors).toEqual([])
  })

  for (const width of WIDTHS) {
    // click() without force fails when another element covers the button
    test(`${part} at ${width}px: Next is clickable with the panel closed and open`, async ({ page }) => {
      await page.setViewportSize({ width, height: 720 })
      const seen = await openPart(page, p)
      await expect(ask(page, 'open')).toBeVisible()
      await button(page, 'Next').click({ timeout: 3000 })
      await expect.poll(() => slide(page).then((s) => s.index)).toBe(1)

      await ask(page, 'open').click()
      const panel = await ask(page, 'panel').boundingBox()
      const nav = await page.locator('nav').boundingBox()
      const next = await button(page, 'Next').boundingBox()
      const prev = await button(page, 'Previous').boundingBox()
      expect(nav.x + nav.width).toBeLessThanOrEqual(panel.x)
      expect(next.x + next.width).toBeLessThanOrEqual(panel.x)
      expect(prev.x).toBeGreaterThanOrEqual(0)
      await button(page, 'Next').click({ timeout: 3000 })
      await expect.poll(() => slide(page).then((s) => s.index)).toBe(2)

      await ask(page, 'close').click()
      expect((await page.locator('nav').boundingBox()).width).toBe(width)
      expect(seen.errors).toEqual([])
    })
  }

  test(`${part}: the quiz slide closes the panel, hides the button and restores the bar`, async ({ page }) => {
    const seen = await openPart(page, p)
    await ask(page, 'open').click()
    expect(await askRight(page)).toBe('360px')
    await page.evaluate((id) => window.dispatchEvent(new CustomEvent('llm:goto-slide', { detail: { id } })), quizId)
    await expect.poll(() => slide(page).then((s) => s.id)).toBe(quizId)
    await expect(ask(page, 'panel')).toBeHidden()
    await expect(ask(page, 'open')).toBeHidden()
    expect(await askRight(page)).toBe('')
    await button(page, 'Previous').click()
    await expect(ask(page, 'open')).toBeVisible()
    expect(seen.errors).toEqual([])
  })
}
