import assert from 'node:assert/strict'
import { once } from 'node:events'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { createServer } from 'node:http'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import test from 'node:test'
import { chromium } from 'playwright-core'
// The runtime import exercises the built artifact; its interface follows the Worker source.
const { default: worker } = /** @type {{ default: typeof import('../../frontend/worker/index.mjs').default }} */ (
  await import(new URL('../../frontend/dist/server/index.js', import.meta.url).href)
)

// Exercise the built Worker, its CSP and browser Origin checks over loopback.
// Only the Sites identity and D1 binding are provided by this test fixture.
/** @param {import('node:test').TestContext} t */
async function fixture(t) {
  const db = new DatabaseSync(':memory:')
  db.exec(readFileSync(new URL('../../frontend/drizzle/0000_profiles.sql', import.meta.url), 'utf8'))
  db.exec(readFileSync(new URL('../../frontend/drizzle/0001_portfolio.sql', import.meta.url), 'utf8'))
  const DB = {
    /** @param {string} sql */
    prepare(sql) {
      const statement = db.prepare(sql)
      return { bind: (/** @type {import('../../frontend/worker/types').SqlValue[]} */ ...values) => ({ first: () => statement.get(...values) ?? null }) }
    },
  }
  const server = createServer(async (req, res) => {
    const headers = new Headers()
    for (const [name, value] of Object.entries(req.headers)) {
      if (Array.isArray(value)) value.forEach(item => headers.append(name, item))
      else if (value !== undefined) headers.set(name, value)
    }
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
  const address = server.address()
  assert.ok(address && typeof address !== 'string')
  const origin = 'http://127.0.0.1:' + address.port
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
  /** @type {string[]} */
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
  const button = (/** @type {string} */ name) => page.getByRole('button', { name, exact: true })
  /** @type {string[]} */
  const errors = []
  /** @type {import("playwright-core").Request[]} */
  const requests = []
  page.on('pageerror', error => errors.push(error.message))
  page.on('request', request => {
    if (request.url().endsWith('/api/profile') || request.method() !== 'GET') requests.push(request)
    if (!request.url().startsWith(url + '/')) errors.push('unexpected network origin')
  })
  await page.goto(url)
  await button('내 포트폴리오').click()
  const upload = (/** @type {unknown} */ data) => page.locator('input[type=file]').setInputFiles({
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
  async function capture(/** @type {string} */ name) {
    if (process.env.WEALTHLENS_PROOF !== '1') return
    await page.evaluate(() => document.fonts.ready)
    const path = fileURLToPath(new URL('../../docs/images/' + name + '.png', import.meta.url))
    await page.screenshot({ path, fullPage: true, animations: 'disabled' })
  }
  for (const width of [360, 1280]) {
    await page.setViewportSize({ width, height: 850 })
    await capture('portfolio-' + width)
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    assert.ok(await table.evaluate(element => element.scrollWidth <= (element.parentElement?.clientWidth ?? 0) + 1))
  }
  assert.equal(requests.length, 0)
  await button('은퇴 설계에 반영').click()
  const projected = page.locator('.summary article:first-child strong')
  await projected.waitFor()
  assert.equal(await projected.textContent(), median)
  assert.ok(await page.locator('.gridline span').evaluateAll(labels =>
    labels.every(label => ('offsetHeight' in label ? label.offsetHeight : label.getBoundingClientRect().height) <= Math.ceil(parseFloat(getComputedStyle(label).lineHeight)))))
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
  const saved = requests.find(request => request.method() === 'PUT')?.postData()
  assert.equal(typeof saved, 'string')
  assert.ok(saved)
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

test('historical risk preview preserves holdings, retirement results and the saved plan', { timeout: 60000 }, async t => {
  const url = await fixture(t)
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN || '/usr/bin/google-chrome' })
  t.after(() => browser.close())
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
  page.setDefaultTimeout(10000)
  /** @type {string[]} */
  const errors = []
  /** @type {import("playwright-core").Request[]} */
  const requests = []
  /** @type {import("playwright-core").Request[]} */
  const previewRequests = []
  const marker = 'wealthlens-risk-a'
  let watchingPreview = false
  page.on('pageerror', error => errors.push(error.message))
  page.on('console', message => { if (message.text().includes(marker)) errors.push('historical data logged') })
  page.on('request', request => {
    requests.push(request)
    if (watchingPreview) previewRequests.push(request)
  })
  const button = (/** @type {string} */ name) => page.getByRole('button', { name, exact: true })
  const panel = page.getByRole('region', { name: '과거 위험 미리보기' })
  const upload = (/** @type {string} */ content) => panel.getByLabel('월별 총수익률 파일', { exact: true }).setInputFiles({
    name: 'monthly-returns.json', mimeType: 'application/json', buffer: Buffer.from(content),
  })
  const history = JSON.parse(readFileSync(new URL('../../frontend/fixtures/synthetic-monthly-returns-v1.json', import.meta.url), 'utf8'))
  const savedProfile = () => page.evaluate(async () => (await fetch('/api/profile')).json())
  const retirementValues = async () => {
    await page.getByRole('heading', { name: '나이별 자산 전망' }).waitFor()
    const summaries = page.locator('.summary strong')
    await summaries.last().waitFor()
    return summaries.allTextContents()
  }
  const portfolioValues = async () => {
    const outlook = page.getByRole('table', { name: '포트폴리오 예상 가치' })
    await outlook.waitFor()
    return [await page.locator('.inventory').textContent(), await page.locator('.allocation').textContent(), await outlook.textContent()]
  }

  await page.goto(url)
  await button('내 포트폴리오').click()
  await button('예시 포트폴리오 불러오기').click()
  await button('은퇴 설계에 반영').click()
  const retirementBefore = await retirementValues()
  await button('계획 저장').click()
  await page.getByRole('checkbox').check()
  await button('동의하고 가입하기').click()
  const phrase = crypto.randomUUID()
  await page.getByLabel('계획 암호 문구', { exact: true }).fill(phrase)
  await page.getByLabel('암호 문구 확인').fill(phrase)
  await button('암호화해 저장하기').click()
  await page.getByText('저장 완료', { exact: true }).waitFor()
  await button('확인').click()
  const savedBefore = await savedProfile()
  assert.match(savedBefore.profile.portfolioCiphertext, /^v1\./)

  await button('내 포트폴리오').click()
  const portfolioBefore = await portfolioValues()
  await page.evaluate(() => document.fonts.ready)
  watchingPreview = true
  await button('미리보기 열기').click()
  const chooser = page.waitForEvent('filechooser')
  await button('월별 총수익률 JSON 선택').click()
  await chooser
  await panel.getByLabel('월별 총수익률 파일', { exact: true }).dispatchEvent('cancel')
  assert.equal(await panel.getByRole('table').count(), 0)
  assert.deepEqual(await portfolioValues(), portfolioBefore)

  await upload('{not json')
  await panel.getByRole('alert').getByText('JSON 파일을 열 수 없습니다.').waitFor()
  assert.deepEqual(await portfolioValues(), portfolioBefore)
  await upload(JSON.stringify(history))
  const vol = panel.getByRole('table', { name: '종목별 과거 변동성' })
  await vol.getByText('7.03%', { exact: true }).waitFor()
  await vol.getByText('12.67%', { exact: true }).waitFor()
  await panel.getByText('변동성 커버리지 85.00%', { exact: true }).waitFor()
  const corr = panel.getByRole('table', { name: '종목 쌍별 과거 상관관계' })
  await corr.getByText('0.555', { exact: true }).waitFor()
  assert.match(await corr.textContent() ?? '', /2021-01 ~ 2023-12 · 36개월/)
  await panel.getByLabel('비교 기준 종목').selectOption('SYNTH-B')
  await corr.getByRole('rowheader', { name: 'SYNTH-A' }).waitFor()
  await corr.getByText('0.555', { exact: true }).waitFor()

  // Optional screenshots contain the synthetic fixture and the built app only.
  if (process.env.WEALTHLENS_RISK_PROOF) {
    for (const width of [1280, 360]) {
      await page.setViewportSize({ width, height: 900 })
      await panel.screenshot({ path: join(process.env.WEALTHLENS_RISK_PROOF, `historical-risk-${width}.png`),
        animations: 'disabled' })
    }
  }
  await page.setViewportSize({ width: 360, height: 850 })
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  assert.deepEqual(await portfolioValues(), portfolioBefore)

  await upload(JSON.stringify({ ...history, series: [history.series[0]] }))
  await panel.getByText('변동성 커버리지 60.00%', { exact: true }).waitFor()
  await vol.getByText('종목 이력 없음', { exact: true }).waitFor()
  assert.equal(await corr.getByText('0.555', { exact: true }).count(), 0)
  await upload('{"version":2}')
  await panel.getByRole('alert').getByText('월별 총수익률 파일 버전 1을 선택하세요.').waitFor()
  assert.equal(await vol.count(), 0)
  await upload(JSON.stringify(history))
  await vol.waitFor()
  await button('미리보기 닫기').click()
  assert.equal(await vol.count(), 0)
  assert.deepEqual(await portfolioValues(), portfolioBefore)
  assert.deepEqual(previewRequests.map(request => request.url()), [])
  watchingPreview = false

  await button('은퇴 설계 보기').click()
  assert.deepEqual(await retirementValues(), retirementBefore)
  assert.deepEqual(await savedProfile(), savedBefore)
  await button('내 포트폴리오').click()
  await button('미리보기 열기').click()
  await upload(JSON.stringify(history))
  await vol.waitFor()
  assert.ok(await page.evaluate(value => !JSON.stringify({ ...localStorage, ...sessionStorage }).includes(value), marker))
  await page.reload()
  assert.deepEqual(await savedProfile(), savedBefore)
  await button('내 계정').click()
  await button('저장한 계획 불러오기').click()
  await page.getByLabel('계획 암호 문구', { exact: true }).fill(phrase)
  await button('잠금 해제하고 불러오기').click()
  await button('포트폴리오 연결됨').waitFor()
  assert.deepEqual(await retirementValues(), retirementBefore)
  await button('내 포트폴리오').click()
  await button('미리보기 열기').waitFor()
  assert.equal(await vol.count(), 0)
  assert.deepEqual(await portfolioValues(), portfolioBefore)
  assert.equal(requests.filter(request => request.method() === 'PUT').length, 1)
  assert.ok(requests.every(request => request.url().startsWith(url + '/') &&
    !request.url().includes(marker) && !request.postData()?.includes(marker)))
  assert.deepEqual(errors, [])
})
