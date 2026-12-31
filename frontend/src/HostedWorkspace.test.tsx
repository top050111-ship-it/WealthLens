// @vitest-environment jsdom
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import HostedWorkspace from './HostedWorkspace'
import HostedForecast from './HostedForecast'
import type { Workbook } from './ledgerDraft'
import { ledgerBytesLimit } from './ledgerBackup'

const forecastInput = { version: 1, seed: 37, paths: 1000, years: 1, assets: [], correlations_bps: [], cashflows: [], goal: { month: 12, target_krw: 0 } }
const session = { email: 'synthetic@example.org', owner_id: 'synthetic-owner', expires_at: '2099-01-01T00:00:00Z' }
const blank = (): Workbook => ({ version: 1, as_of: '2026-12-20', spending_krw: null, concentration_bps: null,
  accounts: [], assets: [], buckets: [], liabilities: [], deposits: [], journal: [] })
let saved: { revision: string | null, workspace: ReturnType<typeof blank> | null, summary: null }
let override: (url: string, method: string, body: string) => Response | Promise<Response> | undefined
let requests: { url: string, method: string, body: string, owner?: string }[]
beforeEach(() => {
  saved = { revision: null, workspace: null, summary: null }; override = () => undefined; requests = []
  vi.stubGlobal('Worker', class { postMessage() {} terminate() {} })
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  window.scrollTo = vi.fn()
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  vi.stubGlobal('fetch', vi.fn(async (url: string, options: RequestInit) => {
    const method = options.method ?? 'GET', body = String(options.body ?? '')
    requests.push({ url, method, body, owner: new Headers(options.headers).get('X-WealthLens-Owner') ?? undefined })
    const response = override(url, method, body)
    if (response) return response
    if (url.endsWith('/auth/session')) return Response.json(session)
    if (url.endsWith('/auth/login')) return Response.json({ email: session.email, owner_id: session.owner_id })
    if (url.endsWith('/auth/sessions')) return Response.json([])
    if (url.endsWith('/workspace/export')) return Response.json({ workspace: saved.workspace,metadata:{basis:'saved',revision:saved.revision} })
    if (url.endsWith('/auth/logout')) return new Response(null, { status: 204 })
    if (url.endsWith('/workspace')) {
      if (method === 'PUT') saved = { revision: 'saved', workspace: JSON.parse(body).workspace, summary: null }
      return Response.json(saved)
    }
    if (url.endsWith('/workspace/merge-journal')) return Response.json({ workspace: JSON.parse(body).workspace, current: saved, forks: [] })
    if (url.endsWith('/workspace/validate')) return Response.json({ workspace: JSON.parse(body).workspace, journal_conflict: true, revision: null })
    if (url.endsWith('/forecasts')) return Response.json(method === 'GET' ? [] : { id: 'job', state: 'queued', result: null, submitted_at: '2026-12-20T00:00:00Z', input: forecastInput })
    if (url.endsWith('/forecasts/job')) return Response.json({ id: 'job', state: 'queued', result: null, submitted_at: '2026-12-20T00:00:00Z', input: forecastInput })
    if (url.endsWith('/tax/rules')) return Response.json({ status: 'missing_catalog', years: [], rules: [], rejected_count: 0, future_verified_years: [] })
    if (url.endsWith('/tax/evaluate')) return Response.json({ status: 'needs_rule', year: 2026 })
    if (url === '/api/profile') return Response.json({ profile: null })
    throw new Error('Unexpected request ' + method + ' ' + url)
  }))
})
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers() })
const button = (name: string) => screen.getByRole('button', { name })
const nav = (name: string) => within(screen.getByRole('navigation', { name: '장부 메뉴' })).getByRole('button', { name: new RegExp('^' + name + '( · 미저장)?$') })
async function start() {
  const user = userEvent.setup(); render(<HostedWorkspace />)
  await screen.findByLabelText('월 생활비 (원)'); return user
}
function unload() {
  const event = new Event('beforeunload', { cancelable: true }); window.dispatchEvent(event); return event.defaultPrevented
}
function backupFile(value: object) {
  const text = JSON.stringify(value), file = new File([text], 'synthetic.json', { type: 'application/json' })
  Object.defineProperty(file, 'text', { value: async () => text })
  Object.defineProperty(file, 'arrayBuffer', { value: async () => new TextEncoder().encode(text).buffer }); return file
}
async function fillTax(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText('세제 기준일'), '2026-12-20')
  await user.type(screen.getAllByLabelText('개설일').find(element => !element.closest('[hidden]'))!, '2023-01-01')
  await user.selectOptions(screen.getByLabelText('확인한 ISA 가입 유형', { exact: true }), 'standard')
  for (const input of screen.getAllByRole('textbox').filter(input => input.hasAttribute('data-money-input'))) await user.type(input, '0')
}

test('missing saved summary fields cannot clear an unsaved ledger draft', async () => {
  const user = await start()
  await user.type(screen.getByLabelText('월 생활비 (원)'), '456')
  override = (url, method) => url.endsWith('/workspace') && method === 'PUT'
    ? Response.json({ revision: 'synthetic', workspace: { ...blank(), spending_krw: 456 }, summary: {} }) : undefined
  await user.click(button('장부 저장'))
  expect((await screen.findByRole('alert')).textContent).toContain('응답 형식')
  expect((screen.getByLabelText('월 생활비 (원)') as HTMLInputElement).value).toBe('456')
  expect(unload()).toBe(true)
})

test('server recovery remains available for unreadable documents and downloads the original after reauthentication', async () => {
  const original = { version: 99, synthetic: '원문\u0001보존' }
  override = (url, method) => {
    if (url.endsWith('/workspace') && method === 'GET') return Response.json({ detail: '복구 필요' }, { status: 409 })
    if (url.endsWith('/workspace/history')) return Response.json({ current: { revision: 'old', supported: false, readable: false }, entries: [], max_entries: 10, retention_days: 30 })
    if (url.endsWith('/workspace/raw')) return Response.json({ revision: 'old', workspace: original })
  }
  const user = userEvent.setup()
  const create = vi.fn(() => 'blob:synthetic')
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: create, revokeObjectURL: vi.fn() }))
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  render(<HostedWorkspace />)
  await screen.findByText('복구 필요')
  await user.click(button('서버 복구 기록 확인'))
  await screen.findByText(/호환 버전을 확인할 때까지/)
  await user.click(button('현재 저장 원본 내려받기'))
  await user.type(screen.getByLabelText('장부 계정 암호'), 'synthetic-only-password')
  await user.click(button('재인증하고 내려받기'))
  await waitFor(() => expect(create).toHaveBeenCalledOnce())
  expect(JSON.parse(requests.find(row => row.url.endsWith('/workspace/raw'))!.body)).toEqual({ password: 'synthetic-only-password', revision: 'old' })
})

test('restores server history with the displayed revision and refreshes the ledger', async () => {
  const user = await start()
  override = (url, method) => {
    if (url.endsWith('/workspace/history')) return Response.json({ current: { revision: 'current', supported: true, readable: true }, max_entries: 10, retention_days: 30,
      entries: [{ revision: 'previous', saved_at: '2026-12-19T00:00:00Z', archived_at: '2026-12-20T00:00:00Z', document_hash: 'a'.repeat(64), schema_valid: true }] })
    if (url.endsWith('/workspace/restore') && method === 'POST') {
      saved = { revision: 'restored', workspace: { ...blank(), spending_krw: 456 }, summary: null }
      return Response.json(saved)
    }
  }
  await user.type(screen.getByLabelText('월 생활비 (원)'), '123')
  await user.click(button('서버 복구 기록 확인'))
  await user.click(await screen.findByRole('button', { name: '이 기록으로 복원' }))
  await user.type(screen.getByLabelText('장부 계정 암호'), 'synthetic-only-password')
  await user.click(button('재인증하고 복원'))
  await waitFor(() => expect((screen.getByLabelText('월 생활비 (원)') as HTMLInputElement).value).toBe('456'))
  expect(JSON.parse(requests.find(row => row.url.endsWith('/workspace/restore'))!.body)).toEqual({ password: 'synthetic-only-password', revision: 'current', source_revision: 'previous' })
  await waitFor(() => expect(unload()).toBe(false))
})

test('preserves ledger form, forecast JSON, tax values and results, retirement plan and portfolio across hosted tabs', async () => {
  const user = await start(); expect(unload()).toBe(false)
  await user.type(screen.getByLabelText('이름'), '미저장 합성 계좌')
  await user.click(nav('다자산 전망'))
  await user.clear(screen.getByLabelText('자산군·상관·현금흐름 JSON'))
  await user.type(screen.getByLabelText('자산군·상관·현금흐름 JSON'), 'synthetic draft')
  await user.click(nav('세제 검토')); await fillTax(user); await user.click(button('세제 예상액 계산'))
  await screen.findByText('2026년 입력 날짜에 사용할 검증된 규칙이 없습니다.')
  await user.click(nav('은퇴 계산기'))
  const age = screen.getByRole('textbox', { name: '현재 나이' })
  await user.clear(age); await user.type(age, '42{Enter}')
  await user.click(button('내 포트폴리오')); await user.click(button('예시 포트폴리오 불러오기'))
  await user.click(nav('장부'))
  expect((screen.getByLabelText('이름') as HTMLInputElement).value).toBe('미저장 합성 계좌')
  expect(unload()).toBe(true)
  await user.click(nav('다자산 전망'))
  expect((screen.getByLabelText('자산군·상관·현금흐름 JSON') as HTMLTextAreaElement).value).toBe('synthetic draft')
  await user.click(nav('세제 검토'))
  expect((screen.getByLabelText('세제 기준일') as HTMLInputElement).value).toBe('2026-12-20')
  expect(screen.getByText('2026년 입력 날짜에 사용할 검증된 규칙이 없습니다.')).toBeTruthy()
  await user.click(nav('은퇴 계산기'))
  expect(screen.queryByRole('button', { name: '예시 포트폴리오 불러오기' })).toBeNull()
  expect(screen.getByRole('button', { name: '현금·상관 수정' })).toBeTruthy()
  await user.click(button('은퇴 설계'))
  expect((screen.getByRole('textbox', { name: '현재 나이' }) as HTMLInputElement).value).toBe('42')
  expect(requests.filter(request => request.url.endsWith('/workspace')).length).toBeGreaterThanOrEqual(1)
})

test('warns on dirty unload, reread, logout and deletion; successful save clears dirty', async () => {
  const user = await start(); await user.type(screen.getByLabelText('월 생활비 (원)'), '123')
  expect(unload()).toBe(true); vi.mocked(window.confirm).mockReturnValue(false)
  await user.click(button('저장본 다시 읽기')); await user.click(button('장부 계정 로그아웃'))
  expect(requests.filter(request => request.url.endsWith('/auth/logout'))).toHaveLength(0)
  expect((screen.getByLabelText('월 생활비 (원)') as HTMLInputElement).value).toBe('123')
  await user.click(nav('계정 설정'))
  await user.type(screen.getByLabelText('삭제 확인용 계정 암호'), 'synthetic-only-password')
  await user.type(screen.getByLabelText('확인 문구 DELETE'), 'DELETE'); await user.click(button('계정과 데이터 영구 삭제'))
  expect(requests.some(request => request.method === 'DELETE')).toBe(false)
  await user.click(nav('장부')); await user.click(button('장부 저장'))
  await waitFor(() => expect(unload()).toBe(false))
})

test.each([409, 413, 422])('locks navigation during delayed PUT, preserving %i failure and draft', async status => {
  let finish!: (response: Response) => void
  override = (url, method) => url.endsWith('/workspace') && method === 'PUT' ? new Promise(resolve => { finish = resolve }) : undefined
  const user = await start(); await user.type(screen.getByLabelText('월 생활비 (원)'), '321'); await user.click(button('장부 저장'))
  expect((nav('다자산 전망') as HTMLButtonElement).disabled).toBe(true)
  expect((button('장부 계정 로그아웃') as HTMLButtonElement).disabled).toBe(true)
  finish(Response.json({ detail: '합성 저장 실패 ' + status }, { status })); await screen.findByRole('alert')
  await user.click(nav('다자산 전망')); await user.click(nav('장부'))
  expect(screen.getByRole('alert').textContent).toContain(String(status))
  expect((screen.getByLabelText('월 생활비 (원)') as HTMLInputElement).value).toBe('321')
})

test.each(['ledger', 'forecast', 'tax', 'vault'] as const)('%s 401 restores the same pane and drafts after common reauthentication', async pane => {
  const user = await start(); await user.type(screen.getByLabelText('월 생활비 (원)'), '765')
  const endpoint = { ledger: '/workspace', forecast: '/forecasts', tax: '/tax/evaluate', vault: '/api/profile' }[pane]
  let failed = false
  override = (url, method) => {
    if (!failed && url.endsWith(endpoint) && (method !== 'GET' || pane === 'vault')) {
      failed = true; return Response.json({ detail: 'expired' }, { status: 401 })
    }
  }
  if (pane === 'ledger') await user.click(button('장부 저장'))
  if (pane === 'forecast') { await user.click(nav('다자산 전망')); await user.click(button('전망 실행')) }
  if (pane === 'tax') { await user.click(nav('세제 검토')); await fillTax(user); await user.click(button('세제 예상액 계산')) }
  if (pane === 'vault') { await user.click(nav('은퇴 계산기')); await user.click(button('내 계정')) }
  await screen.findByRole('heading', { name: '세션 만료 · 다시 로그인' }); expect(unload()).toBe(true)
  await user.type(screen.getByLabelText('계정 암호'), 'synthetic-only-password'); await user.click(button('로그인'))
  await screen.findByText(/다시 로그인했습니다/)
  if (pane === 'vault') await user.click(button('닫기'))
  const title = { ledger: '장부', forecast: '다자산 전망', tax: '세제 검토', vault: '은퇴 계산기' }[pane]
  expect(nav(title).getAttribute('aria-pressed')).toBe('true')
  if (pane === 'tax') expect((screen.getByLabelText('세제 기준일') as HTMLInputElement).value).toBe('2026-12-20')
  await user.click(nav('장부'))
  expect((screen.getByLabelText('월 생활비 (원)') as HTMLInputElement).value).toBe('765')
})

test('invalid backup shows field location without replacing draft', async () => {
  const user = await start(); await user.type(screen.getByLabelText('월 생활비 (원)'), '123')
  override = url => url.endsWith('/workspace/validate') ? Response.json({ detail: '검증 실패', errors: [
    { path: ['body', 'workspace', 'assets', 0, 'account_id'], reason: '연결 확인' },
  ] }, { status: 422 }) : undefined
  await user.upload(screen.getByLabelText('장부 JSON 백업'), backupFile(blank()))
  expect((await screen.findByRole('alert')).textContent).toContain('workspace.assets.0.account_id')
  expect((screen.getByLabelText('월 생활비 (원)') as HTMLInputElement).value).toBe('123')
  expect(screen.queryByRole('button', { name: '백업을 초안에 적용' })).toBeNull()
})

test('validated backup previews all counts, date and journal warning, and undo restores draft', async () => {
  const user = await start(); await user.type(screen.getByLabelText('월 생활비 (원)'), '123')
  await user.upload(screen.getByLabelText('장부 JSON 백업'), backupFile({ ...blank(), spending_krw: 456 }))
  await screen.findByRole('button', { name: '백업을 초안에 적용' })
  expect(screen.getByText(/기준일 2026-12-20 · 계좌 0개 · 자산 0개 · 버킷 0개 · 부채 0개 · 예적금 계약 0개 · 가설 저널 0개/)).toBeTruthy()
  expect(screen.getByRole('alert').textContent).toContain('409')
  await user.click(button('백업을 초안에 적용'))
  expect((screen.getByLabelText('월 생활비 (원)') as HTMLInputElement).value).toBe('456')
  await user.click(button('백업 적용 되돌리기'))
  expect((screen.getByLabelText('월 생활비 (원)') as HTMLInputElement).value).toBe('123')
})

test('B1 editing inputs invalidates a validated backup preview', async () => {
  const user = await start()
  await user.upload(screen.getByLabelText('장부 JSON 백업'), backupFile(blank()))
  await screen.findByRole('button', { name: '백업을 초안에 적용' })
  await user.type(screen.getByLabelText('월 생활비 (원)'), '12345')
  expect((screen.getByLabelText('월 생활비 (원)') as HTMLInputElement).value).toBe('12,345')
  expect(document.activeElement).toBe(screen.getByLabelText('월 생활비 (원)'))
  expect(screen.queryByRole('button', { name: '백업을 초안에 적용' })).toBeNull()
  expect(screen.getByText(/입력 변경됨/)).toBeTruthy()
})

test('P1 v2 migration is previewed before write and enables preserving detail editor', async () => {
  const user = await start()
  override = url => url.endsWith('/workspace/migrate') ? Response.json({ revision: null, workspace: { ...blank(), version: 2 }, report: { confirmed: 0, inferred: 0, needs_review: 0, defaults: '미확인 값은 null', losses: [], net_worth_delta_krw: 0 } }) : undefined
  await user.click(button('v2 변환 미리보기'))
  await screen.findByText(/v1 → v2/)
  expect(requests.filter(row => row.method === 'PUT')).toHaveLength(0)
  await user.click(button('백업을 초안에 적용'))
  await screen.findByText('장부 v2 상세 입력')
  expect(screen.queryByLabelText('이름')).toBeNull()
  expect((screen.getByLabelText('가져올 CSV의 계좌') as HTMLSelectElement).disabled).toBe(true)
  expect((screen.getByLabelText('자산 CSV') as HTMLInputElement).disabled).toBe(true)
  expect((screen.getByLabelText('장부 JSON 백업') as HTMLInputElement).disabled).toBe(false)
  await user.click(button('장부 저장'))
  await screen.findByText('장부를 저장했습니다.')
  expect(JSON.parse(requests.find(row => row.method === 'PUT')!.body).workspace.version).toBe(2)
})

test('B5 successful save removes the backup undo action', async () => {
  const user = await start()
  await user.upload(screen.getByLabelText('장부 JSON 백업'), backupFile({ ...blank(), spending_krw: 456 }))
  await user.click(await screen.findByRole('button', { name: '백업을 초안에 적용' }))
  expect(button('백업 적용 되돌리기')).toBeTruthy()
  await user.click(button('장부 저장'))
  await screen.findByText('장부를 저장했습니다.')
  expect(screen.queryByRole('button', { name: '백업 적용 되돌리기' })).toBeNull()
})

test('B5 CSV uses its own undo label and save removes it', async () => {
  saved = { revision: 'r', summary: null, workspace: { ...blank(), accounts: [{ id: 'a', name: '합성', institution: '합성', type: 'general', opened: '2020-01-01', maturity: null }] } }
  const user = await start()
  await user.selectOptions(screen.getByLabelText('가져올 CSV의 계좌'), 'a')
  const text = 'asset_code,name,type,currency,minor_value,valuation_date\nSYN,합성 현금,cash,KRW,1,2026-12-20\n'
  const file = new File([text], 'synthetic.csv', { type: 'text/csv' })
  Object.defineProperty(file, 'arrayBuffer', { value: async () => new TextEncoder().encode(text).buffer })
  await user.upload(screen.getByLabelText('자산 CSV'), file)
  await user.click(await screen.findByRole('button', { name: 'CSV를 초안에 적용' }))
  expect(await screen.findByRole('button', { name: 'CSV 적용 되돌리기' })).toBeTruthy()
  expect(screen.queryByRole('button', { name: '백업 적용 되돌리기' })).toBeNull()
  await user.click(button('장부 저장'))
  await screen.findByText('장부를 저장했습니다.')
  expect(screen.queryByRole('button', { name: 'CSV 적용 되돌리기' })).toBeNull()
})

test('B6 editing clears obsolete 422 field locations', async () => {
  saved = { revision: 'r', summary: null, workspace: { ...blank(), accounts: [{ id: 'a', name: '합성', institution: '합성', type: 'general', opened: '2020-01-01', maturity: null }] } }
  const user = await start()
  override = (url, method) => url.endsWith('/workspace') && method === 'PUT' ? Response.json({ detail: 'synthetic 422', errors: [{ path: ['body', 'workspace', 'accounts', 0, 'name'], reason: 'synthetic' }] }, { status: 422 }) : undefined
  await user.click(button('장부 저장')); await screen.findByRole('alert')
  await user.click(button('수정'))
  await user.type(screen.getByLabelText('이름'), '수정')
  expect(screen.getByLabelText('이름').getAttribute('aria-invalid')).toBe('false')
})

test('B6 removing a row cannot move its old 422 marker onto the next row', async () => {
  const row = { id: 'a', name: '첫 합성 계좌', institution: '합성', type: 'general', opened: '2020-01-01', maturity: null }
  saved = { revision: 'r', summary: null, workspace: { ...blank(), accounts: [row, { ...row, id: 'b', name: '둘째 합성 계좌' }] } }
  const user = await start()
  override = (url, method) => url.endsWith('/workspace') && method === 'PUT' ? Response.json({ detail: 'synthetic', errors: [{ path: ['body', 'workspace', 'accounts', 0, 'name'], reason: 'synthetic' }] }, { status: 422 }) : undefined
  await user.click(button('장부 저장')); await screen.findByRole('alert')
  await user.click(screen.getAllByRole('button', { name: '제거' })[0])
  expect(screen.getByText('둘째 합성 계좌', { selector: 'strong' }).closest('li')?.classList.contains('invalid-row')).toBe(false)
})

test('B9 invalid root values block save before network submission', async () => {
  const user = await start()
  await user.type(screen.getByLabelText('월 생활비 (원)'), '100000000001')
  expect((button('장부 저장') as HTMLButtonElement).disabled).toBe(true)
  expect(screen.getByRole('alert').textContent).toContain('생활비')
  expect(requests.filter(row => row.method === 'PUT')).toHaveLength(0)
})

test('B2 failed forecast polling retries and provides manual refresh', async () => {
  const user = userEvent.setup(); const view = render(<HostedForecast />)
  await user.click(button('전망 실행'))
  await waitFor(() => expect((button('전망 실행') as HTMLButtonElement).disabled).toBe(false))
  override = url => url.endsWith('/forecasts/job') ? Response.json({ detail: 'synthetic poll failure' }, { status: 500 }) : undefined
  vi.useFakeTimers(); view.rerender(<HostedForecast active={false} />); view.rerender(<HostedForecast />)
  await act(async () => { await vi.advanceTimersByTimeAsync(1600) })
  expect(screen.getByText(/자동으로 다시 조회/)).toBeTruthy()
  expect(button('선택 작업 새로고침')).toBeTruthy()
  override = () => undefined
  const count = requests.length
  await act(async () => { await vi.advanceTimersByTimeAsync(1600) })
  expect(requests.length).toBeGreaterThan(count)
  expect(screen.queryByText(/자동으로 다시 조회/)).toBeNull()
})

test('oversized backup reports current and allowed bytes before network validation', async () => {
  const user = await start(), file = backupFile(blank())
  Object.defineProperty(file, 'size', { value: ledgerBytesLimit + 1 })
  await user.upload(screen.getByLabelText('장부 JSON 백업'), file)
  expect((await screen.findByRole('alert')).textContent).toContain('16,777,217B / 허용 16,777,216B')
  expect(requests.some(request => request.url.endsWith('/workspace/validate'))).toBe(false)
})

test('forecast stops hidden polling and retains selected job', async () => {
  const user = userEvent.setup(), view = render(<HostedForecast />)
  await user.click(button('전망 실행')); await waitFor(() => expect((button('전망 실행') as HTMLButtonElement).disabled).toBe(false))
  vi.useFakeTimers(); await vi.advanceTimersByTimeAsync(1600)
  const count = requests.length
  view.rerender(<HostedForecast active={false} />); await vi.advanceTimersByTimeAsync(6000)
  expect(requests.length).toBe(count)
  view.rerender(<HostedForecast />); await vi.advanceTimersByTimeAsync(1600)
  expect(requests.length).toBeGreaterThan(count); expect(screen.getByText('대기', { selector: 'p' })).toBeTruthy()
})

test('forecast selection and comparison survive a tab round trip', async () => {
  const listing = ['first', 'second'].map(id => ({ id, state: 'completed', submitted_at: '2026-12-20T01:00:00Z' }))
  const range = { p10: 1, p25: 2, p50: 3, p75: 4, p90: 5 }
  override = url => {
    if (url.endsWith('/forecasts')) return Response.json(listing)
    if (/\/forecasts\/(first|second)$/.test(url)) return Response.json({
      ...listing.find(row => url.endsWith(row.id)), input: forecastInput, result: { version: 1, seed: 37, paths: 1000, fully_funded_paths: 1000,
        goal: { ...range, month: 12, target_krw: 10, reached_paths: 500 }, distribution: [{ ...range, year: 0 }] },
    })
  }
  const user = await start(); await user.click(nav('다자산 전망'))
  await user.click((await screen.findAllByRole('button', { name: '열기' }))[0])
  await user.click(screen.getAllByRole('button', { name: '비교로 지정' })[1])
  await screen.findByText(/비교 작업 · 목표/)
  await user.click(nav('세제 검토')); await user.click(nav('다자산 전망'))
  expect(screen.getByText(/비교 작업 · 목표/)).toBeTruthy()
  expect(screen.getByRole('table', { name: '다자산 전망 분포' })).toBeTruthy()
})

test('reauthentication cannot expose a retained draft to another account ID', async () => {
  const user = await start(); await user.type(screen.getByLabelText('월 생활비 (원)'), '123')
  override = (url, method) => url.endsWith('/workspace') && method === 'PUT' ? Response.json({ detail: 'expired' }, { status: 401 }) : undefined
  await user.click(button('장부 저장')); await screen.findByRole('heading', { name: '세션 만료 · 다시 로그인' })
  override = url => url.endsWith('/auth/session') ? Response.json({ ...session, owner_id: 'different-owner' }) : url.endsWith('/auth/login') ? Response.json({ email: session.email, owner_id: 'different-owner' }) : undefined
  await user.type(screen.getByLabelText('계정 암호'), 'synthetic-only-password'); await user.click(button('로그인'))
  await screen.findByText('초안을 보존한 원래 계정으로 로그인하세요. 다른 계정에는 복원할 수 없습니다.')
  expect(screen.queryByRole('heading', { name: '내 장부' })).toBeNull()
  expect(unload()).toBe(true)
  expect(requests.filter(request => request.url.endsWith('/auth/logout'))).toHaveLength(0)
})

test('expiration closes the portfolio dialog and reopens its unsaved form only after reauthentication', async () => {
  const user = await start(); await user.click(nav('은퇴 계산기')); await user.click(button('내 포트폴리오'))
  await user.click(button('현금·상관 수정'))
  const cash = screen.getByLabelText('보유 현금 (원)')
  await user.clear(cash); await user.type(cash, '987')
  expect(unload()).toBe(true)
  window.dispatchEvent(new Event('wealthlens:session-expired'))
  await screen.findByRole('heading', { name: '세션 만료 · 다시 로그인' })
  expect((screen.getByRole('dialog', { hidden: true }) as HTMLDialogElement).open).toBe(false)
  await user.type(screen.getByLabelText('계정 암호'), 'synthetic-only-password'); await user.click(button('로그인'))
  await screen.findByRole('dialog')
  expect((screen.getByLabelText('보유 현금 (원)') as HTMLInputElement).value).toBe('987')
})

test('409 recovery previews latest changes and re-applies without discarding draft', async () => {
  const user = await start(); await user.type(screen.getByLabelText('월 생활비 (원)'), '123')
  const asOf = (screen.getByLabelText('기준일') as HTMLInputElement).value
  override = (url, method) => {
    if (url.endsWith('/workspace') && method === 'PUT') return Response.json({ detail: '합성 충돌' }, { status: 409 })
    if (url.endsWith('/workspace') && method === 'GET') return Response.json({ revision: 'latest', workspace: { ...blank(), as_of: asOf, spending_krw: 999 }, summary: null })
  }
  await user.click(button('장부 저장')); await screen.findByRole('region', { name: '장부 충돌 복구' })
  expect(screen.getByText(/루트 설정 · 신규 0 · 변경 1 · 제거 0/)).toBeTruthy()
  expect(screen.getByText(new RegExp('최신본 설정 · 기준일 ' + asOf + ' · 월 생활비 999원'))).toBeTruthy()
  expect((screen.getByLabelText('월 생활비 (원)') as HTMLInputElement).value).toBe('123')
  await user.click(button('최신본 위에 내 초안 재적용'))
  await screen.findByText(/복원 분기 0개를 병합/)
  expect((screen.getByLabelText('월 생활비 (원)') as HTMLInputElement).value).toBe('123')
  expect(unload()).toBe(true)
})

test.each(['same-row', 'new-and-remove', 'journal'] as const)('discard remounts form and clears dirty state: %s', async variant => {
  const account = { id: 'first', name: '원래 합성 계좌', institution: '합성 기관', type: 'general', opened: '2020-01-01', maturity: null }
  const entry = { id: 'entry', version: 1, title: '원래 합성 저널', hypothesis: '합성 가설', revisit_condition: '합성 조건', as_of: '2026-12-20', conclusion: 'open' }
  saved = { revision: 'r', summary: null, workspace: { ...blank(), accounts: [account], journal: [entry] } }
  const user = await start()
  if (variant === 'journal') await user.selectOptions(screen.getByLabelText('항목 종류'), 'journal')
  const label = variant === 'journal' ? '제목' : '이름'
  const edit = variant === 'journal' ? '후속 기록' : '수정'
  if (variant !== 'new-and-remove') await user.click(button(edit))
  await user.type(screen.getByLabelText(label), '버릴 입력')
  expect(unload()).toBe(true)
  await user.click(button(variant === 'new-and-remove' ? '제거' : edit))
  expect((screen.getByLabelText(label) as HTMLInputElement).value).toBe(variant === 'new-and-remove' ? '' : variant === 'journal' ? entry.title : account.name)
  if (variant !== 'new-and-remove') await waitFor(() => expect(unload()).toBe(false))
  else {
    expect(unload()).toBe(true) // removal itself is still an unsaved document change
    expect((button('장부 저장') as HTMLButtonElement).disabled).toBe(false)
  }
})

test.each([null, { id: 42 }, { id: 'row', name: ['invalid'] }])('rejects malformed nested ledger rows without losing draft: %j', async row => {
  const user = await start()
  await user.type(screen.getByLabelText('월 생활비 (원)'), '789')
  override = (url, method) => url.endsWith('/workspace') && method === 'PUT'
    ? Response.json({ revision: 'r', workspace: { ...blank(), accounts: [row] }, summary: null }) : undefined
  await user.click(button('장부 저장'))
  expect((await screen.findByRole('alert')).textContent).toContain('응답 형식')
  expect((screen.getByLabelText('월 생활비 (원)') as HTMLInputElement).value).toBe('789')
  expect(unload()).toBe(true)
})

test('journal shows capacity and permits removing only an unpublished latest draft', async () => {
  const user = await start(); await user.selectOptions(screen.getByLabelText('항목 종류'), 'journal')
  expect(screen.getByText('저널 잔여 500/500개')).toBeTruthy()
  await user.type(screen.getByLabelText('제목'), '합성 초안')
  await user.type(screen.getByLabelText('가설'), '합성 가설'); await user.type(screen.getByLabelText('재검토 조건'), '합성 조건')
  await user.selectOptions(screen.getByLabelText('판단'), 'open'); await user.click(button('초안에 추가'))
  expect(screen.getByText('저널 잔여 499/500개')).toBeTruthy()
  await user.click(button('제거')); expect(screen.getByText('저널 잔여 500/500개')).toBeTruthy()
})

test('replacing the workbook resets an untouched edit, preventing an old row from overwriting a new one', async () => {
  const account = (id: string, name: string) => ({ id, name, institution: '합성 기관', type: 'general', opened: '2020-01-01', maturity: null })
  saved = { revision: 'old', summary: null, workspace: { ...blank(), accounts: [account('first', '기존 첫 계좌'), account('second', '기존 둘째 계좌')] } }
  const user = await start(); await user.click(screen.getAllByRole('button', { name: '수정' })[0])
  expect((screen.getByLabelText('이름') as HTMLInputElement).value).toBe('기존 첫 계좌')
  await user.upload(screen.getByLabelText('장부 JSON 백업'), backupFile({ ...blank(), accounts: [account('replacement', '가져온 새 계좌')] }))
  await user.click(await screen.findByRole('button', { name: '백업을 초안에 적용' }))
  await waitFor(() => expect((screen.getByLabelText('이름') as HTMLInputElement).value).toBe(''))
  expect(screen.getByText('가져온 새 계좌', { selector: 'strong' })).toBeTruthy()
  expect(screen.queryByText('기존 첫 계좌', { selector: 'strong' })).toBeNull()
})

test('summary displays debt interest, negative amortization and past maturity warnings', async () => {
  override = (url, method) => url.endsWith('/workspace') && method === 'GET' ? Response.json({ revision: 'r', workspace: blank(), summary: {
    known_assets_krw: 0, total_debt_krw: 100, net_worth_krw: -100, cash_months: null, missing_valuations: [], valued_by_type_krw: {}, buckets: [], deposit_maturities: [], concentrated: [], concentration_applicable: false,
    next_debt_payments: [{ id: 'debt', name: '합성 대출', maturity: '2020-01-01', interest_krw: 10, principal_paid_krw: 0, balance_after_krw: 105, negative_amortization: true, past_due: true }],
  } }) : undefined
  await start()
  expect(screen.getByText(/역상각: 상환액이 이자보다 적습니다/)).toBeTruthy()
  expect(screen.getByText(/부채 만기일이 지났습니다/)).toBeTruthy()
})

test('draft export requires reauthentication and saved export describes its actual basis',async()=>{
 const user=await start()
 await user.click(button('미저장 초안 파일 내려받기'))
 expect(screen.getByRole('dialog').textContent).toContain('미저장 장부 초안')
 expect(requests.some(r=>r.url.endsWith('/workspace/export'))).toBe(false)
 await user.click(button('취소'))
 await user.click(button('장부 파일 내려받기'))
 expect(screen.getByRole('dialog').textContent).toContain('서버에 저장된 장부만')
 expect(requests.some(r=>r.url.endsWith('/workspace/export'))).toBe(false)
})

test('only a server-confirmed administrator can see the invite form and the code is discarded on leaving', async () => {
  const user = await start()
  await user.click(nav('계정 설정'))
  expect(screen.queryByRole('heading', { name:'관리자 · 초대 코드 발급' })).toBeNull()
  cleanup()

  const code = 'a'.repeat(43)
  override = url => {
    if (url.endsWith('/auth/session')) return Response.json({ ...session, can_issue_invites: true })
    if (url.endsWith('/auth/admin/invitations')) return Response.json({ code, expires_at: '2099-01-01T00:00:00Z' }, { status: 201 })
  }
  const operator = await start()
  await operator.click(nav('계정 설정'))
  await operator.type(screen.getByLabelText('초대받을 이메일'), 'guest@example.org')
  await operator.type(screen.getByLabelText('관리자 계정 암호'), 'synthetic phrase')
  await operator.click(button('초대 코드 발급'))
  expect((await screen.findByLabelText('발급한 초대 코드') as HTMLInputElement).value).toBe(code)
  expect(requests.find(row => row.url.endsWith('/auth/admin/invitations'))).toMatchObject({
    method:'POST', body:JSON.stringify({ email:'guest@example.org', password:'synthetic phrase' }),
  })
  expect(localStorage.getItem(code)).toBeNull()
  expect(sessionStorage.getItem(code)).toBeNull()
  await operator.click(nav('장부'))
  expect(screen.queryByDisplayValue(code)).toBeNull()
  await operator.click(nav('계정 설정'))
  expect(screen.queryByDisplayValue(code)).toBeNull()
  expect(screen.getByLabelText('초대받을 이메일')).toBeTruthy()
})

test('logged-in user can confirm a bound email change and is asked to sign in again', async () => {
  const user = await start()
  const code = 'b'.repeat(43)
  override = (url, method) => url.endsWith('/auth/email-change') && method === 'POST'
    ? new Response(null, { status:204 }) : undefined
  await user.click(nav('계정 설정'))
  await user.type(screen.getByLabelText('받은 이메일 변경 코드'), code)
  await user.type(screen.getByLabelText('이메일 변경 확인용 계정 암호'), 'synthetic phrase')
  await user.click(button('이메일 변경하고 로그아웃'))
  await screen.findByText('이메일을 변경했습니다. 새 이메일과 기존 암호로 다시 로그인하세요.')
  expect(screen.getByRole('heading', { name:'WealthLens 계정' })).toBeTruthy()
  expect(screen.queryByDisplayValue(code)).toBeNull()
  expect(requests.find(row => row.url.endsWith('/auth/email-change'))).toMatchObject({
    method:'POST', body:JSON.stringify({ code, password:'synthetic phrase' }),
  })
})


test('clearing temporary tax inputs releases the email change guard without a save', async () => {
  const user = await start()
  await user.click(nav('세제 검토'))
  await fillTax(user)
  await user.click(button('세제 예상액 계산'))
  await screen.findByText(/검증된 규칙이 없습니다/)
  await user.click(nav('계정 설정'))
  expect((button('이메일 변경하고 로그아웃') as HTMLButtonElement).disabled).toBe(true)
  await user.click(nav('세제 검토'))
  await user.click(button('세제 임시 입력·결과 지우기'))
  expect((screen.getByLabelText('세제 기준일') as HTMLInputElement).value).toBe('')
  expect(screen.queryByText(/검증된 규칙이 없습니다/)).toBeNull()
  await user.click(nav('계정 설정'))
  expect((button('이메일 변경하고 로그아웃') as HTMLButtonElement).disabled).toBe(false)
  expect(requests.some(row => row.method === 'PUT')).toBe(false)
})

test('configured admin step-up sends and then clears the authenticator code', async () => {
  override = url => {
    if (url.endsWith('/auth/session')) return Response.json({ ...session, can_issue_invites: true, admin_totp_required: true })
    if (url.endsWith('/auth/admin/invitations')) return Response.json({ detail: '다시 시도하세요.' }, { status: 403 })
  }
  const user = await start()
  await user.click(nav('계정 설정'))
  const otp = screen.getByLabelText('관리자 인증 앱 코드') as HTMLInputElement
  await user.type(screen.getByLabelText('초대받을 이메일'), 'guest@example.org')
  await user.type(screen.getByLabelText('관리자 계정 암호'), 'synthetic phrase')
  await user.type(otp, '012345')
  await user.click(button('초대 코드 발급'))
  await screen.findByText('다시 시도하세요.')
  expect(otp.value).toBe('')
  expect(requests.find(row => row.url.endsWith('/auth/admin/invitations'))?.body).toContain('"totp":"012345"')
})


test('stale tab keeps its draft and rejects another account instead of merging against it', async () => {
  const user = await start()
  await user.type(screen.getByLabelText('월 생활비 (원)'), '4321')
  let serverOwner = 'another-account'
  override = (url, method) => {
    const req = requests.at(-1)!
    if (url.endsWith('/workspace') && req.owner !== serverOwner) return Response.json({ detail: '로그인이 필요합니다.' }, { status: 401 })
    if (url.endsWith('/auth/login')) {
      serverOwner = session.owner_id
      return Response.json({ email: session.email, owner_id: session.owner_id })
    }
    if (url.endsWith('/auth/session') && req.owner && req.owner !== serverOwner) return Response.json({ detail: '로그인이 필요합니다.' }, { status: 401 })
  }
  const before = requests.filter(row => row.url.endsWith('/workspace') && row.method === 'GET').length
  await user.click(button('장부 저장'))
  await screen.findByRole('heading', { name: '세션 만료 · 다시 로그인' })
  expect(requests.at(-1)).toMatchObject({ method: 'PUT', owner: session.owner_id })
  expect(requests.filter(row => row.url.endsWith('/workspace') && row.method === 'GET')).toHaveLength(before)
  expect(screen.queryByRole('region', {name:'장부 충돌 복구'})).toBeNull()
  await user.type(screen.getByLabelText('계정 암호'), 'synthetic-only-password')
  await user.click(button('로그인'))
  await screen.findByRole('heading', { name: '내 장부' })
  expect(requests.filter(row => row.url.endsWith('/auth/session')).at(-1)?.owner).toBe(session.owner_id)
  expect((screen.getByLabelText('월 생활비 (원)') as HTMLInputElement).value.replaceAll(',', '')).toBe('4321')
  await user.click(button('장부 저장'))
  await screen.findByText('장부를 저장했습니다.')
  expect(saved.workspace?.spending_krw).toBe(4321)
})
