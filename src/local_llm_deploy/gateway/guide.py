"""Visitor-facing description of the current gateway. No upstreams or credentials."""
from __future__ import annotations

import html

from .ui_chrome import SHARED_CSS, THEME_BOOT_SCRIPT, THEME_TOGGLE_SCRIPT, render_nav


CAPABILITY_TEXT = {
    'chat': '对话与文本补全',
    'embedding': '文本向量',
    'rerank': '文档重排序',
    'asr': '音频转写',
    'tts': '语音合成',
}
APP_SUMMARY = {
    'knowledge': '外部知识库。请求沿这个入口转发，认证用知识库自己的凭据。',
    'video': '本机视频学习库。浏览不用网关密钥；入库和重试使用视频库自己的令牌。',
    'monitor': '运行监控和模型对话。本机打开页面时会领取控制台会话。',
    'agents': '本机 AI 探员。本机打开页面时会领取控制台会话。',
    'http': '自行登记的 HTTP 应用。网关按该路径转发，并带上访问者自己的 Authorization。',
}
ENDPOINT_TEXT = {
    '/v1/chat/completions': ('POST', '对话补全，JSON 或 SSE。'),
    '/v1/completions': ('POST', '文本补全。'),
    '/v1/responses': ('POST', 'OpenAI Responses。只有模型显式声明这个路径时才开放。'),
    '/v1/messages': ('POST', 'Anthropic Messages。只有模型显式声明这个路径时才开放。'),
    '/v1/embeddings': ('POST', '文本向量。'),
    '/v1/rerank': ('POST', '文档重排序，Jina 格式。'),
    '/v1/audio/transcriptions': ('POST', '音频转写，multipart 上传。'),
    '/v1/audio/speech': ('POST', '语音合成。JSON 输入，WAV 输出。'),
}
CAPABILITY_ROUTES = {
    'chat': ('/v1/chat/completions', '/v1/completions'),
    'embedding': ('/v1/embeddings',),
    'rerank': ('/v1/rerank',),
    'asr': ('/v1/audio/transcriptions',),
    'tts': ('/v1/audio/speech',),
}


def wants_html(accept) -> bool:
    header = (accept or '').lower()
    html_at = header.find('text/html')
    if html_at < 0:
        return False
    json_at = header.find('application/json')
    return json_at < 0 or html_at < json_at


def build_guide(apps, proxies, specs, discovered, *, mcp_hub=None) -> dict:
    applications = [_app(spec) for spec in (apps or {}).values()]
    services = [_service(spec) for spec in (proxies or {}).values()]
    models = _models(specs or {}, discovered or {})
    return {
        'title': '本地网关说明',
        'summary': '这里是当前登记的应用、外部服务、MCP 服务和模型接口。模型接口使用网关密钥，MCP 使用独立设备令牌。本说明可以直接打开。',
        'apps': sorted(applications, key=lambda item: (item['alias'], item['key'])),
        'services': sorted(services, key=lambda item: (item['alias'], item['key'])),
        'models': models,
        'mcp_hub': mcp_hub,
        'interfaces': _interfaces(models),
    }


def render_guide(payload: dict) -> bytes:
    sections = [
        _section('apps', '应用', payload['apps'], '当前没有登记应用。', _app_card),
        _section('services', '外部服务', payload['services'], '当前没有登记外部服务。', _service_card),
        _mcp_section(payload.get('mcp_hub')),
        _section('models', '模型', payload['models'], '当前没有登记模型。', _model_card),
        _section('interfaces', '模型接口', payload['interfaces'], '当前没有可调用的模型接口。', _interface_card),
    ]
    toc_items = [
        ('apps', '应用', len(payload['apps'])),
        ('services', '外部服务', len(payload['services'])),
        ('mcp-hub', 'MCP Hub 服务', len((payload.get('mcp_hub') or {}).get('services', []))),
        ('models', '模型', len(payload['models'])),
        ('interfaces', '模型接口', len(payload['interfaces'])),
    ]
    toc_html = ''.join(
        f'<a href="#{anchor}"><span>{html.escape(label)}</span><span class="toc-count">{count}</span></a>'
        for anchor, label, count in toc_items
    )
    page = f'''<!DOCTYPE html>
<html lang="zh-CN" data-theme="dark">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="dark light">
  <meta name="theme-color" content="#0b0b0c">
  <title>{html.escape(payload["title"])}</title>
  {THEME_BOOT_SCRIPT}
  <style>
    {SHARED_CSS}
    .doc-shell {{
      max-width: 1220px;
      margin: 0 auto;
      padding: 36px 28px 80px;
      display: grid;
      grid-template-columns: 210px minmax(0, 1fr);
      gap: 40px;
      align-items: start;
    }}
    .doc-toc {{
      position: sticky;
      top: 76px;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }}
    .doc-toc-title {{
      font-size: 11px;
      font-weight: 600;
      letter-spacing: 0.1em;
      color: var(--muted-soft);
      padding: 0 10px 8px;
      font-family: "JetBrains Mono", "SFMono-Regular", ui-monospace, monospace;
    }}
    .doc-toc a {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 7px 10px;
      border-radius: 7px;
      font-size: 13px;
      color: var(--muted);
      border: 1px solid transparent;
      transition: background 0.15s ease, color 0.15s ease;
    }}
    .doc-toc a:hover {{ background: var(--panel-hover); color: var(--text); }}
    .toc-count {{
      font-size: 11px;
      padding: 0 7px;
      border-radius: 999px;
      background: var(--panel-raised);
      border: 1px solid var(--line);
      color: var(--muted);
      font-variant-numeric: tabular-nums;
    }}
    .doc-back {{
      margin-top: 14px;
      padding-top: 14px;
      border-top: 1px solid var(--line-soft);
    }}
    main {{ min-width: 0; max-width: 840px; }}
    .doc-hero {{
      padding-bottom: 24px;
      border-bottom: 1px solid var(--line-soft);
      margin-bottom: 28px;
    }}
    .eyebrow {{
      display: inline-flex;
      align-items: center;
      gap: 8px;
      font-size: 11px;
      font-weight: 600;
      letter-spacing: 0.14em;
      color: var(--accent);
      font-family: "JetBrains Mono", "SFMono-Regular", ui-monospace, monospace;
    }}
    .eyebrow-line {{ width: 6px; height: 6px; background: var(--signal); border-radius: 0; }}
    h1 {{
      margin: 10px 0 8px;
      font-size: 28px;
      font-weight: 650;
      letter-spacing: -0.025em;
      line-height: 1.25;
    }}
    .lead {{ margin: 0 0 14px; color: var(--muted); font-size: 13.5px; line-height: 1.75; }}
    .doc-hero-links {{ display: flex; gap: 10px; flex-wrap: wrap; }}
    .doc-chip {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 5px 11px;
      border-radius: 7px;
      border: 1px solid var(--line);
      background: var(--panel);
      color: var(--text-secondary);
      font-size: 12px;
      font-weight: 500;
      transition: border-color 0.15s ease, color 0.15s ease, background 0.15s ease;
    }}
    .doc-chip:hover {{ border-color: var(--accent-border); background: var(--accent-soft); color: var(--text); }}
    .doc-section {{ margin-bottom: 36px; scroll-margin-top: 72px; }}
    h2 {{
      margin: 0 0 14px;
      font-size: 16px;
      font-weight: 600;
      letter-spacing: -0.015em;
      color: var(--text);
      display: flex;
      align-items: center;
      gap: 8px;
    }}
    h3 {{
      margin: 22px 0 10px;
      font-size: 14px;
      font-weight: 600;
      color: var(--text);
    }}
    p {{ margin: 0 0 10px; color: var(--text-secondary); line-height: 1.7; }}
    .card-list {{ display: flex; flex-direction: column; gap: 10px; }}
    article {{
      padding: 16px 20px;
      border: 1px solid var(--line);
      border-radius: 10px;
      background-color: var(--panel);
    }}
    .article-head {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
      margin-bottom: 5px;
    }}
    article strong {{ font-size: 14px; font-weight: 600; color: var(--text); }}
    article p {{ margin: 6px 0 0; font-size: 12.5px; color: var(--muted); }}
    .endpoint-title {{ display: inline-flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
    .method {{
      display: inline-flex;
      align-items: center;
      padding: 2px 7px;
      border-radius: 5px;
      font-size: 11px;
      font-weight: 650;
      letter-spacing: 0.04em;
      font-family: "JetBrains Mono", "SFMono-Regular", ui-monospace, monospace;
    }}
    .method--get {{ background: var(--blue-soft); border: 1px solid var(--blue-border); color: var(--blue); }}
    .method--post {{ background: var(--accent-soft); border: 1px solid var(--accent-border); color: var(--accent); }}
    .state-pill {{
      display: inline-flex;
      align-items: center;
      gap: 5px;
      font-size: 11px;
      font-weight: 550;
      padding: 2px 8px;
      border-radius: 999px;
      border: 1px solid var(--line);
      background: var(--panel-raised);
      color: var(--muted);
    }}
    .state-pill--ok {{
      background: var(--accent-soft);
      border-color: var(--accent-border);
      color: var(--accent);
    }}
    code {{
      color: var(--text-secondary);
      font-size: 12px;
      padding: 2px 6px;
      border-radius: 5px;
      background: var(--panel-raised);
      border: 1px solid var(--line-soft);
      overflow-wrap: anywhere;
    }}
    .code-wrap {{ position: relative; margin: 10px 0 16px; }}
    .copy-btn {{
      position: absolute;
      top: 8px;
      right: 8px;
      display: inline-flex;
      align-items: center;
      gap: 5px;
      padding: 4px 9px;
      border-radius: 6px;
      border: 1px solid var(--line);
      background: var(--panel);
      color: var(--muted);
      font-size: 11px;
      font-weight: 500;
      transition: color 0.15s ease, border-color 0.15s ease, background 0.15s ease;
    }}
    .copy-btn svg {{ width: 12px; height: 12px; display: block; }}
    .copy-btn:hover {{ color: var(--text); border-color: var(--line-strong); background: var(--panel-hover); }}
    .copy-btn.is-copied {{ color: var(--accent); border-color: var(--accent-border); background: var(--accent-soft); }}
    pre {{
      margin: 0;
      padding: 15px 16px;
      border: 1px solid var(--line);
      border-radius: 9px;
      background: var(--code-bg);
      overflow-x: auto;
    }}
    pre code {{
      color: var(--text-secondary);
      padding: 0;
      border: 0;
      background: transparent;
      overflow-wrap: normal;
      white-space: pre;
      font-size: 12px;
      line-height: 1.7;
    }}
    details {{
      margin: 10px 0;
      padding: 13px 18px;
      border: 1px solid var(--line);
      border-radius: 10px;
      background: var(--panel);
    }}
    summary {{
      cursor: pointer;
      font-weight: 600;
      font-size: 13px;
      color: var(--text);
    }}
    details p {{ margin: 10px 0 8px; font-size: 12.5px; color: var(--muted); }}
    ol {{ padding-left: 20px; margin: 8px 0 16px; color: var(--text-secondary); }}
    li {{ margin: 8px 0; font-size: 13px; line-height: 1.7; }}
    li strong {{ color: var(--text); margin-right: 6px; }}
    .inline-link {{ color: var(--accent); text-decoration: underline; text-underline-offset: 3px; }}
    .empty-note {{ color: var(--muted); font-size: 13px; }}
    @media (max-width: 900px) {{
      .doc-shell {{ grid-template-columns: 1fr; gap: 20px; padding: 24px 16px 60px; }}
      .doc-toc {{ position: static; flex-direction: row; flex-wrap: wrap; padding-bottom: 12px; border-bottom: 1px solid var(--line-soft); }}
      .doc-toc-title, .doc-back {{ display: none; }}
      .doc-toc a {{ padding: 5px 10px; font-size: 12px; border-color: var(--line); background: var(--panel); }}
    }}
  </style>
</head>
<body>
  <div class="spatial-ambient" aria-hidden="true">
    <div class="spatial-orb spatial-orb--1"></div>
    <div class="spatial-orb spatial-orb--2"></div>
    <div class="spatial-orb spatial-orb--3"></div>
  </div>
{render_nav("guide")}
  <div class="doc-shell">
    <aside class="doc-toc" aria-label="文档目录">
      <span class="doc-toc-title">ON THIS PAGE</span>
      {toc_html}
      <div class="doc-back"><a href="/">← 返回应用首页</a></div>
    </aside>
    <main>
      <header class="doc-hero">
        <div class="eyebrow"><span class="eyebrow-line"></span>GATEWAY · API REFERENCE</div>
        <h1>{html.escape(payload["title"])}</h1>
        <p class="lead">{html.escape(payload["summary"])}</p>
        <div class="doc-hero-links">
          <a class="doc-chip" href="/">返回首页</a>
          <a class="doc-chip" href="/monitor/#/monitor">打开运行监控</a>
          <a class="doc-chip" href="/mcp-hub/">打开 MCP Hub</a>
        </div>
      </header>
      {''.join(sections)}
    </main>
  </div>
  <script>
    const COPY_SVG = '<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><rect x="5.5" y="5.5" width="7.5" height="7.5" rx="1.5" stroke="currentColor" stroke-width="1.4"/><path d="M10.5 5.5V4A1.5 1.5 0 0 0 9 2.5H4A1.5 1.5 0 0 0 2.5 4v5A1.5 1.5 0 0 0 4 10.5h1.5" stroke="currentColor" stroke-width="1.4"/></svg>';
    const CHECK_SVG = '<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="m3.5 8.5 3 3 6-6.5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    document.querySelectorAll('pre').forEach(pre => {{
      const wrap = document.createElement('div');
      wrap.className = 'code-wrap';
      pre.parentNode.insertBefore(wrap, pre);
      wrap.appendChild(pre);
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'copy-btn';
      btn.innerHTML = COPY_SVG + '<span>复制</span>';
      btn.addEventListener('click', () => {{
        const text = pre.textContent || '';
        if (!navigator.clipboard) return;
        navigator.clipboard.writeText(text).then(() => {{
          btn.classList.add('is-copied');
          btn.innerHTML = CHECK_SVG + '<span>已复制</span>';
          setTimeout(() => {{ btn.classList.remove('is-copied'); btn.innerHTML = COPY_SVG + '<span>复制</span>'; }}, 1800);
        }}).catch(() => {{}});
      }});
      wrap.appendChild(btn);
    }});
  </script>
  {THEME_TOGGLE_SCRIPT}
</body>
</html>
'''
    return page.encode('utf-8')


def _app(spec) -> dict:
    return {
        'key': spec.key,
        'alias': spec.alias,
        'kind': spec.kind,
        'path': spec.endpoint,
        'summary': APP_SUMMARY.get(spec.kind, '已登记的应用。'),
    }


def _service(spec) -> dict:
    summary = '外部 HTTP 服务。从该路径进入，调用需要网关密钥。'
    if getattr(spec, 'websocket', False):
        summary += '支持 WebSocket。'
    return {
        'key': spec.key,
        'alias': spec.alias,
        'path': spec.prefix.rstrip('/') + '/',
        'summary': summary,
    }


def _models(specs, discovered) -> list:
    rows = []
    for key in sorted(set(specs) | set(discovered)):
        spec = specs.get(key)
        live = discovered.get(key)
        capabilities = tuple(live.capabilities if live is not None else spec.capabilities)
        explicit = live.endpoints if live is not None and live.endpoints is not None else None
        if explicit is None and spec is not None:
            explicit = spec.endpoints
        names = '、'.join(CAPABILITY_TEXT.get(item, item) for item in capabilities) or '未声明能力'
        if live is None:
            summary = f'已登记，当前不可路由。能力：{names}。'
        else:
            summary = f'当前可路由。能力：{names}。'
        defaults = tuple((spec.raw.get('default_for') if spec is not None else None) or ())
        if defaults:
            summary += '默认用于' + '、'.join(CAPABILITY_TEXT.get(item, item) for item in defaults) + '。'
        ollama = bool(getattr(live, 'ollama', False) or (spec is not None and spec.backend == 'ollama'))
        if ollama:
            summary += '也可以走 Ollama 原生接口 /api/ollama/。'
        rows.append({
            'key': key,
            'alias': live.alias if live is not None else spec.alias,
            'routable': live is not None,
            'ollama': ollama,
            'capabilities': list(capabilities),
            'summary': summary,
            'endpoints': _endpoint_rows(capabilities, explicit),
        })
    return rows


def _endpoint_rows(capabilities, explicit) -> list:
    if explicit is None:
        paths = tuple(path for capability in capabilities for path in CAPABILITY_ROUTES.get(capability, ()))
    else:
        paths = tuple(explicit)
    rows = []
    seen = set()
    for path in paths:
        if path in seen:
            continue
        seen.add(path)
        method, summary = ENDPOINT_TEXT.get(path, ('POST', '该模型声明的接口。'))
        rows.append({'method': method, 'path': path, 'summary': summary})
    return rows


def _interfaces(models) -> list:
    rows = [
        {'method': 'GET', 'path': '/api/guide', 'summary': '本说明。浏览器打开是页面，带 application/json 时返回同一份内容。', 'auth': '无需密钥', 'models': []},
        {'method': 'GET', 'path': '/v1/models', 'summary': '当前可路由模型的键和别名。', 'auth': '网关密钥', 'models': [item['key'] for item in models if item['routable']]},
        {'method': 'POST', 'path': '/api/<模型键>/', 'summary': '转到对应模型的后端。标准路径也可以写成 /api/<模型键>/v1/...。', 'auth': '网关密钥', 'models': [item['key'] for item in models]},
    ]
    grouped = {}
    for model in models:
        for endpoint in model['endpoints']:
            grouped.setdefault((endpoint['method'], endpoint['path']), []).append(model['key'])
    for (method, path), keys in sorted(grouped.items(), key=lambda item: item[0][1]):
        summary = ENDPOINT_TEXT.get(path, ('POST', '该模型声明的接口。'))[1]
        rows.append({'method': method, 'path': path, 'summary': summary, 'auth': '网关密钥', 'models': keys})
    ollama = [item['key'] for item in models if item['ollama']]
    if ollama:
        rows.append({
            'method': 'POST', 'path': '/api/ollama/',
            'summary': 'Ollama 原生接口，例如 /api/ollama/chat 和 /api/ollama/generate。经网关调度。',
            'auth': '网关密钥', 'models': ollama,
        })
    return rows


def _section(anchor: str, title: str, items, empty: str, render_item) -> str:
    body = (
        f'<p class="empty-note">{html.escape(empty)}</p>'
        if not items
        else '<div class="card-list">' + ''.join(render_item(item) for item in items) + '</div>'
    )
    return f'<section id="{anchor}" class="doc-section"><h2>{html.escape(title)}</h2>{body}</section>'


def _app_card(item) -> str:
    return _article(item['alias'], item['path'], item['summary'])


def _service_card(item) -> str:
    return _article(item['alias'], item['path'], item['summary'])


def _model_card(item) -> str:
    paths = '、'.join(endpoint['path'] for endpoint in item['endpoints']) or '无'
    badge = '<span class="state-pill state-pill--ok">可路由</span>' if item['routable'] else '<span class="state-pill">不可路由</span>'
    return _article(item['alias'], item['key'], item['summary'] + '接口：' + paths, badge=badge)


def _interface_card(item) -> str:
    models = '、'.join(item['models'])
    detail = item['summary'] + '认证：' + item['auth'] + ('。模型：' + models + '。' if models else '。')
    method = item['method'].upper()
    cls = 'method--get' if method == 'GET' else 'method--post'
    title_html = (
        f'<span class="endpoint-title">'
        f'<span class="method {cls}">{html.escape(method)}</span>'
        f'<strong>{html.escape(item["path"])}</strong>'
        f'</span>'
    )
    auth_badge = f'<span class="state-pill">{html.escape(item["auth"])}</span>'
    return f'<article><div class="article-head">{title_html}{auth_badge}</div><p>{html.escape(detail)}</p></article>'


def _mcp_section(hub):
    head = '<section id="mcp-hub" class="doc-section"><h2>MCP Hub 服务</h2>'
    if not hub:
        return head + '<p class="empty-note">当前没有登记 MCP 服务。</p></section>'
    states = {'disabled': '未启用', 'pending_restart': '等待应用配置', 'upstream_unavailable': '远端不可达',
              'unavailable': '当前不可用', 'unknown': '状态未确认', 'starting': '启动中',
              'error': '连接异常', 'stopped': '已停止', 'stale': '状态已过期', 'unhealthy': '连接异常'}
    rows = []
    for item in hub['services']:
        state = '当前可用' if item['available'] else states.get(item['status'], '状态未确认')
        detail = state + ' · ' + item['kind'] + ' · Streamable HTTP。'
        if item['tool_count'] is not None:
            detail += f'服务目录 {item["tool_count"]} 个工具，实际可用工具由设备权限决定。'
        badge = '<span class="state-pill state-pill--ok">当前可用</span>' if item['available'] else f'<span class="state-pill">{html.escape(state)}</span>'
        rows.append(_article(item['name'] + ' · ' + item['id'], item['url'] or '连接地址暂不可用', detail, badge=badge))
    if not rows:
        rows.append('<p class="empty-note">当前没有登记 MCP 服务。</p>')
    if hub['aggregate']:
        rows.append(_article('多个服务共用一个连接', hub['aggregate']['url'] or '', hub['aggregate']['summary']))
    details = '<p>' + html.escape(hub['authentication']['summary']) + '</p>'
    details += '<p>' + html.escape(' '.join(item['name'] + '：' + item['summary'] for item in hub['permissions'])) + '</p>'
    return (head + '<p>' + html.escape(hub['summary']) + '</p>' + details
            + '<p><a class="inline-link" href="/mcp-hub/">打开 Hub 管理页面</a></p>'
            + '<div class="card-list">' + ''.join(rows) + '</div>'
            + _mcp_setup(hub) + '</section>')


def _mcp_setup(hub):
    setup = hub.get('token_setup')
    if not setup:
        return ''
    sections = ['<h3>' + html.escape(setup['title']) + '</h3><ol>']
    for step in setup['steps']:
        sections.append('<li><strong>' + html.escape(step['title']) + '</strong>'
                        + html.escape(step['detail']) + '</li>')
    sections.append('</ol><h3>MCP 连接配置示例</h3>')
    for note in hub.get('connection_notes', []):
        sections.append('<p>' + html.escape(note) + '</p>')
    examples = hub.get('connection_examples', [])
    if not examples:
        sections.append('<p class="empty-note">当前没有可生成配置示例的服务地址；请先由管理员配置并启用服务，再从可访问 Hub 的地址打开本说明。</p>')
    for example in examples:
        sections.append('<h3>' + html.escape(example['name'] + ' · ' + example['service_id']) + '</h3>')
        if not example['available']:
            sections.append('<p class="empty-note">此入口当前未就绪；配置示例可提前保存，连接前请先确认上方服务状态。</p>')
        for config in example['configs']:
            sections.append('<details><summary>' + html.escape(config['client']) + ' · <code>'
                            + html.escape(config['config_file']) + '</code></summary>'
                            + '<p>选择代码文本即可复制；合并到现有配置后替换令牌占位符。</p><pre><code>'
                            + html.escape(config['content']) + '</code></pre></details>')
    sections.append('<h3>确认接入成功</h3><ol>')
    for step in hub.get('verification', []):
        sections.append('<li>' + html.escape(step) + '</li>')
    sections.append('</ol>')
    return ''.join(sections)


def _article(title, path, summary, *, badge: str = '') -> str:
    path_html = f'<code>{html.escape(path)}</code>' if path else ''
    return (
        '<article>'
        f'<div class="article-head"><strong>{html.escape(title)}</strong>{badge}</div>'
        f'{path_html}'
        f'<p>{html.escape(summary)}</p>'
        '</article>'
    )
