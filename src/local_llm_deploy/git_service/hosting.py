"""Bounded Gitea API integration. Credentials stay on the project server."""
from __future__ import annotations

import json
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .store import GitError, text


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GiteaClient:
    def __init__(self, config, *, timeout=10):
        self.config = config['gitea'] if 'gitea' in config else config
        self.timeout = timeout
        self.base_url = self.config['public_url'].rstrip('/')
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, method, path, payload=None):
        try:
            token = Path(self.config['api_token_file']).read_text().strip()
        except OSError:
            raise GitError('请配置 Gitea API 令牌文件', 503, 'hosting_credentials') from None
        if not token or any(c.isspace() for c in token):
            raise GitError('Gitea API 令牌文件无效', 503, 'hosting_credentials')
        data = json.dumps(payload).encode() if payload is not None else None
        request = Request(self.base_url + '/api/v1' + path, data=data, method=method,
                          headers={'Authorization': 'token ' + token, 'Accept': 'application/json',
                                   'Content-Type': 'application/json'})
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                body = response.read(4 * 1024 * 1024 + 1)
                if len(body) > 4 * 1024 * 1024:
                    raise GitError('Gitea 响应过大', 502)
                return json.loads(body) if body else {}
        except HTTPError as error:
            code = 'hosting_not_found' if error.code == 404 else 'hosting_error'
            raise GitError('Gitea 请求失败（HTTP %d）' % error.code,
                           error.code if error.code in (401, 403, 404, 409, 422) else 502, code) from None
        except (URLError, TimeoutError, OSError, ValueError):
            raise GitError('无法连接 Gitea 或响应无效', 503, 'hosting_unavailable') from None

    def connection(self):
        user = self.request('GET', '/user')
        return {'available': True, 'login': user['login'], 'url': self.base_url}

    @staticmethod
    def _name(value):
        text(value, '仓库或账号名称', maximum=100)
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', value):
            raise GitError('仓库或账号名称无效')
        return value

    def create_repository(self, payload):
        name = self._name(payload.get('name'))
        login = self.request('GET', '/user')['login']
        owner = self._name(payload.get('owner') or login)
        path = '/repos/' + quote(owner, safe='') + '/' + quote(name, safe='')
        try:
            repo = self.request('GET', path)
        except GitError as error:
            if error.code != 'hosting_not_found':
                raise
            create_path = '/user/repos' if owner == login else '/orgs/' + quote(owner, safe='') + '/repos'
            try:
                repo = self.request('POST', create_path, {'name': name, 'private': True, 'auto_init': False,
                                                        'description': str(payload.get('description', ''))[:2000]})
            except GitError as create_error:
                # A concurrent create or lost response may already have created the repository.
                if create_error.status not in (409, 422, 502, 503):
                    raise
                try:
                    repo = self.request('GET', path)
                except GitError:
                    raise create_error from None
        if repo.get('private') is not True:
            raise GitError('同名仓库已存在且不是私有仓库，请选择其他名称', 409)
        return {'name': repo['name'], 'owner': repo['owner']['login'], 'provider_id': repo['id'],
                'provider': self.base_url, 'remote_url': repo.get('ssh_url') or repo['clone_url'],
                'html_url': repo['html_url'], 'project_id': payload['project_id']}

    def summary(self, repository):
        repo = self.request('GET', '/repositories/' + str(int(repository['provider_id'])))
        owner, name = self._name(repo['owner']['login']), self._name(repo['name'])
        path = '/repos/' + quote(owner, safe='') + '/' + quote(name, safe='')
        pulls = self.request('GET', path + '/pulls?state=open&limit=20')
        return {'available': True, 'name': name, 'owner': owner, 'remote_url': repo.get('ssh_url') or repo['clone_url'],
                'default_branch': repo.get('default_branch'), 'html_url': repo.get('html_url'),
                'updated_at': repo.get('updated_at'), 'pull_requests': [
                    {'number': pr['number'], 'title': pr['title'], 'html_url': pr['html_url']} for pr in pulls]}
