"""Shared Precision Studio shell, tokens, ⌘K palette, and theme switcher for gateway HTML pages."""
from __future__ import annotations

THEME_BOOT_SCRIPT = """<script>
(() => {
  try {
    const saved = localStorage.getItem('local-llm-deploy.theme');
    const mode = saved === 'light' ? 'light' : 'dark';
    const accent = localStorage.getItem('local-llm-deploy.studio-accent');
    const root = document.documentElement;
    root.dataset.theme = mode;
    root.dataset.accent = ['gold', 'vermilion', 'chalk', 'cobalt'].includes(accent) ? accent : 'gold';
    root.style.colorScheme = mode;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', mode === 'light' ? '#ece8df' : '#0b0b0c');
  } catch {}
})();
</script>"""

SHARED_CSS = """
:root,
:root[data-theme="dark"] {
  color-scheme: dark;
  --bg: #0b0b0c;
  --bg-subtle: #0e0e10;
  --panel: #121214;
  --panel-raised: #18181b;
  --panel-hover: #1e1e22;
  --panel-inset: #0e0e10;
  --card-sheen: none;
  --glass-blur: none;
  --glass-rim: none;
  --nav-bg: rgba(11, 11, 12, 0.92);
  --backdrop: rgba(6, 6, 7, 0.78);
  --line: rgba(241, 238, 231, 0.11);
  --line-soft: rgba(241, 238, 231, 0.065);
  --line-strong: rgba(241, 238, 231, 0.24);
  --text: #f1eee7;
  --text-secondary: #cbc7be;
  --muted: #98948b;
  --muted-soft: #6f6c65;
  --signal: #fcd228;
  --accent: #fcd228;
  --accent-hover: #ffe25c;
  --accent-fg: #111111;
  --accent-soft: rgba(252, 210, 40, 0.11);
  --accent-border: rgba(252, 210, 40, 0.36);
  --blue: #8ca8c8;
  --blue-soft: rgba(140, 168, 200, 0.11);
  --blue-border: rgba(140, 168, 200, 0.28);
  --amber: #fcd228;
  --amber-soft: rgba(252, 210, 40, 0.11);
  --amber-border: rgba(252, 210, 40, 0.32);
  --purple: #b8a9d6;
  --purple-soft: rgba(184, 169, 214, 0.11);
  --purple-border: rgba(184, 169, 214, 0.28);
  --code-bg: #0e0e10;
  --shadow-sm: none;
  --shadow-md: 0 12px 32px -14px rgba(0, 0, 0, 0.65);
  --shadow-lg: 0 36px 84px -36px rgba(0, 0, 0, 0.9);
}
:root[data-theme="light"] {
  color-scheme: light;
  --bg: #ece8df;
  --bg-subtle: #e4dfd4;
  --panel: #f5f2eb;
  --panel-raised: #ebe6dc;
  --panel-hover: #e1dbd0;
  --panel-inset: #e8e3d8;
  --card-sheen: none;
  --glass-blur: none;
  --glass-rim: none;
  --nav-bg: rgba(236, 232, 223, 0.94);
  --backdrop: rgba(20, 20, 20, 0.44);
  --line: rgba(20, 20, 20, 0.13);
  --line-soft: rgba(20, 20, 20, 0.075);
  --line-strong: rgba(20, 20, 20, 0.3);
  --text: #141414;
  --text-secondary: #3b3833;
  --muted: #5a564f;
  --muted-soft: #7a756c;
  --signal: #e5b800;
  --accent: #141414;
  --accent-hover: #2d2b28;
  --accent-fg: #f5f2eb;
  --accent-soft: rgba(20, 20, 20, 0.08);
  --accent-border: rgba(20, 20, 20, 0.28);
  --blue: #2f5580;
  --blue-soft: rgba(47, 85, 128, 0.1);
  --blue-border: rgba(47, 85, 128, 0.28);
  --amber: #9a6d00;
  --amber-soft: rgba(229, 184, 0, 0.16);
  --amber-border: rgba(154, 109, 0, 0.34);
  --purple: #5b4b8a;
  --purple-soft: rgba(91, 75, 138, 0.1);
  --purple-border: rgba(91, 75, 138, 0.26);
  --code-bg: #e7e2d7;
  --shadow-sm: none;
  --shadow-md: 0 10px 28px -14px rgba(20, 20, 20, 0.14);
  --shadow-lg: 0 24px 60px -24px rgba(20, 20, 20, 0.22);
}
* { box-sizing: border-box; }
body {
  margin: 0;
  min-height: 100vh;
  background-color: var(--bg);
  color: var(--text);
  font: 14px/1.6 "Space Grotesk", "Inter", -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
  -webkit-font-smoothing: antialiased;
}
.spatial-ambient { display: none; }
.doc-shell, .page-wrap, .workspace-nav { position: relative; z-index: 1; }
a { color: inherit; text-decoration: none; }
button { font: inherit; cursor: pointer; }
button:active:not(:disabled) { transform: scale(0.985); }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.theme-switching *, .theme-switching *::before, .theme-switching *::after { transition: none !important; }
code, pre, .mono { font-family: "JetBrains Mono", "SFMono-Regular", ui-monospace, Menlo, Consolas, monospace; }

.workspace-nav {
  position: sticky;
  top: 0;
  z-index: 30;
  display: flex;
  align-items: center;
  gap: 10px;
  height: 52px;
  padding: 0 max(20px, calc((100vw - 1320px) / 2));
  border-bottom: 1px solid var(--line);
  background: var(--nav-bg);
  backdrop-filter: var(--glass-blur);
  -webkit-backdrop-filter: var(--glass-blur);
  color: var(--muted);
}
.workspace-brand {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  color: var(--text);
  font-weight: 650;
  font-size: 13px;
  letter-spacing: 0.08em;
  white-space: nowrap;
  flex-shrink: 0;
}
.workspace-brand-mark {
  display: grid;
  grid-template-columns: 6px 6px;
  grid-template-rows: 6px 6px;
  gap: 3px;
  padding: 4px;
  border-radius: 6px;
  background: var(--accent-soft);
  border: 1px solid var(--accent-border);
}
.workspace-brand-mark i { display: block; border-radius: 1.5px; background: var(--accent); }
.workspace-brand-mark i:nth-child(2) { opacity: 0.55; }
.workspace-brand-mark i:nth-child(3) { opacity: 0.32; }
.workspace-brand-sep { color: var(--muted-soft); margin: 0 3px; font-weight: 400; }
.workspace-divider { width: 1px; height: 16px; background: var(--line-strong); flex-shrink: 0; }
.workspace-links {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  overflow-x: auto;
  scrollbar-width: none;
}
.workspace-links::-webkit-scrollbar { display: none; }
.workspace-links a {
  padding: 6px 11px;
  border-radius: 7px;
  color: var(--muted);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  border: 1px solid transparent;
  transition: background 0.15s ease, color 0.15s ease, border-color 0.15s ease;
}
.workspace-links a:hover { color: var(--text); background: var(--panel-hover); }
.workspace-links a[aria-current="page"] {
  background: var(--panel-raised);
  border-color: var(--line);
  color: var(--text);
  font-weight: 600;
  box-shadow: var(--shadow-sm);
}
.workspace-meta { margin-left: auto; display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
.cmdk-trigger {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: 30px;
  padding: 0 8px 0 9px;
  border: 1px solid var(--line);
  border-radius: 7px;
  background: var(--panel);
  color: var(--muted);
  font-size: 12px;
  white-space: nowrap;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}
.cmdk-trigger:hover { background: var(--panel-hover); border-color: var(--line-strong); color: var(--text); }
.cmdk-trigger svg { width: 13px; height: 13px; display: block; flex-shrink: 0; }
.cmdk-trigger kbd {
  padding: 1px 5px;
  border-radius: 4px;
  border: 1px solid var(--line);
  background: var(--panel-raised);
  color: var(--muted);
  font-family: "JetBrains Mono", "SFMono-Regular", ui-monospace, monospace;
  font-size: 10px;
  line-height: 1.3;
}
.workspace-aux-link {
  padding: 5px 9px;
  border-radius: 7px;
  font-size: 12px;
  color: var(--muted);
  white-space: nowrap;
  border: 1px solid transparent;
  transition: color 0.15s ease, background 0.15s ease;
}
.workspace-aux-link:hover { color: var(--text); background: var(--panel-hover); }
.workspace-aux-link[aria-current="page"] {
  background: var(--panel-raised);
  border-color: var(--line);
  color: var(--text);
  font-weight: 600;
}
.theme-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 10px;
  border: 1px solid var(--line);
  border-radius: 7px;
  background: var(--panel);
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}
.theme-toggle:hover { background: var(--panel-hover); border-color: var(--line-strong); color: var(--text); }
.theme-toggle svg { width: 14px; height: 14px; color: var(--accent); display: block; flex-shrink: 0; }
:root[data-theme="dark"] .icon-moon,
:root:not([data-theme="light"]) .icon-moon { display: none; }
:root[data-theme="light"] .icon-sun { display: none; }

/* Site-wide ⌘K Command Palette */
.cmdk-backdrop {
  position: fixed;
  inset: 0;
  z-index: 60;
  background: var(--backdrop);
  backdrop-filter: blur(6px);
  -webkit-backdrop-filter: blur(6px);
  display: none;
  align-items: flex-start;
  justify-content: center;
  padding: min(14vh, 110px) 16px 24px;
}
.cmdk-backdrop.is-open { display: flex; }
.cmdk-panel {
  width: 540px;
  max-width: 100%;
  border-radius: 14px;
  border: 1px solid var(--line-strong);
  background: var(--panel);
  box-shadow: var(--shadow-lg);
  overflow: hidden;
}
.cmdk-search {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 13px 16px;
  border-bottom: 1px solid var(--line);
}
.cmdk-search svg { width: 16px; height: 16px; color: var(--muted); flex-shrink: 0; }
.cmdk-search input {
  flex: 1;
  min-width: 0;
  border: 0;
  background: transparent;
  color: var(--text);
  font: inherit;
  font-size: 14px;
  padding: 0;
  outline: none;
}
.cmdk-search input::placeholder { color: var(--muted-soft); }
.cmdk-kbd {
  padding: 1px 5px;
  border-radius: 4px;
  border: 1px solid var(--line);
  background: var(--panel-raised);
  color: var(--muted);
  font-family: "JetBrains Mono", "SFMono-Regular", ui-monospace, monospace;
  font-size: 10px;
}
.cmdk-list { max-height: 340px; overflow-y: auto; padding: 6px; }
.cmdk-item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 11px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--text-secondary);
  text-align: left;
  font-size: 13px;
}
.cmdk-item.is-active,
.cmdk-item:hover { background: var(--panel-raised); border-color: var(--line); color: var(--text); }
.cmdk-group {
  font-size: 10.5px;
  font-weight: 550;
  color: var(--accent);
  background: var(--accent-soft);
  border: 1px solid var(--accent-border);
  border-radius: 999px;
  padding: 1px 7px;
  flex-shrink: 0;
}
.cmdk-title { flex: 1; font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cmdk-hint { font-size: 11px; color: var(--muted); font-family: "JetBrains Mono", "SFMono-Regular", ui-monospace, monospace; }
.cmdk-empty { padding: 26px 16px; text-align: center; color: var(--muted); font-size: 12.5px; margin: 0; }
.cmdk-footer {
  display: flex;
  gap: 14px;
  padding: 9px 16px;
  border-top: 1px solid var(--line-soft);
  background: var(--bg-subtle);
  color: var(--muted);
  font-size: 11px;
}

@media (max-width: 820px) {
  .cmdk-trigger-label, .cmdk-trigger kbd { display: none; }
  .cmdk-trigger { padding: 0 7px; }
}
@media (max-width: 760px) {
  .workspace-nav { padding: 0 12px; gap: 8px; }
  .workspace-brand-text, .workspace-divider, .theme-toggle-label { display: none; }
  .workspace-links a { padding: 6px 9px; font-size: 12px; }
  .workspace-aux-link { padding: 5px 7px; font-size: 11px; }
  .theme-toggle { padding: 0 7px; }
}
"""

THEME_TOGGLE_SCRIPT = """<div id="cmdk-backdrop" class="cmdk-backdrop" aria-hidden="true">
  <div class="cmdk-panel" role="dialog" aria-modal="true" aria-label="快捷命令面板">
    <div class="cmdk-search">
      <svg viewBox="0 0 20 20" fill="none" aria-hidden="true">
        <circle cx="8.5" cy="8.5" r="5.5" stroke="currentColor" stroke-width="1.5"/>
        <path d="m13 13 4 4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
      </svg>
      <input id="cmdk-input" type="search" placeholder="搜索工作区、页面或操作…" aria-label="搜索命令">
      <kbd class="cmdk-kbd">ESC</kbd>
    </div>
    <div id="cmdk-list" class="cmdk-list" role="listbox"></div>
    <div class="cmdk-footer"><span>↑↓ 选择</span><span>↵ 执行</span><span>ESC 关闭</span></div>
  </div>
</div>
<script>
(() => {
  const key = 'local-llm-deploy.theme';
  const btn = document.getElementById('theme-toggle');
  const label = btn ? btn.querySelector('.theme-toggle-label') : null;
  function sync(mode) {
    const root = document.documentElement;
    root.classList.add('theme-switching');
    root.dataset.theme = mode;
    root.style.colorScheme = mode;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', mode === 'light' ? '#ece8df' : '#0b0b0c');
    if (btn) {
      const nextLabel = mode === 'dark' ? '切换到浅色模式' : '切换到深色模式';
      btn.setAttribute('aria-label', nextLabel);
      btn.setAttribute('title', nextLabel);
    }
    if (label) label.textContent = mode === 'dark' ? '浅色' : '深色';
    void root.offsetWidth;
    root.classList.remove('theme-switching');
  }
  function toggleTheme() {
    const next = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
    sync(next);
    try { localStorage.setItem(key, next); } catch {}
  }
  sync(document.documentElement.dataset.theme === 'light' ? 'light' : 'dark');
  if (btn) btn.addEventListener('click', toggleTheme);
  window.addEventListener('storage', event => {
    if (event.key === key) sync(event.newValue === 'light' ? 'light' : 'dark');
  });

  // ⌘K Command Palette
  const backdrop = document.getElementById('cmdk-backdrop');
  const input = document.getElementById('cmdk-input');
  const listEl = document.getElementById('cmdk-list');
  const trigger = document.getElementById('cmdk-trigger');
  if (!backdrop || !input || !listEl) return;
  let active = 0;
  let current = [];
  function allItems() {
    const mode = document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
    const items = [
      { group: '工作区', title: '应用首页', hint: '/', kw: 'home 首页 网关', run: () => { location.href = '/'; } },
      { group: '工作区', title: '运行监控', hint: '/monitor/#/monitor', kw: 'monitor cpu 监控', run: () => { location.href = '/monitor/#/monitor'; } },
      { group: '工作区', title: '模型对话', hint: '/monitor/#/chat', kw: 'chat llm 对话', run: () => { location.href = '/monitor/#/chat'; } },
      { group: '工作区', title: 'MCP Hub', hint: '/mcp-hub/', kw: 'mcp hub 工具', run: () => { location.href = '/mcp-hub/'; } },
      { group: '工作区', title: '接口说明', hint: '/api/guide', kw: 'api guide 文档 接口', run: () => { location.href = '/api/guide'; } },
      { group: '工作区', title: 'AI 探员总部', hint: '/agents/', kw: 'agents 3d 探员', run: () => { location.href = '/agents/'; } },
      { group: '操作', title: mode === 'dark' ? '切换到浅色模式' : '切换到深色模式', hint: 'Theme', kw: 'theme dark light 深色 浅色', run: toggleTheme },
    ];
    document.querySelectorAll('a.card[href]').forEach(card => {
      const strong = card.querySelector('strong');
      const code = card.querySelector('code');
      if (!strong) return;
      const href = card.getAttribute('href') || '';
      if (['/mcp-hub/', '/monitor/', '/agents/'].includes(href)) return;
      items.push({ group: '应用', title: strong.textContent || href, hint: code ? code.textContent : href, kw: href, run: () => { card.click(); } });
    });
    return items;
  }
  function render() {
    const q = input.value.trim().toLowerCase();
    current = allItems().filter(item => !q || (item.title + ' ' + item.group + ' ' + item.hint + ' ' + item.kw).toLowerCase().includes(q));
    if (active >= current.length) active = Math.max(0, current.length - 1);
    listEl.innerHTML = '';
    if (!current.length) {
      const p = document.createElement('p');
      p.className = 'cmdk-empty';
      p.textContent = '没有匹配的页面或操作';
      listEl.appendChild(p);
      return;
    }
    current.forEach((item, idx) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'cmdk-item' + (idx === active ? ' is-active' : '');
      b.setAttribute('role', 'option');
      b.setAttribute('aria-selected', String(idx === active));
      b.innerHTML = '<span class="cmdk-group"></span><span class="cmdk-title"></span><span class="cmdk-hint"></span>';
      b.children[0].textContent = item.group;
      b.children[1].textContent = item.title;
      b.children[2].textContent = item.hint;
      b.addEventListener('mouseenter', () => { active = idx; render(); });
      b.addEventListener('click', () => { close(); item.run(); });
      listEl.appendChild(b);
    });
  }
  function open() {
    backdrop.classList.add('is-open');
    backdrop.setAttribute('aria-hidden', 'false');
    input.value = '';
    active = 0;
    render();
    input.focus();
  }
  function close() {
    backdrop.classList.remove('is-open');
    backdrop.setAttribute('aria-hidden', 'true');
  }
  if (trigger) trigger.addEventListener('click', open);
  backdrop.addEventListener('click', e => { if (e.target === backdrop) close(); });
  input.addEventListener('input', () => { active = 0; render(); });
  window.addEventListener('keydown', e => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (backdrop.classList.contains('is-open')) close(); else open();
      return;
    }
    if (!backdrop.classList.contains('is-open')) return;
    if (e.key === 'Escape') { e.preventDefault(); close(); }
    else if (e.key === 'ArrowDown' && current.length) { e.preventDefault(); active = (active + 1) % current.length; render(); }
    else if (e.key === 'ArrowUp' && current.length) { e.preventDefault(); active = (active - 1 + current.length) % current.length; render(); }
    else if (e.key === 'Enter' && current[active]) { e.preventDefault(); const fn = current[active].run; close(); fn(); }
  });
})();
</script>"""


def render_nav(active: str) -> str:
    """Render the unified Precision Studio top navigation bar."""
    def current(name: str) -> str:
        return ' aria-current="page"' if active == name else ''

    return f'''  <nav class="workspace-nav" aria-label="工作区">
    <a class="workspace-brand" href="/" aria-label="Local LLM 本地工作台">
      <span class="workspace-brand-mark" aria-hidden="true"><i></i><i></i><i></i><i></i></span>
      <span class="workspace-brand-text">LOCAL<span class="workspace-brand-sep">/</span>LLM</span>
    </a>
    <span class="workspace-divider" aria-hidden="true"></span>
    <div class="workspace-links">
      <a href="/"{current("home")}>应用首页</a>
      <a href="/monitor/#/monitor"{current("monitor")}>运行监控</a>
      <a href="/monitor/#/chat"{current("chat")}>模型对话</a>
      <a href="/mcp-hub/"{current("mcp")}>MCP Hub</a>
    </div>
    <div class="workspace-meta">
      <button id="cmdk-trigger" type="button" class="cmdk-trigger" aria-label="打开快捷命令面板" title="快捷跳转 (⌘K)">
        <svg viewBox="0 0 18 18" fill="none" aria-hidden="true">
          <circle cx="8" cy="8" r="5" stroke="currentColor" stroke-width="1.5"/>
          <path d="m12 12 3.5 3.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
        </svg>
        <span class="cmdk-trigger-label">搜索</span>
        <kbd>⌘K</kbd>
      </button>
      <a class="workspace-aux-link" href="/api/guide"{current("guide")}>接口说明</a>
      <button id="theme-toggle" type="button" class="theme-toggle" aria-label="切换主题">
        <svg class="icon-sun" viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <circle cx="10" cy="10" r="3.5" stroke="currentColor" stroke-width="1.5"/>
          <path d="M10 2.5v2M10 15.5v2M2.5 10h2M15.5 10h2M4.7 4.7l1.4 1.4M13.9 13.9l1.4 1.4M15.3 4.7l-1.4 1.4M6.1 13.9l-1.4 1.4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
        </svg>
        <svg class="icon-moon" viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <path d="M16.2 12.2A6.5 6.5 0 0 1 7.8 3.8a6.5 6.5 0 1 0 8.4 8.4Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/>
        </svg>
        <span class="theme-toggle-label">浅色</span>
      </button>
    </div>
  </nav>'''
