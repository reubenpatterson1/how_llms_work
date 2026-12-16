import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: '.',
  testMatch: 'ask-part5.spec.js',
  use: { browserName: 'chromium', headless: true },
  webServer: {
    command: 'node ../serve-static.mjs 8767 /part5/=testing-with-llms/dist',
    port: 8767,
    reuseExistingServer: false,
  },
})
