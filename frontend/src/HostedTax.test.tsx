// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import HostedTax from './HostedTax'
const catalog = { status: 'available', years: [2026], rules: [{ kind: 'isa', year: 2026, version: 'synthetic' }], rejected_count: 0, future_verified_years: [] }
afterEach(() => { cleanup(); vi.unstubAllGlobals() })
test('B14 partial-year rules show one available year and separate effective periods', async () => {
  const rules = [{ kind: 'isa', year: 2024, version: 'a', effective_from: '2024-01-01', effective_to: '2024-06-30' },
    { kind: 'isa', year: 2024, version: 'b', effective_from: '2024-07-01', effective_to: '2024-12-31' }]
  vi.stubGlobal('fetch', async (url: string) => Response.json(url.endsWith('/tax/rules') ? { ...catalog, years: [2024], rules } : { revision: null, summary: null, workspace: null }))
  const user = userEvent.setup(); render(<HostedTax />)
  await screen.findByText('평가 가능한 연도: 2024')
  expect(screen.getByText(/2024-01-01 ~ 2024-06-30/)).toBeTruthy()
  await user.click(screen.getByRole('button', { name: '연금저축·IRP·DC' }))
  expect((screen.getByLabelText('종합소득금액 (원)') as HTMLInputElement).disabled).toBe(true)
})
async function setup(status: 'needs_rule' | 'estimated' | 'unavailable') {
  vi.stubGlobal('fetch', async (url: string) => {
    if (url.endsWith('/tax/rules')) return status === 'unavailable' ? Response.json({ detail: '합성 규칙 조회 실패' }, { status: 503 }) : Response.json(catalog)
    if (url.endsWith('/workspace')) return Response.json({ revision: null, summary: null, workspace: { version: 1, as_of: '2026-12-20', spending_krw: null, concentration_bps: null, assets: [], buckets: [], deposits: [], liabilities: [], journal: [], accounts: [{ id: 'isa', name: '합성 ISA', institution: '합성 기관', type: 'isa', opened: '2023-01-01', isa_variant: 'reduced' }] } })
    return Response.json(status === 'needs_rule' ? { status, year: 2026, reason: 'year_unavailable' } : { status: 'estimated', rule: { id: 'synthetic', version: '1', verified_at: '2026-01-01', official_source: 'https://www.law.go.kr/', legal_basis: '합성 규칙' }, remaining_contribution_krw: 500, excess: { annual_contribution_krw: 100 }, estimated_tax_krw: 30 })
  })
  const user = userEvent.setup(); render(<HostedTax />)
  await user.type(screen.getByLabelText('세제 기준일'), '2026-12-20')
  await screen.findByRole('option', { name: '합성 ISA' })
  await user.selectOptions(screen.getByLabelText('저장한 ISA 계좌'), 'isa')
  await waitFor(() => expect((screen.getByLabelText('개설일') as HTMLInputElement).value).toBe('2023-01-01'))
  for (const input of screen.getAllByRole('textbox').filter(input => input.hasAttribute('data-money-input'))) await user.type(input, '0')
  return user
}
test.each(['needs_rule', 'estimated'] as const)('renders %s with disclaimer and imported ISA fields', async status => {
  const user = await setup(status)
  expect((screen.getByLabelText('확인한 ISA 가입 유형') as HTMLSelectElement).value).toBe('reduced')
  await user.click(screen.getByRole('button', { name: '세제 예상액 계산' }))
  if (status === 'needs_rule') await screen.findByText('2026년 입력 날짜에 사용할 검증된 규칙이 없습니다.')
  else { await screen.findByText('예상 세액 30원'); expect(screen.getByText('한도 초과 · 연간 납입 100원')).toBeTruthy() }
  expect(screen.getByText(/세무 자문이 아닙니다/)).toBeTruthy()
  fireEvent.change(screen.getByLabelText('올해 납입액 (원)'), { target: { value: '100' } })
  expect(screen.queryByText('예상 세액 30원')).toBeNull()
})
test('503 catalog error provides retry and the tax disclaimer', async () => {
  vi.stubGlobal('fetch', async (url: string) => url.endsWith('/tax/rules') ? Response.json({ detail: '합성 카탈로그 오류' }, { status: 503 }) : Response.json({ revision: null, summary: null, workspace: null }))
  render(<HostedTax />)
  expect((await screen.findByRole('alert')).textContent).toContain('합성 카탈로그 오류')
  expect(screen.getByRole('button', { name: '세제 규칙 다시 조회' })).toBeTruthy()
  expect(screen.getByText(/의무기간 미충족 해지 시 추징/)).toBeTruthy()
})

test('missing estimated-rule provenance shows a response error and retains the tax inputs', async () => {
  const user = await setup('estimated')
  vi.stubGlobal('fetch', async () => Response.json({ status: 'estimated', remaining_contribution_krw: 500, rule: { id: 'synthetic-only' } }))
  await user.click(screen.getByRole('button', { name: '세제 예상액 계산' }))
  expect((await screen.findByRole('alert')).textContent).toContain('응답 형식')
  expect((screen.getByLabelText('개설일') as HTMLInputElement).value).toBe('2023-01-01')
  expect(screen.queryByText(/예상 세액 30원/)).toBeNull()
})

test('credit-only pension inputs show unknown total capacity and separately label excluded contributions', async () => {
  const user = await setup('estimated')
  await user.click(screen.getByRole('button', { name: '연금저축·IRP·DC' }))
  expect(screen.getByLabelText(/공제 제외 추가 납입액/)).toBeTruthy()
  await user.type(screen.getByLabelText('세제 기준일'), '2024-06-01')
  await user.type(screen.getByLabelText('올해 연금저축의 공제 신청 대상 납입액 (원)'), '600')
  await user.type(screen.getByLabelText('올해 IRP·DC의 공제 대상 추가 납입액 (원)'), '300')
  vi.stubGlobal('fetch', async () => Response.json({ status: 'estimated', rule: { id: 'synthetic', version: '1', verified_at: '2024-01-01', official_source: 'https://www.law.go.kr/', legal_basis: '합성 규칙' },
    remaining_contribution_krw: null, contribution_total_known: false, non_credit_pension_paid_krw: null, eligible_credit_base_krw: 900, estimated_credit_krw: null }))
  await user.click(screen.getByRole('button', { name: '세제 예상액 계산' }))
  await screen.findByText('전체 납입 여력 · 공제 제외 납입액 확인 필요')
  expect(screen.queryByText(/^남은 납입액/)).toBeNull()
  expect(screen.getByText(/공제 제외 납입액 · 미확인/)).toBeTruthy()
})

test('synthetic mode loads exact fixtures without importing accounts or claiming legal provenance', async () => {
  const requests: Record<string, unknown>[] = []
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/tax/rules')) return Response.json({ ...catalog, synthetic: true, years: [2024],
      rules: [{ kind: 'isa', year: 2024, version: 'test' }, { kind: 'pension', year: 2024, version: 'test' }] })
    requests.push(JSON.parse(String(init?.body)))
    return Response.json({ synthetic: true, status: 'estimated', rule: { id: 'synthetic-example', version: 'test' },
      remaining_contribution_krw: 500, estimated_tax_krw: 30 })
  })
  vi.stubGlobal('fetch', fetchMock)
  const user = userEvent.setup()
  render(<HostedTax />)
  expect(await screen.findByText(/실제 법령·세율이 아닙니다/)).toBeTruthy()
  expect(screen.queryByLabelText('저장한 ISA 계좌')).toBeNull()
  expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/workspace'))).toBe(false)
  await user.click(screen.getByRole('button', { name: '합성 예제 불러오기' }))
  expect((screen.getByLabelText('세제 기준일') as HTMLInputElement).value).toBe('2024-06-01')
  await user.click(screen.getByRole('button', { name: '세제 예상액 계산' }))
  await screen.findByText('예상 세액 30원')
  expect(requests[0]).toMatchObject({ kind: 'isa', as_of: '2024-06-01', opened: '2021-06-01',
    variant: 'standard', paid_current_krw: 500, lifetime_paid_krw: 1500,
    eligible_carry_krw: 300, eligible_net_gain_krw: 400 })
  expect(screen.queryByRole('link')).toBeNull()
  await user.click(screen.getByRole('button', { name: '연금저축·IRP·DC' }))
  await user.click(screen.getByRole('button', { name: '합성 예제 불러오기' }))
  await user.click(screen.getByRole('button', { name: '세제 예상액 계산' }))
  expect(requests[1]).toMatchObject({ kind: 'pension', as_of: '2024-12-31', income_basis: 'employment',
    employment_income_krw: 5000, pension_paid_krw: 800, other_eligible_pension_paid_krw: 400,
    non_credit_pension_paid_krw: 0 })
  await screen.findByText('예상 세액 30원')
})

test('reviewed preview uses fake inputs, explicit scope confirmation and official source links', async () => {
  const requests: Record<string, unknown>[] = []
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/tax/rules')) return Response.json({ ...catalog, verified_review: true, preview_only: true, synthetic: false,
      rules: [{ kind: 'isa', year: 2026, version: 'review', effective_from: '2026-12-03', effective_to: '2026-12-31' }] })
    const request = JSON.parse(String(init?.body))
    requests.push(request)
    return Response.json(!request.standard_scope_confirmed
      ? { status: 'needs_rule', year: 2026, reason: 'ordinary_scope_unconfirmed' }
      : { status: 'estimated', remaining_contribution_krw: 30_000_000, estimated_tax_krw: 297_000,
          rule: { id: 'kr-ordinary-isa-2026', version: 'review', verified_at: '2026-12-22',
            official_source: 'https://www.law.go.kr/LSW/lsLinkCommonInfo.do?lsJoLnkSeq=1021859593', legal_basis: '조세특례제한법 제91조의18',
            effective_from: '2026-12-03', effective_to: '2026-12-31',
            sources: [{ label: '조세특례제한법 제91조의18', url: 'https://www.law.go.kr/LSW/lsLinkCommonInfo.do?lsJoLnkSeq=1021859593' }] } })
  })
  vi.stubGlobal('fetch', fetchMock)
  const user = userEvent.setup()
  render(<HostedTax />)
  expect(await screen.findByText(/실제 재무정보는 입력하지 마세요/)).toBeTruthy()
  expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/workspace'))).toBe(false)
  await user.click(screen.getByRole('button', { name: '합성 예제 불러오기' }))
  expect((screen.getByLabelText('세제 기준일') as HTMLInputElement).value).toBe('2026-12-22')
  await user.click(screen.getByRole('button', { name: '세제 예상액 계산' }))
  expect(await screen.findByText('입력 범위 확인 필요')).toBeTruthy()
  expect(requests[0].standard_scope_confirmed).toBe(false)
  const confirmed = screen.getByRole('checkbox', { name: /금융기관이 확인한/ }) as HTMLInputElement
  await user.click(confirmed)
  await user.click(screen.getByRole('button', { name: '세제 예상액 계산' }))
  expect(await screen.findByText('예상 세액 297,000원')).toBeTruthy()
  expect(requests[1].standard_scope_confirmed).toBe(true)
  expect(screen.getByRole('link', { name: '조세특례제한법 제91조의18' }).getAttribute('href')).toContain('https://www.law.go.kr/')
  fireEvent.change(screen.getByLabelText('올해 납입액 (원)'), { target: { value: '100' } })
  expect(confirmed.checked).toBe(false)
  expect(screen.queryByText('예상 세액 297,000원')).toBeNull()
})

test('expiry warning shows only for the selected kind and distinguishes expired rules', async () => {
  vi.stubGlobal('fetch', async (url: string) => Response.json(url.endsWith('/tax/rules')
    ? { ...catalog, expiry_warnings: [
        { kind: 'isa', effective_to: '2027-12-31', days_remaining: 14 },
        { kind: 'pension', effective_to: '2026-12-31', days_remaining: -1 }] }
    : { revision: null, summary: null, workspace: null }))
  const user = userEvent.setup(); render(<HostedTax />)
  expect(await screen.findByText(/세제 규칙 만료 예정 · 2027-12-31까지만/)).toBeTruthy()
  expect(screen.queryByText(/세제 규칙 만료 ·/)).toBeNull()
  await user.click(screen.getByRole('button', { name: '연금저축·IRP·DC' }))
  expect(await screen.findByText(/세제 규칙 만료 · 2026-12-31 이후/)).toBeTruthy()
})
