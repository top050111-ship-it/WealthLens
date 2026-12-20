// Keep in sync with backend/app/hosted_boundary.py; see docs/draft-and-size-limits.md.
// The v1 schema's conservative compact UTF-8 bound (including JSON escapes) is below 16 MiB (journal cap 500).
export const ledgerBytesLimit = 16 * 1024 * 1024
// 200 CSV rows with six bounded columns fit well below the existing 256,000 byte allowance.
export const csvBytesLimit = 256_000
export const jsonBytes = (value: unknown) => new TextEncoder().encode(JSON.stringify(value)).byteLength
export const sizeMessage = (current: number, limit: number) =>
  `현재 ${current.toLocaleString('ko-KR')}B / 허용 ${limit.toLocaleString('ko-KR')}B`

export function decodeLedgerJson(bytes: ArrayBuffer): string {
  let text: string
  try { text = new TextDecoder('utf-8', { fatal: true }).decode(bytes) }
  catch { throw new Error('장부 JSON은 유효한 UTF-8이어야 합니다.') }
  if (text.includes('\uFFFD')) throw new Error('JSON에 손상 대체 문자가 있습니다. 원본 인코딩을 확인하세요.')
  return text
}

export function parseLedgerJson(text: string): unknown {
  return JSON.parse(text, (key, value) => {
    if (key.includes('\uFFFD') || typeof value === 'string' && value.includes('\uFFFD')) {
      throw new Error('JSON에 손상 대체 문자가 있습니다. 원본 인코딩을 확인하세요.')
    }
    return value
  })
}
