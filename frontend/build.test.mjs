import { spawnSync } from 'node:child_process'
import { copyFileSync, mkdtempSync, readFileSync, rmSync, statSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { expect, onTestFinished, test } from 'vitest'

function build(config) {
  const cwd = mkdtempSync(join(tmpdir(), 'smm-build-'))
  onTestFinished(() => rmSync(cwd, { recursive: true, force: true }))
  copyFileSync('package.json', join(cwd, 'package.json'))
  symlinkSync(resolve('frontend'), join(cwd, 'frontend'))
  symlinkSync(resolve('node_modules'), join(cwd, 'node_modules'))
  writeFileSync(join(cwd, 'esbuild.config.json'), JSON.stringify(config))
  const result = spawnSync('npm', ['run', 'build-only'], { cwd, encoding: 'utf8' })
  return { cwd, ...result }
}

test.each([{}, { entryPoints: [] }])('rejects a build without entry points (%j)', (config) => {
  const { status, stderr } = build(config)
  expect(status).toBe(1)
  expect(stderr).toContain('nonempty entryPoints array')
})

test('emits a JavaScript bundle for every configured entry point', () => {
  const config = JSON.parse(readFileSync('esbuild.config.json', 'utf8'))
  const { cwd, status, stderr } = build(config)
  expect(status, stderr).toBe(0)
  expect(config.entryPoints).toContain('frontend/map.tsx')
  for (const entry of config.entryPoints) {
    const bundle = entry.replace(/^frontend\//, '').replace(/\.tsx?$/, '.js')
    expect(statSync(join(cwd, 'dist', bundle)).size).toBeGreaterThan(0)
  }
})
