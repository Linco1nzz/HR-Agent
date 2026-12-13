<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Delete, Plus, Refresh, Search } from '@element-plus/icons-vue'

import {
  assignEmailAttachmentJD,
  createEmailConfig,
  deleteEmailConfig,
  fetchEmailConfig,
  getEmailConfig,
  listEmailAttachments,
  listEmailConfigs,
  listEmailFetchLogs,
  rematchEmailAttachment,
  rematchEmailAttachments,
  sendTestEmail,
  testEmailConfig,
  updateEmailConfig,
} from '@/api/emailConfigs'
import { listJds } from '@/api/jds'
import type {
  EmailAttachment,
  EmailConfig,
  EmailConfigListItem,
  EmailConfigPayload,
  EmailConnectionTestResponse,
  EmailFetchLog,
  JobDescriptionListItem,
} from '@/api/types'

type TabName = 'logs' | 'attachments'

const loading = ref(false)
const listLoading = ref(false)
const detailLoading = ref(false)
const logsLoading = ref(false)
const attachmentsLoading = ref(false)
const saving = ref(false)
const actionLoading = ref(false)

const items = ref<EmailConfigListItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const keyword = ref('')
const selectedId = ref<string | null>(null)
const selected = ref<EmailConfig | null>(null)
const activeTab = ref<TabName>('logs')

const logs = ref<EmailFetchLog[]>([])
const logTotal = ref(0)
const logPage = ref(1)
const attachments = ref<EmailAttachment[]>([])
const selectedAttachments = ref<EmailAttachment[]>([])
const rematchingIds = ref<Set<string>>(new Set())
const batchRematching = ref(false)
const attachmentTotal = ref(0)
const attachmentPage = ref(1)
const attachmentStatus = ref('')
const assignJd = reactive<Record<string, string>>({})
const jdOptions = ref<JobDescriptionListItem[]>([])
const testResult = ref<EmailConnectionTestResponse | null>(null)
const testVisible = ref(false)

const drawerVisible = ref(false)
const drawerMode = ref<'create' | 'edit'>('create')
const form = reactive<EmailConfigPayload>({
  name: '',
  email: '',
  imap_server: '',
  imap_port: 993,
  imap_ssl: true,
  imap_folder: 'INBOX',
  smtp_server: '',
  smtp_port: 587,
  smtp_ssl: true,
  password: '',
  fetch_interval: 30,
  auto_fetch: false,
  subject_keywords: '',
  initial_fetch_days: 7,
  status: 'active',
})
const passwordTouched = ref(false)

const statusMeta: Record<string, { label: string; type: 'success' | 'info' | 'danger' }> = {
  active: { label: '启用', type: 'success' },
  disabled: { label: '停用', type: 'info' },
}
const connectionMeta: Record<string, { label: string; type: 'success' | 'warning' | 'danger' | 'info' }> = {
  connected: { label: '已连接', type: 'success' },
  failed: { label: '连接失败', type: 'danger' },
  unknown: { label: '未检测', type: 'info' },
}
const logStatusMeta: Record<string, { label: string; type: 'success' | 'warning' | 'danger' | 'info' }> = {
  success: { label: '成功', type: 'success' },
  partial: { label: '部分成功', type: 'warning' },
  failed: { label: '失败', type: 'danger' },
  running: { label: '抓取中', type: 'info' },
}
const attachmentStatusMeta: Record<string, { label: string; type: 'success' | 'warning' | 'danger' | 'info' }> = {
  scored: { label: '已评分', type: 'success' },
  unmatched: { label: '待分配', type: 'warning' },
  failed: { label: '失败', type: 'danger' },
  pending: { label: '处理中', type: 'info' },
}

function formatDate(value: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? '—'
    : date.toLocaleString('zh-CN', { hour12: false })
}

function statusOf(value: string) {
  return statusMeta[value] ?? { label: value, type: 'info' as const }
}

function connectionOf(value: string) {
  return connectionMeta[value] ?? { label: value, type: 'info' as const }
}

function logStatusOf(value: string) {
  return logStatusMeta[value] ?? { label: value, type: 'info' as const }
}

function attachmentStatusOf(value: string) {
  return attachmentStatusMeta[value] ?? { label: value, type: 'info' as const }
}

async function loadList(): Promise<void> {
  listLoading.value = true
  try {
    const data = await listEmailConfigs({
      page: page.value,
      page_size: pageSize.value,
      keyword: keyword.value.trim() || undefined,
    })
    items.value = data.items
    total.value = data.total
    if (!selectedId.value && data.items.length) {
      await selectConfig(data.items[0].id)
    }
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '邮箱配置加载失败')
  } finally {
    listLoading.value = false
  }
}

function search(): void {
  page.value = 1
  void loadList()
}

async function selectConfig(id: string): Promise<void> {
  if (selectedId.value === id && selected.value) return
  selectedId.value = id
  detailLoading.value = true
  activeTab.value = 'logs'
  try {
    selected.value = await getEmailConfig(id)
    await Promise.all([loadLogs(), loadAttachments()])
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '邮箱详情加载失败')
  } finally {
    detailLoading.value = false
  }
}

async function loadLogs(): Promise<void> {
  if (!selectedId.value) return
  logsLoading.value = true
  try {
    const data = await listEmailFetchLogs(selectedId.value, logPage.value)
    logs.value = data.items
    logTotal.value = data.total
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '抓取日志加载失败')
  } finally {
    logsLoading.value = false
  }
}

async function loadAttachments(): Promise<void> {
  if (!selectedId.value) return
  attachmentsLoading.value = true
  try {
    const data = await listEmailAttachments(
      selectedId.value,
      attachmentStatus.value,
      attachmentPage.value,
    )
    attachments.value = data.items
    attachmentTotal.value = data.total
    selectedAttachments.value = []
    for (const item of data.items) {
      if (!assignJd[item.id] && item.job_description_id) {
        assignJd[item.id] = item.job_description_id
      }
    }
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '附件列表加载失败')
  } finally {
    attachmentsLoading.value = false
  }
}

async function openCreate(): Promise<void> {
  drawerMode.value = 'create'
  passwordTouched.value = false
  Object.assign(form, {
    name: '',
    email: '',
    imap_server: '',
    imap_port: 993,
    imap_ssl: true,
    imap_folder: 'INBOX',
    smtp_server: '',
    smtp_port: 587,
    smtp_ssl: true,
    password: '',
    fetch_interval: 30,
    auto_fetch: false,
    subject_keywords: '',
    initial_fetch_days: 7,
    status: 'active',
  })
  drawerVisible.value = true
}

async function openEdit(): Promise<void> {
  if (!selected.value) return
  drawerMode.value = 'edit'
  passwordTouched.value = false
  Object.assign(form, {
    name: selected.value.name,
    email: selected.value.email,
    imap_server: selected.value.imap_server,
    imap_port: selected.value.imap_port,
    imap_ssl: selected.value.imap_ssl,
    imap_folder: selected.value.imap_folder,
    smtp_server: selected.value.smtp_server ?? '',
    smtp_port: selected.value.smtp_port ?? 587,
    smtp_ssl: selected.value.smtp_ssl,
    password: '',
    fetch_interval: selected.value.fetch_interval,
    auto_fetch: selected.value.auto_fetch,
    subject_keywords: selected.value.subject_keywords ?? '',
    initial_fetch_days: selected.value.initial_fetch_days,
    status: selected.value.status,
  })
  drawerVisible.value = true
}

async function saveConfig(): Promise<void> {
  if (!form.name.trim() || !form.email.trim() || !form.imap_server.trim()) {
    ElMessage.warning('请填写配置名称、邮箱地址和 IMAP 服务器')
    return
  }
  saving.value = true
  try {
    const payload: EmailConfigPayload = {
      ...form,
      name: form.name.trim(),
      email: form.email.trim(),
      imap_server: form.imap_server.trim(),
      imap_folder: form.imap_folder.trim() || 'INBOX',
      smtp_server: form.smtp_server?.trim() || null,
      smtp_port: form.smtp_server?.trim() ? form.smtp_port : null,
      password: passwordTouched.value ? form.password || null : undefined,
    }
    const record =
      drawerMode.value === 'create'
        ? await createEmailConfig(payload)
        : await updateEmailConfig(selectedId.value as string, payload)
    drawerVisible.value = false
    selectedId.value = record.id
    await loadList()
    selected.value = await getEmailConfig(record.id)
    ElMessage.success(drawerMode.value === 'create' ? '邮箱配置已创建' : '邮箱配置已更新')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '保存失败')
  } finally {
    saving.value = false
  }
}

async function runTest(): Promise<void> {
  if (!selectedId.value) return
  actionLoading.value = true
  try {
    testResult.value = await testEmailConfig(selectedId.value)
    testVisible.value = true
    selected.value = await getEmailConfig(selectedId.value)
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '连接测试失败')
  } finally {
    actionLoading.value = false
  }
}

async function runFetch(): Promise<void> {
  if (!selectedId.value) return
  actionLoading.value = true
  try {
    const log = await fetchEmailConfig(selectedId.value)
    ElMessage.success(
      `抓取完成：发现 ${log.emails_found} 封，评分 ${log.resumes_extracted} 份，待分配 ${log.unmatched_count} 份`,
    )
    selected.value = await getEmailConfig(selectedId.value)
    await Promise.all([loadLogs(), loadAttachments()])
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '抓取失败')
  } finally {
    actionLoading.value = false
  }
}

async function sendTest(): Promise<void> {
  if (!selectedId.value) return
  try {
    const { value } = await ElMessageBox.prompt(
      '接收测试邮件的地址，留空则发送到当前配置邮箱',
      '发送测试邮件',
      { inputValue: selected.value?.email ?? '' },
    )
    await sendTestEmail(selectedId.value, value.trim() || undefined)
    ElMessage.success('测试邮件已发送')
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
    if (error instanceof Error) {
      ElMessage.error(error.message)
    }
  }
}

async function removeConfig(): Promise<void> {
  if (!selectedId.value || !selected.value) return
  try {
    await ElMessageBox.confirm(
      `确定删除邮箱配置「${selected.value.name}」吗？抓取日志和附件记录会一并删除。`,
      '删除邮箱配置',
      { type: 'warning' },
    )
    await deleteEmailConfig(selectedId.value)
    selectedId.value = null
    selected.value = null
    await loadList()
    ElMessage.success('邮箱配置已删除')
  } catch (error) {
    if (error instanceof Error && error.message !== 'cancel') {
      ElMessage.error(error.message)
    }
  }
}

async function assignAttachment(item: EmailAttachment): Promise<void> {
  if (!selectedId.value) return
  const jdId = assignJd[item.id]
  if (!jdId) {
    ElMessage.warning('请先选择 JD')
    return
  }
  try {
    await assignEmailAttachmentJD(selectedId.value, item.id, jdId)
    ElMessage.success('已提交评分')
    await loadAttachments()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '提交评分失败')
  }
}

function handleAttachmentSelection(rows: EmailAttachment[]): void {
  selectedAttachments.value = rows
}

function attachmentSelectable(row: EmailAttachment): boolean {
  return row.status !== 'scored'
}

function isRematching(id: string): boolean {
  return rematchingIds.value.has(id)
}

function setRematching(id: string, running: boolean): void {
  const next = new Set(rematchingIds.value)
  if (running) next.add(id)
  else next.delete(id)
  rematchingIds.value = next
}

async function rematchOne(item: EmailAttachment): Promise<void> {
  if (!selectedId.value || isRematching(item.id)) return
  setRematching(item.id, true)
  try {
    await rematchEmailAttachment(selectedId.value, item.id)
    ElMessage.success('已重新匹配')
    await loadAttachments()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '重新匹配失败')
  } finally {
    setRematching(item.id, false)
  }
}

async function rematchSelected(): Promise<void> {
  if (!selectedId.value || !selectedAttachments.value.length) {
    ElMessage.warning('请先勾选要重新匹配的附件')
    return
  }
  if (batchRematching.value) return
  if (selectedAttachments.value.length > 10) {
    ElMessage.warning('单次最多重新匹配 10 个附件')
    return
  }
  batchRematching.value = true
  try {
    await rematchEmailAttachments(
      selectedId.value,
      selectedAttachments.value.map((item) => item.id),
    )
    ElMessage.success(`已重新匹配 ${selectedAttachments.value.length} 个附件`)
    selectedAttachments.value = []
    await loadAttachments()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '批量重新匹配失败')
  } finally {
    batchRematching.value = false
  }
}

async function loadJdOptions(): Promise<void> {
  try {
    const data = await listJds({ page: 1, page_size: 100, status: 'published' })
    jdOptions.value = data.items
  } catch {
    jdOptions.value = []
  }
}

onMounted(async () => {
  await Promise.all([loadJdOptions(), loadList()])
})
</script>

<template>
  <section class="email-page">
    <header class="email-header">
      <div>
        <p class="email-header__eyebrow">招聘中心</p>
        <h1>招聘邮箱</h1>
        <p class="email-header__desc">
          配置招聘邮箱后自动抓取简历邮件，按主题匹配 JD 并调用 AI 完成简历评分。
        </p>
      </div>
      <el-button type="primary" :icon="Plus" @click="openCreate">新建邮箱配置</el-button>
    </header>

    <section class="email-toolbar">
      <el-input
        v-model="keyword"
        placeholder="搜索配置名称 / 邮箱"
        clearable
        :prefix-icon="Search"
        class="email-toolbar__search"
        @keyup.enter="search"
      />
      <el-button @click="search">查询</el-button>
      <span class="email-toolbar__count">共 {{ total }} 个邮箱配置</span>
    </section>

    <section class="email-body">
      <aside class="email-list" aria-label="邮箱配置列表">
        <div class="email-list__head">
          <span>全部配置</span>
          <span>{{ total }}</span>
        </div>
        <div v-loading="listLoading" class="email-list__items">
          <button
            v-for="item in items"
            :key="item.id"
            type="button"
            class="email-item"
            :class="{ 'is-active': item.id === selectedId }"
            @click="selectConfig(item.id)"
          >
            <div class="email-item__head">
              <h3>{{ item.name }}</h3>
              <el-tag size="small" :type="statusOf(item.status).type" effect="plain">
                {{ statusOf(item.status).label }}
              </el-tag>
            </div>
            <p class="email-item__mail">{{ item.email }}</p>
            <div class="email-item__footer">
              <el-tag size="small" :type="connectionOf(item.connection_status).type" effect="plain">
                {{ connectionOf(item.connection_status).label }}
              </el-tag>
              <span>{{ item.auto_fetch ? `每 ${item.fetch_interval} 分钟` : '手动抓取' }}</span>
            </div>
          </button>
          <el-empty v-if="!listLoading && !items.length" description="还没有邮箱配置" :image-size="70" />
        </div>
        <el-pagination
          v-if="total > pageSize"
          v-model:current-page="page"
          :page-size="pageSize"
          layout="prev, pager, next"
          :total="total"
          small
          class="email-list__pagination"
          @current-change="loadList"
        />
      </aside>

      <main v-loading="detailLoading" class="email-detail">
        <article v-if="selected" class="email-detail__card">
          <header class="email-detail__header">
            <div>
              <h2>{{ selected.name }}</h2>
              <div class="email-detail__tags">
                <el-tag size="small" effect="plain">{{ selected.email }}</el-tag>
                <el-tag size="small" :type="statusOf(selected.status).type" effect="plain">
                  {{ statusOf(selected.status).label }}
                </el-tag>
                <el-tag
                  size="small"
                  :type="connectionOf(selected.connection_status).type"
                  effect="plain"
                >
                  {{ connectionOf(selected.connection_status).label }}
                </el-tag>
                <el-tag size="small" type="info" effect="plain">
                  {{ selected.auto_fetch ? `每 ${selected.fetch_interval} 分钟自动抓取` : '手动抓取' }}
                </el-tag>
              </div>
              <p class="email-detail__meta">
                最近抓取：{{ formatDate(selected.last_fetch_at) }}
                <span v-if="selected.last_error"> · {{ selected.last_error }}</span>
              </p>
            </div>
            <div class="email-detail__actions">
              <el-button :icon="Refresh" :loading="actionLoading" @click="runFetch">立即抓取</el-button>
              <el-button :disabled="actionLoading" @click="runTest">测试连接</el-button>
              <el-button
                v-if="selected.smtp_server"
                :disabled="actionLoading"
                @click="sendTest"
              >
                发送测试邮件
              </el-button>
              <el-button @click="openEdit">编辑</el-button>
              <el-button :icon="Delete" link type="danger" @click="removeConfig">删除</el-button>
            </div>
          </header>

          <div class="email-summary">
            <div class="email-summary__item">
              <span>IMAP</span>
              <strong>{{ selected.imap_server }}:{{ selected.imap_port }}</strong>
              <small>{{ selected.imap_ssl ? 'SSL' : '非 SSL' }} · {{ selected.imap_folder }}</small>
            </div>
            <div class="email-summary__item">
              <span>SMTP</span>
              <strong v-if="selected.smtp_server">
                {{ selected.smtp_server }}:{{ selected.smtp_port }}
              </strong>
              <strong v-else>未配置</strong>
              <small>
                {{
                  selected.smtp_server
                    ? selected.smtp_ssl
                      ? '自动识别 SSL / STARTTLS'
                      : '不强制加密'
                    : '仅抓取'
                }}
              </small>
            </div>
            <div class="email-summary__item">
              <span>主题关键词</span>
              <strong>{{ selected.subject_keywords || '全部邮件' }}</strong>
              <small>首次抓取 {{ selected.initial_fetch_days }} 天</small>
            </div>
            <div class="email-summary__item">
              <span>授权码</span>
              <strong>{{ selected.has_password ? '已配置' : '未配置' }}</strong>
              <small>加密存储，不回显</small>
            </div>
          </div>

          <el-tabs v-model="activeTab" class="email-detail__tabs">
            <el-tab-pane label="抓取日志" name="logs">
              <el-table v-loading="logsLoading" :data="logs" row-key="id" size="small">
                <el-table-column label="时间" width="170">
                  <template #default="{ row }">{{ formatDate(row.created_at) }}</template>
                </el-table-column>
                <el-table-column label="触发" width="80">
                  <template #default="{ row }">
                    {{ row.trigger === 'auto' ? '自动' : '手动' }}
                  </template>
                </el-table-column>
                <el-table-column label="状态" width="100">
                  <template #default="{ row }">
                    <el-tag size="small" :type="logStatusOf(row.status).type" effect="plain">
                      {{ logStatusOf(row.status).label }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column prop="emails_found" label="发现邮件" width="90" />
                <el-table-column prop="resumes_extracted" label="提取简历" width="90" />
                <el-table-column prop="duplicates_skipped" label="跳过重复" width="90" />
                <el-table-column prop="unmatched_count" label="待分配" width="80" />
                <el-table-column prop="failed_count" label="失败" width="70" />
                <el-table-column prop="error_message" label="错误" min-width="160" show-overflow-tooltip />
                <template #empty>
                  <el-empty description="还没有抓取记录" :image-size="70" />
                </template>
              </el-table>
              <div v-if="logTotal > 20" class="email-detail__pager">
                <el-pagination
                  v-model:current-page="logPage"
                  :page-size="20"
                  layout="prev, pager, next"
                  :total="logTotal"
                  small
                  @current-change="loadLogs"
                />
              </div>
            </el-tab-pane>

            <el-tab-pane label="待分配 / 失败附件" name="attachments">
              <div class="email-attachment-filter">
                <el-select v-model="attachmentStatus" placeholder="全部状态" clearable style="width: 140px">
                  <el-option label="待分配" value="unmatched" />
                  <el-option label="失败" value="failed" />
                  <el-option label="已评分" value="scored" />
                </el-select>
                <el-button @click="loadAttachments">刷新</el-button>
                <el-button
                  type="primary"
                  plain
                  :loading="batchRematching"
                  :disabled="!selectedAttachments.length"
                  @click="rematchSelected"
                >
                  批量重新匹配（{{ selectedAttachments.length }}）
                </el-button>
              </div>
              <el-table
                v-loading="attachmentsLoading || batchRematching"
                element-loading-text="正在重新匹配…"
                :data="attachments"
                row-key="id"
                size="small"
                @selection-change="handleAttachmentSelection"
              >
                <el-table-column type="selection" width="40" :selectable="attachmentSelectable" />
                <el-table-column prop="filename" label="附件" min-width="150" show-overflow-tooltip />
                <el-table-column label="邮件主题" min-width="180" show-overflow-tooltip>
                  <template #default="{ row }">{{ row.message_subject || '—' }}</template>
                </el-table-column>
                <el-table-column label="发件人" width="170" show-overflow-tooltip>
                  <template #default="{ row }">{{ row.message_sender || '—' }}</template>
                </el-table-column>
                <el-table-column label="状态" width="90">
                  <template #default="{ row }">
                    <el-tag size="small" :type="attachmentStatusOf(row.status).type" effect="plain">
                      {{ attachmentStatusOf(row.status).label }}
                    </el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="JD" width="200">
                  <template #default="{ row }">
                    <el-select
                      v-if="row.status !== 'scored'"
                      v-model="assignJd[row.id]"
                      placeholder="选择 JD"
                      size="small"
                      filterable
                    >
                      <el-option
                        v-for="jd in jdOptions"
                        :key="jd.id"
                        :label="jd.title"
                        :value="jd.id"
                      />
                    </el-select>
                    <span v-else class="email-jd-title">
                      {{ row.job_description_title || '已评分' }}
                    </span>
                  </template>
                </el-table-column>
                <el-table-column label="重试" width="70">
                  <template #default="{ row }">{{ row.match_retry_count }}</template>
                </el-table-column>
                <el-table-column label="操作" width="180">
                  <template #default="{ row }">
                    <template v-if="row.status !== 'scored'">
                      <el-button
                        link
                        type="primary"
                        :loading="isRematching(row.id)"
                        :disabled="batchRematching"
                        @click="rematchOne(row as EmailAttachment)"
                      >
                        重新匹配
                      </el-button>
                      <el-button
                        link
                        type="primary"
                        :disabled="batchRematching || isRematching(row.id)"
                        @click="assignAttachment(row as EmailAttachment)"
                      >
                        指定 JD
                      </el-button>
                    </template>
                    <el-button v-else link type="primary" disabled>已完成</el-button>
                  </template>
                </el-table-column>
                <template #empty>
                  <el-empty description="没有待处理附件" :image-size="70" />
                </template>
              </el-table>
              <div v-if="attachmentTotal > 20" class="email-detail__pager">
                <el-pagination
                  v-model:current-page="attachmentPage"
                  :page-size="20"
                  layout="prev, pager, next"
                  :total="attachmentTotal"
                  small
                  @current-change="loadAttachments"
                />
              </div>
            </el-tab-pane>
          </el-tabs>
        </article>
        <el-empty v-else-if="!loading" description="从左侧选择邮箱配置，或新建一个" />
      </main>
    </section>

    <el-drawer
      v-model="drawerVisible"
      :title="drawerMode === 'create' ? '新建邮箱配置' : '编辑邮箱配置'"
      size="620px"
      destroy-on-close
    >
      <el-form label-position="top" class="email-form">
        <el-form-item label="配置名称" required>
          <el-input v-model="form.name" placeholder="例如：招聘邮箱-技术岗" />
        </el-form-item>
        <el-form-item label="邮箱地址" required>
          <el-input v-model="form.email" placeholder="hr@example.com" />
        </el-form-item>
        <el-form-item label="邮箱授权码 / 密码">
          <el-input
            v-model="form.password"
            type="password"
            show-password
            placeholder="留空表示不修改"
            @input="passwordTouched = true"
          />
        </el-form-item>
        <el-form-item label="主题关键词">
          <el-input v-model="form.subject_keywords" placeholder="简历,应聘,求职（逗号分隔）" />
        </el-form-item>

        <div class="email-form__section">IMAP 收信</div>
        <div class="email-form__grid">
          <el-form-item label="服务器" required>
            <el-input v-model="form.imap_server" placeholder="imap.example.com" />
          </el-form-item>
          <el-form-item label="端口">
            <el-input-number v-model="form.imap_port" :min="1" :max="65535" style="width: 100%" />
          </el-form-item>
          <el-form-item label="文件夹">
            <el-input v-model="form.imap_folder" placeholder="INBOX" />
          </el-form-item>
          <el-form-item label="SSL">
            <el-switch v-model="form.imap_ssl" />
          </el-form-item>
        </div>

        <div class="email-form__section">SMTP 发信（可选）</div>
        <div class="email-form__grid">
          <el-form-item label="服务器">
            <el-input v-model="form.smtp_server" placeholder="smtp.example.com" />
          </el-form-item>
          <el-form-item label="端口">
            <el-input-number v-model="form.smtp_port" :min="1" :max="65535" style="width: 100%" />
          </el-form-item>
          <el-form-item label="加密（SSL / STARTTLS）">
            <el-switch v-model="form.smtp_ssl" />
          </el-form-item>
        </div>

        <div class="email-form__section">抓取设置</div>
        <div class="email-form__grid">
          <el-form-item label="抓取间隔（分钟）">
            <el-input-number
              v-model="form.fetch_interval"
              :min="5"
              :max="1440"
              style="width: 100%"
            />
          </el-form-item>
          <el-form-item label="首次抓取天数">
            <el-input-number
              v-model="form.initial_fetch_days"
              :min="1"
              :max="365"
              style="width: 100%"
            />
          </el-form-item>
          <el-form-item label="自动抓取">
            <el-switch v-model="form.auto_fetch" />
          </el-form-item>
          <el-form-item label="状态">
            <el-select v-model="form.status" style="width: 100%">
              <el-option label="启用" value="active" />
              <el-option label="停用" value="disabled" />
            </el-select>
          </el-form-item>
        </div>
      </el-form>
      <template #footer>
        <el-button @click="drawerVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveConfig">保存</el-button>
      </template>
    </el-drawer>

    <el-dialog v-model="testVisible" title="连接测试结果" width="480px">
      <div v-if="testResult" class="email-test">
        <p :class="testResult.imap_ok ? 'is-ok' : 'is-fail'">
          IMAP：{{ testResult.imap_message }}
        </p>
        <p v-if="testResult.smtp_configured" :class="testResult.smtp_ok ? 'is-ok' : 'is-fail'">
          SMTP：{{ testResult.smtp_message }}
        </p>
        <p v-else class="is-muted">SMTP：未配置（仅支持抓取）</p>
      </div>
      <template #footer>
        <el-button type="primary" @click="testVisible = false">关闭</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.email-page {
  width: 100%;
  max-width: 1440px;
  margin: 0 auto;
}

.email-header {
  display: flex;
  gap: 20px;
  align-items: flex-start;
  justify-content: space-between;
  margin-bottom: 20px;
}

.email-header__eyebrow {
  margin-bottom: 6px;
  font-size: 11px;
  font-weight: 650;
  letter-spacing: 1.4px;
  color: #2563eb;
  text-transform: uppercase;
}

.email-header h1 {
  font-size: clamp(24px, 2.2vw, 30px);
  font-weight: 700;
  letter-spacing: -0.6px;
  color: #0f172a;
}

.email-header__desc {
  margin-top: 7px;
  font-size: 13px;
  color: #64748b;
}

.email-toolbar {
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

.email-toolbar__search {
  max-width: 360px;
}

.email-toolbar__count {
  margin-left: auto;
  font-size: 12px;
  color: #94a3b8;
}

.email-body {
  display: grid;
  grid-template-columns: minmax(280px, 360px) minmax(0, 1fr);
  gap: 18px;
  align-items: start;
}

.email-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: calc(100vh - 290px);
  overflow-y: auto;
}

.email-list__head {
  display: flex;
  justify-content: space-between;
  padding: 0 2px 2px;
  font-size: 12px;
  color: #94a3b8;
}

.email-list__items {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.email-item {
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

.email-item:hover {
  border-color: #bfdbfe;
  box-shadow: 0 8px 18px rgba(37, 99, 235, 0.07);
  transform: translateY(-1px);
}

.email-item.is-active {
  background: linear-gradient(180deg, #f8fbff 0%, #ffffff 100%);
  border-color: #2563eb;
  box-shadow: 0 10px 22px rgba(37, 99, 235, 0.12);
}

.email-item__head {
  display: flex;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
}

.email-item__head h3 {
  overflow: hidden;
  font-size: 14px;
  font-weight: 650;
  color: #0f172a;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.email-item__mail {
  margin-top: 5px;
  overflow: hidden;
  font-size: 12px;
  color: #64748b;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.email-item__footer {
  display: flex;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
  margin-top: 10px;
  font-size: 12px;
  color: #94a3b8;
}

.email-list__pagination {
  justify-content: center;
  padding: 4px 0;
}

.email-detail {
  min-width: 0;
}

.email-detail__card {
  padding: 18px 20px 20px;
  background: var(--app-surface);
  border: 1px solid var(--app-border);
  border-radius: var(--app-radius);
  box-shadow: var(--app-shadow);
}

.email-detail__header {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  align-items: flex-start;
  justify-content: space-between;
  padding-bottom: 14px;
  border-bottom: 1px solid #eef2f7;
}

.email-detail__header h2 {
  font-size: 20px;
  font-weight: 700;
  color: #0f172a;
}

.email-detail__tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}

.email-detail__meta {
  margin-top: 8px;
  font-size: 12px;
  color: #94a3b8;
}

.email-detail__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.email-summary {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-top: 16px;
}

.email-summary__item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px solid #eef2f7;
  border-radius: 12px;
}

.email-summary__item > span {
  font-size: 11px;
  color: #94a3b8;
}

.email-summary__item strong {
  overflow: hidden;
  font-size: 13px;
  font-weight: 650;
  color: #0f172a;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.email-summary__item small {
  font-size: 11px;
  color: #94a3b8;
}

.email-detail__tabs {
  margin-top: 14px;
}

.email-detail__tabs :deep(.el-tabs__header) {
  margin-bottom: 12px;
}

.email-detail__pager {
  display: flex;
  justify-content: flex-end;
  padding-top: 12px;
}

.email-attachment-filter {
  display: flex;
  gap: 10px;
  margin-bottom: 10px;
}

.email-jd-title {
  display: block;
  overflow: hidden;
  font-size: 12px;
  color: #0f172a;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.email-form__section {
  margin: 18px 0 10px;
  padding-bottom: 8px;
  font-size: 12px;
  font-weight: 650;
  color: #2563eb;
  border-bottom: 1px dashed #e5eaf2;
}

.email-form__grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0 14px;
}

.email-test p {
  margin-bottom: 10px;
  font-size: 13px;
  line-height: 1.7;
}

.email-test .is-ok {
  color: #16a34a;
}

.email-test .is-fail {
  color: #dc2626;
}

.email-test .is-muted {
  color: #94a3b8;
}

@media (max-width: 1100px) {
  .email-body {
    grid-template-columns: 1fr;
  }

  .email-list {
    max-height: 300px;
  }

  .email-summary {
    grid-template-columns: 1fr 1fr;
  }
}

@media (max-width: 720px) {
  .email-header {
    flex-direction: column;
  }

  .email-toolbar {
    flex-wrap: wrap;
  }

  .email-toolbar__count {
    margin-left: 0;
  }

  .email-summary,
  .email-form__grid {
    grid-template-columns: 1fr;
  }
}
</style>
