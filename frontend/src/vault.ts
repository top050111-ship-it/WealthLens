import { t as tr } from './i18n'
import { modelVersion, validPlan, type Plan } from './model'
import { validSavedPortfolio, type SavedPortfolio } from './portfolio'
import { ApiError } from './apiError'
import { requestJson } from './http'
import { commonPassword } from './passwordPolicy'

export type Profile = {
  revision: string, updatedAt: number, ciphertext: string | null, portfolioCiphertext?: string | null
}

export async function requestProfile(method = 'GET', body?: object): Promise<Profile | null> {
  try {
    const value = await requestJson('/api/profile', method, body, 'profile')
    if (!value || typeof value !== 'object' || !('profile' in value)) throw new ApiError(502, tr("보관함 응답 형식을 확인할 수 없습니다."))
    const profile = (value as { profile: Profile | null }).profile
    if (profile !== null && (!profile || typeof profile.revision !== 'string' || typeof profile.updatedAt !== 'number' || !Number.isFinite(profile.updatedAt) || (profile.portfolioCiphertext !== undefined && profile.portfolioCiphertext !== null && typeof profile.portfolioCiphertext !== 'string') || !(profile.ciphertext === null || typeof profile.ciphertext === 'string'))) throw new ApiError(502, tr("보관함 응답 형식을 확인할 수 없습니다."))
    return profile
  } catch (reason) {
    if (reason instanceof ApiError && reason.status === 401) throw new Error('signin')
    if (reason instanceof ApiError && reason.status === 409) throw new Error('changed')
    throw reason
  }
}

const encode = (bytes: Uint8Array) => btoa(String.fromCharCode(...bytes))
const decode = (text: string) => Uint8Array.from(atob(text), c => c.charCodeAt(0))
const encoder = new TextEncoder()
const planDomain = 'WealthLens/retirement/v1'
const portfolioDomain = 'WealthLens/portfolio/v1'

async function deriveKey(passphrase: string, salt: Uint8Array<ArrayBuffer>) {
  const material = await crypto.subtle.importKey(
    'raw', encoder.encode(passphrase.normalize('NFC')), 'PBKDF2', false, ['deriveKey'],
  )
  return crypto.subtle.deriveKey(
    { name: 'PBKDF2', hash: 'SHA-256', salt, iterations: 600000 },
    material, { name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt'],
  )
}

async function encrypt(value: object, passphrase: string, domain: string, blockBytes: number) {
  if (passphrase.trim().length < 12) throw new Error('invalid')
  if (commonPassword(passphrase)) throw new Error('weak')
  const salt = crypto.getRandomValues(new Uint8Array(16))
  const iv = crypto.getRandomValues(new Uint8Array(12))
  const key = await deriveKey(passphrase, salt)
  const bytes = encoder.encode(JSON.stringify(value))
  const data = new Uint8Array(Math.ceil(bytes.length / blockBytes) * blockBytes).fill(32)
  data.set(bytes)
  const ciphertext = await crypto.subtle.encrypt(
    { name: 'AES-GCM', iv, additionalData: encoder.encode(domain) }, key, data,
  )
  return ['v1', encode(salt), encode(iv), encode(new Uint8Array(ciphertext))].join('.')
}

async function decrypt(envelope: string, passphrase: string, domain: string) {
  const [version, salt, iv, ciphertext] = envelope.split('.')
  if (version !== 'v1') throw new Error('unsupported')
  const key = await deriveKey(passphrase, decode(salt))
  const bytes = await crypto.subtle.decrypt(
    { name: 'AES-GCM', iv: decode(iv), additionalData: encoder.encode(domain) }, key, decode(ciphertext),
  )
  return JSON.parse(new TextDecoder().decode(bytes))
}

export async function encryptPlan(plan: Plan, passphrase: string) {
  if (!validPlan(plan)) throw new Error('invalid')
  return encrypt({ modelVersion, plan }, passphrase, planDomain, 512)
}

export async function encryptPortfolio(saved: SavedPortfolio, passphrase: string) {
  if (!validSavedPortfolio(saved)) throw new Error('invalid')
  return encrypt(saved, passphrase, portfolioDomain, 4096)
}

export async function decryptPortfolio(envelope: string, passphrase: string): Promise<SavedPortfolio> {
  const value = await decrypt(envelope, passphrase, portfolioDomain)
  if (!validSavedPortfolio(value)) throw new Error('unsupported')
  return value
}

export async function decryptPlan(envelope: string, passphrase: string): Promise<Plan> {
  const data = await decrypt(envelope, passphrase, planDomain)
  if (data.modelVersion !== modelVersion || !validPlan(data.plan)) throw new Error('unsupported')
  return data.plan
}

export function secureBackup(profile: Profile) {
  if (!profile.ciphertext) throw new Error('empty')
  return JSON.stringify({
    version: 1, ciphertext: profile.ciphertext, portfolioCiphertext: profile.portfolioCiphertext ?? null,
  })
}

export async function openBackup(file: File, passphrase: string) {
  if (file.size > 64_000) throw new Error('size')
  const data = JSON.parse(await file.text())
  if (!data || Object.keys(data).length !== 3 || data.version !== 1 ||
      typeof data.ciphertext !== 'string' || data.ciphertext.length > 4096 ||
      !(data.portfolioCiphertext === null ||
        (typeof data.portfolioCiphertext === 'string' && data.portfolioCiphertext.length <= 55000))) {
    throw new Error('format')
  }
  const [plan, saved] = await Promise.all([
    decryptPlan(data.ciphertext, passphrase),
    data.portfolioCiphertext ? decryptPortfolio(data.portfolioCiphertext, passphrase) : null,
  ])
  return { plan, saved }
}
