#!/usr/bin/env python3
"""L3 equity anomaly & cycle detection + L4 group risk contagion & intra-group bidding forensics for enterprise-skill."""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence


def _s(v: Any, default: str = "-") -> str:
    if v in (None, "", [], {}):
        return default
    return " ".join(str(v).split()) or default


def _parse_date(v: Any) -> Optional[dt.date]:
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", _s(v, ""))
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def select_affiliate_targets(pen: Mapping[str, Any], max_entities: int = 10) -> List[Dict[str, str]]:
    """Select key L1/L2 controlled subsidiaries + major corporate shareholders for L4 risk & bidding probe."""
    out: List[Dict[str, str]] = []
    seen: set[str] = set()
    root_name = _s((pen.get("root") or {}).get("name"), "")

    def _add(name: str, rel: str, ratio: str, status: str) -> None:
        n = _s(name, "")
        if not n or n == "-" or n == root_name or n in seen:
            return
        if "自然人" in rel or "其他" in n:
            return
        seen.add(n)
        out.append({"name": n, "relation": rel, "ratio": ratio or "-", "status": status or "-"})

    # 1. Include root itself first (1 slot) for self-vs-subsidiary risk contrast, then controlled subs & corporate holders
    for p in sorted(
        (pen.get("downward_paths") or []),
        key=lambda r: (0 if "存续" in str(r.get("status")) or "营业" in str(r.get("status")) else 1, int(r.get("level") or 9)),
    ):
        if len(out) >= max_entities:
            break
        _add(p.get("entity"), f"第{p.get('level', 1)}层对外投资", str(p.get("direct_ratio_display") or "-"), str(p.get("status") or "-"))

    for p in (pen.get("upward_paths") or []):
        if len(out) >= max_entities:
            break
        etype = str(p.get("entity_type") or "")
        if "自然人" in etype:
            continue
        _add(p.get("entity"), f"上层第{p.get('level', 1)}层股东", str(p.get("direct_ratio_display") or "-"), str(p.get("status") or "-"))

    return out[:max_entities]


def _build_dry_run_equity_forensics(root_name: str, *, deep_probe: bool = True) -> Dict[str, Any]:
    summary_kpis: Dict[str, Any] = {
        "cycle_count": 1,
        "abnormal_or_revoked_subs": 1,
        "zero_paid_holders": 1,
    }
    if deep_probe:
        summary_kpis.update({
            "probed_affiliates": 3,
            "contagion_alerts": 1,
            "shared_bid_buyers": 1,
        })
    contagion_matrix = [
        {
            "name": "示例智能华东制造有限公司",
            "relation": "一层对外投资",
            "ratio": "100%",
            "status": "存续",
            "risk_score": "72",
            "risk_level": "中关注",
            "risk_flags": "开庭公告(4)、被执行人(1)",
            "bid_total": 8,
            "shared_buyers": "示例轨道交通建设集团",
        },
        {
            "name": "示例工业视觉研究院有限公司",
            "relation": "一层对外投资",
            "ratio": "51%",
            "status": "存续",
            "risk_score": "92",
            "risk_level": "正常参考",
            "risk_flags": "暂无红线暴露",
            "bid_total": 5,
            "shared_buyers": "示例轨道交通建设集团",
        },
    ] if deep_probe else []
    group_bidding_synergy = [
        {
            "buyer": "示例轨道交通建设集团",
            "group_members": "示例智能华东制造有限公司、示例工业视觉研究院有限公司",
            "member_count": 2,
            "note": "两家关联子企业均参与同一甲方招投标活动，同一控制下投标需核验回避规定",
        }
    ] if deep_probe else []
    return {
        "dry_run": True,
        "deep_probe_enabled": bool(deep_probe),
        "summary_kpis": summary_kpis,
        "cycle_clues": [
            {
                "entity": "示例核心员工持股平台（有限合伙）",
                "pattern": "交叉任职 / 双向股权交集提示",
                "detail": f"{root_name} 上层股东与下层投资网络出现同一关联实体交叉持股线索，建议核查资本虚增或表决权归集",
                "severity": "中关注",
            }
        ],
        "shell_and_anomaly_clues": [
            {
                "entity": "示例旧件贸易有限公司",
                "relation": "直接对外投资（30%）",
                "status": "注销",
                "clue_type": "非存续被投主体",
                "detail": "投资存量内存在已注销子公司，计算实质业务盘子时须剔除该主体",
                "severity": "提示",
            },
            {
                "entity": "示例控股股东",
                "relation": "直接股东",
                "status": "存续",
                "clue_type": "股东实缴资本待核验",
                "detail": "认缴出资与实缴出资存在显著差异，建议核对最新年报实缴记录",
                "severity": "提示",
            },
        ],
        "region_footprint": [
            {"region": "江苏省苏州市", "count": 2, "note": "制造与精密装配研发节点"},
            {"region": "浙江省杭州市", "count": 1, "note": "视觉研究院节点"},
            {"region": "广东省东莞市", "count": 1, "note": "已注销贸易历史节点"},
        ],
        "contagion_matrix": contagion_matrix,
        "group_bidding_synergy": group_bidding_synergy,
        "probe_errors": [],
        "methodology": (
            "展示循环交叉持股/空壳非存续筛查，以及集团关联风险传导与同标协同核查。"
            if deep_probe
            else "展示循环交叉持股与空壳非存续筛查。"
        ),
    }


def build_equity_forensics(
    pen: Mapping[str, Any],
    core: Mapping[str, Any],
    *,
    probe_result: Optional[Mapping[str, Any]] = None,
    deep_probe: bool = True,
    dry_run: bool = False,
) -> Dict[str, Any]:
    root_name = _s((pen.get("root") or {}).get("name"), "目标企业")
    if dry_run:
        return _build_dry_run_equity_forensics(root_name, deep_probe=deep_probe)

    up_paths = [p for p in (pen.get("upward_paths") or []) if isinstance(p, Mapping)]
    dn_paths = [p for p in (pen.get("downward_paths") or []) if isinstance(p, Mapping)]
    up_names = {str(p.get("entity") or "") for p in up_paths if p.get("entity")}
    dn_names = {str(p.get("entity") or "") for p in dn_paths if p.get("entity")}

    # L3 Check 1: Cross-holding cycle detection (entity in both upward holders & downward investments, or path repeats)
    cycle_clues: List[Dict[str, str]] = []
    for ent in sorted((up_names & dn_names) - {"", "-", root_name}):
        cycle_clues.append({
            "entity": ent,
            "pattern": "上下游双向交叉持股",
            "detail": f"「{ent}」同时出现在向上股东链与向下对外投资链中，构成交叉持股环路线索",
            "severity": "高关注",
        })
    for p in up_paths + dn_paths:
        path_txt = str(p.get("path") or "")
        nodes = [x.strip() for x in re.split(r"→|←", path_txt) if x.strip()]
        if len(nodes) != len(set(nodes)):
            cycle_clues.append({
                "entity": _s(p.get("entity")),
                "pattern": "穿透路径重复回环",
                "detail": f"链路存在重复节点回环：{path_txt}",
                "severity": "中关注",
            })

    # L3 Check 2: Shell holders / non-active or zero-paid subsidiaries
    shell_clues: List[Dict[str, str]] = []
    abn_sub_count = 0
    for inv in (core.get("investments") or []):
        if not isinstance(inv, Mapping):
            continue
        iname = _s(inv.get("被投资企业"))
        istatus = _s(inv.get("经营状态"))
        iratio = _s(inv.get("投资比例"))
        if any(k in istatus for k in ("注销", "吊销", "撤销", "停业", "清算", "异常")):
            abn_sub_count += 1
            shell_clues.append({
                "entity": iname,
                "relation": f"对外投资（{iratio}）",
                "status": istatus,
                "clue_type": "非存续或异常被投企业",
                "detail": f"被投资企业状态为「{istatus}」，在评估集团有效资产与营收承载力时建议剔除",
                "severity": "中关注" if "吊销" in istatus or "异常" in istatus else "提示",
            })

    zero_paid_holders = 0
    for h in (core.get("holders") or []):
        if not isinstance(h, Mapping):
            continue
        cap_txt = _s(h.get("认缴/实缴"))
        if re.search(r"实缴[：:\s]*(?:0(?:\.0+)?)\s*[万元亿]*(?=$|[^0-9.])", cap_txt):
            zero_paid_holders += 1
            shell_clues.append({
                "entity": _s(h.get("股东名称")),
                "relation": f"股东（持股 {h.get('持股比例', '-')}）",
                "status": "实缴为 0",
                "clue_type": "股东认缴未实缴",
                "detail": f"股东出资记录显示「{cap_txt}」，建议结合企业年报核验实际到资进度",
                "severity": "提示",
            })

    # Multi-company controlled or invested same-address clusters among investments
    addr_groups: Dict[str, List[str]] = {}
    reg_counter: Dict[str, int] = {}
    for inv in (core.get("investments") or []):
        if not isinstance(inv, Mapping):
            continue
        reg = _s(inv.get("所属地区"))
        if reg and reg != "-":
            reg_counter[reg] = reg_counter.get(reg, 0) + 1
    region_footprint = [
        {"region": k, "count": v, "note": "集团下属/参股区域布局"}
        for k, v in sorted(reg_counter.items(), key=lambda x: (-x[1], x[0]))[:12]
    ]

    # L4 Contagion Matrix & Group Bidding Synergy
    probe_result = (probe_result or {}) if deep_probe else {}
    affiliates = list(probe_result.get("affiliates") or []) if deep_probe else []
    probe_errors = list(probe_result.get("errors") or []) if deep_probe else []
    buyer_to_members: Dict[str, List[str]] = {}
    contagion_alerts = 0
    for aff in affiliates:
        if aff.get("has_risk"):
            contagion_alerts += 1
        for b in (aff.get("bid_buyers") or []):
            buyer_to_members.setdefault(b, []).append(str(aff.get("name")))

    group_bidding_synergy: List[Dict[str, Any]] = []
    if deep_probe:
        for buyer, mems in sorted(buyer_to_members.items(), key=lambda x: -len(x[1])):
            uniq = list(dict.fromkeys(mems))
            if len(uniq) >= 2:
                group_bidding_synergy.append({
                    "buyer": buyer,
                    "group_members": "、".join(uniq),
                    "member_count": len(uniq),
                    "note": "同集团下属/关联主体在相同采购方标讯记录中均有出现，实务投标应核查利益冲突与关联方回避要求",
                })

    contagion_matrix = [
        {
            "name": a.get("name", "-"),
            "relation": a.get("relation", "-"),
            "ratio": a.get("ratio", "-"),
            "status": a.get("status", "-"),
            "risk_score": a.get("risk_score", "-"),
            "risk_level": a.get("risk_level", "-"),
            "risk_flags": a.get("risk_flags", "-"),
            "current_risk_flags": a.get("current_risk_flags", "-"),
            "historical_risk_flags": a.get("historical_risk_flags", "-"),
            "bid_total": a.get("bid_total", 0),
            "bid_fetched": a.get("bid_fetched", 0),
            "bid_source_window": a.get("bid_source_window"),
            "shared_buyers": "、".join(a.get("bid_buyers") or []) or "-",
        }
        for a in affiliates
    ] if deep_probe else []

    summary_kpis: Dict[str, Any] = {
        "cycle_count": len(cycle_clues),
        "abnormal_or_revoked_subs": abn_sub_count,
        "zero_paid_holders": zero_paid_holders,
    }
    if deep_probe:
        summary_kpis.update({
            "probed_affiliates": len(contagion_matrix),
            "contagion_alerts": contagion_alerts,
            "shared_bid_buyers": len(group_bidding_synergy),
        })

    return {
        "dry_run": False,
        "deep_probe_enabled": bool(deep_probe),
        "summary_kpis": summary_kpis,
        "cycle_clues": cycle_clues,
        "shell_and_anomaly_clues": shell_clues[:25],
        "region_footprint": region_footprint,
        "contagion_matrix": contagion_matrix,
        "group_bidding_synergy": group_bidding_synergy,
        "probe_errors": probe_errors,
        "methodology": (
            "结合循环持股/空壳非存续筛查、司法记录与招采维度对核心子公司/法人股东穿透核查；仅展示客观工商、涉诉与标讯事实。"
            if deep_probe
            else "结合循环持股、空壳非存续及股东实缴出资情况进行股权结构筛查；仅展示客观工商登记事实。"
        ),
    }
