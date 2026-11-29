<script setup lang="ts">
import Icon from './Icon.vue'
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  reactive,
  ref,
  watch,
} from 'vue'
import { api, formatBytes, formatTime } from '../api'
import {
  clearSelection,
  concealFile,
  exitSelectionMode,
  fileSelectionKey,
  folderSelectionKey,
  imagePathOf,
  isBlurred,
  isFileRevealed,
  isFileSelected,
  isFolderSelected,
  loadMore,
  navigate,
  openBackgroundContext,
  openContext,
  openEditor,
  openInNewTab,
  openViewer,
  resetRevealedFiles,
  revealFile,
  selectedFileEntries,
  selectedFolderEntries,
  selectionCount,
  setSelection,
  store,
  toastError,
  toggleFileSelection,
  toggleFolderSelection,
  visibleFiles,
  visibleFolders,
  type ContextTarget,
} from '../store'
import { RATING_COLORS, RATING_NAMES } from '../types'
import type { SearchFile } from '../types'

const scrollEl = ref<HTMLElement | null>(null)
const failedThumbs = ref(new Set<string>())

const cell = computed(() => `${store.settings.GridCellSize}px`)

function thumbSrc(file: SearchFile): string {
  if (failedThumbs.value.has(file.sha256)) {
    return api.originalUrl(imagePathOf(file))
  }
  const base = store.settings.EnableThumbnail
    ? api.thumbnailUrl(file.sha256)
    : api.originalUrl(imagePathOf(file))
  return `${base}${base.includes('?') ? '&' : '?'}v=${store.viewerBust}`
}

function onThumbError(file: SearchFile): void {
  if (!failedThumbs.value.has(file.sha256)) {
    failedThumbs.value.add(file.sha256)
    failedThumbs.value = new Set(failedThumbs.value)
  }
}

function locked(file: SearchFile): boolean {
  return isBlurred(file.rating) && !isFileRevealed(file)
}

function showRatingBadge(file: SearchFile): boolean {
  // 分级低于"开始模糊的等级"时不显示角标
  return file.rating >= store.settings.BlurLevel
}

function fileTarget(file: SearchFile): ContextTarget {
  return { kind: 'file', name: file.name, path: file.path, sha256: file.sha256 }
}

function folderTarget(folder: { name: string; path: string }): ContextTarget {
  return { kind: 'folder', name: folder.name, path: folder.path }
}

function onFileClick(event: MouseEvent, file: SearchFile): void {
  // 选择状态下点击只切换选中, 不打开查看器
  if (store.selecting) {
    toggleFileSelection(file)
    return
  }
  if (event.ctrlKey || event.metaKey) {
    toggleFileSelection(file)
    return
  }
  // 模糊图片同样允许进入查看器, 由查看器以模糊状态展示
  void openViewer(file)
}

function onFolderClick(event: MouseEvent, folder: { name: string; path: string }): void {
  if (store.selecting || event.ctrlKey || event.metaKey) {
    toggleFolderSelection(folder)
    return
  }
  const base = folder.path === '/' ? '' : folder.path
  void navigate(`${base}/${folder.name}`)
}

watch(
  () => [store.path, store.inSearch] as const,
  () => {
    resetRevealedFiles()
    scrollEl.value?.scrollTo({ top: 0 })
    if (store.selecting) exitSelectionMode()
  },
)

// ---------------------------------------------------------------------- #
// 空白处按住左键拖动框选
// ---------------------------------------------------------------------- #

const DRAG_START_DISTANCE = 4
const marquee = reactive({ active: false, x1: 0, y1: 0, x2: 0, y2: 0 })

let dragStart: {
  x: number
  y: number
  additive: boolean
  base: string[]
} | null = null
let dragMoved = false

const marqueeBox = computed(() => {
  const left = Math.min(marquee.x1, marquee.x2)
  const top = Math.min(marquee.y1, marquee.y2)
  return {
    left: `${left}px`,
    top: `${top}px`,
    width: `${Math.abs(marquee.x2 - marquee.x1)}px`,
    height: `${Math.abs(marquee.y2 - marquee.y1)}px`,
  }
})

function onStageMouseDown(event: MouseEvent): void {
  if (!store.selecting || event.button !== 0) return
  const target = event.target as HTMLElement | null
  if (target?.closest('.cell') || target?.closest('.view-bar')
      || target?.closest('button, input, select, textarea')) {
    return
  }
  // 阻止拖动时选中文本/图片
  event.preventDefault()
  dragStart = {
    x: event.clientX,
    y: event.clientY,
    additive: event.ctrlKey || event.metaKey || event.shiftKey,
    base: [...store.selected],
  }
  dragMoved = false
  marquee.active = false
}

function updateMarqueeSelection(): void {
  if (!dragStart) return
  const left = Math.min(marquee.x1, marquee.x2)
  const right = Math.max(marquee.x1, marquee.x2)
  const top = Math.min(marquee.y1, marquee.y2)
  const bottom = Math.max(marquee.y1, marquee.y2)
  const keys = new Set(dragStart.additive ? dragStart.base : [])
  scrollEl.value?.querySelectorAll<HTMLElement>('.grid .cell').forEach((cell) => {
    const rect = cell.getBoundingClientRect()
    if (rect.left < right && rect.right > left
        && rect.top < bottom && rect.bottom > top) {
      const key = cell.dataset.selectionKey
      if (key) keys.add(key)
    }
  })
  setSelection(keys)
}

function onWindowMouseMove(event: MouseEvent): void {
  if (!dragStart) return
  const dx = event.clientX - dragStart.x
  const dy = event.clientY - dragStart.y
  if (!dragMoved && Math.hypot(dx, dy) < DRAG_START_DISTANCE) return
  if (!dragMoved) {
    dragMoved = true
    marquee.active = true
    marquee.x1 = dragStart.x
    marquee.y1 = dragStart.y
  }
  const bounds = scrollEl.value?.getBoundingClientRect()
  if (bounds) {
    // 拖动超出主区域时把框选范围夹在浏览区内
    marquee.x2 = Math.min(Math.max(event.clientX, bounds.left), bounds.right)
    marquee.y2 = Math.min(Math.max(event.clientY, bounds.top), bounds.bottom)
  } else {
    marquee.x2 = event.clientX
    marquee.y2 = event.clientY
  }
  updateMarqueeSelection()
}

function onWindowMouseUp(): void {
  if (!dragStart) return
  // 空白处单击 (未拖动): 清空所选项目, 但保持选择状态
  if (!dragMoved) clearSelection()
  dragStart = null
  dragMoved = false
  marquee.active = false
}

// 距离底部多少像素时开始加载下一页
const LOAD_MORE_MARGIN = 500

const hasMore = computed<boolean>(() =>
  store.inSearch ? store.searchHasMore : store.hasMore)

function loadedCount(): number {
  return store.files.length + store.folders.length + store.searchFiles.length
}

function nearEnd(el: HTMLElement): boolean {
  return el.scrollTop + el.clientHeight >= el.scrollHeight - LOAD_MORE_MARGIN
}

let filling = false

/** 检查内容是否需要补页。
 *
 * 分级过滤在本地进行: 一页数据过滤后可能只剩很少条目甚至为空,
 * 内容不足以产生滚动时不会触发 scroll 事件, 下一页就永远取不到。
 * 因此列表每次变化后都检查一次, 仍在底部附近且有下一页时继续加载,
 * 直到填满视口或数据取完。
 */
async function fillViewport(): Promise<void> {
  if (filling) return
  const el = scrollEl.value
  if (!el || store.loading || store.loadingMore || !hasMore.value) return
  if (!nearEnd(el)) return
  filling = true
  const before = loadedCount()
  try {
    await loadMore()
  } catch (err) {
    // 目录模式的错误已由 loadContents 提示; 搜索模式在此兜底并停止补页
    if (store.inSearch) toastError(err, '加载更多失败')
    return
  } finally {
    filling = false
  }
  // 没有任何进展时停止, 避免游标异常时反复请求同一页
  if (loadedCount() <= before) return
  await nextTick()
  void fillViewport()
}

function onScroll(event: Event): void {
  if (nearEnd(event.target as HTMLElement)) void fillViewport()
}

watch(
  () => [
    store.path,
    store.inSearch,
    store.files.length,
    store.folders.length,
    store.searchFiles.length,
    visibleFiles.value.length,
    store.hasMore,
    store.searchHasMore,
    store.loading,
    store.loadingMore,
    store.settings.GridCellSize,
    store.settings.SafeBrowsingMode,
    store.settings.ShowLevel.join(','),
  ],
  () => { void fillViewport() },
  { flush: 'post' },
)

// 视口尺寸变化后每页容量随之改变, 变大时内容可能再次不足一屏
let resizeTimer: number | undefined

function onResize(): void {
  if (resizeTimer) window.clearTimeout(resizeTimer)
  resizeTimer = window.setTimeout(() => { void fillViewport() }, 150)
}

onMounted(() => {
  window.addEventListener('resize', onResize)
  window.addEventListener('mousemove', onWindowMouseMove)
  window.addEventListener('mouseup', onWindowMouseUp)
  window.addEventListener('blur', onWindowMouseUp)
  document.addEventListener('mouseleave', onWindowMouseUp)
  void fillViewport()
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  window.removeEventListener('mousemove', onWindowMouseMove)
  window.removeEventListener('mouseup', onWindowMouseUp)
  window.removeEventListener('blur', onWindowMouseUp)
  document.removeEventListener('mouseleave', onWindowMouseUp)
  if (resizeTimer) window.clearTimeout(resizeTimer)
})

function ratingBadge(rating: number): string {
  return RATING_NAMES[rating] ?? String(rating)
}
</script>

<template>
  <section ref="scrollEl" class="stage" :style="{ '--cell': cell }" @scroll="onScroll"
           @mousedown="onStageMouseDown"
           @contextmenu.prevent="openBackgroundContext">
    <div class="view-bar">
      <div class="row">
        <span v-if="store.selecting" class="selection-tip">
          已选 {{ selectionCount }} 项（{{ selectedFolderEntries.length }} 个文件夹，{{ selectedFileEntries.length }} 个文件）
        </span>
        <span v-else-if="store.inSearch" class="muted results-tip">
          当前已找到 {{ visibleFiles.length }} 项{{ store.searchHasMore ? '（可继续加载）' : '' }}
        </span>
      </div>
      <span v-if="store.selecting" class="muted selection-hint">按住左键拖动可框选，点击空白处可清空选择</span>
    </div>

    <div v-if="store.loading && !store.folders.length && !visibleFiles.length"
         class="empty-tip">正在加载…</div>

    <template v-else>
      <!-- 文件夹与图片在同一网格中顺次排列, 不换行分组 -->
      <div v-if="visibleFolders.length || visibleFiles.length" class="grid"
           :class="{ 'files-first': !store.settings.FoldersFirst }">
        <div v-for="folder in visibleFolders" :key="`${folder.path}/${folder.name}`"
             class="cell folder"
             :class="{ selected: isFolderSelected(folder) }"
             :data-selection-key="folderSelectionKey(folder)"
             @click="onFolderClick($event, folder)"
             @contextmenu.stop="openContext($event, folderTarget(folder))">
          <div class="folder-tile">
            <Icon name="folder" class="folder-glyph" />
            <span class="folder-count">文件夹</span>
            <span v-if="store.selecting && isFolderSelected(folder)" class="select-mark">
              <Icon name="selection" label="selected" />
            </span>
          </div>
          <div class="name" :title="folder.name">{{ folder.name }}</div>
          <div class="sub">
            <span>{{ folder.scanned_path ? '在线' : '离线' }}</span>
            <span>{{ formatTime(folder.edit_time) }}</span>
          </div>
        </div>

        <div v-for="file in visibleFiles" :key="fileSelectionKey(file)" class="cell"
             :class="{ selected: isFileSelected(file) }"
             :data-selection-key="fileSelectionKey(file)">
          <div class="thumb" @click="onFileClick($event, file)"
               @contextmenu.stop="openContext($event, fileTarget(file))">
            <template v-if="locked(file)">
              <img class="thumb-img blurred" :src="thumbSrc(file)" loading="lazy"
                   :alt="file.name" @error="onThumbError(file)" />
              <div class="locked">
                <Icon name="protection" class="lock-icon" label="locked" />
                <span class="badge lock-badge"
                      :style="{ background: RATING_COLORS[file.rating] }">{{ ratingBadge(file.rating) }}</span>
                <span class="lock-text">已模糊处理该图像</span>
                <button class="btn small accent" @click.stop="revealFile(file)">显示</button>
              </div>
            </template>
            <template v-else>
              <img class="thumb-img" :src="thumbSrc(file)" loading="lazy"
                   :alt="file.name" @error="onThumbError(file)" />
              <div v-if="showRatingBadge(file)" class="badge-group">
                <span class="badge rating-badge"
                      :style="{ background: RATING_COLORS[file.rating] }">{{ ratingBadge(file.rating) }}</span>
                <button v-if="isFileRevealed(file)" class="icon-btn small reblur-btn"
                        title="重新模糊" @click.stop="concealFile(file)">
                  <Icon name="preview-close" label="re-blur" />
                </button>
              </div>
            </template>

            <div v-if="!store.selecting" class="hover-actions" @click.stop>
              <button v-if="!store.readOnly" class="icon-btn small" title="编辑信息"
                      @click="openEditor(file)">
                <Icon name="edit" label="edit" />
              </button>
              <button class="icon-btn small" title="在新窗口查看" @click="openInNewTab(file)">
                <Icon name="newtab-open" label="open" />
              </button>
            </div>

            <span v-if="store.selecting && isFileSelected(file)" class="select-mark">
              <Icon name="selection" label="selected" />
            </span>
          </div>
          <div class="name" :title="file.name">{{ file.name }}</div>
          <div class="sub">
            <span>{{ formatBytes(file.file_size) }}</span>
            <span>{{ formatTime(file.add_time) }}</span>
          </div>
        </div>
      </div>

      <div v-if="!visibleFiles.length && !visibleFolders.length && !store.loading && !hasMore"
           class="empty-tip">
        {{ store.inSearch
          ? '没有匹配的图片'
          : store.files.length
            ? '没有符合当前显示等级的图片'
            : store.readOnly
              ? '此目录为空'
              : '此目录为空。要不…上传一些？' }}
      </div>

      <div v-if="store.loadingMore" class="load-more muted">加载更多…</div>
    </template>

    <div v-if="marquee.active" class="marquee" :style="marqueeBox"></div>
  </section>
</template>

<style scoped>
.stage {
  flex: 1;
  overflow-y: auto;
  overflow-x: hidden;
  background:
    radial-gradient(circle at 50% 0%, rgba(255, 255, 255, 0.028), transparent 420px),
    var(--bg-stage);
  padding-bottom: 60px;
}

.view-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 40px;
  padding: 8px 26px 0;
}

.results-tip {
  font-size: 12px;
}

.selection-tip {
  font-size: 12.5px;
  color: var(--text);
}

.selection-hint {
  font-size: 11px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, var(--cell));
  gap: 16px 18px;
  padding: 14px 26px 0;
  justify-content: start;
}

/* 关闭“文件夹始终位于最前”后, 文件排在文件夹之前 */
.grid.files-first .cell.folder {
  order: 1;
}

.cell {
  width: var(--cell);
  user-select: none;
  position: relative;
}

.cell.selected .thumb,
.cell.selected .folder-tile {
  outline: 2px solid var(--accent);
  outline-offset: -1px;
}

.select-mark {
  position: absolute;
  right: 6px;
  bottom: 6px;
  z-index: 3;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  background: var(--accent);
  border: 1px solid var(--accent-hover);
  color: #fff;
  box-shadow: 0 1px 6px rgba(0, 0, 0, 0.45);
  pointer-events: none;
}

.select-mark .app-icon {
  width: 17px;
  height: 17px;
}

.marquee {
  position: fixed;
  z-index: 90;
  border: 1px solid var(--accent);
  background: var(--accent-soft);
  pointer-events: none;
}

.thumb {
  position: relative;
  width: var(--cell);
  height: var(--cell);
  background: var(--panel);
  border: 1px solid var(--border);
  overflow: hidden;
  cursor: pointer;
  transition: border-color 0.12s ease;
}

.thumb:hover {
  border-color: var(--border-strong);
}

.thumb-img {
  width: 100%;
  height: 100%;
  /* 预览图自适应网格, 完整显示在窗格内 (不裁切) */
  object-fit: contain;
  object-position: center center;
  display: block;
  background: #1b1b1b;
}

.badge-group {
  position: absolute;
  left: 6px;
  top: 6px;
  display: flex;
  align-items: center;
  gap: 4px;
}

.rating-badge {
  height: 26px;
  padding: 0 9px;
  font-size: 12px;
  line-height: 26px;
  opacity: 0.92;
}

.reblur-btn {
  width: 26px;
  height: 26px;
  background: var(--warn);
  border-color: var(--warn);
  color: #1a1a1a;
  box-shadow: 0 1px 6px rgba(0, 0, 0, 0.45);
}

.reblur-btn:hover {
  background: #ffcb61;
  border-color: #ffcb61;
  color: #1a1a1a;
}

.reblur-btn .app-icon {
  width: 17px;
  height: 17px;
  opacity: 1;
}

.hover-actions {
  position: absolute;
  top: 4px;
  right: 4px;
  display: flex;
  gap: 2px;
  opacity: 0;
  transition: opacity 0.12s ease;
}

.hover-actions .icon-btn {
  width: 28px;
  height: 28px;
  background: rgba(20, 20, 20, 0.78);
  border-color: rgba(255, 255, 255, 0.12);
}

.thumb:hover .hover-actions {
  opacity: 1;
}

.thumb-img.blurred {
  filter: blur(26px) saturate(0.85);
  transform: scale(1.15);
}

.locked {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  background: rgba(16, 16, 16, 0.55);
}

.lock-icon {
  width: 44px;
  height: 44px;
  color: var(--warn);
}

.lock-badge {
  height: 24px;
  padding: 0 10px;
  font-size: 14px;
  line-height: 24px;
}

.lock-text {
  color: var(--text-dim);
  font-size: 12px;
}

.name {
  margin-top: 7px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  color: #e3e3e3;
  font-size: 13px;
}

.sub {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  margin-top: 2px;
  color: var(--text-faint);
  font-size: 11px;
  white-space: nowrap;
}

.folder-tile {
  position: relative;
  width: var(--cell);
  height: var(--cell);
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--panel);
  border: 1px solid var(--border);
  cursor: pointer;
}

.folder-tile:hover {
  border-color: var(--border-strong);
  background: #262626;
}

.folder-glyph {
  width: 62%;
  height: 62%;
  color: #7f7f7f;
}

.folder-tile:hover .folder-glyph {
  color: #9b9b9b;
}

.folder-count {
  position: absolute;
  bottom: 10px;
  left: 0;
  right: 0;
  text-align: center;
  color: var(--text-faint);
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding: 0 10px;
}

.load-more {
  padding: 26px;
  text-align: center;
  font-size: 12px;
}
</style>
