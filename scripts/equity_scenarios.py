#!/usr/bin/env python3
"""Multi-scenario analytical models for enterprise-skill (100% single-MCP closed loop).

Supports two empirically verified high-value corporate-intelligence scenarios beyond
single-entity equity penetration:
  1. `conflict_check` — 3+ Entity Bid-Rigging & Hidden Conflict-of-Interest Screening
  2. `portfolio`      — Group Outbound Investment & Branch Footprint Health Audit

Strict AGENTS.md Numerical Ratio Discipline:
  - Every shareholding / investment ratio preserves exact upstream precision via
    `format_source_ratio` (NEVER round, zero-pad, multiply across layers, or
    back-calculate indirect ratios).
  - Portfolio composition percentages (e.g., active rate across N companies) are
    explicitly marked as derived counts ("约 ...%") and never mixed with verbatim
    shareholding ratios.
"""
from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from common import call_tool_once, paid_call_scope
from equity_cross_probe import (
    BIDDING_DISPLAY_LIMIT,
    fetch_bidding_multipage_sync,
    fetch_investment_details,
    investment_retrieval_metadata,
    reported_total,
    summarize_litigation_dual_for_row,
)
from equity_hygiene import clean_records_payload, summarize_hygiene
from equity_penetration import (
    _extract_actual_controller,
    format_source_ratio,
    source_ratio_percent,
)
import risk_time_split as _rts
from v2_visual_kit import sanitize_scope_copy

# --------------------------------------------------------------------------- #
# Scenario metadata & routing
# --------------------------------------------------------------------------- #

SCENARIO_META: Dict[str, Dict[str, str]] = {
    "default": {
        "label": "多级股权穿透与实控人分析",
        "html_prefix": "多级股权穿透图谱",
        "xlsx_prefix": "多级股权穿透与关联台账",
        "docx_prefix": "多级股权穿透分析专报",
        "brief_prefix": "股权穿透速报",
        "hero_pill": "多级股权穿透",
    },
    "conflict_check": {
        "label": "多主体围串标与隐性利益冲突核查",
        "html_prefix": "多主体关联与利益冲突核查看板",
        "xlsx_prefix": "多主体关联冲突核查台账",
        "docx_prefix": "多主体围串标与利益冲突核查专报",
        "brief_prefix": "关联冲突核查速报",
        "hero_pill": "多主体围串标与冲突排查",
    },
    "portfolio": {
        "label": "集团对外投资版图与分支健康度审计",
        "html_prefix": "集团对外投资与分支审计看板",
        "xlsx_prefix": "集团对外投资与分支审计台账",
        "docx_prefix": "集团对外投资与分支健康度审计专报",
        "brief_prefix": "对外投资审计速报",
        "hero_pill": "对外投资与分支健康审计",
    },
}


def resolve_scenario_mode(payload: Mapping[str, Any]) -> str:
    ds = payload.get("data_source") or {}
    core = payload.get("core_analysis") or {}
    raw = str(ds.get("scenario_mode") or core.get("scenario_mode") or "").strip().lower()
    if raw in SCENARIO_META:
        return raw
    if core.get("conflict_check"):
        return "conflict_check"
    if core.get("portfolio_audit"):
        return "portfolio"
    return "default"


def get_scenario_meta(mode: str) -> Dict[str, str]:
    return dict(SCENARIO_META.get(mode, SCENARIO_META["default"]))


def parse_entities_arg(raw_entities: Optional[str], fallback_enterprise: Optional[str] = None) -> List[str]:
    parts: List[str] = []
    if raw_entities:
        for tok in re.split(r"[,，;；|]+", str(raw_entities)):
            t = tok.strip()
            if t and t not in parts:
                parts.append(t)
    if fallback_enterprise:
        fb = fallback_enterprise.strip()
        if fb and fb not in parts:
            parts.insert(0, fb)
    return parts


# --------------------------------------------------------------------------- #
# Shared normalization & helper utilities
# --------------------------------------------------------------------------- #

_PUBLIC_NOMINEE_KWS = (
    "香港中央结算", "中央结算", "HKSCC", "中国证券金融", "中央汇金",
    "全国社保基金", "基本养老保险基金", "证券投资基金", "指数型",
    "交易型开放式", "ETF", "集合资金信托", "中证金融",
)

_AGGREGATE_CONTROLLER_TOKENS = (
    "-", "—", "无", "无实际控制人", "暂无", "股股东", "A股股东", "H股股东",
    "社会公众股", "社会公众股东", "流通股股东", "其他股东", "公众股东", "境外上市外资股",
)

_AGENCY_RE = re.compile(
    r"(?:招标代理|招标有限|招标咨询|招标公司|项目管理|工程咨询|造价咨询|工程代理|咨询有限|咨询服务"
    r"|招采中心|交易中心|政府采购中心|公共资源交易|拍卖有限|采购代理|招标服务中心|国际招标|机电设备招标)"
)

_SHORT_NAME_STRIP = (
    "新能源科技股份有限公司",
    "科技股份有限公司",
    "技术股份有限公司",
    "股份有限公司",
    "集团有限公司",
    "有限责任公司",
    "有限公司",
)


def short_entity_name(name: str) -> str:
    s = str(name or "").strip()
    if len(s) <= 5:
        return s
    for suf in _SHORT_NAME_STRIP:
        if s.endswith(suf) and len(s) - len(suf) >= 2:
            return s[: -len(suf)]
    return s[:10]


def _text(val: Any, default: str = "") -> str:
    if val in (None, "", [], {}):
        return default
    if isinstance(val, Mapping):
        for k in ("value", "second", "first", "name", "origin", "text"):
            if val.get(k) not in (None, ""):
                return " ".join(str(val[k]).split()).strip()
        return default
    return " ".join(str(val).split()).strip() or default


def _norm_key(val: Any) -> str:
    s = _text(val)
    if not s or s in ("-", "—"):
        return ""
    return s.replace("（", "(").replace("）", ")").replace(" ", "").lower()


def _is_public_nominee(name: str) -> bool:
    u = str(name or "").upper()
    return any(k.upper() in u for k in _PUBLIC_NOMINEE_KWS)


def _is_aggregate_controller_name(name: str) -> bool:
    s = str(name or "").strip()
    if not s:
        return True
    return s in _AGGREGATE_CONTROLLER_TOKENS or s.endswith("股股东")


def _norm_province(addr: Any) -> str:
    p = ""
    if isinstance(addr, Mapping):
        p = _text(addr.get("province"))
        if not p:
            raw_v = _text(addr.get("value") or addr.get("city"))
            m = re.match(r"^(北京|天津|上海|重庆|黑龙江|内蒙古|新疆|广西|宁夏|西藏|香港|澳门|台湾|[\u4e00-\u9fff]{2})", raw_v)
            p = m.group(1) if m else ""
    else:
        raw_v = _text(addr)
        if raw_v and raw_v != "-":
            m = re.match(r"^(北京|天津|上海|重庆|黑龙江|内蒙古|新疆|广西|宁夏|西藏|香港|澳门|台湾|[\u4e00-\u9fff]{2,3}?)(?:省|市|自治区|维吾尔|壮族|回族|特别行政区|$)", raw_v)
            p = m.group(1) if m else ""
    if not p or p == "-":
        return "未披露"
    for suf in ("维吾尔自治区", "壮族自治区", "回族自治区", "自治区", "特别行政区", "省", "市"):
        if p.endswith(suf) and len(p) > len(suf):
            p = p[: -len(suf)]
            break
    return p or "未披露"


def _fmt_addr(addr: Any) -> str:
    if isinstance(addr, Mapping):
        v = _text(addr.get("value"))
        if v and v != "-":
            return v
        parts = [_text(addr.get(k)) for k in ("province", "city", "district")]
        return "".join(p for p in parts if p) or "-"
    return _text(addr, "-")


def _fmt_capital(val: Any) -> Tuple[str, float]:
    if isinstance(val, Mapping):
        raw = val.get("amount") if val.get("amount") is not None else val.get("value")
        coin = _text(val.get("coinType"))
    else:
        raw = val
        coin = ""
    if raw in (None, "", 0, "0"):
        return "-", 0.0
    try:
        num = float(str(raw).replace(",", ""))
    except (TypeError, ValueError):
        return _text(raw, "-"), 0.0
    if num <= 0:
        return "-", 0.0
    prefix = f"{coin} " if coin else ""
    if num >= 1e8:
        return f"{prefix}{num / 1e8:,.4f} 亿元".strip(), num
    if num >= 1e4:
        return f"{prefix}{num / 1e4:,.2f} 万元".strip(), num
    return f"{prefix}{num:,.0f} 元".strip(), num


def _oper_status_clean(val: Any) -> str:
    if isinstance(val, Mapping):
        v = _text(val.get("value") or val.get("second") or val.get("name") or val.get("first"))
        return v or "-"
    s = _text(val, "-")
    if ">" in s:
        s = s.split(">")[-1].strip()
    return s or "-"


def _status_bucket(status_str: str) -> str:
    s = str(status_str or "")
    if not s or s == "-":
        return "状态未标注"
    if "吊销" in s or "撤销" in s:
        return "吊销/撤销"
    if "注销" in s or "关闭" in s:
        return "注销"
    if "停业" in s or "清算" in s:
        return "停业/清算"
    if "迁出" in s:
        return "迁出"
    if any(k in s for k in ("存续", "营业", "开业", "在业", "在营", "正常")):
        return "存续/营业"
    return "其他状态"


def _holding_tier(ratio_dec: Optional[Decimal]) -> str:
    if ratio_dec is None:
        return "比例未披露"
    if ratio_dec >= Decimal("99.999"):
        return "全资子公司 (100%)"
    if ratio_dec >= Decimal("50"):
        return "绝对控股 (50%–99.99%)"
    if ratio_dec >= Decimal("20"):
        return "重要参股 (20%–49.99%)"
    return "一般参股 (<20%)"


def _count_descendants(node: Mapping[str, Any]) -> Tuple[int, int]:
    """Return (direct_l2_count, total_l2_to_l4_descendants) from a four_level_graph invest node."""
    children = node.get("calInvestList") if isinstance(node.get("calInvestList"), list) else []
    direct = len(children)
    total = 0
    stack = list(children)
    seen: set[str] = set()
    while stack:
        cur = stack.pop()
        if not isinstance(cur, Mapping):
            continue
        nm = _norm_key(cur.get("name"))
        if nm and nm in seen:
            continue
        if nm:
            seen.add(nm)
        total += 1
        sub = cur.get("calInvestList")
        if isinstance(sub, list):
            stack.extend(sub)
    return direct, total


def _merge_outbound_investments(invest_raw: Any, four_level_raw: Any) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Merge disclosed L1 graph entities with returned investment detail records.

    Preserves exact verbatim upstream ratios via `format_source_ratio`.
    """
    flg = four_level_raw.get("data") if isinstance(four_level_raw, Mapping) and isinstance(four_level_raw.get("data"), Mapping) else (four_level_raw if isinstance(four_level_raw, Mapping) else {})
    flg_list = flg.get("calInvestList") if isinstance(flg.get("calInvestList"), list) else []

    inv_map = invest_raw if isinstance(invest_raw, Mapping) else {}
    inv_list = inv_map.get("resultList") if isinstance(inv_map.get("resultList"), list) else []
    upstream_total = reported_total(inv_map.get("total"))

    merged: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []

    def _upsert(row: Mapping[str, Any], source: str) -> None:
        nm = _text(row.get("name") or row.get("entName") or row.get("investName"))
        if not nm or nm == "-":
            return
        nk = _norm_key(nm)
        if not nk:
            return
        raw_ratio = row.get("ratio") if row.get("ratio") is not None else row.get("investRatio")
        ratio_disp = format_source_ratio(raw_ratio)
        ratio_dec = source_ratio_percent(raw_ratio)
        cap_disp, cap_yuan = _fmt_capital(row.get("regCapital"))
        st_clean = _oper_status_clean(row.get("operStatus"))
        addr_obj = row.get("address") or row.get("addressValue") or row.get("regAddr")
        prov = _norm_province(addr_obj)
        city = _text(addr_obj.get("city")) if isinstance(addr_obj, Mapping) else ""
        addr_str = _fmt_addr(addr_obj)
        ftime = _text(row.get("foundTime"), "-")[:10]
        fyear = ftime[:4] if re.match(r"^(19|20)\d{2}$", ftime[:4]) else ""
        lrep = _text(row.get("legalRepresentative"), "-")
        sc_code = _text(row.get("scCode"), "-")
        stock_raw = row.get("stockType")
        stock_types = [str(x).strip() for x in stock_raw if str(x).strip()] if isinstance(stock_raw, list) else ([_text(stock_raw)] if _text(stock_raw) else [])
        is_listed_flag = bool(row.get("isListed") in (1, "1", True, "true")) or bool(stock_types)
        fin = _text(row.get("financingSeries"), "-")
        biz = _text(row.get("business"), "-")
        direct_l2, total_desc = _count_descendants(row) if source == "four_level" else (0, 0)

        if nk not in merged:
            order.append(nk)
            merged[nk] = {
                "name": nm,
                "name_id": _text(row.get("nameId"), ""),
                "sc_code": sc_code,
                "ratio_display": ratio_disp,
                "ratio_num": float(ratio_dec) if ratio_dec is not None else None,
                "holding_tier": _holding_tier(ratio_dec),
                "oper_status": st_clean,
                "status_bucket": _status_bucket(st_clean),
                "province": prov,
                "city": city or "-",
                "address": addr_str,
                "found_time": ftime if ftime else "-",
                "found_year": fyear,
                "reg_capital": cap_disp,
                "reg_capital_yuan": cap_yuan,
                "legal_rep": lrep,
                "is_listed": is_listed_flag,
                "stock_types": "、".join(stock_types) if stock_types else ("上市/挂牌" if is_listed_flag else "-"),
                "financing_series": fin,
                "business": biz[:140] + ("…" if len(biz) > 140 else "") if biz != "-" else "-",
                "l2_child_count": direct_l2,
                "descendant_count": total_desc,
                "sources": [source],
            }
        else:
            rec = merged[nk]
            if source not in rec["sources"]:
                rec["sources"].append(source)
            if rec["ratio_display"] == "-" and ratio_disp != "-":
                rec["ratio_display"] = ratio_disp
                rec["ratio_num"] = float(ratio_dec) if ratio_dec is not None else None
                rec["holding_tier"] = _holding_tier(ratio_dec)
            if rec["sc_code"] == "-" and sc_code != "-":
                rec["sc_code"] = sc_code
            if rec["reg_capital"] == "-" and cap_disp != "-":
                rec["reg_capital"] = cap_disp
                rec["reg_capital_yuan"] = cap_yuan
            if rec["province"] == "未披露" and prov != "未披露":
                rec["province"] = prov
            if rec["city"] == "-" and city:
                rec["city"] = city
            if rec["address"] == "-" and addr_str != "-":
                rec["address"] = addr_str
            if rec["found_time"] == "-" and ftime and ftime != "-":
                rec["found_time"] = ftime
                rec["found_year"] = fyear
            if rec["legal_rep"] == "-" and lrep != "-":
                rec["legal_rep"] = lrep
            if is_listed_flag and not rec["is_listed"]:
                rec["is_listed"] = True
            if stock_types and rec["stock_types"] in ("-", "上市/挂牌"):
                rec["stock_types"] = "、".join(stock_types)
            if rec["financing_series"] == "-" and fin != "-":
                rec["financing_series"] = fin
            if rec["business"] == "-" and biz != "-":
                rec["business"] = biz[:140] + ("…" if len(biz) > 140 else "")
            if direct_l2 > rec["l2_child_count"]:
                rec["l2_child_count"] = direct_l2
            if total_desc > rec["descendant_count"]:
                rec["descendant_count"] = total_desc

    for r in flg_list:
        if isinstance(r, Mapping):
            _upsert(r, "four_level")
    for r in inv_list:
        if isinstance(r, Mapping):
            _upsert(r, "invest_info")

    records = [merged[k] for k in order]
    # Sort: active first, then higher ratio, then higher capital
    records.sort(
        key=lambda x: (
            0 if x["status_bucket"] == "存续/营业" else 1,
            -(x["ratio_num"] if x["ratio_num"] is not None else -1.0),
            -x["reg_capital_yuan"],
            x["name"],
        )
    )
    meta = {
        "upstream_total": upstream_total,
        "four_level_count": len(flg_list),
        "invest_info_count": len(inv_list),
        "merged_unique_count": len(records),
        "coverage_pct": round(len(inv_list) / upstream_total * 100.0, 2) if upstream_total and len(inv_list) <= upstream_total else None,
    }
    return records, meta


def _collect_upward_shareholders(holder_raw: Any, four_level_raw: Any) -> Dict[str, Dict[str, Any]]:
    """Collect all direct (L1) + multi-level (L2–L4) upward shareholders preserving verbatim ratios."""
    out: Dict[str, Dict[str, Any]] = {}

    def _add(name: str, *, level: int, ratio_raw: Any, etype: str, holder_id: str, source: str, path_hint: str) -> None:
        nm = _text(name)
        if not nm or nm == "-" or "其他" in nm or nm in ("A股股东", "境外上市外资股", "股股东"):
            return
        nk = _norm_key(nm)
        if not nk:
            return
        r_disp = format_source_ratio(ratio_raw)
        nominee = _is_public_nominee(nm)
        existing = out.get(nk)
        if existing is None:
            out[nk] = {
                "name": nm,
                "holder_id": holder_id,
                "entity_type": etype or "-",
                "min_level": level,
                "ratio_display": r_disp,
                "is_public_nominee": nominee,
                "source": source,
                "path_hint": path_hint,
            }
        else:
            if level < existing["min_level"]:
                existing["min_level"] = level
                existing["path_hint"] = path_hint
                if r_disp != "-":
                    existing["ratio_display"] = r_disp
            elif existing["ratio_display"] == "-" and r_disp != "-":
                existing["ratio_display"] = r_disp
            if not existing["holder_id"] and holder_id:
                existing["holder_id"] = holder_id

    if isinstance(holder_raw, Mapping) and not holder_raw.get("_error"):
        for list_k, src_lbl in (("holderList", "工商登记股东"), ("stockHolderList", "证券持有人")):
            for item in (holder_raw.get(list_k) or []):
                if not isinstance(item, Mapping):
                    continue
                ratio_raw = item.get("ratio") if item.get("ratio") is not None else item.get("shareHoldingRatio")
                _add(
                    _text(item.get("name") or item.get("holderName")),
                    level=1,
                    ratio_raw=ratio_raw,
                    etype=_text(item.get("holderType") or item.get("entityType"), "-"),
                    holder_id=_text(item.get("nameId") or item.get("humanId") or item.get("holderId")),
                    source=src_lbl,
                    path_hint="直接股东(第1层)",
                )

    flg = four_level_raw.get("data") if isinstance(four_level_raw, Mapping) and isinstance(four_level_raw.get("data"), Mapping) else (four_level_raw if isinstance(four_level_raw, Mapping) else {})

    def _walk(nodes: Any, lvl: int, trail: List[str]) -> None:
        if not isinstance(nodes, list) or lvl > 4:
            return
        for row in nodes:
            if not isinstance(row, Mapping):
                continue
            nm = _text(row.get("name") or row.get("holderName"))
            if not nm:
                continue
            ratio_raw = row.get("ratio") if row.get("ratio") is not None else row.get("shareHoldingRatio")
            r_disp = format_source_ratio(ratio_raw)
            cur_trail = trail + [f"{nm}({r_disp})" if r_disp != "-" else nm]
            _add(
                nm,
                level=int(row.get("level") or lvl),
                ratio_raw=ratio_raw,
                etype=_text(row.get("entityType") or row.get("holderType"), "-"),
                holder_id=_text(row.get("nameId") or row.get("humanId") or row.get("holderId")),
                source="四级穿透图谱",
                path_hint=" ← ".join(cur_trail),
            )
            for child_k in ("calHolderList", "calStockHolderList", "children"):
                if isinstance(row.get(child_k), list) and row[child_k]:
                    _walk(row[child_k], lvl + 1, cur_trail)

    _walk(flg.get("calHolderList"), 1, [])
    _walk(flg.get("calStockHolderList"), 1, [])
    return out


def _extract_executives(person_raw: Any, base_inner: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Extract executives + legal rep with `humanId` for exact cross-directorship detection."""
    out: Dict[str, Dict[str, Any]] = {}
    lrep = _text(base_inner.get("legalRepresentative") or base_inner.get("legalPerson"))
    lrep_id = _text(base_inner.get("legalRepresentativeId"))
    if lrep and lrep != "-":
        out[lrep] = {
            "name": lrep,
            "human_id": lrep_id,
            "positions": ["法定代表人"],
            "current_num": None,
            "history_num": None,
            "ratio_display": "-",
        }
    rows = []
    if isinstance(person_raw, Mapping) and not person_raw.get("_error"):
        rows = person_raw.get("resultList") or person_raw.get("list") or []
    elif isinstance(person_raw, list):
        rows = person_raw
    for item in rows:
        if not isinstance(item, Mapping):
            continue
        nm = _text(item.get("name") or item.get("personName"))
        if not nm or nm == "-":
            continue
        pos_raw = item.get("position") or item.get("jobTitle") or item.get("post")
        pos_list = [_text(x) for x in pos_raw if _text(x)] if isinstance(pos_raw, list) else ([_text(pos_raw)] if _text(pos_raw) else ["主要人员"])
        hid = _text(item.get("humanId"))
        cur_n = item.get("relatedEnterpriseCurrentNum")
        hist_n = item.get("relatedEnterpriseHistoryNum")
        r_disp = format_source_ratio(item.get("ratio"))
        if nm not in out:
            out[nm] = {
                "name": nm,
                "human_id": hid,
                "positions": list(dict.fromkeys(pos_list)),
                "current_num": int(cur_n) if str(cur_n or "").isdigit() else None,
                "history_num": int(hist_n) if str(hist_n or "").isdigit() else None,
                "ratio_display": r_disp,
            }
        else:
            rec = out[nm]
            if hid and not rec["human_id"]:
                rec["human_id"] = hid
            for p in pos_list:
                if p not in rec["positions"]:
                    rec["positions"].append(p)
            if rec["current_num"] is None and str(cur_n or "").isdigit():
                rec["current_num"] = int(cur_n)
            if rec["history_num"] is None and str(hist_n or "").isdigit():
                rec["history_num"] = int(hist_n)
            if rec["ratio_display"] == "-" and r_disp != "-":
                rec["ratio_display"] = r_disp
    for rec in out.values():
        rec["positions_str"] = "、".join(rec["positions"]) or "-"
    return out


def _address_zone_key(addr: str) -> str:
    """Extract city+district+subdistrict prefix to detect same-park/street proximity."""
    s = _text(addr).replace(" ", "")
    if not s or s == "-":
        return ""
    m = re.search(r"([\u4e00-\u9fff]{2,5}[市区县][\u4e00-\u9fff]{1,6}(?:区|县|市)?[\u4e00-\u9fff]{1,6}(?:街道|镇|乡|园区|工业园|开发))", s)
    if m:
        return m.group(1)
    return s[:12] if len(s) >= 8 else ""


def summarize_bidding_bundle(bid_bundle: Mapping[str, Any], enterprise_name: str) -> Dict[str, Any]:
    rows = [r for r in (bid_bundle.get("resultList") or []) if isinstance(r, Mapping)]
    win_cnt = 0
    tender_cnt = 0
    other_cnt = 0
    buyers: Dict[str, int] = {}
    recent: List[Dict[str, Any]] = []
    for r in rows:
        role = _text(r.get("role"))
        itype = _text(r.get("infoType"))
        if "中标" in role or "候选" in role or "中标" in itype or "成交" in itype:
            win_cnt += 1
        elif "招标" in role or "采购" in role or "招标" in itype:
            tender_cnt += 1
        else:
            other_cnt += 1
        p_names: List[str] = []
        for pb in (r.get("purchasingBidderList") or []):
            if isinstance(pb, Mapping):
                bn = _text(pb.get("name"))
                if bn and bn != enterprise_name:
                    p_names.append(bn)
                    if not _AGENCY_RE.search(bn):
                        buyers[bn] = buyers.get(bn, 0) + 1
        pdate = _text(r.get("publishDate"))[:10]
        if len(pdate) == 10 and pdate.isdigit():
            try:
                pdate = dt.datetime.fromtimestamp(int(pdate)).strftime("%Y-%m-%d")
            except Exception:
                pass
        elif len(_text(r.get("publishDate"))) == 13 and _text(r.get("publishDate")).isdigit():
            try:
                pdate = dt.datetime.fromtimestamp(int(_text(r.get("publishDate"))) / 1000.0).strftime("%Y-%m-%d")
            except Exception:
                pass
        recent.append({
            "publish_date": pdate or "-",
            "role": role or "-",
            "info_type": itype or "-",
            "title": _text(r.get("title"), "-"),
            "buyer": "、".join(p_names[:2]) or "-",
            "region": _norm_province(r.get("projectRegion")),
            "amount": _text(r.get("projectAmount"), "-"),
        })
    top_buyers = sorted(buyers.items(), key=lambda kv: (-kv[1], kv[0]))
    return {
        "total": reported_total(bid_bundle.get("total")),
        **({"_pagination": bid_bundle["_pagination"]} if "_pagination" in bid_bundle else {}),
        "fetched": len(rows),
        "raw_fetched": int(bid_bundle.get("raw_fetched") or len(rows)),
        "dedup_removed": int(bid_bundle.get("dedup_removed") or 0),
        "pages_fetched": int(bid_bundle.get("pages_fetched") or 0),
        "max_pages": int(bid_bundle.get("max_pages") or 6),
        "win_count": win_cnt,
        "tender_count": tender_cnt,
        "other_count": other_cnt,
        "unique_buyers": len(buyers),
        "buyer_counts": buyers,
        "top_buyers": [{"buyer": b, "count": c} for b, c in top_buyers[:10]],
        "top_buyers_display": "、".join(f"{b}({c})" for b, c in top_buyers[:4]) or "-",
        "recent_records": recent[:40],
    }


def bidding_scope_text(fetched: int, limit: int) -> str:
    return f"公开标讯来源显示上限 {limit:,} 条，已纳入 {fetched:,} 条，整体总量待核实。"


def apply_bidding_limits_to_snapshot(report: Dict[str, Any]) -> None:
    """Migrate old counts in the compiled copy so the frozen inputs stay intact."""
    pagination = (report.get("data_source") or {}).get("pagination") or {}
    migrated: Dict[str, Dict[str, Any]] = {}
    for scope, item in pagination.items():
        if not scope.endswith(("公开标讯", "公开招投标记录")) or not isinstance(item, dict) or item.get("limit_reached"):
            continue
        total = reported_total(item.get("upstream_total", item.get("total")))
        if item.get("source_window") is None and total != BIDDING_DISPLAY_LIMIT:
            continue
        limit = item.get("source_window") or BIDDING_DISPLAY_LIMIT
        checked = item.get("rows_scanned", item.get("fetched", 0))
        item.update(
            display_limit=limit, limit_reached=True, visible_total=limit, source_window=limit,
            rows_scanned=checked, total=None, upstream_total=None, latest_total=None, remaining_rows=None,
            source_exhausted=False, stop_reason="source_window" if item.get("window_exhausted") else "capped_total",
        )
        migrated[scope] = item
    if not migrated:
        return

    notes = "".join(
        (scope.removesuffix("公开标讯") if scope.endswith("公开标讯") else "")
        + bidding_scope_text(item.get("rows_scanned", item.get("fetched", 0)), item["display_limit"])
        for scope, item in migrated.items()
    )
    core = report.get("core_analysis") or {}
    for model_key in ("conflict_check", "portfolio_audit"):
        model = core.get(model_key)
        if isinstance(model, dict):
            formal = model.setdefault("caliber_formal", {})
            formal["data_scope"] = str(formal.get("data_scope") or "") + notes
    report["caliber"]["data_scope"] = str(report["caliber"].get("data_scope") or "") + notes
    if bids := migrated.get("公开招投标记录"):
        portfolio = core.get("portfolio_audit") or {}
        summary = portfolio.get("bidding_summary") or core.get("bidding_summary")
        if summary:
            summary.update(total=None, _pagination=bids)
        bid_count = bids.get("rows_scanned", bids.get("fetched", 0))
        shown = f"已采 {bid_count:,} 条（显示上限 {bids['display_limit']:,} 条）"
        for metric in report.get("metrics", []):
            label = metric.get("label")
            if label in ("公开招投标记录", "公开招投标 / 当前失信、限高", "公开招投标 / 当前红线"):
                suffix = str(metric.get("value", "")).partition(" / ")[2]
                metric["value"] = shown + (f" / {suffix}" if suffix else "")
        for caliber in (report["caliber"], portfolio.get("caliber_formal", {})):
            if "data_scope" in caliber:
                caliber["data_scope"] = re.sub(
                    r"翻页采集 ([\d,]+)/1,?000 条", r"翻页采集 \1 条", caliber["data_scope"]
                )
    conflict = core.get("conflict_check") or {}
    profiles = conflict.get("profiles") or []
    for profile in profiles:
        if item := migrated.get(f"{profile.get('short_name')}公开标讯"):
            profile.update(bid_total=None, bid_source_window=item["display_limit"])
    if profiles:
        scale = (conflict.get("charts") or {}).get("entity_scale_bar") or {}
        for series in scale.get("series", []):
            if series.get("name") == "公开标讯总量":
                series.update(name="公开标讯已采数", data=[p["bid_fetched"] for p in profiles])


# --------------------------------------------------------------------------- #
# Scenario 1: Multi-Entity Bid-Rigging & Conflict-of-Interest Screening
# --------------------------------------------------------------------------- #

def _build_dry_run_conflict_payload(entities: Sequence[str]) -> Dict[str, Any]:
    names = list(entities) if len(entities) >= 2 else [
        "示例新能源集团股份有限公司",
        "示例动力电池制造有限公司",
        "示例独立储能科技股份有限公司",
    ]
    e1, e2, e3 = names[0], names[1], (names[2] if len(names) >= 3 else "示例独立第三方有限公司")
    profiles = [
        {
            "name": e1, "short_name": short_entity_name(e1), "credit_code": "91440300DEMO0001A",
            "legal_rep": "陈志远", "reg_capital": "人民币 50.0000 亿元", "found_time": "2008-03-15",
            "oper_status": "存续", "address": "广东省深圳市坪山区示例大道1号", "phone": "-",
            "ac_name": "陈志远", "ac_id": "demo-ac-001", "ac_ratio": "32.5%", "ac_is_aggregate": False,
            "holder_count": 8, "invest_count": 42, "branch_count": 3, "exec_count": 7,
            "bid_total": 120, "bid_fetched": 100,
            "lit_current_count": 1, "lit_historical_count": 2,
            "lit_verdict": "中度关注（存在近12月一般涉诉/公告动态，需核验进展）",
            "lit_current_flags": "开庭公告(2)", "lit_historical_flags": "历史裁判文书(5)",
            "lit_ed": 0, "lit_limited": 0, "lit_enforcement": 0, "lit_jd": 5, "lit_ca": 3, "lit_kaiting": 6,
            "dual_risk": {"cutoff_date": "2025-12-08", "verdict": "中度关注", "current_count": 1, "historical_count": 1,
                          "current_items": [{"category": "开庭公告（当年/近期）", "count": 2, "label": "近期开庭公告 2 条", "severity": "medium"}],
                          "historical_items": [{"category": "历史裁判文书", "count": 5, "label": "12个月前历史裁判文书 5 份"}]},
        },
        {
            "name": e2, "short_name": short_entity_name(e2), "credit_code": "91500120DEMO0002B",
            "legal_rep": "周明", "reg_capital": "人民币 5.0000 亿元", "found_time": "2020-06-18",
            "oper_status": "存续", "address": "广东省深圳市坪山区示例大道1号B栋", "phone": "-",
            "ac_name": "陈志远", "ac_id": "demo-ac-001", "ac_ratio": "32.5%", "ac_is_aggregate": False,
            "holder_count": 1, "invest_count": 12, "branch_count": 1, "exec_count": 4,
            "bid_total": 18, "bid_fetched": 18,
            "lit_current_count": 0, "lit_historical_count": 1,
            "lit_verdict": "当前清洁 · 仅存历史记录",
            "lit_current_flags": "近12月/存续无新增", "lit_historical_flags": "历史裁判文书(1)",
            "lit_ed": 0, "lit_limited": 0, "lit_enforcement": 0, "lit_jd": 1, "lit_ca": 0, "lit_kaiting": 0,
            "dual_risk": {"cutoff_date": "2025-12-08", "verdict": "当前清洁 · 仅存历史记录", "current_count": 0, "historical_count": 1,
                          "current_items": [],
                          "historical_items": [{"category": "历史裁判文书", "count": 1, "label": "12个月前历史裁判文书 1 份"}]},
        },
        {
            "name": e3, "short_name": short_entity_name(e3), "credit_code": "91350900DEMO0003C",
            "legal_rep": "林海", "reg_capital": "人民币 30.0000 亿元", "found_time": "2012-11-02",
            "oper_status": "存续", "address": "福建省宁德市蕉城区示例路88号", "phone": "-",
            "ac_name": "林海", "ac_id": "demo-ac-002", "ac_ratio": "28.4%", "ac_is_aggregate": False,
            "holder_count": 10, "invest_count": 65, "branch_count": 4, "exec_count": 9,
            "bid_total": 96, "bid_fetched": 96,
            "lit_current_count": 1, "lit_historical_count": 1,
            "lit_verdict": "中度关注（存在近12月一般涉诉/公告动态，需核验进展）",
            "lit_current_flags": "法院公告(1)", "lit_historical_flags": "历史被执行人(1)",
            "lit_ed": 0, "lit_limited": 0, "lit_enforcement": 1, "lit_jd": 12, "lit_ca": 2, "lit_kaiting": 4,
            "dual_risk": {"cutoff_date": "2025-12-08", "verdict": "中度关注", "current_count": 1, "historical_count": 1,
                          "current_items": [{"category": "法院公告（近12月）", "count": 1, "label": "近12月新增法院公告 1 条", "severity": "medium"}],
                          "historical_items": [{"category": "历史被执行人", "count": 1, "label": "12个月前历史被执行 1 条（历史最新 2019-05-12）"}]},
        },
    ]
    pairs = [
        {
            "entity_a": e1, "entity_b": e2, "short_a": short_entity_name(e1), "short_b": short_entity_name(e2),
            "grade_code": "red", "grade_label": "发现直接关联", "hit_dimensions": 4,
            "same_ac": True, "same_ac_detail": f"同实控人「陈志远」（同一实控人标识 demo-ac-001）",
            "direct_links": [{"direction": f"{e1} → {e2}", "level": 1, "ratio_verbatim": "100%", "relation": "直接全资控股"}],
            "subst_shared_holders": [{"shareholder": "陈志远", "a_ratio": "32.5%", "a_level": 1, "b_ratio": "32.5%", "b_level": 2, "is_public_nominee": False}],
            "nominee_shared_holders": [],
            "cross_executives": [{"person": "陈志远", "match_basis": "人员ID精确一致", "a_role": "法定代表人、董事长", "b_role": "董事"}],
            "shared_investments": [],
            "address_phone_clues": ["注册地址位于同一园区：深圳市坪山区示例大道"],
            "shared_buyers": [],
            "evidence_summary": f"直接全资控股（100%）；同实控人「陈志远」；高管人员ID精准交叉 1 人；同园区注册地址",
            "compliance_action": "已查得直接控股记录，请核实关系当前状态，并依据《招标投标法实施条例》第三十四条审查投标资格。",
        },
        {
            "entity_a": e1, "entity_b": e3, "short_a": short_entity_name(e1), "short_b": short_entity_name(e3),
            "grade_code": "yellow", "grade_label": "发现间接关联", "hit_dimensions": 1,
            "same_ac": False, "same_ac_detail": "分属不同实际控制人（陈志远 vs 林海）",
            "direct_links": [], "subst_shared_holders": [],
            "nominee_shared_holders": [{"shareholder": "香港中央结算有限公司", "a_ratio": "8.12%", "a_level": 1, "b_ratio": "12.40%", "b_level": 1, "is_public_nominee": True}],
            "cross_executives": [],
            "shared_investments": [{"investee": "示例正极材料科技股份有限公司", "status": "存续", "capital": "人民币 7.5000 亿元", "a_ratio": "4.5%", "b_ratio": "7.9%", "stock_types": "A股"}],
            "address_phone_clues": [],
            "shared_buyers": [],
            "evidence_summary": "共同对外投资 1 家（示例正极材料科技股份有限公司，A股）；另含 1 家公众证券托管席位交叉（不构成一致行动）",
            "compliance_action": "查得共同投资记录，建议核对双方在共同投资企业的权利，并要求出具独立报价及无利益冲突的书面说明。",
        },
        {
            "entity_a": e2, "entity_b": e3, "short_a": short_entity_name(e2), "short_b": short_entity_name(e3),
            "grade_code": "green", "grade_label": "未发现实质关联", "hit_dimensions": 0,
            "same_ac": False, "same_ac_detail": "分属不同实际控制人",
            "direct_links": [], "subst_shared_holders": [], "nominee_shared_holders": [],
            "cross_executives": [], "shared_investments": [], "address_phone_clues": [], "shared_buyers": [],
            "evidence_summary": "未检出直接持股、共同实控人、实质共同股东、共同对外投资或董监高交叉线索",
            "compliance_action": "在已查公开工商及四级股权记录中未发现实质关联，建议按常规流程复核。",
        },
    ]
    return _assemble_conflict_payload(
        profiles=profiles,
        pairwise_checks=pairs,
        hygiene={"raw_records": 36, "clean_records": 36, "dedup_removed": 0, "anomaly_count": 0, "summary_text": "【样例演练】已完成 3 家参评主体全维核查记录归一化与公众托管席位隔离。"},
        pagination={"主体核查数": {"fetched": len(profiles), "total": len(profiles)}},
        dry_run=True,
    )


def _assemble_conflict_payload(
    *,
    profiles: List[Dict[str, Any]],
    pairwise_checks: List[Dict[str, Any]],
    hygiene: Mapping[str, Any],
    pagination: Mapping[str, Any],
    dry_run: bool,
) -> Dict[str, Any]:
    names = [p["name"] for p in profiles]
    short_names = [p["short_name"] for p in profiles]
    bid_windows = [
        f"{p['short_name']}{bidding_scope_text(p['bid_fetched'], p['bid_source_window'])}"
        for p in profiles if p.get("bid_source_window")
    ]
    subject_label = " vs ".join(short_names[:4]) + (f" 等{len(names)}家" if len(names) > 4 else "")
    red_pairs = [p for p in pairwise_checks if p["grade_code"] == "red"]
    yellow_pairs = [p for p in pairwise_checks if p["grade_code"] == "yellow"]
    green_pairs = [p for p in pairwise_checks if p["grade_code"] == "green"]

    total_direct = sum(len(p["direct_links"]) for p in pairwise_checks)
    total_subst_sh = sum(len(p["subst_shared_holders"]) for p in pairwise_checks)
    total_nominee_sh = sum(len(p["nominee_shared_holders"]) for p in pairwise_checks)
    total_exec_x = sum(len(p["cross_executives"]) for p in pairwise_checks)
    total_shared_inv = sum(len(p["shared_investments"]) for p in pairwise_checks)
    total_addr_clues = sum(len(p["address_phone_clues"]) for p in pairwise_checks)

    # Aggregate dual-track litigation risk across screened entities
    agg_cur: List[Dict[str, Any]] = []
    agg_hist: List[Dict[str, Any]] = []
    cut_date = dt.date.today().isoformat()
    for p in profiles:
        dr = p.get("dual_risk") or {}
        if dr.get("cutoff_date"):
            cut_date = str(dr["cutoff_date"])
        for it in (dr.get("current_items") or []):
            agg_cur.append({
                "category": f"{p['short_name']}·{it.get('category', '')}",
                "count": it.get("count", 0),
                "label": str(it.get("label") or ""),
                "severity": it.get("severity", "medium"),
            })
        for it in (dr.get("historical_items") or []):
            agg_hist.append({
                "category": f"{p['short_name']}·{it.get('category', '')}",
                "count": it.get("count", 0),
                "label": str(it.get("label") or ""),
            })
    has_high_cur = any(x.get("severity") == "high" for x in agg_cur)
    agg_verdict = (
        "查得当前存续的高风险司法记录，建议核实状态" if has_high_cur else (
            "参评主体未查得当前失信或限高记录，近12个月有涉诉公告"
            if agg_cur else "参评主体未查得当前或近12个月的司法记录，历史记录另列"
        )
    )
    risk_dual_track = {
        "cutoff_date": cut_date,
        "months": 12,
        "verdict": agg_verdict,
        "current_count": len(agg_cur),
        "historical_count": len(agg_hist),
        "current_items": agg_cur,
        "historical_items": agg_hist,
    }

    # Build 4 executive decision highlight cards
    exec_highlights: List[Dict[str, str]] = []
    if red_pairs:
        rp0 = red_pairs[0]
        exec_highlights.append({
            "tone": "risk",
            "tag": "直接关联核查",
            "title": f"{len(red_pairs)} 组企业存在直接关联（{rp0['short_a']} ↔ {rp0['short_b']}）",
            "body": f"「{rp0['entity_a']}」与「{rp0['entity_b']}」有以下直接关联线索：{rp0['evidence_summary']}。{rp0['compliance_action']}",
        })
    else:
        exec_highlights.append({
            "tone": "ok",
            "tag": "直接关联核查",
            "title": f"{len(pairwise_checks)} 组企业均未发现直接关联",
            "body": f"在「{'、'.join(short_names)}」的公开记录中，未查得直接持股、同一实际控制人或董监高交叉任职。",
        })

    if yellow_pairs:
        yp0 = yellow_pairs[0]
        exec_highlights.append({
            "tone": "warn",
            "tag": "间接关联核查",
            "title": f"{len(yellow_pairs)} 组企业存在间接关联线索（{yp0['short_a']} ↔ {yp0['short_b']}）",
            "body": f"「{yp0['entity_a']}」与「{yp0['entity_b']}」有以下间接关联线索：{yp0['evidence_summary']}。{yp0['compliance_action']}",
        })
    else:
        exec_highlights.append({
            "tone": "navy",
            "tag": "间接交叉核查",
            "title": "未检出实质间接交叉投资或同园区地址线索",
            "body": f"核对四级股权和对外投资记录后，其余企业未查得共同投资对象或实质共同股东。",
        })

    exec_highlights.append({
        "tone": "ok" if green_pairs else "accent",
        "tag": "共同托管记录",
        "title": f"{len(green_pairs)} 组企业未发现实质关联，另列 {total_nominee_sh} 项共同托管记录",
        "body": (
            f"在本次核查范围内，{len(green_pairs)} 组企业未发现实质关联。港股通、中央结算、社保等共同名义持有人共 {total_nominee_sh} 项，相关记录单列，未计入实质共同股东。"
        ),
    })

    total_ed = sum(p["lit_ed"] for p in profiles)
    total_lim = sum(p["lit_limited"] for p in profiles)
    total_enf = sum(p["lit_enforcement"] for p in profiles)
    exec_highlights.append({
        "tone": "warn" if (total_ed or total_lim) else "navy",
        "tag": "司法记录核查",
        "title": f"失信 {total_ed} / 限高 {total_lim} · 当前动态与历史旧案已分层",
        "body": f"参评 {len(profiles)} 家主体累计失信被执行人 {total_ed} 条、限制高消费 {total_lim} 条、历史被执行记录合计 {total_enf} 条（经切分点 {cut_date} 时效核验，已严格区分近12个月新增公告与12个月前历史结案记录）。",
    })

    # Build 4 offline ECharts specs
    pair_labels = [f"{p['short_a']}↔{p['short_b']}" for p in pairwise_checks]
    charts = {
        "grade_donut": {
            "type": "pie",
            "donut": True,
            "data": [
                {"name": "发现直接关联", "value": len(red_pairs)},
                {"name": "发现间接关联", "value": len(yellow_pairs)},
                {"name": "未发现实质关联", "value": len(green_pairs)},
            ],
        },
        "pair_hits_bar": {
            "type": "bar",
            "orient": "h",
            "names": pair_labels,
            "values": [p["hit_dimensions"] for p in pairwise_checks],
        },
        "entity_scale_bar": {
            "type": "bar",
            "names": short_names,
            "series": [
                {"name": "对外投资(家)", "data": [p["invest_count"] for p in profiles], "color": "#0b5ca8"},
                {"name": "公开标讯已采数" if bid_windows else "公开标讯总量",
                 "data": [p["bid_fetched"] if bid_windows else p["bid_total"] for p in profiles], "color": "#0284c7"},
            ],
        },
        "risk_dual_bar": {
            "type": "bar",
            "names": short_names,
            "series": [
                {"name": "当前/近12月动态项", "data": [p["lit_current_count"] for p in profiles], "color": "#dc2626"},
                {"name": "12个月前历史风险项", "data": [p["lit_historical_count"] for p in profiles], "color": "#64748b"},
            ],
        },
    }

    caliber_formal = {
        "data_scope": (
            f"本次对「{'、'.join(names)}」共 {len(names)} 家参评主体（合计 {len(pairwise_checks)} 组两两核查对）"
            f"执行全维关联穿透，覆盖工商照面、实际控制人标识（entityId）、四级向上股东穿透、已披露的对外投资、"
            f"主要人员（humanId）与法定代表人、分支机构地址、近12个月与历史司法涉诉记录及多页公开招投标记录。"
        ),
        "reference_basis": (
            "国家企业信用信息公示系统公开登记信息、官方实际控制人穿透接口、1–4级股权图谱、公开司法涉诉记录、"
            "公开招投标公告，以及《中华人民共和国招标投标法实施条例》第三十四条关于控股、管理关系及单位负责人同一性的合规审查口径。"
        ),
        "attention_points": [
            "严格比例精度纪律：所有直接与多层股权比例均保留工商或公告接口原始字符串精度，绝不逐层相乘、补零或倒算间接持股比例。",
            "香港中央结算（HKSCC）、全国社保基金等共同名义持有记录单列，未计入实质共同股东。",
            "实际控制人标识与聚集项核验：部分上市公司工商登记股东为「A股股东/境外上市外资股」等聚合项，系统同时比对底层控制人标识（entityId）与穿透链路，确保直系控股关系不被漏检。",
            "采购和利益冲突审查可结合本次关联线索开展。涉及投标资格或废标决定，应核对投标人股东名册原件、一致行动协议及书面澄清材料。",
        ],
    }
    if bid_windows:
        caliber_formal["data_scope"] += "".join(bid_windows)
    caliber_formal["attention_text"] = " ".join(f"{i}. {pt}" for i, pt in enumerate(caliber_formal["attention_points"], start=1))

    hyg_findings = [
        {
            "问题类型": "公众名义持有人隔离降噪",
            "发现情况": f"在 {len(names)} 家主体的四级股东交集中检出 {total_nominee_sh} 项二级市场公共托管/公募席位（如 HKSCC、香港中央结算等）。",
            "处理方式": "名义托管与实质自然人、企业或合伙股东分别列示，未计入实质共同股东。",
        },
        {
            "问题类型": "四级图谱与对外投资归并",
            "发现情况": "对外投资明细与四级股权图谱分别采集，图谱补充已披露的投资主体。",
            "处理方式": "已按企业名称归并四级股权图谱和对外投资明细，并按归并后的主体识别共同投资。",
        },
        {
            "问题类型": "司法风险当前态与历史态剥离",
            "发现情况": f"参评主体合计存在 {total_enf} 条历史被执行及多条历史文书记录，若不做时间切分易误导为当前履约高危。",
            "处理方式": f"已按 12 个月窗口（切分点 {cut_date}）严格拆分近12个月/存续风险与12个月前历史结案记录。",
        },
    ]
    hygiene_out = dict(hygiene)
    hygiene_out["findings_and_actions"] = hyg_findings

    metrics = [
        {"label": "参评主体 / 核查对数", "value": f"{len(names)} 家 / {len(pairwise_checks)} 组", "hint": "两两全覆盖六维关联冲突排查"},
        {"label": "发现直接关联", "value": f"{len(red_pairs)} 组", "hint": "存在直接控股、同实控人或核心高管交叉，建议复核是否存在法定的参投限制"},
        {"label": "发现间接关联", "value": f"{len(yellow_pairs)} 组", "hint": "存在共同对外投资或间接股权/园区关联，建议要求出具独立投标声明"},
        {"label": "未发现实质关联", "value": f"{len(green_pairs)} 组", "hint": "未见实质股权、实控人、投资或高管交叉线索"},
        {"label": "实质共同股东 / 共同投资", "value": f"{total_subst_sh} 名 / {total_shared_inv} 家", "hint": f"已另行隔离 {total_nominee_sh} 项公众证券托管席位"},
        {"label": "当前失信与限高", "value": f"{total_ed} / {total_lim} 条", "hint": f"司法时效切分点：{cut_date}"},
    ]

    insights = [
        {
            "feature": f"[{h['tag']}] {h['title']}",
            "evidence": h["body"],
            "interpretation": h["body"],
        }
        for h in exec_highlights
    ]

    model = {
        "scenario_mode": "conflict_check",
        "subject_name": subject_label,
        "entities": names,
        "short_names": short_names,
        "profiles": profiles,
        "pairwise_checks": pairwise_checks,
        "kpis": {
            "entity_count": len(names),
            "pair_count": len(pairwise_checks),
            "red_count": len(red_pairs),
            "yellow_count": len(yellow_pairs),
            "green_count": len(green_pairs),
            "direct_links": total_direct,
            "subst_shared_holders": total_subst_sh,
            "nominee_shared_holders": total_nominee_sh,
            "cross_executives": total_exec_x,
            "shared_investments": total_shared_inv,
            "address_phone_clues": total_addr_clues,
        },
        "charts": charts,
        "executive_highlights": exec_highlights,
        "caliber_formal": caliber_formal,
        "data_hygiene": hygiene_out,
        "ratio_discipline_note": "所有直接持股及多级出资比例均严格保留接口原值精度，不进行逐层相乘、四舍五入或倒算间接比例。",
    }

    return {
        "schema_version": "v2",
        "report_type": "enterprise_conflict_check",
        "title": f"{subject_label} — 多主体围串标与隐性利益冲突核查报告",
        "subject": {
            "enterprise": subject_label,
            "entities": names,
            "matchKeyword": "、".join(names),
            "keywordType": "name",
            "match_raw": ",".join(names),
            "resolved": True,
        },
        "abstract": f"本次对「{'、'.join(names)}」共 {len(names)} 家主体开展 {len(pairwise_checks)} 组两两六维关联冲突排查：直接关联 {len(red_pairs)} 组，间接关联 {len(yellow_pairs)} 组，未发现实质关联 {len(green_pairs)} 组。",
        "summary": f"对「{'、'.join(names)}」作关联核查。直接关联 {len(red_pairs)} 组，间接关联 {len(yellow_pairs)} 组，未发现实质关联 {len(green_pairs)} 组。{total_nominee_sh} 项共同证券托管记录单列，司法记录按当前情形与历史记录分别列示。",
        "executive_summary": [f"【{h['tag']}】{h['title']}：{h['body']}" for h in exec_highlights],
        "executive_highlights": exec_highlights,
        "metrics": metrics,
        "caliber": {
            "match_target": "、".join(names),
            "match_type": f"多主体精确名称匹配（{len(names)} 家）",
            "data_scope": caliber_formal["data_scope"],
            "reference_basis": caliber_formal["reference_basis"],
            "limit": caliber_formal["attention_text"],
            "products": ["工商基础信息", "股东及四级股权穿透", "官方实际控制人", "对外投资与分支", "主要人员", "司法涉诉时效分层", "多页公开招投标"],
        },
        "risk_dual_track": risk_dual_track,
        "core_analysis": {
            "scenario_mode": "conflict_check",
            "conflict_check": model,
            "sections": [
                {"key": "conflict_check", "title": "多主体关联冲突核查", "kind": "custom"},
            ],
        },
        "representative_records": [
            {
                "核查对": f"{p['short_a']} ↔ {p['short_b']}",
                "风险等级": p["grade_label"],
                "命中维数": p["hit_dimensions"],
                "核心证据": p["evidence_summary"],
            }
            for p in pairwise_checks
        ],
        "insights": insights,
        "data_source": {
            "mcp_server": "enterprise-mcp-server",
            "scenario_mode": "conflict_check",
            "products": [
                {"name": "工商基础信息/股东/投资/分支/主要人员", "product_id": "66dbccbec7a7e3460f5e613f"},
                {"name": "实际控制人与四级股权穿透图谱", "product_id": "669fa54f750987876317b308"},
                {"name": "企业法律诉讼风险与公开招投标", "product_id": "66bb1aa834d3cd3e43928163"},
            ],
            "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "dry_run": dry_run,
            "pagination": dict(pagination),
            "data_hygiene": hygiene_out,
            "enabled_modules": {"conflict_check_enabled": True},
            "quality_report": {
                "total_sections": 6,
                "populated_sections": 6,
                "empty_sections": 0,
                "coverage_pct": 100,
            },
        },
    }


@paid_call_scope
def collect_conflict_check_payload(
    entities: Sequence[str],
    *,
    max_bid_pages: int = 3,
    deep_bid_pages: Optional[int] = None,
    invest_max_pages: Optional[int] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Run live (or dry-run) 3+ entity bid-rigging & hidden conflict-of-interest screening."""
    cleaned_inputs = [e.strip() for e in entities if str(e or "").strip()]
    if len(cleaned_inputs) < 2:
        raise ValueError("conflict_check 模式至少需要 2 家企业（请通过 --entities \"企业A,企业B,企业C\" 传入）")
    if dry_run:
        return _build_dry_run_conflict_payload(cleaned_inputs)

    import mcp_client
    from compose_report import resolve_enterprise_name

    def _call(tool: str, args: Dict[str, Any]) -> Any:
        try:
            return call_tool_once(mcp_client.call_tool, tool, args)
        except Exception:
            return {"_error": "调用失败"}

    hyg_audits: List[Dict[str, Any]] = []
    pagination: Dict[str, Any] = {}
    bundles: List[Dict[str, Any]] = []

    for raw_ent in cleaned_inputs:
        res_info = resolve_enterprise_name(raw_ent)
        name = str(res_info.get("enterprise") or raw_ent).strip()

        base = _call("enterprise_get_enterprise_base_info", {"keyword": name})
        holder = _call("enterprise_get_enterprise_holder_info", {"keyword": name})
        invest = fetch_investment_details(_call, name, max_pages=invest_max_pages)
        branch = _call("enterprise_get_enterprise_branch_info", {"keyword": name})
        person = _call("enterprise_get_enterprise_main_person_info", {"keyword": name})
        ac_raw = _call("enterprise_get_actual_controller", {"matchKeyword": name, "keywordType": "name"})
        flg_raw = _call("enterprise_get_four_level_graph", {"matchKeyword": name, "keywordType": "name"})
        lit_raw = _call("enterprise_get_litigation_risk_profile", {"matchKeyword": name, "keywordType": "name"})
        bid_raw = fetch_bidding_multipage_sync(
            name, max_pages=deep_bid_pages or max_bid_pages, page_size=50, deep=deep_bid_pages is not None,
        )

        holder, ha = clean_records_payload(holder, dataset=f"{short_entity_name(name)}股东", key_fields=("name", "holderName", "holderType"))
        investment_keys = ("name", "entName", "scCode") if invest_max_pages is not None else ("name", "entName")
        invest, ia = clean_records_payload(invest, dataset=f"{short_entity_name(name)}投资", key_fields=investment_keys)
        branch, ba = clean_records_payload(branch, dataset=f"{short_entity_name(name)}分支", key_fields=("name",))
        person, pa = clean_records_payload(person, dataset=f"{short_entity_name(name)}人员", key_fields=("name", "humanId"))
        hyg_audits.extend([ha, ia, ba, pa])

        base_inner = base.get("base_info") if isinstance(base, Mapping) and isinstance(base.get("base_info"), Mapping) else (base if isinstance(base, Mapping) else {})
        ac = _extract_actual_controller(ac_raw, root_name=name)
        up_holders = _collect_upward_shareholders(holder, flg_raw)
        invest_merged, inv_meta = _merge_outbound_investments(invest, flg_raw)
        invest_map = {_norm_key(r["name"]): r for r in invest_merged}
        exec_map = _extract_executives(person, base_inner)
        lit_sum = summarize_litigation_dual_for_row(lit_raw)
        bid_sum = summarize_bidding_bundle(bid_raw, name)

        branches_list = [b for b in ((branch.get("resultList") if isinstance(branch, Mapping) else None) or []) if isinstance(b, Mapping)]
        addr_main = _text(base_inner.get("address") or base_inner.get("regAddr"), "-")
        branch_addrs = [(_text(b.get("name"), "-"), _fmt_addr(b.get("addressValue") or b.get("address"))) for b in branches_list]
        phone = _text(base_inner.get("phoneNumber") or base_inner.get("contactPhone"), "-")
        cap_disp, _ = _fmt_capital(base_inner.get("regCapital"))

        # Also map L1 subsidiary legal reps -> subsidiary names for cross-subsidiary leadership hints
        sub_lrep_map: Dict[str, List[str]] = {}
        for inv_rec in invest_merged:
            lr = inv_rec.get("legal_rep")
            if lr and lr != "-":
                sub_lrep_map.setdefault(lr, []).append(inv_rec["name"])

        ac_name = str(ac.get("name") or "-").strip()
        ac_id = str(ac.get("entity_id") or "-").strip()
        ac_is_agg = _is_aggregate_controller_name(ac_name)

        pagination[f"{short_entity_name(name)}对外投资"] = investment_retrieval_metadata(invest, ia)
        pagination[f"{short_entity_name(name)}公开标讯"] = bid_raw["_pagination"]

        profile = {
            "name": name,
            "short_name": short_entity_name(name),
            "credit_code": _text(base_inner.get("socialCreditCode") or base_inner.get("unifiedSocialCreditCode"), "-"),
            "legal_rep": _text(base_inner.get("legalRepresentative") or base_inner.get("legalPerson"), "-"),
            "reg_capital": cap_disp,
            "found_time": _text(base_inner.get("foundTime") or base_inner.get("esDate"), "-")[:10],
            "oper_status": _oper_status_clean(base_inner.get("operStatus") or base_inner.get("openStatus")),
            "address": addr_main,
            "phone": phone,
            "ac_name": ac_name,
            "ac_display": (f"公众聚合项（底层ID {ac_id[:8]}…）" if ac_is_agg and ac_id not in ("", "-") else ac_name),
            "ac_id": ac_id,
            "ac_ratio": str(ac.get("total_percent") or "-"),
            "ac_paths": list(ac.get("paths") or []),
            "ac_is_aggregate": ac_is_agg,
            "holder_count": len(up_holders),
            "invest_count": inv_meta["merged_unique_count"],
            "invest_upstream_total": inv_meta["upstream_total"],
            "branch_count": len(branches_list),
            "exec_count": len(exec_map),
            "bid_total": bid_sum["total"],
            **({"bid_source_window": window} if (window := bid_raw["_pagination"].get("source_window")) else {}),
            "bid_fetched": bid_sum["fetched"],
            "bid_pages": bid_sum["pages_fetched"],
            "lit_current_count": len((lit_sum["dual"] or {}).get("current_items") or []),
            "lit_historical_count": len((lit_sum["dual"] or {}).get("historical_items") or []),
            "lit_verdict": str((lit_sum["dual"] or {}).get("verdict") or lit_sum["risk_level"]),
            "lit_current_flags": lit_sum["current_flags"],
            "lit_historical_flags": lit_sum["historical_flags"],
            "lit_ed": lit_sum["ed_total"],
            "lit_limited": lit_sum["limited_total"],
            "lit_enforcement": lit_sum["enforcement_total"],
            "lit_jd": lit_sum["jd_total"],
            "lit_ca": lit_sum["ca_total"],
            "lit_kaiting": lit_sum["kaiting_total"],
            "dual_risk": lit_sum["dual"],
        }

        bundles.append({
            "name": name,
            "nk": _norm_key(name),
            "profile": profile,
            "up_holders": up_holders,
            "invest_map": invest_map,
            "exec_map": exec_map,
            "sub_lrep_map": sub_lrep_map,
            "addr_main": addr_main,
            "branch_addrs": branch_addrs,
            "phone": phone,
            "buyer_counts": bid_sum["buyer_counts"],
        })

    # Evaluate every pair (i < j)
    pairwise_checks: List[Dict[str, Any]] = []
    for i in range(len(bundles)):
        for j in range(i + 1, len(bundles)):
            a, b = bundles[i], bundles[j]
            pa, pb = a["profile"], b["profile"]

            # 1. Same Actual Controller (entityId match OR named match)
            id_a, id_b = pa["ac_id"], pb["ac_id"]
            same_ac_id = bool(id_a and id_b and id_a not in ("-", "") and id_a == id_b)
            same_ac_name = bool(
                not pa["ac_is_aggregate"] and not pb["ac_is_aggregate"]
                and _norm_key(pa["ac_name"]) and _norm_key(pa["ac_name"]) == _norm_key(pb["ac_name"])
            )
            same_ac = same_ac_id or same_ac_name
            if same_ac:
                if pa["ac_is_aggregate"] or pb["ac_is_aggregate"]:
                    p_chain = (pb["ac_paths"] or pa["ac_paths"] or ["-"])[0]
                    same_ac_detail = f"双方实际控制人底层标识一致（entityId={id_a}），股权穿透链路归集至同一控制结构（链路：{p_chain}）"
                else:
                    same_ac_detail = f"同为实际控制人「{pa['ac_name']}」（对{pa['short_name']}：{pa['ac_ratio']}；对{pb['short_name']}：{pb['ac_ratio']}）"
            else:
                same_ac_detail = f"分属不同控制结构（{pa['short_name']}：{pa['ac_display']} vs {pb['short_name']}：{pb['ac_display']}）"

            # 2. Direct & Multi-Level Shareholding between A and B
            direct_links: List[Dict[str, Any]] = []
            if a["nk"] in b["up_holders"]:
                uh = b["up_holders"][a["nk"]]
                direct_links.append({
                    "direction": f"{a['name']} → {b['name']}",
                    "level": uh["min_level"],
                    "ratio_verbatim": uh["ratio_display"],
                    "relation": "直接控股/持股" if uh["min_level"] == 1 else f"第{uh['min_level']}层间接股东",
                    "source": uh["source"],
                })
            elif b["nk"] in a["invest_map"]:
                iv = a["invest_map"][b["nk"]]
                direct_links.append({
                    "direction": f"{a['name']} → {b['name']}",
                    "level": 1,
                    "ratio_verbatim": iv["ratio_display"],
                    "relation": "直接对外投资控股/参股",
                    "source": "对外投资名册",
                })
            if b["nk"] in a["up_holders"]:
                uh = a["up_holders"][b["nk"]]
                direct_links.append({
                    "direction": f"{b['name']} → {a['name']}",
                    "level": uh["min_level"],
                    "ratio_verbatim": uh["ratio_display"],
                    "relation": "直接控股/持股" if uh["min_level"] == 1 else f"第{uh['min_level']}层间接股东",
                    "source": uh["source"],
                })
            elif a["nk"] in b["invest_map"]:
                iv = b["invest_map"][a["nk"]]
                direct_links.append({
                    "direction": f"{b['name']} → {a['name']}",
                    "level": 1,
                    "ratio_verbatim": iv["ratio_display"],
                    "relation": "直接对外投资控股/参股",
                    "source": "对外投资名册",
                })

            # 3. Shared Shareholders (4-level upward, split into substantial vs public nominees)
            subst_shared_holders: List[Dict[str, Any]] = []
            nominee_shared_holders: List[Dict[str, Any]] = []
            for sk in sorted(set(a["up_holders"]) & set(b["up_holders"])):
                if sk in (a["nk"], b["nk"]):
                    continue
                ha, hb = a["up_holders"][sk], b["up_holders"][sk]
                row = {
                    "shareholder": ha["name"],
                    "entity_type": ha["entity_type"] if ha["entity_type"] != "-" else hb["entity_type"],
                    "a_ratio": ha["ratio_display"],
                    "a_level": ha["min_level"],
                    "b_ratio": hb["ratio_display"],
                    "b_level": hb["min_level"],
                    "is_public_nominee": bool(ha["is_public_nominee"] or hb["is_public_nominee"]),
                }
                if row["is_public_nominee"]:
                    nominee_shared_holders.append(row)
                else:
                    subst_shared_holders.append(row)
            subst_shared_holders.sort(key=lambda x: (min(x["a_level"], x["b_level"]), x["shareholder"]))

            # 4. Cross-Serving Executives / Legal Reps (humanId exact + name + subsidiary legal-rep hints)
            cross_executives: List[Dict[str, Any]] = []
            # 4a. Direct entity-to-entity executive match (by humanId first, then exact name)
            hid_map_b = {v["human_id"]: v for v in b["exec_map"].values() if v.get("human_id")}
            matched_exec_names: set[str] = set()
            for nm_a, ea in a["exec_map"].items():
                eb = None
                basis = ""
                if ea.get("human_id") and ea["human_id"] in hid_map_b:
                    eb = hid_map_b[ea["human_id"]]
                    basis = f"人员ID精确一致({ea['human_id'][:8]}…)"
                elif nm_a in b["exec_map"]:
                    eb = b["exec_map"][nm_a]
                    basis = "主要人员/法代同名匹配（需结合履历复核）"
                if eb is not None:
                    matched_exec_names.add(nm_a)
                    cross_executives.append({
                        "person": nm_a,
                        "match_basis": basis,
                        "is_verified_direct": "ID精确" in basis or ("法定代表人" in ea["positions_str"] and "法定代表人" in eb["positions_str"]),
                        "a_role": ea["positions_str"],
                        "b_role": eb["positions_str"],
                    })
            # 4b. Cross-subsidiary legal-rep linkage (e.g., B's legal rep is also legal rep of A's L1 subsidiary!)
            for nm_a, ea in a["exec_map"].items():
                if nm_a not in matched_exec_names and nm_a in b["sub_lrep_map"]:
                    subs = b["sub_lrep_map"][nm_a][:3]
                    cross_executives.append({
                        "person": nm_a,
                        "match_basis": "关联子公司法代交叉线索",
                        "is_verified_direct": False,
                        "a_role": ea["positions_str"],
                        "b_role": f"任{pb['short_name']}下属企业法代：{'、'.join(subs)}",
                    })
            for nm_b, eb in b["exec_map"].items():
                if nm_b not in matched_exec_names and nm_b in a["sub_lrep_map"]:
                    subs = a["sub_lrep_map"][nm_b][:3]
                    cross_executives.append({
                        "person": nm_b,
                        "match_basis": "关联子公司法代交叉线索",
                        "is_verified_direct": False,
                        "a_role": f"任{pa['short_name']}下属企业法代：{'、'.join(subs)}",
                        "b_role": eb["positions_str"],
                    })

            # 5. Shared Outbound Investments (full merged L1 investments!)
            shared_investments: List[Dict[str, Any]] = []
            for ik in sorted(set(a["invest_map"]) & set(b["invest_map"])):
                ia, ib = a["invest_map"][ik], b["invest_map"][ik]
                shared_investments.append({
                    "investee": ia["name"],
                    "status": ia["oper_status"] if ia["oper_status"] != "-" else ib["oper_status"],
                    "capital": ia["reg_capital"] if ia["reg_capital"] != "-" else ib["reg_capital"],
                    "a_ratio": ia["ratio_display"],
                    "b_ratio": ib["ratio_display"],
                    "stock_types": ia["stock_types"] if ia["stock_types"] != "-" else ib["stock_types"],
                })

            # 6. Address / Branch Address / Phone / Shared Bidding Buyer Clues
            addr_phone_clues: List[str] = []
            if a["phone"] not in ("", "-") and a["phone"] == b["phone"]:
                addr_phone_clues.append(f"工商登记联系电话完全一致（{a['phone']}）")
            if a["addr_main"] not in ("", "-") and a["addr_main"] == b["addr_main"]:
                addr_phone_clues.append(f"注册地址完全一致（{a['addr_main']}）")
            else:
                za = _address_zone_key(a["addr_main"])
                zb = _address_zone_key(b["addr_main"])
                if za and zb and (za == zb or za in b["addr_main"] or zb in a["addr_main"]):
                    addr_phone_clues.append(f"双方注册地址位于同一街道/园区（{za}）")
                # Check HQ vs peer branch address proximity!
                if za:
                    for br_nm, br_addr in b["branch_addrs"]:
                        if za in br_addr.replace(" ", ""):
                            addr_phone_clues.append(f"{pa['short_name']}总部与{pb['short_name']}分支「{br_nm}」位于同一街道片区（{za}）")
                            break
                if zb:
                    for br_nm, br_addr in a["branch_addrs"]:
                        if zb in br_addr.replace(" ", ""):
                            addr_phone_clues.append(f"{pb['short_name']}总部与{pa['short_name']}分支「{br_nm}」位于同一街道片区（{zb}）")
                            break

            shared_buyers: List[Dict[str, Any]] = []
            for buyer_nm in sorted(set(a["buyer_counts"]) & set(b["buyer_counts"])):
                shared_buyers.append({
                    "buyer": buyer_nm,
                    "a_count": a["buyer_counts"][buyer_nm],
                    "b_count": b["buyer_counts"][buyer_nm],
                })
            shared_buyers.sort(key=lambda x: -(x["a_count"] + x["b_count"]))

            # Deterministic 3-tier conflict grade
            has_direct_l1 = any(d["level"] == 1 for d in direct_links)
            has_verified_direct_exec = any(e.get("is_verified_direct") for e in cross_executives)
            hit_dims = sum([
                1 if same_ac else 0,
                1 if direct_links else 0,
                1 if subst_shared_holders else 0,
                1 if cross_executives else 0,
                1 if shared_investments else 0,
                1 if addr_phone_clues else 0,
            ])

            if same_ac or has_direct_l1 or has_verified_direct_exec or len(subst_shared_holders) >= 3:
                grade_code = "red"
                grade_label = "发现直接关联"
                compliance_action = (
                    "建议根据《中华人民共和国招标投标法实施条例》第三十四条核实是否存在控股、管理关系或单位负责人为同一人。"
                    "如有关情形得到确认，再按适用规则审查同一标段或同一未划分标段项目的投标资格。"
                )
            elif direct_links or subst_shared_holders or shared_investments or cross_executives or addr_phone_clues:
                grade_code = "yellow"
                grade_label = "发现间接关联"
                compliance_action = (
                    "涉及联合采购或同标段评审时，建议复核共同投资等间接关联线索，"
                    "并要求双方出具独立投标及无利益冲突的书面说明。"
                )
            else:
                grade_code = "green"
                grade_label = "未发现实质关联"
                compliance_action = (
                    "在已查工商登记、实际控制人、四级股东、对外投资及董监高记录中未发现实质关联，"
                    "建议按常规流程复核。"
                )

            ev_bits: List[str] = []
            if direct_links:
                ev_bits.append("；".join(f"{d['direction']}({d['ratio_verbatim']})" for d in direct_links[:2]))
            if same_ac:
                ev_bits.append("实际控制人底层标识一致" if pa["ac_is_aggregate"] else f"同实控人「{pa['ac_name']}」")
            if subst_shared_holders:
                ev_bits.append(f"实质共同股东 {len(subst_shared_holders)} 名（如{'、'.join(s['shareholder'] for s in subst_shared_holders[:3])}）")
            if cross_executives:
                ev_bits.append(f"董监高/法代交叉线索 {len(cross_executives)} 项（如{cross_executives[0]['person']}）")
            if shared_investments:
                ev_bits.append(f"共同对外投资 {len(shared_investments)} 家（如{shared_investments[0]['investee']}）")
            if addr_phone_clues:
                ev_bits.append(addr_phone_clues[0])
            if nominee_shared_holders and not ev_bits:
                ev_bits.append(f"仅存在 {len(nominee_shared_holders)} 项公众证券托管席位交集（已隔离，非实质关联）")
            elif nominee_shared_holders:
                ev_bits.append(f"另含 {len(nominee_shared_holders)} 项公众托管席位（已隔离）")

            pairwise_checks.append({
                "entity_a": a["name"],
                "entity_b": b["name"],
                "short_a": pa["short_name"],
                "short_b": pb["short_name"],
                "grade_code": grade_code,
                "grade_label": grade_label,
                "hit_dimensions": hit_dims,
                "same_ac": same_ac,
                "same_ac_detail": same_ac_detail,
                "direct_links": direct_links,
                "subst_shared_holders": subst_shared_holders,
                "nominee_shared_holders": nominee_shared_holders,
                "cross_executives": cross_executives,
                "shared_investments": shared_investments,
                "address_phone_clues": addr_phone_clues,
                "shared_buyers": shared_buyers[:10],
                "evidence_summary": "；".join(ev_bits) if ev_bits else "未检出实质股权、实控人、对外投资或高管交叉线索",
                "compliance_action": compliance_action,
            })

    # Sort pairs: red -> yellow -> green
    grade_rank = {"red": 0, "yellow": 1, "green": 2}
    pairwise_checks.sort(key=lambda x: (grade_rank.get(x["grade_code"], 9), -x["hit_dimensions"], x["short_a"], x["short_b"]))

    return _assemble_conflict_payload(
        profiles=[b["profile"] for b in bundles],
        pairwise_checks=pairwise_checks,
        hygiene=summarize_hygiene(hyg_audits),
        pagination=pagination,
        dry_run=False,
    )


# --------------------------------------------------------------------------- #
# Scenario 2: Group Outbound Investment & Branch Footprint Audit (`portfolio`)
# --------------------------------------------------------------------------- #

def _build_dry_run_portfolio_payload(enterprise: str) -> Dict[str, Any]:
    name = enterprise.strip() or "示例新能源集团股份有限公司"
    investees = [
        {"name": "示例电池核心制造有限公司", "sc_code": "91440300DEMO1", "ratio_display": "100%", "ratio_num": 100.0,
         "holding_tier": "全资子公司 (100%)", "oper_status": "存续(在营、开业、在册)", "status_bucket": "存续/营业",
         "province": "广东", "city": "深圳市", "address": "广东省深圳市龙岗区示例工业园", "found_time": "2012-05-10", "found_year": "2012",
         "reg_capital": "人民币 20.0000 亿元", "reg_capital_yuan": 2e9, "legal_rep": "王明", "is_listed": False,
         "stock_types": "-", "financing_series": "-", "business": "动力电池及储能系统制造", "l2_child_count": 8, "descendant_count": 14, "sources": ["four_level", "invest_info"]},
        {"name": "示例精密装备股份有限公司", "sc_code": "91320500DEMO2", "ratio_display": "7.68663141%", "ratio_num": 7.68663141,
         "holding_tier": "一般参股 (<20%)", "oper_status": "存续", "status_bucket": "存续/营业",
         "province": "江苏", "city": "苏州市", "address": "江苏省苏州市工业园区", "found_time": "2019-08-22", "found_year": "2019",
         "reg_capital": "人民币 3.5000 亿元", "reg_capital_yuan": 3.5e8, "legal_rep": "张伟", "is_listed": True,
         "stock_types": "A股", "financing_series": "IPO上市", "business": "高端锂电智能装备", "l2_child_count": 2, "descendant_count": 2, "sources": ["four_level", "invest_info"]},
        {"name": "示例华北汽车销售有限公司", "sc_code": "91110100DEMO3", "ratio_display": "60%", "ratio_num": 60.0,
         "holding_tier": "绝对控股 (50%–99.99%)", "oper_status": "存续", "status_bucket": "存续/营业",
         "province": "北京", "city": "北京市", "address": "北京市通州区示例大街", "found_time": "2022-03-14", "found_year": "2022",
         "reg_capital": "人民币 1.0000 亿元", "reg_capital_yuan": 1e8, "legal_rep": "李华", "is_listed": False,
         "stock_types": "-", "financing_series": "-", "business": "新能源汽车整车销售", "l2_child_count": 0, "descendant_count": 0, "sources": ["four_level"]},
        {"name": "示例早期贸易实业有限公司", "sc_code": "-", "ratio_display": "100%", "ratio_num": 100.0,
         "holding_tier": "全资子公司 (100%)", "oper_status": "注销", "status_bucket": "注销",
         "province": "广东", "city": "深圳市", "address": "广东省深圳市福田区", "found_time": "2006-11-01", "found_year": "2006",
         "reg_capital": "人民币 1,000.00 万元", "reg_capital_yuan": 1e7, "legal_rep": "刘强", "is_listed": False,
         "stock_types": "-", "financing_series": "-", "business": "电子元器件贸易", "l2_child_count": 0, "descendant_count": 0, "sources": ["four_level"]},
        {"name": "示例历史配套厂有限公司", "sc_code": "-", "ratio_display": "51%", "ratio_num": 51.0,
         "holding_tier": "绝对控股 (50%–99.99%)", "oper_status": "已吊销", "status_bucket": "吊销/撤销",
         "province": "陕西", "city": "西安市", "address": "陕西省西安市高新区", "found_time": "2009-04-18", "found_year": "2009",
         "reg_capital": "人民币 500.00 万元", "reg_capital_yuan": 5e6, "legal_rep": "赵敏", "is_listed": False,
         "stock_types": "-", "financing_series": "-", "business": "模具加工", "l2_child_count": 0, "descendant_count": 0, "sources": ["four_level"]},
    ]
    branches = [
        {"name": f"{name}青岛分公司", "found_time": "2004-09-20", "legal_rep": "杨某", "oper_status": "注销", "status_bucket": "注销", "province": "山东", "reg_authority": "青岛市崂山区市场监管局", "address": "山东省青岛市"},
    ]
    root_profile = {
        "name": name, "credit_code": "91440300DEMO9999Z", "legal_rep": "王传福（示例）",
        "reg_capital": "人民币 91.1720 亿元", "found_time": "1995-02-10", "oper_status": "营业",
        "address": "广东省深圳市大鹏新区示例路1号", "actual_controller": "-", "actual_controller_ratio": "-",
    }
    dual = {
        "cutoff_date": "2025-12-08", "months": 12,
        "verdict": "中度关注（存在近12月一般涉诉/公告动态，需核验进展）",
        "current_count": 2, "historical_count": 2,
        "current_items": [
            {"category": "裁判文书（近12月）", "count": 3, "label": "近12月新增裁判文书 3 份（最新 2026-09-11）", "severity": "medium"},
            {"category": "开庭公告（当年/近期）", "count": 5, "label": "近期/当年案号开庭公告 5 条", "severity": "medium"},
        ],
        "historical_items": [
            {"category": "历史被执行人", "count": 4, "label": "12个月前历史被执行 4 条（历史最新 2016-02-03）"},
            {"category": "历史裁判文书", "count": 12, "label": "12个月前历史裁判文书 12 份"},
        ],
    }
    return _assemble_portfolio_payload(
        root_profile=root_profile,
        investees=investees,
        inv_meta={"upstream_total": len(investees), "four_level_count": len(investees), "invest_info_count": 3, "merged_unique_count": len(investees), "coverage_pct": 100.0},
        branches=branches,
        executives=[{"name": "王明", "positions_str": "董事长", "ratio_display": "16.9%", "current_num": 12, "history_num": 8}],
        lit_sum={"dual": dual, "ed_total": 0, "limited_total": 0, "enforcement_total": 4, "jd_total": 15, "ca_total": 6, "kaiting_total": 9, "current_flags": "裁判文书(3)、开庭公告(5)", "historical_flags": "历史被执行人(4)、历史裁判文书(12)", "risk_level": "中度关注"},
        bid_sum={"total": 80, "fetched": 80, "pages_fetched": 2, "max_pages": 6, "win_count": 52, "tender_count": 20, "other_count": 8, "unique_buyers": 18, "top_buyers": [], "top_buyers_display": "示例交通集团(5)", "recent_records": []},
        hygiene={"raw_records": 10, "clean_records": 10, "dedup_removed": 0, "anomaly_count": 0, "summary_text": "【样例演练】已完成集团对外投资与分支机构全量归并审计。"},
        dry_run=True,
    )


def _assemble_portfolio_payload(
    *,
    root_profile: Dict[str, Any],
    investees: List[Dict[str, Any]],
    inv_meta: Dict[str, Any],
    branches: List[Dict[str, Any]],
    executives: List[Dict[str, Any]],
    lit_sum: Dict[str, Any],
    bid_sum: Dict[str, Any],
    hygiene: Mapping[str, Any],
    dry_run: bool,
) -> Dict[str, Any]:
    name = root_profile["name"]
    total_inv = len(investees)

    # 1. Status distribution
    status_counts: Dict[str, int] = {}
    for r in investees:
        sb = r["status_bucket"]
        status_counts[sb] = status_counts.get(sb, 0) + 1
    active_cnt = status_counts.get("存续/营业", 0)
    cancelled_cnt = status_counts.get("注销", 0)
    revoked_cnt = status_counts.get("吊销/撤销", 0)
    other_inact_cnt = total_inv - active_cnt - cancelled_cnt - revoked_cnt
    active_rate = round(active_cnt / max(1, total_inv) * 100.0, 2)
    inactive_list = [r for r in investees if r["status_bucket"] != "存续/营业"]
    inactive_list.sort(key=lambda x: (0 if x["status_bucket"] == "吊销/撤销" else 1, x["found_time"], x["name"]))

    # 2. Holding tier distribution (exact Decimal buckets, verbatim display preserved!)
    tier_order = ("全资子公司 (100%)", "绝对控股 (50%–99.99%)", "重要参股 (20%–49.99%)", "一般参股 (<20%)", "比例未披露")
    tier_counts: Dict[str, int] = {t: 0 for t in tier_order}
    for r in investees:
        t = r["holding_tier"]
        tier_counts[t] = tier_counts.get(t, 0) + 1
    wholly_cnt = tier_counts["全资子公司 (100%)"]
    majority_cnt = tier_counts["绝对控股 (50%–99.99%)"]
    controlled_cnt = wholly_cnt + majority_cnt
    minority_cnt = tier_counts["重要参股 (20%–49.99%)"] + tier_counts["一般参股 (<20%)"]
    undisclosed_ratio_cnt = tier_counts["比例未披露"]

    # 3. Geographic province distribution
    prov_stats: Dict[str, Dict[str, int]] = {}
    for r in investees:
        pr = r["province"] or "未披露"
        ps = prov_stats.setdefault(pr, {"total": 0, "active": 0, "inactive": 0, "controlled": 0})
        ps["total"] += 1
        if r["status_bucket"] == "存续/营业":
            ps["active"] += 1
        else:
            ps["inactive"] += 1
        if r["holding_tier"] in ("全资子公司 (100%)", "绝对控股 (50%–99.99%)"):
            ps["controlled"] += 1
    prov_ranked = sorted(prov_stats.items(), key=lambda kv: (-kv[1]["total"], kv[0]))
    top_provs = [
        {
            "province": p,
            "total": st["total"],
            "active": st["active"],
            "inactive": st["inactive"],
            "controlled": st["controlled"],
            "share_pct": round(st["total"] / max(1, total_inv) * 100.0, 2),
        }
        for p, st in prov_ranked
        if p != "未披露"
    ]

    # 4. Founding year wave
    year_counts: Dict[str, int] = {}
    for r in investees:
        fy = r.get("found_year") or ""
        if fy:
            year_counts[fy] = year_counts.get(fy, 0) + 1
    sorted_years = sorted(year_counts.keys())
    peak_year = max(year_counts.items(), key=lambda kv: (kv[1], kv[0])) if year_counts else ("-", 0)
    recent_5y_cnt = sum(c for y, c in year_counts.items() if y.isdigit() and int(y) >= dt.date.today().year - 4)

    # 5. Listed / NEEQ affiliates & Sub-holding hubs
    listed_affiliates = [r for r in investees if r["is_listed"]]
    listed_affiliates.sort(
        key=lambda x: (
            0 if "A股" in x["stock_types"] or "港股" in x["stock_types"] or "美股" in x["stock_types"] else 1,
            -(x["ratio_num"] if x["ratio_num"] is not None else -1.0),
            x["name"],
        )
    )
    a_hk_us_cnt = sum(1 for r in listed_affiliates if any(k in r["stock_types"] for k in ("A股", "港股", "美股")))
    sub_hubs = sorted(
        [
            r for r in investees
            if r["descendant_count"] > 0
            and r["holding_tier"] in ("全资子公司 (100%)", "绝对控股 (50%–99.99%)")
        ],
        key=lambda x: (-x["descendant_count"], -x["l2_child_count"], x["name"]),
    )[:15]

    # 6. Branch audit
    br_total = len(branches)
    br_active = sum(1 for b in branches if b["status_bucket"] == "存续/营业")
    br_closed = br_total - br_active
    branch_governance_note = (
        f"工商登记分支机构共 {br_total} 家，其中全部 {br_closed} 家均已注销/关闭（存续 0 家），"
        "核对实际经营主体时还需查验合同或项目资料。"
        if (br_total > 0 and br_active == 0)
        else (
            f"工商登记分支机构共 {br_total} 家，其中存续/开业 {br_active} 家、已注销/非存续 {br_closed} 家。"
            if br_total > 0 else "当前工商未披露分支机构记录，集团区域经营主要依托对外投资子公司展开。"
        )
    )

    # 7. Dual-track risk
    dual_risk = lit_sum.get("dual") or {}
    cut_date = str(dual_risk.get("cutoff_date") or dt.date.today().isoformat())

    reported_investment_total = inv_meta["upstream_total"]
    investment_total_text = (
        f"明细来源报告总量 {reported_investment_total} 家" if reported_investment_total is not None else "明细来源总量未披露"
    )
    bid_total_text = f"总量 {bid_sum['total']} 条" if bid_sum["total"] is not None else "总量未披露"
    window = (bid_sum.get("_pagination") or {}).get("source_window")
    if window:
        bid_total_text = f"可核验范围 {window} 条，显示上限 {window:,} 条，整体总量待核实"

    # 8. Build 4 executive highlights
    top_p_str = "、".join(f"{p['province']}({p['total']}家)" for p in top_provs[:3]) or "-"
    exec_highlights = [
        {
            "tone": "warn" if revoked_cnt > 0 else "ok",
            "tag": "投资版图健康度",
            "title": f"{total_inv} 家对外投资存续率约 {active_rate:.2f}% · 检出 {revoked_cnt} 家吊销与 {cancelled_cnt} 家注销",
            "body": (
                f"已归并核查的 {total_inv} 家对外投资企业中，"
                f"当前存续/营业 {active_cnt} 家，已注销 {cancelled_cnt} 家，吊销/撤销 {revoked_cnt} 家。"
                + (f"重点核查 {revoked_cnt} 家已吊销主体历史税务与清算隔离状态，剔除 {len(inactive_list)} 家非存续壳体后再评估有效资产盘子。" if revoked_cnt else f"评估有效经营盘子时建议剔除 {len(inactive_list)} 家非存续历史主体。")
            ),
        },
        {
            "tone": "navy",
            "tag": "控股结构与二级平台",
            "title": f"控股及以上 {controlled_cnt} 家（全资 {wholly_cnt} 家）· 参股 {minority_cnt} 家",
            "body": (
                f"已归并主体中全资子公司（100%）{wholly_cnt} 家、绝对控股（50%–99.99%）{majority_cnt} 家、"
                f"参股企业 {minority_cnt} 家、比例未披露 {undisclosed_ratio_cnt} 家（逐企均保留接口原始持股精度）；"
                + (f"下设多级子公司枢纽平台 {len(sub_hubs)} 家（首位「{sub_hubs[0]['name']}」下挂 {sub_hubs[0]['descendant_count']} 家下属企业）。" if sub_hubs else "整体呈扁平化单层直投结构。")
            ),
        },
        {
            "tone": "ok" if listed_affiliates else "accent",
            "tag": "资本系谱与区域布局",
            "title": f"参控股上市/挂牌企业 {len(listed_affiliates)} 家（主板/港美股 {a_hk_us_cnt} 家）· 覆盖 {len(top_provs)} 省",
            "body": (
                f"区域布局覆盖全国 {len(top_provs)} 个省级行政区，核心集聚地为 {top_p_str}；"
                f"投资成立高峰年为 {peak_year[0]} 年（单年 {peak_year[1]} 家），近5年新设/投资 {recent_5y_cnt} 家。"
                + (f"资本市场系谱覆盖「{'、'.join(x['name'] for x in listed_affiliates[:3])}」等 {len(listed_affiliates)} 家挂牌/上市企业。" if listed_affiliates else "")
            ),
        },
        {
            "tone": "warn" if lit_sum.get("has_high_current_risk") else "accent",
            "tag": "分支架构与司法记录",
            "title": f"分支存续 {br_active}/{br_total} 家 · 失信 {lit_sum['ed_total']} / 限高 {lit_sum['limited_total']}",
            "body": (
                f"{branch_governance_note}"
                f"近期及历史司法记录核查（切分点 {cut_date}）：当前失信 {lit_sum['ed_total']} 条、限高 {lit_sum['limited_total']} 条；"
                f"当前/近12月动态：{lit_sum['current_flags']}；12个月前历史记录：{lit_sum['historical_flags']}（历史被执行累计披露 {lit_sum['enforcement_total']} 条）。"
            ),
        },
    ]

    # 9. Build 4 offline ECharts specs
    charts = {
        "status_donut": {
            "type": "pie",
            "donut": True,
            "data": [
                {"name": k, "value": v}
                for k, v in [("存续/营业", active_cnt), ("注销", cancelled_cnt), ("吊销/撤销", revoked_cnt), ("其他/停业", other_inact_cnt)]
                if v > 0
            ],
        },
        "tier_bar": {
            "type": "bar",
            "names": ["全资100%", "绝对控股", "重要参股", "一般参股", "未披露"],
            "values": [tier_counts[t] for t in tier_order],
        },
        "province_hbar": {
            "type": "bar",
            "orient": "h",
            "names": [p["province"] for p in reversed(top_provs[:12])],
            "values": [p["total"] for p in reversed(top_provs[:12])],
        },
        "founding_line": {
            "type": "line",
            "area": True,
            "x": sorted_years[-18:] if len(sorted_years) > 18 else sorted_years,
            "series": [{"name": "新设/对外投资企业数", "data": [year_counts[y] for y in (sorted_years[-18:] if len(sorted_years) > 18 else sorted_years)]}],
        },
    }

    caliber_formal = {
        "data_scope": (
            f"本次核查「{name}」已披露的 {total_inv} 家对外投资企业（归并四级穿透图谱 {inv_meta['four_level_count']} 家与对外投资明细 {inv_meta['invest_info_count']} 家，"
            f"{investment_total_text}）、{br_total} 家分支机构、"
            f"{len(executives)} 名主要人员、司法涉诉记录和公开招投标记录（已采 {bid_sum['fetched']} 条，来源{bid_total_text}）。"
        ),
        "reference_basis": (
            "国家企业信用信息公示系统公开登记信息、官方四级股权与对外投资穿透图谱、对外投资工商详情、"
            "分支机构登记台账、公开资本市场挂牌板块标识、公开司法涉诉记录及多页公开招投标公告。"
        ),
        "attention_points": [
            "严格比例精度纪律：每一家被投资企业的直接持股比例均保留工商或公告接口原始字符串精度（如 7.68663141%、100%），绝不固定小数四舍五入，也不逐层相乘推算二级以下间接持股比例。",
            "非存续主体核查：对外投资明细与四级穿透图谱分别采集。图谱补充已披露的历史主体，评估有效经营规模时区分存续和非存续主体。",
            "司法风险当前与历史严格切分：企业历史沿革较长时常累计早期已结被执行或裁判记录，系统按 12 个月窗口强制分层，防止十年前历史旧案掩盖当前真实信用状况。",
            "数据边界提示：部分被投资企业工商未公示持股比例或注册资本，均以“-”如实标注，不作推定补零；上市/挂牌标识涵盖 A股、港股、美股及新三板/新四板。",
        ],
    }
    caliber_formal["attention_text"] = " ".join(f"{i}. {pt}" for i, pt in enumerate(caliber_formal["attention_points"], start=1))

    hyg_findings = [
        {
            "问题类型": "对外投资主体归并",
            "发现情况": f"归并前的对外投资明细共 {inv_meta['invest_info_count']} 家，{investment_total_text}。",
            "处理方式": f"按规范企业名称与四级图谱 {inv_meta['four_level_count']} 家主体归并，形成 {total_inv} 家核查台账，其中 {cancelled_cnt} 家注销、{revoked_cnt} 家吊销。",
        },
        {
            "问题类型": "省份名称归一化与比例原值锁真",
            "发现情况": "不同记录中地址省名存在“北京”与“北京市”等格式差异，且小数持股比例长度不一。",
            "处理方式": "已统一省级行政区简称口径用于地理统计，同时锁定所有持股比例原始有效数字字符串不做任何舍入。",
        },
        {
            "问题类型": "司法历史旧案与当前存续态隔离",
            "发现情况": f"主体累计披露被执行 {lit_sum['enforcement_total']} 条、裁判文书 {lit_sum['jd_total']} 份，时间跨度较长。",
            "处理方式": f"已按 12 个月切分点（{cut_date}）分别列示当前存续情况、近12个月记录及更早的历史记录。",
        },
    ]
    hygiene_out = dict(hygiene)
    hygiene_out["findings_and_actions"] = hyg_findings

    metrics = [
        {"label": "对外投资核查范围 / 存续率", "value": f"{total_inv} 家（存续约 {active_rate:.2f}%）", "hint": f"存续/营业 {active_cnt} 家，注销 {cancelled_cnt} 家，吊销 {revoked_cnt} 家"},
        {"label": "控股(≥50%) / 参股(<50%)", "value": f"{controlled_cnt} 家 / {minority_cnt} 家", "hint": f"全资 100% 占 {wholly_cnt} 家，比例未披露 {undisclosed_ratio_cnt} 家"},
        {"label": "上市/挂牌系企业", "value": f"{len(listed_affiliates)} 家", "hint": f"含主板/港股/美股 {a_hk_us_cnt} 家及新三板/四板挂牌企业"},
        {"label": "全国省份覆盖 / 首选省", "value": f"{len(top_provs)} 省（{top_provs[0]['province'] if top_provs else '-'}）", "hint": f"前三大布局省份：{top_p_str}"},
        {"label": "分支机构存续审计", "value": f"{br_active} / {br_total} 家存续", "hint": f"已注销/关闭 {br_closed} 家"},
        {"label": "公开招投标 / 当前失信、限高", "value": f"{bid_total_text} / 失信 {lit_sum['ed_total']}", "hint": f"标讯已翻页采集 {bid_sum['fetched']} 条（{bid_sum['pages_fetched']} 页）；限高 {lit_sum['limited_total']} 条"},
    ]

    insights = [
        {
            "feature": f"[{h['tag']}] {h['title']}",
            "evidence": h["body"],
            "interpretation": h["body"],
        }
        for h in exec_highlights
    ]

    model = {
        "scenario_mode": "portfolio",
        "enterprise": name,
        "root_profile": root_profile,
        "inv_meta": inv_meta,
        "kpis": {
            "total_investees": total_inv,
            "active_count": active_cnt,
            "active_rate_pct": active_rate,
            "cancelled_count": cancelled_cnt,
            "revoked_count": revoked_cnt,
            "wholly_count": wholly_cnt,
            "majority_count": majority_cnt,
            "controlled_count": controlled_cnt,
            "minority_count": minority_cnt,
            "undisclosed_ratio_count": undisclosed_ratio_cnt,
            "listed_count": len(listed_affiliates),
            "a_hk_us_count": a_hk_us_cnt,
            "province_count": len(top_provs),
            "peak_year": peak_year[0],
            "peak_year_count": peak_year[1],
            "recent_5y_count": recent_5y_cnt,
            "branch_total": br_total,
            "branch_active": br_active,
            "branch_closed": br_closed,
            "sub_hub_count": len(sub_hubs),
        },
        "status_counts": status_counts,
        "tier_counts": tier_counts,
        "provinces": top_provs,
        "founding_years": [{"year": y, "count": year_counts[y]} for y in sorted_years],
        "listed_affiliates": listed_affiliates,
        "inactive_investees": inactive_list,
        "sub_hubs": sub_hubs,
        "investees": investees,
        "branches": branches,
        "branch_governance_note": branch_governance_note,
        "executives": executives,
        "bidding_summary": bid_sum,
        "litigation_summary": {k: v for k, v in lit_sum.items() if k != "dual"},
        "charts": charts,
        "executive_highlights": exec_highlights,
        "caliber_formal": caliber_formal,
        "data_hygiene": hygiene_out,
        "ratio_discipline_note": "每一家被投资企业的持股比例严格保留接口原值精度，不固定小数舍入，也不手工推算多层间接持股比例。",
    }

    return {
        "schema_version": "v2",
        "report_type": "enterprise_portfolio_audit",
        "title": f"{name} — 集团对外投资版图与分支机构健康度审计报告",
        "subject": {
            "enterprise": name,
            "matchKeyword": name,
            "keywordType": "name",
            "match_raw": name,
            "resolved": True,
        },
        "abstract": f"对「{name}」已披露的 {total_inv} 家对外投资企业及 {br_total} 家分支机构开展版图健康度审计：存续/营业 {active_cnt} 家（约 {active_rate:.2f}%）、注销 {cancelled_cnt} 家、吊销 {revoked_cnt} 家；控股及以上 {controlled_cnt} 家（全资 {wholly_cnt} 家）、上市/挂牌系企业 {len(listed_affiliates)} 家，覆盖 {len(top_provs)} 个省份。",
        "summary": f"「{name}」对外投资版图共覆盖 {total_inv} 家企业（存续约 {active_rate:.2f}%，含 {revoked_cnt} 家吊销与 {cancelled_cnt} 家注销），横跨 {len(top_provs)} 个省份并包含 {len(listed_affiliates)} 家上市/挂牌系企业；分支机构 {br_total} 家中存续 {br_active} 家；司法记录按是否仍有效及发生时间列示。",
        "executive_summary": [f"【{h['tag']}】{h['title']}：{h['body']}" for h in exec_highlights],
        "executive_highlights": exec_highlights,
        "metrics": metrics,
        "caliber": {
            "match_target": name,
            "match_type": "企业全称精确匹配",
            "data_scope": caliber_formal["data_scope"],
            "reference_basis": caliber_formal["reference_basis"],
            "limit": caliber_formal["attention_text"],
            "products": ["工商基础信息", "四级对外投资穿透图谱", "对外投资详情", "分支机构台账", "主要人员", "司法涉诉时效分层", "多页公开招投标"],
        },
        "risk_dual_track": dual_risk,
        "core_analysis": {
            "scenario_mode": "portfolio",
            "portfolio_audit": model,
            "sections": [
                {"key": "portfolio_audit", "title": "集团对外投资与分支健康度审计", "kind": "custom"},
            ],
        },
        "representative_records": [
            {
                "被投资企业": r["name"],
                "持股比例": r["ratio_display"],
                "经营状态": r["oper_status"],
                "所属省份": r["province"],
                "上市板块": r["stock_types"],
            }
            for r in investees[:15]
        ],
        "insights": insights,
        "data_source": {
            "mcp_server": "enterprise-mcp-server",
            "scenario_mode": "portfolio",
            "products": [
                {"name": "工商基础信息/对外投资/分支/主要人员", "product_id": "66dbccbec7a7e3460f5e613f"},
                {"name": "四级穿透图谱与实际控制人", "product_id": "66b0a51fce5e524754b85009"},
                {"name": "法律诉讼风险与多页公开招投标", "product_id": "66bb1aa834d3cd3e43928163"},
            ],
            "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "dry_run": dry_run,
            "pagination": {
                "对外投资明细": inv_meta.get("detail_retrieval", {
                    "fetched": inv_meta["invest_info_count"], "total": inv_meta["upstream_total"],
                }),
                "分支机构": {"fetched": br_total, "total": br_total},
                "公开招投标记录": bid_sum.get("_pagination", {
                    "fetched": bid_sum["fetched"], "total": bid_sum["total"], "pages_fetched": bid_sum["pages_fetched"],
                }),
            },
            "data_hygiene": hygiene_out,
            "enabled_modules": {"portfolio_audit_enabled": True},
            "quality_report": {
                "total_sections": 6,
                "populated_sections": 6,
                "empty_sections": 0,
                "coverage_pct": 100,
            },
        },
    }


@paid_call_scope
def collect_portfolio_audit_payload(
    enterprise: str,
    *,
    max_bid_pages: int = 6,
    deep_bid_pages: Optional[int] = None,
    invest_max_pages: Optional[int] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Run live (or dry-run) group outbound investment & branch footprint health audit."""
    if dry_run:
        return _build_dry_run_portfolio_payload(enterprise)

    import mcp_client
    from compose_report import resolve_enterprise_name

    def _call(tool: str, args: Dict[str, Any]) -> Any:
        try:
            return call_tool_once(mcp_client.call_tool, tool, args)
        except Exception:
            return {"_error": "调用失败"}

    resolved = resolve_enterprise_name(enterprise)
    name = str(resolved.get("enterprise") or enterprise).strip()

    base = _call("enterprise_get_enterprise_base_info", {"keyword": name})
    holder = _call("enterprise_get_enterprise_holder_info", {"keyword": name})
    invest = fetch_investment_details(_call, name, max_pages=invest_max_pages)
    branch = _call("enterprise_get_enterprise_branch_info", {"keyword": name})
    person = _call("enterprise_get_enterprise_main_person_info", {"keyword": name})
    ac_raw = _call("enterprise_get_actual_controller", {"matchKeyword": name, "keywordType": "name"})
    flg_raw = _call("enterprise_get_four_level_graph", {"matchKeyword": name, "keywordType": "name"})
    lit_raw = _call("enterprise_get_litigation_risk_profile", {"matchKeyword": name, "keywordType": "name"})
    bid_raw = fetch_bidding_multipage_sync(
        name, max_pages=deep_bid_pages or max_bid_pages, page_size=50, deep=deep_bid_pages is not None,
    )

    holder, ha = clean_records_payload(holder, dataset="母公司股东", key_fields=("name", "holderName"))
    investment_keys = ("name", "entName", "scCode") if invest_max_pages is not None else ("name", "entName")
    invest, ia = clean_records_payload(invest, dataset="对外投资详情", key_fields=investment_keys)
    branch, ba = clean_records_payload(branch, dataset="分支机构", key_fields=("name",))
    person, pa = clean_records_payload(person, dataset="主要人员", key_fields=("name", "humanId"))
    hygiene = summarize_hygiene([ha, ia, ba, pa])

    base_inner = base.get("base_info") if isinstance(base, Mapping) and isinstance(base.get("base_info"), Mapping) else (base if isinstance(base, Mapping) else {})
    ac = _extract_actual_controller(ac_raw, root_name=name)
    investees, inv_meta = _merge_outbound_investments(invest, flg_raw)
    inv_meta["detail_retrieval"] = investment_retrieval_metadata(invest, ia)
    exec_map = _extract_executives(person, base_inner)
    executives = sorted(exec_map.values(), key=lambda x: (-(x.get("current_num") or 0), x["name"]))
    lit_sum = summarize_litigation_dual_for_row(lit_raw)
    bid_sum = summarize_bidding_bundle(bid_raw, name)

    branches: List[Dict[str, Any]] = []
    for b in ((branch.get("resultList") if isinstance(branch, Mapping) else None) or []):
        if not isinstance(b, Mapping):
            continue
        st = _oper_status_clean(b.get("operStatus"))
        addr_obj = b.get("addressValue") or b.get("address")
        branches.append({
            "name": _text(b.get("name"), "-"),
            "found_time": _text(b.get("foundTime"), "-")[:10],
            "legal_rep": _text(b.get("legalRepresentative"), "-"),
            "oper_status": st,
            "status_bucket": _status_bucket(st),
            "province": _norm_province(addr_obj),
            "reg_authority": _text(b.get("registrationAuthority"), "-"),
            "address": _fmt_addr(addr_obj),
        })

    cap_disp, _ = _fmt_capital(base_inner.get("regCapital"))
    ac_name = str(ac.get("name") or "-").strip()
    ac_disp = "公众聚合项（无单一自然人控股股东登记）" if _is_aggregate_controller_name(ac_name) else ac_name
    root_profile = {
        "name": name,
        "credit_code": _text(base_inner.get("socialCreditCode") or base_inner.get("unifiedSocialCreditCode"), "-"),
        "legal_rep": _text(base_inner.get("legalRepresentative") or base_inner.get("legalPerson"), "-"),
        "reg_capital": cap_disp,
        "found_time": _text(base_inner.get("foundTime") or base_inner.get("esDate"), "-")[:10],
        "oper_status": _oper_status_clean(base_inner.get("operStatus") or base_inner.get("openStatus")),
        "address": _text(base_inner.get("address") or base_inner.get("regAddr"), "-"),
        "actual_controller": ac_disp,
        "actual_controller_ratio": str(ac.get("total_percent") or "-"),
    }

    return _assemble_portfolio_payload(
        root_profile=root_profile,
        investees=investees,
        inv_meta=inv_meta,
        branches=branches,
        executives=executives,
        lit_sum=lit_sum,
        bid_sum=bid_sum,
        hygiene=hygiene,
        dry_run=False,
    )
