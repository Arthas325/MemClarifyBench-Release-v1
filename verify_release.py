# -*- coding: utf-8 -*-
"""Package-root launcher for the offline release verifier."""
import importlib.util
import os
import sys

sys.dont_write_bytecode = True

ROOT = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(ROOT, "code", "verify_release.py")
SPEC = importlib.util.spec_from_file_location("_memclarify_release_verifier", TARGET)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

if __name__ == "__main__":
    raise SystemExit(MODULE.main())
