#!/usr/bin/env python3
"""Compatibility entry point for the modular model API gateway."""
from bootstrap import activate

activate()
from js_mesh.gateway.app import main

if __name__ == '__main__':
    raise SystemExit(main())
