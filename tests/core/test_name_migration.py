"""Migration must preserve identities/secrets and refuse unsafe live rewrites."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import plistlib
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('mesh_name_migration', Path(__file__).resolve().parents[2] / 'scripts/migrate-name.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


class NameMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name)
        self.old = self.home / 'github/local-llm-deploy'
        self.new = self.home / 'github/js-mesh'
        self.old.mkdir(parents=True)
        self.jobs = self.home / 'Library/LaunchAgents'
        self.jobs.mkdir(parents=True)
        self.transform = migration.Migration(self.old, self.new, self.home)

    def service(self):
        secret = str(self.old / 'secret-looking-credential-local_llm_deploy')
        service = {'label': 'com.local-llm-deploy.git-service', 'cwd': str(self.old),
                   'argv': [str(self.old / '.venv/bin/python'), '-m', 'local_llm_deploy.git_service.server',
                            '--api-key', secret], 'api_key': secret,
                   'api_key_file': str(self.old / '.api-key'), 'launch_token': 'keep-identity',
                   'env': {'LOCAL_LLM_ROOT': str(self.old), 'LOCAL_LLM_API_KEY': secret}}
        return {'Label': service['label'], 'ProgramArguments': service['argv'],
                'WorkingDirectory': str(self.old),
                'EnvironmentVariables': {'LOCAL_LLM_SERVICE_SPEC': json.dumps(service),
                                         'LOCAL_LLM_ROOT': str(self.old),
                                         'OTHER_SECRET': secret}}

    def test_encoded_spec_and_arguments_transform_without_changing_credentials(self):
        before = self.service()
        after = self.transform.plist(before)
        self.assertEqual(before['Label'], 'com.local-llm-deploy.git-service')
        self.assertEqual(after['Label'], 'com.js-mesh.git-service')
        env = after['EnvironmentVariables']
        self.assertNotIn('LOCAL_LLM_SERVICE_SPEC', env)
        decoded = json.loads(env['JS_MESH_SERVICE_SPEC'])
        self.assertEqual(decoded['cwd'], str(self.new))
        self.assertEqual(decoded['argv'][2], 'js_mesh.git_service.server')
        self.assertEqual(decoded['argv'][-1], decoded['api_key'])
        self.assertEqual(decoded['api_key'], before['EnvironmentVariables']['OTHER_SECRET'])
        self.assertEqual(decoded['env']['JS_MESH_API_KEY'], decoded['api_key'])
        self.assertEqual(decoded['api_key_file'], str(self.new / '.api-key'))
        self.assertEqual(decoded['launch_token'], 'keep-identity')
        self.assertEqual(self.transform.plist(after), after)

    def test_agent_label_uses_new_home_hash_without_resolving_compatibility_link(self):
        home = self.home / '.local-llm/git-agent'
        new_home = self.home / '.js-mesh/git-agent'
        data = {'Label': 'com.local-llm-deploy.git-agent.oldhash',
                'ProgramArguments': [str(self.home / '.local/share/local-llm-deploy/releases/abc/.venv/bin/python'),
                                     '-m', 'local_llm_deploy.git_agent', '--home', str(home), 'run'],
                'WorkingDirectory': str(home)}
        result = self.transform.plist(data)
        self.assertEqual(result['Label'], 'com.js-mesh.git-agent.' + hashlib.sha256(str(new_home).encode()).hexdigest()[:12])
        self.assertEqual(result['ProgramArguments'][0], str(self.home / '.local/share/js-mesh/releases/abc/.venv/bin/python'))
        self.assertEqual(result['WorkingDirectory'], str(new_home))
        self.assertEqual(result, self.transform.plist(result))

    def test_only_recognized_config_paths_are_modified(self):
        data = {'gitea': {'binary': str(self.old / 'tools/gitea'),
                          'api_token_file': str(self.old / 'secrets/token'),
                          'token': str(self.old / 'literal-token')},
                'root': str(self.old) + '-other', 'description': str(self.old),
                'device_id': 'local-llm-deploy-identity', 'url': 'http://localhost:8888'}
        result = self.transform.config(data)
        self.assertEqual(result['gitea']['binary'], str(self.new / 'tools/gitea'))
        self.assertEqual(result['gitea']['token'], data['gitea']['token'])
        for key in ('root', 'description', 'device_id', 'url'):
            self.assertEqual(result[key], data[key])

    def test_explicit_service_environment_paths_and_agent_roots(self):
        env = self.transform.env({'GITEA_WORK_DIR': str(self.old / 'data/gitea'),
                                  'DS4_LOCK_FILE': str(self.old / 'run/ds4.lock'),
                                  'LOCAL_LLM_PYTHON': str(self.old / '.venv/bin/python')})
        self.assertEqual(env['GITEA_WORK_DIR'], str(self.new / 'data/gitea'))
        self.assertEqual(env['DS4_LOCK_FILE'], str(self.new / 'run/ds4.lock'))
        self.assertEqual(env['JS_MESH_PYTHON'], str(self.new / '.venv/bin/python'))
        config = self.transform.config({'roots': [str(self.old)], 'git_common_dir': str(self.old / '.git')})
        self.assertEqual(config, {'roots': [str(self.new)], 'git_common_dir': str(self.new / '.git')})

    def test_environment_conflict_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Both legacy'):
            self.transform.env({'LOCAL_LLM_ROOT': str(self.old), 'JS_MESH_ROOT': str(self.new)})

    def create_plist(self):
        path = self.jobs / 'com.local-llm-deploy.git-service.plist'
        path.write_bytes(plistlib.dumps(self.service()))
        return path

    def test_plan_is_read_only_and_contains_no_secrets(self):
        source = self.create_plist()
        original = source.read_bytes()
        plan = self.transform.plan()
        self.assertEqual(source.read_bytes(), original)
        self.assertNotIn('secret-looking', json.dumps(plan))
        self.assertFalse(Path(plan['files'][0]['target']).exists())

    def test_live_service_refused_before_backup_or_changes(self):
        source = self.create_plist()
        backup = self.home / 'backup'
        with self.assertRaisesRegex(ValueError, 'Unload'):
            migration.apply_plan(self.transform.plan(), backup, lambda _: True)
        self.assertTrue(source.exists())
        self.assertFalse(backup.exists())

    def test_destination_collision_refused(self):
        self.create_plist()
        (self.jobs / 'com.js-mesh.git-service.plist').write_bytes(b'existing')
        with self.assertRaisesRegex(ValueError, 'Destination exists'):
            self.transform.plan()

    def test_changed_input_refused(self):
        source = self.create_plist()
        plan = self.transform.plan()
        source.write_bytes(plistlib.dumps({**self.service(), 'RunAtLoad': True}))
        with self.assertRaisesRegex(ValueError, 'Inputs or plan changed'):
            migration.apply_plan(plan, self.home / 'backup', lambda _: False)

    def test_apply_keeps_private_original_and_does_not_move_directories(self):
        source = self.create_plist()
        original = source.read_bytes()
        plan = self.transform.plan()
        backup = self.home / 'backup'
        result = migration.apply_plan(plan, backup, lambda _: False)
        target = Path(plan['files'][0]['target'])
        self.assertFalse(source.exists())
        self.assertTrue(target.exists())
        self.assertEqual((backup / '0000.original').read_bytes(), original)
        self.assertEqual((backup / '0000.original').stat().st_mode & 0o777, 0o600)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.old.exists())
        self.assertFalse(self.new.exists())
        self.assertFalse(result['services_started'])
        self.assertFalse(result['directories_moved'])
