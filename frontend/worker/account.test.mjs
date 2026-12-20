import assert from 'node:assert/strict'
import { DatabaseSync } from 'node:sqlite'
import { readFileSync } from 'node:fs'
import { test } from 'vitest'
import { account } from './account.mjs'

const origin = 'https://wealthlens.test'
const ciphertext = 'v1.' + 'a'.repeat(22) + '==.' + 'b'.repeat(16) + '.' + 'c'.repeat(64)

/** @param {(database: DatabaseSync) => void} [beforeMigration] */
function fixture(beforeMigration = () => {}) {
  const database = new DatabaseSync(':memory:')
  database.exec(readFileSync(new URL('../drizzle/0000_profiles.sql', import.meta.url), 'utf8'))
  beforeMigration(database)
  database.exec(readFileSync(new URL('../drizzle/0001_portfolio.sql', import.meta.url), 'utf8'))
  const db = {
    /** @param {string} sql */
    prepare(sql) {
      const stmt = database.prepare(sql)
      return { bind: (/** @type {import('./types').SqlValue[]} */ ...values) => ({ first: () => stmt.get(...values) ?? null }) }
    },
  }
  /** @param {string | null} owner @param {string} [method] @param {unknown} [data] @param {Record<string, string>} [override] */
  return async (owner, method = 'GET', data, override) => {
    /** @type {Record<string, string>} */
    const headers = { 'content-type': 'application/json', 'x-wealthlens': 'profile', origin, ...override }
    if (owner) headers['oai-authenticated-user-id'] = owner
    return account(new Request(origin + '/api/profile', { method, headers, body: JSON.stringify(data) }), db)
  }
}

test('all operations require a dispatch identity and mutations require same origin', async () => {
  const call = fixture()
  for (const method of ['GET', 'POST', 'PUT', 'DELETE']) {
    assert.equal((await call(null, method)).status, 401)
    if (method === 'GET') continue
    assert.equal((await call('a', method, {}, { origin: 'https://other.test' })).status, 403)
    assert.equal((await call('a', method, {}, { 'x-wealthlens': '' })).status, 403)
  }
  assert.equal((await call('a', 'POST', { consentVersion: 1, owner: 'b' })).status, 400)
  assert.equal((await call('a', 'POST', { consentVersion: 0 })).status, 400)
  assert.equal((await call('a', 'POST', { data: 'a'.repeat(5100) })).status, 400)
})

test('two owners cannot read, replace or delete one another’s plans, even with a known revision', async () => {
  const call = fixture()
  const created = await call('a', 'POST', { consentVersion: 1 })
  assert.equal(created.status, 201)
  assert.equal((await call('a', 'POST', { consentVersion: 1 })).status, 409)
  const { profile: a } = await created.json()
  assert.equal(a.ciphertext, null)
  assert.equal((await call('a', 'PUT', { revision: a.revision, ciphertext: 'plain' })).status, 400)
  const update = { revision: a.revision, ciphertext }
  const saved = await call('a', 'PUT', update)
  assert.equal(saved.status, 200)
  const { profile: latest } = await saved.json()
  assert.notEqual(a.revision, latest.revision)
  assert.equal((await call('a', 'PUT', update)).status, 409)
  assert.equal((await call('a', 'DELETE', { revision: a.revision })).status, 409)
  assert.equal((await (await call('b')).json()).profile, null)
  await call('b', 'POST', { consentVersion: 1 })
  assert.equal((await call('b', 'PUT', { revision: latest.revision, ciphertext })).status, 409)
  assert.equal((await call('b', 'DELETE', { revision: latest.revision })).status, 409)
  assert.equal((await (await call('b')).json()).profile.ciphertext, null)
  const own = await call('a')
  assert.equal(own.headers.get('cache-control'), 'private, no-store')
  assert.equal((await own.json()).profile.ciphertext, ciphertext)
  assert.equal((await call('a', 'DELETE', { revision: latest.revision })).status, 200)
  assert.equal((await (await call('a')).json()).profile, null)
  assert.ok((await (await call('b')).json()).profile)
})

test('additive migration, atomic owner updates and compatibility with plans from the previous client', async () => {
  const revision = crypto.randomUUID()
  const call = fixture(database => {
    database.prepare('INSERT INTO profiles VALUES (?, ?, ?, 1, 1)').run('a', revision, ciphertext)
  })
  const read = async (/** @type {string} */ owner) => (await (await call(owner)).json()).profile
  assert.deepEqual(await read('a'), { revision, ciphertext, updatedAt: 1, portfolioCiphertext: null })
  for (const portfolioCiphertext of [{ symbol: 'SYNTH' }, 'plain', ciphertext + 'b'.repeat(55000)]) {
    assert.equal((await call('a', 'PUT', { revision, ciphertext, portfolioCiphertext })).status, 400)
  }
  const portfolioCiphertext = ciphertext + 'd'.repeat(54500)
  const update = { revision, ciphertext, portfolioCiphertext }
  assert.equal((await call('a', 'PUT', update)).status, 200)
  assert.equal((await call('a', 'PUT', update)).status, 409)
  const stored = await read('a')
  assert.equal(stored.portfolioCiphertext, portfolioCiphertext)
  await call('b', 'POST', { consentVersion: 1 })
  assert.equal((await read('b')).portfolioCiphertext, null)
  const legacy = { revision: stored.revision, ciphertext }
  assert.equal((await call('b', 'PUT', { ...legacy, portfolioCiphertext: null })).status, 409)
  assert.equal((await call('a', 'PUT', legacy)).status, 200)
  const afterLegacy = await read('a')
  assert.equal(afterLegacy.portfolioCiphertext, portfolioCiphertext)
  assert.equal((await call('a', 'PUT', {
    revision: afterLegacy.revision, ciphertext, portfolioCiphertext: null,
  })).status, 200)
  assert.equal((await read('a')).portfolioCiphertext, null)
})
