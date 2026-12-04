<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Check, Copy, ExternalLink, Search } from 'lucide-vue-next'

interface GuideEndpoint { method: string; path: string; summary: string }
interface GuideModel { key: string; alias: string; routable: boolean; capabilities: string[]; summary: string; endpoints: GuideEndpoint[] }
interface GuideInterface { method: string; path: string; summary: string; auth: string; models: string[] }
interface GuideItem { key: string; alias: string; path: string; summary: string }
interface GuideMcpConfig { client: string; config_file: string; content: string }
interface GuideMcpExample { name: string; service_id: string; available: boolean; configs: GuideMcpConfig[] }
interface GuideMcpService { id: string; name: string; kind: string; available: boolean; status: string; url: string | null; tool_count: number | null }
interface GuidePayload {
  title: string
  summary: string
  apps: GuideItem[]
  services: GuideItem[]
  models: GuideModel[]
  interfaces: GuideInterface[]
  mcp_hub?: {
    summary: string
    services: GuideMcpService[]
    connection_examples?: GuideMcpExample[]
    authentication?: { summary: string }
  } | null
}

const emit = defineEmits<{ navigate: [hash: string] }>()
const payload = ref<GuidePayload | null>(null)
const loading = ref(true)
const error = ref('')
const query = ref('')
const copiedKey = ref('')

const q = computed(() => query.value.trim().toLocaleLowerCase())
const filteredInterfaces = computed(() =>
  (payload.value?.interfaces || []).filter(item =>
    !q.value || `${item.method} ${item.path} ${item.summary} ${item.models.join(' ')}`.toLocaleLowerCase().includes(q.value),
  ),
)
const filteredModels = computed(() =>
  (payload.value?.models || []).filter(item =>
    !q.value || `${item.alias} ${item.key} ${item.summary}`.toLocaleLowerCase().includes(q.value),
  ),
)
const filteredApps = computed(() =>
  [...(payload.value?.apps || []), ...(payload.value?.services || [])].filter(item =>
    !q.value || `${item.alias} ${item.path} ${item.summary}`.toLocaleLowerCase().includes(q.value),
  ),
)

async function copyText(key: string, text: string) {
  try {
    await navigator.clipboard.writeText(text)
    copiedKey.value = key
    setTimeout(() => { if (copiedKey.value === key) copiedKey.value = '' }, 1800)
  } catch { /* ignore */ }
}

onMounted(async () => {
  try {
    const res = await fetch('/api/guide', { headers: { Accept: 'application/json' }, cache: 'no-store' })
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    payload.value = await res.json() as GuidePayload
  } catch (err) {
    error.value = err instanceof Error ? err.message : '无法加载接口说明'
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <main class="guide-workspace" aria-label="交互式接口文档">
    <header class="guide-hero">
      <div>
        <div class="guide-eyebrow"><span class="eyebrow-square" aria-hidden="true" /> INTERACTIVE API EXPLORER</div>
        <h1>{{ payload?.title || '本地网关接口文档' }}</h1>
        <p>{{ payload?.summary || '浏览当前已登记的模型接口、MCP 服务与挂载应用，支持实时检索与一键复制。' }}</p>
      </div>
      <div class="guide-search-wrap">
        <Search :size="15" :stroke-width="1.7" />
        <input v-model="query" type="search" placeholder="筛选路径、模型键或能力…" aria-label="筛选接口文档" />
      </div>
    </header>
    <div class="ruler-ticks guide-ruler" aria-hidden="true" />

    <div v-if="loading" class="glass-card guide-state">正在读取实时网关目录…</div>
    <div v-else-if="error" class="glass-card guide-state">{{ error }}</div>
    <template v-else-if="payload">
      <section class="guide-section">
        <div class="guide-section-head">
          <h2>模型接口</h2>
          <span class="guide-count mono">{{ filteredInterfaces.length }}</span>
        </div>
        <div class="guide-list">
          <article v-for="ep in filteredInterfaces" :key="`${ep.method}-${ep.path}`" class="glass-card guide-card">
            <div class="guide-card-head">
              <div class="guide-ep-title">
                <span class="guide-method" :class="ep.method === 'GET' ? 'is-get' : 'is-post'">{{ ep.method }}</span>
                <code class="mono">{{ ep.path }}</code>
              </div>
              <div class="guide-card-right">
                <span class="guide-pill">{{ ep.auth }}</span>
                <button type="button" class="guide-copy" @click="copyText(ep.path, ep.path)">
                  <Check v-if="copiedKey === ep.path" :size="13" />
                  <Copy v-else :size="13" />
                  <span>{{ copiedKey === ep.path ? '已复制' : '复制路径' }}</span>
                </button>
              </div>
            </div>
            <p>{{ ep.summary }}</p>
            <div v-if="ep.models.length" class="guide-tags">
              <span v-for="mk in ep.models" :key="mk" class="guide-tag mono">{{ mk }}</span>
            </div>
          </article>
        </div>
      </section>

      <section class="guide-section">
        <div class="guide-section-head">
          <h2>已登记模型</h2>
          <span class="guide-count mono">{{ filteredModels.length }}</span>
        </div>
        <div class="guide-grid">
          <article v-for="m in filteredModels" :key="m.key" class="glass-card guide-card">
            <div class="guide-card-head">
              <strong>{{ m.alias }}</strong>
              <span class="guide-pill" :class="{ 'is-ok': m.routable }">{{ m.routable ? '可路由' : '不可路由' }}</span>
            </div>
            <code class="guide-code mono">{{ m.key }}</code>
            <p>{{ m.summary }}</p>
          </article>
        </div>
      </section>

      <section v-if="payload.mcp_hub" class="guide-section">
        <div class="guide-section-head">
          <h2>MCP Hub 服务</h2>
          <button type="button" class="guide-link-btn" @click="emit('navigate', '#/mcp')">打开 MCP Hub <ExternalLink :size="12" /></button>
        </div>
        <p class="guide-subdesc">{{ payload.mcp_hub.summary }}</p>
        <div class="guide-grid">
          <article v-for="svc in payload.mcp_hub.services" :key="svc.id" class="glass-card guide-card">
            <div class="guide-card-head">
              <strong>{{ svc.name }}</strong>
              <span class="guide-pill" :class="{ 'is-ok': svc.available }">{{ svc.available ? '当前可用' : svc.status }}</span>
            </div>
            <code class="guide-code mono">{{ svc.url || '连接地址暂不可用' }}</code>
            <p>{{ svc.kind }} · Streamable HTTP<span v-if="svc.tool_count !== null"> · {{ svc.tool_count }} 个工具</span></p>
          </article>
        </div>
        <div v-if="payload.mcp_hub.connection_examples?.length" class="guide-examples">
          <div v-for="ex in payload.mcp_hub.connection_examples" :key="ex.service_id" class="glass-card guide-card">
            <h3>{{ ex.name }} · 客户端配置</h3>
            <div v-for="cfg in ex.configs" :key="cfg.client" class="guide-cfg">
              <div class="guide-cfg-head">
                <span>{{ cfg.client }} · <code class="mono">{{ cfg.config_file }}</code></span>
                <button type="button" class="guide-copy" @click="copyText(`${ex.service_id}-${cfg.client}`, cfg.content)">
                  <Check v-if="copiedKey === `${ex.service_id}-${cfg.client}`" :size="13" />
                  <Copy v-else :size="13" />
                  <span>{{ copiedKey === `${ex.service_id}-${cfg.client}` ? '已复制' : '复制配置' }}</span>
                </button>
              </div>
              <pre class="mono">{{ cfg.content }}</pre>
            </div>
          </div>
        </div>
      </section>

      <section v-if="filteredApps.length" class="guide-section">
        <div class="guide-section-head">
          <h2>应用与外部服务</h2>
          <span class="guide-count mono">{{ filteredApps.length }}</span>
        </div>
        <div class="guide-grid">
          <article v-for="item in filteredApps" :key="item.key" class="glass-card guide-card">
            <div class="guide-card-head">
              <strong>{{ item.alias }}</strong>
              <a :href="item.path" class="guide-link-btn">打开 <ExternalLink :size="12" /></a>
            </div>
            <code class="guide-code mono">{{ item.path }}</code>
            <p>{{ item.summary }}</p>
          </article>
        </div>
      </section>
    </template>
  </main>
</template>

<style>
.guide-workspace {
  max-width: 1180px;
  margin: 0 auto;
  padding: 36px 32px 68px;
}
.guide-hero {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 20px;
  flex-wrap: wrap;
  padding-bottom: 22px;
  border-bottom: 1px solid var(--line);
}
.guide-ruler {
  margin-bottom: 28px;
}
.guide-eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.12em;
  color: var(--muted);
}
.guide-hero h1 {
  margin-top: 8px;
  font-size: 32px;
  font-weight: 700;
  letter-spacing: -0.035em;
}
.guide-hero p {
  margin-top: 8px;
  max-width: 620px;
  font-size: 13.5px;
  color: var(--muted);
  line-height: 1.7;
}
.guide-search-wrap {
  display: flex;
  align-items: center;
  gap: 9px;
  height: 38px;
  padding: 0 12px;
  border-radius: var(--radius-md);
  border: 1px solid var(--line-strong);
  background: var(--panel);
  width: min(320px, 100%);
  color: var(--muted);
}
.guide-search-wrap:focus-within {
  border-color: var(--signal);
}
.guide-search-wrap input {
  flex: 1;
  min-width: 0;
  border: 0;
  background: transparent;
  color: var(--text);
  font-size: 13px;
}
.guide-search-wrap input:focus-visible { outline: none; }
.guide-state {
  padding: 36px;
  text-align: center;
  color: var(--muted);
}
.guide-section {
  margin-bottom: 30px;
}
.guide-section-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}
.guide-section-head h2 {
  font-size: 16px;
  font-weight: 650;
}
.guide-count {
  font-size: 11px;
  padding: 1px 8px;
  border-radius: 999px;
  border: 1px solid var(--line);
  background: var(--panel);
  color: var(--muted);
}
.guide-subdesc {
  margin-bottom: 12px;
  font-size: 13px;
  color: var(--muted);
}
.guide-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.guide-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 12px;
}
.guide-card {
  padding: 16px 18px;
  border-radius: var(--radius-md);
}
.guide-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.guide-card-right {
  display: flex;
  align-items: center;
  gap: 8px;
}
.guide-ep-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.guide-ep-title code {
  font-size: 13px;
  font-weight: 600;
  color: var(--text);
}
.guide-method {
  padding: 2px 7px;
  border-radius: var(--radius-xs);
  font-family: var(--font-mono);
  font-size: 10.5px;
  font-weight: 700;
}
.guide-method.is-get {
  background: var(--panel-raised);
  border: 1px solid var(--line-strong);
  color: var(--text);
}
.guide-method.is-post {
  background: var(--accent);
  border: 1px solid var(--accent);
  color: var(--accent-fg);
}
.guide-pill {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: var(--radius-xs);
  border: 1px solid var(--line);
  background: var(--bg-subtle);
  color: var(--muted);
}
.guide-pill.is-ok {
  background: var(--green-soft);
  border-color: var(--green-border);
  color: var(--green);
}
.guide-code {
  display: inline-block;
  margin-top: 8px;
  padding: 2px 7px;
  border-radius: 6px;
  background: var(--panel-inset);
  border: 1px solid var(--line-soft);
  font-size: 12px;
  color: var(--text-secondary);
  overflow-wrap: anywhere;
}
.guide-card p {
  margin-top: 8px;
  font-size: 12.5px;
  color: var(--muted);
  line-height: 1.65;
}
.guide-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}
.guide-tag {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--panel-inset);
  border: 1px solid var(--line-soft);
  color: var(--text-secondary);
}
.guide-copy,
.guide-link-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 9px;
  border-radius: 7px;
  border: 1px solid var(--line);
  background: var(--panel-raised);
  color: var(--text-secondary);
  font-size: 11.5px;
  font-weight: 500;
}
.guide-copy:hover,
.guide-link-btn:hover {
  border-color: var(--accent-border);
  color: var(--accent);
}
.guide-examples {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-top: 12px;
}
.guide-cfg {
  margin-top: 12px;
}
.guide-cfg-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 6px;
  font-size: 12px;
  color: var(--text-secondary);
}
.guide-cfg pre {
  margin: 0;
  padding: 13px 14px;
  border-radius: 10px;
  border: 1px solid var(--line);
  background: var(--code-bg);
  color: var(--text-secondary);
  font-size: 12px;
  line-height: 1.65;
  overflow-x: auto;
}
</style>
