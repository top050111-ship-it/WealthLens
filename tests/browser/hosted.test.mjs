import assert from 'node:assert/strict'
import test from 'node:test'
import { readFile } from 'node:fs/promises'
import { maximalWorkbook } from '../fixtures/maxLedger.mjs'
import { chromium } from 'playwright-core'

const origin = process.env.WEALTHLENS_HOSTED_E2E_ORIGIN
const code = process.env.WEALTHLENS_HOSTED_E2E_CODE
if ((process.env.WEALTHLENS_REQUIRE_INTEGRATION === '1' || process.env.CI === 'true') && (!origin || !code)) {
  throw new Error('Hosted integration requires WEALTHLENS_HOSTED_E2E_ORIGIN and WEALTHLENS_HOSTED_E2E_CODE')
}

test('hosted invitation, PostgreSQL ledger and retirement vault', { skip: !origin || !code, timeout: 60000 }, async t => {
  assert.ok(origin && code)
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN || '/usr/bin/google-chrome' })
  t.after(() => browser.close())
  const page = await browser.newPage({ viewport: { width: 380, height: 820 } })
  /** @type {string[]} */
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  page.setDefaultTimeout(10_000)
  const button = (/** @type {string} */ name) => page.getByRole('button', { name, exact: true })
  await page.goto(origin)
  await button('초대 코드 사용').click()
  await page.getByLabel('일회용 코드').fill(code)
  await page.getByLabel('계정 암호').fill('synthetic browser login phrase')
  await page.getByRole('button', { name: '초대 코드 사용', exact: true }).last().click()
  await page.getByRole('heading', { name: '내 장부' }).waitFor()
  await page.getByLabel('이름', { exact: true }).fill('합성 브라우저 계좌')
  await page.getByLabel('금융기관').fill('합성 금융 기관')
  await page.getByLabel('계좌 유형').selectOption('general')
  await button('초안에 추가').click()
  await page.getByLabel('항목 종류').selectOption('assets')
  await page.getByLabel('이름', { exact: true }).fill('합성 현금')
  await page.getByLabel('계좌', { exact: true }).selectOption({ label: '합성 브라우저 계좌' })
  await page.getByLabel('자산 유형').selectOption('cash')
  await page.getByLabel('평가 통화').selectOption('KRW')
  await page.getByLabel('평가액 (KRW는 원, USD는 센트)').fill('10500000')
  await button('초안에 추가').click()
  await button('장부 저장').click()
  await page.getByRole('status').filter({ hasText: '장부를 저장했습니다.' }).waitFor()
  assert.equal(await page.getByText('10,500,000원', { exact: true }).count(), 2)
  await page.reload()
  await page.getByRole('heading', { name: '저장한 장부 요약' }).waitFor()
  assert.equal(await page.getByText('10,500,000원', { exact: true }).count(), 2)
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
  await page.getByLabel('가져올 CSV의 계좌').selectOption({ label: '합성 브라우저 계좌' })
  const date = await page.getByLabel('기준일', { exact: true }).inputValue()
  const csv = Buffer.from('asset_code,name,type,currency,minor_value,valuation_date\n' + `CSV-1,합성 추가분,cash,KRW,500,${date}\n`)
  for (let attempt = 0; attempt < 2; attempt++) {
    await page.getByLabel('자산 CSV').setInputFiles({ name: 'synthetic.csv', mimeType: 'text/csv', buffer: csv })
    const validated = page.waitForResponse(response => response.url().endsWith('/api/v1/workspace/validate') && response.request().method() === 'POST')
    await button('CSV를 초안에 적용').click()
    assert.equal((await validated).status(), 200)
    await button('CSV를 초안에 적용').waitFor({ state: 'hidden' })
  }
  await button('장부 저장').click()
  await page.getByText('10,500,500원', { exact: true }).first().waitFor()

  // A10: download the actual archived original and restore it through the UI.
  await button('서버 복구 기록 확인').click()
  const originalDownload = page.waitForEvent('download')
  await button('이전 원본 내려받기').click()
  await page.getByLabel('장부 계정 암호').fill('synthetic browser login phrase')
  await button('재인증하고 내려받기').click()
  const originalFile = await originalDownload
  const original = JSON.parse((await readFile(await originalFile.path())).toString('utf8'))
  assert.equal(original.assets.length, 1)
  assert.equal(original.assets[0].minor_value, 10500000)
  assert.match(originalFile.suggestedFilename(), /^wealthlens-original-.+\.json$/)
  await page.getByRole('dialog', { name: '저장 원본 다운로드 재인증' }).waitFor({ state: 'hidden' })
  await button('이 기록으로 복원').click()
  await page.getByLabel('장부 계정 암호').fill('synthetic browser login phrase')
  const restored = page.waitForResponse(response => response.url().endsWith('/api/v1/workspace/restore'))
  await button('재인증하고 복원').click()
  assert.equal((await restored).status(), 200)
  await page.getByRole('dialog', { name: '서버 장부 복원 재인증' }).waitFor({ state: 'hidden' })
  await page.getByText('10,500,000원', { exact: true }).first().waitFor()
  assert.equal(await page.getByText('10,500,500원', { exact: true }).count(), 0)

  // Maximum-cardinality Korean ledger: validate, save, export the actual browser
  // backup, re-import it, and save again against the same journal history.
  const maximum = Buffer.from(JSON.stringify(maximalWorkbook()))
  assert.equal(maximum.length, 7_869_065)
  await page.getByLabel('장부 JSON 백업').setInputFiles({ name: 'synthetic-max.json', mimeType: 'application/json', buffer: maximum })
  await page.getByText(/기준일 9999-12-31 · 계좌 100개 · 자산 200개/).waitFor()
  page.once('dialog', dialog => dialog.accept())
  await button('백업을 초안에 적용').click()
  let persisted = page.waitForResponse(response => response.url().endsWith('/api/v1/workspace') && response.request().method() === 'PUT')
  await button('장부 저장').click()
  assert.equal((await persisted).status(), 200)
  await page.getByRole('button', { name: '장부', exact: true }).waitFor()
  const plainDownload = page.waitForEvent('download')
  await button('장부 파일 내려받기').click()
  await page.getByLabel('장부 계정 암호').fill('synthetic browser login phrase')
  await button('재인증하고 내려받기').click()
  const plain = await plainDownload
  const exported = await readFile(await plain.path())
  assert.ok(exported.length > 7_869_065)
  assert.equal(exported.includes(10), false) // Compact JSON, no indentation/newlines.
  const envelope = JSON.parse(exported.toString('utf8'))
  assert.deepEqual(envelope.workspace, maximalWorkbook())
  assert.equal(envelope.metadata.schema_version, 1)
  assert.ok(envelope.metadata.exported_at && envelope.metadata.app_version)
  await page.getByLabel('장부 JSON 백업').setInputFiles({ name: 'synthetic-export.json', mimeType: 'application/json', buffer: exported })
  await button('백업을 초안에 적용').waitFor()
  assert.equal(await page.getByText(/409로 거부됩니다/).count(), 0)
  page.once('dialog', dialog => dialog.accept())
  await button('백업을 초안에 적용').click()
  persisted = page.waitForResponse(response => response.url().endsWith('/api/v1/workspace') && response.request().method() === 'PUT')
  await button('장부 저장').click()
  assert.equal((await persisted).status(), 200)
  await page.getByRole('button', { name: '장부', exact: true }).waitFor()

  await button('은퇴 계산기').click()
  await page.getByRole('heading', { name: '나이별 자산 전망' }).waitFor()
  await button('계획 저장').click()
  await page.getByRole('checkbox').check()
  await button('동의하고 가입하기').click()
  const passphrase = crypto.randomUUID()
  await page.getByLabel('계획 암호 문구', { exact: true }).fill(passphrase)
  await page.getByLabel('암호 문구 확인').fill(passphrase)
  await button('암호화해 저장하기').click()
  await button('확인').click()
  await button('내 계정').click()
  const download = page.waitForEvent('download')
  await button('암호화한 백업 내려받기').click()
  const backup = await download
  assert.equal(backup.suggestedFilename(), 'wealthlens-encrypted-backup.json')
  await button('암호화한 백업 열기').click()
  await page.getByLabel('백업 파일').setInputFiles(await backup.path())
  await page.getByLabel('계획 암호 문구', { exact: true }).fill(passphrase)
  await button('백업 잠금 해제').click()
  await page.getByText('불러옴', { exact: true }).waitFor()
  await button('다자산 전망').click()
  await page.getByLabel('자산군·상관·현금흐름 JSON').fill(JSON.stringify({
    version: 1, years: 1, paths: 1000, seed: 37, inflation_bps: 0,
    assets: [{ label: '합성', initial_krw: 100, monthly_saving_krw: 10, annual_return_bps: 0, annual_volatility_bps: 0 }],
    correlations_bps: [[10000]], goal: { month: 12, target_krw: 220 },
  }))
  await button('전망 실행').click()
  await page.getByRole('table', { name: '다자산 전망 분포' }).waitFor()
  await page.getByText(/12개월 목표 달성 100.0%/).waitFor()
  assert.deepEqual(errors, [])
})
