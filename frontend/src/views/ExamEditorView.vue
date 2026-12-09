<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'

import {
  createExam,
  getExam,
  shareExam,
  streamGenerateExam,
  updateExam,
} from '@/api/exams'
import { listDocuments } from '@/api/documents'
import type {
  ExamCreatePayload,
  ExamDetail,
  ExamGeneratePayload,
  ExamKnowledgeFile,
  ExamQuestionConfig,
  ExamQuestionDraft,
  KnowledgeDocumentListItem,
} from '@/api/types'
import {
  QUESTION_TYPE_OPTIONS,
  takeCompleteQuestions,
  totalQuestionScore,
} from '@/utils/examParser'

const route = useRoute()
const router = useRouter()

const savedId = ref<string | null>(
  typeof route.params.id === 'string' ? route.params.id : null,
)
const editing = computed(() => Boolean(savedId.value))
const loading = ref(false)
const saving = ref(false)
const generating = ref(false)
const streamController = ref<AbortController | null>(null)
const streamBuffer = ref('')
const rawContent = ref('')
const warnings = ref<string[]>([])
const questions = ref<ExamQuestionDraft[]>([])
const documents = ref<KnowledgeDocumentListItem[]>([])
const documentIds = ref<string[]>([])
const knownFiles = ref<Record<string, string>>({})
const shareUrl = ref('')
const shareVisible = ref(false)

const DIFFICULTIES = ['简单', '中等', '困难']

const form = reactive({
  title: '',
  subject: '',
  description: '',
  difficulty: '中等',
  duration: 60,
  specialRequirements: '',
})

const totalScore = ref(100)
const questionConfig = ref<ExamQuestionConfig[]>([
  { type: 'single_choice', count: 10, score: 10 },
])

const totalCount = computed(() =>
  questionConfig.value.reduce((sum, item) => sum + item.count, 0),
)
const perQuestionScore = computed(() => {
  if (totalCount.value <= 0) return 0
  return Math.round((totalScore.value / totalCount.value) * 100) / 100
})
const configuredTotal = computed(() =>
  Math.round(perQuestionScore.value * totalCount.value * 100) / 100,
)
const questionTotal = computed(() => totalQuestionScore(questions.value))
const totalMatched = computed(
  () => Math.abs(questionTotal.value - configuredTotal.value) < 0.01,
)

const selectedFiles = computed<ExamKnowledgeFile[]>(() =>
  documentIds.value.map((id) => ({
    id,
    name:
      documents.value.find((document) => document.id === id)?.original_filename ??
      knownFiles.value[id] ??
      '文档',
  })),
)

function normalizeQuestion(question: ExamQuestionDraft): ExamQuestionDraft {
  return {
    question_type: question.question_type,
    question_text: question.question_text,
    options: question.options ?? [],
    correct_answer: question.correct_answer ?? '',
    score: question.score,
    explanation: question.explanation ?? '',
  }
}

async function loadDocuments(): Promise<void> {
  try {
    const all: KnowledgeDocumentListItem[] = []
    let page = 1
    // 后端 page_size 上限 100；按页拉取，避免一次请求超过校验上限
    while (page <= 5) {
      const data = await listDocuments({
        page,
        page_size: 100,
        processing_status: 'processed',
      })
      all.push(...data.items)
      if (all.length >= data.total || data.items.length === 0) break
      page += 1
    }
    documents.value = all
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '文档列表加载失败')
  }
}

async function loadExam(id: string): Promise<void> {
  loading.value = true
  try {
    const detail = await getExam(id)
    applyDetail(detail)
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '试卷加载失败')
  } finally {
    loading.value = false
  }
}

function applyDetail(detail: ExamDetail): void {
  savedId.value = detail.id
  form.title = detail.title
  form.subject = detail.subject
  form.description = detail.description ?? ''
  form.difficulty = detail.difficulty
  form.duration = detail.duration
  form.specialRequirements = detail.special_requirements ?? ''
  questionConfig.value = detail.question_config.map((item) => ({ ...item }))
  totalScore.value = detail.total_score
  documentIds.value = detail.knowledge_files.map((item) => item.id)
  knownFiles.value = Object.fromEntries(detail.knowledge_files.map((item) => [item.id, item.name]))
  questions.value = detail.questions.map((question) =>
    normalizeQuestion({ ...question, score: perQuestionScore.value }),
  )
  rawContent.value = detail.content ?? ''
}

function addConfig(): void {
  const used = new Set(questionConfig.value.map((item) => item.type))
  const next = QUESTION_TYPE_OPTIONS.find((item) => !used.has(item.value))
  if (!next) {
    ElMessage.info('四种题型都已添加')
    return
  }
  questionConfig.value.push({ type: next.value, count: 5, score: 0 })
}

function removeConfig(index: number): void {
  questionConfig.value.splice(index, 1)
}

function addQuestion(): void {
  questions.value.push({
    question_type: 'single_choice',
    question_text: '',
    options: [
      { key: 'A', text: '' },
      { key: 'B', text: '' },
    ],
    correct_answer: 'A',
    score: perQuestionScore.value,
    explanation: '',
  })
}

function removeQuestion(index: number): void {
  questions.value.splice(index, 1)
}

function handleTypeChange(question: ExamQuestionDraft): void {
  if (question.question_type === 'single_choice' || question.question_type === 'multiple_choice') {
    if (question.options.length < 2) {
      question.options = [
        { key: 'A', text: '' },
        { key: 'B', text: '' },
      ]
    }
    question.correct_answer = 'A'
  } else if (question.question_type === 'true_false') {
    question.options = []
    question.correct_answer = '正确'
  } else {
    question.options = []
    question.correct_answer = ''
  }
}

function addOption(question: ExamQuestionDraft): void {
  const key = String.fromCharCode(65 + question.options.length)
  question.options.push({ key, text: '' })
}

function removeOption(question: ExamQuestionDraft, index: number): void {
  question.options.splice(index, 1)
  question.options.forEach((option, optionIndex) => {
    option.key = String.fromCharCode(65 + optionIndex)
  })
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}

function cancelStream(): void {
  streamController.value?.abort()
  streamController.value = null
  generating.value = false
}

function buildGeneratePayload(): ExamGeneratePayload {
  return {
    title: form.title.trim(),
    subject: form.subject.trim(),
    description: form.description.trim() || null,
    difficulty: form.difficulty,
    duration: form.duration,
    total_score: configuredTotal.value,
    question_config: questionConfig.value.map((item) => ({
      type: item.type,
      count: item.count,
      score: perQuestionScore.value,
    })),
    special_requirements: form.specialRequirements.trim() || null,
    document_ids: documentIds.value,
  }
}

async function handleGenerate(): Promise<void> {
  if (!form.title.trim() || !form.subject.trim()) {
    ElMessage.warning('请先填写试卷标题和科目')
    return
  }
  if (!documentIds.value.length) {
    ElMessage.warning('请至少选择一份出题依据文档')
    return
  }
  if (!questionConfig.value.length || configuredTotal.value <= 0) {
    ElMessage.warning('请配置题型和分值')
    return
  }

  cancelStream()
  const controller = new AbortController()
  streamController.value = controller
  generating.value = true
  questions.value = []
  warnings.value = []
  rawContent.value = ''
  streamBuffer.value = ''

  try {
    const result = await streamGenerateExam(buildGeneratePayload(), {
      signal: controller.signal,
      onDelta: (delta) => {
        if (controller.signal.aborted) return
        rawContent.value += delta
        streamBuffer.value += delta
        const { questions: parsed, rest } = takeCompleteQuestions(streamBuffer.value)
        streamBuffer.value = rest
        questions.value.push(
          ...parsed.map((question) =>
            normalizeQuestion({ ...question, score: perQuestionScore.value }),
          ),
        )
      },
    })
    if (controller.signal.aborted) return
    rawContent.value = result.content
    questions.value = result.questions.map((question) =>
      normalizeQuestion({ ...question, score: perQuestionScore.value }),
    )
    warnings.value = result.warnings
    if (result.knowledge_files.length) {
      knownFiles.value = Object.fromEntries(
        result.knowledge_files.map((item) => [item.id, item.name]),
      )
    }
    if (!result.questions.length) {
      ElMessage.warning('没有解析到题目，可查看原始文本后重试')
    } else {
      ElMessage.success(`已生成 ${result.questions.length} 道题`)
    }
  } catch (error) {
    if (isAbortError(error)) return
    ElMessage.error(error instanceof Error ? error.message : '试卷生成失败')
  } finally {
    if (streamController.value === controller) streamController.value = null
    generating.value = false
  }
}

function syncQuestionScores(): void {
  questions.value.forEach((question) => {
    question.score = perQuestionScore.value
  })
}

function validateBeforeSave(): boolean {
  syncQuestionScores()
  if (!form.title.trim() || !form.subject.trim()) {
    ElMessage.warning('请填写试卷标题和科目')
    return false
  }
  if (!questions.value.length) {
    ElMessage.warning('试卷还没有题目')
    return false
  }
  if (!totalMatched.value) {
    ElMessage.warning(
      `题目分值合计 ${questionTotal.value} 分，与配置总分 ${configuredTotal.value} 分不一致`,
    )
    return false
  }
  const expectedCount = questionConfig.value.reduce((sum, item) => sum + item.count, 0)
  if (questions.value.length !== expectedCount) {
    ElMessage.warning(`题目数量 ${questions.value.length} 道，与配置的 ${expectedCount} 道不一致`)
    return false
  }
  return true
}

async function handleSave(): Promise<void> {
  if (!validateBeforeSave() || saving.value) return
  saving.value = true
  try {
    const payload: ExamCreatePayload = {
      ...buildGeneratePayload(),
      knowledge_files: selectedFiles.value,
      content: rawContent.value || null,
      questions: questions.value.map((question) => ({ ...question })),
    }
    const detail = savedId.value
      ? await updateExam(savedId.value, payload)
      : await createExam(payload)
    applyDetail(detail)
    if (route.name === 'exam-new') {
      await router.replace({ name: 'exam-edit', params: { id: detail.id } })
    }
    ElMessage.success('试卷已保存')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '保存失败')
  } finally {
    saving.value = false
  }
}

async function handleShare(): Promise<void> {
  if (!savedId.value) {
    ElMessage.warning('请先保存试卷')
    return
  }
  try {
    const result = await shareExam(savedId.value)
    shareUrl.value = `${window.location.origin}/exams/shared/${result.share_token}`
    shareVisible.value = true
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '分享失败')
  }
}

async function copyShareUrl(): Promise<void> {
  try {
    await navigator.clipboard.writeText(shareUrl.value)
    ElMessage.success('链接已复制')
    shareVisible.value = false
  } catch {
    ElMessage.warning('复制失败，请手动复制链接')
  }
}

onBeforeUnmount(cancelStream)

onMounted(async () => {
  await loadDocuments()
  if (savedId.value) await loadExam(savedId.value)
})
</script>

<template>
  <section v-loading="loading" class="exam-editor">
    <header class="exam-editor__header">
      <div>
        <el-button link @click="router.push({ name: 'exams' })">← 返回试卷列表</el-button>
        <h1>{{ editing ? '编辑试卷' : '生成试卷' }}</h1>
      </div>
      <div class="exam-editor__actions">
        <el-button :disabled="generating" :loading="saving" @click="handleSave">保存</el-button>
        <el-button :disabled="!savedId" @click="handleShare">分享</el-button>
      </div>
    </header>

    <el-row :gutter="20">
      <el-col :xs="24" :lg="9">
        <el-card shadow="never" class="exam-editor__card">
          <template #header>试卷配置</template>
          <el-form label-position="top">
            <el-form-item label="试卷标题" required>
              <el-input v-model="form.title" maxlength="255" placeholder="例如：Python 基础测验" />
            </el-form-item>
            <el-row :gutter="12">
              <el-col :span="12">
                <el-form-item label="科目" required>
                  <el-input v-model="form.subject" maxlength="100" placeholder="例如：Python" />
                </el-form-item>
              </el-col>
              <el-col :span="12">
                <el-form-item label="难度">
                  <el-select v-model="form.difficulty" style="width: 100%">
                    <el-option v-for="item in DIFFICULTIES" :key="item" :label="item" :value="item" />
                  </el-select>
                </el-form-item>
              </el-col>
            </el-row>
            <el-form-item label="考试时长（分钟）">
              <el-input-number v-model="form.duration" :min="1" :max="600" style="width: 100%" />
            </el-form-item>
            <el-form-item label="试卷总分">
              <el-input-number v-model="totalScore" :min="1" :step="1" style="width: 100%" />
            </el-form-item>
            <el-form-item label="试卷描述">
              <el-input v-model="form.description" type="textarea" :rows="2" />
            </el-form-item>
            <el-form-item label="特殊要求">
              <el-input
                v-model="form.specialRequirements"
                type="textarea"
                :rows="2"
                placeholder="例如：重点考察函数与列表"
              />
            </el-form-item>
          </el-form>
        </el-card>

        <el-card shadow="never" class="exam-editor__card">
          <template #header>
            <div class="exam-editor__card-header">
              <span>题型配置</span>
              <el-button link type="primary" @click="addConfig">添加题型</el-button>
            </div>
          </template>
          <el-table :data="questionConfig" size="small">
            <el-table-column label="题型" width="130">
              <template #default="{ row }">
                <el-select v-model="row.type" size="small">
                  <el-option
                    v-for="item in QUESTION_TYPE_OPTIONS"
                    :key="item.value"
                    :label="item.label"
                    :value="item.value"
                  />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="数量" width="90">
              <template #default="{ row }">
                <el-input-number v-model="row.count" :min="1" :max="100" size="small" />
              </template>
            </el-table-column>
            <el-table-column width="50">
              <template #default="{ $index }">
                <el-button link type="danger" @click="removeConfig($index)">删</el-button>
              </template>
            </el-table-column>
          </el-table>
          <p class="exam-editor__hint">
            共 {{ totalCount }} 题，系统自动按每题 {{ perQuestionScore }} 分计算，实际总分
            {{ configuredTotal }} 分
          </p>
        </el-card>

        <el-card shadow="never" class="exam-editor__card">
          <template #header>出题依据文档</template>
          <el-select
            v-model="documentIds"
            multiple
            filterable
            collapse-tags
            collapse-tags-tooltip
            placeholder="选择已解析完成的知识库文档"
            style="width: 100%"
          >
            <el-option
              v-for="document in documents"
              :key="document.id"
              :label="document.original_filename"
              :value="document.id"
            />
          </el-select>
          <p class="exam-editor__hint">只能选择状态为“已处理”的文档；正文合计不能超过 50k 字符。</p>
          <el-button
            type="primary"
            class="exam-editor__generate"
            :loading="generating"
            @click="handleGenerate"
          >
            {{ generating ? '生成中…' : '流式生成试卷' }}
          </el-button>
          <el-button v-if="generating" @click="cancelStream">停止</el-button>
        </el-card>
      </el-col>

      <el-col :xs="24" :lg="15">
        <el-card shadow="never" class="exam-editor__card">
          <template #header>
            <div class="exam-editor__card-header">
              <span>题目预览与编辑（{{ questions.length }} 道）</span>
              <span class="exam-editor__hint">
                题目分值 {{ questionTotal }} / 配置 {{ configuredTotal }}
              </span>
            </div>
          </template>
          <el-alert
            v-if="warnings.length"
            type="warning"
            :closable="false"
            class="exam-editor__alert"
            :title="warnings.join('；')"
          />
          <el-empty v-if="!questions.length && !generating" description="生成后在这里预览和编辑题目" />
          <div v-for="(question, index) in questions" :key="index" class="question-card">
            <div class="question-card__header">
              <strong>第 {{ index + 1 }} 题</strong>
              <el-select v-model="question.question_type" size="small" @change="handleTypeChange(question)">
                <el-option
                  v-for="item in QUESTION_TYPE_OPTIONS"
                  :key="item.value"
                  :label="item.label"
                  :value="item.value"
                />
              </el-select>
              <span class="exam-editor__hint">{{ question.score }} 分</span>
              <el-button link type="danger" @click="removeQuestion(index)">删除</el-button>
            </div>
            <el-input
              v-model="question.question_text"
              type="textarea"
              :rows="2"
              placeholder="题目内容"
            />
            <div
              v-if="question.question_type === 'single_choice' || question.question_type === 'multiple_choice'"
              class="question-card__options"
            >
              <div v-for="(option, optionIndex) in question.options" :key="option.key" class="option-row">
                <span class="option-row__key">{{ option.key }}</span>
                <el-input v-model="option.text" placeholder="选项内容" />
                <el-button link type="danger" @click="removeOption(question, optionIndex)">删</el-button>
              </div>
              <el-button link type="primary" @click="addOption(question)">添加选项</el-button>
            </div>
            <el-form-item label="正确答案" class="question-card__answer">
              <el-select
                v-if="question.question_type === 'true_false'"
                v-model="question.correct_answer"
                style="width: 160px"
              >
                <el-option label="正确" value="正确" />
                <el-option label="错误" value="错误" />
              </el-select>
              <el-input
                v-else
                v-model="question.correct_answer"
                :placeholder="
                  question.question_type === 'multiple_choice'
                    ? '多个答案用英文逗号分隔，如 A,C'
                    : question.question_type === 'single_choice'
                      ? '如 A'
                      : '参考答案'
                "
              />
            </el-form-item>
            <el-input
              v-model="question.explanation"
              type="textarea"
              :rows="2"
              placeholder="题目解析（可选）"
            />
          </div>
          <el-button class="exam-editor__add" @click="addQuestion">添加题目</el-button>
        </el-card>

        <el-card v-if="rawContent" shadow="never" class="exam-editor__card">
          <template #header>Dify 原始输出</template>
          <pre class="exam-editor__raw">{{ rawContent }}</pre>
        </el-card>
      </el-col>
    </el-row>

    <el-dialog v-model="shareVisible" title="分享试卷" width="520px">
      <p class="exam-editor__hint">任何拿到链接的人都可以只读查看这份试卷。</p>
      <el-input v-model="shareUrl" readonly />
      <template #footer>
        <el-button @click="shareVisible = false">关闭</el-button>
        <el-button type="primary" @click="copyShareUrl">复制链接</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.exam-editor {
  padding: 24px;
}
.exam-editor__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 16px;
}
.exam-editor__header h1 {
  margin: 6px 0 0;
  font-size: 22px;
}
.exam-editor__actions {
  display: flex;
  gap: 8px;
}
.exam-editor__card {
  margin-bottom: 16px;
}
.exam-editor__card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.exam-editor__hint {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.exam-editor__generate {
  width: 100%;
  margin-top: 12px;
}
.exam-editor__alert {
  margin-bottom: 12px;
}
.exam-editor__raw {
  margin: 0;
  max-height: 320px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 12px;
  color: var(--el-text-color-regular);
}
.exam-editor__add {
  width: 100%;
  margin-top: 8px;
}
.question-card {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  padding: 12px;
  margin-bottom: 12px;
}
.question-card__header {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}
.question-card__options {
  margin: 10px 0;
}
.option-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}
.option-row__key {
  width: 20px;
  color: var(--el-text-color-secondary);
}
.question-card__answer {
  margin-top: 10px;
}
</style>
