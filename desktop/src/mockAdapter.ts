import type { AccountItem, AssistantCard, AssistantMessage, MailFolder, MailMessage } from './types'

export const mockAccounts: AccountItem[] = []

export const mockMessages: MailMessage[] = []

export const assistantMessages: AssistantMessage[] = [
  {
    id: 'a-1',
    role: 'assistant',
    text: '你好，我可以帮你查找邮件、归纳重点、导出表格或起草回复；对外发送前都会先存为草稿等你确认。',
  },
]

export const assistantCards: AssistantCard[] = []

export const suggestions: string[][] = [
  ['如何添加我的邮箱账号？', '如何配置本地或远程 AI 模型？', '帮我介绍 AIOS-Mail 的隐私保护机制'],
]

export function filterMessages(folder: MailFolder, query: string, messages = mockMessages, account?: string | null) {
  const normalized = query.trim().toLowerCase()
  return messages.filter((message) => {
    const inAccount = !account || message.account === account
    const inFolder = account
      ? true
      : folder === 'starred'
        ? message.starred
        : folder === 'inbox'
          ? message.folder !== 'junk'
          : message.folder === folder
    const text = `${message.sender} ${message.subject} ${message.translatedSubject ?? ''} ${message.preview}`.toLowerCase()
    return inAccount && inFolder && (!normalized || text.includes(normalized))
  })
}
