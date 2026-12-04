<script setup lang="ts">
import { computed, inject, ref } from 'vue'
import { Motion } from 'motion-v'
import { ArrowUpRight } from 'lucide-vue-next'
import { consoleContext } from '../../app/context'
import { capabilityLabels, cpuUsage, isReading } from '../../shared/components/format'
import { readStoredKey } from '../../shared/auth/storedKey'

interface CatalogEntry {
  alias: string
  key: string
  href: string
  shown: string
  label: string
  kind: string
}

const emit = defineEmits<{
  navigate: [hash: string]
  inspectModel: [key: string]
}>()

const context = inject(consoleContext)
const monitor = context?.monitor

const promptDraft = ref('')
const selectedChatModel = ref('')

const snapshot = computed(() => monitor?.snapshot.value ?? null)
const publicOverview = computed(() => monitor?.publicOverview.value ?? null)
const system = computed(() => snapshot.value?.system ?? publicOverview.value?.system ?? null)

const cpu = computed(() => {
  const val = cpuUsage(system.value)
  return isReading(val) ? val : null
})
const memory = computed(() => system.value?.memory ?? null)
const memPct = computed(() => {
  if (!memory.value || !isReading(memory.value.used_gb) || !isReading(memory.value.total_gb) || memory.value.total_gb <= 0) return null
  return (memory.value.used_gb / memory.value.total_gb) * 100
})
const loadText = computed(() => {
  const avg = system.value?.load_avg
  if (!avg?.length) return '—'
  return avg.map(v => (isReading(v) ? v.toFixed(2) : '—')).join(' / ')
})

const models = computed(() => snapshot.value?.models ?? [])
const chatModels = computed(() => models.value.filter(m => m.capabilities.includes('chat') && m.routing.available !== false))
const activeModelKey = computed(() => selectedChatModel.value || chatModels.value[0]?.key || '')
const onlineCount = computed(() => {
  if (snapshot.value) return models.value.filter(m => m.availability.state === 'healthy').length
  return publicOverview.value?.model_count ?? null
})
const totalCount = computed(() => snapshot.value ? models.value.length : (publicOverview.value?.model_count ?? null))
const activeTraffic = computed(() => {
  const lanes = snapshot.value?.lanes ?? publicOverview.value?.lanes ?? {}
  return Object.values(lanes).reduce((sum, l) => sum + (l?.active || 0), 0)
})

function readInjectedCatalog(): CatalogEntry[] {
  const el = document.getElementById('gateway-catalog')
  if (!el?.textContent) return []
  try {
    const parsed = JSON.parse(el.textContent)
    return Array.isArray(parsed) ? parsed : []
  } catch {
    return []
  }
}

const injectedCatalog = readInjectedCatalog()

const mountedDock = computed<CatalogEntry[]>(() => {
  if (injectedCatalog.length) {
    return injectedCatalog.filter(item => !['mcp', 'monitor', 'agents'].includes(item.kind))
  }
  const rows: CatalogEntry[] = []
  for (const app of snapshot.value?.apps ?? []) {
    if (app.kind === 'monitor' || app.kind === 'agents') continue
    rows.push({
      alias: app.alias,
      key: app.key,
      href: app.href,
      shown: app.href,
      label: app.kind === 'knowledge' ? '知识库' : app.kind === 'video' ? '视频库' : '已挂载应用',
      kind: app.kind,
    })
  }
  for (const svc of snapshot.value?.services ?? []) {
    rows.push({
      alias: svc.alias,
      key: svc.key,
      href: svc.upstream,
      shown: svc.endpoint,
      label: '外部服务',
      kind: 'proxy',
    })
  }
  return rows.sort((a, b) => a.alias.localeCompare(b.alias, 'zh-CN'))
})

const starters = [
  '帮我用 Python 写一个异步限流队列',
  '对比分析当前主流本地量化方案 Q4_K_M 与 Q8_0',
  '把一段技术文档提炼成三点核心架构结论',
]

function launchChat(text?: string) {
  const prompt = (text ?? promptDraft.value).trim()
  const params = new URLSearchParams()
  if (activeModelKey.value) params.set('model', activeModelKey.value)
  if (prompt) params.set('prompt', prompt)
  const qs = params.toString()
  promptDraft.value = ''
  emit('navigate', qs ? `#/chat?${qs}` : '#/chat')
}

function openDockItem(entry: CatalogEntry, event: MouseEvent) {
  if (!entry.href.startsWith('/services/')) return
  const key = readStoredKey().trim()
  if (!key || key.length > 8192 || /[\r\n]/.test(key)) return
  event.preventDefault()
  fetch(entry.href, { headers: { Authorization: `Bearer ${key}` }, credentials: 'same-origin' })
    .finally(() => { location.href = entry.href })
}

function padIdx(i: number) {
  return String(i + 1).padStart(2, '0')
}
</script>

<template>
  <main class="studio-home" aria-label="本地 AI 指挥台">
    <!-- Editorial Hero Header -->
    <header class="studio-hero">
      <div class="studio-hero-copy">
        <div class="studio-eyebrow mono">
          <span class="eyebrow-square" aria-hidden="true" />
          <span>LOCAL INFERENCE · STUDIO GATEWAY</span>
        </div>
        <h1>本地算力指挥台<span class="studio-cursor" aria-hidden="true" /></h1>
        <p class="studio-lead">
          统一调度本机推理模型、实时硬件遥测、MCP 工具中枢与 3D 探员大厅。全离线运行，零外部依赖。
        </p>
      </div>
      <div class="studio-hero-actions">
        <button type="button" class="studio-btn studio-btn--primary" @click="emit('navigate', '#/chat')">
          <span>新建对话</span>
          <ArrowUpRight :size="15" :stroke-width="2" />
        </button>
        <button type="button" class="studio-btn studio-btn--outline" @click="emit('navigate', '#/guide')">
          <span>接口文档</span>
        </button>
      </div>
    </header>

    <!-- 4-Column Architectural Stats Strip + Timeline Ruler Ticks -->
    <Motion
      tag="section"
      :initial="{ opacity: 0, y: 8 }"
      :animate="{ opacity: 1, y: 0 }"
      :transition="{ duration: 0.24 }"
      class="studio-stats-wrap"
      aria-label="实时算力总览"
    >
      <div class="studio-stats">
        <button type="button" class="studio-stat" @click="emit('navigate', '#/monitor')">
          <div class="studio-stat-val mono">
            {{ onlineCount ?? '—' }}<span v-if="totalCount !== null" class="studio-stat-sub"> / {{ totalCount }}</span>
          </div>
          <div class="studio-stat-label mono">MODELS ONLINE</div>
        </button>

        <button type="button" class="studio-stat" @click="emit('navigate', '#/monitor')">
          <div class="studio-stat-val mono">
            {{ memory && isReading(memory.used_gb) ? memory.used_gb.toFixed(1) : '—' }}
            <span v-if="memory && isReading(memory.total_gb)" class="studio-stat-sub">/ {{ memory.total_gb.toFixed(0) }} GB</span>
          </div>
          <div class="studio-stat-label mono">
            UNIFIED RAM <span v-if="memPct !== null">· {{ memPct.toFixed(1) }}%</span>
          </div>
        </button>

        <button type="button" class="studio-stat" @click="emit('navigate', '#/monitor')">
          <div class="studio-stat-val mono">
            {{ cpu !== null ? cpu.toFixed(1) : '—' }}<span v-if="cpu !== null" class="studio-stat-sub">%</span>
          </div>
          <div class="studio-stat-label mono">CPU · LOAD {{ loadText }}</div>
        </button>

        <button type="button" class="studio-stat" @click="emit('navigate', '#/monitor')">
          <div class="studio-stat-val mono" :class="{ 'is-signal': activeTraffic > 0 }">
            {{ activeTraffic }}
          </div>
          <div class="studio-stat-label mono">ACTIVE REQUESTS · 详细遥测 ↗</div>
        </button>
      </div>
      <div class="ruler-ticks" aria-hidden="true" />
    </Motion>

    <!-- Main 2-Column Editorial Stage (7fr / 5fr) -->
    <section class="studio-stage-grid" aria-label="核心工作区">
      <!-- Left: Omni-Prompt Studio Frame -->
      <article class="studio-frame">
        <div class="studio-frame-bar">
          <span class="studio-frame-kicker mono">
            <span class="eyebrow-square" aria-hidden="true" />
            01 · OMNI PROMPT
          </span>
          <select
            v-if="chatModels.length"
            :value="activeModelKey"
            class="studio-select mono"
            aria-label="选择快捷对话模型"
            @change="selectedChatModel = ($event.target as HTMLSelectElement).value"
          >
            <option v-for="m in chatModels" :key="m.key" :value="m.key">{{ m.alias }}</option>
          </select>
          <span v-else class="studio-frame-meta mono">LOCAL READY</span>
        </div>

        <div class="studio-frame-body">
          <h2>直接向本地模型提问</h2>
          <p class="studio-desc">输入指令回车，立即打开全离线流式对话与实时推理遥测分屏。</p>

          <form class="studio-prompt-form" @submit.prevent="launchChat()">
            <input
              v-model="promptDraft"
              type="text"
              placeholder="输入问题、代码需求或任务指令，按 Enter 直接开始…"
              aria-label="快捷提问输入"
            />
            <button type="submit" class="studio-btn studio-btn--primary studio-btn--sm">
              <span>发起对话</span>
              <ArrowUpRight :size="14" :stroke-width="2" />
            </button>
          </form>

          <div class="studio-starters">
            <button
              v-for="(item, idx) in starters"
              :key="item"
              type="button"
              class="studio-starter-row"
              @click="launchChat(item)"
            >
              <span class="studio-starter-num mono">{{ padIdx(idx) }}</span>
              <span class="studio-starter-txt">{{ item }}</span>
              <ArrowUpRight :size="13" class="studio-row-arrow" />
            </button>
          </div>
        </div>
      </article>

      <!-- Right: Models Index + Workspaces Directory -->
      <div class="studio-side-col">
        <article class="studio-frame">
          <div class="studio-frame-bar">
            <span class="studio-frame-kicker mono">02 · ACTIVE MODELS</span>
            <button type="button" class="studio-inline-link mono" @click="emit('navigate', '#/monitor')">
              ALL ({{ models.length }}) ↗
            </button>
          </div>

          <div v-if="models.length" class="studio-model-rows">
            <button
              v-for="m in models.slice(0, 6)"
              :key="m.key"
              type="button"
              class="studio-model-row"
              @click="emit('inspectModel', m.key)"
            >
              <span class="studio-dot" :class="m.availability.state === 'healthy' ? 'is-ok' : 'is-warn'" />
              <span class="studio-model-name">{{ m.alias }}</span>
              <span class="studio-model-cap mono">{{ m.capabilities.map(c => capabilityLabels[c] || c).join(' / ') }}</span>
              <ArrowUpRight :size="13" class="studio-row-arrow" />
            </button>
          </div>
          <p v-else class="studio-empty">等待连接网关模型目录…</p>
        </article>

        <!-- Compact 2-Column Studio Sub-Modules -->
        <div class="studio-submodules">
          <button type="button" class="studio-sub-card" @click="emit('navigate', '#/mcp')">
            <div class="studio-sub-head mono">
              <span>03 · MCP HUB</span>
              <ArrowUpRight :size="14" />
            </div>
            <strong>工具中枢管理</strong>
            <span>Streamable HTTP · :8899</span>
          </button>

          <button type="button" class="studio-sub-card" @click="emit('navigate', '#/agents')">
            <div class="studio-sub-head mono">
              <span>04 · 3D AGENTS HQ</span>
              <ArrowUpRight :size="14" />
            </div>
            <strong>AI 探员总部</strong>
            <span>Claude Code / Codex 实时 3D</span>
          </button>
        </div>
      </div>
    </section>

    <!-- Open Editorial Mounted Apps & External Services Index -->
    <section v-if="mountedDock.length" class="studio-dock" aria-label="已挂载应用与外部服务">
      <div class="studio-dock-head">
        <div class="studio-dock-title">
          <span class="eyebrow-square" aria-hidden="true" />
          <h2 class="mono">MOUNTED APPS &amp; EXTERNAL SERVICES</h2>
          <span class="studio-dock-count mono">{{ mountedDock.length }}</span>
        </div>
        <span class="studio-dock-note mono">SORTED BY ALIAS · GATEWAY PATHS ONLY</span>
      </div>

      <div class="studio-dock-grid">
        <a
          v-for="(entry, idx) in mountedDock"
          :key="`${entry.kind}-${entry.key}`"
          :href="entry.href"
          class="studio-dock-item"
          @click="openDockItem(entry, $event)"
        >
          <div class="studio-dock-top mono">
            <span class="studio-dock-num">{{ padIdx(idx) }}</span>
            <span class="studio-dock-kind">{{ entry.label }}</span>
            <ArrowUpRight :size="14" class="studio-dock-arrow" />
          </div>
          <strong class="studio-dock-name">{{ entry.alias }}</strong>
          <code class="studio-dock-path mono">{{ entry.shown }}</code>
        </a>
      </div>
    </section>
  </main>
</template>

<style scoped>
.studio-home {
  max-width: 1240px;
  margin: 0 auto;
  padding: 36px 32px 72px;
}

.studio-hero {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
  flex-wrap: wrap;
  padding-bottom: 28px;
}
.studio-hero-copy {
  max-width: 680px;
}
.studio-eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.12em;
  color: var(--muted);
}
.studio-hero h1 {
  margin-top: 10px;
  font-size: clamp(30px, 3.6vw, 44px);
  font-weight: 700;
  letter-spacing: -0.04em;
  line-height: 1.08;
  color: var(--text);
}
.studio-lead {
  margin-top: 12px;
  font-size: 14px;
  line-height: 1.65;
  color: var(--muted);
}
.studio-hero-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.studio-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  min-height: 40px;
  padding: 0 18px;
  border-radius: var(--radius-md);
  font-size: 13.5px;
  font-weight: 600;
  white-space: nowrap;
}
.studio-btn--sm {
  min-height: 36px;
  padding: 0 14px;
  font-size: 13px;
}
.studio-btn--primary {
  background: var(--accent);
  border: 1px solid var(--accent);
  color: var(--accent-fg);
}
.studio-btn--primary:hover {
  background: var(--accent-hover);
  border-color: var(--accent-hover);
}
.studio-btn--outline {
  background: transparent;
  border: 1px solid var(--line-strong);
  color: var(--text);
}
.studio-btn--outline:hover {
  background: var(--panel-hover);
  border-color: var(--text-secondary);
}

/* 4-Column Architectural Stats Bar */
.studio-stats-wrap {
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
  margin-bottom: 32px;
}
.studio-stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
}
.studio-stat {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  padding: 20px 20px 18px;
  border: 0;
  border-right: 1px solid var(--line);
  border-radius: 0;
  background: transparent;
  text-align: left;
  transition: background-color 0.14s ease;
}
.studio-stat:last-child {
  border-right: 0;
}
.studio-stat:hover {
  background: var(--panel);
}
.studio-stat-val {
  font-size: clamp(22px, 2.3vw, 28px);
  font-weight: 700;
  letter-spacing: -0.03em;
  color: var(--text);
  line-height: 1.1;
}
.studio-stat-val.is-signal {
  color: var(--signal);
}
.studio-stat-sub {
  font-size: 13px;
  font-weight: 500;
  color: var(--muted);
}
.studio-stat-label {
  font-size: 10.5px;
  letter-spacing: 0.08em;
  color: var(--muted);
}

/* 2-Column Editorial Stage */
.studio-stage-grid {
  display: grid;
  grid-template-columns: minmax(0, 7fr) minmax(0, 5fr);
  gap: 20px;
  align-items: start;
}
.studio-frame {
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  background: var(--panel);
  overflow: hidden;
}
.studio-frame-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 18px;
  border-bottom: 1px solid var(--line);
  background: var(--bg-subtle);
}
.studio-frame-kicker {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.1em;
  color: var(--muted);
}
.studio-frame-meta {
  font-size: 10.5px;
  color: var(--muted-soft);
  letter-spacing: 0.08em;
}
.studio-select {
  max-width: 240px;
  padding: 4px 10px;
  border-radius: var(--radius-xs);
  border: 1px solid var(--line-strong);
  background: var(--panel);
  color: var(--text);
  font-size: 11.5px;
}
.studio-inline-link {
  border: 0;
  background: transparent;
  padding: 2px 4px;
  font-size: 11px;
  color: var(--muted);
}
.studio-inline-link:hover {
  color: var(--text);
}

.studio-frame-body {
  padding: 22px 20px 20px;
}
.studio-frame-body h2 {
  font-size: 20px;
  font-weight: 650;
  letter-spacing: -0.025em;
  color: var(--text);
}
.studio-desc {
  margin-top: 6px;
  font-size: 13px;
  color: var(--muted);
  line-height: 1.6;
}
.studio-prompt-form {
  margin-top: 18px;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 6px 6px 14px;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-md);
  background: var(--bg-subtle);
  transition: border-color 0.15s ease;
}
.studio-prompt-form:focus-within {
  border-color: var(--signal);
}
.studio-prompt-form input {
  flex: 1;
  min-width: 0;
  border: 0;
  background: transparent;
  color: var(--text);
  font-size: 13.5px;
  padding: 6px 0;
}
.studio-prompt-form input::placeholder {
  color: var(--muted-soft);
}
.studio-prompt-form input:focus-visible {
  outline: none;
}

.studio-starters {
  margin-top: 18px;
  border-top: 1px solid var(--line-soft);
}
.studio-starter-row {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 11px 4px;
  border: 0;
  border-bottom: 1px solid var(--line-soft);
  border-radius: 0;
  background: transparent;
  text-align: left;
  font-size: 13px;
  color: var(--text-secondary);
}
.studio-starter-row:last-child {
  border-bottom: 0;
}
.studio-starter-row:hover {
  color: var(--text);
}
.studio-starter-row:hover .studio-starter-num,
.studio-starter-row:hover .studio-row-arrow {
  color: var(--signal);
}
.studio-starter-num {
  font-size: 11px;
  color: var(--muted-soft);
  flex-shrink: 0;
}
.studio-starter-txt {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.studio-row-arrow {
  color: var(--muted-soft);
  flex-shrink: 0;
  transition: transform 0.14s ease, color 0.14s ease;
}
.studio-starter-row:hover .studio-row-arrow,
.studio-model-row:hover .studio-row-arrow {
  transform: translate(1px, -1px);
  color: var(--signal);
}

.studio-side-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.studio-model-rows {
  display: flex;
  flex-direction: column;
}
.studio-model-row {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 11px 18px;
  border: 0;
  border-bottom: 1px solid var(--line-soft);
  border-radius: 0;
  background: transparent;
  text-align: left;
  font-size: 13px;
}
.studio-model-row:last-child {
  border-bottom: 0;
}
.studio-model-row:hover {
  background: var(--panel-hover);
}
.studio-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
  background: var(--muted-soft);
}
.studio-dot.is-ok {
  background: var(--green);
}
.studio-dot.is-warn {
  background: var(--amber);
}
.studio-model-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 550;
  color: var(--text);
}
.studio-model-cap {
  font-size: 11px;
  color: var(--muted);
  flex-shrink: 0;
}
.studio-empty {
  padding: 24px 18px;
  font-size: 12.5px;
  color: var(--muted);
}

.studio-submodules {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.studio-sub-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  padding: 16px;
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  background: var(--panel);
  text-align: left;
  transition: border-color 0.14s ease, background-color 0.14s ease;
}
.studio-sub-card:hover {
  border-color: var(--line-strong);
  background: var(--panel-raised);
}
.studio-sub-head {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 10.5px;
  letter-spacing: 0.08em;
  color: var(--muted);
}
.studio-sub-card:hover .studio-sub-head svg {
  color: var(--signal);
}
.studio-sub-card strong {
  font-size: 15px;
  font-weight: 650;
  color: var(--text);
}
.studio-sub-card > span:last-child {
  font-size: 12px;
  color: var(--muted);
}

/* Open Editorial Mounted Apps Index */
.studio-dock {
  margin-top: 44px;
}
.studio-dock-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--line);
}
.studio-dock-title {
  display: inline-flex;
  align-items: center;
  gap: 9px;
}
.studio-dock-title h2 {
  font-size: 11.5px;
  font-weight: 650;
  letter-spacing: 0.12em;
  color: var(--text-secondary);
}
.studio-dock-count {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: var(--radius-xs);
  border: 1px solid var(--line);
  background: var(--panel);
  color: var(--muted);
}
.studio-dock-note {
  font-size: 10.5px;
  letter-spacing: 0.08em;
  color: var(--muted-soft);
}
.studio-dock-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  border-bottom: 1px solid var(--line);
}
.studio-dock-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 18px 20px;
  border-right: 1px solid var(--line);
  border-bottom: 1px solid var(--line-soft);
  transition: background-color 0.14s ease;
}
.studio-dock-item:nth-child(3n) {
  border-right: 0;
}
.studio-dock-item:hover {
  background: var(--panel);
}
.studio-dock-top {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 10.5px;
  color: var(--muted);
}
.studio-dock-num {
  color: var(--muted-soft);
}
.studio-dock-kind {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.studio-dock-arrow {
  color: var(--muted-soft);
  transition: color 0.14s ease, transform 0.14s ease;
}
.studio-dock-item:hover .studio-dock-arrow {
  color: var(--signal);
  transform: translate(1px, -1px);
}
.studio-dock-name {
  font-size: 15px;
  font-weight: 650;
  color: var(--text);
  letter-spacing: -0.015em;
}
.studio-dock-path {
  font-size: 11.5px;
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@media (max-width: 1080px) {
  .studio-stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .studio-stat:nth-child(2n) {
    border-right: 0;
  }
  .studio-stat:nth-child(-n+2) {
    border-bottom: 1px solid var(--line);
  }
  .studio-stage-grid {
    grid-template-columns: 1fr;
  }
  .studio-dock-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .studio-dock-item:nth-child(3n) {
    border-right: 1px solid var(--line);
  }
  .studio-dock-item:nth-child(2n) {
    border-right: 0;
  }
}
@media (max-width: 640px) {
  .studio-home {
    padding: 20px 16px 48px;
  }
  .studio-prompt-form {
    flex-direction: column;
    align-items: stretch;
    padding: 10px;
  }
  .studio-submodules {
    grid-template-columns: 1fr;
  }
  .studio-dock-grid {
    grid-template-columns: 1fr;
  }
  .studio-dock-item {
    border-right: 0 !important;
    padding-inline: 4px;
  }
}
</style>
