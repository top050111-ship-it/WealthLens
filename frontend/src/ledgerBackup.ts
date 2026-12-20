// Keep in sync with backend/app/hosted_boundary.py; see docs/draft-and-size-limits.md.
// The v1 schema's conservative compact UTF-8 bound (including JSON escapes) is below 16 MiB (journal cap 500).
export const ledgerBytesLimit = 16 * 1024 * 1024
// 200 CSV rows with six bounded columns fit well below the existing 256,000 byte allowance.
export const csvBytesLimit = 256_000
export const jsonBytes = (value: unknown) => new TextEncoder().encode(JSON.stringify(value)).byteLength
export const sizeMessage = (current: number, limit: number) =>
  `현재 ${current.toLocaleString('ko-KR')}B / 허용 ${limit.toLocaleString('ko-KR')}B`
