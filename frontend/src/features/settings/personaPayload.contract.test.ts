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
import { personaPackSchemaErrors } from './personas/personaSchema'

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

  test('preview is a schema-valid persona-pack, not a PersonaCreate payload', () => {
    const preview = buildPersonaContractPreview(form, fixture.save_form.rules)
    expect(personaPackSchemaErrors(preview)).toEqual([])
    expect(preview.schema_version).toBe(1)
    expect(preview.kind).toBe('persona-pack')
    expect(preview).not.toHaveProperty('prompt_template')
    expect(preview).not.toHaveProperty('name')
    expect(preview.persona).toMatchObject({
      key: 'study-coach',
      name: 'Study Coach',
      description: 'Hints over answers',
      icon: 'compass',
      accent: 'ai',
      scope: 'user',
      tenant_ref: null,
      user_ref: 'current-user',
      scope_ref: null,
      forked_from: null,
      copyable: true,
      status: 'draft',
      created_by: null,
      archived_at: null,
      deleted_at: null,
      avatar: fixture.create_payload.avatar,
      tags: fixture.create_payload.tags,
    })
    expect(preview.version).toMatchObject({
      version: 1,
      default_locale: 'fr-CA',
      prompt_template: 'You are a careful tutor.',
      template_engine: 'restricted',
      response_language: 'fr-CA',
      language_notes: 'Notes',
      generation: {
        temperature: 0.7,
        top_p: 1,
        max_tokens: 2048,
        stop: [],
      },
      tool_rules: [
        { tool_key: 'calc', mode: 'inherit' },
        { tool_key: 'search', mode: 'allow' },
      ],
      skill_defaults: fixture.create_payload.skills,
      published_at: null,
      change_note: '',
    })
    expect(preview.version.locale_variants).toEqual([
      expect.objectContaining({
        locale: 'fr-CA',
        revision: 1,
        name: 'Tuteur',
        description: 'Doux',
        language_notes: 'Réponds en français.',
        status: 'draft',
        source: 'authored',
        source_hash:
          '75b3030d2ab7c8ca2e737dc88c4800b8575b3982bf68ebdc08640c036a707dd8',
        reviewed_by: null,
        reviewed_at: null,
      }),
    ])
    expect(preview.version.variables_schema).toEqual({})
    // Mirrors the backend canonical JSON algorithm over the displayed
    // contract-projected payload (uppercase study runtime tool keys CALC /
    // SEARCH lowercased to calc / search), including ensure_ascii=True.
    expect(preview.version.content_hash).toBe(
      '7706da205bcc3db95ea5f184b44e95aa5fd7c6ec0c977c524621f66334cb0451',
    )
    expect(JSON.stringify(preview)).not.toContain('avatarUrl')
    expect(JSON.stringify(preview)).not.toContain('imageUrl')
    expect(JSON.stringify(preview)).not.toContain('expected_revision')
  })

  test('preview JSON validates against the vendored persona schema', () => {
    const schema = JSON.parse(
      readFileSync('../contracts/personas/persona.schema.json', 'utf8'),
    ) as { required: string[] }
    const preview = buildPersonaContractPreview(form, fixture.save_form.rules)
    expect(Object.keys(preview)).toEqual(
      expect.arrayContaining(schema.required),
    )
    expect(personaPackSchemaErrors(preview)).toEqual([])
  })

  test('tool rules project deterministically to lowercase contract keys', () => {
    const uppercase = buildPersonaContractPreview(form, [
      { tool_key: 'CALC', mode: 'inherit' },
      { tool_key: 'SEARCH', mode: 'allow' },
    ])
    const lowercase = buildPersonaContractPreview(form, [
      { tool_key: 'calc', mode: 'inherit' },
      { tool_key: 'search', mode: 'allow' },
    ])
    expect(personaPackSchemaErrors(uppercase)).toEqual([])
    expect(uppercase.version.tool_rules).toEqual([
      { tool_key: 'calc', mode: 'inherit' },
      { tool_key: 'search', mode: 'allow' },
    ])
    expect(uppercase.version.content_hash).toBe(lowercase.version.content_hash)

    const collision = buildPersonaContractPreview(form, [
      { tool_key: 'calc', mode: 'deny' },
      { tool_key: 'CALC', mode: 'inherit' },
    ])
    expect(personaPackSchemaErrors(collision)).toEqual([])
    // Deterministic ASCII sort picks CALC (uppercase sorts first) when two
    // source keys case-fold to the same contract key.
    expect(collision.version.tool_rules).toEqual([
      { tool_key: 'calc', mode: 'inherit' },
    ])
  })

  test('dirty draft prompt derives the allowlist variables_schema', () => {
    const dirty: PersonaPayloadForm = {
      ...form,
      prompt:
        'Hello {{user.display_name}}, today is {{ today }}. Ignore {{page.route}} and {{conversation.title}}.',
    }
    const first = buildPersonaContractPreview(dirty, fixture.save_form.rules)
    const same = buildPersonaContractPreview(dirty, fixture.save_form.rules)
    const changed = buildPersonaContractPreview(
      { ...dirty, prompt: 'Hello {{user.first_name}}.' },
      fixture.save_form.rules,
    )
    expect(personaPackSchemaErrors(first)).toEqual([])
    expect(first.version.variables_schema).toEqual({
      today: { type: 'string', required: false, description: '' },
      'user.display_name': { type: 'string', required: false, description: '' },
    })
    expect(first.version.content_hash).toBe(same.version.content_hash)
    expect(changed.version.content_hash).not.toBe(first.version.content_hash)
  })

  test('system and tenant variants remain schema-valid contract packs', () => {
    const system = buildPersonaContractPreview(form, fixture.save_form.rules, {
      scope: 'system',
      detail: null,
    })
    expect(personaPackSchemaErrors(system)).toEqual([])
    expect(system.persona).toMatchObject({
      scope: 'system',
      tenant_ref: null,
      user_ref: null,
      scope_ref: null,
    })
    expect(system.version.template_engine).toBe('restricted')

    const tenant = buildPersonaContractPreview(form, fixture.save_form.rules, {
      scope: 'tenant',
      detail: null,
      tenantRef: 'tenant-a',
    })
    expect(personaPackSchemaErrors(tenant)).toEqual([])
    expect(tenant.persona).toMatchObject({
      scope: 'tenant',
      tenant_ref: 'tenant-a',
      user_ref: null,
      scope_ref: null,
    })
    expect(tenant.version.template_engine).toBe('restricted')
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
    expect(personaPackSchemaErrors(preview)).toEqual([])
    expect(preview.persona.avatar).toEqual(fixture.asset_create_payload.avatar)
    expect(preview.persona.tags).toEqual(fixture.asset_create_payload.tags)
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

  test('machine locale provenance maps to the API and authored rows omit it', () => {
    const payload = buildPersonaSavePayload({
      ...form,
      locales: [
        {
          locale: 'fr',
          name: 'Coach',
          description: '',
          language_notes: '',
          source: 'machine',
        },
        {
          locale: 'de',
          name: 'Coach',
          description: '',
          language_notes: '',
          source: 'authored',
        },
      ],
    })
    expect(payload.locales?.[0]).toMatchObject({
      locale: 'fr',
      source: 'machine',
    })
    expect(payload.locales?.[1]).not.toHaveProperty('source')
  })
})
