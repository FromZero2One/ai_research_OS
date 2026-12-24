<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import DOMPurify from 'dompurify'
import { marked } from 'marked'
import { useScreenerRun, useScreenerRunReport } from '@/stores/api'
import { STATUS_LABEL, formatLocalTime } from '@/components/screener/labels'

const route = useRoute()
const router = useRouter()
const runId = computed(() => String(route.params.runId || ''))

const { data: run } = useScreenerRun(runId)
const { data: reportData, isPending: reportPending, isError: reportError, error: reportErrorObj } =
  useScreenerRunReport(runId)

const reportMarkdown = computed(() => reportData.value?.report ?? '')
const reportHtml = computed(() => {
  if (!reportMarkdown.value) return ''
  return DOMPurify.sanitize(marked.parse(reportMarkdown.value, { async: false }) as string)
})
const statusInfo = computed(() => (run.value ? STATUS_LABEL[run.value.status] : undefined))
const errorMessage = computed(() => {
  const e = reportErrorObj.value
  return e instanceof Error ? e.message : (reportPending.value ? '' : '报告加载失败')
})

function back() {
  router.push('/screener')
}
function openDetail() {
  router.push(`/screener/runs/${runId.value}`)
}
</script>

<template>
  <div class="page">
    <div class="page-header">
      <el-button link type="primary" @click="back">← 返回价值推荐清单</el-button>
      <h1 class="page-title">📄 推荐报告</h1>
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
            <span>推荐报告 · 运行 {{ runId.slice(0, 8) }}</span>
            <el-tag v-if="statusInfo" size="small" :type="(statusInfo.type as any) || 'info'">
              {{ statusInfo.label }}
            </el-tag>
          </div>
          <el-button size="small" link @click="openDetail">查看候选明细</el-button>
        </div>
      </template>
      <div v-if="reportHtml" class="report-md" v-html="reportHtml" />
      <el-empty v-else-if="reportPending" description="报告加载中..." :image-size="60" />
      <el-empty v-else :description="reportError ? errorMessage || '报告不存在' : '该运行尚无报告'" :image-size="60" />
    </el-card>
  </div>
</template>

<style scoped>
.page { max-width: 1100px; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }
.page-header { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; }
.card-header { display: flex; justify-content: space-between; align-items: center; }
.header-left { display: flex; align-items: center; gap: 8px; }
</style>
