import { t as tr } from './i18n'
import { ApiError } from './apiError'
import { notifySessionChanged, sessionEpoch, sessionExpired, sessionOwner } from './hostedState'

// Reads can be retried once. Mutations may have committed when a response is lost: never replay them.
const publicAuth = ['/api/v1/auth/login', '/api/v1/auth/activate', '/api/v1/auth/reset']
const sessionChanges = [...publicAuth, '/api/v1/auth/logout', '/api/v1/auth/password', '/api/v1/auth/email-change', '/api/v1/account']

export async function requestJson(url: string, method = 'GET', data?: object, tag = 'hosted', timeout = 12_000, expectedOwner?: string): Promise<unknown> {
  const epoch = sessionEpoch()
  // Capture identity once, including retries. Sites' standalone retirement
  // vault has no hosted owner and continues to use its separate auth boundary.
  const owner = publicAuth.includes(url) ? undefined : expectedOwner ?? sessionOwner()
  const tracksIdentity = Boolean(owner) || url === "/api/v1/auth/session"
  const changed = () => new ApiError(401, "로그인이 필요합니다.")
  for (let attempt = 0; ; attempt++) {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    try {
      return await Promise.race([
        (async () => {
          const response = await fetch(url, {
            method, mode: 'same-origin', referrerPolicy: typeof window!=='undefined'&&window.location.pathname==='/shared'?'no-referrer':'same-origin', cache: 'no-store', redirect: 'error', signal: controller.signal,
            headers: { 'Content-Type': 'application/json', 'X-WealthLens': tag, ...(owner ? { 'X-WealthLens-Owner': owner } : {}) }, body: data === undefined ? undefined : JSON.stringify(data),
          })
          if (controller.signal.aborted) throw new ApiError(504, tr("서버 응답 시간이 초과됐습니다. 저장 결과를 확인한 뒤 다시 시도하세요."))
          if (response.status === 401 && !publicAuth.includes(url)) sessionExpired(epoch)
          if (response.ok && method !== 'GET' && sessionChanges.includes(url)) notifySessionChanged()
          if (tracksIdentity && epoch !== sessionEpoch() && response.status !== 401) throw changed()
          if (response.status === 204) return undefined
          let value
          try { value = await response.json() }
          catch { throw new ApiError(502, tr("서버 응답 형식을 확인할 수 없습니다. 다시 시도하세요.")) }
          if (tracksIdentity && epoch !== sessionEpoch() && response.status !== 401) throw changed()
          if (!response.ok) {
            const fields = value && Array.isArray(value.errors) ? value.errors.filter((field: { path?: unknown, reason?: unknown }) => field && Array.isArray(field.path) && typeof field.reason === 'string') : []
            const detail = value && typeof value.detail === 'string' ? value.detail : tr("요청을 확인하세요.")
            throw new ApiError(response.status, detail + (fields.length ? '\n' + fields.map((field: { path: (string | number)[], reason: string }) => `${field.path.join('.')} · ${field.reason}`).join('\n') : ''), fields)
          }
          return value
        })(),
        new Promise<never>((_resolve, reject) => { timer = setTimeout(() => { controller.abort(); reject(new ApiError(504, tr("서버 응답 시간이 초과됐습니다. 저장 결과를 확인한 뒤 다시 시도하세요."))) }, timeout) }),
      ])
    } catch (reason) {
      const retryable = !(reason instanceof ApiError) || [502, 503, 504].includes(reason.status)
      if (retryable && tracksIdentity && epoch !== sessionEpoch()) throw changed()
      if (method !== 'GET' || attempt >= 1 || !retryable) throw reason instanceof ApiError ? reason : new ApiError(0, tr("서버와 통신할 수 없습니다. 다시 시도하세요."))
    } finally { if (timer) clearTimeout(timer) }
  }
}
