import { expect, test } from 'vitest'
import { example } from './model'
import { decryptPlan, encryptPlan } from './vault'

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
