<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { Activity, Cpu, Gauge, HardDrive, X } from 'lucide-vue-next'
import type { HistorySample, MonitorModel, PublicOverview, Snapshot } from '../../monitor/api/types'
import type { Answer } from '../domain/types'
import CircularGauge from '../../../shared/components/CircularGauge.vue'
import Sparkline from '../../monitor/components/Sparkline.vue'
import { cpuUsage, isReading, number, percent } from '../../../shared/components/format'

const props = defineProps<{
  snapshot: Snapshot | null
  publicOverview: PublicOverview | null
  history: HistorySample[]
  model: MonitorModel | undefined
  lastAnswer: Answer | undefined
}>()

const emit = defineEmits<{ close: [] }>()

const now = ref(Date.now())
let timer: ReturnType<typeof setInterval> | undefined
onMounted(() => { timer = setInterval(() => { now.value = Date.now() }, 1000) })
onBeforeUnmount(() => clearInterval(timer))

const system = computed(() => props.snapshot?.system ?? props.publicOverview?.system ?? null)
const cpu = computed(() => {
  const val = cpuUsage(system.value)
  return isReading(val) ? val : null
})
const memory = computed(() => system.value?.memory ?? null)
const memPct = computed(() => {
  if (!memory.value || !isReading(memory.value.used_gb) || !isReading(memory.value.total_gb) || memory.value.total_gb <= 0) return null
  return (memory.value.used_gb / memory.value.total_gb) * 100
})
const budgetPct = computed(() => {
  if (!props.model?.budget) return 0
  return percent(props.model.budget.used, props.model.budget.total)
})
const lastSpeed = computed(() => {
  const ans = props.lastAnswer
  const tokens = ans?.usage?.completion_tokens
  const totalMs = ans?.durationMs
  if (!totalMs || !tokens || totalMs <= 0) return null
  return ((tokens / totalMs) * 1000).toFixed(1)
})
const lastTtft = computed(() => {
  const ms = props.lastAnswer?.firstContentMs
  return typeof ms === 'number' ? `${(ms / 1000).toFixed(2)}s` : '—'
})
</script>

<template>
  <aside class="chat-telemetry-pane" aria-label="实时推理遥测">
    <div class="chat-message-heading">
      <h2 class="tele-pane-title"><Activity :size="14" :stroke-width="1.8" /> 实时推理遥测</h2>
      <button type="button" aria-label="关闭遥测面板" @click="emit('close')">
        <X :size="15" :stroke-width="1.7" />
      </button>
    </div>

    <!-- Active Model Runtime Card -->
    <section v-if="model" class="tele-card">
      <div class="tele-card-head">
        <span>当前模型</span>
        <span class="tele-status" :class="model.availability.state === 'healthy' ? 'is-ok' : 'is-warn'">
          {{ model.availability.state === 'healthy' ? '在线' : '受限' }}
        </span>
      </div>
      <strong class="tele-model-name">{{ model.alias }}</strong>
      <div class="tele-stats-grid">
        <div>
          <span class="muted">活跃槽位</span>
          <strong class="mono active-number">{{ model.activity.active }}</strong>
        </div>
        <div>
          <span class="muted">排队等待</span>
          <strong class="mono">{{ model.activity.waiting }}</strong>
        </div>
      </div>
      <div v-if="model.budget" class="tele-budget">
        <div class="tele-budget-row">
          <span>KV Token 预算</span>
          <span class="mono">{{ number(model.budget.used) }} / {{ number(model.budget.total) }}</span>
        </div>
        <div class="meter" :class="{ 'meter--hot': budgetPct >= 90, 'meter--warn': budgetPct >= 75 && budgetPct < 90 }">
          <span :style="{ width: `${budgetPct}%` }" />
        </div>
      </div>
    </section>

    <!-- Last Generation Throughput -->
    <section class="tele-card">
      <div class="tele-card-head">
        <span>最近生成速率</span>
        <Gauge :size="13" :stroke-width="1.7" />
      </div>
      <div class="tele-speed-row">
        <div class="tele-speed-main">
          <strong class="mono">{{ lastSpeed ?? '—' }}</strong>
          <span>token/s</span>
        </div>
        <div class="tele-speed-meta">
          <span>首字延迟 <strong class="mono">{{ lastTtft }}</strong></span>
          <span>输出 <strong class="mono">{{ lastAnswer?.usage?.completion_tokens ?? '—' }}</strong> tok</span>
        </div>
      </div>
    </section>

    <!-- Live Hardware Rings + Trend -->
    <section class="tele-card">
      <div class="tele-card-head">
        <span>本机算力节点</span>
        <span class="mono">{{ memory && isReading(memory.total_gb) ? `${memory.total_gb.toFixed(0)} GB` : '' }}</span>
      </div>
      <div class="tele-rings">
        <div class="tele-ring-box">
          <CircularGauge :value="cpu" :max="100" :size="72" :stroke="6" tone="accent" unit="%" sublabel="CPU" />
          <span class="tele-ring-cap"><Cpu :size="11" /> 处理器</span>
        </div>
        <div class="tele-ring-box">
          <CircularGauge :value="memPct" :max="100" :size="72" :stroke="6" tone="blue" unit="%" sublabel="RAM" />
          <span class="tele-ring-cap"><HardDrive :size="11" /> {{ memory && isReading(memory.used_gb) ? `${memory.used_gb.toFixed(0)} GB` : '内存' }}</span>
        </div>
      </div>
      <Sparkline
        :values="history.map(s => s.cpu)"
        :times="history.map(s => s.time)"
        :now="now"
        :max="100"
        label="实时 CPU 趋势"
      />
    </section>
  </aside>
</template>

<style>
.chat-telemetry-pane {
  min-width: 0;
  padding: 16px;
  overflow: auto;
  border-left: 1px solid var(--line-soft);
  background: var(--bg-subtle);
  display: flex;
  flex-direction: column;
  gap: 12px;
  scrollbar-width: thin;
  scrollbar-color: var(--scrollbar) transparent;
}
.tele-pane-title {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text);
}
.tele-pane-title svg {
  color: var(--signal);
}
.tele-card {
  padding: 14px;
  border-radius: var(--radius-md);
  border: 1px solid var(--line);
  background: var(--panel);
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.tele-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11px;
  font-weight: 550;
  color: var(--muted);
}
.tele-status {
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 10px;
  font-weight: 600;
}
.tele-status.is-ok {
  background: var(--accent-soft);
  border: 1px solid var(--accent-border);
  color: var(--accent);
}
.tele-status.is-warn {
  background: var(--amber-soft);
  border: 1px solid var(--amber-border);
  color: var(--amber);
}
.tele-model-name {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text);
  overflow-wrap: anywhere;
}
.tele-stats-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
.tele-stats-grid > div {
  padding: 8px 10px;
  border-radius: 9px;
  border: 1px solid var(--line-soft);
  background: var(--panel-inset);
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 10.5px;
}
.tele-stats-grid strong {
  font-size: 18px;
  font-weight: 650;
  color: var(--text);
}
.tele-budget {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.tele-budget-row {
  display: flex;
  justify-content: space-between;
  font-size: 10.5px;
  color: var(--muted);
}
.tele-speed-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
}
.tele-speed-main strong {
  font-size: 24px;
  font-weight: 700;
  color: var(--signal);
  letter-spacing: -0.03em;
}
.tele-speed-main span {
  font-size: 11px;
  color: var(--muted);
  margin-left: 4px;
}
.tele-speed-meta {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 3px;
  font-size: 10.5px;
  color: var(--muted);
}
.tele-speed-meta strong {
  color: var(--text-secondary);
}
.tele-rings {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  padding: 4px 0;
}
.tele-ring-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
}
.tele-ring-cap {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 10.5px;
  color: var(--muted);
}
</style>
