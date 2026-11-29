<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../api'
import {
  closeContext,
  copyTextToClipboard,
  createFolderHere,
  deleteTargets,
  downloadSingle,
  downloadTargets,
  enterSelectionMode,
  exitSelectionMode,
  imagePathOf,
  navigate,
  openBulkEditor,
  openEditor,
  openInNewTab,
  openMoveDialog,
  regenerateSelectedThumbnails,
  regenerateThumbnail,
  renameTarget,
  reparseFolderMetadata,
  reparseMetadata,
  reparseSelectedMetadata,
  selectedFileEntries,
  selectedFolderEntries,
  selectedTargets,
  store,
  toastError,
  visibleFiles,
} from '../store'
import type { SearchFile } from '../types'

const menuEl = ref<HTMLElement | null>(null)
const left = ref(store.context.x)
const top = ref(store.context.y)
const positioned = ref(false)

/** 按实际菜单尺寸修正位置, 避免贴近屏幕底部/右侧时被裁切。 */
function reposition(): void {
  const el = menuEl.value
  if (!el) return
  const margin = 8
  const width = el.offsetWidth
  const height = el.offsetHeight
  left.value = Math.max(
    margin, Math.min(store.context.x, window.innerWidth - width - margin))
  top.value = Math.max(
    margin, Math.min(store.context.y, window.innerHeight - height - margin))
  positioned.value = true
}

watch(
  () => [store.context.open, store.context.x, store.context.y,
    store.context.target],
  async () => {
    if (!store.context.open) return
    positioned.value = false
    left.value = store.context.x
    top.value = store.context.y
    await nextTick()
    reposition()
  },
)

onMounted(() => {
  reposition()
  window.addEventListener('resize', reposition)
})

onBeforeUnmount(() => window.removeEventListener('resize', reposition))

const target = () => store.context.target

const hasSelection = computed(() => selectedTargets.value.length > 0)
const onlyFiles = computed(() => selectedFileEntries.value.length > 0
  && selectedFolderEntries.value.length === 0)

function asSearchFile(): SearchFile | null {
  const t = target()
  if (!t) return null
  return visibleFiles.value.find((f) => f.path === t.path && f.name === t.name) ?? null
}

function view(): void {
  const file = asSearchFile()
  closeContext()
  if (file) openInNewTab(file)
}

function edit(): void {
  // 直接打开编辑界面, 不经过图片查看界面
  const file = asSearchFile()
  closeContext()
  if (file) openEditor(file)
}

function reparse(): void {
  const t = target()
  closeContext()
  if (t) void reparseMetadata(t)
}

function reparseFolder(): void {
  const t = target()
  closeContext()
  if (t) void reparseFolderMetadata(t)
}

async function copyPrompt(): Promise<void> {
  const t = target()
  closeContext()
  if (!t) return
  try {
    const meta = await api.metadata(imagePathOf(t))
    await copyTextToClipboard(meta.positive_prompt, '正向提示')
  } catch (err) {
    toastError(err, '复制提示词失败')
  }
}

function download(): void {
  const t = target()
  closeContext()
  if (!t) return
  if (t.kind === 'folder') void downloadTargets([], [t])
  else void downloadSingle(t)
}

function regenerate(): void {
  const t = target()
  closeContext()
  if (t?.sha256) void regenerateThumbnail({ sha256: t.sha256 })
}

function remove(): void {
  const t = target()
  closeContext()
  if (t) void deleteTargets([t])
}

function rename(): void {
  const t = target()
  closeContext()
  if (t) void renameTarget(t)
}

function move(): void {
  const t = target()
  closeContext()
  if (t) openMoveDialog([t])
}

function copy(): void {
  const t = target()
  closeContext()
  if (t) openMoveDialog([t], 'copy')
}

// ---- 选择状态 ----

function selectMode(): void {
  closeContext()
  enterSelectionMode()
}

function selectThis(): void {
  const t = target()
  closeContext()
  if (t) enterSelectionMode(t)
}

function copySelected(): void {
  if (!hasSelection.value) return
  closeContext()
  openMoveDialog([...selectedTargets.value], 'copy')
}

function moveSelected(): void {
  if (!hasSelection.value) return
  closeContext()
  openMoveDialog([...selectedTargets.value], 'move')
}

function downloadSelected(): void {
  if (!hasSelection.value) return
  closeContext()
  const files = selectedFileEntries.value.map((f) => ({
    kind: 'file' as const, name: f.name, path: f.path, sha256: f.sha256,
  }))
  const folders = selectedFolderEntries.value.map((f) => ({
    kind: 'folder' as const, name: f.name, path: f.path,
  }))
  void downloadTargets(files, folders)
}

function removeSelected(): void {
  if (!hasSelection.value) return
  closeContext()
  void deleteTargets([...selectedTargets.value])
}

function reparseSelected(): void {
  closeContext()
  void reparseSelectedMetadata()
}

function editSelected(): void {
  closeContext()
  openBulkEditor()
}

function regenerateSelected(): void {
  closeContext()
  void regenerateSelectedThumbnails()
}

function quitSelection(): void {
  closeContext()
  exitSelectionMode()
}

function openFolder(): void {
  const t = target()
  closeContext()
  if (!t) return
  const base = t.path === '/' ? '' : t.path
  void navigate(`${base}/${t.name}`)
}

function createFolderHereAction(): void {
  closeContext()
  void createFolderHere()
}

function uploadHere(): void {
  closeContext()
  store.uploadOpen = true
}
</script>

<template>
  <div ref="menuEl" class="menu panel"
       :class="{ positioned }"
       :style="{ left: `${left}px`, top: `${top}px` }"
       @click.stop>
    <template v-if="store.selecting">
      <template v-if="onlyFiles && !store.readOnly">
        <button class="item" @click="editSelected">编辑信息</button>
        <button class="item" @click="reparseSelected">重新读取所选项目元数据</button>
        <button class="item" @click="regenerateSelected">重新生成所选项目缩略图</button>
      </template>
      <template v-if="store.context.target">
        <button v-if="!store.readOnly" class="item" :disabled="!hasSelection"
                @click="moveSelected">
          将所选项目移动到…
        </button>
        <button v-if="!store.readOnly" class="item" :disabled="!hasSelection"
                @click="copySelected">
          将所选项目复制到…
        </button>
        <button class="item" :disabled="!hasSelection" @click="downloadSelected">
          下载所选项目
        </button>
        <template v-if="!store.readOnly">
          <div class="sep"></div>
          <button class="item danger" :disabled="!hasSelection" @click="removeSelected">
            删除所选项目
          </button>
        </template>
      </template>
      <button v-else class="item" @click="quitSelection">退出选择</button>
    </template>
    <template v-else-if="!store.context.target">
      <button class="item" @click="selectMode">选择</button>
      <button v-if="!store.readOnly" class="item" @click="createFolderHereAction">新建文件夹</button>
      <button v-if="!store.readOnly" class="item" @click="uploadHere">上传文件到此处</button>
    </template>
    <template v-else-if="store.context.target.kind === 'file'">
      <button class="item" @click="view">在新窗口查看</button>
      <button class="item" @click="selectThis">选择</button>
      <button v-if="!store.readOnly" class="item" @click="edit">编辑信息</button>
      <button class="item" @click="copyPrompt">复制提示词</button>
      <button v-if="!store.readOnly" class="item" @click="reparse">重新读取元数据</button>
      <button v-if="!store.readOnly" class="item" @click="regenerate">重新生成此图像缩略图</button>
      <button v-if="!store.readOnly" class="item" @click="rename">重命名</button>
      <button v-if="!store.readOnly" class="item" @click="move">移动到…</button>
      <button v-if="!store.readOnly" class="item" @click="copy">复制到…</button>
      <button class="item" @click="download">下载此图像</button>
      <template v-if="!store.readOnly">
        <div class="sep"></div>
        <button class="item danger" @click="remove">删除此图像</button>
      </template>
    </template>
    <template v-else>
      <button class="item" @click="openFolder">打开</button>
      <button class="item" @click="selectThis">选择</button>
      <button v-if="!store.readOnly" class="item" @click="reparseFolder">
        重新读取此文件夹内的图片元数据
      </button>
      <button v-if="!store.readOnly" class="item" @click="rename">重命名</button>
      <button v-if="!store.readOnly" class="item" @click="move">移动到…</button>
      <button v-if="!store.readOnly" class="item" @click="copy">复制到…</button>
      <button class="item" @click="download">下载此文件夹</button>
      <template v-if="!store.readOnly">
        <div class="sep"></div>
        <button class="item danger" @click="remove">删除此文件夹</button>
      </template>
    </template>
  </div>
</template>

<style scoped>
.menu {
  position: fixed;
  z-index: 110;
  min-width: 220px;
  max-width: calc(100vw - 16px);
  max-height: calc(100vh - 16px);
  overflow-y: auto;
  padding: 4px 0;
  background: #202020;
  visibility: hidden;
}

.menu.positioned {
  visibility: visible;
}

.item {
  display: block;
  width: 100%;
  padding: 7px 14px;
  background: transparent;
  border: none;
  text-align: left;
  color: var(--text);
  font-size: 12.5px;
  white-space: nowrap;
}

.item:hover:not(:disabled) {
  background: var(--control-hover);
}

.item:disabled {
  opacity: 0.4;
  cursor: default;
}

.item.danger {
  color: #eb6d70;
}

.item.danger:hover {
  background: var(--danger-soft);
}

.sep {
  height: 1px;
  margin: 4px 0;
  background: var(--border);
}
</style>
