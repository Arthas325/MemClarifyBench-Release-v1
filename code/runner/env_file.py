# -*- coding: utf-8 -*-
"""Load KEY=VALUE configuration into the current process without printing values.

The runner does not discover .env files implicitly: a stray file in a checkout must not
silently alter an experiment. `--env-file FILE` is explicit and existing process variables
take precedence over the file.
"""
import os
import shlex
from pathlib import Path


def load_env_file(path):
    path = Path(path).expanduser()
    if not path.is_file():
        raise ValueError("environment file not found: %s" % path)
    loaded = []
    for number, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            raise ValueError("%s:%d expected KEY=VALUE" % (path, number))
        key, value = line.split("=", 1)
        key = key.strip()
        if not key.replace("_", "").isalnum() or key[0].isdigit():
            raise ValueError("%s:%d invalid variable name" % (path, number))
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            try:
                parts = shlex.split(value)
                value = parts[0] if parts else ""
            except ValueError as e:
                raise ValueError("%s:%d %s" % (path, number, e))
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if not os.environ.get(key):
            os.environ[key] = value
            loaded.append(key)
    return loaded
