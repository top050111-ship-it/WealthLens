import { cp, mkdir, readFile, readdir } from 'node:fs/promises'
import { extname } from 'node:path'
import { build } from 'vite'
import { copyHostingConfig } from './hosting-config.mjs'

/** @type {Record<string, string>} */
const mime = {
  '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.html': 'text/html; charset=utf-8', '.woff2': 'font/woff2',
}
const files = ['index.html', ...(await readdir('dist/assets')).map(name => 'assets/' + name)]
/** @type {[string, [string, string]][]} */
const assets = []
for (const file of files) {
  const type = mime[extname(file)]
  if (!type) throw new Error('Unexpected asset ' + file)
  const data = await readFile('dist/' + file, type === 'font/woff2' ? 'base64' : 'utf8')
  assets.push([file === 'index.html' ? '/' : '/' + file, [type, data]])
}
await build({
  configFile: false,
  plugins: [{
    name: 'embed-browser-assets',
    resolveId(id) { if (id === './assets.mjs') return '\0assets' },
    load(id) { if (id === '\0assets') return 'export const assets = new Map(' + JSON.stringify(assets) + ')' },
  }],
  build: {
    outDir: 'dist/server',
    lib: { entry: 'worker/index.mjs', formats: ['es'], fileName: () => 'index.js' },
    target: 'es2022', minify: false,
  },
})
await cp('drizzle', 'dist/drizzle', { recursive: true })
await mkdir('dist/.openai', { recursive: true })
if (!await copyHostingConfig('.openai/hosting.json', 'dist/.openai/hosting.json', process.env.WEALTHLENS_SITES_DEPLOY === '1')) {
  console.info('Local/hosted build: Sites hosting.json is absent; no Sites deployment configuration was emitted.')
}
