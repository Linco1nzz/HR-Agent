import { http } from '@/api/http'
import { streamGeneration, type StreamOptions } from '@/api/stream'
import type {
  ExamConfigPreview,
  ExamCreatePayload,
  ExamDetail,
  ExamGeneratePayload,
  ExamGenerateResult,
  ExamListResponse,
  ExamPublicDetail,
  ExamQuestionConfigInput,
  ExamResultListItem,
  ExamShareResponse,
  ExamSubmitPayload,
  ExamSubmitResult,
  ExamUpdatePayload,
} from '@/api/types'

export interface ExamListParams {
  page?: number
  page_size?: number
  keyword?: string
  difficulty?: string
}

export async function listExams(params: ExamListParams = {}): Promise<ExamListResponse> {
  const { data } = await http.get<ExamListResponse>('/exams', {
    params: {
      page: params.page ?? 1,
      page_size: params.page_size ?? 10,
      ...(params.keyword ? { keyword: params.keyword } : {}),
      ...(params.difficulty ? { difficulty: params.difficulty } : {}),
    },
  })
  return data
}

export async function getExam(id: string): Promise<ExamDetail> {
  const { data } = await http.get<ExamDetail>(`/exams/${id}`)
  return data
}

/** 创建人查看试卷的公开作答记录。 */
export async function listExamResults(id: string): Promise<ExamResultListItem[]> {
  const { data } = await http.get<ExamResultListItem[]>(`/exams/${id}/results`)
  return data
}

/** 创建人查看某次作答详情。 */
export async function getExamResult(
  examId: string,
  resultId: string,
): Promise<ExamSubmitResult> {
  const { data } = await http.get<ExamSubmitResult>(`/exams/${examId}/results/${resultId}`)
  return data
}

export async function getSharedExam(token: string): Promise<ExamPublicDetail> {
  const { data } = await http.get<ExamPublicDetail>(`/exams/shared/${token}`)
  return data
}

/** 公开提交试卷作答，返回后端判分结果。 */
export async function submitSharedExam(
  token: string,
  payload: ExamSubmitPayload,
): Promise<ExamSubmitResult> {
  const { data } = await http.post<ExamSubmitResult>(`/exams/shared/${token}/submit`, payload)
  return data
}

export async function createExam(payload: ExamCreatePayload): Promise<ExamDetail> {
  const { data } = await http.post<ExamDetail>('/exams', payload)
  return data
}

export async function updateExam(id: string, payload: ExamUpdatePayload): Promise<ExamDetail> {
  const { data } = await http.patch<ExamDetail>(`/exams/${id}`, payload)
  return data
}

export async function deleteExam(id: string): Promise<void> {
  await http.delete(`/exams/${id}`)
}

export async function shareExam(id: string): Promise<ExamShareResponse> {
  const { data } = await http.post<ExamShareResponse>(`/exams/${id}/share`)
  return data
}

export async function unshareExam(id: string): Promise<void> {
  await http.delete(`/exams/${id}/share`)
}

export function streamGenerateExam(
  payload: ExamGeneratePayload,
  options: StreamOptions = {},
): Promise<ExamGenerateResult> {
  return streamGeneration<ExamGenerateResult>('/exams/generate/stream', payload, {
    ...options,
    fallbackError: '试卷生成失败',
  })
}

/** 后端计算分值分配预览（整数、合计精确等于总分）。 */
export async function previewExamConfig(
  totalScore: number,
  questionConfig: ExamQuestionConfigInput[],
): Promise<ExamConfigPreview> {
  const { data } = await http.post<ExamConfigPreview>('/exams/config/preview', {
    total_score: totalScore,
    question_config: questionConfig,
  })
  return data
}
