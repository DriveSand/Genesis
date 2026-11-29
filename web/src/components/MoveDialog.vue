<script setup lang="ts">
import FolderPicker from './FolderPicker.vue'
import Icon from './Icon.vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { copyTo, moveTo, store } from '../store'

const currentPath = ref('/')
const selected = ref('')
const busy = ref(false)

const targetLabel = computed(() =>
  store.moveTargets.length === 1
    ? store.moveTargets[0].name
    : `${store.moveTargets.length} 个项目`,
)

const isCopy = computed(() => store.moveMode === 'copy')
const actionText = computed(() => isCopy.value ? '复制' : '移动')
const targetPath = computed(() => {
  if (!selected.value) return currentPath.value
  return currentPath.value === '/'
    ? `/${selected.value}`
    : `${currentPath.value}/${selected.value}`
})
const confirmText = computed(() => selected.value
  ? `${actionText.value}到/${selected.value}`
  : `${actionText.value}到当前文件夹`)

function close(): void {
  if (!busy.value) store.moveOpen = false
}

async function confirm(): Promise<void> {
  busy.value = true
  try {
    if (isCopy.value) await copyTo(targetPath.value)
    else await moveTo(targetPath.value)
  } finally {
    busy.value = false
  }
}

function onKey(event: KeyboardEvent): void {
  if (event.key === 'Escape') close()
}

onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <div class="overlay" @mousedown.self="close">
    <div class="modal panel">
      <div class="panel-title">
        <span>{{ actionText }} {{ targetLabel }}</span>
        <button class="icon-btn" :disabled="busy" @click="close">
          <Icon name="close" label="close" />
        </button>
      </div>

      <FolderPicker v-model:current="currentPath" v-model:selected="selected" />

      <div class="footer">
        <div class="spacer"></div>
        <button class="btn" :disabled="busy" @click="close">取消</button>
        <button class="btn accent confirm-btn" :disabled="busy" @click="confirm">
          <span class="confirm-text" :title="confirmText">{{ confirmText }}</span>
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.overlay {
  position: fixed;
  inset: 0;
  z-index: 120;
  background: rgba(0, 0, 0, 0.55);
  display: flex;
  align-items: center;
  justify-content: center;
}

.modal {
  width: min(680px, calc(100vw - 60px));
  height: min(600px, calc(100vh - 90px));
  display: flex;
  flex-direction: column;
  background: #1b1b1b;
}

.footer {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  border-top: 1px solid var(--border);
  background: var(--panel);
}

/* 目标文件夹名过长时省略, 避免按钮撑出面板 */
.confirm-btn {
  min-width: 0;
  max-width: 70%;
}

.confirm-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
