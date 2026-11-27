<script setup lang="ts">
import { computed } from 'vue'

/**
 * 设计语言统一的滑条。
 *
 * 轨道为深色底 + 蓝色已填充段, 滑块为方形 (与全局 --radius: 0 一致);
 * 通过 CSS 变量 --fill 让 WebKit 轨道显示已填充比例。
 */
const props = withDefaults(defineProps<{
  modelValue: number
  min?: number
  max?: number
  step?: number
}>(), {
  min: 0,
  max: 100,
  step: 1,
})

const emit = defineEmits<{
  (event: 'update:modelValue', value: number): void
}>()

const fill = computed(() => {
  const span = props.max - props.min
  if (span <= 0) return '0%'
  const ratio = Math.min(1, Math.max(0, (props.modelValue - props.min) / span))
  return `${ratio * 100}%`
})

function onInput(event: Event): void {
  emit('update:modelValue', Number((event.target as HTMLInputElement).value))
}
</script>

<template>
  <input class="range-slider" type="range"
         :min="min" :max="max" :step="step" :value="modelValue"
         :style="{ '--fill': fill }"
         @input="onInput" />
</template>

<style scoped>
.range-slider {
  -webkit-appearance: none;
  appearance: none;
  display: block;
  width: 100%;
  height: 20px;
  margin: 0;
  padding: 0;
  background: transparent;
  cursor: pointer;
}

.range-slider:focus-visible {
  outline: none;
}

.range-slider::-webkit-slider-runnable-track {
  height: 6px;
  background: linear-gradient(
    to right,
    var(--accent) 0%,
    var(--accent) var(--fill),
    var(--control) var(--fill),
    var(--control) 100%
  );
  border: 1px solid var(--border);
  border-radius: 0;
}

.range-slider::-webkit-slider-thumb {
  -webkit-appearance: none;
  appearance: none;
  width: 14px;
  height: 14px;
  margin-top: -5px;
  background: var(--accent);
  border: 1px solid var(--accent-hover);
  border-radius: 0;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.55);
  transition: background 0.12s ease, box-shadow 0.12s ease;
}

.range-slider:hover::-webkit-slider-thumb,
.range-slider:focus-visible::-webkit-slider-thumb {
  background: var(--accent-hover);
}

.range-slider:focus-visible::-webkit-slider-thumb {
  box-shadow: 0 0 0 2px var(--accent-soft), 0 1px 3px rgba(0, 0, 0, 0.55);
}

.range-slider::-moz-range-track {
  height: 6px;
  background: var(--control);
  border: 1px solid var(--border);
  border-radius: 0;
}

.range-slider::-moz-range-progress {
  height: 6px;
  background: var(--accent);
  border: 1px solid var(--accent);
  border-radius: 0;
}

.range-slider::-moz-range-thumb {
  width: 14px;
  height: 14px;
  background: var(--accent);
  border: 1px solid var(--accent-hover);
  border-radius: 0;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.55);
  transition: background 0.12s ease;
}

.range-slider:hover::-moz-range-thumb,
.range-slider:focus-visible::-moz-range-thumb {
  background: var(--accent-hover);
}
</style>
