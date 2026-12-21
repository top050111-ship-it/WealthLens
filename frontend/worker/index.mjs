import { account } from './account.mjs'
import { assets } from './assets.mjs'

const headers = {
  'Content-Security-Policy': "default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; worker-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; form-action 'self'",
  'Cache-Control': 'private, no-store',
  'X-Content-Type-Options': 'nosniff',
  'X-Frame-Options': 'DENY',
  'Referrer-Policy': 'same-origin',
  'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
}

export default {
  /** @param {Request} request @param {{ DB: import('./types').Database }} env */
  async fetch(request, env) {
    const path = new URL(request.url).pathname
    try {
      if (path === '/api/profile') return await account(request, env.DB)
      const asset = assets.get(path === '/demo' ? '/' : path)
      if (!asset || !['GET', 'HEAD'].includes(request.method)) return new Response(null, { status: 404, headers })
      const [type, content] = asset
      const bytes = type === 'font/woff2' ? Uint8Array.from(atob(content), c => c.charCodeAt(0)) : content
      return new Response(request.method === 'HEAD' ? null : bytes, {
        headers: { ...headers, 'Content-Type': type },
      })
    } catch {
      return new Response(null, { status: 503, headers })
    }
  },
}
