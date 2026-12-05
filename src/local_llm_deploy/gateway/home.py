"""Default gateway homepage. Lists mounted apps without upstream addresses."""
from __future__ import annotations

import html
from html.parser import HTMLParser
import json
from pathlib import Path

from .ui_chrome import SHARED_CSS, THEME_BOOT_SCRIPT, THEME_TOGGLE_SCRIPT, render_nav


class _SpaAssetExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags: list[str] = []

    def handle_starttag(self, tag: str, attrs):
        values = dict(attrs)
        if tag == 'link' and values.get('rel') in ('stylesheet', 'modulepreload'):
            href = values.get('href', '')
            if href.startswith('/monitor-assets/'):
                rel = html.escape(values['rel'], quote=True)
                cross = ' crossorigin' if 'crossorigin' in values else ''
                self.tags.append(f'<link rel="{rel}"{cross} href="{html.escape(href, quote=True)}">')
        elif tag == 'script' and values.get('type') == 'module':
            src = values.get('src', '')
            if src.startswith('/monitor-assets/'):
                cross = ' crossorigin' if 'crossorigin' in values else ''
                self.tags.append(f'<script type="module"{cross} src="{html.escape(src, quote=True)}"></script>')


def _spa_entry_tags(static_dir) -> str:
    if not static_dir:
        return ''
    entry = Path(static_dir) / 'monitor.html'
    if not entry.is_file():
        return ''
    try:
        parser = _SpaAssetExtractor()
        parser.feed(entry.read_text(encoding='utf-8'))
        return '\n  '.join(parser.tags)
    except OSError:
        return ''


KIND_LABELS = {
    'knowledge': '知识库',
    'video': '本机视频库',
    'monitor': '运行监控与模型对话',
    'agents': '本机 AI 探员',
    'http': '自行注册的应用',
    'device-gateway': '多设备视频网关',
}

KIND_TONES = {
    'mcp': 'accent',
    'monitor': 'accent',
    'agents': 'purple',
    'knowledge': 'blue',
    'video': 'amber',
    'http': 'neutral',
    'proxy': 'neutral',
}

KIND_SVGS = {
    'mcp': '<svg viewBox="0 0 20 20" fill="none"><rect x="3" y="3" width="5.5" height="5.5" rx="1.5" stroke="currentColor" stroke-width="1.5"/><rect x="11.5" y="3" width="5.5" height="5.5" rx="1.5" stroke="currentColor" stroke-width="1.5"/><rect x="3" y="11.5" width="5.5" height="5.5" rx="1.5" stroke="currentColor" stroke-width="1.5"/><path d="M14.25 11.5v5.5M11.5 14.25H17" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>',
    'monitor': '<svg viewBox="0 0 20 20" fill="none"><path d="M2.5 11.5h3l2-5.5 3.5 9 2-4.5h4.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    'agents': '<svg viewBox="0 0 20 20" fill="none"><path d="M10 2.8 16.5 6.5v7L10 17.2 3.5 13.5v-7L10 2.8Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><path d="M10 10 16.5 6.5M10 10v7.2M10 10 3.5 6.5" stroke="currentColor" stroke-width="1.4"/></svg>',
    'knowledge': '<svg viewBox="0 0 20 20" fill="none"><path d="M3.5 5.2A2.2 2.2 0 0 1 5.7 3H10v13.5H5.5a2 2 0 0 0-2 2V5.2Zm13 0A2.2 2.2 0 0 0 14.3 3H10v13.5h4.5a2 2 0 0 1 2 2V5.2Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/></svg>',
    'video': '<svg viewBox="0 0 20 20" fill="none"><rect x="2.8" y="4.2" width="14.4" height="11.6" rx="2.4" stroke="currentColor" stroke-width="1.5"/><path d="m8.4 7.7 4.4 2.3-4.4 2.3V7.7Z" fill="currentColor"/></svg>',
    'http': '<svg viewBox="0 0 20 20" fill="none"><circle cx="10" cy="10" r="6.8" stroke="currentColor" stroke-width="1.5"/><path d="M3.5 10h13M10 3.2c2.1 2.2 2.1 11.4 0 13.6M10 3.2c-2.1 2.2-2.1 11.4 0 13.6" stroke="currentColor" stroke-width="1.4"/></svg>',
    'proxy': '<svg viewBox="0 0 20 20" fill="none"><path d="M4 7h11m0 0-3-3m3 3-3 3M16 13H5m0 0 3-3m-3 3 3 3" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>',
}

ARROW_SVG = '<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M3.5 8h9m0 0-3.5-3.5M12.5 8 9 11.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>'


def _card(alias: str, href: str, label: str, shown: str, kind: str) -> str:
    safe_alias = html.escape(alias)
    tone = KIND_TONES.get(kind, 'neutral')
    icon = KIND_SVGS.get(kind, KIND_SVGS['http'])
    return (
        f'<a class="card" href="{html.escape(href, quote=True)}">'
        f'<span class="mark mark--{tone}" aria-hidden="true">{icon}</span>'
        f'<span class="card-body">'
        f'<span class="card-head"><strong>{safe_alias}</strong><span class="kind-pill">{html.escape(label)}</span></span>'
        f'<code>{html.escape(shown)}</code>'
        f'</span>'
        f'<span class="open" aria-hidden="true">打开{ARROW_SVG}</span></a>'
    )


def render_home(apps, proxies=None, *, static_dir=None) -> bytes:
    entries = [('MCP Hub', 'mcp-hub', '/mcp-hub/', '/mcp-hub/', '局域网工具服务管理', 'mcp')]
    for spec in (apps or {}).values():
        entries.append((spec.alias, spec.key, spec.endpoint, spec.endpoint, KIND_LABELS.get(spec.kind, spec.kind), spec.kind))
    for spec in (proxies or {}).values():
        shown = spec.prefix + '/'
        query = spec.raw.get('home_query') if isinstance(getattr(spec, 'raw', None), dict) else None
        href = shown + (('?' + query) if query else '')
        entries.append((spec.alias, spec.key, href, shown, '外部服务', 'proxy'))
    sorted_entries = sorted(entries)
    cards = [_card(alias, href, label, shown, kind) for alias, _key, href, shown, label, kind in sorted_entries]
    catalog = ''.join(cards) or '<p class="empty">还没有登记应用。知识库、视频库写在本机 models.json；其他 HTTP 应用可自行注册入口。</p>'
    count = len(sorted_entries)
    catalog_json = json.dumps(
        [
            {'alias': alias, 'key': key, 'href': href, 'shown': shown, 'label': label, 'kind': kind}
            for alias, key, href, shown, label, kind in sorted_entries
        ],
        ensure_ascii=False,
    ).replace('</', '<\\/')
    spa_tags = _spa_entry_tags(static_dir)
    fallback_scripts = '' if spa_tags else f'''  <script>
    const storageKey = 'local-llm-deploy.gateway-api-key'
    document.querySelectorAll('a.card[href^="/services/"]').forEach(link => {{
      link.addEventListener('click', event => {{
        let key = ''
        try {{ key = (localStorage.getItem(storageKey) || '').trim() }} catch (error) {{ return }}
        if (!key || key.length > 8192 || /[\\r\\n]/.test(key)) return
        event.preventDefault()
        const href = link.getAttribute('href')
        fetch(href, {{ headers: {{ Authorization: 'Bearer ' + key }}, credentials: 'same-origin' }})
          .finally(() => {{ location.href = href }})
      }})
    }})
    if (location.protocol === 'http:' || location.protocol === 'https:') {{
      Promise.all([
        fetch('/api/system').then(r => r.ok ? r.json() : null).catch(() => null),
        fetch('/api/models').then(r => r.ok ? r.json() : null).catch(() => null),
      ]).then(([sys, mod]) => {{
        if (!sys && !mod) return
        const strip = document.getElementById('telemetry-strip')
        if (!strip) return
        if (mod && Array.isArray(mod.models)) {{
          const el = document.getElementById('t-models')
          if (el) el.textContent = mod.models.length + ' 个'
        }}
        if (sys && sys.cpu && typeof sys.cpu.idle === 'number') {{
          const pct = Math.max(0, Math.min(100, 100 - sys.cpu.idle))
          const el = document.getElementById('t-cpu')
          if (el) el.textContent = pct.toFixed(1) + '%'
        }}
        if (sys && sys.memory && typeof sys.memory.used_gb === 'number' && typeof sys.memory.total_gb === 'number') {{
          const el = document.getElementById('t-mem')
          if (el) el.textContent = sys.memory.used_gb.toFixed(1) + ' / ' + sys.memory.total_gb.toFixed(0) + ' GB'
        }}
        strip.classList.add('is-ready')
      }})
    }}
  </script>
  {THEME_TOGGLE_SCRIPT}'''
    head_style = (
        '<style>.ssr-fallback{display:none}</style><noscript><style>.ssr-fallback{display:block}</style></noscript>'
        if spa_tags
        else f'<style>{SHARED_CSS}{HOME_FALLBACK_CSS}</style>'
    )
    ssr_wrap_open = '<div class="ssr-fallback">' if spa_tags else ''
    ssr_wrap_close = '</div>' if spa_tags else ''
    page = f'''<!DOCTYPE html>
<html lang="zh-CN" data-theme="dark">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="dark light">
  <meta name="theme-color" content="#0b0b0c">
  <title>Local LLM · 本地网关</title>
  {THEME_BOOT_SCRIPT}
  {spa_tags}
  {head_style}
</head>
<body>
  <div id="app">{ssr_wrap_open}
{'' if spa_tags else '<div class="spatial-ambient" aria-hidden="true"><div class="spatial-orb spatial-orb--1"></div><div class="spatial-orb spatial-orb--2"></div><div class="spatial-orb spatial-orb--3"></div></div>'}
{render_nav("home")}
  <div class="page-wrap">
    <header class="hero">
      <div>
        <div class="eyebrow"><span class="eyebrow-line"></span>LOCAL INFERENCE · GATEWAY</div>
        <h1>本地网关<span>.</span></h1>
        <p>统一进入已登记的本地 AI 工作台、工具服务与外部挂载应用。</p>
      </div>
      <div class="hero-actions">
        <a class="btn btn--primary" href="/monitor/#/chat">开始对话</a>
        <a class="btn" href="/monitor/#/monitor">运行监控</a>
        <a class="btn guide" href="/api/guide">接口说明</a>
      </div>
    </header>
    <section id="telemetry-strip" class="telemetry-strip" aria-label="实时算力状态">
      <span class="telemetry-live"><span class="telemetry-dot" aria-hidden="true"></span>网关在线</span>
      <span class="telemetry-sep" aria-hidden="true"></span>
      <span class="telemetry-item">在线模型 <strong id="t-models">—</strong></span>
      <span class="telemetry-sep" aria-hidden="true"></span>
      <span class="telemetry-item">CPU <strong id="t-cpu">—</strong></span>
      <span class="telemetry-sep" aria-hidden="true"></span>
      <span class="telemetry-item">内存 <strong id="t-mem">—</strong></span>
      <a class="telemetry-link" href="/monitor/#/monitor">详细遥测 →</a>
    </section>
    <main>
      <div class="section-bar">
        <div class="section-title"><h2>应用与服务</h2><span class="count-pill">{count}</span></div>
        <span class="section-note">按名称排序 · 按 ⌘K 快速跳转</span>
      </div>
      <div class="grid">{catalog}</div>
    </main>
    <footer class="page-footer">
      <span>LOCAL LLM · EDITORIAL STUDIO</span>
      <a href="/api/guide">查看公开接口与 MCP 接入指南 →</a>
    </footer>
  </div>
  {ssr_wrap_close}</div>
  <script id="gateway-catalog" type="application/json">{catalog_json}</script>
{fallback_scripts}
</body>
</html>
'''
    return page.encode('utf-8')


HOME_FALLBACK_CSS = """
    .page-wrap { max-width: 1280px; margin: 0 auto; padding: 40px 28px 72px; }
    .hero { display: flex; align-items: flex-end; justify-content: space-between; gap: 24px; padding-bottom: 24px; border-bottom: 1px solid var(--line-soft); }
    .eyebrow { display: inline-flex; align-items: center; gap: 8px; font-size: 11px; font-weight: 600; letter-spacing: 0.14em; color: var(--accent); font-family: "JetBrains Mono", "SFMono-Regular", ui-monospace, monospace; }
    .eyebrow-line { width: 16px; height: 1.5px; background: var(--accent); border-radius: 1px; }
    h1 { margin: 10px 0 6px; font-size: 30px; font-weight: 650; letter-spacing: -0.03em; line-height: 1.25; }
    h1 span { color: var(--accent); }
    .hero p { margin: 0; color: var(--muted); font-size: 13.5px; max-width: 560px; }
    .hero-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; flex-shrink: 0; }
    .btn { display: inline-flex; align-items: center; gap: 7px; height: 34px; padding: 0 13px; border-radius: 9px; border: 1px solid var(--line); background-color: var(--panel); background-image: var(--card-sheen); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur); color: var(--text-secondary); font-size: 12.5px; font-weight: 500; white-space: nowrap; box-shadow: var(--shadow-sm), var(--glass-rim); transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease; }
    .btn:hover { background: var(--panel-hover); border-color: var(--line-strong); color: var(--text); }
    .btn--primary { background: var(--accent); border-color: var(--accent); color: var(--accent-fg); font-weight: 600; }
    .btn--primary:hover { background: var(--accent-hover); border-color: var(--accent-hover); color: var(--accent-fg); }
    .telemetry-strip { display: none; align-items: center; gap: 14px; flex-wrap: wrap; margin-top: 18px; padding: 10px 16px; border: 1px solid var(--line); border-radius: 12px; background-color: var(--panel); background-image: var(--card-sheen); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur); box-shadow: var(--shadow-sm), var(--glass-rim); font-size: 12px; color: var(--muted); font-variant-numeric: tabular-nums; }
    .telemetry-strip.is-ready { display: flex; }
    .telemetry-live { display: inline-flex; align-items: center; gap: 7px; color: var(--accent); font-weight: 600; }
    .telemetry-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
    .telemetry-sep { width: 1px; height: 12px; background: var(--line); }
    .telemetry-item { display: inline-flex; align-items: baseline; gap: 5px; }
    .telemetry-item strong { color: var(--text); font-weight: 600; font-family: "JetBrains Mono", "SFMono-Regular", ui-monospace, monospace; font-size: 12px; }
    .telemetry-link { margin-left: auto; color: var(--muted); font-size: 11.5px; }
    .telemetry-link:hover { color: var(--accent); }
    .section-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin: 26px 0 14px; }
    .section-title { display: flex; align-items: center; gap: 8px; }
    h2 { margin: 0; font-size: 13px; font-weight: 600; letter-spacing: 0.04em; color: var(--text-secondary); }
    .count-pill { font-size: 11px; padding: 1px 8px; border-radius: 999px; border: 1px solid var(--line); background: var(--panel-raised); color: var(--muted); font-variant-numeric: tabular-nums; }
    .section-note { font-size: 12px; color: var(--muted-soft); }
    .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 12px; }
    a.card { display: flex; align-items: center; gap: 14px; min-height: 92px; padding: 18px; border: 1px solid var(--line); border-radius: 14px; background-color: var(--panel); background-image: var(--card-sheen); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur); box-shadow: var(--shadow-sm), var(--glass-rim); transition: border-color 0.15s ease, background-color 0.15s ease, transform 0.15s ease; }
    a.card:hover { border-color: var(--accent-border); background-color: var(--panel-raised); transform: translateY(-1px); }
    .mark { display: grid; width: 40px; height: 40px; flex: none; place-items: center; border-radius: 10px; border: 1px solid var(--line); background: var(--panel-raised); color: var(--text-secondary); }
    .mark svg { width: 19px; height: 19px; display: block; }
    .mark--accent { background: var(--accent-soft); border-color: var(--accent-border); color: var(--accent); }
    .mark--blue { background: var(--blue-soft); border-color: var(--blue-border); color: var(--blue); }
    .mark--amber { background: var(--amber-soft); border-color: var(--amber-border); color: var(--amber); }
    .mark--purple { background: var(--purple-soft); border-color: var(--purple-border); color: var(--purple); }
    .card-body { min-width: 0; flex: 1; }
    .card-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    strong { font-size: 15px; font-weight: 600; color: var(--text); letter-spacing: -0.01em; }
    .kind-pill { font-size: 11px; color: var(--muted); padding: 1px 7px; border-radius: 999px; border: 1px solid var(--line); background: var(--bg-subtle); white-space: nowrap; }
    code { display: block; margin-top: 6px; color: var(--muted); font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .open { margin-left: auto; display: inline-flex; align-items: center; gap: 4px; color: var(--muted); font-size: 12px; font-weight: 500; white-space: nowrap; transition: color 0.15s ease, transform 0.15s ease; }
    .open svg { width: 13px; height: 13px; display: block; }
    a.card:hover .open { color: var(--accent); transform: translateX(2px); }
    .empty { margin: 0; padding: 36px 24px; border: 1px dashed var(--line-strong); border-radius: 14px; background: var(--panel); color: var(--muted); text-align: center; }
    .page-footer { margin-top: 48px; padding-top: 18px; border-top: 1px solid var(--line-soft); display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; font-size: 11.5px; color: var(--muted-soft); }
    .page-footer a { color: var(--muted); }
    .page-footer a:hover { color: var(--accent); }
    @media (max-width: 720px) {
      .page-wrap { padding: 24px 16px 56px; }
      .hero { flex-direction: column; align-items: flex-start; gap: 16px; }
      h1 { font-size: 24px; }
      .grid { grid-template-columns: 1fr; }
      .telemetry-link { margin-left: 0; }
    }
"""
