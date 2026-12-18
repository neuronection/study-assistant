import { create } from 'zustand'

import { SELECTION_MAX_TEXT_BYTES, utf8ByteLength } from '@/lib/selectionLabel'
import type { SourceSelectionRef } from '@/lib/sourceLocator'

export interface SelectionSourceContext {
  materialId: string
  title: string
  courseId: string | null
  nodeId: string | null
  extractionVersion?: number | null
  canEdit?: boolean
  canHighlight?: boolean
  hasOpenNote?: boolean
  noteId?: string | null
  quoteBlockedReasonKey?: string | null
  source?: SourceSelectionRef | null
}

export interface ActiveSelection {
  text: string
  source: SelectionSourceContext
  byteLength: number
  oversized: boolean
}

interface SelectionStoreState {
  active: ActiveSelection | null
  setActive: (selection: ActiveSelection) => void
  clearActive: () => void
  clearActiveForMaterial: (materialId: string) => void
}

export const useSelectionStore = create<SelectionStoreState>((set) => ({
  active: null,
  setActive: (selection) => set({ active: selection }),
  clearActive: () => set({ active: null }),
  clearActiveForMaterial: (materialId) =>
    set((state) =>
      state.active?.source.materialId === materialId ? { active: null } : state,
    ),
}))

export function makeActiveSelection(
  text: string,
  source: SelectionSourceContext,
): ActiveSelection {
  const byteLength = utf8ByteLength(text)
  return {
    text,
    source,
    byteLength,
    oversized: byteLength > SELECTION_MAX_TEXT_BYTES,
  }
}
