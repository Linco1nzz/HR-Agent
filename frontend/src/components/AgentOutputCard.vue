<script setup lang="ts">
import { computed, ref } from 'vue'

import type { AgentOutput } from '@/api/types'
import JdMarkdown from '@/components/JdMarkdown.vue'

const COLLAPSE_THRESHOLD = 1200

const props = defineProps<{
  output: AgentOutput
}>()

const LABELS: Record<string, string> = {
  jd: 'JD',
  scoring_criteria: '评分标准',
  interview_plan: '面试方案',
}

const expanded = ref(false)
const isLong = computed(() => props.output.content.length > COLLAPSE_THRESHOLD)
const collapsed = computed(() => isLong.value && !expanded.value)
const label = computed(() => LABELS[props.output.resource] ?? '产出')

async function handleCopy(): Promise<void> {
  try {
    await navigator.clipboard.writeText(props.output.content)
    ElMessage.success('已复制')
  } catch {
    ElMessage.error('复制失败，请手动选择内容复制')
  }
}
</script>

<template>
  <article class="agent-output">
    <header class="agent-output__head">
      <el-tag size="small" type="primary" effect="light" round>{{ label }}</el-tag>
      <h4 class="agent-output__title">{{ output.title || '未命名' }}</h4>
      <el-tag v-if="output.resource_id" size="small" type="success" effect="plain" round>
        已保存
      </el-tag>
      <el-button text size="small" class="agent-output__copy" @click="handleCopy">复制</el-button>
    </header>

    <div class="agent-output__body" :class="{ 'is-collapsed': collapsed }">
      <JdMarkdown :content="output.content" />
    </div>

    <div v-if="isLong" class="agent-output__footer">
      <el-button text size="small" @click="expanded = !expanded">
        {{ expanded ? '收起' : '展开全文' }}
      </el-button>
    </div>
  </article>
</template>

<style scoped>
.agent-output {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px 16px;
  background: #ffffff;
  border: 1px solid #e3ebf7;
  border-radius: 14px;
  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.05);
}

.agent-output__head {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.agent-output__title {
  min-width: 0;
  overflow: hidden;
  font-size: 14px;
  font-weight: 700;
  color: #0f172a;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.agent-output__copy {
  margin-left: auto;
}

.agent-output__body {
  position: relative;
  font-size: 13px;
  line-height: 1.8;
  color: #1e293b;
}

.agent-output__body.is-collapsed {
  max-height: 360px;
  overflow: hidden;
}

.agent-output__body.is-collapsed::after {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  height: 56px;
  content: '';
  background: linear-gradient(180deg, rgba(255, 255, 255, 0), #ffffff);
}

.agent-output__footer {
  display: flex;
  justify-content: center;
}
</style>
