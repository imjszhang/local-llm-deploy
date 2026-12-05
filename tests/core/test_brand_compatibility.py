"""Legacy launchers retain environment precedence and executable module paths."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


class BrandCompatibilityTests(unittest.TestCase):
    def run_python(self, code, **variables):
        env = {k: v for k, v in os.environ.items() if not k.startswith(('LOCAL_LLM_', 'JS_MESH_'))}
        env.update(variables, PYTHONPATH=str(Path(__file__).resolve().parents[2] / 'src'))
        return subprocess.check_output([sys.executable, '-c', code], env=env, text=True).strip()

    def test_legacy_environment_and_new_precedence(self):
        code = 'import js_mesh, os, json; print(json.dumps([os.environ.get("JS_MESH_ROOT"), os.environ.get("JS_MESH_MODEL_DIR")]))'
        actual = self.run_python(code, LOCAL_LLM_ROOT='/legacy', JS_MESH_ROOT='/current',
                                 LOCAL_LLM_MODEL_DIR='/models')
        self.assertEqual(json.loads(actual), ['/current', '/models'])

    def test_legacy_agent_module_still_runs(self):
        code = 'import runpy, sys; sys.argv = ["git-agent", "--help"]; runpy.run_module("local_llm_deploy.git_agent", run_name="__main__")'
        self.assertIn('js-mesh git-agent', self.run_python(code))

    def test_legacy_import_initializes_environment(self):
        code = 'import local_llm_deploy.config as c; print(c.project_paths().root)'
        self.assertEqual(self.run_python(code, LOCAL_LLM_ROOT='/legacy'), '/legacy')

    def test_protocol_names_remain_stable(self):
        from js_mesh.gateway.mounted_auth import HEADER, SESSION, signing_key
        from js_mesh.config import normalize_app
        app = normalize_app('example', {'type': 'app', 'kind': 'http', 'prefix': '/example',
                                       'upstream': 'http://127.0.0.1:9000'})
        import hashlib
        import hmac
        expected = hmac.new(b'secret', b'js-eyes-mounted-app-v1\nexample\n/example\nhttp://127.0.0.1:9000', hashlib.sha256).digest()
        self.assertEqual(signing_key('secret', app), expected)
        self.assertEqual(HEADER, 'X-Gateway-App-Authorization')
        self.assertEqual(SESSION, '/api/v1/gateway-session')
