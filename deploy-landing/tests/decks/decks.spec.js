import { test, expect } from '@playwright/test'

const DECKS = [
  ['part1', 25, 'title', 'agenda', 'synthesis', 20],
  ['part2', 22, 'title', 'bridge', 'agent-demo', 8],
  ['part3', 24, 'title', 'agenda', 'anatomy', 9],
]

for (const [part, total, first, second, gotoId, gotoIndex] of DECKS) {
  test(`${part} exposes the slide hook`, async ({ page }) => {
    await page.addInitScript(() => {
      localStorage.llm_course_progress = '{"part1":1,"part2":1,"part3":1}'
    })
    await page.route('**/api/analytics/locks', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: '{}' }))
    await page.route('**/api/analytics/event', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: '{}' }))
    const errors = []
    page.on('pageerror', (e) => errors.push(e))

    await page.goto(`http://localhost:8768/${part}/`)
    await expect.poll(() => page.evaluate(() => window.__LLM_SLIDE__)).toEqual({ id: first, index: 0, total })

    await page.getByRole('button', { name: 'Next', exact: true }).click()
    await expect.poll(() => page.evaluate(() => window.__LLM_SLIDE__)).toEqual({ id: second, index: 1, total })

    await page.getByRole('button', { name: 'Previous', exact: true }).click()
    await expect.poll(() => page.evaluate(() => window.__LLM_SLIDE__?.index)).toBe(0)

    await page.evaluate((id) => {
      window.dispatchEvent(new CustomEvent('llm:goto-slide', { detail: { id } }))
    }, gotoId)
    await expect.poll(() => page.evaluate(() => window.__LLM_SLIDE__?.index)).toBe(gotoIndex)

    expect(errors).toEqual([])
  })
}
