import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { listen } from '@tauri-apps/api/event'
import { AssistantPanel } from './components/AssistantPanel'
import {
  AlertTriangleIcon,
  ArchiveIcon,
  EditIcon,
  FileIcon,
  InboxIcon,
  MoreIcon,
  PaperclipIcon,
  RefreshIcon,
  SearchIcon,
  SettingsIcon,
  ShieldIcon,
  StarIcon,
  TagIcon,
  ThemeIcon,
  TrashIcon,
  WingIcon,
} from './components/Icons'
import { ClassifyModal, CommandPalette, RowMenu, ScreeningModal, Toast } from './components/Overlays'
import type { ClassifyCategory, DraftConfirmData } from './components/Overlays'
import { SettingsModal } from './components/SettingsModal'
import {
  coreClient,
  CoreError,
  isRealBackendRuntime,
  isTauriRuntime,
} from './coreClient'
import type { CoreAccount, CoreDraft, CoreMessageSummary } from './coreClient'
import { i18n, LANG_STORAGE_KEY, loadLangPref, resolveLang } from './i18n'
import {
  assistantMessages as initialAssistantMessages,
  filterMessages,
  mockAccounts,
  mockMessages,
  suggestions as mailSuggestions,
} from './mockAdapter'
import type { AccountItem, AssistantMessage, LangPref, MailFolder, MailMessage, SettingsTab, ThemeMode } from './types'

const STORAGE_PREFIX = 'aios_mail_'
const ACCOUNT_DOTS: AccountItem['dot'][] = ['blue', 'rose', 'emerald']
const TAURI_WELCOME_MESSAGES: AssistantMessage[] = [
  {
    id: 'welcome',
    role: 'assistant',
    text: '你好，我可以结合当前邮件与收件箱帮你总结重点、查找邮件或起草回复。',
  },
]
const TAURI_DEFAULT_PILLS = ['总结这封邮件的重点', '帮我起草一封回复', '查找最近的重要邮件']

function formatTimestamp(ts: number | null): { time: string; date: string } {
  if (!ts) return { time: '', date: '' }
  const d = new Date(ts > 1e12 ? ts : ts * 1000)
  if (Number.isNaN(d.getTime())) return { time: '', date: '' }
  const hh = String(d.getHours()).padStart(2, '0')
  const mm = String(d.getMinutes()).padStart(2, '0')
  return {
    time: `${hh}:${mm}`,
    date: d.toLocaleString(),
  }
}

function formatCategoryLabel(cat: string): string {
  const lower = cat.toLowerCase()
  if (lower === 'security') return '安全提醒'
  if (lower === 'folded') return '已折叠'
  if (lower === 'junk') return '垃圾邮件'
  if (lower === 'inbox') return '收件箱'
  if (lower === 'drafts') return '草稿'
  return cat
}

function formatFileSize(bytes?: number | null): string {
  if (bytes == null || Number.isNaN(bytes)) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function getFileName(path: string): string {
  const parts = path.split(/[\\/]/)
  return parts[parts.length - 1] || path
}

interface ManifestGuideLink {
  label: string
  url: string
}

interface ManifestAnnouncement {
  text: string
  url?: string
  link_label?: string
}

function mapCoreMessage(m: CoreMessageSummary): MailMessage {
  const sender = m.sender_name?.trim() || m.sender_address?.trim() || '未知发件人'
  const initials = sender.slice(0, 2).toUpperCase()
  const { time, date } = formatTimestamp(m.received_at)
  const cat = (m.category || '').toLowerCase()
  const folder: MailFolder =
    cat === 'security'
      ? 'security'
      : cat === 'drafts'
        ? 'drafts'
        : cat === 'folded'
          ? 'folded'
          : cat === 'junk'
            ? 'junk'
            : 'inbox'
  const labels =
    cat && cat !== 'inbox' && cat !== 'drafts' ? [formatCategoryLabel(cat)] : []
  return {
    id: m.message_id,
    sender,
    senderAddress: m.sender_address?.trim() || undefined,
    initials,
    account: m.account_id,
    subject: m.subject?.trim() || '(无主题)',
    translatedSubject: m.translated_subject?.trim() || undefined,
    preview: m.snippet || '',
    translatedBody: m.translated_body?.trim() || '',
    originalBody: '',
    summary: m.summary?.trim() || '',
    attachmentCount: m.attachment_count,
    time,
    date,
    folder,
    unread: !m.is_read,
    starred: m.is_important,
    labels,
    labelVariant: 'neutral',
    accent: 'blue',
    dot: m.is_important ? 'amber' : 'blue',
  }
}

function mapCoreAccount(a: CoreAccount, idx: number): AccountItem {
  return {
    id: a.account_id,
    name: a.display_name || a.email,
    dot: ACCOUNT_DOTS[idx % ACCOUNT_DOTS.length],
    count: a.unread_count ?? 0,
  }
}

function makeRequestId(): string {
  return `req_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`
}

function loadWidth(key: string, fallback: number, min: number, max: number) {
  try {
    const saved = parseInt(localStorage.getItem(STORAGE_PREFIX + key) || '', 10)
    if (!Number.isNaN(saved)) return Math.min(max, Math.max(min, saved))
  } catch {
    // ignore storage errors
  }
  return fallback
}

function saveWidth(key: string, value: number) {
  try {
    localStorage.setItem(STORAGE_PREFIX + key, String(value))
  } catch {
    // ignore storage errors
  }
}

export default function App() {
  const tauriMode = isRealBackendRuntime()
  const [theme, setTheme] = useState<ThemeMode>('dark')
  const [langPref, setLangPref] = useState<LangPref>(() => loadLangPref())
  const lang = resolveLang(langPref)
  const t = i18n[lang]

  const [messages, setMessages] = useState<MailMessage[]>(() => (tauriMode ? [] : mockMessages))
  const [drafts, setDrafts] = useState<CoreDraft[]>([])
  const [coreAccounts, setCoreAccounts] = useState<CoreAccount[]>([])
  const [syncing, setSyncing] = useState(false)
  const syncingRef = useRef(false)
  const [muted, setMuted] = useState(() => {
    try {
      return localStorage.getItem(STORAGE_PREFIX + 'muted') === '1'
    } catch {
      return false
    }
  })
  const [telemetryEnabled, setTelemetryEnabled] = useState(() => {
    try {
      const saved = localStorage.getItem(STORAGE_PREFIX + 'telemetry_enabled')
      if (saved === '0' || saved === 'false') return false
    } catch {
      // ignore storage errors
    }
    return true
  })
  const [activeFolder, setActiveFolder] = useState<MailFolder>('inbox')
  const [activeAccount, setActiveAccount] = useState<string | null>(null)
  const [selectedId, setSelectedId] = useState<string>(() => (tauriMode ? '' : (mockMessages[0]?.id ?? '')))
  const [dismissedAlerts, setDismissedAlerts] = useState<Record<string, boolean>>({})

  const [draftConfirm, setDraftConfirm] = useState<DraftConfirmData | null>(null)
  const [composeTo, setComposeTo] = useState('')
  const [composeSubject, setComposeSubject] = useState('')
  const [composeBody, setComposeBody] = useState('')
  const [composeAttachments, setComposeAttachments] = useState<string[]>([])
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const [expandedSenders, setExpandedSenders] = useState<Record<string, boolean>>({})
  const [draftSending, setDraftSending] = useState(false)
  const [draftSaving, setDraftSaving] = useState(false)

  useEffect(() => {
    if (!draftConfirm) return
    setComposeTo(draftConfirm.to.join(', '))
    setComposeSubject(draftConfirm.subject)
    setComposeBody(draftConfirm.body)
    setComposeAttachments([])
  }, [draftConfirm])

  const [assistantOpen, setAssistantOpen] = useState(false)
  const [assistantBusy, setAssistantBusy] = useState(false)
  const [chatMessages, setChatMessages] = useState<AssistantMessage[]>(() =>
    tauriMode ? TAURI_WELCOME_MESSAGES : initialAssistantMessages,
  )
  const [pills, setPills] = useState<string[]>(() =>
    tauriMode ? TAURI_DEFAULT_PILLS : mailSuggestions[0],
  )
  const [downloadingAttId, setDownloadingAttId] = useState<string | null>(null)
  const loadedBodyIdsRef = useRef<Set<string>>(new Set())

  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settingsTab, setSettingsTab] = useState<SettingsTab>('llm')
  const [cmdOpen, setCmdOpen] = useState(false)
  const [screeningOpen, setScreeningOpen] = useState(false)
  const [classifyTarget, setClassifyTarget] = useState<MailMessage | null>(null)
  const [classifying, setClassifying] = useState(false)
  const [rowMenu, setRowMenu] = useState<{ pos: { left: number; top: number }; mailId: string } | null>(null)
  const [toast, setToast] = useState('')
  const [translatingId, setTranslatingId] = useState<string | null>(null)
  const [guideLinks, setGuideLinks] = useState<ManifestGuideLink[]>([])
  const [announcement, setAnnouncement] = useState<ManifestAnnouncement | null>(null)
  const [announceDismissed, setAnnounceDismissed] = useState(false)
  const toastTimerRef = useRef<number | undefined>(undefined)

  const [railW, setRailW] = useState(() => loadWidth('--rail-w', 224, 170, 300))
  const [listW, setListW] = useState(() => loadWidth('--list-w', 316, 240, 500))
  const [aiW, setAiW] = useState(() => loadWidth('--ai-w', 320, 250, 480))
  const [draggingResizer, setDraggingResizer] = useState<'rail' | 'list' | 'ai' | null>(null)

  const filtered = useMemo(
    () => filterMessages(activeFolder, '', messages, activeAccount),
    [activeFolder, activeAccount, messages],
  )

  const selected = useMemo(
    () => messages.find((m) => m.id === selectedId) ?? filtered[0] ?? messages[0] ?? null,
    [messages, selectedId, filtered],
  )

  const sidebarAccounts = useMemo<AccountItem[]>(
    () => (tauriMode ? coreAccounts.map((a, idx) => mapCoreAccount(a, idx)) : mockAccounts),
    [tauriMode, coreAccounts],
  )

  const inboxCount = useMemo(() => messages.filter((m) => m.folder !== 'junk').length, [messages])
  const importantCount = useMemo(() => messages.filter((m) => m.starred).length, [messages])
  const securityCount = useMemo(() => messages.filter((m) => m.folder === 'security').length, [messages])
  const foldedCount = useMemo(() => messages.filter((m) => m.folder === 'folded').length, [messages])
  const junkCount = useMemo(() => messages.filter((m) => m.folder === 'junk').length, [messages])
  const draftsCount = useMemo(
    () => (tauriMode ? drafts.length : messages.filter((m) => m.folder === 'drafts').length),
    [tauriMode, drafts, messages],
  )

  const notify = useCallback((msg: string) => {
    setToast(msg)
    window.clearTimeout(toastTimerRef.current)
    toastTimerRef.current = window.setTimeout(() => setToast(''), 2000)
  }, [])

  const persistSetting = useCallback((values: Record<string, unknown>) => {
    if (!tauriMode) return
    void coreClient.setSettings(values).catch(() => {
      // ignore non-fatal persistence errors
    })
  }, [tauriMode])

  const refreshData = useCallback(async () => {
    if (!tauriMode) return
    const [statusRes, listRes, draftRes] = await Promise.all([
      coreClient.status(),
      coreClient.listMessages({ limit: 100 }),
      coreClient.listDrafts().catch(() => ({ drafts: [] as CoreDraft[] })),
    ])
    setCoreAccounts(statusRes.accounts || [])
    const mapped = (listRes.messages || []).map(mapCoreMessage)
    setMessages((prev) => {
      const prevById = new Map(prev.map((item) => [item.id, item]))
      return mapped.map((next) => {
        const old = prevById.get(next.id)
        if (!old) return next
        return {
          ...next,
          originalBody: next.originalBody || old.originalBody,
          attachments: next.attachments && next.attachments.length > 0 ? next.attachments : old.attachments,
          translatedSubject: next.translatedSubject || old.translatedSubject,
          translatedBody: next.translatedBody || old.translatedBody,
          summary: next.summary || old.summary,
        }
      })
    })
    setSelectedId((prev) => (prev && mapped.some((m) => m.id === prev) ? prev : mapped[0]?.id ?? ''))
    setDrafts(draftRes.drafts || [])
  }, [tauriMode])

  const handleSync = useCallback(async (silentStart = false) => {
    if (!tauriMode) {
      notify('演示模式：已模拟同步全部邮箱')
      return
    }
    if (syncingRef.current) return
    syncingRef.current = true
    setSyncing(true)
    if (!silentStart) {
      notify('正在同步全部邮箱…')
    }
    try {
      await coreClient.syncMail()
      await refreshData()
      if (!silentStart) {
        notify('已同步全部邮箱')
      }
    } catch (err) {
      const code = err instanceof CoreError ? err.code : 'sync_failed'
      if (!silentStart) {
        notify(`同步失败：${code}`)
      }
    } finally {
      syncingRef.current = false
      setSyncing(false)
    }
  }, [tauriMode, notify, refreshData])

  useEffect(() => {
    if (!tauriMode) return
    let cancelled = false
    const bootstrap = async () => {
      try {
        await coreClient.ping()
        const [, settingsRes] = await Promise.all([
          refreshData(),
          coreClient.getSettings(),
        ])
        if (cancelled) return
        const s = settingsRes.settings || {}
        if (s.theme === 'dark' || s.theme === 'light') setTheme(s.theme)
        if (s.langPref === 'auto' || s.langPref === 'zh' || s.langPref === 'en') setLangPref(s.langPref)
        if (typeof s.muted === 'boolean') setMuted(s.muted)
        if (typeof s.telemetry_enabled === 'boolean') {
          setTelemetryEnabled(s.telemetry_enabled)
          try {
            localStorage.setItem(STORAGE_PREFIX + 'telemetry_enabled', s.telemetry_enabled ? '1' : '0')
          } catch {
            // ignore storage errors
          }
        }
        if (typeof s.railW === 'number') setRailW(Math.min(300, Math.max(170, s.railW)))
        if (typeof s.listW === 'number') setListW(Math.min(500, Math.max(240, s.listW)))
        if (typeof s.aiW === 'number') setAiW(Math.min(480, Math.max(250, s.aiW)))
        // 异步触发一次后台同步，不阻塞本地缓存首屏
        void handleSync(true)
      } catch {
        if (!cancelled) {
          notify('本地核心服务不可用')
        }
      }
    }
    void bootstrap()
    const timer = window.setInterval(() => {
      void handleSync(true)
    }, 60_000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [tauriMode, refreshData, handleSync, notify])

  useEffect(() => {
    document.documentElement.dataset.theme = theme
  }, [theme])

  useEffect(() => {
    document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en'
  }, [lang])

  useEffect(() => {
    try {
      localStorage.setItem(LANG_STORAGE_KEY, langPref)
    } catch {
      // ignore storage errors
    }
  }, [langPref])

  const handleTelemetryEnabledChange = useCallback((enabled: boolean) => {
    setTelemetryEnabled(enabled)
    try {
      localStorage.setItem(STORAGE_PREFIX + 'telemetry_enabled', enabled ? '1' : '0')
    } catch {
      // ignore storage errors
    }
    persistSetting({ telemetry_enabled: enabled })
  }, [persistSetting])

  useEffect(() => {
    if (!telemetryEnabled) return
    const today = new Date().toISOString().slice(0, 10)
    const lastDayKey = `${STORAGE_PREFIX}telemetry_last_day`
    const clientIdKey = `${STORAGE_PREFIX}client_id`
    try {
      if (localStorage.getItem(lastDayKey) === today) return
    } catch {
      // ignore storage errors
    }
    let clientId = ''
    try {
      clientId = localStorage.getItem(clientIdKey) || ''
      if (!clientId) {
        clientId =
          typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
            ? crypto.randomUUID()
            : `cid_${Date.now()}_${Math.random().toString(36).slice(2, 12)}`
        localStorage.setItem(clientIdKey, clientId)
      }
    } catch {
      clientId = `cid_${Date.now()}_${Math.random().toString(36).slice(2, 12)}`
    }
    const ua = typeof navigator !== 'undefined' ? navigator.userAgent.toLowerCase() : ''
    const os = ua.includes('win') ? 'windows' : ua.includes('mac') ? 'macos' : 'linux'
    void fetch('https://mail.prismos.org/api/telemetry', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        client_id: clientId,
        version: '0.1.0',
        os,
        arch: 'x64',
        lang,
      }),
    })
      .then((res) => {
        if (res.ok) {
          try {
            localStorage.setItem(lastDayKey, today)
          } catch {
            // ignore storage errors
          }
        }
      })
      .catch(() => {
        // 失败静默忽略，绝不打扰用户
      })
  }, [telemetryEnabled, lang])

  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => controller.abort(), 4000)
    void fetch('https://mail.prismos.org/manifest.json', { signal: controller.signal })
      .then((res) => (res.ok ? res.json() : null))
      .then((data: Record<string, unknown> | null) => {
        if (!data || typeof data !== 'object') return
        if (Array.isArray(data.guide_links)) {
          const valid = data.guide_links.filter(
            (item): item is ManifestGuideLink =>
              Boolean(item && typeof item.label === 'string' && typeof item.url === 'string' && /^https?:\/\//.test(item.url)),
          )
          if (valid.length > 0) setGuideLinks(valid)
        }
        if (Array.isArray(data.announcements) && data.announcements.length > 0) {
          const first = data.announcements[0] as Record<string, unknown>
          if (first && typeof first.text === 'string' && first.text.trim()) {
            setAnnouncement({
              text: first.text.trim(),
              url: typeof first.url === 'string' && /^https?:\/\//.test(first.url) ? first.url : undefined,
              link_label: typeof first.link_label === 'string' ? first.link_label : undefined,
            })
          }
        }
      })
      .catch(() => {
        // 离线或无配置时静默隐藏
      })
      .finally(() => {
        window.clearTimeout(timer)
      })
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [])

  useEffect(() => {
    const closeMenu = () => setRowMenu(null)
    window.addEventListener('click', closeMenu)
    return () => window.removeEventListener('click', closeMenu)
  }, [])

  // AIOS Lab 蓝/金交叠双核光晕 + 磁吸按钮微动
  useEffect(() => {
    const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches
    if (reduceMotion) return

    let tx = 0.5
    let ty = 0.5
    let cx = 0.5
    let cy = 0.5
    let rafId = 0
    const startT = performance.now()

    const tickOrbs = (now: number) => {
      cx += (tx - cx) * 0.055
      cy += (ty - cy) * 0.055
      const elapsed = now - startT
      const breath = 1 + Math.sin(elapsed * 0.0014) * 0.045
      const clx = (cx - 0.5) * 260
      const cly = (cy - 0.5) * 180
      const bx = (cx - 0.5) * 28
      const by = Math.sin(elapsed * 0.001) * 14
      const gx = (0.5 - cx) * 28
      const gy = -by
      const opBlue = Math.max(0.32, Math.min(0.76, 0.56 + (0.5 - cx) * 0.36))
      const opGold = Math.max(0.3, Math.min(0.72, 0.52 + (cx - 0.5) * 0.36))
      const root = document.documentElement.style
      root.setProperty('--clx', `${clx.toFixed(1)}px`)
      root.setProperty('--cly', `${cly.toFixed(1)}px`)
      root.setProperty('--cls', breath.toFixed(4))
      root.setProperty('--bx', `${bx.toFixed(1)}px`)
      root.setProperty('--by', `${by.toFixed(1)}px`)
      root.setProperty('--gx', `${gx.toFixed(1)}px`)
      root.setProperty('--gy', `${gy.toFixed(1)}px`)
      root.setProperty('--ob-blue', opBlue.toFixed(3))
      root.setProperty('--ob-gold', opGold.toFixed(3))
      rafId = requestAnimationFrame(tickOrbs)
    }

    const onPointerMove = (e: PointerEvent) => {
      tx = e.clientX / Math.max(1, window.innerWidth)
      ty = e.clientY / Math.max(1, window.innerHeight)
    }

    window.addEventListener('pointermove', onPointerMove, { passive: true })
    rafId = requestAnimationFrame(tickOrbs)

    const magneticEls = Array.from(document.querySelectorAll<HTMLElement>('.magnetic'))
    const cleanupFns = magneticEls.map((el) => {
      const move = (e: PointerEvent) => {
        const r = el.getBoundingClientRect()
        const dx = (e.clientX - (r.left + r.width / 2)) * 0.16
        const dy = (e.clientY - (r.top + r.height / 2)) * 0.22
        el.style.transform = `translate(${Math.max(-3, Math.min(3, dx)).toFixed(2)}px, ${Math.max(-2.5, Math.min(2.5, dy)).toFixed(2)}px)`
      }
      const leave = () => {
        el.style.transform = ''
      }
      el.addEventListener('pointermove', move)
      el.addEventListener('pointerleave', leave)
      return () => {
        el.removeEventListener('pointermove', move)
        el.removeEventListener('pointerleave', leave)
      }
    })

    return () => {
      cancelAnimationFrame(rafId)
      window.removeEventListener('pointermove', onPointerMove)
      cleanupFns.forEach((fn) => fn())
    }
  }, [])

  const loadMessageDetail = useCallback(
    (messageId: string, force = false) => {
      if (!tauriMode || !messageId) return
      if (!force && loadedBodyIdsRef.current.has(messageId)) return
      loadedBodyIdsRef.current.add(messageId)
      void coreClient
        .readMessage(messageId)
        .then((detail) => {
          setMessages((prev) =>
            prev.map((m) =>
              m.id === messageId
                ? {
                    ...m,
                    unread: !detail.is_read,
                    starred: detail.is_important,
                    senderAddress: detail.headers?.sender_address?.trim() || m.senderAddress,
                    originalBody: detail.body_text ?? m.originalBody,
                    translatedSubject: detail.translated_subject?.trim() || m.translatedSubject,
                    translatedBody: detail.translated_body?.trim() || m.translatedBody,
                    summary: detail.summary?.trim() || m.summary,
                    attachments: Array.isArray(detail.attachments) ? detail.attachments : m.attachments,
                  }
                : m,
            ),
          )
        })
        .catch(() => {
          loadedBodyIdsRef.current.delete(messageId)
        })
    },
    [tauriMode],
  )

  useEffect(() => {
    if (!tauriMode || !selected?.id) return
    loadMessageDetail(selected.id, !selected.originalBody && !loadedBodyIdsRef.current.has(selected.id))
  }, [tauriMode, selected?.id, selected?.originalBody, loadMessageDetail])

  const pickMail = (mail: MailMessage) => {
    setDraftConfirm(null)
    setSelectedId(mail.id)
    if (!tauriMode) {
      const idx = messages.findIndex((m) => m.id === mail.id)
      setPills(mailSuggestions[idx] ?? mailSuggestions[0])
    } else {
      loadMessageDetail(mail.id, true)
    }
  }

  const handleDownloadAttachment = async (
    messageId: string,
    att: NonNullable<MailMessage['attachments']>[number],
    idx: number,
  ) => {
    if (!tauriMode) {
      notify(`演示模式：已模拟下载 ${att.filename}`)
      return
    }
    setDownloadingAttId(att.attachment_id)
    try {
      let savePath: string | undefined
      if (isTauriRuntime()) {
        const picked = await coreClient.pickSavePath(att.filename)
        if (!picked) return
        savePath = picked
      }
      const res = await coreClient.downloadAttachment({
        message_id: messageId,
        remote_index: att.remote_index ?? idx,
        ...(savePath ? { save_path: savePath } : {}),
      })
      const savedPath = String(res.saved_path || res.path || savePath || '默认下载目录')
      notify(`已保存至：${savedPath}`)
    } catch (err) {
      const code = err instanceof CoreError ? err.code : 'download_failed'
      notify(`下载失败：${code}`)
    } finally {
      setDownloadingAttId(null)
    }
  }

  const handleTranslateMail = async (mail: MailMessage) => {
    if (!tauriMode) {
      notify('演示模式：请前往「设置 → 智能模型」配置模型后使用翻译')
      return
    }
    setTranslatingId(mail.id)
    try {
      const res = await coreClient.translateMail(mail.id)
      setMessages((prev) =>
        prev.map((m) =>
          m.id === mail.id
            ? {
                ...m,
                translatedSubject: res.translated_subject?.trim() || m.translatedSubject,
                translatedBody: res.translated_body?.trim() || m.translatedBody,
                summary: res.summary?.trim() || m.summary,
              }
            : m,
        ),
      )
      notify('已完成翻译与要点提炼')
    } catch (err) {
      const code = err instanceof CoreError ? err.code : 'translate_failed'
      if (code === 'ai_not_configured') {
        notify('尚未配置智能模型，已为你打开设置')
        openSettings('llm')
      } else {
        notify(`翻译失败：${code}`)
      }
    } finally {
      setTranslatingId(null)
    }
  }

  const toggleStar = (id: string) => {
    let nextStarred = false
    setMessages((prev) =>
      prev.map((m) => {
        if (m.id !== id) return m
        nextStarred = !m.starred
        return { ...m, starred: nextStarred }
      }),
    )
    notify(nextStarred ? '已标记为重要' : '已取消重要标记')
    if (tauriMode) {
      void coreClient.setImportant(id, nextStarred).catch(() => {
        notify('同步重要标记失败')
      })
    }
  }

  const markAsRead = (id: string) => {
    setMessages((prev) => prev.map((m) => (m.id === id ? { ...m, unread: false } : m)))
    notify('已标为已读')
    if (tauriMode) {
      void coreClient.markRead(id, true).catch(() => {
        notify('同步已读状态失败')
      })
    }
  }

  const handleClassify = async (mail: MailMessage, category: ClassifyCategory, alwaysApply: boolean) => {
    if (!tauriMode) {
      setMessages((prev) =>
        prev.map((m) =>
          m.id === mail.id || (alwaysApply && m.sender === mail.sender)
            ? { ...m, folder: category, labels: [category] }
            : m,
        ),
      )
      setClassifyTarget(null)
      notify(alwaysApply ? '已归类并记住此发件人规则（演示模式）' : '已归类（演示模式）')
      return
    }
    setClassifying(true)
    try {
      await coreClient.classifyMail({
        message_id: mail.id,
        category,
        always_apply: alwaysApply,
      })
      await refreshData()
      setClassifyTarget(null)
      notify(alwaysApply ? '已归类并设置发件人自动规则' : '已归类')
    } catch (err) {
      const code = err instanceof CoreError ? err.code : 'classify_failed'
      notify(`归类失败：${code}`)
    } finally {
      setClassifying(false)
    }
  }

  const openCompose = () => {
    setDraftConfirm({
      to: [],
      subject: '',
      body: '',
      accountId: activeAccount || coreAccounts[0]?.account_id || undefined,
    })
  }

  const handleOpenDraft = (d: CoreDraft) => {
    setDraftConfirm({
      draftId: d.draft_id,
      to: Array.isArray(d.to) ? d.to : [],
      subject: d.subject || '',
      body: d.body_text || '',
      accountId: d.account_id || undefined,
      replyToMessageId: d.reply_to_message_id || undefined,
      isExistingDraft: true,
    })
  }

  const handleDraftReply = (mail: MailMessage) => {
    const subject = mail.subject.startsWith('Re:') ? mail.subject : `Re: ${mail.subject}`
    const body = `您好，已收到您的邮件「${mail.subject}」，我将尽快核实并回复。\n`
    const toAddr = mail.senderAddress || (mail.sender.includes('@') ? mail.sender : '')
    setDraftConfirm({
      to: toAddr ? [toAddr] : [],
      subject,
      body,
      accountId: mail.account || undefined,
      replyToMessageId: mail.id,
    })
  }

  const handleAddAttachments = async () => {
    if (isTauriRuntime()) {
      try {
        const files = await coreClient.pickOpenFiles()
        if (!files || files.length === 0) return
        setComposeAttachments((prev) => {
          const seen = new Set(prev)
          const next = [...prev]
          for (const f of files) {
            if (!seen.has(f)) {
              seen.add(f)
              next.push(f)
            }
          }
          return next
        })
      } catch {
        notify('打开文件选择器失败')
      }
      return
    }
    fileInputRef.current?.click()
  }

  const handleBrowserFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const fileList = e.target.files
    if (!fileList || fileList.length === 0) return
    const names = Array.from(fileList).map((f) => f.name)
    setComposeAttachments((prev) => {
      const seen = new Set(prev)
      const next = [...prev]
      for (const n of names) {
        if (!seen.has(n)) {
          seen.add(n)
          next.push(n)
        }
      }
      return next
    })
    e.target.value = ''
  }

  const handleRemoveAttachment = (path: string) => {
    setComposeAttachments((prev) => prev.filter((item) => item !== path))
  }

  const handleSaveDraft = async (draft: DraftConfirmData) => {
    if (!tauriMode) {
      setDraftConfirm(null)
      notify('演示模式：已模拟保存草稿')
      return
    }
    setDraftSaving(true)
    try {
      await coreClient.createDraft({
        to: draft.to,
        subject: draft.subject || '(无主题)',
        body: draft.body,
        account_id: draft.accountId || activeAccount || coreAccounts[0]?.account_id || undefined,
        reply_to_message_id: draft.replyToMessageId,
        request_id: makeRequestId(),
        attachments: composeAttachments.length > 0 ? composeAttachments : undefined,
      })
      await refreshData()
      setDraftConfirm(null)
      notify('已存为草稿')
    } catch (err) {
      const code = err instanceof CoreError ? err.code : 'draft_failed'
      notify(`保存草稿失败：${code}`)
    } finally {
      setDraftSaving(false)
    }
  }

  const handleConfirmSendDraft = async (draft: DraftConfirmData) => {
    if (draft.to.length === 0) {
      notify('请填写至少一个收件人邮箱')
      return
    }
    if (!tauriMode) {
      setDraftConfirm(null)
      notify('演示模式：已模拟发送邮件')
      return
    }
    setDraftSending(true)
    try {
      const reqId = makeRequestId()
      const created = await coreClient.createDraft({
        to: draft.to,
        subject: draft.subject || '(无主题)',
        body: draft.body,
        account_id: draft.accountId || activeAccount || coreAccounts[0]?.account_id || undefined,
        reply_to_message_id: draft.replyToMessageId,
        request_id: reqId,
        attachments: composeAttachments.length > 0 ? composeAttachments : undefined,
      })
      await coreClient.sendDraft({
        draft_id: created.draft_id,
        confirmed: true,
        request_id: reqId,
      })
      await refreshData()
      setDraftConfirm(null)
      notify('邮件已提交发送')
    } catch (err) {
      const code = err instanceof CoreError ? err.code : 'send_failed'
      notify(`发送未完成：${code}`)
    } finally {
      setDraftSending(false)
    }
  }

  // 全局快捷键：Ctrl+K / Esc / J / K / E / M
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null
      const inInput = target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)

      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setCmdOpen(true)
        return
      }
      if (e.key === 'Escape') {
        setRowMenu(null)
        setCmdOpen(false)
        setScreeningOpen(false)
        setSettingsOpen(false)
        setDraftConfirm(null)
        return
      }
      if (inInput || cmdOpen || settingsOpen || screeningOpen) return

      const key = e.key.toLowerCase()
      if ((key === 'j' || key === 'k') && filtered.length > 0) {
        const curIdx = filtered.findIndex((m) => m.id === selected.id)
        const nextIdx = key === 'j' ? Math.min(filtered.length - 1, curIdx + 1) : Math.max(0, curIdx - 1)
        pickMail(filtered[nextIdx])
      } else if (key === 'e' && selected) {
        markAsRead(selected.id)
      } else if (key === 'm' && selected) {
        notify('已静音该发件人')
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [filtered, selected, cmdOpen, settingsOpen])

  const openSettings = (tab: SettingsTab = 'llm') => {
    setCmdOpen(false)
    setSettingsTab(tab)
    setSettingsOpen(true)
  }

  const toggleTheme = () => {
    setTheme((prev) => {
      const next: ThemeMode = prev === 'dark' ? 'light' : 'dark'
      persistSetting({ theme: next })
      return next
    })
  }

  const handleToggleLang = () => {
    const next: LangPref = lang === 'zh' ? 'en' : 'zh'
    setLangPref(next)
    persistSetting({ langPref: next })
  }

  const handleLangPrefChange = (pref: LangPref) => {
    setLangPref(pref)
    persistSetting({ langPref: pref })
    notify(pref === 'auto' ? '已恢复跟随系统语言' : '语言已更新')
  }

  const startResize = (type: 'rail' | 'list' | 'ai', e: React.MouseEvent) => {
    e.preventDefault()
    const startX = e.clientX
    const startVal = type === 'rail' ? railW : type === 'list' ? listW : aiW
    const min = type === 'rail' ? 170 : type === 'list' ? 240 : 250
    const max = type === 'rail' ? 300 : type === 'list' ? 500 : 480
    const invert = type === 'ai'
    const key = type === 'rail' ? '--rail-w' : type === 'list' ? '--list-w' : '--ai-w'
    let latest = startVal

    setDraggingResizer(type)
    document.body.classList.add('resizing')

    const onMove = (ev: MouseEvent) => {
      const dx = ev.clientX - startX
      latest = Math.min(max, Math.max(min, invert ? startVal - dx : startVal + dx))
      if (type === 'rail') setRailW(latest)
      else if (type === 'list') setListW(latest)
      else setAiW(latest)
    }

    const onUp = () => {
      saveWidth(key, latest)
      const settingKey = type === 'rail' ? 'railW' : type === 'list' ? 'listW' : 'aiW'
      persistSetting({ [settingKey]: latest })
      setDraggingResizer(null)
      document.body.classList.remove('resizing')
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }

    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
  }

  const resetWidth = (type: 'rail' | 'list' | 'ai') => {
    if (type === 'rail') {
      setRailW(224)
      saveWidth('--rail-w', 224)
      persistSetting({ railW: 224 })
    } else if (type === 'list') {
      setListW(316)
      saveWidth('--list-w', 316)
      persistSetting({ listW: 316 })
    } else {
      setAiW(320)
      saveWidth('--ai-w', 320)
      persistSetting({ aiW: 320 })
    }
    notify('分栏已重置')
  }

  const sendAssistantMessage = (text: string) => {
    if (assistantBusy) return
    const userMsg: AssistantMessage = { id: `u-${Date.now()}`, role: 'user', text }
    setChatMessages((prev) => [...prev, userMsg])

    if (!tauriMode) {
      window.setTimeout(() => {
        setChatMessages((prev) => [
          ...prev,
          { id: `a-${Date.now()}`, role: 'assistant', text: '演示模式：请在桌面端「设置 → 智能模型」配置模型后使用真实助手对话。' },
        ])
      }, 180)
      return
    }

    const history = chatMessages
      .filter((m) => m.id !== 'welcome')
      .slice(-8)
      .map((m) => ({ role: m.role, text: m.text }))

    setAssistantBusy(true)
    void coreClient
      .assistantChat({
        text,
        message_id: selected?.id || undefined,
        history,
      })
      .then((res) => {
        const reply = (res.reply || '').trim() || '已完成处理。'
        setChatMessages((prev) => [...prev, { id: `a-${Date.now()}`, role: 'assistant', text: reply }])
        if (Array.isArray(res.suggestions) && res.suggestions.length > 0) {
          setPills(res.suggestions.slice(0, 3))
        }
        if (res.draft_suggestion && typeof res.draft_suggestion === 'object') {
          const ds = res.draft_suggestion
          const toList = Array.isArray(ds.to)
            ? ds.to
            : typeof ds.to === 'string' && ds.to.trim()
              ? [ds.to.trim()]
              : selected?.senderAddress
                ? [selected.senderAddress]
                : []
          setDraftConfirm({
            to: toList,
            subject: ds.subject || (selected ? `Re: ${selected.subject}` : ''),
            body: ds.body || '',
            accountId: selected?.account || coreAccounts[0]?.account_id || undefined,
            replyToMessageId: selected?.id,
          })
          notify('助手已为你生成草稿，请核对后发送')
        }
      })
      .catch((err) => {
        const code = err instanceof CoreError ? err.code : 'assistant_failed'
        if (code === 'ai_not_configured') {
          setChatMessages((prev) => [
            ...prev,
            { id: `a-${Date.now()}`, role: 'assistant', text: '尚未配置智能模型，请先在「设置 → 智能模型」中填写模型地址与密钥。' },
          ])
          notify('尚未配置智能模型，已为你打开设置')
          openSettings('llm')
        } else {
          setChatMessages((prev) => [
            ...prev,
            { id: `a-${Date.now()}`, role: 'assistant', text: `请求失败：${code}` },
          ])
        }
      })
      .finally(() => {
        setAssistantBusy(false)
      })
  }

  const handleCardPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    e.currentTarget.style.setProperty('--cx', `${e.clientX - r.left}px`)
    e.currentTarget.style.setProperty('--cy', `${e.clientY - r.top}px`)
  }

  const handleMoreClick = (e: React.MouseEvent<HTMLButtonElement>, mailId: string) => {
    e.stopPropagation()
    const r = e.currentTarget.getBoundingClientRect()
    setRowMenu({
      mailId,
      pos: {
        left: Math.min(window.innerWidth - 186, r.right - 166),
        top: r.bottom + 6,
      },
    })
  }

  const selectFolder = (folder: MailFolder) => {
    setActiveAccount(null)
    setActiveFolder(folder)
  }

  // 监听托盘右键菜单事件
  const trayHandlersRef = useRef({
    sync: () => {},
    inbox: () => {},
    compose: () => {},
    command: () => {},
    settings: () => {},
    toggleMute: () => {},
  })
  trayHandlersRef.current = {
    sync: () => void handleSync(false),
    inbox: () => selectFolder('inbox'),
    compose: () => {
      if (selected) {
        handleDraftReply(selected)
      } else {
        openCompose()
      }
    },
    command: () => setCmdOpen(true),
    settings: () => openSettings('llm'),
    toggleMute: () => {
      setMuted((prev) => {
        const next = !prev
        try {
          localStorage.setItem(STORAGE_PREFIX + 'muted', next ? '1' : '0')
        } catch {
          // ignore storage errors
        }
        persistSetting({ muted: next })
        notify(next ? '已开启静音提醒' : '已恢复声音提醒')
        return next
      })
    },
  }

  useEffect(() => {
    if (!isTauriRuntime()) return
    let disposed = false
    let unlisten: (() => void) | undefined
    void listen<string>('tray://action', (event) => {
      const action = event.payload
      if (action === 'sync') trayHandlersRef.current.sync()
      else if (action === 'inbox') trayHandlersRef.current.inbox()
      else if (action === 'compose') trayHandlersRef.current.compose()
      else if (action === 'command') trayHandlersRef.current.command()
      else if (action === 'settings') trayHandlersRef.current.settings()
      else if (action === 'toggle_mute') trayHandlersRef.current.toggleMute()
    }).then((fn) => {
      if (disposed) fn()
      else unlisten = fn
    })
    return () => {
      disposed = true
      if (unlisten) unlisten()
    }
  }, [])

  const folderItems: { id: MailFolder; label: string; badge: number; icon: React.ReactNode }[] = [
    { id: 'inbox', label: t.inbox, badge: inboxCount, icon: <InboxIcon size={15} /> },
    { id: 'starred', label: t.important, badge: importantCount, icon: <StarIcon size={15} /> },
    { id: 'security', label: t.security, badge: securityCount, icon: <ShieldIcon size={15} /> },
    { id: 'drafts', label: t.drafts, badge: draftsCount, icon: <FileIcon size={15} /> },
    { id: 'folded', label: t.folded, badge: foldedCount, icon: <ArchiveIcon size={15} /> },
    { id: 'junk', label: t.junk, badge: junkCount, icon: <TrashIcon size={15} /> },
  ]

  const shellStyle = {
    '--rail-w': `${railW}px`,
    '--list-w': `${listW}px`,
    '--ai-w': `${aiW}px`,
  } as React.CSSProperties

  return (
    <>
      <div className="ambient-orbs" aria-hidden="true">
        <div className="orb-cluster">
          <div className="orb orb-blue" />
          <div className="orb orb-gold" />
        </div>
      </div>

      <div className="app-shell" style={shellStyle}>
        {/* 左侧导航 */}
        <aside className="sidebar">
          <div className="brand">
            <img src="/assets/brand/mark.svg" alt="AIOS Lab" />
            <div>
              <span className="brand-name">AIOS-Mail</span>
              <span className="brand-sub">{t.brandSub}</span>
            </div>
          </div>

          <button type="button" className="compose-btn magnetic" onClick={openCompose}>
            <EditIcon size={14} />
            <span>写邮件</span>
          </button>

          <nav className="nav-group" aria-label="邮件分类">
            {folderItems.map((item) => {
              const isActive = !activeAccount && activeFolder === item.id
              return (
                <button
                  key={item.id}
                  type="button"
                  className={`nav-item ${isActive ? 'active' : ''}`}
                  onClick={() => selectFolder(item.id)}
                >
                  <span className="nav-item-left">
                    {item.icon}
                    <span>{item.label}</span>
                  </span>
                  <span className="nav-badge">{item.badge}</span>
                </button>
              )
            })}
          </nav>

          <div className="nav-group">
            <div className="nav-section-title">{t.accounts}</div>
            {sidebarAccounts.map((acc) => (
              <button
                key={acc.id}
                type="button"
                className={`nav-item ${activeAccount === acc.id ? 'active' : ''}`}
                onClick={() => setActiveAccount((prev) => (prev === acc.id ? null : acc.id))}
              >
                <span className="nav-item-left">
                  <span className={`dot dot-${acc.dot}`} />
                  <span>{acc.name}</span>
                </span>
                <span className="nav-badge">{acc.count}</span>
              </button>
            ))}
            <button
              type="button"
              className="nav-item nav-item-muted"
              onClick={() => openSettings('accounts')}
            >
              <span className="nav-item-left">
                <span className="dot dot-emerald" />
                <span>{t.addAcc}</span>
              </span>
            </button>
          </div>

          <button
            type="button"
            className="nav-item settings-rail-btn"
            onClick={() => openSettings('llm')}
          >
            <span className="nav-item-left">
              <SettingsIcon size={15} />
              <span>{t.settings}</span>
            </span>
          </button>

          <div className="sidebar-links">
            <a href="https://mail.prismos.org/" target="_blank" rel="noopener noreferrer">
              mail.prismos.org
            </a>
            <span>·</span>
            <a href="https://prismos.org/" target="_blank" rel="noopener noreferrer">
              prismos.org
            </a>
          </div>
        </aside>

        <div
          className={`resizer ${draggingResizer === 'rail' ? 'dragging' : ''}`}
          title="拖动调整侧栏宽度（双击重置）"
          onMouseDown={(e) => startResize('rail', e)}
          onDoubleClick={() => resetWidth('rail')}
        />

        {/* 中间工作区 */}
        <main className="workspace">
          {announcement && !announceDismissed && (
            <div className="announce-bar">
              <span>
                {announcement.text}{' '}
                {announcement.url && (
                  <a href={announcement.url} target="_blank" rel="noopener noreferrer">
                    {announcement.link_label || '了解详情'}
                  </a>
                )}
              </span>
              <button type="button" className="guide-card-btn" onClick={() => setAnnounceDismissed(true)}>
                关闭
              </button>
            </div>
          )}
          <header className="topbar">
            <div className="search-box" onClick={() => setCmdOpen(true)}>
              <SearchIcon size={15} className="search-icon" />
              <button type="button" className="search-trigger">
                {t.searchHint}
              </button>
              <span className="kbd-shortcut">Ctrl+K</span>
            </div>

            <div className="topbar-actions">
              <button
                type="button"
                className="btn-ghost"
                onClick={() => void handleSync(false)}
                disabled={syncing}
                title={syncing ? t.syncingBtn : t.syncBtn}
                aria-label={syncing ? t.syncingBtn : t.syncBtn}
                data-muted={muted ? 'true' : undefined}
                style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
              >
                <RefreshIcon size={14} />
                <span>{syncing ? t.syncingBtn : t.syncBtn}</span>
              </button>
              <button type="button" className="btn-ghost" onClick={handleToggleLang}>
                中 / EN
              </button>
              <button
                type="button"
                className="btn-ghost"
                onClick={toggleTheme}
                title={t.themeToggleTitle}
                aria-label={t.themeToggleTitle}
              >
                <ThemeIcon size={15} />
              </button>
              <button type="button" className="status-pill magnetic" onClick={() => openSettings('mcp')}>
                <span className="status-dot" />
                <span>{t.mcpConnected}</span>
              </button>
            </div>
          </header>

          <div className="mail-split">
            {/* 邮件列表 */}
            <section className="mail-list-pane" aria-label="邮件列表">
              <div className="list-meta">{activeFolder === 'drafts' && tauriMode ? '草稿箱' : t.secToday}</div>

              {activeFolder === 'drafts' && tauriMode ? (
                drafts.length === 0 ? (
                  <div className="list-empty">暂无草稿，点击左侧「写邮件」开始撰写。</div>
                ) : (
                  drafts.map((d) => (
                    <div
                      key={d.draft_id}
                      className="mail-card"
                      onClick={() => handleOpenDraft(d)}
                      onPointerMove={handleCardPointerMove}
                    >
                      <div className="mail-card-top">
                        <div className="mail-title">
                          <span className="mail-title-text">{d.subject || '(无主题)'}</span>
                        </div>
                        <div className="mail-right">
                          <span className="mail-time">{formatTimestamp(d.updated_at).time}</span>
                        </div>
                      </div>
                      <div className="mail-footer">
                        <span className="sender-name">
                          {d.to && d.to.length > 0 ? d.to.join(', ') : '(未填写收件人)'}
                        </span>
                        <span className="tag tag-neutral">草稿</span>
                      </div>
                    </div>
                  ))
                )
              ) : filtered.length === 0 ? (
                <div className="list-empty">{t.emptyList}</div>
              ) : activeFolder === 'folded' ? (
                (() => {
                  const groups: { sender: string; items: MailMessage[] }[] = []
                  const bySender = new Map<string, MailMessage[]>()
                  for (const mail of filtered) {
                    const key = mail.sender
                    const list = bySender.get(key)
                    if (list) {
                      list.push(mail)
                    } else {
                      const next = [mail]
                      bySender.set(key, next)
                      groups.push({ sender: key, items: next })
                    }
                  }
                  const renderMailCard = (mail: MailMessage, nested = false) => (
                    <div
                      key={mail.id}
                      className={`mail-card ${nested ? 'folded-child-card' : ''} ${selected.id === mail.id ? 'active' : ''}`}
                      onClick={() => pickMail(mail)}
                      onPointerMove={handleCardPointerMove}
                    >
                      <div className="mail-card-top">
                        <div className={`mail-title ${mail.unread ? '' : 'read'}`}>
                          {mail.unread && <span className={`dot dot-${mail.dot}`} />}
                          <span className="mail-title-text">{mail.subject}</span>
                        </div>
                        <div className="mail-right">
                          <button
                            type="button"
                            className={`star-btn ${mail.starred ? 'starred' : ''}`}
                            title={mail.starred ? '重要' : '标记为重要'}
                            aria-label={mail.starred ? '取消重要标记' : '标记为重要'}
                            onClick={(e) => {
                              e.stopPropagation()
                              toggleStar(mail.id)
                            }}
                          >
                            <StarIcon size={13} filled={mail.starred} />
                          </button>
                          <span className="mail-time">{mail.time}</span>
                          <button
                            type="button"
                            className="more-btn"
                            title="更多操作"
                            aria-label="更多操作"
                            onClick={(e) => handleMoreClick(e, mail.id)}
                          >
                            <MoreIcon size={13} />
                          </button>
                        </div>
                      </div>

                      {mail.translatedSubject && (
                        <div className="mail-translated">{mail.translatedSubject}</div>
                      )}

                      <div className="mail-footer">
                        <span className="sender-name">{mail.sender}</span>
                        {mail.labels.map((label) => (
                          <span key={label} className={`tag tag-${mail.labelVariant ?? 'neutral'}`}>
                            {formatCategoryLabel(label)}
                          </span>
                        ))}
                      </div>
                    </div>
                  )
                  return groups.map((group) => {
                    const primary = group.items[0]
                    const hasFoldedLabel = group.items.some((m) =>
                      m.labels.some((l) => /已折叠|folded/i.test(l) && /\d/.test(l)),
                    )
                    const canExpand = group.items.length > 1 || hasFoldedLabel
                    const isExpanded = Boolean(expandedSenders[group.sender])
                    return (
                      <div key={group.sender} className="folded-group">
                        {renderMailCard(primary)}
                        {canExpand && (
                          <button
                            type="button"
                            className="folded-toggle-btn"
                            onClick={() =>
                              setExpandedSenders((prev) => ({
                                ...prev,
                                [group.sender]: !prev[group.sender],
                              }))
                            }
                          >
                            {isExpanded ? '收起' : `展开全部 (${group.items.length})`}
                          </button>
                        )}
                        {isExpanded && group.items.length > 1 && (
                          <div className="folded-children">
                            {group.items.slice(1).map((child) => renderMailCard(child, true))}
                          </div>
                        )}
                      </div>
                    )
                  })
                })()
              ) : (
                filtered.map((mail) => (
                  <div
                    key={mail.id}
                    className={`mail-card ${selected.id === mail.id ? 'active' : ''}`}
                    onClick={() => pickMail(mail)}
                    onPointerMove={handleCardPointerMove}
                  >
                    <div className="mail-card-top">
                      <div className={`mail-title ${mail.unread ? '' : 'read'}`}>
                        {mail.unread && <span className={`dot dot-${mail.dot}`} />}
                        <span className="mail-title-text">{mail.subject}</span>
                      </div>
                      <div className="mail-right">
                        <button
                          type="button"
                          className={`star-btn ${mail.starred ? 'starred' : ''}`}
                          title={mail.starred ? '重要' : '标记为重要'}
                          aria-label={mail.starred ? '取消重要标记' : '标记为重要'}
                          onClick={(e) => {
                            e.stopPropagation()
                            toggleStar(mail.id)
                          }}
                        >
                          <StarIcon size={13} filled={mail.starred} />
                        </button>
                        <span className="mail-time">{mail.time}</span>
                        <button
                          type="button"
                          className="more-btn"
                          title="更多操作"
                          aria-label="更多操作"
                          onClick={(e) => handleMoreClick(e, mail.id)}
                        >
                          <MoreIcon size={13} />
                        </button>
                      </div>
                    </div>

                    {mail.translatedSubject && (
                      <div className="mail-translated">{mail.translatedSubject}</div>
                    )}

                    <div className="mail-footer">
                      <span className="sender-name">{mail.sender}</span>
                      {activeFolder !== 'junk' &&
                        mail.labels.map((label) => (
                          <span key={label} className={`tag tag-${mail.labelVariant ?? 'neutral'}`}>
                            {formatCategoryLabel(label)}
                          </span>
                        ))}
                    </div>
                  </div>
                ))
              )}
            </section>

            <div
              className={`resizer ${draggingResizer === 'list' ? 'dragging' : ''}`}
              title="拖动调整列表宽度（双击重置）"
              onMouseDown={(e) => startResize('list', e)}
              onDoubleClick={() => resetWidth('list')}
            />

            {/* 邮件阅读区 / 完整撰写页 */}
            <section className={`mail-detail-pane ${draftConfirm ? 'composing' : ''}`} aria-label={draftConfirm ? '撰写邮件' : '邮件正文'}>
              {draftConfirm ? (
                <div className="compose-pane">
                  <div className="compose-header">
                    <h1 className="compose-title">
                      {draftConfirm.replyToMessageId ? '回复邮件' : draftConfirm.isExistingDraft ? '编辑草稿' : '撰写新邮件'}
                    </h1>
                    <button
                      type="button"
                      className="btn-secondary"
                      onClick={() => setDraftConfirm(null)}
                    >
                      返回阅读
                    </button>
                  </div>
                  <div className="compose-form">
                    <div className="compose-field">
                      <label htmlFor="compose-to">收件人</label>
                      <input
                        id="compose-to"
                        className="compose-input"
                        placeholder="name@example.com（多个邮箱用逗号分隔）"
                        value={composeTo}
                        onChange={(e) => setComposeTo(e.target.value)}
                      />
                    </div>
                    <div className="compose-field">
                      <label htmlFor="compose-subject">主题</label>
                      <input
                        id="compose-subject"
                        className="compose-input"
                        placeholder="请输入邮件主题"
                        value={composeSubject}
                        onChange={(e) => setComposeSubject(e.target.value)}
                      />
                    </div>
                    <div className="compose-attach-bar">
                      <input
                        ref={fileInputRef}
                        type="file"
                        multiple
                        style={{ display: 'none' }}
                        onChange={handleBrowserFileChange}
                      />
                      <button
                        type="button"
                        className="compose-attach-btn"
                        onClick={() => void handleAddAttachments()}
                      >
                        <PaperclipIcon size={14} />
                        <span>添加附件</span>
                      </button>
                      {composeAttachments.length > 0 && (
                        <div className="compose-attach-chips">
                          {composeAttachments.map((filePath) => (
                            <span key={filePath} className="compose-attach-chip" title={filePath}>
                              <span className="compose-attach-name">{getFileName(filePath)}</span>
                              <button
                                type="button"
                                className="compose-attach-remove"
                                aria-label={`移除 ${getFileName(filePath)}`}
                                onClick={() => handleRemoveAttachment(filePath)}
                              >
                                ×
                              </button>
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                    <div className="compose-editor-wrap">
                      <label htmlFor="compose-body">正文</label>
                      <textarea
                        id="compose-body"
                        className="compose-textarea"
                        placeholder="请输入邮件正文…"
                        value={composeBody}
                        onChange={(e) => setComposeBody(e.target.value)}
                      />
                    </div>
                  </div>
                  <div className="compose-footer">
                    <button
                      type="button"
                      className="s-btn"
                      disabled={draftSending || draftSaving}
                      onClick={() => setDraftConfirm(null)}
                    >
                      取消
                    </button>
                    <button
                      type="button"
                      className="s-btn"
                      disabled={draftSending || draftSaving}
                      onClick={() =>
                        void handleSaveDraft({
                          ...draftConfirm,
                          to: composeTo.split(/[,;，；\s]+/).map((s) => s.trim()).filter(Boolean),
                          subject: composeSubject.trim(),
                          body: composeBody,
                        })
                      }
                    >
                      {draftSaving ? '保存中…' : '存为草稿'}
                    </button>
                    <button
                      type="button"
                      className="s-btn primary"
                      disabled={draftSending || draftSaving}
                      onClick={() =>
                        void handleConfirmSendDraft({
                          ...draftConfirm,
                          to: composeTo.split(/[,;，；\s]+/).map((s) => s.trim()).filter(Boolean),
                          subject: composeSubject.trim(),
                          body: composeBody,
                        })
                      }
                    >
                      {draftSending ? '发送中…' : '确认发送'}
                    </button>
                  </div>
                </div>
              ) : selected && (
                <div className="detail-inner">
                  {selected.riskAlert && (
                    <div className={`alert-banner ${dismissedAlerts[selected.id] ? 'dismissed' : ''}`}>
                      <div className="alert-content">
                        <AlertTriangleIcon size={16} />
                        <span>{selected.riskAlert}</span>
                      </div>
                      <button
                        type="button"
                        className="btn-ack"
                        onClick={() => setDismissedAlerts((prev) => ({ ...prev, [selected.id]: true }))}
                      >
                        {t.ackBtn}
                      </button>
                    </div>
                  )}

                  <div className="detail-header">
                    <h1 className="detail-subject">{selected.subject}</h1>
                    {selected.translatedSubject && (
                      <div className="detail-sub-trans">{selected.translatedSubject}</div>
                    )}
                    <div className="detail-meta-row">
                      <div className="sender-info">
                        <div className="avatar">{selected.initials}</div>
                        <div className="sender-text">
                          <strong>{selected.sender}</strong> · {selected.date}
                        </div>
                      </div>
                      <div className="detail-actions">
                        <button
                          type="button"
                          className="btn-secondary"
                          onClick={() => toggleStar(selected.id)}
                        >
                          <StarIcon size={13} filled={selected.starred} className={selected.starred ? 'starred' : ''} />
                          {t.starAction}
                        </button>
                        <button
                          type="button"
                          className="btn-secondary"
                          onClick={() => markAsRead(selected.id)}
                        >
                          {t.markRead}
                        </button>
                        <button
                          type="button"
                          className="btn-secondary"
                          onClick={() => setClassifyTarget(selected)}
                        >
                          <TagIcon size={13} />
                          {t.classifyAction}
                        </button>
                        <button
                          type="button"
                          className="btn-primary-soft"
                          onClick={() => void handleDraftReply(selected)}
                        >
                          {t.draftReply}
                        </button>
                      </div>
                    </div>
                  </div>

                  {selected.summary && (
                    <div className="ai-summary-card">
                      <div className="ai-summary-title">
                        <WingIcon size={14} />
                        {t.summaryTitle}
                      </div>
                      <div className="ai-summary-body">{selected.summary}</div>
                    </div>
                  )}

                  {selected.translatedBody && selected.translatedBody !== selected.originalBody ? (
                    <>
                      <div className="body-block">
                        <span className="body-label">{t.translatedLabel}</span>
                        <p className="body-translated">{selected.translatedBody}</p>
                      </div>
                      {selected.originalBody && (
                        <div className="body-block">
                          <div className="body-original-box">
                            <span className="body-label">{t.originalLabel}</span>
                            <p className="body-original">{selected.originalBody}</p>
                          </div>
                        </div>
                      )}
                    </>
                  ) : (
                    <div className="body-block">
                      <div className="body-header-row">
                        <span className="body-label">正文</span>
                        <button
                          type="button"
                          className="btn-mini-translate"
                          disabled={translatingId === selected.id}
                          onClick={() => void handleTranslateMail(selected)}
                        >
                          {translatingId === selected.id ? '处理中…' : '翻译 / 提炼要点'}
                        </button>
                      </div>
                      <p className="body-translated" style={{ whiteSpace: 'pre-wrap' }}>
                        {selected.originalBody || selected.preview || '(无正文)'}
                      </p>
                    </div>
                  )}

                  {selected.attachments && selected.attachments.length > 0 && (
                    <div className="attach-list">
                      <span className="body-label">附件（{selected.attachments.length}）</span>
                      {selected.attachments.map((att, idx) => (
                        <div key={att.attachment_id} className="attach-item">
                          <div className="attach-item-info">
                            <span>{att.filename}</span>
                            {att.size_bytes != null && <small>{formatFileSize(att.size_bytes)}</small>}
                          </div>
                          <button
                            type="button"
                            className="attach-download-btn"
                            disabled={downloadingAttId === att.attachment_id}
                            onClick={() => void handleDownloadAttachment(selected.id, att, idx)}
                          >
                            {downloadingAttId === att.attachment_id ? '下载中…' : '另存为…'}
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </section>
          </div>
        </main>

        <AssistantPanel
          open={assistantOpen}
          messages={chatMessages}
          pills={pills}
          busy={assistantBusy}
          t={t}
          onToggle={() => setAssistantOpen((prev) => !prev)}
          onClose={() => setAssistantOpen(false)}
          onSend={sendAssistantMessage}
          onResizeStart={(e) => startResize('ai', e)}
          onResizeReset={() => resetWidth('ai')}
          resizing={draggingResizer === 'ai'}
        />
      </div>

      <RowMenu
        pos={rowMenu?.pos ?? null}
        onStar={() => {
          if (rowMenu) toggleStar(rowMenu.mailId)
          setRowMenu(null)
        }}
        onMarkRead={() => {
          if (rowMenu) markAsRead(rowMenu.mailId)
          setRowMenu(null)
        }}
        onClassify={() => {
          if (rowMenu) {
            const m = messages.find((item) => item.id === rowMenu.mailId)
            if (m) setClassifyTarget(m)
          }
          setRowMenu(null)
        }}
        onAction={(msg) => {
          setRowMenu(null)
          notify(msg)
        }}
      />

      <CommandPalette
        open={cmdOpen}
        messages={messages}
        placeholder={t.cmdPlaceholder}
        onClose={() => setCmdOpen(false)}
        onNotify={notify}
        onOpenSettings={() => openSettings('llm')}
        onOpenScreening={() => setScreeningOpen(true)}
        onToggleTheme={toggleTheme}
        onSelectMail={pickMail}
        onSync={() => void handleSync(false)}
      />

      <ScreeningModal
        open={screeningOpen}
        tauriMode={tauriMode}
        messages={messages}
        onClose={() => setScreeningOpen(false)}
        onNotify={notify}
      />

      <SettingsModal
        open={settingsOpen}
        tab={settingsTab}
        langPref={langPref}
        t={t}
        accounts={coreAccounts}
        tauriMode={tauriMode}
        telemetryEnabled={telemetryEnabled}
        guideLinks={guideLinks}
        onTelemetryEnabledChange={handleTelemetryEnabledChange}
        onDetectProvider={async (email) => {
          if (!tauriMode) return null
          try {
            return await coreClient.detectProvider(email)
          } catch {
            return null
          }
        }}
        onAddAccount={async (args) => {
          try {
            await coreClient.connectAccount({
              email: args.email,
              display_name: args.display_name,
              password: args.password,
              save_credential: args.save_credential,
              provider_id: args.provider_id,
            })
            const statusRes = await coreClient.status()
            setCoreAccounts(statusRes.accounts || [])
            notify('邮箱账号已连接并验证')
          } catch (err) {
            const code = err instanceof CoreError ? err.code : 'account_connect_failed'
            notify(`连接账号失败：${code}`)
            throw err
          }
        }}
        onTestAccount={async (accountId) => {
          try {
            await coreClient.testAccount(accountId)
            notify('连接测试通过')
          } catch (err) {
            const code = err instanceof CoreError ? err.code : 'test_failed'
            notify(`连接测试失败：${code}`)
          }
        }}
        onDeleteAccount={async (accountId) => {
          try {
            await coreClient.deleteAccount(accountId)
            const statusRes = await coreClient.status()
            setCoreAccounts(statusRes.accounts || [])
            if (activeAccount === accountId) setActiveAccount(null)
            notify('邮箱账号已删除')
          } catch (err) {
            const code = err instanceof CoreError ? err.code : 'account_delete_failed'
            notify(`删除账号失败：${code}`)
          }
        }}
        onTabChange={setSettingsTab}
        onLangPrefChange={handleLangPrefChange}
        onClose={() => setSettingsOpen(false)}
        onNotify={notify}
      />

      <ClassifyModal
        mail={classifyTarget}
        busy={classifying}
        title={t.classifyTitle}
        alwaysApplyLabel={t.alwaysApplyRule}
        onConfirm={(m, cat, always) => void handleClassify(m, cat, always)}
        onClose={() => setClassifyTarget(null)}
      />

      <Toast message={toast} />
    </>
  )
}
