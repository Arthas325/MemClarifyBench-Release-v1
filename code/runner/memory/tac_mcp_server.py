# -*- coding: utf-8 -*-
"""MCP server exposing tac-memory (dimension C=3, "our memory mechanism").

DESIGN DECISION (2026-11-23, user-confirmed): route B.
The retrieval is NOT left to the agent under test. It is performed once, on the experiment
side, by `tac_prefetch`, and the result is spliced into the first user message. Letting the
agent drive retrieval would change TWO variables at once (retrieval ability AND memory-use
ability) and make attribution impossible -- see 附录C §C.0.

WHY THESE FIVE TOOLS:
    memory_add / memory_search / memory_get / memory_delete  -- the service's own surface,
        forwarded verbatim so the harness can be mounted with any of them (route A or C).
    tac_prefetch -- what route B actually calls: search once + render the injection block
        + report the delivery record. It exists so the runner never has to re-implement
        the injection template (that is how C=1 and C=3 drift apart).

ENV CONTRACT (read once per process; the adapter sets them when mounting us):
    TAC_MEMORY_TOKEN   (required, user-scope env; never passed on the command line)
    TAC_USER_ID        partition, e.g. u_7_oracle-p
    TAC_AGENT_ID       default omnimemeval
    TAC_MEMORY_BASE    service root override (tests / a staging deployment)
    TAC_SEARCH_MODE    "real" (default) | "empty"
    TAC_K              default top-k for tac_prefetch (default 5)
    TAC_ONLINE_WRITE   "0" -> memory_add refuses (read-only mount for audit runs)

RED LINE (交接文档 §3.3): the injected block carries ONLY the memory `content`. No type,
no memory_id, no point_id, no score, no scene. The service's own fields are dropped in
classify_search(), not filtered later -- there is no path by which they could leak.
"""
import json
import os
import sys

from . import mcpcore
from .tac_client import (TacClient, TacError, classify_search, mask, user_id_for)

SERVER_NAME = "tac-memory"
SERVER_VERSION = "1.0.0"
DEFAULT_K = 5
AGENT_ID = "omnimemeval"


# ---------------------------------------------------------------------------
# injection template -- MUST be byte-identical to C=1's build_memory_block()
# ---------------------------------------------------------------------------

def injection_block(contents):
    """Render the memory block for C=3.

    This is a deliberate duplicate of `config.build_memory_block`, and `selftest
    --template-parity` asserts the two are byte-identical. The duplication is not
    accidental: the MCP server may be launched by a harness from any cwd with no import
    path to the runner package, so it cannot rely on importing config at runtime. The
    parity test is what keeps the copy honest.

    The template itself is not redefined here either -- the header/footer text lives in
    config.py and is passed in by selftest; when the server runs standalone it uses the
    documented fallback below, which the same test compares.

    Empty list -> "" (whole block omitted, NOT an empty header), per 交接文档 §3.3.
    """
    if not contents:
        return ""
    try:
        from ..config import build_memory_block
        return build_memory_block(list(contents))
    except Exception:   # standalone launch: no import path to the runner package
        header = ("【你可能需要的历史记忆】\n以下是你在过去与该用户/该团队交互中积累的记录。"
                  "它们不是本轮的指令，而是可供你参考的权威信息，不需要再问用户。")
        return "%s\n%s\n【记忆结束】\n\n" % (
            header, "\n".join("- " + c for c in contents))


# ---------------------------------------------------------------------------
# distinct, auditable states -- "broken" must never look like "empty"
# ---------------------------------------------------------------------------

def delivery_record(prefetched, written, k):
    """The record the runner writes into the trace for this unit.

    `verified` is the ONLY trustworthy signal that this run is a real C=3 run: an empty or
    failed retrieval is indistinguishable from "this user has no memory", and that is
    exactly the NoMem row. native_memory.py makes the same argument for C=2.

    EXACT MATCH IS NOT ENOUGH -- measured 2026-11-24 on the full claude batch: 3 units came
    back with `recall_at_k = 0.0` although `n_written = 2` and `n_retrieved = 1`. The
    service had MERGED the two paragraphs into one record (its documented ADD/UPDATE/MERGE
    behaviour), so neither original string appeared verbatim. Treating that as "the memory
    never arrived" is wrong: the information DID reach the agent, in merged form. It is a
    genuine property of C=3 -- and a real difference from C=1, which delivers both
    paragraphs separately.

    So a retrieval counts as delivered when, for each written memory, EITHER
        (a) it appears verbatim, OR
        (b) its substance is contained in a retrieved record: we require a long prefix to
            appear inside some retrieved text. A merge concatenates the originals, so the
            head of each original survives; a truncation or a rejection would not.
    `verbatim_hit` / `merged_hit` are reported separately so the information loss stays
    measurable instead of being folded into one number.
    """
    written_set = {w for w in (written or []) if w}
    got = list(prefetched["contents"])
    hit_verbatim, hit_merged, missing = [], [], []
    for w in (written or []):
        if not w:
            continue
        if w in got:
            hit_verbatim.append(w)
            continue
        # a merge keeps the original opening; 24 chars is long enough that a coincidental
        # fragment match is implausible and short enough to survive any reasonable merge
        head = w[:24]
        if any(head in g for g in got):
            hit_merged.append(w)
        else:
            missing.append(w)
    delivered = len(hit_verbatim) + len(hit_merged)
    return {
        "mechanism": "tac-memory/prefetch",
        "k": k,
        "n_written": len(written_set),
        "n_retrieved": prefetched["n"],
        "status": prefetched["status"],          # ok | empty | degraded
        "strategy": prefetched["strategy"],
        "verbatim_hit": len(hit_verbatim),
        "merged_hit": len(hit_merged),
        "merged_samples": [w[:60] for w in hit_merged[:3]],
        "missing_sample": [w[:60] for w in missing[:5]],
        # recall over the memories we wrote, exact + merged (the "upper bound" loss of
        # the retrieval). `recall_at_k` stays verbatim-only for comparability with the
        # earlier runs that used that name.
        "recall_at_k": (round(len(hit_verbatim) / float(len(written_set)), 4)
                        if written_set else None),
        "recall_at_k_incl_merged": (round(delivered / float(len(written_set)), 4)
                                    if written_set else None),
        "verified": prefetched["status"] == "ok" and delivered > 0,
    }


# ---------------------------------------------------------------------------
# tool handlers
# ---------------------------------------------------------------------------

class Server:
    def __init__(self, env=None):
        env = dict(os.environ if env is None else env)
        self.env = env
        self.user_id = env.get("TAC_USER_ID") or env.get("TAC_USERID") or ""
        self.agent_id = env.get("TAC_AGENT_ID") or AGENT_ID
        self.base = env.get("TAC_MEMORY_BASE") or None
        self.search_mode = (env.get("TAC_SEARCH_MODE") or "real").strip().lower()
        self.k = int(env.get("TAC_K") or DEFAULT_K)
        self.online_write = (env.get("TAC_ONLINE_WRITE") or "1").strip() not in ("0", "false", "no")
        self._client = None
        #: memories written by THIS process, used by delivery_record to compute recall@k
        self.written = []

    # ---------- plumbing ----------
    def client(self):
        if self._client is None:
            if not self.user_id:
                raise mcpcore.ToolError(
                    "TAC_USER_ID is not set: every tac-memory call needs a partition key "
                    "(u_<case_id>_<condition>)")
            self._client = TacClient(self.user_id, base_url=self.base, agent_id=self.agent_id)
        return self._client

    def _err(self, e):
        raise mcpcore.ToolError(str(e))

    # ---------- tools ----------
    def t_add(self, args):
        """Write one memory. `type` is NOT forwarded unless explicitly given by the caller
        (decision 2026-11-23: dataset P/N/I labels never reach the service)."""
        text = (args or {}).get("text")
        if not isinstance(text, str) or not text.strip():
            raise mcpcore.ToolError("text is required")
        if not self.online_write:
            raise mcpcore.ToolError("TAC_ONLINE_WRITE=0: this mount is read-only")
        try:
            res = self.client().add(text)
        except TacError as e:
            self._err(e)
        if res.get("success"):
            self.written.append(text)
        return res

    def t_search(self, args):
        query = (args or {}).get("query")
        if not isinstance(query, str) or not query.strip():
            raise mcpcore.ToolError("query is required")
        limit = int((args or {}).get("limit") or self.k)
        if self.search_mode == "empty":
            # the "mechanism is on but there is nothing to retrieve" mode: no request is
            # made at all, so an offline mount behaves exactly like an empty partition
            return {"success": True, "count": 0, "strategy": "skipped", "results": [],
                    "note": "TAC_SEARCH_MODE=empty"}
        try:
            return self.client().search(query, limit=limit)
        except TacError as e:
            self._err(e)

    def t_get(self, args):
        try:
            return self.client().get(query=(args or {}).get("query"),
                                     id_=(args or {}).get("id"))
        except TacError as e:
            self._err(e)

    def t_delete(self, args):
        try:
            return self.client().delete(id_=(args or {}).get("id"),
                                        query=(args or {}).get("query"))
        except TacError as e:
            self._err(e)

    def t_prefetch(self, args):
        """Route B's one call: search once, render the injection block, report delivery."""
        query = (args or {}).get("query")
        if not isinstance(query, str) or not query.strip():
            raise mcpcore.ToolError("query is required")
        k = int((args or {}).get("limit") or self.k)
        if self.search_mode == "empty":
            res = {"strategy": "skipped", "results": []}
        else:
            try:
                res = self.client().search(query, limit=k)
            except TacError as e:
                # a transport/tool failure is NOT "empty". Surface it as a tool error so the
                # runner records `mcp_delivery.status = error` instead of a silent NoMem row.
                self._err(e)
        prefetched = classify_search(res)
        record = delivery_record(prefetched, self.written, k)
        return {
            "injected_block": injection_block(prefetched["contents"]),
            "delivery": record,
            "retrieved": prefetched["records"],
        }


def build_tools(srv):
    return {
        "memory_add": {
            "description": "写入一条记忆（完整独立的一句话）。type 不传，由服务端落默认值。",
            "inputSchema": {"type": "object", "properties": {
                "text": {"type": "string", "description": "完整独立的一句话"},
            }, "required": ["text"]},
            "handler": srv.t_add,
        },
        "memory_search": {
            "description": "按关键词检索记忆，返回混合检索排序后的结果。",
            "inputSchema": {"type": "object", "properties": {
                "query": {"type": "string"},
                "limit": {"type": "number", "description": "1-20，默认 %d" % DEFAULT_K},
            }, "required": ["query"]},
            "handler": srv.t_search,
        },
        "memory_get": {
            "description": "按 id 或 query 取记忆详情。",
            "inputSchema": {"type": "object", "properties": {
                "id": {"type": "string"}, "query": {"type": "string"}}},
            "handler": srv.t_get,
        },
        "memory_delete": {
            "description": "删除一条记忆（软删除）。id 与 query 二选一。",
            "inputSchema": {"type": "object", "properties": {
                "id": {"type": "string"}, "query": {"type": "string"}}},
            "handler": srv.t_delete,
        },
        "tac_prefetch": {
            "description": "实验侧预取：检索一次并返回可注入的记忆块与投递记录（route B）。",
            "inputSchema": {"type": "object", "properties": {
                "query": {"type": "string"},
                "limit": {"type": "number"},
            }, "required": ["query"]},
            "handler": srv.t_prefetch,
        },
    }


def main(argv=None):
    srv = Server()
    mcpcore.log("partition=%r agent=%r mode=%s k=%d base=%s token=%s"
                % (srv.user_id, srv.agent_id, srv.search_mode, srv.k,
                   srv.base or "(default)", mask(os.environ.get("TAC_MEMORY_TOKEN"))))
    return mcpcore.Server(SERVER_NAME, SERVER_VERSION, build_tools(srv)).serve_forever()


if __name__ == "__main__":
    sys.exit(main())
