import { expect, test } from 'vitest'
import * as backup from './ledgerBackup'
test('B8 JSON uses fatal UTF-8 decoding and rejects replacement characters', () => {
  expect(backup.decodeLedgerJson(new TextEncoder().encode('{"합성":1}').buffer)).toBe('{"합성":1}')
  expect(() => backup.decodeLedgerJson(new Uint8Array([0xff]).buffer)).toThrow(/UTF-8/)
  expect(() => backup.decodeLedgerJson(new TextEncoder().encode('{"name":"�"}').buffer)).toThrow(/손상/)
})

test('B8 escaped replacement characters in keys and values are rejected without rejecting literal escape text', () => {
  const escaped = String.fromCharCode(92) + 'uFFFD'
  expect(() => backup.parseLedgerJson('{"name":"' + escaped + '"}')).toThrow(/손상/)
  expect(() => backup.parseLedgerJson('{"' + escaped + '":1}')).toThrow(/손상/)
  expect(backup.parseLedgerJson(JSON.stringify({ name: escaped }))).toEqual({ name: escaped })
})
