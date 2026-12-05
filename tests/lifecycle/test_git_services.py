from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from local_llm_deploy.backends.builders import build_git_service, build_gitea
from local_llm_deploy.cli import main
from local_llm_deploy.config import ProjectPaths
from local_llm_deploy.git_service.config import ConfigStore
from local_llm_deploy.git_service.controller import GitController
from local_llm_deploy.git_service.gitea_controller import GiteaController
from local_llm_deploy.git_service.install import install, upgrade
from local_llm_deploy.lifecycle.runner import encode_spec, decode_spec
from local_llm_deploy.lifecycle.types import LifecycleError


class GitLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='core-git-')
        self.paths = ProjectPaths(Path(self.directory.name))

    def tearDown(self):
        self.directory.cleanup()

    def invoke(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(['--project-root', str(self.paths.root), *args])
        return code, stdout.getvalue(), stderr.getvalue()

    def test_plan_status_core_do_not_create_files_or_require_models(self):
        for args in [('plan', 'git-service'), ('plan', 'gitea'), ('status', '--core', '--json'), ('list', '--core', '--json')]:
            with self.subTest(args=args):
                code, out, err = self.invoke(*args)
                self.assertEqual(code, 0, err)
                json.loads(out)
                self.assertEqual(list(self.paths.root.iterdir()), [])
        self.paths.registry.write_text('invalid json')
        for key in ('git-service', 'gitea', 'mcp-hub'):
            code, out, err = self.invoke('status', key, '--json')
            self.assertEqual(code, 0, err)

    def test_explicit_model_dependency_roundtrips(self):
        spec = build_git_service(self.paths, validate=False)
        self.assertFalse(spec.requires_model_registry)
        self.assertFalse(decode_spec(encode_spec(spec)).requires_model_registry)
        old = json.loads(encode_spec(spec))
        old.pop('requires_model_registry')
        self.assertTrue(decode_spec(json.dumps(old)).requires_model_registry)

    def test_runner_skips_broken_registry_for_core_service(self):
        from local_llm_deploy.lifecycle import runner
        spec = build_git_service(self.paths, validate=False)
        self.paths.registry.write_text('invalid')
        with patch.dict('os.environ', {runner.PAYLOAD_ENV: encode_spec(spec)}), patch(
                'local_llm_deploy.lifecycle.manager.foreground_service', return_value=0) as foreground:
            self.assertEqual(runner.main(), 0)
            self.assertEqual(foreground.call_args.kwargs['models'], {})

    def test_cli_uses_controllers_and_stop_all_only_models(self):
        row = {'status': 'ready', 'pid': 10, 'port': 8900}
        for verb in ('start', 'stop', 'restart'):
            with patch.object(GitController, verb, return_value=row) as method:
                self.assertEqual(self.invoke(verb, 'git-service')[0], 0)
                method.assert_called_once()
        self.paths.registry.write_text('{}')
        with patch.object(GitController, 'stop') as stop_git, patch.object(GiteaController, 'stop') as stop_host:
            self.assertEqual(self.invoke('stop', '--all')[0], 0)
            stop_git.assert_not_called()
            stop_host.assert_not_called()

    def test_external_gitea_rejects_lifecycle(self):
        store = ConfigStore(self.paths)
        raw = store.load()
        raw['gitea']['management'] = 'external'
        store.save(raw)
        controller = GiteaController(self.paths)
        for name in ('start', 'stop', 'restart', 'foreground', 'plan'):
            with self.subTest(name=name), self.assertRaises(LifecycleError):
                getattr(controller, name)()
        with self.assertRaises(LifecycleError):
            controller.daemon('install')
        with self.assertRaises(LifecycleError):
            install(self.paths, dry_run=True)

    def test_collision_fails_before_mutation(self):
        self.paths.registry.write_text(json.dumps({'git-service': {'repo_id': 'model/example'}}))
        with self.assertRaisesRegex(LifecycleError, '冲突'):
            GitController(self.paths).plan()
        self.assertFalse(self.paths.run.exists())

    def test_bad_restart_does_not_stop_running_service(self):
        with patch.object(GitController, '_build', side_effect=ValueError('invalid')), patch(
                'local_llm_deploy.git_service.controller.stop_service') as stop:
            with self.assertRaises(ValueError):
                GitController(self.paths).restart()
            stop.assert_not_called()

    def test_install_dry_run_no_writes(self):
        report = install(self.paths, dry_run=True)
        self.assertEqual(report['http_port'], 3001)
        self.assertEqual(len(report['sha256']), 64)
        self.assertEqual(list(self.paths.root.iterdir()), [])

    def test_upgrade_rejects_unverified_candidate_before_backup_or_stop(self):
        candidate = self.paths.root / 'candidate'
        candidate.write_text('not a verified binary')
        with patch('local_llm_deploy.git_service.backup.create_backup') as backup, patch.object(
                GiteaController, 'stop') as stop:
            with self.assertRaisesRegex(LifecycleError, '摘要'):
                upgrade(self.paths, binary=candidate, version='28.4.1', sha256='0' * 64,
                        backup=self.paths.root / 'backup')
            backup.assert_not_called()
            stop.assert_not_called()
        self.assertEqual(list(self.paths.root.iterdir()), [candidate])

    def test_gitea_disallows_inconsistent_cli_port(self):
        with self.assertRaises(LifecycleError):
            build_gitea(self.paths, argparse.Namespace(port=3200), validate=False)

    def test_gitea_rejects_config_drift_before_restart_stops(self):
        from local_llm_deploy.git_service.install import _ini
        store = ConfigStore(self.paths)
        raw = store.load()
        ini = Path(raw["gitea"]["work_path"]) / "custom/conf/app.ini"
        ini.parent.mkdir(parents=True)
        ini.write_text(_ini(raw))
        raw["gitea"]["http_port"] += 1
        store.save(raw)
        with patch("local_llm_deploy.git_service.controller.stop_service") as stop:
            with self.assertRaisesRegex(LifecycleError, "不一致"):
                GiteaController(self.paths).restart()
            stop.assert_not_called()

    def test_logs_redact_private_files(self):
        secrets = self.paths.root / 'data/git-service/secrets'
        secrets.mkdir(parents=True)
        (secrets / 'gitea.token').write_text('private-value')
        self.paths.logs.mkdir()
        (self.paths.logs / 'git-service.log').write_text('token private-value\nBearer abcdef\n')
        text = GitController(self.paths).logs()
        self.assertNotIn('private-value', text)
        self.assertNotIn('abcdef', text)


class GitBackupTests(unittest.TestCase):
    def test_modified_backup_is_rejected_before_restore_destination_created(self):
        from local_llm_deploy.git_service.backup import restore_backup
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'backup'
            source.mkdir()
            (source / 'file').write_text('tampered')
            (source / 'manifest.json').write_text(json.dumps({'schema_version': 1, 'files': {'file': '0' * 64}}))
            destination = Path(directory) / 'restored'
            with self.assertRaises(LifecycleError):
                restore_backup(source, destination)
            self.assertFalse(destination.exists())

    def test_unconfigured_backup_does_not_create_service_state(self):
        from local_llm_deploy.git_service.backup import create_backup
        with tempfile.TemporaryDirectory() as directory:
            paths = ProjectPaths(Path(directory) / 'source')
            with self.assertRaises(LifecycleError):
                create_backup(paths, Path(directory) / 'backup')
            self.assertFalse(paths.root.exists())


if __name__ == '__main__':
    unittest.main()
