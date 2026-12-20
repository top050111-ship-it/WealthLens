import { expect, test } from 'vitest'
import { parseLedgerCsv } from './ledgerCsv'

const header = 'asset_code,name,type,currency,minor_value,valuation_date'
const csv = header + '\r\nAA,"합성, \"\"현금\"\"",cash,KRW,500,2024-12-19\r\n'

test('B10 header errors include the exact expected format', async () => {
  await expect(parseLedgerCsv('wrong,columns\n', 'synthetic', '2024-12-19')).rejects.toThrow(header)
})

test('CSV accepts quoted fields and assigns stable identifiers within the selected account', async () => {
  const rows = await parseLedgerCsv(csv, 'synthetic-account', '2024-12-19')
  expect(rows[0]).toMatchObject({ name: '합성, "현금"', type: 'cash', minor_value: 500, quote: null })
  expect((await parseLedgerCsv(csv, 'synthetic-account', '2024-12-19'))[0].id).toBe(rows[0].id)
  expect((await parseLedgerCsv(csv, 'other-account', '2024-12-19'))[0].id).not.toBe(rows[0].id)
})

test('CSV fails as a unit for duplicate codes, future dates and malformed values', async () => {
  await expect(parseLedgerCsv(csv + 'AA,중복,equity,KRW,100,2024-12-19', 'account', '2024-12-19'))
    .rejects.toThrow('중복')
  await expect(parseLedgerCsv(csv.replace('2024-12-19', '2024-12-20'), 'account', '2024-12-19')).rejects.toThrow('날짜')
  await expect(parseLedgerCsv(csv.replace(',500,', ',-500,'), 'account', '2024-12-19')).rejects.toThrow('평가액')
  await expect(parseLedgerCsv(header + '\nAA,"열린 따옴표', 'account', '2024-12-19')).rejects.toThrow('따옴표')
})

test('strictly decodes UTF-8 BOM, CP949 and UTF-16 BOM and rejects replacement/NUL', async () => {
  const { decodeLedgerCsv } = await import('./ledgerCsv')
  const data = new TextEncoder().encode('\uFEFF' + csv)
  expect(decodeLedgerCsv(data.buffer)).toBe(csv)
  // CP949 bytes for 합성.
  expect(decodeLedgerCsv(new Uint8Array([0xc7, 0xd5, 0xbc, 0xba]).buffer)).toBe('합성')
  for (const little of [true, false]) {
    const buffer = new ArrayBuffer(2 + csv.length * 2), view = new DataView(buffer)
    view.setUint16(0, 0xfeff, little)
    for (let i = 0; i < csv.length; i++) view.setUint16(2 + i * 2, csv.charCodeAt(i), little)
    expect(decodeLedgerCsv(buffer)).toBe(csv)
  }
  expect(() => decodeLedgerCsv(new TextEncoder().encode('손상\uFFFD').buffer)).toThrow('손상')
  expect(() => decodeLedgerCsv(new Uint8Array([0]).buffer)).toThrow('NUL')
})
