export class ApiError extends Error {
  constructor(readonly status: number, message: string, readonly errors: { path: (string | number)[], reason: string }[] = []) { super(message) }
}
