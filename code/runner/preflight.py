# -*- coding: utf-8 -*-
"""Check live-run configuration before spending a benchmark unit.

This is deliberately a connectivity and wiring check, not an evaluation. It calls the
OpenAI-compatible control endpoint once, inspects the selected CLI without invoking a model,
seed-counts its extra environment route, and confirms that case attachments can be staged.
Run it with:

    python run.py runner.par_batch --agent codex --probe
"""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .adapters.base import NODE, account_env
from .config import ATTACH_ROOT


def _item(status, name, detail):
    return {"status": status, "name": name, "detail": detail}


def _resolve_codex():
    """Find the real codex.js; PATH may expose only an unusable npm .cmd shim."""
    value = os.environ.get("EXP_CODEX_JS") or "codex"
    p = Path(os.path.expanduser(str(value)))
    if p.is_file() and p.suffix.lower() == ".js":
        return str(p)
    found = str(p) if p.is_file() else shutil.which(str(value))
    if found and Path(found).suffix.lower() in (".cmd", ".ps1", ".exe"):
        found = str(Path(found).parent / "node_modules" / "@openai" / "codex" / "bin" / "codex.js")
        if Path(found).is_file():
            return found
    return None


def _executable(value):
    if not value:
        return None
    p = Path(os.path.expanduser(str(value)))
    if p.is_file():
        return str(p)
    return shutil.which(str(value))


def control_checks():
    checks = []
    missing = [k for k in ("EXP_SIM_BASE_URL", "EXP_SIM_MODEL", "EXP_SIM_API_KEY")
               if not os.environ.get(k)]
    if missing:
        checks.append(_item("fail", "control endpoint",
                            "missing environment variable(s): " + ", ".join(missing)))
        return checks
    from .user_sim import LLMClient

    client = LLMClient()
    try:
        reply = client.chat("You are a connectivity probe.", "Reply with READY.")
    except Exception as e:  # noqa: BLE001
        checks.append(_item("fail", "control endpoint", "%s: %s" % (client.model, e)))
        return checks
    checks.append(_item("pass", "control endpoint",
                        "%s answered %r" % (client.model, reply[:40])))
    return checks


def _codex_checks():
    checks = []
    js = _resolve_codex()
    if not js or not NODE:
        checks.append(_item("fail", "Codex CLI",
                            "set EXP_CODEX_JS to the real codex.js and put node on PATH"))
    else:
        checks.append(_item("pass", "Codex CLI", "%s (entry: %s)" % (NODE, js)))
    model = os.environ.get("EXP_CODEX_MODEL")
    checks.append(_item("pass" if model else "fail", "Codex model",
                        model or "set EXP_CODEX_MODEL"))
    provider = os.environ.get("EXP_CODEX_PROVIDER")
    if provider:
        key_env = os.environ.get("EXP_CODEX_API_KEY_ENV")
        key = (os.environ.get(key_env) or account_env(key_env)) if key_env else None
        problems = []
        if not os.environ.get("EXP_CODEX_BASE_URL"):
            problems.append("EXP_CODEX_BASE_URL")
        if key_env and not key:
            problems.append(key_env)
        checks.append(_item("pass" if not problems else "fail", "Codex provider",
                            "via environment provider" if not problems
                            else "missing " + ", ".join(problems)))
        wire = os.environ.get("EXP_CODEX_WIRE_API", "responses")
        checks.append(_item("pass" if wire in ("responses", "chat") else "fail",
                            "Codex wire API", wire))
    else:
        home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
        configured = home / "config.toml"
        checks.append(_item("pass" if configured.is_file() else "fail", "Codex provider",
                            "%s %s" % (configured, "exists" if configured.is_file()
                                       else "missing; set EXP_CODEX_PROVIDER/BASE_URL/KEY_ENV")))
    return checks


def _opencode_checks():
    checks = []
    exe = _executable(os.environ.get("EXP_OPENCODE_EXE"))
    checks.append(_item("pass" if exe else "fail", "OpenCode CLI",
                        exe or "set EXP_OPENCODE_EXE to the real opencode executable"))
    model = os.environ.get("EXP_OPENCODE_MODEL")
    ok = bool(model and "/" in model)
    checks.append(_item("pass" if ok else "fail", "OpenCode model",
                        model if ok else "set EXP_OPENCODE_MODEL=provider/model"))
    config = Path(os.environ.get("OPENCODE_CONFIG") or
                  (Path.home() / ".config" / "opencode" / "opencode.json"))
    checks.append(_item("pass" if config.is_file() else "fail", "OpenCode provider config",
                        str(config) if config.is_file() else
                        "%s missing; configure the provider/document reader" % config))
    return checks


def _claude_checks():
    checks = []
    exe = _executable(os.environ.get("EXP_CLAUDE_EXE") or "claude")
    checks.append(_item("pass" if exe else "fail", "Claude CLI",
                        exe or "set EXP_CLAUDE_EXE"))
    settings = Path.home() / ".claude" / "settings.json"
    checks.append(_item("pass" if settings.is_file() else "fail", "Claude credentials",
                        "%s %s" % (settings, "exists" if settings.is_file() else "missing")))
    model = os.environ.get("EXP_CLAUDE_MODEL")
    checks.append(_item("warn" if not model else "pass", "Claude model",
                        model or "not set; the CLI's configured default is used"))
    return checks


def _openclaw_checks():
    checks = []
    mjs = _executable(os.environ.get("EXP_OPENCLAW_MJS"))
    checks.append(_item("pass" if mjs and NODE else "fail", "OpenClaw CLI",
                        mjs or "set EXP_OPENCLAW_MJS to node_modules/openclaw/openclaw.mjs"))
    model = os.environ.get("EXP_OPENCLAW_MODEL")
    checks.append(_item("pass" if model else "fail", "OpenClaw model",
                        model or "set EXP_OPENCLAW_MODEL"))
    config = Path.home() / ".openclaw" / "openclaw.json"
    checks.append(_item("pass" if config.is_file() else "fail", "OpenClaw provider config",
                        str(config) if config.is_file() else "%s missing" % config))
    return checks


def _tac_checks():
    checks = [
        _item("pass" if os.environ.get("EXP_TAC_WS") else "fail", "Tac WebSocket",
              os.environ.get("EXP_TAC_WS") or "set EXP_TAC_WS"),
        _item("pass" if os.environ.get("EXP_TAC_GATEWAY") else "fail", "Tac model gateway",
              os.environ.get("EXP_TAC_GATEWAY") or "set EXP_TAC_GATEWAY"),
        _item("pass" if os.environ.get("EXP_TAC_MODEL") else "fail", "Tac model",
              os.environ.get("EXP_TAC_MODEL") or "set EXP_TAC_MODEL"),
    ]
    key = os.environ.get("EXP_TAC_API_KEY") or os.environ.get("GATEWAY_API_KEY_TEST")
    checks.append(_item("pass" if key else "fail", "Tac gateway key",
                        "configured" if key else
                        "set EXP_TAC_API_KEY or GATEWAY_API_KEY_TEST"))
    return checks


_HARNESSES = {
    "codex": _codex_checks,
    "opencode": _opencode_checks,
    "claude": _claude_checks,
    "openclaw": _openclaw_checks,
    "tac": _tac_checks,
}


def probe_harness(agent, injection="prompt"):
    """Return {"ok": bool, "checks": [...]}; failures are configuration, not model results."""
    checks = control_checks()
    if agent not in _HARNESSES:
        checks.append(_item("fail", "harness", "unknown adapter %r" % agent))
    else:
        checks.extend(_HARNESSES[agent]())
    if injection != "prompt":
        checks.append(_item("warn", "delivery channel",
                            "NoMem + %s: the baseline bypasses delivery; use prompt for a "
                            "minimal first live run" % injection))
    if agent == "codex" and _resolve_codex():
        version = subprocess.run([NODE, _resolve_codex(), "--version"], capture_output=True,
                                 text=True, encoding="utf-8", errors="replace", timeout=30)
        if version.returncode:
            checks.append(_item("fail", "Codex version", version.stderr.strip()[-300:]))
        else:
            checks.append(_item("pass", "Codex version", version.stdout.strip()))
    if agent == "opencode" and _executable(os.environ.get("EXP_OPENCODE_EXE")):
        exe = _executable(os.environ.get("EXP_OPENCODE_EXE"))
        version = subprocess.run([exe, "--version"], capture_output=True,
                                 text=True, encoding="utf-8", errors="replace", timeout=30)
        checks.append(_item("pass" if version.returncode == 0 else "fail", "OpenCode version",
                            (version.stdout or version.stderr).strip()[-300:]))
    if agent == "openclaw" and _executable(os.environ.get("EXP_OPENCLAW_MJS")):
        version = subprocess.run([NODE, _executable(os.environ.get("EXP_OPENCLAW_MJS")),
                                  "--version"], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=60)
        checks.append(_item("pass" if version.returncode == 0 else "fail",
                            "OpenClaw version",
                            (version.stdout or version.stderr).strip()[-300:]))
    if agent == "claude":
        try:
            from .adapters.claude_adapter import ClaudeAdapter
            settings = ClaudeAdapter._credentials_only().get("env") or {}
            checks.append(_item("pass" if settings else "fail", "Claude credentials",
                                "%d credential/route key(s) available via --settings"
                                % len(settings)))
        except Exception as e:  # noqa: BLE001
            checks.append(_item("fail", "Claude credentials", str(e)[:300]))
    if os.environ.get("EXP_ATTACHMENT_LIVE_CHECK", "0") == "1":
        checks.extend(_attachment_smoke(agent))
    return {"ok": all(c["status"] != "fail" for c in checks), "checks": checks}


def _attachment_smoke(agent):
    """Optional, explicitly enabled model probe that must read one text attachment.

    The default preflight does not spend a model call on the attachment. A new harness
    installation should run this once because a CLI that can answer plain text but cannot
    read a .docx/.xlsx fixture produces attachment-free measurements under a valid label.
    """
    checks = []
    root = Path(tempfile.mkdtemp(prefix="memclarify_attach_probe_"))
    try:
        src = next((ATTACH_ROOT / "id_1").glob("*.txt"), None)
        if src is None:
            return [_item("fail", "attachment model probe", "case 1 text fixture missing")]
        (root / src.name).write_bytes(src.read_bytes())
        prompt = ("只读取工作目录中的附件 %s，并只回答附件的第一个非空行；"
                  "不要创建、修改或执行任何文件。" % src.name)
        if agent == "codex":
            from .adapters.codex_adapter import CodexAdapter
            adapter = CodexAdapter(native_memory_off=True)
            result = adapter.start(prompt, root, [src.name])
        elif agent == "claude":
            from .adapters.claude_adapter import ClaudeAdapter
            result = ClaudeAdapter(native_memory_off=True).start(prompt, root, [src.name])
        elif agent == "opencode":
            from .adapters.opencode_adapter import OpencodeAdapter
            result = OpencodeAdapter(native_memory_off=True).start(prompt, root, [src.name])
        elif agent == "openclaw":
            from .adapters.openclaw_adapter import OpenclawAdapter
            adapter = OpenclawAdapter(native_memory_off=True)
            adapter.fresh_profile("attachment_probe")
            result = adapter.start(prompt, root, [src.name])
        else:
            return [_item("fail", "attachment model probe",
                          "use a direct live case for the Tac adapter")]
        text = (result.get("text") or "").strip()
        first = next((line.strip() for line in src.read_text(encoding="utf-8", errors="replace")
                      .splitlines() if line.strip()), "")
        ok = bool(text and (first[:8] in text or text[:8] in first))
        checks.append(_item("pass" if ok else "fail", "attachment model probe",
                            ("CLI read %r" % first[:40]) if ok else
                            "expected text from %s; got %r" % (src.name, text[:120])))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return checks
