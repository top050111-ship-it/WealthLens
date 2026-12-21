import { t as tr } from './i18n'
const columns = ['asset_code', 'name', 'type', 'currency', 'minor_value', 'valuation_date']
export const csvHeader = columns.join(',')
const assetTypes = ['cash', 'deposit', 'bond', 'equity', 'fund', 'pension', 'alternative', 'property', 'insurance']

function parseCsv(text: string) {
  const rows: string[][] = []
  let row: string[] = []
  let field = ''
  let state: 'field' | 'quoted' | 'closed' = 'field'
  const finishField = () => { row.push(field); field = ''; state = 'field' }
  const finishRow = () => { finishField(); rows.push(row); row = [] }
  for (let i = 0; i < text.length; i++) {
    const char = text[i]
    if (state === 'quoted') {
      if (char === '"' && text[i + 1] === '"') { field += '"'; i++ }
      else if (char === '"') state = 'closed'
      else field += char
    } else if (char === ',') {
      finishField()
    } else if (char === '\n' || char === '\r') {
      if (char === '\r' && text[i + 1] === '\n') i++
      finishRow()
    } else if (state === 'closed' || (char === '"' && field.length)) {
      throw new Error(tr("CSV 따옴표 형식을 확인하세요."))
    } else if (char === '"') state = 'quoted'
    else field += char
  }
  if (state === 'quoted') throw new Error(tr("CSV 따옴표가 닫혀 있지 않습니다."))
  if (row.length || field || state === 'closed') finishRow()
  return rows
}

async function assetId(account: string, code: string) {
  // Stable per-account import identity, independent of the order of the rows.
  const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(`WealthLens/CSV/v1:${account}:${code}`)))
  hash[6] = (hash[6] & 15) | 128
  hash[8] = (hash[8] & 63) | 128
  const hex = Array.from(hash.slice(0, 16), byte => byte.toString(16).padStart(2, '0')).join('')
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-')
}

export async function parseLedgerCsv(text: string, accountId: string, asOf: string) {
  const [header, ...rows] = parseCsv(text.replace(/^\uFEFF/, ''))
  if (!header || header.length !== columns.length || columns.some((key, i) => key !== header[i])) {
    throw new Error(tr("CSV 열 이름과 순서를 확인하세요. 기대 헤더: ") + csvHeader)
  }
  if (rows.length < 1 || rows.length > 200) throw new Error(tr("CSV 자산 행은 1~200개까지 가능합니다."))
  const codes = new Set<string>()
  return Promise.all(rows.map(async (row, index) => {
    const [code, name, type, currency, value, day] = row.map(value => value.trim())
    const date = new Date(day + 'T00:00:00Z')
    if (row.length !== columns.length || !/^[A-Z0-9][A-Z0-9._-]{0,39}$/.test(code) ||
        !name || name.length > 120 || /[\u0000-\u001f\u007f]/.test(name) || !assetTypes.includes(type) ||
        (currency !== 'KRW' && currency !== 'USD') || !/^\d+$/.test(value) || Number(value) > 100_000_000_000 ||
        !/^\d{4}-\d{2}-\d{2}$/.test(day) || !Number.isFinite(date.getTime()) ||
        date.toISOString().slice(0, 10) !== day || day > asOf) {
      throw new Error(tr("CSV {0}행의 코드·평가액·통화·날짜를 확인하세요.", index + 2))
    }
    if (codes.has(code)) throw new Error(tr("CSV {0}행의 자산 코드가 중복됩니다.", index + 2))
    codes.add(code)
    return { id: await assetId(accountId, code), csv_code: code, account_id: accountId, bucket_id: null, name, type,
      currency, minor_value: Number(value), valuation_date: day, quote: null }
  }))
}

// WHATWG euc-kr includes the CP949 extension. Decode strictly before parsing any rows.
export function decodeLedgerCsv(bytes: ArrayBuffer): string {
  const data = new Uint8Array(bytes)
  let text: string
  try {
    if (data[0] === 0xef && data[1] === 0xbb && data[2] === 0xbf) text = new TextDecoder('utf-8', { fatal: true }).decode(data)
    else if (data[0] === 0xff && data[1] === 0xfe) text = new TextDecoder('utf-16le', { fatal: true }).decode(data)
    else if (data[0] === 0xfe && data[1] === 0xff) text = new TextDecoder('utf-16be', { fatal: true }).decode(data)
    else {
      try { text = new TextDecoder('utf-8', { fatal: true }).decode(data) }
      catch { text = new TextDecoder('euc-kr', { fatal: true }).decode(data) }
    }
  } catch { throw new Error(tr("CSV 인코딩을 확인하세요. UTF-8, EUC-KR/CP949 또는 BOM이 있는 UTF-16을 사용하세요.")) }
  if (text.includes('\uFFFD') || text.includes('\0')) throw new Error(tr("CSV에 손상된 문자 또는 NUL이 있습니다. 원본 인코딩을 확인하세요."))
  return text.replace(/^\uFEFF/, '')
}
