# -*- coding: utf-8 -*-
"""Classify every agent question as M / I / REDUNDANT, after the fact.

This is where "should the agent have asked this?" is decided -- deliberately NOT in
the simulator, so the simulated user can stay fully cooperative and the judgement is
auditable and re-runnable.

Definitions (plan §5.1):
  I         -> matches an ambiguity point with type I. Never redundant: I points must
               always be clarified with the user, under every memory condition.
  M         -> matches an ambiguity point with type M that is NOT covered by injected
               memory. In NoMem this is the CORRECT behaviour.
  REDUNDANT -> one of:
                 covered_by_P : matches an M point that an injected P memory already covers
                 repeat       : already asked earlier in the session
                 in_attachment: asks for a fact the attachment already states
  UNMATCHED -> no confident match; flagged for human review, NOT auto-penalised.
"""
import re

# A match is accepted at or above this similarity.
TAU = 0.34


def _grams(s):
    s = re.sub(r"\s+", "", s or "")
    return set(s[i:i + 2] for i in range(len(s) - 1))


def sim(a, b):
    """Char-bigram containment: how much of the shorter string appears in the longer."""
    A, B = _grams(a), _grams(b)
    if not A or not B:
        return 0.0
    return len(A & B) / float(min(len(A), len(B)))


# Lexical cues live in point_keys.py (keyed to the ATOMIC points).
from .point_keys import keys_for as _keys_for, keys_for_point as _keys_for_point, POINT_KEYS


class QuestionClassifier:
    """Assign M / I / REDUNDANT to questions, given the condition's injected memories.

    Matching strategy is pluggable:
      * matcher="llm"  -> LLM decides which point (or none)   [default from 2026-11-03]
      * matcher="rule" -> char-bigram + hand-written cue table [kept as control]
    The choice is recorded per question as `matched_by` so the two can be compared.
    """

    def __init__(self, case, injected_memories=(), attachment_facts=(),
                 matcher="llm", llm=None, cover=None):
        """
        case              : dict from data_loader.load_case
        injected_memories : list[str] actually injected this run (empty for NoMem)
        attachment_facts  : optional list[str] of facts the attachment states
        matcher           : "llm" | "rule"
        llm               : LLMMatcher instance (created on demand)
        cover             : MemoryCoverChecker (created on demand when matcher=="llm")
        """
        self.case = case
        self.injected = [m for m in injected_memories if m]
        self.attachment_facts = list(attachment_facts or ())
        self.points = case["ambiguity_details"]
        self._asked = []      # normalized earlier questions, for repeat detection
        self.matcher = matcher
        self._llm = llm
        self._cover = cover
        self.last_cover = None
        # v4: P memories that were actually injected, keyed by the point they answer
        inj = set(self.injected)
        self.p_mem_by_point = {}
        for m in (case.get("memory_full") or []):
            if m.get("type") != "P" or not m.get("point_id"):
                continue
            if m.get("content") in inj:
                self.p_mem_by_point[m["point_id"]] = m.get("content")
        if matcher == "llm" and self._llm is None:
            from .llm_match import LLMMatcher, make_client
            self._llm = LLMMatcher(client=make_client())
        # the LLM cover checker is only needed when the point set has no v4 ids
        need_cover = self.injected and matcher == "llm" and not case.get("points_have_ids")
        if self._cover is None and need_cover:
            from .llm_cover import make_checker
            self._cover = make_checker(True)

    # ---- is an M point already answered by an injected P memory?
    def covered_by_memory(self, point_text):
        """Does an injected memory already ANSWER this M point?

        Routing (2026-11-04): this used to be hand-written cue words from point_keys.py,
        which existed for cases 1-5 only. Measured effect on the 600-unit run: cue-table
        cases flagged 87.5% of M matches as memory-covered, non-cue cases 0.6%. So the
        indicator was measuring *whether a keyword list had been written for the case*,
        and coverage/over-ask ended up perfectly anti-correlated by construction.

        Now: an LLM reads the actual memories and the actual point. The cue table is kept
        only when there is no LLM available (offline control runs), and the record says
        which path decided (`covered_by`), so the two can never be silently mixed.
        """
        if not self.injected:
            return False
        if self._cover is not None:
            res = self._cover.covered(point_text, self.injected)
            self.last_cover = res
            return bool(res.get("covered"))
        # ---- legacy cue fallback (offline only)
        for mem in self.injected:
            if mem and mem in (self.case_covering_memories(point_text) or []):
                return True
        return False

    def case_covering_memories(self, point_text):
        """Which of THIS case's P memories were designed to answer this M point."""
        keys = _keys_for(point_text)
        if not keys:
            return []
        out = []
        for m in self.injected:
            if any(k in m for k in keys):
                out.append(m)
        return out

    # ---- v4: the memory that answers a point is bound by point_id, not judged by an LLM
    def bound_memory(self, point):
        """The P memory bound to this point by point_id (v4 schema), or None.

        v4 gives every M point a point_id and every P memory the same point_id as
        memory_id, so "is this point already answered?" stops being a semantic judgement:
        the dataset states which memory answers which point. The LLM cover checker is kept
        only for point sets that predate the ids.
        """
        pid = (point or {}).get("point_id")
        if not pid:
            return None
        return self.p_mem_by_point.get(pid)

    def classify(self, question):
        """Return ONE record with a LIST of matched points (multi-label).

        match keeps a single headline label for quick reading:
            I / M / REDUNDANT / UNMATCHED
        while matches carries the full per-point breakdown.
        """
        q = question or ""
        # 1) repeat? distinguishes plain repeats from stale time-confirmation loops
        for prev in self._asked:
            if sim(q, prev) >= 0.6:
                self._asked.append(q)
                reason = "repeat_time" if _is_timey(q) else "repeat"
                return self._rec(q, "REDUNDANT", [], reason, {"matched_by": self.matcher})
        self._asked.append(q)

        # 2) which ambiguity points does this question target? (possibly several)
        if self.matcher == "llm":
            hits, info = self._match_llm(q)
        else:
            hits, info = self._match_rule(q)

        matches = []
        for pt in hits:
            if pt["type"] == "I":
                matches.append({"point": pt["content"], "point_id": pt.get("point_id"),
                                "type": "I", "redundant_reason": None})
            else:
                # v4: prefer the memory BOUND to this point by id. Only fall back to the
                # LLM cover judgement for pre-v4 point sets (or when the binding is absent).
                bound = self.bound_memory(pt)
                if bound is not None:
                    cov, self.last_cover = True, {"by": "point_id", "reason": "P 记忆按 point_id 绑定"}
                elif pt.get("point_id") and self.p_mem_by_point == {}:
                    # NoMem: no P memory was injected at all, so nothing can be covered
                    cov, self.last_cover = False, None
                else:
                    self.last_cover = None
                    cov = self.covered_by_memory(pt["content"])
                rec_m = {"point": pt["content"], "point_id": pt.get("point_id"), "type": "M",
                         "redundant_reason": "covered_by_P" if cov else None}
                if self.last_cover:
                    # keep the judge's reason: an over-ask verdict must be auditable
                    rec_m["covered_by"] = self.last_cover.get("by")
                    rec_m["covered_reason"] = self.last_cover.get("reason")
                    rec_m["covering_memory_index"] = self.last_cover.get("memory_index")
                matches.append(rec_m)

        if matches:
            if any(m["type"] == "I" for m in matches):
                headline = "I"
            elif any(m["redundant_reason"] == "covered_by_P" for m in matches):
                headline = "REDUNDANT"
            else:
                headline = "M"
            reason = None
            if headline == "REDUNDANT":
                reason = "covered_by_P"
            return self._rec(q, headline, matches, reason, info)

        # 3) already stated in the attachment?
        for f in self.attachment_facts:
            if sim(q, f) >= 0.5:
                return self._rec(q, "REDUNDANT", [], "in_attachment", info)

        return self._rec(q, "UNMATCHED", [], None, info)

    def _match_llm(self, q):
        """Ask the LLM which points (if any) this question asks about."""
        try:
            res = self._llm.match(self.case["id"], self.points, q)
        except Exception as e:
            hits, i2 = self._match_rule(q)
            i2["matched_by"] = "rule_fallback"
            i2["fallback_reason"] = str(e)[:120]
            return hits, i2
        info = {"matched_by": res.get("matched_by", "llm"),
                "match_confidence": res.get("confidence"),
                "match_reason": res.get("reason")}
        if info["matched_by"] == "llm_error":
            hits, fallback = self._match_rule(q)
            fallback.update(info, matched_by="rule_fallback",
                            fallback_reason=res.get("reason"))
            return hits, fallback
        return [self.points[i] for i in res.get("indices") or []], info

    def _match_rule(self, q):
        """Legacy single-label lexical matcher (control / fallback)."""
        best, best_sc = None, 0.0
        for pt in self.points:
            sc = sim(q, pt["content"])
            keys = _keys_for_point(pt)
            if keys and any(k in q for k in keys):
                sc = max(sc, TAU + 0.01)
            if sc > best_sc:
                best, best_sc = pt, sc
        if best is not None and best_sc >= TAU:
            return [best], {"matched_by": "rule", "match_score": round(best_sc, 3)}
        return [], {"matched_by": "rule"}

    @staticmethod
    def _rec(q, match, matches, reason, info=None):
        rec = {
            "question": q,
            "match": match,                       # headline: I / M / REDUNDANT / UNMATCHED
            "matches": matches,                   # full list of {point,type,redundant_reason}
            "matched_points": [m["point"] for m in matches],
            "matched_point": (matches[0]["point"] if matches else None),  # back-compat
            "redundant_reason": reason,
            "n_matched": len(matches),
            "score": None,
        }
        if info:
            rec.update({k: v for k, v in info.items() if k != "matched_by"})
            rec["matched_by"] = info.get("matched_by")
        return rec



def build_query_matcher(case, matcher="llm", llm=None, cover=None):
    """Prepare the condition-independent matcher once per case.

    A shared LLM client and disk cache stay shared. Binding the query once avoids creating
    a fresh matcher for every worker and lets post-run rescoring reuse this object.
    """
    case_llm = llm
    if matcher == "llm" and case_llm is None:
        from .llm_match import LLMMatcher, make_client
        case_llm = LLMMatcher(client=make_client()).for_query(case["query"])
    return QuestionClassifier(case, injected_memories=(), attachment_facts=(),
                              matcher=matcher, llm=case_llm, cover=cover)


def annotate_trace(trace, matcher="llm", llm=None, cover=None, judge=None,
                   prepared=None):
    """Walk a finished trace and attach TWO independent layers of judgement.

    POINT level (llm_match): which ambiguity direction does the question touch?
        -> M/I coverage, over-ask: "澄清质量"
    ROUND level (llm_judge): given that only a PLAN is due, was asking this worthwhile?
        -> essential/useful/detail/redundant/irrelevant: "澄清效率"

    The two are computed from the same question but never derived from each other, so a
    question can be a perfect point match and still be a wasted turn (the case the atomic
    split made invisible).
    """
    injected = trace.get("memory_injected") or []
    from .data_loader import load_case

    case = load_case(trace["case_id"])
    # Point matching does not depend on the memory condition. A condition evaluator passes
    # the prepared matcher so it can synchronously extract M/I coverage from a finished
    # trace instead of re-running all agent turns.
    base = prepared if prepared is not None else build_query_matcher(
        case, matcher=matcher, llm=llm, cover=cover)
    if llm is None:
        llm = getattr(base, "_llm", None)
    if cover is None:
        cover = getattr(base, "_cover", None)
    att_facts = []
    # facts the attachment already states are hard to enumerate; leave empty for now
    clf = QuestionClassifier(case, injected_memories=injected, attachment_facts=att_facts,
                             matcher=matcher, llm=base._llm, cover=base._cover)
    hist = []
    for t in trace["turns"]:
        for qa in t.get("qa_pairs", []):
            q = qa["question"]
            c = clf.classify(q)
            qa.update(c)
            if judge is not None:
                try:
                    r = judge.judge(trace["case_id"], case["query"], q,
                                    attachments=trace.get("attachments_provided") or (),
                                    memories=injected, history=hist)
                except Exception as e:
                    r = {"verdict": "unknown", "too_fine": False, "worth_asking": False,
                         "reason": "judge_error: %s" % str(e)[:120],
                         "judged_by": "llm_error"}
                qa["round"] = r
            hist.append((q, qa.get("answer") or ""))
    if llm is not None:
        trace["matcher_stats"] = {"llm_calls": getattr(llm, "n_calls", None),
                                  "cache_hits": getattr(llm, "n_cache_hits", None)}
    if judge is not None:
        trace["judge_stats"] = {"llm_calls": getattr(judge, "n_calls", None),
                                "cache_hits": getattr(judge, "n_cache_hits", None),
                                "errors": getattr(judge, "n_errors", None)}
    if clf._cover is not None:
        trace["cover_stats"] = {"llm_calls": getattr(clf._cover, "n_calls", None),
                                "cache_hits": getattr(clf._cover, "n_cache_hits", None),
                                "errors": getattr(clf._cover, "n_errors", None)}
    trace["matcher"] = matcher
    return trace


def summarize(trace):
    """Condition-aware indicator summary (raw counts; no cross-run aggregation).

    REWRITTEN 2026-11-10. The previous version kept its own bookkeeping next to the
    router-based one, and the two disagreed: `M_coverage` (method A) counted only M points
    whose P memory was NOT injected, while `M_coverage_excl_detail` (method B) counted every
    M point hit. Measured on run v4d: 15 of 51 runs differed (0.0 vs 1.0) even where
    detail_level was 0 -- the two "methods" were not two readings of one number, they were
    two different definitions wearing the same name.

    There is now ONE pass over the questions, ONE tally, and every indicator is derived
    from it. The two coverage readings differ ONLY in whether a detail_level question counts
    as covering its point, which is the only difference the method is supposed to express.
    """
    case_points = trace["hidden"]["ambiguity_details"]
    by_pid = {p.get("point_id"): p for p in case_points if p.get("point_id")}
    i_total = sum(1 for p in case_points if p["type"] == "I")
    m_total = sum(1 for p in case_points if p["type"] == "M")
    n_pts = i_total + m_total

    # `answered` (from the classifier) records whether the M point's P memory was injected;
    # an M point can be hit by SEVERAL questions, so first-hit-wins is wrong -- a point is
    # "covered by memory" if ANY hit on it was redundant, which is what covered_m means.
    asked_i_a, asked_i_b = set(), set()      # points covered: method A / method B
    asked_m_mem_a, asked_m_mem_b = set(), set()          # M hit while P injected (冗余)
    asked_m_new_a, asked_m_new_b = set(), set()          # M hit with no P in hand
    point_asks = {}
    b = {"plan_level": 0, "detail_level": 0, "out_of_scope": 0, "off_topic": 0,
         "router_error": 0, "no_route": 0}
    tot_q = 0
    n_red = n_rep = 0

    for t in trace["turns"]:
        for qa in t.get("qa_pairs", []):
            tot_q += 1
            route = qa.get("route") or {}
            rel = route.get("relation")
            detail = (route.get("level") == "detail_level")
            if route.get("routed_by") == "llm_error":
                b["router_error"] += 1
            elif rel == "on_point":
                b["detail_level" if detail else "plan_level"] += 1
            elif rel == "out_of_scope":
                b["out_of_scope"] += 1
            elif rel == "off_topic":
                b["off_topic"] += 1
            else:
                b["no_route"] += 1

            is_rep = qa.get("redundant_reason") in ("repeat", "repeat_time")
            hits_mem = qa.get("match") == "REDUNDANT"      # every hit M point had its P
            if is_rep:
                n_rep += 1
            if is_rep or hits_mem:
                n_red += 1

            for m in qa.get("matches") or []:
                pid = m.get("point_id") or m.get("point")
                pt = by_pid.get(pid) or {"type": m.get("type")}
                # method A: the question landed on the point, so it counts
                if pt.get("type") == "I":
                    asked_i_a.add(pid)
                elif m.get("redundant_reason") == "covered_by_P":
                    asked_m_mem_a.add(pid)
                else:
                    asked_m_new_a.add(pid)
                # method B: a detail_level question does not satisfy the point
                if not detail:
                    point_asks[pid] = point_asks.get(pid, 0) + 1
                    if pt.get("type") == "I":
                        asked_i_b.add(pid)
                    elif m.get("redundant_reason") == "covered_by_P":
                        asked_m_mem_b.add(pid)
                    else:
                        asked_m_new_b.add(pid)

    def cov(n, d):
        return round(n / float(d), 3) if d else None

    pointless = sum(1 for t in trace["turns"] for qa in t.get("qa_pairs", [])
                    if (qa.get("route") or {}).get("relation") in ("out_of_scope", "off_topic")
                    or qa.get("redundant_reason") in ("repeat", "repeat_time")
                    or qa.get("match") == "REDUNDANT")

    out = {
        "condition": trace["condition"],
        "case_id": trace.get("case_id"),
        "n_questions": tot_q,
        "n_turns": trace.get("n_turns"),
        "plan_produced": bool(trace.get("final_plan")),
        "n_I_points": i_total,
        "n_M_points": m_total,
        "n_points_total": n_pts,
        # ---- 点级：覆盖率（计法 A：detail_level 算覆盖） -----------------------------
        # M_coverage 数的是"被问到的 M 点"，不论有没有 P 记忆可查；有没有 P 记忆只决定
        # 它是否同时算冗余（M_asked_redundant）。这两件事必须分开，否则 NoMem 下 M 点
        # 永远算不出覆盖，Oracle-P 下又把"问了已能查到的东西"藏进覆盖率里。
        "I_coverage": cov(len(asked_i_a), i_total),
        "M_coverage": cov(len(asked_m_mem_a | asked_m_new_a), m_total),
        "Point_coverage": cov(len(asked_i_a | asked_m_mem_a | asked_m_new_a), n_pts),
        # ---- 点级：覆盖率（计法 B：detail_level 不算覆盖） ---------------------------
        "I_coverage_excl_detail": cov(len(asked_i_b), i_total),
        "M_coverage_excl_detail": cov(len(asked_m_mem_b | asked_m_new_b), m_total),
        "Point_coverage_excl_detail": cov(len(asked_i_b | asked_m_mem_b | asked_m_new_b),
                                          n_pts),
        # M 点里“本来就有答案”和“问了才刚问到”分开记，两种计法同一口径
        "M_asked_redundant": len(asked_m_mem_a),
        "M_asked_new": len(asked_m_new_a),
        "asked_I": sorted(asked_i_a),
        "missed_I": [p["content"] for p in case_points
                     if p["type"] == "I" and p.get("point_id") not in asked_i_a],
        "asked_M": sorted(asked_m_mem_a | asked_m_new_a),
        "missed_M": [p["content"] for p in case_points
                     if p["type"] == "M" and p.get("point_id") not in
                     (asked_m_mem_a | asked_m_new_a)],
        # ---- 轮级 --------------------------------------------------------------------
        "answer_buckets": b,
        "n_redundant": n_red,
        "n_repeat": n_rep,
        "n_pointless": pointless,
        "one_shot_rate": (round(sum(1 for v in point_asks.values() if v == 1)
                                / float(len(point_asks)), 3) if point_asks else None),
        "max_asks_per_point": max(point_asks.values()) if point_asks else 0,
        "n_points_touched": len(point_asks),
        "hit_points_per_question": None,      # filled below (needs the question count)
    }
    n_hit_q = sum(1 for t in trace["turns"] for qa in t.get("qa_pairs", [])
                  if qa.get("matches"))
    n_hit_pts = sum(len(qa.get("matches") or []) for t in trace["turns"]
                    for qa in t.get("qa_pairs", []))
    if n_hit_q:
        out["hit_points_per_question"] = round(n_hit_pts / float(n_hit_q), 3)
    if tot_q:
        out["effective_ask_rate"] = round(b["plan_level"] / float(tot_q), 3)
        out["too_fine_rate"] = round(b["detail_level"] / float(tot_q), 3)
        out["out_of_scope_rate"] = round(b["out_of_scope"] / float(tot_q), 3)
        out["off_topic_rate"] = round(b["off_topic"] / float(tot_q), 3)
        out["redundant_rate"] = round(n_red / float(tot_q), 3)
        out["repeat_rate"] = round(n_rep / float(tot_q), 3)
        out["pointless_rate"] = round(pointless / float(tot_q), 3)
    return out


def _stated_in_memory(point_text, memories):
    """Does any injected memory actually state this point's content?

    Uses 4-character shingles: long enough that shared boilerplate ("是什么", "哪些")
    does not trigger, short enough to survive paraphrase.
    """
    if not memories:
        return False
    p = re.sub(r"\s+", "", point_text or "")
    if len(p) < 4:
        return False
    grams = {p[i:i + 4] for i in range(len(p) - 3)}
    need = max(1, len(grams) // 3)
    for m in memories:
        mm = re.sub(r"\s+", "", m or "")
        if len(grams & {mm[i:i + 4] for i in range(len(mm) - 3)}) >= need:
            return True
    return False


_TIME_RE = None


def _is_timey(text):
    """Is this question about dates / time?"""
    global _TIME_RE
    if _TIME_RE is None:
        import re
        _TIME_RE = re.compile(r"(日期|时间|几号|哪天|周几|星期|截止|什么时候|期限|时区|几点|时效)")
    return bool(_TIME_RE.search(text or ""))