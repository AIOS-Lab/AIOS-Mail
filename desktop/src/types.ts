export type MailFolder = 'inbox' | 'starred' | 'security' | 'drafts' | 'folded' | 'junk'

export type SettingsTab = 'llm' | 'accounts' | 'profile' | 'kb' | 'mcp' | 'prefs'

export type LangCode = 'zh' | 'en'
export type LangPref = 'auto' | LangCode
export type ThemeMode = 'dark' | 'light'

export interface MailAttachment {
  attachment_id: string
  remote_index?: number
  filename: string
  content_type?: string | null
  size_bytes?: number | null
}

export interface MailMessage {
  id: string
  sender: string
  senderAddress?: string
  initials: string
  account: string
  subject: string
  translatedSubject?: string
  preview: string
  translatedBody: string
  originalBody?: string
  summary: string
  attachments?: MailAttachment[]
  attachmentCount?: number
  time: string
  date: string
  folder: MailFolder
  unread: boolean
  starred: boolean
  labels: string[]
  labelVariant?: 'amber' | 'neutral' | 'blue'
  accent: string
  dot: 'blue' | 'rose' | 'amber' | 'emerald'
  riskAlert?: string
}

export interface AssistantMessage {
  id: string
  text: string
  role: 'assistant' | 'user'
}

export interface AssistantCard {
  title: string
  detail: string
  action: string
  kind: 'summary' | 'reply' | 'task'
}

export interface AccountItem {
  id: string
  name: string
  dot: 'blue' | 'rose' | 'emerald'
  count: number
}
