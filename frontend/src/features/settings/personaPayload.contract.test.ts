import { describe, expect, test } from 'vitest'

import type { PersonaTag } from '@/components/ui/persona-fields'

import fixture from './personas/personaEditorPayload.fixture.json'
import {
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
