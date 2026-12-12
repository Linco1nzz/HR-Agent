<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Delete, MagicStick, Plus, Search, Share } from '@element-plus/icons-vue'

import {
  createExam,
  deleteExam,
  getExam,
  getExamResult,
  listExamResults,
  listExams,
  previewExamConfig,
  shareExam,
  streamGenerateExam,
  updateExam,
} from '@/api/exams'
import { listDocuments } from '@/api/documents'
import type {
  ExamConfigPreview,
  ExamCreatePayload,
  ExamDetail,
  ExamGeneratePayload,
  ExamKnowledgeFile,
  ExamListItem,
  ExamQuestionConfigInput,
  ExamQuestionDraft,
  ExamResultListItem,
  ExamSubmitResult,
  KnowledgeDocumentListItem,
} from '@/api/types'
import ExamResultDrawer from '@/components/ExamResultDrawer.vue'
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

const examList = ref<ExamListItem[]>([])
const listTotal = ref(0)
const listPage = ref(1)
const listPageSize = ref(10)
const listLoading = ref(false)
const listKeyword = ref('')
const listDifficulty = ref('')
const activeTab = ref<'config' | 'questions' | 'results'>('config')
const questionView = ref<'edit' | 'preview'>('edit')
const resultList = ref<ExamResultListItem[]>([])
const resultsLoading = ref(false)
const resultDetail = ref<ExamSubmitResult | null>(null)
const resultDetailVisible = ref(false)
const resultDetailLoading = ref(false)

const DIFFICULTIES = ['简单', '中等', '困难']

const listDateFormatter = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
})

function formatListDate(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : listDateFormatter.format(date)
}

function formatResultTime(value: string | null): string {
  return value ? formatListDate(value) : '—'
}

const form = reactive({
  title: '',
  subject: '',
  description: '',
  difficulty: '中等',
  duration: 60,
  specialRequirements: '',
})

const totalScore = ref(100)
const questionConfig = ref<ExamQuestionConfigInput[]>([
  { type: 'single_choice', count: 10 },
])
const preview = ref<ExamConfigPreview | null>(null)
let previewTimer: ReturnType<typeof setTimeout> | null = null

const totalCount = computed(() =>
  questionConfig.value.reduce((sum, item) => sum + item.count, 0),
)
const questionTotal = computed(() => totalQuestionScore(questions.value))

function nominalScore(type: ExamQuestionDraft['question_type']): number {
  return preview.value?.nominal[type] ?? 0
}

function questionTypeLabel(type: ExamQuestionDraft['question_type']): string {
  return QUESTION_TYPE_OPTIONS.find((item) => item.value === type)?.label ?? type
}

function typeTotal(type: ExamQuestionDraft['question_type']): number {
  return preview.value?.type_totals[type] ?? 0
}

async function refreshPreview(): Promise<void> {
  if (!isConfigValid()) {
    preview.value = null
    return
  }
  try {
    preview.value = await previewExamConfig(totalScore.value, questionConfig.value)
  } catch {
    preview.value = null
  }
}

function isConfigValid(): boolean {
  return (
    questionConfig.value.length > 0 &&
    questionConfig.value.every((item) => item.count > 0) &&
    totalScore.value >= totalCount.value
  )
}

function schedulePreview(): void {
  if (previewTimer) clearTimeout(previewTimer)
  previewTimer = setTimeout(() => {
    previewTimer = null
    void refreshPreview()
  }, 250)
}

watch([questionConfig, totalScore], schedulePreview, { deep: true })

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

async function loadExamList(): Promise<void> {
  listLoading.value = true
  try {
    const data = await listExams({
      page: listPage.value,
      page_size: listPageSize.value,
      keyword: listKeyword.value.trim() || undefined,
      difficulty: listDifficulty.value || undefined,
    })
    examList.value = data.items
    listTotal.value = data.total
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '试卷列表加载失败')
  } finally {
    listLoading.value = false
  }
}

function handleListSearch(): void {
  listPage.value = 1
  void loadExamList()
}

async function loadResults(): Promise<void> {
  if (!savedId.value) {
    resultList.value = []
    return
  }
  resultsLoading.value = true
  try {
    resultList.value = await listExamResults(savedId.value)
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '作答记录加载失败')
  } finally {
    resultsLoading.value = false
  }
}

async function openResultDetail(row: ExamResultListItem): Promise<void> {
  if (!savedId.value) return
  resultDetail.value = null
  resultDetailVisible.value = true
  resultDetailLoading.value = true
  try {
    resultDetail.value = await getExamResult(savedId.value, row.id)
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '作答详情加载失败')
    resultDetailVisible.value = false
  } finally {
    resultDetailLoading.value = false
  }
}

function selectExam(id: string): void {
  if (savedId.value === id) return
  void router.push({ name: 'exam-edit', params: { id } })
}

function goNew(): void {
  void router.push({ name: 'exams' })
}

async function handleDeleteExam(): Promise<void> {
  if (!savedId.value) return
  try {
    await ElMessageBox.confirm(`确定删除试卷「${form.title || '未命名'}」吗？`, '删除试卷', {
      type: 'warning',
    })
    await deleteExam(savedId.value)
    ElMessage.success('试卷已删除')
    savedId.value = null
    await router.replace({ name: 'exams' })
    await loadExamList()
  } catch (error) {
    if (error instanceof Error && error.message !== 'cancel') {
      ElMessage.error(error.message)
    }
  }
}

function resetNew(): void {
  savedId.value = null
  form.title = ''
  form.subject = ''
  form.description = ''
  form.difficulty = '中等'
  form.duration = 60
  form.specialRequirements = ''
  totalScore.value = 100
  questionConfig.value = [{ type: 'single_choice', count: 10 }]
  questions.value = []
  rawContent.value = ''
  warnings.value = []
  documentIds.value = []
  preview.value = null
  activeTab.value = 'config'
  questionView.value = 'edit'
  resultList.value = []
}

async function loadExam(id: string): Promise<void> {
  loading.value = true
  try {
    const detail = await getExam(id)
    applyDetail(detail)
    activeTab.value = 'config'
    questionView.value = 'edit'
    await loadResults()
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
  questionConfig.value = detail.question_config.map((item) => ({
    type: item.type,
    count: item.count,
  }))
  totalScore.value = detail.total_score
  documentIds.value = detail.knowledge_files.map((item) => item.id)
  knownFiles.value = Object.fromEntries(detail.knowledge_files.map((item) => [item.id, item.name]))
  questions.value = detail.questions.map((question) => normalizeQuestion(question))
  rawContent.value = detail.content ?? ''
}

function addConfig(): void {
  const used = new Set(questionConfig.value.map((item) => item.type))
  const next = QUESTION_TYPE_OPTIONS.find((item) => !used.has(item.value))
  if (!next) {
    ElMessage.info('四种题型都已添加')
    return
  }
  questionConfig.value.push({ type: next.value, count: 5 })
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
    score: 0,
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
  // 每题分值由后端分配，前端只传总分与题型数量。
  return {
    title: form.title.trim(),
    subject: form.subject.trim(),
    description: form.description.trim() || null,
    difficulty: form.difficulty,
    duration: form.duration,
    total_score: totalScore.value,
    question_config: questionConfig.value.map((item) => ({
      type: item.type,
      count: item.count,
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
  if (!questionConfig.value.length || totalCount.value <= 0) {
    ElMessage.warning('请配置题型和数量')
    return
  }
  if (!isConfigValid()) {
    ElMessage.warning('总分过低，无法为每道题分配分值，请提高总分或减少题数')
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
  activeTab.value = 'questions'

  try {
    const result = await streamGenerateExam(buildGeneratePayload(), {
      signal: controller.signal,
      onDelta: (delta) => {
        if (controller.signal.aborted) return
        rawContent.value += delta
        streamBuffer.value += delta
        const { questions: parsed, rest } = takeCompleteQuestions(streamBuffer.value)
        streamBuffer.value = rest
        // 流式预览先用名义分值展示；done 会以后端精确分配结果覆盖。
        questions.value.push(
          ...parsed.map((question) =>
            normalizeQuestion({ ...question, score: nominalScore(question.question_type) }),
          ),
        )
      },
    })
    if (controller.signal.aborted) return
    rawContent.value = result.content
    questions.value = result.questions.map(normalizeQuestion)
    warnings.value = result.warnings
    questionView.value = 'preview'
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

function validateBeforeSave(): boolean {
  if (!form.title.trim() || !form.subject.trim()) {
    ElMessage.warning('请填写试卷标题和科目')
    return false
  }
  if (!questions.value.length) {
    ElMessage.warning('试卷还没有题目')
    return false
  }
  if (!isConfigValid()) {
    ElMessage.warning('总分过低，无法为每道题分配分值，请提高总分或减少题数')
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
      total_score: totalScore.value,
      knowledge_files: selectedFiles.value,
      content: rawContent.value || null,
      // 分值由后端重新分配，这里不再提交 score
      questions: questions.value.map((question) => ({
        question_type: question.question_type,
        question_text: question.question_text,
        options: question.options,
        correct_answer: question.correct_answer,
        explanation: question.explanation,
      })),
    }
    const isNew = !savedId.value
    const detail = savedId.value
      ? await updateExam(savedId.value, payload)
      : await createExam(payload)
    applyDetail(detail)
    await loadExamList()
    await loadResults()
    if (isNew) {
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

watch(
  () => route.params.id,
  (id) => {
    if (typeof id === 'string') {
      savedId.value = id
      void loadExam(id)
    } else {
      resetNew()
      void refreshPreview()
    }
  },
)

watch(activeTab, (tab) => {
  if (tab === 'results') void loadResults()
})

onMounted(async () => {
  await loadDocuments()
  await loadExamList()
  if (savedId.value) await loadExam(savedId.value)
  await refreshPreview()
})
</script>

<template>
  <section v-loading="loading" class="exam-editor">
    <header class="exam-header">
      <div>
        <p class="exam-header__eyebrow">考试中心</p>
        <h1>试卷管理</h1>
        <p class="exam-header__desc">
          左侧选择试卷，右侧配置题型、流式生成并逐题编辑，保存后可分享给他人。
        </p>
      </div>
      <div class="exam-header__actions">
        <el-button :icon="Plus" :disabled="generating" @click="goNew">新建试卷</el-button>
        <el-button type="primary" :disabled="generating" :loading="saving" @click="handleSave">
          保存
        </el-button>
        <el-button :icon="Share" :disabled="!savedId" @click="handleShare">分享</el-button>
      </div>
    </header>

    <section class="exam-toolbar">
      <el-input
        v-model="listKeyword"
        placeholder="搜索试卷标题 / 科目"
        clearable
        :prefix-icon="Search"
        class="exam-toolbar__search"
        @keyup.enter="handleListSearch"
      />
      <el-select
        v-model="listDifficulty"
        placeholder="难度"
        clearable
        class="exam-toolbar__difficulty"
        @change="handleListSearch"
      >
        <el-option v-for="item in DIFFICULTIES" :key="item" :label="item" :value="item" />
      </el-select>
      <el-button @click="handleListSearch">查询</el-button>
      <span class="exam-toolbar__count">共 {{ listTotal }} 份试卷</span>
    </section>

    <section class="exam-body">
      <aside class="exam-list" aria-label="试卷列表">
        <div class="exam-list__head">
          <span>全部试卷</span>
          <span>{{ listTotal }}</span>
        </div>
        <div v-loading="listLoading" class="exam-list__items">
          <button
            v-for="item in examList"
            :key="item.id"
            type="button"
            class="exam-item"
            :class="{ 'is-active': item.id === savedId }"
            @click="selectExam(item.id)"
          >
            <div class="exam-item__head">
              <h3>{{ item.title }}</h3>
              <el-tag v-if="item.is_shared" size="small" type="success" effect="plain">
                已分享
              </el-tag>
            </div>
            <p class="exam-item__meta">{{ item.subject }} · {{ item.difficulty }}</p>
            <div class="exam-item__footer">
              <span>{{ item.question_count }} 题 · {{ item.total_score }} 分</span>
              <time>{{ formatListDate(item.updated_at) }}</time>
            </div>
          </button>
          <el-empty
            v-if="!listLoading && !examList.length"
            description="还没有试卷，点击右上角新建"
            :image-size="70"
          />
        </div>
        <el-pagination
          v-if="listTotal > listPageSize"
          v-model:current-page="listPage"
          :page-size="listPageSize"
          layout="prev, pager, next"
          :total="listTotal"
          small
          class="exam-list__pagination"
          @current-change="loadExamList"
        />
      </aside>

      <main class="exam-detail">
        <article class="exam-detail__card">
          <header class="exam-detail__header">
            <div>
              <h2>{{ form.title || '新建试卷' }}</h2>
              <div class="exam-detail__tags">
                <el-tag v-if="form.subject" size="small" effect="plain">{{ form.subject }}</el-tag>
                <el-tag size="small" type="info" effect="plain">{{ form.difficulty }}</el-tag>
                <el-tag v-if="savedId" size="small" type="success" effect="plain">已保存</el-tag>
                <el-tag v-else size="small" type="warning" effect="plain">未保存</el-tag>
              </div>
              <p class="exam-detail__meta">
                {{ totalCount }} 题 · 总分 {{ totalScore }} 分 · {{ form.duration }} 分钟
                <span v-if="savedId"> · 当前题目合计 {{ questionTotal }} 分</span>
              </p>
            </div>
            <div class="exam-detail__actions">
              <el-button
                v-if="savedId"
                :icon="Delete"
                link
                type="danger"
                @click="handleDeleteExam"
              >
                删除
              </el-button>
            </div>
          </header>

          <el-tabs v-model="activeTab" class="exam-detail__tabs">
            <el-tab-pane label="试卷配置" name="config">
              <el-card shadow="never" class="exam-editor__card config-card">
                <template #header>
                  <div class="panel-head">
                    <span>基本信息</span>
                    <span class="panel-head__hint">标题、科目、难度与考试参数</span>
                  </div>
                </template>
                <el-form label-position="top" class="config-form">
                  <div class="form-grid">
                    <el-form-item class="form-grid__full" label="试卷标题" required>
                      <el-input
                        v-model="form.title"
                        maxlength="255"
                        placeholder="例如：Python 基础测验"
                      />
                    </el-form-item>
                    <el-form-item label="科目" required>
                      <el-input
                        v-model="form.subject"
                        maxlength="100"
                        placeholder="例如：Python"
                      />
                    </el-form-item>
                    <el-form-item label="难度">
                      <el-select v-model="form.difficulty" style="width: 100%">
                        <el-option
                          v-for="item in DIFFICULTIES"
                          :key="item"
                          :label="item"
                          :value="item"
                        />
                      </el-select>
                    </el-form-item>
                    <el-form-item label="考试时长（分钟）">
                      <el-input-number
                        v-model="form.duration"
                        :min="1"
                        :max="600"
                        controls-position="right"
                        style="width: 100%"
                      />
                    </el-form-item>
                    <el-form-item label="试卷总分">
                      <el-input-number
                        v-model="totalScore"
                        :min="1"
                        :step="1"
                        :precision="0"
                        controls-position="right"
                        style="width: 100%"
                      />
                    </el-form-item>
                    <el-form-item class="form-grid__full" label="试卷描述">
                      <el-input v-model="form.description" type="textarea" :rows="2" />
                    </el-form-item>
                    <el-form-item class="form-grid__full" label="特殊要求">
                      <el-input
                        v-model="form.specialRequirements"
                        type="textarea"
                        :rows="2"
                        placeholder="例如：重点考察函数与列表"
                      />
                    </el-form-item>
                  </div>
                </el-form>
              </el-card>

              <el-card shadow="never" class="exam-editor__card">
                <template #header>
                  <div class="panel-head">
                    <span>题型与分值</span>
                    <el-button link type="primary" :icon="Plus" @click="addConfig">
                      添加题型
                    </el-button>
                  </div>
                </template>
                <div v-if="questionConfig.length" class="type-list">
                  <div v-for="(row, index) in questionConfig" :key="index" class="type-row">
                    <span class="type-row__index">{{ String(index + 1).padStart(2, '0') }}</span>
                    <div class="type-row__field">
                      <span>题型</span>
                      <el-select v-model="row.type" class="type-row__select" size="default">
                        <el-option
                          v-for="item in QUESTION_TYPE_OPTIONS"
                          :key="item.value"
                          :label="item.label"
                          :value="item.value"
                        />
                      </el-select>
                    </div>
                    <div class="type-row__field">
                      <span>数量</span>
                      <el-input-number
                        v-model="row.count"
                        :min="1"
                        :max="100"
                        controls-position="right"
                        size="default"
                        class="type-row__count"
                      />
                    </div>
                    <div class="type-row__field">
                      <span>每题分值</span>
                      <strong class="type-row__value">{{ nominalScore(row.type) }} 分</strong>
                    </div>
                    <div class="type-row__field">
                      <span>题型总分</span>
                      <strong class="type-row__value">{{ typeTotal(row.type) }} 分</strong>
                    </div>
                    <el-button
                      class="type-row__remove"
                      text
                      type="danger"
                      :icon="Delete"
                      @click="removeConfig(index)"
                    />
                  </div>
                </div>
                <el-empty v-else description="还没有配置题型" :image-size="70" />
                <div class="type-summary">
                  <div class="type-summary__item">
                    <span>题目总数</span>
                    <strong>{{ totalCount }}</strong>
                  </div>
                  <div class="type-summary__item">
                    <span>目标总分</span>
                    <strong>{{ totalScore }}</strong>
                  </div>
                  <div class="type-summary__item">
                    <span>分配方式</span>
                    <strong>后端加权整数分配</strong>
                  </div>
                </div>
              </el-card>

              <el-card shadow="never" class="exam-editor__card">
                <template #header>
                  <div class="panel-head">
                    <span>出题依据</span>
                    <span class="panel-head__hint">已选 {{ documentIds.length }} 份文档</span>
                  </div>
                </template>
                <el-select
                  v-model="documentIds"
                  multiple
                  filterable
                  collapse-tags
                  collapse-tags-tooltip
                  placeholder="选择已解析完成的知识库文档"
                  class="doc-select"
                >
                  <el-option
                    v-for="document in documents"
                    :key="document.id"
                    :label="document.original_filename"
                    :value="document.id"
                  />
                </el-select>
                <p class="exam-editor__hint">
                  只能选择状态为“已处理”的文档；正文合计不能超过 50k 字符。
                </p>
                <div class="generate-bar">
                  <el-button
                    type="primary"
                    size="large"
                    :icon="MagicStick"
                    :loading="generating"
                    class="generate-bar__button"
                    @click="handleGenerate"
                  >
                    {{ generating ? '生成中…' : '流式生成试卷' }}
                  </el-button>
                  <el-button v-if="generating" @click="cancelStream">停止</el-button>
                </div>
              </el-card>
            </el-tab-pane>

            <el-tab-pane label="题目预览与编辑" name="questions">
              <el-card shadow="never" class="exam-editor__card questions-card">
                <template #header>
                  <div class="questions-head">
                    <div class="question-stats">
                      <span><strong>{{ questions.length }}</strong> 道题</span>
                      <span>合计 <strong>{{ questionTotal }}</strong> 分</span>
                      <span>目标 {{ totalScore }} 分</span>
                    </div>
                    <el-radio-group v-model="questionView" size="small">
                      <el-radio-button value="edit">编辑</el-radio-button>
                      <el-radio-button value="preview">预览</el-radio-button>
                    </el-radio-group>
                  </div>
                </template>
                <el-alert
                  v-if="warnings.length"
                  type="warning"
                  :closable="false"
                  class="exam-editor__alert"
                  :title="warnings.join('；')"
                />
                <template v-if="questionView === 'edit'">
                  <div v-for="(question, index) in questions" :key="index" class="question-card">
                    <div class="question-card__head">
                      <span class="question-index">{{ index + 1 }}</span>
                      <el-select
                        v-model="question.question_type"
                        size="small"
                        class="question-type-select"
                        @change="handleTypeChange(question)"
                      >
                        <el-option
                          v-for="item in QUESTION_TYPE_OPTIONS"
                          :key="item.value"
                          :label="item.label"
                          :value="item.value"
                        />
                      </el-select>
                      <span class="score-pill">{{ question.score }} 分</span>
                      <span class="question-card__spacer" />
                      <el-button
                        text
                        type="danger"
                        :icon="Delete"
                        @click="removeQuestion(index)"
                      >
                        删除
                      </el-button>
                    </div>
                    <el-input
                      v-model="question.question_text"
                      class="question-card__stem"
                      type="textarea"
                      :rows="2"
                      placeholder="题目内容"
                    />
                    <div
                      v-if="
                        question.question_type === 'single_choice' ||
                        question.question_type === 'multiple_choice'
                      "
                      class="question-card__options"
                    >
                      <div
                        v-for="(option, optionIndex) in question.options"
                        :key="option.key"
                        class="option-row"
                      >
                        <span class="option-row__key">{{ option.key }}</span>
                        <el-input v-model="option.text" placeholder="选项内容" />
                        <el-button
                          text
                          type="danger"
                          :icon="Delete"
                          @click="removeOption(question, optionIndex)"
                        />
                      </div>
                      <el-button text type="primary" :icon="Plus" @click="addOption(question)">
                        添加选项
                      </el-button>
                    </div>
                    <div class="answer-block">
                      <span class="answer-block__label">正确答案</span>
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
                        class="answer-block__input"
                        :placeholder="
                          question.question_type === 'multiple_choice'
                            ? '多个答案用英文逗号分隔，如 A,C'
                            : question.question_type === 'single_choice'
                              ? '如 A'
                              : '参考答案'
                        "
                      />
                    </div>
                    <el-input
                      v-model="question.explanation"
                      class="question-card__explanation"
                      type="textarea"
                      :rows="2"
                      placeholder="题目解析（可选）"
                    />
                  </div>
                  <el-button class="add-question" :icon="Plus" @click="addQuestion">
                    添加题目
                  </el-button>
                </template>

                <div v-else class="exam-preview">
                  <article
                    v-for="(question, index) in questions"
                    :key="index"
                    class="preview-question"
                  >
                    <div class="preview-question__head">
                      <span class="preview-index">{{ index + 1 }}</span>
                      <el-tag size="small" effect="plain">
                        {{ questionTypeLabel(question.question_type) }}
                      </el-tag>
                      <span class="preview-score">{{ question.score }} 分</span>
                    </div>
                    <p class="preview-stem">
                      {{ question.question_text || '（未填写题干）' }}
                    </p>
                    <ul v-if="question.options.length" class="preview-options">
                      <li v-for="option in question.options" :key="option.key">
                        <span class="preview-option-key">{{ option.key }}</span>
                        <span>{{ option.text || '（未填写选项）' }}</span>
                      </li>
                    </ul>
                    <div class="preview-answer">
                      <span>答案</span>
                      {{ question.correct_answer || '—' }}
                    </div>
                    <div v-if="question.explanation" class="preview-explanation">
                      <span>解析</span>
                      {{ question.explanation }}
                    </div>
                  </article>
                  <el-empty
                    v-if="!questions.length"
                    description="生成或添加题目后，这里会显示试卷预览"
                  />
                </div>
              </el-card>
            </el-tab-pane>

            <el-tab-pane label="作答记录" name="results">
              <el-card shadow="never" class="exam-editor__card">
                <template #header>
                  <div class="panel-head">
                    <span>作答记录</span>
                    <span class="panel-head__hint">共 {{ resultList.length }} 份</span>
                  </div>
                </template>
                <el-table v-loading="resultsLoading" :data="resultList" row-key="id" size="small">
                  <el-table-column prop="student_name" label="考生" width="130" />
                  <el-table-column label="部门" width="130">
                    <template #default="{ row }">{{ row.department || '—' }}</template>
                  </el-table-column>
                  <el-table-column label="得分" width="120">
                    <template #default="{ row }">
                      {{ row.total_actual_score }} / {{ row.total_possible_score }}
                    </template>
                  </el-table-column>
                  <el-table-column label="提交时间" width="180">
                    <template #default="{ row }">{{ formatResultTime(row.submit_time) }}</template>
                  </el-table-column>
                  <el-table-column label="状态" width="100">
                    <template #default="{ row }">
                      <el-tag size="small" type="success" effect="plain">
                        {{ row.status === 'completed' ? '已完成' : row.status }}
                      </el-tag>
                    </template>
                  </el-table-column>
                  <el-table-column label="操作" width="110" fixed="right">
                    <template #default="{ row }">
                      <el-button link type="primary" @click="openResultDetail(row as ExamResultListItem)">
                        查看详情
                      </el-button>
                    </template>
                  </el-table-column>
                  <template #empty>
                    <el-empty description="还没有人提交作答" :image-size="70" />
                  </template>
                </el-table>
              </el-card>
            </el-tab-pane>
          </el-tabs>
        </article>
      </main>
    </section>

    <el-dialog v-model="shareVisible" title="分享试卷" width="520px">
      <p class="exam-editor__hint">
        拿到链接的人可以填写作答并提交，提交后由系统自动判分。
      </p>
      <el-input v-model="shareUrl" readonly />
      <template #footer>
        <el-button @click="shareVisible = false">关闭</el-button>
        <el-button type="primary" @click="copyShareUrl">复制链接</el-button>
      </template>
    </el-dialog>

    <ExamResultDrawer
      v-model="resultDetailVisible"
      :result="resultDetail"
      :loading="resultDetailLoading"
    />
  </section>
</template>

<style scoped>
.exam-editor {
  width: 100%;
  max-width: 1440px;
  margin: 0 auto;
}

.exam-header {
  display: flex;
  gap: 20px;
  align-items: flex-start;
  justify-content: space-between;
  margin-bottom: 20px;
}

.exam-header__eyebrow {
  margin-bottom: 6px;
  font-size: 11px;
  font-weight: 650;
  letter-spacing: 1.4px;
  color: #2563eb;
  text-transform: uppercase;
}

.exam-header h1 {
  font-size: clamp(24px, 2.2vw, 30px);
  font-weight: 700;
  letter-spacing: -0.6px;
  color: #0f172a;
}

.exam-header__desc {
  margin-top: 7px;
  font-size: 13px;
  color: #64748b;
}

.exam-header__actions {
  display: flex;
  gap: 8px;
}

.exam-toolbar {
  display: flex;
  gap: 10px;
  align-items: center;
  padding: 12px;
  margin-bottom: 18px;
  background: var(--app-surface);
  border: 1px solid var(--app-border);
  border-radius: 14px;
  box-shadow: 0 2px 6px rgba(15, 23, 42, 0.02);
}

.exam-toolbar__search {
  max-width: 360px;
}

.exam-toolbar__difficulty {
  width: 150px;
}

.exam-toolbar__count {
  margin-left: auto;
  font-size: 12px;
  color: #94a3b8;
  white-space: nowrap;
}

.exam-body {
  display: grid;
  grid-template-columns: minmax(280px, 360px) minmax(0, 1fr);
  gap: 18px;
  align-items: start;
}

.exam-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: calc(100vh - 290px);
  padding-right: 4px;
  overflow-y: auto;
}

.exam-list__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 2px 2px;
  font-size: 12px;
  color: #94a3b8;
}

.exam-list__items {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.exam-item {
  display: block;
  width: 100%;
  padding: 14px 16px;
  text-align: left;
  cursor: pointer;
  background: var(--app-surface);
  border: 1px solid var(--app-border);
  border-radius: 14px;
  transition:
    border-color 0.18s ease,
    box-shadow 0.18s ease,
    transform 0.18s ease;
}

.exam-item:hover {
  border-color: #bfdbfe;
  box-shadow: 0 8px 18px rgba(37, 99, 235, 0.07);
  transform: translateY(-1px);
}

.exam-item.is-active {
  background: linear-gradient(180deg, #f8fbff 0%, #ffffff 100%);
  border-color: #2563eb;
  box-shadow: 0 10px 22px rgba(37, 99, 235, 0.12);
}

.exam-item__head {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  justify-content: space-between;
}

.exam-item__head h3 {
  overflow: hidden;
  font-size: 14px;
  font-weight: 650;
  line-height: 1.45;
  color: #0f172a;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.exam-item__meta {
  margin-top: 6px;
  font-size: 12px;
  color: #64748b;
}

.exam-item__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-top: 10px;
  font-size: 12px;
  color: #94a3b8;
}

.exam-list__pagination {
  justify-content: center;
  padding: 4px 0;
}

.exam-detail {
  min-width: 0;
}

.exam-detail__card {
  padding: 18px 20px 20px;
  background: var(--app-surface);
  border: 1px solid var(--app-border);
  border-radius: var(--app-radius);
  box-shadow: var(--app-shadow);
}

.exam-detail__header {
  display: flex;
  gap: 16px;
  align-items: flex-start;
  justify-content: space-between;
  padding-bottom: 14px;
  border-bottom: 1px solid #eef2f7;
}

.exam-detail__header h2 {
  font-size: 20px;
  font-weight: 700;
  letter-spacing: -0.3px;
  color: #0f172a;
}

.exam-detail__tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}

.exam-detail__meta {
  margin-top: 8px;
  font-size: 12px;
  color: #94a3b8;
}

.exam-detail__actions {
  flex: none;
}

.exam-detail__tabs {
  margin-top: 10px;
}

.exam-detail__tabs :deep(.el-tabs__header) {
  margin-bottom: 14px;
}

.exam-editor__card {
  margin-bottom: 16px;
  border: 1px solid var(--app-border);
  border-radius: var(--app-radius);
  box-shadow: var(--app-shadow);
}

.exam-editor__card :deep(.el-card__header) {
  padding: 14px 18px;
  font-size: 14px;
  font-weight: 650;
  color: #0f172a;
  border-bottom: 1px solid #eef2f7;
}

.exam-editor__card :deep(.el-card__body) {
  padding: 16px 18px;
}

.exam-editor__card :deep(.el-form-item__label) {
  font-size: 12px;
  font-weight: 600;
  color: #475569;
}

.exam-editor__hint {
  margin-top: 8px;
  font-size: 12px;
  color: #94a3b8;
}

.exam-editor__alert {
  margin-bottom: 12px;
}

.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.panel-head__hint {
  font-size: 12px;
  font-weight: 400;
  color: #94a3b8;
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 14px;
}

.form-grid__full {
  grid-column: 1 / -1;
}

.type-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.type-row {
  display: grid;
  grid-template-columns:
    34px
    minmax(130px, 1.2fr)
    minmax(110px, 0.8fr)
    minmax(88px, 0.7fr)
    minmax(88px, 0.7fr)
    32px;
  gap: 14px;
  align-items: end;
  padding: 12px 16px;
  background: #f8fafc;
  border: 1px solid #e5eaf2;
  border-radius: 12px;
}

.type-row__index {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  margin-bottom: 2px;
  font-size: 11px;
  font-weight: 700;
  color: #2563eb;
  background: #eef4ff;
  border-radius: 9px;
}

.type-row__field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}

.type-row__field > span {
  font-size: 11px;
  font-weight: 500;
  line-height: 1;
  color: #94a3b8;
}

.type-row__select,
.type-row__count {
  width: 100%;
}

.type-row__value {
  display: flex;
  align-items: center;
  height: 32px;
  font-size: 13px;
  font-weight: 650;
  color: #0f172a;
}

.type-row__remove {
  align-self: center;
}

.type-summary {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
  padding-top: 14px;
  margin-top: 14px;
  border-top: 1px dashed #e5eaf2;
}

.type-summary__item {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.type-summary__item span {
  font-size: 11px;
  color: #94a3b8;
}

.type-summary__item strong {
  font-size: 14px;
  font-weight: 650;
  color: #0f172a;
}

.doc-select {
  width: 100%;
}

.generate-bar {
  display: flex;
  gap: 10px;
  margin-top: 16px;
}

.generate-bar__button {
  flex: 1;
}

.questions-head {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}

.question-stats {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  font-size: 12px;
  color: #94a3b8;
}

.question-stats strong {
  margin-right: 2px;
  font-size: 15px;
  font-weight: 700;
  color: #0f172a;
}

.question-card {
  padding: 16px;
  margin-bottom: 14px;
  background: #ffffff;
  border: 1px solid #e5eaf2;
  border-radius: 14px;
}

.question-card__head {
  display: flex;
  gap: 10px;
  align-items: center;
  margin-bottom: 10px;
}

.question-index {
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

.question-type-select {
  width: 110px;
}

.score-pill {
  padding: 2px 8px;
  font-size: 11px;
  color: #2563eb;
  background: #eef4ff;
  border-radius: 999px;
}

.question-card__spacer {
  flex: 1;
}

.question-card__options {
  margin-top: 10px;
}

.option-row {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 8px;
}

.option-row__key {
  display: grid;
  flex: none;
  place-items: center;
  width: 24px;
  height: 24px;
  font-size: 11px;
  font-weight: 600;
  color: #475569;
  background: #f1f5f9;
  border-radius: 7px;
}

.answer-block {
  display: flex;
  gap: 10px;
  align-items: center;
  padding: 10px 12px;
  margin-top: 12px;
  background: #f8fafc;
  border: 1px solid #eef2f7;
  border-radius: 10px;
}

.answer-block__label {
  flex: none;
  font-size: 12px;
  font-weight: 600;
  color: #475569;
}

.answer-block__input {
  flex: 1;
}

.question-card__explanation {
  margin-top: 10px;
}

.add-question {
  width: 100%;
  height: 42px;
  margin-top: 4px;
  border-style: dashed;
  border-radius: 12px;
}

.exam-preview {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.preview-question {
  padding: 18px 20px;
  background: #ffffff;
  border: 1px solid #eef2f7;
  border-radius: 14px;
}

.preview-question__head {
  display: flex;
  gap: 8px;
  align-items: center;
}

.preview-index {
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

.preview-score {
  margin-left: auto;
  font-size: 12px;
  color: #94a3b8;
}

.preview-stem {
  margin-top: 10px;
  font-size: 14px;
  line-height: 1.8;
  color: #0f172a;
}

.preview-options {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  padding: 0;
  margin: 12px 0 0;
  list-style: none;
}

.preview-options li {
  display: flex;
  gap: 8px;
  padding: 8px 10px;
  font-size: 13px;
  color: #475569;
  border: 1px solid #eef2f7;
  border-radius: 9px;
}

.preview-option-key {
  font-weight: 600;
  color: #2563eb;
}

.preview-answer,
.preview-explanation {
  display: flex;
  gap: 8px;
  padding: 8px 10px;
  margin-top: 10px;
  font-size: 12px;
  line-height: 1.7;
  color: #475569;
  background: #f8fafc;
  border-radius: 8px;
}

.preview-answer span,
.preview-explanation span {
  flex: none;
  color: #94a3b8;
}

@media (max-width: 1024px) {
  .exam-body {
    grid-template-columns: 1fr;
  }

  .exam-list {
    max-height: 320px;
  }
}

@media (max-width: 768px) {
  .exam-header {
    flex-direction: column;
  }

  .exam-toolbar {
    flex-wrap: wrap;
  }

  .exam-toolbar__count {
    margin-left: 0;
  }

  .form-grid,
  .preview-options {
    grid-template-columns: 1fr;
  }

  .type-list {
    overflow-x: auto;
  }

  .type-row {
    min-width: 640px;
  }

  .type-summary {
    grid-template-columns: 1fr;
    gap: 10px;
  }
}
</style>
