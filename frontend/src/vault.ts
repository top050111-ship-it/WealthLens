import { modelVersion, validPlan, type Plan } from './model'

export type Profile = { revision: string, updatedAt: number, ciphertext: string | null }

export async function requestProfile(method = 'GET', body?: object): Promise<Profile | null> {
  const response = await fetch('/api/profile', {
    method, mode: 'same-origin', referrerPolicy: 'same-origin', redirect: 'error', cache: 'no-store',
    headers: { 'Content-Type': 'application/json', 'X-WealthLens': 'profile' },
    body: body ? JSON.stringify(body) : undefined,
  })
  if (response.status === 401) throw new Error('signin')
  if (response.status === 409) throw new Error('changed')
  if (!response.ok) throw new Error('unavailable')
  return (await response.json()).profile
}

const encode = (bytes: Uint8Array) => btoa(String.fromCharCode(...bytes))
const decode = (text: string) => Uint8Array.from(atob(text), c => c.charCodeAt(0))
const encoder = new TextEncoder()
const domain = encoder.encode('WealthLens/retirement/v1')

async function deriveKey(passphrase: string, salt: Uint8Array<ArrayBuffer>) {
  const material = await crypto.subtle.importKey(
    'raw', encoder.encode(passphrase.normalize('NFC')), 'PBKDF2', false, ['deriveKey'],
  )
  return crypto.subtle.deriveKey(
    { name: 'PBKDF2', hash: 'SHA-256', salt, iterations: 600000 },
    material, { name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt'],
  )
}

export async function encryptPlan(plan: Plan, passphrase: string) {
  if (!validPlan(plan) || passphrase.trim().length < 12) throw new Error('invalid')
  const salt = crypto.getRandomValues(new Uint8Array(16))
  const iv = crypto.getRandomValues(new Uint8Array(12))
  const key = await deriveKey(passphrase, salt)
  const data = JSON.stringify({ modelVersion, plan }).padEnd(512)
  const ciphertext = await crypto.subtle.encrypt(
    { name: 'AES-GCM', iv, additionalData: domain }, key, encoder.encode(data),
  )
  return ['v1', encode(salt), encode(iv), encode(new Uint8Array(ciphertext))].join('.')
}

export async function decryptPlan(envelope: string, passphrase: string): Promise<Plan> {
  const [version, salt, iv, ciphertext] = envelope.split('.')
  if (version !== 'v1') throw new Error('unsupported')
  const key = await deriveKey(passphrase, decode(salt))
  const bytes = await crypto.subtle.decrypt(
    { name: 'AES-GCM', iv: decode(iv), additionalData: domain }, key, decode(ciphertext),
  )
  const data = JSON.parse(new TextDecoder().decode(bytes))
  if (data.modelVersion !== modelVersion || !validPlan(data.plan)) throw new Error('unsupported')
  return data.plan
}
