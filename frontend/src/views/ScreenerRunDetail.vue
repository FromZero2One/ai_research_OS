<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useScreenerRun } from '@/stores/api'
import { STATUS_LABEL, formatLocalTime } from '@/components/screener/labels'

const route = useRoute()
const router = useRouter()
const runId = computed(() => String(route.params.runId || ''))

// 运行未结束时每 3s 轮询，结束后停止
const polling = ref(true)
const { data: run, isPending } = useScreenerRun(runId, { poll: polling })
watch(runId, () => { polling.value = true })
watch(run, (r) => {
  if (r) polling.value = ['pending', 'screening'].includes(r.status)
}, { immediate: true })

const statusInfo = computed(() => (run.value ? STATUS_LABEL[run.value.status] : undefined))
const judgements = computed(() => run.value?.judgements || [])

const verdictLabel: Record<string, { label: string; type: string }> = {
  recommend: { label: '推荐', type: 'success' },
  reject: { label: '未通过', type: 'danger' },
  insufficient: { label: '数据不足', type: 'warning' },
  failed: { label: '判定失败', type: 'info' },
}

function back() {
  router.push('/screener')
}
function openReport() {
  router.push(`/screener/runs/${runId.value}/report`)
}
</script>

<template>
  <div class="page">
    <div class="page-header">
      <el-button link type="primary" @click="back">← 返回价值推荐清单</el-button>
      <h1 class="page-title">📋 候选明细</h1>
      <p class="page-desc">
        运行 {{ runId.slice(0, 8) }}
        <template v-if="run">
          · {{ formatLocalTime(run.created_at || run.started_at) }}
          · 候选 {{ run.candidate_count ?? '-' }} 只 / 推荐 {{ run.result_count ?? '-' }} 只
        </template>
      </p>
    </div>

    <el-card>
      <template #header>
        <div class="card-header">
          <div class="header-left">
            <span>候选结果 {{ runId.slice(0, 8) }}（{{ judgements.length }} 只）</span>
            <el-tag v-if="statusInfo" size="small" :type="(statusInfo.type as any) || 'info'">
              {{ statusInfo.label }}
            </el-tag>
          </div>
          <el-button v-if="run?.report_path" size="small" link type="primary" @click="openReport">查看报告</el-button>
        </div>
      </template>
      <div v-if="run?.error" class="run-error">⚠ {{ run.error }}</div>
      <el-table :data="judgements" size="small" max-height="calc(100vh - 280px)">
        <el-table-column label="代码" prop="ticker" width="80" />
        <el-table-column label="名称" prop="name" width="100" />
        <el-table-column label="结论" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="(verdictLabel[row.verdict]?.type as any) || 'info'">
              {{ verdictLabel[row.verdict]?.label || row.verdict || '-' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="行业" width="90">
          <template #default="{ row }">{{ row.snapshot?.industry || '-' }}</template>
        </el-table-column>
        <el-table-column label="现价" width="80">
          <template #default="{ row }">{{ row.snapshot?.price ?? '-' }}</template>
        </el-table-column>
        <el-table-column label="理由/错误" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">
            {{ row.error || (row.reasons || []).join('；') || '-' }}
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!judgements.length" :description="isPending ? '加载中...' : '暂无候选明细'" :image-size="60" />
    </el-card>
  </div>
</template>

<style scoped>
.page { max-width: 1100px; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }
.page-header { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; }
.card-header { display: flex; justify-content: space-between; align-items: center; }
.header-left { display: flex; align-items: center; gap: 8px; }
.run-error { margin-bottom: 8px; color: var(--danger); font-size: 13px; white-space: pre-wrap; }
</style>
