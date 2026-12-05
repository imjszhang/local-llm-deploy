#!/usr/bin/env python3
"""Compatibility entrypoint; implementation lives in the installed package."""
from _bootstrap import activate
activate()
from js_mesh.artifacts.inventory import main

if __name__ == "__main__":
    raise SystemExit(main())
