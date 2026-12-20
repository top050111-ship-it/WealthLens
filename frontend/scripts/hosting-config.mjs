import { cp } from 'node:fs/promises'

/** @param {string} source @param {string} destination @param {boolean} required */
export async function copyHostingConfig(source, destination, required) {
  try {
    await cp(source, destination)
    return true
  } catch (error) {
    if (!(error instanceof Error) || !('code' in error) || error.code !== 'ENOENT') throw error
    if (required) throw new Error('Sites deployment requires frontend/.openai/hosting.json')
    return false
  }
}
