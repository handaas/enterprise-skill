#!/usr/bin/env python3
"""Executive Conclusion Synthesis Engine for enterprise-skill (Severity x Confidence ranked, sample-gated)."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

_SEV_WEIGHT = {
    "P0红线": 100.0,
    "P0阻断": 100.0,
    "高关注": 86.0,
    "合规核查(控股/管理)": 82.0,
    "合规核查(集团关联)": 74.0,
    "合规核查": 74.0,
    "中关注": 66.0,
    "核心发现": 58.0,
    "样本观察": 48.0,
    "提示参考": 42.0,
}

_PROTECTED_PHRASES = (
    "未提供当事人角色",
    "未按事件去重",
    "跨产品数量不可相加",
    "不代表独立案件数",
    "负面舆情提示",
    "主体未确认",
    "未返回下游行业",
    "不作违法定性",
    "采购侧统计为空，不能据此宣称该企业存在采购需求",
)

_PROTECTED_FEATURES = (
    "司法记录核验",
    "关联投资与司法暴露",
    "扩张活动与司法暴露",
    "扩张活动交叉线索",
    "采购与中标角色区分",
    "负面舆情提示",
)

_GAP_PREFIXES = ("主体解析受阻", "数据缺口", "数据状态", "输入未唯一")

_HEDGE_ONLY_RE = re.compile(
    r"(仅描述|仅表示|仅为|仅说明|仅按|不能据此|不代表|不等同|不直接|不作|不推断|不足以)"
)
_ACTION_RE = re.compile(r"(建议|优先|应当|核查|核验|跟进|重点|立即|纳入|锁定|预警|排查|切入|拓展)")


def _s(v: Any, default: str = "-") -> str:
    if v in (None, "", [], {}):
        return default
    return " ".join(str(v).split()) or default


def _num(v: Any) -> Optional[float]:
    if v in (None, "", "-", "—") or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"-?\d+(?:\.\d+)?", str(v).replace(",", ""))
    return float(m.group(0)) if m else None


def _is_blocked_or_empty(report: Mapping[str, Any]) -> bool:
    subj = report.get("subject") or {}
    ds = report.get("data_source") or {}
    qr = ds.get("quality_report") or {}
    if subj.get("blocked_reason") or subj.get("requires_confirmation") or ds.get("blocked_reason"):
        return True
    if subj.get("resolved") is False:
        return True
    if "populated_sections" in qr and int(qr.get("populated_sections") or 0) == 0:
        return True
    return False


def _pagination_gate(report: Mapping[str, Any]) -> Dict[str, Any]:
    """Compute sample-size gate and truncation status from pagination + data_hygiene."""
    ds = report.get("data_source") or {}
    pag = ds.get("pagination") or {}
    hyg = ds.get("data_hygiene") or {}
    truncated: List[Tuple[str, int, int]] = []
    max_total = 0
    total_fetched = 0
    items = pag.items() if isinstance(pag, Mapping) else []
    for lbl, info in items:
        if not isinstance(info, Mapping):
            continue
        f = int(info.get("fetched") or info.get("count") or 0)
        t = int(info.get("total") or 0)
        total_fetched += f
        max_total = max(max_total, t)
        if t > f and f > 0:
            truncated.append((str(lbl), f, t))
    clean_n = int(hyg.get("clean_records") or hyg.get("clean_rows") or hyg.get("raw_records") or hyg.get("raw_total") or total_fetched or 0)
    small_truncated = any(f < 30 and t > f for _, f, t in truncated)
    return {
        "clean_n": clean_n,
        "max_total": max_total,
        "truncated": truncated,
        "small_truncated": small_truncated,
    }


def _detail_conf(sample_n: int, gate: Mapping[str, Any], *, is_stats: bool = False, is_l4: bool = False) -> Tuple[str, float]:
    if is_l4:
        return "高置信(多维核验)", 1.0
    if is_stats:
        return "高置信(全量统计)", 0.95
    trunc = gate.get("truncated") or []
    if sample_n >= 30:
        return f"中置信(样本{sample_n}条)", 0.85
    if trunc and sample_n > 0:
        lbl, f, t = trunc[0]
        return f"样本观察({f}/{t}条，可扩样复核)", 0.68
    if sample_n > 0:
        return f"样本观察(样本{sample_n}条)", 0.72
    return "线索观察(待补采)", 0.60


def _mk(
    severity: str,
    confidence: str,
    conf_score: float,
    layer: str,
    headline: str,
    evidence: str,
    action: str,
) -> Dict[str, Any]:
    sev = severity.strip() or "核心发现"
    w = _SEV_WEIGHT.get(sev, 52.0) * max(0.5, min(1.0, conf_score))
    act = action.strip().rstrip("。")
    if not act.startswith("建议"):
        act = "建议" + act
    hl = headline.strip().rstrip("。")
    ev = evidence.strip().rstrip("。")
    return {
        "severity": sev,
        "confidence": confidence,
        "score": round(w, 1),
        "layer": layer,
        "headline": hl,
        "evidence": ev,
        "action": act + "。",
        "summary_line": f"【{sev}｜{confidence}】{hl}；{act}。",
    }


def _apply_conclusions(
    report: Dict[str, Any],
    forensics_key: str,
    findings: List[Dict[str, Any]],
    *,
    consolidated_limit_note: str = "",
) -> Dict[str, Any]:
    if not findings:
        return report

    # Deduplicate by headline prefix and rank by severity * confidence
    seen: set[str] = set()
    uniq: List[Dict[str, Any]] = []
    for item in sorted(findings, key=lambda x: (-float(x.get("score") or 0), x.get("headline", ""))):
        key = re.sub(r"\s+", "", item.get("headline", ""))[:26]
        if not key or key in seen:
            continue
        seen.add(key)
        uniq.append(item)

    top = uniq[:6]
    for idx, item in enumerate(top, 1):
        item["rank"] = idx

    # Store structured conclusions under forensics (never affects quality_report section count)
    core = report.setdefault("core_analysis", {})
    fobj = core.get(forensics_key)
    if isinstance(fobj, dict):
        fobj["synthesized_conclusions"] = top
    else:
        report["synthesized_conclusions"] = top

    # 1. Wire executive_summary: preserve leading gap lines, then Top 5 ranked conclusions
    existing_exec = list(report.get("executive_summary") or [])
    gap_lines = [str(x) for x in existing_exec if any(str(x).startswith(p) for p in _GAP_PREFIXES)]
    new_exec = gap_lines + [c["summary_line"] for c in top[:5]]
    report["executive_summary"] = list(dict.fromkeys(new_exec))

    # 2. Wire insights: prepend actionable forensic insights + retain protected compliance insights
    old_insights = [x for x in (report.get("insights") or []) if isinstance(x, Mapping)]
    protected: List[Dict[str, Any]] = []
    other_informative: List[Dict[str, Any]] = []
    for ins in old_insights:
        feat = str(ins.get("feature") or "")
        blob = f"{feat} {ins.get('evidence', '')} {ins.get('interpretation', '')}"
        if feat in _PROTECTED_FEATURES or any(p in blob for p in _PROTECTED_PHRASES):
            protected.append(dict(ins))
        elif _ACTION_RE.search(str(ins.get("interpretation") or "")) and not _HEDGE_ONLY_RE.search(str(ins.get("interpretation") or "")):
            other_informative.append(dict(ins))

    synth_insights: List[Dict[str, Any]] = [
        {
            "feature": f"[{c['severity']}] {c['layer']}",
            "evidence": f"{c['evidence']}（{c['confidence']}）。",
            "interpretation": f"{c['headline']}；{c['action']}",
        }
        for c in top[:5]
    ]
    report["insights"] = synth_insights + protected + other_informative[:2]

    # 3. Consolidate boundary disclaimer once in caliber.limit
    caliber = report.get("caliber")
    if isinstance(caliber, dict):
        gate = _pagination_gate(report)
        extra_bits: List[str] = []
        if consolidated_limit_note and consolidated_limit_note not in str(caliber.get("limit") or ""):
            extra_bits.append(consolidated_limit_note)
        if gate["small_truncated"]:
            lbl, f, t = gate["truncated"][0]
            gate_txt = f"采样边界提示：{lbl}当前仅采集 {f}/{t} 条，明细级规律标注为「样本观察」，如需全量统计可扩大分页采样范围复核。"
            if "采样边界提示" not in str(caliber.get("limit") or ""):
                extra_bits.append(gate_txt)
        if extra_bits:
            caliber["limit"] = (str(caliber.get("limit") or "").rstrip("；。") + "；" + "；".join(extra_bits)).lstrip("；")

    return report


def _extract_findings(report: Mapping[str, Any]) -> List[Dict[str, Any]]:
    core = report.get("core_analysis") or {}
    pen = core.get("equity_penetration") or {}
    f = core.get("equity_forensics") or {}
    gate = _pagination_gate(report)
    out: List[Dict[str, Any]] = []

    ac = pen.get("actual_controller") or {}
    counts = pen.get("summary_counts") or {}
    if ac.get("name") not in (None, "", "-"):
        conf, cs = _detail_conf(0, gate, is_stats=True)
        p0 = (ac.get("paths") or ["-"])[0]
        tp = str(ac.get("total_percent") or "-").strip()
        if tp not in ("", "-", "0%", "0.0%"):
            ctrl_desc = f"实际控制人为「{ac.get('name')}」（{ac.get('entity_type', '-')}，披露累计控制比例 {tp}）"
        else:
            p_cnt = int(ac.get("path_count") or len(ac.get("paths") or []) or 1)
            ctrl_desc = f"实际控制人为「{ac.get('name')}」（{ac.get('entity_type', '-')}，通过 {p_cnt} 条股权链路间接控制，累计控制比例未单独披露）"
        out.append(_mk(
            "核心发现", conf, cs, "实际控制人识别",
            ctrl_desc,
            f"控制链路：{p0}",
            "签约及反洗钱核验须穿透核实该实际控制人的最终表决权与关联主体",
        ))

    up_n, dn_n = int(counts.get("upward_nodes") or 0), int(counts.get("downward_nodes") or 0)
    if up_n or dn_n:
        conf, cs = _detail_conf(up_n + dn_n, gate, is_stats=True)
        out.append(_mk(
            "核心发现", conf, cs, "双向多级股权版图",
            f"向上穿透股东节点 {up_n} 个（最深 L{counts.get('max_up_depth', 0)}），向下穿透对外投资节点 {dn_n} 个（最深 L{counts.get('max_down_depth', 0)}）",
            f"采集模式：{pen.get('source_mode', '-')}",
            "通过交互穿透图谱聚焦持股 ≥25% 的核心控制层与关键并表子公司，排查表外关联方",
        ))

    p_check = core.get("partner_relation_check") if isinstance(core.get("partner_relation_check"), Mapping) else {}
    if p_check.get("enabled"):
        ps = p_check.get("summary") or {}
        conf, cs = _detail_conf(0, gate, is_l4=True)
        sev = (
            "高关注"
            if (ps.get("same_actual_controller") or ps.get("direct_shareholding_count"))
            else ("中关注" if (ps.get("common_investment_count") or ps.get("shared_substantial_shareholder_count") or ps.get("cross_executive_count")) else "核心发现")
        )
        out.append(_mk(
            sev, conf, cs, "双主体关联关系核查",
            str(ps.get("verdict") or "-"),
            f"对比「{p_check.get('entity_a')}」与「{p_check.get('entity_b')}」实控人、直接股东、对外投资及董监高交叉路径（原值比例展示）",
            "如涉及联合投标、大额关联交易或担保授信，请逐条复核共同投资标的及实质共同股东的一致行动关系",
        ))

    cycles = list(f.get("cycle_clues") or [])
    shells = list(f.get("shell_and_anomaly_clues") or [])
    if cycles or shells:
        conf, cs = _detail_conf(len(cycles) + len(shells), gate)
        out.append(_mk(
            "高关注" if cycles else "中关注", conf, cs, "循环持股与异常空壳排查",
            f"检出循环/交叉持股线索 {len(cycles)} 条、注销/异常空壳线索 {len(shells)} 条",
            f"首要对象：{(cycles[0].get('entity') if cycles else shells[0].get('entity'))}",
            "核查异常及已注销子公司的历史债务清算与未了结担保隔离证明",
        ))

    ds_enabled = (report.get("data_source") or {}).get("enabled_modules") or {}
    deep_on = bool(
        f.get("deep_probe_enabled")
        if "deep_probe_enabled" in f
        else ds_enabled.get("deep_probe_enabled", True)
    )
    if deep_on:
        contagion = [m for m in (f.get("contagion_matrix") or []) if isinstance(m, Mapping) and str(m.get("risk_flags") or "-") not in ("-", "暂无", "暂无红线暴露", "暂无司法红线命中")]
        if contagion:
            conf, cs = _detail_conf(len(contagion), gate, is_l4=True)
            out.append(_mk(
                "高关注", conf, cs, "集团关联主体风险传导",
                f"穿透 {len(f.get('contagion_matrix') or [])} 家核心关联方，发现 {len(contagion)} 家存在司法风险暴露（首项：{contagion[0].get('name')}）",
                f"暴露明细：{contagion[0].get('risk_flags', '-')}",
                "核实相关子公司司法记录目前的状态，以及母公司是否承担担保责任",
            ))

        synergy = list(f.get("group_bidding_synergy") or [])
        if synergy:
            conf, cs = _detail_conf(len(synergy), gate, is_l4=True)
            out.append(_mk(
                "核心发现", conf, cs, "集团联合招采商业协同",
                f"识别 {len(synergy)} 家共同甲方被集团内多家主体联合覆盖（首位：{synergy[0].get('buyer')}）",
                f"参与集团成员：{synergy[0].get('group_members', '-')}",
                "围绕同甲方生态评估集团级大客户协同价值与合规关联交易边界",
            ))
    return out


def synthesize_equity_conclusions(report: Dict[str, Any]) -> Dict[str, Any]:
    """Synthesize top ranked, numbered, confidence-tagged, actionable conclusions from L3+L4 forensics."""
    if not isinstance(report, dict) or _is_blocked_or_empty(report):
        return report
    findings = _extract_findings(report)
    if not findings:
        return report
    return _apply_conclusions(
        report,
        "equity_forensics",
        findings,
        consolidated_limit_note="所有口径局限与样本边界已统一收口至本附录，结论严格基于已返回客观数据与标注置信度。",
    )
