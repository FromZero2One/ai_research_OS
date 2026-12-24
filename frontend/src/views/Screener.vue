<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useQueryClient } from '@tanstack/vue-query'
import { ElMessage } from 'element-plus'
import DOMPurify from 'dompurify'
import { marked } from 'marked'
import {
  useScreenerDataQuality,
  useScreenerLatestReport,
  useScreenerMetrics,
  useScreenerPresets,
  useScreenerRun,
  useScreenerRunReport,
  useRunScreenerSchedule,
  useScreenerRuns,
  useScreenerSchedule,
  useTriggerScreenerRunPresets,
  type ScreenerRunSummary,
} from '@/stores/api'
import ScreenerTrigger from '@/components/screener/ScreenerTrigger.vue'
import ScreenerRunTable from '@/components/screener/ScreenerRunTable.vue'
import ScreenerCandidateDetail from '@/components/screener/ScreenerCandidateDetail.vue'
import { formatLocalTime } from '@/components/screener/labels'

// ── 触发 + 运行状态轮询 ──
const qc = useQueryClient()
const activeRunId = ref<string | null>(null)
const { data: runsData, refetch: refetchRuns } = useScreenerRuns()

const activeStatus = computed(() => activeRun.value?.status)
// 进行中的运行每 3s 轮询详情
const { data: activeRun } = useScreenerRun(activeRunId, {
  poll: computed(() => !!activeRunId.value && running.value),
})
watch(activeStatus, (s) => {
  if (s === 'completed') ElMessage.success('筛选完成')
  if (s === 'failed') ElMessage.error(`筛选失败：${activeRun.value?.error || '未知原因'}`)
})

// 页面刷新/从别处触发后，自动接管仍在进行中的 run，否则不会轮询
watch(runsData, (v) => {
  if (activeRunId.value) return
  const active = (v?.runs || []).find((r) => ['pending', 'screening'].includes(r.status))
  if (active) activeRunId.value = active.id
}, { immediate: true })

// 定时任务（非当前正在盯的 run）失败时弹一次提醒——之前只在日志/历史里能看见。
// 首次加载只建立基线：历史里已有的失败记录不再刷屏，之后只提示新增失败。
const _notifiedFailedRuns = new Set<string>()
let _failedBaselineReady = false
watch(runsData, (v) => {
  if (!v) return
  const failed = (v.runs || []).filter((r) => r.status === 'failed')
  if (!_failedBaselineReady) {
    failed.forEach((r) => _notifiedFailedRuns.add(r.id))
    _failedBaselineReady = true
    return
  }
  for (const r of failed) {
    if (r.id !== activeRunId.value && !_notifiedFailedRuns.has(r.id)) {
      _notifiedFailedRuns.add(r.id)
      ElMessage.error(`定时筛选运行失败（${r.id.slice(0, 8)}）：${r.error || '未知原因'}`)
    }
  }
}, { immediate: true })

const running = computed(() =>
  activeStatus.value === 'pending' || activeStatus.value === 'screening'
  || (runsData.value?.runs || []).some((r) => ['pending', 'screening'].includes(r.status)),
)

watch(activeRun, (run) => {
  if (run && (run.status === 'completed' || run.status === 'failed')) {
    refetchRuns()
    qc.invalidateQueries({ queryKey: ['screener-latest-report'] })
    qc.invalidateQueries({ queryKey: ['screener-report', run.id] })
    qc.invalidateQueries({ queryKey: ['screener-data-quality'] })
  }
}, { immediate: true })

async function handleTrigger() {
  try {
    const run = await triggerPresets.mutateAsync(presetParams())
    activeRunId.value = run.id
    ElMessage.info('筛选已启动（预设模式），预计 1-2 分钟完成...')
  } catch (e: any) { ElMessage.error(e.message || '触发失败') }
}

// ── 预设组合模式 ──
const { data: presetsData } = useScreenerPresets()
const presets = computed(() => presetsData.value?.presets || [])
// v4-T5：全部预设都渲染（含已证伪）——「这套价值观被数据否决了」本身是
// 需要可见的信息；inactive 卡片灰态 + 不可勾选。
const activePresets = computed(() => presets.value)
const selectablePresets = computed(() => presets.value.filter((p) => p.is_active))
const selectedPresetIds = ref<string[]>([])
const pool = ref('all')

// 指标中文名，用于卡片上的规则摘要
const { data: metricsData } = useScreenerMetrics()
const metricNames = computed(
  () => new Map((metricsData.value?.metrics || []).map((m) => [m.key, m.name_cn])),
)

// 首次加载默认勾选内置标准；之后只裁剪已停用的预设，不覆盖用户选择
const defaultPresetSelectionApplied = ref(false)
watch(activePresets, (list) => {
  if (!list.length) return
  if (!defaultPresetSelectionApplied.value) {
    selectedPresetIds.value = list.filter((p) => p.is_builtin && p.is_active).map((p) => p.id)
    defaultPresetSelectionApplied.value = true
  } else {
    const activeIds = new Set(list.map((p) => p.id))
    selectedPresetIds.value = selectedPresetIds.value.filter((id) => activeIds.has(id))
  }
}, { immediate: true })

function presetParams() {
  return {
    mode: 'presets' as const,
    pool: pool.value,
    preset_ids: selectedPresetIds.value,
    combine: 'union' as const,
  }
}

const triggerPresets = useTriggerScreenerRunPresets()

// ── 数据质量 ──
const { data: dataQuality } = useScreenerDataQuality()

function formatPct(value?: number | null): string {
  return value === null || value === undefined ? '-' : `${(value * 100).toFixed(2)}%`
}

// ── 定时任务 ──
const { data: scheduleData } = useScreenerSchedule()
const runScheduleMutation = useRunScreenerSchedule()
const nextScheduleRun = computed(() => {
  const raw = scheduleData.value?.job?.next_run
  return raw ? formatLocalTime(raw) : '-'
})
async function runScheduleNow() {
  try {
    await runScheduleMutation.mutateAsync()
    ElMessage.success('定时选股已加入后台队列，完成后可在历史运行查看')
  } catch (e: any) {
    ElMessage.error(e.message || '触发失败')
  }
}

// ── 报告查看：默认最新报告，点击历史运行切换 ──
const viewingRunId = ref<string | null>(null)
const { data: latestReportData } = useScreenerLatestReport()
const { data: reportData } = useScreenerRunReport(viewingRunId)
const reportMarkdown = computed(() =>
  viewingRunId.value ? (reportData.value?.report ?? '') : (latestReportData.value?.report ?? ''),
)
const reportSource = computed(() =>
  viewingRunId.value
    ? `运行 ${viewingRunId.value.slice(0, 8)} · ${formatLocalTime(
      (runsData.value?.runs || []).find((r) => r.id === viewingRunId.value)?.created_at,
    )}`
    : '最新报告',
)
const reportHtml = computed(() => {
  if (!reportMarkdown.value) return ''
  return DOMPurify.sanitize(marked.parse(reportMarkdown.value, { async: false }) as string)
})

function viewReport(run: ScreenerRunSummary) {
  viewingRunId.value = run.report_path ? run.id : null
  if (!run.report_path) ElMessage.info('该运行尚无报告')
}
function backToLatest() {
  viewingRunId.value = null
}

// ── 候选明细 ──
const detailRunId = ref<string | null>(null)
const { data: detailData } = useScreenerRun(detailRunId)
function viewDetail(run: ScreenerRunSummary) {
  detailRunId.value = run.id
}
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">🎯 价值推荐清单</h1>
        <p class="page-desc">选择预设组合 → 触发筛选 → 查看价值推荐报告</p>
      </div>
    </div>

    <ScreenerTrigger
      v-model:pool="pool"
      v-model:selected="selectedPresetIds"
      :active-presets="activePresets"
      :selectable-presets="selectablePresets"
      :metric-names="metricNames"
      :running="running"
      :active-run="activeRun ?? null"
      @trigger="handleTrigger"
    />

    <!-- 数据质量 -->
    <el-card class="mt-3">
      <template #header>
        <div class="card-header">
          <span>数据质量</span>
          <el-tag
            v-if="dataQuality" size="small"
            :type="dataQuality.warnings.length ? 'warning' : 'success'"
          >{{ dataQuality.warnings.length ? `${dataQuality.warnings.length} 项提示` : '正常' }}</el-tag>
        </div>
      </template>
      <template v-if="dataQuality">
        <div class="dq-grid">
          <div><span class="text-secondary">财务期：</span>{{ dataQuality.financial.period || '-' }}（{{ dataQuality.financial.tickers }} 只）</div>
          <div>
            <span class="text-secondary">行情覆盖：</span>
            {{ dataQuality.prices.tickers_with_200_bars }}/{{ dataQuality.prices.companies }} 只
            （{{ formatPct(dataQuality.prices.coverage) }}）
          </div>
          <div><span class="text-secondary">最新行情：</span>{{ dataQuality.prices.last_price_date || '-' }}</div>
        </div>
        <div class="dq-metrics">
          <el-tag
            v-for="(m, key) in dataQuality.financial.metrics" :key="key" size="small"
            :type="m.coverage >= 0.8 ? 'success' : m.coverage >= 0.5 ? 'warning' : 'danger'"
          >{{ metricNames.get(key) || key }} {{ formatPct(m.coverage) }}</el-tag>
        </div>
        <div v-for="w in dataQuality.warnings" :key="w" class="run-error">⚠ {{ w }}</div>
      </template>
      <el-empty v-else description="加载中..." :image-size="40" />
    </el-card>

    <!-- 报告 -->
    <el-card class="mt-3">
      <template #header>
        <div class="card-header">
          <span>推荐报告 · {{ reportSource }}</span>
          <el-button v-if="viewingRunId" size="small" link type="primary" @click="backToLatest">回到最新报告</el-button>
        </div>
      </template>
      <div v-if="reportHtml" class="report-md" v-html="reportHtml" />
      <el-empty v-else-if="!running" description="暂无报告" :image-size="60" />
      <el-empty v-else description="筛选进行中，完成后生成报告..." :image-size="60" />
    </el-card>

    <!-- 定时任务 -->
    <el-card class="mt-3">
      <template #header>
        <div class="card-header">
          <span>定时任务</span>
          <el-tag size="small" :type="scheduleData?.scheduler_running ? 'success' : 'info'">
            {{ scheduleData?.scheduler_running ? '调度器运行中' : '调度器未运行' }}
          </el-tag>
        </div>
      </template>
      <div v-if="scheduleData" class="schedule-grid">
        <div><span class="text-secondary">计划：</span>{{ scheduleData.schedule }}</div>
        <div><span class="text-secondary">预设：</span>{{ scheduleData.presets.join('、') || '-' }}</div>
        <div><span class="text-secondary">下次：</span>{{ nextScheduleRun }}</div>
      </div>
      <div class="mt-2 flex items-center gap-2">
        <el-button
          size="small" type="primary" plain
          :loading="runScheduleMutation.isPending.value"
          @click="runScheduleNow"
        >立即运行定时选股</el-button>
        <span class="text-xs text-secondary">后台执行；失败仅记录日志（无推送）</span>
      </div>
    </el-card>

    <ScreenerRunTable
      class="mt-3"
      :runs="runsData?.runs || []"
      @view-report="viewReport"
      @view-detail="viewDetail"
    />

    <ScreenerCandidateDetail
      v-if="detailRunId"
      class="mt-3"
      :detail-run-id="detailRunId"
      :detail-data="detailData ?? null"
      @close="detailRunId = null"
    />
  </div>
</template>

<style scoped>
.card-header { display: flex; justify-content: space-between; align-items: center; }
.schedule-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 16px; font-size: 13px; }
.dq-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 16px; font-size: 13px; }
.dq-metrics { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.run-error { margin-top: 8px; color: var(--danger); font-size: 13px; white-space: pre-wrap; }
</style>
