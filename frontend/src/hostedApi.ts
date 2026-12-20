import { sessionExpired } from './hostedState'
export class ApiError extends Error {
  constructor(readonly status: number, message: string, readonly errors: { path: (string | number)[], reason: string }[] = []) { super(message) }
}

export async function api<T>(url: string, method = 'GET', data?: object): Promise<T> {
  const response = await fetch('/api/v1' + url, {
    method, mode: 'same-origin', cache: 'no-store', redirect: 'error',
    headers: { 'Content-Type': 'application/json', 'X-WealthLens': 'hosted' },
    body: data === undefined ? undefined : JSON.stringify(data),
  })
  if (response.status === 401 && !url.startsWith('/auth/')) sessionExpired()
  if (response.status === 204) return undefined as T
  const value = await response.json()
  if (!response.ok) {
    const fields = Array.isArray(value.errors) ? value.errors.map((item: { path: (string | number)[], reason: string }) =>
      `${item.path.join('.')} · ${item.reason}`).join('\n') : ''
    throw new ApiError(response.status, (typeof value.detail === 'string' ? value.detail : '요청을 확인하세요.') + (fields ? '\n' + fields : ''), Array.isArray(value.errors) ? value.errors : [])
  }
  return value as T
}

export function errorMessage(reason: unknown) {
  return reason instanceof ApiError ? reason.message : '서버와 통신할 수 없습니다.'
}
