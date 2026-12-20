// This handler runs only behind Sites dispatch, which supplies the authenticated
// identity and owns session creation, verification and sign-out.
/** @param {unknown} data @param {number} [status] */
const json = (data, status = 200) => Response.json(data, {
  status, headers: {
    'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff',
    'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'",
    'Cross-Origin-Resource-Policy': 'same-origin',
  },
})

/** @param {Request} request */
async function body(request) {
  const reader = request.body?.getReader()
  if (!reader) return null
  let size = 0
  const decoder = new TextDecoder()
  let text = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    size += value.byteLength
    if (size > (request.method === 'PUT' ? 64000 : 5000)) {
      await reader.cancel()
      return null
    }
    text += decoder.decode(value, { stream: true })
  }
  try {
    const data = JSON.parse(text + decoder.decode())
    return data && typeof data === 'object' && !Array.isArray(data) ? data : null
  } catch {
    return null
  }
}

const columns = 'revision, encrypted_plan AS ciphertext, encrypted_portfolio AS portfolioCiphertext, updated_at AS updatedAt'
const conflict = () => json({ error: 'refresh' }, 409)
const invalid = () => json({ error: 'invalid' }, 400)

/** @param {unknown} value @param {number} max */
function envelope(value, max) {
  return typeof value === 'string' && value.length <= max &&
    /^v1\.[A-Za-z0-9+/]{22}==\.[A-Za-z0-9+/]{16}\.[A-Za-z0-9+/]{64,}={0,2}$/.test(value)
}

/** @param {Request} request @param {import('./types').Database} db */
export async function account(request, db) {
  const owner = request.headers.get('oai-authenticated-user-id')
  if (!owner) return json({ error: 'sign_in' }, 401)
  const method = request.method
  if (method === 'GET') {
    const row = await db.prepare(`SELECT ${columns} FROM profiles WHERE owner_id = ?`).bind(owner).first()
    return json({ profile: row })
  }
  if (!['POST', 'PUT', 'DELETE'].includes(method)) return json({ error: 'method' }, 405)
  if (request.headers.get('origin') !== new URL(request.url).origin ||
      request.headers.get('x-wealthlens') !== 'profile' ||
      request.headers.get('content-type') !== 'application/json') {
    return json({ error: 'forbidden' }, 403)
  }
  const data = await body(request)
  if (!data) return invalid()
  const fields = Object.keys(data).length
  if (method === 'POST') {
    if (fields !== 1 || data.consentVersion !== 1) return invalid()
    const row = await db.prepare(`INSERT INTO profiles (owner_id, revision, updated_at, consent_version)
      VALUES (?, ?, ?, 1) ON CONFLICT (owner_id) DO NOTHING RETURNING ${columns}`)
      .bind(owner, crypto.randomUUID(), Date.now()).first()
    return row ? json({ profile: row }, 201) : conflict()
  }
  if (typeof data.revision !== 'string' || data.revision.length !== 36) return invalid()
  if (method === 'DELETE') {
    if (fields !== 1) return invalid()
    const deleted = await db.prepare('DELETE FROM profiles WHERE owner_id = ? AND revision = ? RETURNING revision')
      .bind(owner, data.revision).first()
    return deleted ? json({ profile: null }) : conflict()
  }
  // Legacy clients omit the portfolio, while an explicit null clears it.
  const replace = Object.hasOwn(data, 'portfolioCiphertext')
  if (fields !== (replace ? 3 : 2) || !envelope(data.ciphertext, 4096) ||
      (replace && data.portfolioCiphertext !== null && !envelope(data.portfolioCiphertext, 55000))) return invalid()
  const row = await db.prepare(`UPDATE profiles SET encrypted_plan = ?,
    encrypted_portfolio = CASE WHEN ? THEN ? ELSE encrypted_portfolio END, revision = ?, updated_at = ?
    WHERE owner_id = ? AND revision = ? RETURNING ${columns}`)
    .bind(data.ciphertext, Number(replace), data.portfolioCiphertext ?? null,
      crypto.randomUUID(), Date.now(), owner, data.revision).first()
  return row ? json({ profile: row }) : conflict()
}
