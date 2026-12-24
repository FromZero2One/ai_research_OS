<script setup lang="ts">
import { computed } from 'vue'
import type { ScreenerPreset, ScreenerRunDetail } from '@/stores/api'
import { STAGE_DESC, STATUS_LABEL } from './labels'

const props = defineProps<{
  activePresets: ScreenerPreset[]
  selectablePresets: ScreenerPreset[]
  metricNames: Map<string, string>
  pool: string
  selected: string[]
  running: boolean
  activeRun: ScreenerRunDetail | null
}>()

const emit = defineEmits<{
  (e: 'update:pool', value: string): void
  (e: 'update:selected', value: string[]): void
  (e: 'trigger'): void
}>()

const poolProxy = computed({
  get: () => props.pool,
  set: (v: string) => emit('update:pool', v),
})
const selectedProxy = computed({
  get: () => props.selected,
  set: (v: string[]) => emit('update:selected', v),
})

const _POOLS = [
  { value: 'all', label: '全市场' },
  { value: 'main', label: '主板' },
  { value: 'chinext', label: '创业板' },
  { value: 'star', label: '科创板' },
]
const styleLabels: Record<string, string> = {
  core: '核心资产', growth: '高成长', value: '深度价值',
  garp: 'GARP', cycle: '周期反转', financial: '金融价值',
  bank: '银行价值', insurance: '保险价值',
  custom: '自定义', quality: '质量',
}

function togglePreset(p: ScreenerPreset) {
  if (!p.is_active) return
  selectedProxy.value = selectedProxy.value.includes(p.id)
    ? selectedProxy.value.filter((x) => x !== p.id)
    : [...selectedProxy.value, p.id]
}

function formatThreshold(metric: string, value: number): string {
  if (metric === 'market_cap') {
    return `${(value / 100_000_000).toLocaleString('zh-CN', { maximumFractionDigits: 0 })}亿`
  }
  return value.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
}

function presetRuleSummary(p: ScreenerPreset): string {
  const rules = p.quant_rules.map(
    (r) => `${props.metricNames.get(r.metric) || r.metric} ${r.op} ${formatThreshold(r.metric, r.value)}`,
  )
  const shown = rules.slice(0, 4).join(' · ')
  return rules.length > 4 ? `${shown} · +${rules.length - 4}` : shown
}
</script>

<template>
  <el-card>
    <template #header>
      <div class="card-header">
        <span>开始筛选</span>
        <el-button
          type="primary" :loading="running" :disabled="running || selected.length === 0"
          @click="emit('trigger')"
        >
          {{ running ? '筛选进行中...' : '开始筛选' }}
        </el-button>
      </div>
    </template>
    <div class="trigger-bar">
      <div class="trigger-field">
        <span class="section-label">股票池</span>
        <el-select v-model="poolProxy" style="width: 140px">
          <el-option v-for="p in _POOLS" :key="p.value" :value="p.value" :label="p.label" />
        </el-select>
      </div>
      <div class="trigger-field trigger-presets">
        <span class="section-label">
          <span>选择预设（已选 {{ selected.length }}/{{ selectablePresets.length }}）</span>
          <span class="section-actions">
            <el-button size="small" link type="primary" @click="selectedProxy = selectablePresets.map((p) => p.id)">全选</el-button>
            <el-button size="small" link @click="selectedProxy = []">清空</el-button>
          </span>
        </span>
        <el-empty v-if="!activePresets.length" description="暂无预设" :image-size="48" />
        <div class="preset-cards">
          <div
            v-for="p in activePresets"
            :key="p.id"
            class="preset-card"
            :class="{ selected: selected.includes(p.id), disabled: !p.is_active }"
            @click="togglePreset(p)"
          >
            <div class="preset-card-head">
              <span class="preset-card-name">{{ p.name }}</span>
              <span class="preset-card-tags">
                <el-tag v-if="p.is_builtin" size="small" type="warning">内置</el-tag>
                <el-tag v-if="!p.is_active" size="small" type="info" effect="dark">已证伪 · 不推荐</el-tag>
                <el-tag v-if="p.style_tag && styleLabels[p.style_tag] !== p.name" size="small">
                  {{ styleLabels[p.style_tag] || p.style_tag }}
                </el-tag>
              </span>
            </div>
            <div v-if="p.description" class="preset-card-desc">{{ p.description }}</div>
            <div class="preset-card-rules">{{ presetRuleSummary(p) }}</div>
          </div>
        </div>
      </div>
    </div>
    <div v-if="running && activeRun" class="run-status">
      <el-tag :type="(STATUS_LABEL[activeRun.status]?.type as any) || 'info'">
        {{ STATUS_LABEL[activeRun.status]?.label || activeRun.status }}
      </el-tag>
      <span class="text-secondary">{{ STAGE_DESC[activeRun.status] || '' }}</span>
      <span class="text-secondary">候选 {{ activeRun.candidate_count ?? '-' }} / 推荐 {{ activeRun.result_count ?? '-' }}</span>
    </div>
    <div v-if="activeRun?.error" class="run-error">{{ activeRun.error }}</div>
  </el-card>
</template>

<style scoped>
.card-header { display: flex; justify-content: space-between; align-items: center; }
.trigger-bar { display: flex; flex-direction: column; gap: 12px; }
.trigger-field { display: flex; flex-direction: column; gap: 6px; }
.trigger-presets { flex: 1; }
.run-status { margin-top: 12px; display: flex; align-items: center; gap: 12px; }
.run-error { margin-top: 8px; color: var(--danger); font-size: 13px; white-space: pre-wrap; }
.section-label {
  font-size: 13px; font-weight: 600; margin-bottom: 4px;
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
}
.section-actions { display: flex; align-items: center; gap: 2px; flex-shrink: 0; }
.preset-cards { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
.preset-card {
  border: 1px solid var(--border); border-radius: 6px; padding: 8px 10px;
  cursor: pointer; display: flex; flex-direction: column; gap: 5px;
  transition: border-color 0.15s, background 0.15s;
}
.preset-card:hover { border-color: var(--primary, #409eff); }
.preset-card.selected { border-color: var(--primary, #409eff); background: rgba(64, 158, 255, 0.06); }
.preset-card.disabled {
  opacity: 0.55;
  cursor: not-allowed;
  filter: grayscale(0.8);
}
.preset-card.disabled:hover { border-color: var(--border); background: transparent; }
.preset-card-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.preset-card-name { font-weight: 600; font-size: 13px; }
.preset-card-tags { display: flex; gap: 4px; flex-shrink: 0; }
.preset-card-desc {
  font-size: 12px; color: var(--text-secondary, #909399);
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
.preset-card-rules { font-size: 12px; color: var(--text-secondary, #909399); }
</style>
