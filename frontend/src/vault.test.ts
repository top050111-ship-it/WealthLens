import { expect, test } from 'vitest'
import { example } from './model'
import { decryptPlan, encryptPlan, decryptPortfolio, encryptPortfolio } from './vault'
import { samplePortfolio } from './portfolio'

test('one plan uses different ciphertext on each save and rejects wrong keys and tampering', async () => {
  const phrase = 'synthetic-only-passphrase'
  const blob = await encryptPlan(example, phrase)
  expect(await encryptPlan(example, phrase)).not.toBe(blob)
  expect(blob).not.toContain(phrase)
  expect(await decryptPlan(blob, phrase)).toEqual(example)
  await expect(decryptPlan(blob, 'different-phrase')).rejects.toThrow()
  const corrupted = blob.slice(0, -4) + (blob.endsWith('AAAA') ? 'BBBB' : 'AAAA')
  await expect(decryptPlan(corrupted, phrase)).rejects.toThrow()
})

test('the separate portfolio envelope fits 100 long Korean names and requires its own domain', async () => {
  const phrase = crypto.randomUUID()
  const holdings = Array.from({ length: 100 }, (_, i) => ({
    symbol: String(i).padStart(40, 'A'), name: '가'.repeat(80), valueKrw: 999999999, volatility: 99.9, growth: -29.9,
  }))
  const saved = { portfolio: { ...samplePortfolio, holdings, cashKrw: 0 }, linked: true }
  const blob = await encryptPortfolio(saved, phrase)
  expect(blob.length).toBeLessThanOrEqual(55000)
  expect(blob).not.toContain('가')
  expect(await decryptPortfolio(blob, phrase)).toEqual(saved)
  await expect(decryptPlan(blob, phrase)).rejects.toThrow()
  await expect(decryptPortfolio(blob, crypto.randomUUID())).rejects.toThrow()
  await expect(encryptPortfolio({ ...saved, portfolio: { ...saved.portfolio, cashKrw: -1 } }, phrase)).rejects.toThrow()
})

test('new vault encryption rejects a common passphrase', async () => {
  await expect(encryptPlan(example, 'passwordpassword')).rejects.toThrow('weak')
})
