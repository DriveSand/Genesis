<script setup lang="ts">
import FolderPicker from './FolderPicker.vue'
import Icon from './Icon.vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api, formatBytes } from '../api'
import { refresh, store, toast, toastError } from '../store'
import {
  RATING_COLORS,
  RATING_NAMES,
  type CivitaiCollection,
  type CivitaiDownloadJob,
  type CivitaiFilePolicy,
  type CivitaiItem,
  type CivitaiMetadataPolicy,
} from '../types'

const STEP_LABELS = ['选择收藏集', '选择目录', '冲突处理', '媒体类型', '确认清单', '下载', '结果']

const step = ref(1)
const collections = ref<CivitaiCollection[]>([])
const loadingCollections = ref(false)
const collectionsError = ref('')
const selectedCollectionId = ref<number | null>(null)

const pickerCurrent = ref('/')
const pickerSelected = ref('')

const filePolicy = ref<CivitaiFilePolicy>('skip')
const metadataPolicy = ref<CivitaiMetadataPolicy>('merge')
const mediaTypes = ref<string[]>(['image', 'video', 'audio'])
const ratings = ref<number[]>([0, 1, 2, 3, 4])

const items = ref<CivitaiItem[]>([])
const manifestLoading = ref(false)
const manifestError = ref('')

const job = ref<CivitaiDownloadJob | null>(null)
const starting = ref(false)
let pollTimer: number | undefined

const hasApiKey = computed(() => Boolean(store.settings.CivitaiApiKey))
const selectedCollection = computed(() =>
  collections.value.find((item) => item.id === selectedCollectionId.value) ?? null)

const targetPath = computed(() => {
  if (!pickerSelected.value) return pickerCurrent.value
  return pickerCurrent.value === '/'
    ? `/${pickerSelected.value}`
    : `${pickerCurrent.value}/${pickerSelected.value}`
})

const canNext = computed(() => {
  if (step.value === 1) return selectedCollectionId.value !== null
  if (step.value === 4) {
    return mediaTypes.value.length > 0 && ratings.value.length > 0
  }
  return true
})

const jobRunning = computed(() => job.value !== null
  && (job.value.status === 'running' || job.value.status === 'cancelling'))

const processed = computed(() => {
  if (!job.value) return 0
  return job.value.completed + job.value.skipped + job.value.failed
})
const progress = computed(() => {
  if (!job.value || job.value.total <= 0) return 0
  return Math.min(100, Math.round(processed.value * 100 / job.value.total))
})
const filteredItems = computed(() =>
  items.value.filter((item) => mediaTypes.value.includes(item.type)
    && ratings.value.includes(item.rating)))
const previewItems = computed(() => filteredItems.value.slice(0, 200))
const failedResults = computed(() => job.value?.errors ?? [])
const skippedResults = computed(() => job.value?.skipped_items ?? [])

async function loadCollections(): Promise<void> {
  if (!hasApiKey.value) return
  loadingCollections.value = true
  collectionsError.value = ''
  try {
    const res = await api.civitaiCollections()
    collections.value = res.collections
  } catch (err) {
    collectionsError.value = err instanceof Error ? err.message : String(err)
  } finally {
    loadingCollections.value = false
  }
}

function selectCollection(item: CivitaiCollection): void {
  selectedCollectionId.value = item.id
}

function toggleMediaType(type: string): void {
  const current = new Set(mediaTypes.value)
  if (current.has(type)) current.delete(type)
  else current.add(type)
  mediaTypes.value = ['image', 'video', 'audio'].filter((name) => current.has(name))
}

function allMediaTypes(): boolean {
  return mediaTypes.value.length === 3
}

function toggleAllMediaTypes(): void {
  mediaTypes.value = allMediaTypes() ? [] : ['image', 'video', 'audio']
}

function toggleRating(level: number): void {
  const current = new Set(ratings.value)
  if (current.has(level)) current.delete(level)
  else current.add(level)
  ratings.value = [0, 1, 2, 3, 4].filter((name) => current.has(name))
}

function allRatings(): boolean {
  return ratings.value.length === 5
}

function toggleAllRatings(): void {
  ratings.value = allRatings() ? [] : [0, 1, 2, 3, 4]
}

async function loadManifest(): Promise<void> {
  if (!selectedCollectionId.value) return
  manifestLoading.value = true
  manifestError.value = ''
  items.value = []
  try {
    let cursor: string | number | null = null
    const seen = new Set<string>()
    for (let page = 0; page < 500; page += 1) {
      const res = await api.civitaiItems(
        selectedCollectionId.value, cursor, mediaTypes.value, ratings.value)
      items.value.push(...res.items)
      if (res.nextCursor === null || res.nextCursor === undefined
          || res.nextCursor === '') {
        break
      }
      const marker = String(res.nextCursor)
      if (seen.has(marker)) break
      seen.add(marker)
      cursor = res.nextCursor
    }
  } catch (err) {
    manifestError.value = err instanceof Error ? err.message : String(err)
  } finally {
    manifestLoading.value = false
  }
}

async function next(): Promise<void> {
  if (!canNext.value) return
  if (step.value === 5) return
  const target = step.value + 1
  if (target === 5) {
    step.value = 5
    await loadManifest()
    return
  }
  step.value = target
}

function previous(): void {
  if (step.value <= 1 || jobRunning.value) return
  step.value -= 1
}

async function startDownload(): Promise<void> {
  if (!selectedCollection.value || mediaTypes.value.length === 0
      || ratings.value.length === 0) return
  starting.value = true
  try {
    const res = await api.startCivitaiDownload({
      collection_id: selectedCollection.value.id,
      collection_name: selectedCollection.value.name,
      target: targetPath.value,
      file_policy: filePolicy.value,
      metadata_policy: metadataPolicy.value,
      media_types: mediaTypes.value,
      ratings: ratings.value,
    })
    job.value = res.job
    step.value = 6
    startPolling()
  } catch (err) {
    toastError(err, '创建下载任务失败')
  } finally {
    starting.value = false
  }
}

function startPolling(): void {
  stopPolling()
  pollTimer = window.setInterval(() => { void poll() }, 800)
}

function stopPolling(): void {
  if (pollTimer !== undefined) {
    window.clearInterval(pollTimer)
    pollTimer = undefined
  }
}

async function poll(): Promise<void> {
  if (!job.value) return
  try {
    const res = await api.civitaiJob(job.value.id)
    job.value = res.job
    if (res.job.status !== 'running' && res.job.status !== 'cancelling') {
      stopPolling()
      step.value = 7
      refresh()
    }
  } catch (err) {
    stopPolling()
    toastError(err, '读取下载进度失败')
  }
}

async function cancelJob(): Promise<void> {
  if (!job.value) return
  try {
    const res = await api.cancelCivitaiDownload(job.value.id)
    job.value = res.job
  } catch (err) {
    toastError(err, '取消下载失败')
  }
}

function openSettings(): void {
  store.civitaiOpen = false
  store.settingsOpen = true
}

function close(): void {
  if (jobRunning.value) {
    toast('下载进行中，请先取消下载', 'info')
    return
  }
  stopPolling()
  store.civitaiOpen = false
}

function resetWizard(): void {
  stopPolling()
  step.value = 1
  selectedCollectionId.value = null
  pickerCurrent.value = '/'
  pickerSelected.value = ''
  filePolicy.value = 'skip'
  metadataPolicy.value = 'merge'
  mediaTypes.value = ['image', 'video', 'audio']
  ratings.value = [0, 1, 2, 3, 4]
  items.value = []
  manifestError.value = ''
  job.value = null
  void loadCollections()
}

function typeLabel(type: string): string {
  return type === 'video' ? '视频' : type === 'audio' ? '音频' : '图片'
}

function statusLabel(status: string): string {
  return {
    running: '下载中',
    cancelling: '正在取消',
    done: '已完成',
    cancelled: '已取消',
    error: '出错',
  }[status] ?? status
}

function resultLabel(status: string): string {
  return { success: '成功', skipped: '跳过', failed: '失败' }[status] ?? status
}

function skipReason(reason: string): string {
  return {
    name_exists: '同名文件已存在',
    cancelled: '已取消',
    skipped: '已跳过',
  }[reason] ?? reason
}

watch(hasApiKey, (value) => {
  if (value && !collections.value.length && !loadingCollections.value) {
    void loadCollections()
  }
})

function onKey(event: KeyboardEvent): void {
  if (event.key === 'Escape' && !jobRunning.value) close()
}

void loadCollections()

onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey)
  stopPolling()
})
</script>

<template>
  <div class="overlay">
    <div class="modal panel">
      <div class="panel-title">
        <span>从 Civitai 云端拉取</span>
        <button class="icon-btn" :disabled="jobRunning" @click="close">
          <Icon name="close" label="close" />
        </button>
      </div>

      <div class="steps">
        <span v-for="(label, index) in STEP_LABELS" :key="label"
              class="step" :class="{ active: step === index + 1, done: step > index + 1 }">
          {{ index + 1 }}. {{ label }}
        </span>
      </div>

      <div class="body">
        <!-- 1. 收藏集 -->
        <template v-if="step === 1">
          <div v-if="!hasApiKey" class="empty-state">
            <Icon name="error" class="empty-icon" />
            <p>尚未配置 Civitai API-KEY</p>
            <p class="muted">请先在“全局设置 -> 外部服务管理 -> Civitai” 中配置 API-KEY</p>
            <button class="btn accent" @click="openSettings">打开全局设置</button>
          </div>
          <template v-else>
            <div class="toolbar">
              <span class="muted">选择一个收藏集作为下载来源</span>
              <button class="btn ghost small" :disabled="loadingCollections"
                      @click="loadCollections">刷新</button>
            </div>
            <div v-if="loadingCollections" class="empty-tip">正在读取收藏集…</div>
            <div v-else-if="collectionsError" class="empty-state">
              <Icon name="error" class="empty-icon" />
              <p>{{ collectionsError }}</p>
              <button class="btn" @click="loadCollections">重试</button>
            </div>
            <div v-else-if="!collections.length" class="empty-tip">没有找到收藏集</div>
            <div v-else class="collection-list">
              <button v-for="item in collections" :key="item.id"
                      class="collection-row"
                      :class="{ selected: selectedCollectionId === item.id }"
                      @click="selectCollection(item)">
                <img v-if="item.cover" :src="item.cover" class="cover" alt="" />
                <span v-else class="cover cover-empty">
                  <Icon name="folder" />
                </span>
                <span class="collection-info">
                  <span class="collection-name">{{ item.name }}</span>
                  <span class="muted small">
                    {{ item.type }}
                    <template v-if="item.itemCount !== null"> · {{ item.itemCount }} 项</template>
                  </span>
                </span>
              </button>
            </div>
          </template>
        </template>

        <!-- 2. 目录 -->
        <template v-else-if="step === 2">
          <FolderPicker v-model:current="pickerCurrent" v-model:selected="pickerSelected" />
          <div class="target-line">
            下载到：<strong>{{ targetPath }}</strong>
          </div>
        </template>

        <!-- 3. 冲突处理 -->
        <template v-else-if="step === 3">
          <section class="choice-group">
            <h3>相同文件名</h3>
            <div class="chips">
              <span class="chip" :class="{ active: filePolicy === 'skip' }"
                    @click="filePolicy = 'skip'">跳过</span>
              <span class="chip" :class="{ active: filePolicy === 'overwrite' }"
                    @click="filePolicy = 'overwrite'">覆盖</span>
              <span class="chip" :class="{ active: filePolicy === 'rename' }"
                    @click="filePolicy = 'rename'">在新文件末尾加 (N)</span>
            </div>
          </section>
          <section class="choice-group">
            <h3>数据库已有记录的元数据</h3>
            <div class="chips">
              <span class="chip" :class="{ active: metadataPolicy === 'overwrite' }"
                    @click="metadataPolicy = 'overwrite'">用远程数据覆盖</span>
              <span class="chip" :class="{ active: metadataPolicy === 'keep' }"
                    @click="metadataPolicy = 'keep'">保留现有数据（跳过）</span>
              <span class="chip" :class="{ active: metadataPolicy === 'merge' }"
                    @click="metadataPolicy = 'merge'">增量更新</span>
            </div>
          </section>
          <p class="hint">“增量更新”只补全本地数据库中为空的字段，不覆盖已有值</p>
        </template>

        <!-- 4. 媒体类型 -->
        <template v-else-if="step === 4">
          <section class="choice-group">
            <h3>要下载的媒体类型</h3>
            <div class="chips">
              <span class="chip" :class="{ active: allMediaTypes() }"
                    @click="toggleAllMediaTypes">全部</span>
              <span class="chip" :class="{ active: mediaTypes.includes('image') }"
                    @click="toggleMediaType('image')">图片</span>
              <span class="chip" :class="{ active: mediaTypes.includes('video') }"
                    @click="toggleMediaType('video')">视频</span>
              <span class="chip" :class="{ active: mediaTypes.includes('audio') }"
                    @click="toggleMediaType('audio')">音频</span>
            </div>
          </section>
          <section class="choice-group">
            <h3>要下载的媒体分级</h3>
            <div class="chips">
              <span class="chip" :class="{ active: allRatings() }"
                    @click="toggleAllRatings">全部</span>
              <span v-for="(name, level) in RATING_NAMES" :key="name" class="chip"
                    :class="{ active: ratings.includes(level) }"
                    @click="toggleRating(level)">{{ name }}</span>
            </div>
          </section>
          <p class="hint">至少选择一种类型与一种分级，未选中的内容会被忽略</p>
        </template>

        <!-- 5. 清单 -->
        <template v-else-if="step === 5">
          <div v-if="manifestLoading" class="empty-tip">正在读取媒体清单…</div>
          <div v-else-if="manifestError" class="empty-state">
            <Icon name="error" class="empty-icon" />
            <p>{{ manifestError }}</p>
            <button class="btn" @click="loadManifest">重试</button>
          </div>
          <template v-else>
            <div class="summary">
              <span>收藏集：<strong>{{ selectedCollection?.name }}</strong></span>
              <span>目标目录：<strong>{{ targetPath }}</strong></span>
              <span>待下载：<strong>{{ filteredItems.length }}</strong> 项</span>
            </div>
            <div class="manifest">
              <div v-if="!filteredItems.length" class="empty-tip">没有符合条件的内容</div>
              <div v-for="item in previewItems" :key="`${item.type}-${item.id}`"
                   class="manifest-row">
                <span class="badge type-badge">{{ typeLabel(item.type) }}</span>
                <span class="badge rating-tag"
                      :style="{ background: RATING_COLORS[item.rating] }">
                  {{ RATING_NAMES[item.rating] }}
                </span>
                <span class="manifest-name">{{ item.name }}</span>
                <span class="muted small" v-if="item.width && item.height">
                  {{ item.width }} × {{ item.height }}
                </span>
              </div>
              <div v-if="filteredItems.length > previewItems.length" class="muted small more">
                仅显示前 {{ previewItems.length }} 项，其余 {{ filteredItems.length - previewItems.length }} 项将在下载时处理
              </div>
            </div>
          </template>
        </template>

        <!-- 6. 下载进度 -->
        <template v-else-if="step === 6 && job">
          <div class="summary">
            <span>状态：<strong>{{ statusLabel(job.status) }}</strong></span>
            <span>{{ processed }} / {{ job.total }}</span>
            <span>已下载：{{ formatBytes(job.downloaded_bytes) }}</span>
          </div>
          <div class="progress-track">
            <div class="progress-fill" :style="{ width: `${progress}%` }"></div>
          </div>
          <div class="summary">
            <span class="ok-text">成功 {{ job.completed }}</span>
            <span class="muted">跳过 {{ job.skipped }}</span>
            <span class="err-text">失败 {{ job.failed }}</span>
            <span class="muted" v-if="job.current">正在下载 {{ job.current }} 个文件</span>
          </div>
          <div class="manifest live">
            <div v-for="(item, index) in job.results"
                 :key="`${item.id}-${item.name}-${index}`"
                 class="manifest-row">
              <span class="badge" :class="item.status">{{ resultLabel(item.status) }}</span>
              <span class="manifest-name">{{ item.name }}</span>
            </div>
          </div>
        </template>

        <!-- 7. 结果 -->
        <template v-else-if="step === 7 && job">
          <div class="summary">
            <span class="ok-text">成功 {{ job.completed }}</span>
            <span class="muted">跳过 {{ job.skipped }}</span>
            <span class="err-text">失败 {{ job.failed }}</span>
          </div>
          <div v-if="job.error" class="empty-state">
            <Icon name="error" class="empty-icon" />
            <p>{{ job.error }}</p>
          </div>
          <div v-if="job.status === 'cancelled'" class="muted">任务已取消</div>
          <div v-if="failedResults.length" class="manifest">
            <div class="section-title">失败条目（{{ failedResults.length }}）</div>
            <div v-for="(item, index) in failedResults"
                 :key="`failed-${item.id}-${item.name}-${index}`"
                 class="manifest-row">
              <span class="badge failed">失败</span>
              <span class="manifest-name">{{ item.name }}</span>
              <span class="muted small">{{ item.error }}</span>
            </div>
          </div>
          <div v-if="skippedResults.length" class="manifest">
            <div class="section-title">跳过条目（{{ skippedResults.length }}）</div>
            <div v-for="(item, index) in skippedResults"
                 :key="`skipped-${item.id}-${item.name}-${index}`"
                 class="manifest-row">
              <span class="badge skipped">跳过</span>
              <span class="manifest-name">{{ item.name }}</span>
              <span class="muted small">{{ skipReason(item.error) }}</span>
            </div>
          </div>
          <div v-if="job.status === 'done' && !failedResults.length
                    && !skippedResults.length" class="empty-tip">全部处理完成</div>
        </template>
      </div>

      <div class="footer">
        <span class="muted small" v-if="step === 6 && job">
          正在从 {{ job.collection_name }} 下载到 {{ job.target }}
        </span>
        <span class="spacer"></span>
        <button v-if="step > 1 && step < 6" class="btn" @click="previous">上一步</button>
        <button v-if="step < 5" class="btn accent" :disabled="!canNext"
                @click="next">下一步</button>
        <button v-if="step === 5" class="btn accent"
                :disabled="manifestLoading || !filteredItems.length || starting"
                @click="startDownload">
          {{ starting ? '正在创建…' : '开始下载' }}
        </button>
        <button v-if="step === 6" class="btn danger" @click="cancelJob"
                :disabled="!job || job.status !== 'running'">取消下载</button>
        <button v-if="step === 7" class="btn" @click="resetWizard">再下载一个收藏集</button>
        <button v-if="step === 7" class="btn accent" @click="close">完成</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.overlay {
  position: fixed;
  inset: 0;
  z-index: 125;
  background: rgba(0, 0, 0, 0.55);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
}

.modal {
  width: min(880px, calc(100vw - 48px));
  height: min(720px, calc(100vh - 48px));
  display: flex;
  flex-direction: column;
  background: #1b1b1b;
}

.steps {
  flex: none;
  display: flex;
  gap: 12px;
  padding: 8px 18px;
  border-bottom: 1px solid var(--border);
  overflow-x: auto;
  white-space: nowrap;
}

.step {
  color: var(--text-faint);
  font-size: 12px;
}

.step.active {
  color: var(--text);
}

.step.done {
  color: var(--accent);
}

.body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.collection-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.collection-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 10px;
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  color: var(--text);
  text-align: left;
}

.collection-row:hover {
  background: var(--control);
}

.collection-row.selected {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.cover {
  width: 48px;
  height: 48px;
  object-fit: cover;
  flex: none;
  background: var(--control);
}

.cover-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--accent);
  font-size: 22px;
}

.collection-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.collection-name {
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.target-line {
  flex: none;
  padding: 8px 2px;
  font-size: 13px;
  overflow-wrap: anywhere;
}

.choice-group {
  margin-bottom: 18px;
}

.choice-group h3 {
  margin: 0 0 10px;
  font-size: 14px;
  font-weight: 600;
}

.summary {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  padding: 8px 2px;
  font-size: 13px;
  overflow-wrap: anywhere;
}

.progress-track {
  height: 10px;
  margin: 8px 2px 4px;
  background: var(--control);
  border: 1px solid var(--border);
}

.progress-fill {
  height: 100%;
  background: var(--accent);
  transition: width 0.25s ease;
}

.manifest {
  flex: 1;
  min-height: 120px;
  max-height: 420px;
  overflow-y: auto;
  border: 1px solid var(--border);
  background: var(--bg-elevated);
}

.manifest.live {
  margin-top: 10px;
  max-height: 220px;
}

.manifest-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 10px;
  border-bottom: 1px solid var(--border);
  font-size: 12.5px;
}

.manifest-row:last-child {
  border-bottom: none;
}

.manifest-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.badge {
  flex: none;
  padding: 1px 6px;
  border: 1px solid var(--border-strong);
  color: var(--text-dim);
  background: transparent;
  font-size: 11px;
}

.type-badge {
  color: #fff;
  background: rgba(255, 255, 255, 0.14);
  border-color: var(--border-strong);
}

.rating-tag {
  color: #fff;
  border-color: transparent;
}

.badge.success {
  color: var(--ok);
  border-color: var(--ok);
}

.badge.failed {
  color: var(--danger);
  border-color: var(--danger);
}

.badge.skipped {
  color: var(--warn);
  border-color: var(--warn);
}

.more {
  padding: 8px 10px;
}

.empty-state {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  color: var(--text-dim);
  text-align: center;
  padding: 30px;
  overflow-wrap: anywhere;
}

.empty-icon {
  width: 42px;
  height: 42px;
  color: var(--danger);
}

.hint {
  margin: 0;
  color: var(--text-faint);
  font-size: 12px;
}

.ok-text {
  color: var(--ok);
}

.err-text {
  color: var(--danger);
}

.footer {
  flex: none;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  border-top: 1px solid var(--border);
  background: var(--panel);
}

/* 下载来源/目标文字过长时省略, 避免挤压操作按钮 */
.footer > .muted.small {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.small {
  font-size: 12px;
}
</style>
