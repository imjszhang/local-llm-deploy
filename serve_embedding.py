#!/usr/bin/env python3
"""Compatibility entry point; implementation lives in js_mesh.services."""
from bootstrap import activate

activate()
from js_mesh.services.embedding import main

if __name__ == "__main__":
    raise SystemExit(main())
