// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach,expect,test,vi } from 'vitest'
import HostedSnapshots from './HostedSnapshots'
import { api } from './hostedApi'
vi.mock('./hostedApi',()=>({api:vi.fn(),errorMessage:()=> '입력 확인 필요'}))
afterEach(()=>{cleanup();vi.clearAllMocks()})
test('empty snapshots explain the next action and create only the saved month-end revision',async()=>{
 vi.mocked(api).mockImplementation(async(url)=>url==='/workspace'?{revision:'saved',workspace:{as_of:'2026-01-31'}}:{entries:[],latest_count:0,max_entries:120,suggestion:'월말 장부 확인',empty_reason:'추이를 보려면 월말 스냅샷2개 필요'})
 render(<HostedSnapshots active={true}/>);await screen.findByText(/추이를 보려면/)
 expect(screen.queryByRole('img')).toBeNull()
 fireEvent.click(screen.getByRole('button',{name:'저장 월말 스냅샷 생성·정정'}))
 await waitFor(()=>expect(vi.mocked(api).mock.calls.find(([,method])=>method==='POST')?.[2]).toEqual({revision:'saved',month_end:'2026-01-31',corrects:null}))
 expect(screen.getByText(/변화 요인을 분해할 수 없습니다/)).toBeTruthy()
})
