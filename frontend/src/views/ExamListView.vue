<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'

import { deleteExam, listExams, shareExam } from '@/api/exams'
import type { ExamListItem } from '@/api/types'

const router = useRouter()
const loading = ref(false)
const items = ref<ExamListItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const filters = reactive({ keyword: '', difficulty: '' })
const shareVisible = ref(false)
const shareUrl = ref('')
const sharingId = ref<string | null>(null)

const DIFFICULTIES = ['简单', '中等', '困难']

async function load(): Promise<void> {
  loading.value = true
  try {
    const data = await listExams({
      page: page.value,
      page_size: pageSize.value,
      keyword: filters.keyword.trim() || undefined,
      difficulty: filters.difficulty || undefined,
    })
    items.value = data.items
    total.value = data.total
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '试卷列表加载失败')
  } finally {
    loading.value = false
  }
}

function handleSearch(): void {
  page.value = 1
  void load()
}

function goCreate(): void {
  void router.push({ name: 'exam-new' })
}

function goEdit(id: string): void {
  void router.push({ name: 'exam-edit', params: { id } })
}

async function handleShare(item: ExamListItem): Promise<void> {
  sharingId.value = item.id
  try {
    const result = await shareExam(item.id)
    shareUrl.value = `${window.location.origin}/exams/shared/${result.share_token}`
    shareVisible.value = true
    item.is_shared = true
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '分享失败')
  } finally {
    sharingId.value = null
  }
}

async function handleDelete(item: ExamListItem): Promise<void> {
  try {
    await ElMessageBox.confirm(`确定删除试卷「${item.title}」吗？`, '删除试卷', {
      type: 'warning',
    })
    await deleteExam(item.id)
    ElMessage.success('试卷已删除')
    await load()
  } catch (error) {
    if (error instanceof Error && error.message !== 'cancel') {
      ElMessage.error(error.message)
    }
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

function formatDate(value: string): string {
  return new Date(value).toLocaleString('zh-CN', { hour12: false })
}

onMounted(load)
</script>

<template>
  <section class="exam-page">
    <header class="exam-page__header">
      <div>
        <h1>试卷管理</h1>
        <p>基于知识库文档生成试卷，支持实时预览、编辑、保存与分享。</p>
      </div>
      <el-button type="primary" @click="goCreate">生成试卷</el-button>
    </header>

    <div class="exam-page__filters">
      <el-input
        v-model="filters.keyword"
        placeholder="搜索试卷标题 / 科目"
        clearable
        class="exam-page__search"
        @keyup.enter="handleSearch"
      />
      <el-select v-model="filters.difficulty" placeholder="难度" clearable class="exam-page__difficulty">
        <el-option v-for="item in DIFFICULTIES" :key="item" :label="item" :value="item" />
      </el-select>
      <el-button @click="handleSearch">查询</el-button>
    </div>

    <el-table v-loading="loading" :data="items" row-key="id" class="exam-page__table">
      <el-table-column prop="title" label="试卷标题" min-width="220" show-overflow-tooltip />
      <el-table-column prop="subject" label="科目" width="120" />
      <el-table-column prop="difficulty" label="难度" width="90" />
      <el-table-column prop="duration" label="时长" width="90">
        <template #default="{ row }">{{ row.duration }} 分钟</template>
      </el-table-column>
      <el-table-column prop="total_score" label="总分" width="90" />
      <el-table-column prop="question_count" label="题数" width="80" />
      <el-table-column label="更新时间" width="180">
        <template #default="{ row }">{{ formatDate(row.updated_at) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="240" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="goEdit(row.id)">编辑</el-button>
          <el-button
            link
            type="primary"
            :loading="sharingId === row.id"
            @click="handleShare(row as ExamListItem)"
          >
            {{ row.is_shared ? '分享链接' : '分享' }}
          </el-button>
          <el-button link type="danger" @click="handleDelete(row as ExamListItem)">删除</el-button>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty description="还没有试卷，点击右上角生成第一份" />
      </template>
    </el-table>

    <el-pagination
      v-if="total > pageSize"
      v-model:current-page="page"
      v-model:page-size="pageSize"
      class="exam-page__pagination"
      layout="prev, pager, next, total"
      :total="total"
      @current-change="load"
    />

    <el-dialog v-model="shareVisible" title="分享试卷" width="520px">
      <p class="exam-page__share-tip">任何拿到链接的人都可以只读查看这份试卷。</p>
      <el-input v-model="shareUrl" readonly />
      <template #footer>
        <el-button @click="shareVisible = false">关闭</el-button>
        <el-button type="primary" @click="copyShareUrl">复制链接</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.exam-page {
  padding: 24px;
}
.exam-page__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 20px;
}
.exam-page__header h1 {
  margin: 0;
  font-size: 22px;
}
.exam-page__header p {
  margin: 6px 0 0;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.exam-page__filters {
  display: flex;
  gap: 10px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}
.exam-page__search {
  width: 280px;
}
.exam-page__difficulty {
  width: 140px;
}
.exam-page__pagination {
  margin-top: 16px;
  justify-content: flex-end;
}
.exam-page__share-tip {
  margin: 0 0 12px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
</style>
