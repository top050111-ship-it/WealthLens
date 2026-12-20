// @vitest-environment jsdom
/// <reference types="node" />
import { webcrypto } from 'node:crypto'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import App from './App'
import { forecast } from './model'
import type { ProjectionRequest } from './projection.worker'
import type { Profile } from './vault'

beforeEach(() => {
  vi.stubGlobal('crypto', webcrypto)
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('Worker', class {
    onmessage = (_: unknown) => {}
    postMessage({ plans, investment }: ProjectionRequest) {
      this.onmessage({ data: plans.map(plan => forecast(plan, investment)) })
    }
    terminate() {}
  })
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  window.scrollTo = vi.fn()
})
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

test('edits update the forecast, table, value basis and selected scenario', async () => {
  const user = userEvent.setup()
  render(<App />)
  const money = () => screen.getByRole('textbox', { name: '은퇴 후 월 생활비' })
  await user.clear(money())
  await user.type(money(), '345{Enter}')
  await screen.findByText('345만 원', {}, { timeout: 3000 })
  await user.click(screen.getByRole('button', { name: '표 보기' }))
  const table = screen.getByRole('table')
  const oldValue = table.textContent
  await user.click(screen.getByText('미래 가치'))
  expect(table.textContent).not.toEqual(oldValue)
  await user.click(screen.getByText('시나리오 비교'))
  await screen.findByText('시나리오 A')
  const apply = screen.getAllByText('설계에 적용')[0]
  await waitFor(() => expect(apply.hasAttribute('disabled')).toBe(false), { timeout: 4000 })
  await user.click(apply)
  expect((screen.getByRole('textbox', { name: '은퇴 나이' }) as HTMLInputElement).value).toBe('55')
}, 10000)

test('signup requires consent, saves an encrypted plan and restores it only after unlocking', async () => {
  let profile: Profile | null = null
  const requests: string[] = []
  vi.stubGlobal('fetch', async (_url: string, opts: RequestInit) => {
    if (opts.body) requests.push(String(opts.body))
    if (opts.method === 'POST') profile = { revision: '1', updatedAt: Date.now(), ciphertext: null }
    if (opts.method === 'PUT') {
      profile = { revision: '2', updatedAt: Date.now(), ciphertext: JSON.parse(String(opts.body)).ciphertext }
    }
    return Response.json({ profile })
  })
  const user = userEvent.setup()
  render(<App />)
  const phrase = 'only-for-a-synthetic-plan'
  await user.click(screen.getByText('계획 저장'))
  await user.click(await screen.findByText('동의하고 가입하기'))
  expect(requests.length).toBe(0)
  await user.click(screen.getByRole('checkbox'))
  await user.click(screen.getByText('동의하고 가입하기'))
  await user.type(await screen.findByLabelText('계획 암호 문구'), phrase)
  await user.type(screen.getByLabelText('암호 문구 확인'), phrase)
  await user.click(screen.getByText('암호화해 저장하기'))
  await screen.findByText('저장 완료', {}, { timeout: 3000 })
  expect(requests).toHaveLength(2)
  expect(requests.join('')).not.toMatch(/synthetic|spending|assets|retirement/)
  expect(JSON.parse(requests[1]).ciphertext).toMatch(/^v1\./)
  await user.click(screen.getByText('확인'))
  const age = screen.getByRole('textbox', { name: '현재 나이' }) as HTMLInputElement
  await user.clear(age)
  await user.type(age, '40{Enter}')
  await user.click(screen.getByRole('button', { name: '내 계정' }))
  await user.click(await screen.findByText('저장한 계획 불러오기'))
  const dialog = within(screen.getByRole('dialog'))
  await user.type(dialog.getByLabelText('계획 암호 문구'), phrase)
  await user.click(dialog.getByText('잠금 해제하고 불러오기'))
  await screen.findByText('불러옴', {}, { timeout: 3000 })
  expect(age.value).toBe('35')
}, 12000)

test('malformed vault response provides a retry instead of leaving account loading', async () => {
  vi.stubGlobal('fetch', async () => Response.json({ missingProfile: true }))
  const user = userEvent.setup(); render(<App />)
  await user.click(screen.getByRole('button', { name: '내 계정' }))
  expect(await screen.findByRole('button', { name: '다시 확인하기' })).toBeTruthy()
  expect(screen.getByRole('alert').textContent).toContain('응답 형식')
})
