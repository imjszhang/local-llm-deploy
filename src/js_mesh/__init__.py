"""JS Mesh: models, tools, applications and devices in one workspace."""
from __future__ import annotations

import os

__version__ = "0.2.0"

# Old launchers and integrations can keep their environment during migration.
# Explicit JS_MESH_* values always win. This bridge runs before submodule imports.
for _name, _value in tuple(os.environ.items()):
    if _name.startswith("LOCAL_LLM_"):
        os.environ.setdefault("JS_MESH_" + _name[len("LOCAL_LLM_"):], _value)

