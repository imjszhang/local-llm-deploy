<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { DialogContent, DialogOverlay, DialogPortal, DialogRoot, DialogTitle } from 'reka-ui'
import { Search } from 'lucide-vue-next'
import type { MonitorApp, MonitorModel } from '../../features/monitor/api/types'
import type { AccentPreset, ThemeMode } from '../theme/useTheme'

export interface PaletteItem {
  id: string
  group: string
  title: string
  hint?: string
  keywords?: string
  run: () => void
}

const props = defineProps<{
  open: boolean
  theme: ThemeMode
  accent: AccentPreset
  models: MonitorModel[]
  apps: MonitorApp[]
}>()

const emit = defineEmits<{
  close: []
  toggleTheme: []
  setAccent: [preset: AccentPreset]
  navigate: [hash: string]
  inspectModel: [key: string]
  refresh: []
}>()

const query = ref('')
const activeIndex = ref(0)
const inputEl = ref<HTMLInputElement>()

const items = computed<PaletteItem[]>(() => {
  const list: PaletteItem[] = [
    { id: 'nav-home', group: '工作区', title: '应用首页 · Bento 指挥舱', hint: '#/home', keywords: 'home gateway bento 首页 网关', run: () => emit('navigate', '#/home') },
    { id: 'nav-monitor', group: '工作区', title: '运行监控仪表盘', hint: '#/monitor', keywords: 'monitor system cpu memory 监控', run: () => emit('navigate', '#/monitor') },
    { id: 'nav-chat', group: '工作区', title: '模型对话工作台', hint: '#/chat', keywords: 'chat llm playground 对话 聊天', run: () => emit('navigate', '#/chat') },
    { id: 'nav-mcp', group: '工作区', title: 'MCP Hub 工具中枢', hint: '#/mcp', keywords: 'mcp hub tools comfyui 工具', run: () => emit('navigate', '#/mcp') },
    { id: 'nav-agents', group: '工作区', title: 'AI 探员总部 (3D)', hint: '#/agents', keywords: 'agents 3d claude codex 探员', run: () => emit('navigate', '#/agents') },
    { id: 'nav-guide', group: '工作区', title: '交互式接口文档', hint: '#/guide', keywords: 'api docs guide 文档 接口', run: () => emit('navigate', '#/guide') },
  ]

  for (const app of props.apps) {
    if (app.kind === 'monitor' || app.kind === 'agents') continue
    list.push({
      id: `app-${app.key}`,
      group: '挂载应用',
      title: app.alias,
      hint: app.href,
      keywords: `${app.key} ${app.kind}`,
      run: () => { location.href = app.href },
    })
  }

  for (const model of props.models) {
    if (model.capabilities.includes('chat') && model.routing.available !== false) {
      list.push({
        id: `chat-${model.key}`,
        group: '快速对话',
        title: `与 ${model.alias} 对话`,
        hint: model.backend,
        keywords: `chat model ${model.key} ${model.backend}`,
        run: () => emit('navigate', `#/chat?model=${encodeURIComponent(model.key)}`),
      })
    }
    list.push({
      id: `inspect-${model.key}`,
      group: '模型详情',
      title: model.alias,
      hint: model.key,
      keywords: `inspect model ${model.key} ${model.backend}`,
      run: () => emit('inspectModel', model.key),
    })
  }

  list.push(
    {
      id: 'act-theme',
      group: '外观',
      title: props.theme === 'dark' ? '切换到档案暖纸浅色模式' : '切换到深炭黑编辑室模式',
      hint: 'Theme',
      keywords: 'theme dark light 深色 浅色 暖纸 炭黑 主题',
      run: () => emit('toggleTheme'),
    },
    {
      id: 'act-refresh',
      group: '操作',
      title: '立即刷新监控快照',
      hint: 'Refresh',
      keywords: 'refresh reload 刷新',
      run: () => emit('refresh'),
    },
  )

  return list
})

const filtered = computed(() => {
  const q = query.value.trim().toLocaleLowerCase()
  if (!q) return items.value.slice(0, 12)
  return items.value
    .filter(item => `${item.title} ${item.group} ${item.hint || ''} ${item.keywords || ''}`.toLocaleLowerCase().includes(q))
    .slice(0, 14)
})

watch(() => props.open, async (open) => {
  if (!open) return
  query.value = ''
  activeIndex.value = 0
  await nextTick()
  inputEl.value?.focus()
})

watch(filtered, (list) => {
  if (activeIndex.value >= list.length) activeIndex.value = Math.max(0, list.length - 1)
})

function execute(item: PaletteItem) {
  emit('close')
  item.run()
}

function onKeydown(event: KeyboardEvent) {
  if (!props.open) return
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    if (filtered.value.length) activeIndex.value = (activeIndex.value + 1) % filtered.value.length
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    if (filtered.value.length) activeIndex.value = (activeIndex.value - 1 + filtered.value.length) % filtered.value.length
  } else if (event.key === 'Enter') {
    const current = filtered.value[activeIndex.value]
    if (current) {
      event.preventDefault()
      execute(current)
    }
  }
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))
</script>

<template>
  <DialogRoot :open="open" @update:open="val => { if (!val) emit('close') }">
    <DialogPortal>
      <DialogOverlay class="cmdk-backdrop" />
      <DialogContent class="cmdk-panel glass-surface" aria-label="快捷命令面板">
        <DialogTitle class="sr-only">快捷命令面板</DialogTitle>
        <div class="cmdk-search">
          <Search :size="16" :stroke-width="1.65" aria-hidden="true" />
          <input
            ref="inputEl"
            v-model="query"
            type="search"
            placeholder="搜索工作区、模型、外观或操作…"
            aria-label="搜索命令"
          />
          <kbd class="cmdk-kbd">ESC</kbd>
        </div>
        <div class="cmdk-list" role="listbox">
          <button
            v-for="(item, index) in filtered"
            :key="item.id"
            type="button"
            role="option"
            class="cmdk-item"
            :aria-selected="index === activeIndex"
            :class="{ 'is-active': index === activeIndex }"
            @mouseenter="activeIndex = index"
            @click="execute(item)"
          >
            <span class="cmdk-group">{{ item.group }}</span>
            <span class="cmdk-title">{{ item.title }}</span>
            <span v-if="item.hint" class="cmdk-hint mono">{{ item.hint }}</span>
          </button>
          <p v-if="!filtered.length" class="cmdk-empty">没有匹配的命令或模型</p>
        </div>
        <div class="cmdk-footer">
          <span><kbd>↑</kbd><kbd>↓</kbd> 选择</span>
          <span><kbd>↵</kbd> 执行</span>
          <span><kbd>ESC</kbd> 关闭</span>
        </div>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>

<style>
.cmdk-backdrop {
  position: fixed;
  inset: 0;
  z-index: 60;
  background: var(--backdrop);
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
}
.cmdk-panel {
  position: fixed;
  top: min(14vh, 112px);
  left: 50%;
  transform: translateX(-50%);
  z-index: 65;
  width: min(580px, calc(100vw - 32px));
  border-radius: var(--radius-xl);
  border: 1px solid var(--line-strong);
  box-shadow: var(--shadow-lg);
  overflow: hidden;
  animation: cmdk-pop 0.16s cubic-bezier(0.22, 1, 0.36, 1);
}
@keyframes cmdk-pop {
  from {
    opacity: 0;
    transform: translate(-50%, -8px) scale(0.97);
  }
}
.cmdk-search {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 14px 16px;
  border-bottom: 1px solid var(--line);
  color: var(--muted);
}
.cmdk-search input {
  flex: 1;
  min-width: 0;
  border: 0;
  background: transparent;
  color: var(--text);
  font-size: 14px;
  padding: 0;
}
.cmdk-search input::placeholder {
  color: var(--muted-soft);
}
.cmdk-search input:focus-visible {
  outline: none;
}
.cmdk-kbd,
.cmdk-footer kbd {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 20px;
  padding: 1px 5px;
  border-radius: 5px;
  border: 1px solid var(--line);
  background: var(--panel-raised);
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 1.4;
}
.cmdk-list {
  max-height: 360px;
  overflow-y: auto;
  padding: 7px;
  scrollbar-width: thin;
  scrollbar-color: var(--scrollbar) transparent;
}
.cmdk-item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 11px;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text-secondary);
  text-align: left;
  font-size: 13px;
}
.cmdk-item.is-active {
  background: var(--panel-raised);
  border-color: var(--line-strong);
  border-left: 2px solid var(--signal);
  color: var(--text);
}
.cmdk-group {
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 600;
  color: var(--text-secondary);
  background: var(--bg-subtle);
  border: 1px solid var(--line);
  border-radius: var(--radius-xs);
  padding: 1px 6px;
  flex-shrink: 0;
}
.cmdk-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 500;
}
.cmdk-hint {
  font-size: 11px;
  color: var(--muted);
  flex-shrink: 0;
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.cmdk-empty {
  padding: 28px 16px;
  text-align: center;
  color: var(--muted);
  font-size: 12.5px;
}
.cmdk-footer {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 9px 16px;
  border-top: 1px solid var(--line-soft);
  background: var(--bg-subtle);
  color: var(--muted);
  font-size: 11px;
}
.cmdk-footer span {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
</style>
