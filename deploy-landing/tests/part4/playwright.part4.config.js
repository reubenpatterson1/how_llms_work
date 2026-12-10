import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: '.',
  testMatch: 'ask-part4.spec.js',
  use: { browserName: 'chromium', headless: true },
  webServer: {
    command: 'node serve-site.mjs',
    port: 8766,
    reuseExistingServer: false,
  },
})
