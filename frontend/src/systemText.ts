import ui from './locales/en.json'
import server from './locales/server.en.json'
import {language} from './i18n'
const catalog:Record<string,string>={...server,...ui}
const reverse=new Map(Object.entries(catalog).map(([ko,en])=>[en,ko]))
const escape=(s:string)=>s.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')
function pattern(source:string){const parts=source.split(/(\{\d+\})/),indices:number[]=[];const body=parts.map(p=>{const m=/^\{(\d+)\}$/.exec(p);if(!m)return escape(p);indices.push(Number(m[1]));return '([\\s\\S]*?)'}).join('');return {regex:new RegExp('^'+body+'$'),indices}}
const templates=Object.entries(catalog).filter(([s])=>/\{\d+\}/.test(s)).sort((a,b)=>b[0].length-a[0].length).map(([ko,en])=>({ko,en,forward:pattern(ko),backward:pattern(en)}))
/** System-owned text only. Never pass asset names, journal text or exported documents here. */
export function systemText(source:string|null|undefined):string{
 if(source==null)return '—'
 if(language()==='en'&&!/[가-힣]/.test(source))return source
 if(language()==='ko'&&/[가-힣]/.test(source))return source
 if(language()==='en'&&catalog[source])return catalog[source]
 if(language()==='ko'&&reverse.has(source))return reverse.get(source)!
 for(const entry of templates){const p=language()==='en'?entry.forward:entry.backward,m=p.regex.exec(source);if(m){const values:Record<number,string>={};p.indices.forEach((idx,i)=>values[idx]=m[i+1]);return (language()==='en'?entry.en:entry.ko).replace(/\{(\d+)\}/g,(_,i)=>values[Number(i)]??'')}}
 // Some validated messages attach an identifier before a fixed explanatory suffix.
 if(language()==='en')for(const [ko,en]of Object.entries(catalog)){if(ko.length>=12&&ko.startsWith(': ')&&source.endsWith(ko))return source.slice(0,-ko.length)+en}
 return source
}
