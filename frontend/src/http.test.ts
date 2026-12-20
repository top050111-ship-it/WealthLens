// @vitest-environment jsdom
import { afterEach, expect, test, vi } from 'vitest'
import { requestJson } from './http'
import { api } from './hostedApi'
import { sessionExpiredEvent, sessionStarted } from './hostedState'
afterEach(() => vi.unstubAllGlobals())
test('GET retries one transient error; mutation timeout never replays', async () => {
  const reads = vi.fn().mockResolvedValueOnce(Response.json({ detail: 'synthetic unavailable' }, { status: 503 })).mockResolvedValue(Response.json({ ok: true }))
  vi.stubGlobal('fetch', reads)
  expect(await requestJson('/synthetic')).toEqual({ ok: true }); expect(reads).toHaveBeenCalledTimes(2)
  const writes = vi.fn(() => new Promise(() => {})); vi.stubGlobal('fetch', writes)
  await expect(requestJson('/synthetic', 'POST', {}, 'hosted', 5)).rejects.toThrow('시간이 초과')
  expect(writes).toHaveBeenCalledTimes(1)
})
test('late 401 from before reauthentication cannot expire the new session', async () => {
  let finish!: (response: Response) => void
  vi.stubGlobal('fetch', () => new Promise(resolve => { finish = resolve }))
  const expired = vi.fn(); window.addEventListener(sessionExpiredEvent, expired)
  const pending = requestJson('/api/v1/workspace')
  sessionStarted(); finish(Response.json({ detail: 'synthetic old session' }, { status: 401 }))
  await expect(pending).rejects.toThrow('synthetic old session')
  expect(expired).not.toHaveBeenCalled(); window.removeEventListener(sessionExpiredEvent, expired)
})
test('missing response fields are rejected before changing the workspace', async () => {
  vi.stubGlobal('fetch', async () => Response.json({ revision: null, workspace: null }))
  await expect(api('/workspace')).rejects.toThrow('응답 형식')
})
