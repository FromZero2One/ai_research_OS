<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useQueryClient } from '@tanstack/vue-query'
import { ElMessage } from 'element-plus'
import {
  useScreenerDataQuality,
  useScreenerLatestReport,
  useScreenerMetrics,
  useScreenerPresets,
  useScreenerRun,
  useRunScreenerSchedule,
  useScreenerRuns,
  useScreenerSchedule,
  useTriggerScreenerRunPresets,
  type ScreenerRunSummary,
} from '@/stores/api'
import ScreenerTrigger from '@/components/screener/ScreenerTrigger.vue'
import ScreenerRunTable from '@/components/screener/ScreenerRunTable.vue'
import { formatLocalTime } from '@/components/screener/labels'

const router = useRouter()

// ── 触发 + 运行状态轮询 ──
const qc = useQueryClient()
const activeRunId = ref<string | null>(null)
// 历史运行分页：表格当前页 + 最新 20 条（用于接管进行中的 run、失败提醒与最新报告摘要）
const page = ref(1)
const pageSize = ref(10)
const runsOffset = computed(() => (page.value - 1) * pageSize.value)
const { data: runsData } = useScreenerRuns(pageSize, runsOffset)
const { data: headRunsData } = useScreenerRuns(20, 0)
const runsTotal = computed(() => runsData.value?.total ?? 0)
// 只在当前页数据已返回时校正页码（切换查询的过渡期 total 为 0，不能据此重置）
watch([runsTotal, pageSize], () => {
  if (!runsData.value) return
  const maxPage = Math.max(1, Math.ceil(runsData.value.total / pageSize.value))
  if (page.value > maxPage) page.value = maxPage
})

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
watch(headRunsData, (v) => {
  if (activeRunId.value) return
  const active = (v?.runs || []).find((r) => ['pending', 'screening'].includes(r.status))
  if (active) activeRunId.value = active.id
}, { immediate: true })

// 定时任务（非当前正在盯的 run）失败时弹一次提醒——之前只在日志/历史里能看见。
// 首次加载只建立基线：历史里已有的失败记录不再刷屏，之后只提示新增失败。
const _notifiedFailedRuns = new Set<string>()
let _failedBaselineReady = false
watch(headRunsData, (v) => {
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
  || (headRunsData.value?.runs || []).some((r) => ['pending', 'screening'].includes(r.status)),
)

watch(activeRun, (run) => {
  if (run && (run.status === 'completed' || run.status === 'failed')) {
    qc.invalidateQueries({ queryKey: ['screener-runs'] })
    qc.invalidateQueries({ queryKey: ['screener-latest-report'] })
    qc.invalidateQueries({ queryKey: ['screener-report', run.id] })
    qc.invalidateQueries({ queryKey: ['screener-data-quality'] })
  }
}, { immediate: true })

async function handleTrigger() {
  try {
    const run = await triggerPresets.mutateAsync(presetParams())
    activeRunId.value = run.id
    page.value = 1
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
    page.value = 1
    ElMessage.success('定时选股已加入后台队列，完成后可在历史运行查看')
  } catch (e: any) {
    ElMessage.error(e.message || '触发失败')
  }
}

// ── 报告入口：首页只保留最新报告入口；报告正文与候选「明细」均在独立页面展示 ──
const { data: latestReportData } = useScreenerLatestReport()
const latestReportRun = computed(() =>
  (headRunsData.value?.runs || []).find((r) => r.id === latestReportData.value?.run_id),
)

function openLatestReport() {
  if (latestReportData.value?.run_id) router.push(`/screener/runs/${latestReportData.value.run_id}/report`)
}
function viewReport(run: ScreenerRunSummary) {
  if (!run.report_path) {
    ElMessage.info('该运行尚无报告')
    return
  }
  router.push(`/screener/runs/${run.id}/report`)
}
function viewDetail(run: ScreenerRunSummary) {
  router.push(`/screener/runs/${run.id}`)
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

    <!-- 最新报告入口（报告正文在独立页面展示） -->
    <el-card class="mt-3">
      <div class="latest-report-row">
        <div class="latest-report-info">
          <span class="latest-report-title">推荐报告 · 最新报告</span>
          <template v-if="latestReportData?.run_id">
            <span class="text-secondary">
              运行 {{ latestReportData.run_id.slice(0, 8) }}
              <template v-if="latestReportRun"> · {{ formatLocalTime(latestReportRun.created_at) }}</template>
              <template v-if="latestReportRun">
                · 候选 {{ latestReportRun.candidate_count ?? '-' }} 只 / 推荐 {{ latestReportRun.result_count ?? '-' }} 只
              </template>
            </span>
          </template>
          <span v-else-if="running" class="text-secondary">筛选进行中，完成后生成报告...</span>
          <span v-else class="text-secondary">暂无报告</span>
        </div>
        <el-button
          v-if="latestReportData?.run_id"
          size="small" type="primary" plain
          @click="openLatestReport"
        >查看最新报告</el-button>
      </div>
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
      v-model:page="page"
      v-model:page-size="pageSize"
      :runs="runsData?.runs || []"
      :total="runsTotal"
      :loading="!runsData"
      @view-report="viewReport"
      @view-detail="viewDetail"
    />
  </div>
</template>

<style scoped>
.card-header { display: flex; justify-content: space-between; align-items: center; }
.latest-report-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.latest-report-info { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 10px; font-size: 13px; }
.latest-report-title { font-weight: 600; }
.schedule-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 16px; font-size: 13px; }
.dq-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 16px; font-size: 13px; }
.dq-metrics { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.run-error { margin-top: 8px; color: var(--danger); font-size: 13px; white-space: pre-wrap; }
</style>
