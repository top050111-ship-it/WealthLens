import assert from 'node:assert/strict'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {build} from 'vite'

test('Sites Worker serves memory demo without calling account database',async()=>{
 const result=await build({configFile:false,plugins:[{name:'synthetic-static-assets',resolveId(id){if(id==='./assets.mjs')return '\0assets'},load(id){if(id==='\0assets')return 'export const assets = new Map([["/",["text/html","<html>synthetic</html>"]]])'}}],build:{write:false,lib:{entry:fileURLToPath(new URL('../worker/index.mjs',import.meta.url)),formats:['es']},minify:false}})
 const output=Array.isArray(result)?result[0]:result
 assert.ok('output' in output)
 const worker=(await import('data:text/javascript;base64,'+Buffer.from(output.output[0].code).toString('base64'))).default
 const env={get DB(){throw Error('Demo must not access account data')}}
 for(const method of ['GET','HEAD']){const r=await worker.fetch(new Request('https://synthetic.invalid/demo',{method}),env);assert.equal(r.status,200);assert.match(r.headers.get('Content-Type'),/text\/html/);assert.equal(await r.text(),method==='HEAD'?'':'<html>synthetic</html>')}
 assert.equal((await worker.fetch(new Request('https://synthetic.invalid/unknown'),env)).status,404)
 assert.equal((await worker.fetch(new Request('https://synthetic.invalid/demo',{method:'POST'}),env)).status,404)
})
