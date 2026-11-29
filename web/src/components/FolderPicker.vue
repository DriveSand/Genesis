<script setup lang="ts">
import Icon from './Icon.vue'
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import { toastError } from '../store'
import type { FolderEntry } from '../types'

/**
 * 文件夹选择器: 单击选中/取消, 双击进入, 点击空白取消选中。
 * 通过 v-model:current / v-model:selected 与父组件同步。
 */
const props = defineProps<{
  current: string
  selected: string
}>()

const emit = defineEmits<{
  (event: 'update:current', value: string): void
  (event: 'update:selected', value: string): void
}>()

const folders = ref<FolderEntry[]>([])
const loading = ref(false)

const crumbs = computed(() => {
  const result = [{ name: '根', path: '/' }]
  if (props.current !== '/') {
    let acc = ''
    for (const part of props.current.split('/').filter(Boolean)) {
      acc += `/${part}`
      result.push({ name: part, path: acc })
    }
  }
  return result
})

async function load(path: string): Promise<void> {
  loading.value = true
  emit('update:selected', '')
  try {
    // 目录选择器只需要文件夹: 强制文件夹在前, 避免文件较多时首批不含文件夹
    const data = await api.contents(path, 500, { foldersFirst: true })
    folders.value = data.folders
    emit('update:current', path)
  } catch (err) {
    toastError(err, '读取目录失败')
  } finally {
    loading.value = false
  }
}

function enter(folder: FolderEntry): void {
  const base = folder.path === '/' ? '' : folder.path
  void load(`${base}/${folder.name}`)
}

function up(): void {
  if (props.current === '/') return
  const parts = props.current.split('/').filter(Boolean)
  parts.pop()
  void load(parts.length ? `/${parts.join('/')}` : '/')
}

function toggle(folder: FolderEntry): void {
  emit('update:selected',
    props.selected === folder.name ? '' : folder.name)
}

function clearSelection(): void {
  if (props.selected) emit('update:selected', '')
}

onMounted(() => {
  void load(props.current || '/')
})
</script>

<template>
  <div class="folder-picker">
    <div class="nav">
      <button class="btn ghost small" :disabled="current === '/'"
              @click="up">返回上级</button>
      <nav class="crumbs">
        <template v-for="(crumb, index) in crumbs" :key="crumb.path">
          <span v-if="index" class="sep">/</span>
          <span class="crumb" :class="{ active: index === crumbs.length - 1 }"
                @click="load(crumb.path)">{{ crumb.name }}</span>
        </template>
      </nav>
    </div>

    <div class="list" @click.self="clearSelection">
      <div v-if="loading" class="empty-tip">正在加载…</div>
      <div v-else-if="!folders.length" class="empty-tip">此目录下没有子文件夹</div>
      <template v-else>
        <div v-for="folder in folders" :key="folder.uuid" class="folder-row"
             :class="{ selected: selected === folder.name }"
             @click="toggle(folder)"
             @dblclick="enter(folder)">
          <Icon name="folder" class="folder-glyph" />
          <span class="folder-name" :title="folder.name">{{ folder.name }}</span>
          <span class="spacer"></span>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.folder-picker {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.nav {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 14px;
  border-bottom: 1px solid var(--border);
}

.crumbs {
  display: flex;
  align-items: center;
  gap: 4px;
  overflow: hidden;
  white-space: nowrap;
}

.crumb {
  color: var(--text-dim);
  cursor: pointer;
}

.crumb:hover {
  color: var(--text);
}

.crumb.active {
  color: var(--text);
  cursor: default;
}

.sep {
  color: var(--text-faint);
}

.list {
  flex: 1;
  overflow-y: auto;
  padding: 8px;
  min-height: 160px;
}

.folder-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 10px;
  cursor: pointer;
  border: 1px solid transparent;
  user-select: none;
}

.folder-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.folder-row:hover {
  background: var(--control);
}

.folder-row.selected {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.folder-glyph {
  width: 24px;
  height: 24px;
  color: var(--accent);
}
</style>
