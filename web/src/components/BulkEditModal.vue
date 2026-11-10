<script setup lang="ts">
import Icon from './Icon.vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  applyBulkEdit,
  closeBulkEditor,
  selectedFileEntries,
  toast,
} from '../store'
import { RATING_NAMES, TOOLS } from '../types'

// '' 表示不修改; tool 另支持 "__none__" (清空) 与 "__other__" (自定义)
const toolChoice = ref('')
const toolOther = ref('')
const ratingChoice = ref('')
const saving = ref(false)

const canSave = computed(() =>
  !saving.value && (toolChoice.value !== '' || ratingChoice.value !== ''))

function close(): void {
  if (!saving.value) closeBulkEditor()
}

function onKey(event: KeyboardEvent): void {
  if (event.key === 'Escape') close()
}

onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))

async function save(): Promise<void> {
  if (!canSave.value) return
  const change: { tool?: string; rating?: number } = {}
  if (toolChoice.value === '__other__') {
    const value = toolOther.value.trim()
    if (!value) {
      toast('请输入工具名称', 'error')
      return
    }
    change.tool = value
  } else if (toolChoice.value === '__none__') {
    change.tool = ''
  } else if (toolChoice.value !== '') {
    change.tool = toolChoice.value
  }
  if (ratingChoice.value !== '') {
    change.rating = Number(ratingChoice.value)
  }
  saving.value = true
  try {
    // 成功后 applyBulkEdit 会关闭弹窗
    await applyBulkEdit(change)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="overlay" @mousedown.self="close">
    <div class="modal panel">
      <div class="panel-title">
        <span>编辑所选项目信息</span>
        <button class="icon-btn" :disabled="saving" @click="close">
          <Icon name="close" label="close" />
        </button>
      </div>

      <div class="body">
        <p class="muted tip">
          将统一修改 {{ selectedFileEntries.length }} 个文件的以下字段；
          选择“不修改”的字段保持原值。
        </p>

        <div class="line">
          <span class="label">工具</span>
          <select v-model="toolChoice" class="field select">
            <option value="">不修改</option>
            <option value="__none__">未指定</option>
            <option v-for="tool in TOOLS" :key="tool" :value="tool">{{ tool }}</option>
            <option value="__other__">其他…</option>
          </select>
          <input v-if="toolChoice === '__other__'" v-model="toolOther"
                 class="field other" placeholder="输入工具名称" />
        </div>

        <div class="line">
          <span class="label">分级</span>
          <select v-model="ratingChoice" class="field select">
            <option value="">不修改</option>
            <option v-for="(name, level) in RATING_NAMES" :key="name"
                    :value="String(level)">{{ name }}</option>
          </select>
        </div>
      </div>

      <div class="footer">
        <button class="btn" :disabled="saving" @click="close">取消</button>
        <button class="btn accent" :disabled="!canSave" @click="save">
          {{ saving ? '保存中…' : '保存修改' }}
        </button>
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
}

.modal {
  width: min(520px, calc(100vw - 60px));
  background: #1b1b1b;
}

.body {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 18px 20px;
}

.tip {
  margin: 0;
  font-size: 12px;
}

.line {
  display: flex;
  align-items: center;
  gap: 10px;
}

.label {
  min-width: 60px;
  color: var(--text-dim);
  font-size: 13px;
}

.select {
  width: 200px;
}

.other {
  flex: 1;
  min-width: 0;
}

.footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding: 10px 20px;
  border-top: 1px solid var(--border);
  background: var(--panel);
}
</style>
