import type { LangCode, LangPref } from '../types'

export const LANG_STORAGE_KEY = 'aios_mail_lang_pref'

export const i18n: Record<LangCode, Record<string, string>> = {
  zh: {
    brandSub: '桌面邮箱',
    inbox: '收件箱',
    important: '重要',
    security: '安全与验证码',
    drafts: '草稿箱',
    folded: '已折叠通知',
    junk: '垃圾邮件',
    syncBtn: '同步',
    syncingBtn: '同步中…',
    classifyAction: '归类',
    classifyTitle: '归类此邮件',
    alwaysApplyRule: '以后来自此发件人都按此方式归类',
    accounts: '邮箱账号',
    addAcc: '+ 添加邮箱…',
    settings: '设置',
    settingsTitle: '设置',
    searchHint: '搜索邮件、发件人或筛选导出…',
    mcpConnected: '外部助手',
    secToday: '今天',
    aiTitle: '邮件助手',
    aiSub: '搜索 · 筛选导出 · 起草回复',
    aiPlaceholder: '搜邮件、筛简历或起草回复…',
    aiSend: '发送',
    tabLlm: '智能模型',
    tabAccounts: '邮箱账号',
    tabProfile: '身份与背景',
    tabKb: '业务知识库',
    tabMcp: '外部助手接入',
    tabPrefs: '提醒与隐私',
    themeToggleTitle: '切换深色 / 浅色',
    ackBtn: '已知晓',
    starAction: '重要',
    markRead: '标为已读',
    draftReply: '起草回复',
    summaryTitle: '内容要点',
    translatedLabel: '译文',
    originalLabel: '原文 · EN',
    cmdPlaceholder: '输入命令或搜索邮件…',
    emptyList: '当前分类暂无邮件',
  },
  en: {
    brandSub: 'Desktop Mail',
    inbox: 'Inbox',
    important: 'Important',
    security: 'Security & OTP',
    drafts: 'Drafts',
    folded: 'Folded Alerts',
    junk: 'Spam & Junk',
    syncBtn: 'Sync',
    syncingBtn: 'Syncing…',
    classifyAction: 'Classify',
    classifyTitle: 'Classify this message',
    alwaysApplyRule: 'Always apply this rule for future emails from this sender',
    accounts: 'Accounts',
    addAcc: '+ Add account…',
    settings: 'Settings',
    settingsTitle: 'Settings',
    searchHint: 'Search mail, sender, or export…',
    mcpConnected: 'Assistants',
    secToday: 'Today',
    aiTitle: 'Assistant',
    aiSub: 'Search · Export · Draft replies',
    aiPlaceholder: 'Search mail, filter, or draft a reply…',
    aiSend: 'Send',
    tabLlm: 'AI Model',
    tabAccounts: 'Accounts',
    tabProfile: 'Profile',
    tabKb: 'Knowledge Base',
    tabMcp: 'Assistants',
    tabPrefs: 'Alerts & Privacy',
    themeToggleTitle: 'Toggle dark / light theme',
    ackBtn: 'Dismiss',
    starAction: 'Important',
    markRead: 'Mark read',
    draftReply: 'Draft reply',
    summaryTitle: 'Key points',
    translatedLabel: 'Translation',
    originalLabel: 'Original · EN',
    cmdPlaceholder: 'Type a command or search mail…',
    emptyList: 'No messages in this view',
  },
}

export function detectSystemLang(): LangCode {
  const sys = (navigator.languages && navigator.languages[0]) || navigator.language || 'en'
  return sys.toLowerCase().startsWith('zh') ? 'zh' : 'en'
}

export function loadLangPref(): LangPref {
  try {
    const saved = localStorage.getItem(LANG_STORAGE_KEY)
    if (saved === 'auto' || saved === 'zh' || saved === 'en') return saved
  } catch {
    // ignore storage errors
  }
  return 'auto'
}

export function resolveLang(pref: LangPref): LangCode {
  return pref === 'auto' ? detectSystemLang() : pref
}
