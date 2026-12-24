<script setup lang="ts">
import { computed } from 'vue'
import { useSystemStatus } from '@/stores/api'

const { data: system, isError } = useSystemStatus()

const scheduler = computed(() => system.value?.scheduler)
const stats = computed(() => [
  {
    label: '调度器',
    value: isError.value
      ? '加载失败'
      : system.value
        ? scheduler.value?.running
          ? '运行中'
          : '已停止'
        : '加载中',
  },
  { label: '定时预设', value: system.value?.screener.presets.join('、') || '—' },
])
const freshnessRows = computed(() =>
  Object.entries(system.value?.freshness || {}).map(([type, info]) => ({ type, ...info })),
)
</script>

<template>
  <div class="page">
    <h1 class="page-title">📡 系统状态</h1>
    <p class="page-desc">系统运行状态、调度任务与数据新鲜度</p>

    <el-row :gutter="16">
      <el-col v-for="s in stats" :key="s.label" :span="12">
        <el-card shadow="never" class="stat-card">
          <div class="stat-label">{{ s.label }}</div>
          <div class="stat-value">{{ s.value }}</div>
        </el-card>
      </el-col>
    </el-row>

    <el-card shadow="never">
      <template #header><div class="flex items-center justify-between"><span>⏱️ 调度器</span><el-tag :type="scheduler?.running ? 'success' : 'danger'" size="small">{{ scheduler?.running ? '运行中' : '已停止' }}</el-tag></div></template>
      <div class="text-xs text-secondary mb-2">定时管道：{{ system?.screener.schedule || '—' }}</div>
      <div v-if="scheduler?.jobs?.length" class="space-y-2">
        <div v-for="job in scheduler.jobs" :key="job.id" class="item-block">
          <div><div class="font-medium">{{ job.id }}</div><div class="text-xs text-secondary mt-0.5">触发: {{ job.trigger }}</div></div>
          <div class="text-xs text-secondary shrink-0">{{ job.next_run ? `下次: ${new Date(job.next_run).toLocaleString('zh-CN')}` : '无调度' }}</div>
        </div>
      </div>
      <el-empty v-else description="暂无调度任务" />
    </el-card>

    <el-card shadow="never">
      <template #header>💾 数据新鲜度</template>
      <div v-if="freshnessRows.length" class="space-y-2">
        <div v-for="row in freshnessRows" :key="row.type" class="item-block">
          <div>
            <div class="font-medium">{{ row.type }}</div>
            <div class="text-xs text-secondary mt-0.5">记录数：{{ row.count }}</div>
          </div>
          <div class="text-xs text-secondary shrink-0">
            {{ row.newest_age_hours != null ? `最近更新 ${row.newest_age_hours} 小时前` : '无时间' }}
          </div>
        </div>
      </div>
      <el-empty v-else description="暂无新鲜度记录" />
    </el-card>
  </div>
</template>

<style scoped>
.page { max-width: 900px; margin: 0 auto; display: flex; flex-direction: column; gap: 24px; }
.stat-card { text-align: center; }
.stat-label { font-size: 12px; color: var(--text-secondary); margin-bottom: 4px; }
.stat-value { font-size: 18px; font-weight: 600; color: var(--text-primary); }
.item-block { padding: 12px; border-radius: 8px; background: var(--bg-tertiary); display: flex; justify-content: space-between; align-items: flex-start; }
</style>
