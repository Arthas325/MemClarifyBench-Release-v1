# -*- coding: utf-8 -*-
"""Convenience launcher: python run.py runner.par_batch [args].

An optional --env-file FILE before the module name loads a private KEY=VALUE file; it is
consumed by the launcher and never printed. Without it, no dotenv file is discovered.
"""
import importlib
import os
import sys

CODE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "code")
sys.path.insert(0, CODE)
if len(sys.argv) < 2:
    raise SystemExit("usage: python run.py [--env-file FILE] <module> [arguments]")
if sys.argv[1] == "--env-file":
    if len(sys.argv) < 4:
        raise SystemExit("usage: python run.py --env-file FILE <module> [arguments]")
    from runner.env_file import load_env_file
    try:
        names = load_env_file(sys.argv[2])
    except ValueError as e:
        raise SystemExit(str(e))
    print("loaded %d variable(s) from --env-file" % len(names))
    del sys.argv[1:3]
module = sys.argv[1]
sys.argv = [module] + sys.argv[2:]
target = os.path.join(CODE, *module.split(".")) + ".py"
if not os.path.isfile(target):
    raise SystemExit("unknown package module: %s" % module)
importlib.import_module(module).main()
