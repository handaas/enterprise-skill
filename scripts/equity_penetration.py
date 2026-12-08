#!/usr/bin/env python3
"""Multi-level equity penetration model for enterprise-skill (no forbidden ratio multiplication)."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Mapping, Optional, Set, Tuple


def source_ratio_percent(value: Any) -> Optional[Decimal]:
    """Return percentage as Decimal without rounding; None when unavailable."""
    if isinstance(value, dict):
        value = value.get("value", value.get("ratio", value.get("percent")))
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text or text in {"-", "—"}:
        return None
    had_percent = "%" in text
    if had_percent:
        text = text.replace("%", "").strip()
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    if not had_percent and number != 0 and abs(number) <= 1:
        number *= 100
    return number


def format_source_ratio(value: Any) -> str:
    """Preserve upstream ratio verbatim or exact significant digits without rounding/multiplication."""
    if isinstance(value, dict):
        value = value.get("value", value.get("ratio", value.get("percent")))
    if value is None or isinstance(value, bool):
        return "-"
    text = str(value).strip()
    if not text or text in {"-", "—"}:
        return "-"
    if "%" in text:
        return text
    number = source_ratio_percent(value)
    if number is None:
        return "-"
    if number == 0:
        return "0%"
    normalized = format(number.normalize(), "f")
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    return f"{normalized}%"


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        for k in ("value", "name", "origin", "text"):
            if value.get(k) not in (None, ""):
                return str(value[k]).strip()
        return ""
    return " ".join(str(value).split()).strip()


def _fmt_cap(val: Any) -> str:
    if isinstance(val, dict):
        raw = val.get("amount") if val.get("amount") is not None else val.get("value")
        coin = _text(val.get("coinType"))
        if raw in (None, "", 0):
            return "-"
        try:
            num = float(raw)
            if num >= 1e8:
                return f"{coin} {num / 1e8:,.4f} 亿元".strip()
            if num >= 1e4:
                return f"{coin} {num / 1e4:,.2f} 万元".strip()
            return f"{coin} {num:,.0f} 元".strip()
        except (TypeError, ValueError):
            return f"{coin} {raw}".strip() or "-"
    return _text(val) or "-"


def _is_company_entity(name: str, entity_type: str) -> bool:
    et = (entity_type or "").lower()
    if any(k in et for k in ("人", "person", "natural", "individual", "自然人")):
        return False
    if any(k in et for k in ("企业", "公司", "机构", "company", "org", "corp")):
        return True
    return any(s in (name or "") for s in ("公司", "集团", "有限", "合伙", "中心", "院", "厂", "银行", "基金", "投资"))


def _parse_four_level_holders(items: Any, level: int, max_depth: int, seen: Set[str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(items, list) or level > max_depth:
        return out
    for idx, row in enumerate(items):
        if not isinstance(row, Mapping):
            continue
        name = _text(row.get("name") or row.get("holderName")) or "-"
        if name == "-" or "其他" in name:
            continue
        etype = _text(row.get("entityType") or row.get("type") or row.get("holderType")) or (
            "企业/机构" if _is_company_entity(name, "") else "自然人/其他"
        )
        ratio_raw = row.get("ratio") if row.get("ratio") is not None else row.get("shareHoldingRatio")
        if ratio_raw is None:
            ratio_raw = row.get("percent")
        ratio_disp = format_source_ratio(ratio_raw)
        ratio_num = source_ratio_percent(ratio_raw)
        children: List[Dict[str, Any]] = []
        if level < max_depth and name not in seen:
            next_seen = set(seen) | {name}
            nested = row.get("calHolderList") or row.get("calStockHolderList") or row.get("children") or []
            children = _parse_four_level_holders(nested, level + 1, max_depth, next_seen)
        out.append({
            "id": str(row.get("nameId") or row.get("humanId") or f"up-L{level}-{idx}-{name[:12]}"),
            "name": name,
            "entity_type": etype,
            "level": level,
            "direct_ratio_display": ratio_disp,
            "direct_ratio_num": float(ratio_num) if ratio_num is not None else None,
            "capital": _fmt_cap(row.get("subscriptionDetail") or row.get("shareHolding") or row.get("payAmount")),
            "status": _text(row.get("operStatus")) or "-",
            "region": _text(row.get("address")) or "-",
            "children": children,
        })
    return out


def _parse_four_level_invests(items: Any, level: int, max_depth: int, seen: Set[str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(items, list) or level > max_depth:
        return out
    for idx, row in enumerate(items):
        if not isinstance(row, Mapping):
            continue
        name = _text(row.get("name")) or "-"
        if name == "-":
            continue
        etype = _text(row.get("entityType")) or "企业"
        ratio_raw = row.get("ratio")
        ratio_disp = format_source_ratio(ratio_raw)
        ratio_num = source_ratio_percent(ratio_raw)
        children: List[Dict[str, Any]] = []
        if level < max_depth and name not in seen:
            next_seen = set(seen) | {name}
            nested = row.get("calInvestList") or row.get("children") or []
            children = _parse_four_level_invests(nested, level + 1, max_depth, next_seen)
        out.append({
            "id": str(row.get("nameId") or f"dn-L{level}-{idx}-{name[:12]}"),
            "name": name,
            "entity_type": etype,
            "level": level,
            "direct_ratio_display": ratio_disp,
            "direct_ratio_num": float(ratio_num) if ratio_num is not None else None,
            "capital": _fmt_cap(row.get("regCapital") or row.get("subscriptionAmount")),
            "status": _text(row.get("operStatus")) or "-",
            "region": _text(row.get("address") or row.get("addressValue")) or "-",
            "found_time": _text(row.get("foundTime")) or "-",
            "children": children,
        })
    return out


def _extract_holders_from_raw(holder_payload: Any) -> List[Dict[str, Any]]:
    if not isinstance(holder_payload, Mapping) or holder_payload.get("_error") or holder_payload.get("error"):
        return []
    rows = holder_payload.get("holderList")
    if not isinstance(rows, list) or not rows:
        rows = holder_payload.get("stockHolderList")
    if not isinstance(rows, list):
        return []
    out: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows):
        if not isinstance(row, Mapping):
            continue
        name = _text(row.get("name")) or "-"
        if name == "-" or "其他" in name:
            continue
        etype = _text(row.get("holderType") or row.get("entityType")) or (
            "企业/机构" if _is_company_entity(name, "") else "自然人/其他"
        )
        ratio_raw = row.get("ratio") if row.get("ratio") is not None else row.get("shareHoldingRatio")
        ratio_disp = format_source_ratio(ratio_raw)
        ratio_num = source_ratio_percent(ratio_raw)
        sub = row.get("subscriptionDetail")
        cap = "-"
        if isinstance(sub, list) and sub and isinstance(sub[0], Mapping):
            cap = _fmt_cap(sub[0].get("amount") or sub[0].get("amomon"))
        elif isinstance(sub, Mapping):
            cap = _fmt_cap(sub)
        elif row.get("shareHolding") not in (None, ""):
            cap = _fmt_cap(row.get("shareHolding"))
        out.append({
            "id": str(row.get("nameId") or row.get("humanId") or f"rec-up-{idx}-{name[:10]}"),
            "name": name,
            "entity_type": etype,
            "level": 1,
            "direct_ratio_display": ratio_disp,
            "direct_ratio_num": float(ratio_num) if ratio_num is not None else None,
            "capital": cap,
            "status": "-",
            "region": "-",
            "children": [],
        })
    return out


def _extract_invests_from_raw(invest_payload: Any) -> List[Dict[str, Any]]:
    if not isinstance(invest_payload, Mapping) or invest_payload.get("_error") or invest_payload.get("error"):
        return []
    rows = invest_payload.get("resultList") or invest_payload.get("list") or []
    if not isinstance(rows, list):
        return []
    out: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows):
        if not isinstance(row, Mapping):
            continue
        name = _text(row.get("name")) or "-"
        if name == "-":
            continue
        ratio_raw = row.get("ratio")
        ratio_disp = format_source_ratio(ratio_raw)
        ratio_num = source_ratio_percent(ratio_raw)
        out.append({
            "id": str(row.get("nameId") or row.get("scCode") or f"rec-dn-{idx}-{name[:10]}"),
            "name": name,
            "entity_type": "企业",
            "level": 1,
            "direct_ratio_display": ratio_disp,
            "direct_ratio_num": float(ratio_num) if ratio_num is not None else None,
            "capital": _fmt_cap(row.get("regCapital")),
            "status": _text(row.get("operStatus")) or "-",
            "region": _text(row.get("addressValue") or row.get("regAddr")) or "-",
            "found_time": _text(row.get("foundTime")) or "-",
            "children": [],
        })
    return out


def collect_recursive_trees(
    root_name: str,
    l1_holders_raw: Any,
    l1_invests_raw: Any,
    fetch_fn: Callable[[str, str], Any],
    *,
    depth: int = 2,
    min_ratio: float = 10.0,
    max_calls: int = 12,
) -> Dict[str, Any]:
    """Bounded multi-hop traversal with cycle protection when four-level graph API is unavailable."""
    depth = max(1, min(3, int(depth)))
    calls_used = 0
    budget_exhausted = False
    cycles_avoided: List[str] = []

    def expand_up(nodes: List[Dict[str, Any]], cur_level: int, seen: Set[str]) -> None:
        nonlocal calls_used, budget_exhausted
        if cur_level >= depth:
            return
        # Prioritize higher-shareholding corporate entities
        ordered = sorted(nodes, key=lambda n: n.get("direct_ratio_num") or -1.0, reverse=True)
        for node in ordered:
            if not _is_company_entity(node["name"], node["entity_type"]):
                continue
            r = node.get("direct_ratio_num")
            if r is not None and r < min_ratio:
                continue
            if node["name"] in seen:
                cycles_avoided.append(node["name"])
                continue
            if calls_used >= max_calls:
                budget_exhausted = True
                return
            calls_used += 1
            raw = fetch_fn("holder", node["name"])
            sub = _extract_holders_from_raw(raw)
            child_nodes = []
            for s in sub[:12]:
                if s["name"] in seen:
                    cycles_avoided.append(s["name"])
                    continue
                s["level"] = cur_level + 1
                child_nodes.append(s)
            node["children"] = child_nodes
            expand_up(child_nodes, cur_level + 1, seen | {node["name"]})

    def expand_down(nodes: List[Dict[str, Any]], cur_level: int, seen: Set[str]) -> None:
        nonlocal calls_used, budget_exhausted
        if cur_level >= depth:
            return
        ordered = sorted(nodes, key=lambda n: n.get("direct_ratio_num") or -1.0, reverse=True)
        for node in ordered:
            r = node.get("direct_ratio_num")
            if r is not None and r < min_ratio:
                continue
            if node["name"] in seen:
                cycles_avoided.append(node["name"])
                continue
            if calls_used >= max_calls:
                budget_exhausted = True
                return
            calls_used += 1
            raw = fetch_fn("invest", node["name"])
            sub = _extract_invests_from_raw(raw)
            child_nodes = []
            for s in sub[:12]:
                if s["name"] in seen:
                    cycles_avoided.append(s["name"])
                    continue
                s["level"] = cur_level + 1
                child_nodes.append(s)
            node["children"] = child_nodes
            expand_down(child_nodes, cur_level + 1, seen | {node["name"]})

    up_nodes = _extract_holders_from_raw(l1_holders_raw)[:15]
    down_nodes = _extract_invests_from_raw(l1_invests_raw)[:15]
    root_seen = {root_name}
    if depth > 1:
        expand_up(up_nodes, 1, root_seen)
        expand_down(down_nodes, 1, root_seen)

    return {
        "upward_tree": up_nodes,
        "downward_tree": down_nodes,
        "calls_used": calls_used,
        "budget_exhausted": budget_exhausted,
        "cycles_avoided": sorted(set(cycles_avoided)),
    }


def flatten_tree_paths(nodes: List[Dict[str, Any]], root_name: str, direction: str) -> List[Dict[str, Any]]:
    """Flatten multi-level tree into traceable paths preserving verbatim direct ratios."""
    rows: List[Dict[str, Any]] = []

    def walk(node: Dict[str, Any], trail: List[str]) -> None:
        ratio = node.get("direct_ratio_display") or "-"
        seg = f"{node['name']}({ratio})"
        if direction == "up":
            new_trail = [seg] + trail
            path_str = " → ".join(new_trail)
        else:
            new_trail = trail + [seg]
            path_str = " → ".join(new_trail)
        rows.append({
            "level": node.get("level", 1),
            "path": path_str,
            "entity": node["name"],
            "entity_type": node.get("entity_type") or "-",
            "direct_ratio_display": ratio,
            "capital": node.get("capital") or "-",
            "status": node.get("status") or "-",
            "region": node.get("region") or "-",
            "found_time": node.get("found_time") or "-",
        })
        for child in node.get("children") or []:
            walk(child, new_trail)

    for n in nodes:
        walk(n, [root_name])
    return rows


_ENTITY_TYPE_CN = {
    "human": "自然人",
    "person": "自然人",
    "natural": "自然人",
    "individual": "自然人",
    "enterprise": "企业",
    "company": "企业",
    "org": "机构",
}


def _format_entity_type_cn(raw: Any) -> str:
    txt = _text(raw)
    if not txt:
        return "-"
    return _ENTITY_TYPE_CN.get(txt.lower(), txt)


def _format_controller_path(path: Any, root_name: str = "") -> str:
    """Format an official actual_controller path entry (str or list of hop dicts) into a readable chain."""
    if isinstance(path, str):
        return path.strip()
    if isinstance(path, Mapping):
        nm = _text(path.get("name") or path.get("path"))
        pct = format_source_ratio(path.get("percent"))
        return f"{nm}（{pct}）" if nm and pct not in ("-", "0%") else (nm or "-")
    if isinstance(path, (list, tuple)):
        hops = [h for h in path if isinstance(h, Mapping)]
        if not hops:
            parts = [_text(x) for x in path if _text(x)]
            return " → ".join(parts) if parts else "-"
        if all(h.get("level") is not None for h in hops):
            hops = sorted(hops, key=lambda h: int(h.get("level") or 0), reverse=True)
        segs: List[str] = []
        last_name = ""
        for h in hops:
            nm = _text(h.get("name") or h.get("entityName"))
            if not nm:
                continue
            pct = format_source_ratio(h.get("percent"))
            segs.append(f"{nm}（{pct}）" if pct not in ("-", "0%") else nm)
            last_name = nm
        if root_name and root_name != "-" and last_name != root_name:
            segs.append(root_name)
        return " → ".join(segs) if segs else "-"
    return _text(path) or "-"


def _extract_actual_controller(raw: Any, *, root_name: str = "") -> Dict[str, Any]:
    if not isinstance(raw, Mapping) or not raw or raw.get("_error") or raw.get("error"):
        return {
            "status": "unavailable",
            "name": "-",
            "entity_type": "-",
            "direct_percent": "-",
            "total_percent": "-",
            "path_count": 0,
            "paths": [],
            "note": "未连接新版实际控制人接口或未返回实控人结果；本报告仅展示多级直接持股链路，不逐层相乘倒算实际控制比例。",
        }
    rec = raw.get("data") if isinstance(raw.get("data"), Mapping) else raw
    name = _text(rec.get("name")) or "-"
    if name == "-":
        return {
            "status": "empty",
            "name": "-",
            "entity_type": "-",
            "direct_percent": "-",
            "total_percent": "-",
            "path_count": 0,
            "paths": [],
            "note": "接口未披露明确实际控制人，可能为无实控人或分散股权结构。",
        }
    formatted_paths = [
        fp for fp in (_format_controller_path(p, root_name=root_name) for p in (rec.get("paths") or []))
        if fp and fp != "-"
    ]
    direct_pct = format_source_ratio(rec.get("percent"))
    raw_total = rec.get("percentTotal")
    levels = rec.get("level") if isinstance(rec.get("level"), list) else ([rec.get("level")] if rec.get("level") is not None else [])
    is_indirect_only = bool(
        (any(isinstance(lv, (int, float)) and lv > 1 for lv in levels) or any(" → " in p for p in formatted_paths))
        and direct_pct in ("0%", "0.0%", "-")
    )
    if is_indirect_only and raw_total in (0, 0.0, "0", "0%", "0.0", "0.0%", None, ""):
        total_pct = "-"
    else:
        total_pct = format_source_ratio(raw_total)
    return {
        "status": "available",
        "name": name,
        "entity_id": _text(rec.get("entityId")) or "-",
        "entity_type": _format_entity_type_cn(rec.get("entityType")),
        "direct_percent": direct_pct,
        "total_percent": total_pct,
        "path_count": rec.get("pathCount") or len(formatted_paths),
        "paths": formatted_paths,
        "note": "直接采用实际控制人登记接口返回的控制比例与链路，未作手工加总或乘积推算。",
    }


def _executive_cross_links(core: Mapping[str, Any]) -> List[Dict[str, Any]]:
    persons = core.get("key_persons") or []
    holders = {str(h.get("股东名称") or "") for h in (core.get("holders") or []) if isinstance(h, Mapping)}
    out: List[Dict[str, Any]] = []
    for p in persons:
        if not isinstance(p, Mapping):
            continue
        name = str(p.get("姓名") or "-")
        if name == "-":
            continue
        cur_n = str(p.get("现任职企业数") or "-")
        hist_n = str(p.get("曾任职企业数") or "-")
        out.append({
            "姓名": name,
            "职位": str(p.get("职位") or "-"),
            "持股比例": str(p.get("持股比例") or "-"),
            "是否直接股东": "是" if name in holders else "否/未在股东名录",
            "现任职企业数": cur_n,
            "曾任职企业数": hist_n,
        })
    return out


def build_equity_penetration(
    subject: Mapping[str, Any],
    core: Mapping[str, Any],
    *,
    four_level_graph: Any = None,
    actual_controller: Any = None,
    recursive_result: Optional[Mapping[str, Any]] = None,
    holder_raw: Any = None,
    invest_raw: Any = None,
    depth: int = 2,
    min_ratio: float = 10.0,
    max_calls: int = 12,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Build structured multi-level equity penetration payload."""
    root_name = str(subject.get("enterprise") or subject.get("match_raw") or "目标企业")
    base_kv = {str(r.get("字段")): str(r.get("内容")) for r in (core.get("enterprise_base") or []) if isinstance(r, Mapping)}
    root_meta = {
        "name": root_name,
        "credit_code": base_kv.get("统一社会信用代码", "-"),
        "legal_rep": base_kv.get("法定代表人", "-"),
        "reg_capital": base_kv.get("注册资本", "-"),
        "oper_status": base_kv.get("经营状态", "-"),
        "found_time": base_kv.get("成立时间", "-"),
    }

    up_tree: List[Dict[str, Any]] = []
    down_tree: List[Dict[str, Any]] = []
    source_mode = "single_hop"
    over_len_flags: List[str] = []
    budget_info: Dict[str, Any] = {"configured_depth": depth, "min_ratio_pct": min_ratio, "penetration_calls": 0, "max_calls": max_calls}

    if isinstance(four_level_graph, Mapping) and not four_level_graph.get("_error") and not four_level_graph.get("error"):
        g = four_level_graph.get("data") if isinstance(four_level_graph.get("data"), Mapping) else four_level_graph
        h_list = g.get("calHolderList") or g.get("calStockHolderList") or []
        i_list = g.get("calInvestList") or []
        if h_list or i_list:
            up_tree = _parse_four_level_holders(h_list, 1, max(depth, 4), {root_name})
            down_tree = _parse_four_level_invests(i_list, 1, max(depth, 4), {root_name})
            source_mode = "four_level_graph_api"
            if g.get("isHolderOverLength"):
                over_len_flags.append("向上股东图谱超长截断（上游标记）")
            if g.get("isInvestOverLength"):
                over_len_flags.append("对外投资图谱超长截断（上游标记）")

    if not up_tree and not down_tree and recursive_result:
        up_tree = list(recursive_result.get("upward_tree") or [])
        down_tree = list(recursive_result.get("downward_tree") or [])
        source_mode = "recursive_multi_hop" if depth > 1 else "single_hop"
        budget_info["penetration_calls"] = recursive_result.get("calls_used", 0)
        budget_info["budget_exhausted"] = bool(recursive_result.get("budget_exhausted"))
        budget_info["cycles_avoided"] = list(recursive_result.get("cycles_avoided") or [])

    if not up_tree and not down_tree and not dry_run:
        # Fallback from normalized core tables or L1 raw payloads
        up_tree = _extract_holders_from_raw(holder_raw)
        down_tree = _extract_invests_from_raw(invest_raw)
        if not up_tree:
            for idx, h in enumerate(core.get("holders") or []):
                if not isinstance(h, Mapping):
                    continue
                name = str(h.get("股东名称") or "-")
                if name == "-" or "其他" in name:
                    continue
                r_disp = format_source_ratio(h.get("持股比例"))
                r_num = source_ratio_percent(h.get("持股比例"))
                up_tree.append({
                    "id": f"tbl-up-{idx}",
                    "name": name,
                    "entity_type": str(h.get("股东类型") or "股东"),
                    "level": 1,
                    "direct_ratio_display": r_disp,
                    "direct_ratio_num": float(r_num) if r_num is not None else None,
                    "capital": str(h.get("认缴/实缴") or "-"),
                    "status": "-",
                    "region": "-",
                    "children": [],
                })
        if not down_tree:
            for idx, inv in enumerate(core.get("investments") or []):
                if not isinstance(inv, Mapping):
                    continue
                name = str(inv.get("被投资企业") or "-")
                if name == "-":
                    continue
                r_disp = format_source_ratio(inv.get("投资比例"))
                r_num = source_ratio_percent(inv.get("投资比例"))
                down_tree.append({
                    "id": f"tbl-dn-{idx}",
                    "name": name,
                    "entity_type": "企业",
                    "level": 1,
                    "direct_ratio_display": r_disp,
                    "direct_ratio_num": float(r_num) if r_num is not None else None,
                    "capital": str(inv.get("注册资本") or "-"),
                    "status": str(inv.get("经营状态") or "-"),
                    "region": str(inv.get("所属地区") or "-"),
                    "found_time": str(inv.get("成立日期") or "-"),
                    "children": [],
                })

    if dry_run and not up_tree and not down_tree:
        source_mode = "dry_run_sample"
        up_tree = [
            {
                "id": "demo-up-1",
                "name": "示例控股集团有限公司",
                "entity_type": "企业法人",
                "level": 1,
                "direct_ratio_display": "58.4000%",
                "direct_ratio_num": 58.4,
                "capital": "人民币 5,840.00 万元",
                "status": "存续",
                "region": "广东省深圳市",
                "children": [
                    {
                        "id": "demo-up-1-1",
                        "name": "示例产业投资合伙企业（有限合伙）",
                        "entity_type": "合伙企业",
                        "level": 2,
                        "direct_ratio_display": "72.50%",
                        "direct_ratio_num": 72.5,
                        "capital": "人民币 2.00 亿元",
                        "status": "存续",
                        "region": "广东省深圳市",
                        "children": [
                            {
                                "id": "demo-up-1-1-1",
                                "name": "张明远（示例自然人）",
                                "entity_type": "自然人",
                                "level": 3,
                                "direct_ratio_display": "85%",
                                "direct_ratio_num": 85.0,
                                "capital": "-",
                                "status": "-",
                                "region": "-",
                                "children": [],
                            }
                        ],
                    },
                    {
                        "id": "demo-up-1-2",
                        "name": "示例省属引导母基金有限公司",
                        "entity_type": "国有控股机构",
                        "level": 2,
                        "direct_ratio_display": "27.50%",
                        "direct_ratio_num": 27.5,
                        "capital": "人民币 10.00 亿元",
                        "status": "存续",
                        "region": "广东省广州市",
                        "children": [],
                    },
                ],
            },
            {
                "id": "demo-up-2",
                "name": "示例核心员工持股平台（有限合伙）",
                "entity_type": "合伙企业",
                "level": 1,
                "direct_ratio_display": "21.6000%",
                "direct_ratio_num": 21.6,
                "capital": "人民币 2,160.00 万元",
                "status": "存续",
                "region": "广东省深圳市",
                "children": [
                    {
                        "id": "demo-up-2-1",
                        "name": "张明远（示例自然人·GP）",
                        "entity_type": "自然人",
                        "level": 2,
                        "direct_ratio_display": "40%",
                        "direct_ratio_num": 40.0,
                        "capital": "-",
                        "status": "-",
                        "region": "-",
                        "children": [],
                    }
                ],
            },
            {
                "id": "demo-up-3",
                "name": "示例战略资本有限公司",
                "entity_type": "企业法人",
                "level": 1,
                "direct_ratio_display": "20.0000%",
                "direct_ratio_num": 20.0,
                "capital": "人民币 5.00 亿元",
                "status": "存续",
                "region": "上海市",
                "children": [],
            },
        ]
        down_tree = [
            {
                "id": "demo-dn-1",
                "name": "示例智能华东制造有限公司",
                "entity_type": "企业",
                "level": 1,
                "direct_ratio_display": "100%",
                "direct_ratio_num": 100.0,
                "capital": "人民币 5,000.00 万元",
                "status": "存续",
                "region": "江苏省苏州市",
                "found_time": "2021-05-12",
                "children": [
                    {
                        "id": "demo-dn-1-1",
                        "name": "示例精密装配苏州科技有限公司",
                        "entity_type": "企业",
                        "level": 2,
                        "direct_ratio_display": "65%",
                        "direct_ratio_num": 65.0,
                        "capital": "人民币 1,200.00 万元",
                        "status": "存续",
                        "region": "江苏省苏州市",
                        "found_time": "2023-03-18",
                        "children": [],
                    }
                ],
            },
            {
                "id": "demo-dn-2",
                "name": "示例工业视觉研究院有限公司",
                "entity_type": "企业",
                "level": 1,
                "direct_ratio_display": "51%",
                "direct_ratio_num": 51.0,
                "capital": "人民币 3,000.00 万元",
                "status": "存续",
                "region": "浙江省杭州市",
                "found_time": "2022-08-01",
                "children": [],
            },
            {
                "id": "demo-dn-3",
                "name": "示例旧件贸易有限公司（样例注销）",
                "entity_type": "企业",
                "level": 1,
                "direct_ratio_display": "30%",
                "direct_ratio_num": 30.0,
                "capital": "人民币 500.00 万元",
                "status": "注销",
                "region": "广东省东莞市",
                "found_time": "2018-11-20",
                "children": [],
            },
        ]

    up_paths = flatten_tree_paths(up_tree, root_name, "up")
    down_paths = flatten_tree_paths(down_tree, root_name, "down")
    ac = _extract_actual_controller(actual_controller, root_name=root_name)
    if dry_run and ac["status"] == "unavailable":
        ac = {
            "status": "dry_run_sample",
            "name": "张明远（示例实际控制人）",
            "entity_id": "demo-ctrl-01",
            "entity_type": "自然人",
            "direct_percent": "0%",
            "total_percent": "44.68%（样例返回值）",
            "path_count": 2,
            "paths": [
                "张明远 → 示例产业投资合伙企业 → 示例控股集团有限公司 → 目标公司",
                "张明远 → 示例核心员工持股平台 → 目标公司",
            ],
            "note": "样例演示实际控制人结构；真实查询时严格来自官方实际控制人接口原值，不逐层相乘推算。",
        }

    max_up_lvl = max((r["level"] for r in up_paths), default=0)
    max_dn_lvl = max((r["level"] for r in down_paths), default=0)

    return {
        "root": root_meta,
        "source_mode": source_mode,
        "actual_controller": ac,
        "upward_tree": up_tree,
        "downward_tree": down_tree,
        "upward_paths": up_paths,
        "downward_paths": down_paths,
        "executive_cross_links": _executive_cross_links(core),
        "summary_counts": {
            "upward_nodes": len(up_paths),
            "downward_nodes": len(down_paths),
            "max_up_depth": max_up_lvl,
            "max_down_depth": max_dn_lvl,
            "over_length_flags": over_len_flags,
        },
        "penetration_budget": budget_info,
        "ratio_discipline_note": "所有节点直接持股比例严格保留上游原值精度，不四舍五入；不逐层相乘、加总或倒算未披露的间接持股比例。",
    }
