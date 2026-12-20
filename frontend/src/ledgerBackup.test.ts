import { expect, test } from 'vitest'
import * as backup from './ledgerBackup'
test('B8 JSON uses fatal UTF-8 decoding and rejects replacement characters', () => {
  expect(backup.decodeLedgerJson(new TextEncoder().encode('{"합성":1}').buffer)).toBe('{"합성":1}')
  expect(() => backup.decodeLedgerJson(new Uint8Array([0xff]).buffer)).toThrow(/UTF-8/)
  expect(() => backup.decodeLedgerJson(new TextEncoder().encode('{"name":"�"}').buffer)).toThrow(/손상/)
})
