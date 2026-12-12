#!/usr/bin/env node
// Stamp the D7 gate-allow pragma on generated `@deprecated` JSDoc lines.
//
// `openapi-typescript` emits `@deprecated` for every deprecated OpenAPI
// operation. The aliases are intentionally deprecated (ADR-0084), and the
// generated file is not hand-written code, so the data-model D7 vocabulary
// would otherwise flag the generated text. The gate supports a per-line
// `# gate-allow:` pragma; this script keeps the generated output compatible
// without weakening D7 for real code. Run automatically after `api:types`.
import { readFile, writeFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const file = join(
  dirname(fileURLToPath(import.meta.url)),
  '..',
  'src',
  'lib',
  'api-schema.d.ts',
)
const text = await readFile(file, 'utf8')
const stamped = text
  .split('\n')
  .map((line) =>
    line.includes('@deprecated') && !line.includes('gate-allow: deprecated')
      ? `${line}  # gate-allow: deprecated`
      : line,
  )
  .join('\n')
await writeFile(file, stamped)
console.log('api-schema.d.ts: deprecated tags stamped for D7')
