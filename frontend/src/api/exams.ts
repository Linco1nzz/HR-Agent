import { http } from '@/api/http'
import { streamGeneration, type StreamOptions } from '@/api/stream'
import type {
  ExamCreatePayload,
  ExamDetail,
  ExamGeneratePayload,
  ExamGenerateResult,
  ExamListResponse,
  ExamShareResponse,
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

export async function getSharedExam(token: string): Promise<ExamDetail> {
  const { data } = await http.get<ExamDetail>(`/exams/shared/${token}`)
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
