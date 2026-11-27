import { computed, reactive, ref } from 'vue'
import { api, ApiError } from './api'
import type {
  AdvancedQuery,
  FileEntry,
  FolderEntry,
  ImageMetadata,
  ModelsResponse,
  SearchFile,
  Settings,
} from './types'

export interface ToastItem {
  id: number
  text: string
  kind: 'info' | 'success' | 'error'
}

export interface ContextTarget {
  kind: 'file' | 'folder'
  name: string
  path: string
  sha256?: string
}

const DEFAULT_SETTINGS: Settings = {
  EnableThumbnail: true,
  ThumbnailShortSideSize: 512,
  NewlyAddedImageLevel: 1,
  GridCellSize: 240,
  AutoRefresh: true,
  ShowLevel: [0, 1, 2, 3, 4],
  SafeBrowsingMode: false,
  SortBy: 'name',
  SortOrder: 'asc',
  FoldersFirst: true,
  BlurLevel: 2,
  DatabaseIdleCheckpointMinutes: 10,
  CivitaiApiKey: '',
  CivitaiSiteDomain: 'civitai.com',
  ProxyEnabled: false,
  ProxyType: 'http',
  ProxyHost: '',
  ProxyPort: 0,
  ProxyUsername: '',
  ProxyPassword: '',
  DownloadMaxConcurrent: 2,
  DownloadMaxConnections: 2,
  DownloadMaxRetries: 16,
  DownloadRetryInterval: 10,
  DownloadInterval: 2,
}

type SearchParams =
  | { kind: 'basic'; content: string[]; paths: string[] }
  | { kind: 'advanced'; query: AdvancedQuery }

export const store = reactive({
  ready: false,
  standalone: false,
  readOnly: false,
  programVersion: '',
  dbVersion: 0,
  settings: { ...DEFAULT_SETTINGS },
  path: '/',
  currentUuid: '',
  currentName: '根',
  breadcrumbs: [{ name: '根', path: '/' }] as Array<{ name: string; path: string }>,
  folders: [] as FolderEntry[],
  files: [] as FileEntry[],
  cursor: '',
  hasMore: false,
  loading: false,
  loadingMore: false,
  inSearch: false,
  searchFiles: [] as SearchFile[],
  searchCursor: '',
  searchHasMore: false,
  searchSummary: '',
  quickOpen: false,
  searchPanelOpen: false,
  settingsOpen: false,
  uploadOpen: false,
  civitaiOpen: false,
  viewerOpen: false,
  viewerIndex: 0,
  viewerLoading: false,
  metadata: null as ImageMetadata | null,
  models: null as ModelsResponse | null,
  viewerBust: Date.now(),
  editOpen: false,
  editFile: null as SearchFile | null,
  moveOpen: false,
  moveMode: 'move' as 'move' | 'copy',
  moveTargets: [] as ContextTarget[],
  // 选择状态: 选中项按 "类型\0路径\0名称" 记录, 仅作用于当前列表
  selecting: false,
  selected: new Set<string>(),
  bulkEditOpen: false,
  toasts: [] as ToastItem[],
  // 与后端的 SSE 连接状态: 断开提醒持续到重连成功
  connectionLost: false,
  connectionRestored: false,
  context: { open: false, x: 0, y: 0, target: null as ContextTarget | null },
  confirm: { open: false, title: '', message: '', danger: false },
  prompt: { open: false, title: '', label: '', value: '' },
  choice: {
    open: false, title: '', message: '',
    options: [] as Array<{ label: string; value: string }>,
  },
})

let pendingConfirm: ((value: boolean) => void) | null = null
let pendingPrompt: ((value: string | null) => void) | null = null
let pendingChoice: ((value: string | null) => void) | null = null
let toastSeq = 0
let scanner: EventSource | null = null
let refreshTimer: number | undefined
let lastSearch: SearchParams | null = null
let lastBasicText = ''
let clientEvents: EventSource | null = null
let clientReconnectTimer: number | undefined
let connectionRestoreTimer: number | undefined
let clientEverConnected = false
let clientEventsEnabled = false
let loadedFrontendVersion = ''

// ---------------------------------------------------------------------- #
// 展示与过滤
// ---------------------------------------------------------------------- #

function ratingAllowed(rating: number): boolean {
  if (store.settings.SafeBrowsingMode) return rating === 0
  return store.settings.ShowLevel.includes(rating)
}

export function isBlurred(rating: number): boolean {
  const level = store.settings.BlurLevel
  // -1 = None: 不模糊任何等级
  return !store.settings.SafeBrowsingMode && level >= 0 && rating >= level
}

// 主界面中已点击"显示"的图片 (按 路径+文件名 区分), 查看器会沿用该状态
const revealedFiles = ref(new Set<string>())

function revealKey(file: { path: string; name: string }): string {
  return `${file.path}\u0000${file.name}`
}

export function isFileRevealed(file: { path: string; name: string }): boolean {
  return revealedFiles.value.has(revealKey(file))
}

export function revealFile(file: { path: string; name: string }): void {
  revealedFiles.value.add(revealKey(file))
  revealedFiles.value = new Set(revealedFiles.value)
}

export function concealFile(file: { path: string; name: string }): void {
  revealedFiles.value.delete(revealKey(file))
  revealedFiles.value = new Set(revealedFiles.value)
}

export function resetRevealedFiles(): void {
  revealedFiles.value = new Set()
}

export const visibleFiles = computed<SearchFile[]>(() => {
  const source: SearchFile[] = store.inSearch
    ? store.searchFiles
    : store.files.map((f) => ({
        name: f.name,
        sha256: f.sha256,
        rating: f.rating,
        file_size: f.file_size,
        add_time: f.add_time,
        path: f.path,
      }))
  // 独立查看页 (新标签页) 不受分级过滤影响
  if (store.standalone) return source
  return source.filter((f) => ratingAllowed(f.rating))
})

export const visibleFolders = computed<FolderEntry[]>(() =>
  store.inSearch ? [] : store.folders,
)

// ---------------------------------------------------------------------- #
// 选择状态
// ---------------------------------------------------------------------- #

export function fileSelectionKey(file: { path: string; name: string }): string {
  return `file\u0000${file.path}\u0000${file.name}`
}

export function folderSelectionKey(folder: { path: string; name: string }): string {
  return `folder\u0000${folder.path}\u0000${folder.name}`
}

export function isFileSelected(file: { path: string; name: string }): boolean {
  return store.selected.has(fileSelectionKey(file))
}

export function isFolderSelected(folder: { path: string; name: string }): boolean {
  return store.selected.has(folderSelectionKey(folder))
}

function targetSelectionKey(target: ContextTarget): string {
  return target.kind === 'file'
    ? fileSelectionKey(target)
    : folderSelectionKey(target)
}

export function enterSelectionMode(target?: ContextTarget): void {
  store.selected = target ? new Set([targetSelectionKey(target)]) : new Set()
  store.selecting = true
}

export function exitSelectionMode(): void {
  store.selecting = false
  store.selected = new Set()
}

function toggleSelectionKey(key: string): void {
  const next = new Set(store.selected)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  store.selected = next
  store.selecting = true
}

export function toggleFileSelection(file: { path: string; name: string }): void {
  toggleSelectionKey(fileSelectionKey(file))
}

export function toggleFolderSelection(folder: { path: string; name: string }): void {
  toggleSelectionKey(folderSelectionKey(folder))
}

/** 框选: 直接用给定 key 集合替换当前选择。 */
export function setSelection(keys: Iterable<string>): void {
  store.selected = new Set(keys)
}

export function clearSelection(): void {
  store.selected = new Set()
}

export const selectedFileEntries = computed<SearchFile[]>(() =>
  visibleFiles.value.filter((file) => store.selected.has(fileSelectionKey(file))),
)

export const selectedFolderEntries = computed<FolderEntry[]>(() =>
  visibleFolders.value.filter((folder) =>
    store.selected.has(folderSelectionKey(folder))),
)

export const selectedTargets = computed<ContextTarget[]>(() => [
  ...selectedFolderEntries.value.map((folder) => ({
    kind: 'folder' as const,
    name: folder.name,
    path: folder.path,
  })),
  ...selectedFileEntries.value.map((file) => ({
    kind: 'file' as const,
    name: file.name,
    path: file.path,
    sha256: file.sha256,
  })),
])

export const selectionCount = computed<number>(
  () => selectedFolderEntries.value.length + selectedFileEntries.value.length,
)

/** 原地更新列表中已加载文件的字段。
 *
 * 元数据修改只影响分级/大小等展示字段, 不应重新读取整个目录:
 * 重读会把已加载的后续页全部丢弃, 滚动位置跳回顶部, 并重新请求全部缩略图。
 */
export function patchListingFile(
  file: { path: string; name: string },
  patch: Partial<Pick<FileEntry, 'rating' | 'file_size'>>,
): void {
  for (const entry of store.files) {
    if (entry.path === file.path && entry.name === file.name) Object.assign(entry, patch)
  }
  for (const entry of store.searchFiles) {
    if (entry.path === file.path && entry.name === file.name) Object.assign(entry, patch)
  }
}

export const currentViewerFile = computed<SearchFile | null>(
  () => visibleFiles.value[store.viewerIndex] ?? null,
)

export function gridQuantity(): number {
  const cell = Math.max(64, store.settings.GridCellSize)
  const columns = Math.max(1, Math.floor(window.innerWidth / cell))
  const rows = Math.max(1, Math.floor((window.innerHeight * 0.9) / cell))
  return Math.max(10, columns * rows)
}

export function imagePathOf(file: { path: string; name: string }): string {
  return file.path === '/' ? `/${file.name}` : `${file.path}/${file.name}`
}

// ---------------------------------------------------------------------- #
// 消息 / 确认 / 输入
// ---------------------------------------------------------------------- #

export function toast(text: string, kind: ToastItem['kind'] = 'info'): void {
  const id = ++toastSeq
  store.toasts.push({ id, text, kind })
  window.setTimeout(() => {
    const index = store.toasts.findIndex((t) => t.id === id)
    if (index >= 0) store.toasts.splice(index, 1)
  }, 4200)
}

export interface ErrorPathContext {
  /** 源目录逻辑路径 (移动时用于区分源/目标只读) */
  source?: string | string[]
  /** 目标目录逻辑路径 */
  target?: string
  /** 动作名, 如 "移动" (缺省从 toast 前缀推断) */
  action?: string
}

/** 后端逻辑路径 (/gallery/xxx) -> 前端展示路径 (/xxx) */
function displayLogicalPath(path: string): string {
  let value = (path || '').trim()
  if (value === '/gallery') return '/'
  if (value.startsWith('/gallery/')) value = value.slice('/gallery'.length)
  return value.replace(/\/+$/, '') || '/'
}

/** 把后端英文错误中的只读拒绝转为中文; 其他错误原样返回。 */
export function localizeError(message: string | undefined | null,
                              action = '写入',
                              paths: ErrorPathContext = {}): string {
  const text = (message || '').trim()
  // 移动操作的专属错误
  const identical = text.match(
    /^Source and target directories are identical:\s*(.+)$/i)
  if (identical) {
    return `源文件夹（${displayLogicalPath(identical[1])}）与目标文件夹相同`
  }
  const subtree = text.match(
    /^Cannot move a folder into its own subtree:\s*(.+)$/i)
  if (subtree) {
    return `不能将文件夹（${displayLogicalPath(subtree[1])}）移动到其自身或其子目录`
  }
  const programLevel = /Program-level read-only/i.test(text)
  if (!programLevel && !/read-only/i.test(text)) return text

  const matched = text.match(/(?:write rejected|rejected):\s*(.+)$/i)
  const path = matched ? displayLogicalPath(matched[1]) : ''
  if (programLevel) {
    return `程序处于只读模式，无法${action}${path ? `（${path}）` : ''}`
  }

  // 错误路径与源目录一致时是源文件夹只读, 否则按目标文件夹处理
  const sources = Array.isArray(paths.source)
    ? paths.source
    : paths.source ? [paths.source] : []
  const fromSource = !!path && sources.some(
    (source) => displayLogicalPath(source) === path)
  const side = fromSource ? '源文件夹' : '目标文件夹'
  return `${side}${path ? `（${path}）` : ''}为只读，无法${action}`
}

export function toastError(err: unknown, prefix = '',
                           paths: ErrorPathContext = {}): void {
  let message = String(err)
  if (err instanceof ApiError) {
    if (err.code === 40301) {
      const action = paths.action
        || prefix.replace(/失败.*$/, '')
        || '写入'
      message = localizeError(err.message, action, paths)
    } else {
      message = err.message
    }
  }
  toast(prefix ? `${prefix}: ${message}` : message, 'error')
}

/** 复制文本到剪贴板 (带结果提示); 空文本给出提示而不写入剪贴板。 */
export async function copyTextToClipboard(text: string,
                                          label: string): Promise<void> {
  if (!text) {
    toast(`${label}为空`, 'info')
    return
  }
  try {
    await navigator.clipboard.writeText(text)
    toast(`已复制${label}`, 'success')
  } catch {
    const area = document.createElement('textarea')
    area.value = text
    document.body.appendChild(area)
    area.select()
    document.execCommand('copy')
    area.remove()
    toast(`已复制${label}`, 'success')
  }
}

export function askConfirm(title: string, message: string,
                           options: { danger?: boolean } = {}): Promise<boolean> {
  store.confirm = { open: true, title, message,
                    danger: Boolean(options.danger) }
  return new Promise((resolve) => {
    pendingConfirm = resolve
  })
}

export function resolveConfirm(value: boolean): void {
  store.confirm.open = false
  pendingConfirm?.(value)
  pendingConfirm = null
}

export function askText(title: string, label: string, value = ''): Promise<string | null> {
  store.prompt = { open: true, title, label, value }
  return new Promise((resolve) => {
    pendingPrompt = resolve
  })
}

export function resolvePrompt(value: string | null): void {
  store.prompt.open = false
  pendingPrompt?.(value)
  pendingPrompt = null
}

export function askChoice(
  title: string,
  message: string,
  options: Array<{ label: string; value: string }>,
): Promise<string | null> {
  store.choice = { open: true, title, message, options }
  return new Promise((resolve) => {
    pendingChoice = resolve
  })
}

export function resolveChoice(value: string | null): void {
  store.choice.open = false
  pendingChoice?.(value)
  pendingChoice = null
}

// ---------------------------------------------------------------------- #
// 初始化
// ---------------------------------------------------------------------- #

export async function init(): Promise<void> {
  try {
    const status = await api.status()
    store.readOnly = status.read_only
    store.programVersion = status.version || ''
    store.dbVersion = status.database_version || 0
    const { settings } = await api.getSettings()
    store.settings = { ...DEFAULT_SETTINGS, ...settings }
  } catch (err) {
    toastError(err, '初始化失败')
  }
  await loadContents('/', false)
  store.ready = true
}

export async function loadSettings(): Promise<void> {
  const { settings } = await api.getSettings()
  store.settings = { ...DEFAULT_SETTINGS, ...settings }
  syncScanner()
}

// 设置同步: 本地立即生效, 1 秒内合并多次修改后再写回后端,
// 避免快速调整时频繁触发配置文件写入 (写失败概率也随之降低)
let pendingSettings: Partial<Settings> = {}
let settingsTimer: number | undefined
let settingsInFlight = false

function scheduleSettingsPush(): void {
  if (settingsTimer) window.clearTimeout(settingsTimer)
  settingsTimer = window.setTimeout(() => {
    void pushSettings()
  }, 1000)
}

async function pushSettings(): Promise<void> {
  settingsTimer = undefined
  if (settingsInFlight || !Object.keys(pendingSettings).length) return
  const change = pendingSettings
  pendingSettings = {}
  settingsInFlight = true
  try {
    const { settings } = await api.updateSettings(change)
    store.settings = { ...DEFAULT_SETTINGS, ...settings }
    syncScanner()
    toast('设置已更新', 'success')
  } catch (err) {
    toastError(err, '保存设置失败')
    await loadSettings()
  } finally {
    settingsInFlight = false
    if (Object.keys(pendingSettings).length) scheduleSettingsPush()
  }
}

// ---------------------------------------------------------------------- #
// 浏览器 SSE: 首次连接/重连成功时接收资源版本, 断开后每秒重连
// ---------------------------------------------------------------------- #

function scheduleClientReconnect(): void {
  if (!clientEventsEnabled || clientReconnectTimer !== undefined) return
  clientReconnectTimer = window.setTimeout(() => {
    clientReconnectTimer = undefined
    if (clientEventsEnabled) connectClientEvents()
  }, 1000)
}

function handleClientResource(event: MessageEvent): void {
  try {
    const data = JSON.parse(event.data)
    const version = typeof data.frontend_version === 'string'
      ? data.frontend_version : ''
    if (!loadedFrontendVersion) {
      loadedFrontendVersion = version
      return
    }
    if (version && version !== loadedFrontendVersion) {
      loadedFrontendVersion = version
      window.location.reload()
    }
  } catch {
    // 忽略异常事件数据
  }
}

function connectClientEvents(): void {
  if (!clientEventsEnabled || clientEvents !== null) return
  const source = new EventSource('/api/v1/client/events')
  clientEvents = source
  source.onopen = () => {
    const reconnected = store.connectionLost
    store.connectionLost = false
    clientEverConnected = true
    if (reconnected) {
      store.connectionRestored = true
      if (connectionRestoreTimer !== undefined) {
        window.clearTimeout(connectionRestoreTimer)
      }
      connectionRestoreTimer = window.setTimeout(() => {
        store.connectionRestored = false
        connectionRestoreTimer = undefined
      }, 4000)
    }
  }
  source.addEventListener('resource', (event) => {
    handleClientResource(event as MessageEvent)
  })
  source.onerror = () => {
    if (clientEvents === source) {
      source.close()
      clientEvents = null
    }
    if (!clientEventsEnabled) return
    if (clientEverConnected) store.connectionLost = true
    scheduleClientReconnect()
  }
}

export function startClientEvents(): void {
  if (clientEventsEnabled) return
  clientEventsEnabled = true
  if (clientEvents !== null || clientReconnectTimer !== undefined) return
  connectClientEvents()
}

export function stopClientEvents(): void {
  clientEventsEnabled = false
  if (clientReconnectTimer !== undefined) {
    window.clearTimeout(clientReconnectTimer)
    clientReconnectTimer = undefined
  }
  if (connectionRestoreTimer !== undefined) {
    window.clearTimeout(connectionRestoreTimer)
    connectionRestoreTimer = undefined
  }
  if (clientEvents !== null) {
    clientEvents.close()
    clientEvents = null
  }
  store.connectionLost = false
  store.connectionRestored = false
}

export function applySettings(change: Partial<Settings>): void {
  store.settings = { ...store.settings, ...change }
  pendingSettings = { ...pendingSettings, ...change }
  if ('AutoRefresh' in change) syncScanner()
  scheduleSettingsPush()
  // 排序/分组参数随目录请求发送, 修改后立即重读当前目录
  if (('SortBy' in change || 'SortOrder' in change
       || 'FoldersFirst' in change) && !store.inSearch) {
    void loadContents(store.path, false)
  }
}

// ---------------------------------------------------------------------- #
// 目录浏览
// ---------------------------------------------------------------------- #

function buildBreadcrumbs(path: string): Array<{ name: string; path: string }> {
  const crumbs = [{ name: '根', path: '/' }]
  if (path && path !== '/') {
    let current = ''
    for (const part of path.split('/').filter(Boolean)) {
      current += `/${part}`
      crumbs.push({ name: part, path: current })
    }
  }
  return crumbs
}

// 目录读取序号: 新请求覆盖旧请求, 过期响应 (含进行中的附加加载) 直接丢弃
let loadSeq = 0

export async function loadContents(path: string, append = false): Promise<void> {
  if (append) {
    if (store.loading || store.loadingMore || !store.hasMore) return
    store.loadingMore = true
  } else {
    // 完整读取优先于进行中的附加加载, 后者的结果会被序号检查丢弃
    store.loading = true
    store.loadingMore = false
  }
  const seq = append ? loadSeq : ++loadSeq
  try {
    const data = await api.contents(path, gridQuantity(), {
      cursor: append ? store.cursor : '',
      sortBy: store.settings.SortBy,
      sortOrder: store.settings.SortOrder,
      foldersFirst: store.settings.FoldersFirst,
    })
    if (seq !== loadSeq) return
    if (!append) {
      store.folders = data.folders
      store.files = data.files
      store.path = path
      store.currentUuid = data.uuid
      store.currentName = path === '/' ? '根' : path.split('/').filter(Boolean).pop() ?? '根'
      store.breadcrumbs = buildBreadcrumbs(path)
    } else {
      store.folders.push(...data.folders)
      store.files.push(...data.files)
    }
    store.cursor = data.current_cursor
    store.hasMore = (data.folders.length + data.files.length) > 0 &&
      Boolean(data.current_cursor)
    if (!append) syncScanner()
  } catch (err) {
    if (seq === loadSeq) toastError(err, '读取目录失败')
  } finally {
    if (seq === loadSeq) {
      store.loading = false
      store.loadingMore = false
    }
  }
}

export async function navigate(path: string): Promise<void> {
  store.inSearch = false
  store.searchFiles = []
  store.path = path
  await loadContents(path, false)
}

export function goUp(): void {
  if (store.inSearch) {
    exitSearch()
    return
  }
  if (store.path === '/') return
  const parts = store.path.split('/').filter(Boolean)
  parts.pop()
  void navigate(parts.length ? `/${parts.join('/')}` : '/')
}

export async function refresh(): Promise<void> {
  if (store.inSearch) {
    await rerunSearch()
  } else {
    await loadContents(store.path, false)
  }
}

export async function loadMore(): Promise<void> {
  if (store.inSearch) {
    if (!store.searchHasMore || store.loadingMore) return
    store.loadingMore = true
    try {
      await fetchSearchPage(true)
    } finally {
      store.loadingMore = false
    }
    return
  }
  await loadContents(store.path, true)
}

// ---------------------------------------------------------------------- #
// 实时刷新 (SSE)
// ---------------------------------------------------------------------- #

export function stopScanner(): void {
  if (scanner) {
    scanner.close()
    scanner = null
  }
  if (refreshTimer) {
    window.clearTimeout(refreshTimer)
    refreshTimer = undefined
  }
}

export function syncScanner(): void {
  stopScanner()
  if (store.inSearch || !store.settings.AutoRefresh || !store.currentUuid) return
  const params = new URLSearchParams({
    name: store.currentName,
    uuid: store.currentUuid,
  })
  try {
    scanner = new EventSource(`/api/v1/directories/scan?${params}`)
  } catch {
    return
  }
  scanner.addEventListener('change', () => {
    if (refreshTimer) window.clearTimeout(refreshTimer)
    refreshTimer = window.setTimeout(() => {
      if (!store.inSearch && !store.viewerOpen) void loadContents(store.path, false)
    }, 500)
  })
}

// ---------------------------------------------------------------------- #
// 搜索
// ---------------------------------------------------------------------- #

/** 读取 start 处（双引号）开始的一个引号字符串; 支持 \" 转义。 */
function readQuoted(text: string, start: number): { value: string; end: number } | null {
  let value = ''
  for (let i = start + 1; i < text.length; i++) {
    const ch = text[i]
    if (ch === '\\' && i + 1 < text.length) {
      value += text[++i]
      continue
    }
    if (ch === '"') return { value, end: i + 1 }
    value += ch
  }
  return null
}

/**
 * 解析简单搜索文本。
 *
 * `$p:` 后跟一个或多个双引号包裹的目录模式（空格必须写在引号内）：
 *   $p:"/123"          根目录下 123 目录（不含子目录）
 *   $p:"*\/123"        任意目录下 123 目录（不含子目录）
 *   $p:"/123/*"        根目录下 123 目录（含子目录）
 *   $p:"/123" "*\/test" 多个目录模式取 OR
 * 未加引号的 `$p:/123` 仍按旧写法兼容。其余词条作为内容搜索。
 */
function parseBasicText(text: string): { content: string[]; paths: string[] } {
  const content: string[] = []
  const paths: string[] = []
  let i = 0
  const skipSpace = (from: number): number => {
    while (from < text.length && /\s/.test(text[from])) from++
    return from
  }
  while (i < text.length) {
    i = skipSpace(i)
    if (i >= text.length) break
    if (text.startsWith('$p:', i)) {
      const first = readQuoted(text, i + 3)
      if (first) {
        if (first.value.trim()) paths.push(first.value.trim())
        i = first.end
        // $p: 后可连续跟多个引号路径
        for (;;) {
          const j = skipSpace(i)
          if (text[j] !== '"') break
          const next = readQuoted(text, j)
          if (!next) break
          if (next.value.trim()) paths.push(next.value.trim())
          i = next.end
        }
        continue
      }
      // 兼容旧写法 $p:/123
      let j = i + 3
      while (j < text.length && !/\s/.test(text[j])) j++
      const value = text.slice(i + 3, j)
      if (value) paths.push(value)
      i = j
      continue
    }
    let j = i
    while (j < text.length && !/\s/.test(text[j])) j++
    content.push(text.slice(i, j))
    i = j
  }
  return { content, paths }
}

export function exitSearch(): void {
  store.inSearch = false
  store.searchFiles = []
  store.searchSummary = ''
  lastSearch = null
  syncScanner()
}

async function fetchSearchPage(append: boolean): Promise<void> {
  if (!lastSearch) return
  const cursor = append ? store.searchCursor : ''
  const data = lastSearch.kind === 'basic'
    ? await api.searchBasic(lastSearch.content, lastSearch.paths, gridQuantity(), cursor)
    : await api.searchAdvanced(lastSearch.query, gridQuantity(), cursor)
  if (append) store.searchFiles.push(...data.files)
  else store.searchFiles = data.files
  store.searchCursor = data.current_cursor
  store.searchHasMore = data.files.length > 0
}

export async function runBasicSearch(text: string): Promise<void> {
  const parsed = parseBasicText(text)
  lastBasicText = text
  if (!parsed.content.length && !parsed.paths.length) {
    exitSearch()
    return
  }
  store.loading = true
  try {
    lastSearch = { kind: 'basic', content: parsed.content, paths: parsed.paths }
    await fetchSearchPage(false)
    store.inSearch = true
    store.searchSummary = text
    stopScanner()
  } catch (err) {
    toastError(err, '搜索失败')
  } finally {
    store.loading = false
  }
}

export async function runAdvancedSearch(query: AdvancedQuery): Promise<void> {
  store.loading = true
  try {
    lastSearch = { kind: 'advanced', query }
    await fetchSearchPage(false)
    store.inSearch = true
    store.searchSummary = '高级搜索'
    store.searchPanelOpen = false
    stopScanner()
  } catch (err) {
    toastError(err, '搜索失败')
  } finally {
    store.loading = false
  }
}

export async function rerunSearch(): Promise<void> {
  if (!lastSearch) return
  store.loading = true
  try {
    await fetchSearchPage(false)
  } catch (err) {
    toastError(err, '搜索失败')
  } finally {
    store.loading = false
  }
}

export function repeatBasicSearch(): void {
  if (lastBasicText) void runBasicSearch(lastBasicText)
}

// ---------------------------------------------------------------------- #
// 图片查看器
// ---------------------------------------------------------------------- #

export async function openViewer(file: SearchFile): Promise<void> {
  const index = visibleFiles.value.findIndex(
    (f) => f.name === file.name && f.path === file.path && f.sha256 === file.sha256,
  )
  resetRapidNav()
  store.viewerIndex = Math.max(0, index)
  store.viewerOpen = true
  await loadViewerDetails()
}

/**
 * 读取当前查看图片的元数据/模型。
 *
 * keepCurrent 用于同一张图片的刷新 (保存修改、重新读取元数据):
 * 保留旧内容直到新结果返回, 避免信息栏闪空。
 */
export async function loadViewerDetails(keepCurrent = false): Promise<void> {
  const file = currentViewerFile.value
  if (!file) return
  if (!keepCurrent) {
    store.viewerLoading = true
    store.metadata = null
    store.models = null
  }
  const path = imagePathOf(file)
  try {
    const [metadata, models] = await Promise.all([
      api.metadata(path),
      api.models(path),
    ])
    // 快速连续切换时, 丢弃已经过期的响应
    const latest = currentViewerFile.value
    if (!latest || imagePathOf(latest) !== path) return
    store.metadata = metadata
    store.models = models
  } catch (err) {
    toastError(err, '读取图片信息失败')
  } finally {
    const latest = currentViewerFile.value
    if (latest && imagePathOf(latest) === path) store.viewerLoading = false
  }
}

// 连续快速切换图片时暂时放大步进 (10 张), 停止后自动恢复为 1
const RAPID_NAV_INTERVAL = 300      // 两次操作间隔小于该值视为连续快速
const RAPID_NAV_RESET = 450         // 停止后恢复单步的时间
const RAPID_NAV_STEP = 10
let navLastAt = 0
let navDirection = 0
let navRapid = false
let navResetTimer: number | undefined

function resetRapidNav(): void {
  navRapid = false
  navLastAt = 0
  navDirection = 0
  if (navResetTimer) {
    window.clearTimeout(navResetTimer)
    navResetTimer = undefined
  }
}

export async function viewerStep(delta: number): Promise<void> {
  const count = visibleFiles.value.length
  if (!count) return
  const now = performance.now()
  // 反向切换不累计加速; 与上次方向相同且间隔足够短时进入快速模式
  if (now - navLastAt <= RAPID_NAV_INTERVAL && delta === navDirection) {
    navRapid = true
  } else {
    navRapid = false
  }
  navLastAt = now
  navDirection = delta
  if (navResetTimer) window.clearTimeout(navResetTimer)
  navResetTimer = window.setTimeout(resetRapidNav, RAPID_NAV_RESET)
  const step = navRapid ? RAPID_NAV_STEP : 1
  store.viewerIndex = (store.viewerIndex + delta * step + count) % count
  await loadViewerDetails()
}

export function closeViewer(): void {
  resetRapidNav()
  store.viewerOpen = false
  store.metadata = null
  store.models = null
  if (store.standalone) {
    // 独立查看页: 直接关闭标签页, 浏览器阻止关闭时返回主页
    window.close()
    window.setTimeout(() => {
      window.location.href = '/'
    }, 200)
    return
  }
  if (store.settings.AutoRefresh && !store.inSearch) syncScanner()
}

export function openInNewTab(file: { path: string; name: string }): void {
  const target = `/view?image=${encodeURIComponent(imagePathOf(file))}`
  window.open(target, '_blank', 'noopener')
}

export const editTarget = computed<SearchFile | null>(
  () => store.editFile ?? currentViewerFile.value,
)

export function openEditor(file?: SearchFile | null): void {
  const target = file ?? currentViewerFile.value
  if (!target) return
  store.editFile = target
  store.editOpen = true
}

export function closeEditor(): void {
  store.editOpen = false
  store.editFile = null
}

export async function afterMetadataSaved(
  file: { path: string; name: string },
  change: Record<string, unknown>,
): Promise<void> {
  // 分级只影响本地的过滤/模糊展示, 原地更新即可;
  // 不重读目录、不刷新缩略图, 避免已滚动的位置被重置。
  if (typeof change.rating === 'number') {
    patchListingFile(file, { rating: change.rating })
  }
  if (store.viewerOpen) await loadViewerDetails(true)
}

type ReparseMode = 'incremental' | 'overwrite'

/** 选择元数据更新方式; 覆盖更新需要二次确认。取消返回 null。 */
async function chooseReparseMode(): Promise<ReparseMode | null> {
  const mode = await askChoice(
    '重新读取元数据',
    '请选择更新方式：\n'
    + '增量更新：仅补全缺失字段，追加缺失模型\n'
    + '覆盖更新：覆盖现有元数据与模型',
    [
      { label: '增量更新',value: 'incremental' },
      { label: '覆盖更新', value: 'overwrite' },
    ],
  )
  if (!mode) return null
  if (mode === 'overwrite') {
    const ok = await askConfirm(
      '警告：覆盖更新',
      '覆盖更新会替换数据库中现有的提示词、生成参数与模型信息，'
      + '且无法撤销。确定继续吗？',
      { danger: true },
    )
    if (!ok) return null
  }
  return mode as ReparseMode
}

export async function reparseMetadata(file: { path: string; name: string }): Promise<void> {
  const mode = await chooseReparseMode()
  if (!mode) return
  try {
    const result = await api.reparseMetadata(imagePathOf(file), mode)
    // 重新读取会刷新分辨率/文件大小: 只更新列表中对应条目, 不重读整个目录
    try {
      const meta = await api.metadata(imagePathOf(file))
      patchListingFile(file, { rating: meta.rating, file_size: meta.file_size })
    } catch {
      // 读取失败时列表保留原值; 查看器仍会展示最新解析结果
    }
    if (result.has_metadata) {
      toast('元数据已重新读取', 'success')
    } else {
      // 无生成参数时分辨率/文件大小仍会被刷新
      toast('未找到生成元数据，已刷新分辨率与文件大小', 'info')
    }
    if (store.viewerOpen) await loadViewerDetails(true)
  } catch (err) {
    toastError(err, '重新读取元数据失败')
  }
}

export async function reparseFolderMetadata(
  folder: ContextTarget,
): Promise<void> {
  if (folder.kind !== 'folder') return
  const folderPath = folder.path === '/'
    ? `/${folder.name}` : `${folder.path}/${folder.name}`
  const scope = await askChoice(
    '重新读取元数据',
    '请选择要更新的范围：',
    [
      { label: '仅当前文件夹', value: 'current' },
      { label: '包含子目录', value: 'recursive' },
    ],
  )
  if (!scope) return
  const recursive = scope === 'recursive'
  const mode = await chooseReparseMode()
  if (!mode) return
  toast('正在重新读取元数据…')
  try {
    const result = await api.reparseFolderMetadata(folderPath, recursive, mode)
    if (result.failed) {
      toast(`已重新读取 ${result.updated} 个文件，${result.failed} 个失败`,
            'info')
    } else {
      toast(`已重新读取 ${result.updated} 个文件的元数据`, 'success')
    }
  } catch (err) {
    toastError(err, '重新读取元数据失败')
  } finally {
    // 文件夹内文件大小可能变化, 但当前目录列表无需重读:
    // 重读会丢弃已加载的后续页并重置滚动位置。
    if (store.viewerOpen) await loadViewerDetails(true)
  }
}

// ---------------------------------------------------------------------- #
// 选择状态下的批量操作
// ---------------------------------------------------------------------- #

/** 逐个重新读取所选文件的元数据 (选择状态保留)。 */
export async function reparseSelectedMetadata(): Promise<void> {
  const files = selectedFileEntries.value
  if (!files.length) return
  const mode = await chooseReparseMode()
  if (!mode) return
  toast(`正在重新读取 ${files.length} 个文件的元数据…`)
  let updated = 0
  let failed = 0
  for (const file of files) {
    try {
      await api.reparseMetadata(imagePathOf(file), mode)
      updated += 1
    } catch {
      failed += 1
    }
  }
  if (failed) {
    toast(`已重新读取 ${updated} 个文件，${failed} 个失败`, 'info')
  } else {
    toast(`已重新读取 ${updated} 个文件的元数据`, 'success')
  }
  if (store.viewerOpen) await loadViewerDetails(true)
}

/** 为所选文件的去重 SHA256 提交缩略图重新生成。 */
export async function regenerateSelectedThumbnails(): Promise<void> {
  const shas = [...new Set(selectedFileEntries.value
    .map((file) => file.sha256)
    .filter(Boolean))]
  if (!shas.length) {
    toast('所选项目中没有可重新生成缩略图的文件', 'info')
    return
  }
  let submitted = 0
  for (const sha of shas) {
    try {
      const result = await api.regenerateThumbnail(sha)
      if (result.submitted) submitted += 1
    } catch {
      // 单个文件失败不影响其余文件
    }
  }
  window.setTimeout(() => {
    store.viewerBust = Date.now()
  }, 800)
  toast(`已提交 ${submitted} 张缩略图重新生成`, 'info')
}

export function openBulkEditor(): void {
  if (!selectedFileEntries.value.length) {
    toast('请先选择图片', 'info')
    return
  }
  store.bulkEditOpen = true
}

export function closeBulkEditor(): void {
  store.bulkEditOpen = false
}

/** 统一修改所选文件的工具与分级; 返回是否成功提交。 */
export async function applyBulkEdit(
  change: { tool?: string; rating?: number },
): Promise<boolean> {
  const files = selectedFileEntries.value
  if (!files.length) return false
  if (change.tool === undefined && change.rating === undefined) {
    toast('没有需要修改的内容', 'info')
    return false
  }
  try {
    const result = await api.bulkUpdateMetadata(
      files.map((file) => ({ name: file.name, path: file.path })), change)
    if (typeof change.rating === 'number') {
      for (const file of files) {
        patchListingFile(file, { rating: change.rating })
      }
    }
    if (result.failed) {
      toast(`已修改 ${result.updated} 个文件，${result.failed} 个失败`, 'info')
    } else {
      toast(`已修改 ${result.updated} 个文件`, 'success')
    }
    store.bulkEditOpen = false
    if (store.viewerOpen) await loadViewerDetails(true)
    return true
  } catch (err) {
    toastError(err, '修改失败')
    return false
  }
}

// ---------------------------------------------------------------------- #
// 独立查看页 (/view?image=...): 新标签页直接展示图片查看界面
// ---------------------------------------------------------------------- #

export async function initStandalone(imagePath: string): Promise<void> {
  store.standalone = true
  const slash = imagePath.lastIndexOf('/')
  const parent = slash > 0 ? imagePath.slice(0, slash) : '/'
  const name = imagePath.slice(slash + 1)
  try {
    const { settings } = await api.getSettings()
    store.settings = { ...DEFAULT_SETTINGS, ...settings }
    const data = await api.contents(parent, 500, {
      sortBy: store.settings.SortBy,
      sortOrder: store.settings.SortOrder,
      foldersFirst: store.settings.FoldersFirst,
    })
    store.path = parent
    store.currentUuid = data.uuid
    store.currentName = parent === '/' ? '根'
      : parent.split('/').filter(Boolean).pop() ?? '根'
    store.breadcrumbs = buildBreadcrumbs(parent)
    store.folders = []
    store.files = data.files
    store.inSearch = false
    let index = data.files.findIndex((f) => f.name === name)
    if (index < 0) {
      // 目标不在首批结果中: 仅展示该图片
      store.files = [{
        name, sha256: '', rating: 0, file_size: 0, add_time: 0, path: parent,
      }]
      index = 0
    }
    store.viewerIndex = index
    store.viewerOpen = true
    store.ready = true
    await loadViewerDetails()
  } catch (err) {
    toastError(err, '打开图片失败')
  }
}

// ---------------------------------------------------------------------- #
// 文件操作
// ---------------------------------------------------------------------- #

export function openContext(event: MouseEvent, target: ContextTarget): void {
  event.preventDefault()
  store.context = {
    open: true,
    x: Math.max(8, Math.min(event.clientX, window.innerWidth - 280)),
    y: Math.max(8, Math.min(event.clientY, window.innerHeight - 320)),
    target,
  }
}

export function openBackgroundContext(event: MouseEvent): void {
  event.preventDefault()
  store.context = {
    open: true,
    x: Math.max(8, Math.min(event.clientX, window.innerWidth - 280)),
    y: Math.max(8, Math.min(event.clientY, window.innerHeight - 320)),
    target: null,
  }
}

export function closeContext(): void {
  store.context.open = false
}

export async function deleteTargets(targets: ContextTarget[]): Promise<void> {
  if (!targets.length) return
  const ok = await askConfirm(
    '删除确认',
    `确定删除 ${targets.length} 个项目吗？文件夹将连同其中全部内容一并删除，此操作不可撤销。`,
    { danger: true },
  )
  if (!ok) return
  try {
    const { results } = await api.deleteEntries(
      targets.map((t) => ({ type: t.kind, name: t.name, path: t.path })),
    )
    const failed = results.filter((r) => !r.ok)
    if (failed.length) {
      toast(`${failed.length} 个项目删除失败：${localizeError(
        failed[0].error, '删除', { target: failed[0].path })}`, 'error')
    } else {
      toast(`已删除 ${results.length} 个项目`, 'success')
    }
    await refresh()
    exitSelectionMode()
  } catch (err) {
    toastError(err, '删除失败', { target: targets[0]?.path })
  }
}

export async function renameTarget(target: ContextTarget): Promise<void> {
  const value = await askText(
    '重命名',
    target.kind === 'folder' ? '文件夹名称' : '文件名称',
    target.name,
  )
  if (!value || value === target.name) return
  try {
    await api.rename(target.kind, target.name, target.path, value)
    toast('重命名成功', 'success')
    await refresh()
  } catch (err) {
    toastError(err, '重命名失败', { target: target.path })
  }
}

export async function createFolderHere(): Promise<void> {
  const name = await askText('新建文件夹', '文件夹名称', '')
  if (!name) return
  try {
    await api.createFolder(store.path, name)
    toast('文件夹已创建', 'success')
    await refresh()
  } catch (err) {
    toastError(err, '创建文件夹失败', { target: store.path, action: '新建文件夹' })
  }
}

export function openMoveDialog(targets: ContextTarget[],
                                mode: 'move' | 'copy' = 'move'): void {
  store.moveTargets = [...targets]
  store.moveMode = mode
  store.moveOpen = true
}

export async function moveTo(targetPath: string): Promise<void> {
  const items = store.moveTargets
  if (!items.length) return
  try {
    const { results } = await api.moveEntries(
      items.map((t) => ({
        type: t.kind,
        name: t.name,
        source_path: t.path,
        target_path: targetPath,
      })),
    )
    const failed = results.filter((r) => !r.ok)
    if (failed.length) {
      const item = items.find((t) => t.name === failed[0].name
        && t.path === failed[0].path) ?? items[0]
      toast(`移动失败：${localizeError(failed[0].error, '移动', {
        source: item?.path,
        target: targetPath,
      })}`, 'error')
    } else {
      toast(`已移动 ${results.length} 个项目`, 'success')
    }
    store.moveOpen = false
    await refresh()
    exitSelectionMode()
  } catch (err) {
    toastError(err, '移动失败', {
      source: items.map((item) => item.path),
      target: targetPath,
    })
  }
}

export async function copyTo(targetPath: string): Promise<void> {
  const items = store.moveTargets
  if (!items.length) return
  try {
    const { results } = await api.copyEntries(
      items.map((t) => ({
        type: t.kind,
        name: t.name,
        source_path: t.path,
        target_path: targetPath,
      })),
    )
    const failed = results.filter((r) => !r.ok)
    if (failed.length) {
      toast(`复制失败：${localizeError(failed[0].error, '复制', {
        target: targetPath,
      })}`, 'error')
    } else {
      toast(`已复制 ${results.length} 个项目`, 'success')
    }
    store.moveOpen = false
    await refresh()
    exitSelectionMode()
  } catch (err) {
    toastError(err, '复制失败', { target: targetPath })
  }
}

export async function downloadSingle(target: ContextTarget): Promise<void> {
  const url = api.downloadSingleUrl(target.name, target.path)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = target.name
  anchor.click()
}

export async function downloadTargets(
  files: ContextTarget[],
  folders: ContextTarget[],
): Promise<void> {
  if (!files.length && !folders.length) return
  if (!folders.length && files.length === 1) {
    await downloadSingle(files[0])
    return
  }
  try {
    toast('正在打包下载…')
    const blob = await api.downloadBatch({
      folders: folders.map((f) => ({ name: f.name, path: f.path })),
      files: files.map((f) => ({ name: f.name, path: f.path })),
    })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = 'genesis_images.zip'
    anchor.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 10000)
  } catch (err) {
    toastError(err, '下载失败')
  }
}

export async function regenerateThumbnail(file: { sha256: string }): Promise<void> {
  try {
    await api.regenerateThumbnail(file.sha256)
    window.setTimeout(() => {
      store.viewerBust = Date.now()
    }, 800)
    toast('已提交缩略图重新生成', 'info')
  } catch (err) {
    toastError(err, '重新生成失败')
  }
}
