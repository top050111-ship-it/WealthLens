import { t as tr } from './i18n'
import { ApiError } from './apiError'
import { sessionEpoch, sessionExpired } from './hostedState'

// Reads can be retried once. Mutations may have committed when a response is lost: never replay them.
export async function requestJson(url: string, method = 'GET', data?: object, tag = 'hosted', timeout = 12_000): Promise<unknown> {
  const epoch = sessionEpoch()
  for (let attempt = 0; ; attempt++) {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    try {
      return await Promise.race([
        (async () => {
          const response = await fetch(url, {
            method, mode: 'same-origin', referrerPolicy: typeof window!=='undefined'&&window.location.pathname==='/shared'?'no-referrer':'same-origin', cache: 'no-store', redirect: 'error', signal: controller.signal,
            headers: { 'Content-Type': 'application/json', 'X-WealthLens': tag }, body: data === undefined ? undefined : JSON.stringify(data),
          })
          if (controller.signal.aborted) throw new ApiError(504, tr("서버 응답 시간이 초과됐습니다. 저장 결과를 확인한 뒤 다시 시도하세요."))
          if (response.status === 401 && !['/api/v1/auth/login', '/api/v1/auth/activate', '/api/v1/auth/reset'].includes(url)) sessionExpired(epoch)
          if (response.status === 204) return undefined
          let value
          try { value = await response.json() }
          catch { throw new ApiError(502, tr("서버 응답 형식을 확인할 수 없습니다. 다시 시도하세요.")) }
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
      if (method !== 'GET' || attempt >= 1 || !retryable) throw reason instanceof ApiError ? reason : new ApiError(0, tr("서버와 통신할 수 없습니다. 다시 시도하세요."))
    } finally { if (timer) clearTimeout(timer) }
  }
}
