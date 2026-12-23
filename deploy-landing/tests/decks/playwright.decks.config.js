import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: '.',
  testMatch: ['decks.spec.js', 'ask-decks.spec.js'],
  use: { browserName: 'chromium', headless: true },
  webServer: {
    command: 'node ../serve-static.mjs 8768 /part1/=presentation/dist /part2/=working-with-llms/dist /part3/=context-and-sessions/dist',
    port: 8768,
    reuseExistingServer: false,
  },
})
