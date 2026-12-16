// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const snippetHtml = readFileSync(resolve(here, 'loader.snippet.html'), 'utf8')
const body = snippetHtml.slice(
  snippetHtml.indexOf('<script>') + '<script>'.length,
  snippetHtml.lastIndexOf('</script>'),
)

const KEY = 'llm_ask_invite'
let spies

// Newer Node versions expose a broken global `localStorage` that shadows jsdom's; fall back to an in-memory one.
if (typeof localStorage === 'undefined' || localStorage === null) {
  const data = new Map()
  vi.stubGlobal('localStorage', {
    getItem: (k) => (data.has(k) ? data.get(k) : null),
    setItem: (k, v) => { data.set(k, String(v)) },
    removeItem: (k) => { data.delete(k) },
    clear: () => { data.clear() },
  })
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 0))
const run = () => new Function(body)()
const moduleScripts = () => document.querySelectorAll('script[type="module"]')
const stubMe = (payload) => {
  globalThis.fetch = vi.fn(async () => ({ ok: true, json: async () => payload }))
}
const expectNothingAdded = () => {
  expect(moduleScripts().length).toBe(0)
  expect(window.__LLM_ASK__).toBeUndefined()
}

beforeEach(() => {
  localStorage.clear()
  document.querySelectorAll('script[type="module"]').forEach((s) => s.remove())
  delete window.__LLM_ASK__
  window.__LLM_MODULE_ID__ = 'part4'
  history.replaceState(null, '', '/part4/')
  globalThis.fetch = vi.fn()
  spies = [
    vi.spyOn(console, 'log').mockImplementation(() => {}),
    vi.spyOn(console, 'warn').mockImplementation(() => {}),
    vi.spyOn(console, 'error').mockImplementation(() => {}),
  ]
})

afterEach(() => {
  vi.useRealTimers()
  for (const spy of spies) expect(spy).not.toHaveBeenCalled()
  vi.restoreAllMocks()
})

describe('ask-instructor loader snippet', () => {
  it.each([['module4/index.html'], ['testing-with-llms/index.html']])('%s carries the snippet after the flow-through loader', (file) => {
    const indexHtml = readFileSync(resolve(here, '../../' + file), 'utf8')
    const lines = indexHtml.split('\n')
    let pos = lines.findIndex((l) => l.includes('flow-through.js'))
    expect(pos).toBeGreaterThanOrEqual(0)
    const wanted = snippetHtml.split('\n').map((l) => l.trim()).filter((l) => l !== '')
    for (const w of wanted) {
      let found = -1
      for (let i = pos + 1; i < lines.length; i++) {
        if (lines[i].trim() === w) { found = i; break }
      }
      expect(found, `missing or out of order: ${w}`).toBeGreaterThan(-1)
      pos = found
    }
  })

  it('no invite: no fetch at all', async () => {
    run()
    await settle()
    expect(globalThis.fetch).toHaveBeenCalledTimes(0)
    expectNothingAdded()
  })

  it('?ask=CODE is stored and removed from the address', async () => {
    history.replaceState(null, '', '/part4/?ask=CODE&nogate=1#x')
    stubMe({ allowed: false })
    run()
    await settle()
    expect(localStorage.getItem(KEY)).toBe('CODE')
    expect(location.pathname + location.search + location.hash).toBe('/part4/?nogate=1#x')
  })

  it('?ask=off forgets the invite and makes no fetch', async () => {
    localStorage.setItem(KEY, 'CODE')
    history.replaceState(null, '', '/part4/?ask=off')
    run()
    await settle()
    expect(localStorage.getItem(KEY)).toBeNull()
    expect(globalThis.fetch).toHaveBeenCalledTimes(0)
    expect(location.pathname + location.search + location.hash).toBe('/part4/')
  })

  it('allowed: sets __LLM_ASK__ and adds one module script with the given path', async () => {
    localStorage.setItem(KEY, 'CODE')
    const me = { allowed: true, widget: '/ask-instructor/widget.js?v=3' }
    stubMe(me)
    run()
    await settle()
    expect(globalThis.fetch).toHaveBeenCalledTimes(1)
    const [url, opts] = globalThis.fetch.mock.calls[0]
    expect(url).toBe('/api/ask/me?module=part4')
    expect(opts.headers).toEqual({ 'X-Ask-Invite': 'CODE' })
    expect(opts.cache).toBe('no-store')
    expect(window.__LLM_ASK__).toEqual({ invite: 'CODE', module: 'part4', me })
    const scripts = moduleScripts()
    expect(scripts.length).toBe(1)
    expect(scripts[0].type).toBe('module')
    expect(scripts[0].src.endsWith('/ask-instructor/widget.js?v=3')).toBe(true)
  })

  it.each([
    { allowed: false },
    { allowed: true },
    { allowed: true, widget: 'https://evil.test/x.js' },
    { allowed: true, widget: '/other/widget.js' },
    { allowed: true, widget: '/ask-instructor/../x.js' },
    { allowed: true, widget: '//evil.test/ask-instructor/w.js' },
  ])('adds nothing for %o', async (payload) => {
    localStorage.setItem(KEY, 'CODE')
    stubMe(payload)
    run()
    await settle()
    expect(globalThis.fetch).toHaveBeenCalledTimes(1)
    expectNothingAdded()
  })

  it('fetch rejects, returns 500, or returns a body that is not JSON: adds nothing, throws nothing', async () => {
    localStorage.setItem(KEY, 'CODE')
    const cases = [
      vi.fn(async () => { throw new Error('network') }),
      vi.fn(async () => ({ ok: false, status: 500, json: async () => ({ allowed: true, widget: '/ask-instructor/widget.js' }) })),
      vi.fn(async () => ({ ok: true, json: async () => { throw new SyntaxError('not json') } })),
    ]
    for (const stub of cases) {
      globalThis.fetch = stub
      expect(() => run()).not.toThrow()
      await settle()
      expect(stub).toHaveBeenCalledTimes(1)
      expectNothingAdded()
    }
  })

  it('slow service: the request is aborted at 3 s and nothing is added', async () => {
    vi.useFakeTimers()
    localStorage.setItem(KEY, 'CODE')
    globalThis.fetch = vi.fn(() => new Promise(() => {}))
    run()
    const signal = globalThis.fetch.mock.calls[0][1].signal
    expect(signal.aborted).toBe(false)
    vi.advanceTimersByTime(2999)
    expect(signal.aborted).toBe(false)
    vi.advanceTimersByTime(1)
    expect(signal.aborted).toBe(true)
    await vi.advanceTimersByTimeAsync(0)
    expectNothingAdded()
  })

  it('nothing is written to the console in any of the cases above', async () => {
    // every test is also checked by the afterEach hook; this one runs the allowed case explicitly
    localStorage.setItem(KEY, 'CODE')
    stubMe({ allowed: true, widget: '/ask-instructor/widget.js?v=3' })
    run()
    await settle()
    expect(moduleScripts().length).toBe(1)
    for (const spy of spies) expect(spy).not.toHaveBeenCalled()
  })
})
