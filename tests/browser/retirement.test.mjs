import assert from 'node:assert/strict'
import { once } from 'node:events'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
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
  db.exec(readFileSync(new URL('../../frontend/drizzle/0001_portfolio.sql', import.meta.url), 'utf8'))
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

test('EquityLens preview, holdings projections, encrypted restore and detach', { timeout: 60000 }, async t => {
  const url = await fixture(t)
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN || '/usr/bin/google-chrome' })
  t.after(() => browser.close())
  const page = await browser.newPage({ viewport: { width: 360, height: 800 } })
  page.setDefaultTimeout(10000)
  const button = name => page.getByRole('button', { name, exact: true })
  const errors = []
  const requests = []
  page.on('pageerror', error => errors.push(error.message))
  page.on('request', request => {
    if (request.url().endsWith('/api/profile') || request.method() !== 'GET') requests.push(request)
    if (!request.url().startsWith(url + '/')) errors.push('unexpected network origin')
  })
  await page.goto(url)
  await button('내 포트폴리오').click()
  const upload = data => page.locator('input[type=file]').setInputFiles({
    name: 'latest_portfolio.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(data)),
  })
  const as_of = '2026-01-15T16:00:00+09:00'
  const file = {
    as_of, holdings_source: 'demo', calculated_equity_value_krw: '24000000', fx: { midRate: '1400', validFrom: as_of },
    positions: [
      { symbol: 'SYNTH-A', currency: 'KRW', quantity: '100', price: '100000', value_krw: '10000000', price_at: as_of },
      { symbol: 'SYNTH-B', currency: 'USD', quantity: '100', price: '100', value_krw: '14000000', price_at: as_of },
    ], unneeded: 'raw-only-marker',
  }
  await button('종목 추가').click()
  await page.getByLabel('종목 코드').fill('DRAFT')
  await page.getByLabel('평가액 (원)').fill('50000')
  await button('변경 적용').click()
  await upload({ ...file, calculated_equity_value_krw: 1 })
  await page.getByRole('alert').filter({ hasText: '합계가' }).waitFor()
  await upload(file)
  await page.getByText('2종목 · 24,000,000원').waitFor()
  await button('취소').click()
  await button('DRAFT 수정').waitFor()
  await upload(file)
  await button('보유 내역 교체').click()
  await button('SYNTH-A 수정').click()
  await page.getByLabel('연 기대수익률 (%)').fill('10')
  await button('변경 적용').click()
  await button('현금·상관 수정').click()
  await page.getByLabel('보유 현금 (원)').fill('1000000')
  await page.getByLabel('종목 간 상관계수 (%)').fill('25')
  await button('변경 적용').click()
  await page.getByText('25,000,000원', { exact: true }).waitFor()
  await page.getByText('7.44%', { exact: true }).waitFor()
  const table = page.getByRole('table', { name: '포트폴리오 예상 가치' })
  await table.waitFor()
  assert.equal(await table.getByRole('row').count(), 5)
  const principalOnly = await table.textContent()
  await button('미래 가치').click()
  assert.notEqual(await table.textContent(), principalOnly)
  await button('현재 가치').click()
  await page.getByRole('checkbox', { name: /월 저축/ }).check()
  await table.waitFor()
  assert.notEqual(await table.textContent(), principalOnly)
  const median = await table.getByRole('row').last().getByRole('cell').nth(2).textContent()
  // Optional documentation screenshots come only from this in-memory synthetic scenario.
  async function capture(name) {
    if (process.env.WEALTHLENS_PROOF !== '1') return
    await page.evaluate(() => document.fonts.ready)
    const path = fileURLToPath(new URL('../../docs/images/' + name + '.png', import.meta.url))
    await page.screenshot({ path, fullPage: true, animations: 'disabled' })
  }
  for (const width of [360, 1280]) {
    await page.setViewportSize({ width, height: 850 })
    await capture('portfolio-' + width)
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    assert.ok(await table.evaluate(element => element.scrollWidth <= element.parentElement.clientWidth + 1))
  }
  assert.equal(requests.length, 0)
  await button('은퇴 설계에 반영').click()
  const projected = page.locator('.summary article:first-child strong')
  await projected.waitFor()
  assert.equal(await projected.textContent(), median)
  assert.ok(await page.locator('.gridline span').evaluateAll(labels =>
    labels.every(label => label.offsetHeight <= Math.ceil(parseFloat(getComputedStyle(label).lineHeight)))))
  await capture('retirement')
  await button('시나리오 비교').click()
  await button('설계에 적용').first().waitFor()
  await page.locator('.compare-card:first-child strong').first().waitFor()
  assert.equal(await page.locator('.compare-card:first-child strong').first().textContent(), median)
  await button('은퇴 설계').click()
  await button('계획 저장').click()
  await page.getByRole('checkbox').check()
  await button('동의하고 가입하기').click()
  const phrase = crypto.randomUUID()
  await page.getByLabel('계획 암호 문구', { exact: true }).fill(phrase)
  await page.getByLabel('암호 문구 확인').fill(phrase)
  await button('암호화해 저장하기').click()
  await page.getByText('저장 완료', { exact: true }).waitFor()
  const saved = requests.find(request => request.method() === 'PUT').postData()
  assert.doesNotMatch(saved, /raw-only-marker|SYNTH|valueKrw|holdings|correlation/)
  assert.ok(!saved.includes(phrase))
  assert.match(JSON.parse(saved).portfolioCiphertext, /^v1\./)
  await page.reload()
  await button('내 계정').click()
  await button('저장한 계획 불러오기').click()
  await page.getByLabel('계획 암호 문구', { exact: true }).fill(phrase)
  await button('잠금 해제하고 불러오기').click()
  await button('포트폴리오 연결됨').waitFor()
  await projected.waitFor()
  assert.equal(await projected.textContent(), median)
  await button('내 포트폴리오').click()
  await button('SYNTH-B 수정').waitFor()
  await page.getByText('7.44%', { exact: true }).waitFor()
  await button('은퇴 설계 보기').click()
  await button('직접 입력으로 전환').click()
  assert.equal(await page.getByRole('textbox', { name: '현재 금융자산' }).inputValue(), '15,000')
  assert.deepEqual(errors, [])
})
