# -*- coding: utf-8 -*-
"""Offline contract tests; no model, credential, or network is used."""
import sys
import unittest
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
ROOT = CODE.parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(CODE))

from runner.config import ALL_CONDITIONS, batch_key, normalize_injection, split_condition
from runner.data_loader import load_case, memory_texts, stage_attachments


class DatasetContractTests(unittest.TestCase):
    def test_case_1_example(self):
        case = load_case(1)
        self.assertEqual(case["id"], 1)
        self.assertTrue(case["points_have_ids"])
        self.assertTrue(case["points_source"].startswith("csv"))
        self.assertEqual(len(case["ambiguity_details"]), 4)
        self.assertEqual({p["type"] for p in case["ambiguity_details"]}, {"M", "I"})

    def test_memory_conditions_and_type_stripping(self):
        case = load_case(1)
        self.assertEqual(memory_texts(case, "NoMem"), [])
        oracle = memory_texts(case, "Oracle-P")
        allmem = memory_texts(case, "AllMem")
        self.assertEqual(len(oracle), 1)
        self.assertGreater(len(allmem), len(oracle))
        for text in oracle + allmem:
            self.assertNotIn("memory_id", text)
            self.assertNotIn("point_id", text)
            self.assertNotIn('"type"', text)
        self.assertEqual(oracle, memory_texts(case, "Oracle-P"))

    def test_attachment_staging_uses_only_case_files(self):
        import shutil
        from runner.data_loader import ATTACH_ROOT, WORK_DIR
        self.assertEqual(ATTACH_ROOT, ROOT / "attachments" / "files")
        dst, names = stage_attachments(1, "release_contract_probe")
        try:
            self.assertEqual(names, ["id_1_推荐算法本周工作汇报.txt"])
            self.assertTrue((dst / names[0]).is_file())
            self.assertFalse((dst / "id_2").exists())
        finally:
            shutil.rmtree(WORK_DIR / "release_contract_probe", ignore_errors=True)


class ModeContractTests(unittest.TestCase):
    def test_condition_aliases(self):
        self.assertEqual(split_condition("NoMem")[1], "NoMem")
        self.assertEqual(split_condition("oracle-p")[1], "Oracle-P")
        self.assertEqual(split_condition("ALL")[1], "AllMem")
        with self.assertRaises(ValueError):
            split_condition("memory")

    def test_nomem_has_one_channel(self):
        self.assertEqual(ALL_CONDITIONS, ("NoMem", "Oracle-P", "AllMem"))
        for injection in ("prompt", "native", "mcp"):
            self.assertEqual(batch_key("NoMem", injection), "none")
            self.assertEqual(batch_key("Oracle-P", injection), injection)
        self.assertEqual(normalize_injection("C3"), "mcp")


class LiveConfigurationContractTests(unittest.TestCase):
    def test_mcp_launcher_imports_runner_from_unrelated_cwd(self):
        import json
        import os
        import subprocess
        import tempfile
        from runner.memory.mount_helpers import launcher

        argv, _, env = launcher("u_contract_check", token="not-a-secret")
        env = dict(os.environ, **env)
        requests = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                   "clientInfo": {"name": "test", "version": "1"}}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        ]) + "\n"
        with tempfile.TemporaryDirectory() as cwd:
            proc = subprocess.run(argv, cwd=cwd, env=env, input=requests,
                                  capture_output=True, text=True, encoding="utf-8",
                                  timeout=30)
        replies = [json.loads(line) for line in proc.stdout.splitlines()
                   if line.strip().startswith("{")]
        tools = next((r for r in replies if r.get("id") == 2), {}).get(
            "result", {}).get("tools") or []
        self.assertEqual(proc.returncode, 0, proc.stderr[-500:])
        self.assertIn("memory_search", {tool["name"] for tool in tools})

    def test_explicit_environment_file_does_not_override_process_values(self):
        import os
        import tempfile
        from unittest import mock
        from runner.env_file import load_env_file
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "private.env"
            path.write_text("EXP_SIM_MODEL=file-model\nEXP_NEW_FLAG='value with spaces'\n",
                            encoding="utf-8")
            with mock.patch.dict(os.environ, {"EXP_SIM_MODEL": "process-model"}, clear=False):
                os.environ.pop("EXP_NEW_FLAG", None)
                loaded = load_env_file(path)
                self.assertEqual(os.environ["EXP_SIM_MODEL"], "process-model")
                self.assertEqual(os.environ["EXP_NEW_FLAG"], "value with spaces")
                self.assertIn("EXP_NEW_FLAG", loaded)
                os.environ.pop("EXP_NEW_FLAG", None)

    def test_virtual_date_reaches_prompts_and_trace_metadata(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"EXP_TODAY": "2026-10-24"}, clear=False):
            try:
                # Most runner modules import config constants at load time. A new virtual
                # date is a new protocol and its canonical entry point is a new process.
                for name in [n for n in sys.modules if n.startswith("runner")]:
                    sys.modules.pop(name)
                from runner import config as dated_config
                from runner import user_sim as dated_user_sim
                from runner.data_loader import load_case as dated_load_case
                self.assertEqual(dated_config.VIRTUAL_TODAY_ISO, "2026-10-24")
                self.assertIn("2026年10月24日（星期六）", dated_config.SYSTEM_PROMPT)
                sim = dated_user_sim.ReferenceBoundedSimulator(dated_load_case(1), client=None)
                self.assertIn("2026年10月24日（星期六）", sim.system_for(None, "问题"))
            finally:
                os.environ.pop("EXP_TODAY", None)
                for name in [n for n in sys.modules if n.startswith("runner")]:
                    sys.modules.pop(name)
                from runner import config as restore_config
                restore_config.apply_virtual_today()


class ReleaseIntegrityContractTests(unittest.TestCase):
    def test_manifest_binds_exact_fixture_bytes(self):
        import hashlib
        import json
        manifest = json.loads((ROOT / "MANIFEST.json").read_text(encoding="utf-8"))
        fixture = next(
            entry for entry in manifest["files"]
            if entry["path"] == "attachments/files/id_13/id_13_支付回调故障复盘.md"
        )
        raw = (ROOT / fixture["path"]).read_bytes()
        actual = hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
        self.assertEqual(fixture["sha256"], actual)

    def test_release_metadata(self):
        import json
        manifest = json.loads((ROOT / "MANIFEST.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["release_version"], "1.0.1")
        self.assertEqual(manifest["public_base"], "v1.0.1")
        self.assertEqual(len(manifest["files"]), 439)


class CredentialBoundaryTests(unittest.TestCase):
    def test_no_secret_or_private_deployment_literals(self):
        private_hosts = ("lenovo" + "mm.com", "C:" + "\\Users\\")
        token_scanner = __import__("re").compile(r"\bsk-[A-Za-z0-9_-]{12,}")
        for path in CODE.rglob("*.py"):
            text = path.read_text(encoding="utf-8", errors="replace")
            for token in private_hosts:
                self.assertNotIn(token, text, "private literal in %s" % path)
            self.assertIsNone(token_scanner.search(text), "credential literal in %s" % path)


if __name__ == "__main__":
    unittest.main()
