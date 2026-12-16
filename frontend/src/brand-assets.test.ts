import { createHash } from 'node:crypto'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, test } from 'vitest'

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..')

function repoFile(relativePath: string): string {
  return resolve(REPO_ROOT, relativePath)
}

function readBytes(relativePath: string): Buffer {
  return readFileSync(repoFile(relativePath))
}

function sha256(bytes: Buffer): string {
  return createHash('sha256').update(bytes).digest('hex')
}

function pngHeader(bytes: Buffer): {
  width: number
  height: number
  bitDepth: number
  colorType: number
} {
  expect(bytes.subarray(0, 8).toString('hex')).toBe('89504e470d0a1a0a')
  return {
    width: bytes.readUInt32BE(16),
    height: bytes.readUInt32BE(20),
    bitDepth: bytes[24],
    colorType: bytes[25],
  }
}

const COPIED_ASSETS = [
  'icon-512.png',
  'icon-192.png',
  'icon-32.png',
  'icon-16.png',
  'favicon.ico',
  'apple-touch-icon.png',
] as const

const CANONICAL_HASHES: Record<string, string> = {
  'assets/icon-512.png': '3823afc75b50ed3e86819e7ed10c1c671b97bb57b84bab15a31b50e85fbef62a',
  'assets/icon-192.png': '0d68c21b30f2b8c46ca96031a0d8037061aaaf6d427151129d14da27c73c0682',
  'assets/icon-32.png': '6c122ceb487f78c7d917b2065915f7075aeb992f86a99eba813b5c4d5907e8d0',
  'assets/icon-16.png': '4f192d0cf2178194aae1b1a103fee78c8e473417c2fc91df3599f760564dbee0',
  'assets/favicon.ico': '835009120d8bc41c5fd7ad112fe418cce0c7a4281b2066938237c313113ff4b6',
  'assets/apple-touch-icon.png':
    'd277875c1bda13f7f34161e97f0f6bcc49de758665b7859c29491f108a06ce18',
  'assets/study-1280.png': '68439e9030bedc53bab70a196a4b37222bfc2082b9cdd95733fcdc7986825ab4',
}

const GENERATED_HASHES: Record<string, string> = {
  'assets/icon-192.png': '0d68c21b30f2b8c46ca96031a0d8037061aaaf6d427151129d14da27c73c0682',
  'frontend/public/icon-maskable-512.png':
    'facd025fddd66a2270fd125b036097960af19bc24842098f43b71c2733d28b7e',
}

describe('brand assets', () => {
  test('canonical assets are the approved brand-kit rasters', () => {
    for (const [path, digest] of Object.entries(CANONICAL_HASHES)) {
      expect(existsSync(repoFile(path))).toBe(true)
      expect(sha256(readBytes(path))).toBe(digest)
    }
  })

  test('derived copied assets match canonical files byte-for-byte', () => {
    for (const name of COPIED_ASSETS) {
      const canonical = readBytes(`assets/${name}`)
      const derived = readBytes(`frontend/public/${name}`)
      expect(derived.equals(canonical)).toBe(true)
      expect(sha256(derived)).toBe(CANONICAL_HASHES[`assets/${name}`])
    }
  })

  test('canonical and generated PNGs have the expected dimensions, modes and digests', () => {
    const icon512 = pngHeader(readBytes('assets/icon-512.png'))
    expect(icon512).toEqual({ width: 512, height: 512, bitDepth: 8, colorType: 6 })
    const icon192 = pngHeader(readBytes('assets/icon-192.png'))
    expect(icon192).toEqual({ width: 192, height: 192, bitDepth: 8, colorType: 6 })
    const icon32 = pngHeader(readBytes('assets/icon-32.png'))
    expect(icon32).toEqual({ width: 32, height: 32, bitDepth: 8, colorType: 6 })
    const icon16 = pngHeader(readBytes('assets/icon-16.png'))
    expect(icon16).toEqual({ width: 16, height: 16, bitDepth: 8, colorType: 6 })
    const appleTouch = pngHeader(readBytes('assets/apple-touch-icon.png'))
    expect(appleTouch).toEqual({ width: 180, height: 180, bitDepth: 8, colorType: 6 })
    const study1280 = pngHeader(readBytes('assets/study-1280.png'))
    expect(study1280).toEqual({ width: 1280, height: 1280, bitDepth: 8, colorType: 6 })

    const public192 = pngHeader(readBytes('frontend/public/icon-192.png'))
    expect(public192).toEqual({ width: 192, height: 192, bitDepth: 8, colorType: 6 })
    const maskable = pngHeader(readBytes('frontend/public/icon-maskable-512.png'))
    expect(maskable).toEqual({ width: 512, height: 512, bitDepth: 8, colorType: 2 })

    for (const [path, digest] of Object.entries(GENERATED_HASHES)) {
      expect(sha256(readBytes(path))).toBe(digest)
    }
  })

  test('no SVG logo or favicon files ship in assets or frontend/public', () => {
    for (const dir of ['assets', 'frontend/public']) {
      const svgFiles = readdirSync(repoFile(dir)).filter((name) => name.endsWith('.svg'))
      expect(svgFiles).toEqual([])
    }
    const html = readBytes('frontend/index.html').toString('utf8')
    expect(html).not.toContain('/icon.svg')
    const sw = readBytes('frontend/public/sw.js').toString('utf8')
    expect(sw).not.toContain('/icon.svg')
    expect(sw).toContain('/icon-512.png')
  })

  test('web manifest uses the approved palette and valid existing icon files', () => {
    const raw = readBytes('frontend/public/manifest.webmanifest').toString('utf8')
    const manifest = JSON.parse(raw) as {
      theme_color: string
      background_color: string
      icons: { src: string; sizes: string; type: string; purpose: string }[]
    }
    expect(manifest.theme_color).toBe('#2f8d84')
    expect(manifest.background_color).toBe('#172f44')
    expect(manifest.icons.length).toBe(3)

    for (const icon of manifest.icons) {
      expect(icon.type).toBe('image/png')
      expect(icon.src.startsWith('/')).toBe(true)
      const filePath = repoFile(`frontend/public/${icon.src.slice(1)}`)
      expect(existsSync(filePath)).toBe(true)
      const [width, height] = icon.sizes.split('x').map(Number)
      expect(pngHeader(readFileSync(filePath))).toMatchObject({ width, height })
      expect(['any', 'maskable']).toContain(icon.purpose)
    }
    const maskable = manifest.icons.find((icon) => icon.purpose === 'maskable')
    expect(maskable?.src).toBe('/icon-maskable-512.png')
    expect(maskable?.sizes).toBe('512x512')
  })

  test('index.html links PNG favicons, ICO and apple-touch, and drops SVG and old indigo', () => {
    const html = readBytes('frontend/index.html').toString('utf8')
    expect(html).toContain('<link rel="icon" type="image/png" sizes="32x32" href="/icon-32.png" />')
    expect(html).toContain('<link rel="icon" type="image/png" sizes="16x16" href="/icon-16.png" />')
    expect(html).toContain('<link rel="icon" href="/favicon.ico"')
    expect(html).toContain('<link rel="apple-touch-icon" href="/apple-touch-icon.png"')
    expect(html).toContain('<link rel="manifest" href="/manifest.webmanifest" />')
    expect(html).toContain('<meta name="theme-color" content="#2f8d84" />')
    expect(html).not.toContain('/icon.svg')
    expect(html).not.toContain('image/svg+xml')
    expect(html).not.toContain('#6366f1')
  })
})
