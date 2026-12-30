// @vitest-environment jsdom
import { afterEach, expect, test, vi } from 'vitest'
import { requestJson } from './http'
import { api } from './hostedApi'
import { notifySessionChanged, sessionExpired, sessionExpiredEvent, sessionStarted, watchSessionChanges } from './hostedState'
afterEach(() => { vi.unstubAllGlobals(); sessionStarted() })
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

test('shared API requests explicitly suppress referrers and keep tokens in the body',async()=>{
 window.history.replaceState(null,'','/shared')
 const fetch=vi.fn().mockResolvedValue(Response.json({ok:true}));vi.stubGlobal('fetch',fetch)
 await requestJson('/api/v1/shares/open','POST',{token:'synthetic-fragment'})
 expect(fetch.mock.calls[0][0]).toBe('/api/v1/shares/open')
 expect(fetch.mock.calls[0][1].referrerPolicy).toBe('no-referrer')
 expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({token:'synthetic-fragment'})
 window.history.replaceState(null,'','/')
})


test('every hosted protected request sends its bound owner; public login and Sites vault bootstrap remain compatible', async () => {
  const call = vi.fn(async (_url: string, _options: RequestInit) => Response.json({ ok: true }))
  vi.stubGlobal('fetch', call)
  sessionStarted('owner-a')
  await requestJson('/api/v1/workspace')
  await requestJson('/api/profile', 'PUT', {}, 'profile')
  await requestJson('/api/v1/auth/login', 'POST', {})
  await requestJson('/api/v1/auth/session', 'GET', undefined, 'hosted', 12_000, 'owner-b')
  sessionStarted()
  await requestJson('/api/profile', 'GET', undefined, 'profile')
  expect(call.mock.calls.map(([, options]) => new Headers(options.headers).get('X-WealthLens-Owner'))).toEqual(['owner-a','owner-a',null,'owner-b',null])
})

test('a successful response from an expired identity epoch is never delivered to UI', async () => {
  let finish!: (response: Response) => void
  vi.stubGlobal('fetch', () => new Promise(resolve => { finish = resolve }))
  sessionStarted('owner-a')
  const pending = requestJson('/api/v1/workspace')
  sessionExpired()
  finish(Response.json({ workspace: 'synthetic private data' }))
  await expect(pending).rejects.toMatchObject({ status: 401 })
})


test('remote tab change invalidates in-flight identity and broadcasts no private data', async () => {
  const sent: unknown[] = []
  let incoming: (() => void) | undefined
  const make = class {
    set onmessage(listener: () => void) { incoming = listener }
    postMessage(value: unknown) { sent.push(value) }
    close() {}
  }
  vi.stubGlobal('BroadcastChannel', make)
  const stop = watchSessionChanges()
  try {
    sessionStarted('owner-a')
    notifySessionChanged()
    expect(sent).toEqual(['changed'])
    let finish!: (response: Response) => void
    vi.stubGlobal('fetch', () => new Promise(resolve => { finish = resolve }))
    const pending = requestJson('/api/v1/workspace')
    incoming!()
    // Stale 409 must not enter the draft conflict-recovery path.
    finish(Response.json({ detail: 'conflict' }, { status: 409 }))
    await expect(pending).rejects.toMatchObject({ status: 401 })
  } finally { stop() }
})


test('an account change while reading JSON also prevents stale conflict recovery', async () => {
  let finish!: (value: object) => void
  let reading!: () => void
  const started = new Promise<void>(resolve => { reading = resolve })
  const response = Response.json({ detail: 'conflict' }, { status: 409 })
  response.json = () => { reading(); return new Promise(resolve => { finish = resolve }) }
  vi.stubGlobal('fetch', async () => response)
  sessionStarted('owner-a')
  const pending = requestJson('/api/v1/workspace')
  await started
  sessionExpired()
  finish({ detail: 'old conflict' })
  await expect(pending).rejects.toMatchObject({ status: 401 })
})
