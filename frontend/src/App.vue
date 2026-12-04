<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, provide, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import MonitorWorkspace from './features/monitor/MonitorWorkspace.vue'
import { useMonitor } from './features/monitor/composables/useMonitor'
import { consoleContext } from './app/context'
import { inferDefaultWorkspace, type WorkspaceId } from './app/router'
import { isLocalConsole, requestLocalSession } from './shared/auth/localSession'
import { readStoredKey, writeStoredKey } from './shared/auth/storedKey'
import { useTheme } from './shared/theme/useTheme'
import SpatialSidebar from './shared/components/SpatialSidebar.vue'
import CommandPalette from './shared/components/CommandPalette.vue'

const BentoHomeWorkspace = defineAsyncComponent(() => import('./features/home/BentoHomeWorkspace.vue'))
const ChatWorkspace = defineAsyncComponent(() => import('./features/chat/ChatWorkspace.vue'))
const McpWorkspace = defineAsyncComponent(() => import('./features/mcp/McpWorkspace.vue'))
const GuideWorkspace = defineAsyncComponent(() => import('./features/guide/GuideWorkspace.vue'))
const AgentsWorkspace = defineAsyncComponent(() => import('./features/agents/AgentsWorkspace.vue'))

const { theme, accent, sidebarCollapsed, toggleTheme, setAccent, toggleSidebar } = useTheme()
const paletteOpen = ref(false)
const credential = ref(''), credentialGeneration = ref(0)
const credentialSource = ref<'none' | 'local' | 'manual'>('none'), localConnecting = ref(false)
let applyingLocal = false, disposed = false, localRequest: AbortController | null = null

const monitor = useMonitor({
  onCredentialChange(token) {
    credential.value = token
    credentialSource.value = token ? applyingLocal ? 'local' : 'manual' : 'none'
    credentialGeneration.value++
    if (!applyingLocal) writeStoredKey(token)
  },
  onUnauthorized: recoverLocalSession,
})

async function recoverLocalSession() {
  if (!isLocalConsole(location.hostname) || disposed) return false
  const hadManual = credentialSource.value === 'manual'
  const generation = credentialGeneration.value
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), 5000)
  try {
    const session = await requestLocalSession(location.hostname, controller.signal)
    if (!session || disposed || controller.signal.aborted || generation !== credentialGeneration.value) return false
    applyingLocal = true
    try { monitor.replaceToken(session.token) } finally { applyingLocal = false }
  } finally { clearTimeout(timeout) }
  const recovered = credentialSource.value === 'local' && credentialGeneration.value !== generation
  if (recovered && hadManual) writeStoredKey('')
  return recovered
}

async function connectLocal() {
  if (localConnecting.value) return
  const generation = credentialGeneration.value, controller = new AbortController()
  localRequest = controller; localConnecting.value = true
  const timeout = setTimeout(() => controller.abort(), 5000)
  try {
    const session = await requestLocalSession(location.hostname, controller.signal)
    if (session && !disposed && !controller.signal.aborted && generation === credentialGeneration.value) {
      applyingLocal = true
      try { monitor.applyKey(session.token) } finally { applyingLocal = false }
    }
  } finally { clearTimeout(timeout); localRequest = null; localConnecting.value = false }
}

provide(consoleContext, { monitor, credential, credentialGeneration, credentialSource, localConnecting, connectLocal })

const route = useRoute()
const router = useRouter()

function parseHashWorkspace(): WorkspaceId {
  const hash = location.hash
  if (hash.startsWith('#/home')) return 'home'
  if (hash.startsWith('#/chat')) return 'chat'
  if (hash.startsWith('#/mcp')) return 'mcp'
  if (hash.startsWith('#/guide')) return 'guide'
  if (hash.startsWith('#/agents')) return 'agents'
  if (hash.startsWith('#/monitor')) return 'monitor'
  return inferDefaultWorkspace()
}

const fallbackWorkspace = ref<WorkspaceId>(parseHashWorkspace())
const workspace = computed<WorkspaceId>(() => {
  const name = route?.name
  if (typeof name === 'string' && ['home', 'monitor', 'chat', 'mcp', 'guide', 'agents'].includes(name)) {
    return name as WorkspaceId
  }
  return fallbackWorkspace.value
})
const visitedChat = ref(workspace.value === 'chat')
watch(workspace, (next) => {
  if (next === 'chat') visitedChat.value = true
}, { immediate: true })

function navigateTo(hash: string) {
  const clean = hash.replace(/^#/, '') || '/home'
  if (router) void router.push(clean)
  else location.hash = hash
}

function inspectModel(key: string) {
  navigateTo('#/monitor')
  void monitor.selectModel(key)
}

function onHashChange() {
  fallbackWorkspace.value = parseHashWorkspace()
}

function onGlobalKeydown(event: KeyboardEvent) {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    paletteOpen.value = !paletteOpen.value
  }
}

onMounted(async () => {
  window.addEventListener('hashchange', onHashChange)
  window.addEventListener('keydown', onGlobalKeydown)
  const stored = readStoredKey()
  if (stored) monitor.applyKey(stored)
  else await connectLocal()
  if (!disposed) monitor.start()
})

onBeforeUnmount(() => {
  disposed = true
  localRequest?.abort()
  window.removeEventListener('hashchange', onHashChange)
  window.removeEventListener('keydown', onGlobalKeydown)
  monitor.stop()
})
</script>

<template>
  <!-- Editorial Studio Unified OS Layout -->
  <div
    class="spatial-os-root"
    :class="{ 'is-sidebar-collapsed': sidebarCollapsed }"
    :style="{ '--sidebar-w': sidebarCollapsed ? '60px' : '228px' }"
  >
    <SpatialSidebar
      :active="workspace"
      :theme="theme"
      :accent="accent"
      :collapsed="sidebarCollapsed"
      :snapshot="monitor.snapshot.value"
      :public-overview="monitor.publicOverview.value"
      :apps="monitor.snapshot.value?.apps || []"
      @toggle-theme="toggleTheme"
      @set-accent="setAccent"
      @toggle-collapse="toggleSidebar"
      @open-palette="paletteOpen = true"
    />

    <div class="spatial-stage">
      <BentoHomeWorkspace v-if="workspace === 'home'" @navigate="navigateTo" @inspect-model="inspectModel" />
      <div v-show="workspace === 'monitor'" class="spatial-view"><MonitorWorkspace /></div>
      <ChatWorkspace v-if="visitedChat" v-show="workspace === 'chat'" />
      <McpWorkspace v-if="workspace === 'mcp'" />
      <GuideWorkspace v-if="workspace === 'guide'" @navigate="navigateTo" />
      <AgentsWorkspace v-if="workspace === 'agents'" :theme="theme" />
    </div>
  </div>

  <CommandPalette
    :open="paletteOpen"
    :theme="theme"
    :accent="accent"
    :models="monitor.snapshot.value?.models || []"
    :apps="monitor.snapshot.value?.apps || []"
    @close="paletteOpen = false"
    @toggle-theme="toggleTheme"
    @set-accent="setAccent"
    @navigate="navigateTo"
    @inspect-model="inspectModel"
    @refresh="monitor.refresh()"
  />
</template>

<style>
.spatial-os-root {
  position: relative;
  min-height: 100dvh;
  padding-left: var(--sidebar-w, 228px);
  padding-right: 0;
  background: var(--bg);
  transition: padding-left 0.2s cubic-bezier(0.22, 1, 0.36, 1);
}
.spatial-stage {
  min-height: 100dvh;
  min-width: 0;
}
.spatial-view {
  min-width: 0;
}
@media (max-width: 900px) {
  .spatial-os-root {
    padding-left: 0;
    padding-right: 0;
  }
  .spatial-stage {
    min-height: calc(100dvh - 52px);
  }
}
</style>
