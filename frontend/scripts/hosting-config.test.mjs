import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, test } from 'vitest'
import { copyHostingConfig } from './hosting-config.mjs'

test('Sites deployment fails without config; local builds may omit it and valid configs are copied', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'wealthlens-build-'))
  const source = join(directory, 'hosting.json'), output = join(directory, 'copied.json')
  try {
    await expect(copyHostingConfig(source, output, true)).rejects.toThrow('Sites deployment requires')
    expect(await copyHostingConfig(source, output, false)).toBe(false)
    const value = JSON.stringify({ synthetic: true })
    await writeFile(source, value)
    expect(await copyHostingConfig(source, output, true)).toBe(true)
    expect(await readFile(output, 'utf8')).toBe(value)
  } finally { await rm(directory, { recursive: true }) }
})
