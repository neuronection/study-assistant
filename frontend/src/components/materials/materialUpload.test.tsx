import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import { MaterialUploadDropzone } from './MaterialUploadDropzone'
import { MaterialUploadFeedback } from './MaterialUploadFeedback'
import { UploadButton } from './UploadButton'
import { useCreateMaterialMenu } from './createMaterialMenu'
import { collectDropFiles } from './dropFiles'
import { useMaterialUpload, type MaterialUploadController } from './materialUpload'
import { WindowDropOverlay } from '@/components/layout/WindowDropOverlay'
import { useWindowDropRegistration, clearWindowDropTarget } from '@/lib/window-drop-store'
import type { Folder, UploadResult } from '@/lib/api'

import { ApiError } from '@/lib/api'

const uploadMaterial = vi.fn()
const listFolders = vi.fn()
const createFolder = vi.fn()
const getAcceptedTypes = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>()
  return {
    ...actual,
    uploadMaterial: (...args: unknown[]) => uploadMaterial(...(args as [])),
    listFolders: (...args: unknown[]) => listFolders(...(args as [number?])),
    createFolder: (...args: unknown[]) =>
      createFolder(...(args as [string, number | null, number])),
    getAcceptedTypes: (...args: unknown[]) => getAcceptedTypes(...(args as [])),
  }
})

function folder(id: string, name: string, parentId: string | null): Folder {
  return {
    id,
    name,
    path: name,
    course_id: '1',
    parent_id: parentId,
    source_id: null,
    created_at: '2026-08-21T00:00:00Z',
    node_link_count: 0,
  }
}

function RESULT(id: string, title: string): UploadResult {
  return {
    material: {
      id,
      title,
      kind: 'pdf',
      status: 'pending',
      filename: title,
      mime: 'application/pdf',
      pages: 1,
      course_id: '1',
      folder_id: null,
      blob_sha: null,
      created_at: '2026-08-21T00:00:00Z',
      has_extraction: false,
      tags: [],
      starred: false,
      link_count: 0,
      reextract_modes: [],
    },
    job_id: null,
    deduped: false,
  }
}

function file(name: string, relativePath?: string): File {
  const blob = new File(['x'], name)
  if (relativePath !== undefined) {
    Object.defineProperty(blob, 'webkitRelativePath', { value: relativePath })
  }
  return blob
}

let held: MaterialUploadController | null = null

function Harness({
  courseId,
  getFolderId,
  getTargetNodeId,
  onUploaded,
  onFolderCreated,
  variant = 'block',
}: {
  courseId: string | null
  getFolderId?: () => string | null
  getTargetNodeId?: () => string | null
  onUploaded?: (result: UploadResult) => void
  onFolderCreated?: (folder: Folder) => void
  variant?: 'block' | 'row'
}) {
  const upload = useMaterialUpload({
    courseId,
    getFolderId,
    getTargetNodeId,
    onUploaded,
    onFolderCreated,
  })
  held = upload
  return <MaterialUploadDropzone upload={upload} variant={variant} />
}

function renderHarness(props: Parameters<typeof Harness>[0]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const invalidateSpy = vi.spyOn(client, 'invalidateQueries')
  render(
    <QueryClientProvider client={client}>
      <Harness {...props} />
    </QueryClientProvider>
  )
  return invalidateSpy
}

function renderElement(element: React.ReactElement, client?: QueryClient) {
  const queryClient =
    client ?? new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>{element}</QueryClientProvider>,
  )
}

function FeedbackHarness({ courseId = '1' }: { courseId?: string | null }) {
  const upload = useMaterialUpload({ courseId })
  held = upload
  return <MaterialUploadFeedback upload={upload} />
}

function UploadButtonHarness({ courseId = '1' }: { courseId?: string | null }) {
  const upload = useMaterialUpload({ courseId })
  held = upload
  return <UploadButton upload={upload} />
}

function CreateMenuHarness({ courseId = '1' }: { courseId?: string | null }) {
  const upload = useMaterialUpload({ courseId })
  held = upload
  const { inputs } = useCreateMaterialMenu({
    upload,
    onNewText: vi.fn(),
    onNewFolder: vi.fn(),
  })
  return <>{inputs}</>
}

describe('useMaterialUpload', () => {
  beforeEach(() => {
    uploadMaterial.mockReset()
    listFolders.mockReset()
    createFolder.mockReset()
    getAcceptedTypes.mockReset()
    getAcceptedTypes.mockResolvedValue({ suffixes: ['.pdf', '.docx'], accept: '.pdf,.docx' })
    clearWindowDropTarget()
  })

  afterEach(() => {
    clearWindowDropTarget()
    vi.restoreAllMocks()
  })

  test('uploads each file sequentially, invalidates, and keeps going after per-file errors', async () => {
    listFolders.mockResolvedValue([])
    uploadMaterial.mockImplementation(async (sent: File) =>
      sent.name === 'bad.pdf'
        ? Promise.reject(new Error('boom'))
        : Promise.resolve(RESULT(sent.name === 'a.pdf' ? '1' : '2', sent.name))
    )
    const onUploaded = vi.fn()
    const invalidateSpy = renderHarness({ courseId: '1', getFolderId: () => '4', onUploaded })

    await act(async () => {
      await held?.uploadFiles([file('a.pdf'), file('bad.pdf'), file('b.pdf')])
    })

    expect(uploadMaterial).toHaveBeenCalledTimes(3)
    for (const call of uploadMaterial.mock.calls) {
      expect(call[1]).toBe('1')
      expect(call[2]).toBe('4')
    }
    expect(onUploaded).toHaveBeenCalledTimes(2)
    await waitFor(() =>
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['materials'] })
    )
    expect(held?.errors).toEqual([{ name: 'bad.pdf', message: 'boom' }])
    expect(held?.uploading).toBe(false)
    expect(held?.currentName).toBeNull()
  })

  test('file input carries the accepted types as its accept attribute', async () => {
    renderHarness({ courseId: '1' })
    const input = screen.getByLabelText('Drop files here or click to browse')
    await waitFor(() => expect(input.getAttribute('accept')).toBe('.pdf,.docx'))
  })

  test('an unsupported-type 422 renders the suffix-specific reason', async () => {
    listFolders.mockResolvedValue([])
    uploadMaterial.mockRejectedValue(
      new ApiError('unsupported file type (.rtf)', 422, {
        reason: 'unsupported_type',
        suffix: '.rtf',
        accepted: ['.pdf'],
      })
    )
    renderHarness({ courseId: '1' })

    await act(async () => {
      await held?.uploadFiles([file('notes.rtf')])
    })

    expect(await screen.findByText('notes.rtf: unsupported file type (.rtf)')).toBeInTheDocument()
  })

  test('a transcribe-size warning renders for oversized recordings', async () => {
    listFolders.mockResolvedValue([])
    uploadMaterial.mockResolvedValue({
      ...RESULT('6', 'big.mp3'),
      warnings: [{ code: 'transcribe_size_exceeded', limit_mb: 25, file_mb: 57 }],
    })
    renderHarness({ courseId: '1' })

    await act(async () => {
      await held?.uploadFiles([file('big.mp3')])
    })

    expect(
      await screen.findByText(/likely exceeds the transcription size limit \(25 MB\)/)
    ).toBeInTheDocument()
  })

  test('no-ops without a course', async () => {
    renderHarness({ courseId: null })
    await held?.uploadFiles([file('a.pdf')])
    expect(uploadMaterial).not.toHaveBeenCalled()
  })

  test('folder uploads recreate the directory tree, reusing existing folders', async () => {
    listFolders.mockResolvedValue([folder('20', 'Existing pack', null)])
    createFolder.mockImplementation(async (name: string, parentId: string | null) => {
      const id = 100 + createFolder.mock.calls.length
      return folder(String(id), name, parentId)
    })
    uploadMaterial.mockResolvedValue(RESULT('1', 'a.pdf'))
    renderHarness({ courseId: '1' })

    await act(async () => {
      await held?.uploadFiles([
        file('.DS_Store', 'pack/.DS_Store'),
        file('a.pdf', 'pack/a.pdf'),
        file('b.pdf', 'pack/inner/b.pdf'),
        file('c.pdf', 'pack/inner/deep/c.pdf'),
      ])
    })

    expect(createFolder).toHaveBeenCalledTimes(3)
    expect(createFolder).toHaveBeenNthCalledWith(1, 'pack', null, '1')
    expect(createFolder).toHaveBeenNthCalledWith(2, 'inner', '101', '1')
    expect(createFolder).toHaveBeenNthCalledWith(3, 'deep', '102', '1')

    const folderByCall = uploadMaterial.mock.calls.map((call) => call[2])
    expect(folderByCall).toEqual(['101', '102', '103'])
    expect(uploadMaterial).toHaveBeenCalledTimes(3)
  })

  test('a target node is passed top-level items only; folder-structure items stay folder-placed', async () => {
    listFolders.mockResolvedValue([])
    createFolder.mockImplementation(async (name: string, parentId: string | null) =>
      folder('101', name, parentId)
    )
    uploadMaterial.mockResolvedValue(RESULT('1', 'x.pdf'))
    renderHarness({ courseId: '1', getTargetNodeId: () => '77' })

    await act(async () => {
      await held?.uploadFiles([file('top.pdf'), file('nested.pdf', 'pack/nested.pdf')])
    })

    expect(uploadMaterial).toHaveBeenCalledTimes(2)
    expect(uploadMaterial.mock.calls[0]).toEqual([expect.anything(), '1', null, '77'])
    expect(uploadMaterial.mock.calls[1]).toEqual([expect.anything(), '1', '101', null])
  })

  test('no node param is sent without getTargetNodeId', async () => {
    listFolders.mockResolvedValue([])
    uploadMaterial.mockResolvedValue(RESULT('1', 'x.pdf'))
    renderHarness({ courseId: '1' })

    await act(async () => {
      await held?.uploadFiles([file('top.pdf')])
    })

    expect(uploadMaterial.mock.calls[0]).toEqual([expect.anything(), '1', null, null])
  })

  test('existing folder chains are reused without createFolder calls', async () => {
    listFolders.mockResolvedValue([
      folder('30', 'pack', null),
      folder('31', 'inner', '30'),
      folder('40', 'Other', null),
    ])
    uploadMaterial.mockResolvedValue(RESULT('2', 'n.pdf'))
    renderHarness({ courseId: '1' })

    await act(async () => {
      await held?.uploadFiles([file('n.pdf', 'pack/inner/n.pdf')])
    })

    expect(createFolder).not.toHaveBeenCalled()
    expect(uploadMaterial.mock.calls[0][2]).toBe('31')
  })

  test('a folder upload under a picker base folder nests below the base', async () => {
    listFolders.mockResolvedValue([folder('50', 'Base', null)])
    createFolder.mockImplementation(async (name: string, parentId: string | null) => {
      const id = 200 + createFolder.mock.calls.length
      return folder(String(id), name, parentId)
    })
    uploadMaterial.mockResolvedValue(RESULT('3', 'z.pdf'))
    renderHarness({ courseId: '1', getFolderId: () => '50' })

    await act(async () => {
      await held?.uploadFiles([file('z.pdf', 'tree/z.pdf')])
    })

    expect(createFolder).toHaveBeenCalledWith('tree', '50', '1')
    expect(uploadMaterial.mock.calls[0][2]).toBe('201')
  })

  test('onFolderCreated reports each top-level folder created', async () => {
    listFolders.mockResolvedValue([])
    createFolder.mockImplementation(async (name: string, parentId: string | null) => {
      const id = 400 + createFolder.mock.calls.length
      return folder(String(id), name, parentId)
    })
    uploadMaterial.mockResolvedValue(RESULT('3', 'z.pdf'))
    const onFolderCreated = vi.fn()
    renderHarness({ courseId: '1', onFolderCreated })

    await act(async () => {
      await held?.uploadFiles([
        file('a.pdf', 'pack/a.pdf'),
        file('b.pdf', 'pack/sub/b.pdf'),
        file('c.pdf', 'other/c.pdf'),
      ])
    })

    expect(onFolderCreated).toHaveBeenCalledTimes(2)
    const created = onFolderCreated.mock.calls.map((call) => call[0])
    expect(created.map((f) => f.name).sort()).toEqual(['other', 'pack'])
    expect(created[0].parent_id).toBeNull()
  })

  test('notebook uploads require whole-file confirmation, cancel stops upload and continue shows the backend warning', async () => {
    getAcceptedTypes.mockResolvedValue({
      suffixes: ['.pdf', '.ipynb'],
      accept: '.pdf,.ipynb',
    })
    listFolders.mockResolvedValue([])
    uploadMaterial.mockResolvedValue({
      ...RESULT('9', 'lab.ipynb'),
      warnings: [
        { code: 'notebook_whole_file_upload', limit_mb: null, file_mb: null },
      ],
    })
    renderHarness({ courseId: '1' })
    const input = screen.getByLabelText('Drop files here or click to browse')
    await waitFor(() => expect(input.getAttribute('accept')).toBe('.pdf,.ipynb'))

    fireEvent.change(input, { target: { files: [file('lab.ipynb')] } })
    const dialog = await screen.findByRole('dialog', {
      name: 'Upload whole notebook file?',
    })
    expect(dialog).toHaveTextContent('cell outputs and attachments')
    expect(dialog).toHaveTextContent('outputs are hidden and cannot be selected')
    expect(dialog).toHaveTextContent('No local stripping is performed')
    expect(dialog).toHaveTextContent('Notebook files: lab.ipynb')
    expect(uploadMaterial).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Cancel upload' }))
    await waitFor(() =>
      expect(
        screen.queryByRole('dialog', { name: 'Upload whole notebook file?' }),
      ).not.toBeInTheDocument(),
    )
    expect(uploadMaterial).not.toHaveBeenCalled()

    fireEvent.change(input, { target: { files: [file('lab.ipynb')] } })
    fireEvent.click(
      await screen.findByRole('button', { name: 'Upload whole notebook' }),
    )
    await waitFor(() => expect(uploadMaterial).toHaveBeenCalledTimes(1))
    expect((uploadMaterial.mock.calls[0]?.[0] as File).name).toBe('lab.ipynb')
    expect(await screen.findByTestId('upload-warning')).toHaveTextContent(
      'lab.ipynb: whole notebook file uploaded',
    )
    expect(screen.getByTestId('upload-warning')).toHaveTextContent(
      'outputs and attachments are stored with the file and hidden',
    )
    expect(screen.getByTestId('upload-warning')).toHaveTextContent(
      'outputs are hidden and cannot be selected',
    )
  })

  test('shared feedback defers notebook upload while accepted types resolve and fails closed on lookup failure', async () => {
    let resolveAccepted: (value: { suffixes: string[]; accept: string }) => void =
      () => undefined
    getAcceptedTypes.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveAccepted = resolve
        }),
    )
    listFolders.mockResolvedValue([])
    uploadMaterial.mockResolvedValue({
      ...RESULT('9', 'lab.ipynb'),
      warnings: [
        { code: 'notebook_whole_file_upload', limit_mb: null, file_mb: null },
      ],
    })
    renderElement(<FeedbackHarness />)

    await act(async () => {
      void held?.uploadFiles([file('lab.ipynb')])
    })
    expect(uploadMaterial).not.toHaveBeenCalled()
    expect(
      screen.queryByRole('dialog', { name: 'Upload whole notebook file?' }),
    ).not.toBeInTheDocument()

    await act(async () => {
      resolveAccepted({ suffixes: ['.pdf', '.ipynb'], accept: '.pdf,.ipynb' })
    })
    expect(
      await screen.findByRole('dialog', { name: 'Upload whole notebook file?' }),
    ).toBeVisible()
    expect(uploadMaterial).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel upload' }))
    await waitFor(() =>
      expect(
        screen.queryByRole('dialog', { name: 'Upload whole notebook file?' }),
      ).not.toBeInTheDocument(),
    )
    expect(uploadMaterial).not.toHaveBeenCalled()

    getAcceptedTypes.mockRejectedValue(new Error('accepted list unavailable'))
    await act(async () => {
      void held?.uploadFiles([file('lab.ipynb')])
    })
    expect(
      await screen.findByRole('dialog', { name: 'Upload whole notebook file?' }),
    ).toBeVisible()
    expect(uploadMaterial).not.toHaveBeenCalled()
    fireEvent.click(
      screen.getByRole('button', { name: 'Upload whole notebook' }),
    )
    await waitFor(() => expect(uploadMaterial).toHaveBeenCalledTimes(1))
    expect(await screen.findByTestId('upload-warning')).toHaveTextContent(
      'outputs are hidden and cannot be selected',
    )
  })

  test('stale accepted-types cache does not skip notebook confirmation', async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    })
    client.setQueryData(['accepted-types'], {
      suffixes: ['.pdf'],
      accept: '.pdf',
    })
    getAcceptedTypes.mockResolvedValue({
      suffixes: ['.pdf', '.ipynb'],
      accept: '.pdf,.ipynb',
    })
    listFolders.mockResolvedValue([])
    uploadMaterial.mockResolvedValue(RESULT('9', 'lab.ipynb'))
    renderElement(<Harness courseId="1" />, client)
    const input = screen.getByLabelText('Drop files here or click to browse')
    expect(input.getAttribute('accept')).toBe('.pdf')

    fireEvent.change(input, { target: { files: [file('lab.ipynb')] } })
    expect(
      await screen.findByRole('dialog', { name: 'Upload whole notebook file?' }),
    ).toBeVisible()
    expect(uploadMaterial).not.toHaveBeenCalled()
  })

  test('UploadButton uses the shared confirmation and warning feedback', async () => {
    getAcceptedTypes.mockResolvedValue({
      suffixes: ['.pdf', '.ipynb'],
      accept: '.pdf,.ipynb',
    })
    listFolders.mockResolvedValue([])
    uploadMaterial.mockResolvedValue({
      ...RESULT('9', 'button.ipynb'),
      warnings: [
        { code: 'notebook_whole_file_upload', limit_mb: null, file_mb: null },
      ],
    })
    renderElement(<UploadButtonHarness />)
    const input = screen.getByLabelText('Upload files')
    await waitFor(() => expect(input.getAttribute('accept')).toBe('.pdf,.ipynb'))

    fireEvent.change(input, { target: { files: [file('button.ipynb')] } })
    expect(
      await screen.findByRole('dialog', { name: 'Upload whole notebook file?' }),
    ).toBeVisible()
    expect(uploadMaterial).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel upload' }))
    await waitFor(() =>
      expect(
        screen.queryByRole('dialog', { name: 'Upload whole notebook file?' }),
      ).not.toBeInTheDocument(),
    )
    expect(uploadMaterial).not.toHaveBeenCalled()

    fireEvent.change(input, { target: { files: [file('button.ipynb')] } })
    fireEvent.click(
      await screen.findByRole('button', { name: 'Upload whole notebook' }),
    )
    await waitFor(() => expect(uploadMaterial).toHaveBeenCalledTimes(1))
    expect(await screen.findByTestId('upload-warning')).toHaveTextContent(
      'button.ipynb: whole notebook file uploaded',
    )
  })

  test('createMaterialMenu inputs use the shared confirmation and warning feedback', async () => {
    getAcceptedTypes.mockResolvedValue({
      suffixes: ['.pdf', '.ipynb'],
      accept: '.pdf,.ipynb',
    })
    listFolders.mockResolvedValue([])
    uploadMaterial.mockResolvedValue({
      ...RESULT('9', 'menu.ipynb'),
      warnings: [
        { code: 'notebook_whole_file_upload', limit_mb: null, file_mb: null },
      ],
    })
    renderElement(<CreateMenuHarness />)
    const input = screen.getByLabelText('Upload files')
    await waitFor(() => expect(input.getAttribute('accept')).toBe('.pdf,.ipynb'))

    fireEvent.change(input, { target: { files: [file('menu.ipynb')] } })
    expect(
      await screen.findByRole('dialog', { name: 'Upload whole notebook file?' }),
    ).toBeVisible()
    expect(uploadMaterial).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel upload' }))
    await waitFor(() =>
      expect(
        screen.queryByRole('dialog', { name: 'Upload whole notebook file?' }),
      ).not.toBeInTheDocument(),
    )
    expect(uploadMaterial).not.toHaveBeenCalled()

    fireEvent.change(input, { target: { files: [file('menu.ipynb')] } })
    fireEvent.click(
      await screen.findByRole('button', { name: 'Upload whole notebook' }),
    )
    await waitFor(() => expect(uploadMaterial).toHaveBeenCalledTimes(1))
    expect(await screen.findByTestId('upload-warning')).toHaveTextContent(
      'menu.ipynb: whole notebook file uploaded',
    )
  })

  test('window drop uses the shared confirmation and warning feedback', async () => {
    getAcceptedTypes.mockResolvedValue({
      suffixes: ['.pdf', '.ipynb'],
      accept: '.pdf,.ipynb',
    })
    listFolders.mockResolvedValue([])
    uploadMaterial.mockResolvedValue({
      ...RESULT('9', 'drop.ipynb'),
      warnings: [
        { code: 'notebook_whole_file_upload', limit_mb: null, file_mb: null },
      ],
    })
    function DropHarness() {
      const upload = useMaterialUpload({ courseId: '1' })
      held = upload
      useWindowDropRegistration(true, 'Synthetic target', () => upload)
      return (
        <>
          <WindowDropOverlay />
          <MaterialUploadFeedback upload={upload} />
        </>
      )
    }
    renderElement(<DropHarness />)
    const dragEnter = new Event('dragenter') as unknown as DragEvent
    Object.defineProperty(dragEnter, 'dataTransfer', {
      value: { types: ['Files'] },
    })
    act(() => {
      window.dispatchEvent(dragEnter)
    })
    const overlay = screen.getByTestId('window-drop-overlay')
    fireEvent.drop(overlay, {
      dataTransfer: {
        types: ['Files'],
        items: [],
        files: [file('drop.ipynb')],
      },
    })
    expect(
      await screen.findByRole('dialog', { name: 'Upload whole notebook file?' }),
    ).toBeVisible()
    expect(uploadMaterial).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel upload' }))
    await waitFor(() =>
      expect(
        screen.queryByRole('dialog', { name: 'Upload whole notebook file?' }),
      ).not.toBeInTheDocument(),
    )
    expect(uploadMaterial).not.toHaveBeenCalled()

    act(() => {
      window.dispatchEvent(dragEnter)
    })
    const secondOverlay = screen.getByTestId('window-drop-overlay')
    fireEvent.drop(secondOverlay, {
      dataTransfer: {
        types: ['Files'],
        items: [],
        files: [file('drop.ipynb')],
      },
    })
    fireEvent.click(
      await screen.findByRole('button', { name: 'Upload whole notebook' }),
    )
    await waitFor(() => expect(uploadMaterial).toHaveBeenCalledTimes(1))
    expect(await screen.findByTestId('upload-warning')).toHaveTextContent(
      'drop.ipynb: whole notebook file uploaded',
    )
  })

  test('disabled notebook flag omits .ipynb from accepted types, skips confirmation and shows the typed error', async () => {
    getAcceptedTypes.mockResolvedValue({
      suffixes: ['.pdf'],
      accept: '.pdf',
    })
    listFolders.mockResolvedValue([])
    uploadMaterial.mockRejectedValue(
      new ApiError('source format is disabled', 503, null, {
        code: 'feature_disabled',
      }),
    )
    renderHarness({ courseId: '1' })
    const input = screen.getByLabelText('Drop files here or click to browse')
    await waitFor(() => expect(input.getAttribute('accept')).toBe('.pdf'))

    fireEvent.change(input, { target: { files: [file('lab.ipynb')] } })
    await waitFor(() => expect(uploadMaterial).toHaveBeenCalledTimes(1))
    expect(
      screen.queryByRole('dialog', { name: 'Upload whole notebook file?' }),
    ).not.toBeInTheDocument()
    expect(
      await screen.findByText(
        'lab.ipynb: source uploads for this format are disabled on this server.',
      ),
    ).toBeInTheDocument()
  })

  test('non-notebook files skip the notebook confirmation dialog', async () => {
    getAcceptedTypes.mockResolvedValue({
      suffixes: ['.pdf', '.ipynb'],
      accept: '.pdf,.ipynb',
    })
    listFolders.mockResolvedValue([])
    uploadMaterial.mockResolvedValue(RESULT('1', 'a.pdf'))
    renderHarness({ courseId: '1' })
    const input = screen.getByLabelText('Drop files here or click to browse')
    await waitFor(() => expect(input.getAttribute('accept')).toBe('.pdf,.ipynb'))

    fireEvent.change(input, { target: { files: [file('a.pdf')] } })
    await waitFor(() => expect(uploadMaterial).toHaveBeenCalledTimes(1))
    expect(screen.queryByTestId('notebook-upload-warning-dialog')).not.toBeInTheDocument()
  })

  test('dropzone folder input accepts a directory selection', async () => {
    listFolders.mockResolvedValue([])
    createFolder.mockResolvedValue(folder('60', 'pack', null))
    uploadMaterial.mockResolvedValue(RESULT('4', 'd.pdf'))
    renderHarness({ courseId: '1' })

    expect(screen.getByRole('button', { name: 'Upload a folder' })).toBeInTheDocument()
    const input = screen.getByLabelText('Upload a folder')
    expect(input.hasAttribute('webkitdirectory')).toBe(true)

    fireEvent.change(input, {
      target: { files: [file('d.pdf', 'pack/d.pdf')] },
    })
    await waitFor(() => expect(uploadMaterial).toHaveBeenCalledTimes(1))
    expect(uploadMaterial.mock.calls[0][2]).toBe('60')
  })

  test('banner click offers both files and folder upload from the menu', async () => {
    listFolders.mockResolvedValue([])
    renderHarness({ courseId: '1' })

    fireEvent.click(screen.getByRole('button', { name: 'Choose what to upload' }))
    expect(await screen.findByRole('menu')).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Upload files…' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Upload folder…' })).toBeInTheDocument()
    fireEvent.keyDown(window, { key: 'Escape' })
  })

  test('banner menu folder option uploads through the directory picker', async () => {
    listFolders.mockResolvedValue([])
    createFolder.mockResolvedValue(folder('60', 'pack', null))
    uploadMaterial.mockResolvedValue(RESULT('4', 'd.pdf'))
    renderHarness({ courseId: '1' })

    fireEvent.click(screen.getByRole('button', { name: 'Choose what to upload' }))
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Upload folder…' }))
    const input = screen.getByLabelText('Upload a folder')
    expect(input.hasAttribute('webkitdirectory')).toBe(true)
    fireEvent.change(input, {
      target: { files: [file('d.pdf', 'pack/d.pdf')] },
    })
    await waitFor(() => expect(uploadMaterial).toHaveBeenCalledTimes(1))
    expect(uploadMaterial.mock.calls[0][2]).toBe('60')
  })

  test('dropping a folder on the banner recreates the folder tree', async () => {
    listFolders.mockResolvedValue([])
    createFolder.mockImplementation(async (name: string, parentId: string | null) => {
      const id = 300 + createFolder.mock.calls.length
      return folder(String(id), name, parentId)
    })
    uploadMaterial.mockResolvedValue(RESULT('5', 'a.pdf'))
    renderHarness({ courseId: '1' })

    const makeFile = (name: string) => new File(['x'], name)
    const fileEntry = (name: string, blob: File) => ({
      isFile: true,
      isDirectory: false,
      name,
      file: (success: (f: File) => void) => success(blob),
    })
    const dirEntry = (name: string, children: unknown[]) => ({
      isFile: false,
      isDirectory: true,
      name,
      createReader: () => ({
        readEntries: (success: (entries: unknown[]) => void) => {
          success(children.slice())
          children.length = 0
        },
      }),
    })
    const root = makeFile('root.pdf')
    const inner = makeFile('inner.pdf')
    const tree = dirEntry('dropped', [
      fileEntry('root.pdf', root),
      dirEntry('sub', [fileEntry('inner.pdf', inner)]),
    ])
    const banner = screen.getByRole('button', { name: 'Choose what to upload' })
    fireEvent.drop(banner, {
      dataTransfer: {
        items: [{ webkitGetAsEntry: () => tree }],
        files: [],
      } as unknown as DataTransfer,
    })

    await waitFor(() => expect(uploadMaterial).toHaveBeenCalledTimes(2))
    expect(createFolder).toHaveBeenCalledWith('dropped', null, '1')
    expect(createFolder).toHaveBeenCalledWith('sub', '301', '1')
  })
})

describe('collectDropFiles', () => {
  test('falls back to plain files when entries are unavailable', async () => {
    const plain = file('plain.pdf')
    const transfer = {
      items: [plain],
      files: [plain],
    } as unknown as DataTransfer
    const items = await collectDropFiles(transfer)
    expect(items).toEqual([{ file: plain }])
  })

  test('traverses dropped directory entries into relative paths', async () => {
    const makeFile = (name: string) => new File(['x'], name)
    const fileEntry = (name: string, blob: File) => ({
      isFile: true,
      isDirectory: false,
      name,
      file: (success: (f: File) => void) => success(blob),
    })
    const dirEntry = (name: string, children: unknown[]) => ({
      isFile: false,
      isDirectory: true,
      name,
      createReader: () => ({
        readEntries: (success: (entries: unknown[]) => void) => {
          success(children.slice())
          children.length = 0
        },
      }),
    })
    const inner = makeFile('inner.pdf')
    const root = makeFile('root.pdf')
    const tree = dirEntry('dropped', [
      fileEntry('root.pdf', root),
      dirEntry('sub', [fileEntry('inner.pdf', inner)]),
    ])
    const transfer = {
      items: [{ webkitGetAsEntry: () => tree }],
      files: [],
    } as unknown as DataTransfer

    const items = await collectDropFiles(transfer)
    expect(items).toEqual([
      { file: root, relativePath: 'dropped/root.pdf' },
      { file: inner, relativePath: 'dropped/sub/inner.pdf' },
    ])
  })
})
