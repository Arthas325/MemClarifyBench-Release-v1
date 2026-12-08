# -*- coding: utf-8 -*-
"""Run a package module from the release root without installing the package.

Examples:
    python code/run.py runner.par_batch --cases 1 --conditions NoMem --jobs 1
    python code/run.py scripts.build_master_analysis
"""
import importlib
import os
import sys


def main():
    if len(sys.argv) < 2:
        raise SystemExit("usage: python code/run.py <module> [arguments]")
    module = sys.argv[1]
    code_dir = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, code_dir)
    sys.argv = [module] + sys.argv[2:]
    target = os.path.join(code_dir, *module.split(".")) + ".py"
    if not os.path.isfile(target):
        raise SystemExit("unknown package module: %s" % module)
    loaded = importlib.import_module(module)
    loaded.main()


if __name__ == "__main__":
    main()
