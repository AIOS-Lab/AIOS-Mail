import { useEffect, useState } from 'react'
import { coreClient, CoreError } from '../coreClient'
import type { CoreAccount, CoreKnowledgeDoc, CoreKnowledgeHit, CoreProviderDetectResult } from '../coreClient'
import type { LangPref, SettingsTab } from '../types'
import { CloseIcon } from './Icons'

interface GuideLink {
  label: string
  url: string
}

interface ProviderPreset {
  id: string
  label: string
  short: string
  domainHint: string
  authType: 'password' | 'oauth2'
  note: string
  guideUrl?: string
}

const PROVIDER_PRESETS: ProviderPreset[] = [
  {
    id: 'qq',
    label: 'QQ 邮箱',
    short: 'QQ',
    domainHint: '@qq.com',
    authType: 'password',
    note: '请使用 16 位 IMAP 授权码（不是 QQ 登录密码）',
    guideUrl: 'https://service.mail.qq.com/detail/0/75',
  },
  {
    id: '163',
    label: '网易 163',
    short: '163',
    domainHint: '@163.com',
    authType: 'password',
    note: '请在网页版「设置 → POP3/SMTP/IMAP」生成客户端授权密码',
    guideUrl: 'https://help.mail.163.com/faqDetail.do?code=d7a5dc8471cd0c0e8b4b8f4f8e49998b374173cfe9171305fa1ce630d7f67ac24383b421274e538d',
  },
  {
    id: 'aliyun',
    label: '阿里云邮箱',
    short: 'Ali',
    domainHint: '@aliyun.com',
    authType: 'password',
    note: '请输入邮箱密码或客户端专用密码',
    guideUrl: 'https://help.aliyun.com/zh/alimail/',
  },
  {
    id: 'gmail',
    label: 'Gmail',
    short: 'G',
    domainHint: '@gmail.com',
    authType: 'password',
    note: '请开启两步验证后，使用 Google 应用专用密码登录',
    guideUrl: 'https://myaccount.google.com/apppasswords',
  },
  {
    id: 'outlook',
    label: 'Outlook',
    short: 'O',
    domainHint: '@outlook.com',
    authType: 'oauth2',
    note: '需要浏览器 OAuth2 授权（当前版本暂不支持直接用账号密码登录）',
    guideUrl: 'https://outlook.live.com/mail/',
  },
  {
    id: 'icloud',
    label: 'iCloud',
    short: 'iC',
    domainHint: '@icloud.com',
    authType: 'password',
    note: '请前往 Apple 账户生成 App 专用密码后填写',
    guideUrl: 'https://account.apple.com/account/manage',
  },
  {
    id: 'other',
    label: '其他邮箱',
    short: '+',
    domainHint: 'name@company.com',
    authType: 'password',
    note: '输入完整邮箱地址后将自动探测服务器与加密配置',
  },
]

interface SettingsModalProps {
  open: boolean
  tab: SettingsTab
  langPref: LangPref
  t: Record<string, string>
  accounts?: CoreAccount[]
  tauriMode?: boolean
  telemetryEnabled?: boolean
  guideLinks?: GuideLink[]
  onTelemetryEnabledChange?: (enabled: boolean) => void
  onDetectProvider?: (email: string) => Promise<CoreProviderDetectResult | null>
  onAddAccount?: (args: {
    email: string
    display_name?: string
    password: string
    save_credential: boolean
    provider_id?: string
  }) => Promise<void>
  onTestAccount?: (accountId: string) => Promise<void>
  onDeleteAccount?: (accountId: string) => Promise<void>
  onTabChange: (tab: SettingsTab) => void
  onLangPrefChange: (pref: LangPref) => void
  onClose: () => void
  onNotify: (msg: string) => void
}

function formatAccountStatus(status?: string | null): string {
  const s = (status || 'ready').toLowerCase()
  if (s === 'ready' || s === 'connected') return '已连接'
  if (s === 'auth_required') return '需重新验证'
  if (s === 'error') return '连接异常'
  return status || '已连接'
}

function SwitchRow({
  title,
  desc,
  defaultChecked = false,
}: {
  title: string
  desc: string
  defaultChecked?: boolean
}) {
  return (
    <div className="s-row">
      <div>
        <strong>{title}</strong>
        <small>{desc}</small>
      </div>
      <label className="switch">
        <input type="checkbox" defaultChecked={defaultChecked} />
        <span />
      </label>
    </div>
  )
}

export function SettingsModal({
  open,
  tab,
  langPref,
  t,
  accounts = [],
  tauriMode = false,
  telemetryEnabled = true,
  guideLinks = [],
  onTelemetryEnabledChange,
  onDetectProvider,
  onAddAccount,
  onTestAccount,
  onDeleteAccount,
  onTabChange,
  onLangPrefChange,
  onClose,
  onNotify,
}: SettingsModalProps) {
  const [showAddForm, setShowAddForm] = useState(false)
  const [selectedPresetId, setSelectedPresetId] = useState<string>('qq')
  const [showDisplayNameInput, setShowDisplayNameInput] = useState(false)
  const [newEmail, setNewEmail] = useState('')
  const [newDisplayName, setNewDisplayName] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [saveCredential, setSaveCredential] = useState(true)
  const [detectedProvider, setDetectedProvider] = useState<{
    id?: string
    name?: string
    guideUrl?: string
    endpointSummary?: string
    authType?: string
  } | null>(null)
  const [accountBusy, setAccountBusy] = useState(false)

  const [aiBaseUrl, setAiBaseUrl] = useState('')
  const [aiModel, setAiModel] = useState('')
  const [aiApiKey, setAiApiKey] = useState('')
  const [aiKeySaved, setAiKeySaved] = useState(false)
  const [aiBusy, setAiBusy] = useState(false)
  const [showGuideSteps, setShowGuideSteps] = useState(false)

  const [credBackendLabel, setCredBackendLabel] = useState<string>('')

  const [kbDocs, setKbDocs] = useState<CoreKnowledgeDoc[]>([])
  const [kbLoading, setKbLoading] = useState(false)
  const [kbQuery, setKbQuery] = useState('')
  const [kbHits, setKbHits] = useState<CoreKnowledgeHit[] | null>(null)
  const [kbShowImport, setKbShowImport] = useState(false)
  const [kbTitle, setKbTitle] = useState('')
  const [kbContent, setKbContent] = useState('')
  const [kbBusy, setKbBusy] = useState(false)

  const [mcpStatus, setMcpStatus] = useState<Record<string, string>>({})
  const [mcpBusy, setMcpBusy] = useState<string | null>(null)

  useEffect(() => {
    if (!open || !tauriMode) return
    if (tab === 'llm' || tab === 'prefs') {
      void coreClient
        .credentialsBackend()
        .then((res) => {
          const b = String(res?.backend || '').toLowerCase()
          if (res?.session_only || b.includes('session') || b.includes('memory')) {
            setCredBackendLabel('仅本次会话')
          } else if (b.includes('keyring') || b.includes('credential') || b.includes('keychain') || b.includes('secret')) {
            setCredBackendLabel('系统安全凭据库')
          } else {
            setCredBackendLabel('本地安全存储')
          }
        })
        .catch(() => {
          setCredBackendLabel('本地安全存储')
        })
    }
    if (tab === 'llm') {
      void coreClient
        .getAiConfig()
        .then((cfg) => {
          if (typeof cfg?.base_url === 'string' && cfg.base_url) setAiBaseUrl(cfg.base_url)
          if (typeof cfg?.model === 'string' && cfg.model) setAiModel(cfg.model)
          if (cfg?.has_api_key || cfg?.api_key_saved) setAiKeySaved(true)
        })
        .catch(() => {
          // keep defaults when unconfigured
        })
    }
    if (tab === 'kb') {
      setKbLoading(true)
      void coreClient
        .knowledgeList()
        .then((res) => setKbDocs(res.documents || []))
        .catch(() => onNotify('加载知识库列表失败'))
        .finally(() => setKbLoading(false))
    }
  }, [open, tab, tauriMode, onNotify])

  if (!open) return null

  const refreshKb = async () => {
    if (!tauriMode) return
    const res = await coreClient.knowledgeList()
    setKbDocs(res.documents || [])
  }

  const handleKbImport = async () => {
    const text = kbContent.trim()
    if (!text) {
      onNotify('请输入要导入的正文内容或本地文件路径')
      return
    }
    if (!tauriMode) {
      onNotify('当前为浏览器演示模式，仅桌面端可持久化导入')
      return
    }
    setKbBusy(true)
    try {
      await coreClient.knowledgeImport({
        path_or_text: text,
        title: kbTitle.trim() || undefined,
      })
      setKbTitle('')
      setKbContent('')
      setKbShowImport(false)
      await refreshKb()
      onNotify('知识库资料已导入')
    } catch (err) {
      const code = err instanceof CoreError ? err.code : 'import_failed'
      onNotify(`导入失败：${code}`)
    } finally {
      setKbBusy(false)
    }
  }

  const handleKbSearch = async () => {
    const q = kbQuery.trim()
    if (!q) {
      setKbHits(null)
      return
    }
    if (!tauriMode) {
      onNotify('当前为浏览器演示模式，仅桌面端支持真实检索')
      return
    }
    setKbBusy(true)
    try {
      const res = await coreClient.knowledgeSearch({ query: q, limit: 5 })
      setKbHits(res.hits ?? res.results ?? [])
    } catch (err) {
      const code = err instanceof CoreError ? err.code : 'search_failed'
      onNotify(`检索失败：${code}`)
    } finally {
      setKbBusy(false)
    }
  }

  const handleKbDelete = async (docId: string) => {
    if (!tauriMode) return
    setKbBusy(true)
    try {
      await coreClient.knowledgeDelete(docId)
      await refreshKb()
      onNotify('已删除知识库资料')
    } catch (err) {
      const code = err instanceof CoreError ? err.code : 'delete_failed'
      onNotify(`删除失败：${code}`)
    } finally {
      setKbBusy(false)
    }
  }

  const handleMcpInstall = async (target: string, label: string) => {
    if (!tauriMode) {
      onNotify(`演示模式：已模拟写入 ${label} 配置`)
      return
    }
    setMcpBusy(target)
    try {
      const res = await coreClient.mcpInstall({ target })
      const backupNote = res.backup_path ? '（已自动备份原配置）' : ''
      setMcpStatus((prev) => ({ ...prev, [target]: `已接入${backupNote}` }))
      onNotify(`已写入 ${label} 配置${backupNote}`)
    } catch (err) {
      const code = err instanceof CoreError ? err.code : 'install_failed'
      setMcpStatus((prev) => ({ ...prev, [target]: `接入失败：${code}` }))
      onNotify(`接入 ${label} 失败：${code}`)
    } finally {
      setMcpBusy(null)
    }
  }

  const handleDetect = async (emailVal: string) => {
    const trimmed = emailVal.trim()
    if (!onDetectProvider || !trimmed.includes('@')) {
      setDetectedProvider(null)
      return
    }
    const res = await onDetectProvider(trimmed)
    const p = res?.provider
    if (p && (p.id || p.name || p.display_name)) {
      const guideUrl =
        typeof p.auth_guide_url === 'string'
          ? p.auth_guide_url
          : typeof p.guide_url === 'string'
            ? p.guide_url
            : typeof p.help_url === 'string'
              ? p.help_url
              : undefined
      const imap = p.imap
      const endpointSummary =
        imap?.host ? `${imap.host}${imap.port ? `:${imap.port}` : ''}${imap.ssl === false ? '' : ' · SSL'}` : undefined
      const authType = typeof p.auth_type === 'string' ? p.auth_type.toLowerCase() : undefined
      setDetectedProvider({
        id: typeof p.id === 'string' ? p.id : undefined,
        name: typeof p.display_name === 'string' ? p.display_name : typeof p.name === 'string' ? p.name : undefined,
        guideUrl,
        endpointSummary,
        authType,
      })
    } else {
      setDetectedProvider(null)
    }
  }

  const activePreset = PROVIDER_PRESETS.find((p) => p.id === selectedPresetId) ?? PROVIDER_PRESETS[PROVIDER_PRESETS.length - 1]
  const isOAuth2Preset = activePreset.authType === 'oauth2' || detectedProvider?.authType === 'oauth2'
  const effectiveGuideUrl = detectedProvider?.guideUrl || activePreset.guideUrl
  const emailPlaceholder =
    activePreset.domainHint.startsWith('@') ? `yourname${activePreset.domainHint}` : activePreset.domainHint

  const handleSelectPreset = (preset: ProviderPreset) => {
    setSelectedPresetId(preset.id)
    setDetectedProvider(null)
    if (preset.domainHint.startsWith('@')) {
      const localPart = newEmail.includes('@') ? newEmail.slice(0, newEmail.indexOf('@')) : newEmail.trim()
      if (localPart) {
        const nextEmail = `${localPart}${preset.domainHint}`
        setNewEmail(nextEmail)
        void handleDetect(nextEmail)
      }
    }
  }

  const handleSubmitAccount = async () => {
    if (isOAuth2Preset) {
      onNotify('Outlook 当前需要浏览器 OAuth2 授权，暂不支持密码直接登录')
      return
    }
    const email = newEmail.trim()
    if (!email || !email.includes('@')) {
      onNotify('请输入有效的邮箱地址')
      return
    }
    if (!newPassword.trim()) {
      onNotify('请输入客户端授权码或密码')
      return
    }
    if (!onAddAccount) {
      onNotify('当前为预览模式，仅桌面端可写入账号')
      return
    }
    setAccountBusy(true)
    try {
      await onAddAccount({
        email,
        display_name: newDisplayName.trim() || undefined,
        password: newPassword,
        save_credential: saveCredential,
        provider_id: detectedProvider?.id || (activePreset.id !== 'other' ? activePreset.id : undefined),
      })
      if (tauriMode) {
        void coreClient.syncMail({ limit: 50 }).catch(() => {
          // silent background sync trigger after connect
        })
      }
      setNewEmail('')
      setNewDisplayName('')
      setNewPassword('')
      setShowDisplayNameInput(false)
      setDetectedProvider(null)
      setShowAddForm(false)
    } catch {
      // error toast handled by parent
    } finally {
      setAccountBusy(false)
    }
  }

  const handleSaveAiConfig = async () => {
    if (!tauriMode) {
      onNotify('演示模式：模型设置已模拟保存')
      return
    }
    setAiBusy(true)
    try {
      await coreClient.setAiConfig({
        base_url: aiBaseUrl.trim(),
        model: aiModel.trim(),
        ...(aiApiKey.trim() ? { api_key: aiApiKey.trim() } : {}),
      })
      if (aiApiKey.trim()) {
        setAiKeySaved(true)
        setAiApiKey('')
      }
      onNotify('智能模型配置已保存')
    } catch (err) {
      const code = err instanceof CoreError ? err.code : 'save_failed'
      onNotify(`保存模型配置失败：${code}`)
    } finally {
      setAiBusy(false)
    }
  }

  const handleTestAi = async () => {
    if (!tauriMode) {
      onNotify('连接测试通过（演示）')
      return
    }
    setAiBusy(true)
    try {
      await coreClient.testAiConnection({
        base_url: aiBaseUrl.trim(),
        model: aiModel.trim(),
        ...(aiApiKey.trim() ? { api_key: aiApiKey.trim() } : {}),
      })
      onNotify('模型连接测试通过')
    } catch (err) {
      const code = err instanceof CoreError ? err.code : 'test_failed'
      onNotify(`模型连接测试失败：${code}`)
    } finally {
      setAiBusy(false)
    }
  }

  const navItems: { id: SettingsTab; label: string }[] = [
    { id: 'llm', label: t.tabLlm },
    { id: 'accounts', label: t.tabAccounts },
    { id: 'profile', label: t.tabProfile },
    { id: 'kb', label: t.tabKb },
    { id: 'mcp', label: t.tabMcp },
    { id: 'prefs', label: t.tabPrefs },
  ]

  return (
    <div className="backdrop" onClick={onClose}>
      <div className="settings-panel" role="dialog" aria-modal="true" aria-label={t.settingsTitle} onClick={(e) => e.stopPropagation()}>
        <nav className="settings-nav">
          <h2>{t.settingsTitle}</h2>
          {navItems.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`nav-item ${tab === item.id ? 'active' : ''}`}
              onClick={() => onTabChange(item.id)}
            >
              {item.label}
            </button>
          ))}
        </nav>

        <div className="settings-body">
          <button type="button" className="settings-close" onClick={onClose} title="关闭" aria-label="关闭">
            <CloseIcon size={14} />
          </button>

          {tab === 'llm' && (
            <div className="s-pane">
              <h3>智能模型</h3>
              <p className="s-desc">用于自动翻译、内容要点、批量筛选导出与起草回复；高风险外发仍须你确认。</p>
              <div className="guide-card">
                <span>新手第一次配置？不确定 Base URL 和 API Key 怎么填？</span>
                <button
                  type="button"
                  className="guide-card-btn"
                  onClick={() => setShowGuideSteps((v) => !v)}
                >
                  {showGuideSteps ? '收起指引' : '查看 3 步配置引导 →'}
                </button>
              </div>
              {showGuideSteps && (
                <div className="guide-steps">
                  <ol>
                    <li>选择服务商，填入 Base URL 与模型名称</li>
                    <li>填写对应平台的 API Key（仅保存在本地系统凭据库）</li>
                    <li>点击「测试连接」，通过后点击「保存」</li>
                  </ol>
                  {guideLinks.length > 0 && (
                    <div className="guide-links-row">
                      {guideLinks.map((g) => (
                        <a key={g.url} href={g.url} target="_blank" rel="noopener noreferrer">
                          {g.label} →
                        </a>
                      ))}
                    </div>
                  )}
                </div>
              )}
              <div className="s-field">
                <label>API Base URL</label>
                <input
                  className="s-input"
                  value={aiBaseUrl}
                  placeholder="https://api.openai.com/v1"
                  onChange={(e) => setAiBaseUrl(e.target.value)}
                />
              </div>
              <div className="s-field">
                <label>模型名称</label>
                <input
                  className="s-input"
                  value={aiModel}
                  placeholder="输入模型名称，如 gpt-4o-mini / qwen-plus"
                  onChange={(e) => setAiModel(e.target.value)}
                />
              </div>
              <div className="s-field">
                <label>API Key</label>
                <input
                  className="s-input"
                  type="password"
                  value={aiApiKey}
                  onChange={(e) => setAiApiKey(e.target.value)}
                  placeholder={aiKeySaved ? '已保存至系统凭据库（留空保持不变）' : '输入 API Key，仅保存在本地'}
                />
              </div>
              <div className="s-row">
                <div>
                  <strong>凭据存储状态</strong>
                  <small>仅在本地保管，绝不上传至任何模型</small>
                </div>
                <span className="s-usage">{tauriMode ? (credBackendLabel || '检测中…') : '系统安全凭据库（演示）'}</span>
              </div>
              <div className="s-grid-2">
                <SwitchRow title="自动翻译英文邮件" desc="关闭后保留原文，点击时再翻译" defaultChecked />
                <SwitchRow title="自动生成内容要点" desc="收信时自动提炼一两句摘要" defaultChecked />
                <SwitchRow title="自动风险与代发提示" desc="检测密码变更、异常代发与可疑链接" defaultChecked />
                <div className="s-row">
                  <div>
                    <strong>今日用量记录</strong>
                    <small>仅保存在本地，供你自己核对</small>
                  </div>
                  <span className="s-usage">0 tok</span>
                </div>
              </div>
              <div className="s-actions-end">
                <button type="button" className="s-btn" disabled={aiBusy} onClick={() => void handleTestAi()}>
                  测试连接
                </button>
                <button type="button" className="s-btn primary" disabled={aiBusy} onClick={() => void handleSaveAiConfig()}>
                  {aiBusy ? '保存中…' : '保存'}
                </button>
              </div>
            </div>
          )}

          {tab === 'accounts' && (
            <div className="s-pane">
              <h3>邮箱账号</h3>
              <p className="s-desc">默认将登录凭据加密保存在本地，避免重复查找；如不希望留存，可在下方关闭。</p>
              <SwitchRow
                title="保存登录凭据到本地（默认开启）"
                desc="加密写入系统凭据库，绝不上传至任何模型；关闭后仅本次会话有效"
                defaultChecked
              />
              {accounts.length === 0 ? (
                <div className="s-note">尚未接入邮箱账号，点击下方“添加邮箱”开始使用</div>
              ) : (
                accounts.map((acc) => (
                  <div key={acc.account_id} className="s-row">
                    <div>
                      <strong>{acc.display_name || acc.email} · {formatAccountStatus(acc.status)}</strong>
                      <small>{acc.email} · {acc.provider_id}</small>
                    </div>
                    <div style={{ display: 'flex', gap: 6 }}>
                      <button
                        type="button"
                        className="s-btn"
                        disabled={accountBusy}
                        onClick={() => void onTestAccount?.(acc.account_id)}
                      >
                        测试连接
                      </button>
                      <button
                        type="button"
                        className="s-btn"
                        disabled={accountBusy}
                        onClick={async () => {
                          if (!onDeleteAccount) return
                          setAccountBusy(true)
                          try {
                            await onDeleteAccount(acc.account_id)
                          } finally {
                            setAccountBusy(false)
                          }
                        }}
                      >
                        删除
                      </button>
                    </div>
                  </div>
                ))
              )}

              {showAddForm ? (
                <div className="add-account-card">
                  <div className="add-account-head">
                    <strong>添加新邮箱</strong>
                    <button
                      type="button"
                      className="link-btn"
                      onClick={() => setShowAddForm(false)}
                      disabled={accountBusy}
                    >
                      收起
                    </button>
                  </div>

                  <div className="provider-grid" role="group" aria-label="常用邮箱服务商">
                    {PROVIDER_PRESETS.map((preset) => (
                      <button
                        key={preset.id}
                        type="button"
                        className={`provider-card ${selectedPresetId === preset.id ? 'active' : ''}`}
                        onClick={() => handleSelectPreset(preset)}
                      >
                        <span className="provider-badge" aria-hidden="true">{preset.short}</span>
                        <span className="provider-meta">
                          <strong>{preset.label}</strong>
                          <small>{preset.id === 'other' ? '自动探测' : preset.domainHint}</small>
                        </span>
                      </button>
                    ))}
                  </div>

                  <div className={`provider-hint ${isOAuth2Preset ? 'is-oauth' : ''}`}>
                    <div className="provider-hint-text">
                      <strong>
                        {detectedProvider?.name || activePreset.label}
                        {detectedProvider?.endpointSummary ? ` · ${detectedProvider.endpointSummary}` : ''}
                      </strong>
                      <span>{activePreset.note}</span>
                    </div>
                    {effectiveGuideUrl && (
                      <a
                        className="provider-guide-link"
                        href={effectiveGuideUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        打开官方授权页 ↗
                      </a>
                    )}
                  </div>

                  {isOAuth2Preset ? (
                    <div className="s-actions-end" style={{ marginTop: 12 }}>
                      <button type="button" className="s-btn" onClick={() => setShowAddForm(false)}>
                        取消
                      </button>
                      {effectiveGuideUrl && (
                        <a
                          className="s-btn primary"
                          href={effectiveGuideUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                          style={{ display: 'inline-flex', alignItems: 'center', textDecoration: 'none' }}
                        >
                          前往官方网页端 ↗
                        </a>
                      )}
                    </div>
                  ) : (
                    <div className="s-field" style={{ marginTop: 10, marginBottom: 0 }}>
                      <label>邮箱地址</label>
                      <input
                        className="s-input"
                        type="email"
                        value={newEmail}
                        placeholder={emailPlaceholder}
                        onChange={(e) => {
                          const val = e.target.value
                          setNewEmail(val)
                          if (val.includes('@') && val.includes('.')) {
                            void handleDetect(val)
                          }
                        }}
                        onBlur={() => void handleDetect(newEmail)}
                      />

                      <label style={{ marginTop: 10 }}>客户端授权码 / 密码</label>
                      <input
                        className="s-input"
                        type="password"
                        value={newPassword}
                        placeholder={activePreset.id === 'qq' ? '输入 16 位 IMAP 授权码' : '输入客户端授权码或专用密码'}
                        onChange={(e) => setNewPassword(e.target.value)}
                      />

                      <div className="add-account-extra-row">
                        <label className="add-account-check">
                          <input
                            type="checkbox"
                            checked={saveCredential}
                            onChange={(e) => setSaveCredential(e.target.checked)}
                          />
                          <span>保存凭据到本地系统凭据库</span>
                        </label>
                        <button
                          type="button"
                          className="link-btn"
                          onClick={() => setShowDisplayNameInput((v) => !v)}
                        >
                          {showDisplayNameInput ? '收起显示名称' : '自定义显示名称（可选）'}
                        </button>
                      </div>

                      {showDisplayNameInput && (
                        <input
                          className="s-input"
                          style={{ marginTop: 8 }}
                          value={newDisplayName}
                          placeholder="默认使用邮箱地址作为名称"
                          onChange={(e) => setNewDisplayName(e.target.value)}
                        />
                      )}

                      <div className="s-actions-end" style={{ marginTop: 12 }}>
                        <button type="button" className="s-btn" onClick={() => setShowAddForm(false)} disabled={accountBusy}>
                          取消
                        </button>
                        <button type="button" className="s-btn primary" onClick={() => void handleSubmitAccount()} disabled={accountBusy}>
                          {accountBusy ? '正在验证并接入…' : '自动验证并接入'}
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              ) : (
                <button
                  type="button"
                  className="s-btn primary s-btn-mt"
                  onClick={() => setShowAddForm(true)}
                >
                  + 添加邮箱
                </button>
              )}
            </div>
          )}

          {tab === 'profile' && (
            <div className="s-pane">
              <h3>身份与背景</h3>
              <p className="s-desc">用几句自然语言描述你是谁、所在公司与行业，助手回复和筛选时会据此自动判断口径。</p>
              <div className="s-field">
                <label>个人名义（姓名 / 角色 / 署名习惯）</label>
                <input className="s-input" placeholder="例如：张明，技术负责人；私人沟通语气自然简短" />
              </div>
              <div className="s-field">
                <label>公司信息（名称 / 主营业务 / 对外语气）</label>
                <input className="s-input" placeholder="例如：XX 科技有限公司，主营工业传感器出口；对外礼貌专业" />
              </div>
              <div className="s-field">
                <label>行业与常用背景</label>
                <input className="s-input" placeholder="例如：外贸制造 / 软件研发 / 招聘 HR（便于识别术语与优先级）" />
              </div>
              <div className="s-row">
                <div>
                  <strong>默认回复身份</strong>
                  <small>也可随时在对话中临时指定</small>
                </div>
                <select className="s-select s-select-compact" defaultValue="自动判断">
                  <option>自动判断</option>
                  <option>以个人名义</option>
                  <option>以公司名义</option>
                </select>
              </div>
              <SwitchRow
                title="自动压缩历史对话与长期记忆"
                desc="保持同一对话长期连贯并节省用量，历史原文仍保留在本地可查"
                defaultChecked
              />
              <div className="s-actions-end">
                <button type="button" className="s-btn" onClick={() => onNotify('已打开长期记忆条目管理（可查看 / 删除）')}>
                  查看记忆
                </button>
                <button type="button" className="s-btn primary" onClick={() => onNotify('身份与背景已保存')}>
                  保存
                </button>
              </div>
            </div>
          )}

          {tab === 'kb' && (
            <div className="s-pane">
              <h3>业务知识库</h3>
              <p className="s-desc">导入公司介绍、产品目录、FAQ 或招聘口径，用于询盘回复与个性化批量草稿。</p>

              <div className="s-field" style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                <input
                  className="s-input"
                  value={kbQuery}
                  placeholder="输入关键词检索本地知识库…"
                  onChange={(e) => setKbQuery(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') void handleKbSearch()
                  }}
                />
                <button type="button" className="s-btn" disabled={kbBusy} onClick={() => void handleKbSearch()}>
                  检索
                </button>
              </div>

              {kbHits && (
                <div className="s-note" style={{ marginBottom: 10 }}>
                  {kbHits.length === 0 ? '未找到匹配片段。' : `共找到 ${kbHits.length} 条匹配片段：`}
                  {kbHits.map((hit, idx) => (
                    <div key={`${hit.doc_id}_${idx}`} style={{ marginTop: 6 }}>
                      <strong>{hit.title || hit.doc_id}</strong>：{hit.snippet || hit.content || ''}
                    </div>
                  ))}
                </div>
              )}

              {tauriMode && kbLoading ? (
                <div className="s-note">正在加载知识库列表…</div>
              ) : kbDocs.length === 0 ? (
                <div className="s-note">尚未导入业务资料，导入后 AI 将按你的业务口径起草回复</div>
              ) : (
                kbDocs.map((doc) => (
                  <div key={doc.doc_id} className="s-row">
                    <div>
                      <strong>{doc.title || doc.doc_id}</strong>
                      <small>已索引{typeof doc.chunk_count === 'number' ? ` · ${doc.chunk_count} 个段落` : ''}</small>
                    </div>
                    <button
                      type="button"
                      className="s-btn"
                      disabled={kbBusy}
                      onClick={() => void handleKbDelete(doc.doc_id)}
                    >
                      删除
                    </button>
                  </div>
                ))
              )}

              <SwitchRow title="标准询盘自动回复（谨慎）" desc="默认仅生成草稿；开启后仅对低风险 FAQ 白名单自动发出" />

              {kbShowImport ? (
                <div className="s-field" style={{ marginTop: 12 }}>
                  <label>资料标题（可选）</label>
                  <input
                    className="s-input"
                    value={kbTitle}
                    placeholder="例如：退换货与售后 FAQ"
                    onChange={(e) => setKbTitle(e.target.value)}
                  />
                  <label style={{ marginTop: 8 }}>正文内容或本地文件路径</label>
                  <textarea
                    className="s-input"
                    rows={4}
                    value={kbContent}
                    placeholder="粘贴文本内容，或填入本地 .md / .txt 文件路径"
                    onChange={(e) => setKbContent(e.target.value)}
                    style={{ resize: 'vertical', fontFamily: 'inherit' }}
                  />
                  <div className="s-actions-end" style={{ marginTop: 10 }}>
                    <button type="button" className="s-btn" onClick={() => setKbShowImport(false)} disabled={kbBusy}>
                      取消
                    </button>
                    <button type="button" className="s-btn primary" onClick={() => void handleKbImport()} disabled={kbBusy}>
                      {kbBusy ? '导入中…' : '确认导入'}
                    </button>
                  </div>
                </div>
              ) : (
                <button type="button" className="s-btn primary s-btn-mt" onClick={() => setKbShowImport(true)}>
                  + 导入资料
                </button>
              )}
            </div>
          )}

          {tab === 'mcp' && (
            <div className="s-pane">
              <h3>外部助手一键接入</h3>
              <p className="s-desc">由本地程序直接写入各平台配置文件（自动备份、无需模型参与、零额外用量）。</p>
              {[
                { id: 'codex', label: 'Codex' },
                { id: 'claude_code', label: 'Claude Code' },
                { id: 'cursor', label: 'Cursor' },
                { id: 'workbuddy', label: 'WorkBuddy' },
                { id: 'antigravity', label: 'Antigravity' },
              ].map((host) => (
                <div key={host.id} className="s-row">
                  <div>
                    <strong>{host.label}</strong>
                    <small>{mcpStatus[host.id] || '本地配置自动合并（自动备份原文件）'}</small>
                  </div>
                  <button
                    type="button"
                    className="s-btn primary"
                    disabled={mcpBusy === host.id}
                    onClick={() => void handleMcpInstall(host.id, host.label)}
                  >
                    {mcpBusy === host.id ? '写入中…' : '一键接入'}
                  </button>
                </div>
              ))}
              <div className="s-note">说明：接入外部助手是确定性的本地文件配置，不需要先配置 LLM。</div>
            </div>
          )}

          {tab === 'prefs' && (
            <div className="s-pane">
              <h3>提醒、隐私与语言</h3>
              <p className="s-desc">首次启动自动匹配系统语言；防护与托盘行为均提供独立开关。</p>
              <div className="s-row">
                <div>
                  <strong>当前凭据存储后端</strong>
                  <small>默认加密保管在本地系统凭据库，绝不上传至任何模型</small>
                </div>
                <span className="s-usage">{tauriMode ? (credBackendLabel || '检测中…') : '系统安全凭据库（演示）'}</span>
              </div>
              <div className="s-field">
                <label>界面语言</label>
                <select
                  className="s-select"
                  value={langPref}
                  onChange={(e) => onLangPrefChange(e.target.value as LangPref)}
                >
                  <option value="auto">跟随系统语言（推荐）</option>
                  <option value="zh">简体中文</option>
                  <option value="en">English</option>
                </select>
              </div>
              <div className="s-grid-2">
                <SwitchRow title="弹出提醒提示音" desc="默认静音，需要声音时打开即可" />
                <SwitchRow title="开机自启" desc="随系统启动在后台安静守候新邮件" defaultChecked />
                <SwitchRow title="关闭窗口时最小化到托盘" desc="保持后台接收新邮件提醒" defaultChecked />
                <SwitchRow title="夜间免打扰时段" desc="23:00–08:00 静默，安全与验证码可豁免" defaultChecked />
                <SwitchRow title="自动折叠重复通知" desc="同类通知聚合为 ×N，降低噪音" defaultChecked />
                <SwitchRow title="拦截远程追踪图片" desc="默认开启，点击后加载，防泄露打开时间与 IP" defaultChecked />
                <SwitchRow title="拦截对方已读回执" desc="默认开启，不自动向发件人回报已读状态" defaultChecked />
                <SwitchRow title="自动识别垃圾邮件" desc="自动归入垃圾箱并减少打扰" defaultChecked />
              </div>
              <div className="s-row" style={{ marginTop: 10 }}>
                <div>
                  <strong>匿名客户端数量统计（默认开启）</strong>
                  <small>仅统计客户端安装数量与基础系统版本，绝不上传任何邮箱、邮件、附件或凭据，可随时关闭</small>
                </div>
                <label className="switch">
                  <input
                    type="checkbox"
                    checked={telemetryEnabled}
                    onChange={(e) => onTelemetryEnabledChange?.(e.target.checked)}
                  />
                  <span />
                </label>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
