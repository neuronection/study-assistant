import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useRef, useState } from 'react'

import {
  createFolder,
  getAcceptedTypes,
  listFolders,
  uploadMaterial,
  ApiError,
  unsupportedTypeDetail,
  type Folder,
  type UploadResult,
} from '@/lib/api'

export interface MaterialUploadError {
  name: string
  message: string
  reason?: string
  suffix?: string
}

export interface MaterialUploadWarning {
  name: string
  code: string
  limitMb: number | null
}

function toUploadError(name: string, error: unknown): MaterialUploadError {
  if (error instanceof ApiError) {
    if (error.code === 'feature_disabled') {
      return {
        name,
        message: error.message,
        reason: 'feature_disabled',
      }
    }
    const unsupported = unsupportedTypeDetail(error.detail)
    if (unsupported !== null) {
      return {
        name,
        message: error.message,
        reason: unsupported.reason,
        suffix: unsupported.suffix,
      }
    }
  }
  return { name, message: error instanceof Error ? error.message : String(error) }
}

export interface UploadItem {
  file: File
  relativePath?: string
  label?: string
}

export interface MaterialNotebookConfirmation {
  items: UploadItem[]
  notebookNames: string[]
}

export interface MaterialUploadController {
  uploadFiles: (files: FileList | File[] | UploadItem[]) => Promise<UploadResult[]>
  uploading: boolean
  currentName: string | null
  errors: MaterialUploadError[]
  warnings: MaterialUploadWarning[]
  clearErrors: () => void
  reportError: (error: MaterialUploadError) => void
  notebookConfirmation?: MaterialNotebookConfirmation | null
  confirmNotebookUpload?: () => Promise<UploadResult[]>
  cancelNotebookUpload?: () => void
}

const JUNK_FILE_NAMES = new Set(['.DS_Store', 'Thumbs.db', 'desktop.ini'])

function isJunkFile(item: UploadItem): boolean {
  const name = item.file.name
  return JUNK_FILE_NAMES.has(name) || name.startsWith('._')
}

export const NOTEBOOK_UPLOAD_WARNING_CODE = 'notebook_whole_file_upload'

export function isNotebookUploadName(name: string): boolean {
  return name.toLowerCase().endsWith('.ipynb')
}

export function acceptedTypesIncludeNotebook(accept: string): boolean {
  return accept
    .split(',')
    .map((suffix) => suffix.trim().toLowerCase())
    .includes('.ipynb')
}

export function uploadItemsFrom(
  files: FileList | File[] | UploadItem[],
): UploadItem[] {
  return toItems(files)
}

export function needsNotebookUploadConfirmation(
  files: FileList | File[] | UploadItem[],
  accept: string,
): boolean {
  if (!acceptedTypesIncludeNotebook(accept)) {
    return false
  }
  return toItems(files).some((item) => isNotebookUploadName(item.file.name))
}

function toItems(files: FileList | File[] | UploadItem[]): UploadItem[] {
  return Array.from(files as ArrayLike<File | UploadItem>).map((entry) =>
    entry instanceof File
      ? {
          file: entry,
          relativePath:
            entry.webkitRelativePath && entry.webkitRelativePath !== ''
              ? entry.webkitRelativePath
              : undefined,
        }
      : entry
  )
}

function withName(item: File, name: string): File {
  if (name === item.name) {
    return item
  }
  return new File([item], name, { type: item.type, lastModified: item.lastModified })
}

type FolderCache = Map<string | null, Map<string, Folder>>

function indexFolders(folders: Folder[], cache: FolderCache): void {
  for (const folder of folders) {
    const siblings = cache.get(folder.parent_id) ?? new Map<string, Folder>()
    siblings.set(folder.name, folder)
    cache.set(folder.parent_id, siblings)
  }
}

async function ensureFolderPath(
  courseId: string,
  segments: string[],
  baseFolderId: string | null,
  cache: FolderCache,
  created: () => void,
  onTopLevelCreated: ((folder: Folder) => void | Promise<void>) | undefined
): Promise<string | null> {
  let parent = baseFolderId
  for (let i = 0; i < segments.length; i++) {
    const segment = segments[i]
    const existing = cache.get(parent)?.get(segment)
    if (existing !== undefined) {
      parent = existing.id
      continue
    }
    const folder = await createFolder(segment, parent, courseId)
    created()
    const siblings = cache.get(parent) ?? new Map<string, Folder>()
    siblings.set(segment, folder)
    cache.set(parent, siblings)
    parent = folder.id
    if (i === 0 && onTopLevelCreated !== undefined) {
      await onTopLevelCreated(folder)
    }
  }
  return parent
}

export function useMaterialUpload({
  courseId,
  getFolderId,
  getTargetNodeId,
  nameFile,
  onUploaded,
  onFolderCreated,
}: {
  courseId: string | null
  getFolderId?: () => string | null | Promise<string | null>
  getTargetNodeId?: () => string | null | Promise<string | null>
  nameFile?: (item: UploadItem, folderId: string | null, courseId: string) => Promise<string> | string
  onUploaded?: (result: UploadResult, item: UploadItem) => void | Promise<void>
  onFolderCreated?: (folder: Folder) => void | Promise<void>
}): MaterialUploadController {
  const queryClient = useQueryClient()
  const [uploading, setUploading] = useState(false)
  const [currentName, setCurrentName] = useState<string | null>(null)
  const [errors, setErrors] = useState<MaterialUploadError[]>([])
  const [warnings, setWarnings] = useState<MaterialUploadWarning[]>([])
  const [notebookConfirmation, setNotebookConfirmation] =
    useState<MaterialNotebookConfirmation | null>(null)
  const pendingNotebookItemsRef = useRef<UploadItem[] | null>(null)

  const performUpload = useCallback(
    async (items: UploadItem[]): Promise<UploadResult[]> => {
      if (courseId === null) {
        return []
      }
      setErrors([])
      setWarnings([])
      setUploading(true)
      const baseFolderId = (await getFolderId?.()) ?? null
      const targetNodeId = (await getTargetNodeId?.()) ?? null
      const cache: FolderCache = new Map()
      indexFolders(await listFolders(courseId), cache)
      let foldersCreated = false
      const noteCreated = () => {
        foldersCreated = true
      }
      const createdTopLevel = new Set<string>()
      const topLevelCreated = (folder: Folder): void | Promise<void> => {
        if (createdTopLevel.has(folder.id)) {
          return undefined
        }
        createdTopLevel.add(folder.id)
        return onFolderCreated?.(folder)
      }
      const targetFolders = new Map<string, Promise<string | null>>()
      const folderTarget = (segments: string[]): Promise<string | null> => {
        const key = `${baseFolderId ?? 'root'}://${segments.join('/')}`
        let target = targetFolders.get(key)
        if (target === undefined) {
          target = ensureFolderPath(courseId, segments, baseFolderId, cache, noteCreated, topLevelCreated)
          targetFolders.set(key, target)
        }
        return target
      }
      const results: UploadResult[] = []
      for (const item of items) {
        setCurrentName(item.file.name)
        try {
          const segments = (item.relativePath ?? '')
            .split('/')
            .slice(0, -1)
            .filter((segment) => segment.length > 0)
          const folderId = segments.length > 0 ? await folderTarget(segments) : baseFolderId
          const named = (await nameFile?.(item, folderId, courseId)) ?? item.file.name
          const nodeId = segments.length > 0 ? null : targetNodeId
          const result = await uploadMaterial(withName(item.file, named), courseId, folderId, nodeId)
          for (const warning of result.warnings ?? []) {
            setWarnings((current) => [
              ...current,
              { name: item.file.name, code: warning.code, limitMb: warning.limit_mb ?? null },
            ])
          }
          results.push(result)
          await queryClient.invalidateQueries({ queryKey: ['materials'] })
          await onUploaded?.(result, item)
        } catch (error) {
          setErrors((current) => [...current, toUploadError(item.file.name, error)])
        }
      }
      if (foldersCreated) {
        await queryClient.invalidateQueries({ queryKey: ['folders'] })
      }
      setUploading(false)
      setCurrentName(null)
      return results
    },
    [
      courseId,
      getFolderId,
      getTargetNodeId,
      nameFile,
      onUploaded,
      onFolderCreated,
      queryClient,
    ]
  )

  const resolveAcceptedTypes = useCallback(async (): Promise<string | null> => {
    try {
      const accepted = await getAcceptedTypes()
      queryClient.setQueryData(['accepted-types'], accepted)
      return accepted.accept ?? ''
    } catch {
      return null
    }
  }, [queryClient])

  const uploadFiles = useCallback(
    async (files: FileList | File[] | UploadItem[]): Promise<UploadResult[]> => {
      if (courseId === null) {
        return []
      }
      const items = toItems(files).filter((item) => !isJunkFile(item))
      if (items.length === 0) {
        return []
      }
      const notebookItems = items.filter((item) =>
        isNotebookUploadName(item.file.name),
      )
      if (notebookItems.length === 0) {
        return performUpload(items)
      }
      const accept = await resolveAcceptedTypes()
      if (accept !== null && !acceptedTypesIncludeNotebook(accept)) {
        return performUpload(items)
      }
      // Fail closed whenever the accepted-types response is unavailable: an
      // unresolved or stale list must never skip the whole-file disclosure.
      pendingNotebookItemsRef.current = items
      setNotebookConfirmation({
        items,
        notebookNames: notebookItems.map((item) => item.file.name),
      })
      return []
    },
    [courseId, performUpload, resolveAcceptedTypes],
  )

  const cancelNotebookUpload = useCallback(() => {
    pendingNotebookItemsRef.current = null
    setNotebookConfirmation(null)
  }, [])

  const confirmNotebookUpload = useCallback(async (): Promise<UploadResult[]> => {
    const items = pendingNotebookItemsRef.current
    pendingNotebookItemsRef.current = null
    setNotebookConfirmation(null)
    if (items === null || items.length === 0) {
      return []
    }
    return performUpload(items)
  }, [performUpload])

  const clearErrors = useCallback(() => setErrors([]), [])

  const reportError = useCallback((error: MaterialUploadError) => {
    setErrors((current) => [...current, error])
  }, [])

  return {
    uploadFiles,
    uploading,
    currentName,
    errors,
    warnings,
    clearErrors,
    reportError,
    notebookConfirmation,
    confirmNotebookUpload,
    cancelNotebookUpload,
  }
}
