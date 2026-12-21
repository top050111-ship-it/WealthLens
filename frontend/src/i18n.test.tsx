// @vitest-environment jsdom
import {act,cleanup,fireEvent,render,screen} from '@testing-library/react'
import {afterEach,beforeEach,expect,test,vi} from 'vitest'
import {readFileSync,readdirSync} from 'node:fs'
import {resolve} from 'node:path'
import ts from 'typescript'
import Language from './Language'
import DemoApp from './DemoApp'
import HostedWorkspace from './HostedWorkspace'
import {createDemoProfile} from './demoProfile'
import {currency,displayDate,language,localized,setLanguage,t} from './i18n'
import {systemText} from './systemText'
import ui from './locales/en.json'
import server from './locales/server.en.json'
beforeEach(()=>setLanguage('ko'))
afterEach(()=>{cleanup();setLanguage('ko');vi.unstubAllGlobals()})
test('all declared UI labels have English entries with matching placeholders',()=>{
 const catalog:Record<string,string>=ui,missing:string[]=[]
 const dir=resolve('src')+'/'
 for(const f of readdirSync(dir).filter(f=>/\.tsx?$/.test(f)&&!f.includes('.test'))){
  const src=ts.createSourceFile(f,readFileSync(dir+f,'utf8'),ts.ScriptTarget.Latest,true)
  const check=(key:string)=>{if(/[가-힣]/.test(key)&&!catalog[key])missing.push(f+': '+key)}
  function visit(n:ts.Node){
   if(ts.isCallExpression(n)&&n.expression.getText(src)==='tr'&&ts.isStringLiteral(n.arguments[0]))check(n.arguments[0].text)
   if(ts.isCallExpression(n)&&n.expression.getText(src)==='localized'){function labels(x:ts.Node){if(ts.isStringLiteral(x)&&!(ts.isPropertyAssignment(x.parent)&&x.parent.name===x))check(x.text);ts.forEachChild(x,labels)}n.arguments.forEach(labels)}
   ts.forEachChild(n,visit)
  }visit(src)
 }
 expect(missing).toEqual([])
 for(const [key,value]of Object.entries({...server,...ui})){
  expect(value,key).not.toMatch(/[가-힣]/)
  expect(value.match(/\{\d+\}/g)?.sort()??[],key).toEqual(key.match(/\{\d+\}/g)?.sort()??[])
 }
})
test('Korean default, reactive labels, explicit currency and date formats preserve numeric meaning',()=>{
 const labels=localized({title:'예산·현금흐름'})
 expect(language()).toBe('ko');expect(labels.title).toBe('예산·현금흐름')
 setLanguage('en');expect(labels.title).toBe('Budget and cash flow')
 expect(currency(1234567)).toBe('KRW 1,234,567')
 expect(currency(12.34,'USD')).toBe('USD 12.34')
 expect(displayDate('2026-12-20')).toBe('Dec 20, 2026')
 expect(t('{0}세 {1}개월',65,3)).toBe('Age 65, 3 months')
 expect(systemText('CSV는5001행 이하여야 합니다.')).toBe('CSV must have at most 5001 rows.')
 expect(systemText('가상 사용자: 자가 매각의 대체 주거 계획이 없습니다.')).toBe('가상 사용자: home sale lacks replacement housing plans.')
 setLanguage('ko');expect(labels.title).toBe('예산·현금흐름');expect(displayDate('2026-12-20')).toBe('2026-12-20')
})
test('English demo covers every core tab and switching preserves user text and unsaved inputs',()=>{
 const fetch=vi.fn();vi.stubGlobal('fetch',fetch)
 render(<Language>{()=> <DemoApp/>}</Language>)
 fireEvent.click(screen.getByRole('button',{name:'자산군·계좌'}))
 fireEvent.change(screen.getAllByLabelText('합성 자산 이름')[0],{target:{value:'사용자 이름 그대로'}})
 fireEvent.change(screen.getByRole('combobox',{name:'Language / 언어'}),{target:{value:'en'}})
 expect((screen.getAllByLabelText('Synthetic asset name')[0] as HTMLInputElement).value).toBe('사용자 이름 그대로')
 expect(screen.getByRole('heading',{name:'Synthetic asset class / wrapper inputs'})).toBeTruthy()
 fireEvent.submit(screen.getAllByLabelText('Synthetic asset name')[0].closest('form')!)
 const p=createDemoProfile(),data=[...p.assets.map(a=>a.name),...p.buckets.map(b=>b.name),...p.journal.flatMap(j=>[j.title,j.hypothesis,j.revisit_condition])]
 for(const tab of ['Dashboard','Asset classes and accounts','Buckets','Hypothesis journal','Review','Income, expenses and bridge','Future forecast']){
  fireEvent.click(screen.getByRole('button',{name:tab}))
  let visible=document.body.textContent??''
  for(const value of [...data,'한국어','사용자 이름 그대로'])visible=visible.split(value).join('')
  expect(visible,tab).not.toMatch(/[가-힣]/)
 }
 fireEvent.click(screen.getByRole('button',{name:'Asset classes and accounts'}))
 expect((screen.getAllByLabelText('Synthetic asset name')[0] as HTMLInputElement).value).toBe('사용자 이름 그대로')
 fireEvent.change(screen.getByRole('combobox',{name:'Language / 언어'}),{target:{value:'ko'}})
 expect((screen.getAllByLabelText('합성 자산 이름')[0] as HTMLInputElement).value).toBe('사용자 이름 그대로')
 expect(fetch).not.toHaveBeenCalled()
})
test('invited account login switches language while preserving credentials',async()=>{
 vi.stubGlobal('fetch',vi.fn(async()=>new Response(JSON.stringify({detail:'로그인이 필요합니다.'}),{status:401,headers:{'Content-Type':'application/json'}})))
 render(<Language>{()=> <HostedWorkspace/>}</Language>)
 const email=await screen.findByLabelText('이메일');fireEvent.change(email,{target:{value:'synthetic@example.org'}})
 await act(async()=>setLanguage('en'))
 expect((screen.getByLabelText('Email') as HTMLInputElement).value).toBe('synthetic@example.org')
 expect(screen.getByLabelText('Account password')).toBeTruthy()
})
