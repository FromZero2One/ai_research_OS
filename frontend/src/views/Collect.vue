<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  useCancelCollectRun,
  useCollectRun,
  useCollectRuns,
  useCollectTasks,
  useRunCollectTask,
  type CollectRunStatus,
  type CollectTask,
} from '@/stores/api'
import { formatLocalTime } from '@/components/screener/labels'

const { data: tasksData } = useCollectTasks()
const { data: runsData } = useCollectRuns(20)
const tasks = computed(() => tasksData.value?.tasks || [])
const categoryList = computed(() => {
  const cats = tasksData.value?.categories || {}
  return Object.entries(cats)
    .map(([key, label]) => ({ key, label, tasks: tasks.value.filter((t) => t.category === key) }))
    .filter((c) => c.tasks.length)
})

const STATUS: Record<CollectRunStatus, { label: string; type: 'primary' | 'success' | 'danger' | 'info' | 'warning' }> = {
  running: { label: '运行中', type: 'primary' },
  success: { label: '成功', type: 'success' },
  failed: { label: '失败', type: 'danger' },
  cancelled: { label: '已取消', type: 'info' },
  interrupted: { label: '已中断', type: 'warning' },
}
function statusTag(status: string) {
  return STATUS[status as CollectRunStatus] || { label: status, type: 'info' as const }
}
function kindTag(kind: CollectTask['kind']) {
  if (kind === 'job') return { label: '调度任务', type: 'success' as const }
  if (kind === 'script') return { label: '采集脚本', type: 'primary' as const }
  return { label: '手动脚本', type: 'warning' as const }
}
function formatDuration(ms: number): string {
  if (ms < 1000) return `${ms}ms`
  const s = ms / 1000
  if (s < 60) return `${s.toFixed(1)}s`
  const m = Math.floor(s / 60)
  return `${m}m ${Math.round(s - m * 60)}s`
}

// ── 运行 / 取消 ──
const runTaskMutation = useRunCollectTask()
const cancelMutation = useCancelCollectRun()
const runTaskId = ref<string | null>(null)
const cancellingId = ref<string | null>(null)

async function handleRun(task: CollectTask) {
  if (task.long_running) {
    try {
      await ElMessageBox.confirm(
        `「${task.name}」耗时较长，将在后台运行并访问外部数据源，确认启动？`,
        '启动采集任务',
        { type: 'warning', confirmButtonText: '开始运行', cancelButtonText: '取消' },
      )
    } catch {
      return
    }
  }
  runTaskId.value = task.id
  try {
    const run = await runTaskMutation.mutateAsync(task.id)
    ElMessage.success(`已启动：${task.name}`)
    openRun(run.id)
  } catch (e: any) {
    ElMessage.error(e.message || '启动失败')
  } finally {
    runTaskId.value = null
  }
}

async function handleCancel(runId: string) {
  cancellingId.value = runId
  try {
    await cancelMutation.mutateAsync(runId)
    ElMessage.info('已发送取消请求')
  } catch (e: any) {
    ElMessage.error(e.message || '取消失败')
  } finally {
    cancellingId.value = null
  }
}

// ── 日志抽屉 ──
const drawerOpen = ref(false)
const selectedRunId = ref<string | null>(null)
const polling = ref(false)
const { data: runDetail } = useCollectRun(selectedRunId, polling)
watch(runDetail, (r) => {
  if (r && r.status !== 'running') polling.value = false
})
const logPreRef = ref<HTMLElement | null>(null)
async function scrollLogToBottom() {
  await nextTick()
  if (logPreRef.value) logPreRef.value.scrollTop = logPreRef.value.scrollHeight
}
watch(() => runDetail.value?.output?.length, scrollLogToBottom)
watch(drawerOpen, (open) => { if (open) scrollLogToBottom() })

function openRun(runId: string) {
  selectedRunId.value = runId
  polling.value = true
  drawerOpen.value = true
}

// ── 手动脚本命令 ──
const manualOpen = ref(false)
const manualTask = ref<CollectTask | null>(null)
function openManual(task: CollectTask) {
  manualTask.value = task
  manualOpen.value = true
}
async function copyManualCommands() {
  if (!manualTask.value) return
  try {
    await navigator.clipboard.writeText(manualTask.value.manual_commands.join('\n'))
    ElMessage.success('命令已复制')
  } catch {
    ElMessage.error('复制失败，请手动选择命令复制')
  }
}
</script>

<template>
  <div class="page">
    <div class="page-header">
      <h1 class="page-title">📥 数据采集</h1>
      <p class="page-desc">统一管理全项目数据采集脚本与日更任务：查看状态、后台运行、实时日志</p>
    </div>

    <el-card v-for="cat in categoryList" :key="cat.key" class="section">
      <template #header>
        <div class="card-header">
          <span>{{ cat.label }}</span>
          <span class="text-secondary cat-count">{{ cat.tasks.length }} 项</span>
        </div>
      </template>
      <div class="task-list">
        <div v-for="task in cat.tasks" :key="task.id" class="task-row">
          <div class="task-main">
            <div class="task-title">
              <span class="task-name">{{ task.name }}</span>
              <el-tag size="small" :type="kindTag(task.kind).type">{{ kindTag(task.kind).label }}</el-tag>
              <el-tag v-if="task.long_running" size="small" type="warning">耗时较长</el-tag>
              <el-tag v-if="task.running" size="small" type="primary" effect="dark">运行中</el-tag>
            </div>
            <div class="task-desc">{{ task.description }}</div>
            <div class="task-meta">
              <span v-if="task.table">数据表：{{ task.table }}</span>
              <span>{{ task.kind === 'job' ? `调度任务：${task.target}` : `脚本：backend/${task.target}` }}</span>
              <span v-if="task.kind === 'job' && task.next_run">下次自动运行：{{ formatLocalTime(task.next_run) }}</span>
            </div>
          </div>
          <div class="task-side">
            <div class="run-state">
              <template v-if="task.latest_run">
                <el-tag size="small" :type="statusTag(task.latest_run.status).type">
                  {{ statusTag(task.latest_run.status).label }}
                </el-tag>
                <span class="text-secondary">{{ formatLocalTime(task.latest_run.started_at) }}</span>
                <span v-if="task.latest_run.duration_ms != null" class="text-secondary">
                  · {{ formatDuration(task.latest_run.duration_ms) }}
                </span>
              </template>
              <span v-else class="text-secondary">尚未运行</span>
            </div>
            <div class="task-actions">
              <template v-if="task.kind === 'manual'">
                <el-button size="small" @click="openManual(task)">查看命令</el-button>
              </template>
              <template v-else>
                <el-button
                  v-if="task.running && task.latest_run"
                  size="small" type="danger" plain
                  :loading="cancellingId === task.latest_run.id"
                  @click="handleCancel(task.latest_run.id)"
                >取消</el-button>
                <el-button
                  v-else
                  size="small" type="primary"
                  :loading="runTaskId === task.id"
                  :disabled="task.running"
                  @click="handleRun(task)"
                >运行</el-button>
                <el-button v-if="task.latest_run" size="small" @click="openRun(task.latest_run.id)">日志</el-button>
              </template>
            </div>
          </div>
        </div>
      </div>
    </el-card>

    <el-card class="section">
      <template #header>
        <div class="card-header"><span>最近运行记录</span></div>
      </template>
      <el-table :data="runsData?.runs || []" size="small">
        <el-table-column label="任务" prop="task_name" min-width="160" />
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="statusTag(row.status).type">{{ statusTag(row.status).label }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="开始时间" width="160">
          <template #default="{ row }">{{ formatLocalTime(row.started_at) }}</template>
        </el-table-column>
        <el-table-column label="耗时" width="90">
          <template #default="{ row }">
            {{ row.duration_ms != null ? formatDuration(row.duration_ms) : '-' }}
          </template>
        </el-table-column>
        <el-table-column label="操作" width="80">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click="openRun(row.id)">日志</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!(runsData?.runs || []).length" description="暂无运行记录" :image-size="50" />
    </el-card>

    <el-drawer v-model="drawerOpen" size="62%" :title="`运行日志 · ${runDetail?.task_name || ''}`">
      <div v-if="runDetail" class="log-panel">
        <div class="log-meta">
          <el-tag size="small" :type="statusTag(runDetail.status).type">
            {{ statusTag(runDetail.status).label }}
          </el-tag>
          <span class="text-secondary">开始：{{ formatLocalTime(runDetail.started_at) }}</span>
          <span v-if="runDetail.duration_ms != null" class="text-secondary">
            耗时：{{ formatDuration(runDetail.duration_ms) }}
          </span>
          <span v-if="runDetail.exit_code != null" class="text-secondary">退出码：{{ runDetail.exit_code }}</span>
        </div>
        <div v-if="runDetail.error" class="log-error">⚠ {{ runDetail.error }}</div>
        <div v-if="runDetail.output_truncated" class="text-secondary log-note">输出较长，仅保留最近 400 行</div>
        <pre ref="logPreRef" class="log-output">{{ runDetail.output?.length ? runDetail.output.join('\n') : '（暂无输出）' }}</pre>
      </div>
      <el-empty v-else description="加载中..." :image-size="50" />
    </el-drawer>

    <el-dialog v-model="manualOpen" :title="`手动执行 · ${manualTask?.name || ''}`" width="720px">
      <template v-if="manualTask">
        <p class="manual-desc">{{ manualTask.description }}</p>
        <pre class="manual-cmd">{{ manualTask.manual_commands.join('\n') }}</pre>
        <div class="manual-actions">
          <el-button size="small" type="primary" @click="copyManualCommands">复制命令</el-button>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.page { max-width: 1100px; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }
.page-header { display: flex; flex-direction: column; gap: 4px; }
.card-header { display: flex; justify-content: space-between; align-items: center; }
.cat-count { font-size: 12px; }
.task-list { display: flex; flex-direction: column; }
.task-row { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; padding: 12px 0; border-bottom: 1px solid var(--border); }
.task-row:last-child { border-bottom: none; padding-bottom: 0; }
.task-row:first-child { padding-top: 0; }
.task-main { min-width: 0; flex: 1; display: flex; flex-direction: column; gap: 6px; }
.task-title { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.task-name { font-weight: 600; font-size: 14px; }
.task-desc { font-size: 13px; color: var(--text-secondary); line-height: 1.5; }
.task-meta { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 12px; color: var(--text-secondary); }
.task-side { display: flex; flex-direction: column; align-items: flex-end; gap: 8px; flex-shrink: 0; }
.run-state { display: flex; align-items: center; gap: 6px; font-size: 12px; white-space: nowrap; }
.task-actions { display: flex; gap: 6px; }
.log-panel { display: flex; flex-direction: column; gap: 10px; height: 100%; }
.log-meta { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 14px; font-size: 12px; }
.log-error { color: var(--danger); font-size: 13px; white-space: pre-wrap; }
.log-note { font-size: 12px; }
.log-output { margin: 0; padding: 12px; border-radius: 8px; background: var(--bg-primary); border: 1px solid var(--border); color: var(--text-primary); font-family: Consolas, 'Courier New', monospace; font-size: 12px; line-height: 1.6; white-space: pre-wrap; word-break: break-all; overflow: auto; max-height: calc(100vh - 190px); min-height: 200px; }
.manual-desc { margin: 0 0 12px; font-size: 13px; color: var(--text-secondary); line-height: 1.6; }
.manual-cmd { margin: 0; padding: 12px; border-radius: 8px; background: var(--bg-primary); border: 1px solid var(--border); color: var(--text-primary); font-family: Consolas, 'Courier New', monospace; font-size: 12px; line-height: 1.7; white-space: pre-wrap; word-break: break-all; }
.manual-actions { margin-top: 12px; display: flex; justify-content: flex-end; }
</style>
