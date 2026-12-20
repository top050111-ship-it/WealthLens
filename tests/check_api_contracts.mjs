// Node 24 strips the pure TypeScript validator; no duplicated schema or golden mock.
import assert from 'node:assert/strict'
import { validResponse } from '../frontend/src/apiContract.ts'

let input = ''
for await (const chunk of process.stdin) input += chunk
/** @type {{url: string, method: string, value: unknown, remove: string[]}[]} */
const contracts = JSON.parse(input)
for (const { url, method, value, remove } of contracts) {
  assert.equal(validResponse(url, method, value), true, `Served response drift: ${method} ${url}`)
  const broken = structuredClone(value)
  /** @type {Record<string, unknown>} */
  let parent = /** @type {Record<string, unknown>} */ (broken)
  for (const key of remove.slice(0, -1)) parent = /** @type {Record<string, unknown>} */ (parent[key])
  delete parent[remove.at(-1) ?? '']
  assert.equal(validResponse(url, method, broken), false, `Missing field was accepted: ${url} ${remove.join('.')}`)
}
console.log(`Accepted ${contracts.length} served responses and rejected ${contracts.length} missing-field mutations.`)
