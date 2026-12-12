<script setup lang="ts">
import { computed } from 'vue'

import type {
  ExamOption,
  ExamQuestionResult,
  ExamSubmitResult,
} from '@/api/types'
import { QUESTION_TYPE_LABELS } from '@/utils/examParser'

const props = defineProps<{
  modelValue: boolean
  result: ExamSubmitResult | null
  loading?: boolean
}>()

const emit = defineEmits<{
  (event: 'update:modelValue', value: boolean): void
}>()

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const scoreRate = computed(() => {
  if (!props.result || props.result.total_possible_score <= 0) return 0
  return Math.round(
    (props.result.total_actual_score / props.result.total_possible_score) * 100,
  )
})

const submitTimeText = computed(() => {
  if (!props.result) return '—'
  return new Date(props.result.submit_time).toLocaleString('zh-CN', { hour12: false })
})

function answerUnits(raw: string | null): string[] {
  return (raw ?? '')
    .split(/[；;，,、]/)
    .map((item) => item.trim().replace(/^\s*[A-Za-z][.、:：)）]\s*/, ''))
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean)
}

function optionMatches(answer: string | null, option: ExamOption): boolean {
  const units = answerUnits(answer)
  return (
    units.includes(option.key.toLowerCase()) ||
    units.includes(option.text.trim().toLowerCase())
  )
}

function optionIsCorrect(item: ExamQuestionResult, option: ExamOption): boolean {
  return optionMatches(item.correct_answer, option)
}

function optionIsSelected(item: ExamQuestionResult, option: ExamOption): boolean {
  return optionMatches(item.user_answer, option)
}

function optionIsWrongSelected(item: ExamQuestionResult, option: ExamOption): boolean {
  return optionIsSelected(item, option) && !optionIsCorrect(item, option)
}
</script>

<template>
  <el-drawer
    v-model="visible"
    title="作答详情"
    size="720px"
    destroy-on-close
    class="result-drawer"
  >
    <div v-loading="loading" class="result-drawer__body">
      <template v-if="result">
        <section class="result-summary">
          <div class="result-summary__score">
            <span>得分</span>
            <div>
              <strong>{{ result.total_actual_score }}</strong>
              <em>/ {{ result.total_possible_score }} 分</em>
            </div>
            <small>得分率 {{ scoreRate }}%</small>
          </div>
          <dl class="result-summary__meta">
            <div><dt>考生</dt><dd>{{ result.student_name }}</dd></div>
            <div><dt>部门</dt><dd>{{ result.department || '—' }}</dd></div>
            <div><dt>提交时间</dt><dd>{{ submitTimeText }}</dd></div>
            <div>
              <dt>状态</dt>
              <dd>{{ result.status === 'completed' ? '已完成' : result.status }}</dd>
            </div>
          </dl>
        </section>

        <article
          v-for="(item, index) in result.question_results"
          :key="item.question_id"
          class="result-question"
          :class="{ 'is-correct': item.is_correct, 'is-wrong': !item.is_correct }"
        >
          <div class="result-question__head">
            <span class="result-index">{{ index + 1 }}</span>
            <el-tag size="small" effect="plain">
              {{ QUESTION_TYPE_LABELS[item.question_type] }}
            </el-tag>
            <el-tag size="small" :type="item.is_correct ? 'success' : 'danger'" effect="light">
              {{ item.is_correct ? '答对' : '答错' }}
            </el-tag>
            <span class="result-score"> {{ item.awarded_score }} / {{ item.score }} 分 </span>
          </div>

          <p class="result-stem">{{ item.question_text }}</p>

          <ul v-if="item.options.length" class="result-options">
            <li
              v-for="option in item.options"
              :key="option.key"
              :class="{
                'is-correct': optionIsCorrect(item, option),
                'is-selected': optionIsSelected(item, option),
                'is-wrong-selected': optionIsWrongSelected(item, option),
              }"
            >
              <span class="result-option-key">{{ option.key }}</span>
              <span class="result-option-text">{{ option.text }}</span>
              <span v-if="optionIsCorrect(item, option)" class="result-option-flag is-correct">
                正确答案
              </span>
              <span
                v-else-if="optionIsSelected(item, option)"
                class="result-option-flag is-wrong"
              >
                你的选择
              </span>
            </li>
          </ul>

          <div class="result-row">
            <span>你的答案</span>
            <strong :class="{ 'is-wrong-text': !item.is_correct }">
              {{ item.user_answer || '未作答' }}
            </strong>
          </div>
          <div class="result-row">
            <span>正确答案</span>
            <strong class="is-correct-text">{{ item.correct_answer || '—' }}</strong>
          </div>
          <div v-if="item.explanation" class="result-explanation">
            <span>解析</span>
            {{ item.explanation }}
          </div>
        </article>
      </template>
      <el-empty v-else-if="!loading" description="暂无作答详情" />
    </div>
  </el-drawer>
</template>

<style scoped>
.result-drawer__body {
  padding-bottom: 8px;
}

.result-summary {
  display: flex;
  gap: 24px;
  align-items: center;
  padding: 20px 22px;
  margin-bottom: 16px;
  background: linear-gradient(135deg, #f8fbff 0%, #ffffff 100%);
  border: 1px solid #dbe6fc;
  border-radius: var(--app-radius);
}

.result-summary__score > span {
  font-size: 11px;
  font-weight: 650;
  letter-spacing: 1.2px;
  color: #2563eb;
  text-transform: uppercase;
}

.result-summary__score div {
  display: flex;
  gap: 6px;
  align-items: baseline;
  margin-top: 4px;
}

.result-summary__score strong {
  font-size: 40px;
  font-weight: 800;
  line-height: 1;
  color: #2563eb;
}

.result-summary__score em {
  font-size: 13px;
  font-style: normal;
  color: #64748b;
}

.result-summary__score small {
  display: block;
  margin-top: 6px;
  font-size: 12px;
  color: #94a3b8;
}

.result-summary__meta {
  display: grid;
  flex: 1;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px 18px;
  margin: 0;
}

.result-summary__meta div {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.result-summary__meta dt {
  font-size: 11px;
  color: #94a3b8;
}

.result-summary__meta dd {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: #0f172a;
}

.result-question {
  padding: 16px 18px;
  margin-bottom: 12px;
  background: #ffffff;
  border: 1px solid #e5eaf2;
  border-radius: 14px;
}

.result-question.is-correct {
  border-left: 3px solid #22c55e;
}

.result-question.is-wrong {
  border-left: 3px solid #ef4444;
}

.result-question__head {
  display: flex;
  gap: 8px;
  align-items: center;
}

.result-index {
  display: grid;
  flex: none;
  place-items: center;
  width: 26px;
  height: 26px;
  font-size: 12px;
  font-weight: 700;
  color: #2563eb;
  background: #eef4ff;
  border-radius: 8px;
}

.result-score {
  margin-left: auto;
  font-size: 12px;
  color: #94a3b8;
}

.result-stem {
  margin-top: 10px;
  font-size: 14px;
  line-height: 1.8;
  color: #0f172a;
}

.result-options {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  padding: 0;
  margin: 12px 0 0;
  list-style: none;
}

.result-options li {
  display: flex;
  gap: 8px;
  align-items: center;
  padding: 8px 10px;
  font-size: 13px;
  color: #475569;
  border: 1px solid #eef2f7;
  border-radius: 9px;
}

.result-option-key {
  flex: none;
  font-weight: 600;
  color: #2563eb;
}

.result-option-text {
  flex: 1;
}

.result-options li.is-correct {
  color: #166534;
  background: #f0fdf4;
  border-color: #86efac;
}

.result-options li.is-wrong-selected {
  color: #b91c1c;
  background: #fef2f2;
  border-color: #fca5a5;
}

.result-options li.is-selected:not(.is-correct):not(.is-wrong-selected) {
  background: #f8fbff;
  border-color: #bfdbfe;
}

.result-option-flag {
  flex: none;
  padding: 1px 6px;
  font-size: 10px;
  border-radius: 999px;
}

.result-option-flag.is-correct {
  color: #15803d;
  background: #dcfce7;
}

.result-option-flag.is-wrong {
  color: #b91c1c;
  background: #fee2e2;
}

.result-row {
  display: flex;
  gap: 10px;
  align-items: baseline;
  margin-top: 10px;
  font-size: 13px;
}

.result-row > span {
  flex: none;
  width: 64px;
  font-size: 12px;
  color: #94a3b8;
}

.result-row strong {
  font-weight: 600;
  color: #0f172a;
}

.is-wrong-text {
  color: #dc2626 !important;
}

.is-correct-text {
  color: #16a34a !important;
}

.result-explanation {
  display: flex;
  gap: 10px;
  padding: 10px 12px;
  margin-top: 12px;
  font-size: 12px;
  line-height: 1.7;
  color: #475569;
  background: #f8fafc;
  border-radius: 8px;
}

.result-explanation span {
  flex: none;
  color: #94a3b8;
}

@media (max-width: 720px) {
  .result-summary {
    flex-direction: column;
    align-items: flex-start;
  }

  .result-options,
  .result-summary__meta {
    grid-template-columns: 1fr;
  }
}
</style>
