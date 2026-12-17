import {
  Copy,
  HelpCircle,
  Highlighter,
  Layers,
  Lightbulb,
  Pencil,
  Quote,
  Sparkles,
  type LucideIcon,
} from 'lucide-react'

import type { ActiveSelection } from './selectionStore'

export {
  makeActiveSelection,
  useSelectionStore,
  type ActiveSelection,
  type SelectionSourceContext,
} from './selectionStore'

export type SelectionActionId =
  | 'ask'
  | 'explain'
  | 'quiz'
  | 'theory'
  | 'quote'
  | 'card'
  | 'highlight'
  | 'copyReference'
  | 'openEditor'

export interface SelectionActionDefinition {
  id: SelectionActionId
  labelKey: string
  icon: LucideIcon
  primary?: boolean
  intent?: 'ask' | 'explain' | 'quiz' | 'theory'
  manual?: boolean
}

export const SELECTION_ACTION_DEFS: SelectionActionDefinition[] = [
  {
    id: 'ask',
    labelKey: 'library.selectionActions.ask',
    icon: Sparkles,
    primary: true,
    intent: 'ask',
  },
  {
    id: 'explain',
    labelKey: 'library.selectionActions.explain',
    icon: Lightbulb,
    intent: 'explain',
  },
  {
    id: 'quiz',
    labelKey: 'library.selectionActions.quiz',
    icon: HelpCircle,
    intent: 'quiz',
  },
  {
    id: 'theory',
    labelKey: 'library.selectionActions.findTheory',
    icon: Layers,
    intent: 'theory',
  },
  {
    id: 'quote',
    labelKey: 'library.selectionActions.quote',
    icon: Quote,
    manual: true,
  },
  {
    id: 'card',
    labelKey: 'library.selectionActions.makeCard',
    icon: Sparkles,
    manual: true,
  },
  {
    id: 'highlight',
    labelKey: 'library.highlightSelection',
    icon: Highlighter,
  },
  {
    id: 'copyReference',
    labelKey: 'library.selectionActions.copyReference',
    icon: Copy,
  },
  {
    id: 'openEditor',
    labelKey: 'library.selectionActions.openEditor',
    icon: Pencil,
  },
]

export interface SelectionActionItem extends SelectionActionDefinition {
  available: boolean
  reasonKey: string | null
  run: () => void
}

export interface SelectionActionContext {
  canEdit: boolean
  canHighlight?: boolean
  quoteBlockedReasonKey?: string | null
}

export function selectionActionAvailability(
  definition: SelectionActionDefinition,
  selection: Pick<ActiveSelection, 'oversized'>,
  context: SelectionActionContext,
): { available: boolean; reasonKey: string | null } {
  if (definition.manual && selection.oversized) {
    return {
      available: false,
      reasonKey: 'library.selectionActions.reason.tooLarge',
    }
  }
  if (
    (definition.id === 'ask' ||
      definition.id === 'explain' ||
      definition.id === 'quiz' ||
      definition.id === 'theory') &&
    selection.oversized
  ) {
    return {
      available: false,
      reasonKey: 'library.selectionActions.reason.tooLarge',
    }
  }
  if (
    definition.id === 'quote' &&
    context.quoteBlockedReasonKey !== undefined &&
    context.quoteBlockedReasonKey !== null &&
    context.quoteBlockedReasonKey.length > 0
  ) {
    return {
      available: false,
      reasonKey: context.quoteBlockedReasonKey,
    }
  }
  if (definition.id === 'openEditor' && !context.canEdit) {
    return {
      available: false,
      reasonKey: 'library.selectionActions.reason.notEditable',
    }
  }
  if (definition.id === 'highlight' && context.canHighlight === false) {
    return {
      available: false,
      reasonKey: 'library.selectionActions.reason.unavailable',
    }
  }
  return { available: true, reasonKey: null }
}

export function buildSelectionActions(
  selection: Pick<ActiveSelection, 'text' | 'byteLength' | 'oversized'>,
  context: SelectionActionContext,
  invoke: (action: SelectionActionId) => void,
): SelectionActionItem[] {
  return SELECTION_ACTION_DEFS.filter(
    (definition) =>
      definition.id !== 'highlight' || context.canHighlight !== false,
  ).map((definition) => {
    const availability = selectionActionAvailability(definition, selection, context)
    return {
      ...definition,
      ...availability,
      run: () => {
        if (availability.available) {
          invoke(definition.id)
        }
      },
    }
  })
}

type SelectionActionHandler = (
  action: SelectionActionId,
  selection: ActiveSelection,
) => void

const materialHandlers = new Map<string, SelectionActionHandler>()
let fallbackHandler: SelectionActionHandler | null = null

export function registerSelectionActionHandler(
  handler: SelectionActionHandler,
  materialId?: string,
): () => void {
  if (materialId !== undefined) {
    materialHandlers.set(materialId, handler)
    return () => {
      if (materialHandlers.get(materialId) === handler) {
        materialHandlers.delete(materialId)
      }
    }
  }
  fallbackHandler = handler
  return () => {
    if (fallbackHandler === handler) {
      fallbackHandler = null
    }
  }
}

export function invokeSelectionAction(
  action: SelectionActionId,
  selection: ActiveSelection,
): void {
  const handler =
    materialHandlers.get(selection.source.materialId) ?? fallbackHandler
  handler?.(action, selection)
}
