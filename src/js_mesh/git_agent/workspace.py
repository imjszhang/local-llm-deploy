"""Bounded Git commands on explicitly allowed device directories."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import time
from urllib.parse import urlsplit

class GitError(ValueError):
    pass


class GitUncertain(GitError):
    """A command may have changed state before its result became unavailable."""


def digest(data):
    return hashlib.sha256(data).hexdigest()


@contextmanager
def directory_lock(path):
    """Coordinate independent Agent state directories using the actual directory inode."""
    directory = Path(path)
    while not directory.is_dir():
        directory = directory.parent
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def validate_remote(value):
    if not isinstance(value, str) or not value or value.startswith('-') or any(ord(c) < 32 for c in value):
        raise GitError('远端地址无效')
    parsed = urlsplit(value)
    if parsed.scheme in ('https', 'http', 'ssh'):
        if not parsed.hostname or parsed.password or (parsed.scheme != 'ssh' and parsed.username):
            raise GitError('远端地址不能包含密码或 HTTP 用户信息')
        if parsed.query or parsed.fragment:
            raise GitError('远端地址不能包含查询或片段')
        return value
    if '://' not in value and re.fullmatch(r'(?:[A-Za-z0-9_.-]+@)?[A-Za-z0-9_.-]+:[A-Za-z0-9_./~-]+', value):
        return value
    raise GitError('远端地址只支持 HTTP(S) 或 SSH')


class GitWorkspace:
    def __init__(self, roots, state_dir, *, timeout=120, output_limit=256 * 1024,
                 process_callback=None, intent_callback=None):
        self.roots = [Path(root).expanduser().resolve() for root in roots]
        if not self.roots:
            raise GitError('至少配置一个允许的工作目录')
        self.state_dir = Path(state_dir)
        self.timeout = timeout
        self.output_limit = output_limit
        self.process_callback = process_callback
        self.intent_callback = intent_callback
        self.cancel_event = None

    def allowed_path(self, value):
        if not isinstance(value, str) or not value or '\x00' in value:
            raise GitError('工作目录无效')
        path = Path(value).expanduser().resolve()
        if not any(path == root or root in path.parents for root in self.roots):
            raise GitError('工作目录超出设备允许的根目录')
        return path

    def git(self, path, *args, check=True, write=False, limit=None):
        env = os.environ.copy()
        for name in tuple(env):
            if name.startswith(('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_CONFIG_',
                                'GIT_OBJECT_DIRECTORY', 'GIT_ALTERNATE_OBJECT_DIRECTORIES')):
                env.pop(name, None)
        env.update(GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never', GIT_OPTIONAL_LOCKS='0',
                   LC_ALL='C', GIT_PAGER='cat', GIT_LITERAL_PATHSPECS='1')
        env.setdefault('GIT_SSH_COMMAND', 'ssh -oBatchMode=yes -oConnectTimeout=15')
        command = ['git', '-c', 'protocol.file.allow=never', '-c', 'protocol.ext.allow=never',
                   '-c', 'core.fsmonitor=false', '-C', str(path), *args]
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, env=env, start_new_session=True)
        if self.process_callback:
            self.process_callback(child.pid)
        output = {'stdout': bytearray(), 'stderr': bytearray()}
        maximum = self.output_limit if limit is None else limit
        truncated = False
        deadline = time.monotonic() + self.timeout
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(child.stdout, selectors.EVENT_READ, 'stdout')
                selector.register(child.stderr, selectors.EVENT_READ, 'stderr')
                while selector.get_map():
                    if self.cancel_event is not None and self.cancel_event.is_set():
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait()
                        raise GitUncertain('收到取消请求，Git 已停止，请核对操作结果')
                    if time.monotonic() > deadline:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait()
                        error = GitUncertain if write else GitError
                        raise error('Git 操作超时，请核对仓库状态')
                    for key, _ in selector.select(.1):
                        chunk = os.read(key.fileobj.fileno(), 65536)
                        if not chunk:
                            selector.unregister(key.fileobj)
                            continue
                        stream = output[key.data]
                        available = maximum - len(stream)
                        stream.extend(chunk[:max(0, available)])
                        truncated = truncated or len(chunk) > available
            code = child.wait(timeout=2)
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()
            child.stdout.close()
            child.stderr.close()
            if self.process_callback:
                self.process_callback(None)
        stdout, stderr = bytes(output['stdout']), bytes(output['stderr'])
        if check and code:
            message = stderr.decode('utf-8', 'replace')[-4000:].strip() or 'Git 操作失败'
            raise GitError(message)
        return stdout, code, truncated

    def text(self, path, *args, check=True, write=False):
        raw, code, truncated = self.git(path, *args, check=check, write=write)
        if truncated:
            raise GitError('Git 输出超过上限')
        return raw.decode('utf-8', 'surrogateescape').strip()

    def metadata(self, value, identifier=None):
        path = self.allowed_path(value)
        root = Path(self.text(path, 'rev-parse', '--show-toplevel')).resolve()
        if root != path:
            raise GitError('登记路径必须是 Git 工作区根目录')
        common = Path(self.text(path, 'rev-parse', '--git-common-dir'))
        common = (path / common).resolve() if not common.is_absolute() else common.resolve()
        self.allowed_path(str(common))
        private = Path(self.text(path, 'rev-parse', '--git-dir'))
        private = (path / private).resolve() if not private.is_absolute() else private.resolve()
        remotes = {}
        for name in self.text(path, 'remote').splitlines():
            value = self.text(path, 'remote', 'get-url', name, check=False)
            try:
                remotes[name] = validate_remote(value)
            except GitError:
                remotes[name] = '<unsupported-or-redacted>'
        return {'id': identifier, 'path': str(path), 'git_common_dir': str(common),
                'clone_id': digest(os.fsencode(str(common)))[:32],
                'kind': 'worktree' if private != common else 'clone', 'remotes': remotes}

    def snapshot(self, path):
        path = self.allowed_path(str(path))
        raw, _, truncated = self.git(path, 'status', '--porcelain=v2', '--branch', '-z')
        if truncated:
            raise GitError('仓库状态超过上限')
        entries = raw.decode('utf-8', 'replace').split('\x00')
        result = {'head': None, 'branch': None, 'upstream': None, 'ahead': None, 'behind': None,
                  'files': [], 'observed_at': time.time()}
        index = 0
        while index < len(entries):
            entry = entries[index]
            index += 1
            if entry.startswith('# branch.oid '):
                value = entry[13:]
                result['head'] = None if value == '(initial)' else value
            elif entry.startswith('# branch.head '):
                value = entry[14:]
                result['branch'] = None if value == '(detached)' else value
            elif entry.startswith('# branch.upstream '):
                result['upstream'] = entry[18:]
            elif entry.startswith('# branch.ab '):
                ahead, behind = entry[12:].split()
                result.update(ahead=int(ahead[1:]), behind=int(behind[1:]))
            elif entry.startswith(('1 ', '2 ', 'u ')):
                parts = entry.split(' ', {'1': 8, '2': 9, 'u': 10}[entry[0]])
                row = {'path': parts[-1], 'status': parts[1]}
                if entry.startswith('2 '):
                    row['original_path'] = entries[index]
                    index += 1
                result['files'].append(row)
            elif entry.startswith('? '):
                result['files'].append({'path': entry[2:], 'status': '??'})
        result['dirty'] = bool(result['files'])
        result['changed_count'] = len(result['files'])
        result['conflicted'] = any('U' in row['status'] for row in result['files'])
        git_dir = Path(self.text(path, 'rev-parse', '--git-dir'))
        git_dir = (path / git_dir).resolve()
        result['operation_in_progress'] = next((name for name in ('MERGE_HEAD', 'rebase-merge', 'rebase-apply',
                                                   'CHERRY_PICK_HEAD', 'REVERT_HEAD') if (git_dir / name).exists()), None)
        fetch_head = Path(self.text(path, 'rev-parse', '--git-path', 'FETCH_HEAD'))
        fetch_head = (path / fetch_head).resolve()
        result['last_fetch_at'] = fetch_head.stat().st_mtime if fetch_head.exists() else None
        return result

    def paths(self, root, values):
        if not isinstance(values, list) or not values or len(values) > 1000:
            raise GitError('请选择 1–1000 个完整文件')
        selected = []
        for value in values:
            if not isinstance(value, str) or not value or '\x00' in value:
                raise GitError('文件路径无效')
            path = Path(value)
            if path.is_absolute() or '..' in path.parts or value.startswith(':'):
                raise GitError('文件路径必须位于工作区内')
            target = root / path
            parent = target.parent.resolve()
            if root != parent and root not in parent.parents:
                raise GitError('文件路径超出工作区')
            if target.is_dir() and not target.is_symlink():
                raise GitError('提交预览需要完整文件路径，不能选择目录')
            selected.append(path.as_posix())
        return sorted(set(selected))

    def fingerprint(self, root, paths):
        files = {}
        for value in paths:
            target = root / value
            if target.is_symlink():
                data = b'link:' + os.fsencode(os.readlink(target))
            elif target.is_file():
                if target.stat().st_size > 64 * 1024 * 1024:
                    raise GitError('选定文件超过 64 MiB，请使用本地 Git 或 LFS')
                data = b'file:' + str(target.stat().st_mode & 0o111).encode() + b':' + target.read_bytes()
            elif target.exists():
                raise GitError('选定路径不是普通文件')
            else:
                data = b'missing'
            files[value] = digest(data)
        staged, _, truncated = self.git(root, 'ls-files', '--stage', '-z')
        if truncated:
            raise GitError('暂存区超过预览上限')
        head = self.text(root, 'rev-parse', '--verify', 'HEAD', check=False) or None
        return {'head': head, 'index': digest(staged), 'files': files, 'paths': paths}

    def diff(self, root, paths=None):
        suffix = ['--', *paths] if paths else ['--']
        unstaged, _, a = self.git(root, 'diff', '--no-ext-diff', '--no-textconv', *suffix)
        staged, _, b = self.git(root, 'diff', '--cached', '--no-ext-diff', '--no-textconv', *suffix)
        content = staged + unstaged
        # New untracked files have no Git diff; show their bounded contents in the preview.
        for value in paths or []:
            if len(content) >= self.output_limit:
                a = True
                break
            tracked, _, _ = self.git(root, 'ls-files', '--', value)
            file = root / value
            if not tracked and file.is_file() and not file.is_symlink():
                with file.open('rb') as stream:
                    data = stream.read(65537)
                if b'\x00' in data:
                    content += ('\nNew binary file: ' + value + '\n').encode()
                else:
                    content += ('\nNew file: ' + value + '\n').encode() + data[:65536]
                a = a or len(data) > 65536
        return {'diff': content[:self.output_limit].decode('utf-8', 'replace'),
                'truncated': a or b or len(content) > self.output_limit}

    def _ref(self, root, value, *, branch=False):
        if not isinstance(value, str) or not value or value.startswith('-') or '\x00' in value:
            raise GitError('Git 引用无效')
        if branch:
            if value == 'HEAD':
                raise GitError('分支名称不能为 HEAD')
            self.text(root, 'check-ref-format', 'refs/heads/' + value)
            return value
        resolved = self.text(root, 'rev-parse', '--verify', '--end-of-options', value + '^{commit}')
        if not re.fullmatch('[a-f0-9]{40,64}', resolved):
            raise GitError('基准提交无效')
        return resolved

    def _remote(self, root, value):
        if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+', value) or value.startswith('-'):
            raise GitError('远端名称无效')
        validate_remote(self.text(root, 'remote', 'get-url', value))
        # Git permits a different push URL, which must pass the same transport policy.
        validate_remote(self.text(root, 'remote', 'get-url', '--push', value))
        return value

    def _intent(self, value):
        if self.intent_callback:
            self.intent_callback(value)

    def execute(self, job):
        operation = job['operation']
        params = job.get('parameters') or {}
        workspace = job.get('workspace') or {}
        target = params.get('path') if operation == 'clone' else workspace.get('path') or params.get('path')
        root = self.allowed_path(target)
        locks = [str(root.parent)] if operation == 'clone' else []
        if operation != 'clone':
            meta = self.metadata(str(root), job.get('workspace_id'))
            locks.append(meta['git_common_dir'])
        if operation == 'worktree':
            locks.append(str(self.allowed_path(params.get('path')).parent))
        with ExitStack() as stack:
            for lock in sorted(set(locks)):
                stack.enter_context(directory_lock(lock))
            return self._execute_locked(job, root)

    def _execute_locked(self, job, root):
        operation = job['operation']
        params = job.get('parameters') or {}
        expected = job.get('expected_state') or {}
        if operation == 'clone':
            if root.exists():
                raise GitError('clone 目标目录已存在')
            url = validate_remote((job.get('repository') or {}).get('remote_url') or params.get('remote_url'))
            root.parent.mkdir(parents=True, exist_ok=True)
            self._intent({'operation': operation, 'path': str(root), 'remote_url': url})
            try:
                self.text(root.parent, 'clone', '--', url, str(root), write=True)
            except GitError as error:
                if root.exists():
                    raise GitUncertain('clone 未完成，目标目录已保留，请核对后恢复') from error
                raise
            return self._result(root, job.get('workspace_id'))
        snapshot = self.snapshot(root)
        if operation in ('register', 'status'):
            return self._result(root, job.get('workspace_id'))
        if operation == 'diff':
            paths = self.paths(root, params['paths']) if params.get('paths') else None
            return {**self.diff(root, paths), 'snapshot': snapshot}
        if operation == 'preview':
            paths = self.paths(root, params.get('paths'))
            return {**self.diff(root, paths), 'expected_state': self.fingerprint(root, paths), 'snapshot': snapshot}
        if operation not in ('fetch',) and 'head' not in expected:
            raise GitError('写操作需要预期 HEAD，请刷新工作区后重试')
        if 'head' in expected and expected['head'] != snapshot['head']:
            raise GitError('HEAD 已变化，请重新预览')
        if snapshot['operation_in_progress'] or snapshot['conflicted']:
            raise GitError('工作区有未完成的合并或冲突，请先在本地处理')
        if operation == 'commit':
            paths = self.paths(root, params.get('paths'))
            actual = self.fingerprint(root, paths)
            if expected != actual:
                raise GitError('暂存区或选定文件已变化，请重新预览')
            staged_raw, _, staged_truncated = self.git(root, 'diff', '--cached', '--name-only', '-z')
            if staged_truncated:
                raise GitError('暂存文件列表超过上限')
            staged = staged_raw.decode('utf-8', 'surrogateescape').split('\x00')
            if set(filter(None, staged)) - set(paths):
                raise GitError('暂存区包含未选定文件，请先处理已有暂存内容')
            message = params.get('message')
            if not isinstance(message, str) or not message.strip() or len(message) > 10000 or '\x00' in message:
                raise GitError('提交说明不能为空或超过 10000 字符')
            self.text(root, 'add', '--', *paths, write=True)
            after_stage = self.fingerprint(root, paths)
            if after_stage['files'] != expected['files'] or after_stage['head'] != expected['head']:
                raise GitError('文件在暂存期间变化，请重新预览')
            staged_raw, _, staged_truncated = self.git(root, 'diff', '--cached', '--name-only', '-z')
            staged = staged_raw.decode('utf-8', 'surrogateescape').split('\x00')
            if staged_truncated or set(filter(None, staged)) - set(paths):
                raise GitError('暂存区在执行期间加入了其他文件，请重新预览')
            tree = self.text(root, 'write-tree')
            self._intent({'operation': operation, 'path': str(root), 'head': snapshot['head'], 'tree': tree})
            # --only also protects the chosen file set against another Git process
            # staging an unrelated file after our last optimistic state check.
            self.text(root, 'commit', '--only', '-m', message, '--', *paths, write=True)
        elif operation == 'branch':
            name = self._ref(root, params.get('name'), branch=True)
            base = self._ref(root, params.get('base') or 'HEAD')
            self._intent({'operation': operation, 'path': str(root), 'name': name, 'commit': base})
            self.text(root, 'branch', '--', name, base, write=True)
        elif operation == 'worktree':
            target = self.allowed_path(params.get('path'))
            if target.exists():
                raise GitError('worktree 目标目录已存在')
            base = self._ref(root, params.get('base') or 'HEAD')
            args = ['worktree', 'add']
            if params.get('name'):
                args += ['-b', self._ref(root, params['name'], branch=True)]
            else:
                args += ['--detach']
            self._intent({'operation': operation, 'path': str(target), 'commit': base})
            self.text(root, *args, '--', str(target), base, write=True)
            return self._result(target, params.get('target_workspace_id'))
        elif operation == 'fetch':
            remote = self._remote(root, params.get('remote', 'origin'))
            self._intent({'operation': operation, 'path': str(root)})
            self.text(root, 'fetch', '--', remote, write=True)
        elif operation == 'push':
            remote = self._remote(root, params.get('remote', 'origin'))
            local = self._ref(root, params.get('local_ref') or 'HEAD')
            remote_ref = params.get('remote_ref') or ('refs/heads/' + snapshot['branch'] if snapshot['branch'] else '')
            if not isinstance(remote_ref, str) or not remote_ref.startswith('refs/heads/'):
                raise GitError('推送需要完整目标分支 refs/heads/...')
            self.text(root, 'check-ref-format', remote_ref)
            self._intent({'operation': operation, 'path': str(root), 'remote': remote,
                          'remote_ref': remote_ref, 'commit': local})
            try:
                self.text(root, 'push', '--porcelain', '--', remote, local + ':' + remote_ref, write=True)
            except GitError as error:
                try:
                    observed = self.text(root, 'ls-remote', '--', remote, remote_ref).split()
                except GitError:
                    raise GitUncertain('push 未取得结果且远端无法核对，请恢复连接后核对') from error
                if not observed or observed[0] != local:
                    raise GitUncertain('push 未取得预期远端结果，请核对远端引用') from error
            observed = self.text(root, 'ls-remote', '--', remote, remote_ref).split()
            if not observed or observed[0] != local:
                raise GitUncertain('推送后远端引用需要核对')
        elif operation == 'ff_update':
            if snapshot['dirty'] or not snapshot['branch']:
                raise GitError('快进更新需要干净且附着分支的工作区')
            remote = self._remote(root, params.get('remote', 'origin'))
            branch = self._ref(root, params.get('branch') or snapshot['branch'], branch=True)
            self.text(root, 'fetch', '--', remote, branch, write=True)
            base = self._ref(root, 'FETCH_HEAD')
            self._intent({'operation': operation, 'path': str(root), 'commit': base, 'head': snapshot['head']})
            self.text(root, 'merge', '--ff-only', '--', base, write=True)
        else:
            raise GitError('不支持的 Git 操作')
        return self._result(root, job.get('workspace_id'))

    def _result(self, path, identifier):
        return {'workspace': self.metadata(str(path), identifier), 'snapshot': self.snapshot(path)}

    def reconcile(self, job, intent):
        """Return proven outcome only; ambiguous mutations remain uncertain."""
        operation = intent.get('operation')
        path = self.allowed_path(intent.get('path'))
        identifier = (job.get('parameters') or {}).get('target_workspace_id') if operation == 'worktree' else job.get('workspace_id')
        if operation == 'commit':
            head = self.text(path, 'rev-parse', '--verify', 'HEAD', check=False)
            tree = self.text(path, 'show', '-s', '--format=%T', 'HEAD', check=False)
            parents = self.text(path, 'show', '-s', '--format=%P', 'HEAD', check=False).split()
            before = intent.get('head')
            if head and tree == intent.get('tree') and parents == ([before] if before else []):
                return self._result(path, identifier)
        elif operation == 'push':
            remote = self._remote(path, intent['remote'])
            observed = self.text(path, 'ls-remote', '--', remote, intent['remote_ref']).split()
            if observed and observed[0] == intent['commit']:
                return self._result(path, identifier)
        elif operation == 'branch':
            current = self.text(path, 'rev-parse', '--verify', '--end-of-options', 'refs/heads/' + intent['name'], check=False)
            if current == intent['commit']:
                return self._result(path, identifier)
        elif operation in ('worktree', 'ff_update'):
            if self.snapshot(path)['head'] == intent['commit']:
                return self._result(path, identifier)
        raise GitUncertain('执行记录尚不能证明操作结果，请在本地核对后由管理员处理')
