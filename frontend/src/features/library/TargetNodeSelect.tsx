import { useQuery } from '@tanstack/react-query'
import { useId, useMemo } from 'react'
import { useTranslation } from 'react-i18next'

import { courseTree, type NodeInfo } from '@/lib/api'

export interface TargetNodeOption {
  id: string
  title: string
  depth: number
  isRoot: boolean
}

export function flattenTargetNodes(
  nodes: NodeInfo[],
  depth = 0,
): TargetNodeOption[] {
  const rows: TargetNodeOption[] = []
  for (const node of nodes) {
    rows.push({
      id: node.id,
      title: node.title,
      depth,
      isRoot: node.is_root === true,
    })
    rows.push(...flattenTargetNodes(node.children ?? [], depth + 1))
  }
  return rows
}

export function TargetNodeSelect({
  courseId,
  value,
  onChange,
  label,
  rootLabel,
  disabled = false,
  describedBy,
}: {
  courseId: string | null
  value: string | null
  onChange: (nodeId: string | null) => void
  label: string
  rootLabel?: string
  disabled?: boolean
  describedBy?: string
}) {
  const { t } = useTranslation()
  const id = useId()
  const tree = useQuery({
    queryKey: ['tree', String(courseId)],
    queryFn: () => courseTree(courseId as string),
    enabled: courseId !== null,
  })
  const nodes = useMemo(() => {
    const rows = flattenTargetNodes(tree.data ?? [])
    return rows.filter((row) => !row.isRoot)
  }, [tree.data])
  const root = rootLabel ?? t('chat.selection.courseRoot')

  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-muted-foreground text-[11px] font-medium">
        {label}
      </label>
      <select
        id={id}
        value={value ?? ''}
        disabled={disabled || courseId === null}
        aria-describedby={describedBy}
        className="bg-surface border-border focus-visible:outline-ring h-8 rounded-md border px-2 text-xs focus-visible:outline-2 focus-visible:outline-offset-1"
        onChange={(event) => {
          const next = event.target.value
          onChange(next === '' ? null : next)
        }}
      >
        <option value="">{root}</option>
        {nodes.map((row) => (
          <option key={row.id} value={row.id}>
            {`${'— '.repeat(row.depth)}${row.title}`}
          </option>
        ))}
      </select>
      {tree.isError ? (
        <p className="text-danger text-[10px]" role="alert">
          {t('chat.selection.treeLoadFailed')}
        </p>
      ) : null}
    </div>
  )
}
