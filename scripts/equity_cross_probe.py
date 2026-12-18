#!/usr/bin/env python3
"""Cross-MCP deep probing helper for enterprise-skill (risk contagion & group bidding)."""
from __future__ import annotations

import asyncio
import contextlib
from contextvars import copy_context
from common import billing_unconfirmed, call_tool_once, record_tool_attempt
from equity_hygiene import norm_key
import json
import os
import re
import threading
import time
import pathlib
import sys
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence


# 单 MCP 闭环配置：生产环境严格仅连接当前 Skill 专属 MCP 服务（enterprise-mcp-server）；
# 仅在研发测试阶段显式设置 HANDAAS_ALLOW_EXPERIMENTAL_CROSS_MCP=1 时才允许跨源实验探查。
OWN_ENV_PREFIX = 'ENTERPRISE'
OWN_SERVER_DIR = 'enterprise-mcp-server'
SINGLE_MCP_ONLY = True
OWN_ALLOWED_TOOLS = frozenset(['enterprise_get_actual_controller', 'enterprise_get_bidding_info', 'enterprise_get_enterprise_base_info', 'enterprise_get_enterprise_branch_info', 'enterprise_get_enterprise_holder_info', 'enterprise_get_enterprise_invest_info', 'enterprise_get_enterprise_main_person_info', 'enterprise_get_four_level_graph', 'enterprise_get_keyword_search', 'enterprise_get_litigation_risk_profile'])
PRUNED_TOOLS = frozenset(['enterprise_risk_insight_score', 'risk_insight_consumption_restrictions', 'risk_insight_serious_violations'])


def _allow_experimental_cross_mcp() -> bool:
    return os.environ.get("HANDAAS_ALLOW_EXPERIMENTAL_CROSS_MCP", "").strip().lower() in ("1", "true", "yes")


def _is_placeholder(value: str) -> bool:
    t = (value or "").strip().lower()
    return not t or "your_" in t or "example" in t or t in {"todo", "xxx"}


def _find_repo_root() -> Optional[pathlib.Path]:
    env_root = os.environ.get("HANDAAS_MCP_SERVER_ROOT", "").strip()
    if env_root:
        p = pathlib.Path(env_root).expanduser()
        if p.exists():
            return p
    here = pathlib.Path(__file__).resolve()
    for parent in here.parents:
        cand = parent / "handaas-mcp-server"
        if cand.is_dir():
            return cand
    return None


def _get_own_connection() -> Optional[Dict[str, str]]:
    url = os.environ.get(f"{OWN_ENV_PREFIX}_MCP_URL", "").strip() or os.environ.get("HANDAAS_MCP_URL", "").strip()
    if url and not _is_placeholder(url):
        tok = os.environ.get(f"{OWN_ENV_PREFIX}_MCP_TOKEN", "").strip()
        return {"mode": "remote", "url": url, "token": tok}
    repo_root = _find_repo_root()
    if repo_root:
        spath = repo_root / OWN_SERVER_DIR / "server" / "mcp_server.py"
        if spath.is_file():
            return {"mode": "local", "server_path": str(spath)}
    return None


def _get_experimental_connection(domain: str) -> Optional[Dict[str, str]]:
    if not _allow_experimental_cross_mcp():
        return None
    raw_map = os.environ.get("HANDAAS_EXPERIMENTAL_CROSS_SERVERS", "").strip()
    if not raw_map:
        return None
    try:
        mapping = json.loads(raw_map)
    except Exception:
        return None
    cfg = mapping.get(domain) if isinstance(mapping, dict) else None
    if isinstance(cfg, dict):
        url = str(cfg.get("url") or "").strip()
        if url and not _is_placeholder(url):
            return {"mode": "remote", "url": url, "token": str(cfg.get("token") or "").strip()}
        sdir = str(cfg.get("server_dir") or "").strip()
        repo_root = _find_repo_root()
        if sdir and repo_root:
            spath = repo_root / sdir / "server" / "mcp_server.py"
            if spath.is_file():
                return {"mode": "local", "server_path": str(spath)}
    return None


def _get_connection(domain: str = "own") -> Optional[Dict[str, str]]:
    if domain in ("", "own", OWN_SERVER_DIR):
        return _get_own_connection()
    return _get_experimental_connection(domain)


def _resolve_wrapper_path() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parent / "mcp_server_wrapper.py"


def _env(*names: str) -> Optional[str]:
    for name in names:
        val = os.environ.get(name)
        if val and val.strip():
            return val.strip()
    return None

def _sys_exec() -> str:
    explicit = _env("HANDAAS_MCP_PYTHON")
    if explicit and pathlib.Path(explicit).expanduser().exists():
        return str(pathlib.Path(explicit).expanduser())
    for parent in [pathlib.Path(__file__).resolve().parents[2], pathlib.Path.home() / "Project"]:
        cand = parent / "handaas-mcp-server" / "mcp_env" / "bin" / "python"
        if cand.exists():
            return str(cand)
    return sys.executable


def _plain(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", by_alias=True)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def _extract_result(value: Any) -> Any:
    plain = _plain(value)
    if isinstance(plain, dict):
        if plain.get("isError") is True or plain.get("is_error") is True:
            return {"_error": "MCP tool returned an error"}
        sc = plain.get("structuredContent")
        if sc is not None:
            return sc
        content = plain.get("content")
        if isinstance(content, list):
            texts = [str(c.get("text")) for c in content if isinstance(c, dict) and isinstance(c.get("text"), str)]
            if len(texts) == 1:
                try:
                    return json.loads(texts[0])
                except (ValueError, TypeError):
                    return {"text": texts[0]}
            if texts:
                return {"text": "\n".join(texts)}
    return plain


def _as_res(res: Any) -> Any:
    if isinstance(res, dict) and "result" in res and len(res) <= 3:
        return res.get("result")
    return res


def _is_err(res: Any) -> bool:
    return not isinstance(res, dict) or "_error" in res


def _text(v: Any) -> str:
    return "" if v in (None, "", [], {}) else " ".join(str(v).split())


def _safe_int(v: Any) -> Optional[int]:
    if v in (None, "", "-", []) or isinstance(v, bool):
        return None
    try:
        return int(float(str(v).replace(",", "")))
    except (ValueError, TypeError):
        return None


DEFAULT_PRODUCT_QPS = 5.0

_TOOL_PRODUCT_IDS: Dict[str, tuple[str, ...]] = {
    "enterprise_get_bidding_info": ("66bf124bf134a4c21b4fc2fa",),
    "enterprise_get_litigation_risk_profile": ("66bb1aa834d3cd3e43928163",),
}


def _resolve_product_qps(default: float = DEFAULT_PRODUCT_QPS) -> float:
    raw = os.environ.get("HANDAAS_PRODUCT_QPS")
    if raw is None or not str(raw).strip():
        return default
    try:
        val = float(str(raw).strip())
    except ValueError:
        return default
    if val != val or val == float("inf") or val == float("-inf"):
        return default
    return val


def _product_keys_for_tool(tool: str) -> tuple[str, ...]:
    return _TOOL_PRODUCT_IDS.get(tool) or (tool,)


class _AsyncProductRateLimiter:
    """相同 product_id 的异步频率限制器（默认 5 QPS，不同商品互不阻塞）。"""

    def __init__(self, qps: Optional[float] = None) -> None:
        self._fixed_qps = qps
        self._lock = threading.Lock()
        self._next_allowed: Dict[str, float] = {}

    def _qps(self) -> float:
        return _resolve_product_qps() if self._fixed_qps is None else self._fixed_qps

    def _reserve_wait(self, product_ids: Sequence[str]) -> float:
        qps = self._qps()
        keys = tuple(dict.fromkeys(pid for pid in product_ids if pid))
        if qps <= 0 or not keys:
            return 0.0
        interval = 1.0 / qps
        with self._lock:
            now = time.monotonic()
            if len(self._next_allowed) > 1024:
                self._next_allowed = {k: v for k, v in self._next_allowed.items() if v > now}
            scheduled = max([now, *(self._next_allowed.get(k, now) for k in keys)])
            next_slot = scheduled + interval
            for k in keys:
                self._next_allowed[k] = next_slot
            return max(0.0, scheduled - now)

    async def acquire(self, *product_ids: str) -> float:
        wait = self._reserve_wait(product_ids)
        if wait > 0:
            await asyncio.sleep(wait)
        return wait

    def reset(self, product_id: Optional[str] = None) -> None:
        with self._lock:
            if product_id is None:
                self._next_allowed.clear()
            else:
                self._next_allowed.pop(product_id, None)


_PRODUCT_RATE_LIMITER = _AsyncProductRateLimiter()


import risk_time_split as _rts

from mcp_server_wrapper import local_stdio_env


def _make_sse_safe_http_client(httpx_mod: Any, **kwargs: Any) -> Any:
    """Create an httpx.AsyncClient whose SSE aiter_lines splits ONLY on CR/LF (immune to U+2028/U+2029)."""
    class _SseSafeAsyncClient(httpx_mod.AsyncClient):
        async def send(self, request: Any, *args: Any, **send_kwargs: Any) -> Any:
            resp = await super().send(request, *args, **send_kwargs)
            ctype = (resp.headers.get("content-type") or "").lower()
            if "text/event-stream" in ctype:
                orig_aiter_text = resp.aiter_text

                async def _safe_aiter_lines():
                    buf = ""
                    async for chunk in orig_aiter_text():
                        buf += chunk
                        start = 0
                        i = 0
                        n = len(buf)
                        while i < n:
                            ch = buf[i]
                            if ch == "\n":
                                yield buf[start:i]
                                i += 1
                                start = i
                            elif ch == "\r":
                                if i + 1 < n:
                                    yield buf[start:i]
                                    i += 2 if buf[i + 1] == "\n" else 1
                                    start = i
                                else:
                                    break
                            else:
                                i += 1
                        buf = buf[start:]
                    if buf:
                        yield buf.rstrip("\r")

                resp.aiter_lines = _safe_aiter_lines  # type: ignore[assignment]
            return resp

    return _SseSafeAsyncClient(**kwargs)


def reported_total(value: Any) -> Optional[int]:
    """Accept an explicitly reported, nonnegative integral count."""
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, float) and value >= 0 and value.is_integer():
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,30}", value.strip()):
        return int(value)
    return None


BIDDING_DISPLAY_LIMIT = 1_000


def _bidding_limit(payload: Mapping[str, Any], total: Optional[int]) -> Optional[int]:
    metadata = payload.get("meta")
    if isinstance(metadata, Mapping) and metadata.get("limitReached") is True:
        return reported_total(metadata.get("displayLimit")) or BIDDING_DISPLAY_LIMIT
    if total is not None and total >= BIDDING_DISPLAY_LIMIT:
        return BIDDING_DISPLAY_LIMIT
    return None


def _warn_bidding_limit(limit: int) -> None:
    print(f"公开标讯可能已达来源展示上限 {limit:,} 条，整体总量待核实。", file=sys.stderr)


def _query_failed(payload: Any) -> bool:
    return (
        not isinstance(payload, Mapping)
        or any(payload.get(key) for key in ("_error", "error", "error_message"))
        or payload.get("code") not in (None, 0, 200, "0", "200", "SUCCESS", "success")
        or payload.get("success") is False
        or payload.get("isError") is True
    )


def investment_retrieval_metadata(payload: Any, audit: Mapping[str, Any]) -> Dict[str, Any]:
    """Reconcile retrieved investment pages with records accepted by the report."""
    if isinstance(payload, Mapping) and isinstance(payload.get("_pagination"), dict):
        evidence = dict(payload["_pagination"])
        accepted = int(audit.get("clean_count") or 0)
        total = evidence["upstream_total"]
        if evidence["source_exhausted"] and total != accepted:
            evidence.update(stop_reason="count_mismatch", source_exhausted=False)
        evidence.update(
            fetched=accepted,
            rows_scanned=accepted,
            rows_accepted=accepted,
            remaining_rows=max(0, total - accepted) if total is not None else None,
        )
        return evidence
    billing_pending = bool(billing_unconfirmed(payload))
    failed = billing_pending or (not isinstance(payload, list) and _query_failed(payload))
    total = reported_total(payload.get("total")) if isinstance(payload, Mapping) and not failed else None
    fetched = int(audit.get("raw_count") or 0) if not failed else 0
    accepted = int(audit.get("clean_count") or 0) if not failed else 0
    if billing_pending:
        reason = "billing_unconfirmed"
    elif failed:
        reason = "error"
    elif total is None:
        reason = "missing_total"
    elif accepted == total and (isinstance(payload, Mapping) and isinstance(payload.get("resultList"), list)):
        reason = "total_exhausted"
    elif accepted < total:
        reason = "unpageable_partial"
    else:
        reason = "count_mismatch"
    evidence = {
        "request_count": 1,
        "pageable": False,
        "upstream_total": total,
        "fetched": accepted,
        "total": total,
        "rows_fetched": fetched,
        "rows_scanned": accepted,
        "rows_accepted": accepted,
        "remaining_rows": max(0, total - accepted) if total is not None else None,
        "stop_reason": reason,
        "source_exhausted": reason == "total_exhausted",
    }
    if billing_pending:
        evidence["billing_status"] = "unconfirmed"
    return evidence


def _bidding_key(row: Mapping[str, Any]) -> tuple[str, ...]:
    bid_id = _text(row.get("biddingId"))
    if bid_id:
        return ("id", bid_id)
    composite = tuple(_text(row.get(field)) for field in ("title", "publishDate", "role"))
    return composite if any(composite) else ()


def _investment_key(row: Mapping[str, Any]) -> tuple[str, ...]:
    code = norm_key(row.get("scCode"))
    if code:
        return ("code", code)
    name = norm_key(row.get("name") or row.get("entName") or row.get("investName"))
    return ("name", name) if name else ()


def fetch_investment_details(
    call: Callable[[str, Dict[str, Any]], Any],
    enterprise: str,
    *,
    max_pages: Optional[int] = None,
) -> Any:
    def fetch(page_arguments: Dict[str, Any]) -> Any:
        return call("enterprise_get_enterprise_invest_info", {"keyword": enterprise, **page_arguments})

    if max_pages is None:
        return fetch({})
    return _fetch_enterprise_pages(fetch, _investment_key, max_pages=max_pages, page_size=50, strict=True)


def fetch_bidding_multipage_sync(
    enterprise: str,
    *,
    max_pages: int = 6,
    page_size: int = 50,
    keyword_type: str = "name",
    deep: bool = False,
) -> Dict[str, Any]:
    """Fetch bidding pages within the requested page budget and record the stopping evidence."""
    import mcp_client

    def fetch(page_arguments: Dict[str, Any]) -> Any:
        return call_tool_once(
            mcp_client.call_tool, "enterprise_get_bidding_info",
            {"matchKeyword": enterprise, "keywordType": keyword_type, **page_arguments},
        )

    return _fetch_enterprise_pages(
        fetch, _bidding_key, max_pages=max_pages, page_size=page_size,
        strict=deep, page_limit=20 if deep else 10, bidding=True,
    )


def _fetch_enterprise_pages(
    fetch: Callable[[Dict[str, Any]], Any],
    row_key: Callable[[Mapping[str, Any]], tuple[str, ...]],
    *,
    max_pages: int,
    page_size: int,
    strict: bool,
    page_limit: int = 100,
    bidding: bool = False,
) -> Dict[str, Any]:
    max_p = max(1, min(page_limit, int(max_pages)))
    p_size = max(1, min(50, int(page_size)))
    rows: List[Dict[str, Any]] = []
    seen_ids: set[tuple[str, ...]] = set()
    seen_pages: Dict[frozenset[tuple[str, ...]], int] = {}
    attempted_pages: List[int] = []
    sampled_pages: List[int] = []
    missing_total_pages: List[int] = []
    raw_fetched = 0
    dedup_removed = 0
    upstream_total: Optional[int] = None
    latest_total: Optional[int] = None
    failed_page: Optional[int] = None
    repeated_from_page: Optional[int] = None
    errors: List[str] = []
    stop_reason = "max_pages"
    unverified_identity = False
    window_total: Optional[int] = None
    visible_total: Optional[int] = None

    for page_idx in range(1, max_p + 1):
        attempted_pages.append(page_idx)
        try:
            res = fetch({"pageIndex": page_idx, "pageSize": p_size})
        except Exception:
            failed_page = page_idx
            stop_reason = "error"
            errors.append(f"第{page_idx}页调用异常")
            break
        payload = _as_res(res)
        billing_pending = billing_unconfirmed(res)
        if billing_pending or _query_failed(payload) or not isinstance(payload.get("resultList"), list):
            failed_page = page_idx
            stop_reason = "billing_unconfirmed" if billing_pending else "error"
            errors.append(f"第{page_idx}页计费状态待确认" if billing_pending else f"第{page_idx}页返回异常")
            break

        batch = payload["resultList"]
        raw_fetched += len(batch)
        latest_total = reported_total(payload.get("total"))
        if bidding and window_total is None:
            window_total = _bidding_limit(payload, latest_total)
            if window_total is not None:
                metadata = payload.get("meta")
                visible_total = (reported_total(metadata.get("visibleTotal")) if isinstance(metadata, Mapping) else None)
                if visible_total is None and latest_total is not None:
                    visible_total = min(window_total, latest_total)
                _warn_bidding_limit(window_total)
        if latest_total is None:
            missing_total_pages.append(page_idx)
        elif upstream_total is None:
            upstream_total = latest_total
        elif upstream_total != latest_total:
            stop_reason = "total_changed"
            break

        items = [(item, row_key(item)) for item in batch if isinstance(item, dict)]
        unverified_identity |= len(items) != len(batch) or any(not key for _, key in items)
        signature = frozenset(key for _, key in items if key)
        if signature and len(items) == len(batch) and all(key for _, key in items):
            repeated_from_page = seen_pages.get(signature)
            if repeated_from_page is not None:
                stop_reason = "repeated_page"
                dedup_removed += len(items)
                break
            seen_pages[signature] = page_idx
        if items and all(key and key in seen_ids for _, key in items):
            stop_reason = "duplicate_page"
            dedup_removed += len(items)
            break

        sampled_pages.append(page_idx)
        for item, key in items:
            if key and key in seen_ids:
                dedup_removed += 1
                continue
            if key:
                seen_ids.add(key)
            rows.append(item)
        if window_total is not None and len(rows) >= window_total:
            if len(rows) == window_total and not dedup_removed and not unverified_identity:
                stop_reason = "source_window"
            else:
                stop_reason = "count_mismatch"
            break
        if upstream_total is not None and len(rows) > upstream_total:
            stop_reason = "count_mismatch"
            break
        if upstream_total is not None and not missing_total_pages and len(rows) == upstream_total:
            stop_reason = "total_exhausted"
            break
        if not batch:
            stop_reason = "empty_page"
            break
        if len(batch) < p_size:
            stop_reason = "short_page"
            break

    if missing_total_pages and stop_reason in {"max_pages", "empty_page", "short_page"}:
        stop_reason = "missing_total"
    if strict and stop_reason == "total_exhausted" and (unverified_identity or dedup_removed):
        stop_reason = "identity_unverified"
    reported_count = latest_total
    if window_total is not None:
        upstream_total = latest_total = None
        if stop_reason in {"total_exhausted", "max_pages"}:
            stop_reason = "capped_total"

    evidence = {
        "page_size": p_size,
        "max_pages": max_p,
        "call_budget": max_p,
        "attempted_pages": attempted_pages,
        "sampled_pages": sampled_pages,
        "pages_fetched": len(attempted_pages),
        "pages_succeeded": len(sampled_pages),
        "fetched": len(rows),
        "total": upstream_total,
        "upstream_total": upstream_total,
        "latest_total": latest_total,
        "rows_fetched": raw_fetched,
        "rows_scanned": len(rows),
        "rows_accepted": len(rows),
        "remaining_rows": max(0, upstream_total - len(rows)) if upstream_total is not None else None,
        "stop_reason": stop_reason,
        "source_exhausted": stop_reason == "total_exhausted",
        "failed_page": failed_page,
        "repeated_from_page": repeated_from_page,
        "missing_total_pages": missing_total_pages,
    }
    if strict:
        evidence.update(pageable=True, request_count=len(attempted_pages))
    if bidding:
        evidence.update(
            display_limit=window_total,
            limit_reached=window_total is not None,
            visible_total=visible_total if window_total is not None else upstream_total,
        )
    if window_total is not None:
        evidence.update(
            source_window=window_total,
            remaining_window_rows=max(0, window_total - len(rows)),
            window_exhausted=stop_reason == "source_window",
        )
        if reported_count is not None:
            evidence["source_reported_total"] = reported_count

    if stop_reason == "billing_unconfirmed":
        evidence["billing_status"] = "unconfirmed"

    return {
        "total": upstream_total,
        "fetched": len(rows),
        "raw_fetched": raw_fetched,
        "dedup_removed": dedup_removed,
        "pages_fetched": len(sampled_pages),
        "max_pages": max_p,
        "page_size": p_size,
        "resultList": rows,
        "errors": errors,
        "_pagination": evidence,
    }


def summarize_litigation_dual_for_row(lit_raw: Any) -> Dict[str, Any]:
    """Extract Current vs Historical dual-track litigation summary from `enterprise_get_litigation_risk_profile`."""
    lt = _as_res(lit_raw) if not _is_err(lit_raw) else {}
    lp = lt.get("profile") if isinstance(lt, dict) and isinstance(lt.get("profile"), dict) else (lt if isinstance(lt, dict) else {})
    if not lp:
        return {
            "dual": {},
            "current_flags": "暂无近12月/存续暴露",
            "historical_flags": "无历史记录",
            "risk_flags": "暂无红线暴露",
            "risk_level": "低风险清洁",
            "has_current_risk": False,
            "has_high_current_risk": False,
            "has_risk": False,
            "ed_total": 0,
            "limited_total": 0,
            "enforcement_total": 0,
            "jd_total": 0,
            "ca_total": 0,
            "kaiting_total": 0,
        }
    dual = _rts.analyze_risk_bundle_dual(litigation_profile=lp)
    cur_items = dual.get("current_items") or []
    hist_items = dual.get("historical_items") or []
    has_high = any(it.get("severity") == "high" for it in cur_items)
    cur_parts = [f"{it.get('category')}({it.get('count', 0)})" for it in cur_items]
    hist_parts = [f"{it.get('category')}({it.get('count', 0)})" for it in hist_items]

    ed_tot = _safe_int(lp.get("edTotal")) or 0
    lim_tot = _safe_int(lp.get("limitedTotal")) or 0
    enf_tot = _safe_int(lp.get("enforcementTotal")) or 0
    jd_tot = _safe_int(lp.get("jdTotal")) or 0
    ca_tot = _safe_int(lp.get("caTotal")) or 0
    kt_tot = _safe_int(lp.get("caKaitingTotal")) or 0

    if has_high:
        risk_level = "高风险关注"
    elif cur_items:
        risk_level = "中度关注"
    elif hist_items:
        risk_level = "当前清洁·仅存历史"
    else:
        risk_level = "低风险清洁"

    combined_parts: List[str] = []
    if cur_parts:
        combined_parts.append("近期/存续：" + "、".join(cur_parts[:4]))
    if hist_parts:
        combined_parts.append("历史：" + "、".join(hist_parts[:3]))
    risk_flags = " ｜ ".join(combined_parts) if combined_parts else "暂无红线暴露"

    return {
        "dual": dual,
        "current_flags": "、".join(cur_parts) if cur_parts else "近12月/存续无新增",
        "historical_flags": "、".join(hist_parts) if hist_parts else "无历史记录",
        "risk_flags": risk_flags,
        "risk_level": risk_level,
        "has_current_risk": bool(cur_items),
        "has_high_current_risk": has_high,
        "has_risk": bool(cur_items or hist_items),
        "ed_total": ed_tot,
        "limited_total": lim_tot,
        "enforcement_total": enf_tot,
        "jd_total": jd_tot,
        "ca_total": ca_tot,
        "kaiting_total": kt_tot,
    }


class _EquitySiblingClient:
    def __init__(self) -> None:
        self._sessions: Dict[str, Any] = {}
        self._domain_locks: Dict[str, asyncio.Lock] = {}
        self._tools: Dict[str, set[str]] = {}
        self._stack = contextlib.AsyncExitStack()

    async def __aenter__(self) -> "_EquitySiblingClient":
        await self._stack.__aenter__()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        try:
            await self._stack.__aexit__(*exc)
        except BaseException:
            pass
        self._sessions.clear()

    async def ensure(self, domain: str) -> Optional[Any]:
        if domain in self._sessions:
            return self._sessions[domain]
        lock = self._domain_locks.setdefault(domain, asyncio.Lock())
        async with lock:
            return await self._ensure_locked(domain)

    async def _ensure_locked(self, domain: str) -> Optional[Any]:
        if domain in self._sessions:
            return self._sessions[domain]
        conn = _get_connection(domain)
        if not conn:
            return None
        try:
            from mcp import ClientSession, StdioServerParameters
            if conn["mode"] == "remote":
                import httpx
                from mcp.client.streamable_http import streamable_http_client

                headers: Dict[str, str] = {}
                if conn.get("token") and "token=" not in conn["url"]:
                    headers["Authorization"] = f"Bearer {conn['token']}"
                hc = await self._stack.enter_async_context(
                    _make_sse_safe_http_client(httpx, headers=headers, timeout=httpx.Timeout(60, read=120), follow_redirects=True)
                )
                streams = await self._stack.enter_async_context(streamable_http_client(url=conn["url"], http_client=hc))
                r, w, *_ = streams
            else:
                from mcp.client.stdio import stdio_client

                spath = pathlib.Path(conn["server_path"])
                wp = _resolve_wrapper_path()
                wrapper_args = [str(wp), str(spath)]
                params = StdioServerParameters(command=_sys_exec(), args=wrapper_args, env=local_stdio_env(), cwd=str(spath.resolve().parents[1]))
                streams = await self._stack.enter_async_context(stdio_client(params))
                r, w, *_ = streams
            sess = await self._stack.enter_async_context(ClientSession(r, w))
            await sess.initialize()
            tlist = _plain(await sess.list_tools())
            self._tools[domain] = {str(t.get("name")) for t in (tlist.get("tools") or []) if isinstance(t, dict) and t.get("name")}
            self._sessions[domain] = sess
            return sess
        except Exception:
            return None

    async def call(self, domain: str, tool: str, args: Dict[str, Any], *, timeout: int = 45) -> Any:
        if tool in PRUNED_TOOLS:
            return {"_pruned": True, "_error": f"已剔除低价值冗余工具: {tool}"}
        if tool in OWN_ALLOWED_TOOLS:
            target_domain = "own"
        elif _allow_experimental_cross_mcp():
            target_domain = domain
        else:
            return {"_error": f"单MCP闭环模式已禁止运行时跨源调用: {tool}"}
        sess = await self.ensure(target_domain)
        if sess is None:
            return {"_error": f"{OWN_SERVER_DIR} MCP 不可用"}
        if self._tools.get(target_domain) and tool not in self._tools[target_domain]:
            return {"_error": f"{OWN_SERVER_DIR}:{tool} 未注册"}
        try:
            await _PRODUCT_RATE_LIMITER.acquire(*_product_keys_for_tool(tool))
            record_tool_attempt()
            res = await asyncio.wait_for(sess.call_tool(tool, args), timeout=timeout)
            return _extract_result(res)
        except Exception as exc:
            return {"_error": f"[{OWN_SERVER_DIR}:{tool}] {exc}"}


async def _probe_async(
    targets: Sequence[Dict[str, str]],
    max_entities: int,
    *,
    max_bid_pages: int = 2,
) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    errors: List[str] = []
    chosen = [t for t in targets if t.get("name") and t["name"] != "-"][:max_entities]
    if not chosen:
        return {"affiliates": [], "errors": []}

    bid_pages_lim = max(1, min(6, int(max_bid_pages)))

    async with _EquitySiblingClient() as client:
        await client.ensure("own")
        for item in chosen:
            name = item["name"]
            lit_r, bid_p1 = await asyncio.gather(
                client.call("own", "enterprise_get_litigation_risk_profile", {"matchKeyword": name, "keywordType": "name"}),
                client.call("own", "enterprise_get_bidding_info", {"matchKeyword": name, "keywordType": "name", "pageIndex": 1, "pageSize": 50}),
            )
            lit_sum = summarize_litigation_dual_for_row(lit_r)

            bid_p = _as_res(bid_p1) if not _is_err(bid_p1) else {}
            bid_total = reported_total(bid_p.get("total")) if isinstance(bid_p, Mapping) else None
            bid_limit = _bidding_limit(bid_p, bid_total) if isinstance(bid_p, Mapping) else None
            if bid_limit is not None:
                _warn_bidding_limit(bid_limit)
            bid_rows: List[Dict[str, Any]] = []
            seen_bids: set[str] = set()
            first_batch = bid_p.get("resultList") if isinstance(bid_p, dict) and isinstance(bid_p.get("resultList"), list) else []
            for br in first_batch:
                if isinstance(br, dict):
                    sig = _text(br.get("biddingId")) or f"{_text(br.get('title'))}|{_text(br.get('publishDate'))}"
                    if sig and sig in seen_bids:
                        continue
                    if sig:
                        seen_bids.add(sig)
                    bid_rows.append(br)
            pages_fetched = 1 if isinstance(bid_p, dict) and bid_p else 0
            if len(first_batch) >= 50 and (bid_total is None or len(bid_rows) < bid_total):
                for pidx in range(2, bid_pages_lim + 1):
                    nxt_r = await client.call(
                        "own",
                        "enterprise_get_bidding_info",
                        {"matchKeyword": name, "keywordType": "name", "pageIndex": pidx, "pageSize": 50},
                    )
                    nxt_p = _as_res(nxt_r) if not _is_err(nxt_r) else {}
                    nxt_batch = nxt_p.get("resultList") if isinstance(nxt_p, dict) and isinstance(nxt_p.get("resultList"), list) else []
                    if not nxt_batch:
                        break
                    if bid_limit is None:
                        bid_limit = _bidding_limit(nxt_p, reported_total(nxt_p.get("total")))
                        if bid_limit is not None:
                            _warn_bidding_limit(bid_limit)
                    pages_fetched += 1
                    added = 0
                    for br in nxt_batch:
                        if isinstance(br, dict):
                            sig = _text(br.get("biddingId")) or f"{_text(br.get('title'))}|{_text(br.get('publishDate'))}"
                            if sig and sig in seen_bids:
                                continue
                            if sig:
                                seen_bids.add(sig)
                            bid_rows.append(br)
                            added += 1
                    if len(nxt_batch) < 50 or added == 0:
                        break

            buyers: List[str] = []
            for br in bid_rows:
                if isinstance(br, dict):
                    for pb in (br.get("purchasingBidderList") or []):
                        if isinstance(pb, dict) and pb.get("name"):
                            bn = _text(pb.get("name"))
                            if bn and bn != name:
                                buyers.append(bn)

            rows.append({
                "name": name,
                "relation": item.get("relation", "-"),
                "ratio": item.get("ratio", "-"),
                "status": item.get("status", "-"),
                "risk_score": "-",
                "risk_level": lit_sum["risk_level"],
                "risk_flags": lit_sum["risk_flags"],
                "current_risk_flags": lit_sum["current_flags"],
                "historical_risk_flags": lit_sum["historical_flags"],
                "has_current_risk": lit_sum["has_current_risk"],
                "has_risk": lit_sum["has_current_risk"],
                "bid_total": None if bid_limit is not None else bid_total,
                "bid_fetched": len(bid_rows),
                "bid_source_window": bid_limit,
                "bid_pages_fetched": pages_fetched,
                "bid_buyers": list(dict.fromkeys(buyers))[:6],
            })
    return {"affiliates": rows, "errors": errors}


def probe_affiliates_risk_and_bidding(
    targets: Sequence[Dict[str, str]],
    *,
    max_entities: int = 10,
    max_bid_pages: int = 2,
) -> Dict[str, Any]:
    if max_entities <= 0 or not targets:
        return {"affiliates": [], "errors": []}
    try:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                return ex.submit(copy_context().run, lambda: asyncio.run(
                    _probe_async(targets, max_entities, max_bid_pages=max_bid_pages)
                )).result(timeout=180)
        return asyncio.run(_probe_async(targets, max_entities, max_bid_pages=max_bid_pages))
    except Exception as exc:
        return {"affiliates": [], "errors": [f"关联方司法与招采核查异常: {exc}"]}
