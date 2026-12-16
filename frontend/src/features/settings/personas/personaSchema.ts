import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

type JsonSchema = Record<string, unknown>

/** Vendored family persona-pack schema (contract source of truth). */
export const PERSONA_PACK_SCHEMA = JSON.parse(
  readFileSync(resolve(process.cwd(), '../contracts/personas/persona.schema.json'), 'utf8'),
) as JsonSchema

function resolveRef(ref: string, root: JsonSchema): JsonSchema {
  const parts = ref.replace(/^#\//, '').split('/')
  let current: unknown = root
  for (const part of parts) {
    current = (current as Record<string, unknown>)[part]
  }
  if (current === null || typeof current !== 'object') {
    throw new Error(`Unresolved schema ref: ${ref}`)
  }
  return current as JsonSchema
}

function deepEqual(left: unknown, right: unknown): boolean {
  if (left === right) return true
  if (left === null || right === null) return false
  if (typeof left !== typeof right) return false
  if (typeof left !== 'object') return false
  return JSON.stringify(left) === JSON.stringify(right)
}

function matchesType(value: unknown, type: string): boolean {
  switch (type) {
    case 'null':
      return value === null
    case 'array':
      return Array.isArray(value)
    case 'object':
      return value !== null && typeof value === 'object' && !Array.isArray(value)
    case 'integer':
      return typeof value === 'number' && Number.isInteger(value)
    case 'number':
      return typeof value === 'number' && Number.isFinite(value)
    case 'string':
      return typeof value === 'string'
    case 'boolean':
      return typeof value === 'boolean'
    default:
      return false
  }
}

function validateNode(
  value: unknown,
  schema: JsonSchema,
  root: JsonSchema,
  path: string,
): string[] {
  const errors: string[] = []
  if (typeof schema.$ref === 'string') {
    errors.push(...validateNode(value, resolveRef(schema.$ref, root), root, path))
  }
  if (Array.isArray(schema.allOf)) {
    for (const branch of schema.allOf as JsonSchema[]) {
      errors.push(...validateNode(value, branch, root, path))
    }
  }
  if (Array.isArray(schema.anyOf)) {
    const branches = schema.anyOf as JsonSchema[]
    if (!branches.some((branch) => validateNode(value, branch, root, path).length === 0)) {
      errors.push(`${path}: does not match anyOf`)
    }
  }
  if (Array.isArray(schema.oneOf)) {
    const branches = schema.oneOf as JsonSchema[]
    const matches = branches.filter(
      (branch) => validateNode(value, branch, root, path).length === 0,
    ).length
    if (matches !== 1) {
      errors.push(`${path}: expected exactly one oneOf match, got ${matches}`)
    }
  }
  if (schema.type !== undefined) {
    const types = Array.isArray(schema.type) ? (schema.type as string[]) : [schema.type as string]
    if (!types.some((type) => matchesType(value, type))) {
      errors.push(`${path}: expected type ${types.join('|')}`)
      return errors
    }
  }
  if ('const' in schema && !deepEqual(value, schema.const)) {
    errors.push(`${path}: expected const ${JSON.stringify(schema.const)}`)
  }
  if (Array.isArray(schema.enum) && !schema.enum.some((entry) => deepEqual(value, entry))) {
    errors.push(`${path}: value not in enum`)
  }
  if (typeof value === 'string') {
    if (typeof schema.minLength === 'number' && value.length < schema.minLength) {
      errors.push(`${path}: shorter than ${schema.minLength}`)
    }
    if (typeof schema.maxLength === 'number' && value.length > schema.maxLength) {
      errors.push(`${path}: longer than ${schema.maxLength}`)
    }
    if (typeof schema.pattern === 'string' && !new RegExp(schema.pattern).test(value)) {
      errors.push(`${path}: does not match pattern`)
    }
  }
  if (typeof value === 'number') {
    if (typeof schema.minimum === 'number' && value < schema.minimum) {
      errors.push(`${path}: below minimum ${schema.minimum}`)
    }
    if (typeof schema.maximum === 'number' && value > schema.maximum) {
      errors.push(`${path}: above maximum ${schema.maximum}`)
    }
  }
  if (Array.isArray(value)) {
    if (typeof schema.minItems === 'number' && value.length < schema.minItems) {
      errors.push(`${path}: fewer than ${schema.minItems} items`)
    }
    if (typeof schema.maxItems === 'number' && value.length > schema.maxItems) {
      errors.push(`${path}: more than ${schema.maxItems} items`)
    }
    if (schema.items !== undefined) {
      const itemSchema = schema.items as JsonSchema
      value.forEach((item, index) => {
        errors.push(...validateNode(item, itemSchema, root, `${path}[${index}]`))
      })
    }
  }
  if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
    const record = value as Record<string, unknown>
    const keys = Object.keys(record)
    if (typeof schema.maxProperties === 'number' && keys.length > schema.maxProperties) {
      errors.push(`${path}: more than ${schema.maxProperties} properties`)
    }
    if (Array.isArray(schema.required)) {
      for (const key of schema.required as string[]) {
        if (!(key in record)) errors.push(`${path}: missing required ${key}`)
      }
    }
    if (schema.propertyNames !== undefined) {
      for (const key of keys) {
        errors.push(
          ...validateNode(key, schema.propertyNames as JsonSchema, root, `${path}.<key>`),
        )
      }
    }
    const properties = (schema.properties ?? {}) as Record<string, JsonSchema>
    for (const key of keys) {
      if (key in properties) {
        errors.push(...validateNode(record[key], properties[key]!, root, `${path}.${key}`))
      } else if (schema.additionalProperties === false) {
        errors.push(`${path}: unexpected property ${key}`)
      } else if (
        schema.additionalProperties !== undefined &&
        typeof schema.additionalProperties === 'object'
      ) {
        errors.push(
          ...validateNode(
            record[key],
            schema.additionalProperties as JsonSchema,
            root,
            `${path}.${key}`,
          ),
        )
      }
    }
  }
  return errors
}

/** Returns schema violation messages (empty = valid). */
export function personaPackSchemaErrors(value: unknown): string[] {
  return validateNode(value, PERSONA_PACK_SCHEMA, PERSONA_PACK_SCHEMA, '$')
}
