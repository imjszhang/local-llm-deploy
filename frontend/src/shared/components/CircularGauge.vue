<script setup lang="ts">
import { computed, useId } from 'vue'

const props = withDefaults(defineProps<{
  value: number | null
  max?: number
  size?: number
  stroke?: number
  tone?: 'accent' | 'blue' | 'amber' | 'purple'
  label?: string
  unit?: string
  sublabel?: string
  showValue?: boolean
}>(), {
  max: 100,
  size: 86,
  stroke: 7,
  tone: 'accent',
  label: '',
  unit: '%',
  sublabel: '',
  showValue: true,
})

const gradId = `gauge-${useId()}`
const radius = computed(() => (props.size - props.stroke) / 2)
const circumference = computed(() => 2 * Math.PI * radius.value)
const ratio = computed(() => {
  if (props.value === null || !Number.isFinite(props.value) || props.max <= 0) return 0
  return Math.max(0, Math.min(1, props.value / props.max))
})
const dashOffset = computed(() => circumference.value * (1 - ratio.value))
const displayValue = computed(() => {
  if (props.value === null || !Number.isFinite(props.value)) return '—'
  return props.value >= 100 ? props.value.toFixed(0) : props.value.toFixed(1)
})
</script>

<template>
  <div class="circular-gauge" :class="`circular-gauge--${tone}`" :style="{ width: `${size}px`, height: `${size}px` }">
    <svg :width="size" :height="size" :viewBox="`0 0 ${size} ${size}`" aria-hidden="true">
      <defs>
        <linearGradient :id="gradId" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stop-color="currentColor" stop-opacity="1" />
          <stop offset="100%" stop-color="currentColor" stop-opacity="0.55" />
        </linearGradient>
      </defs>
      <circle
        class="circular-gauge-track"
        :cx="size / 2"
        :cy="size / 2"
        :r="radius"
        :stroke-width="stroke"
      />
      <circle
        class="circular-gauge-fill"
        :cx="size / 2"
        :cy="size / 2"
        :r="radius"
        :stroke-width="stroke"
        :stroke="`url(#${gradId})`"
        :stroke-dasharray="circumference"
        :stroke-dashoffset="dashOffset"
      />
    </svg>
    <div class="circular-gauge-center">
      <slot>
        <template v-if="showValue">
          <strong class="mono">{{ displayValue }}<small v-if="value !== null && unit">{{ unit }}</small></strong>
          <span v-if="sublabel">{{ sublabel }}</span>
        </template>
      </slot>
    </div>
  </div>
</template>

<style>
.circular-gauge {
  position: relative;
  display: inline-grid;
  place-items: center;
  flex-shrink: 0;
  color: var(--signal);
}
.circular-gauge--blue { color: var(--blue); }
.circular-gauge--amber { color: var(--amber); }
.circular-gauge--purple { color: var(--purple); }
.circular-gauge svg {
  transform: rotate(-90deg);
}
.circular-gauge-track {
  fill: none;
  stroke: var(--line);
}
.circular-gauge-fill {
  fill: none;
  stroke-linecap: butt;
  transition: stroke-dashoffset 0.5s cubic-bezier(0.22, 1, 0.36, 1);
}
.circular-gauge-center {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  pointer-events: none;
}
.circular-gauge-center strong {
  font-size: 16px;
  font-weight: 650;
  letter-spacing: -0.03em;
  color: var(--text);
  line-height: 1.1;
}
.circular-gauge-center small {
  font-size: 10px;
  font-weight: 500;
  color: var(--muted);
  margin-left: 1px;
}
.circular-gauge-center span {
  font-size: 9.5px;
  color: var(--muted);
  margin-top: 2px;
  letter-spacing: 0.04em;
}
</style>
