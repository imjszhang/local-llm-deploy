from pathlib import Path
import subprocess
import tempfile
import unittest

from local_llm_deploy.git_agent.workspace import GitWorkspace, GitError, GitUncertain, validate_remote
from local_llm_deploy.git_agent.journal import Journal


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name)
        self.repo = self.home / '项目 space'
        self.repo.mkdir()
        self.git('init', '-b', 'main')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.workspace = GitWorkspace([str(self.home)], self.home / 'agent')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args], stderr=subprocess.PIPE).decode().strip()

    def job(self, operation, parameters=None, expected_state=None):
        return {'id': 'j-1', 'attempt': 1, 'lease_token': 'lease', 'operation': operation,
                'workspace_id': 'w-1', 'workspace': {'path': str(self.repo)},
                'parameters': parameters or {}, 'expected_state': expected_state or {}}

    def initial_commit(self):
        (self.repo / 'first.txt').write_text('first\n')
        self.git('add', '.')
        self.git('commit', '-m', 'initial')

    def test_empty_and_unicode_preview_commit(self):
        snapshot = self.workspace.snapshot(self.repo)
        self.assertIsNone(snapshot['head'])
        self.assertEqual(snapshot['branch'], 'main')
        (self.repo / '中文.txt').write_text('hello\n')
        preview = self.workspace.execute(self.job('preview', {'paths': ['中文.txt']}))
        self.assertIn('hello', preview['diff'])
        result = self.workspace.execute(self.job('commit', {'paths': ['中文.txt'], 'message': 'first'}, preview['expected_state']))
        self.assertFalse(result['snapshot']['dirty'])
        self.assertEqual(self.git('log', '-1', '--format=%s'), 'first')

    def test_preview_rejects_changed_file_and_index(self):
        self.initial_commit()
        (self.repo / 'first.txt').write_text('second\n')
        preview = self.workspace.execute(self.job('preview', {'paths': ['first.txt']}))
        (self.repo / 'first.txt').write_text('third\n')
        with self.assertRaisesRegex(GitError, '已变化'):
            self.workspace.execute(self.job('commit', {'paths': ['first.txt'], 'message': 'second'}, preview['expected_state']))
        preview = self.workspace.execute(self.job('preview', {'paths': ['first.txt']}))
        (self.repo / 'other.txt').write_text('other')
        self.git('add', 'other.txt')
        with self.assertRaisesRegex(GitError, '已变化'):
            self.workspace.execute(self.job('commit', {'paths': ['first.txt'], 'message': 'second'}, preview['expected_state']))

    def test_unselected_staged_files_rejected(self):
        self.initial_commit()
        (self.repo / 'first.txt').write_text('second')
        (self.repo / 'other.txt').write_text('other')
        self.git('add', 'other.txt')
        preview = self.workspace.execute(self.job('preview', {'paths': ['first.txt']}))
        with self.assertRaisesRegex(GitError, '未选定'):
            self.workspace.execute(self.job('commit', {'paths': ['first.txt'], 'message': 'second'}, preview['expected_state']))

    def test_selected_paths_are_literal(self):
        (self.repo / 'file*.txt').write_text('selected')
        (self.repo / 'file-other.txt').write_text('unselected')
        preview = self.workspace.execute(self.job('preview', {'paths': ['file*.txt']}))
        self.workspace.execute(self.job('commit', {'paths': ['file*.txt'], 'message': 'literal'}, preview['expected_state']))
        self.assertEqual(self.git('ls-tree', '--name-only', 'HEAD'), 'file*.txt')
        self.assertEqual(self.workspace.snapshot(self.repo)['files'], [{'path': 'file-other.txt', 'status': '??'}])

    def test_unrelated_external_stage_cannot_enter_commit(self):
        self.initial_commit()
        (self.repo / 'first.txt').write_text('selected')
        (self.repo / 'other.txt').write_text('unselected')
        preview = self.workspace.execute(self.job('preview', {'paths': ['first.txt']}))
        original = self.workspace.text

        def external_stage(path, *args, **kwargs):
            if args[0] == 'commit':
                self.git('add', 'other.txt')
            return original(path, *args, **kwargs)

        self.workspace.text = external_stage
        self.workspace.execute(self.job('commit', {'paths': ['first.txt'], 'message': 'selected'}, preview['expected_state']))
        self.assertEqual(self.git('ls-tree', '--name-only', 'HEAD'), 'first.txt')
        self.assertEqual(self.git('diff', '--cached', '--name-only'), 'other.txt')

    def test_deletion_commit_and_worktree(self):
        self.initial_commit()
        (self.repo / 'first.txt').unlink()
        preview = self.workspace.execute(self.job('preview', {'paths': ['first.txt']}))
        result = self.workspace.execute(self.job('commit', {'paths': ['first.txt'], 'message': 'delete'}, preview['expected_state']))
        head = result['snapshot']['head']
        tree = self.home / 'another worktree'
        created = self.workspace.execute(self.job('worktree', {'name': 'feature', 'path': str(tree), 'target_workspace_id': 'w-2'}, {'head': head}))
        self.assertEqual(created['workspace']['id'], 'w-2')
        self.assertEqual(created['workspace']['kind'], 'worktree')
        self.assertEqual(created['workspace']['git_common_dir'], str((self.repo / '.git').resolve()))
        self.assertEqual(created['snapshot']['branch'], 'feature')

    def test_detached_and_subdirectory_rejected(self):
        self.initial_commit()
        self.git('checkout', '--detach')
        self.assertIsNone(self.workspace.snapshot(self.repo)['branch'])
        sub = self.repo / 'sub'
        sub.mkdir()
        with self.assertRaisesRegex(GitError, '根目录'):
            self.workspace.metadata(str(sub))

    def test_path_and_remote_boundaries(self):
        with self.assertRaises(GitError):
            self.workspace.allowed_path('/etc')
        for remote in ('ext::sh -c whoami', '/tmp/repo', 'file:///tmp/repo', '-evil', 'https://u:p@host/repo'):
            with self.assertRaises(GitError):
                validate_remote(remote)
        self.assertEqual(validate_remote('ssh://git@localhost:2222/a/b.git'), 'ssh://git@localhost:2222/a/b.git')
        with self.assertRaises(GitError):
            self.workspace.paths(self.repo, ['../file'])
        with self.assertRaises(GitError):
            self.workspace.paths(self.repo, [':(top)file'])

    def test_commit_reconcile_checks_parent_and_tree(self):
        self.initial_commit()
        before = self.git('rev-parse', 'HEAD')
        (self.repo / 'first.txt').write_text('second\n')
        self.git('add', 'first.txt')
        tree = self.git('write-tree')
        self.git('commit', '-m', 'next')
        result = self.workspace.reconcile(self.job('commit'), {'operation': 'commit', 'path': str(self.repo), 'head': before, 'tree': tree})
        self.assertEqual(result['snapshot']['head'], self.git('rev-parse', 'HEAD'))
        with self.assertRaises(GitUncertain):
            self.workspace.reconcile(self.job('commit'), {'operation': 'commit', 'path': str(self.repo), 'head': before, 'tree': '0' * 40})

    def test_journal_survives_result_before_delivery(self):
        journal = Journal(self.home / 'journal')
        job = self.job('status')
        self.assertIsNone(journal.begin(job))
        journal.finish(job['id'], 'succeeded', {'ok': True})
        resumed = Journal(self.home / 'journal')
        self.assertEqual(resumed.begin(job)['outcome']['result'], {'ok': True})
        self.assertEqual(len(resumed.pending()), 1)
        resumed.reported(job['id'])
        self.assertEqual(resumed.pending(), [])
        first = resumed.sequence()
        self.assertEqual(journal.sequence(), first + 1)


if __name__ == '__main__':
    unittest.main()
