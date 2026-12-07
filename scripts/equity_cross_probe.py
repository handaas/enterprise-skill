#!/usr/bin/env python3
"""Cross-MCP deep probing helper for enterprise-skill (risk contagion & group bidding)."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import threading
import time
import pathlib
import sys
from typing import Any, Dict, List, Optional, Sequence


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


def _resolve_wrapper_path() -> Optional[pathlib.Path]:
    here = pathlib.Path(__file__).resolve()
    for base in (here.parents[1], here.parents[2] if len(here.parents) > 2 else here.parents[1]):
        cand = base / "assets" / "mcp_server_wrapper.py"
        if cand.is_file():
            return cand
    return None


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
                    httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(60, read=120), follow_redirects=True)
                )
                streams = await self._stack.enter_async_context(streamable_http_client(url=conn["url"], http_client=hc))
                r, w, *_ = streams
            else:
                from mcp.client.stdio import stdio_client

                spath = pathlib.Path(conn["server_path"])
                wp = _resolve_wrapper_path()
                wrapper_args = [str(wp), str(spath)] if wp else [str(spath), "stdio"]
                params = StdioServerParameters(command=_sys_exec(), args=wrapper_args, env=None, cwd=str(spath.resolve().parents[1]))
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
            res = await asyncio.wait_for(sess.call_tool(tool, args), timeout=timeout)
            return _extract_result(res)
        except Exception as exc:
            return {"_error": f"[{OWN_SERVER_DIR}:{tool}] {exc}"}


async def _probe_async(targets: Sequence[Dict[str, str]], max_entities: int) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    errors: List[str] = []
    chosen = [t for t in targets if t.get("name") and t["name"] != "-"][:max_entities]
    if not chosen:
        return {"affiliates": [], "errors": []}

    async with _EquitySiblingClient() as client:
        await client.ensure("own")
        for item in chosen:
            name = item["name"]
            sc_r, lit_r, rest_r, ser_r, bid_r = await asyncio.gather(
                client.call("risk", "enterprise_risk_insight_score", {"matchKeyword": name, "keywordType": "name"}),
                client.call("risk", "enterprise_get_litigation_risk_profile", {"matchKeyword": name, "keywordType": "name"}),
                client.call("risk", "risk_insight_consumption_restrictions", {"matchKeyword": name, "keywordType": "name", "pageIndex": 1, "pageSize": 5}),
                client.call("risk", "risk_insight_serious_violations", {"matchKeyword": name, "keywordType": "name"}),
                client.call("bidding", "enterprise_get_bidding_info", {"matchKeyword": name, "keywordType": "name", "pageSize": 10}),
            )
            sc = _as_res(sc_r) if not _is_err(sc_r) else {}
            lt = _as_res(lit_r) if not _is_err(lit_r) else {}
            lp = lt.get("profile") if isinstance(lt, dict) and isinstance(lt.get("profile"), dict) else (lt if isinstance(lt, dict) else {})
            rest_p = _as_res(rest_r) if not _is_err(rest_r) else {}
            ser_p = _as_res(ser_r) if not _is_err(ser_r) else {}
            bid_p = _as_res(bid_r) if not _is_err(bid_r) else {}

            rest_n = _safe_int(rest_p.get("total")) if isinstance(rest_p, dict) else None
            if rest_n is None and isinstance(rest_p, dict) and isinstance(rest_p.get("resultList"), list):
                rest_n = len(rest_p["resultList"])
            ser_list = ser_p.get("resultList") if isinstance(ser_p, dict) and isinstance(ser_p.get("resultList"), list) else []

            flags: List[str] = []
            if ser_list:
                flags.append(f"严重违法({len(ser_list)})")
            if rest_n and rest_n > 0:
                flags.append(f"限制高消费({rest_n})")
            if isinstance(lp, dict):
                for key, lbl in (("dishonestCount", "失信"), ("sxCount", "失信"), ("executedCount", "被执行人"), ("bzxrCount", "被执行人"), ("hearingsCount", "开庭公告"), ("ktggCount", "开庭公告")):
                    val = _safe_int(lp.get(key))
                    if val and val > 0 and not any(lbl in f for f in flags):
                        flags.append(f"{lbl}({val})")

            bid_total = _safe_int(bid_p.get("total")) if isinstance(bid_p, dict) else None
            bid_rows = bid_p.get("resultList") if isinstance(bid_p, dict) and isinstance(bid_p.get("resultList"), list) else []
            buyers: List[str] = []
            for br in bid_rows:
                if isinstance(br, dict):
                    for pb in (br.get("purchasingBidderList") or []):
                        if isinstance(pb, dict) and pb.get("name"):
                            buyers.append(_text(pb.get("name")))

            rows.append({
                "name": name,
                "relation": item.get("relation", "-"),
                "ratio": item.get("ratio", "-"),
                "status": item.get("status", "-"),
                "risk_score": str(sc.get("score")) if isinstance(sc, dict) and sc.get("score") is not None else "-",
                "risk_level": _text(sc.get("riskLevel") or sc.get("grade")) or "-",
                "risk_flags": "、".join(flags) if flags else "暂无红线暴露",
                "has_risk": bool(flags),
                "bid_total": bid_total if bid_total is not None else len(bid_rows),
                "bid_buyers": list(dict.fromkeys(buyers))[:5],
            })
    return {"affiliates": rows, "errors": errors}


def probe_affiliates_risk_and_bidding(targets: Sequence[Dict[str, str]], *, max_entities: int = 10) -> Dict[str, Any]:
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
                return ex.submit(lambda: asyncio.run(_probe_async(targets, max_entities))).result(timeout=180)
        return asyncio.run(_probe_async(targets, max_entities))
    except Exception as exc:
        return {"affiliates": [], "errors": [f"跨MCP子公司/股东穿透异常: {exc}"]}
