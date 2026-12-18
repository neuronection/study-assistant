import { useMemo, type RefObject } from 'react'

import { buildSourceMapping } from '@/lib/sourceOffsets'

export function CodeSourceView({
  text,
  textRef,
  describedBy,
}: {
  text: string
  textRef: RefObject<HTMLElement | null>
  describedBy?: string
}) {
  const mapping = useMemo(() => buildSourceMapping(text), [text])
  const gutter = useMemo(() => {
    const numbers: string[] = []
    for (let line = 1; line <= mapping.lineCount; line += 1) {
      numbers.push(String(line))
    }
    return numbers.join('\n')
  }, [mapping.lineCount])

  return (
    <div
      className="bg-subtle border-border max-h-[70vh] overflow-auto rounded-md border"
      data-testid="code-source-view"
    >
      <div className="flex min-w-max font-mono text-xs leading-5">
        <pre
          aria-hidden="true"
          data-testid="code-source-gutter"
          className="bg-subtle text-muted-foreground sticky left-0 shrink-0 select-none border-r border-border px-3 py-2 text-right"
        >
          {gutter}
        </pre>
        <pre className="m-0 px-3 py-2">
          <code
            ref={textRef as RefObject<HTMLElement>}
            data-source-text=""
            aria-describedby={describedBy}
            className="block whitespace-pre text-left"
          >
            {text}
          </code>
        </pre>
      </div>
    </div>
  )
}
