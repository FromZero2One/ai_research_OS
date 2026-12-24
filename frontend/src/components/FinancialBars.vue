<script setup lang="ts">
import { computed } from 'vue'

interface BarItem { key: string; label: string; value: number }

const props = withDefaults(defineProps<{
  data: { fiscal_year?: number; fiscal_period: string; metric_value: number | null }[]
  color?: string
  format?: 'num' | 'pct'
}>(), {
  color: '#4f8cff',
  format: 'num',
})

const bars = computed<BarItem[]>(() =>
  props.data.slice(-8).map((d, i) => ({
    key: `${d.fiscal_year ?? ''}-${d.fiscal_period}-${i}`,
    label: d.fiscal_year != null
      ? `${String(d.fiscal_year).slice(-2)}${d.fiscal_period}`
      : d.fiscal_period,
    value: typeof d.metric_value === 'number' && Number.isFinite(d.metric_value) ? d.metric_value : 0,
  })),
)
const maxAbs = computed(() => Math.max(...bars.value.map((b) => Math.abs(b.value)), 1))

function barWidth(v: number): string {
  return `${Math.min(100, (Math.abs(v) / maxAbs.value) * 100)}%`
}

function formatValue(v: number): string {
  const sign = v < 0 ? '-' : ''
  const abs = Math.abs(v)
  if (props.format === 'pct') return `${(v * 100).toFixed(1)}%`
  if (abs >= 1e8) return `${sign}${(abs / 1e8).toFixed(1)}亿`
  if (abs >= 1e4) return `${sign}${(abs / 1e4).toFixed(1)}万`
  return `${sign}${abs.toFixed(0)}`
}
</script>

<template>
  <div v-for="b in bars" :key="b.key" class="bar-row">
    <span class="bar-label">{{ b.label }}</span>
    <div class="bar-track">
      <div
        class="bar-fill"
        :class="{ negative: b.value < 0 }"
        :style="{ width: barWidth(b.value), backgroundColor: b.value < 0 ? '#f87171' : color }"
      />
    </div>
    <span class="bar-value">{{ formatValue(b.value) }}</span>
  </div>
</template>

<style scoped>
.bar-row { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; font-size: 12px; }
.bar-label { color: var(--text-secondary); width: 64px; flex-shrink: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bar-track { flex: 1; height: 16px; border-radius: 4px; background: var(--bg-tertiary); overflow: hidden; }
.bar-fill { height: 100%; border-radius: 4px; transition: width 0.3s; }
.bar-value { color: var(--text-primary); width: 80px; text-align: right; font-family: monospace; font-size: 11px; }
</style>
