import { buildSync } from 'esbuild'
import { readFileSync } from 'node:fs'

const config = JSON.parse(readFileSync('esbuild.config.json', 'utf8'))

if (!Array.isArray(config.entryPoints) || config.entryPoints.length === 0) {
  throw new Error('esbuild.config.json must specify a nonempty entryPoints array')
}

buildSync(config)
