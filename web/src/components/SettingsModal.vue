<script setup lang="ts">
import Icon from './Icon.vue'
import RangeSlider from './RangeSlider.vue'
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { api, formatBytes } from '../api'
import {
  applySettings,
  askConfirm,
  store,
  toast,
  toastError,
} from '../store'
import {
  BLUR_LEVELS,
  RATING_NAMES,
  SORT_FIELDS,
  SORT_ORDERS,
  type Settings,
} from '../types'

const cacheBytes = ref(0)
const cacheFiles = ref(0)
const cacheBusy = ref(false)

const CATEGORIES = [
  { id: 'view', label: '视图与浏览' },
  { id: 'content', label: '内容与分级' },
  { id: 'defaults', label: '新增媒体默认项' },
  { id: 'services', label: '外部服务' },
  { id: 'downloads', label: '下载' },
  { id: 'system', label: '系统与性能' },
  { id: 'about', label: '关于' },
] as const

type CategoryId = typeof CATEGORIES[number]['id']
const active = ref<CategoryId>('view')

// ---- Civitai API-KEY ----
const keyEditing = ref(false)
const keyInput = ref('')
const keyBusy = ref(false)
const keyResult = ref<{ ok: boolean; text: string } | null>(null)
const civitaiConfigured = computed(() => Boolean(store.settings.CivitaiApiKey))

function setCivitaiSite(event: Event): void {
  const value = (event.target as HTMLSelectElement).value as Settings['CivitaiSiteDomain']
  if (store.settings.CivitaiSiteDomain === value) return
  update({ CivitaiSiteDomain: value })
}

function toggleKeyEdit(): void {
  keyEditing.value = !keyEditing.value
  keyInput.value = ''
  keyResult.value = null
}

async function confirmKey(): Promise<void> {
  const value = keyInput.value.trim()
  if (!value || keyBusy.value) return
  keyBusy.value = true
  keyResult.value = null
  try {
    const res = await api.setCivitaiKey(value)
    if (res.valid) {
      store.settings.CivitaiApiKey = res.masked || ''
      keyInput.value = ''
      keyResult.value = {
        ok: true,
        text: `验证成功。用户：${res.username ?? '—'} ID：${res.id ?? '—'}`,
      }
    } else {
      keyResult.value = {
        ok: false,
        text: '验证失败。请检查API-KEY是否有效',
      }
    }
  } catch (err) {
    keyResult.value = {
      ok: false,
      text: '验证失败。请检查API-KEY是否有效',
    }
    toastError(err, '配置API-KEY失败')
  } finally {
    keyBusy.value = false
  }
}

// ---- 代理 ----
interface ProxyStep { name: string; ok: boolean; message: string; ms: number }
const proxyDraft = reactive({
  ProxyEnabled: store.settings.ProxyEnabled,
  ProxyType: store.settings.ProxyType,
  ProxyHost: store.settings.ProxyHost,
  ProxyPort: store.settings.ProxyPort,
  ProxyUsername: store.settings.ProxyUsername,
  ProxyPassword: store.settings.ProxyPassword,
})
const proxyBusy = ref(false)
const proxyTest = ref<{ ok: boolean; steps: ProxyStep[] } | null>(null)

async function fillSystemProxy(): Promise<void> {
  try {
    const res = await api.systemProxy()
    if (!res.found) {
      toast('未检测到系统代理配置', 'info')
      return
    }
    proxyDraft.ProxyEnabled = true
    proxyDraft.ProxyType = res.ProxyType || 'http'
    proxyDraft.ProxyHost = res.ProxyHost || ''
    proxyDraft.ProxyPort = res.ProxyPort || 0
    proxyDraft.ProxyUsername = res.ProxyUsername || ''
    // 掩码密码无法还原; 留空让用户重新输入
    proxyDraft.ProxyPassword = (res.ProxyPassword || '').includes('*')
      ? ''
      : (res.ProxyPassword || '')
    proxyTest.value = null
    toast('已从系统读取代理配置，请确认后应用', 'success')
  } catch (err) {
    toastError(err, '读取系统代理失败')
  }
}

async function applyProxy(): Promise<void> {
  proxyBusy.value = true
  try {
    const res = await api.updateSettings({
      ProxyEnabled: proxyDraft.ProxyEnabled,
      ProxyType: proxyDraft.ProxyType,
      ProxyHost: proxyDraft.ProxyHost,
      ProxyPort: Number(proxyDraft.ProxyPort) || 0,
      ProxyUsername: proxyDraft.ProxyUsername,
      ProxyPassword: proxyDraft.ProxyPassword,
    })
    Object.assign(store.settings, res.settings)
    proxyDraft.ProxyPassword = res.settings.ProxyPassword
    toast('代理配置已保存', 'success')
  } catch (err) {
    toastError(err, '保存代理配置失败')
  } finally {
    proxyBusy.value = false
  }
}

async function runProxyTest(): Promise<void> {
  if (proxyBusy.value) return
  proxyBusy.value = true
  proxyTest.value = null
  try {
    proxyTest.value = await api.testProxy({
      ProxyType: proxyDraft.ProxyType,
      ProxyHost: proxyDraft.ProxyHost,
      ProxyPort: Number(proxyDraft.ProxyPort) || 0,
      ProxyUsername: proxyDraft.ProxyUsername,
      ProxyPassword: proxyDraft.ProxyPassword,
    })
  } catch (err) {
    toastError(err, '测试代理失败')
  } finally {
    proxyBusy.value = false
  }
}

async function loadCache(): Promise<void> {
  try {
    const stats = await api.thumbnailCache()
    cacheBytes.value = stats.bytes
    cacheFiles.value = stats.files
  } catch (err) {
    toastError(err, '读取缓存信息失败')
  }
}

function onKey(event: KeyboardEvent): void {
  if (event.key === 'Escape') close()
}

onMounted(() => {
  void loadCache()
  window.addEventListener('keydown', onKey)
})

onBeforeUnmount(() => window.removeEventListener('keydown', onKey))

function close(): void {
  store.settingsOpen = false
}

function update(change: Partial<Settings>): void {
  // 本地立即生效, 由 store 在 1 秒后合并写回后端
  applySettings(change)
}

type NumberSettingKey =
  | 'ThumbnailShortSideSize'
  | 'GridCellSize'
  | 'DatabaseIdleCheckpointMinutes'
  | 'DownloadMaxConcurrent'
  | 'DownloadMaxConnections'
  | 'DownloadMaxRetries'
  | 'DownloadRetryInterval'
  | 'DownloadInterval'

function setNumber(key: NumberSettingKey,
                   event: Event, min: number, max: number): void {
  const raw = Number((event.target as HTMLInputElement).value)
  if (!Number.isFinite(raw)) return
  const value = Math.min(max, Math.max(min, Math.round(raw)))
  update({ [key]: value })
}

function setGridSize(value: number): void {
  if (!Number.isFinite(value)) return
  const clamped = Math.min(1024, Math.max(64, Math.round(value)))
  if (clamped === store.settings.GridCellSize) return
  update({ GridCellSize: clamped })
}

function setSelectNumber(key: 'NewlyAddedImageLevel', event: Event): void {
  update({ [key]: Number((event.target as HTMLSelectElement).value) })
}

function setSortByValue(value: Settings['SortBy']): void {
  if (store.settings.SortBy === value) return
  update({ SortBy: value })
}

function setSortOrderValue(value: Settings['SortOrder']): void {
  if (store.settings.SortOrder === value) return
  update({ SortOrder: value })
}

function setBlurLevel(level: number): void {
  if (store.settings.BlurLevel === level) return
  update({ BlurLevel: level })
}

function toggleLevel(level: number): void {
  const current = new Set(store.settings.ShowLevel)
  if (current.has(level) && current.size === 1) return
  if (current.has(level)) current.delete(level)
  else current.add(level)
  update({ ShowLevel: [...current].sort((a, b) => a - b) })
}

function toggle(
  key: 'EnableThumbnail' | 'AutoRefresh' | 'SafeBrowsingMode' | 'FoldersFirst',
): void {
  update({ [key]: !store.settings[key] })
}

async function clearCache(): Promise<void> {
  const ok = await askConfirm(
    '清空缩略图缓存',
    '确定要删除全部已生成的缩略图吗？图片浏览时会按需重新生成',
    { danger: true },
  )
  if (!ok) return
  cacheBusy.value = true
  try {
    await api.clearThumbnailCache()
    await loadCache()
    toast('缩略图缓存已清空', 'success')
  } catch (err) {
    toastError(err, '清空缓存失败')
  } finally {
    cacheBusy.value = false
  }
}
</script>

<template>
  <div class="overlay" @mousedown.self="close">
    <div class="modal panel">
      <div class="panel-title title-lg">
        <span>全局设置</span>
        <button class="icon-btn" @click="close">
          <Icon name="close" label="close" />
        </button>
      </div>

      <div class="layout">
        <nav class="sidebar">
          <button v-for="category in CATEGORIES" :key="category.id"
                  class="nav-item" :class="{ active: active === category.id }"
                  @click="active = category.id">{{ category.label }}</button>
        </nav>

        <div class="content">
          <!-- 视图与浏览 -->
          <template v-if="active === 'view'">
            <section class="group">
              <h3>网格与缩略图</h3>
              <div class="line">
                <span class="label">网格单元大小</span>
                <div class="slider-input">
                  <RangeSlider :model-value="store.settings.GridCellSize"
                               :min="64" :max="1024" :step="1"
                               @update:model-value="setGridSize" />
                  <input class="field num" type="number" min="64" max="1024"
                         :value="store.settings.GridCellSize"
                         @change="setNumber('GridCellSize', $event, 64, 1024)" />
                  <span class="muted">px</span>
                </div>
              </div>
              <div class="line">
                <span class="label">使用缩略图预览</span>
                <div class="switch" :class="{ on: store.settings.EnableThumbnail }"
                     @click="toggle('EnableThumbnail')"></div>
                <span class="muted small">关闭后将直接加载原图</span>
              </div>
            </section>

            <section class="group">
              <h3>排序方式</h3>
              <div class="field-block">
                <span class="label">排序方式</span>
                <div class="chips">
                  <span v-for="field in SORT_FIELDS" :key="field.value" class="chip"
                        :class="{ active: store.settings.SortBy === field.value }"
                        @click="setSortByValue(field.value)">{{ field.label }}</span>
                </div>
                <div class="chips">
                  <span v-for="order in SORT_ORDERS" :key="order.value" class="chip"
                        :class="{ active: store.settings.SortOrder === order.value }"
                        @click="setSortOrderValue(order.value)">{{ order.label }}</span>
                </div>
              </div>
              <div class="line">
                <span class="label">文件夹始终位于最前</span>
                <div class="switch" :class="{ on: store.settings.FoldersFirst }"
                     @click="toggle('FoldersFirst')"></div>
                <span class="muted small">关闭后文件排在文件夹之前</span>
              </div>
            </section>

            <section class="group">
              <h3>刷新</h3>
              <div class="line">
                <span class="label">启用自动刷新</span>
                <div class="switch" :class="{ on: store.settings.AutoRefresh }"
                     @click="toggle('AutoRefresh')"></div>
                <span class="muted small">目录内容变化时自动更新视图</span>
              </div>
            </section>
          </template>

          <!-- 内容与分级 -->
          <template v-else-if="active === 'content'">
            <section class="group">
              <h3>可见性与模糊</h3>
              <div class="field-block">
                <span class="label">开始模糊等级</span>
                <div class="chips">
                  <!-- 旧配置可能仍为 0 (G) -->
                  <span v-if="store.settings.BlurLevel === 0" class="chip active"
                        @click="setBlurLevel(0)">G</span>
                  <span v-for="level in BLUR_LEVELS" :key="level.value" class="chip"
                        :class="{ active: store.settings.BlurLevel === level.value }"
                        @click="setBlurLevel(level.value)">{{ level.label }}</span>
                </div>
              </div>
              <div class="field-block">
                <span class="label">想要看见的图片等级</span>
                <div class="chips">
                  <span v-for="(name, level) in RATING_NAMES" :key="name" class="chip"
                        :class="{ active: store.settings.ShowLevel.includes(level) }"
                        @click="toggleLevel(level)">{{ name }}</span>
                </div>
              </div>
              <div class="line">
                <span class="label">安全浏览模式</span>
                <div class="switch" :class="{ on: store.settings.SafeBrowsingMode }"
                     @click="toggle('SafeBrowsingMode')"></div>
                <span class="muted small">仅显示 G 级图像</span>
              </div>
            </section>
          </template>

          <!-- 新增媒体默认项 -->
          <template v-else-if="active === 'defaults'">
            <section class="group">
              <h3>新增图片</h3>
              <div class="line">
                <span class="label">新增图片默认分级</span>
                <select class="field select" :value="store.settings.NewlyAddedImageLevel"
                        @change="setSelectNumber('NewlyAddedImageLevel', $event)">
                  <option v-for="(name, level) in RATING_NAMES" :key="name" :value="level">
                    {{ name }}
                  </option>
                </select>
              </div>
            </section>
          </template>

          <!-- 外部服务管理 -->
          <template v-else-if="active === 'services'">
            <section class="group">
              <h3>Civitai</h3>
              <div class="line">
                <span class="label">Civitai API-KEY</span>
                <span class="status" :class="civitaiConfigured ? 'ok' : 'err'">
                  <Icon :name="civitaiConfigured ? 'ok' : 'error'" />
                  {{ civitaiConfigured
                    ? `已配置（${store.settings.CivitaiApiKey}）`
                    : '未配置' }}
                </span>
                <span class="spacer"></span>
                <button class="btn small" @click="toggleKeyEdit">
                  {{ keyEditing ? '收起' : '配置API-KEY' }}
                </button>
              </div>
              <div v-if="keyEditing" class="line key-edit">
                <span v-if="keyResult" class="status"
                      :class="keyResult.ok ? 'ok' : 'err'">
                  <Icon :name="keyResult.ok ? 'ok' : 'error'" />
                  {{ keyResult.text }}
                </span>
                <span v-else class="spacer"></span>
                <input v-model="keyInput" class="field key-input" type="password"
                       placeholder="粘贴 Civitai API-KEY"
                       @keydown.enter="confirmKey" />
                <button class="btn accent small"
                        :disabled="keyBusy || !keyInput.trim()"
                        @click="confirmKey">确认</button>
              </div>
              <p class="hint">安全起见，建议使用只读权限的API-KEY</p>
              <div class="line">
                <span class="label">Civitai 站点</span>
                <select class="field select site-select"
                        :value="store.settings.CivitaiSiteDomain"
                        @change="setCivitaiSite">
                  <option value="civitai.com">Civitai.com（仅SFW）</option>
                  <option value="civitai.red">Civitai.red（无限制）</option>
                </select>
              </div>
            </section>
          </template>

          <!-- 下载 -->
          <template v-else-if="active === 'downloads'">
            <section class="group">
              <h3>连接与重试</h3>
              <div class="line">
                <span class="label">同时下载数</span>
                <input class="field num" type="number" min="1" max="16"
                       :value="store.settings.DownloadMaxConcurrent"
                       @change="setNumber('DownloadMaxConcurrent', $event, 1, 16)" />
                <span class="muted small">范围：1-16</span>
              </div>
              <div class="line">
                <span class="label">单个下载最大连接数</span>
                <input class="field num" type="number" min="1" max="16"
                       :value="store.settings.DownloadMaxConnections"
                       @change="setNumber('DownloadMaxConnections', $event, 1, 16)" />
                <span class="muted small">范围：1-16</span>
              </div>
              <div class="line">
                <span class="label">最大重试数</span>
                <input class="field num" type="number" min="0" max="10000"
                       :value="store.settings.DownloadMaxRetries"
                       @change="setNumber('DownloadMaxRetries', $event, 0, 10000)" />
                <span class="muted small">0 = 无限制</span>
              </div>
              <div class="line">
                <span class="label">重试间隔</span>
                <input class="field num" type="number" min="5" max="60"
                       :value="store.settings.DownloadRetryInterval"
                       @change="setNumber('DownloadRetryInterval', $event, 5, 60)" />
                <span class="muted">秒（范围：5-60）</span>
              </div>
              <div class="line">
                <span class="label">下载间隔时间</span>
                <input class="field num" type="number" min="0" max="60"
                       :value="store.settings.DownloadInterval"
                       @change="setNumber('DownloadInterval', $event, 0, 60)" />
                <span class="muted">秒（0 = 无间隔，最高 60）</span>
              </div>
            </section>
          </template>

          <!-- 系统与性能 -->
          <template v-else-if="active === 'system'">
            <section class="group">
              <h3>缩略图</h3>
              <div class="line">
                <span class="label">缩略图短边长度</span>
                <input class="field num" type="number" min="64" max="1024"
                       :value="store.settings.ThumbnailShortSideSize"
                       @change="setNumber('ThumbnailShortSideSize', $event, 64, 1024)" />
                <span class="muted">px</span>
              </div>
              <div class="line">
                <span class="label">缩略图缓存占用</span>
                <span class="value">{{ formatBytes(cacheBytes) }} · {{ cacheFiles }} 个文件</span>
                <button class="btn small danger-solid" :disabled="cacheBusy"
                        @click="clearCache">清空缩略图缓存</button>
              </div>
            </section>

            <section class="group">
              <h3>数据库</h3>
              <div class="line">
                <span class="label">空闲合并 WAL</span>
                <input class="field num" type="number" min="0" max="1440"
                       :value="store.settings.DatabaseIdleCheckpointMinutes"
                       @change="setNumber('DatabaseIdleCheckpointMinutes', $event, 0, 1440)" />
                <span class="muted">分钟</span>
                <span class="muted small">0 = 关闭。修改后重启程序生效</span>
              </div>
            </section>

            <section class="group">
              <h3>代理</h3>
              <p class="hint">访问第三方服务时使用代理</p>
              <div class="line">
                <span class="label">启用代理</span>
                <div class="switch" :class="{ on: proxyDraft.ProxyEnabled }"
                     @click="proxyDraft.ProxyEnabled = !proxyDraft.ProxyEnabled"></div>
              </div>
              <div class="line">
                <span class="label">代理类型</span>
                <select v-model="proxyDraft.ProxyType" class="field select"
                        :disabled="!proxyDraft.ProxyEnabled">
                  <option value="http">HTTP</option>
                  <option value="socks5">SOCKS5</option>
                </select>
              </div>
              <div class="line">
                <span class="label">主机</span>
                <input v-model="proxyDraft.ProxyHost" class="field"
                       :disabled="!proxyDraft.ProxyEnabled" placeholder="127.0.0.1" />
              </div>
              <div class="line">
                <span class="label">端口</span>
                <input v-model.number="proxyDraft.ProxyPort" class="field num"
                       type="number" min="0" max="65535"
                       :disabled="!proxyDraft.ProxyEnabled" />
              </div>
              <div class="line">
                <span class="label">用户名</span>
                <input v-model="proxyDraft.ProxyUsername" class="field"
                       :disabled="!proxyDraft.ProxyEnabled" />
              </div>
              <div class="line">
                <span class="label">密码</span>
                <input v-model="proxyDraft.ProxyPassword" class="field"
                       type="password" :disabled="!proxyDraft.ProxyEnabled" />
              </div>
              <div class="line proxy-actions">
                <span class="spacer"></span>
                <button class="btn small" :disabled="proxyBusy"
                        @click="fillSystemProxy">从系统获取代理配置</button>
                <button class="btn accent small" :disabled="proxyBusy"
                        @click="applyProxy">应用配置</button>
                <button class="btn small" :disabled="proxyBusy"
                        @click="runProxyTest">测试连接</button>
              </div>
              <div v-if="proxyTest" class="test-steps">
                <div v-for="step in proxyTest.steps" :key="step.name"
                     class="status" :class="step.ok ? 'ok' : 'err'">
                  <Icon :name="step.ok ? 'ok' : 'error'" />
                  <span>{{ step.name }}：{{ step.message }}（{{ step.ms }}ms）</span>
                </div>
              </div>
            </section>
          </template>

          <!-- 关于 -->
          <template v-else>
            <section class="group">
              <h3>版本</h3>
              <div class="line">
                <span class="label">软件版本</span>
                <span class="value">{{ store.programVersion || '—' }}</span>
              </div>
              <div class="line">
                <span class="label">数据库版本</span>
                <span class="value">{{ store.dbVersion || '—' }}</span>
              </div>
            </section>

            <section class="group">
              <h3>状态</h3>
              <div class="line">
                <span class="label">只读模式</span>
                <span class="value">{{ store.readOnly ? '是' : '否' }}</span>
              </div>
            </section>
          </template>
        </div>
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
  padding: 28px;
}

.modal {
  width: min(1040px, calc(100vw - 56px));
  height: min(760px, calc(100vh - 56px));
  background: #1b1b1b;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.title-lg {
  flex: none;
  height: 52px;
  font-size: 20px;
  font-weight: 600;
}

.layout {
  flex: 1;
  min-height: 0;
  display: flex;
  border-top: 1px solid var(--border);
}

.sidebar {
  flex: none;
  width: 210px;
  padding: 12px 8px;
  border-right: 1px solid var(--border);
  background: var(--bg-elevated);
  overflow-y: auto;
}

.nav-item {
  display: block;
  width: 100%;
  margin-bottom: 4px;
  padding: 10px 14px;
  background: transparent;
  border: 1px solid transparent;
  color: var(--text-dim);
  font-size: 13px;
  text-align: left;
}

.nav-item:hover {
  background: var(--control);
  color: var(--text);
}

.nav-item.active {
  background: var(--accent-soft);
  border-color: var(--accent);
  color: #fff;
}

.content {
  flex: 1;
  min-width: 0;
  padding: 18px 22px;
  overflow-y: auto;
}

.group {
  margin-bottom: 16px;
  padding: 14px 18px 10px;
  border: 1px solid var(--border);
  background: var(--bg-elevated);
}

.group h3 {
  margin: 0 0 8px;
  font-size: 14px;
  font-weight: 600;
  color: #e2e2e2;
}

.line {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 42px;
  padding: 6px 0;
}

.line + .line,
.line + .field-block,
.field-block + .line,
.field-block + .field-block {
  border-top: 1px solid var(--border);
}

.field-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 0;
}

.label {
  min-width: 150px;
  color: var(--text-dim);
  font-size: 13px;
}

.value {
  color: var(--text);
  font-size: 13px;
}

.slider-input {
  display: flex;
  align-items: center;
  flex: 1;
  gap: 10px;
}

.slider-input .range-slider {
  flex: 1;
  min-width: 160px;
  max-width: 380px;
}

.num {
  width: 100px;
}

.select {
  width: 180px;
}

.site-select {
  width: 220px;
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.small {
  font-size: 12px;
}

.status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  overflow-wrap: anywhere;
}

.status :deep(.app-icon) {
  flex: none;
  width: 16px;
  height: 16px;
}

.status.ok {
  color: var(--ok);
}

.status.err {
  color: var(--danger);
}

.key-edit {
  flex-wrap: wrap;
}

.key-input {
  flex: 1;
  min-width: 220px;
}

.hint {
  margin: 0 0 6px;
  color: var(--text-faint);
  font-size: 12px;
}

.proxy-actions {
  flex-wrap: wrap;
}

.test-steps {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 4px 0 8px;
}
</style>
