import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import test from 'node:test'

test('required hosted integration fails if origin or synthetic invite code is missing', () => {
  for (const missing of ['WEALTHLENS_HOSTED_E2E_ORIGIN', 'WEALTHLENS_HOSTED_E2E_CODE']) {
    /** @type {NodeJS.ProcessEnv} */
    const env = { ...process.env, WEALTHLENS_REQUIRE_INTEGRATION: '1',
      WEALTHLENS_HOSTED_E2E_ORIGIN: 'http://127.0.0.1:1', WEALTHLENS_HOSTED_E2E_CODE: 'synthetic-not-a-live-code' }
    delete env[missing]
    // A nested Node test process must get its own runner, not inherit its parent's IPC mode.
    delete env.NODE_TEST_CONTEXT
    const result = spawnSync(process.execPath, ['--test', 'hosted.test.mjs'], { cwd: new URL('.', import.meta.url), env, encoding: 'utf8', timeout: 10_000 })
    assert.equal(result.status, 1)
    assert.match(result.stdout + result.stderr, /Hosted integration requires/)
  }
})
