import type { Session } from './types'

export type AgentsTheme = 'dark' | 'light'
export type CameraPreset = 'default' | 'top' | 'front'

export interface UIController {
  showPanel(session: Session | null): void
  updateStatus(status: 'connected' | 'disconnected' | 'reconnecting'): void
}

export interface UIOptions {
  onThemeChange?: (mode: AgentsTheme) => void
  onViewChange?: (preset: CameraPreset) => void
}

const STORAGE_KEY = 'local-llm-deploy.theme'

const HUD_STYLES = `
:root,
:root[data-theme="dark"] {
  --ag-nav: rgba(11, 11, 12, 0.92);
  --ag-panel: #121214;
  --ag-raised: #18181b;
  --ag-hover: #1e1e22;
  --ag-line: rgba(241, 238, 231, 0.14);
  --ag-line-soft: rgba(241, 238, 231, 0.08);
  --ag-text: #f1eee7;
  --ag-secondary: #cbc7be;
  --ag-muted: #98948b;
  --ag-accent: #fcd228;
  --ag-accent-soft: rgba(252, 210, 40, 0.14);
  --ag-accent-border: rgba(252, 210, 40, 0.36);
  --ag-green: #5ec28a;
  --ag-amber: #fcd228;
  --ag-red: #e56b6f;
  --ag-shadow: 0 24px 60px -24px rgba(0, 0, 0, 0.85);
}
:root[data-theme="light"] {
  --ag-nav: rgba(236, 232, 223, 0.94);
  --ag-panel: #f5f2eb;
  --ag-raised: #ebe6dc;
  --ag-hover: #e1dbd0;
  --ag-line: rgba(20, 20, 20, 0.14);
  --ag-line-soft: rgba(20, 20, 20, 0.08);
  --ag-text: #141414;
  --ag-secondary: #3b3833;
  --ag-muted: #5a564f;
  --ag-accent: #141414;
  --ag-accent-soft: rgba(20, 20, 20, 0.08);
  --ag-accent-border: rgba(20, 20, 20, 0.28);
  --ag-green: #1f7a4c;
  --ag-amber: #9a6d00;
  --ag-red: #b8333a;
  --ag-shadow: 0 18px 42px -18px rgba(20, 20, 20, 0.18);
}
.ag-hud {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  z-index: 15;
  height: 52px;
  padding: 0 20px;
  display: flex;
  align-items: center;
  gap: 10px;
  background: var(--ag-nav);
  backdrop-filter: blur(22px) saturate(180%);
  -webkit-backdrop-filter: blur(22px) saturate(180%);
  border-bottom: 1px solid var(--ag-line);
  font-family: "Inter", -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", sans-serif;
  color: var(--ag-text);
  user-select: none;
}
.ag-brand {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  color: var(--ag-text);
  text-decoration: none;
  font-size: 13px;
  font-weight: 650;
  letter-spacing: 0.06em;
  white-space: nowrap;
}
.ag-mark {
  display: grid;
  grid-template-columns: 6px 6px;
  grid-template-rows: 6px 6px;
  gap: 3px;
  padding: 4px;
  border-radius: 6px;
  background: var(--ag-accent-soft);
  border: 1px solid var(--ag-accent-border);
}
.ag-mark i { display: block; border-radius: 1.5px; background: var(--ag-accent); }
.ag-mark i:nth-child(2) { opacity: 0.55; }
.ag-mark i:nth-child(3) { opacity: 0.32; }
.ag-sep { width: 1px; height: 16px; background: var(--ag-line); flex-shrink: 0; }
.ag-links { display: flex; align-items: center; gap: 4px; overflow-x: auto; scrollbar-width: none; }
.ag-links::-webkit-scrollbar { display: none; }
.ag-links a {
  padding: 6px 10px;
  border-radius: 7px;
  color: var(--ag-muted);
  text-decoration: none;
  font-size: 12.5px;
  font-weight: 500;
  white-space: nowrap;
  border: 1px solid transparent;
  transition: background 0.15s ease, color 0.15s ease;
}
.ag-links a:hover { background: var(--ag-hover); color: var(--ag-text); }
.ag-links a[aria-current="page"] {
  background: var(--ag-raised);
  border-color: var(--ag-line);
  color: var(--ag-text);
  font-weight: 600;
}
.ag-right { margin-left: auto; display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
.ag-status {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: 30px;
  padding: 0 11px;
  border-radius: 999px;
  border: 1px solid var(--ag-line);
  background: var(--ag-panel);
  font-size: 12px;
  font-weight: 500;
  color: var(--ag-secondary);
  white-space: nowrap;
}
.ag-dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--ag-green);
  box-shadow: 0 0 0 3px var(--ag-accent-soft);
}
.ag-theme-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 10px;
  border: 1px solid var(--ag-line);
  border-radius: 7px;
  background: var(--ag-panel);
  color: var(--ag-secondary);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;
}
.ag-theme-btn:hover { background: var(--ag-hover); color: var(--ag-text); }
.ag-theme-btn svg { width: 14px; height: 14px; color: var(--ag-accent); display: block; }
:root[data-theme="dark"] .ag-icon-moon,
:root:not([data-theme="light"]) .ag-icon-moon { display: none; }
:root[data-theme="light"] .ag-icon-sun { display: none; }

.ag-idle {
  position: absolute;
  inset: 52px 0 0 0;
  z-index: 5;
  display: flex;
  align-items: center;
  justify-content: center;
  pointer-events: none;
}
.ag-idle-pill {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  padding: 11px 18px;
  border-radius: 999px;
  border: 1px solid var(--ag-line);
  background: var(--ag-panel);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  color: var(--ag-muted);
  font-family: "Inter", -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif;
  font-size: 13px;
  font-weight: 500;
  letter-spacing: 0.02em;
  box-shadow: var(--ag-shadow);
}
.ag-idle-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--ag-accent);
  animation: pulse-dot 2.2s ease-in-out infinite;
}

.ag-drawer {
  position: absolute;
  top: 52px;
  right: 0;
  bottom: 0;
  z-index: 20;
  width: 312px;
  max-width: 100%;
  background: var(--ag-panel);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
  border-left: 1px solid var(--ag-line);
  box-shadow: var(--ag-shadow);
  transform: translateX(100%);
  transition: transform 0.22s cubic-bezier(0.4, 0, 0.2, 1);
  display: flex;
  flex-direction: column;
  font-family: "Inter", -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif;
  color: var(--ag-text);
}
.ag-drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px 18px 14px;
  border-bottom: 1px solid var(--ag-line-soft);
}
.ag-drawer-title { font-size: 14px; font-weight: 600; color: var(--ag-text); }
.ag-drawer-close {
  width: 28px;
  height: 28px;
  display: inline-grid;
  place-items: center;
  background: transparent;
  border: 1px solid transparent;
  border-radius: 6px;
  color: var(--ag-muted);
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
}
.ag-drawer-close:hover { background: var(--ag-hover); color: var(--ag-text); border-color: var(--ag-line); }
.ag-drawer-body {
  padding: 16px 18px 20px;
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.ag-field-label {
  color: var(--ag-muted);
  font-size: 11px;
  font-weight: 550;
  letter-spacing: 0.05em;
  margin-bottom: 4px;
}
.ag-field-val {
  color: var(--ag-text);
  font-size: 13px;
  line-height: 1.6;
  word-break: break-all;
}
.ag-field-val--mono {
  font-family: "JetBrains Mono", "SFMono-Regular", ui-monospace, monospace;
  font-size: 12px;
  padding: 6px 9px;
  border-radius: 6px;
  background: var(--ag-raised);
  border: 1px solid var(--ag-line-soft);
  color: var(--ag-secondary);
}
@keyframes pulse-dot { 0%, 100% { opacity: 1; } 50% { opacity: 0.3; } }
.ag-controls {
  position: absolute;
  left: 20px;
  bottom: 20px;
  z-index: 15;
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 4px;
  border-radius: 10px;
  border: 1px solid var(--ag-line);
  background: var(--ag-panel);
  backdrop-filter: blur(22px) saturate(180%);
  -webkit-backdrop-filter: blur(22px) saturate(180%);
  box-shadow: var(--ag-shadow);
  font-family: "Inter", -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif;
}
.ag-controls button {
  padding: 5px 10px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--ag-muted);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease, border-color 0.15s ease;
}
.ag-controls button:hover {
  background: var(--ag-hover);
  color: var(--ag-text);
}
.ag-controls button[aria-pressed="true"] {
  background: var(--ag-raised);
  border-color: var(--ag-line);
  color: var(--ag-text);
  font-weight: 600;
}
.theme-switching *, .theme-switching *::before, .theme-switching *::after { transition: none !important; }
@media (max-width: 760px) {
  .ag-hud { padding: 0 12px; gap: 6px; }
  .ag-brand-text, .ag-sep, .ag-theme-label { display: none; }
  .ag-links a { padding: 5px 8px; font-size: 12px; }
  .ag-theme-btn { padding: 0 7px; }
}
`

function readTheme(): AgentsTheme {
  try {
    return localStorage.getItem(STORAGE_KEY) === 'light' ? 'light' : 'dark'
  } catch {
    return document.documentElement.dataset.theme === 'light' ? 'light' : 'dark'
  }
}

export function createUI(container: HTMLElement, options: UIOptions = {}): UIController {
  const style = document.createElement('style')
  style.textContent = HUD_STYLES
  document.head.appendChild(style)

  const hud = document.createElement('header')
  hud.className = 'ag-hud'
  hud.innerHTML = `
    <a class="ag-brand" href="/" aria-label="Local LLM 本地工作台">
      <span class="ag-mark" aria-hidden="true"><i></i><i></i><i></i><i></i></span>
      <span class="ag-brand-text">AI 探员总部</span>
    </a>
    <span class="ag-sep" aria-hidden="true"></span>
    <nav class="ag-links" aria-label="工作区">
      <a href="/">应用首页</a>
      <a href="/monitor/#/monitor">运行监控</a>
      <a href="/monitor/#/chat">模型对话</a>
      <a href="/mcp-hub/">MCP Hub</a>
      <a href="/agents/" aria-current="page">探员总部</a>
    </nav>
    <div class="ag-right">
      <div class="ag-status"><span class="ag-dot"></span><span class="ag-status-text">已连接</span></div>
      <button type="button" class="ag-theme-btn" aria-label="切换主题">
        <svg class="ag-icon-sun" viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <circle cx="10" cy="10" r="3.5" stroke="currentColor" stroke-width="1.5"/>
          <path d="M10 2.5v2M10 15.5v2M2.5 10h2M15.5 10h2M4.7 4.7l1.4 1.4M13.9 13.9l1.4 1.4M15.3 4.7l-1.4 1.4M6.1 13.9l-1.4 1.4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
        </svg>
        <svg class="ag-icon-moon" viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <path d="M16.2 12.2A6.5 6.5 0 0 1 7.8 3.8a6.5 6.5 0 1 0 8.4 8.4Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/>
        </svg>
        <span class="ag-theme-label">浅色</span>
      </button>
    </div>
  `
  container.appendChild(hud)

  const dot = hud.querySelector('.ag-dot') as HTMLElement
  const statusText = hud.querySelector('.ag-status-text') as HTMLElement
  const themeBtn = hud.querySelector('.ag-theme-btn') as HTMLButtonElement
  const themeLabel = hud.querySelector('.ag-theme-label') as HTMLElement

  function syncTheme(mode: AgentsTheme) {
    const root = document.documentElement
    root.classList.add('theme-switching')
    root.dataset.theme = mode
    root.style.colorScheme = mode
    container.style.background = mode === 'light' ? '#ece8df' : '#0b0b0c'
    const meta = document.querySelector('meta[name="theme-color"]')
    if (meta) meta.setAttribute('content', mode === 'light' ? '#ece8df' : '#0b0b0c')
    const nextTitle = mode === 'dark' ? '切换到浅色模式' : '切换到深色模式'
    themeBtn.setAttribute('aria-label', nextTitle)
    themeBtn.setAttribute('title', nextTitle)
    themeLabel.textContent = mode === 'dark' ? '浅色' : '深色'
    options.onThemeChange?.(mode)
    void root.offsetWidth
    root.classList.remove('theme-switching')
  }

  syncTheme(readTheme())
  themeBtn.onclick = () => {
    const next: AgentsTheme = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light'
    try { localStorage.setItem(STORAGE_KEY, next) } catch { /* ignore */ }
    syncTheme(next)
  }
  window.addEventListener('storage', (event) => {
    if (event.key === STORAGE_KEY) syncTheme(event.newValue === 'light' ? 'light' : 'dark')
  })

  // Idle overlay
  const idleOverlay = document.createElement('div')
  idleOverlay.className = 'ag-idle'
  idleOverlay.innerHTML = '<div class="ag-idle-pill"><span class="ag-idle-dot"></span><span>暂无活跃会话 · 等待本地探员接入</span></div>'
  container.appendChild(idleOverlay)

  // Camera view presets
  const viewBar = document.createElement('div')
  viewBar.className = 'ag-controls'
  viewBar.setAttribute('role', 'group')
  viewBar.setAttribute('aria-label', '相机视角')
  const presets: Array<{ id: CameraPreset; label: string }> = [
    { id: 'default', label: '默认视角' },
    { id: 'front', label: '正视' },
    { id: 'top', label: '俯视' },
  ]
  const viewButtons: HTMLButtonElement[] = []
  for (const preset of presets) {
    const b = document.createElement('button')
    b.type = 'button'
    b.textContent = preset.label
    b.setAttribute('aria-pressed', String(preset.id === 'default'))
    b.onclick = () => {
      for (const item of viewButtons) item.setAttribute('aria-pressed', String(item === b))
      options.onViewChange?.(preset.id)
    }
    viewButtons.push(b)
    viewBar.appendChild(b)
  }
  container.appendChild(viewBar)

  // Detail drawer
  const panel = document.createElement('aside')
  panel.className = 'ag-drawer'
  panel.innerHTML = `
    <div class="ag-drawer-head">
      <span class="ag-drawer-title">会话详情</span>
      <button type="button" class="ag-drawer-close" aria-label="关闭详情">×</button>
    </div>
    <div class="ag-drawer-body"></div>
  `
  const closeBtn = panel.querySelector('.ag-drawer-close') as HTMLButtonElement
  const panelBody = panel.querySelector('.ag-drawer-body') as HTMLElement
  closeBtn.onclick = () => showPanel(null)
  container.appendChild(panel)

  function row(label: string, value: string, mono = false): HTMLElement {
    const wrap = document.createElement('div')
    const lbl = document.createElement('div')
    lbl.className = 'ag-field-label'
    lbl.textContent = label
    const val = document.createElement('div')
    val.className = mono ? 'ag-field-val ag-field-val--mono' : 'ag-field-val'
    val.textContent = value || '—'
    wrap.appendChild(lbl)
    wrap.appendChild(val)
    return wrap
  }

  function agentLabel(agentType: string): string {
    const map: Record<string, string> = {
      'claude-code': 'Claude Code',
      'codex': 'Codex',
    }
    return map[agentType] ?? agentType
  }

  function toolLabel(tool: string | null): string {
    if (!tool) return '—'
    return tool
  }

  function showPanel(session: Session | null): void {
    if (!session) {
      panel.style.transform = 'translateX(100%)'
      return
    }
    panelBody.innerHTML = ''
    const agentType = (session as Session & { agentType?: string }).agentType ?? ''
    if (agentType) panelBody.appendChild(row('探员类型', agentLabel(agentType)))

    const projectName = session.project.replace(/^-Users-[^-]+-/, '').replace(/-/g, '/')
    panelBody.appendChild(row('项目', projectName))
    panelBody.appendChild(row('当前任务', session.task || '—'))
    panelBody.appendChild(row('工具', toolLabel(session.tool)))
    if (session.target) panelBody.appendChild(row('目标', session.target, true))
    panelBody.appendChild(row('状态', session.state === 'active' ? '活跃中' : '已归档'))
    panelBody.appendChild(row('会话 ID', session.session.slice(0, 8) + '…', true))

    const ts = session.ts ? new Date(session.ts).toLocaleTimeString('zh-CN') : '—'
    panelBody.appendChild(row('最后活动', ts))

    panel.style.transform = 'translateX(0)'
  }

  function updateStatus(status: 'connected' | 'disconnected' | 'reconnecting'): void {
    if (status === 'connected') {
      dot.style.background = 'var(--ag-green)'
      dot.style.animation = 'none'
      statusText.textContent = '已连接'
    } else if (status === 'disconnected') {
      dot.style.background = 'var(--ag-red)'
      dot.style.animation = 'none'
      statusText.textContent = '已断开'
    } else {
      dot.style.background = 'var(--ag-amber)'
      dot.style.animation = 'pulse-dot 1s ease-in-out infinite'
      statusText.textContent = '重新连接中'
    }
  }

  container.addEventListener('agents-session-count', (e) => {
    const count = (e as CustomEvent<number>).detail
    idleOverlay.style.display = count === 0 ? 'flex' : 'none'
  })

  return { showPanel, updateStatus }
}
