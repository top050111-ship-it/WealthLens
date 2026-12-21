// @vitest-environment jsdom
import {cleanup,fireEvent,render,screen,waitFor} from '@testing-library/react'
import {afterEach,expect,test,vi} from 'vitest'
import HostedSharing from './HostedSharing'
import {api} from './hostedApi'
vi.mock('./hostedApi',()=>({api:vi.fn(),errorMessage:()=> '합성 오류'}))
afterEach(()=>{cleanup();vi.clearAllMocks()})
const projected={as_of:'2026-12-20',valuation_status:'complete',buckets:[{label:'버킷 1',progress:.5}]}
test('share requires explicit mode, amount policy, recipients and a preview before creating the one-time link',async()=>{
 vi.mocked(api).mockImplementation(async(url,_method)=>{
 if(url==='/shares/preview')return {payload:projected,digest:'a'.repeat(64),mode:'snapshot',hide_amounts:true,recipients:['synthetic@example.org'],expires_at:'2026-12-25T00:00:00Z',notice:'일반 정보'}
 if(url==='/shares'&&_method==='POST')return {id:'s',token:'a'.repeat(43)}
 if(url==='/audit')return {events:[]}
 return {entries:[],pruned_count:0,max_entries:200,max_active:50}
 })
 render(<HostedSharing active/>);await screen.findByText('생성한 공유 없음.')
 expect((screen.getByLabelText('공유 데이터 시점') as HTMLSelectElement).value).toBe('')
 expect((screen.getByLabelText('공유 금액 공개 방식') as HTMLSelectElement).value).toBe('')
 expect((screen.getByRole('button',{name:'선택 공유 내용 미리보기'}) as HTMLButtonElement).disabled).toBe(true)
 fireEvent.change(screen.getByLabelText('공유 데이터 시점'),{target:{value:'snapshot'}})
 fireEvent.change(screen.getByLabelText('공유 금액 공개 방식'),{target:{value:'hide'}})
 fireEvent.click(screen.getByLabelText('버킷 공유'))
 fireEvent.change(screen.getByLabelText('받는 초대 계정 이메일 (쉼표·줄바꿈 구분, 최대20개)'),{target:{value:'synthetic@example.org'}})
 fireEvent.change(screen.getByLabelText('공유 만료 시각 (미래30일 이내, 이 기기의 시간대)'),{target:{value:'2026-12-25T00:00'}})
 fireEvent.click(screen.getByRole('button',{name:'선택 공유 내용 미리보기'}))
 const confirm=await screen.findByRole('button',{name:'확인한 범위로 비밀 공유 링크 생성'})
 fireEvent.click(confirm)
 const link=await screen.findByLabelText('생성한 비밀 공유 링크') as HTMLInputElement
 expect(link.value).toContain('/shared#'+'a'.repeat(43))
 expect(link.value).not.toContain('?')
 await waitFor(()=>expect(vi.mocked(api).mock.calls.find(([url,method])=>url==='/shares'&&method==='POST')?.[2]).toMatchObject({expected_digest:'a'.repeat(64),mode:'snapshot',hide_amounts:true,scopes:['buckets']}))
 fireEvent.click(screen.getByRole('button',{name:'이 창의 비밀 링크 지우기'}))
 expect(screen.queryByLabelText('생성한 비밀 공유 링크')).toBeNull()
})
