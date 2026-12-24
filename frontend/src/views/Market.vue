<script setup lang="ts">
import { ref, computed } from 'vue'
import { useFinancialMetrics, useIngestPrices, useMarketPrices, useStockSearch } from '@/stores/api'
import FinancialBars from '@/components/FinancialBars.vue'
import StockChart from '@/components/StockChart.vue'
import StockSearch from '@/components/StockSearch.vue'

const tickerRef = ref('000002')
const period = ref<'daily' | 'weekly' | 'monthly'>('daily')
const tickerNames = ref<Record<string, string>>({})
const ingestPrices = useIngestPrices()
const { data: nameData } = useStockSearch(computed(() => tickerRef.value))

const { data: priceData, isPending } = useMarketPrices(tickerRef, 520)
const { data: finData } = useFinancialMetrics(tickerRef)

const prices = computed(() => priceData.value?.prices || [])
const financials = computed(() => finData.value?.metrics || [])
const isIngesting = computed(() => ingestPrices.isPending.value)

function refreshPrices() {
  if (tickerRef.value) ingestPrices.mutate(tickerRef.value)
}

const activeName = computed(() => {
  const known = tickerNames.value[tickerRef.value]
  if (known) return known
  const hit = nameData.value?.results.find((r) => r.symbol.toUpperCase() === tickerRef.value.toUpperCase())
  return hit?.name || ''
})
const latestPrice = computed(() => prices.value.length > 0 ? prices.value[0].close : null)
const latestDate = computed(() => prices.value.length > 0 ? prices.value[0].date : '')
const prevClose = computed(() => prices.value.length > 1 ? prices.value[1].close : null)
// 上一根 bar 距最新 bar 超过 14 个自然日视为历史数据断档（正常周末/长假不会超过），
// 此时不能用残缺的历史收盘价冒充「昨日收盘」计算涨跌幅。
const prevIsAdjacent = computed(() => {
  if (prices.value.length < 2) return false
  const cur = new Date(prices.value[0].date).getTime()
  const prev = new Date(prices.value[1].date).getTime()
  if (Number.isNaN(cur) || Number.isNaN(prev)) return false
  return (cur - prev) / 86400000 <= 14
})
const change = computed(() =>
  prevIsAdjacent.value && latestPrice.value != null && prevClose.value != null
    ? latestPrice.value - prevClose.value
    : null,
)
const changePct = computed(() => change.value != null && prevClose.value != null ? (change.value / prevClose.value) * 100 : null)
const revenueData = computed(() => financials.value.filter((m) => m.metric_name === 'revenue').reverse())
const incomeData = computed(() => financials.value.filter((m) => m.metric_name === 'net_income').reverse())

const summaryCards = computed(() => [
  { label: latestDate.value ? `最新收盘（${latestDate.value}）` : '最新收盘', value: latestPrice.value, fmt: (v: number) => v.toFixed(2) },
  { label: '最高', value: prices.value.length ? Math.max(...prices.value.map(p => p.high)) : null, fmt: (v: number) => v.toFixed(2) },
  { label: '最低', value: prices.value.length ? Math.min(...prices.value.map(p => p.low)) : null, fmt: (v: number) => v.toFixed(2) },
  { label: '均价', value: prices.value.length ? prices.value.reduce((s, p) => s + p.close, 0) / prices.value.length : null, fmt: (v: number) => v.toFixed(2) },
])

function getWeekKey(d: Date) { const start = new Date(d.getFullYear(), 0, 1); const diff = (d.getTime() - start.getTime() + 864e5) / 864e5; return `${d.getFullYear()}-W${String(Math.ceil(diff / 7)).padStart(2, '0')}` }

const chartPrices = computed(() => {
  if (period.value === 'daily' || prices.value.length === 0) return prices.value
  const groups = new Map<string, typeof prices.value>()
  for (const p of prices.value) {
    const d = new Date(p.date); const key = period.value === 'weekly' ? getWeekKey(d) : `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key)!.push(p)
  }
  return Array.from(groups.entries()).sort(([a], [b]) => a.localeCompare(b)).map(([_, bars]) => {
    const first = bars[bars.length - 1]; const last = bars[0]
    return { date: last.date, open: first.open, high: Math.max(...bars.map((b) => b.high)), low: Math.min(...bars.map((b) => b.low)), close: last.close, volume: bars.reduce((s, b) => s + b.volume, 0) }
  })
})

function onStockSelect(item: { symbol: string; name: string }) {
  tickerRef.value = item.symbol
  if (item.name) tickerNames.value = { ...tickerNames.value, [item.symbol]: item.name }
}

</script>

<template>
  <div class="page">
    <div class="page-header"><h1 class="page-title">📊 行情中心</h1><p class="page-desc">股票行情 · 财务指标 · 宏观数据</p></div>

    <StockSearch @select="onStockSelect" />

    <div class="flex items-center gap-3">
      <span class="text-xs text-secondary font-medium">K线周期</span>
      <el-radio-group v-model="period" size="small">
        <el-radio-button value="daily">日K</el-radio-button>
        <el-radio-button value="weekly">周K</el-radio-button>
        <el-radio-button value="monthly">月K</el-radio-button>
      </el-radio-group>
    </div>

    <div v-if="prices.length > 0" class="space-y-3">
      <div class="flex items-baseline gap-3">
        <h2 class="text-xl font-bold" style="color:var(--text-primary)">{{ activeName || tickerRef }}<span v-if="activeName" class="text-secondary text-base font-normal ml-2">{{ tickerRef }}</span></h2>
        <span v-if="change != null" :class="change > 0 ? 'price-up' : change < 0 ? 'price-down' : 'price-flat'" class="text-lg font-semibold">{{ change > 0 ? '+' : '' }}{{ change.toFixed(2) }} ({{ changePct?.toFixed(2) }}%)</span>
        <span v-else-if="prices.length > 1 && !prevIsAdjacent" class="text-xs text-secondary">
          历史行情不连续（上一根 {{ prices[1].date }}），暂不计算涨跌幅
        </span>
      </div>
      <el-row :gutter="12">
        <el-col v-for="s in summaryCards" :key="s.label" :span="6">
          <el-card shadow="never"><div class="text-xs text-secondary">{{ s.label }}</div><div class="text-lg font-bold mt-0.5" style="color:var(--text-primary)">{{ s.value != null ? s.fmt(s.value) : '—' }}</div></el-card>
        </el-col>
      </el-row>
    </div>

    <el-card shadow="never" class="chart-card">
      <div class="flex items-center justify-between mb-3">
        <span class="text-sm text-secondary">{{ tickerRef }} · K 线图<span v-if="latestDate"> · 最新 {{ latestDate }}</span></span>
        <div class="flex items-center gap-2">
          <span class="text-xs text-secondary">{{ isPending ? '加载中...' : chartPrices.length > 0 ? `${chartPrices.length}条 ✅` : '暂无数据' }}</span>
          <el-button size="small" :loading="isIngesting" @click="refreshPrices">刷新行情</el-button>
        </div>
      </div>
      <StockChart v-if="chartPrices.length > 0" :key="`${tickerRef}-${period}`" :prices="chartPrices" :height="420" :show-volume="true" />
      <div v-else class="chart-empty"><div v-if="isPending">加载中...</div><div v-else>暂无数据 — 点击「刷新行情」拉取</div></div>
    </el-card>

    <el-row :gutter="16">
      <el-col v-if="revenueData.length" :span="12">
        <el-card shadow="never"><template #header>营收趋势</template>
          <FinancialBars :data="revenueData" color="#4f8cff" />
        </el-card>
      </el-col>
      <el-col v-if="incomeData.length" :span="12">
        <el-card shadow="never"><template #header>净利润趋势</template>
          <FinancialBars :data="incomeData" color="#34d399" />
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<style scoped>
.page { max-width: 1100px; margin: 0 auto; display: flex; flex-direction: column; gap: 24px; }
.chart-card { padding: 16px; border-radius: 12px; }
.chart-empty { display: flex; align-items: center; justify-content: center; height: 256px; color: var(--text-secondary); }
/* A 股惯例：红涨绿跌 */
.price-up { color: var(--danger); }
.price-down { color: var(--success); }
.price-flat { color: var(--text-secondary); }
</style>
