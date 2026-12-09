<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'

import { getSharedExam } from '@/api/exams'
import type { ExamDetail } from '@/api/types'
import { QUESTION_TYPE_LABELS } from '@/utils/examParser'

const route = useRoute()
const loading = ref(true)
const exam = ref<ExamDetail | null>(null)
const error = ref('')

function isCorrectOption(questionIndex: number, key: string): boolean {
  const question = exam.value?.questions[questionIndex]
  if (!question?.correct_answer) return false
  return question.correct_answer
    .split(',')
    .map((item) => item.trim())
    .includes(key)
}

onMounted(async () => {
  try {
    const token = String(route.params.token ?? '')
    exam.value = await getSharedExam(token)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '试卷加载失败'
    ElMessage.error(error.value)
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <section v-loading="loading" class="share-page">
    <el-result v-if="error" icon="error" title="无法查看试卷" :sub-title="error" />
    <template v-else-if="exam">
      <header class="share-page__header">
        <div>
          <p class="share-page__eyebrow">共享试卷 · 只读</p>
          <h1>{{ exam.title }}</h1>
          <p v-if="exam.description" class="share-page__description">{{ exam.description }}</p>
        </div>
        <div class="share-page__meta">
          <span>科目：{{ exam.subject }}</span>
          <span>难度：{{ exam.difficulty }}</span>
          <span>时长：{{ exam.duration }} 分钟</span>
          <span>总分：{{ exam.total_score }} 分</span>
        </div>
      </header>

      <div v-for="(question, index) in exam.questions" :key="question.id" class="share-question">
        <div class="share-question__head">
          <strong>第 {{ index + 1 }} 题</strong>
          <el-tag size="small">{{ QUESTION_TYPE_LABELS[question.question_type] }}</el-tag>
          <span class="share-question__score">{{ question.score }} 分</span>
        </div>
        <p class="share-question__text">{{ question.question_text }}</p>
        <ul v-if="question.options.length" class="share-question__options">
          <li
            v-for="option in question.options"
            :key="option.key"
            :class="{ 'is-correct': isCorrectOption(index, option.key) }"
          >
            <span class="share-question__key">{{ option.key }}.</span>
            {{ option.text }}
          </li>
        </ul>
        <p class="share-question__answer">
          <span>答案：</span>{{ question.correct_answer || '—' }}
        </p>
        <p v-if="question.explanation" class="share-question__explanation">
          <span>解析：</span>{{ question.explanation }}
        </p>
      </div>

      <footer class="share-page__footer">本页面由 HR-Agent 生成，仅供查看。</footer>
    </template>
  </section>
</template>

<style scoped>
.share-page {
  max-width: 900px;
  margin: 0 auto;
  padding: 40px 24px 64px;
}
.share-page__header {
  border-bottom: 1px solid var(--el-border-color-lighter);
  padding-bottom: 20px;
  margin-bottom: 24px;
}
.share-page__eyebrow {
  margin: 0 0 8px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  letter-spacing: 0.08em;
}
.share-page__header h1 {
  margin: 0;
  font-size: 28px;
}
.share-page__description {
  margin: 10px 0 0;
  color: var(--el-text-color-regular);
}
.share-page__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  margin-top: 14px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.share-question {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
  padding: 16px 18px;
  margin-bottom: 16px;
  background: var(--el-bg-color);
}
.share-question__head {
  display: flex;
  align-items: center;
  gap: 10px;
}
.share-question__score {
  margin-left: auto;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.share-question__text {
  margin: 12px 0;
  font-size: 15px;
  line-height: 1.7;
}
.share-question__options {
  margin: 0 0 12px;
  padding-left: 0;
  list-style: none;
}
.share-question__options li {
  padding: 6px 10px;
  border-radius: 6px;
  line-height: 1.6;
}
.share-question__options li.is-correct {
  background: var(--el-color-success-light-9);
  color: var(--el-color-success-dark-2);
  font-weight: 600;
}
.share-question__key {
  font-weight: 600;
  margin-right: 4px;
}
.share-question__answer,
.share-question__explanation {
  margin: 8px 0 0;
  color: var(--el-text-color-regular);
  font-size: 13px;
  line-height: 1.7;
}
.share-question__answer span,
.share-question__explanation span {
  color: var(--el-text-color-secondary);
}
.share-page__footer {
  margin-top: 32px;
  text-align: center;
  color: var(--el-text-color-placeholder);
  font-size: 12px;
}
</style>
