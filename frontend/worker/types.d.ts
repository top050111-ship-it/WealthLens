export type SqlValue = string | number | bigint | null | Uint8Array
export type Database = {
  prepare(sql: string): {
    bind(...values: SqlValue[]): {
      first(): Record<string, unknown> | null | Promise<Record<string, unknown> | null>
    }
  }
}
