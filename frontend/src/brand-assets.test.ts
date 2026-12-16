import { createHash } from 'node:crypto'
import { existsSync, readFileSync } from 'node:fs'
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
  'icon.svg',
  'favicon.ico',
  'apple-touch-icon.png',
  'icon-512.png',
] as const

const CANONICAL_HASHES: Record<string, string> = {
  'assets/icon.svg': 'e95ac75cbf3f2a71828802bca62379d9a95a4adadc0b29dcfdd0712ac241e46e',
  'assets/favicon.ico': '835009120d8bc41c5fd7ad112fe418cce0c7a4281b2066938237c313113ff4b6',
  'assets/apple-touch-icon.png':
    'd277875c1bda13f7f34161e97f0f6bcc49de758665b7859c29491f108a06ce18',
  'assets/icon-512.png': '3823afc75b50ed3e86819e7ed10c1c671b97bb57b84bab15a31b50e85fbef62a',
  'assets/study-1280.png': '68439e9030bedc53bab70a196a4b37222bfc2082b9cdd95733fcdc7986825ab4',
}

const GENERATED_HASHES: Record<string, string> = {
  'frontend/public/icon-192.png':
    '0d68c21b30f2b8c46ca96031a0d8037061aaaf6d427151129d14da27c73c0682',
  'frontend/public/icon-maskable-512.png':
    'facd025fddd66a2270fd125b036097960af19bc24842098f43b71c2733d28b7e',
}

describe('brand assets', () => {
  test('canonical assets are the approved brand-kit copies', () => {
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
    const appleTouch = pngHeader(readBytes('assets/apple-touch-icon.png'))
    expect(appleTouch).toEqual({ width: 180, height: 180, bitDepth: 8, colorType: 6 })
    const study1280 = pngHeader(readBytes('assets/study-1280.png'))
    expect(study1280).toEqual({ width: 1280, height: 1280, bitDepth: 8, colorType: 6 })

    const icon192 = pngHeader(readBytes('frontend/public/icon-192.png'))
    expect(icon192).toEqual({ width: 192, height: 192, bitDepth: 8, colorType: 6 })
    const maskable = pngHeader(readBytes('frontend/public/icon-maskable-512.png'))
    expect(maskable).toEqual({ width: 512, height: 512, bitDepth: 8, colorType: 2 })

    for (const [path, digest] of Object.entries(GENERATED_HASHES)) {
      expect(sha256(readBytes(path))).toBe(digest)
    }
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

  test('index.html keeps SVG favicon, adds ICO and apple-touch links, and drops old indigo', () => {
    const html = readBytes('frontend/index.html').toString('utf8')
    expect(html).toContain('<link rel="icon" type="image/svg+xml" href="/icon.svg" />')
    expect(html).toContain('<link rel="icon" href="/favicon.ico"')
    expect(html).toContain('<link rel="apple-touch-icon" href="/apple-touch-icon.png"')
    expect(html).toContain('<link rel="manifest" href="/manifest.webmanifest" />')
    expect(html).toContain('<meta name="theme-color" content="#2f8d84" />')
    expect(html).not.toContain('#6366f1')
  })

  test('SVG icon is self-contained with dimensions and no legacy indigo gradient', () => {
    const svg = readBytes('frontend/public/icon.svg').toString('utf8')
    expect(svg.startsWith('<svg')).toBe(true)
    expect(svg).toContain('xmlns="http://www.w3.org/2000/svg"')
    expect(svg).toMatch(/\bviewBox="0 0 128 128"/)
    expect(svg).toMatch(/\bwidth="128"/)
    expect(svg).toMatch(/\bheight="128"/)

    const withoutNamespaces = svg.replace(
      /xmlns(?::[\w-]+)?="http:\/\/www\.w3\.org\/2000\/svg"/g,
      '',
    )
    expect(withoutNamespaces).not.toMatch(/https?:\/\//i)
    expect(withoutNamespaces).not.toMatch(/<script\b/i)
    expect(withoutNamespaces).not.toMatch(/<image\b/i)
    expect(withoutNamespaces).not.toMatch(/\son[a-z]+\s*=/i)
    expect(withoutNamespaces).not.toMatch(/\bhref\s*=\s*["'](?!#)/i)
    expect(withoutNamespaces).not.toMatch(/url\(\s*["']?(?!#)/i)

    expect(svg.toLowerCase()).not.toContain('#6366f1')
    expect(svg.toLowerCase()).not.toContain('#8b5cf6')
    expect(svg).not.toContain('linearGradient')
    expect(svg).not.toContain('sa-logo-grad')
  })
})
