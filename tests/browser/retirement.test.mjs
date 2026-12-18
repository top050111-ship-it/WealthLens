import assert from 'node:assert/strict'
import { once } from 'node:events'
import { readFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { DatabaseSync } from 'node:sqlite'
import test from 'node:test'
import { chromium } from 'playwright-core'
import worker from '../../frontend/dist/server/index.js'

// Exercise the built Worker, its CSP and browser Origin checks over loopback.
// Only the Sites identity and D1 binding are provided by this test fixture.
async function fixture(t) {
  const db = new DatabaseSync(':memory:')
  db.exec(readFileSync(new URL('../../frontend/drizzle/0000_profiles.sql', import.meta.url), 'utf8'))
  const DB = {
    prepare(sql) {
      const statement = db.prepare(sql)
      return { bind: (...values) => ({ first: () => statement.get(...values) ?? null }) }
    },
  }
  const server = createServer(async (req, res) => {
    const headers = new Headers(req.headers)
    headers.set('oai-authenticated-user-id', 'synthetic-browser-test')
    const chunks = []
    for await (const chunk of req) chunks.push(chunk)
    const request = new Request(origin + req.url, {
      method: req.method, headers, body: chunks.length ? Buffer.concat(chunks) : undefined,
    })
    const response = await worker.fetch(request, { DB })
    res.writeHead(response.status, Object.fromEntries(response.headers))
    res.end(Buffer.from(await response.arrayBuffer()))
  })
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  const origin = 'http://127.0.0.1:' + server.address().port
  t.after(() => {
    server.close()
    db.close()
  })
  return origin
}

test('desktop projection and mobile encrypted plan round trip', { timeout: 60000 }, async t => {
  const url = await fixture(t)
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_BIN || '/usr/bin/google-chrome',
  })
  t.after(() => browser.close())
  const errors = []
  for (const width of [1280, 360]) {
    const page = await browser.newPage({ viewport: { width, height: 800 } })
    page.setDefaultTimeout(10000)
    page.on('pageerror', error => errors.push(error.message))
    page.on('response', response => {
      if (!response.ok()) errors.push(response.status() + ' ' + response.url())
    })
    await page.goto(url)
    await page.getByRole('heading', { name: '나이별 자산 전망' }).waitFor()
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
    if (width === 1280) {
      await page.getByRole('button', { name: '표 보기' }).click()
      assert.equal(await page.getByRole('table').getByRole('row').count(), 62)
      await page.close()
      continue
    }

    await page.getByRole('button', { name: /설계 조건/ }).click()
    const spending = page.getByRole('textbox', { name: '은퇴 후 월 생활비' })
    await spending.fill('345')
    await spending.press('Enter')
    await page.getByRole('button', { name: '결과 보기' }).click()
    await page.getByText('345만 원', { exact: true }).waitFor()

    const phrase = crypto.randomUUID()
    await page.getByRole('button', { name: '계획 저장' }).click()
    await page.getByRole('checkbox').check()
    await page.getByText('동의하고 가입하기').click()
    await page.getByLabel('계획 암호 문구', { exact: true }).fill(phrase)
    await page.getByLabel('암호 문구 확인').fill(phrase)
    await page.getByText('암호화해 저장하기').click()
    await page.getByText('저장 완료', { exact: true }).waitFor()
    await page.reload()
    await page.getByText('300만 원', { exact: true }).waitFor()
    await page.getByRole('button', { name: '내 계정' }).click()
    await page.getByText('저장한 계획 불러오기').click()
    await page.getByLabel('계획 암호 문구', { exact: true }).fill(phrase)
    await page.getByText('잠금 해제하고 불러오기').click()
    await page.getByText('345만 원', { exact: true }).waitFor()
    await page.close()
  }
  assert.deepEqual(errors, [])
})
