import { useEffect, useRef, useState } from 'react'
import { coreClient, CoreError } from '../coreClient'
import type { CoreScreeningRow } from '../coreClient'
import type { MailMessage } from '../types'
import { BanIcon, CheckIcon, CloseIcon, EditIcon, RefreshIcon, SettingsIcon, StarIcon, TableIcon, TagIcon, ThemeIcon } from './Icons'

interface RowMenuProps {
  pos: { left: number; top: number } | null
  onAction: (msg: string) => void
  onStar: () => void
  onMarkRead: () => void
  onClassify: () => void
}

export function RowMenu({ pos, onAction, onStar, onMarkRead, onClassify }: RowMenuProps) {
  if (!pos) return null
  return (
    <div
      className="popover"
      style={{ left: pos.left, top: pos.top }}
      onClick={(e) => e.stopPropagation()}
    >
      <button type="button" className="pop-item" onClick={onStar}>
        <StarIcon size={13} />
        标记为重要
        <kbd>S</kbd>
      </button>
      <button type="button" className="pop-item" onClick={onMarkRead}>
        <CheckIcon size={13} />
        标为已读
        <kbd>E</kbd>
      </button>
      <button type="button" className="pop-item" onClick={onClassify}>
        <TagIcon size={13} />
        归类
      </button>
      <button type="button" className="pop-item" onClick={() => onAction('已静音该发件人')}>
        <BanIcon size={13} />
        静音此发件人
        <kbd>M</kbd>
      </button>
      <button type="button" className="pop-item" onClick={() => onAction('已生成回复草稿')}>
        <EditIcon size={13} />
        起草回复
        <kbd>R</kbd>
      </button>
    </div>
  )
}

interface CommandPaletteProps {
  open: boolean
  messages: MailMessage[]
  placeholder: string
  onClose: () => void
  onNotify: (msg: string) => void
  onOpenSettings: () => void
  onOpenScreening: () => void
  onToggleTheme: () => void
  onSelectMail: (mail: MailMessage) => void
  onSync: () => void
}

export function CommandPalette({
  open,
  messages,
  placeholder,
  onClose,
  onNotify: _onNotify,
  onOpenSettings,
  onOpenScreening,
  onToggleTheme,
  onSelectMail,
  onSync,
}: CommandPaletteProps) {
  const [query, setQuery] = useState('')
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (open) {
      setQuery('')
      requestAnimationFrame(() => inputRef.current?.focus())
    }
  }, [open])

  if (!open) return null

  const normalized = query.trim().toLowerCase()
  const matchedMail = normalized
    ? messages.filter((m) =>
        `${m.sender} ${m.subject} ${m.translatedSubject ?? ''} ${m.preview}`.toLowerCase().includes(normalized),
      )
    : []

  return (
    <div className="backdrop cmd-backdrop" onClick={onClose}>
      <div className="cmd-box" role="dialog" aria-modal="true" aria-label="命令面板" onClick={(e) => e.stopPropagation()}>
        <input
          ref={inputRef}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={placeholder}
        />
        <div className="cmd-list">
          {matchedMail.map((m) => (
            <button
              key={m.id}
              type="button"
              className="pop-item"
              onClick={() => {
                onSelectMail(m)
                onClose()
              }}
            >
              <span className={`dot dot-${m.dot}`} />
              <span>{m.subject}</span>
              <kbd>{m.sender}</kbd>
            </button>
          ))}
          <button
            type="button"
            className="pop-item"
            onClick={() => {
              onClose()
              onSync()
            }}
          >
            <RefreshIcon size={13} />
            立即同步全部邮箱
          </button>
          <button
            type="button"
            className="pop-item"
            onClick={() => {
              onClose()
              onOpenScreening()
            }}
          >
            <TableIcon size={13} />
            批量筛选并导出表格
          </button>
          <button
            type="button"
            className="pop-item"
            onClick={() => {
              onClose()
              onOpenSettings()
            }}
          >
            <SettingsIcon size={13} />
            打开设置中心
          </button>
          <button
            type="button"
            className="pop-item"
            onClick={() => {
              onClose()
              onToggleTheme()
            }}
          >
            <ThemeIcon size={13} />
            切换深色 / 浅色主题
          </button>
        </div>
      </div>
    </div>
  )
}

export function Toast({ message }: { message: string }) {
  if (!message) return null
  return <div className="toast" role="status">{message}</div>
}

export interface DraftConfirmData {
  draftId?: string
  to: string[]
  subject: string
  body: string
  accountId?: string
  replyToMessageId?: string
  isExistingDraft?: boolean
}

interface DraftConfirmModalProps {
  draft: DraftConfirmData | null
  sending?: boolean
  saving?: boolean
  onSaveDraft: (draft: DraftConfirmData) => void
  onConfirm: (draft: DraftConfirmData) => void
  onClose: () => void
}

function parseRecipients(raw: string): string[] {
  return raw
    .split(/[,;，；\s]+/)
    .map((s) => s.trim())
    .filter(Boolean)
}

export function DraftConfirmModal({
  draft,
  sending = false,
  saving = false,
  onSaveDraft,
  onConfirm,
  onClose,
}: DraftConfirmModalProps) {
  const [toInput, setToInput] = useState('')
  const [subject, setSubject] = useState('')
  const [body, setBody] = useState('')

  useEffect(() => {
    if (!draft) return
    setToInput(draft.to.join(', '))
    setSubject(draft.subject)
    setBody(draft.body)
  }, [draft])

  if (!draft) return null
  const busy = sending || saving
  const buildDraft = (): DraftConfirmData => ({
    ...draft,
    to: parseRecipients(toInput),
    subject: subject.trim(),
    body,
  })

  return (
    <div className="backdrop" onClick={onClose}>
      <div
        className="settings-panel"
        style={{ width: 'min(560px, calc(100vw - 32px))', height: 'auto', display: 'block', padding: '24px 28px', position: 'relative' }}
        role="dialog"
        aria-modal="true"
        aria-label="撰写 / 发送邮件"
        onClick={(e) => e.stopPropagation()}
      >
        <button type="button" className="settings-close" onClick={onClose} title="关闭" aria-label="关闭">
          <CloseIcon size={14} />
        </button>
        <div className="s-pane">
          <h3>{draft.replyToMessageId ? '回复邮件' : draft.isExistingDraft ? '编辑草稿' : '撰写邮件'}</h3>
          <p className="s-desc">可自由编辑收件人、主题与正文，支持先存为草稿或确认后直接发送。</p>
          <div className="s-field">
            <label>收件人</label>
            <input
              className="s-input"
              placeholder="name@example.com（多个邮箱用逗号分隔）"
              value={toInput}
              onChange={(e) => setToInput(e.target.value)}
            />
          </div>
          <div className="s-field">
            <label>主题</label>
            <input
              className="s-input"
              placeholder="邮件主题"
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
            />
          </div>
          <div className="s-field">
            <label>正文</label>
            <textarea
              className="s-input"
              rows={7}
              placeholder="输入邮件正文…"
              value={body}
              onChange={(e) => setBody(e.target.value)}
              style={{ resize: 'vertical', fontFamily: 'inherit' }}
            />
          </div>
          <div className="s-actions-end" style={{ marginTop: 14 }}>
            <button type="button" className="s-btn" onClick={onClose} disabled={busy}>
              取消
            </button>
            <button
              type="button"
              className="s-btn"
              onClick={() => onSaveDraft(buildDraft())}
              disabled={busy}
            >
              {saving ? '保存中…' : '存为草稿'}
            </button>
            <button
              type="button"
              className="s-btn primary"
              onClick={() => onConfirm(buildDraft())}
              disabled={busy}
            >
              {sending ? '发送中…' : '确认发送'}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}

interface ScreeningModalProps {
  open: boolean
  tauriMode: boolean
  messages: MailMessage[]
  onClose: () => void
  onNotify: (msg: string) => void
}

export function ScreeningModal({
  open,
  tauriMode,
  messages,
  onClose,
  onNotify,
}: ScreeningModalProps) {
  const [keywordsInput, setKeywordsInput] = useState('')
  const [rows, setRows] = useState<CoreScreeningRow[]>([])
  const [busy, setBusy] = useState(false)
  const [hasRun, setHasRun] = useState(false)

  if (!open) return null

  const runScreening = async () => {
    const keywords = keywordsInput
      .split(/[,，\s]+/)
      .map((s) => s.trim())
      .filter(Boolean)
    if (keywords.length === 0) {
      onNotify('请输入至少一个筛选关键词')
      return
    }
    setBusy(true)
    try {
      if (tauriMode) {
        const res = await coreClient.screeningRun({ keywords, limit: 50 })
        setRows(res.rows || [])
      } else {
        const matched = messages
          .filter((m) => {
            const hay = `${m.sender} ${m.subject} ${m.translatedSubject ?? ''} ${m.preview}`.toLowerCase()
            return keywords.some((k) => hay.includes(k.toLowerCase()))
          })
          .map((m) => ({
            message_id: m.id,
            sender: m.sender,
            subject: m.subject,
            matched_keywords: keywords.filter((k) =>
              `${m.sender} ${m.subject} ${m.preview}`.toLowerCase().includes(k.toLowerCase()),
            ),
            needs_review: true,
            evidence: m.preview,
          }))
        setRows(matched)
      }
      setHasRun(true)
    } catch (err) {
      const code = err instanceof CoreError ? err.code : 'screening_failed'
      onNotify(`筛选失败：${code}`)
    } finally {
      setBusy(false)
    }
  }

  const handleExport = async (fmt: 'xlsx' | 'csv' | 'md') => {
    if (rows.length === 0) {
      onNotify('当前没有可导出的匹配结果')
      return
    }
    if (!tauriMode) {
      onNotify(`演示模式：已准备导出 ${rows.length} 条记录为 .${fmt}`)
      return
    }
    setBusy(true)
    try {
      const filename = `screening_${Date.now()}.${fmt}`
      const res = await coreClient.screeningExport({
        rows,
        output_path: filename,
        fmt,
      })
      onNotify(`已导出：${res.output_path || filename}`)
    } catch (err) {
      const code = err instanceof CoreError ? err.code : 'export_failed'
      onNotify(`导出失败：${code}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="backdrop" onClick={onClose}>
      <div
        className="settings-panel"
        style={{ width: 'min(640px, calc(100vw - 32px))', height: 'auto', maxHeight: '80vh', overflowY: 'auto', display: 'block', padding: '24px 28px', position: 'relative' }}
        role="dialog"
        aria-modal="true"
        aria-label="批量筛选并导出表格"
        onClick={(e) => e.stopPropagation()}
      >
        <button type="button" className="settings-close" onClick={onClose} title="关闭" aria-label="关闭">
          <CloseIcon size={14} />
        </button>
        <div className="s-pane">
          <h3>批量筛选并导出表格</h3>
          <p className="s-desc">按关键词筛选本地邮件，保留匹配结果并标记「待人工复核」，支持导出为 .xlsx / .csv / .md。</p>
          <div className="s-field" style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <input
              className="s-input"
              value={keywordsInput}
              placeholder="输入关键词（空格或逗号分隔）"
              onChange={(e) => setKeywordsInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void runScreening()
              }}
            />
            <button type="button" className="s-btn primary" disabled={busy} onClick={() => void runScreening()}>
              {busy ? '筛选中…' : '开始筛选'}
            </button>
          </div>

          {hasRun && (
            <div style={{ marginTop: 12 }}>
              {rows.length === 0 ? (
                <div className="s-note">未找到匹配的邮件。</div>
              ) : (
                rows.map((r, idx) => (
                  <div key={String(r.message_id || idx)} className="s-row">
                    <div>
                      <strong>{String(r.subject || '(无主题)')}</strong>
                      <small>{String(r.sender || '未知发件人')} · {Array.isArray(r.matched_keywords) ? r.matched_keywords.join(', ') : ''}</small>
                    </div>
                    <span className="s-usage">{r.needs_review !== false ? '待人工复核' : '已核对'}</span>
                  </div>
                ))
              )}
            </div>
          )}

          <div className="s-actions-end" style={{ marginTop: 16 }}>
            <button type="button" className="s-btn" disabled={busy || rows.length === 0} onClick={() => void handleExport('xlsx')}>
              导出 .xlsx
            </button>
            <button type="button" className="s-btn" disabled={busy || rows.length === 0} onClick={() => void handleExport('csv')}>
              导出 .csv
            </button>
            <button type="button" className="s-btn" disabled={busy || rows.length === 0} onClick={() => void handleExport('md')}>
              导出 .md
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}

export type ClassifyCategory = 'inbox' | 'security' | 'folded' | 'junk'

interface ClassifyModalProps {
  mail: MailMessage | null
  busy?: boolean
  title: string
  alwaysApplyLabel: string
  onConfirm: (mail: MailMessage, category: ClassifyCategory, alwaysApply: boolean) => void
  onClose: () => void
}

const CLASSIFY_OPTIONS: { id: ClassifyCategory; label: string }[] = [
  { id: 'inbox', label: '收件箱' },
  { id: 'security', label: '安全与验证码' },
  { id: 'folded', label: '已折叠通知' },
  { id: 'junk', label: '垃圾邮件' },
]

export function ClassifyModal({
  mail,
  busy = false,
  title,
  alwaysApplyLabel,
  onConfirm,
  onClose,
}: ClassifyModalProps) {
  const [category, setCategory] = useState<ClassifyCategory>('inbox')
  const [alwaysApply, setAlwaysApply] = useState(false)

  useEffect(() => {
    if (!mail) return
    const init: ClassifyCategory =
      mail.folder === 'security' || mail.folder === 'folded' || mail.folder === 'junk'
        ? mail.folder
        : 'inbox'
    setCategory(init)
    setAlwaysApply(false)
  }, [mail])

  if (!mail) return null

  return (
    <div className="backdrop" onClick={onClose}>
      <div
        className="settings-panel"
        style={{ width: 'min(440px, calc(100vw - 32px))', height: 'auto', display: 'block', padding: '24px 28px', position: 'relative' }}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onClick={(e) => e.stopPropagation()}
      >
        <button type="button" className="settings-close" onClick={onClose} title="关闭" aria-label="关闭">
          <CloseIcon size={14} />
        </button>
        <div className="s-pane">
          <h3>{title}</h3>
          <p className="s-desc" style={{ marginBottom: 14 }}>
            <strong style={{ color: 'var(--text-primary)' }}>{mail.subject}</strong>
            <br />
            <span>{mail.sender}</span>
          </p>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginBottom: 14 }}>
            {CLASSIFY_OPTIONS.map((opt) => (
              <label
                key={opt.id}
                className="s-row"
                style={{ cursor: 'pointer', margin: 0, padding: '8px 12px', borderRadius: 8 }}
              >
                <span>{opt.label}</span>
                <input
                  type="radio"
                  name="classify-category"
                  checked={category === opt.id}
                  onChange={() => setCategory(opt.id)}
                />
              </label>
            ))}
          </div>

          <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, cursor: 'pointer', marginBottom: 16 }}>
            <input
              type="checkbox"
              checked={alwaysApply}
              onChange={(e) => setAlwaysApply(e.target.checked)}
            />
            <span>{alwaysApplyLabel}</span>
          </label>

          <div className="s-actions-end">
            <button type="button" className="s-btn" onClick={onClose} disabled={busy}>
              取消
            </button>
            <button
              type="button"
              className="s-btn primary"
              onClick={() => onConfirm(mail, category, alwaysApply)}
              disabled={busy}
            >
              {busy ? '处理中…' : '确认归类'}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
