<script setup lang="ts">
import type { ScreenerRunSummary } from '@/stores/api'
import { formatLocalTime, STATUS_LABEL } from './labels'

defineProps<{
  runs: ScreenerRunSummary[]
  total: number
  page: number
  pageSize: number
  loading?: boolean
}>()
const emit = defineEmits<{
  (e: 'view-report', run: ScreenerRunSummary): void
  (e: 'view-detail', run: ScreenerRunSummary): void
  (e: 'update:page', page: number): void
  (e: 'update:page-size', size: number): void
}>()

function handleSizeChange(size: number) {
  emit('update:page-size', size)
  emit('update:page', 1)
}
</script>

<template>
  <el-card>
    <template #header>
      <span>历史运行</span>
    </template>
    <el-table :data="runs" size="small" v-loading="loading">
      <el-table-column label="时间" width="160">
        <template #default="{ row }">{{ formatLocalTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="状态" width="90">
        <template #default="{ row }">
          <el-tag size="small" :type="(STATUS_LABEL[row.status]?.type as any) || 'info'">
            {{ STATUS_LABEL[row.status]?.label || row.status }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="候选" prop="candidate_count" width="70" />
      <el-table-column label="推荐" prop="result_count" width="70" />
      <el-table-column label="操作" width="130">
        <template #default="{ row }">
          <el-button v-if="row.report_path" size="small" link type="primary" @click="emit('view-report', row)">报告</el-button>
          <el-button size="small" link @click="emit('view-detail', row)">明细</el-button>
        </template>
      </el-table-column>
    </el-table>
    <div class="pagination-row">
      <el-pagination
        :current-page="page"
        :page-size="pageSize"
        :total="total"
        :page-sizes="[10, 20, 50]"
        layout="total, sizes, prev, pager, next"
        size="small"
        background
        @current-change="(p: number) => emit('update:page', p)"
        @size-change="handleSizeChange"
      />
    </div>
  </el-card>
</template>

<style scoped>
.pagination-row { display: flex; justify-content: flex-end; margin-top: 12px; }
</style>
