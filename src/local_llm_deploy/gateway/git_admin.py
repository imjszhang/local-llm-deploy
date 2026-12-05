"""Gateway-side Git service management and bounded device protocol ingress."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from .app_registry import AppRegistrationStore
from .mounted_auth import signing_key
from .routing import RoutingError

ADMIN = '/git-admin-api/v1'
AGENT = '/git-agent-api/v1'
MAX_BODY = 1024 * 1024
AGENT_ROUTES = frozenset(('pair', 'heartbeat', 'claim', 'started', 'renew', 'complete', 'snapshot'))


def is_git_path(path):
    return any(path == prefix or path.startswith(prefix + '/')
               for prefix in ('/git-admin-api', '/git-agent-api', '/git-admin'))


def register_projects(paths):
    from ..git_service.config import ConfigStore
    config = ConfigStore(paths).load()
    key_lines = paths.api_key.read_text().splitlines() if paths.api_key.is_file() else []
    root_key = key_lines[0].strip() if key_lines else ''
    if not root_key:
        raise ValueError('请先配置网关管理员密钥')
    upstream = config['app']['upstream']
    manifest = Path(paths.static) / 'projects-manifest.json'
    assets = []
    if manifest.is_file():
        published = json.loads(manifest.read_text())
        assets = ['/' + row['path'] for row in published['files'] if row['path'].startswith('projects-assets/')]
    spec = AppRegistrationStore(paths.registry).register(config['app']['key'], {
        'kind': 'http', 'alias': 'Git 项目', 'prefix': config['app']['prefix'], 'upstream': upstream,
        'auth': {'gateway': 'console', 'upstream': 'signed-v1', 'explicit_login': True,
                 'public_assets': assets},
    })
    key_file = Path(config['app']['key_file'])
    key_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Replace atomically so a running service never observes a partially written key.
    temporary = key_file.with_suffix('.tmp')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(signing_key(root_key, spec))
    os.replace(temporary, key_file)
    key_file.chmod(0o600)
    return {'endpoint': spec.endpoint, 'key': spec.key}


def authorize(handler):
    if (len(handler.headers.get_all('Authorization', [])) != 1 or
            not handler.context.auth.matches_configured_key(handler.headers.get('Authorization'))):
        raise RoutingError(401, 'Git 服务管理需要管理员密钥')
    handler.context.mounted_auth.check_origin(handler)
    handler._content_length(MAX_BODY)


def preflight(handler):
    path = urlsplit(handler.path).path
    if path.startswith('/git-admin-api'):
        authorize(handler)
    elif path.startswith('/git-agent-api'):
        route = path.removeprefix(AGENT + '/')
        if route not in AGENT_ROUTES or handler.command != 'POST' or urlsplit(handler.path).query:
            raise RoutingError(404, '设备协议入口不存在')
        handler._content_length(MAX_BODY)
        if route != 'pair' and len(handler.headers.get_all('Authorization', [])) != 1:
            raise RoutingError(401, '需要设备令牌')
        if handler.headers.get('Origin'):
            handler.context.mounted_auth.check_origin(handler)


def _json(writer, value, status=200):
    data = json.dumps({'data': value}, ensure_ascii=False).encode()
    writer.start(status, {'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store'},
                 content_length=len(data))
    writer.write(data)
    writer.finish()


def dispatch(handler, writer):
    path = urlsplit(handler.path).path
    if path in ('/git-admin', '/git-admin/'):
        if handler.command not in ('GET', 'HEAD'):
            raise RoutingError(405, '只支持读取管理页面')
        handler._send_document(ADMIN_PAGE.encode())
        return
    preflight(handler)
    from ..git_service.config import ConfigStore
    from ..git_service.controller import GitController
    from ..git_service.gitea_controller import GiteaController
    paths = handler.context.paths
    try:
        store = ConfigStore(paths)
        if path.startswith(AGENT + '/'):
            config = store.load()
            route = path[len(AGENT):]
            target = config['app']['upstream'] + f'/agent/v1{route}'
            headers = {'Content-Type': 'application/json'}
            if handler.headers.get('Authorization'):
                headers['Authorization'] = handler.headers['Authorization']
            handler.context.transport.forward(handler, writer, target, 'POST', handler._body(MAX_BODY), headers, timeout=30)
            return
        if urlsplit(handler.path).query:
            raise RoutingError(400, '管理请求不接受查询参数')
        if path == ADMIN + '/status' and handler.command == 'GET':
            return _json(writer, {'git-service': GitController(paths).status(), 'gitea': GiteaController(paths).status()})
        if path == ADMIN + '/config' and handler.command == 'GET':
            return _json(writer, store.load())
        if handler.command in ('POST', 'PUT'):
            if handler.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                raise RoutingError(415, '需要 JSON 请求')
            body = json.loads(handler._body(MAX_BODY) or b'{}')
            if not isinstance(body, dict):
                raise ValueError('请求必须为 JSON 对象')
        else:
            body = {}
            if handler._content_length():
                raise ValueError('读取请求不能包含正文')
        if path == ADMIN + '/config' and handler.command == 'PUT':
            return _json(writer, store.save(body))
        if path == ADMIN + '/mount' and handler.command == 'POST':
            result = register_projects(paths)
            handler.context.reload_apps()
            return _json(writer, result)
        match = re.fullmatch(re.escape(ADMIN) + r'/services/(git-service|gitea)/(plan|start|stop|restart|logs)', path)
        if match:
            name, action = match.groups()
            expected = 'GET' if action in ('plan', 'logs') else 'POST'
            if handler.command != expected:
                raise RoutingError(405, '请求方法不受支持')
            controller = GitController(paths) if name == 'git-service' else GiteaController(paths)
            return _json(writer, getattr(controller, action)())
        raise RoutingError(404, 'Git 服务管理入口不存在')
    except (ValueError, OSError, RuntimeError) as error:
        if isinstance(error, RoutingError):
            raise
        raise RoutingError(400, str(error)) from None


ADMIN_PAGE = r'''<!doctype html>
<html lang="zh-CN">
  <meta charset="utf-8" /><meta
    name="viewport"
    content="width=device-width,initial-scale=1"
  />
  <title>Git 服务管理</title
  ><style>
    body {
      font: 16px system-ui;
      background: #f6f3ec;
      color: #242b28;
      max-width: 900px;
      margin: 50px auto;
      padding: 24px;
    }
    h1 {
      font-size: 36px;
    }
    a {
      color: #25674c;
    }
    button,
    input,
    textarea {
      font: inherit;
      padding: 10px;
      border: 1px solid #bbc4bb;
      border-radius: 6px;
    }
    button {
      cursor: pointer;
      background: #e1ebdf;
      margin: 4px;
    }
    input {
      width: 300px;
    }
    pre,
    textarea {
      background: white;
      padding: 20px;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }
    textarea {
      width: 95%;
      height: 280px;
    }
    #message {
      color: #a33525;
    }
    section {
      padding: 20px 0;
      border-top: 1px solid #d4d8d1;
    }
  </style>
  <a href="/">应用首页</a>
  ·
  <a href="/projects/">项目工作台</a>
  <h1>Git 服务管理</h1>
  <p>使用管理员密钥管理 Git 项目服务和 Gitea。</p>
  <form id="login">
    <input
      id="key"
      type="password"
      autocomplete="off"
      placeholder="管理员密钥"
      required
    /><button>连接</button>
  </form>
  <p id="message" role="status"></p>
  <div id="controls" hidden>
    <section>
      <h2>服务状态</h2>
      <pre id="status"></pre>
      <div id="actions"></div>
      <button id="mount">更新项目入口</button>
    </section>
    <section>
      <h2>服务配置</h2>
      <textarea id="config" aria-label="服务配置"></textarea><br /><button
        id="save"
      >
        保存配置
      </button>
      <p>监听配置在服务重启后生效。</p>
    </section>
    <section>
      <h2>操作结果</h2>
      <pre id="result"></pre>
    </section>
  </div>
  <script>
    let credential = "";
    const el = (id) => document.getElementById(id);
    async function api(path, method = "GET", body) {
      const r = await fetch("/git-admin-api/v1/" + path, {
        method,
        headers: {
          Authorization: "Bearer " + credential,
          "Content-Type": "application/json",
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      const j = await r.json();
      if (!r.ok)
        throw new Error(
          typeof j.error === "string" ? j.error : JSON.stringify(j.error),
        );
      return j.data;
    }
    async function refresh() {
      el("status").textContent = JSON.stringify(await api("status"), null, 2);
    }
    async function run(fn) {
      el("message").textContent = "";
      try {
        await fn();
      } catch (e) {
        el("message").textContent = e.message;
      }
    }
    el("login").onsubmit = (e) => {
      e.preventDefault();
      credential = el("key").value;
      el("key").value = "";
      run(async () => {
        await refresh();
        el("config").value = JSON.stringify(await api("config"), null, 2);
        el("controls").hidden = false;
      });
    };
    for (const service of ["git-service", "gitea"]) {
      const p = document.createElement("p");
      p.append(service + " ");
      for (const [action, label] of Object.entries({
        start: "启动",
        stop: "停止",
        restart: "重启",
        plan: "启动计划",
        logs: "日志",
      })) {
        const b = document.createElement("button");
        b.textContent = label;
        b.onclick = () =>
          run(async () => {
            b.disabled = true;
            try {
              el("result").textContent = JSON.stringify(
                await api(
                  "services/" + service + "/" + action,
                  ["plan", "logs"].includes(action) ? "GET" : "POST",
                  ["plan", "logs"].includes(action) ? undefined : {},
                ),
                null,
                2,
              );
              await refresh();
            } finally {
              b.disabled = false;
            }
          });
        p.append(b);
      }
      el("actions").append(p);
    }
    el("save").onclick = () =>
      run(async () => {
        el("config").value = JSON.stringify(
          await api("config", "PUT", JSON.parse(el("config").value)),
          null,
          2,
        );
        el("message").textContent = "配置已保存";
      });
    el("mount").onclick = () =>
      run(async () => {
        el("result").textContent = JSON.stringify(
          await api("mount", "POST", {}),
          null,
          2,
        );
      });
  </script>
</html>
'''
