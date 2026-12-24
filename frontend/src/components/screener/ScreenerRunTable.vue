<script setup lang="ts">
import type { ScreenerRunSummary } from '@/stores/api'
import { formatLocalTime, STATUS_LABEL } from './labels'

defineProps<{ runs: ScreenerRunSummary[] }>()
const emit = defineEmits<{
  (e: 'view-report', run: ScreenerRunSummary): void
  (e: 'view-detail', run: ScreenerRunSummary): void
}>()
</script>

<template>
  <el-card>
    <template #header>
      <span>历史运行</span>
    </template>
    <el-table :data="runs" size="small">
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
  </el-card>
</template>
