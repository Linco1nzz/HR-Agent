import { http } from '@/api/http'
import type {
  EmailAttachmentListResponse,
  EmailConfig,
  EmailConfigListResponse,
  EmailConfigPayload,
  EmailConnectionTestResponse,
  EmailFetchLog,
  EmailFetchLogListResponse,
} from '@/api/types'

export interface EmailConfigListParams {
  page?: number
  page_size?: number
  keyword?: string
}

export async function listEmailConfigs(
  params: EmailConfigListParams = {},
): Promise<EmailConfigListResponse> {
  const { data } = await http.get<EmailConfigListResponse>('/email-configs', {
    params: {
      page: params.page ?? 1,
      page_size: params.page_size ?? 20,
      ...(params.keyword ? { keyword: params.keyword } : {}),
    },
  })
  return data
}

export async function getEmailConfig(id: string): Promise<EmailConfig> {
  const { data } = await http.get<EmailConfig>(`/email-configs/${id}`)
  return data
}

export async function createEmailConfig(payload: EmailConfigPayload): Promise<EmailConfig> {
  const { data } = await http.post<EmailConfig>('/email-configs', payload)
  return data
}

export async function updateEmailConfig(
  id: string,
  payload: Partial<EmailConfigPayload>,
): Promise<EmailConfig> {
  const { data } = await http.patch<EmailConfig>(`/email-configs/${id}`, payload)
  return data
}

export async function deleteEmailConfig(id: string): Promise<void> {
  await http.delete(`/email-configs/${id}`)
}

export async function testEmailConfig(id: string): Promise<EmailConnectionTestResponse> {
  const { data } = await http.post<EmailConnectionTestResponse>(`/email-configs/${id}/test`)
  return data
}

export async function fetchEmailConfig(id: string): Promise<EmailFetchLog> {
  const { data } = await http.post<{ log: EmailFetchLog }>(`/email-configs/${id}/fetch`)
  return data.log
}

export async function listEmailFetchLogs(
  id: string,
  page = 1,
  pageSize = 20,
): Promise<EmailFetchLogListResponse> {
  const { data } = await http.get<EmailFetchLogListResponse>(`/email-configs/${id}/logs`, {
    params: { page, page_size: pageSize },
  })
  return data
}

export async function listEmailAttachments(
  id: string,
  status = '',
  page = 1,
  pageSize = 20,
): Promise<EmailAttachmentListResponse> {
  const { data } = await http.get<EmailAttachmentListResponse>(
    `/email-configs/${id}/attachments`,
    {
      params: {
        page,
        page_size: pageSize,
        ...(status ? { status } : {}),
      },
    },
  )
  return data
}

export async function assignEmailAttachmentJD(
  configId: string,
  attachmentId: string,
  jobDescriptionId: string,
): Promise<void> {
  await http.post(`/email-configs/${configId}/attachments/${attachmentId}/assign-jd`, {
    job_description_id: jobDescriptionId,
  })
}

export async function rematchEmailAttachment(
  configId: string,
  attachmentId: string,
): Promise<void> {
  await http.post(`/email-configs/${configId}/attachments/${attachmentId}/rematch`)
}

export async function rematchEmailAttachments(
  configId: string,
  attachmentIds: string[],
): Promise<void> {
  await http.post(`/email-configs/${configId}/attachments/rematch`, {
    attachment_ids: attachmentIds,
  })
}

export async function sendTestEmail(id: string, recipient?: string): Promise<void> {
  await http.post(`/email-configs/${id}/send-test`, { recipient: recipient || null })
}
