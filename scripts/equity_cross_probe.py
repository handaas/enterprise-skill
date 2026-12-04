#!/usr/bin/env python3
"""Cross-MCP deep probing helper for enterprise-skill (risk contagion & group bidding)."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import pathlib
import sys
from typing import Any, Dict, List, Optional, Sequence


SERVER_REGISTRY: Dict[str, str] = {
    "risk": "enterprise-risk-mcp-server",
    "bidding": "bidding-mcp-server",
}

REMOTE_URL_ENV: Dict[str, str] = {
    "risk": "ENTERPRISE_RISK_MCP_URL",
    "bidding": "BIDDING_MCP_URL",
}


def _env(*names: str) -> Optional[str]:
    for name in names:
        val = os.environ.get(name)
        if val and val.strip():
            return val.strip()
    return None


def _is_placeholder(value: str) -> bool:
    t = (value or "").strip().lower()
    return not t or "your_" in t or "example" in t or t in {"todo", "xxx"}


def _resolve_server_path(server_dir: str) -> Optional[pathlib.Path]:
    candidates: List[pathlib.Path] = []
    root = _env("HANDAAS_MCP_SERVER_ROOT")
    if root:
        candidates.append(pathlib.Path(root).expanduser() / server_dir / "server" / "mcp_server.py")
    here = pathlib.Path(__file__).resolve()
    for parent in [here.parents[2], pathlib.Path.cwd(), pathlib.Path.cwd().parent, pathlib.Path.home() / "Project"]:
        candidates.append(parent / "handaas-mcp-server" / server_dir / "server" / "mcp_server.py")
    for c in candidates:
        if c and c.exists():
            return c.resolve()
    return None


def _get_connection(domain: str) -> Dict[str, Any]:
    url = _env(REMOTE_URL_ENV.get(domain, ""), "HANDAAS_MCP_URL")
    if url and not _is_placeholder(url):
        token_env = REMOTE_URL_ENV.get(domain, "").replace("_MCP_URL", "_MCP_TOKEN")
        token = _env(token_env, "ENTERPRISE_MCP_TOKEN") or ""
        return {"mode": "remote", "url": url, "token": token}
    server_dir = SERVER_REGISTRY.get(domain, "")
    local_path = _resolve_server_path(server_dir) if server_dir else None
    if local_path:
        return {"mode": "local", "server_path": str(local_path)}
    return {}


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


class _EquitySiblingClient:
    def __init__(self) -> None:
        self._sessions: Dict[str, Any] = {}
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
                wrapper = str(pathlib.Path(__file__).resolve().parents[2] / "assets" / "mcp_server_wrapper.py")
                params = StdioServerParameters(command=_sys_exec(), args=[wrapper, str(spath)], env=None, cwd=str(spath.resolve().parents[1]))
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
        sess = await self.ensure(domain)
        if sess is None:
            return {"_error": f"{domain} MCP 不可用"}
        if self._tools.get(domain) and tool not in self._tools[domain]:
            return {"_error": f"{domain}:{tool} 未注册"}
        try:
            res = await asyncio.wait_for(sess.call_tool(tool, args), timeout=timeout)
            return _extract_result(res)
        except Exception as exc:
            return {"_error": f"[{domain}:{tool}] {exc}"}


async def _probe_async(targets: Sequence[Dict[str, str]], max_entities: int) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    errors: List[str] = []
    chosen = [t for t in targets if t.get("name") and t["name"] != "-"][:max_entities]
    if not chosen:
        return {"affiliates": [], "errors": []}

    async with _EquitySiblingClient() as client:
        await client.ensure("risk")
        await client.ensure("bidding")
        for item in chosen:
            name = item["name"]
            sc_r, lit_r, rest_r, ser_r, bid_r = await asyncio.gather(
                client.call("risk", "enterprise_risk_insight_score", {"matchKeyword": name, "keywordType": "name"}),
                client.call("risk", "risk_insight_litigation_risk_profile", {"matchKeyword": name, "keywordType": "name"}),
                client.call("risk", "risk_insight_consumption_restrictions", {"matchKeyword": name, "keywordType": "name", "pageIndex": 1, "pageSize": 5}),
                client.call("risk", "risk_insight_serious_violations", {"matchKeyword": name, "keywordType": "name"}),
                client.call("bidding", "bid_bigdata_bidding_info", {"matchKeyword": name, "keywordType": "name", "pageSize": 10}),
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
