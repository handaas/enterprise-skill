#!/usr/bin/env python3
"""First-step MCP data hygiene (dedup, normalization, anomaly flags) for enterprise-skill."""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List, Mapping, Sequence, Tuple

_SENTINELS = {"", "-", "—", "--", "null", "none", "n/a", "暂无", "无", "未知"}


def norm_key(val: Any) -> str:
    if val in (None, ""):
        return ""
    s = str(val).strip().replace("（", "(").replace("）", ")").replace("　", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return "" if s.casefold() in _SENTINELS else s.casefold()


def clean_records_payload(
    payload: Any,
    *,
    dataset: str,
    key_fields: Sequence[str],
) -> Tuple[Any, Dict[str, Any]]:
    """Deduplicate list-carrying MCP payloads while preserving original envelope & ratio precision."""
    if not isinstance(payload, Mapping) and not isinstance(payload, list):
        return payload, {"dataset": dataset, "raw_count": 0, "dedup_removed": 0, "clean_count": 0, "anomaly_count": 0, "anomalies": []}

    list_key: str | None = None
    if isinstance(payload, list):
        rows = payload
    else:
        rows = []
        for k in ("resultList", "holderList", "investList", "branchList", "mainPersonList", "list", "items", "records", "data"):
            if isinstance(payload.get(k), list):
                list_key = k
                rows = payload[k]
                break
        if list_key is None:
            return payload, {"dataset": dataset, "raw_count": 0, "dedup_removed": 0, "clean_count": 0, "anomaly_count": 0, "anomalies": []}

    raw_count = 0
    dedup_removed = 0
    seen: set[Tuple[str, ...]] = set()
    cleaned: List[Any] = []
    anomalies: List[Dict[str, str]] = []
    now_year = dt.datetime.now().year

    for row in rows:
        if not isinstance(row, Mapping):
            continue
        raw_count += 1
        sig = tuple(norm_key(row.get(k)) for k in key_fields)
        if any(sig):
            if sig in seen:
                dedup_removed += 1
                continue
            seen.add(sig)

        # Check ratio / capital anomalies without mutating upstream exact precision
        for rk in ("ratio", "holdRatio", "percent", "investmentRatio"):
            rv = row.get(rk)
            if rv not in (None, "", "-"):
                m = re.search(r"-?\d+(?:\.\d+)?", str(rv))
                if m:
                    num = float(m.group(0))
                    if num < 0 or (num > 100 and "%" in str(rv)):
                        anomalies.append({"dataset": dataset, "item": str(row.get(key_fields[0]) or "-")[:32], "issue": f"持股比例越界({rv})"})
        for dk in ("foundTime", "esDate", "publishDate"):
            dv = row.get(dk)
            if isinstance(dv, str):
                dm = re.search(r"(\d{4})[-/.](\d{1,2})", dv)
                if dm:
                    y = int(dm.group(1))
                    if y < 1949 or y > now_year + 2:
                        anomalies.append({"dataset": dataset, "item": str(row.get(key_fields[0]) or "-")[:32], "issue": f"日期年份异常({dv})"})
        cleaned.append(dict(row))

    audit = {
        "dataset": dataset,
        "raw_count": raw_count,
        "dedup_removed": dedup_removed,
        "clean_count": len(cleaned),
        "anomaly_count": len(anomalies),
        "anomalies": anomalies[:8],
    }
    if isinstance(payload, list):
        return cleaned, audit
    out = dict(payload)
    out[list_key] = cleaned
    return out, audit


def summarize_hygiene(audits: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    raw_total = sum(int(a.get("raw_count") or 0) for a in audits)
    dedup_total = sum(int(a.get("dedup_removed") or 0) for a in audits)
    clean_total = sum(int(a.get("clean_count") or 0) for a in audits)
    anoms: List[Dict[str, str]] = []
    for a in audits:
        anoms.extend(a.get("anomalies") or [])
    parts = [f"核查工商原始明细 {raw_total} 条，清洗后有效 {clean_total} 条"]
    if dedup_total:
        parts.append(f"去重剔除 {dedup_total} 条")
    if anoms:
        parts.append(f"标注比例/日期异常 {len(anoms)} 处")
    return {
        "raw_records": raw_total,
        "dedup_removed": dedup_total,
        "clean_records": clean_total,
        "anomaly_count": len(anoms),
        "anomalies": anoms[:10],
        "datasets": [dict(a) for a in audits],
        "summary_text": "；".join(parts) + "。",
    }
