import { readFileSync } from 'node:fs'

import { describe, expect, test } from 'vitest'

import type { PersonaTag } from '@/components/ui/persona-fields'

import fixture from './personas/personaEditorPayload.fixture.json'
import {
  buildPersonaContractPreview,
  buildPersonaPatchPayload,
  buildPersonaPublishPayload,
  buildPersonaSavePayload,
  type PersonaPayloadForm,
} from './personas/personaPayload'

const form: PersonaPayloadForm = {
  ...fixture.save_form,
  tags: fixture.save_form.tags as PersonaTag[],
  rules: undefined,
} as unknown as PersonaPayloadForm

describe('persona editor real payload contract fixture', () => {
  test('create/update/publish payloads match the shared snake_case fixture', () => {
    const create = {
      ...buildPersonaSavePayload(form),
      tools: fixture.save_form.rules,
    }
    expect(create).toEqual(fixture.create_payload)
    expect(JSON.stringify(create)).not.toContain('avatarUrl')
    expect(JSON.stringify(create)).not.toContain('imageUrl')

    const patch = buildPersonaPatchPayload(form, {
      rules: fixture.save_form.rules,
      expectedRevision: fixture.patch_payload.expected_revision,
    })
    expect(patch).toEqual(fixture.patch_payload)

    const publish = buildPersonaPublishPayload(
      fixture.publish_payload.change_note,
      fixture.publish_payload.confirm_diff_hash,
      fixture.publish_payload.expected_revision,
    )
    expect(publish).toEqual(fixture.publish_payload)
  })

  test('contract preview stays contract-only and matches the shared fixture', () => {
    const preview = buildPersonaContractPreview(form, fixture.save_form.rules)
    expect(preview).toEqual(fixture.create_payload)
    expect(preview).not.toHaveProperty('id')
    expect(preview).not.toHaveProperty('key')
    expect(preview).not.toHaveProperty('scope')
    expect(preview).not.toHaveProperty('content_hash')
    expect(JSON.stringify(preview)).not.toContain('avatarUrl')
  })

  test('preview JSON uses only PersonaCreate contract fields and required keys', () => {
    const spec = JSON.parse(readFileSync('openapi.json', 'utf8')) as {
      components: {
        schemas: {
          PersonaCreate: {
            properties: Record<string, unknown>
            required?: string[]
          }
        }
      }
    }
    const schema = spec.components.schemas.PersonaCreate
    const allowed = new Set(Object.keys(schema.properties))
    const preview = buildPersonaContractPreview(form, fixture.save_form.rules)
    expect(Object.keys(preview).filter((key) => !allowed.has(key))).toEqual([])
    for (const key of schema.required ?? []) {
      expect(preview).toHaveProperty(key)
    }
    expect(JSON.stringify(preview)).not.toMatch(
      /"(id|key|scope|status|versions|content_hash|expected_revision)"/,
    )
  })

  test('asset references map through avatar and tag contract fields (no thumb)', () => {
    const assetForm = {
      ...fixture.asset_save_form,
      tags: fixture.asset_save_form.tags as PersonaTag[],
    } as unknown as PersonaPayloadForm
    const preview = buildPersonaContractPreview(
      assetForm,
      fixture.asset_create_payload.tools,
    )
    expect(preview).toEqual(fixture.asset_create_payload)
    expect(JSON.stringify(preview)).not.toContain('/thumb')
    expect(JSON.stringify(preview)).not.toContain('assetId')
  })

  test('manual skill activation and contract locales survive payload mapping', () => {
    const payload = buildPersonaSavePayload({
      ...form,
      skills: [{ ...form.skills[0]!, activation: 'manual' }],
    })
    expect(payload.skills?.[0]?.activation).toBe('manual')
    expect(payload.default_locale).toBe('fr-CA')
    expect(payload.locales?.[0]?.locale).toBe('fr-CA')
  })
})
