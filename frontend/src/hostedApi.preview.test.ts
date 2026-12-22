import { describe, expect, it, vi } from 'vitest'
vi.mock('./http', () => ({ requestJson: vi.fn(async () => ({})) }))
vi.mock('./apiContract', () => ({ validResponse: () => true }))
import { api } from './hostedApi'
import { requestJson } from './http'

describe('preview authentication timeout', () => {
  it('gives only initial authentication/session requests extra time without retrying writes', async () => {
    for (const path of ['/auth/login', '/auth/activate', '/auth/reset']) {
      await api(path, 'POST', { synthetic: true })
      expect(requestJson).toHaveBeenLastCalledWith('/api/v1' + path, 'POST', { synthetic: true }, 'hosted', 35_000)
    }
    await api('/auth/session')
    expect(requestJson).toHaveBeenLastCalledWith('/api/v1/auth/session', 'GET', undefined, 'hosted', 35_000)
    await api('/workspace', 'PUT', { synthetic: true })
    expect(requestJson).toHaveBeenLastCalledWith('/api/v1/workspace', 'PUT', { synthetic: true }, 'hosted', 12_000)
  })
})
