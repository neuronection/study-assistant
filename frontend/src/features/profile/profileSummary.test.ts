import { describe, expect, test } from 'vitest'

import { toProfileSummary, type UserProfile } from '@/lib/api'

const ENVELOPE: UserProfile = {
  schemaVersion: 1,
  userId: '0f2b9f4e-5b7a-4f2e-9b7a-4c1d2e3f4a5b',
  displayName: 'Alex',
  fullName: 'Alex Doe',
  email: 'alex@example.com',
  avatarUrl: null,
  bio: 'Second-year computer science student.',
  timezone: 'Europe/Athens',
  links: [{ kind: 'github', url: 'https://github.com/alex', label: 'GitHub' }],
  details: { schemaVersion: 1, product: 'study' },
  updatedAt: '2026-12-08T12:00:00Z',
}

describe('toProfileSummary', () => {
  test('projects exactly the four chrome fields', () => {
    expect(toProfileSummary(ENVELOPE)).toEqual({
      schemaVersion: 1,
      userId: '0f2b9f4e-5b7a-4f2e-9b7a-4c1d2e3f4a5b',
      displayName: 'Alex',
      avatarUrl: null,
    })
    expect(Object.keys(toProfileSummary(ENVELOPE)).sort()).toEqual([
      'avatarUrl',
      'displayName',
      'schemaVersion',
      'userId',
    ])
  })

  test('never leaks email, bio, links, details or profile timestamps', () => {
    const summary = toProfileSummary(ENVELOPE)
    expect(summary).not.toHaveProperty('email')
    expect(summary).not.toHaveProperty('fullName')
    expect(summary).not.toHaveProperty('bio')
    expect(summary).not.toHaveProperty('timezone')
    expect(summary).not.toHaveProperty('links')
    expect(summary).not.toHaveProperty('details')
    expect(summary).not.toHaveProperty('updatedAt')
  })
})
