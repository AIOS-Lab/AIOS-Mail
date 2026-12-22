import { invoke } from '@tauri-apps/api/core'

export interface CoreEnvelope<T> {
  ok: boolean
  data?: T
  error?: {
    code?: string
    message?: string
    status?: number
  } | string
}

export class CoreError extends Error {
  readonly code: string
  readonly status?: number

  constructor(code: string, message?: string, status?: number) {
    super(message || code)
    this.name = 'CoreError'
    this.code = code
    this.status = status
  }
}

export interface CoreAccount {
  account_id: string
  email: string
  provider_id: string
  display_name: string | null
  status: string
  last_error_code?: string | null
  last_sync_at?: number | null
  unread_count?: number
  auth_mode?: string | null
  created_at?: number
  updated_at?: number
}

export interface CoreMessageSummary {
  message_id: string
  account_id: string
  sender_name: string | null
  sender_address: string | null
  recipients_json: string | null
  subject: string | null
  received_at: number | null
  snippet: string | null
  is_read: boolean
  is_important: boolean
  category: string | null
  translated_subject?: string | null
  translated_body?: string | null
  summary?: string | null
  attachment_count?: number
}

export interface CoreAttachment {
  attachment_id: string
  remote_index?: number
  filename: string
  content_type: string | null
  size_bytes: number | null
  content_hash?: string | null
  extraction_status?: string | null
}

export interface CoreMessageDetail {
  message_id: string
  headers: {
    sender_name: string | null
    sender_address: string | null
    recipients_json: string | null
    subject: string | null
    received_at: number | null
    rfc_message_id: string | null
  }
  body_text: string
  translated_subject?: string | null
  translated_body?: string | null
  summary?: string | null
  is_read: boolean
  is_important: boolean
  attachments: CoreAttachment[]
}

export interface CoreDraft {
  draft_id: string
  account_id: string | null
  reply_to_message_id?: string | null
  to: string[]
  cc: string[]
  bcc: string[]
  subject: string
  body_text?: string
  status: string
  request_id: string | null
  created_at: number
  updated_at: number
  attachments: CoreAttachment[]
}

export interface CoreProviderDetectResult {
  provider?: {
    id?: string
    name?: string
    display_name?: string
    imap?: { host?: string; port?: number; ssl?: boolean }
    smtp?: { host?: string; port?: number; ssl?: boolean }
    auth_guide_url?: string | null
    guide_url?: string | null
    help_url?: string | null
    [key: string]: unknown
  } | null
  [key: string]: unknown
}

export interface CoreAiConfig {
  base_url?: string
  model?: string
  has_api_key?: boolean
  api_key_saved?: boolean
  auto_translate?: boolean
  auto_summary?: boolean
  auto_risk_alert?: boolean
  [key: string]: unknown
}

export interface CoreTranslateResult {
  message_id?: string
  translated_subject?: string | null
  translated_body?: string | null
  summary?: string | null
  [key: string]: unknown
}

export interface CoreTaskStatus {
  attempt_id?: string
  draft_id?: string
  request_id: string
  status: string
  error_code?: string | null
  started_at?: number | null
  finished_at?: number | null
}

export interface CoreMcpTarget {
  id: string
  name?: string
  config_path?: string
  [key: string]: unknown
}

export interface CoreMcpInstallResult {
  target: string
  config_path?: string
  backup_path?: string | null
  status?: string
  [key: string]: unknown
}

export interface CoreCredentialBackend {
  backend: string
  persistent?: boolean
  session_only?: boolean
  [key: string]: unknown
}

export interface CoreScreeningRow {
  message_id?: string
  sender?: string
  subject?: string
  matched_keywords?: string[]
  needs_review?: boolean
  evidence?: string
  [key: string]: unknown
}

export interface CoreScreeningResult {
  rows: CoreScreeningRow[]
  total?: number
  [key: string]: unknown
}

export interface CoreScheduleJob {
  job_id: string
  draft_id: string
  send_at_utc: number
  timezone?: string
  status: string
  [key: string]: unknown
}

export interface CoreBulkBatch {
  batch_id: string
  title?: string
  status: string
  rate_limit_per_min?: number
  items?: Record<string, unknown>[]
  [key: string]: unknown
}

export interface CoreKnowledgeDoc {
  doc_id: string
  title: string
  chunk_count?: number
  created_at?: number
  updated_at?: number
  [key: string]: unknown
}

export interface CoreKnowledgeHit {
  doc_id: string
  title?: string
  snippet?: string
  content?: string
  score?: number
  [key: string]: unknown
}

export interface CorePlaybook {
  playbook_id: string
  title?: string
  description?: string
  [key: string]: unknown
}

const WEB_TOKEN_STORAGE_KEY = 'aios_mail_web_token'

export function isTauriRuntime(): boolean {
  return typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window
}

export function getWebToken(): string | null {
  if (typeof window === 'undefined') return null
  try {
    const hash = window.location.hash
    if (hash) {
      const raw = hash.startsWith('#') ? hash.slice(1) : hash
      const params = new URLSearchParams(raw)
      const token = params.get('token')?.trim()
      if (token) {
        sessionStorage.setItem(WEB_TOKEN_STORAGE_KEY, token)
        window.history.replaceState(
          null,
          '',
          window.location.pathname + window.location.search,
        )
        return token
      }
    }
    const saved = sessionStorage.getItem(WEB_TOKEN_STORAGE_KEY)?.trim()
    return saved || null
  } catch {
    return null
  }
}

export function isWebAuthRuntime(): boolean {
  return !isTauriRuntime() && Boolean(getWebToken())
}

export function isRealBackendRuntime(): boolean {
  return isTauriRuntime() || isWebAuthRuntime()
}

function unwrapEnvelope<T>(res: CoreEnvelope<T> | null | undefined): T {
  if (!res || !res.ok) {
    if (typeof res?.error === 'string') {
      throw new CoreError(res.error)
    }
    const code = res?.error?.code || 'core_error'
    const message = res?.error?.message || code
    throw new CoreError(code, message, res?.error?.status)
  }
  return res.data as T
}

export async function coreCall<T>(
  op: string,
  args: Record<string, unknown> = {},
): Promise<T> {
  if (isTauriRuntime()) {
    const res = await invoke<CoreEnvelope<T>>('core_call', { op, args })
    return unwrapEnvelope(res)
  }
  const token = getWebToken()
  if (token) {
    const resp = await fetch('/api/core', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({ op, args: args ?? {} }),
    })
    if (resp.status === 401) {
      try {
        sessionStorage.removeItem(WEB_TOKEN_STORAGE_KEY)
      } catch {
        // ignore storage errors
      }
      throw new CoreError('unauthorized', 'unauthorized', 401)
    }
    const res = (await resp.json()) as CoreEnvelope<T>
    return unwrapEnvelope(res)
  }
  throw new CoreError('no_backend', 'Backend runtime not available')
}

export const coreClient = {
  ping: () => coreCall<{ status: string }>('core.ping'),

  status: (accountId?: string) =>
    coreCall<{ accounts: CoreAccount[] }>(
      'mail.status',
      accountId ? { account_id: accountId } : {},
    ),

  syncMail: (args?: { account_id?: string; limit?: number }) =>
    coreCall<Record<string, unknown>>('mail.sync', args ?? {}),

  listMessages: (args?: {
    account_id?: string
    sender?: string
    subject?: string
    unread?: boolean
    limit?: number
    offset?: number
  }) => coreCall<{ messages: CoreMessageSummary[] }>('mail.list', args ?? {}),

  readMessage: (messageId: string) =>
    coreCall<CoreMessageDetail>('mail.read', { message_id: messageId }),

  markRead: (messageId: string, read = true) =>
    coreCall<{ message_id: string; is_read: boolean }>('mail.mark_read', {
      message_id: messageId,
      read,
    }),

  setImportant: (messageId: string, important = true) =>
    coreCall<{ message_id: string; is_important: boolean }>('mail.set_important', {
      message_id: messageId,
      important,
    }),

  classifyMail: (args: {
    message_id: string
    category: 'inbox' | 'security' | 'folded' | 'junk'
    always_apply?: boolean
  }) => coreCall<Record<string, unknown>>('mail.classify', args),

  getSettings: (keys?: string[]) =>
    coreCall<{ settings: Record<string, unknown> }>(
      'settings.get',
      keys ? { keys } : {},
    ),

  setSettings: (values: Record<string, unknown>) =>
    coreCall<{ settings: Record<string, unknown> }>('settings.set', { values }),

  upsertAccount: (args: {
    email: string
    provider_id?: string
    display_name?: string
    account_id?: string
  }) => coreCall<{ account: CoreAccount }>('accounts.upsert', args),

  deleteAccount: (accountId: string) =>
    coreCall<{ deleted: boolean; account_id: string }>('accounts.delete', {
      account_id: accountId,
    }),

  detectProvider: (email: string) =>
    coreCall<CoreProviderDetectResult>('provider.detect', { email }),

  createDraft: (args: {
    to: string[]
    subject: string
    body: string
    account_id?: string
    reply_to_message_id?: string
    request_id?: string
    attachments?: string[]
  }) => coreCall<CoreDraft>('mail.draft.create', args),

  listDrafts: (args?: { account_id?: string; limit?: number; offset?: number }) =>
    coreCall<{ drafts: CoreDraft[] }>('mail.draft.list', args ?? {}),

  sendDraft: (args: { draft_id: string; confirmed: boolean; request_id: string }) =>
    coreCall<Record<string, unknown>>('mail.send_draft', args),

  taskStatus: (requestId: string) =>
    coreCall<CoreTaskStatus>('mail.task_status', { request_id: requestId }),

  mcpTargets: () =>
    coreCall<{ targets: CoreMcpTarget[] }>('mcp.targets', {}),

  mcpInstall: (args: { target: string; config_path?: string; args?: string[] }) =>
    coreCall<CoreMcpInstallResult>('mcp.install', args),

  credentialsBackend: (args?: { session_only?: boolean }) =>
    coreCall<CoreCredentialBackend>('credentials.backend', args ?? {}),

  screeningRun: (args: { keywords: string[]; account_id?: string; limit?: number }) =>
    coreCall<CoreScreeningResult>('screening.run', args),

  screeningExport: (args: { rows: unknown[]; output_path: string; fmt: 'xlsx' | 'csv' | 'md' }) =>
    coreCall<{ output_path?: string; format?: string; [key: string]: unknown }>('screening.export', args),

  scheduleList: (args?: { status?: string }) =>
    coreCall<{ jobs: CoreScheduleJob[] }>('schedule.list', args ?? {}),

  scheduleCreate: (args: { draft_id: string; send_at_utc: number; timezone?: string }) =>
    coreCall<{ job?: CoreScheduleJob; job_id?: string; [key: string]: unknown }>('schedule.create', args),

  scheduleCancel: (jobId: string) =>
    coreCall<{ job_id: string; status?: string; [key: string]: unknown }>('schedule.cancel', { job_id: jobId }),

  bulkList: () =>
    coreCall<{ batches: CoreBulkBatch[] }>('bulk.list', {}),

  bulkApprove: (args: { batch_id: string; inspected_by?: string }) =>
    coreCall<{ batch_id: string; status?: string; [key: string]: unknown }>('bulk.approve', args),

  knowledgeList: () =>
    coreCall<{ documents: CoreKnowledgeDoc[] }>('knowledge.list', {}),

  knowledgeImport: (args: { path_or_text: string; title?: string }) =>
    coreCall<{ doc_id?: string; document?: CoreKnowledgeDoc; [key: string]: unknown }>('knowledge.import', args),

  knowledgeSearch: (args: { query: string; limit?: number }) =>
    coreCall<{ hits?: CoreKnowledgeHit[]; results?: CoreKnowledgeHit[]; [key: string]: unknown }>('knowledge.search', args),

  knowledgeDelete: (docId: string) =>
    coreCall<{ deleted?: boolean; doc_id?: string; [key: string]: unknown }>('knowledge.delete', { doc_id: docId }),

  playbookList: () =>
    coreCall<{ playbooks: CorePlaybook[] }>('playbook.list', {}),

  connectAccount: (args: {
    email: string
    display_name?: string
    password: string
    save_credential?: boolean
    provider_id?: string
  }) => coreCall<{ account: CoreAccount; status?: string; [key: string]: unknown }>('accounts.connect', args),

  testAccount: (accountId: string) =>
    coreCall<{ ok?: boolean; status?: string; message?: string; [key: string]: unknown }>('accounts.test', {
      account_id: accountId,
    }),

  getAiConfig: () =>
    coreCall<CoreAiConfig>('ai.config.get', {}),

  setAiConfig: (args: {
    base_url?: string
    model?: string
    api_key?: string
    auto_translate?: boolean
    auto_summary?: boolean
    auto_risk_alert?: boolean
  }) => coreCall<CoreAiConfig>('ai.config.set', args),

  testAiConnection: (args?: {
    base_url?: string
    model?: string
    api_key?: string
  }) => coreCall<{ ok?: boolean; latency_ms?: number; message?: string; [key: string]: unknown }>('ai.test', args ?? {}),

  translateMail: (messageId: string) =>
    coreCall<CoreTranslateResult>('mail.translate', { message_id: messageId }),

  pickSavePath: (defaultFilename: string) =>
    invoke<string | null>('pick_save_path', { defaultFilename }),

  pickOpenFiles: () =>
    invoke<string[]>('pick_open_files'),

  downloadAttachment: (args: { message_id: string; remote_index: number; save_path?: string }) =>
    coreCall<{ saved_path?: string; path?: string; filename?: string; [key: string]: unknown }>(
      'mail.download_attachment',
      args,
    ),

  assistantChat: (args: {
    text: string
    message_id?: string
    history?: Array<{ role: 'user' | 'assistant'; text: string }>
  }) =>
    coreCall<{
      reply?: string
      suggestions?: string[]
      draft_suggestion?: {
        to?: string[] | string
        subject?: string
        body?: string
      } | null
      [key: string]: unknown
    }>('assistant.chat', args),
}
