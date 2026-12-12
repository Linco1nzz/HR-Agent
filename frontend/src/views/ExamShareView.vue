<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'

import { getSharedExam, submitSharedExam } from '@/api/exams'
import type {
  ExamPublicDetail,
  ExamPublicQuestion,
  ExamQuestionResult,
  ExamSubmitResult,
  ExamOption,
} from '@/api/types'
import { QUESTION_TYPE_LABELS } from '@/utils/examParser'

const route = useRoute()
const loading = ref(true)
const submitting = ref(false)
const exam = ref<ExamPublicDetail | null>(null)
const result = ref<ExamSubmitResult | null>(null)
const error = ref('')
const studentName = ref('')
const department = ref('')
const singleAnswers = reactive<Record<string, string>>({})
const multipleAnswers = reactive<Record<string, string[]>>({})
const textAnswers = reactive<Record<string, string>>({})
const remainingSeconds = ref(0)
let deadline = 0
let timerHandle: ReturnType<typeof setInterval> | null = null

const timerText = computed(() => {
  const total = Math.max(0, remainingSeconds.value)
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  const mm = String(minutes).padStart(2, '0')
  const ss = String(seconds).padStart(2, '0')
  return hours > 0 ? `${String(hours).padStart(2, '0')}:${mm}:${ss}` : `${mm}:${ss}`
})

const timerWarning = computed(() => remainingSeconds.value > 0 && remainingSeconds.value <= 300)

const answeredCount = computed(() => {
  if (!exam.value) return 0
  return exam.value.questions.filter((question) => isAnswered(question)).length
})

const allAnswered = computed(
  () => Boolean(exam.value) && answeredCount.value === exam.value?.questions.length,
)

const submitTimeText = computed(() => {
  if (!result.value) return ''
  return new Date(result.value.submit_time).toLocaleString('zh-CN', { hour12: false })
})

const scoreRate = computed(() => {
  if (!result.value || result.value.total_possible_score <= 0) return 0
  return Math.round(
    (result.value.total_actual_score / result.value.total_possible_score) * 100,
  )
})

function isAnswered(question: ExamPublicQuestion): boolean {
  switch (question.question_type) {
    case 'multiple_choice':
      return (multipleAnswers[question.id]?.length ?? 0) > 0
    case 'short_answer':
      return Boolean(textAnswers[question.id]?.trim())
    default:
      return Boolean(singleAnswers[question.id])
  }
}

function answerOf(question: ExamPublicQuestion): string {
  switch (question.question_type) {
    case 'multiple_choice':
      return [...(multipleAnswers[question.id] ?? [])].sort().join(',')
    case 'short_answer':
      return textAnswers[question.id]?.trim() ?? ''
    default:
      return singleAnswers[question.id] ?? ''
  }
}

function resetAnswers(): void {
  for (const question of exam.value?.questions ?? []) {
    delete singleAnswers[question.id]
    delete multipleAnswers[question.id]
    delete textAnswers[question.id]
  }
}

function stopTimer(): void {
  if (timerHandle !== null) {
    clearInterval(timerHandle)
    timerHandle = null
  }
}

function startTimer(seconds: number): void {
  stopTimer()
  deadline = Date.now() + seconds * 1000
  remainingSeconds.value = seconds
  timerHandle = setInterval(() => {
    remainingSeconds.value = Math.max(0, Math.ceil((deadline - Date.now()) / 1000))
    if (remainingSeconds.value <= 0) {
      stopTimer()
      if (!result.value) {
        ElMessage.warning('考试时间到，已自动提交试卷')
        void submit(true)
      }
    }
  }, 1000)
}

function answerUnits(raw: string): string[] {
  return raw
    .split(/[；;，,、]/)
    .map((item) => item.trim().replace(/^\s*[A-Za-z][.、:：)）]\s*/, ''))
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean)
}

function optionMatches(answer: string | null, option: ExamOption): boolean {
  if (!answer) return false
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

async function submit(force = false): Promise<void> {
  if (!exam.value || submitting.value) return
  if (!force) {
    if (!studentName.value.trim()) {
      ElMessage.warning('请先填写姓名')
      return
    }
    if (!allAnswered.value) {
      ElMessage.warning(`还有 ${exam.value.questions.length - answeredCount.value} 道题未作答`)
      return
    }
  }
  submitting.value = true
  try {
    result.value = await submitSharedExam(String(route.params.token ?? ''), {
      student_name: studentName.value.trim() || '匿名考生',
      department: department.value.trim() || null,
      answers: exam.value.questions.map((question) => ({
        question_id: question.id,
        answer: answerOf(question),
      })),
    })
    stopTimer()
    window.scrollTo({ top: 0, behavior: 'smooth' })
    ElMessage.success(force ? '考试时间到，试卷已提交' : '试卷已提交')
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '提交失败，请稍后重试')
  } finally {
    submitting.value = false
  }
}

function retry(): void {
  result.value = null
  resetAnswers()
  if (exam.value) startTimer(exam.value.duration * 60)
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

onBeforeUnmount(stopTimer)

onMounted(async () => {
  try {
    const token = String(route.params.token ?? '')
    const detail = await getSharedExam(token)
    exam.value = detail
    startTimer(detail.duration * 60)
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
      <header class="share-header">
        <p class="share-header__eyebrow">共享试卷 · 在线作答</p>
        <h1>{{ exam.title }}</h1>
        <p v-if="exam.description" class="share-header__description">{{ exam.description }}</p>
        <div class="share-header__meta">
          <span>科目：{{ exam.subject }}</span>
          <span>难度：{{ exam.difficulty }}</span>
          <span>时长：{{ exam.duration }} 分钟</span>
          <span>总分：{{ exam.total_score }} 分</span>
          <span>{{ exam.questions.length }} 道题</span>
        </div>
      </header>

      <template v-if="!result">
        <div class="share-countdown" :class="{ 'is-warning': timerWarning }">
          <div class="share-countdown__main">
            <span>考试倒计时</span>
            <strong>{{ timerText }}</strong>
          </div>
          <span class="share-countdown__hint">时间到将自动提交试卷</span>
        </div>

        <section class="share-candidate">
          <div class="share-candidate__field">
            <span class="share-candidate__label">姓名 <i>*</i></span>
            <el-input v-model="studentName" placeholder="请输入你的姓名" maxlength="100" />
          </div>
          <div class="share-candidate__field">
            <span class="share-candidate__label">部门</span>
            <el-input v-model="department" placeholder="选填" maxlength="100" />
          </div>
          <div class="share-candidate__progress">
            <span>已作答 {{ answeredCount }} / {{ exam.questions.length }}</span>
            <el-progress
              :percentage="
                exam.questions.length
                  ? Math.round((answeredCount / exam.questions.length) * 100)
                  : 0
              "
              :show-text="false"
              :stroke-width="6"
            />
          </div>
        </section>

        <article
          v-for="(question, index) in exam.questions"
          :key="question.id"
          class="answer-card"
        >
          <div class="answer-card__head">
            <span class="answer-index">{{ index + 1 }}</span>
            <el-tag size="small" effect="plain">
              {{ QUESTION_TYPE_LABELS[question.question_type] }}
            </el-tag>
            <span class="answer-score">{{ question.score }} 分</span>
          </div>
          <p class="answer-stem">{{ question.question_text }}</p>

          <el-radio-group
            v-if="question.question_type === 'single_choice'"
            v-model="singleAnswers[question.id]"
            class="answer-options"
          >
            <el-radio
              v-for="option in question.options"
              :key="option.key"
              :value="option.key"
              class="answer-option"
            >
              <span class="answer-option__key">{{ option.key }}</span>
              {{ option.text }}
            </el-radio>
          </el-radio-group>

          <el-checkbox-group
            v-else-if="question.question_type === 'multiple_choice'"
            v-model="multipleAnswers[question.id]"
            class="answer-options"
          >
            <el-checkbox
              v-for="option in question.options"
              :key="option.key"
              :value="option.key"
              class="answer-option"
            >
              <span class="answer-option__key">{{ option.key }}</span>
              {{ option.text }}
            </el-checkbox>
          </el-checkbox-group>

          <el-radio-group
            v-else-if="question.question_type === 'true_false'"
            v-model="singleAnswers[question.id]"
            class="answer-options"
          >
            <el-radio value="正确" class="answer-option">正确</el-radio>
            <el-radio value="错误" class="answer-option">错误</el-radio>
          </el-radio-group>

          <el-input
            v-else
            v-model="textAnswers[question.id]"
            type="textarea"
            :rows="3"
            placeholder="请输入你的答案"
            maxlength="2000"
            show-word-limit
          />
        </article>

        <div class="share-submit">
          <span class="share-submit__hint">
            已作答 {{ answeredCount }} / {{ exam.questions.length }} 题
          </span>
          <el-button type="primary" size="large" :loading="submitting" @click="submit()">
            提交试卷
          </el-button>
        </div>
      </template>

      <template v-else>
        <section class="result-card">
          <div class="result-card__main">
            <p class="result-card__eyebrow">提交成功</p>
            <div class="result-card__score">
              <strong>{{ result.total_actual_score }}</strong>
              <span>/ {{ result.total_possible_score }} 分</span>
            </div>
            <p class="result-card__rate">得分率 {{ scoreRate }}%</p>
          </div>
          <dl class="result-card__meta">
            <div><dt>考生</dt><dd>{{ result.student_name }}</dd></div>
            <div><dt>部门</dt><dd>{{ result.department || '—' }}</dd></div>
            <div><dt>提交时间</dt><dd>{{ submitTimeText }}</dd></div>
            <div><dt>状态</dt><dd>{{ result.status === 'completed' ? '已完成' : result.status }}</dd></div>
          </dl>
        </section>

        <article
          v-for="(item, index) in result.question_results"
          :key="item.question_id"
          class="review-card"
          :class="{ 'is-correct': item.is_correct, 'is-wrong': !item.is_correct }"
        >
          <div class="review-card__head">
            <span class="answer-index">{{ index + 1 }}</span>
            <el-tag size="small" effect="plain">
              {{ QUESTION_TYPE_LABELS[item.question_type] }}
            </el-tag>
            <el-tag
              size="small"
              :type="item.is_correct ? 'success' : 'danger'"
              effect="light"
            >
              {{ item.is_correct ? '答对' : '答错' }}
            </el-tag>
            <span class="review-card__score">
              {{ item.awarded_score }} / {{ item.score }} 分
            </span>
          </div>
          <p class="answer-stem">{{ item.question_text }}</p>
          <ul v-if="item.options.length" class="review-options">
            <li
              v-for="option in item.options"
              :key="option.key"
              :class="{
                'is-correct': optionIsCorrect(item, option),
                'is-selected': optionIsSelected(item, option),
                'is-wrong-selected': optionIsWrongSelected(item, option),
              }"
            >
              <span class="review-option-key">{{ option.key }}</span>
              <span class="review-option-text">{{ option.text }}</span>
              <span v-if="optionIsCorrect(item, option)" class="review-option-flag is-correct">
                正确答案
              </span>
              <span
                v-else-if="optionIsSelected(item, option)"
                class="review-option-flag is-wrong"
              >
                你的选择
              </span>
            </li>
          </ul>
          <div class="review-row">
            <span>你的答案</span>
            <strong :class="{ 'is-wrong-text': !item.is_correct }">
              {{ item.user_answer || '未作答' }}
            </strong>
          </div>
          <div class="review-row">
            <span>正确答案</span>
            <strong class="is-correct-text">{{ item.correct_answer || '—' }}</strong>
          </div>
          <div v-if="item.explanation" class="review-explanation">
            <span>解析</span>
            {{ item.explanation }}
          </div>
        </article>

        <div class="share-submit">
          <span class="share-submit__hint">本次作答结果已保存</span>
          <el-button size="large" @click="retry">重新作答</el-button>
        </div>
      </template>

      <footer class="share-footer">本页面由 HR-Agent 生成，答案由系统自动判分。</footer>
    </template>
  </section>
</template>

<style scoped>
.share-page {
  width: 100%;
  max-width: 960px;
  margin: 0 auto;
  padding: 40px 28px 64px;
}

.share-header {
  padding: 24px 26px;
  margin-bottom: 18px;
  background: var(--app-surface);
  border: 1px solid var(--app-border);
  border-radius: var(--app-radius);
  box-shadow: var(--app-shadow);
}

.share-header__eyebrow {
  margin-bottom: 8px;
  font-size: 11px;
  font-weight: 650;
  letter-spacing: 1.4px;
  color: #2563eb;
  text-transform: uppercase;
}

.share-header h1 {
  font-size: clamp(24px, 2.4vw, 30px);
  font-weight: 700;
  letter-spacing: -0.6px;
  color: #0f172a;
}

.share-header__description {
  margin-top: 10px;
  font-size: 13px;
  line-height: 1.7;
  color: #475569;
}

.share-header__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 16px;
}

.share-header__meta span {
  padding: 4px 10px;
  font-size: 12px;
  color: #475569;
  background: #f8fafc;
  border: 1px solid var(--app-border);
  border-radius: 999px;
}

.share-countdown {
  position: sticky;
  top: 12px;
  z-index: 5;
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding: 12px 18px;
  margin-bottom: 16px;
  background: #ffffff;
  border: 1px solid #dbe6fc;
  border-radius: 14px;
  box-shadow: 0 8px 20px rgba(37, 99, 235, 0.08);
}

.share-countdown__main {
  display: flex;
  gap: 10px;
  align-items: baseline;
}

.share-countdown__main span {
  font-size: 12px;
  color: #64748b;
}

.share-countdown__main strong {
  font-size: 26px;
  font-weight: 800;
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.5px;
  color: #2563eb;
}

.share-countdown__hint {
  font-size: 12px;
  color: #94a3b8;
}

.share-countdown.is-warning {
  background: #fff7f7;
  border-color: #fecaca;
}

.share-countdown.is-warning .share-countdown__main strong {
  color: #dc2626;
}

.share-candidate {
  display: grid;  grid-template-columns: 1fr 1fr;
  gap: 14px 16px;
  padding: 18px 20px;
  margin-bottom: 18px;
  background: var(--app-surface);
  border: 1px solid var(--app-border);
  border-radius: var(--app-radius);
  box-shadow: 0 2px 6px rgba(15, 23, 42, 0.02);
}

.share-candidate__field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.share-candidate__label {
  font-size: 12px;
  font-weight: 600;
  color: #475569;
}

.share-candidate__label i {
  color: #ef4444;
  font-style: normal;
}

.share-candidate__progress {
  display: flex;
  grid-column: 1 / -1;
  gap: 12px;
  align-items: center;
  font-size: 12px;
  color: #94a3b8;
}

.share-candidate__progress :deep(.el-progress) {
  flex: 1;
}

.answer-card,
.review-card {
  padding: 18px 20px;
  margin-bottom: 14px;
  background: var(--app-surface);
  border: 1px solid var(--app-border);
  border-radius: var(--app-radius);
  box-shadow: 0 2px 6px rgba(15, 23, 42, 0.02);
}

.answer-card__head,
.review-card__head {
  display: flex;
  gap: 8px;
  align-items: center;
}

.answer-index {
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

.answer-score,
.review-card__score {
  margin-left: auto;
  font-size: 12px;
  color: #94a3b8;
}

.answer-stem {
  margin-top: 10px;
  font-size: 14px;
  line-height: 1.8;
  color: #0f172a;
}

.answer-options {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin-top: 14px;
}

.answer-option {
  display: flex;
  align-items: center;
  width: 100%;
  height: auto;
  margin: 0;
  padding: 9px 12px;
  border: 1px solid #e5eaf2;
  border-radius: 10px;
}

.answer-option :deep(.el-radio__label),
.answer-option :deep(.el-checkbox__label) {
  display: flex;
  gap: 8px;
  align-items: baseline;
  white-space: normal;
}

.answer-option__key {
  font-weight: 600;
  color: #2563eb;
}

.share-submit {
  display: flex;
  gap: 14px;
  align-items: center;
  justify-content: flex-end;
  padding: 4px 0 0;
}

.share-submit__hint {
  font-size: 12px;
  color: #94a3b8;
}

.result-card {
  display: flex;
  gap: 28px;
  align-items: center;
  padding: 24px 26px;
  margin-bottom: 18px;
  background: linear-gradient(135deg, #f8fbff 0%, #ffffff 100%);
  border: 1px solid #dbe6fc;
  border-radius: var(--app-radius);
  box-shadow: var(--app-shadow);
}

.result-card__eyebrow {
  margin-bottom: 4px;
  font-size: 11px;
  font-weight: 650;
  letter-spacing: 1.2px;
  color: #2563eb;
  text-transform: uppercase;
}

.result-card__score {
  display: flex;
  gap: 6px;
  align-items: baseline;
}

.result-card__score strong {
  font-size: 44px;
  font-weight: 800;
  line-height: 1;
  letter-spacing: -1.5px;
  color: #2563eb;
}

.result-card__score span {
  font-size: 14px;
  color: #64748b;
}

.result-card__rate {
  margin-top: 6px;
  font-size: 12px;
  color: #94a3b8;
}

.result-card__meta {
  display: grid;
  flex: 1;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px 18px;
  margin: 0;
}

.result-card__meta div {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.result-card__meta dt {
  font-size: 11px;
  color: #94a3b8;
}

.result-card__meta dd {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: #0f172a;
}

.review-card.is-correct {
  border-left: 3px solid #22c55e;
}

.review-card.is-wrong {
  border-left: 3px solid #ef4444;
}

.review-options {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  padding: 0;
  margin: 12px 0 0;
  list-style: none;
}

.review-options li {
  display: flex;
  gap: 8px;
  align-items: center;
  padding: 8px 10px;
  font-size: 13px;
  color: #475569;
  border: 1px solid #eef2f7;
  border-radius: 9px;
}

.review-option-key {
  flex: none;
  font-weight: 600;
  color: #2563eb;
}

.review-option-text {
  flex: 1;
}

.review-options li.is-correct {
  color: #166534;
  background: #f0fdf4;
  border-color: #86efac;
}

.review-options li.is-wrong-selected {
  color: #b91c1c;
  background: #fef2f2;
  border-color: #fca5a5;
}

.review-options li.is-selected:not(.is-correct):not(.is-wrong-selected) {
  background: #f8fbff;
  border-color: #bfdbfe;
}

.review-option-flag {
  flex: none;
  padding: 1px 6px;
  font-size: 10px;
  border-radius: 999px;
}

.review-option-flag.is-correct {
  color: #15803d;
  background: #dcfce7;
}

.review-option-flag.is-wrong {
  color: #b91c1c;
  background: #fee2e2;
}

.review-row {
  display: flex;
  gap: 10px;
  align-items: baseline;
  margin-top: 10px;
  font-size: 13px;
}

.review-row > span {
  flex: none;
  width: 64px;
  font-size: 12px;
  color: #94a3b8;
}

.review-row strong {
  font-weight: 600;
  color: #0f172a;
}

.is-wrong-text {
  color: #dc2626 !important;
}

.is-correct-text {
  color: #16a34a !important;
}

.review-explanation {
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

.review-explanation span {
  flex: none;
  color: #94a3b8;
}

.share-footer {
  margin-top: 30px;
  font-size: 12px;
  color: #94a3b8;
  text-align: center;
}

@media (max-width: 720px) {
  .share-page {
    padding: 24px 16px 48px;
  }

  .share-candidate,
  .answer-options,
  .review-options,
  .result-card__meta {
    grid-template-columns: 1fr;
  }

  .result-card {
    flex-direction: column;
    align-items: flex-start;
  }
}
</style>
