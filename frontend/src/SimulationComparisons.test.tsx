// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import SimulationComparisons from './SimulationComparisons'
import { api } from './hostedApi'
vi.mock('./hostedApi',async()=>({...await vi.importActual('./hostedApi'),api:vi.fn()}))
afterEach(()=>{cleanup();vi.useRealTimers();vi.clearAllMocks()})
test('completed comparisons update the submitted row and use a common observed horizon',async()=>{
 vi.useFakeTimers()
 const point={p10:0,p25:0,p50:100,p75:200,p90:300}
 const row={month:12,year:2026,net_worth_real:point,net_worth_nominal:point,spendable_real:point,spendable_nominal:point,home_equity_median_krw:0,pension_median_krw:0,liquid_median_krw:100}
 const original={goal_reached_paths:900,paths:1000,fully_funded_paths:900,distribution:[row,{...row,month:24}]}
 const result={goal_reached_paths:700,paths:1000,fully_funded_paths:800,distribution:[row]}
 const onRefresh=vi.fn(async()=>{})
 vi.mocked(api).mockImplementation(async(url,method)=>method==='POST'?{id:'copy',state:'queued',result:null}:{id:'copy',state:'completed',result})
 const base={id:'original',state:'completed',result:original}
 const view=render(<SimulationComparisons base={base} active={true} onRefresh={onRefresh}/>)
 await act(async()=>fireEvent.click(screen.getByRole('button',{name:'동일 조건 저장 복제'})))
 expect(screen.getByRole('table').textContent).toContain('queued')
 view.rerender(<SimulationComparisons base={base} active={false} onRefresh={onRefresh}/>)
 await act(async()=>vi.advanceTimersByTimeAsync(3000))
 expect(vi.mocked(api).mock.calls.length).toBe(1)
 view.rerender(<SimulationComparisons base={base} active={true} onRefresh={onRefresh}/>)
 await act(async()=>vi.advanceTimersByTimeAsync(1600))
 const table=screen.getByRole('table')
 expect(within(table).getByText('completed')).toBeTruthy()
 expect(table.textContent).toContain('80.0% / -10.0%p')
 expect(table.textContent).toContain('70.0% / -20.0%p')
 expect(table.textContent).toContain('12개월')
 expect(onRefresh).toHaveBeenCalled()
 expect(base.id).toBe('original')
})

test('list refresh failure cannot skip a comparison that was never submitted',async()=>{
 vi.useFakeTimers()
 const point={p10:0,p25:0,p50:100,p75:200,p90:300}
 const row={month:12,year:2026,net_worth_real:point,net_worth_nominal:point,spendable_real:point,spendable_nominal:point,home_equity_median_krw:0,pension_median_krw:0,liquid_median_krw:100}
 const result={paths:1000,fully_funded_paths:900,distribution:[row]}
 const onRefresh=vi.fn(async()=>{throw new Error('synthetic list failure')})
 vi.mocked(api).mockResolvedValue({id:'copy',state:'completed',result})
 render(<SimulationComparisons base={{id:'original',state:'completed',result}} active={true} onRefresh={onRefresh}/>)
 await act(async()=>fireEvent.click(screen.getByRole('button',{name:'90·95·100세 비교'})))
 await act(async()=>vi.advanceTimersByTimeAsync(5000))
 expect(vi.mocked(api).mock.calls.filter(([,method])=>method==='POST').map(([, ,body])=>(body as {value:number}).value)).toEqual([90,95,100])
 expect(within(screen.getByRole('table')).getAllByText('completed')).toHaveLength(3)
 expect(screen.getByText(/저장 목록 조회 실패/)).toBeTruthy()
})
