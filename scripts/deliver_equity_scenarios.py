#!/usr/bin/env python3
"""Bespoke V2 multi-format deliverables for `conflict_check` and `portfolio` scenarios.

Generates four synchronized outputs (100% self-contained inside `enterprise-skill`):
  1. Flagship Dual-Mode HTML (Interactive Board + Offline ECharts SVGs + Native A4 Print/PDF)
  2. Multi-sheet Styled Excel Workbook (.xlsx)
  3. Editable Institutional Word Report (.docx) with Navy Cover & 2x Retina Figures
  4. Executive IM Decision Brief (.md)
"""
from __future__ import annotations

import html as _html
import io
import json
import math
import pathlib
import re
import tempfile
import unicodedata
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import docx
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt, RGBColor
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from chart_evidence import bind_chart_sources, launch_chart_browser, describe_reading
from equity_forensics import build_equity_forensics
from equity_penetration import (
    _format_controller_path,
    build_equity_penetration,
    source_ratio_percent,
)
from equity_scenarios import bidding_scope_text, get_scenario_meta, resolve_scenario_mode, short_entity_name
import risk_time_split as _rts
from static_charts import embed_static_charts
from v2_visual_kit import (
    DOMAIN_GLOSSARY,
    DOMAIN_REF_BASIS,
    V2_ENHANCE_CSS,
    get_domain_glossary,
    highlight_conclusion_html,
    highlight_conclusion_markdown,
    sanitize_scope_copy,
)

# --------------------------------------------------------------------------- #
# Scenario glossaries & shared helpers
# --------------------------------------------------------------------------- #

_SCENARIO_GLOSSARY: Dict[str, List[Tuple[str, str]]] = {
    "conflict_check": [
        ("发现直接关联", "主体有直接持股、同一实际控制人、同一法定代表人或经身份核实的高管交叉任职，或至少3名实质共同股东。涉及投标资格时，应进一步核实是否符合相关限制条件。"),
        ("发现间接关联", "查得共同投资、间接股东重合、子公司法定代表人重合或园区地址相同等线索，建议核对记录并要求出具独立投标和无利益冲突的书面说明。"),
        ("未发现实质关联", "在已查工商登记、实际控制人、四级股东、对外投资及董监高记录中未发现实质关联。共同证券托管记录另列。"),
        ("公众名义持有人隔离", "针对上市公司普遍出现的 HKSCC（香港中央结算）、全国社保基金、公募基金托管席位，系统自动归类为非控制型公共席位，避免将二级市场托管机构误判为一致行动人。"),
        ("比例精度纪律", "所有直接与多层持股比例均保留原始披露精度，不做固定小数四舍五入，也不逐层相乘或倒算间接持股比例。"),
        ("近期及历史司法记录", "严格以 12 个月为窗口区分当前存续/近12个月新增涉诉动态与12个月前历史已结案件，避免历史陈案误导对参评主体当前履约能力的判断。"),
    ],
    "portfolio": [
        ("对外投资归并", "将四级股权穿透图谱返回的已披露投资清单与对外投资工商详情按企业主键归并去重，合并已披露的注销、吊销主体及上市标识与经营范围字段。"),
        ("存续率与非存续壳体", "按工商经营状态将全量被投企业划分为存续/营业、注销、吊销/撤销等桶位；吊销主体须重点核查历史税务清算与连带风险隔离，有效资产评估应剔除非存续主体。"),
        ("比例精度纪律", "每家被投资企业的持股比例严格保留原始披露精度（如 7.68663141%、100%），不固定小数舍入，也不手工逐层相乘推算二级以下间接持股比例。"),
        ("上市/挂牌系企业", "基于对外投资上市状态标识与资本市场板块标签汇总的参控股公众企业，涵盖 A股、港股、美股以及新三板、新四板挂牌公司。"),
        ("二级控股平台枢纽", "基于四级穿透树统计下挂二级至四级下属企业数量最多的核心一级子公司，用于快速识别集团内部核心持股与业务承载平台。"),
        ("近期及历史司法记录", "按 12 个月窗口将企业失信、限高、被执行、裁判文书及开庭公告拆分为当前存续/近12个月与历史已结两轨，清晰呈现当前真实信用状态。"),
    ],
}


def _esc(val: Any) -> str:
    return _html.escape(str(val if val is not None else "-"), quote=True)


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", str(name or "").strip()).strip("_")
    return (cleaned or "企业专项分析")[:40]


def _safe_excel(val: Any) -> Any:
    if isinstance(val, str) and len(val) > 1 and val[0] in ("=", "+", "-", "@"):
        return "'" + val
    return val


def _bid_profile_coverage(profile: Mapping[str, Any]) -> str:
    fetched = profile.get("bid_fetched", 0)
    if window := profile.get("bid_source_window"):
        return f"显示上限 {window:,} 条（已采 {fetched:,} 条）"
    return f"{_clean_text(profile.get('bid_total'))}（采{fetched}）"


def _clean_text(val: Any, default: str = "-") -> str:
    if val in (None, "", [], {}):
        return default
    txt = sanitize_scope_copy(" ".join(str(val).split()).strip())
    txt = re.sub(r"\*\*([^*]+)\*\*", r"\1", txt).replace("**", "")
    return txt or default


# --------------------------------------------------------------------------- #
# Interactive JS & shared HTML primitives
# --------------------------------------------------------------------------- #

_INTERACTIVE_JS = r"""
function filterTableRows(inputId, bodyId, selId, selCol){
  var q = (document.getElementById(inputId) ? document.getElementById(inputId).value : '').trim().toLowerCase();
  var sv = (selId && document.getElementById(selId)) ? document.getElementById(selId).value : '';
  var tbody = document.getElementById(bodyId);
  if(!tbody) return;
  var filtering = !!(q || sv);
  var shown = 0;
  tbody.querySelectorAll('tr').forEach(function(tr){
    if(tr.classList.contains('empty-row')) return;
    var okQ = !q || tr.textContent.toLowerCase().indexOf(q) >= 0;
    var okS = true;
    if(sv && typeof selCol === 'number'){
      var td = tr.children[selCol];
      okS = td ? td.textContent.trim().indexOf(sv) >= 0 : false;
    }
    var okFold = filtering || tr.getAttribute('data-expanded') === '1' || !tr.classList.contains('row-extra');
    var vis = okQ && okS && okFold;
    tr.style.display = vis ? 'table-row' : 'none';
    if(vis) shown++;
  });
  var pill = document.getElementById(bodyId + '_cnt');
  if(pill) pill.textContent = '当前显示 ' + shown + ' 条';
}

function toggleFoldRows(bodyId, btn){
  var tbody = document.getElementById(bodyId);
  if(!tbody) return;
  var nextOpen = btn.getAttribute('data-open') !== '1';
  btn.setAttribute('data-open', nextOpen ? '1' : '0');
  tbody.querySelectorAll('tr.row-extra').forEach(function(tr){
    tr.setAttribute('data-expanded', nextOpen ? '1' : '0');
    tr.style.display = nextOpen ? 'table-row' : 'none';
  });
  var tot = btn.getAttribute('data-total') || '';
  var lim = btn.getAttribute('data-limit') || '25';
  btn.textContent = nextOpen ? ('收起至前 ' + lim + ' 条') : ('展开全部 ' + tot + ' 条');
  var vis = 0;
  tbody.querySelectorAll('tr').forEach(function(tr){
    if(!tr.classList.contains('empty-row') && window.getComputedStyle(tr).display !== 'none') vis++;
  });
  var pill = document.getElementById(bodyId + '_cnt');
  if(pill) pill.textContent = '当前显示 ' + vis + ' 条';
}

function exportScenarioCsv(tableId, filename){
  var tbl = document.getElementById(tableId);
  if(!tbl) return;
  var rows = [];
  tbl.querySelectorAll('tr').forEach(function(tr){
    if(tr.classList.contains('empty-row')) return;
    if(tr.style.display === 'none' && !tr.classList.contains('row-extra')) return;
    var cols = [];
    tr.querySelectorAll('th,td').forEach(function(cell){
      var t = (cell.textContent || '').replace(/\s+/g, ' ').trim().replace(/"/g, '""');
      cols.push('"' + t + '"');
    });
    if(cols.length) rows.push(cols.join(','));
  });
  var blob = new Blob(['\uFEFF' + rows.join('\n')], {type: 'text/csv;charset=utf-8;'});
  var a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  setTimeout(function(){ URL.revokeObjectURL(a.href); a.remove(); }, 300);
}

(function(){
  if(typeof echarts === 'undefined' || typeof handaasChartOption !== 'function') return;
  var charts = [];
  document.querySelectorAll('.chart-frame').forEach(function(frame){
    var c = frame.querySelector('.chart-canvas');
    if(!c) return;
    try{
      var spec = JSON.parse(c.getAttribute('data-spec') || 'null');
      var opt = handaasChartOption(spec);
      if(!opt) return;
      var inst = echarts.init(c);
      inst.setOption(opt);
      frame.setAttribute('data-chart-state', 'ready');
      charts.push(inst);
    }catch(e){}
  });
  if(charts.length){
    window.addEventListener('resize', function(){
      charts.forEach(function(ch){ try{ ch.resize(); }catch(e){} });
    });
  }
})();
"""


def _sec_head(num: str, title: str, sub: str = "", badge: str = "") -> str:
    sub_h = f'<p class="bv-sec-sub">{_esc(sub)}</p>' if sub else ""
    bdg_h = f'<span class="v2-badge">{_esc(badge)}</span>' if badge else ""
    return (
        '<div class="bv-sec-head"><div>'
        f'<div class="bv-sec-title-row"><span class="bv-sec-num">{_esc(num)}</span><h2 class="bv-sec-h2">{_esc(title)}</h2></div>'
        f'{sub_h}</div>{bdg_h}</div>'
    )


def _render_caliber_bento(cf: Mapping[str, Any]) -> str:
    pts = [str(x).strip() for x in (cf.get("attention_points") or []) if str(x or "").strip()]
    attn_cards = "".join(
        f'<div class="bv-attn-item"><span class="bv-attn-num">{i:02d}</span><span>{highlight_conclusion_html(pt)}</span></div>'
        for i, pt in enumerate(pts, start=1)
    )
    attn_block = (
        f'<div class="bv-cal-attn"><div class="bv-cal-k">需要注意的点</div><div class="bv-attn-grid">{attn_cards}</div></div>'
        if attn_cards else ""
    )
    return (
        '<div class="bv-bento-caliber">'
        '<div class="bv-cal-top">'
        f'<div class="bv-cal-box"><div class="bv-cal-k">数据范围</div><div class="bv-cal-v">{highlight_conclusion_html(cf.get("data_scope") or "-")}</div></div>'
        f'<div class="bv-cal-box ref"><div class="bv-cal-k">参考依据</div><div class="bv-cal-v">{highlight_conclusion_html(cf.get("reference_basis") or "-")}</div></div>'
        '</div>'
        f'{attn_block}'
        '</div>'
    )


def _render_hygiene_block(hyg: Mapping[str, Any]) -> str:
    raw_c = int(hyg.get("raw_records") or hyg.get("raw_count") or 0)
    cln_c = int(hyg.get("clean_records") or hyg.get("clean_count") or raw_c)
    ded_c = int(hyg.get("dedup_removed") or 0)
    ano_c = int(hyg.get("anomaly_count") or 0)
    funnel = (
        '<div class="bv-funnel">'
        f'<div class="bv-fcard"><div class="bv-flbl">原始核查记录</div><div class="bv-fval">{raw_c} 条</div></div>'
        f'<div class="bv-fcard ok"><div class="bv-flbl">清洗有效可用</div><div class="bv-fval">{cln_c} 条</div></div>'
        f'<div class="bv-fcard info"><div class="bv-flbl">去重归并拦截</div><div class="bv-fval">{ded_c} 条</div></div>'
        f'<div class="bv-fcard warn"><div class="bv-flbl">校准/标记异常</div><div class="bv-fval">{ano_c} 处</div></div>'
        '</div>'
    ) if (raw_c or cln_c) else ""
    findings = [dict(x) for x in (hyg.get("findings_and_actions") or []) if isinstance(x, Mapping)]
    cards = "".join(
        '<article class="bv-issue-card">'
        f'<div class="bv-issue-head"><span class="bv-issue-title">{_esc(it.get("问题类型") or "数据核查")}</span><span class="bv-issue-badge">已核查处理</span></div>'
        f'<div class="bv-issue-find"><strong>发现情况：</strong>{highlight_conclusion_html(it.get("发现情况") or "-")}</div>'
        f'<div class="bv-issue-fix"><strong>处理方式：</strong>{highlight_conclusion_html(it.get("处理方式") or "-")}</div>'
        '</article>'
        for it in findings
    )
    return f'{funnel}<div class="bv-issue-grid">{cards}</div>'


def _chart_card(title: str, subtitle: str, spec: Mapping[str, Any]) -> str:
    spec_json = _html.escape(json.dumps(spec, ensure_ascii=False), quote=True)
    sub = f'<div class="chart-sub">{_esc(subtitle)}</div>' if subtitle else ""
    return (
        '<div class="chart-card">'
        f'<div class="panel-title"><span>{_esc(title)}</span><span class="badge">矢量图表</span></div>'
        f'{sub}'
        f'<div class="chart-canvas" data-chart="{_esc(spec.get("type", "bar"))}" data-spec="{spec_json}"></div>'
        '</div>'
    )


def _render_conflict_topology_svg(profiles: Sequence[Mapping[str, Any]], pairs: Sequence[Mapping[str, Any]]) -> str:
    """Render a deterministic crisp inline SVG relationship topology graph for N entities."""
    n = len(profiles)
    if n < 2:
        return ""
    w, h = 920, 320
    cx, cy = w / 2.0, h / 2.0 + 6
    coords: List[Tuple[float, float]] = []
    if n == 2:
        coords = [(230.0, cy), (690.0, cy)]
    elif n == 3:
        coords = [(210.0, 92.0), (710.0, 92.0), (460.0, 248.0)]
    else:
        rx, ry = 310.0, 108.0
        for idx in range(n):
            ang = -math.pi / 2 + 2 * math.pi * idx / n
            coords.append((cx + rx * math.cos(ang), cy + ry * math.sin(ang)))
    pos_map = {str(p["name"]): coords[idx] for idx, p in enumerate(profiles)}

    edge_style = {
        "red": ("#dc2626", "3.2", "", "#fee2e2", "#991b1b"),
        "yellow": ("#d97706", "2.6", "7,4", "#fef3c7", "#92400e"),
        "green": ("#16a34a", "1.8", "4,4", "#dcfce7", "#166534"),
    }

    parts = [
        f'<svg id="conflictTopoSvg" viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" width="100%" height="100%" style="display:block;max-height:330px;background:#f8fafc;border-radius:9px;border:1px solid #dbe5f0;">',
        '<text x="18" y="24" fill="#0f3a6e" font-size="13" font-weight="800">参评主体两两关联拓扑与冲突分级视图</text>',
        '<g font-size="11" font-weight="700">'
        '<circle cx="570" cy="20" r="5" fill="#dc2626"/><text x="580" y="24" fill="#991b1b">发现直接关联</text>'
        '<circle cx="672" cy="20" r="5" fill="#d97706"/><text x="682" y="24" fill="#92400e">发现间接关联</text>'
        '<circle cx="774" cy="20" r="5" fill="#16a34a"/><text x="784" y="24" fill="#166534">未发现实质关联</text>'
        '</g>',
    ]
    edge_counts = dict.fromkeys(edge_style, 0)
    for p in pairs:
        p1 = pos_map.get(str(p["entity_a"]))
        p2 = pos_map.get(str(p["entity_b"]))
        if not p1 or not p2:
            continue
        grade = str(p["grade_code"])
        if grade in edge_counts:
            edge_counts[grade] += 1
        stroke, sw, dash, pill_bg, pill_fg = edge_style.get(str(p["grade_code"]), edge_style["green"])
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        parts.append(f'<line x1="{p1[0]:.1f}" y1="{p1[1]:.1f}" x2="{p2[0]:.1f}" y2="{p2[1]:.1f}" stroke="{stroke}" stroke-width="{sw}"{dash_attr}/>')
        mx, my = (p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0
        # concise edge tag
        if p["grade_code"] == "red":
            dl = p.get("direct_links") or []
            et = f"直接持股 {dl[0]['ratio_verbatim']}" if dl else "发现直接关联"
        elif p["grade_code"] == "yellow":
            si = p.get("shared_investments") or []
            et = f"共同投资 {len(si)} 家" if si else "间接关联线索"
        else:
            et = "未发现实质关联"
        pw = max(126, len(et) * 10 + 18)
        parts.append(
            f'<rect x="{mx - pw/2:.1f}" y="{my - 12:.1f}" width="{pw}" height="24" rx="12" fill="{pill_bg}" stroke="{stroke}" stroke-width="1.3"/>'
            f'<text x="{mx:.1f}" y="{my + 4:.1f}" text-anchor="middle" fill="{pill_fg}" font-size="11" font-weight="700">{_esc(et)}</text>'
        )
    for idx, prof in enumerate(profiles):
        x, y = coords[idx]
        nw, nh = 228.0, 56.0
        bid_total = prof.get("bid_total")
        bid_label = f"标讯 {bid_total} 条" if bid_total is not None else f"标讯已采 {_clean_text(prof.get('bid_fetched'))} 条"
        parts.append(
            f'<g>'
            f'<rect x="{x - nw/2:.1f}" y="{y - nh/2:.1f}" width="{nw}" height="{nh}" rx="9" fill="#0b3768" stroke="#38bdf8" stroke-width="2"/>'
            f'<text x="{x:.1f}" y="{y - 5:.1f}" text-anchor="middle" fill="#ffffff" font-size="12.5" font-weight="700">{_esc(prof["short_name"])}</text>'
            f'<text x="{x:.1f}" y="{y + 14:.1f}" text-anchor="middle" fill="#bae6fd" font-size="10">法代：{_esc(prof["legal_rep"])} ｜ 投资 {prof["invest_count"]} 家 ｜ {bid_label}</text>'
            f'</g>'
        )
    parts.append("</svg>")
    reading = (
        f"图中连接 {n} 家参评主体，发现直接关联 {edge_counts['red']} 对，"
        f"发现间接关联 {edge_counts['yellow']} 对，未发现实质关联 {edge_counts['green']} 对。"
    )
    return describe_reading("\n".join(parts), reading)


def _html_shell(
    *,
    title: str,
    subject_name: str,
    hero_sub: str,
    hero_pill: str,
    nav_links: Sequence[Tuple[str, str]],
    body_html: str,
    gen_date: str,
) -> str:
    vendor_path = pathlib.Path(__file__).resolve().parents[1] / "assets" / "vendor" / "echarts.min.js"
    vendor_js = vendor_path.read_text(encoding="utf-8") if vendor_path.exists() else ""
    nav_html = (
        '<nav class="v2-quicknav" aria-label="板块直达"><div class="v2-quicknav-in">'
        '<span style="font-size:11.5px;font-weight:700;color:var(--muted);">板块直达：</span>'
        + "".join(f'<a class="v2-qlink" href="{h}">{_esc(l)}</a>' for h, l in nav_links)
        + '</div></nav>'
    )
    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(subject_name)} — {_esc(title)}</title>
<style>
:root {{
  --bg:#f4f7fb; --card:#ffffff; --ink:#0f172a; --muted:#64748b;
  --navy:#0f3a6e; --accent:#0284c7; --border:#dbe5f0; --badge:#e8f2fc; --badge-fg:#0b4f94;
}}
body.theme-dark {{
  --bg:#09111f; --card:#101c30; --ink:#e2e8f0; --muted:#94a3b8;
  --navy:#1d4ed8; --accent:#38bdf8; --border:#1e304d; --badge:#172b4d; --badge-fg:#93c5fd;
}}
*{{box-sizing:border-box;}}
html{{scroll-behavior:smooth;}}
body{{margin:0;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;background:var(--bg);color:var(--ink);line-height:1.55;}}
.topbar{{background:linear-gradient(120deg,#082040,#0f4c81 62%,#0284c7);color:#fff;padding:20px 26px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:14px;}}
.topbar-title-row{{display:flex;align-items:center;gap:10px;flex-wrap:wrap;}}
.topbar h1{{margin:0;font-size:20px;letter-spacing:.2px;}}
.hero-pill{{background:rgba(255,255,255,.16);border:1px solid rgba(255,255,255,.32);color:#fff;padding:2px 10px;border-radius:999px;font-size:11px;font-weight:700;}}
.sub{{font-size:12px;opacity:.92;margin-top:5px;}}
.actions{{display:flex;gap:8px;flex-wrap:wrap;}}
.btn{{border:1px solid rgba(255,255,255,.35);background:rgba(255,255,255,.12);color:#fff;padding:7px 12px;border-radius:6px;cursor:pointer;font-size:12px;font-weight:600;}}
.btn:hover{{background:rgba(255,255,255,.24);}}
.btn-primary{{background:#ffffff;color:#0b2952;border-color:#ffffff;font-weight:700;}}
.btn-mini{{border:1px solid var(--border);background:var(--bg);color:var(--ink);padding:4px 10px;border-radius:6px;cursor:pointer;font-size:12px;font-weight:600;}}
.btn-mini:hover{{background:var(--navy);color:#fff;border-color:var(--navy);}}
.wrap{{max-width:1380px;margin:0 auto;padding:18px 20px 44px;display:flex;flex-direction:column;gap:16px;}}
.kpi-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(205px,1fr));gap:12px;}}
.kpi{{background:var(--bg);border:1px solid var(--border);border-top:3px solid var(--navy);border-radius:10px;padding:12px 14px;}}
.kpi .label{{font-size:12px;color:var(--muted);font-weight:600;}}
.kpi .val{{font-size:20px;font-weight:800;color:var(--navy);margin:4px 0;font-variant-numeric:tabular-nums;}}
body.theme-dark .kpi .val{{color:var(--accent);}}
.kpi .hint{{font-size:11.5px;color:var(--muted);line-height:1.45;}}
.chart-grid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;}}
@media (max-width:920px){{.chart-grid{{grid-template-columns:1fr;}}}}
.chart-card,.card{{background:var(--card);border:1px solid var(--border);border-radius:11px;padding:16px 18px;scroll-margin-top:56px;}}
.panel-title{{font-weight:700;color:var(--navy);font-size:14.5px;margin-bottom:8px;border-bottom:2px solid var(--border);padding-bottom:6px;display:flex;justify-content:space-between;align-items:center;gap:8px;}}
body.theme-dark .panel-title{{color:var(--accent);}}
.chart-sub{{font-size:11.5px;color:var(--muted);margin:-2px 0 8px;}}
.chart-canvas{{width:100%;height:300px;}}
.card-head-row{{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:10px;}}
.filter-bar{{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px;}}
.filter-bar input[type="search"],.filter-bar select{{padding:6px 10px;border:1px solid var(--border);border-radius:6px;background:var(--card);color:var(--ink);font-size:12.5px;}}
.filter-bar input[type="search"]{{min-width:240px;}}
.cnt-pill{{font-size:11.5px;color:var(--muted);margin-left:auto;}}
table{{width:100%;border-collapse:collapse;font-size:12.5px;}}
th{{background:var(--navy);color:#fff;text-align:left;padding:8px 10px;font-weight:600;white-space:nowrap;}}
td{{padding:8px 10px;border-bottom:1px solid var(--border);vertical-align:top;}}
tbody tr:nth-child(even){{background:rgba(148,163,184,.05);}}
.badge{{display:inline-block;padding:2px 8px;border-radius:999px;background:var(--badge);color:var(--badge-fg);font-size:11px;font-weight:600;white-space:nowrap;}}
.pill-ok{{display:inline-block;padding:2px 8px;border-radius:999px;background:#dcfce7;color:#166534;font-size:11px;font-weight:700;white-space:nowrap;}}
.pill-warn{{display:inline-block;padding:2px 8px;border-radius:999px;background:#fef3c7;color:#92400e;font-size:11px;font-weight:700;white-space:nowrap;}}
.pill-risk{{display:inline-block;padding:2px 8px;border-radius:999px;background:#fee2e2;color:#b91c1c;font-size:11px;font-weight:700;white-space:nowrap;}}
.row-extra{{display:none;}}tr.row-extra[data-expanded="1"],tr.row-extra[data-open="1"]{{display:table-row;}}
.num-col{{text-align:right;font-variant-numeric:tabular-nums;font-weight:600;white-space:nowrap;}}
.exec-card.tone-risk{{border-left-color:#dc2626;}}
.exec-card.tone-risk .exec-tag{{background:#fee2e2;color:#b91c1c;}}
.note-banner{{margin-top:10px;padding:10px 13px;border-radius:8px;background:rgba(2,132,199,.07);border-left:3.5px solid #0284c7;font-size:12px;color:var(--ink);line-height:1.55;}}
{V2_ENHANCE_CSS}
@media print{{
  .row-extra{{display:table-row !important;}}
  .btn-mini,.filter-bar{{display:none !important;}}
  .chart-grid{{grid-template-columns:repeat(2,minmax(0,1fr)) !important;gap:10px !important;}}
  .chart-frame{{height:245px !important;}}
}}
</style>
</head>
<body>
<header class="topbar">
  <div>
    <div class="topbar-title-row">
      <h1>{_esc(subject_name)} · {_esc(title)}</h1>
      <span class="hero-pill">{_esc(hero_pill)}</span>
    </div>
    <div class="sub">{_esc(hero_sub)}</div>
  </div>
  <div class="actions">
    <button class="btn" onclick="document.body.classList.toggle('theme-dark')">深浅切换</button>
    <button class="btn btn-primary" onclick="window.print()">打印 / 导出 PDF</button>
  </div>
</header>
{nav_html}
<main class="wrap">
{body_html}
<footer class="v2-print-footer">{_esc(subject_name)} · {_esc(title)}（A4 规范打印视图） · 生成日期 {_esc(gen_date)}</footer>
</main>
<script>{vendor_js}</script>
<script>{_INTERACTIVE_JS}</script>
</body>
</html>"""
    if 'class="chart-canvas"' in doc:
        return embed_static_charts(doc, vendor_path)
    return doc


# --------------------------------------------------------------------------- #
# 1. HTML Renderers (conflict_check & portfolio)
# --------------------------------------------------------------------------- #

_CONFLICT_GRADES = {"red": "发现直接关联", "yellow": "发现间接关联", "green": "未发现实质关联"}


def _conflict_grade(pair: Dict[str, Any]) -> str:
    return _CONFLICT_GRADES.get(pair.get("grade_code"), pair.get("grade_label") or "-")


def render_conflict_cockpit_html(payload: Mapping[str, Any]) -> str:
    core = payload.get("core_analysis") or {}
    ds = payload.get("data_source") or {}
    m = core.get("conflict_check") or {}
    profiles = list(m.get("profiles") or [])
    pairs = list(m.get("pairwise_checks") or [])
    kpis = m.get("kpis") or {}
    charts = m.get("charts") or {}
    sname = str(m.get("subject_name") or "多主体关联核查")
    gen_date = str(ds.get("generated_at") or "")[:10] or "-"

    # Executive strip (id="v2-exec")
    ec_html = "".join(
        f'<article class="exec-card tone-{_esc(c.get("tone", "navy"))}">'
        f'<div class="exec-head"><span class="exec-tag">{_esc(c.get("tag", "核查说明"))}</span>'
        f'<strong class="exec-title">{_esc(c.get("title", ""))}</strong></div>'
        f'<div class="exec-body">{highlight_conclusion_html(c.get("body", ""))}</div>'
        '</article>'
        for c in (m.get("executive_highlights") or [])[:4]
    )
    exec_strip = (
        '<section class="exec-strip" id="v2-exec">'
        '<div class="exec-strip-head">'
        '<span class="exec-strip-pill">围串标与利益冲突主要发现</span>'
        f'<span class="exec-strip-meta">数据生成日期：{_esc(gen_date)} ｜ 多维股权、人员与司法记录核对</span>'
        '</div>'
        f'<div class="exec-grid">{ec_html}</div>'
        '</section>'
    )

    blocks: List[str] = [exec_strip]

    # 01 Caliber
    blocks.append(
        '<section class="card" id="v2-caliber">'
        + _sec_head("01", "口径与边界", "明确多主体核查范围、比例原值精度纪律与公众托管席位隔离规则", "数据范围 · 参考依据 · 注意事项")
        + _render_caliber_bento(m.get("caliber_formal") or {})
        + '</section>'
    )

    # 02 Data Issues & Hygiene
    blocks.append(
        '<section class="card" id="v2-issues">'
        + _sec_head("02", "数据问题发现以及处理方式", sanitize_scope_copy((m.get("data_hygiene") or {}).get("summary_text") or ""), "透明披露 · 降噪提纯")
        + _render_hygiene_block(m.get("data_hygiene") or {})
        + '</section>'
    )

    # 03 Pairwise Conflict Matrix + Topology SVG + 4 Charts
    kpi_html = (
        '<div class="kpi-grid">'
        f'<div class="kpi"><div class="label">参评主体 / 核查对数</div><div class="val">{kpis.get("entity_count", len(profiles))} 家 / {kpis.get("pair_count", len(pairs))} 组</div><div class="hint">两两全覆盖六维关联冲突排查</div></div>'
        f'<div class="kpi" style="border-top-color:#dc2626;"><div class="label">发现直接关联</div><div class="val" style="color:#dc2626;">{kpis.get("red_count", 0)} 组</div><div class="hint">核实直接持股、同一实际控制人或高管交叉任职等记录</div></div>'
        f'<div class="kpi" style="border-top-color:#d97706;"><div class="label">发现间接关联</div><div class="val" style="color:#b45309;">{kpis.get("yellow_count", 0)} 组</div><div class="hint">结合共同投资等记录复核是否存在利益冲突</div></div>'
        f'<div class="kpi" style="border-top-color:#16a34a;"><div class="label">未发现实质关联</div><div class="val" style="color:#15803d;">{kpis.get("green_count", 0)} 组</div><div class="hint">单独列示 {kpis.get("nominee_shared_holders", 0)} 项公众证券托管席位</div></div>'
        '</div>'
    )

    def _grade_pill(code: str, label: str) -> str:
        cls = "pill-risk" if code == "red" else ("pill-warn" if code == "yellow" else "pill-ok")
        return f'<span class="{cls}">{_esc(label)}</span>'

    pair_rows = "".join(
        f'<tr><td><strong>{_esc(p["short_a"])}</strong> ↔ <strong>{_esc(p["short_b"])}</strong>'
        f'<div style="font-size:11px;color:var(--muted);">{_esc(p["entity_a"])} / {_esc(p["entity_b"])}</div></td>'
        f'<td>{_grade_pill(p["grade_code"], _conflict_grade(p))}</td>'
        f'<td class="num-col">{p["hit_dimensions"]} / 6</td>'
        f'<td>{"是" if p["same_ac"] else "否"}</td>'
        f'<td class="num-col">{len(p["direct_links"])}</td>'
        f'<td class="num-col">{len(p["subst_shared_holders"])}<span style="font-size:11px;color:var(--muted);">（托管{len(p["nominee_shared_holders"])}）</span></td>'
        f'<td class="num-col">{len(p["shared_investments"])}</td>'
        f'<td class="num-col">{len(p["cross_executives"])}</td>'
        f'<td>{highlight_conclusion_html(p["evidence_summary"])}</td>'
        f'<td>{highlight_conclusion_html(p["compliance_action"])}</td></tr>'
        for p in pairs
    ) or '<tr class="empty-row"><td colspan="10" style="color:var(--muted);">暂无两两比对数据。</td></tr>'

    topo_svg = _render_conflict_topology_svg(profiles, pairs)
    charts_html = (
        '<div class="chart-grid" style="margin-top:14px;">'
        + _chart_card("企业关联核查结果分布", "发现直接关联 / 发现间接关联 / 未发现实质关联占比", charts.get("grade_donut") or {})
        + _chart_card("各核查对命中关联维度数（满分 6 维）", "覆盖同实控人、直接持股、实质共同股东、高管交叉、共同投资、地址电话", charts.get("pair_hits_bar") or {})
        + _chart_card("参评主体资本版图与招采体量对照",
                      "对外投资家数与公开标讯已采数" if any(p.get("bid_source_window") for p in profiles)
                      else "全量融合对外投资家数 vs 公开招投标总量", charts.get("entity_scale_bar") or {})
        + _chart_card("参评主体司法风险时效分层对比", "近12个月/当前存续动态项 vs 12个月前历史风险项", charts.get("risk_dual_bar") or {})
        + '</div>'
    )

    blocks.append(
        '<section class="card" id="sec-matrix">'
        + _sec_head("03", "两两冲突分级矩阵与关联拓扑", "自动穿透实际控制人、四级向上股东、已披露的对外投资、董监高与地址片区", "红黄绿三色分级")
        + kpi_html
        + (f'<div style="margin-top:14px;">{topo_svg}</div>' if topo_svg else "")
        + '<div class="card-head-row" style="margin-top:14px;"><div class="panel-title" style="margin:0;border:0;padding:0;"><span>两两关联冲突综合核查矩阵</span></div>'
        + f'<button class="btn-mini" onclick="exportScenarioCsv(\'pairMatrixTbl\',\'两两关联冲突矩阵_{_esc(sname)}.csv\')">导出 CSV</button></div>'
        + '<table id="pairMatrixTbl"><thead><tr><th>核查主体对</th><th>风险等级</th><th>命中维数</th><th>同实控人</th><th>直接持股</th><th>实质共同股东</th><th>共同投资</th><th>高管/法代线索</th><th>关键关联证据</th><th>合规处置建议</th></tr></thead>'
        + f'<tbody>{pair_rows}</tbody></table>'
        + charts_html
        + '</section>'
    )

    # 04 Detailed Evidence Drill-down Tables (zero empty tbody!)
    ev_rows: List[str] = []
    for p in pairs:
        pair_lbl = f"{p['short_a']} ↔ {p['short_b']}"
        if p["same_ac"]:
            ev_rows.append(f'<tr><td>{_esc(pair_lbl)}</td><td><span class="pill-risk">同实际控制人</span></td><td>实控人标识比对</td><td>-</td><td>-</td><td>{_esc(p["same_ac_detail"])}</td></tr>')
        for d in p["direct_links"]:
            ev_rows.append(f'<tr><td>{_esc(pair_lbl)}</td><td><span class="pill-risk">直接/多级持股</span></td><td><strong>{_esc(d["direction"])}</strong></td><td class="num-col">{_esc(d["ratio_verbatim"])}</td><td>第{d["level"]}层</td><td>{_esc(d["relation"])}（来源：{_esc(d.get("source", "-"))}）</td></tr>')
        for sh in p["subst_shared_holders"]:
            ev_rows.append(f'<tr><td>{_esc(pair_lbl)}</td><td><span class="pill-warn">实质共同股东</span></td><td><strong>{_esc(sh["shareholder"])}</strong></td><td class="num-col">{_esc(sh["a_ratio"])} (第{sh["a_level"]}层)</td><td class="num-col">{_esc(sh["b_ratio"])} (第{sh["b_level"]}层)</td><td>非公众托管实质共同股东，须核查一致行动关系</td></tr>')
        for si in p["shared_investments"]:
            ev_rows.append(f'<tr><td>{_esc(pair_lbl)}</td><td><span class="pill-warn">共同对外投资</span></td><td><strong>{_esc(si["investee"])}</strong>（{_esc(si["stock_types"])}）</td><td class="num-col">{_esc(si["a_ratio"])}</td><td class="num-col">{_esc(si["b_ratio"])}</td><td>经营状态：{_esc(si["status"])} ｜ 注册资本：{_esc(si["capital"])}</td></tr>')
        for ex in p["cross_executives"]:
            cls = "pill-risk" if ex.get("is_verified_direct") else "pill-warn"
            ev_rows.append(f'<tr><td>{_esc(pair_lbl)}</td><td><span class="{cls}">董监高/法代线索</span></td><td><strong>{_esc(ex["person"])}</strong></td><td>{_esc(ex["a_role"])}</td><td>{_esc(ex["b_role"])}</td><td>{_esc(ex["match_basis"])}</td></tr>')
        for ac_clue in p["address_phone_clues"]:
            ev_rows.append(f'<tr><td>{_esc(pair_lbl)}</td><td><span class="pill-warn">地址/片区重合</span></td><td>办公/注册地址</td><td>-</td><td>-</td><td>{_esc(ac_clue)}</td></tr>')
        for nh in p["nominee_shared_holders"]:
            ev_rows.append(f'<tr><td>{_esc(pair_lbl)}</td><td><span class="badge">公众托管(已隔离)</span></td><td>{_esc(nh["shareholder"])}</td><td class="num-col">{_esc(nh["a_ratio"])} (第{nh["a_level"]}层)</td><td class="num-col">{_esc(nh["b_ratio"])} (第{nh["b_level"]}层)</td><td>二级市场公共托管/公募席位，不计入围串标风险</td></tr>')
    ev_tbody = "".join(ev_rows) or '<tr class="empty-row"><td colspan="6" style="color:var(--muted);">全部参评主体间未检出任何关联交叉明细。</td></tr>'

    blocks.append(
        '<section class="card" id="sec-evidence">'
        + _sec_head("04", "关联交叉取证台账（严守原值比例）", "逐项披露直接持股、实质共同股东、共同对外投资、高管法代线索及已隔离公众托管席位", f"共 {len(ev_rows)} 条取证记录")
        + '<div class="filter-bar">'
        + '<input id="evFilter" type="search" placeholder="筛选主体、股东、共同投资企业或证据说明..." oninput="filterTableRows(\'evFilter\',\'evBody\',\'evTypeSel\',1)">'
        + '<select id="evTypeSel" onchange="filterTableRows(\'evFilter\',\'evBody\',\'evTypeSel\',1)"><option value="">全部线索类型</option><option value="同实际控制人">同实际控制人</option><option value="直接/多级持股">直接/多级持股</option><option value="实质共同股东">实质共同股东</option><option value="共同对外投资">共同对外投资</option><option value="董监高">董监高/法代线索</option><option value="地址">地址/片区重合</option><option value="公众托管">公众托管(已隔离)</option></select>'
        + f'<button class="btn-mini" onclick="exportScenarioCsv(\'evTbl\',\'关联交叉取证明细_{_esc(sname)}.csv\')">导出 CSV</button>'
        + f'<span class="cnt-pill" id="evBody_cnt">当前显示 {len(ev_rows)} 条</span></div>'
        + '<table id="evTbl"><thead><tr><th>主体对</th><th>线索类型</th><th>涉及对象 / 路径</th><th>主体A比例/角色(原值)</th><th>主体B比例/角色(原值)</th><th>证据说明与隔离标注</th></tr></thead>'
        + f'<tbody id="evBody">{ev_tbody}</tbody></table>'
        + f'<div class="note-banner"><strong>比例精度声明：</strong>{_esc(m.get("ratio_discipline_note"))}</div>'
        + '</section>'
    )

    # 05 Entity Profiles + Current vs Historical Dual-Track Risk
    prof_rows = "".join(
        f'<tr><td><strong>{_esc(p["name"])}</strong><div style="font-size:11px;color:var(--muted);">信用代码：{_esc(p["credit_code"])} ｜ 成立：{_esc(p["found_time"])}</div></td>'
        f'<td>{_esc(p["legal_rep"])}</td>'
        f'<td>{_esc(p["reg_capital"])}<div style="font-size:11px;color:var(--muted);">{_esc(p["oper_status"])}</div></td>'
        f'<td>{_esc(p.get("ac_display") or p["ac_name"])}<div style="font-size:11px;color:var(--muted);">ID: {_esc(p["ac_id"])}</div></td>'
        f'<td class="num-col">{p["invest_count"]} / {p["branch_count"]}</td>'
        f'<td class="num-col">{_bid_profile_coverage(p)}</td>'
        f'<td><span class="{"pill-risk" if (p["lit_ed"] or p["lit_limited"]) else ("pill-warn" if p["lit_current_count"] else "pill-ok")}">{_esc(p["lit_current_flags"])}</span></td>'
        f'<td style="color:var(--muted);font-size:12px;">{_esc(p["lit_historical_flags"])}</td></tr>'
        for p in profiles
    ) or '<tr class="empty-row"><td colspan="8" style="color:var(--muted);">暂无主体档案记录。</td></tr>'

    dual_html = _rts.render_risk_dual_track_html(payload.get("risk_dual_track") or {})
    blocks.append(
        '<section class="card" id="v2-risk-dual">'
        + _sec_head("05", "参评主体工商档案与近期及历史司法记录", "逐一核对法定代表人、实控人标识、投资与招采规模，严格区分近12月涉诉与历史旧案", "当前态 · 历史态分层")
        + '<table id="profTbl"><thead><tr><th>参评主体</th><th>法定代表人</th><th>注册资本 / 状态</th><th>实控人标识口径</th><th>对外投资 / 分支</th><th>公开标讯</th><th>当前存续 / 近12月风险</th><th>12个月前历史风险</th></tr></thead>'
        + f'<tbody>{prof_rows}</tbody></table>'
        + dual_html
        + '</section>'
    )

    # 06 Glossary
    gloss_items = "".join(
        f'<div class="bv-gloss-item"><div class="bv-gloss-term">{_esc(t)}</div><div class="bv-gloss-def">{_esc(d)}</div></div>'
        for t, d in _SCENARIO_GLOSSARY["conflict_check"]
    )
    blocks.append(
        '<section class="card" id="v2-glossary">'
        + _sec_head("06", "指标口径与专业术语注释", "列明关联认定依据、共同托管记录处理和司法记录时间范围", "术语注释")
        + f'<div class="bv-gloss-grid">{gloss_items}</div>'
        + '</section>'
    )

    nav_links = [
        ("#v2-exec", "主要发现"),
        ("#v2-caliber", "口径与边界"),
        ("#v2-issues", "数据清洗"),
        ("#sec-matrix", "冲突矩阵与拓扑"),
        ("#sec-evidence", "交叉取证明细"),
        ("#v2-risk-dual", "工商档案与司法记录"),
        ("#v2-glossary", "术语注释"),
    ]
    return _html_shell(
        title="多主体关联与利益冲突核查看板",
        subject_name=sname,
        hero_sub=f"生成时间：{gen_date} ｜ 数据模式：{'样例演练' if ds.get('dry_run') else '真实数据'} ｜ 参评主体：{'、'.join(m.get('entities') or [])}",
        hero_pill="围串标与利益冲突核查",
        nav_links=nav_links,
        body_html="\n".join(blocks),
        gen_date=gen_date,
    )


def render_portfolio_cockpit_html(payload: Mapping[str, Any]) -> str:
    core = payload.get("core_analysis") or {}
    ds = payload.get("data_source") or {}
    m = core.get("portfolio_audit") or {}
    ent = str(m.get("enterprise") or (payload.get("subject") or {}).get("enterprise") or "集团企业")
    rp = m.get("root_profile") or {}
    kpis = m.get("kpis") or {}
    charts = m.get("charts") or {}
    investees = list(m.get("investees") or [])
    inactives = list(m.get("inactive_investees") or [])
    listed = list(m.get("listed_affiliates") or [])
    sub_hubs = list(m.get("sub_hubs") or [])
    branches = list(m.get("branches") or [])
    provs = list(m.get("provinces") or [])
    bid_sum = m.get("bidding_summary") or {}
    gen_date = str(ds.get("generated_at") or "")[:10] or "-"

    # Executive strip (id="v2-exec")
    ec_html = "".join(
        f'<article class="exec-card tone-{_esc(c.get("tone", "navy"))}">'
        f'<div class="exec-head"><span class="exec-tag">{_esc(c.get("tag", "核查说明"))}</span>'
        f'<strong class="exec-title">{_esc(c.get("title", ""))}</strong></div>'
        f'<div class="exec-body">{highlight_conclusion_html(c.get("body", ""))}</div>'
        '</article>'
        for c in (m.get("executive_highlights") or [])[:4]
    )
    exec_strip = (
        '<section class="exec-strip" id="v2-exec">'
        '<div class="exec-strip-head">'
        '<span class="exec-strip-pill">集团对外投资版图与健康度主要发现</span>'
        f'<span class="exec-strip-meta">数据生成日期：{_esc(gen_date)} ｜ 全量融合对外投资 {kpis.get("total_investees", 0)} 家 · 分支 {kpis.get("branch_total", 0)} 家</span>'
        '</div>'
        f'<div class="exec-grid">{ec_html}</div>'
        '</section>'
    )

    blocks: List[str] = [exec_strip]

    # 01 Caliber
    blocks.append(
        '<section class="card" id="v2-caliber">'
        + _sec_head("01", "口径与边界", "明确全量融合投资口径、比例原值精度纪律与司法记录的时间范围", "数据范围 · 参考依据 · 注意事项")
        + _render_caliber_bento(m.get("caliber_formal") or {})
        + '</section>'
    )

    # 02 Data Issues & Hygiene
    blocks.append(
        '<section class="card" id="v2-issues">'
        + _sec_head("02", "数据问题发现以及处理方式", sanitize_scope_copy((m.get("data_hygiene") or {}).get("summary_text") or ""), "全量融合 · 壳体显性化")
        + _render_hygiene_block(m.get("data_hygiene") or {})
        + '</section>'
    )

    # 03 KPI Strip + 4 Charts
    kpi_html = (
        '<div class="kpi-grid">'
        f'<div class="kpi"><div class="label">对外投资全量 / 存续率</div><div class="val">{kpis.get("total_investees", 0)} 家 · 约 {kpis.get("active_rate_pct", 0):.2f}%</div><div class="hint">存续 {kpis.get("active_count", 0)} 家 ｜ 注销 {kpis.get("cancelled_count", 0)} 家 ｜ 吊销 {kpis.get("revoked_count", 0)} 家</div></div>'
        f'<div class="kpi"><div class="label">全资 / 绝对控股 / 参股</div><div class="val">{kpis.get("wholly_count", 0)} / {kpis.get("majority_count", 0)} / {kpis.get("minority_count", 0)} 家</div><div class="hint">控股(≥50%)合计 {kpis.get("controlled_count", 0)} 家，未披露比例 {kpis.get("undisclosed_ratio_count", 0)} 家</div></div>'
        f'<div class="kpi"><div class="label">上市与挂牌系企业</div><div class="val">{kpis.get("listed_count", 0)} 家</div><div class="hint">其中 A股/港股/美股 {kpis.get("a_hk_us_count", 0)} 家，含新三板/新四板</div></div>'
        f'<div class="kpi"><div class="label">全国布局省份 / 峰值年</div><div class="val">{kpis.get("province_count", 0)} 省 · {kpis.get("peak_year", "-")}年</div><div class="hint">峰值单年新设 {kpis.get("peak_year_count", 0)} 家，近5年新设 {kpis.get("recent_5y_count", 0)} 家</div></div>'
        '</div>'
    )
    charts_html = (
        '<div class="chart-grid" style="margin-top:14px;">'
        + _chart_card("对外投资经营状态健康分布", f"全量 {kpis.get('total_investees', 0)} 家主体存续 vs 注销/吊销结构", charts.get("status_donut") or {})
        + _chart_card("持股层级结构分布", "按直接持股比例分档（明细保留原值精度，不舍入）", charts.get("tier_bar") or {})
        + _chart_card("全国对外投资省份布局 TOP 12", "按规范省份统计企业集聚分布", charts.get("province_hbar") or {})
        + _chart_card("对外投资成立年份扩张波次", "按成立年份追踪集团历年对外投资节奏", charts.get("founding_line") or {})
        + '</div>'
    )
    blocks.append(
        '<section class="card" id="sec-overview">'
        + _sec_head("03", "投资版图健康度与四维可视化审计", f"母公司：{ent}（注册资本 {rp.get('reg_capital', '-')} ｜ 成立 {rp.get('found_time', '-')} ｜ 法代 {rp.get('legal_rep', '-')}）", "全量版图 · 四维图表")
        + kpi_html
        + charts_html
        + '</section>'
    )

    # 04 Non-Active / Revoked Audit + Listed Affiliates + Sub-Holding Hubs
    inact_tr = "".join(
        f'<tr><td><strong>{_esc(r["name"])}</strong></td>'
        f'<td><span class="{"pill-risk" if r["status_bucket"] == "吊销/撤销" else "pill-warn"}">{_esc(r["oper_status"])}</span></td>'
        f'<td class="num-col">{_esc(r["ratio_display"])}</td>'
        f'<td>{_esc(r["reg_capital"])}</td>'
        f'<td>{_esc(r["province"])}</td>'
        f'<td style="white-space:nowrap;">{_esc(r["found_time"])}</td>'
        f'<td>{_esc(r["legal_rep"])}</td></tr>'
        for r in inactives
    ) or '<tr class="empty-row"><td colspan="7" style="color:var(--muted);">全部对外投资主体均处于存续/营业状态，未检出注销或吊销主体。</td></tr>'

    listed_tr = "".join(
        f'<tr><td><strong>{_esc(r["name"])}</strong></td>'
        f'<td><span class="pill-ok">{_esc(r["stock_types"])}</span></td>'
        f'<td class="num-col">{_esc(r["ratio_display"])}</td>'
        f'<td>{_esc(r["financing_series"])}</td>'
        f'<td>{_esc(r["reg_capital"])}</td>'
        f'<td>{_esc(r["province"])}</td>'
        f'<td>{_esc(r["oper_status"])}</td></tr>'
        for r in listed
    ) or '<tr class="empty-row"><td colspan="7" style="color:var(--muted);">当前对外投资清单未披露上市或新三板/四板挂牌主体。</td></tr>'

    hub_tr = "".join(
        f'<tr><td>{idx}</td><td><strong>{_esc(r["name"])}</strong></td>'
        f'<td class="num-col">{_esc(r["ratio_display"])}</td>'
        f'<td class="num-col">{r["l2_child_count"]} 家</td>'
        f'<td class="num-col">{r["descendant_count"]} 家</td>'
        f'<td>{_esc(r["reg_capital"])}</td>'
        f'<td>{_esc(r["province"])}</td>'
        f'<td>{_esc(r["legal_rep"])}</td></tr>'
        for idx, r in enumerate(sub_hubs[:12], start=1)
    ) or '<tr class="empty-row"><td colspan="8" style="color:var(--muted);">当前穿透树未见多级下属二级控股平台。</td></tr>'

    blocks.append(
        '<section class="card" id="sec-audit">'
        + _sec_head("04", "非存续异常主体、上市系谱与二级控股枢纽", "显性剥离吊销/注销历史壳体，识别核心资本市场参股与集团下属持股平台", f"非存续 {len(inactives)} 家 · 上市系 {len(listed)} 家")
        + f'<div class="card-head-row"><div class="panel-title" style="margin:0;border:0;padding:0;"><span>非存续/吊销注销子公司核查清单（共 {len(inactives)} 家）</span></div>'
        + f'<button class="btn-mini" onclick="exportScenarioCsv(\'inactTbl\',\'非存续异常子公司_{_esc(ent)}.csv\')">导出 CSV</button></div>'
        + '<table id="inactTbl"><thead><tr><th>被投资企业</th><th>经营状态</th><th>持股比例(原值)</th><th>注册资本</th><th>省份</th><th>成立日期</th><th>法定代表人</th></tr></thead>'
        + f'<tbody>{inact_tr}</tbody></table>'
        + f'<div class="card-head-row" style="margin-top:18px;"><div class="panel-title" style="margin:0;border:0;padding:0;"><span>参控股上市及挂牌系企业清单（共 {len(listed)} 家）</span></div>'
        + f'<button class="btn-mini" onclick="exportScenarioCsv(\'listedTbl\',\'上市挂牌系企业_{_esc(ent)}.csv\')">导出 CSV</button></div>'
        + '<table id="listedTbl"><thead><tr><th>企业名称</th><th>挂牌板块</th><th>持股比例(原值)</th><th>融资阶段</th><th>注册资本</th><th>省份</th><th>经营状态</th></tr></thead>'
        + f'<tbody>{listed_tr}</tbody></table>'
        + f'<div class="card-head-row" style="margin-top:18px;"><div class="panel-title" style="margin:0;border:0;padding:0;"><span>核心二级控股枢纽平台排行（按四级树下属企业数）</span></div></div>'
        + '<table id="hubTbl"><thead><tr><th>#</th><th>一级平台企业</th><th>直接持股比例(原值)</th><th>直接下属(二级)</th><th>二至四级下属合计</th><th>注册资本</th><th>省份</th><th>法定代表人</th></tr></thead>'
        + f'<tbody>{hub_tr}</tbody></table>'
        + '</section>'
    )

    # 05 Full Portfolio Ledger (searchable, filterable, collapsible + CSV)
    inv_limit = 25
    inv_rows_parts: List[str] = []
    for idx, r in enumerate(investees):
        ec = ' class="row-extra"' if idx >= inv_limit else ""
        st_cls = "pill-ok" if r["status_bucket"] == "存续/营业" else ("pill-risk" if r["status_bucket"] == "吊销/撤销" else "pill-warn")
        inv_rows_parts.append(
            f'<tr{ec}><td>{idx + 1}</td>'
            f'<td><strong>{_esc(r["name"])}</strong>'
            + (f' <span class="badge">{_esc(r["stock_types"])}</span>' if r["is_listed"] else "")
            + f'<div style="font-size:11px;color:var(--muted);">法代：{_esc(r["legal_rep"])} ｜ 成立：{_esc(r["found_time"])}</div></td>'
            f'<td><span class="{st_cls}">{_esc(r["status_bucket"])}</span></td>'
            f'<td class="num-col">{_esc(r["ratio_display"])}</td>'
            f'<td>{_esc(r["holding_tier"])}</td>'
            f'<td>{_esc(r["reg_capital"])}</td>'
            f'<td>{_esc(r["province"])}</td>'
            f'<td class="num-col">{r["descendant_count"]}</td></tr>'
        )
    inv_tbody = "".join(inv_rows_parts) or '<tr class="empty-row"><td colspan="8" style="color:var(--muted);">暂无对外投资记录。</td></tr>'
    fold_btn = (
        f'<button class="btn-mini" data-open="0" data-total="{len(investees)}" data-limit="{inv_limit}" '
        f'onclick="toggleFoldRows(\'invBody\',this)">展开全部 {len(investees)} 条</button>'
        if len(investees) > inv_limit else ""
    )
    blocks.append(
        '<section class="card" id="sec-ledger">'
        + _sec_head("05", "对外投资企业台账（保留原值持股比例）", "支持按企业名称、省份、经营状态实时检索与导出；打印 PDF 时自动展开全部行", f"共 {len(investees)} 家")
        + '<div class="filter-bar">'
        + '<input id="invFilter" type="search" placeholder="筛选企业名、省份、法定代表人或板块..." oninput="filterTableRows(\'invFilter\',\'invBody\',\'invStatusSel\',2)">'
        + '<select id="invStatusSel" onchange="filterTableRows(\'invFilter\',\'invBody\',\'invStatusSel\',2)"><option value="">全部经营状态</option><option value="存续/营业">仅看存续/营业</option><option value="注销">仅看注销</option><option value="吊销/撤销">仅看吊销/撤销</option></select>'
        + f'{fold_btn}<button class="btn-mini" onclick="exportScenarioCsv(\'invTbl\',\'对外投资台账_{_esc(ent)}.csv\')">导出 CSV</button>'
        + f'<span class="cnt-pill" id="invBody_cnt">当前显示 {min(len(investees), inv_limit)} 条</span></div>'
        + '<table id="invTbl"><thead><tr><th>#</th><th>被投资企业</th><th>状态归类</th><th>持股比例(原值)</th><th>控股层级</th><th>注册资本</th><th>省份</th><th>下属企业数</th></tr></thead>'
        + f'<tbody id="invBody">{inv_tbody}</tbody></table>'
        + '</section>'
    )

    # 06 Branch Audit + Dual-Track Judicial Risk + Multi-Page Bidding
    br_tr = "".join(
        f'<tr><td><strong>{_esc(b["name"])}</strong></td>'
        f'<td><span class="{"pill-ok" if b["status_bucket"] == "存续/营业" else "pill-warn"}">{_esc(b["oper_status"])}</span></td>'
        f'<td style="white-space:nowrap;">{_esc(b["found_time"])}</td>'
        f'<td>{_esc(b["legal_rep"])}</td>'
        f'<td>{_esc(b["province"])}</td>'
        f'<td>{_esc(b["reg_authority"])}</td>'
        f'<td>{_esc(b["address"])}</td></tr>'
        for b in branches
    ) or '<tr class="empty-row"><td colspan="7" style="color:var(--muted);">工商未披露分支机构记录。</td></tr>'

    dual_html = _rts.render_risk_dual_track_html(payload.get("risk_dual_track") or {})
    bid_reported = bid_sum.get("total")
    bid_fetched = bid_sum.get("fetched", 0)
    bid_display_limit = (bid_sum.get("_pagination") or {}).get("source_window")
    bid_scope = (
        bidding_scope_text(bid_fetched, bid_display_limit) if bid_display_limit
        else f"主体公开招投标总量 {bid_reported:,} 条。" if bid_reported is not None
        else "主体公开招投标总量待核实。"
    )
    bid_banner = (
        f'<div class="note-banner"><strong>多页公开招投标态势：</strong>'
        f'{_esc(bid_scope)}本次翻页采集 {bid_fetched} 条 / {bid_sum.get("pages_fetched", 0)} 页，其中中标/候选 {bid_sum.get("win_count", 0)} 条、招标 {bid_sum.get("tender_count", 0)} 条；'
        f'代表外部甲方包括 {_esc(bid_sum.get("top_buyers_display", "-"))}。</div>'
    ) if bid_fetched or bid_reported or bid_display_limit else ""

    blocks.append(
        '<section class="card" id="v2-risk-dual">'
        + _sec_head("06", "分支机构状态审计与近期及历史司法记录", "区分分支机构直营与子公司独立法人布局，严格剥离历史旧案与当前存续风险", f"分支 {len(branches)} 家 · 司法记录")
        + f'<div class="note-banner" style="margin-top:0;margin-bottom:12px;"><strong>分支机构登记情况：</strong>{highlight_conclusion_html(m.get("branch_governance_note") or "")}</div>'
        + '<table id="brTbl"><thead><tr><th>分支机构名称</th><th>经营状态</th><th>成立日期</th><th>负责人</th><th>省份</th><th>登记机关</th><th>地址</th></tr></thead>'
        + f'<tbody>{br_tr}</tbody></table>'
        + dual_html
        + bid_banner
        + '</section>'
    )

    # 07 Glossary
    gloss_items = "".join(
        f'<div class="bv-gloss-item"><div class="bv-gloss-term">{_esc(t)}</div><div class="bv-gloss-def">{_esc(d)}</div></div>'
        for t, d in _SCENARIO_GLOSSARY["portfolio"]
    )
    blocks.append(
        '<section class="card" id="v2-glossary">'
        + _sec_head("07", "指标口径与专业术语注释", "统一解释全量融合、壳体剥离、比例原值精度与司法记录的时间范围", "术语注释")
        + f'<div class="bv-gloss-grid">{gloss_items}</div>'
        + '</section>'
    )

    nav_links = [
        ("#v2-exec", "主要发现"),
        ("#v2-caliber", "口径与边界"),
        ("#v2-issues", "数据清洗"),
        ("#sec-overview", "版图与图表"),
        ("#sec-audit", "异常与上市系"),
        ("#sec-ledger", "全量投资台账"),
        ("#v2-risk-dual", "分支与司法记录"),
        ("#v2-glossary", "术语注释"),
    ]
    return _html_shell(
        title="集团对外投资与分支审计看板",
        subject_name=ent,
        hero_sub=f"生成时间：{gen_date} ｜ 数据模式：{'样例演练' if ds.get('dry_run') else '真实数据'} ｜ 统一社会信用代码：{rp.get('credit_code', '-')} ｜ 法定代表人：{rp.get('legal_rep', '-')}",
        hero_pill="对外投资与分支健康审计",
        nav_links=nav_links,
        body_html="\n".join(blocks),
        gen_date=gen_date,
    )


# --------------------------------------------------------------------------- #
# 2. Multi-Sheet Excel Renderers (conflict_check & portfolio)
# --------------------------------------------------------------------------- #

_XL_NAVY = PatternFill("solid", fgColor="FF0B3768")
_XL_SUB = PatternFill("solid", fgColor="FFE8F1FA")
_XL_WHITE = PatternFill("solid", fgColor="FFFFFFFF")
_XL_ZEBRA = PatternFill("solid", fgColor="FFF8FBFF")
_XL_RED = PatternFill("solid", fgColor="FFFEE2E2")
_XL_AMBER = PatternFill("solid", fgColor="FFFEF3C7")
_XL_GREEN = PatternFill("solid", fgColor="FFDCFCE7")

_XL_HDR_FONT = Font(name="PingFang SC", size=10, bold=True, color="FFFFFFFF")
_XL_TITLE_FONT = Font(name="PingFang SC", size=13, bold=True, color="FF0B3768")
_XL_SEC_FONT = Font(name="PingFang SC", size=11, bold=True, color="FF0B3768")
_XL_BODY_FONT = Font(name="PingFang SC", size=10, color="FF1E293B")
_XL_BOLD_FONT = Font(name="PingFang SC", size=10, bold=True, color="FF0F172A")
_XL_MUTED_FONT = Font(name="PingFang SC", size=9, color="FF64748B")
_XL_THIN = Side(style="thin", color="FFCBD5E1")
_XL_BORDER = Border(left=_XL_THIN, right=_XL_THIN, top=_XL_THIN, bottom=_XL_THIN)


def _xl_vw(text: str) -> float:
    return sum(2.05 if unicodedata.east_asian_width(ch) in ("W", "F") else 1.0 for ch in text)


def _xl_lines(text: str, width: float) -> int:
    if not text:
        return 1
    usable = max(8.0, width - 2.5)
    return max(1, sum(max(1, math.ceil((_xl_vw(ln) * 1.08) / usable)) for ln in str(text).split("\n")))


def _xl_grid(
    ws,
    hrow: int,
    srow: int,
    erow: int,
    widths: Dict[int, float],
    *,
    wrap_cols: Optional[set[int]] = None,
    center_cols: Optional[set[int]] = None,
    status_col: Optional[int] = None,
) -> None:
    wrap_cols = wrap_cols or set()
    center_cols = center_cols or set()
    ws.row_dimensions[hrow].height = 28
    for c, w in widths.items():
        ws.column_dimensions[get_column_letter(c)].width = w
        hc = ws.cell(row=hrow, column=c)
        hc.fill = _XL_NAVY
        hc.font = _XL_HDR_FONT
        hc.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        hc.border = _XL_BORDER
    for r in range(srow, erow + 1):
        zebra = (r - srow) % 2 == 1
        max_ln = 1
        for c, w in widths.items():
            cell = ws.cell(row=r, column=c)
            val_s = "" if cell.value is None else str(cell.value)
            if c == status_col and any(k in val_s for k in ("发现直接关联", "红灯", "吊销", "撤销", "高风险")):
                cell.fill = _XL_RED
                cell.font = _XL_BOLD_FONT
            elif c == status_col and any(k in val_s for k in ("发现间接关联", "黄灯", "注销", "中度")):
                cell.fill = _XL_AMBER
                cell.font = _XL_BOLD_FONT
            elif c == status_col and any(k in val_s for k in ("未发现实质关联", "绿灯", "存续", "营业", "开业", "清洁")):
                cell.fill = _XL_GREEN
                cell.font = _XL_BODY_FONT
            else:
                cell.fill = _XL_ZEBRA if zebra else _XL_WHITE
                cell.font = _XL_BOLD_FONT if c == 1 else _XL_BODY_FONT
            horiz = "center" if c in center_cols else ("right" if isinstance(cell.value, (int, float)) else "left")
            cell.alignment = Alignment(horizontal=horiz, vertical="top" if c in wrap_cols else "center", wrap_text=(c in wrap_cols))
            cell.border = _XL_BORDER
            if c in wrap_cols and cell.value is not None:
                max_ln = max(max_ln, _xl_lines(val_s, w))
        ws.row_dimensions[r].height = max(22, min(140, max_ln * 15 + 8))


def _xl_append_caliber_sheet(
    wb: openpyxl.Workbook,
    *,
    subject_name: str,
    cf: Mapping[str, Any],
    hyg: Mapping[str, Any],
    glossary: Sequence[Tuple[str, str]],
) -> None:
    ws = wb.create_sheet("数据口径与专业术语")
    ws.views.sheetView[0].showGridLines = True
    ws["A1"] = f"{subject_name} — 数据范围与术语"
    ws["A1"].font = _XL_TITLE_FONT
    ws.merge_cells("A1:C1")

    ws["A3"] = "一、数据范围与参考依据"
    ws["A3"].font = _XL_SEC_FONT
    for c, h in enumerate(["口径项", "详细说明"], 1):
        ws.cell(row=4, column=c, value=h)
    cal_rows = [
        (
            "数据范围",
            _clean_text(cf.get("data_scope"))
            .replace("组两两核查对", "组两两对照")
            .replace("执行全维关联穿透，覆盖工商照面、实际控制人标识（entityId）、", "核对工商登记、实际控制人、")
            .replace("全量对外投资", "已披露的对外投资")
            .replace("主要人员（humanId）", "主要人员")
            .replace("融合四级穿透图谱", "四级股权穿透图谱显示")
            .replace("对应上游总计", "来源披露共")
            .replace("翻页采集", "已取得")
            .replace("开展全面审计", "开展核查"),
        ),
        ("参考依据", _clean_text(cf.get("reference_basis")).replace("官方实际控制人穿透接口", "公开的实际控制人资料")),
        (
            "需要注意的点",
            _clean_text(cf.get("attention_text"))
            .replace("严格比例精度纪律：", "持股比例：")
            .replace("接口原始字符串精度", "披露精度")
            .replace("绝不", "不")
            .replace("实际控制人标识与聚集项核验：", "实际控制人核对：")
            .replace("系统同时比对底层控制人标识（entityId）与穿透链路，确保直系控股关系不被漏检。", "同时查阅实际控制人资料和多级持股关系。")
            .replace("全量非存续壳体显性剥离：", "非存续企业：")
            .replace("对外投资常规列表默认按活跃度优先返回前 50 条，容易隐藏已注销与已吊销的历史企业；本次通过融合四级穿透全量清单完整还原全部注销/吊销主体", "常规对外投资列表优先显示活跃企业，限 50 条。本表另查四级股权记录，并单列已注销、已吊销企业")
            .replace("司法风险当前与历史严格切分：", "近期与历史司法记录：")
            .replace("系统按 12 个月窗口强制分层，防止十年前历史旧案掩盖当前真实信用状况。", "按近 12 个月与更早时期分别列示。"),
        ),
    ]
    r = 5
    for k, v in cal_rows:
        ws.cell(row=r, column=1, value=k)
        ws.cell(row=r, column=2, value=_safe_excel(v))
        r += 1
    _xl_grid(ws, 4, 5, r - 1, {1: 24, 2: 84}, wrap_cols={2})

    r += 1
    ws.cell(row=r, column=1, value="二、指标与术语").font = _XL_SEC_FONT
    r += 1
    for c, h in enumerate(["术语 / 指标", "说明"], 1):
        ws.cell(row=r, column=c, value=h)
    hr_g = r
    r += 1
    xl_glossary = {
        "对外投资归并": "按企业合并四级股权穿透图谱与工商投资明细，补充注销、吊销、上市及经营范围信息。",
        "存续率与非存续壳体": "按登记状态区分存续或营业、注销、吊销或撤销等类别。评估经营规模时单列非存续企业，吊销企业需核对清算及可能涉及的连带责任。",
        "二级控股平台枢纽": "按二至四级下属企业数量，列出数量较多的直接投资企业。",
    }
    for term, defn in glossary:
        ws.cell(row=r, column=1, value=term)
        description = xl_glossary.get(term, defn)
        if term == "近期及历史司法记录":
            description = (
                "参评企业的存续、近12个月新增涉诉和更早已结案件分别列示。"
                if "参评主体" in defn
                else "失信、限制高消费、被执行、裁判文书及开庭公告按存续或近12个月、历史已结分别列示。"
            )
        ws.cell(row=r, column=2, value=description.replace("接口原始精度", "原始披露精度"))
        r += 1
    _xl_grid(ws, hr_g, hr_g + 1, r - 1, {1: 26, 2: 84}, wrap_cols={2})
    ws.freeze_panes = "A5"


def build_conflict_workbook(payload: Mapping[str, Any], output_path: pathlib.Path) -> pathlib.Path:
    core = payload.get("core_analysis") or {}
    m = core.get("conflict_check") or {}
    profiles = list(m.get("profiles") or [])
    pairs = list(m.get("pairwise_checks") or [])
    sname = str(m.get("subject_name") or "多主体关联核查")

    wb = openpyxl.Workbook()

    # Sheet 1: 参评企业关联概况
    ws1 = wb.active
    ws1.title = "参评企业关联概况"
    ws1.views.sheetView[0].showGridLines = True
    ws1["A1"] = f"{sname} — 参评企业关联关系核查"
    ws1["A1"].font = _XL_TITLE_FONT
    ws1["A2"] = "持股及出资比例按披露原值列示。间接持股比例以原始披露为准。" if m.get("ratio_discipline_note") else ""
    ws1["A2"].font = _XL_MUTED_FONT
    ws1.merge_cells("A1:I1")
    ws1.merge_cells("A2:I2")

    for c, h in enumerate(["主体A", "主体B", "风险等级", "有关联的项目数", "同实控人", "直接持股", "实质共同股东", "共同投资", "依据与核查事项"], 1):
        ws1.cell(row=4, column=c, value=h)
    r = 5
    for p in pairs:
        vals = [
            _safe_excel(p["entity_a"]),
            _safe_excel(p["entity_b"]),
            _safe_excel(_conflict_grade(p)),
            f"{p['hit_dimensions']} / 6",
            "是" if p["same_ac"] else "否",
            len(p["direct_links"]),
            f"{len(p['subst_shared_holders'])}（托管{len(p['nominee_shared_holders'])}）",
            len(p["shared_investments"]),
            _safe_excel(f"{p['evidence_summary']}。建议核对：{p['compliance_action']}"),
        ]
        for c, v in enumerate(vals, 1):
            ws1.cell(row=r, column=c, value=v)
        r += 1
    _xl_grid(ws1, 4, 5, r - 1, {1: 28, 2: 28, 3: 15, 4: 11, 5: 10, 6: 10, 7: 16, 8: 10, 9: 52}, wrap_cols={1, 2, 9}, center_cols={3, 4, 5, 6, 7, 8}, status_col=3)
    ws1.freeze_panes = "A5"

    # Sheet 2: 参评企业登记与司法记录
    ws2 = wb.create_sheet("参评企业登记与司法记录")
    ws2.views.sheetView[0].showGridLines = True
    ws2["A1"] = f"{sname} — 参评主体工商基础档案与近期及历史司法记录"
    ws2["A1"].font = _XL_TITLE_FONT
    ws2.merge_cells("A1:I1")
    for c, h in enumerate(["参评主体", "信用代码", "法定代表人", "注册资本", "实控人标识口径", "对外投资/分支", "公开标讯", "当前存续/近12月司法动态", "12个月前历史司法记录"], 1):
        ws2.cell(row=3, column=c, value=h)
    r2 = 4
    for p in profiles:
        vals = [
            _safe_excel(p["name"]),
            _safe_excel(p["credit_code"]),
            _safe_excel(p["legal_rep"]),
            _safe_excel(p["reg_capital"]),
            _safe_excel(f"{p.get('ac_display') or p['ac_name']} (ID:{p['ac_id']})"),
            f"{p['invest_count']} / {p['branch_count']}",
            _bid_profile_coverage(p),
            _safe_excel(p["lit_current_flags"]),
            _safe_excel(p["lit_historical_flags"]),
        ]
        for c, v in enumerate(vals, 1):
            ws2.cell(row=r2, column=c, value=v)
        r2 += 1
    _xl_grid(ws2, 3, 4, r2 - 1, {1: 30, 2: 20, 3: 12, 4: 20, 5: 28, 6: 14, 7: 16, 8: 32, 9: 32}, wrap_cols={1, 5, 8, 9}, center_cols={3, 6, 7})
    ws2.freeze_panes = "B4"

    # Sheet 3: 持股关系与共同股东
    ws3 = wb.create_sheet("持股关系与共同股东")
    ws3.views.sheetView[0].showGridLines = True
    ws3["A1"] = f"{sname} — 直接及多级持股、四级以内共同股东"
    ws3["A1"].font = _XL_TITLE_FONT
    ws3.merge_cells("A1:G1")
    for c, h in enumerate(["主体对", "关联维度", "路径/股东名称", "主体A比例(原值)", "主体B比例(原值)", "性质归类", "核查说明"], 1):
        ws3.cell(row=3, column=c, value=h)
    r3 = 4
    for p in pairs:
        pl = f"{p['short_a']} ↔ {p['short_b']}"
        for d in p["direct_links"]:
            for c, v in enumerate([pl, "直接/多级持股", d["direction"], d["ratio_verbatim"], f"第{d['level']}层", "发现直接关联", d["relation"]], 1):
                ws3.cell(row=r3, column=c, value=_safe_excel(v))
            r3 += 1
        for sh in p["subst_shared_holders"]:
            for c, v in enumerate([pl, "共同股东", sh["shareholder"], f"{sh['a_ratio']} (第{sh['a_level']}层)", f"{sh['b_ratio']} (第{sh['b_level']}层)", "实质共同股东", "非公众托管实质共同股东"], 1):
                ws3.cell(row=r3, column=c, value=_safe_excel(v))
            r3 += 1
        for nh in p["nominee_shared_holders"]:
            for c, v in enumerate([pl, "共同股东", nh["shareholder"], f"{nh['a_ratio']} (第{nh['a_level']}层)", f"{nh['b_ratio']} (第{nh['b_level']}层)", "公众托管", "二级市场托管或公募席位，单列统计"], 1):
                ws3.cell(row=r3, column=c, value=_safe_excel(v))
            r3 += 1
    if r3 == 4:
        ws3.cell(row=4, column=2, value="未检出直接持股或共同股东记录")
        r3 = 5
    _xl_grid(ws3, 3, 4, r3 - 1, {1: 22, 2: 16, 3: 34, 4: 20, 5: 20, 6: 18, 7: 34}, wrap_cols={3, 7}, center_cols={2, 4, 5, 6}, status_col=6)
    ws3.freeze_panes = "A4"

    # Sheet 4: 共同投资、任职与地址
    ws4 = wb.create_sheet("共同投资、任职与地址")
    ws4.views.sheetView[0].showGridLines = True
    ws4["A1"] = f"{sname} — 共同对外投资、高管法代交叉与地址片区线索"
    ws4["A1"].font = _XL_TITLE_FONT
    ws4.merge_cells("A1:F1")
    for c, h in enumerate(["主体对", "线索维度", "涉及对象", "主体A信息", "主体B信息", "核查说明"], 1):
        ws4.cell(row=3, column=c, value=h)
    r4 = 4
    for p in pairs:
        pl = f"{p['short_a']} ↔ {p['short_b']}"
        for si in p["shared_investments"]:
            for c, v in enumerate([pl, "共同对外投资", f"{si['investee']}（{si['stock_types']}）", si["a_ratio"], si["b_ratio"], f"状态：{si['status']} ｜ 注册资本：{si['capital']}"], 1):
                ws4.cell(row=r4, column=c, value=_safe_excel(v))
            r4 += 1
        for ex in p["cross_executives"]:
            for c, v in enumerate([pl, "董监高/法代线索", ex["person"], ex["a_role"], ex["b_role"], ex["match_basis"]], 1):
                ws4.cell(row=r4, column=c, value=_safe_excel(v))
            r4 += 1
        for ac_clue in p["address_phone_clues"]:
            for c, v in enumerate([pl, "地址/片区重合", "注册/分支地址", "-", "-", ac_clue], 1):
                ws4.cell(row=r4, column=c, value=_safe_excel(v))
            r4 += 1
    if r4 == 4:
        ws4.cell(row=4, column=2, value="未检出共同对外投资、高管交叉或地址重合线索")
        r4 = 5
    _xl_grid(ws4, 3, 4, r4 - 1, {1: 22, 2: 18, 3: 32, 4: 24, 5: 24, 6: 40}, wrap_cols={3, 4, 5, 6}, center_cols={2})
    ws4.freeze_panes = "A4"

    # Sheet 5: 口径与术语
    _xl_append_caliber_sheet(
        wb,
        subject_name=sname,
        cf=m.get("caliber_formal") or {},
        hyg=m.get("data_hygiene") or {},
        glossary=_SCENARIO_GLOSSARY["conflict_check"],
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)
    return output_path


def build_portfolio_workbook(payload: Mapping[str, Any], output_path: pathlib.Path) -> pathlib.Path:
    core = payload.get("core_analysis") or {}
    m = core.get("portfolio_audit") or {}
    ent = str(m.get("enterprise") or "集团企业")
    rp = m.get("root_profile") or {}
    kpis = m.get("kpis") or {}
    investees = list(m.get("investees") or [])
    inactives = list(m.get("inactive_investees") or [])
    listed = list(m.get("listed_affiliates") or [])
    sub_hubs = list(m.get("sub_hubs") or [])
    branches = list(m.get("branches") or [])
    provs = list(m.get("provinces") or [])
    fyears = list(m.get("founding_years") or [])
    dual = payload.get("risk_dual_track") or {}

    wb = openpyxl.Workbook()

    # Sheet 1: 对外投资与司法记录
    ws1 = wb.active
    ws1.title = "对外投资与司法记录"
    ws1.views.sheetView[0].showGridLines = True
    ws1["A1"] = f"{ent} — 对外投资、分支机构及司法记录"
    ws1["A1"].font = _XL_TITLE_FONT
    ws1["A2"] = "持股及出资比例按披露原值列示。间接持股比例以原始披露为准。" if m.get("ratio_discipline_note") else ""
    ws1["A2"].font = _XL_MUTED_FONT
    ws1.merge_cells("A1:D1")
    ws1.merge_cells("A2:D2")

    for c, h in enumerate(["核查项目", "记录或统计结果", "口径与核查说明"], 1):
        ws1.cell(row=4, column=c, value=h)
    cur_risk_txt = "；".join(str(x.get("label") or "") for x in (dual.get("current_items") or [])[:4]) or "近12月/存续无新增"
    hist_risk_txt = "；".join(str(x.get("label") or "") for x in (dual.get("historical_items") or [])[:4]) or "无历史记录"
    ov_rows = [
        ("目标集团母公司", ent, f"信用代码：{rp.get('credit_code', '-')} ｜ 法代：{rp.get('legal_rep', '-')}"),
        ("注册资本 / 成立时间", f"{rp.get('reg_capital', '-')} / {rp.get('found_time', '-')}", f"经营状态：{rp.get('oper_status', '-')}"),
        ("对外投资家数及存续比例", f"{kpis.get('total_investees', 0)} 家（存续约 {kpis.get('active_rate_pct', 0):.2f}%）", f"存续 {kpis.get('active_count', 0)} 家、注销 {kpis.get('cancelled_count', 0)} 家、吊销 {kpis.get('revoked_count', 0)} 家"),
        ("控股层级分布", f"全资 {kpis.get('wholly_count', 0)} / 绝对控股 {kpis.get('majority_count', 0)} / 参股 {kpis.get('minority_count', 0)} 家", f"另有 {kpis.get('undisclosed_ratio_count', 0)} 家比例未披露；已披露比例按原值列示"),
        ("上市及挂牌系企业", f"{kpis.get('listed_count', 0)} 家（主板/港美股 {kpis.get('a_hk_us_count', 0)} 家）", "含 A股、港股、美股及新三板/新四板"),
        ("涉及省份及成立最集中年份", f"{kpis.get('province_count', 0)} 省 / {kpis.get('peak_year', '-')} 年（{kpis.get('peak_year_count', 0)} 家）", f"近5年新设/投资 {kpis.get('recent_5y_count', 0)} 家"),
        ("分支机构存续情况", f"存续 {kpis.get('branch_active', 0)} / 合计 {kpis.get('branch_total', 0)} 家", m.get("branch_governance_note", "-")),
        ("近期及历史司法记录摘要", str(dual.get("verdict") or "-"), f"切分点：{dual.get('cutoff_date', '-')}"),
        ("当前存续 / 近12月风险", cur_risk_txt, "优先核验"),
        ("12个月前历史风险", hist_risk_txt, "用于查阅较早记录"),
    ]
    r1 = 5
    for k, v, note in ov_rows:
        ws1.cell(row=r1, column=1, value=k)
        ws1.cell(row=r1, column=2, value=_safe_excel(v))
        ws1.cell(row=r1, column=3, value=_safe_excel(note))
        r1 += 1
    _xl_grid(ws1, 4, 5, r1 - 1, {1: 26, 2: 40, 3: 54}, wrap_cols={2, 3})
    ws1.freeze_panes = "A5"

    # Sheet 2: 对外投资台账
    ws2 = wb.create_sheet("对外投资台账")
    ws2.views.sheetView[0].showGridLines = True
    ws2["A1"] = f"{ent} — 被投资企业名录（{len(investees)} 家）"
    ws2["A1"].font = _XL_TITLE_FONT
    ws2.merge_cells("A1:J1")
    for c, h in enumerate(["序号", "被投资企业", "经营状态", "状态归类", "持股比例(原值)", "控股层级", "注册资本", "所属省份", "成立日期", "上市板块/下属数"], 1):
        ws2.cell(row=3, column=c, value=h)
    r2 = 4
    for idx, r in enumerate(investees, start=1):
        tag = f"{r['stock_types']} | 下属{r['descendant_count']}家" if r["is_listed"] else (f"下属{r['descendant_count']}家" if r["descendant_count"] else "-")
        vals = [idx, r["name"], r["oper_status"], r["status_bucket"], r["ratio_display"], r["holding_tier"], r["reg_capital"], r["province"], r["found_time"], tag]
        for c, v in enumerate(vals, 1):
            ws2.cell(row=r2, column=c, value=_safe_excel(v))
        r2 += 1
    _xl_grid(ws2, 3, 4, r2 - 1, {1: 7, 2: 34, 3: 18, 4: 13, 5: 18, 6: 20, 7: 20, 8: 11, 9: 13, 10: 22}, wrap_cols={2, 10}, center_cols={1, 4, 5, 8, 9}, status_col=4)
    ws2.freeze_panes = "C4"
    ws2.auto_filter.ref = f"A3:J{r2 - 1}"

    # Sheet 3: 非存续被投资企业
    ws3 = wb.create_sheet("非存续被投资企业")
    ws3.views.sheetView[0].showGridLines = True
    ws3["A1"] = f"{ent} — 非存续被投资企业（{len(inactives)} 家）"
    ws3["A1"].font = _XL_TITLE_FONT
    ws3.merge_cells("A1:G1")
    for c, h in enumerate(["被投资企业", "经营状态", "持股比例(原值)", "注册资本", "省份", "成立日期", "法定代表人"], 1):
        ws3.cell(row=3, column=c, value=h)
    r3 = 4
    for r in inactives:
        for c, v in enumerate([r["name"], r["oper_status"], r["ratio_display"], r["reg_capital"], r["province"], r["found_time"], r["legal_rep"]], 1):
            ws3.cell(row=r3, column=c, value=_safe_excel(v))
        r3 += 1
    if r3 == 4:
        ws3.cell(row=4, column=1, value="已核查的对外投资主体均为存续或营业状态")
        r3 = 5
    _xl_grid(ws3, 3, 4, r3 - 1, {1: 34, 2: 16, 3: 18, 4: 20, 5: 12, 6: 14, 7: 14}, wrap_cols={1}, center_cols={2, 3, 5, 6}, status_col=2)
    ws3.freeze_panes = "A4"

    # Sheet 4: 上市挂牌与多层控股
    ws4 = wb.create_sheet("上市挂牌与多层控股")
    ws4.views.sheetView[0].showGridLines = True
    ws4["A1"] = f"{ent} — 参控股上市或挂牌企业（{len(listed)} 家）及多层控股企业"
    ws4["A1"].font = _XL_TITLE_FONT
    ws4.merge_cells("A1:G1")
    for c, h in enumerate(["企业名称", "挂牌板块", "持股比例(原值)", "融资阶段", "注册资本", "省份", "经营状态"], 1):
        ws4.cell(row=3, column=c, value=h)
    r4 = 4
    for r in listed:
        for c, v in enumerate([r["name"], r["stock_types"], r["ratio_display"], r["financing_series"], r["reg_capital"], r["province"], r["oper_status"]], 1):
            ws4.cell(row=r4, column=c, value=_safe_excel(v))
        r4 += 1
    if r4 == 4:
        ws4.cell(row=4, column=1, value="暂无上市/挂牌系企业记录")
        r4 = 5
    _xl_grid(ws4, 3, 4, r4 - 1, {1: 34, 2: 16, 3: 18, 4: 14, 5: 20, 6: 12, 7: 18}, wrap_cols={1}, center_cols={2, 3, 4, 6}, status_col=7)

    r4 += 1
    ws4.cell(row=r4, column=1, value="直接投资企业（按二至四级下属企业数排序）").font = _XL_SEC_FONT
    r4 += 1
    for c, h in enumerate(["排名", "一级平台企业", "直接持股比例(原值)", "直接下属(二级)", "二至四级合计", "注册资本", "法定代表人"], 1):
        ws4.cell(row=r4, column=c, value=h)
    hr_h = r4
    r4 += 1
    for idx, r in enumerate(sub_hubs, start=1):
        for c, v in enumerate([idx, r["name"], r["ratio_display"], r["l2_child_count"], r["descendant_count"], r["reg_capital"], r["legal_rep"]], 1):
            ws4.cell(row=r4, column=c, value=_safe_excel(v))
        r4 += 1
    if r4 == hr_h + 1:
        ws4.cell(row=r4, column=2, value="未见有多级下属企业的直接投资企业")
        r4 += 1
    _xl_grid(ws4, hr_h, hr_h + 1, r4 - 1, {1: 8, 2: 34, 3: 18, 4: 15, 5: 15, 6: 20, 7: 14}, wrap_cols={2}, center_cols={1, 3, 4, 5})
    ws4.freeze_panes = "A4"

    # Sheet 5: 投资企业地区与成立年份
    ws5 = wb.create_sheet("投资企业地区与成立年份")
    ws5.views.sheetView[0].showGridLines = True
    ws5["A1"] = f"{ent} — 按省份及成立年份统计的被投资企业"
    ws5["A1"].font = _XL_TITLE_FONT
    ws5.merge_cells("A1:F1")
    for c, h in enumerate(["省份", "对外投资总数", "存续数", "非存续数", "控股(≥50%)数", "占总家数比(约%)"], 1):
        ws5.cell(row=3, column=c, value=h)
    r5 = 4
    for p in provs:
        for c, v in enumerate([p["province"], p["total"], p["active"], p["inactive"], p["controlled"], f"约 {p['share_pct']:.2f}%"], 1):
            ws5.cell(row=r5, column=c, value=v)
        r5 += 1
    _xl_grid(ws5, 3, 4, r5 - 1, {1: 16, 2: 15, 3: 12, 4: 12, 5: 15, 6: 18}, center_cols={1, 2, 3, 4, 5, 6})

    r5 += 1
    ws5.cell(row=r5, column=1, value="对外投资成立年份节奏波次").font = _XL_SEC_FONT
    r5 += 1
    for c, h in enumerate(["成立年份", "新设/投资企业数"], 1):
        ws5.cell(row=r5, column=c, value=h)
    hr_y = r5
    r5 += 1
    for fy in fyears:
        ws5.cell(row=r5, column=1, value=fy["year"])
        ws5.cell(row=r5, column=2, value=fy["count"])
        r5 += 1
    _xl_grid(ws5, hr_y, hr_y + 1, r5 - 1, {1: 16, 2: 18}, center_cols={1, 2})
    ws5.freeze_panes = "A4"

    # Sheet 6: 分支机构与口径术语
    ws6 = wb.create_sheet("分支机构名录")
    ws6.views.sheetView[0].showGridLines = True
    ws6["A1"] = f"{ent} — 分支机构名录（{len(branches)} 家）"
    ws6["A1"].font = _XL_TITLE_FONT
    ws6["A2"] = str(m.get("branch_governance_note") or "")
    ws6["A2"].font = _XL_MUTED_FONT
    ws6.merge_cells("A1:G1")
    ws6.merge_cells("A2:G2")
    for c, h in enumerate(["分支机构名称", "经营状态", "成立日期", "负责人", "省份", "登记机关", "地址"], 1):
        ws6.cell(row=4, column=c, value=h)
    r6 = 5
    for b in branches:
        for c, v in enumerate([b["name"], b["oper_status"], b["found_time"], b["legal_rep"], b["province"], b["reg_authority"], b["address"]], 1):
            ws6.cell(row=r6, column=c, value=_safe_excel(v))
        r6 += 1
    if r6 == 5:
        ws6.cell(row=5, column=1, value="工商未披露分支机构记录")
        r6 = 6
    _xl_grid(ws6, 4, 5, r6 - 1, {1: 32, 2: 14, 3: 14, 4: 14, 5: 12, 6: 26, 7: 40}, wrap_cols={1, 6, 7}, center_cols={2, 3, 5}, status_col=2)
    ws6.freeze_panes = "A5"

    # Sheet 7: 数据口径与专业术语
    _xl_append_caliber_sheet(
        wb,
        subject_name=ent,
        cf=m.get("caliber_formal") or {},
        hyg=m.get("data_hygiene") or {},
        glossary=_SCENARIO_GLOSSARY["portfolio"],
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)
    return output_path


# --------------------------------------------------------------------------- #
# 3. Editable Institutional Word (.docx) Renderer (conflict_check & portfolio)
# --------------------------------------------------------------------------- #

_D_NAVY = "0B3768"
_D_ACCENT = "0369A1"
_D_INK = "0F172A"
_D_MUTED = "64748B"
_D_RED = "B91C1C"
_D_WARN = "B45309"
_D_UP = "047857"
_D_TONES = {
    "navy": (_D_NAVY, "E8F1FA"),
    "accent": (_D_ACCENT, "E0F2FE"),
    "warn": (_D_WARN, "FEF3C7"),
    "risk": (_D_RED, "FEE2E2"),
    "ok": (_D_UP, "ECFDF5"),
}


def _d_set_font(run, *, size: float = 9.5, bold: bool = False, color: str = _D_INK) -> None:
    run.font.name = "PingFang SC"
    r_pr = run._r.get_or_add_rPr()
    r_fonts = r_pr.find(qn("w:rFonts"))
    if r_fonts is None:
        r_fonts = OxmlElement("w:rFonts")
        r_pr.insert(0, r_fonts)
    for attr in ("ascii", "hAnsi", "eastAsia"):
        r_fonts.set(qn(f"w:{attr}"), "PingFang SC")
    run.font.size = Pt(size)
    run.bold = bold
    run.font.color.rgb = RGBColor.from_string(color)


def _d_shd(cell, fill_hex: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    for old in tc_pr.findall(qn("w:shd")):
        tc_pr.remove(old)
    tc_pr.append(parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:color="auto" w:fill="{fill_hex}"/>'))


def _d_margins(cell, *, top: int = 75, bottom: int = 75, left: int = 100, right: int = 100) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    for old in tc_pr.findall(qn("w:tcMar")):
        tc_pr.remove(old)
    tc_mar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("left", left), ("bottom", bottom), ("right", right)):
        n = OxmlElement(f"w:{side}")
        n.set(qn("w:w"), str(val))
        n.set(qn("w:type"), "dxa")
        tc_mar.append(n)
    tc_pr.append(tc_mar)


def _d_tbl_borders(table, color: str = "CBD5E1") -> None:
    tbl_pr = table._tbl.tblPr
    for old in tbl_pr.findall(qn("w:tblBorders")):
        tbl_pr.remove(old)
    tbl_pr.append(parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        f'<w:top w:val="single" w:sz="6" w:space="0" w:color="{_D_NAVY}"/>'
        '<w:left w:val="none"/>'
        f'<w:bottom w:val="single" w:sz="6" w:space="0" w:color="{_D_NAVY}"/>'
        '<w:right w:val="none"/>'
        f'<w:insideH w:val="single" w:sz="4" w:space="0" w:color="{color}"/>'
        f'<w:insideV w:val="single" w:sz="4" w:space="0" w:color="{color}"/>'
        '</w:tblBorders>'
    ))


def _d_add_heading(doc: docx.Document, title: str, sub: str = "") -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(12)
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.keep_with_next = True
    _d_set_font(p.add_run(title), size=12.5, bold=True, color=_D_NAVY)
    if sub:
        p2 = doc.add_paragraph()
        p2.paragraph_format.space_before = Pt(0)
        p2.paragraph_format.space_after = Pt(5)
        p2.paragraph_format.keep_with_next = True
        _d_set_font(p2.add_run(_clean_text(sub)), size=8.5, color=_D_MUTED)


def _d_add_callout(doc: docx.Document, title: str, body: str, tone: str = "navy") -> None:
    bd, bg = _D_TONES.get(tone, _D_TONES["navy"])
    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    cell = tbl.cell(0, 0)
    cell.width = Cm(17.0)
    _d_shd(cell, bg)
    _d_margins(cell, top=90, bottom=90, left=140, right=120)
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_pr.append(parse_xml(
        f'<w:tcBorders {nsdecls("w")}>'
        f'<w:top w:val="single" w:sz="4" w:space="0" w:color="{bd}"/>'
        f'<w:left w:val="single" w:sz="20" w:space="0" w:color="{bd}"/>'
        f'<w:bottom w:val="single" w:sz="4" w:space="0" w:color="{bd}"/>'
        f'<w:right w:val="single" w:sz="4" w:space="0" w:color="{bd}"/>'
        '</w:tcBorders>'
    ))
    p = cell.paragraphs[0]
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(2)
    _d_set_font(p.add_run(_clean_text(title)), size=9.5, bold=True, color=bd)
    p2 = cell.add_paragraph()
    p2.paragraph_format.space_before = Pt(1)
    p2.paragraph_format.space_after = Pt(0)
    _d_set_font(p2.add_run(_clean_text(body)), size=9.0, color=_D_INK)
    sp = doc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(3)


def _d_add_table(doc: docx.Document, headers: Sequence[str], rows: Sequence[Sequence[Any]], col_widths_cm: Sequence[float]) -> None:
    tbl = doc.add_table(rows=1 + len(rows), cols=len(headers))
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    _d_tbl_borders(tbl)
    for c_idx, h in enumerate(headers):
        cell = tbl.cell(0, c_idx)
        cell.width = Cm(col_widths_cm[c_idx])
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        _d_shd(cell, _D_NAVY)
        _d_margins(cell, top=70, bottom=70, left=80, right=80)
        p = cell.paragraphs[0]
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        _d_set_font(p.add_run(_clean_text(h)), size=8.5, bold=True, color="FFFFFF")
    for r_idx, rdata in enumerate(rows, start=1):
        bg = "F8FBFF" if r_idx % 2 == 0 else "FFFFFF"
        for c_idx, val in enumerate(rdata):
            cell = tbl.cell(r_idx, c_idx)
            cell.width = Cm(col_widths_cm[c_idx])
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            _d_shd(cell, bg)
            _d_margins(cell, top=60, bottom=60, left=80, right=80)
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            _d_set_font(p.add_run(_clean_text(val)), size=8.2, bold=(c_idx == 0), color=_D_INK)
    sp = doc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(4)


def _extract_svgs_for_docx(cockpit_html: str) -> List[Tuple[str, str, str]]:
    """Extract (cid, title, svg_markup) from rendered scenario HTML for crisp 2x PNG rasterization."""
    out: List[Tuple[str, str, str]] = []
    # Optional custom topology SVG
    m_topo = re.search(r'(<svg\b[^>]*id="conflictTopoSvg"[^>]*>.*?</svg>)', cockpit_html, flags=re.S)
    if m_topo:
        out.append(("topo_svg", "参评主体两两关联拓扑与冲突分级视图", m_topo.group(1)))
    # ECharts pre-rendered static SVGs inside chart-card
    card_pat = re.compile(
        r'<div class="chart-card">.*?<div class="panel-title"><span>([^<]+)</span>.*?<div class="chart-static">(<svg\b.*?</svg>)</div>',
        flags=re.S,
    )
    for idx, m in enumerate(card_pat.finditer(cockpit_html), start=1):
        out.append((f"chart_{idx}", _html.unescape(m.group(1)).strip(), m.group(2)))
    return out


@bind_chart_sources
def _rasterize_svgs_png(svgs: Sequence[Tuple[str, str, str]]) -> Dict[str, bytes]:
    """Rasterize SVGs at 2x scale in one headless Chromium pass; returns {} on fallback."""
    if not svgs:
        return {}
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return {}
    blocks = "".join(
        f'<div id="{cid}" style="width:940px;background:#ffffff;padding:8px;display:inline-block;">{svg_str}</div>'
        for cid, _title, svg_str in svgs
    )
    page_html = f'<!doctype html><html><head><meta charset="utf-8"><style>body{{margin:0;background:#fff;font-family:"PingFang SC","Microsoft YaHei",sans-serif;}}</style></head><body>{blocks}</body></html>'
    pngs: Dict[str, bytes] = {}
    with tempfile.NamedTemporaryFile("w", suffix=".html", encoding="utf-8", delete=False) as tf:
        tf.write(page_html)
        tmp_path = pathlib.Path(tf.name)
    try:
        with sync_playwright() as p:
            browser = launch_chart_browser(p)
            page = browser.new_page(viewport={"width": 1100, "height": 900}, device_scale_factor=2)
            page.goto(f"file://{tmp_path.resolve()}", wait_until="load")
            page.wait_for_timeout(200)
            for cid, _t, _s in svgs:
                loc = page.locator(f"#{cid}")
                if loc.count() > 0:
                    pngs[cid] = loc.screenshot(type="png")
            browser.close()
    except Exception:
        return {}
    finally:
        tmp_path.unlink(missing_ok=True)
    return pngs


def _d_add_cover(doc: docx.Document, *, title: str, subtitle: str, badge: str, gen_date: str, kpi_pairs: Sequence[Tuple[str, str]]) -> None:
    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    c = tbl.cell(0, 0)
    c.width = Cm(17.0)
    _d_shd(c, _D_NAVY)
    _d_margins(c, top=260, bottom=240, left=220, right=220)
    p0 = c.paragraphs[0]
    p0.paragraph_format.space_after = Pt(8)
    _d_set_font(p0.add_run(badge), size=9.5, bold=True, color="93C5FD")
    p1 = c.add_paragraph()
    p1.paragraph_format.space_after = Pt(6)
    _d_set_font(p1.add_run(title), size=20.0, bold=True, color="FFFFFF")
    p2 = c.add_paragraph()
    p2.paragraph_format.space_after = Pt(10)
    _d_set_font(p2.add_run(subtitle), size=10.0, color="E2E8F0")
    p3 = c.add_paragraph()
    p3.paragraph_format.space_after = Pt(0)
    _d_set_font(p3.add_run(f"生成日期：{gen_date} ｜ 工商登记与多级股权穿透专项核验"), size=8.5, color="CBD5E1")

    sp = doc.add_paragraph()
    sp.paragraph_format.space_after = Pt(8)

    if kpi_pairs:
        cols = min(4, len(kpi_pairs))
        ktbl = doc.add_table(rows=2, cols=cols)
        ktbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        _d_tbl_borders(ktbl, color="DBE5F0")
        w_each = 17.0 / cols
        for idx, (lbl, val) in enumerate(kpi_pairs[:cols]):
            c_top = ktbl.cell(0, idx)
            c_bot = ktbl.cell(1, idx)
            c_top.width = Cm(w_each)
            c_bot.width = Cm(w_each)
            _d_shd(c_top, "E8F1FA")
            _d_shd(c_bot, "FFFFFF")
            _d_margins(c_top, top=60, bottom=50, left=80, right=80)
            _d_margins(c_bot, top=80, bottom=80, left=80, right=80)
            pt = c_top.paragraphs[0]
            pt.alignment = WD_ALIGN_PARAGRAPH.CENTER
            _d_set_font(pt.add_run(lbl), size=8.2, bold=True, color=_D_MUTED)
            pb = c_bot.paragraphs[0]
            pb.alignment = WD_ALIGN_PARAGRAPH.CENTER
            _d_set_font(pb.add_run(val), size=11.0, bold=True, color=_D_NAVY)


def build_scenario_docx(payload: Mapping[str, Any], output_path: pathlib.Path, *, cockpit_html: str) -> pathlib.Path:
    mode = resolve_scenario_mode(payload)
    core = payload.get("core_analysis") or {}
    ds = payload.get("data_source") or {}
    gen_date = str(ds.get("generated_at") or "")[:10] or "-"

    doc = docx.Document()
    sec0 = doc.sections[0]
    sec0.page_width = Cm(21.0)
    sec0.page_height = Cm(29.7)
    sec0.top_margin = Cm(1.8)
    sec0.bottom_margin = Cm(1.8)
    sec0.left_margin = Cm(2.0)
    sec0.right_margin = Cm(2.0)

    svgs = _extract_svgs_for_docx(cockpit_html)
    png_map = _rasterize_svgs_png(svgs)

    if mode == "conflict_check":
        m = core.get("conflict_check") or {}
        sname = str(m.get("subject_name") or "多主体关联核查")
        kpis = m.get("kpis") or {}
        profiles = list(m.get("profiles") or [])
        pairs = list(m.get("pairwise_checks") or [])
        _d_add_cover(
            doc,
            title=f"{sname} · 围串标与利益冲突核查专报",
            subtitle=f"参评主体：{'、'.join(m.get('entities') or [])}",
            badge="企业关联排查 · 专项合规核查报告",
            gen_date=gen_date,
            kpi_pairs=[
                ("参评主体/核查对", f"{kpis.get('entity_count', 0)}家 / {kpis.get('pair_count', 0)}组"),
                ("发现直接关联", f"{kpis.get('red_count', 0)} 组"),
                ("发现间接关联", f"{kpis.get('yellow_count', 0)} 组"),
                ("未发现实质关联", f"{kpis.get('green_count', 0)} 组"),
            ],
        )
        _d_add_heading(doc, "一、参评主体资本、实控与治理基线对照", "统一核验工商照面、实际控制人链路、股权版图与经营地址")
        base_rows: List[List[str]] = []
        for pr in profiles:
            ac_txt = _clean_text(pr.get("ac_display") or pr.get("ac_name"))
            ac_ratio = _clean_text(pr.get("ac_ratio"))
            ac_cell = f"{ac_txt}（{ac_ratio}）" if ac_ratio != "-" else ac_txt
            cap_cell = f"{_clean_text(pr.get('reg_capital'))}\n成立：{_clean_text(pr.get('found_time'))}"
            scale_cell = (
                f"股东 {pr.get('holder_count', 0)} / 对外投资 {pr.get('invest_count', 0)}\n"
                f"分支 {pr.get('branch_count', 0)} / 主要人员 {pr.get('exec_count', 0)}"
            )
            base_rows.append([
                _clean_text(pr.get("name")),
                _clean_text(pr.get("legal_rep")),
                cap_cell,
                ac_cell,
                scale_cell,
                _bid_profile_coverage(pr) if pr.get("bid_source_window") else (
                    f"{pr['bid_total']:,} 条" if pr.get("bid_total") is not None else "总量未披露"
                ),
            ])
        _d_add_table(
            doc,
            ["参评主体", "法代", "注册资本与成立", "实际控制人", "股权/投资/分支/高管", "招采规模"],
            base_rows or [["暂无参评主体基线", "-", "-", "-", "-", "-"]],
            [3.6, 1.5, 3.0, 3.2, 3.9, 1.8],
        )
        chain_rows: List[List[str]] = []
        for pr in profiles:
            paths = [str(x).strip() for x in (pr.get("ac_paths") or []) if str(x).strip()]
            chain_txt = "；".join(paths[:2]) if paths else _clean_text(pr.get("ac_display") or pr.get("ac_name"))
            chain_rows.append([
                _clean_text(pr.get("short_name") or pr.get("name")),
                _clean_text(pr.get("oper_status")),
                _clean_text(pr.get("credit_code")),
                _clean_text(chain_txt),
                _clean_text(pr.get("address")),
            ])
        _d_add_table(
            doc,
            ["主体简称", "状态", "统一社会信用代码", "实控穿透路径", "注册/办公地址"],
            chain_rows,
            [2.0, 1.4, 3.2, 5.4, 5.0],
        )

        _d_add_heading(doc, "二、两两冲突分级矩阵与可视化分析", "按直接关联、间接关联和未发现实质关联列示结果，并附支持记录")
        _d_add_table(doc, ["核查主体对", "风险等级", "命中维数", "核心关联证据", "合规处置建议"], [
            [f"{p['short_a']} ↔ {p['short_b']}", _conflict_grade(p), f"{p['hit_dimensions']}/6", _clean_text(p.get("evidence_summary")), _clean_text(p.get("compliance_action"))]
            for p in pairs
        ], [3.0, 2.2, 1.4, 5.4, 5.0])

        dim_matrix_rows: List[List[str]] = []
        for p in pairs:
            dim_matrix_rows.append([
                f"{p['short_a']} ↔ {p['short_b']}",
                "是（同实控）" if p.get("same_ac") else "否",
                f"{len(p.get('direct_links') or [])} 条",
                f"实质 {len(p.get('subst_shared_holders') or [])} / 托管 {len(p.get('nominee_shared_holders') or [])}",
                f"{len(p.get('cross_executives') or [])} 项",
                f"{len(p.get('shared_investments') or [])} 家",
                f"地址 {len(p.get('address_phone_clues') or [])} / 共客 {len(p.get('shared_buyers') or [])}",
            ])
        _d_add_table(
            doc,
            ["核查主体对", "实控一致", "直接持股", "共同股东(实质/托管)", "高管/法代交叉", "共同对外投资", "地址/共客线索"],
            dim_matrix_rows,
            [2.8, 1.8, 1.6, 3.2, 2.0, 2.0, 3.6],
        )

        for idx, (cid, ctitle, _svg) in enumerate(svgs, start=1):
            if png_map.get(cid):
                p_fig = doc.add_paragraph()
                p_fig.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p_fig.paragraph_format.space_before = Pt(4)
                p_fig.paragraph_format.space_after = Pt(2)
                p_fig.add_run().add_picture(io.BytesIO(png_map[cid]), width=Cm(15.6))
                p_cap = doc.add_paragraph()
                p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p_cap.paragraph_format.space_after = Pt(6)
                _d_set_font(p_cap.add_run(f"图 {idx}：{ctitle}"), size=8.5, color=_D_MUTED)

        _d_add_heading(doc, "三、关键关联证据链：股东、高管与对外投资足迹明细", "逐项列示直接持股、共同股东（含公众托管席位隔离）、高管交叉与共同投资")
        holder_rows: List[List[str]] = []
        seen_hr = set()
        for p in pairs:
            pair_lbl = f"{p['short_a']} ↔ {p['short_b']}"
            for dl in (p.get("direct_links") or []):
                row_h = [
                    pair_lbl,
                    "直接持股",
                    _clean_text(dl.get("direction")),
                    _clean_text(dl.get("ratio_verbatim")),
                    f"L{dl.get('level', 1)} · {_clean_text(dl.get('relation'))}",
                ]
                if tuple(row_h) not in seen_hr:
                    seen_hr.add(tuple(row_h))
                    holder_rows.append(row_h)
            for sh in (p.get("subst_shared_holders") or []):
                row_h = [
                    pair_lbl,
                    "实质共同股东",
                    _clean_text(sh.get("shareholder")),
                    f"{p['short_a']}:{_clean_text(sh.get('a_ratio'))} / {p['short_b']}:{_clean_text(sh.get('b_ratio'))}",
                    f"穿透层级 L{sh.get('a_level', '-')} / L{sh.get('b_level', '-')}",
                ]
                if tuple(row_h) not in seen_hr:
                    seen_hr.add(tuple(row_h))
                    holder_rows.append(row_h)
            for nm in (p.get("nominee_shared_holders") or []):
                row_h = [
                    pair_lbl,
                    "公众托管席位(隔离)",
                    _clean_text(nm.get("shareholder")),
                    f"{p['short_a']}:{_clean_text(nm.get('a_ratio'))} / {p['short_b']}:{_clean_text(nm.get('b_ratio'))}",
                    "二级市场公共托管席位，不作为一致行动依据",
                ]
                if tuple(row_h) not in seen_hr:
                    seen_hr.add(tuple(row_h))
                    holder_rows.append(row_h)
        _d_add_table(
            doc,
            ["核查主体对", "关联性质", "股东 / 持股链路", "持股比例(原值)", "层级与核验口径"],
            holder_rows or [["-", "常规通过", "参评主体间未检出直接持股或共同股东", "-", "-"]],
            [2.6, 2.6, 4.6, 3.6, 3.6],
        )

        footprint_rows: List[List[str]] = []
        seen_fp = set()
        for p in pairs:
            pair_lbl = f"{p['short_a']} ↔ {p['short_b']}"
            if p.get("same_ac") and p.get("same_ac_detail"):
                detail_clean = re.sub(r"entityId\s*=\s*([A-Za-z0-9_-]+)", r"底层控制标识 \1", str(p.get("same_ac_detail")))
                row_f = [pair_lbl, "同一实际控制人", "底层实控人一致", _clean_text(detail_clean)]
                if tuple(row_f) not in seen_fp:
                    seen_fp.add(tuple(row_f))
                    footprint_rows.append(row_f)
            for ce in (p.get("cross_executives") or []):
                row_f = [
                    pair_lbl,
                    _clean_text(ce.get("match_basis"), "高管/法代交叉"),
                    _clean_text(ce.get("person")),
                    f"{p['short_a']}：{_clean_text(ce.get('a_role'))}；{p['short_b']}：{_clean_text(ce.get('b_role'))}",
                ]
                if tuple(row_f) not in seen_fp:
                    seen_fp.add(tuple(row_f))
                    footprint_rows.append(row_f)
            for inv in (p.get("shared_investments") or []):
                st_tag = _clean_text(inv.get("stock_types"))
                inv_meta = f"状态：{_clean_text(inv.get('status'))}" + (f"；板块：{st_tag}" if st_tag != "-" else "")
                row_f = [pair_lbl, "共同对外投资", _clean_text(inv.get("investee")), inv_meta]
                if tuple(row_f) not in seen_fp:
                    seen_fp.add(tuple(row_f))
                    footprint_rows.append(row_f)
            for ac in (p.get("address_phone_clues") or []):
                row_f = [pair_lbl, "地址/区域临近线索", "同街道片区核验", _clean_text(ac)]
                if tuple(row_f) not in seen_fp:
                    seen_fp.add(tuple(row_f))
                    footprint_rows.append(row_f)
            for sb in (p.get("shared_buyers") or []):
                row_f = [pair_lbl, "共同招标甲方", _clean_text(sb.get("buyer") if isinstance(sb, Mapping) else sb), "近期招采重叠客户"]
                if tuple(row_f) not in seen_fp:
                    seen_fp.add(tuple(row_f))
                    footprint_rows.append(row_f)
        _d_add_table(
            doc,
            ["核查主体对", "线索维度", "涉及主体/人员", "核查证据详情"],
            footprint_rows or [["-", "常规通过", "未检出高管交叉、共同投资或地址重合线索", "-"]],
            [2.6, 2.8, 3.6, 8.0],
        )

        _d_add_heading(doc, "四、参评主体司法记录与履约核验", "严格区分近12月新增动态与12个月前历史陈案，分维度对照六类司法记录")
        _d_add_table(doc, ["参评主体", "司法风险核查结果", "近12月/存续风险", "12个月前历史风险", "失信/限高/被执行"], [
            [
                _clean_text(p.get("short_name") or p.get("name")),
                _clean_text(p.get("lit_verdict")),
                _clean_text(p.get("lit_current_flags")),
                _clean_text(p.get("lit_historical_flags")),
                f"{p.get('lit_ed', 0)} / {p.get('lit_limited', 0)} / {p.get('lit_enforcement', 0)}",
            ]
            for p in profiles
        ], [2.4, 3.6, 4.4, 4.4, 2.2])

        dim_cn_map = [
            ("dishonest", "失信被执行人"),
            ("limit_consume", "限制高消费"),
            ("enforcement", "被执行人"),
            ("judgment", "裁判文书"),
            ("court_notice", "法院公告"),
            ("hearing", "开庭公告"),
        ]
        risk_dim_rows: List[List[str]] = []
        for dk, dlbl in dim_cn_map:
            row_d = [dlbl]
            for pr in profiles:
                dims_d = (pr.get("dual_risk") or {}).get("dimensions") or {}
                dv = dims_d.get(dk) if isinstance(dims_d, Mapping) else None
                if isinstance(dv, Mapping):
                    row_d.append(f"近12月 {dv.get('current', 0)} / 历史 {dv.get('historical', 0)}")
                else:
                    row_d.append("-")
            risk_dim_rows.append(row_d)
        if profiles and risk_dim_rows:
            p_w = round(13.6 / max(1, len(profiles)), 2)
            _d_add_table(
                doc,
                ["司法风险维度"] + [f"{_clean_text(pr.get('short_name') or pr.get('name'))}" for pr in profiles],
                risk_dim_rows,
                [3.4] + [p_w] * len(profiles),
            )

        cf = m.get("caliber_formal") or {}
        _d_add_heading(doc, "附录一：口径与边界", "数据范围、参考依据与注意事项")
        _d_add_table(doc, ["口径项", "详细说明"], [
            ["数据范围", _clean_text(cf.get("data_scope"))],
            ["参考依据", _clean_text(cf.get("reference_basis"))],
            ["需要注意的点", _clean_text(cf.get("attention_text"))],
        ], [3.2, 13.8])

        _d_add_heading(doc, "附录二：指标口径与专业术语注释", "")
        _d_add_table(doc, ["术语 / 指标", "口径定义与解读说明"], [[t, d] for t, d in _SCENARIO_GLOSSARY["conflict_check"]], [4.0, 13.0])

    else:  # portfolio
        m = core.get("portfolio_audit") or {}
        ent = str(m.get("enterprise") or "集团企业")
        kpis = m.get("kpis") or {}
        inactives = list(m.get("inactive_investees") or [])
        listed = list(m.get("listed_affiliates") or [])
        branches = list(m.get("branches") or [])
        dual = payload.get("risk_dual_track") or {}
        _d_add_cover(
            doc,
            title=f"{ent} · 集团对外投资与分支健康度审计专报",
            subtitle=f"全量融合对外投资 {kpis.get('total_investees', 0)} 家 ｜ 覆盖 {kpis.get('province_count', 0)} 个省份 ｜ 分支机构 {kpis.get('branch_total', 0)} 家",
            badge="集团投资版图 · 专项健康度审计报告",
            gen_date=gen_date,
            kpi_pairs=[
                ("对外投资", f"{kpis.get('total_investees', 0)} 家"),
                ("存续率(约)", f"约 {kpis.get('active_rate_pct', 0):.2f}%"),
                ("上市/挂牌系", f"{kpis.get('listed_count', 0)} 家"),
                ("吊销/注销", f"{kpis.get('revoked_count', 0)} / {kpis.get('cancelled_count', 0)} 家"),
            ],
        )
        _d_add_heading(doc, "一、投资与分支机构核查摘要", "汇总对外投资、持股关系与司法记录")
        for c in (m.get("executive_highlights") or [])[:4]:
            _d_add_callout(doc, f"【{c.get('tag', '核查说明')}】{c.get('title', '')}", str(c.get("body", "")), tone=str(c.get("tone", "navy")))

        cf = m.get("caliber_formal") or {}
        _d_add_heading(doc, "二、口径与边界", "数据范围、参考依据与注意事项")
        _d_add_table(doc, ["口径项", "详细说明"], [
            ["数据范围", cf.get("data_scope", "-")],
            ["参考依据", cf.get("reference_basis", "-")],
            ["需要注意的点", cf.get("attention_text", "-")],
        ], [3.2, 13.8])

        _d_add_heading(doc, "三、投资版图四维结构可视化", "经营状态健康度、持股层级、省份布局与成立波次")
        for idx, (cid, ctitle, _svg) in enumerate(svgs, start=1):
            if png_map.get(cid):
                p_fig = doc.add_paragraph()
                p_fig.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p_fig.paragraph_format.space_before = Pt(4)
                p_fig.paragraph_format.space_after = Pt(2)
                p_fig.add_run().add_picture(io.BytesIO(png_map[cid]), width=Cm(15.6))
                p_cap = doc.add_paragraph()
                p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p_cap.paragraph_format.space_after = Pt(6)
                _d_set_font(p_cap.add_run(f"图 {idx}：{ctitle}"), size=8.5, color=_D_MUTED)

        _d_add_heading(doc, "四、非存续异常主体与上市系企业审计", "逐企保留原始持股比例精度，剔除注销/吊销历史壳体")
        _d_add_table(
            doc,
            ["非存续/吊销企业", "经营状态", "持股比例(原值)", "注册资本", "省份", "成立日期"],
            [[r["name"], r["oper_status"], r["ratio_display"], r["reg_capital"], r["province"], r["found_time"]] for r in inactives[:20]]
            or [["全部对外投资均处于存续/营业状态", "-", "-", "-", "-", "-"]],
            [5.2, 2.2, 2.4, 2.8, 1.8, 2.6],
        )
        _d_add_table(
            doc,
            ["上市/挂牌系企业", "挂牌板块", "持股比例(原值)", "融资阶段", "注册资本", "省份"],
            [[r["name"], r["stock_types"], r["ratio_display"], r["financing_series"], r["reg_capital"], r["province"]] for r in listed[:20]]
            or [["暂无上市/挂牌系企业记录", "-", "-", "-", "-", "-"]],
            [5.2, 2.2, 2.6, 2.0, 3.0, 2.0],
        )

        _d_add_heading(doc, "五、分支机构审计与近期及历史司法记录", m.get("branch_governance_note", ""))
        _d_add_table(
            doc,
            ["分支机构", "经营状态", "成立日期", "负责人", "省份", "登记机关"],
            [[b["name"], b["oper_status"], b["found_time"], b["legal_rep"], b["province"], b["reg_authority"]] for b in branches[:15]]
            or [["工商未披露分支机构记录", "-", "-", "-", "-", "-"]],
            [4.8, 1.8, 2.2, 2.0, 1.6, 4.6],
        )
        if dual:
            cur_t = "；".join(str(x.get("label") or "") for x in (dual.get("current_items") or [])[:5]) or "近12月/存续无新增"
            hist_t = "；".join(str(x.get("label") or "") for x in (dual.get("historical_items") or [])[:5]) or "无历史记录"
            _d_add_table(doc, ["司法风险轨道", "核查详情"], [
                ["核查结果", f"{dual.get('verdict', '-')}（切分点：{dual.get('cutoff_date', '-')}）"],
                ["当前存续 / 近12个月风险", cur_t],
                ["12个月前历史风险", hist_t],
            ], [4.2, 12.8])

        _d_add_heading(doc, "六、指标口径与专业术语注释", "")
        _d_add_table(doc, ["术语 / 指标", "口径定义与解读说明"], [[t, d] for t, d in _SCENARIO_GLOSSARY["portfolio"]], [4.0, 13.0])

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return output_path


# --------------------------------------------------------------------------- #
# 3B. Institutional Word Generator for Default `enterprise` Mode (V3 NEW)
# --------------------------------------------------------------------------- #

def _ent_short(val: Any, limit: int = 14) -> str:
    s = _clean_text(val, "-")
    if len(s) <= max(limit, 80):
        return s
    from docx_report_kit import _fit_complete_clauses

    return _fit_complete_clauses(s, max_chars=max(limit, 80), end_period=False)


def _render_echarts_svgs_in_memory(
    chart_defs: Sequence[Tuple[str, str, Mapping[str, Any]]],
) -> List[Tuple[str, str, str]]:
    """Render ECharts specs to static SVGs purely in-memory via skill-local Node SSR."""
    valid = [(cid, title, spec) for cid, title, spec in chart_defs if isinstance(spec, Mapping) and spec.get("type")]
    if not valid:
        return []
    vendor_path = pathlib.Path(__file__).resolve().parents[1] / "assets" / "vendor" / "echarts.min.js"
    cards_html = []
    for cid, title, spec in valid:
        spec_json = _html.escape(json.dumps(spec, ensure_ascii=False), quote=True)
        cards_html.append(
            f'<div class="chart-card" data-cid="{_esc(cid)}">'
            f'<div class="panel-title"><span>{_esc(title)}</span></div>'
            f'<div class="chart-canvas" data-chart="{_esc(spec["type"])}" data-spec="{spec_json}"></div>'
            f'</div>'
        )
    doc_stub = f'<!doctype html><html><head></head><body>{"".join(cards_html)}<script></script></body></html>'
    rendered = embed_static_charts(doc_stub, vendor_path)
    out: List[Tuple[str, str, str]] = []
    pat = re.compile(
        r'<div class="chart-card" data-cid="([^"]+)">.*?<div class="panel-title"><span>([^<]+)</span>.*?<div class="chart-static">(<svg\b.*?</svg>)</div>',
        flags=re.S,
    )
    for m in pat.finditer(rendered):
        out.append((_html.unescape(m.group(1)), _html.unescape(m.group(2)).strip(), m.group(3)))
    return out


def _render_enterprise_topology_svg(pen: Mapping[str, Any]) -> str:
    """Render crisp light-theme institutional bidirectional equity penetration topology SVG for Word."""
    root = pen.get("root") or {}
    root_name = _clean_text(root.get("name"), "目标企业")
    ac = pen.get("actual_controller") or {}
    ac_name = _clean_text(ac.get("name"), "未披露")
    ac_pct = _clean_text(ac.get("total_percent"), "-")
    counts = pen.get("summary_counts") or {}
    up_paths = list(pen.get("upward_paths") or [])
    dn_paths = list(pen.get("downward_paths") or [])

    # Top 5 L1 shareholders sorted by numeric ratio desc (preserving verbatim display ratio)
    up_l1_raw = [x for x in up_paths if int(x.get("level") or 0) == 1]
    up_l1_raw.sort(key=lambda x: float(source_ratio_percent(x.get("direct_ratio_display")) or -1.0), reverse=True)
    l1_nodes = up_l1_raw[:5]

    # Pick up to 4 L2 nodes whose parent is among l1_nodes (preferring the actual controller & top L1 parents)
    l1_names = [str(n.get("entity") or "") for n in l1_nodes]
    up_l2_raw = [x for x in up_paths if int(x.get("level") or 0) == 2]
    l2_selected: List[Tuple[Dict[str, Any], int]] = []
    seen_l2: set = set()
    for x in up_l2_raw:
        p_str = str(x.get("path") or "")
        parent_idx = -1
        for idx, nm in enumerate(l1_names):
            if nm and f"→ {nm}" in p_str:
                parent_idx = idx
                break
        if parent_idx >= 0:
            key = (str(x.get("entity") or ""), parent_idx)
            if key not in seen_l2:
                seen_l2.add(key)
                l2_selected.append((x, parent_idx))
    # Prioritize actual controller first, then parent_idx asc, then ratio desc
    l2_selected.sort(
        key=lambda item: (
            0 if (ac_name != "未披露" and ac_name in str(item[0].get("entity") or "")) else 1,
            item[1],
            -float(source_ratio_percent(item[0].get("direct_ratio_display")) or -1.0),
        )
    )
    l2_selected = l2_selected[:4]

    # Pick up to 5 representative L1 downward subsidiaries (prefer active + highest ratio)
    dn_l1_raw = [x for x in dn_paths if int(x.get("level") or 0) == 1]
    dn_l1_raw.sort(
        key=lambda x: (
            0 if not any(k in str(x.get("status") or "") for k in ("注销", "吊销", "撤销")) else 1,
            -float(source_ratio_percent(x.get("direct_ratio_display")) or -1.0),
        )
    )
    dn_nodes = dn_l1_raw[:5]

    w, h = 920, 490
    has_l2 = bool(l2_selected)
    y_l2 = 86
    y_l1 = 194 if has_l2 else 148
    y_root = 304 if has_l2 else 268
    y_dn = 414 if has_l2 else 390

    def _row_xs(n: int, box_w: float, margin: float = 34.0) -> List[float]:
        if n <= 0:
            return []
        if n == 1:
            return [w / 2.0]
        span = w - 2 * margin - box_w
        step = span / (n - 1)
        return [margin + box_w / 2.0 + i * step for i in range(n)]

    l1_bw, l1_bh = 160.0, 50.0
    l2_bw, l2_bh = 186.0, 46.0
    dn_bw, dn_bh = 160.0, 50.0
    rt_bw, rt_bh = 370.0, 58.0

    l1_xs = _row_xs(len(l1_nodes), l1_bw, 26.0)
    l2_xs = _row_xs(len(l2_selected), l2_bw, 42.0)
    dn_xs = _row_xs(len(dn_nodes), dn_bw, 26.0)

    parts: List[str] = [
        f'<svg id="entTopoSvg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" xmlns="http://www.w3.org/2000/svg">',
        '<defs>'
        '<marker id="etArrUp" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">'
        '<path d="M 0 1 L 10 5 L 0 9 z" fill="#0284c7"/></marker>'
        '<marker id="etArrDn" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">'
        '<path d="M 0 1 L 10 5 L 0 9 z" fill="#059669"/></marker>'
        '<marker id="etArrAc" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">'
        '<path d="M 0 1 L 10 5 L 0 9 z" fill="#d97706"/></marker>'
        '</defs>',
        f'<rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="#f8fbff" stroke="#cbd5e1" stroke-width="1.2"/>',
        # Header band
        f'<rect x="0" y="0" width="{w}" height="38" rx="10" fill="#0b3768"/>',
        f'<rect x="0" y="26" width="{w}" height="12" fill="#0b3768"/>',
        '<text x="18" y="24" fill="#ffffff" font-size="13" font-weight="700">双向核心股权穿透拓扑图（严格保留原始持股比例精度）</text>',
        '<circle cx="578" cy="19" r="5" fill="#f59e0b"/><text x="588" y="23" fill="#e2e8f0" font-size="10.5">实控人/上层</text>',
        '<circle cx="672" cy="19" r="5" fill="#38bdf8"/><text x="682" y="23" fill="#e2e8f0" font-size="10.5">直接股东</text>',
        '<circle cx="752" cy="19" r="5" fill="#10b981"/><text x="762" y="23" fill="#e2e8f0" font-size="10.5">核心对外投资</text>',
    ]

    # Edges: L2 -> L1
    for i, (node, p_idx) in enumerate(l2_selected):
        x1, y1 = l2_xs[i], y_l2 + l2_bh / 2.0
        x2, y2 = l1_xs[p_idx], y_l1 - l1_bh / 2.0 - 2
        mid_y = (y1 + y2) / 2.0
        is_ac = ac_name != "未披露" and ac_name in str(node.get("entity") or "")
        stroke = "#d97706" if is_ac else "#0284c7"
        marker = "url(#etArrAc)" if is_ac else "url(#etArrUp)"
        ratio = _clean_text(node.get("direct_ratio_display"), "-")
        lx, ly = (x1 + x2) / 2.0, mid_y
        pw = max(56, min(116, len(ratio) * 6.5 + 14))
        parts.append(
            f'<path d="M {x1:.1f} {y1:.1f} C {x1:.1f} {mid_y:.1f}, {x2:.1f} {mid_y:.1f}, {x2:.1f} {y2:.1f}" '
            f'fill="none" stroke="{stroke}" stroke-width="{2.0 if is_ac else 1.5}" marker-end="{marker}"/>'
            f'<rect x="{lx - pw/2:.1f}" y="{ly - 9:.1f}" width="{pw:.1f}" height="18" rx="9" fill="#ffffff" stroke="{stroke}" stroke-width="1"/>'
            f'<text x="{lx:.1f}" y="{ly + 3.5:.1f}" text-anchor="middle" fill="{stroke}" font-size="9.5" font-weight="700">{_esc(ratio)}</text>'
        )

    # Edges: L1 -> Root
    for i, node in enumerate(l1_nodes):
        x1, y1 = l1_xs[i], y_l1 + l1_bh / 2.0
        x2 = w / 2.0 + (i - (len(l1_nodes) - 1) / 2.0) * 52.0
        y2 = y_root - rt_bh / 2.0 - 2
        mid_y = (y1 + y2) / 2.0
        ratio = _clean_text(node.get("direct_ratio_display"), "-")
        lx, ly = (x1 + x2) / 2.0, mid_y
        pw = max(50, min(104, len(ratio) * 6.6 + 14))
        parts.append(
            f'<path d="M {x1:.1f} {y1:.1f} C {x1:.1f} {mid_y:.1f}, {x2:.1f} {mid_y:.1f}, {x2:.1f} {y2:.1f}" '
            f'fill="none" stroke="#0284c7" stroke-width="1.7" marker-end="url(#etArrUp)"/>'
            f'<rect x="{lx - pw/2:.1f}" y="{ly - 9:.1f}" width="{pw:.1f}" height="18" rx="9" fill="#ffffff" stroke="#0284c7" stroke-width="1"/>'
            f'<text x="{lx:.1f}" y="{ly + 3.5:.1f}" text-anchor="middle" fill="#0369a1" font-size="9.5" font-weight="700">{_esc(ratio)}</text>'
        )

    # Edges: Root -> Downward L1
    for i, node in enumerate(dn_nodes):
        x1 = w / 2.0 + (i - (len(dn_nodes) - 1) / 2.0) * 52.0
        y1 = y_root + rt_bh / 2.0
        x2, y2 = dn_xs[i], y_dn - dn_bh / 2.0 - 2
        mid_y = (y1 + y2) / 2.0
        ratio = _clean_text(node.get("direct_ratio_display"), "-")
        lx, ly = (x1 + x2) / 2.0, mid_y
        pw = max(48, min(96, len(ratio) * 6.6 + 14))
        parts.append(
            f'<path d="M {x1:.1f} {y1:.1f} C {x1:.1f} {mid_y:.1f}, {x2:.1f} {mid_y:.1f}, {x2:.1f} {y2:.1f}" '
            f'fill="none" stroke="#059669" stroke-width="1.6" marker-end="url(#etArrDn)"/>'
            f'<rect x="{lx - pw/2:.1f}" y="{ly - 9:.1f}" width="{pw:.1f}" height="18" rx="9" fill="#ffffff" stroke="#059669" stroke-width="1"/>'
            f'<text x="{lx:.1f}" y="{ly + 3.5:.1f}" text-anchor="middle" fill="#047857" font-size="9.5" font-weight="700">{_esc(ratio)}</text>'
        )

    # Draw L2 Nodes
    for i, (node, _p_idx) in enumerate(l2_selected):
        cx, cy = l2_xs[i], y_l2
        nm = _ent_short(node.get("entity"), 13)
        et = _ent_short(node.get("entity_type"), 10)
        is_ac = ac_name != "未披露" and ac_name in str(node.get("entity") or "")
        fill = "#fffbeb" if is_ac else "#ffffff"
        stroke = "#d97706" if is_ac else "#64748b"
        tag = "实际控制人 · 第2层" if is_ac else f"第2层 · {et}"
        parts.append(
            f'<rect x="{cx - l2_bw/2:.1f}" y="{cy - l2_bh/2:.1f}" width="{l2_bw}" height="{l2_bh}" rx="7" fill="{fill}" stroke="{stroke}" stroke-width="{2.0 if is_ac else 1.2}"/>'
            f'<text x="{cx:.1f}" y="{cy - 4:.1f}" text-anchor="middle" fill="#0f172a" font-size="11" font-weight="700">{_esc(nm)}</text>'
            f'<text x="{cx:.1f}" y="{cy + 13:.1f}" text-anchor="middle" fill="{stroke}" font-size="9.2" font-weight="600">{_esc(tag)}</text>'
        )

    # Draw L1 Nodes
    _inst_kws = ("公司", "合伙", "集团", "银行", "基金", "ETF", "HKSCC", "LIMITED", "中央结算", "投资", "信托", "保险")
    for i, node in enumerate(l1_nodes):
        cx, cy = l1_xs[i], y_l1
        raw_nm = _clean_text(node.get("entity"), "-")
        nm = _ent_short(raw_nm, 11)
        et = _clean_text(node.get("entity_type"), "股东")
        is_inst = any(k in raw_nm.upper() for k in _inst_kws) or ("企业" in et or "机构" in et)
        is_person = ("自然人" in et) and not is_inst
        fill = "#fff7ed" if is_person else "#f0f9ff"
        stroke = "#ea580c" if is_person else "#0284c7"
        is_nominee = any(k in raw_nm.upper() for k in ("HKSCC", "中央结算", "ETF"))
        sub = "自然人股东 · 第1层" if is_person else ("证券托管/公募 · 第1层" if is_nominee else "机构/企业股东 · 第1层")
        parts.append(
            f'<rect x="{cx - l1_bw/2:.1f}" y="{cy - l1_bh/2:.1f}" width="{l1_bw}" height="{l1_bh}" rx="7" fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>'
            f'<text x="{cx:.1f}" y="{cy - 4:.1f}" text-anchor="middle" fill="#0f172a" font-size="10.8" font-weight="700">{_esc(nm)}</text>'
            f'<text x="{cx:.1f}" y="{cy + 14:.1f}" text-anchor="middle" fill="#475569" font-size="9.2">{_esc(sub)}</text>'
        )

    # Draw Root Box
    ac_line = f"实际控制人：{ac_name}" + (f"（{ac_pct}）" if ac_pct not in ("-", "") else "")
    root_sub = f"注册资本：{_clean_text(root.get('reg_capital'), '-')} ｜ {ac_line}"
    parts.append(
        f'<rect x="{w/2 - rt_bw/2:.1f}" y="{y_root - rt_bh/2:.1f}" width="{rt_bw}" height="{rt_bh}" rx="9" fill="#0b3768" stroke="#38bdf8" stroke-width="2.2"/>'
        f'<text x="{w/2:.1f}" y="{y_root - 5:.1f}" text-anchor="middle" fill="#ffffff" font-size="13.5" font-weight="700">{_esc(_ent_short(root_name, 22))}</text>'
        f'<text x="{w/2:.1f}" y="{y_root + 15:.1f}" text-anchor="middle" fill="#bae6fd" font-size="10">{_esc(_ent_short(root_sub, 42))}</text>'
    )

    # Draw Downward L1 Nodes
    for i, node in enumerate(dn_nodes):
        cx, cy = dn_xs[i], y_dn
        nm = _ent_short(node.get("entity"), 11)
        st = _ent_short(node.get("status"), 10)
        is_closed = any(k in st for k in ("注销", "吊销", "撤销"))
        fill = "#fef2f2" if is_closed else "#ecfdf5"
        stroke = "#dc2626" if is_closed else "#059669"
        parts.append(
            f'<rect x="{cx - dn_bw/2:.1f}" y="{cy - dn_bh/2:.1f}" width="{dn_bw}" height="{dn_bh}" rx="7" fill="{fill}" stroke="{stroke}" stroke-width="1.4"/>'
            f'<text x="{cx:.1f}" y="{cy - 4:.1f}" text-anchor="middle" fill="#0f172a" font-size="10.5" font-weight="700">{_esc(nm)}</text>'
            f'<text x="{cx:.1f}" y="{cy + 14:.1f}" text-anchor="middle" fill="#475569" font-size="9.0">{_esc(st)}</text>'
        )

    # Footer digest bar
    foot = (
        f"穿透总览：向上穿透 {counts.get('upward_nodes', len(up_paths))} 个股东节点（最深第 {counts.get('max_up_depth', 0)} 层）"
        f" ｜ 向下穿透 {counts.get('downward_nodes', len(dn_paths))} 个被投节点（最深第 {counts.get('max_down_depth', 0)} 层）；全量清单见配套 Excel 台账。"
    )
    parts.append(
        f'<rect x="16" y="{h - 32}" width="{w - 32}" height="24" rx="5" fill="#e8f1fa"/>'
        f'<text x="{w/2:.1f}" y="{h - 16}" text-anchor="middle" fill="#1e3a5f" font-size="10" font-weight="600">{_esc(foot)}</text>'
        '</svg>'
    )
    reading = (
        f"图中列示 {len(l1_nodes)} 个直接股东、{len(l2_selected)} 个二层股东节点及 {len(dn_nodes)} 个直接被投节点。"
        f"详表共收录向上 {counts.get('upward_nodes', len(up_paths))} 个节点、"
        f"向下 {counts.get('downward_nodes', len(dn_paths))} 个节点。"
    )
    if ac_name != "未披露":
        reading += f"披露的实际控制人为{ac_name}" + (f"（{ac_pct}）" if ac_pct not in ("-", "") else "") + "。"
    return describe_reading("\n".join(parts), reading)


def _render_partner_relation_svg(p_check: Mapping[str, Any]) -> str:
    """Render clean 5-dimension bilateral cross-link verification SVG for Word."""
    ent_a = _ent_short(p_check.get("entity_a"), 18)
    ent_b = _ent_short(p_check.get("entity_b"), 18)
    ps = p_check.get("summary") or {}
    ac_cmp = p_check.get("actual_controller_compare") or {}
    _agg_tokens = {"-", "—", "无", "无实际控制人", "暂无", "股股东", "A股股东", "H股股东", "社会公众股", "社会公众股东", "流通股股东", "其他股东", "公众股东"}

    def _ac_disp(raw_nm: Any) -> str:
        s = _clean_text(raw_nm, "-")
        return "未披露单一实控人" if s in _agg_tokens else _ent_short(s, 10)

    ac_a_lbl = _ac_disp(ac_cmp.get("a_name"))
    ac_b_lbl = _ac_disp(ac_cmp.get("b_name"))

    dims = [
        (
            "1. 实际控制人对照",
            "同一实控人（高风险）" if ps.get("same_actual_controller") else "未见同一实控人",
            f"A：{ac_a_lbl} ｜ B：{ac_b_lbl}",
            "#dc2626" if ps.get("same_actual_controller") else "#059669",
            "#fee2e2" if ps.get("same_actual_controller") else "#ecfdf5",
        ),
        (
            "2. 直接相互持股",
            f"{ps.get('direct_shareholding_count', 0)} 条直持关系",
            "存在直接持股纽带" if ps.get("direct_shareholding_count") else "双方无直接持股",
            "#dc2626" if ps.get("direct_shareholding_count") else "#059669",
            "#fee2e2" if ps.get("direct_shareholding_count") else "#ecfdf5",
        ),
        (
            "3. 共同股东穿透",
            f"总计 {ps.get('shared_shareholder_count', 0)} 名（实质 {ps.get('shared_substantial_shareholder_count', 0)} 名）",
            "已自动隔离港股通/中央结算等公众托管席位",
            "#d97706" if ps.get("shared_substantial_shareholder_count") else "#0284c7",
            "#fef3c7" if ps.get("shared_substantial_shareholder_count") else "#e0f2fe",
        ),
        (
            "4. 共同对外投资",
            f"{ps.get('common_investment_count', 0)} 家共同被投企业",
            "存在合资/共同参股标的" if ps.get("common_investment_count") else "未检出共同对外投资标的",
            "#d97706" if ps.get("common_investment_count") else "#059669",
            "#fef3c7" if ps.get("common_investment_count") else "#ecfdf5",
        ),
        (
            "5. 董监高同名交叉",
            f"{ps.get('cross_executive_count', 0)} 名人员交叉",
            "须人工核验身份同一性" if ps.get("cross_executive_count") else "未检出董监高同名交叉",
            "#d97706" if ps.get("cross_executive_count") else "#059669",
            "#fef3c7" if ps.get("cross_executive_count") else "#ecfdf5",
        ),
    ]

    w, h = 920, 340
    parts: List[str] = [
        f'<svg id="partnerRelSvg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" xmlns="http://www.w3.org/2000/svg">',
        f'<rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="#f8fbff" stroke="#cbd5e1" stroke-width="1.2"/>',
        f'<rect x="0" y="0" width="{w}" height="38" rx="10" fill="#0b3768"/>',
        f'<rect x="0" y="26" width="{w}" height="12" fill="#0b3768"/>',
        '<text x="18" y="24" fill="#ffffff" font-size="13" font-weight="700">双主体五维隐性关联关系交叉核查矩阵</text>',
        # Entity A & B Side Cards
        '<rect x="20" y="56" width="190" height="224" rx="8" fill="#0b3768" stroke="#38bdf8" stroke-width="1.8"/>',
        '<text x="115" y="92" text-anchor="middle" fill="#93c5fd" font-size="10.5" font-weight="700">核查主体 A</text>',
        f'<text x="115" y="130" text-anchor="middle" fill="#ffffff" font-size="12" font-weight="700">{_esc(ent_a[:12])}</text>',
        f'<text x="115" y="150" text-anchor="middle" fill="#e2e8f0" font-size="11">{_esc(ent_a[12:])}</text>',
        f'<text x="115" y="220" text-anchor="middle" fill="#bae6fd" font-size="10">实控人：{_esc(ac_a_lbl)}</text>',
        '<rect x="710" y="56" width="190" height="224" rx="8" fill="#1e3a5f" stroke="#38bdf8" stroke-width="1.8"/>',
        '<text x="805" y="92" text-anchor="middle" fill="#93c5fd" font-size="10.5" font-weight="700">核查主体 B（对手方）</text>',
        f'<text x="805" y="130" text-anchor="middle" fill="#ffffff" font-size="12" font-weight="700">{_esc(ent_b[:12])}</text>',
        f'<text x="805" y="150" text-anchor="middle" fill="#e2e8f0" font-size="11">{_esc(ent_b[12:])}</text>',
        f'<text x="805" y="220" text-anchor="middle" fill="#bae6fd" font-size="10">实控人：{_esc(ac_b_lbl)}</text>',
    ]
    for idx, (label, res_txt, note, fg, bg) in enumerate(dims):
        y = 56 + idx * 46
        parts.append(
            f'<line x1="210" y1="{y + 19}" x2="236" y2="{y + 19}" stroke="{fg}" stroke-width="1.8"/>'
            f'<line x1="684" y1="{y + 19}" x2="710" y2="{y + 19}" stroke="{fg}" stroke-width="1.8"/>'
            f'<rect x="236" y="{y}" width="448" height="38" rx="7" fill="{bg}" stroke="{fg}" stroke-width="1.2"/>'
            f'<text x="250" y="{y + 16}" fill="#0f172a" font-size="11" font-weight="700">{_esc(label)}</text>'
            f'<text x="250" y="{y + 31}" fill="#475569" font-size="9.3">{_esc(_ent_short(note, 34))}</text>'
            f'<text x="670" y="{y + 23}" text-anchor="end" fill="{fg}" font-size="11" font-weight="700">{_esc(res_txt)}</text>'
        )
    verdict = _ent_short(ps.get("verdict") or "双主体交叉核查已完成。", 64)
    v_bg = "#fef3c7" if ps.get("has_substantial_link") else "#e8f1fa"
    v_fg = "#92400e" if ps.get("has_substantial_link") else "#0b3768"
    parts.append(
        f'<rect x="20" y="294" width="880" height="32" rx="6" fill="{v_bg}"/>'
        f'<text x="460" y="314" text-anchor="middle" fill="{v_fg}" font-size="10.5" font-weight="700">综合核查结论：{_esc(verdict)}</text>'
        '</svg>'
    )
    evidence = []
    direct = ps.get("direct_shareholding_count")
    if direct is not None:
        evidence.append(f"发现 {direct} 条直接相互持股记录" if direct else "未发现直接相互持股")
    shared = ps.get("shared_shareholder_count")
    substantial = ps.get("shared_substantial_shareholder_count")
    if shared is not None:
        evidence.append(f"共同股东 {shared} 名")
    if substantial is not None:
        evidence.append(f"实质共同股东 {substantial} 名")
    investments = ps.get("common_investment_count")
    if investments is not None:
        evidence.append(f"共同被投企业 {investments} 家")
    executives = ps.get("cross_executive_count")
    if executives:
        evidence.append(f"另有 {executives} 条董监高同名线索待核")
    reading = "现有记录中，" + "，".join(evidence) + "。" if evidence else "本图对照五项关联线索，当前缺少可复核的关联计数。"
    return describe_reading("\n".join(parts), reading)


def build_enterprise_equity_docx(payload: Mapping[str, Any], output_path: pathlib.Path) -> pathlib.Path:
    """Build rich institutional Word (.docx) report for default `enterprise` (and `--partner`) mode."""
    core = payload.get("core_analysis") or {}
    ds = payload.get("data_source") or {}
    subj = payload.get("subject") or {}
    dry_run = bool(ds.get("dry_run"))
    gen_date = str(ds.get("generated_at") or "")[:10] or "-"

    pen = core.get("equity_penetration")
    if not isinstance(pen, Mapping):
        pen = build_equity_penetration(subj, core, dry_run=dry_run)
    forensics = core.get("equity_forensics")
    if not isinstance(forensics, Mapping):
        forensics = build_equity_forensics(pen, core, dry_run=dry_run)

    root = pen.get("root") or {}
    ent = _clean_text(root.get("name") or subj.get("enterprise") or subj.get("match_raw"), "目标企业")
    ac = pen.get("actual_controller") or {}
    counts = pen.get("summary_counts") or {}
    p_check = (
        core.get("partner_relation_check")
        if isinstance(core.get("partner_relation_check"), Mapping) and core.get("partner_relation_check", {}).get("enabled")
        else None
    )
    dual = payload.get("risk_dual_track") or {}
    bidding = core.get("bidding_summary") if isinstance(core.get("bidding_summary"), Mapping) else {}
    base_rows = [r for r in (core.get("enterprise_base") or []) if isinstance(r, Mapping)]
    shareholder_top = [r for r in (core.get("shareholder_top") or []) if isinstance(r, Mapping)]
    holders = [r for r in (core.get("holders") or []) if isinstance(r, Mapping)]
    key_persons = [r for r in (core.get("key_persons") or []) if isinstance(r, Mapping)]
    exec_cross = [r for r in (pen.get("executive_cross_links") or []) if isinstance(r, Mapping)]
    investments = [r for r in (core.get("investments") or []) if isinstance(r, Mapping)]
    branches = [r for r in (core.get("branches") or []) if isinstance(r, Mapping)]
    up_paths = [r for r in (pen.get("upward_paths") or []) if isinstance(r, Mapping)]
    dn_paths = [r for r in (pen.get("downward_paths") or []) if isinstance(r, Mapping)]
    metrics_map = {str(m.get("label") or ""): str(m.get("value") or "-") for m in (payload.get("metrics") or []) if isinstance(m, Mapping)}

    # --- Build High-DPI Charts purely in-memory (ZERO .html files written to out_dir) ---
    svgs: List[Tuple[str, str, str]] = [
        ("ent_topo_svg", f"{short_entity_name(ent)} 双向核心股权穿透拓扑视图", _render_enterprise_topology_svg(pen)),
    ]

    echarts_defs: List[Tuple[str, str, Mapping[str, Any]]] = []
    # Chart 2: Top Shareholders horizontal bar (keep y-axis label <=10 chars to avoid left clipping)
    sh_names: List[str] = []
    sh_vals: List[float] = []
    for row in shareholder_top[:10]:
        nm = _ent_short(row.get("股东"), 10)
        val = row.get("持股比例数值")
        if val is None:
            val = source_ratio_percent(row.get("持股比例"))
        if nm and nm != "-" and val is not None:
            sh_names.append(nm)
            sh_vals.append(float(val))
    if not sh_names:
        for row in [x for x in up_paths if int(x.get("level") or 0) == 1][:10]:
            val = source_ratio_percent(row.get("direct_ratio_display"))
            if val is not None:
                sh_names.append(_ent_short(row.get("entity"), 10))
                sh_vals.append(float(val))
    if sh_names:
        echarts_defs.append((
            "ent_sh_bar",
            "核心直接股东持股比例分布（Top 10，%）",
            {"type": "bar", "orient": "h", "names": sh_names[::-1], "values": sh_vals[::-1]},
        ))

    # Chart 3 & 4: Downward investment holding tiers & operating status distribution
    inv_source = dn_paths if dn_paths else investments
    tier_buckets = {"全资 (100%)": 0, "绝对控股 (>50%)": 0, "重要参股 (20%-50%)": 0, "小额参股 (<20%)": 0, "比例未披露": 0}
    status_buckets = {"存续 / 在营": 0, "注销 / 吊销": 0, "迁出 / 其他": 0}
    for r in inv_source:
        r_str = r.get("direct_ratio_display") if "direct_ratio_display" in r else r.get("投资比例")
        pct = source_ratio_percent(r_str)
        if pct is None:
            tier_buckets["比例未披露"] += 1
        elif pct >= 99.9999:
            tier_buckets["全资 (100%)"] += 1
        elif pct > 50.0:
            tier_buckets["绝对控股 (>50%)"] += 1
        elif pct >= 20.0:
            tier_buckets["重要参股 (20%-50%)"] += 1
        else:
            tier_buckets["小额参股 (<20%)"] += 1
        st = str(r.get("status") if "status" in r else r.get("经营状态") or "")
        if any(k in st for k in ("注销", "吊销", "撤销")):
            status_buckets["注销 / 吊销"] += 1
        elif any(k in st for k in ("存续", "在营", "开业", "营业", "在业")):
            status_buckets["存续 / 在营"] += 1
        else:
            status_buckets["迁出 / 其他"] += 1

    tier_items = [(k, v) for k, v in tier_buckets.items() if v > 0]
    if tier_items:
        echarts_defs.append((
            "ent_inv_tier",
            f"对外投资穿透持股层级分布（共 {len(inv_source)} 个节点）",
            {"type": "bar", "names": [k for k, _ in tier_items], "values": [v for _, v in tier_items], "unit": "个节点"},
        ))
    st_items = [(k, v) for k, v in status_buckets.items() if v > 0]
    if len(st_items) >= 2:
        echarts_defs.append((
            "ent_inv_status",
            f"对外投资经营状态健康度分布（共 {len(inv_source)} 个节点，家）",
            {"type": "bar", "orient": "h", "names": [k for k, _ in st_items[::-1]], "values": [v for _, v in st_items[::-1]]},
        ))

    svgs.extend(_render_echarts_svgs_in_memory(echarts_defs))
    if p_check:
        svgs.append((
            "partner_rel_svg",
            f"{short_entity_name(ent)} vs {short_entity_name(str(p_check.get('entity_b') or '对比主体'))} 五维关联核查视图",
            _render_partner_relation_svg(p_check),
        ))
    png_map = _rasterize_svgs_png(svgs)

    def _embed_one(cid: str, fig_num: int, caption: str) -> int:
        b = png_map.get(cid)
        if not b:
            return fig_num
        p_fig = doc.add_paragraph()
        p_fig.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_fig.paragraph_format.space_before = Pt(4)
        p_fig.paragraph_format.space_after = Pt(2)
        p_fig.add_run().add_picture(io.BytesIO(b), width=Cm(15.6))
        p_cap = doc.add_paragraph()
        p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_cap.paragraph_format.space_after = Pt(6)
        _d_set_font(p_cap.add_run(f"图 {fig_num}：{caption}"), size=8.5, color=_D_MUTED)
        return fig_num + 1

    doc = docx.Document()
    sec0 = doc.sections[0]
    sec0.page_width = Cm(21.0)
    sec0.page_height = Cm(29.7)
    sec0.top_margin = Cm(1.8)
    sec0.bottom_margin = Cm(1.8)
    sec0.left_margin = Cm(2.0)
    sec0.right_margin = Cm(2.0)

    # --- Cover Block & 4-KPI Strip ---
    ac_name = _clean_text(ac.get("name"), "未单独披露")
    ac_pct = _clean_text(ac.get("total_percent"), "-")
    ac_kpi = f"{ac_name}（{ac_pct}）" if ac_pct not in ("-", "") else ac_name
    reg_cap = _clean_text(metrics_map.get("注册资本") or root.get("reg_capital"), "-")
    paid_cap = _clean_text(metrics_map.get("实缴资本"), "-")
    cap_kpi = f"{reg_cap}" if paid_cap in ("-", "") else f"{reg_cap} / 实缴 {paid_cap}"
    inv_kpi = _clean_text(metrics_map.get("对外投资"), f"{len(investments)} 家")
    br_kpi = _clean_text(metrics_map.get("分支机构"), f"{len(branches)} 家")

    if p_check:
        partner_full = _clean_text(p_check.get("entity_b"), "对手方企业")
        ps = p_check.get("summary") or {}
        cover_title = f"{short_entity_name(ent)} vs {short_entity_name(partner_full)} · 股权穿透与双主体关联核查专报"
        cover_sub = (
            f"核心主体：{ent}（信用代码：{_clean_text(root.get('credit_code'))}） ｜ 对比主体：{partner_full}"
        )
        cover_badge = "工商照面与多级股权穿透 · 双主体关联专项核查报告"
        kpi_4 = ("双主体共同股东/共投", f"{ps.get('shared_shareholder_count', 0)}名(实质{ps.get('shared_substantial_shareholder_count', 0)}) / {ps.get('common_investment_count', 0)}家")
    else:
        cover_title = f"{ent} · 工商照面与多级股权穿透分析专报"
        cover_sub = (
            f"统一社会信用代码：{_clean_text(root.get('credit_code'))} ｜ 法定代表人：{_clean_text(root.get('legal_rep'))} ｜ 经营状态：{_clean_text(root.get('oper_status'))}"
        )
        cover_badge = "工商照面与多级股权穿透 · 专项尽调分析报告"
        kpi_4 = ("对外投资 / 分支机构", f"{inv_kpi} / {br_kpi}")

    _d_add_cover(
        doc,
        title=cover_title,
        subtitle=cover_sub,
        badge=cover_badge,
        gen_date=gen_date,
        kpi_pairs=[
            ("注册 / 实缴资本", _ent_short(cap_kpi, 22)),
            ("实际控制人", _ent_short(ac_kpi, 18)),
            ("双向穿透节点", f"上 {counts.get('upward_nodes', len(up_paths))} / 下 {counts.get('downward_nodes', len(dn_paths))}"),
            kpi_4,
        ],
    )

    fig_idx = 1
    chap_idx = 1

    def _cn_chap(title: str, sub: str = "") -> None:
        nonlocal chap_idx
        cn = ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十"][chap_idx - 1]
        _d_add_heading(doc, f"{cn}、{title}", sub)
        chap_idx += 1

    # --- Chapter 1: Industrial Registration Baseline & Corporate Governance ---
    _cn_chap("工商照面基线与公司治理架构", "工商登记基础档案、企业资质标签、股本结构及核心董监高任职情况")
    desc_txt = _clean_text(core.get("description"), "")
    id_tags = [str(t) for t in (core.get("identity_tag_labels") or []) if str(t).strip()]
    sh_types = [f"{r.get('类型')}（约 {r.get('占比')}%）" for r in (core.get("shareholding_type") or []) if isinstance(r, Mapping)]
    profile_bits: List[str] = []
    if id_tags:
        profile_bits.append("主体标签：" + " ｜ ".join(id_tags))
    if sh_types:
        profile_bits.append("股本结构：" + " / ".join(sh_types))
    if desc_txt and desc_txt != "-":
        from docx_report_kit import _fit_complete_clauses

    profile_bits.append(_fit_complete_clauses(desc_txt, max_chars=280, end_period=True))
    if profile_bits:
        _d_add_callout(doc, "主体画像与资质概览", "；".join(profile_bits), tone="navy")

    # 2-pair (4-column) industrial registration baseline table
    kv_items: List[Tuple[str, str]] = [
        (_clean_text(r.get("字段")), _clean_text(r.get("内容")))
        for r in base_rows
        if r.get("字段")
    ]
    if metrics_map.get("资本实缴率") and not any(k == "资本实缴率" for k, _ in kv_items):
        kv_items.append(("资本实缴率", metrics_map["资本实缴率"]))
    if not kv_items:
        kv_items = [
            ("企业名称", ent),
            ("统一社会信用代码", _clean_text(root.get("credit_code"))),
            ("法定代表人", _clean_text(root.get("legal_rep"))),
            ("注册资本", reg_cap),
            ("经营状态", _clean_text(root.get("oper_status"))),
            ("成立日期", _clean_text(metrics_map.get("成立时间"))),
        ]
    paired_rows: List[List[str]] = []
    for i in range(0, len(kv_items), 2):
        k1, v1 = kv_items[i]
        if i + 1 < len(kv_items):
            k2, v2 = kv_items[i + 1]
        else:
            k2, v2 = "-", "-"
        paired_rows.append([k1, v1, k2, v2])
    _d_add_table(doc, ["工商登记项", "登记信息", "工商登记项", "登记信息"], paired_rows, [3.0, 5.5, 3.0, 5.5])

    gov_rows_src = exec_cross if exec_cross else key_persons
    if gov_rows_src:
        gov_rows = [
            [
                _clean_text(r.get("姓名")),
                _clean_text(r.get("职位")),
                _clean_text(r.get("持股比例")),
                _clean_text(r.get("是否直接股东", "-")),
                _clean_text(r.get("现任职企业数")),
                _clean_text(r.get("曾任职企业数")),
            ]
            for r in gov_rows_src[:15]
        ]
        _d_add_table(
            doc,
            ["姓名", "主要职务", "持股比例(原值)", "是否直接股东", "现任职企业", "曾任职企业"],
            gov_rows,
            [2.2, 3.8, 2.8, 3.2, 2.5, 2.5],
        )

    # --- Chapter 2: Multi-Level Shareholder Penetration & Actual Controller Chain ---
    _cn_chap("多级股权穿透与实际控制人链条", "严格保留原始披露持股比例精度，展示核心直接股东与多层向上穿透控制链路")
    ac_paths = [
        _clean_text(_format_controller_path(p, root_name=ent))
        for p in (ac.get("paths") or [])[:4]
    ]
    ac_body = (
        f"实际控制人：{ac_name}（主体类型：{_clean_text(ac.get('entity_type'))} ｜ 公开披露累计控制比例：{ac_pct}）。"
        + (f" 核心控制路径：{'；'.join(ac_paths)}。" if ac_paths else "")
        + (f" 口径说明：{_clean_text(ac.get('note'))}" if ac.get("note") else "")
    )
    _d_add_callout(doc, "实际控制人与受益所有人链条（公开披露口径）", ac_body, tone="accent")

    fig_idx = _embed_one("ent_topo_svg", fig_idx, f"{short_entity_name(ent)} 双向核心股权穿透拓扑图")
    fig_idx = _embed_one("ent_sh_bar", fig_idx, "核心直接股东持股比例分布（Top 10，原值数值可视化）")

    # Direct L1 shareholders table (preserving exact verbatim ratios)
    up_l1_by_name = {str(x.get("entity") or ""): x for x in up_paths if int(x.get("level") or 0) == 1}
    sh_table_rows: List[List[str]] = []
    seen_sh: set = set()
    for idx_s, r in enumerate(shareholder_top[:15], start=1):
        nm = _clean_text(r.get("股东"))
        seen_sh.add(nm)
        u_info = up_l1_by_name.get(nm) or {}
        sh_table_rows.append([
            str(idx_s),
            nm,
            _clean_text(u_info.get("entity_type") or "企业/机构"),
            _clean_text(r.get("持股比例") or u_info.get("direct_ratio_display")),
            _clean_text(u_info.get("capital")),
            _clean_text(u_info.get("status")),
        ])
    if not sh_table_rows:
        for idx_s, u_info in enumerate([x for x in up_paths if int(x.get("level") or 0) == 1][:15], start=1):
            nm = _clean_text(u_info.get("entity"))
            seen_sh.add(nm)
            sh_table_rows.append([
                str(idx_s),
                nm,
                _clean_text(u_info.get("entity_type")),
                _clean_text(u_info.get("direct_ratio_display")),
                _clean_text(u_info.get("capital")),
                _clean_text(u_info.get("status")),
            ])
    for h_row in holders:
        nm = _clean_text(h_row.get("股东名称"))
        if nm in seen_sh or "其他股东" in nm:
            continue
        sh_table_rows.append([
            str(len(sh_table_rows) + 1),
            nm,
            _clean_text(h_row.get("股东类型")),
            _clean_text(h_row.get("持股比例")),
            _clean_text(h_row.get("认缴/实缴")),
            "-",
        ])
    if sh_table_rows:
        _d_add_table(
            doc,
            ["#", "直接股东名称", "主体类型", "持股比例(原值)", "认缴/注册资本", "经营状态"],
            sh_table_rows[:15],
            [0.8, 5.2, 2.4, 2.6, 3.2, 2.8],
        )

    # Multi-level L2+ upward penetration chains table
    up_deep = [x for x in up_paths if int(x.get("level") or 0) >= 2]
    if up_deep:
        deep_rows = [
            [
                f"第{x.get('level')}层",
                _clean_text(x.get("entity")),
                _clean_text(x.get("entity_type")),
                _clean_text(x.get("direct_ratio_display")),
                _clean_text(x.get("path")),
            ]
            for x in up_deep[:18]
        ]
        _d_add_table(
            doc,
            ["层级", "上层股东/出资人", "主体类型", "本跳比例(原值)", "完整向上穿透链路"],
            deep_rows,
            [1.3, 3.2, 2.2, 2.6, 7.7],
        )

    # --- Chapter 3: Outbound Investment, Controlled Subsidiaries & Branches ---
    _cn_chap(
        "对外投资版图、控股子公司与分支机构",
        f"对外投资公示 {inv_kpi} ｜ 向下穿透 {counts.get('downward_nodes', len(dn_paths))} 个节点（最深第 {counts.get('max_down_depth', 0)} 层） ｜ 分支机构 {br_kpi}",
    )
    fig_idx = _embed_one("ent_inv_tier", fig_idx, f"对外投资穿透持股层级分布（共 {len(inv_source)} 个节点）")
    fig_idx = _embed_one("ent_inv_status", fig_idx, f"对外投资经营状态健康度分布（共 {len(inv_source)} 个节点）")

    inv_tbl_rows: List[List[str]] = []
    if investments:
        for r in investments[:20]:
            inv_tbl_rows.append([
                _clean_text(r.get("被投资企业")),
                _clean_text(r.get("投资比例")),
                _clean_text(r.get("注册资本")),
                _clean_text(r.get("经营状态")),
                _clean_text(r.get("成立日期")),
                _ent_short(r.get("所属地区"), 16),
            ])
    else:
        for r in [x for x in dn_paths if int(x.get("level") or 0) == 1][:20]:
            inv_tbl_rows.append([
                _clean_text(r.get("entity")),
                _clean_text(r.get("direct_ratio_display")),
                _clean_text(r.get("capital")),
                _clean_text(r.get("status")),
                _clean_text(r.get("found_time")),
                _ent_short(r.get("region"), 16),
            ])
    _d_add_table(
        doc,
        ["代表被投资/控股企业（前20家）", "投资比例(原值)", "注册资本", "经营状态", "成立日期", "所属地区"],
        inv_tbl_rows or [["未查询到公开对外投资明细记录", "-", "-", "-", "-", "-"]],
        [4.8, 2.2, 2.6, 2.4, 2.0, 3.0],
    )

    if branches:
        br_rows = [
            [
                _clean_text(b.get("分支机构")),
                _clean_text(b.get("负责人")),
                _clean_text(b.get("经营状态")),
                _clean_text(b.get("成立日期")),
                _ent_short(b.get("登记机关"), 18),
            ]
            for b in branches[:12]
        ]
        _d_add_table(
            doc,
            ["分支机构名称", "负责人", "经营状态", "成立日期", "登记机关"],
            br_rows,
            [5.6, 2.0, 2.2, 2.2, 5.0],
        )

    if bidding.get("total") is not None or bidding.get("fetched"):
        b_total = bidding.get("total")
        total_text = f"总披露 {b_total:,} 条" if isinstance(b_total, int) else "总量未披露"
        if display_limit := (bidding.get("_pagination") or {}).get("source_window"):
            total_text = f"来源显示上限 {display_limit:,} 条，整体总量待核实"
        b_fetch = int(bidding.get("fetched") or 0)
        b_win = int(bidding.get("win_count") or 0)
        b_ten = int(bidding.get("tender_count") or 0)
        b_buy = int(bidding.get("unique_buyers") or 0)
        _d_add_callout(
            doc,
            "公开招投标经营活跃度概览",
            f"公开招投标{total_text}（本次采集 {b_fetch} 条，含中标/候选 {b_win} 条、招标 {b_ten} 条，覆盖 {b_buy} 家采购甲方）。",
            tone="ok",
        )
        b_recs = [r for r in (bidding.get("records") or []) if isinstance(r, Mapping)][:8]
        if b_recs:
            _d_add_table(
                doc,
                ["发布日期", "角色", "项目标题", "采购方/甲方", "省份", "金额(万)"],
                [
                    [
                        _clean_text(r.get("publish_date")),
                        _clean_text(r.get("role")),
                        _ent_short(r.get("title"), 26),
                        _ent_short(r.get("buyer"), 16),
                        _clean_text(r.get("region")),
                        _clean_text(r.get("amount")),
                    ]
                    for r in b_recs
                ],
                [2.1, 1.3, 6.2, 3.8, 1.4, 2.2],
            )

    # --- Chapter 4 (Conditional): Partner / Counterparty Bilateral Cross-Link Analysis ---
    if p_check:
        partner_full = _clean_text(p_check.get("entity_b"), "对手方企业")
        ps = p_check.get("summary") or {}
        ac_cmp = p_check.get("actual_controller_compare") or {}
        _cn_chap(
            f"双主体关联与交易对手交叉核查（对比：{short_entity_name(partner_full)}）",
            "五维穿透比对实际控制人、直接持股、共同股东（分离公共托管席位）、共同对外投资与董监高交叉任职",
        )
        _d_add_callout(
            doc,
            "双主体关联综合判定",
            f"{_clean_text(ps.get('verdict'))} 实控人对照：{_clean_text(ac_cmp.get('note'))}",
            tone="risk" if ps.get("has_substantial_link") else "accent",
        )
        fig_idx = _embed_one(
            "partner_rel_svg",
            fig_idx,
            f"{short_entity_name(ent)} vs {short_entity_name(partner_full)} 五维关联核查视图",
        )
        p_sum_rows = [
            ["实际控制人对照", "同一控制人" if ps.get("same_actual_controller") else "未见同一实控人", _clean_text(ac_cmp.get("note"))],
            ["直接相互持股", f"{ps.get('direct_shareholding_count', 0)} 条", "见下方直接持股明细" if ps.get("direct_shareholding_count") else "双方直接股东名录未见相互持股"],
            ["共同股东核查", f"总计 {ps.get('shared_shareholder_count', 0)} 名（实质 {ps.get('shared_substantial_shareholder_count', 0)} 名）", "已自动识别并隔离港股通/中央结算等公众证券托管席位"],
            ["共同对外投资", f"{ps.get('common_investment_count', 0)} 家", "见下方共同被投企业明细" if ps.get("common_investment_count") else "对外投资清单未检出共同被投企业"],
            ["董监高同名交叉", f"{ps.get('cross_executive_count', 0)} 名", "见下方董监高交叉核查表" if ps.get("cross_executive_count") else "双方工商公示主要人员未检出同名交叉"],
        ]
        _d_add_table(doc, ["核查维度", "核查结果", "核心证据与口径说明"], p_sum_rows, [3.2, 3.8, 10.0])

        d_links = list(p_check.get("direct_shareholdings") or [])
        if d_links:
            _d_add_table(
                doc,
                ["直接持股方向", "持股比例(原值)", "关联性质说明"],
                [[_clean_text(d.get("direction")), _clean_text(d.get("ratio_verbatim")), _clean_text(d.get("relation"))] for d in d_links[:10]],
                [6.0, 3.2, 7.8],
            )
        s_holders = list(p_check.get("shared_shareholders") or [])
        if s_holders:
            _d_add_table(
                doc,
                ["共同股东名称", "主体A持股(原值)", "主体B持股(原值)", "席位性质", "核查说明"],
                [
                    [
                        _clean_text(sh.get("shareholder")),
                        _clean_text(sh.get("a_ratio")),
                        _clean_text(sh.get("b_ratio")),
                        "公众证券托管席位" if sh.get("is_public_nominee") else "实质共同股东",
                        _clean_text(sh.get("note")),
                    ]
                    for sh in s_holders[:15]
                ],
                [4.6, 2.4, 2.4, 2.8, 4.8],
            )
        c_invs = list(p_check.get("common_investments") or [])
        if c_invs:
            _d_add_table(
                doc,
                ["共同被投资企业", "经营状态", "注册资本", "主体A出资(原值)", "主体B出资(原值)"],
                [
                    [
                        _clean_text(ci.get("investee")),
                        _clean_text(ci.get("status")),
                        _clean_text(ci.get("capital")),
                        _clean_text(ci.get("a_ratio")),
                        _clean_text(ci.get("b_ratio")),
                    ]
                    for ci in c_invs[:15]
                ],
                [5.4, 2.4, 3.2, 3.0, 3.0],
            )
        c_execs = list(p_check.get("cross_executives") or [])
        if c_execs:
            _d_add_table(
                doc,
                ["交叉人员姓名", "主体A职务", "主体B职务", "核验提示"],
                [
                    [_clean_text(ce.get("person")), _clean_text(ce.get("a_position")), _clean_text(ce.get("b_position")), "同名线索须结合证件号核验是否同一自然人"]
                    for ce in c_execs[:12]
                ],
                [2.6, 4.2, 4.2, 6.0],
            )

    # --- Chapter 5 (or 4): Equity Forensics, Affiliate Risk Contagion & Dual-Track Judicial Risk ---
    ds_enabled = (ds.get("enabled_modules") or {}) if isinstance(ds, Mapping) else {}
    deep_on = bool(
        forensics.get("deep_probe_enabled")
        if "deep_probe_enabled" in forensics
        else ds_enabled.get("deep_probe_enabled", True)
    )
    if deep_on:
        _cn_chap("股权异常、关联企业及司法记录", "核查循环持股、零实缴、非存续主体及主要子公司近期和历史司法记录")
    else:
        _cn_chap("股权结构筛查与主体司法记录", "核查循环持股、零实缴、非存续主体及目标主体近期和历史司法记录")
    fk = forensics.get("summary_kpis") or {}
    f_cycles = list(forensics.get("cycle_clues") or [])
    f_shells = list(forensics.get("shell_and_anomaly_clues") or [])
    f_contagion = list(forensics.get("contagion_matrix") or []) if deep_on else []
    f_synergy = list(forensics.get("group_bidding_synergy") or []) if deep_on else []
    dn_inactive = [x for x in dn_paths if any(k in str(x.get("status") or "") for k in ("注销", "吊销", "撤销"))]

    if deep_on:
        _d_add_callout(
            doc,
            "股权核查及关联企业概况",
            f"循环/交叉持股线索：{fk.get('cycle_count', 0)} 项 ｜ 零实缴股东：{fk.get('zero_paid_holders', 0)} 名 ｜ "
            f"穿透链路非存续/注销被投主体：{len(dn_inactive)} 家 ｜ 核心关联方司法风险传导预警：{fk.get('contagion_alerts', 0)} 家 ｜ "
            f"集团同甲方招采协同：{fk.get('shared_bid_buyers', 0)} 项。",
            tone="risk" if (fk.get("cycle_count") or fk.get("contagion_alerts")) else "navy",
        )
    else:
        _d_add_callout(
            doc,
            "股权结构筛查概况",
            f"循环/交叉持股线索：{fk.get('cycle_count', 0)} 项 ｜ 零实缴股东：{fk.get('zero_paid_holders', 0)} 名 ｜ "
            f"穿透链路非存续/注销被投主体：{len(dn_inactive)} 家。",
            tone="risk" if fk.get("cycle_count") else "navy",
        )

    # Forensics anomaly table (cycles + shells + representative non-active downward subsidiaries)
    anom_rows: List[List[str]] = []
    for c in f_cycles[:6]:
        anom_rows.append([
            _clean_text(c.get("pattern"), "循环/交叉持股"),
            _clean_text(c.get("entity")),
            "-",
            _clean_text(c.get("detail")),
            "核查循环出资与关联交易真实性",
        ])
    for s in f_shells[:8]:
        anom_rows.append([
            _clean_text(s.get("clue_type"), "异常主体线索"),
            _clean_text(s.get("entity")),
            _clean_text(s.get("ratio", "-")),
            _clean_text(s.get("status")),
            "核实实缴出资与存续经营状况",
        ])
    for x in dn_inactive[:8]:
        anom_rows.append([
            f"非存续被投（第{x.get('level')}层）",
            _clean_text(x.get("entity")),
            _clean_text(x.get("direct_ratio_display")),
            _clean_text(x.get("status")),
            "历史注销/吊销主体，有效资产评估须剔除",
        ])
    _d_add_table(
        doc,
        ["风险/线索类型", "涉及主体", "持股比例(原值)", "状态与证据详情", "排查建议"],
        anom_rows or [["常规通过", "本次穿透范围内未检出循环持股、零实缴股东或异常非存续壳体线索", "-", "正常", "保持常规动态监测"]],
        [2.8, 4.2, 2.2, 3.8, 4.0],
    )

    # Affiliate judicial risk contagion matrix
    if f_contagion:
        cont_rows = [
            [
                _clean_text(m.get("name")),
                _clean_text(m.get("relation")),
                _clean_text(m.get("ratio")),
                _clean_text(m.get("risk_level")),
                _clean_text(m.get("current_risk_flags") or m.get("risk_flags")),
                _clean_text(m.get("historical_risk_flags")),
                _bid_profile_coverage(m),
            ]
            for m in f_contagion[:12]
        ]
        _d_add_table(
            doc,
            ["核心关联主体", "关联层级", "持股(原值)", "风险等级", "近12月/存续风险", "12个月前历史风险", "标讯数"],
            cont_rows,
            [3.8, 2.2, 1.8, 1.6, 3.2, 3.0, 1.4],
        )

    # Dual-track judicial risk of target enterprise
    if dual:
        cur_items = [str(x.get("label") or "") for x in (dual.get("current_items") or []) if isinstance(x, Mapping)]
        hist_items = [str(x.get("label") or "") for x in (dual.get("historical_items") or []) if isinstance(x, Mapping)]
        dims_d = dual.get("dimensions") if isinstance(dual.get("dimensions"), Mapping) else {}
        dim_briefs: List[str] = []
        dim_labels = {
            "dishonest": "失信被执行",
            "limit_consume": "限制高消费",
            "enforcement": "被执行人",
            "judgment": "裁判文书",
            "court_notice": "法院公告",
            "hearing": "开庭公告",
        }
        for dk, dlbl in dim_labels.items():
            dv = dims_d.get(dk)
            if isinstance(dv, Mapping):
                dim_briefs.append(f"{dlbl}：近12月 {dv.get('current', 0)} / 历史 {dv.get('historical', 0)}")
        dual_rows = [
            ["司法记录核查结果", f"{_clean_text(dual.get('verdict'))}（12个月切分基准日：{_clean_text(dual.get('cutoff_date'))}）"],
            ["当前存续 / 近12个月动态", "；".join(cur_items[:6]) or "未检出当前存续或近12个月新增司法风险"],
            ["12个月前历史已结记录", "；".join(hist_items[:6]) or "未检出12个月前历史司法风险"],
        ]
        if dim_briefs:
            dual_rows.append(["六类司法维度统计", " ｜ ".join(dim_briefs)])
        _d_add_table(doc, ["目标企业近期及历史司法记录", "核查详情与时效分层"], dual_rows, [4.2, 12.8])

    if f_synergy:
        _d_add_table(
            doc,
            ["共同采购甲方", "集团关联参与主体"],
            [[_clean_text(s.get("buyer")), _clean_text(s.get("group_members"))] for s in f_synergy[:8]],
            [5.5, 11.5],
        )

    # --- Clean Bottom Appendices (ONLY 口径与边界 + 指标口径与专业术语注释; ZERO 数据问题发现以及处理方式) ---
    cal = payload.get("caliber") if isinstance(payload.get("caliber"), Mapping) else {}
    attn_parts = [
        _clean_text(cal.get("limit"), ""),
        _clean_text(pen.get("ratio_discipline_note"), ""),
    ]
    if p_check and p_check.get("ratio_discipline_note"):
        attn_parts.append(_clean_text(p_check.get("ratio_discipline_note"), ""))
    attn_clean = "；".join(dict.fromkeys(x for x in attn_parts if x and x != "-")) or "所有持股及出资比例严格保留原始披露精度；样本明细不替代正式法律尽调原件核验。"

    _d_add_heading(doc, "附录一：口径与边界", "数据范围、参考依据与使用注意事项")
    _d_add_table(
        doc,
        ["口径项", "详细说明"],
        [
            ["数据范围", _clean_text(cal.get("data_scope") or "企业工商照面、主要人员、股东出资、多级双向股权穿透、对外投资、分支机构、公开招投标及近期及历史司法记录。")],
            ["参考依据", _clean_text(cal.get("reference_basis") or DOMAIN_REF_BASIS)],
            ["需要注意的点", attn_clean],
        ],
        [3.2, 13.8],
    )

    gloss_rows: List[List[str]] = [[_clean_text(t), _clean_text(d)] for t, d in get_domain_glossary(payload)]
    gloss_rows.append(["近期及历史司法记录", "严格以 12 个月窗口区分当前存续/近12个月新增司法动态与12个月前历史记录，防止陈旧历史案件误导当前信用评估。"])
    if p_check:
        gloss_rows.append(["公众名义持有人隔离", "双主体共同股东核查自动识别并隔离香港中央结算（HKSCC）、全国社保基金等公共托管席位，不将其误判为一致行动或同一控制线索。"])
    _d_add_heading(doc, "附录二：指标口径与专业术语注释", "统一口径释义与阅读参考")
    _d_add_table(doc, ["专业术语 / 指标", "口径定义与解读说明"], gloss_rows, [4.2, 12.8])

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return output_path


# --------------------------------------------------------------------------- #
# 4. Executive IM Brief Markdown Renderer (conflict_check & portfolio)
# --------------------------------------------------------------------------- #

def render_scenario_brief_md(payload: Mapping[str, Any]) -> str:
    mode = resolve_scenario_mode(payload)
    core = payload.get("core_analysis") or {}
    ds = payload.get("data_source") or {}
    gen_date = str(ds.get("generated_at") or "")[:10] or "-"
    dual = payload.get("risk_dual_track") or {}
    metrics = [x for x in (payload.get("metrics") or []) if isinstance(x, Mapping)]

    if mode == "conflict_check":
        m = core.get("conflict_check") or {}
        sname = str(m.get("subject_name") or "多主体关联核查")
        cf = m.get("caliber_formal") or {}
        hyg = m.get("data_hygiene") or {}
        pairs = list(m.get("pairwise_checks") or [])
        lines = [
            f"# 关联冲突核查速报 · {sname}",
            "",
            "## 一、主要发现",
            "",
        ]
        for c in (m.get("executive_highlights") or [])[:4]:
            lines.append(f"- **【{c.get('tag', '-')}】{c.get('title', '-')}**：{highlight_conclusion_markdown(c.get('body', '-'))}")
        lines.extend([
            "",
            "## 二、口径与边界",
            "",
            f"- **数据范围**：{highlight_conclusion_markdown(cf.get('data_scope', '-'))}",
            f"- **参考依据**：{cf.get('reference_basis', '-')}",
            f"- **需要注意的点**：{cf.get('attention_text', '-')}",
            "",
            "## 三、核心量化指标与两两冲突分级矩阵",
            "",
            "| 指标 | 数值 | 口径说明 |",
            "| --- | --- | --- |",
        ])
        for met in metrics:
            lines.append(f"| **{met.get('label', '-')}** | `{met.get('value', '-')}` | {sanitize_scope_copy(met.get('hint', '-'))} |")
        lines.extend([
            "",
            "| 核查主体对 | 风险等级 | 命中维数 | 关键关联证据 |",
            "| --- | --- | ---: | --- |",
        ])
        for p in pairs:
            lines.append(f"| **{p['short_a']} ↔ {p['short_b']}** | `{_conflict_grade(p)}` | `{p['hit_dimensions']}/6` | {p['evidence_summary']} |")
        if dual:
            lines.extend([
                "",
                "## 四、司法风险时效分层（当前存续/近12月 vs 历史已结）",
                "",
                f"- **核查结果**：{dual.get('verdict', '-')}（切分点：{dual.get('cutoff_date', '-')}）",
                "- **当前存续 / 近12个月**：" + ("；".join(f"{x.get('category')}：{x.get('label')}" for x in (dual.get("current_items") or [])[:6]) or "未检出新增实质风险"),
                "- **12个月前历史风险**：" + ("；".join(f"{x.get('category')}：{x.get('label')}" for x in (dual.get("historical_items") or [])[:6]) or "未检出历史风险"),
            ])
        lines.extend([
            "",
            "## 五、数据问题发现以及处理方式",
            "",
            f"- **核查总览**：{highlight_conclusion_markdown(hyg.get('summary_text', '-'))}",
        ])
        for fa in (hyg.get("findings_and_actions") or []):
            lines.append(f"- **{fa.get('问题类型', '-')}**：{fa.get('发现情况', '-')} → 处理方式：{fa.get('处理方式', '-')}")
        lines.extend(["", "## 六、指标口径与专业术语注释", ""])
        for t, d in _SCENARIO_GLOSSARY["conflict_check"]:
            lines.append(f"- **{t}**：{d}")
        lines.extend(["", "---", f"注：完整交互式关联拓扑看板、图表与可编辑台账请查看同目录 `.html`、`.pdf`、`.xlsx` 与 `.docx` 文件（生成日期：{gen_date}）。"])
        return "\n".join(lines).rstrip() + "\n"

    # portfolio
    m = core.get("portfolio_audit") or {}
    ent = str(m.get("enterprise") or "集团企业")
    cf = m.get("caliber_formal") or {}
    hyg = m.get("data_hygiene") or {}
    inactives = list(m.get("inactive_investees") or [])
    listed = list(m.get("listed_affiliates") or [])
    lines = [
        f"# 对外投资审计速报 · {ent}",
        "",
        "## 一、核查摘要",
        "",
    ]
    for c in (m.get("executive_highlights") or [])[:4]:
        lines.append(f"- **【{c.get('tag', '-')}】{c.get('title', '-')}**：{highlight_conclusion_markdown(c.get('body', '-'))}")
    lines.extend([
        "",
        "## 二、口径与边界",
        "",
        f"- **数据范围**：{highlight_conclusion_markdown(cf.get('data_scope', '-'))}",
        f"- **参考依据**：{cf.get('reference_basis', '-')}",
        f"- **需要注意的点**：{cf.get('attention_text', '-')}",
        "",
        "## 三、核心量化指标一览",
        "",
        "| 指标 | 数值 | 口径说明 |",
        "| --- | --- | --- |",
    ])
    for met in metrics:
        lines.append(f"| **{met.get('label', '-')}** | `{met.get('value', '-')}` | {sanitize_scope_copy(met.get('hint', '-'))} |")
    lines.extend(["", f"## 四、非存续异常主体（{len(inactives)} 家）与上市系谱（{len(listed)} 家）", ""])
    for r in inactives[:8]:
        lines.append(f"- **[{r['oper_status']}]** `{r['name']}`（持股 {r['ratio_display']}，{r['province']}，成立 {r['found_time']}）")
    if not inactives:
        lines.append("- 已核查的对外投资主体均处于存续或营业状态。")
    lines.append("")
    for r in listed[:8]:
        lines.append(f"- **[{r['stock_types']}]** `{r['name']}`（持股 {r['ratio_display']}，{r['province']}，融资阶段：{r['financing_series']}）")
    if dual:
        lines.extend([
            "",
            "## 五、司法风险时效分层（当前存续/近12月 vs 历史已结）",
            "",
            f"- **核查结果**：{dual.get('verdict', '-')}（切分点：{dual.get('cutoff_date', '-')}）",
            "- **当前存续 / 近12个月**：" + ("；".join(str(x.get("label") or "") for x in (dual.get("current_items") or [])[:6]) or "未检出新增实质风险"),
            "- **12个月前历史风险**：" + ("；".join(str(x.get("label") or "") for x in (dual.get("historical_items") or [])[:6]) or "未检出历史风险"),
        ])
    lines.extend([
        "",
        "## 六、数据问题发现以及处理方式",
        "",
        f"- **核查总览**：{highlight_conclusion_markdown(hyg.get('summary_text', '-'))}",
    ])
    for fa in (hyg.get("findings_and_actions") or []):
        lines.append(f"- **{fa.get('问题类型', '-')}**：{fa.get('发现情况', '-')} → 处理方式：{fa.get('处理方式', '-')}")
    lines.extend(["", "## 七、指标口径与专业术语注释", ""])
    for t, d in _SCENARIO_GLOSSARY["portfolio"]:
        lines.append(f"- **{t}**：{d}")
    lines.extend(["", "---", f"注：完整交互式审计看板、图表与可编辑台账请查看同目录 `.html`、`.pdf`、`.xlsx` 与 `.docx` 文件（生成日期：{gen_date}）。"])
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------- #
# 5. Unified Scenario Deliverable Orchestrator
# --------------------------------------------------------------------------- #

def generate_scenario_deliverables(payload: Dict[str, Any], out_dir: pathlib.Path) -> List[Dict[str, str]]:
    """Generate V3 confirmed deliverables (Word DOCX + multi-sheet XLSX) for scenario payloads.

    Cockpit charts are rendered strictly in memory for 2x Retina Word figure rasterization;
    retired `.html`, `.md`, and `.pdf` files are never written to disk.
    """
    mode = resolve_scenario_mode(payload)
    meta = get_scenario_meta(mode)
    out_dir.mkdir(parents=True, exist_ok=True)
    subj = payload.get("subject") or {}
    safe_name = _safe_filename(str(subj.get("enterprise") or subj.get("match_raw") or "企业专项分析"))

    xlsx_path = out_dir / f"{meta['xlsx_prefix']}_{safe_name}.xlsx"
    docx_path = out_dir / f"{meta['docx_prefix']}_{safe_name}.docx"

    if mode == "conflict_check":
        html_str = render_conflict_cockpit_html(payload)
        build_conflict_workbook(payload, xlsx_path)
    else:
        html_str = render_portfolio_cockpit_html(payload)
        build_portfolio_workbook(payload, xlsx_path)

    build_scenario_docx(payload, docx_path, cockpit_html=html_str)

    deliverables = [
        {"kind": "docx", "title": f"{meta['docx_prefix']}（Word可编辑）", "path": str(docx_path)},
        {"kind": "xlsx", "title": f"{meta['xlsx_prefix']}（Excel台账）", "path": str(xlsx_path)},
    ]
    payload["deliverables"] = deliverables
    return deliverables
