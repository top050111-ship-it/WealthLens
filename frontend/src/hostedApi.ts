import { t as tr } from './i18n'
import { ApiError } from './apiError'
import { requestJson } from './http'
export { ApiError } from './apiError'
import { validResponse } from './apiContract'
export { validResponse } from './apiContract'
export async function api<T>(url: string, method = 'GET', data?: object, expectedOwner?: string): Promise<T> {
  const value = await requestJson('/api/v1' + url, method, data, 'hosted', 12_000, expectedOwner)
  if (!validResponse(url, method, value)) throw new ApiError(502, tr("서버 응답 형식을 확인할 수 없습니다. 다시 시도하세요."))
  return value as T
}
export function errorMessage(reason: unknown) { return reason instanceof ApiError ? reason.message : tr("서버와 통신할 수 없습니다.") }
