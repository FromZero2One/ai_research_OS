import { ElMessage } from 'element-plus'
import { keepPreviousData, useQuery, useMutation, useQueryClient, type UseQueryOptions } from '@tanstack/vue-query'
import { computed, toValue, type MaybeRefOrGetter } from 'vue'

const API_BASE = '/api'

// ── 查询错误统一弹提示（同一错误源 5 分钟内只报一次，防轮询刷屏）──
// v5 的 useQuery 没有 onError 选项——挂在 QueryCache 上全局生效，
// 在 main.ts 里通过 installQueryErrorToast(queryClient) 接线。
const _lastErrorAt = new Map<string, number>()
const _ERROR_THROTTLE_MS = 5 * 60 * 1000

function reportQueryError(source: string, error: unknown) {
  const msg = error instanceof Error ? error.message : String(error)
  const now = Date.now()
  const last = _lastErrorAt.get(source) || 0
  if (now - last < _ERROR_THROTTLE_MS) return
  _lastErrorAt.set(source, now)
  ElMessage.error(`数据加载失败（${source}）：${msg}`)
}

export function installQueryErrorToast(client: ReturnType<typeof useQueryClient>) {
  client.getQueryCache().subscribe((event: any) => {
    if (event?.type === 'updated' && event.action?.type === 'error' && event.query) {
      const key = JSON.stringify(event.query.queryKey ?? [])
      reportQueryError(key, event.action.error)
    }
  })
}

async function fetchApi<T>(path: string, options?: RequestInit): Promise<T> {
  const { headers, ...rest } = options || {}
  const mergedHeaders = new Headers(headers)
  if (!mergedHeaders.has('Content-Type')) mergedHeaders.set('Content-Type', 'application/json')
  const res = await fetch(`${API_BASE}${path}`, {
    ...rest,
    headers: mergedHeaders,
  })
  if (!res.ok) {
    const errorBody = await res.json().catch(() => ({ detail: res.statusText }))
    if (res.status === 422 && Array.isArray(errorBody.detail)) {
      const messages = errorBody.detail.map((e: any) => {
        const field = e.loc?.filter((s: string) => s !== 'body').join('.') || ''
        return field ? `${field}: ${e.msg}` : e.msg
      })
      throw new Error(messages.join('; '))
    }
    const detail = errorBody.detail ?? errorBody.error
    const message =
      typeof detail === 'string'
        ? detail
        : detail && typeof detail === 'object' && typeof detail.message === 'string'
          ? detail.message
          : detail != null
            ? JSON.stringify(detail)
            : `API error: ${res.status}`
    throw new Error(message)
  }
  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

// ── Generic hooks ──
export function useList<T>(
  key: MaybeRefOrGetter<readonly unknown[]>,
  url: MaybeRefOrGetter<string>,
  opts?: Partial<UseQueryOptions<T>>,
) {
  return useQuery<T>({
    queryKey: computed(() => toValue(key)),
    queryFn: () => fetchApi<T>(toValue(url)),
    ...opts,
  })
}

export function useGet<T>(key: MaybeRefOrGetter<readonly unknown[]>, url: MaybeRefOrGetter<string>, opts?: Partial<UseQueryOptions<T>>) {
  return useQuery<T>({
    queryKey: computed(() => toValue(key)),
    queryFn: () => fetchApi<T>(toValue(url)),
    enabled: computed(() => !!toValue(url)),
    ...opts,
  })
}

export function useCreate<TResult, TBody = any>(url: string, invalidateKeys?: string[][]) {
  const qc = useQueryClient()
  return useMutation<TResult, Error, TBody>({
    mutationFn: (body) => fetchApi<TResult>(url, { method: 'POST', body: JSON.stringify(body) }),
    onSuccess: () => { invalidateKeys?.forEach((key) => qc.invalidateQueries({ queryKey: key })) },
  })
}

// ── Market ──
export interface PricePoint { date: string; open: number; high: number; low: number; close: number; volume: number }
export interface MarketPricesResponse { ticker: string; count: number; prices: PricePoint[] }
export interface FinancialMetricPoint { fiscal_year: number; fiscal_period: string; metric_name: string; metric_value: number | null }
export interface StockSearchResult { symbol: string; name: string }

export function useMarketPrices(ticker: MaybeRefOrGetter<string>, limit: number = 120) {
  return useGet<MarketPricesResponse>(
    computed(() => ['market', toValue(ticker)]),
    computed(() => (toValue(ticker) ? `/market/prices/${toValue(ticker)}?limit=${limit}` : '')),
  )
}

export function useFinancialMetrics(ticker: MaybeRefOrGetter<string>) {
  return useGet<{ ticker: string; count: number; metrics: FinancialMetricPoint[] }>(
    computed(() => ['financials', toValue(ticker)]),
    computed(() => (toValue(ticker) ? `/market/financials/${toValue(ticker)}` : '')),
  )
}

export function useStockSearch(query: MaybeRefOrGetter<string>) {
  return useQuery<{ query: string; count: number; results: StockSearchResult[] }>({
    queryKey: ['stock-search', query],
    queryFn: () => { const q = toValue(query); return fetchApi(`/market/search?query=${encodeURIComponent(q)}&limit=10`) },
    enabled: () => !!toValue(query),
  })
}

export function useIngestPrices() {
  const qc = useQueryClient()
  return useMutation<unknown, Error, string>({
    mutationFn: (ticker) => fetchApi(`/market/prices/${ticker}/ingest`, { method: 'POST' }),
    onSuccess: (_, ticker) => { qc.invalidateQueries({ queryKey: ['market', ticker] }) },
  })
}

// ── System ──
export interface SystemStatus {
  scheduler: {
    running?: boolean
    jobs?: { id: string; next_run: string | null; trigger: string }[]
    last_results?: Record<string, any>
  }
  screener: {
    schedule: string
    presets: string[]
    job: { id: string; next_run: string | null; trigger: string } | null
  }
  freshness: Record<string, {
    count: number
    newest_checked_at: string | null
    newest_age_hours: number | null
    oldest_age_hours: number | null
  }>
}
export function useSystemStatus() {
  return useQuery<SystemStatus>({
    queryKey: ['system-status'],
    queryFn: () => fetchApi('/system/status'),
    refetchInterval: 30_000,
  })
}

// ── Screener（智能选股）──
export interface ScreenerRunSummary {
  id: string; status: string; criteria_hash: string
  candidate_count: number | null; result_count: number | null
  report_path: string | null; error: string | null
  created_at: string | null; finished_at: string | null
}
export interface ScreenerJudgement {
  ticker: string; name: string
  recommend: boolean | null
  /** 确定性三态判定（后端 verdict）：recommend/reject/insufficient/failed */
  verdict: string | null
  reasons: string[]; criteria_hits: { criterion: string; hit: boolean; evidence?: string }[]
  snapshot: Record<string, any> | null
  status: string; error: string | null
}
export interface ScreenerRunDetail extends ScreenerRunSummary {
  rules: Record<string, any> | null; started_at: string | null
  judgements: ScreenerJudgement[]
}

export interface ScreenerRunsResponse {
  total: number; limit: number; offset: number; runs: ScreenerRunSummary[]
}
export function useScreenerRuns(
  limit: MaybeRefOrGetter<number> = 50,
  offset: MaybeRefOrGetter<number> = 0,
) {
  return useGet<ScreenerRunsResponse>(
    computed(() => ['screener-runs', toValue(limit), toValue(offset)]),
    computed(() => `/screener/runs?limit=${toValue(limit)}&offset=${toValue(offset)}`),
    // 翻页时保留上一页数据，避免 total 短暂为 0 导致分页器把页码夹回第 1 页
    { placeholderData: keepPreviousData },
  )
}
export function useScreenerRun(id: MaybeRefOrGetter<string | null>, opts?: { poll?: MaybeRefOrGetter<boolean> }) {
  return useGet<ScreenerRunDetail>(
    computed(() => ['screener-run', toValue(id) ?? '']),
    computed(() => (toValue(id) ? `/screener/runs/${toValue(id)}` : '')),
    {
      refetchInterval: computed(() => (toValue(opts?.poll ?? false) ? 3_000 : false)),
    },
  )
}
export function useTriggerScreenerRun(invalidateKeys: string[][] = [['screener-runs']]) {
  return useCreate<{ id: string; status: string }>('/screener/runs', invalidateKeys)
}
export interface ScreenerScheduleInfo {
  scheduler_running: boolean
  job: { id: string; next_run: string | null; trigger: string } | null
  schedule: string
  presets: string[]
}
export function useScreenerSchedule() {
  return useGet<ScreenerScheduleInfo>(
    ['screener-schedule'],
    '/screener/schedule',
    { refetchInterval: 30_000 },
  )
}
export function useRunScreenerSchedule() {
  const qc = useQueryClient()
  return useMutation<{ status: string }, Error, void>({
    mutationFn: () => fetchApi('/screener/schedule/run', { method: 'POST' }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['screener-runs'] })
      qc.invalidateQueries({ queryKey: ['system-status'] })
    },
  })
}
export function useScreenerLatestReport() {
  return useGet<{ run_id: string; report: string }>(
    ['screener-latest-report'],
    '/screener/latest-report',
    { retry: 0 },
  )
}
export function useScreenerRunReport(id: MaybeRefOrGetter<string | null>) {
  return useGet<{ report: string }>(
    computed(() => ['screener-report', toValue(id) ?? '']),
    computed(() => (toValue(id) ? `/screener/runs/${toValue(id)}/report` : '')),
  )
}

export interface ScreenerDataQuality {
  financial: {
    period: string | null
    tickers: number
    metrics: Record<string, { count: number; coverage: number }>
  }
  prices: {
    companies: number
    tickers_with_200_bars: number
    coverage: number
    last_price_date: string | null
  }
  warnings: string[]
}
export function useScreenerDataQuality() {
  return useGet<ScreenerDataQuality>(
    ['screener-data-quality'],
    '/screener/data-quality',
    { refetchInterval: 60_000 },
  )
}

// ── Screener 预设库（v1.5）──
export interface ScreenerMetricDef {
  key: string; name_cn: string; category: string
  data_source: string; description: string | null
}
export interface ScreenerPreset {
  id: string; name: string; description: string | null; style_tag: string | null
  quant_rules: { metric: string; op: string; value: number; missing_data_policy: string }[]
  qualitative: string[]; suggested_pool: string
  is_builtin: boolean; is_active: boolean
}
export interface TriggerParamsBody {
  mode: 'presets'
  pool: string
  preset_ids: string[]
  combine: 'union'
}

export function useScreenerMetrics() {
  return useGet<{ metrics: ScreenerMetricDef[] }>(['screener-metrics'], '/screener/metrics')
}
export function useScreenerPresets() {
  return useGet<{ presets: ScreenerPreset[] }>(['screener-presets'], '/screener/presets')
}
export function useTriggerScreenerRunPresets(invalidateKeys: string[][] = [['screener-runs']]) {
  return useCreate<{ id: string; status: string; mode: string | null; combine: string | null }>(
    '/screener/runs', invalidateKeys,
  )
}

// ── 数据采集 ──
export type CollectRunStatus = 'running' | 'success' | 'failed' | 'cancelled' | 'interrupted'
export interface CollectRunSummary {
  id: string; task_id: string; task_name: string; kind: string
  status: CollectRunStatus
  started_at: string; finished_at: string | null; duration_ms: number | null
  exit_code: number | null; error: string | null
}
export interface CollectRunDetail extends CollectRunSummary {
  output: string[]; output_truncated: boolean
}
export interface CollectTask {
  id: string; name: string; category: string; description: string
  kind: 'job' | 'script' | 'manual'; target: string; args: string[]; table: string
  long_running: boolean; manual_commands: string[]
  latest_run: CollectRunSummary | null; running: boolean; next_run: string | null
}
export function useCollectTasks() {
  return useGet<{ categories: Record<string, string>; tasks: CollectTask[] }>(
    ['collect-tasks'], '/collect/tasks', { refetchInterval: 3_000 },
  )
}
export function useCollectRuns(limit: number = 20) {
  return useGet<{ runs: CollectRunSummary[] }>(
    ['collect-runs', limit], `/collect/runs?limit=${limit}`, { refetchInterval: 5_000 },
  )
}
export function useCollectRun(id: MaybeRefOrGetter<string | null>, poll: MaybeRefOrGetter<boolean>) {
  return useGet<CollectRunDetail>(
    computed(() => ['collect-run', toValue(id) ?? '']),
    computed(() => (toValue(id) ? `/collect/runs/${toValue(id)}` : '')),
    { refetchInterval: computed(() => (toValue(poll) ? 1_500 : false)) },
  )
}
export function useRunCollectTask() {
  const qc = useQueryClient()
  return useMutation<CollectRunSummary, Error, string>({
    mutationFn: (taskId) => fetchApi(`/collect/tasks/${taskId}/run`, { method: 'POST' }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['collect-tasks'] })
      qc.invalidateQueries({ queryKey: ['collect-runs'] })
    },
  })
}
export function useCancelCollectRun() {
  const qc = useQueryClient()
  return useMutation<CollectRunSummary, Error, string>({
    mutationFn: (runId) => fetchApi(`/collect/runs/${runId}/cancel`, { method: 'POST' }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['collect-tasks'] })
      qc.invalidateQueries({ queryKey: ['collect-runs'] })
    },
  })
}
