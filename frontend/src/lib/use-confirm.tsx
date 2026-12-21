import { useCallback, useEffect, useRef, useState } from 'react'

import { ConfirmationModal } from '@neuronection/assistant-ui'

export interface ConfirmOptions {
  title: string
  description?: string
  confirmLabel?: string
  cancelLabel?: string
  destructive?: boolean
}

type Pending = { options: ConfirmOptions; resolve: (ok: boolean) => void } | null

function focusFallback(): void {
  if (typeof document === 'undefined') return
  const main = document.querySelector<HTMLElement>('main, [role="main"]')
  if (main) {
    if (!main.hasAttribute('tabindex')) main.setAttribute('tabindex', '-1')
    main.focus()
    return
  }
  document.body.focus()
}

export function useConfirm() {
  const [pending, setPending] = useState<Pending>(null)
  const openerRef = useRef<HTMLElement | null>(null)
  const closedRef = useRef(false)

  const confirm = useCallback(
    (options: ConfirmOptions) =>
      new Promise<boolean>((resolve) => {
        const active = document.activeElement
        openerRef.current = active instanceof HTMLElement ? active : null
        closedRef.current = true
        setPending({ options, resolve })
      }),
    [],
  )

  const settle = (ok: boolean) => {
    if (pending) {
      pending.resolve(ok)
      setPending(null)
    }
  }

  useEffect(() => {
    if (pending !== null || !closedRef.current) return
    closedRef.current = false
    const opener = openerRef.current
    openerRef.current = null
    if (
      opener &&
      opener.isConnected &&
      !opener.hasAttribute('disabled')
    ) {
      opener.focus()
      if (document.activeElement === opener) return
    }
    focusFallback()
  }, [pending])

  const element =
    pending === null ? null : (
      <ConfirmationModal
        open
        onOpenChange={(open) => {
          if (!open) settle(false)
        }}
        onConfirm={() => settle(true)}
        title={pending.options.title}
        description={pending.options.description}
        confirmLabel={pending.options.confirmLabel ?? pending.options.title}
        cancelLabel={pending.options.cancelLabel ?? 'Cancel'}
        destructive={pending.options.destructive ?? true}
        size="sm"
      />
    )

  return [confirm, element] as const
}
