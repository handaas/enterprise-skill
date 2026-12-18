#!/usr/bin/env python3
"""Render standalone interactive bidirectional equity penetration graph HTML (offline SVG + vanilla JS)."""
from __future__ import annotations

import html
import json
import pathlib
from typing import Any, Dict, List, Mapping, Tuple

from equity_penetration import build_equity_penetration, _format_controller_path
from equity_forensics import build_equity_forensics


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _short(name: str, limit: int = 16) -> str:
    return name if len(name) <= limit else name[: limit - 1] + "…"


def _subtree_leaves(node: Dict[str, Any]) -> int:
    ch = node.get("children") or []
    if not ch:
        return 1
    return sum(_subtree_leaves(c) for c in ch)


def _layout_tree(
    roots: List[Dict[str, Any]],
    *,
    direction: str,
    root_x: float,
    root_y: float,
    node_w: float = 176.0,
    node_h: float = 58.0,
    x_gap: float = 24.0,
    y_step: float = 124.0,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], float, float]:
    """Deterministic tidy horizontal tree layout returning placed nodes and edges."""
    placed_nodes: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    if not roots:
        return placed_nodes, edges, root_x - node_w / 2, root_x + node_w / 2

    total_leaves = sum(_subtree_leaves(r) for r in roots)
    unit_w = node_w + x_gap
    total_span = total_leaves * unit_w
    cursor_x = root_x - total_span / 2.0

    def place(node: Dict[str, Any], parent_id: str, px: float, py: float, cur_left: float, path_ids: List[str]) -> Tuple[float, float]:
        leaves = _subtree_leaves(node)
        span = leaves * unit_w
        cx = cur_left + span / 2.0
        lvl = int(node.get("level", 1))
        cy = root_y - lvl * y_step if direction == "up" else root_y + lvl * y_step
        nid = str(node.get("id") or f"{direction}-{lvl}-{node['name'][:8]}")
        cur_path = path_ids + [nid]
        placed_nodes.append({
            "id": nid,
            "name": node["name"],
            "entity_type": node.get("entity_type") or "-",
            "level": lvl,
            "direction": direction,
            "ratio": node.get("direct_ratio_display") or "-",
            "capital": node.get("capital") or "-",
            "status": node.get("status") or "-",
            "region": node.get("region") or "-",
            "x": round(cx, 1),
            "y": round(cy, 1),
            "w": node_w,
            "h": node_h,
            "path_ids": cur_path,
        })
        edges.append({
            "from_id": nid if direction == "up" else parent_id,
            "to_id": parent_id if direction == "up" else nid,
            "node_id": nid,
            "direction": direction,
            "level": lvl,
            "x1": round(px, 1),
            "y1": round(py, 1),
            "x2": round(cx, 1),
            "y2": round(cy, 1),
            "ratio": node.get("direct_ratio_display") or "-",
            "path_ids": cur_path,
        })
        child_cursor = cur_left
        for child in node.get("children") or []:
            c_leaves = _subtree_leaves(child)
            place(child, nid, cx, cy, child_cursor, cur_path)
            child_cursor += c_leaves * unit_w
        return cx, cy

    for root in roots:
        r_leaves = _subtree_leaves(root)
        place(root, "ROOT", root_x, root_y, cursor_x, ["ROOT"])
        cursor_x += r_leaves * unit_w

    min_x = min(n["x"] - node_w / 2 for n in placed_nodes)
    max_x = max(n["x"] + node_w / 2 for n in placed_nodes)
    return placed_nodes, edges, min_x, max_x


def render_equity_graph_html(report: Mapping[str, Any]) -> str:
    """Render standalone interactive bidirectional equity penetration HTML with embedded static SVG."""
    core = report.get("core_analysis") or {}
    pen = core.get("equity_penetration")
    if not isinstance(pen, Mapping):
        pen = build_equity_penetration(report.get("subject") or {}, core, dry_run=bool(report.get("data_source", {}).get("dry_run")))
    root = pen.get("root") or {}
    root_name = str(root.get("name") or "目标企业")
    ac = pen.get("actual_controller") or {}
    up_tree = list(pen.get("upward_tree") or [])
    dn_tree = list(pen.get("downward_tree") or [])
    counts = pen.get("summary_counts") or {}
    forensics = core.get("equity_forensics")
    if not isinstance(forensics, Mapping):
        forensics = build_equity_forensics(pen, core, dry_run=bool((report.get("data_source") or {}).get("dry_run")))
    f_kpis = forensics.get("summary_kpis") or {}
    ds_enabled = (report.get("data_source") or {}).get("enabled_modules") or {}
    deep_on = bool(
        forensics.get("deep_probe_enabled")
        if "deep_probe_enabled" in forensics
        else ds_enabled.get("deep_probe_enabled", True)
    )
    f_cycles = forensics.get("cycle_clues") or []
    f_shells = forensics.get("shell_and_anomaly_clues") or []
    f_contagion = (forensics.get("contagion_matrix") or []) if deep_on else []
    f_synergy = (forensics.get("group_bidding_synergy") or []) if deep_on else []
    f_items_html = "".join(
        f'<div class="path-item" style="border-left:3px solid #ef4444;"><strong>{_esc(c.get("pattern"))}</strong> · {_esc(c.get("entity"))}<br><span style="color:var(--muted);">{_esc(c.get("detail"))}</span></div>'
        for c in f_cycles[:4]
    ) + "".join(
        f'<div class="path-item" style="border-left:3px solid #f59e0b;"><strong>{_esc(c.get("clue_type"))}</strong> · {_esc(c.get("entity"))}（{_esc(c.get("status"))}）</div>'
        for c in f_shells[:4]
    ) + "".join(
        [
            f'<div class="path-item" style="border-left:3px solid #dc2626;"><strong>风险传导 · {_esc(m.get("name"))}</strong>（{_esc(m.get("relation"))}）<br><span style="color:var(--muted);">等级：{_esc(m.get("risk_level"))} | 暴露：{_esc(m.get("risk_flags"))} | 已采标讯 {m.get("bid_fetched", 0)} 条'
            + (f'（来源显示上限 {m["bid_source_window"]:,} 条）' if m.get("bid_source_window") else "")
            + '</span></div>'
            for m in f_contagion if str(m.get("risk_flags") or "-") not in ("-", "暂无", "暂无红线暴露")
        ][:4]
    ) + "".join(
        f'<div class="path-item" style="border-left:3px solid #0284c7;"><strong>同甲方协同 · {_esc(s.get("buyer"))}</strong><br><span style="color:var(--muted);">{_esc(s.get("group_members"))}</span></div>'
        for s in f_synergy[:3]
    ) or ('<div style="font-size:12px;color:var(--muted);">暂未发现循环持股、异常空壳或关联高风险传导</div>' if deep_on else '<div style="font-size:12px;color:var(--muted);">暂未发现循环持股或异常空壳线索</div>')
    l4_kv_html = (
        f'<div class="kv"><span>风险传导预警 / 同标甲方</span><strong>{f_kpis.get("contagion_alerts", 0)} / {f_kpis.get("shared_bid_buyers", 0)}</strong></div>'
        if deep_on else ""
    )
    f_card_title = "深度排查与风险传导" if deep_on else "股权结构排查"

    p_check = core.get("partner_relation_check") if isinstance(core.get("partner_relation_check"), Mapping) else {}
    partner_card_html = ""
    if p_check.get("enabled"):
        ps = p_check.get("summary") or {}
        ac_cmp = p_check.get("actual_controller_compare") or {}
        d_links = list(p_check.get("direct_shareholdings") or [])
        s_holders = list(p_check.get("shared_shareholders") or [])
        c_invs = list(p_check.get("common_investments") or [])
        c_execs = list(p_check.get("cross_executives") or [])
        p_details: List[str] = []
        p_details.append(f'<div class="path-item" style="border-left:3px solid {"#ef4444" if ps.get("same_actual_controller") else "#38bdf8"};"><strong>实际控制人对照</strong><br><span style="color:var(--muted);">{_esc(ac_cmp.get("note", "-"))}</span></div>')
        for d in d_links[:4]:
            p_details.append(f'<div class="path-item" style="border-left:3px solid #ef4444;"><strong>直接持股 · {_esc(d.get("direction"))}</strong>（{_esc(d.get("ratio_verbatim"))}）<br><span style="color:var(--muted);">{_esc(d.get("relation"))}</span></div>')
        for sh in s_holders[:5]:
            p_details.append(f'<div class="path-item" style="border-left:3px solid {"#94a3b8" if sh.get("is_public_nominee") else "#f59e0b"};"><strong>共同股东 · {_esc(sh.get("shareholder"))}</strong><br><span style="color:var(--muted);">主体A：{_esc(sh.get("a_ratio"))} ｜ 主体B：{_esc(sh.get("b_ratio"))} ｜ {_esc(sh.get("note"))}</span></div>')
        for ci in c_invs[:6]:
            p_details.append(f'<div class="path-item" style="border-left:3px solid #10b981;"><strong>共同对外投资 · {_esc(ci.get("investee"))}</strong>（{_esc(ci.get("status"))}）<br><span style="color:var(--muted);">主体A出资：{_esc(ci.get("a_ratio"))} ｜ 主体B出资：{_esc(ci.get("b_ratio"))} ｜ 注册资本 {_esc(ci.get("capital"))}</span></div>')
        for ce in c_execs[:5]:
            p_details.append(f'<div class="path-item" style="border-left:3px solid #eab308;"><strong>董监高同名交叉 · {_esc(ce.get("person"))}</strong><br><span style="color:var(--muted);">主体A：{_esc(ce.get("a_position"))} ｜ 主体B：{_esc(ce.get("b_position"))}</span></div>')
        partner_card_html = (
            '<div class="card">'
            f'<h3>双主体关联关系核查（对比：{_esc(p_check.get("entity_b"))}）</h3>'
            f'<div style="font-size:11.5px;margin-bottom:6px;">{_esc(ps.get("verdict"))}</div>'
            f'<div class="kv"><span>共同实控人 / 直接持股</span><strong>{"是" if ps.get("same_actual_controller") else "否"} / {ps.get("direct_shareholding_count", 0)} 条</strong></div>'
            f'<div class="kv"><span>共同股东 / 共同对外投资</span><strong>{ps.get("shared_shareholder_count", 0)} 名（实质 {ps.get("shared_substantial_shareholder_count", 0)}） / {ps.get("common_investment_count", 0)} 家</strong></div>'
            f'<div class="kv"><span>董监高同名交叉</span><strong>{ps.get("cross_executive_count", 0)} 名</strong></div>'
            f'<div style="margin-top:8px;">{"".join(p_details)}</div>'
            f'<div style="font-size:10.5px;color:var(--muted);margin-top:6px;">{_esc(p_check.get("ratio_discipline_note"))}</div>'
            '</div>'
        )

    root_x, root_y = 900.0, 560.0
    up_nodes, up_edges, u_minx, u_maxx = _layout_tree(up_tree, direction="up", root_x=root_x, root_y=root_y)
    dn_nodes, dn_edges, d_minx, d_maxx = _layout_tree(dn_tree, direction="down", root_x=root_x, root_y=root_y)

    all_nodes = up_nodes + dn_nodes
    all_edges = up_edges + dn_edges
    min_x = min([u_minx, d_minx, root_x - 140]) - 60
    max_x = max([u_maxx, d_maxx, root_x + 140]) + 60
    min_y = min([n["y"] - 45 for n in all_nodes] + [root_y - 100]) - 40
    max_y = max([n["y"] + 45 for n in all_nodes] + [root_y + 100]) + 40
    vb_w = max(900.0, max_x - min_x)
    vb_h = max(620.0, max_y - min_y)

    # Render crisp static SVG elements
    svg_parts: List[str] = [
        f'<svg id="equitySvg" viewBox="{min_x:.0f} {min_y:.0f} {vb_w:.0f} {vb_h:.0f}" xmlns="http://www.w3.org/2000/svg" width="100%" height="100%">',
        '<defs>'
        '<marker id="arrowUp" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#38bdf8"/></marker>'
        '<marker id="arrowDn" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#10b981"/></marker>'
        '</defs>',
        '<g id="viewport">',
    ]
    # Direction labels
    svg_parts.append(f'<text x="{min_x + 24:.0f}" y="{min_y + 30:.0f}" fill="#38bdf8" font-size="13" font-weight="700">▲ 向上股权穿透（股东及上层出资人）</text>')
    svg_parts.append(f'<text x="{min_x + 24:.0f}" y="{max_y - 18:.0f}" fill="#10b981" font-size="13" font-weight="700">▼ 向下对外投资穿透（控股/参股企业）</text>')

    for e in all_edges:
        is_up = e["direction"] == "up"
        y1 = e["y1"] - (32 if is_up else -32)
        y2 = e["y2"] + (30 if is_up else -30)
        mid_y = (y1 + y2) / 2.0
        stroke = "#0284c7" if is_up else "#059669"
        marker = "url(#arrowUp)" if is_up else "url(#arrowDn)"
        d_attr = f"M {e['x1']} {y1} C {e['x1']} {mid_y}, {e['x2']} {mid_y}, {e['x2']} {y2}"
        lx = (e["x1"] + e["x2"]) / 2.0
        ly = mid_y
        svg_parts.append(
            f'<g class="eq-edge" data-dir="{_esc(e["direction"])}" data-level="{e["level"]}" data-node="{_esc(e["node_id"])}">'
            f'<path d="{d_attr}" fill="none" stroke="{stroke}" stroke-width="1.8" stroke-opacity="0.72" marker-end="{marker}"/>'
            f'<rect x="{lx - 30:.1f}" y="{ly - 10:.1f}" width="60" height="20" rx="10" fill="#0f172a" stroke="{stroke}" stroke-width="1"/>'
            f'<text x="{lx:.1f}" y="{ly + 4:.1f}" text-anchor="middle" fill="#f8fafc" font-size="10" font-weight="600">{_esc(e["ratio"])}</text>'
            f'</g>'
        )

    # Central Root Card
    rw, rh = 246.0, 68.0
    svg_parts.append(
        f'<g class="eq-node eq-root" data-id="ROOT" data-dir="root" data-level="0" style="cursor:pointer;">'
        f'<rect x="{root_x - rw/2:.1f}" y="{root_y - rh/2:.1f}" width="{rw}" height="{rh}" rx="10" fill="#0b3768" stroke="#38bdf8" stroke-width="2.5"/>'
        f'<text x="{root_x:.1f}" y="{root_y - 6:.1f}" text-anchor="middle" fill="#ffffff" font-size="13" font-weight="700">{_esc(_short(root_name, 18))}</text>'
        f'<text x="{root_x:.1f}" y="{root_y + 15:.1f}" text-anchor="middle" fill="#bae6fd" font-size="10">目标主体 · {_esc(root.get("reg_capital", "-"))}</text>'
        f'</g>'
    )

    # Child Nodes
    for n in all_nodes:
        is_up = n["direction"] == "up"
        is_person = "自然人" in str(n["entity_type"])
        is_closed = any(k in str(n["status"]) for k in ("注销", "吊销", "撤销"))
        fill = "#1e293b" if not is_closed else "#3f1d2b"
        stroke = "#f59e0b" if is_person else ("#ef4444" if is_closed else ("#38bdf8" if is_up else "#10b981"))
        x0 = n["x"] - n["w"] / 2
        y0 = n["y"] - n["h"] / 2
        svg_parts.append(
            f'<g class="eq-node" data-id="{_esc(n["id"])}" data-dir="{_esc(n["direction"])}" data-level="{n["level"]}" data-name="{_esc(n["name"])}" style="cursor:pointer;">'
            f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{n["w"]}" height="{n["h"]}" rx="8" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>'
            f'<text x="{n["x"]:.1f}" y="{n["y"] - 6:.1f}" text-anchor="middle" fill="#f8fafc" font-size="11.5" font-weight="600">{_esc(_short(n["name"], 14))}</text>'
            f'<text x="{n["x"]:.1f}" y="{n["y"] + 13:.1f}" text-anchor="middle" fill="#94a3b8" font-size="9.5">L{n["level"]} · {_esc(_short(n["entity_type"], 8))} · 持股 {_esc(n["ratio"])}</text>'
            f'</g>'
        )

    svg_parts.append("</g></svg>")
    svg_html = "\n".join(svg_parts)

    graph_data = {
        "root": root,
        "actual_controller": ac,
        "nodes": all_nodes,
        "upward_paths": pen.get("upward_paths") or [],
        "downward_paths": pen.get("downward_paths") or [],
    }
    graph_json = json.dumps(graph_data, ensure_ascii=False).replace("</", "<\\/")

    ac_label = f"{ac.get('name', '-')}（总控制比例：{ac.get('total_percent', '-')}）" if ac.get("name") not in (None, "", "-") else "未披露/待核验（仅列直接穿透路径）"
    mode_map = {
        "four_level_graph_api": "四级穿透图谱接口",
        "recursive_multi_hop": "多跳递归穿透",
        "single_hop": "单层工商股东/投资",
        "dry_run_sample": "多级穿透演练样例",
    }
    mode_cn = mode_map.get(str(pen.get("source_mode")), "多级股权穿透")

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(root_name)} — 多级股权穿透交互图谱</title>
<style>
:root{{--bg:#09111f;--panel:#101b30;--text:#e2e8f0;--muted:#94a3b8;--border:#233554;--accent:#38bdf8;}}
body.light{{--bg:#f1f5f9;--panel:#ffffff;--text:#0f172a;--muted:#475569;--border:#cbd5e1;--accent:#0b5ca8;}}
*{{box-sizing:border-box;}}
html,body{{margin:0;height:100%;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;overflow:hidden;}}
.shell{{display:grid;grid-template-rows:58px 1fr;height:100vh;}}
.topbar{{background:#0b3768;color:#fff;padding:0 18px;display:flex;align-items:center;justify-content:space-between;gap:12px;border-bottom:1px solid rgba(255,255,255,.15);}}
.topbar h1{{margin:0;font-size:16px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}}
.topbar .meta{{font-size:11.5px;color:#bae6fd;}}
.toolbar{{display:flex;gap:6px;flex-wrap:wrap;align-items:center;}}
.btn{{border:1px solid rgba(255,255,255,.28);background:rgba(255,255,255,.12);color:#fff;padding:5px 10px;border-radius:6px;cursor:pointer;font-size:12px;}}
.btn:hover{{background:rgba(255,255,255,.24);}}
.btn.active{{background:#0284c7;border-color:#7dd3fc;}}
.main{{display:grid;grid-template-columns:1fr 340px;height:calc(100vh - 58px);}}
.canvas-wrap{{position:relative;overflow:hidden;background:radial-gradient(circle at 50% 50%, rgba(56,189,248,.07), transparent 70%);}}
.search-box{{position:absolute;top:12px;left:12px;z-index:10;display:flex;gap:6px;background:var(--panel);border:1px solid var(--border);padding:6px 10px;border-radius:8px;}}
.search-box input{{border:none;outline:none;background:transparent;color:var(--text);font-size:12px;width:190px;}}
.legend{{position:absolute;bottom:12px;left:12px;z-index:10;background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:8px 12px;font-size:11px;color:var(--muted);display:flex;gap:12px;flex-wrap:wrap;}}
.dot{{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:4px;}}
.drawer{{background:var(--panel);border-left:1px solid var(--border);padding:16px;overflow-y:auto;display:flex;flex-direction:column;gap:12px;}}
.card{{border:1px solid var(--border);border-radius:8px;padding:12px;background:rgba(255,255,255,.02);}}
.card h3{{margin:0 0 8px;font-size:13px;color:var(--accent);}}
.kv{{display:flex;justify-content:space-between;gap:8px;font-size:12px;padding:4px 0;border-bottom:1px dashed var(--border);}}
.kv span:first-child{{color:var(--muted);}}
.path-item{{font-size:11.5px;padding:6px 8px;border-radius:6px;background:rgba(56,189,248,.08);margin-bottom:6px;word-break:break-all;}}
.eq-node.dimmed,.eq-edge.dimmed{{opacity:.18;}}
.eq-node.highlighted rect{{stroke-width:3.2;filter:drop-shadow(0 0 6px #facc15);}}
@media print{{html,body{{height:auto;overflow:visible;}}.toolbar,.search-box{{display:none !important;}}.main{{grid-template-columns:1fr;height:auto;}}.drawer{{border-left:none;border-top:1px solid #cbd5e1;}}}}
</style>
</head>
<body>
<div class="shell">
  <header class="topbar">
    <div>
      <h1>{_esc(root_name)} · 多级股权穿透图谱</h1>
      <div class="meta">穿透模式：{_esc(mode_cn)} | 实际控制人：{_esc(ac_label)} | 向上 {counts.get('upward_nodes', 0)} 节点(深L{counts.get('max_up_depth', 0)}) / 向下 {counts.get('downward_nodes', 0)} 节点(深L{counts.get('max_down_depth', 0)})</div>
    </div>
    <div class="toolbar">
      <button class="btn" id="btnZoomIn" type="button">放大 +</button>
      <button class="btn" id="btnZoomOut" type="button">缩小 -</button>
      <button class="btn" id="btnReset" type="button">居中复位</button>
      <button class="btn active" data-dir="all" type="button">双向全景</button>
      <button class="btn" data-dir="up" type="button">仅看向上股东</button>
      <button class="btn" data-dir="down" type="button">仅看对外投资</button>
      <button class="btn" id="btnL1" type="button">折叠至L1</button>
      <button class="btn" id="btnAllLvl" type="button">展开全部</button>
      <button class="btn" id="btnTheme" type="button">切换浅色</button>
      <button class="btn" id="btnCsv" type="button">导出路径CSV</button>
    </div>
  </header>
  <div class="main">
    <div class="canvas-wrap" id="canvasWrap">
      <div class="search-box">
        <input id="nodeSearch" type="text" placeholder="搜索股东 / 被投企业名...">
        <button class="btn" id="btnClearSearch" style="padding:2px 8px;color:var(--text);border-color:var(--border);" type="button">清除</button>
      </div>
      {svg_html}
      <div class="legend">
        <span><i class="dot" style="background:#38bdf8;"></i>向上企业股东</span>
        <span><i class="dot" style="background:#f59e0b;"></i>自然人股东</span>
        <span><i class="dot" style="background:#10b981;"></i>对外投资企业</span>
        <span><i class="dot" style="background:#ef4444;"></i>注销/吊销主体</span>
        <span>提示：滚轮缩放、左键拖拽平移、点击节点高亮完整穿透链路</span>
      </div>
    </div>
    <aside class="drawer">
      <div class="card">
        <h3>当前选中主体档案</h3>
        <div id="nodeDetail">
          <div class="kv"><span>企业名称</span><strong>{_esc(root_name)}</strong></div>
          <div class="kv"><span>统一社会信用代码</span><span>{_esc(root.get('credit_code', '-'))}</span></div>
          <div class="kv"><span>法定代表人</span><span>{_esc(root.get('legal_rep', '-'))}</span></div>
          <div class="kv"><span>注册资本</span><span>{_esc(root.get('reg_capital', '-'))}</span></div>
          <div class="kv"><span>经营状态</span><span>{_esc(root.get('oper_status', '-'))}</span></div>
        </div>
      </div>
      <div class="card">
        <h3>实际控制人（官方接口口径）</h3>
        <div class="kv"><span>实控人</span><strong>{_esc(ac.get('name', '-'))}</strong></div>
        <div class="kv"><span>控制人类型</span><span>{_esc(ac.get('entity_type', '-'))}</span></div>
        <div class="kv"><span>累计控制比例</span><span>{_esc(ac.get('total_percent', '-'))}</span></div>
        {"".join(f'<div class="path-item" style="margin-top:6px;">{_esc(_format_controller_path(p, root_name=root_name))}</div>' for p in (ac.get("paths") or [])[:4])}
        <div style="font-size:11px;color:var(--muted);margin-top:6px;">{_esc(ac.get('note', ''))}</div>
      </div>
      <div class="card">
        <h3>口径说明（比例精度铁律）</h3>
        <div style="font-size:11.5px;color:var(--muted);">{_esc(pen.get('ratio_discipline_note'))}</div>
      </div>
      <div class="card">
        <h3>关联穿透路径</h3>
        <div id="pathList">
          {"".join(f'<div class="path-item">{_esc(p["path"])}</div>' for p in (pen.get("upward_paths") or [])[:6]) or '<div style="font-size:12px;color:var(--muted);">点击图谱节点查看穿透链路</div>'}
        </div>
      </div>
      {partner_card_html}
      <div class="card">
        <h3>{f_card_title}</h3>
        <div class="kv"><span>循环/交叉持股线索</span><strong>{f_kpis.get('cycle_count', 0)} 项</strong></div>
        <div class="kv"><span>非存续被投 / 零实缴股东</span><strong>{f_kpis.get('abnormal_or_revoked_subs', 0)} / {f_kpis.get('zero_paid_holders', 0)}</strong></div>
        {l4_kv_html}
        <div style="margin-top:8px;">{f_items_html}</div>
      </div>
    </aside>
  </div>
</div>
<script>
const GRAPH_DATA = {graph_json};
(function(){{
  const svg=document.getElementById('equitySvg'), vp=document.getElementById('viewport'), wrap=document.getElementById('canvasWrap');
  let scale=1, tx=0, ty=0, dirFilter='all', maxLvl=99, dragging=false, sx=0, sy=0;
  function applyTransform(){{ vp.setAttribute('transform', `translate(${{tx}},${{ty}}) scale(${{scale}})`); }}
  wrap.addEventListener('wheel', e=>{{ e.preventDefault(); const f=e.deltaY<0?1.12:0.89; scale=Math.min(3.5,Math.max(0.25,scale*f)); applyTransform(); }}, {{passive:false}});
  wrap.addEventListener('mousedown', e=>{{ if(e.target.closest('.search-box')) return; dragging=true; sx=e.clientX-tx; sy=e.clientY-ty; }});
  window.addEventListener('mousemove', e=>{{ if(!dragging) return; tx=e.clientX-sx; ty=e.clientY-sy; applyTransform(); }});
  window.addEventListener('mouseup', ()=>{{ dragging=false; }});

  document.getElementById('btnZoomIn').onclick=()=>{{ scale=Math.min(3.5,scale*1.2); applyTransform(); }};
  document.getElementById('btnZoomOut').onclick=()=>{{ scale=Math.max(0.25,scale*0.82); applyTransform(); }};
  document.getElementById('btnReset').onclick=()=>{{ scale=1; tx=0; ty=0; applyTransform(); resetHighlight(); }};
  document.getElementById('btnTheme').onclick=()=>document.body.classList.toggle('light');

  function applyVisibility(){{
    document.querySelectorAll('.eq-node,.eq-edge').forEach(el=>{{
      const d=el.getAttribute('data-dir'), lvl=parseInt(el.getAttribute('data-level')||'0',10);
      const show=(d==='root') || ((dirFilter==='all'||d===dirFilter) && lvl<=maxLvl);
      el.style.display = show ? '' : 'none';
    }});
  }}
  document.querySelectorAll('[data-dir]').forEach(btn=>{{
    if(!btn.classList.contains('btn')) return;
    btn.onclick=()=>{{
      document.querySelectorAll('.toolbar .btn[data-dir]').forEach(b=>b.classList.remove('active'));
      btn.classList.add('active');
      dirFilter=btn.getAttribute('data-dir'); applyVisibility();
    }};
  }});
  document.getElementById('btnL1').onclick=()=>{{ maxLvl=1; applyVisibility(); }};
  document.getElementById('btnAllLvl').onclick=()=>{{ maxLvl=99; applyVisibility(); }};

  const nodeMap = Object.fromEntries((GRAPH_DATA.nodes||[]).map(n=>[n.id, n]));
  function esc(s){{return String(s??'').replace(/[&<>"]/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[c]));}}
  function resetHighlight(){{
    document.querySelectorAll('.eq-node,.eq-edge').forEach(el=>el.classList.remove('dimmed','highlighted'));
  }}
  function selectNode(id){{
    resetHighlight();
    if(id==='ROOT'){{
      const r=GRAPH_DATA.root||{{}};
      document.getElementById('nodeDetail').innerHTML=`<div class="kv"><span>企业名称</span><strong>${{esc(r.name)}}</strong></div><div class="kv"><span>统一社会信用代码</span><span>${{esc(r.credit_code)}}</span></div><div class="kv"><span>法定代表人</span><span>${{esc(r.legal_rep)}}</span></div><div class="kv"><span>注册资本</span><span>${{esc(r.reg_capital)}}</span></div><div class="kv"><span>经营状态</span><span>${{esc(r.oper_status)}}</span></div>`;
      return;
    }}
    const n=nodeMap[id]; if(!n) return;
    const activeIds=new Set(n.path_ids||[id]);
    document.querySelectorAll('.eq-node').forEach(el=>{{
      const eid=el.getAttribute('data-id');
      if(activeIds.has(eid)) el.classList.add('highlighted'); else el.classList.add('dimmed');
    }});
    document.querySelectorAll('.eq-edge').forEach(el=>{{
      const nid=el.getAttribute('data-node');
      if(!activeIds.has(nid)) el.classList.add('dimmed');
    }});
    document.getElementById('nodeDetail').innerHTML=`<div class="kv"><span>主体名称</span><strong>${{esc(n.name)}}</strong></div><div class="kv"><span>方向与层级</span><span>${{n.direction==='up'?'向上股东':'对外投资'}} · L${{n.level}}</span></div><div class="kv"><span>主体类型</span><span>${{esc(n.entity_type)}}</span></div><div class="kv"><span>本跳直接比例</span><strong>${{esc(n.ratio)}}</strong></div><div class="kv"><span>出资/注册资本</span><span>${{esc(n.capital)}}</span></div><div class="kv"><span>经营状态</span><span>${{esc(n.status)}}</span></div><div class="kv"><span>所属地区</span><span>${{esc(n.region)}}</span></div>`;
    const matched=(n.direction==='up'?GRAPH_DATA.upward_paths:GRAPH_DATA.downward_paths).filter(p=>p.entity===n.name);
    document.getElementById('pathList').innerHTML=matched.map(p=>`<div class="path-item">${{esc(p.path)}}</div>`).join('') || '<div class="path-item">'+esc(n.name)+'</div>';
  }}
  document.querySelectorAll('.eq-node').forEach(el=>{{
    el.addEventListener('click', ()=>selectNode(el.getAttribute('data-id')));
  }});
  const sInput=document.getElementById('nodeSearch');
  sInput.addEventListener('input', ()=>{{
    const q=sInput.value.trim().toLowerCase();
    if(!q){{ resetHighlight(); return; }}
    document.querySelectorAll('.eq-node').forEach(el=>{{
      const nm=(el.getAttribute('data-name')||'').toLowerCase();
      if(el.getAttribute('data-id')==='ROOT' || nm.includes(q)) el.classList.add('highlighted'), el.classList.remove('dimmed');
      else el.classList.add('dimmed'), el.classList.remove('highlighted');
    }});
  }});
  document.getElementById('btnClearSearch').onclick=()=>{{ sInput.value=''; resetHighlight(); }};
  document.getElementById('btnCsv').onclick=()=>{{
    const head=['方向','层级','穿透路径','主体名称','主体类型','直接比例(原值)','资本','经营状态','地区'];
    const rows=[...(GRAPH_DATA.upward_paths||[]).map(p=>['向上股东',p.level,p.path,p.entity,p.entity_type,p.direct_ratio_display,p.capital,p.status,p.region]),
                ...(GRAPH_DATA.downward_paths||[]).map(p=>['对外投资',p.level,p.path,p.entity,p.entity_type,p.direct_ratio_display,p.capital,p.status,p.region])];
    const csv=[head].concat(rows).map(r=>r.map(v=>'"'+String(v??'').replace(/"/g,'""')+'"').join(',')).join('\\n');
    const blob=new Blob(['\\uFEFF'+csv],{{type:'text/csv;charset=utf-8;'}});
    const a=document.createElement('a'); a.href=URL.createObjectURL(blob); a.download='多级股权穿透路径.csv'; a.click();
  }};
}})();
</script>
</body>
</html>"""
