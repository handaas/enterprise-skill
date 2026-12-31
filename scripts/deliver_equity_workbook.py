#!/usr/bin/env python3
"""Generate the 5-Sheet multi-level equity penetration Excel workbook for enterprise-skill."""
from __future__ import annotations

import math
import pathlib
import re
import unicodedata
from typing import Any, Mapping

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from equity_penetration import build_equity_penetration, _format_controller_path
from equity_forensics import build_equity_forensics


def _safe_excel(val: Any) -> Any:
    if isinstance(val, str) and len(val) > 1 and val[0] in ("=", "+", "-", "@"):
        return "'" + val
    return val

_NAVY_FILL = PatternFill("solid", fgColor="FF0B3768")
_SUB_FILL = PatternFill("solid", fgColor="FFE8F1FA")
_WHITE_FILL = PatternFill("solid", fgColor="FFFFFFFF")
_ZEBRA_FILL = PatternFill("solid", fgColor="FFF8FBFF")
_WARN_FILL = PatternFill("solid", fgColor="FFFEE2E2")
_GOOD_FILL = PatternFill("solid", fgColor="FFDCFCE7")

_HEADER_FONT = Font(name="PingFang SC", size=10, bold=True, color="FFFFFFFF")
_TITLE_FONT = Font(name="PingFang SC", size=13, bold=True, color="FF0B3768")
_SEC_FONT = Font(name="PingFang SC", size=11, bold=True, color="FF0B3768")
_BODY_FONT = Font(name="PingFang SC", size=10, color="FF1E293B")
_BOLD_FONT = Font(name="PingFang SC", size=10, bold=True, color="FF0F172A")
_MUTED_FONT = Font(name="PingFang SC", size=9, color="FF64748B")

_THIN = Side(style="thin", color="FFCBD5E1")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)


def _vw(text: str) -> float:
    return sum(2.05 if unicodedata.east_asian_width(ch) in ("W", "F") else 1.0 for ch in text)


def _lines(text: str, width: float) -> int:
    if not text:
        return 1
    usable = max(8.0, width - 2.5)
    return max(1, sum(max(1, math.ceil((_vw(ln) * 1.08) / usable)) for ln in str(text).split("\n")))


def _style_grid(ws, hrow: int, srow: int, erow: int, widths: dict[int, float],
                *, wrap_cols: set[int] | None = None, center_cols: set[int] | None = None,
                status_col: int | None = None) -> None:
    wrap_cols = wrap_cols or set()
    center_cols = center_cols or set()
    ws.row_dimensions[hrow].height = 28
    for c, w in widths.items():
        ws.column_dimensions[get_column_letter(c)].width = w
        hc = ws.cell(row=hrow, column=c)
        hc.fill = _NAVY_FILL
        hc.font = _HEADER_FONT
        hc.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        hc.border = _BORDER
    for r in range(srow, erow + 1):
        zebra = (r - srow) % 2 == 1
        max_ln = 1
        for c, w in widths.items():
            cell = ws.cell(row=r, column=c)
            val_s = "" if cell.value is None else str(cell.value)
            if c == status_col and any(k in val_s for k in ("注销", "吊销", "撤销")):
                cell.fill = _WARN_FILL
                cell.font = _BOLD_FONT
            elif c == status_col and any(k in val_s for k in ("存续", "营业", "在业")):
                cell.fill = _GOOD_FILL
                cell.font = _BODY_FONT
            else:
                cell.fill = _ZEBRA_FILL if zebra else _WHITE_FILL
                cell.font = _BOLD_FONT if c == 1 else _BODY_FONT
            horiz = "center" if c in center_cols else ("right" if isinstance(cell.value, (int, float)) else "left")
            cell.alignment = Alignment(horizontal=horiz, vertical="top" if c in wrap_cols else "center", wrap_text=(c in wrap_cols))
            cell.border = _BORDER
            if c in wrap_cols and cell.value is not None:
                max_ln = max(max_ln, _lines(val_s, w))
        ws.row_dimensions[r].height = max(22, min(130, max_ln * 15 + 8))


def build_equity_workbook(report: Mapping[str, Any], output_path: pathlib.Path) -> pathlib.Path:
    """Build the 5-Sheet multi-level equity penetration workbook."""
    core = report.get("core_analysis") or {}
    pen = core.get("equity_penetration")
    if not isinstance(pen, Mapping):
        pen = build_equity_penetration(report.get("subject") or {}, core, dry_run=bool(report.get("data_source", {}).get("dry_run")))
    root = pen.get("root") or {}
    name = str(root.get("name") or "目标企业")
    ac = pen.get("actual_controller") or {}
    counts = pen.get("summary_counts") or {}
    budget = pen.get("penetration_budget") or {}

    source_mode = {
        "four_level_graph_api": "四级股权关系",
        "recursive_multi_hop": "多级股权关系",
        "single_hop": "直接持股及投资关系",
        "dry_run_sample": "示例股权记录",
    }.get(pen.get("source_mode"), "股权关系")

    wb = openpyxl.Workbook()

    # Sheet 1: 穿透总览与实际控制人
    ws1 = wb.active
    ws1.title = "穿透总览与实际控制人"
    ws1.views.sheetView[0].showGridLines = True
    ws1["A1"] = f"{name} — 股权关系与实际控制人"
    ws1["A1"].font = _TITLE_FONT
    ws1["A2"] = "直接持股比例按披露原值列示。间接持股比例以原始披露为准。" if pen.get("ratio_discipline_note") else ""
    ws1["A2"].font = _MUTED_FONT
    ws1.merge_cells("A1:D1")
    ws1.merge_cells("A2:D2")

    ws1["A4"] = "一、工商登记与实际控制人"
    ws1["A4"].font = _SEC_FONT
    for c, h in enumerate(["项目", "登记或披露信息", "数据来源或说明"], 1):
        ws1.cell(row=5, column=c, value=h)
    controller_note = str(ac.get("note") or "")
    controller_note = re.sub(
        r"直接采用(?:公开)?实际控制人登记(?:接口返回|记录披露)的控制比例与链路，未作手工加总或乘积推算。",
        "控制比例及持股关系按公开披露列示。",
        controller_note,
    )
    controller_note = re.sub(
        r"样例演示实际控制人结构；真实查询时严格来自官方实际控制人.*?推算。",
        "控制比例及持股关系按公开披露列示。",
        controller_note,
    )
    source_limits = "；".join(counts.get("over_length_flags") or ["未收到来源上限提示"])
    source_limits = source_limits.replace(
        "对外投资图谱超长截断（上游标记）", "来源注明对外投资股权图谱仅显示部分记录。"
    ).replace("向上股东图谱超长截断（上游标记）", "来源注明向上股东图谱仅显示部分记录。")
    overview_rows = [
        ("目标企业全称", name, "主体工商登记名称"),
        ("统一社会信用代码", root.get("credit_code", "-"), "工商登记资料"),
        ("法定代表人", root.get("legal_rep", "-"), "工商登记资料"),
        ("注册资本 / 经营状态", f"{root.get('reg_capital', '-')} / {root.get('oper_status', '-')}", "工商登记资料"),
        ("实际控制人", ac.get("name", "-"), controller_note),
        ("控制人主体类型", ac.get("entity_type", "-"), "公开披露资料"),
        ("官方披露直接 / 累计控制比例", f"直接 {ac.get('direct_percent', '-')} / 累计 {ac.get('total_percent', '-')}", "按披露的控制比例列示"),
        ("股权关系查询范围", f"{source_mode}（向上最多 {counts.get('max_up_depth', 0)} 层，向下最多 {counts.get('max_down_depth', 0)} 层）", f"查询深度 {budget.get('configured_depth', 2)} 层，最低比例 {budget.get('min_ratio_pct', 10)}%"),
        ("各层查询结果", f"向上股东 {counts.get('upward_nodes', 0)} 个 / 对外投资主体 {counts.get('downward_nodes', 0)} 个", source_limits),
    ]
    risk_dual = report.get("risk_dual_track") if isinstance(report.get("risk_dual_track"), Mapping) else {}
    if risk_dual and (risk_dual.get("current_items") or risk_dual.get("historical_items")):
        cur_txt = "；".join(str(x.get("label") or "") for x in (risk_dual.get("current_items") or [])[:4]) or "查询范围内未见存续或近12个月的风险记录"
        hist_txt = "；".join(str(x.get("label") or "") for x in (risk_dual.get("historical_items") or [])[:4]) or "查询范围内未见12个月前的风险记录"
        overview_rows.append(("司法风险记录摘要", str(risk_dual.get("verdict") or "-"), f"日期分界：{risk_dual.get('cutoff_date', '-')}"))
        overview_rows.append(("当前存续 / 近12个月风险", cur_txt, "优先核验"))
        overview_rows.append(("历史已结 / 12个月前风险", hist_txt, "供了解历史情况"))
    bid_sum = core.get("bidding_summary") if isinstance(core.get("bidding_summary"), Mapping) else {}
    if bid_sum and (bid_sum.get("total") is not None or bid_sum.get("fetched")):
        total_text = f"总量 {bid_sum['total']} 条" if bid_sum.get("total") is not None else "总量未披露"
        if limit := (bid_sum.get("_pagination") or {}).get("source_window"):
            total_text = f"来源显示上限 {limit:,} 条，整体总量待核实"
        overview_rows.append((
            "主体公开招投标概况",
            f"{total_text}（已取得 {bid_sum.get('fetched', 0)} 条 / {bid_sum.get('pages_fetched', 0)} 页）",
            f"中标/候选 {bid_sum.get('win_count', 0)} 条，招标 {bid_sum.get('tender_count', 0)} 条；代表甲方：{bid_sum.get('top_buyers_display', '-')}",
        ))
    for idx, rdata in enumerate(overview_rows, start=6):
        for c, v in enumerate(rdata, 1):
            ws1.cell(row=idx, column=c, value=v)
    _style_grid(ws1, 5, 6, 5 + len(overview_rows), {1: 28, 2: 36, 3: 52}, wrap_cols={2, 3})

    if ac.get("paths"):
        pstart = 6 + len(overview_rows) + 1
        ws1.cell(row=pstart, column=1, value="二、实际控制人及各层持股关系").font = _SEC_FONT
        ws1.cell(row=pstart + 1, column=1, value="序号")
        ws1.cell(row=pstart + 1, column=2, value="控制路径")
        for idx, pstr in enumerate(ac["paths"], start=1):
            ws1.cell(row=pstart + 1 + idx, column=1, value=idx)
            ws1.cell(row=pstart + 1 + idx, column=2, value=_format_controller_path(pstr, root_name=name))
        _style_grid(ws1, pstart + 1, pstart + 2, pstart + 1 + len(ac["paths"]), {1: 12, 2: 88}, wrap_cols={2}, center_cols={1})
    ws1.freeze_panes = "A6"

    # Sheet 2: 向上股东多级穿透路径
    ws2 = wb.create_sheet("向上股东多级穿透路径")
    ws2.views.sheetView[0].showGridLines = True
    ws2["A1"] = f"{name} — 向上股东多级穿透路径"
    ws2["A1"].font = _TITLE_FONT
    ws2.merge_cells("A1:G1")
    for c, h in enumerate(["层级", "股东主体名称", "主体类型", "本层直接持股比例（原值）", "认缴/出资信息", "经营状态", "完整向上穿透路径"], 1):
        ws2.cell(row=2, column=c, value=h)
    up_paths = pen.get("upward_paths") or []
    r = 3
    for item in up_paths:
        vals = [f"L{item['level']}", item["entity"], item["entity_type"], item["direct_ratio_display"],
                item["capital"], item["status"], item["path"]]
        for c, v in enumerate(vals, 1):
            ws2.cell(row=r, column=c, value=v)
        r += 1
    if not up_paths:
        ws2.cell(row=3, column=2, value="暂无向上多级股东路径记录")
        r = 4
    _style_grid(ws2, 2, 3, r - 1, {1: 9, 2: 30, 3: 15, 4: 20, 5: 22, 6: 12, 7: 56},
                wrap_cols={2, 7}, center_cols={1, 3, 4, 6}, status_col=6)
    ws2.freeze_panes = "C3"
    ws2.auto_filter.ref = f"A2:G{r - 1}"

    # Sheet 3: 向下对外投资多级穿透
    ws3 = wb.create_sheet("向下对外投资多级穿透")
    ws3.views.sheetView[0].showGridLines = True
    ws3["A1"] = f"{name} — 向下对外投资多级穿透路径"
    ws3["A1"].font = _TITLE_FONT
    ws3.merge_cells("A1:H1")
    for c, h in enumerate(["层级", "被投资企业", "本层投资比例（原值）", "注册资本", "经营状态", "所属地区", "成立日期", "完整向下穿透路径"], 1):
        ws3.cell(row=2, column=c, value=h)
    dn_paths = pen.get("downward_paths") or []
    r3 = 3
    for item in dn_paths:
        vals = [f"L{item['level']}", item["entity"], item["direct_ratio_display"], item["capital"],
                item["status"], item["region"], item["found_time"], item["path"]]
        for c, v in enumerate(vals, 1):
            ws3.cell(row=r3, column=c, value=v)
        r3 += 1
    if not dn_paths:
        ws3.cell(row=3, column=2, value="暂无对外投资多级路径记录")
        r3 = 4
    _style_grid(ws3, 2, 3, r3 - 1, {1: 9, 2: 30, 3: 18, 4: 20, 5: 12, 6: 18, 7: 13, 8: 56},
                wrap_cols={2, 6, 8}, center_cols={1, 3, 5, 7}, status_col=5)
    ws3.freeze_panes = "C3"
    ws3.auto_filter.ref = f"A2:H{r3 - 1}"

    # Sheet 4: 董监高交叉任职与分支机构
    ws4 = wb.create_sheet("董监高交叉任职与分支机构")
    ws4.views.sheetView[0].showGridLines = True
    ws4["A1"] = f"{name} — 主要人员交叉任职与分支机构网络"
    ws4["A1"].font = _TITLE_FONT
    ws4.merge_cells("A1:F1")
    for c, h in enumerate(["姓名", "职位", "持股比例", "是否直接股东", "现任职企业数", "曾任职企业数"], 1):
        ws4.cell(row=2, column=c, value=h)
    execs = pen.get("executive_cross_links") or []
    r4 = 3
    for ex in execs:
        for c, k in enumerate(["姓名", "职位", "持股比例", "是否直接股东", "现任职企业数", "曾任职企业数"], 1):
            ws4.cell(row=r4, column=c, value=ex.get(k, "-"))
        r4 += 1
    if not execs:
        ws4.cell(row=3, column=1, value="暂无主要人员信息")
        r4 = 4
    _style_grid(ws4, 2, 3, r4 - 1, {1: 18, 2: 24, 3: 14, 4: 18, 5: 16, 6: 16}, center_cols={3, 4, 5, 6})

    b_start = r4 + 2
    ws4.cell(row=b_start - 1, column=1, value="分支机构明细").font = _SEC_FONT
    for c, h in enumerate(["分支机构", "成立日期", "负责人", "经营状态", "登记机关", "地址"], 1):
        ws4.cell(row=b_start, column=c, value=h)
    branches = core.get("branches") or []
    br = b_start + 1
    for b in branches:
        if not isinstance(b, Mapping):
            continue
        for c, k in enumerate(["分支机构", "成立日期", "负责人", "经营状态", "登记机关", "地址"], 1):
            ws4.cell(row=br, column=c, value=b.get(k, "-"))
        br += 1
    if br == b_start + 1:
        ws4.cell(row=br, column=1, value="暂无分支机构记录")
        br += 1
    _style_grid(ws4, b_start, b_start + 1, br - 1, {1: 30, 2: 14, 3: 14, 4: 14, 5: 22, 6: 38}, wrap_cols={1, 6}, status_col=4)

    # Sheet 5: 工商股东与证券持有人
    ws5 = wb.create_sheet("工商股东与证券持有人")
    ws5.views.sheetView[0].showGridLines = True
    ws5["A1"] = f"{name} — 工商登记股东与证券持有人对照表"
    ws5["A1"].font = _TITLE_FONT
    ws5.merge_cells("A1:E1")
    for c, h in enumerate(["数据口径", "股东名称", "股东类型/性质", "持股比例(原值)", "认缴/实缴/备注"], 1):
        ws5.cell(row=2, column=c, value=h)
    r5 = 3
    for h in core.get("holders") or []:
        if not isinstance(h, Mapping):
            continue
        for c, v in enumerate(["工商登记口径", h.get("股东名称", "-"), h.get("股东类型", "-"), h.get("持股比例", "-"), h.get("认缴/实缴", "-")], 1):
            ws5.cell(row=r5, column=c, value=v)
        r5 += 1
    for sh in core.get("shareholder_top") or []:
        if not isinstance(sh, Mapping):
            continue
        for c, v in enumerate(["证券持有人口径", sh.get("股东", "-"), "-", sh.get("持股比例", "-"), "按证券持有人名册单列"], 1):
            ws5.cell(row=r5, column=c, value=v)
        r5 += 1
    if r5 == 3:
        ws5.cell(row=3, column=2, value="暂无股东明细记录")
        r5 = 4
    _style_grid(ws5, 2, 3, r5 - 1, {1: 20, 2: 34, 3: 18, 4: 18, 5: 38}, wrap_cols={2, 5}, center_cols={1, 4})

    # Sheet 6: 循环持股与关联风险
    forensics = core.get("equity_forensics")
    if not isinstance(forensics, Mapping):
        forensics = build_equity_forensics(pen, core, dry_run=bool(report.get("data_source", {}).get("dry_run")))
    f_kpis = forensics.get("summary_kpis") or {}
    ds_enabled = (report.get("data_source") or {}).get("enabled_modules") or {}
    deep_on = bool(
        forensics.get("deep_probe_enabled")
        if "deep_probe_enabled" in forensics
        else ds_enabled.get("deep_probe_enabled", True)
    )
    ws6 = wb.create_sheet("循环持股与关联风险" if deep_on else "循环持股与非存续筛查")
    ws6.views.sheetView[0].showGridLines = True
    ws6["A1"] = (
        f"{name} — 集团股权、关联主体与投标记录"
        if deep_on
        else f"{name} — 集团股权结构排查（循环持股 · 非存续与零实缴筛查）"
    )
    ws6["A1"].font = _TITLE_FONT
    if deep_on:
        ws6["A2"] = str(forensics.get("methodology") or "依据公开登记信息及关联主体记录核对。").replace(
            "结合循环持股/空壳非存续筛查、司法记录与招采维度对核心子公司/法人股东穿透核查；仅展示客观工商、涉诉与标讯事实。",
            "核对主要子公司及法人股东的循环持股、经营状态、司法与公开招投标记录。",
        )
    else:
        ws6["A2"] = str(forensics.get("methodology") or "核对循环持股、非存续主体及股东实缴出资情况。")
    ws6["A2"].font = _MUTED_FONT
    ws6.merge_cells("A1:I1" if deep_on else "A1:F1")
    ws6.merge_cells("A2:I2" if deep_on else "A2:F2")

    ws6["A4"] = "一、股权及关联情况统计" if deep_on else "一、股权结构排查统计"
    ws6["A4"].font = _SEC_FONT
    if deep_on:
        kpi_headers = ["循环/交叉持股线索", "非存续或状态异常的被投资企业", "零实缴股东", "已核查关联方", "司法风险待核主体", "共同招标方数量", "备注"]
        kpi_row = [
            int(f_kpis.get("cycle_count") or 0),
            int(f_kpis.get("abnormal_or_revoked_subs") or 0),
            int(f_kpis.get("zero_paid_holders") or 0),
            int(f_kpis.get("probed_affiliates") or 0),
            int(f_kpis.get("contagion_alerts") or 0),
            int(f_kpis.get("shared_bid_buyers") or 0),
            "示例数据" if forensics.get("dry_run") else "本次查询结果",
        ]
        kpi_widths = {1: 18, 2: 18, 3: 15, 4: 20, 5: 18, 6: 18, 7: 22}
    else:
        kpi_headers = ["循环/交叉持股线索", "非存续或状态异常的被投资企业", "零实缴股东", "备注"]
        kpi_row = [
            int(f_kpis.get("cycle_count") or 0),
            int(f_kpis.get("abnormal_or_revoked_subs") or 0),
            int(f_kpis.get("zero_paid_holders") or 0),
            "示例数据" if forensics.get("dry_run") else "股权结构核验",
        ]
        kpi_widths = {1: 20, 2: 20, 3: 18, 4: 26}
    for c, h in enumerate(kpi_headers, 1):
        ws6.cell(row=5, column=c, value=h)
    for c, v in enumerate(kpi_row, 1):
        ws6.cell(row=6, column=c, value=v)
    _style_grid(ws6, 5, 6, 6, kpi_widths, center_cols=set(range(1, len(kpi_headers) + 1)))

    r6 = 8
    ws6.cell(row=r6, column=1, value="二、循环持股、非存续与出资情况").font = _SEC_FONT
    r6 += 1
    for c, h in enumerate(["风险/异常类型", "涉及主体", "关联或持股关系", "工商状态/表现", "关注级别", "核查依据"], 1):
        ws6.cell(row=r6, column=c, value=h)
    hr6 = r6
    r6 += 1
    anomaly_rows: list[list[Any]] = []
    for cl in (forensics.get("cycle_clues") or []):
        anomaly_rows.append([
            _safe_excel(cl.get("pattern") or "交叉持股线索"),
            _safe_excel(cl.get("entity") or "-"),
            "股东与投资关系重合",
            "存在循环或重合关系",
            _safe_excel(cl.get("severity") or "中关注"),
            _safe_excel(cl.get("detail") or "-"),
        ])
    for sh in (forensics.get("shell_and_anomaly_clues") or []):
        anomaly_rows.append([
            _safe_excel(sh.get("clue_type") or "出资/状态提示"),
            _safe_excel(sh.get("entity") or "-"),
            _safe_excel(sh.get("relation") or "-"),
            _safe_excel(sh.get("status") or "-"),
            _safe_excel(sh.get("severity") or "提示"),
            _safe_excel(sh.get("detail") or "-"),
        ])
    if anomaly_rows:
        for row_vals in anomaly_rows:
            for c, v in enumerate(row_vals, 1):
                ws6.cell(row=r6, column=c, value=v)
            r6 += 1
    else:
        ws6.cell(row=r6, column=2, value="本次查询未见循环或交叉持股、非存续被投资企业或零实缴股东记录")
        r6 += 1
    _style_grid(ws6, hr6, hr6 + 1, r6 - 1, {1: 22, 2: 28, 3: 22, 4: 18, 5: 14, 6: 46}, wrap_cols={2, 6}, center_cols={4, 5}, status_col=4)

    if deep_on:
        r6 += 1
        ws6.cell(row=r6, column=1, value="三、关联方司法及招投标记录").font = _SEC_FONT
        r6 += 1
        for c, h in enumerate(["关联主体", "股权关系", "持股比例", "经营状态", "司法风险等级", "存续或近12个月司法记录", "历史已结风险", "公开标讯数", "重合甲方单位"], 1):
            ws6.cell(row=r6, column=c, value=h)
        hr_mat = r6
        r6 += 1
        c_rows = forensics.get("contagion_matrix") or []
        if c_rows:
            for m in c_rows:
                vals = [
                    _safe_excel(m.get("name")),
                    _safe_excel(m.get("relation")),
                    _safe_excel(m.get("ratio")),
                    _safe_excel(m.get("status")),
                    _safe_excel(m.get("risk_level")),
                    _safe_excel(m.get("current_risk_flags") or m.get("risk_flags")),
                    _safe_excel(m.get("historical_risk_flags") or "-"),
                    (f"已采 {m.get('bid_fetched', 0):,} 条，显示上限 {m['bid_source_window']:,} 条"
                     if m.get("bid_source_window") else m.get("bid_total")),
                    _safe_excel(m.get("shared_buyers")),
                ]
                for c, v in enumerate(vals, 1):
                    ws6.cell(row=r6, column=c, value=v)
                r6 += 1
        else:
            ws6.cell(row=r6, column=2, value="本次查询未见关联方风险记录")
            r6 += 1
        _style_grid(ws6, hr_mat, hr_mat + 1, r6 - 1, {1: 28, 2: 18, 3: 12, 4: 12, 5: 15, 6: 28, 7: 26, 8: 12, 9: 34}, wrap_cols={1, 6, 7, 9}, center_cols={2, 3, 4, 5, 8}, status_col=4)

        syn_rows = forensics.get("group_bidding_synergy") or []
        if syn_rows:
            r6 += 1
            ws6.cell(row=r6, column=1, value="四、集团下属主体涉及的共同招标方").font = _SEC_FONT
            r6 += 1
            for c, h in enumerate(["重合招标方（甲方）", "涉及集团主体数", "涉及关联主体明细", "合规提示说明"], 1):
                ws6.cell(row=r6, column=c, value=h)
            hr_syn = r6
            r6 += 1
            for s in syn_rows:
                for c, v in enumerate([_safe_excel(s.get("buyer")), int(s.get("member_count") or 0), _safe_excel(s.get("group_members")), _safe_excel(s.get("note"))], 1):
                    ws6.cell(row=r6, column=c, value=v)
                r6 += 1
            _style_grid(ws6, hr_syn, hr_syn + 1, r6 - 1, {1: 30, 2: 16, 3: 38, 4: 44}, wrap_cols={1, 3, 4}, center_cols={2})

    ws6.freeze_panes = "B6"

    # Sheet 7 (optional): 双主体关联核查
    p_check = core.get("partner_relation_check") if isinstance(core.get("partner_relation_check"), Mapping) else {}
    if p_check.get("enabled"):
        ws7 = wb.create_sheet("双主体关联核查")
        ws7.views.sheetView[0].showGridLines = True
        ent_a = str(p_check.get("entity_a") or name)
        ent_b = str(p_check.get("entity_b") or "对比主体")
        ps = p_check.get("summary") or {}
        pp = p_check.get("partner_profile") or {}
        ws7["A1"] = f"双主体关联关系核查：{ent_a} vs {ent_b}"
        ws7["A1"].font = _TITLE_FONT
        ratio_note = "持股及出资比例按披露原值列示。间接持股比例以原始披露为准。" if p_check.get("ratio_discipline_note") else ""
        ws7["A2"] = f"{ps.get('verdict', '')} ｜ {ratio_note}"
        ws7["A2"].font = _MUTED_FONT
        ws7.merge_cells("A1:F1")
        ws7.merge_cells("A2:F2")

        ws7["A4"] = "一、双主体工商概况与实控人对照"
        ws7["A4"].font = _SEC_FONT
        for c, h in enumerate(["对照项", f"主体A：{ent_a}", f"主体B：{ent_b}", "比对结论"], 1):
            ws7.cell(row=5, column=c, value=_safe_excel(h))
        ac_cmp = p_check.get("actual_controller_compare") or {}
        cmp_overview = [
            ("统一社会信用代码", root.get("credit_code", "-"), pp.get("credit_code", "-"), "独立企业主体标识"),
            ("法定代表人", root.get("legal_rep", "-"), pp.get("legal_rep", "-"), "同为一人" if (root.get("legal_rep") not in (None, "", "-") and root.get("legal_rep") == pp.get("legal_rep")) else "不同"),
            ("注册资本 / 经营状态", f"{root.get('reg_capital', '-')} / {root.get('oper_status', '-')}", f"{pp.get('reg_capital', '-')} / {pp.get('oper_status', '-')}", "工商登记概况"),
            ("实际控制人（原值比例）", f"{ac_cmp.get('a_name', '-')}（{ac_cmp.get('a_percent', '-')}）", f"{ac_cmp.get('b_name', '-')}（{ac_cmp.get('b_percent', '-')}）", "共同实控人" if ac_cmp.get("is_same") else "未见共同实控人"),
        ]
        r7 = 6
        for row_vals in cmp_overview:
            for c, v in enumerate(row_vals, 1):
                ws7.cell(row=r7, column=c, value=_safe_excel(v))
            r7 += 1
        _style_grid(ws7, 5, 6, r7 - 1, {1: 24, 2: 34, 3: 34, 4: 26}, wrap_cols={2, 3, 4}, center_cols={4})

        # Section 2: 五维关联核查汇总
        r7 += 1
        ws7.cell(row=r7, column=1, value="二、关联关系汇总").font = _SEC_FONT
        r7 += 1
        for c, h in enumerate(["核查维度", "涉及数量", "详情摘要", "合规提示"], 1):
            ws7.cell(row=r7, column=c, value=h)
        hr_sum = r7
        r7 += 1
        for srow in (p_check.get("summary_rows") or []):
            for c, k in enumerate(["核查维度", "涉及数量", "详情摘要", "合规提示"], 1):
                ws7.cell(row=r7, column=c, value=_safe_excel(srow.get(k, "-")))
            r7 += 1
        if r7 == hr_sum + 1:
            ws7.cell(row=r7, column=2, value="暂无核查摘要")
            r7 += 1
        _style_grid(ws7, hr_sum, hr_sum + 1, r7 - 1, {1: 22, 2: 16, 3: 48, 4: 34}, wrap_cols={3, 4}, center_cols={2})

        # Section 3: 直接持股明细
        r7 += 1
        ws7.cell(row=r7, column=1, value="三、双方直接持股关系").font = _SEC_FONT
        r7 += 1
        for c, h in enumerate(["持股方向", "关联性质", "持股/出资比例(原值)", "数据口径来源"], 1):
            ws7.cell(row=r7, column=c, value=h)
        hr_dir = r7
        r7 += 1
        d_links = list(p_check.get("direct_shareholdings") or [])
        if d_links:
            for d in d_links:
                for c, v in enumerate([d.get("direction"), d.get("relation"), d.get("ratio_verbatim"), d.get("source")], 1):
                    ws7.cell(row=r7, column=c, value=_safe_excel(v))
                r7 += 1
        else:
            ws7.cell(row=r7, column=2, value="未检出双主体直接互相持股")
            r7 += 1
        _style_grid(ws7, hr_dir, hr_dir + 1, r7 - 1, {1: 34, 2: 28, 3: 20, 4: 26}, wrap_cols={1, 2}, center_cols={3})

        # Section 4: 共同股东明细
        r7 += 1
        ws7.cell(row=r7, column=1, value="四、共同股东核查明细（保留双方原值持股比例）").font = _SEC_FONT
        r7 += 1
        for c, h in enumerate(["共同股东名称", "股东类型", "对主体A持股比例(原值)", "对主体B持股比例(原值)", "性质标注与核查提示"], 1):
            ws7.cell(row=r7, column=c, value=h)
        hr_sh = r7
        r7 += 1
        s_holders = list(p_check.get("shared_shareholders") or [])
        if s_holders:
            for sh in s_holders:
                for c, v in enumerate([sh.get("shareholder"), sh.get("holder_type"), sh.get("a_ratio"), sh.get("b_ratio"), sh.get("note")], 1):
                    ws7.cell(row=r7, column=c, value=_safe_excel(v))
                r7 += 1
        else:
            ws7.cell(row=r7, column=2, value="当前股东名册未检出共同股东")
            r7 += 1
        _style_grid(ws7, hr_sh, hr_sh + 1, r7 - 1, {1: 34, 2: 16, 3: 20, 4: 20, 5: 38}, wrap_cols={1, 5}, center_cols={2, 3, 4})

        # Section 5: 共同对外投资明细
        r7 += 1
        ws7.cell(row=r7, column=1, value="五、共同对外投资 / 合资企业明细（保留双方原值出资比例）").font = _SEC_FONT
        r7 += 1
        for c, h in enumerate(["共同被投企业", "经营状态", "注册资本", "主体A出资比例(原值)", "主体B出资比例(原值)", "核查说明"], 1):
            ws7.cell(row=r7, column=c, value=h)
        hr_ci = r7
        r7 += 1
        c_invs = list(p_check.get("common_investments") or [])
        if c_invs:
            for ci in c_invs:
                for c, v in enumerate([ci.get("investee"), ci.get("status"), ci.get("capital"), ci.get("a_ratio"), ci.get("b_ratio"), ci.get("note")], 1):
                    ws7.cell(row=r7, column=c, value=_safe_excel(v))
                r7 += 1
        else:
            ws7.cell(row=r7, column=2, value="当前对外投资名册未检出共同投资企业")
            r7 += 1
        _style_grid(ws7, hr_ci, hr_ci + 1, r7 - 1, {1: 34, 2: 12, 3: 18, 4: 18, 5: 18, 6: 32}, wrap_cols={1, 6}, center_cols={2, 4, 5}, status_col=2)

        # Section 6: 董监高交叉任职明细
        r7 += 1
        ws7.cell(row=r7, column=1, value="六、董监高交叉任职核查明细").font = _SEC_FONT
        r7 += 1
        for c, h in enumerate(["姓名", "在主体A职务", "在主体B职务", "核查提示"], 1):
            ws7.cell(row=r7, column=c, value=h)
        hr_ex = r7
        r7 += 1
        c_execs = list(p_check.get("cross_executives") or [])
        if c_execs:
            for ce in c_execs:
                for c, v in enumerate([ce.get("person"), ce.get("a_position"), ce.get("b_position"), ce.get("note")], 1):
                    ws7.cell(row=r7, column=c, value=_safe_excel(v))
                r7 += 1
        else:
            ws7.cell(row=r7, column=2, value="当前主要人员名册未检出同名交叉任职")
            r7 += 1
        _style_grid(ws7, hr_ex, hr_ex + 1, r7 - 1, {1: 18, 2: 26, 3: 26, 4: 44}, wrap_cols={2, 3, 4}, center_cols={1})
        ws7.freeze_panes = "A6"

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)
    return output_path
