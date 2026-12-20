// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import HostedForecast, { percentage } from './HostedForecast'
const plan = { version: 1, paths: 1000, seed: 37, years: 1, inflation_bps: 0, rebalance: 'none', assets: [
  { label: '합성', initial_krw: 100, monthly_saving_krw: 10, annual_return_bps: 400, annual_volatility_bps: 1000 },
], correlations_bps: [[10000]], cashflows: [], goal: { month: 12, target_krw: 100 } }
const range = { p10: 100, p25: 100, p50: 100, p75: 100, p90: 100 }
const job = { id: 'synthetic-job', state: 'completed', submitted_at: '2026-12-20T01:00:00Z', input: plan, cached: true,
  result: { version: 2, seed: 37, paths: 1000, fully_funded_paths: 1000, goal: { ...range, month: 12, target_krw: 100, reached_paths: 1000 }, distribution: [{ ...range, year: 0 }] } }
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks() })
test('stale input is marked and sensitivity uses the selected job input', async () => {
  let submitted: typeof plan | undefined
  vi.stubGlobal('fetch', async (url: string, options: RequestInit) => {
    if (options.method === 'POST') { submitted = JSON.parse(String(options.body)); return Response.json({ ...job, input: submitted }) }
    return Response.json(url.endsWith('/forecasts') ? [job] : job)
  })
  render(<HostedForecast />)
  fireEvent.click(await screen.findByRole('button', { name: '열기' }))
  await screen.findByText(/작업 synthetic-job/)
  fireEvent.change(screen.getByLabelText('자산군·상관·현금흐름 JSON'), { target: { value: JSON.stringify({ ...plan, seed: 999 }) } })
  expect(screen.getByText(/아래 결과는 선택 작업의 이전 입력 기준/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '위험 자산 수익률 +1%p' }))
  await waitFor(() => expect(submitted).toBeDefined())
  expect(submitted?.seed).toBe(37)
  expect(submitted?.assets[0].annual_return_bps).toBe(500)
})
test('rounding guards and fractions distinguish rare outcomes from zero and certainty', () => {
  expect(percentage(1, 10000)).toBe('<0.1%')
  expect(percentage(9999, 10000)).toBe('>99.9%')
  expect(percentage(0, 10000)).toBe('0.0%')
  expect(percentage(10000, 10000)).toBe('100.0%')
})

test('B12 sensitivity clamps a return above the API limit and explains the clamp', async () => {
  let submitted: typeof plan | undefined
  const extreme = { ...plan, assets: [{ ...plan.assets[0], annual_return_bps: 9950 }] }
  vi.stubGlobal('fetch', async (url: string, options: RequestInit) => {
    if (options.method === 'POST') { submitted = JSON.parse(String(options.body)); return Response.json({ ...job, input: submitted }) }
    return Response.json(url.endsWith('/forecasts') ? [job] : { ...job, input: extreme })
  })
  render(<HostedForecast />)
  fireEvent.click(await screen.findByRole('button', { name: '열기' })); await screen.findByText(/작업 synthetic-job/)
  fireEvent.click(screen.getByRole('button', { name: '위험 자산 수익률 +1%p' }))
  await waitFor(() => expect(submitted).toBeDefined())
  expect(submitted?.assets[0].annual_return_bps).toBe(10000)
  expect(screen.getByText(/상한.*조정/)).toBeTruthy()
})

test('B13 comparison includes successes and total paths', async () => {
  vi.stubGlobal('fetch', async (url: string) => Response.json(url.endsWith('/forecasts') ? [job] : job))
  render(<HostedForecast />)
  fireEvent.click(await screen.findByRole('button', { name: '열기' })); await screen.findByText(/작업 synthetic-job/)
  fireEvent.click(screen.getByRole('button', { name: '비교로 지정' }))
  expect((await screen.findByText(/비교 작업/)).textContent).toContain('(1000/1000)')
})

test('late list responses cannot replace the list refreshed after an operation', async () => {
  let finish!: (response: Response) => void, reads = 0
  vi.stubGlobal('fetch', async (url: string, options: RequestInit) => {
    if (options.method === 'POST') return Response.json(job)
    if (url.endsWith('/forecasts') && ++reads === 1) return new Promise<Response>(resolve => { finish = resolve })
    return Response.json([job])
  })
  render(<HostedForecast />)
  fireEvent.click(screen.getByRole('button', { name: '전망 실행' }))
  await screen.findByRole('button', { name: '열기' })
  await act(async () => { finish(Response.json([])) })
  expect(screen.getByRole('button', { name: '열기' })).toBeTruthy()
})

test('422 submission errors show the field path and preserve forecast input', async () => {
  vi.stubGlobal('fetch', async (_url: string, options: RequestInit) => Response.json(options.method === 'POST'
    ? { detail: '합성 상관 검증 실패', errors: [{ path: ['body', 'correlations_bps'], reason: '행렬 확인 필요' }] }
    : [], { status: options.method === 'POST' ? 422 : 200 }))
  render(<HostedForecast />)
  const input = screen.getByLabelText('자산군·상관·현금흐름 JSON') as HTMLTextAreaElement
  const before = input.value
  fireEvent.click(screen.getByRole('button', { name: '전망 실행' }))
  expect((await screen.findByRole('alert')).textContent).toContain('body.correlations_bps')
  expect(input.value).toBe(before)
  expect(screen.queryByRole('table', { name: '다자산 전망 분포' })).toBeNull()
})

test('a missing completed-result field cannot replace the selected forecast', async () => {
  vi.stubGlobal('fetch', async (url: string) => {
    if (url.endsWith('/forecasts')) return Response.json([job])
    const broken = structuredClone(job) as Partial<typeof job>
    delete broken.result
    return Response.json(broken)
  })
  render(<HostedForecast />)
  fireEvent.click(await screen.findByRole('button', { name: '열기' }))
  expect((await screen.findByRole('alert')).textContent).toContain('응답 형식')
  expect(screen.queryByRole('table', { name: '다자산 전망 분포' })).toBeNull()
})
