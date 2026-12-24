<script setup lang="ts">
/**
 * StockSearch — reusable stock ticker search with dropdown.
 *
 * Usage:
 *   <StockSearch v-model="ticker" @select="onSelect" />
 *
 *   <StockSearch @select="(s: { symbol: string; name: string }) => { ... }" />
 */
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { useStockSearch } from '@/stores/api'

const props = withDefaults(defineProps<{
  modelValue?: string
  placeholder?: string
  size?: '' | 'large' | 'default' | 'small'
}>(), {
  modelValue: '',
  placeholder: '搜索股票代码或名称...',
  size: 'default',
})

const emit = defineEmits<{
  (e: 'update:modelValue', val: string): void
  (e: 'select', item: { symbol: string; name: string }): void
}>()

interface StockOption {
  symbol: string
  name: string
}

const HISTORY_KEY = 'stock-search-history'
const HISTORY_LIMIT = 10

function loadHistory(): StockOption[] {
  try {
    const raw = localStorage.getItem(HISTORY_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    return parsed
      .filter((x): x is StockOption => !!x && typeof x.symbol === 'string')
      .slice(0, HISTORY_LIMIT)
  } catch {
    return []
  }
}

const searchQ = ref(props.modelValue)
const debouncedQ = ref(props.modelValue)
const showDrop = ref(false)
const highlightIdx = ref(-1)
const wrapRef = ref<HTMLDivElement | null>(null)
const history = ref<StockOption[]>(loadHistory())
let debounceTimer: ReturnType<typeof setTimeout>

const { data: searchData } = useStockSearch(
  computed(() => showDrop.value ? debouncedQ.value : '')
)
const searchResults = computed(() => searchData.value?.results || [])
// 输入为空且聚焦时展示搜索历史；输入内容时展示接口搜索结果
const dropdownItems = computed<StockOption[]>(() =>
  searchQ.value ? searchResults.value : history.value
)

function saveHistory() {
  try {
    localStorage.setItem(HISTORY_KEY, JSON.stringify(history.value))
  } catch {
    // 隐私模式/存储不可用时忽略，仅当次会话内有效
  }
}
function rememberStock(item: StockOption) {
  history.value = [item, ...history.value.filter((h) => h.symbol !== item.symbol)]
    .slice(0, HISTORY_LIMIT)
  saveHistory()
}
function clearHistory() {
  history.value = []
  highlightIdx.value = -1
  saveHistory()
}

// Sync internal searchQ with external modelValue
watch(() => props.modelValue, (v) => { searchQ.value = v; debouncedQ.value = v })

// Debounce search: 300ms after last keystroke
watch(searchQ, (v) => {
  highlightIdx.value = -1
  clearTimeout(debounceTimer)
  debounceTimer = setTimeout(() => { debouncedQ.value = v }, 300)
})
watch(searchData, () => { highlightIdx.value = -1 })

function onInput(val: string) {
  searchQ.value = val
  showDrop.value = true
  emit('update:modelValue', val)
}

function handleSelect(symbol: string, name: string) {
  rememberStock({ symbol, name })
  searchQ.value = symbol
  showDrop.value = false
  emit('update:modelValue', symbol)
  emit('select', { symbol, name })
}

function onKeydown(e: KeyboardEvent) {
  if (!showDrop.value) return
  const items = dropdownItems.value
  if (e.key === 'ArrowDown') {
    e.preventDefault()
    highlightIdx.value = Math.min(highlightIdx.value + 1, items.length - 1)
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    highlightIdx.value = Math.max(highlightIdx.value - 1, 0)
  } else if (e.key === 'Enter' && highlightIdx.value >= 0) {
    e.preventDefault()
    const r = items[highlightIdx.value]
    if (r) handleSelect(r.symbol, r.name)
  } else if (e.key === 'Escape') {
    showDrop.value = false
  }
}

function onClickOutside(e: MouseEvent) {
  if (wrapRef.value && !wrapRef.value.contains(e.target as Node)) {
    showDrop.value = false
  }
}

onMounted(() => document.addEventListener('mousedown', onClickOutside))
onUnmounted(() => document.removeEventListener('mousedown', onClickOutside))
</script>

<template>
  <div ref="wrapRef" class="stock-search-wrap" @keydown="onKeydown">
    <el-input
      :model-value="searchQ"
      @update:model-value="onInput"
      :placeholder="placeholder"
      :size="size"
      @focus="showDrop = true"
      clearable
    />
    <div v-if="showDrop && (searchQ || history.length)" class="stock-search-dropdown">
      <template v-if="!searchQ">
        <div class="stock-search-history-head">
          <span>搜索历史</span>
          <button type="button" class="stock-search-clear" @click="clearHistory">清空</button>
        </div>
        <button
          v-for="(r, i) in history"
          :key="`h-${r.symbol}`"
          class="stock-search-item"
          :class="{ active: i === highlightIdx }"
          @click="handleSelect(r.symbol, r.name)"
          @mouseenter="highlightIdx = i"
        >
          <span class="stock-search-symbol">{{ r.symbol }}</span>
          <span v-if="r.name" class="stock-search-name">{{ r.name }}</span>
        </button>
      </template>
      <template v-else>
        <div v-if="!searchResults.length" class="stock-search-empty">无匹配结果</div>
        <button
          v-for="(r, i) in searchResults"
          :key="r.symbol"
          class="stock-search-item"
          :class="{ active: i === highlightIdx }"
          @click="handleSelect(r.symbol, r.name)"
          @mouseenter="highlightIdx = i"
        >
          <span class="stock-search-symbol">{{ r.symbol }}</span>
          <span v-if="r.name" class="stock-search-name">{{ r.name }}</span>
        </button>
      </template>
    </div>
  </div>
</template>

<style scoped>
.stock-search-wrap {
  position: relative;
}
.stock-search-dropdown {
  position: absolute;
  z-index: 10;
  width: 100%;
  margin-top: 4px;
  border-radius: 8px;
  background: var(--bg-secondary);
  border: 1px solid var(--border);
  box-shadow: 0 4px 12px rgba(0,0,0,0.3);
  max-height: 256px;
  overflow-y: auto;
}
.stock-search-empty {
  padding: 12px;
  text-align: center;
  color: var(--text-secondary);
  font-size: 14px;
}
.stock-search-history-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px 6px;
  font-size: 12px;
  color: var(--text-secondary);
}
.stock-search-clear {
  padding: 0;
  border: none;
  background: none;
  color: var(--accent);
  font-size: 12px;
  cursor: pointer;
}
.stock-search-clear:hover {
  color: var(--accent-hover);
}
.stock-search-item {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  padding: 10px 12px;
  text-align: left;
  background: none;
  border: none;
  cursor: pointer;
  font-size: 14px;
}
.stock-search-item:hover,
.stock-search-item.active {
  background: var(--bg-tertiary);
}
.stock-search-symbol {
  font-family: monospace;
  color: var(--accent);
}
.stock-search-name {
  color: var(--text-primary);
}
</style>
