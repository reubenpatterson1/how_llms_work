import { defineConfig } from 'vitest/config'

export default defineConfig({
  test: {
    exclude: ['**/node_modules/**', '**/tests/e2e/**', '**/tests/part4/**', '**/tests/part5/**', '**/tests/decks/**'],
  },
})
