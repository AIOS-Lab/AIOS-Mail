import { useEffect, useRef, useState } from 'react'
import type { AssistantMessage } from '../types'
import { ClockIcon, CloseIcon, PaperclipIcon, PlusIcon, WingIcon } from './Icons'

interface AssistantPanelProps {
  open: boolean
  messages: AssistantMessage[]
  pills: string[]
  busy?: boolean
  t: Record<string, string>
  onToggle: () => void
  onClose: () => void
  onSend: (text: string) => void
  onResizeStart: (e: React.MouseEvent) => void
  onResizeReset: () => void
  resizing: boolean
}

export function AssistantPanel({
  open,
  messages,
  pills,
  busy = false,
  t,
  onToggle,
  onClose,
  onSend,
  onResizeStart,
  onResizeReset,
  resizing,
}: AssistantPanelProps) {
  const [input, setInput] = useState('')
  const chatRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (chatRef.current) {
      chatRef.current.scrollTop = chatRef.current.scrollHeight
    }
  }, [messages, open])

  const submit = () => {
    const trimmed = input.trim()
    if (!trimmed || busy) return
    setInput('')
    onSend(trimmed)
  }

  return (
    <>
      <div
        className={`resizer ${open ? '' : 'collapsed'} ${resizing ? 'dragging' : ''}`}
        title="拖动调整助手栏宽度（双击重置）"
        onMouseDown={onResizeStart}
        onDoubleClick={onResizeReset}
      />

      <aside className={`ai-sidebar ${open ? '' : 'collapsed'}`} aria-label={t.aiTitle}>
        <div className="ai-header">
          <div>
            <div className="ai-header-title">{t.aiTitle}</div>
            <div className="ai-header-sub">{t.aiSub}</div>
          </div>
          <button type="button" className="btn-ghost" onClick={onClose} title="收起" aria-label="收起">
            <CloseIcon size={14} />
          </button>
        </div>

        <div className="chat-area" ref={chatRef}>
          {messages.map((msg) => (
            <div key={msg.id} className={`msg ${msg.role === 'user' ? 'msg-user' : 'msg-assistant'}`}>
              <div className="msg-bubble">{msg.text}</div>
            </div>
          ))}
          {busy && (
            <div className="msg msg-assistant">
              <div className="msg-bubble" style={{ opacity: 0.7 }}>思考中…</div>
            </div>
          )}
        </div>

        <div className="ai-footer">
          <div className="chat-input-wrap">
            <input
              className="chat-input"
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') submit()
              }}
              placeholder={t.aiPlaceholder}
              disabled={busy}
            />
            <button type="button" className="btn-send" onClick={submit} disabled={busy}>
              {busy ? '…' : t.aiSend}
            </button>
          </div>
          <div className="quick-pills">
            {pills.slice(0, 3).map((text) => (
              <button key={text} type="button" className="pill-btn" onClick={() => onSend(text)} disabled={busy}>
                {text}
              </button>
            ))}
          </div>
        </div>
      </aside>

      <aside className="side-dock" aria-label="右侧工具栏">
        <button
          type="button"
          className={`dock-btn magnetic ${open ? 'active' : ''}`}
          onClick={onToggle}
          title="邮件助手（展开/收起）"
          aria-label="邮件助手"
        >
          <WingIcon size={17} ariaLabel="AIOS-Mail 助手" />
        </button>
        <button type="button" className="dock-btn future" title="附件与资料（预留）" aria-label="附件与资料（预留）" disabled>
          <PaperclipIcon size={16} />
        </button>
        <button type="button" className="dock-btn future" title="定时与提醒（预留）" aria-label="定时与提醒（预留）" disabled>
          <ClockIcon size={16} />
        </button>
        <button
          type="button"
          className="dock-btn future dock-btn-bottom"
          title="更多扩展（预留）"
          aria-label="更多扩展（预留）"
          disabled
        >
          <PlusIcon size={16} />
        </button>
      </aside>
    </>
  )
}
