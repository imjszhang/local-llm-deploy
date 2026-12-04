<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  Activity,
  BookOpen,
  Bot,
  Cpu,
  Home,
  Layers,
  Menu,
  MessageSquare,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Sun,
  X,
} from 'lucide-vue-next'
import type { MonitorApp, PublicOverview, Snapshot } from '../../features/monitor/api/types'
import type { WorkspaceId } from '../../app/router'
import type { AccentPreset, ThemeMode } from '../theme/useTheme'
import { cpuUsage, isReading } from './format'

const props = defineProps<{
  active: WorkspaceId
  theme: ThemeMode
  accent: AccentPreset
  collapsed: boolean
  snapshot: Snapshot | null
  publicOverview: PublicOverview | null
  apps: MonitorApp[]
}>()

const emit = defineEmits<{
  toggleTheme: []
  setAccent: [preset: AccentPreset]
  toggleCollapse: []
  openPalette: []
}>()

const mobileOpen = ref(false)

const navItems: Array<{ id: WorkspaceId; index: string; label: string; href: string; icon: typeof Home }> = [
  { id: 'home', index: '01', label: '应用首页', href: '#/home', icon: Home },
  { id: 'monitor', index: '02', label: '运行监控', href: '#/monitor', icon: Activity },
  { id: 'chat', index: '03', label: '模型对话', href: '#/chat', icon: MessageSquare },
  { id: 'mcp', index: '04', label: 'MCP Hub', href: '#/mcp', icon: Layers },
  { id: 'agents', index: '05', label: 'AI 探员总部', href: '#/agents', icon: Bot },
  { id: 'guide', index: '06', label: '接口说明', href: '#/guide', icon: BookOpen },
]

const accents: Array<{ id: AccentPreset; label: string; swatch: string }> = [
  { id: 'gold', label: '播放头黄', swatch: '#fcd228' },
  { id: 'vermilion', label: '信号朱红', swatch: '#ff5630' },
  { id: 'chalk', label: '纯粹黑白', swatch: '#d6d2c8' },
  { id: 'cobalt', label: '建筑群青', swatch: '#6da8f0' },
]

const system = computed(() => props.snapshot?.system ?? props.publicOverview?.system ?? null)
const cpuPct = computed(() => {
  const val = cpuUsage(system.value)
  return isReading(val) ? Math.round(val) : null
})
const memPct = computed(() => {
  const m = system.value?.memory
  if (!m || !isReading(m.used_gb) || !isReading(m.total_gb) || m.total_gb <= 0) return null
  return Math.min(100, Math.round((m.used_gb / m.total_gb) * 100))
})
const memText = computed(() => {
  const m = system.value?.memory
  if (!m || !isReading(m.used_gb) || !isReading(m.total_gb)) return '—'
  return `${m.used_gb.toFixed(0)}/${m.total_gb.toFixed(0)}G`
})
const onlineModels = computed(() => {
  if (props.snapshot) {
    const ok = props.snapshot.models.filter(m => m.availability.state === 'healthy').length
    return `${ok}/${props.snapshot.models.length}`
  }
  return props.publicOverview?.model_count != null ? `${props.publicOverview.model_count}` : '—'
})
const externalApps = computed(() =>
  props.apps.filter(a => a.kind !== 'monitor' && a.kind !== 'agents').slice(0, 6),
)
</script>

<template>
  <!-- Mobile Architectural Top Bar (<= 900px) -->
  <header class="spatial-mobile-bar">
    <button type="button" class="spatial-icon-btn" aria-label="展开导航菜单" @click="mobileOpen = true">
      <Menu :size="17" :stroke-width="1.6" />
    </button>
    <a class="spatial-mobile-brand" href="#/home">
      <span class="spatial-brand-mark mono" aria-hidden="true">&lt;/&gt;</span>
      <span>Local LLM</span>
    </a>
    <nav class="spatial-mobile-quick" aria-label="快捷切换">
      <a href="#/home" :aria-current="active === 'home' ? 'page' : undefined">首页</a>
      <a href="#/monitor" :aria-current="active === 'monitor' ? 'page' : undefined">监控</a>
      <a href="#/chat" :aria-current="active === 'chat' ? 'page' : undefined">对话</a>
      <a href="#/mcp" :aria-current="active === 'mcp' ? 'page' : undefined">MCP</a>
    </nav>
    <div class="spatial-mobile-actions">
      <button type="button" class="spatial-icon-btn" aria-label="打开快捷命令面板" @click="emit('openPalette')">
        <Search :size="15" :stroke-width="1.6" />
      </button>
      <button
        type="button"
        class="spatial-icon-btn"
        :aria-label="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
        @click="emit('toggleTheme')"
      >
        <Sun v-if="theme === 'dark'" :size="15" :stroke-width="1.6" />
        <Moon v-else :size="15" :stroke-width="1.6" />
      </button>
    </div>
  </header>

  <!-- Mobile Drawer Backdrop -->
  <div v-if="mobileOpen" class="spatial-drawer-backdrop" @click="mobileOpen = false" />

  <!-- Architectural Flush Left Studio Rail -->
  <aside
    class="spatial-sidebar"
    :class="{ 'is-collapsed': collapsed, 'is-mobile-open': mobileOpen }"
    aria-label="主工作台导航"
  >
    <div class="spatial-sidebar-top">
      <a class="spatial-brand" href="#/home" @click="mobileOpen = false">
        <span class="spatial-brand-mark mono" aria-hidden="true">&lt;/&gt;</span>
        <span v-if="!collapsed || mobileOpen" class="spatial-brand-copy">
          <strong>Local LLM</strong>
          <small class="mono">STUDIO NODE</small>
        </span>
      </a>
      <button
        v-if="!mobileOpen"
        type="button"
        class="spatial-icon-btn spatial-collapse-btn"
        :aria-label="collapsed ? '展开侧边栏' : '折叠侧边栏'"
        :title="collapsed ? '展开侧边栏' : '折叠侧边栏'"
        @click="emit('toggleCollapse')"
      >
        <PanelLeftOpen v-if="collapsed" :size="15" :stroke-width="1.6" />
        <PanelLeftClose v-else :size="15" :stroke-width="1.6" />
      </button>
      <button
        v-else
        type="button"
        class="spatial-icon-btn"
        aria-label="关闭导航菜单"
        @click="mobileOpen = false"
      >
        <X :size="16" :stroke-width="1.6" />
      </button>
    </div>

    <button
      type="button"
      class="spatial-search-trigger"
      :class="{ 'is-icon-only': collapsed && !mobileOpen }"
      aria-label="打开快捷命令面板"
      title="快捷跳转 (⌘K)"
      @click="mobileOpen = false; emit('openPalette')"
    >
      <Search :size="14" :stroke-width="1.6" />
      <span v-if="!collapsed || mobileOpen" class="spatial-search-placeholder">快速跳转…</span>
      <kbd v-if="!collapsed || mobileOpen">⌘K</kbd>
    </button>

    <nav class="spatial-nav" aria-label="工作区">
      <p v-if="!collapsed || mobileOpen" class="spatial-nav-group">WORKSPACES</p>
      <a
        v-for="item in navItems"
        :key="item.id"
        :href="item.href"
        class="spatial-nav-item"
        :class="{ 'is-active': active === item.id, 'is-icon-only': collapsed && !mobileOpen }"
        :aria-current="active === item.id ? 'page' : undefined"
        :title="collapsed ? item.label : undefined"
        @click="mobileOpen = false"
      >
        <component :is="item.icon" :size="15" :stroke-width="active === item.id ? 1.9 : 1.55" class="spatial-nav-icon" />
        <span v-if="!collapsed || mobileOpen" class="spatial-nav-label">{{ item.label }}</span>
        <span v-if="(!collapsed || mobileOpen) && active === item.id" class="eyebrow-square" aria-hidden="true" />
        <span v-else-if="!collapsed || mobileOpen" class="spatial-nav-idx mono" aria-hidden="true">{{ item.index }}</span>
      </a>
    </nav>

    <div v-if="externalApps.length && (!collapsed || mobileOpen)" class="spatial-apps-dock">
      <p class="spatial-nav-group">MOUNTED APPS</p>
      <a
        v-for="app in externalApps"
        :key="app.key"
        :href="app.href"
        class="spatial-app-link"
        @click="mobileOpen = false"
      >
        <span
          class="spatial-app-dot"
          :class="app.availability.state === 'healthy' ? 'is-ok' : 'is-warn'"
          aria-hidden="true"
        />
        <span class="spatial-app-name">{{ app.alias }}</span>
        <span class="spatial-app-arrow" aria-hidden="true">↗</span>
      </a>
    </div>

    <div class="spatial-sidebar-footer">
      <!-- Live Mini Telemetry Capsule -->
      <a
        v-if="!collapsed || mobileOpen"
        href="#/monitor"
        class="spatial-telemetry-mini"
        @click="mobileOpen = false"
      >
        <div class="spatial-tele-head">
          <span class="spatial-tele-live"><i />NODE 01</span>
          <span class="mono">{{ onlineModels }} MODELS</span>
        </div>
        <div class="spatial-tele-row">
          <span class="mono">CPU</span>
          <div class="spatial-tele-bar"><span :style="{ width: `${cpuPct ?? 0}%` }" /></div>
          <strong class="mono">{{ cpuPct !== null ? `${cpuPct}%` : '—' }}</strong>
        </div>
        <div class="spatial-tele-row">
          <span class="mono">RAM</span>
          <div class="spatial-tele-bar spatial-tele-bar--blue"><span :style="{ width: `${memPct ?? 0}%` }" /></div>
          <strong class="mono">{{ memText }}</strong>
        </div>
        <div class="ruler-ticks" aria-hidden="true" />
      </a>
      <a v-else href="#/monitor" class="spatial-icon-btn spatial-mini-cpu" title="节点算力状态">
        <Cpu :size="15" :stroke-width="1.6" />
      </a>

      <!-- Accent + Theme Mode Controls -->
      <div class="spatial-prefs" :class="{ 'is-stacked': collapsed && !mobileOpen }">
        <div v-if="!collapsed || mobileOpen" class="spatial-accents" role="group" aria-label="强调色">
          <button
            v-for="preset in accents"
            :key="preset.id"
            type="button"
            class="spatial-swatch"
            :class="{ 'is-selected': accent === preset.id }"
            :style="{ '--swatch': preset.swatch }"
            :aria-label="preset.label"
            :title="preset.label"
            @click="emit('setAccent', preset.id)"
          />
        </div>
        <button
          type="button"
          class="spatial-theme-btn"
          :aria-label="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
          :title="theme === 'dark' ? '切换到档案暖纸浅色模式' : '切换到深炭黑模式'"
          @click="emit('toggleTheme')"
        >
          <Sun v-if="theme === 'dark'" :size="13" :stroke-width="1.7" />
          <Moon v-else :size="13" :stroke-width="1.7" />
          <span v-if="!collapsed || mobileOpen">{{ theme === 'dark' ? '暖纸' : '炭黑' }}</span>
        </button>
      </div>
    </div>
  </aside>
</template>

<style>
.spatial-mobile-bar {
  display: none;
  position: sticky;
  top: 0;
  z-index: 35;
  height: 52px;
  padding: 0 12px;
  align-items: center;
  gap: 8px;
  background: var(--nav-bg);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--line);
}
.spatial-mobile-brand {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--text);
  white-space: nowrap;
}
.spatial-mobile-quick {
  display: flex;
  align-items: center;
  gap: 2px;
  margin-inline: auto;
  overflow-x: auto;
  scrollbar-width: none;
}
.spatial-mobile-quick::-webkit-scrollbar {
  display: none;
}
.spatial-mobile-quick a {
  padding: 5px 8px;
  border-radius: var(--radius-xs);
  font-size: 12px;
  font-weight: 500;
  color: var(--muted);
  white-space: nowrap;
  border-bottom: 2px solid transparent;
}
.spatial-mobile-quick a[aria-current="page"] {
  color: var(--text);
  font-weight: 600;
  border-bottom-color: var(--signal);
  border-radius: 0;
}
.spatial-mobile-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.spatial-drawer-backdrop {
  position: fixed;
  inset: 0;
  z-index: 44;
  background: var(--backdrop);
}

.spatial-sidebar {
  position: fixed;
  top: 0;
  left: 0;
  bottom: 0;
  z-index: 45;
  width: var(--sidebar-w, 228px);
  background: var(--bg-subtle);
  border-right: 1px solid var(--line);
  padding: 14px 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  transition: width 0.2s cubic-bezier(0.22, 1, 0.36, 1), transform 0.22s cubic-bezier(0.22, 1, 0.36, 1);
}
.spatial-sidebar.is-collapsed {
  padding-inline: 8px;
  align-items: center;
}

.spatial-sidebar-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  width: 100%;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line-soft);
}
.spatial-sidebar.is-collapsed .spatial-sidebar-top {
  flex-direction: column;
  gap: 8px;
}
.spatial-brand {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}
.spatial-brand-mark {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border-radius: var(--radius-sm);
  background: var(--signal);
  color: var(--signal-fg);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: -0.05em;
  flex-shrink: 0;
}
.spatial-brand-copy {
  display: flex;
  flex-direction: column;
  min-width: 0;
  line-height: 1.15;
}
.spatial-brand-copy strong {
  font-size: 13.5px;
  font-weight: 700;
  letter-spacing: -0.025em;
  color: var(--text);
}
.spatial-brand-copy small {
  font-size: 9.5px;
  color: var(--muted);
  letter-spacing: 0.1em;
  margin-top: 2px;
}

.spatial-icon-btn {
  display: inline-grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--muted);
  flex-shrink: 0;
}
.spatial-icon-btn:hover {
  background: var(--panel-hover);
  border-color: var(--line);
  color: var(--text);
}

.spatial-search-trigger {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 8px;
  height: 34px;
  padding: 0 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--panel);
  color: var(--muted);
  font-size: 12px;
}
.spatial-search-trigger:hover {
  border-color: var(--line-strong);
  background: var(--panel-raised);
  color: var(--text);
}
.spatial-search-trigger.is-icon-only {
  width: 34px;
  justify-content: center;
  padding: 0;
}
.spatial-search-placeholder {
  flex: 1;
  text-align: left;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.spatial-search-trigger kbd {
  padding: 1px 5px;
  border-radius: 4px;
  border: 1px solid var(--line);
  background: var(--bg);
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 10px;
}

.spatial-nav {
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 100%;
}
.spatial-nav-group {
  padding: 4px 8px 4px;
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.12em;
  color: var(--muted-soft);
}
.spatial-nav-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 9px;
  height: 34px;
  padding: 0 9px;
  border-radius: var(--radius-sm);
  border: 1px solid transparent;
  color: var(--muted);
  font-size: 13px;
  font-weight: 500;
  transition: background-color 0.14s ease, color 0.14s ease, border-color 0.14s ease;
}
.spatial-nav-item:hover {
  background: var(--panel-hover);
  color: var(--text);
}
.spatial-nav-item.is-active {
  background: var(--panel-raised);
  border-color: var(--line-strong);
  color: var(--text);
  font-weight: 600;
}
.spatial-nav-item.is-active .spatial-nav-icon {
  color: var(--signal);
}
.spatial-nav-item.is-icon-only {
  width: 36px;
  justify-content: center;
  padding: 0;
  margin-inline: auto;
}
.spatial-nav-label {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.spatial-nav-idx {
  font-size: 10px;
  color: var(--muted-soft);
}

.spatial-apps-dock {
  display: flex;
  flex-direction: column;
  gap: 1px;
  width: 100%;
  padding-top: 8px;
  border-top: 1px solid var(--line-soft);
  overflow-y: auto;
  min-height: 0;
  scrollbar-width: none;
}
.spatial-apps-dock::-webkit-scrollbar {
  display: none;
}
.spatial-app-link {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 29px;
  padding: 0 8px;
  border-radius: var(--radius-xs);
  font-size: 12px;
  color: var(--muted);
  transition: background-color 0.14s ease, color 0.14s ease;
}
.spatial-app-link:hover {
  background: var(--panel-hover);
  color: var(--text);
}
.spatial-app-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  flex-shrink: 0;
  background: var(--muted-soft);
}
.spatial-app-dot.is-ok {
  background: var(--green);
}
.spatial-app-dot.is-warn {
  background: var(--amber);
}
.spatial-app-name {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.spatial-app-arrow {
  font-size: 11px;
  color: var(--muted-soft);
}

.spatial-sidebar-footer {
  margin-top: auto;
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 10px;
  border-top: 1px solid var(--line-soft);
}
.spatial-telemetry-mini {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 10px 6px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--line);
  background: var(--panel);
  font-size: 11px;
  transition: border-color 0.14s ease;
}
.spatial-telemetry-mini:hover {
  border-color: var(--line-strong);
}
.spatial-tele-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 10px;
  color: var(--muted);
}
.spatial-tele-live {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-family: var(--font-mono);
  font-weight: 650;
  color: var(--text);
  letter-spacing: 0.08em;
}
.spatial-tele-live i {
  width: 5px;
  height: 5px;
  background: var(--signal);
  display: block;
}
.spatial-tele-row {
  display: grid;
  grid-template-columns: 26px 1fr auto;
  align-items: center;
  gap: 7px;
  color: var(--muted);
  font-size: 10px;
}
.spatial-tele-row strong {
  color: var(--text-secondary);
  font-weight: 550;
  font-size: 10.5px;
}
.spatial-tele-bar {
  height: 3px;
  background: var(--line);
  overflow: hidden;
}
.spatial-tele-bar > span {
  display: block;
  height: 100%;
  background: var(--signal);
  transition: width 0.4s ease;
}
.spatial-tele-bar--blue > span {
  background: var(--blue);
}

.spatial-prefs {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
}
.spatial-prefs.is-stacked {
  justify-content: center;
}
.spatial-accents {
  display: flex;
  align-items: center;
  gap: 7px;
  padding-left: 2px;
}
.spatial-swatch {
  width: 13px;
  height: 13px;
  padding: 0;
  border-radius: 3px;
  border: 1.5px solid transparent;
  background: var(--swatch);
  opacity: 0.58;
  transition: transform 0.14s ease, opacity 0.14s ease, border-color 0.14s ease;
}
.spatial-swatch:hover {
  opacity: 1;
  transform: translateY(-1px);
}
.spatial-swatch.is-selected {
  opacity: 1;
  border-color: var(--text);
}
.spatial-theme-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 9px;
  border-radius: var(--radius-xs);
  border: 1px solid var(--line);
  background: var(--panel);
  color: var(--text-secondary);
  font-size: 11.5px;
  font-weight: 500;
}
.spatial-theme-btn:hover {
  border-color: var(--line-strong);
  background: var(--panel-raised);
  color: var(--text);
}
.spatial-mini-cpu {
  margin-inline: auto;
}

@media (max-width: 900px) {
  .spatial-mobile-bar {
    display: flex;
  }
  .spatial-sidebar {
    top: 0;
    left: 0;
    bottom: 0;
    width: 260px !important;
    transform: translateX(-104%);
    z-index: 50;
  }
  .spatial-sidebar.is-mobile-open {
    transform: translateX(0);
  }
  .spatial-collapse-btn {
    display: none;
  }
}
@media (max-width: 480px) {
  .spatial-mobile-bar {
    gap: 5px;
    padding: 0 8px;
  }
  .spatial-mobile-brand > span:last-child {
    display: none;
  }
  .spatial-mobile-quick a {
    padding: 4px 7px;
    font-size: 12px;
  }
}
</style>
