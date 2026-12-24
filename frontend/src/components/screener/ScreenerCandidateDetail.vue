<script setup lang="ts">
import type { ScreenerRunDetail } from '@/stores/api'

const props = defineProps<{
  detailRunId: string
  detailData: ScreenerRunDetail | null
}>()
const emit = defineEmits<{ (e: 'close'): void }>()

const verdictLabel: Record<string, { label: string; type: string }> = {
  recommend: { label: '推荐', type: 'success' },
  reject: { label: '未通过', type: 'danger' },
  insufficient: { label: '数据不足', type: 'warning' },
  failed: { label: '判定失败', type: 'info' },
}
</script>

<template>
  <el-card>
    <template #header>
      <div class="card-header">
        <span>候选结果 {{ props.detailRunId.slice(0, 8) }}（{{ props.detailData?.judgements?.length || 0 }} 只）</span>
        <el-button size="small" link @click="emit('close')">关闭</el-button>
      </div>
    </template>
    <el-table :data="props.detailData?.judgements || []" size="small" max-height="380">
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
  </el-card>
</template>

<style scoped>
.card-header { display: flex; justify-content: space-between; align-items: center; }
</style>
