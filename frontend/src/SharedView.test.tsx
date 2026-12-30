// @vitest-environment jsdom
import {cleanup,fireEvent,render,screen,waitFor} from '@testing-library/react'
import {afterEach,expect,test,vi} from 'vitest'
import SharedView from './SharedView'
import {api,ApiError} from './hostedApi'
vi.mock('./hostedApi',async()=>{const {ApiError}=await import('./apiError');return {api:vi.fn(),ApiError,errorMessage:()=> '합성 오류'}})
afterEach(()=>{cleanup();vi.clearAllMocks();window.history.replaceState(null,'','/')})
const response={id:'s',mode:'snapshot',scopes:['buckets'],hide_amounts:true,generated_at:'2026-12-21T00:00:00Z',expires_at:'2026-12-25T00:00:00Z',payload:{as_of:'2026-12-20',valuation_status:'complete',buckets:[{label:'버킷 1',progress:.5}]},notice:'일반 정보'}
test('shared fragment is removed before requests and readonly UI has no export/edit/account controls',async()=>{
 const token='a'.repeat(43);window.history.replaceState(null,'','/shared#'+token)
 vi.mocked(api).mockImplementation(async url=>url==='/auth/session'?{owner_id:'synthetic-owner'}:response)
 render(<SharedView/>);await screen.findByRole('button',{name:'선택 공유 내용 열기'})
 expect(window.location.hash).toBe('')
 expect(vi.mocked(api).mock.calls).toHaveLength(1)
 fireEvent.click(screen.getByRole('button',{name:'선택 공유 내용 열기'}))
 await screen.findByRole('heading',{name:'공유 버킷'})
 expect(vi.mocked(api).mock.calls.find(([url])=>url==='/shares/open')?.[2]).toEqual({token})
 expect(screen.queryByRole('button',{name:/내보내기|수정|저장|계정 설정/})).toBeNull()
 expect(screen.queryByRole('heading',{name:'공유 대시보드'})).toBeNull()
 expect(screen.getByText(/생성 시점 스냅샷/)).toBeTruthy()
})
test('shared session expiry returns to existing-account login without losing the in-memory token',async()=>{
 const token='b'.repeat(43);window.history.replaceState(null,'','/shared#'+token)
 let opened=0
 vi.mocked(api).mockImplementation(async url=>{if(url==='/shares/open'&&opened++===0)throw new ApiError(401,'로그인 필요');return url==='/shares/open'?response:{owner_id:'synthetic-owner'}})
 render(<SharedView/>);fireEvent.click(await screen.findByRole('button',{name:'선택 공유 내용 열기'}))
 await screen.findByRole('heading',{name:'기존 초대 계정 로그인'})
 fireEvent.change(screen.getByLabelText('공유 수신 계정 이메일'),{target:{value:'synthetic@example.org'}})
 fireEvent.change(screen.getByLabelText('공유 수신 계정 암호'),{target:{value:'synthetic account phrase'}})
 fireEvent.submit(screen.getByRole('button',{name:'초대 계정으로 로그인'}).closest('form')!)
 fireEvent.click(await screen.findByRole('button',{name:'선택 공유 내용 열기'}))
 await screen.findByRole('heading',{name:'공유 버킷'})
 expect(vi.mocked(api).mock.calls.filter(([url])=>url==='/shares/open').at(-1)?.[2]).toEqual({token})
 await waitFor(()=>expect(window.location.hash).toBe(''))
})
