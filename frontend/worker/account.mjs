// This handler runs only behind Sites dispatch, which supplies the authenticated
// identity and owns session creation, verification and sign-out.
const json = (data, status = 200) => Response.json(data, {
  status, headers: {
    'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff',
    'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'",
    'Cross-Origin-Resource-Policy': 'same-origin',
  },
})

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
    if (size > 5000) {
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

const columns = 'revision, encrypted_plan AS ciphertext, updated_at AS updatedAt'
const conflict = () => json({ error: 'refresh' }, 409)
const invalid = () => json({ error: 'invalid' }, 400)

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
  if (fields !== 2 || typeof data.ciphertext !== 'string' || data.ciphertext.length > 4096 ||
      !/^v1\.[A-Za-z0-9+/]{22}==\.[A-Za-z0-9+/]{16}\.[A-Za-z0-9+/]{64,}={0,2}$/.test(data.ciphertext)) {
    return invalid()
  }
  const row = await db.prepare(`UPDATE profiles SET encrypted_plan = ?, revision = ?, updated_at = ?
    WHERE owner_id = ? AND revision = ? RETURNING ${columns}`)
    .bind(data.ciphertext, crypto.randomUUID(), Date.now(), owner, data.revision).first()
  return row ? json({ profile: row }) : conflict()
}
