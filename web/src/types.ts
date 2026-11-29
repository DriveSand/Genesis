export interface Settings {
  EnableThumbnail: boolean
  ThumbnailShortSideSize: number
  NewlyAddedImageLevel: number
  GridCellSize: number
  AutoRefresh: boolean
  ShowLevel: number[]
  SafeBrowsingMode: boolean
  SortBy: 'name' | 'add_time' | 'file_size'
  SortOrder: 'asc' | 'desc'
  FoldersFirst: boolean
  BlurLevel: number
  DatabaseIdleCheckpointMinutes: number
  // ---- 外部服务 / 代理 / 下载 ----
  CivitaiApiKey: string
  CivitaiSiteDomain: 'civitai.com' | 'civitai.red'
  ProxyEnabled: boolean
  ProxyType: 'http' | 'socks5'
  ProxyHost: string
  ProxyPort: number
  ProxyUsername: string
  ProxyPassword: string
  DownloadMaxConcurrent: number
  DownloadMaxConnections: number
  DownloadMaxRetries: number
  DownloadRetryInterval: number
  DownloadInterval: number
}

export interface CivitaiCollection {
  id: number
  name: string
  type: string
  nsfw: boolean
  itemCount: number | null
  cover: string | null
  description: string
}

export interface CivitaiItem {
  id: number | null
  name: string
  originalName?: string | null
  type: 'image' | 'video' | 'audio'
  mime: string
  width: number | null
  height: number | null
  nsfwLevel: number | string | null
  rating: number
}

export type CivitaiFilePolicy = 'skip' | 'overwrite' | 'rename'
export type CivitaiMetadataPolicy = 'overwrite' | 'keep' | 'merge'

export interface CivitaiDownloadResult {
  id: number | null
  name: string
  type: string
  status: 'success' | 'skipped' | 'failed'
  path: string | null
  error: string
}

export interface CivitaiDownloadJob {
  id: string
  status: 'running' | 'cancelling' | 'done' | 'cancelled' | 'error'
  collection_id: number
  collection_name: string
  target: string
  file_policy: CivitaiFilePolicy
  metadata_policy: CivitaiMetadataPolicy
  media_types: string[]
  ratings: number[]
  total: number
  completed: number
  skipped: number
  failed: number
  downloaded_bytes: number
  current: number
  results: CivitaiDownloadResult[]
  errors: CivitaiDownloadResult[]
  skipped_items: CivitaiDownloadResult[]
  error: string
  started_at: number
  finished_at: number | null
}

export interface ProxyTestStep {
  name: string
  ok: boolean
  message: string
  ms: number
}

export interface FolderEntry {
  name: string
  uuid: string
  created_time: number
  edit_time: number
  path: string
  scanned_path: boolean
}

export interface FileEntry {
  name: string
  sha256: string
  rating: number
  file_size: number
  add_time: number
  path: string
}

export interface ContentsResponse {
  folders: FolderEntry[]
  files: FileEntry[]
  current_cursor: string
  uuid: string
}

export interface ModelSimple {
  model_name: string
  version: string
  model_url: string
}

export interface ModelLora extends ModelSimple {
  weight: number
  type: number
}

export interface ModelsResponse {
  checkpoint: ModelSimple[]
  lora: ModelLora[]
  embedding: ModelSimple[]
  vae: ModelSimple[]
  upscale: ModelSimple[]
}

export interface ImageMetadata {
  positive_prompt: string
  negative_prompt: string
  seed: number
  steps: number
  cfg: number
  sampler: string
  scheduler: string
  tool: string
  rating: number
  note: string
  width: number
  height: number
  file_size: number
  file_name: string
  added_at: number
  sha256: string
  mime_type: string
}

export interface SearchFile {
  name: string
  sha256: string
  rating: number
  file_size: number
  add_time: number
  path: string
}

export interface SearchResponse {
  files: SearchFile[]
  current_cursor: string
}

export interface ModelRule {
  name: string
  ver: string
}

export interface IncludeExclude {
  include: string[]
  exclusion: string[]
}

export interface RangeRule {
  bigger_than: number
  smaller_than: number
}

export interface TimeRule {
  after: number
  before: number
}

export interface AdvancedQuery {
  path: IncludeExclude
  file_name: IncludeExclude
  file_type: string[]
  file_size: RangeRule[]
  width: RangeRule[]
  height: RangeRule[]
  sha256: string[]
  prompt: IncludeExclude
  neg_prompt: IncludeExclude
  ckpt: ModelRule[]
  lora: ModelRule[]
  embed: ModelRule[]
  tool: string[]
  seed: number[]
  sampler: string[]
  scheduler: string[]
  add_time: TimeRule[]
  rating: number[]
  note: string[]
}

export const RATING_NAMES = ['G', 'PG-13', 'R', 'X', 'XXX'] as const

// 目录内容排序 (文件夹始终排在文件之前)
export const SORT_FIELDS = [
  { value: 'name', label: '名称' },
  { value: 'add_time', label: '添加时间' },
  { value: 'file_size', label: '文件大小' },
] as const

export const SORT_ORDERS = [
  { value: 'asc', label: '正序' },
  { value: 'desc', label: '反序' },
] as const

// 开始模糊的等级: -1 表示不模糊任何等级 (None)
export const BLUR_LEVELS = [
  { value: -1, label: 'None' },
  { value: 1, label: 'PG-13' },
  { value: 2, label: 'R' },
  { value: 3, label: 'X' },
  { value: 4, label: 'XXX' },
] as const

export const RATING_COLORS = [
  '#0078d4', // G: 蓝
  '#c99a00', // PG-13: 黄
  '#d13438', // R: 红
  '#d13438', // X: 红
  '#d13438', // XXX: 红
] as const

// 统一后的最终记录名
export const SAMPLERS = [
  'Euler', 'Euler ancestral', 'DPMPP 2M', 'DPMPP 2M SDE', 'DDIM',
  'UniPC', 'LCM', 'DDPM', 'Heun', 'LMS', 'DPM Fast',
  'Euler CFG PP', 'Euler ancestral CFG PP', 'ER SDE',
]
export const SCHEDULERS = [
  'Simple', 'Karras', 'Normal', 'Exponential', 'SGM Uniform',
  'DDIM Uniform', 'Beta', 'KL Optimal', 'Linear Quadratic',
]
export const TOOLS = ['ComfyUI', 'A1111 WebUI', 'Civitai', 'InvokeAI', 'NovelAI', 'Fooocus', 'SD.Next']
export const FILE_TYPES = ['JPEG', 'PNG', 'WEBP', 'GIF', 'BMP', 'TIFF', 'MP4', 'WEBM']
export const MODEL_KINDS = ['Checkpoint', 'LoRA', 'LyCORIS', 'Embedding', 'VAE'] as const
