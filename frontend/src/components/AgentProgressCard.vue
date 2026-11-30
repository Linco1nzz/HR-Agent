<script setup lang="ts">
import { computed, ref } from 'vue'

import type { Component } from 'vue'

import { CircleCheck, CircleClose, Clock, Loading, Warning } from '@element-plus/icons-vue'

import type {
  AgentDecisionAction,
  AgentProgress,
  AgentProgressStep,
  AgentStepStatus,
} from '@/api/types'

type TagType = 'primary' | 'success' | 'info' | 'warning' | 'danger'

const STATUS: Record<AgentStepStatus, { label: string; tag: TagType; icon: Component }> = {
  pending: { label: '待执行', tag: 'info', icon: Clock },
  running: { label: '执行中', tag: 'primary', icon: Loading },
  waiting_confirm: { label: '待确认', tag: 'warning', icon: Warning },
  completed: { label: '已完成', tag: 'success', icon: CircleCheck },
  failed: { label: '失败', tag: 'danger', icon: CircleClose },
  skipped: { label: '已跳过', tag: 'info', icon: Clock },
  cancelled: { label: '已取消', tag: 'info', icon: CircleClose },
}

const props = defineProps<{
  progress: AgentProgress
}>()

const opened = ref<string[]>([])

const DECISION_LABELS: Record<AgentDecisionAction, string> = {
  confirm: '用户已确认',
  cancel: '用户已取消',
  select: '用户已选择',
  retry: '用户补充关键词',
  submit: '用户提交修改',
}

const decisions = computed(() => props.progress.decisions ?? [])

function decisionLabel(action: AgentDecisionAction): string {
  return DECISION_LABELS[action] ?? action
}

function formatTime(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
}

const lastCompleted = computed<AgentProgressStep | null>(() => {
  for (let index = props.progress.steps.length - 1; index >= 0; index -= 1) {
    const step = props.progress.steps[index]
    if (step.status === 'completed') return step
  }
  return null
})

const failedStep = computed<AgentProgressStep | null>(
  () => props.progress.steps.find((step) => step.status === 'failed') ?? null,
)

const headline = computed(() => {
  if (props.progress.status === 'failed' && failedStep.value) {
    return `${failedStep.value.name || failedStep.value.tool} 失败`
  }
  if (props.progress.status === 'cancelled') return '任务已取消'
  if (!props.progress.steps.length) {
    return props.progress.status === 'completed' ? '任务已完成' : '执行中'
  }
  const step = lastCompleted.value
  if (step) return `已完成：${step.name || step.tool}`
  return '执行中'
})

const duration = computed(() => {
  const seconds = props.progress.duration_seconds
  if (!Number.isFinite(seconds) || seconds < 0) return '—'
  if (seconds < 60) return `${Math.round(seconds)}s`
  const minutes = Math.floor(seconds / 60)
  return `${minutes}m${Math.round(seconds % 60)}s`
})

function statusOf(value: AgentStepStatus): { label: string; tag: TagType; icon: Component } {
  return STATUS[value] ?? STATUS.pending
}
</script>

<template>
  <el-collapse v-model="opened" class="agent-progress">
    <el-collapse-item name="progress">
      <template #title>
        <div class="agent-progress__head">
          <span class="agent-progress__title">执行进度</span>
          <span class="agent-progress__headline">{{ headline }}</span>
          <span class="agent-progress__duration">耗时 {{ duration }}</span>
        </div>
      </template>

      <ol class="agent-progress__steps">
        <li
          v-for="step in progress.steps"
          :key="step.step_index"
          class="agent-progress__step"
          :class="`agent-progress__step--${step.status}`"
        >
          <el-icon class="agent-progress__icon" :size="14">
            <component :is="statusOf(step.status).icon" />
          </el-icon>
          <div class="agent-progress__body">
            <div class="agent-progress__line">
              <span class="agent-progress__name">{{ step.name || step.tool }}</span>
              <el-tag size="small" :type="statusOf(step.status).tag" effect="plain" round>
                {{ statusOf(step.status).label }}
              </el-tag>
            </div>
            <p v-if="step.result_preview || step.summary" class="agent-progress__text">
              {{ step.result_preview || step.summary }}
            </p>
          </div>
        </li>
      </ol>

      <div v-if="decisions.length" class="agent-progress__decisions">
        <p class="agent-progress__decisions-title">确认记录</p>
        <p
          v-for="decision in decisions"
          :key="`${decision.step_index}-${decision.at}`"
          class="agent-progress__decision"
        >
          <span class="agent-progress__decision-action">{{ decisionLabel(decision.action) }}</span>
          <span class="agent-progress__decision-summary">{{ decision.summary }}</span>
          <span class="agent-progress__decision-time">{{ formatTime(decision.at) }}</span>
        </p>
      </div>
    </el-collapse-item>
  </el-collapse>
</template>

<style scoped>
.agent-progress {
  width: 100%;
  overflow: hidden;
  background: #ffffff;
  border: 1px solid #e8eef7;
  border-radius: 12px;
  --el-collapse-header-height: 36px;
  --el-collapse-header-font-size: 12px;
  --el-collapse-content-font-size: 12px;
}

.agent-progress :deep(.el-collapse-item__header) {
  gap: 8px;
  padding: 0 12px;
  color: #475569;
  background: #f8fafc;
  border-bottom: none;
}

.agent-progress :deep(.el-collapse-item__wrap) {
  background: #ffffff;
  border-bottom: none;
}

.agent-progress :deep(.el-collapse-item__content) {
  padding: 6px 12px 10px;
}

.agent-progress__head {
  display: flex;
  gap: 8px;
  align-items: center;
  min-width: 0;
}

.agent-progress__title {
  flex: none;
  font-weight: 700;
  color: #0f172a;
}

.agent-progress__headline {
  overflow: hidden;
  color: #64748b;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.agent-progress__duration {
  flex: none;
  margin-left: auto;
  font-size: 11px;
  color: #94a3b8;
}

.agent-progress__steps {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 0;
  margin: 0;
  list-style: none;
}

.agent-progress__step {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}

.agent-progress__icon {
  flex: none;
  margin-top: 2px;
  color: #94a3b8;
}

.agent-progress__step--completed .agent-progress__icon {
  color: #16a34a;
}

.agent-progress__step--running .agent-progress__icon,
.agent-progress__step--waiting_confirm .agent-progress__icon {
  color: #2563eb;
}

.agent-progress__step--failed .agent-progress__icon {
  color: #dc2626;
}

.agent-progress__body {
  min-width: 0;
}

.agent-progress__line {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}

.agent-progress__name {
  font-size: 12px;
  font-weight: 600;
  color: #1e293b;
}

.agent-progress__text {
  margin-top: 2px;
  overflow: hidden;
  font-size: 11.5px;
  line-height: 1.6;
  color: #64748b;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.agent-progress__decisions {
  padding-top: 8px;
  margin-top: 10px;
  border-top: 1px dashed #e8eef7;
}

.agent-progress__decisions-title {
  margin-bottom: 4px;
  font-size: 11px;
  font-weight: 600;
  color: #94a3b8;
}

.agent-progress__decision {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: baseline;
  font-size: 11.5px;
  line-height: 1.7;
  color: #64748b;
}

.agent-progress__decision-action {
  flex: none;
  font-weight: 600;
  color: #2563eb;
}

.agent-progress__decision-summary {
  min-width: 0;
  overflow-wrap: anywhere;
}

.agent-progress__decision-time {
  flex: none;
  margin-left: auto;
  font-size: 10.5px;
  color: #94a3b8;
}
</style>
