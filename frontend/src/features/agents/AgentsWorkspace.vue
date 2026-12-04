<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Box, Compass, Eye, ExternalLink, Layers, Radio, Terminal, X } from 'lucide-vue-next'
import { connectAgents } from '../../agents/client'
import { AgentsScene } from '../../agents/scene'
import type { Session, Snapshot } from '../../agents/types'
import type { ThemeMode } from '../../shared/theme/useTheme'

type CameraPreset = 'default' | 'front' | 'top'
type AgentSessionEntry = Session & { agentType: string }

const props = defineProps<{
  theme: ThemeMode
}>()

const viewport = ref<HTMLElement | null>(null)
const status = ref<'connected' | 'disconnected' | 'reconnecting'>('reconnecting')
const preset = ref<CameraPreset>('default')
const selectedId = ref<string | null>(null)
const sessions = ref<AgentSessionEntry[]>([])
const webglError = ref('')

let scene: AgentsScene | null = null
let disconnect: (() => void) | null = null
let resizeObserver: ResizeObserver | null = null

const activeSessions = computed(() => sessions.value.filter((item) => item.state === 'active'))
const archivedCount = computed(() => sessions.value.filter((item) => item.state !== 'active').length)
const selectedSession = computed(() => {
  if (!selectedId.value) return null
  return sessions.value.find((item) => item.session === selectedId.value) ?? scene?.getSessionData(selectedId.value) ?? null
})

const statusLabel = computed(() => {
  if (status.value === 'connected') return '实时同步中'
  if (status.value === 'disconnected') return '连接已断开'
  return '正在连接…'
})

function formatProject(project: string) {
  return project.replace(/^-Users-[^-]+-/, '').replace(/-/g, '/')
}

function agentLabel(agentType: string) {
  if (agentType === 'claude-code') return 'Claude Code'
  if (agentType === 'codex') return 'Codex'
  return agentType || 'Agent'
}

function formatTime(ts: string) {
  if (!ts) return '—'
  const date = new Date(ts)
  return Number.isNaN(date.getTime()) ? ts : date.toLocaleTimeString('zh-CN')
}

function applySnapshot(snapshot: Snapshot) {
  const list: AgentSessionEntry[] = []
  for (const agentState of snapshot.agents) {
    for (const item of agentState.sessions) {
      list.push({ ...item, agentType: agentState.agent })
    }
  }
  list.sort((a, b) => {
    if (a.state !== b.state) return a.state === 'active' ? -1 : 1
    return (Date.parse(String(b.ts || '')) || 0) - (Date.parse(String(a.ts || '')) || 0)
  })
  sessions.value = list
  scene?.applySnapshot(snapshot)
}

function setCamera(next: CameraPreset) {
  preset.value = next
  scene?.setView(next)
}

function selectSession(id: string | null) {
  selectedId.value = id
}

watch(
  () => props.theme,
  (mode) => {
    scene?.setTheme(mode)
  },
)

onMounted(() => {
  const el = viewport.value
  if (el) {
    try {
      scene = new AgentsScene(el)
      scene.setTheme(props.theme)
      scene.onSelectSession = (sessionId: string) => {
        selectedId.value = sessionId
      }
      scene.start()
      if (typeof ResizeObserver !== 'undefined') {
        resizeObserver = new ResizeObserver(() => scene?.resize())
        resizeObserver.observe(el)
      }
    } catch (error) {
      webglError.value = error instanceof Error ? error.message : '当前浏览器不支持 WebGL 3D 渲染。'
    }
  }

  disconnect = connectAgents({
    onSnapshot(snapshot) {
      applySnapshot(snapshot)
    },
    onStatus(nextStatus) {
      status.value = nextStatus
    },
  })
})

onBeforeUnmount(() => {
  disconnect?.()
  disconnect = null
  resizeObserver?.disconnect()
  resizeObserver = null
  scene?.dispose()
  scene = null
})
</script>

<template>
  <section class="agents-workspace" aria-label="AI 探员总部 3D 监控大厅">
    <div ref="viewport" class="agents-canvas" />

    <!-- Top floating HUD -->
    <div class="agents-hud-top">
      <div class="agents-pill agents-pill--title">
        <span class="agents-pill-icon"><Box :size="15" /></span>
        <div class="agents-pill-copy">
          <strong>AI 探员总部</strong>
          <span>3D Spatial HQ · 活跃 {{ activeSessions.length }} · 归档 {{ archivedCount }}</span>
        </div>
      </div>

      <div class="agents-hud-actions">
        <span class="agents-pill agents-pill--status" :class="`is-${status}`">
          <Radio :size="13" />
          <span>{{ statusLabel }}</span>
        </span>
        <a class="agents-pill agents-pill--link" href="/agents/" target="_blank" rel="noopener noreferrer" title="新窗口打开独立全屏版">
          <ExternalLink :size="13" />
          <span>全屏版</span>
        </a>
      </div>
    </div>

    <!-- Active quick roster chips -->
    <div v-if="activeSessions.length" class="agents-roster" aria-label="活跃探员列表">
      <button
        v-for="item in activeSessions.slice(0, 6)"
        :key="item.session"
        type="button"
        class="agents-chip"
        :class="{ 'is-selected': selectedId === item.session }"
        @click="selectSession(item.session)"
      >
        <span class="agents-chip-dot" :class="`is-${item.agentType}`" />
        <span class="agents-chip-name">{{ formatProject(item.project) }}</span>
        <span v-if="item.tool" class="agents-chip-tool">{{ item.tool }}</span>
      </button>
    </div>

    <!-- WebGL fallback notice -->
    <div v-if="webglError" class="agents-center-overlay">
      <div class="agents-idle-pill">
        <Layers :size="15" />
        <span>3D 视图不可用：{{ webglError }}</span>
      </div>
    </div>

    <!-- Empty state -->
    <div v-else-if="sessions.length === 0" class="agents-center-overlay">
      <div class="agents-idle-pill">
        <span class="agents-idle-dot" />
        <span>暂无活跃会话 · 等待 Claude Code / Codex 本地探员接入</span>
      </div>
    </div>

    <!-- Bottom-left camera presets -->
    <div class="agents-camera-bar" role="group" aria-label="相机视角">
      <button type="button" :aria-pressed="preset === 'default'" @click="setCamera('default')">
        <Compass :size="13" /><span>默认视角</span>
      </button>
      <button type="button" :aria-pressed="preset === 'front'" @click="setCamera('front')">
        <Eye :size="13" /><span>正视</span>
      </button>
      <button type="button" :aria-pressed="preset === 'top'" @click="setCamera('top')">
        <Layers :size="13" /><span>俯视</span>
      </button>
    </div>

    <!-- Floating Liquid Glass Session Drawer -->
    <Transition name="agents-drawer">
      <aside v-if="selectedSession" class="agents-drawer" aria-label="探员会话详情">
        <div class="agents-drawer-head">
          <div class="agents-drawer-title">
            <Terminal :size="14" />
            <strong>会话详情</strong>
          </div>
          <button type="button" class="agents-drawer-close" aria-label="关闭详情" @click="selectSession(null)">
            <X :size="15" />
          </button>
        </div>

        <div class="agents-drawer-body">
          <div class="agents-field">
            <span class="agents-field-label">探员类型</span>
            <span class="agents-field-val">{{ agentLabel(selectedSession.agentType) }}</span>
          </div>
          <div class="agents-field">
            <span class="agents-field-label">所属项目</span>
            <span class="agents-field-val">{{ formatProject(selectedSession.project) }}</span>
          </div>
          <div class="agents-field">
            <span class="agents-field-label">当前任务</span>
            <span class="agents-field-val">{{ selectedSession.task || '—' }}</span>
          </div>
          <div class="agents-field">
            <span class="agents-field-label">调用工具</span>
            <span class="agents-field-val">{{ selectedSession.tool || '—' }}</span>
          </div>
          <div v-if="selectedSession.target" class="agents-field">
            <span class="agents-field-label">目标对象</span>
            <code class="agents-field-mono">{{ selectedSession.target }}</code>
          </div>
          <div class="agents-field-row">
            <div class="agents-field">
              <span class="agents-field-label">运行状态</span>
              <span class="agents-state-badge" :class="selectedSession.state === 'active' ? 'is-active' : 'is-archived'">
                {{ selectedSession.state === 'active' ? '活跃中' : '已归档' }}
              </span>
            </div>
            <div class="agents-field">
              <span class="agents-field-label">最后活动</span>
              <span class="agents-field-val mono">{{ formatTime(selectedSession.ts) }}</span>
            </div>
          </div>
          <div class="agents-field">
            <span class="agents-field-label">会话 ID</span>
            <code class="agents-field-mono">{{ selectedSession.session }}</code>
          </div>
        </div>
      </aside>
    </Transition>
  </section>
</template>

<style scoped>
.agents-workspace {
  position: relative;
  height: 100dvh;
  margin: 0;
  border-radius: 0;
  border: 0;
  overflow: hidden;
  background: var(--bg);
}
.agents-canvas {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
}

.agents-hud-top {
  position: absolute;
  top: 16px;
  left: 16px;
  right: 16px;
  z-index: 12;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  pointer-events: none;
}
.agents-hud-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.agents-pill {
  pointer-events: auto;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 7px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--line-strong);
  background: var(--nav-bg);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  color: var(--text);
  font-size: 12px;
  font-weight: 500;
  text-decoration: none;
}
.agents-pill--title {
  border-radius: var(--radius-md);
  padding: 8px 13px;
}
.agents-pill-icon {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border-radius: var(--radius-xs);
  background: var(--signal);
  color: var(--signal-fg);
}
.agents-pill-copy {
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.agents-pill-copy strong {
  font-size: 13px;
  font-weight: 650;
  line-height: 1.2;
}
.agents-pill-copy span {
  font-size: 11px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}
.agents-pill--status.is-connected {
  color: var(--green);
  border-color: var(--green-border);
}
.agents-pill--status.is-reconnecting {
  color: var(--amber);
  border-color: var(--amber-border);
}
.agents-pill--status.is-disconnected {
  color: var(--red);
  border-color: var(--red-border);
}
.agents-pill--link {
  color: var(--text-secondary);
  transition: background 0.15s ease, color 0.15s ease, border-color 0.15s ease;
}
.agents-pill--link:hover {
  background: var(--panel-hover);
  border-color: var(--line-strong);
  color: var(--text);
}

.agents-roster {
  position: absolute;
  top: 76px;
  left: 16px;
  z-index: 12;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  max-width: min(560px, calc(100% - 32px));
  pointer-events: none;
}
.agents-chip {
  pointer-events: auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  border-radius: var(--radius-pill);
  border: 1px solid var(--line);
  background: var(--panel);
  backdrop-filter: var(--glass-blur);
  -webkit-backdrop-filter: var(--glass-blur);
  box-shadow: var(--shadow-sm), var(--glass-rim);
  color: var(--text-secondary);
  font-size: 11.5px;
  font-weight: 500;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease, transform 0.15s ease;
}
.agents-chip:hover {
  background: var(--panel-hover);
  border-color: var(--line-strong);
  color: var(--text);
  transform: translateY(-1px);
}
.agents-chip.is-selected {
  background: var(--accent-soft);
  border-color: var(--accent-border);
  color: var(--text);
}
.agents-chip-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--accent);
}
.agents-chip-dot.is-claude-code {
  background: #e07050;
}
.agents-chip-dot.is-codex {
  background: #8b5cf6;
}
.agents-chip-name {
  max-width: 150px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.agents-chip-tool {
  font-family: "JetBrains Mono", "SFMono-Regular", ui-monospace, monospace;
  font-size: 10.5px;
  padding: 1px 6px;
  border-radius: var(--radius-pill);
  background: var(--panel-raised);
  color: var(--accent);
}

.agents-center-overlay {
  position: absolute;
  inset: 0;
  z-index: 8;
  display: flex;
  align-items: center;
  justify-content: center;
  pointer-events: none;
  padding: 20px;
}
.agents-idle-pill {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  padding: 11px 18px;
  border-radius: var(--radius-pill);
  border: 1px solid var(--line);
  background: var(--panel);
  backdrop-filter: var(--glass-blur);
  -webkit-backdrop-filter: var(--glass-blur);
  color: var(--text-secondary);
  font-size: 13px;
  font-weight: 500;
  box-shadow: var(--shadow-md), var(--glass-rim);
}
.agents-idle-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--accent);
}

.agents-camera-bar {
  position: absolute;
  left: 16px;
  bottom: 16px;
  z-index: 12;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px;
  border-radius: var(--radius-md);
  border: 1px solid var(--line-strong);
  background: var(--nav-bg);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
}
.agents-camera-bar button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 11px;
  border: 1px solid transparent;
  border-radius: var(--radius-xs);
  background: transparent;
  color: var(--muted);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color 0.14s ease, color 0.14s ease, border-color 0.14s ease;
}
.agents-camera-bar button:hover {
  background: var(--panel-hover);
  color: var(--text);
}
.agents-camera-bar button[aria-pressed="true"] {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--accent-fg);
  font-weight: 600;
}

.agents-drawer {
  position: absolute;
  top: 72px;
  right: 16px;
  bottom: 16px;
  z-index: 16;
  width: 320px;
  max-width: calc(100% - 32px);
  border-radius: var(--radius-lg);
  border: 1px solid var(--line-strong);
  background: var(--panel);
  box-shadow: var(--shadow-lg);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.agents-drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px;
  border-bottom: 1px solid var(--line-soft);
}
.agents-drawer-title {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 13.5px;
  color: var(--text);
}
.agents-drawer-title svg {
  color: var(--accent);
}
.agents-drawer-close {
  display: inline-grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border-radius: var(--radius-sm);
  border: 1px solid transparent;
  background: transparent;
  color: var(--muted);
  cursor: pointer;
}
.agents-drawer-close:hover {
  background: var(--panel-hover);
  border-color: var(--line);
  color: var(--text);
}
.agents-drawer-body {
  flex: 1;
  overflow-y: auto;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.agents-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.agents-field-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}
.agents-field-label {
  font-size: 11px;
  font-weight: 550;
  letter-spacing: 0.04em;
  color: var(--muted);
}
.agents-field-val {
  font-size: 13px;
  color: var(--text);
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.agents-field-val.mono {
  font-family: "JetBrains Mono", "SFMono-Regular", ui-monospace, monospace;
  font-size: 12px;
}
.agents-field-mono {
  font-family: "JetBrains Mono", "SFMono-Regular", ui-monospace, monospace;
  font-size: 11.5px;
  padding: 7px 9px;
  border-radius: var(--radius-sm);
  background: var(--panel-inset);
  border: 1px solid var(--line-soft);
  color: var(--text-secondary);
  overflow-wrap: anywhere;
}
.agents-state-badge {
  display: inline-flex;
  align-items: center;
  align-self: flex-start;
  padding: 2px 9px;
  border-radius: var(--radius-pill);
  font-size: 11.5px;
  font-weight: 600;
}
.agents-state-badge.is-active {
  background: var(--green-soft);
  border: 1px solid var(--green-border);
  color: var(--green);
}
.agents-state-badge.is-archived {
  background: var(--panel-raised);
  border: 1px solid var(--line);
  color: var(--muted);
}

.agents-drawer-enter-active,
.agents-drawer-leave-active {
  transition: opacity 0.2s ease, transform 0.22s cubic-bezier(0.22, 1, 0.36, 1);
}
.agents-drawer-enter-from,
.agents-drawer-leave-to {
  opacity: 0;
  transform: translateX(18px);
}

@media (max-width: 900px) {
  .agents-workspace {
    height: calc(100dvh - 52px);
    margin: 0;
    border-radius: 0;
    border: 0;
  }
  .agents-roster {
    top: 72px;
  }
}
</style>
