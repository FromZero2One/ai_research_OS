export const STATUS_LABEL: Record<string, { label: string; type: string }> = {
  pending: { label: '排队中', type: 'info' },
  screening: { label: '初筛中', type: 'warning' },
  cancelled: { label: '已取消', type: 'info' },
  completed: { label: '已完成', type: 'success' },
  failed: { label: '失败', type: 'danger' },
}

export const STAGE_DESC: Record<string, string> = {
  pending: '等待调度中，稍后开始初筛',
  screening: '正在采集全市场快照并执行量化初筛',
  completed: '筛选完成，报告已生成',
  failed: '筛选失败，请查看错误信息',
}

export function formatLocalTime(iso?: string | null): string {
  if (!iso) return '-'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleString('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hour12: false,
  })
}
