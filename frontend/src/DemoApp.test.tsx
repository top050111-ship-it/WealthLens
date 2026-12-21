// @vitest-environment jsdom
import {cleanup,fireEvent,render,screen} from '@testing-library/react'
import {afterEach,expect,test,vi} from 'vitest'
import DemoApp from './DemoApp'
afterEach(()=>{cleanup();vi.unstubAllGlobals();localStorage.clear()})
test('demo navigation, changes and reset never fetch real APIs or clear real storage',()=>{
 const fetch=vi.fn();vi.stubGlobal('fetch',fetch)
 localStorage.setItem('synthetic-real-vault-sentinel','preserve')
 render(<DemoApp/>);expect(screen.getByText('DEMO · 모든 인물·금액·가정은 합성')).toBeTruthy()
 fireEvent.click(screen.getByRole('button',{name:'소득·지출·브릿지'}))
 fireEvent.click(screen.getByRole('button',{name:'조기 은퇴 부족분 합성 예시 적용'}))
 fireEvent.click(screen.getByRole('button',{name:'미래 전망'}))
 expect(screen.getByText(/최초 부족 58세/)).toBeTruthy()
 expect(screen.getByRole('table',{name:'합성 연도별 자산·지출 부족'})).toBeTruthy()
 fireEvent.click(screen.getByRole('button',{name:'데모만 초기화'}))
 fireEvent.click(screen.getByRole('button',{name:'소득·지출·브릿지'}))
 expect((screen.getByLabelText('가상 은퇴 나이') as HTMLInputElement).value).toBe('62')
 expect(localStorage.getItem('synthetic-real-vault-sentinel')).toBe('preserve')
 expect(fetch).not.toHaveBeenCalled()
})
test('synthetic journal corrections append versions and reset only the demo profile',()=>{
 render(<DemoApp/>);fireEvent.click(screen.getByRole('button',{name:'가설 저널'}))
 fireEvent.click(screen.getAllByRole('button',{name:'이 가설 후속 기록'})[0])
 fireEvent.change(screen.getByLabelText('합성 가설'),{target:{value:'합성 후속 가설'}})
 fireEvent.submit(screen.getByRole('button',{name:'합성 저널 버전 추가'}).closest('form')!)
 expect(screen.getByText('가상 집중도 점검 · v2')).toBeTruthy()
 expect(screen.getByText('가상 집중도 점검 · v1')).toBeTruthy()
 fireEvent.click(screen.getByRole('button',{name:'데모만 초기화'}))
 expect(screen.queryByText('가상 집중도 점검 · v2')).toBeNull()
})
