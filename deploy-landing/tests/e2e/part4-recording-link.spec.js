import { test, expect } from '@playwright/test'
const PAGE = 'http://localhost:8765/index.html'
const PART4_RECORDING = 'https://drive.google.com/file/d/1LxMnLyutrg4qw-QDy1Uv_Z-V0ADlIE4S/view?usp=sharing'

test.beforeEach(async ({ page }) => {
  await page.route('**/api/analytics/locks', (r) => r.fulfill({ json: { part5: true } }))
})

test('Part 4 card shows a Watch Recording link to the Module 4 video', async ({ page }) => {
  await page.goto(PAGE)
  const link = page.locator('.module-card').nth(3).locator('.rec-link')
  await expect(link).toHaveCount(1)
  await expect(link).toContainText('Watch Recording')
  await expect(link).toHaveAttribute('data-url', PART4_RECORDING)
})

test('Parts 1 to 4 each have one recording link; Part 5 has none', async ({ page }) => {
  await page.goto(PAGE)
  const cards = page.locator('.module-card')
  await expect(cards).toHaveCount(5)
  for (const i of [0, 1, 2, 3]) await expect(cards.nth(i).locator('.rec-link')).toHaveCount(1)
  await expect(cards.nth(4).locator('.rec-link')).toHaveCount(0)
})

test('clicking the Part 4 link opens the video in a new tab and does not open the part', async ({ page }) => {
  await page.addInitScript(() => {
    window.__opened = []
    window.open = (url, target) => { window.__opened.push([url, target]); return null }
    localStorage.setItem('llm_course_progress', JSON.stringify({ part1: true, part2: true, part3: true }))
  })
  await page.goto(PAGE)
  await page.locator('.module-card').nth(3).locator('.rec-link').click()
  expect(await page.evaluate(() => window.__opened)).toEqual([[PART4_RECORDING, '_blank']])
  expect(new URL(page.url()).pathname).toBe('/index.html')
})
