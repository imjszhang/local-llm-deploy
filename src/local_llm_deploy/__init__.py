"""Compatibility import path for installations predating JS Mesh.

New integrations should import js_mesh. The shared module search path also keeps
``python -m local_llm_deploy.git_agent`` and old service commands executable.
"""
from js_mesh import __path__, __version__  # noqa: F401
