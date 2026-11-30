import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'

const dir = process.argv[2] ?? 'src/locales'

function findDuplicates(text) {
  let i = 0
  const dupes = []

  function fail(message) {
    throw new Error(`${message} at offset ${i}`)
  }

  function skipSpace() {
    while (i < text.length && /\s/.test(text[i])) i += 1
  }

  function parseString() {
    const start = i
    i += 1
    while (i < text.length) {
      if (text[i] === '\\') {
        i += 2
        continue
      }
      if (text[i] === '"') {
        i += 1
        return JSON.parse(text.slice(start, i))
      }
      i += 1
    }
    fail('unterminated string')
  }

  function parseValue(path) {
    skipSpace()
    const ch = text[i]
    if (ch === '{') return parseObject(path)
    if (ch === '[') return parseArray(path)
    if (ch === '"') {
      parseString()
      return
    }
    if (ch === 't') {
      i += 4
      return
    }
    if (ch === 'f') {
      i += 5
      return
    }
    if (ch === 'n') {
      i += 4
      return
    }
    const start = i
    while (i < text.length && /[-+0-9.eE]/.test(text[i])) i += 1
    if (start === i) fail('unexpected token')
  }

  function parseObject(path) {
    i += 1
    skipSpace()
    const seen = new Set()
    if (text[i] === '}') {
      i += 1
      return
    }
    for (;;) {
      skipSpace()
      if (text[i] !== '"') fail('expected object key')
      const key = parseString()
      if (seen.has(key)) dupes.push([...path, key].join('.'))
      seen.add(key)
      skipSpace()
      if (text[i] !== ':') fail('expected colon')
      i += 1
      parseValue([...path, key])
      skipSpace()
      if (text[i] === ',') {
        i += 1
        continue
      }
      if (text[i] === '}') {
        i += 1
        return
      }
      fail('expected , or }')
    }
  }

  function parseArray(path) {
    i += 1
    skipSpace()
    if (text[i] === ']') {
      i += 1
      return
    }
    for (;;) {
      parseValue(path)
      skipSpace()
      if (text[i] === ',') {
        i += 1
        continue
      }
      if (text[i] === ']') {
        i += 1
        return
      }
      fail('expected , or ]')
    }
  }

  parseValue([])
  skipSpace()
  if (i !== text.length) fail('trailing content')
  return dupes
}

let failed = false
const files = readdirSync(dir)
  .filter((file) => file.endsWith('.json'))
  .sort()
for (const file of files) {
  const dupes = findDuplicates(readFileSync(join(dir, file), 'utf8'))
  if (dupes.length > 0) {
    failed = true
    for (const key of dupes) console.error(`${file}: duplicate key ${key}`)
  }
}
if (failed) process.exit(1)
console.log(`locale duplicate keys: none (${files.length} files)`)
