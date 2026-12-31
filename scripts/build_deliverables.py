#!/usr/bin/env python3
"""V3 Step 2 — Compile data.json (+ optional ai_insights.json) into confirmed deliverables.

V3 Deliverable Matrix for `enterprise-skill` (ALL scenarios: default/enterprise, conflict_check, portfolio):
  1. Institutional Word Report (.docx) with Navy cover, top Data Insights, 2x Retina figures & appendices
  2. Domain-Native Multi-Sheet Excel Workbook (.xlsx)
  3. Clean Structured Data Package (data.json)

Retired formats (`.html`, `.md`, `.pdf`, plus legacy `report.html` / `report.md`) are NOT generated
and are automatically purged from `output_dir` during compilation. `--pdf` is retained as a harmless
CLI compatibility no-op. Automatically executes `verify_gate.py` at completion.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import pathlib
import re
import sys
from typing import Any, Dict, List, Mapping, Optional

from common import json_dumps, print_json
from v2_visual_kit import sanitize_scope_copy
from verify_gate import verify_directory


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", str(name or "").strip()).strip("_")
    return (cleaned or "企业分析")[:40]


def _merge_ai_insights(payload: Dict[str, Any], insights: Mapping[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(payload)
    if isinstance(insights.get("data_insights"), list) and insights["data_insights"]:
        out["data_insights"] = list(insights["data_insights"])
        out["data_insights_source"] = "ai_override"
    ds = out.setdefault("data_source", {})
    exec_hl = insights.get("executive_highlights")
    if isinstance(exec_hl, list) and exec_hl:
        out["executive_highlights"] = [dict(c) for c in exec_hl if isinstance(c, Mapping) and c.get("body")][:4]
    if isinstance(insights.get("executive_summary"), list) and insights["executive_summary"]:
        out["executive_summary"] = [str(x) for x in insights["executive_summary"] if str(x).strip()]
    if isinstance(insights.get("insights"), list) and insights["insights"]:
        out["insights"] = [dict(x) for x in insights["insights"] if isinstance(x, Mapping)]
    if insights.get("summary"):
        out["summary"] = str(insights["summary"])
    ds["ai_insights_applied"] = True
    ds["ai_insights_at"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    return out


_LEGACY_REPORT_COPY = (
    ('结合循环持股/空壳非存续筛查、司法记录与招采维度对核心子公司/法人股东穿透核查；仅展示客观工商、涉诉与标讯事实。', '核对主要子公司和法人股东的持股、经营状态、司法及公开招投标记录。'),
    ('排查循环持股、零实缴/非存续异常主体、核心子公司司法风险传导及近12月/历史双轨分层', '核查循环持股、零实缴、非存续主体及主要子公司近期和历史司法记录'),
    ('表明集团在全国区域扩张中采用“独立法人子公司”架构隔离风险，而非分公司直营模式', '核对实际经营主体时还需查验合同或项目资料'),
    ('将高风险子公司列入集团并表风控监控名单，排查母公司连带担保敞口', '核实相关子公司司法记录目前的状态，以及母公司是否承担担保责任'),
    ('股权异常排查、关联风险传导与司法时效双轨', '股权异常、关联企业及司法记录'),
    ('参评主体司法风险时效双轨与履约核验', '参评主体司法记录与履约核验'),
    ('司法风险已完成近12个月与历史陈案双轨切分', '司法记录按是否仍有效及发生时间列示'),
    ('近12个月与历史陈案双轨切分', '近12个月及更早的司法记录'),
    ('当前风险 · 历史风险双轨', '当前与历史记录'),
    ('近12月/历史双轨分层', '按时间列示司法记录'),
    ('股权取证与关联风控总览', '股权核查及关联企业概况'),
    ('版图健康总览与司法双轨', '对外投资与司法记录'),
    ('参评主体档案与司法双轨', '参评主体档案与司法记录'),
    ('目标主体司法风险双轨', '目标企业近期及历史司法记录'),
    ('司法风险时效分层研判', '近期及历史司法记录摘要'),
    ('司法风险时效双轨', '近期及历史司法记录'),
    ('司法涉诉时效双轨', '近期及历史司法记录'),
    ('司法时效双轨体检', '司法记录核查'),
    ('司法时效双轨核查', '近期及历史司法记录核查'),
    ('拆分为当前存续/近12个月动态与12个月前历史档案双轨呈现', '分别列示当前存续情况、近12个月记录及更早的历史记录'),
    ('历史档案双轨呈现', '历史记录分别列示'),
    ('司法双轨切分边界', '司法记录的时间范围'),
    ('司法双轨交叉核验', '司法记录核对'),
    ('核心决策研判摘要', '主要发现'),
    ('档案与司法双轨', '工商档案与司法记录'),
    ('时效风控等级', '司法风险等级'),
    ('司法双轨结论', '司法记录摘要'),
    ('分支治理研判', '分支机构登记情况'),
    ('司法双轨口径', '司法记录的时间范围'),
    ('司法双轨记录', '近期及历史司法记录'),
    ('综合信用研判', '司法记录核查结果'),
    ('当前风险研判', '当前风险核查结果'),
    ('核心决策研判', '主要发现'),
    ('司法双轨', '司法记录'),
    ('信用研判', '司法风险核查结果'),
    ('司法风控', '司法记录'),
    ('综合研判', '核查结果'),
    ('核心研判', '主要发现'),
    ('研判说明', '核查说明'),
    ('高风险关注（存在当前存续或近12月实质红线风险）', '已查得当前或近12个月的高风险记录'),
    ('（高危红线）', ''),
    ('红灯直系关联对', '发现直接关联'),
    ('黄灯间接交叉对', '发现间接关联'),
    ('绿灯独立主体对', '未发现实质关联'),
    ('当前高危红线（失信/限高）', '当前失信与限高'),
    ('公开招投标 / 当前红线', '公开招投标 / 当前失信、限高'),
    ('P0 阻断红线', '直接关联核查'),
    ('黄灯审慎核查', '间接关联核查'),
    ('绿灯放行与托管隔离', '共同托管记录'),
    ('触发红灯直系关联：', '有以下直接关联线索：'),
    ('存在间接交叉纽带：', '有以下间接关联线索：'),
    ('红灯直系关联', '发现直接关联'),
    ('黄灯间接交叉', '发现间接关联'),
    ('绿灯独立主体', '未发现实质关联'),
    ('当前工商照面、实际控制人、四级向上股东、全量对外投资及董监高口径下未检出实质关联线索，可按独立市场主体正常放行。', '在已查工商登记、实际控制人、四级股东、对外投资及董监高记录中未发现实质关联，建议按常规流程复核。'),
    ('依据《中华人民共和国招标投标法实施条例》第三十四条（存在控股、管理关系或单位负责人同一性），双方不得参加同一标段投标或未划分标段的同一招标项目投标，须启动废标/回避阻断审查。', '建议根据《中华人民共和国招标投标法实施条例》第三十四条核实是否存在控股、管理关系或单位负责人为同一人。如有关情形得到确认，再按适用规则审查投标资格。'),
    ('存在共同对外投资或间接关联线索，不直接构成法定同一控制禁投；涉及联合采购或同标段评审时，建议要求双方签署独立投标与无利益冲突声明，并对共同投资标的关系作合规备案。', '涉及联合采购或同标段评审时，建议核对共同投资等关联线索，并要求双方出具独立投标及无利益冲突的书面说明。'),
    ('合规核查定位：本报告红/黄/绿灯分级用于招采围串标初筛与利益冲突尽调，涉及一票否决或废标处理时请结合投标人股权名册原件、一致行动协议及书面澄清材料终审确认。', '涉及投标资格或废标决定，应核对投标人股东名册原件、一致行动协议及书面澄清材料。'),
    ('公众证券托管席位自动隔离：针对上市公司常见的香港中央结算（HKSCC）、全国社保基金等公共托管/公募席位，系统已单独标识隔离，不触发红灯或黄灯关联预警。', '香港中央结算（HKSCC）、全国社保基金等共同名义持有记录单列，未计入实质共同股东。'),
    ('已自动与实质自然人/企业/合伙股东分栏展示并剔除出红/黄灯触发条件，防止误报围串标风险。', '名义托管与实质自然人、企业或合伙股东分别列示，未计入实质共同股东。'),
    ('须启动回避/否决核验', '建议复核是否存在参投限制'),
    ('须要求独立声明', '建议要求出具独立投标声明'),
    ('准入评审应以当期表现为准、避免历史陈案误杀', '准入评审应结合现有司法记录及履约资料复核'),
    ('已自动剥离', '另列'),
    ('公众证券托管席位干扰并完成司法风险当前态与历史态分层', '共同证券托管记录，并分别列示当前和历史司法记录'),
)


def _scrub_user_copy(obj: Any, *, key: str = "") -> Any:
    if key in (
        "mcp_server", "mcp_servers", "server", "server_name", "server_dir",
        "tool", "tools", "analysis_mode", "scenario_mode", "keywordType", "schema_version",
        "report_type", "domain", "kind", "path", "url",
        "grade_code", "ac_id", "entity_id", "human_id", "name_id", "sc_code",
    ):
        return obj
    if key == "products" and isinstance(obj, list):
        return [_scrub_user_copy(x) for x in obj]
    if isinstance(obj, str):
        # Captions and report text are updated without rewriting company names or raw records.
        if key not in ("name", "enterprise", "matchKeyword", "match_raw", "buyer", "short_name", "entity_a", "entity_b", "path"):
            obj = re.sub('检出 (\\d+) 组红灯直系关联', '\\1 组企业存在直接关联', obj)
            obj = re.sub('检出 (\\d+) 组黄灯间接交叉', '\\1 组企业存在间接关联线索', obj)
            obj = re.sub('(\\d+) 组绿灯独立主体 · 已剥离 (\\d+) 项公众托管席位干扰', '\\1 组企业未发现实质关联，另列 \\2 项共同托管记录', obj)
            obj = re.sub('本次核查共识别 (\\d+) 组绿灯独立主体；针对上市公司普遍存在的港股通/中央结算/社保等 (\\d+) 项公众名义持有人交集已自动隔离标注，避免将二级市场托管席位误判为围串标或一致行动人。', '在本次核查范围内，\\1 组企业未发现实质关联。港股通、中央结算和社保等共同名义持有人共 \\2 项，相关记录单列，未计入实质共同股东。', obj)
            obj = re.sub('检出红灯直系关联 (\\d+) 组、黄灯间接交叉 (\\d+) 组、绿灯独立主体 (\\d+) 组', '直接关联 \\1 组，间接关联 \\2 组，未发现实质关联 \\3 组', obj)
            for old, new in _LEGACY_REPORT_COPY:
                obj = obj.replace(old, new)
        elif key == "name" and obj in ("红灯直系关联", "黄灯间接交叉", "绿灯独立主体"):
            obj = {"红灯直系关联": "发现直接关联", "黄灯间接交叉": "发现间接关联", "绿灯独立主体": "未发现实质关联"}[obj]
        return sanitize_scope_copy(obj)
    if isinstance(obj, list):
        return [_scrub_user_copy(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _scrub_user_copy(v, key=str(k)) for k, v in obj.items()}
    return obj


def _clean_v2_bundle(payload: Mapping[str, Any]) -> Dict[str, Any]:
    out = _scrub_user_copy(copy.deepcopy(dict(payload)))
    out["schema_version"] = "v3"
    ds = out.setdefault("data_source", {})
    ds.pop("semantic_review", None)
    enabled = ds.get("enabled_modules") if isinstance(ds.get("enabled_modules"), Mapping) else {}
    ca = out.get("core_analysis") if isinstance(out.get("core_analysis"), dict) else {}
    forensics = ca.get("equity_forensics") if isinstance(ca.get("equity_forensics"), dict) else None
    if isinstance(forensics, dict):
        deep_on = bool(
            forensics.get("deep_probe_enabled")
            if "deep_probe_enabled" in forensics
            else enabled.get("deep_probe_enabled", True)
        )
        if not deep_on:
            forensics["deep_probe_enabled"] = False
            forensics["contagion_matrix"] = []
            forensics["group_bidding_synergy"] = []
            if isinstance(forensics.get("summary_kpis"), dict):
                for _k in ("probed_affiliates", "contagion_alerts", "shared_bid_buyers"):
                    forensics["summary_kpis"].pop(_k, None)
            forensics["methodology"] = "结合循环持股、空壳非存续及股东实缴出资情况进行股权结构筛查；仅展示客观工商登记事实。"
    for k in ("abstract", "summary"):
        if out.get(k):
            out[k] = sanitize_scope_copy(out[k])
    if isinstance(out.get("executive_summary"), list):
        out["executive_summary"] = [sanitize_scope_copy(x) for x in out["executive_summary"]]
    if isinstance(out.get("caliber"), dict) and out["caliber"].get("limit"):
        out["caliber"]["limit"] = sanitize_scope_copy(out["caliber"]["limit"])
    return out


def _purge_retired_files(out_dir: pathlib.Path, *, keep_paths: set[pathlib.Path]) -> None:
    """Remove all retired formats (.html, .md, .pdf) and any stale non-active office files in out_dir."""
    for legacy_name in ("report.html", "report.md"):
        leg = out_dir / legacy_name
        if leg.is_file():
            leg.unlink()
    for ext in ("*.html", "*.md", "*.pdf"):
        for fp in out_dir.glob(ext):
            if fp.is_file():
                fp.unlink()
    for ext in ("*.docx", "*.xlsx"):
        for fp in out_dir.glob(ext):
            if fp.is_file() and fp.resolve() not in keep_paths:
                fp.unlink()


def compile_deliverables(
    payload: Mapping[str, Any],
    output_dir: pathlib.Path,
    *,
    ai_insights: Optional[Mapping[str, Any]] = None,
    emit_pdf: bool = False,
) -> Dict[str, Any]:
    _ = emit_pdf  # Retained as harmless V3 CLI compatibility no-op (PDF retired in favor of Word .docx)
    _ndg_dir = str(pathlib.Path(__file__).resolve().parent)
    if _ndg_dir not in sys.path:
        sys.path.insert(0, _ndg_dir)
    from no_data_guard import abort_if_no_data as _abort_if_no_data
    _abort_if_no_data(payload, domain_slug="enterprise-skill", domain_label="企业股权穿透与关联排查")

    out_dir = pathlib.Path(output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    bundle = _clean_v2_bundle(payload)
    if isinstance(ai_insights, Mapping) and ai_insights:
        bundle = _merge_ai_insights(bundle, ai_insights)

    from equity_scenarios import apply_bidding_limits_to_snapshot
    from report_evidence import enrich_report
    apply_bidding_limits_to_snapshot(bundle)
    enrich_report(bundle, "enterprise")

    # Pre-compute structured one-sentence Data Insights so DOCX flow & data.json stay 100% in sync
    from data_insights_engine import build_data_insights as _build_di
    bundle["data_insights"] = _build_di(bundle)

    import compose_report as _domain_entry
    raw_deliverables = list(_domain_entry.generate_deliverables(bundle, out_dir) or [])

    # Keep ONLY confirmed V3 deliverables (.docx + .xlsx + data.json)
    deliverables: List[Dict[str, str]] = []
    keep_paths: set[pathlib.Path] = set()
    for item in raw_deliverables:
        p = pathlib.Path(str(item.get("path") or ""))
        if p.is_file() and p.suffix.lower() in (".docx", ".xlsx"):
            keep_paths.add(p.resolve())
            deliverables.append(dict(item))

    # Purge retired (.html, .md, .pdf) and any stale mismatched files from out_dir
    _purge_retired_files(out_dir, keep_paths=keep_paths)

    data_path = out_dir / "data.json"
    deliverables.append({"kind": "data_json", "title": "结构化分析数据包", "path": str(data_path)})
    bundle["deliverables"] = deliverables
    data_path.write_text(json_dumps(bundle, pretty=True), encoding="utf-8")

    # Apply institutional Word reading flow (top colored Data Insights + clean bottom Appendices, zero hygiene block)
    from report_layout_flow import apply_institutional_docx_flow as _apply_docx_flow
    for _dx_p in sorted(out_dir.glob("*.docx")):
        if _dx_p.is_file() and not _dx_p.name.startswith("~$"):
            _apply_docx_flow(_dx_p, bundle)

    from workbook_metric_sheet import add_workbook_metrics
    add_workbook_metrics(deliverables, bundle, sanitize_scope_copy=sanitize_scope_copy)

    from workbook_style import style_deliverables
    style_deliverables(deliverables, bundle)

    gate = verify_directory(out_dir)
    return {
        "ok": gate["ok"],
        "output_dir": str(out_dir),
        "ai_insights_applied": bool((bundle.get("data_source") or {}).get("ai_insights_applied")),
        "deliverables": deliverables,
        "verify_gate": gate,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="V3 Step 2: Compile data.json (+ optional ai_insights.json) into Word + Excel + data.json.")
    parser.add_argument("--input", required=True, help="Input data.json path")
    parser.add_argument("--insights", help="Optional ai_insights.json from host AI agent")
    parser.add_argument("--output-dir", required=True, help="Output directory")
    parser.add_argument("--pdf", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    payload = json.loads(pathlib.Path(args.input).expanduser().resolve().read_text(encoding="utf-8"))
    ai_ins = json.loads(pathlib.Path(args.insights).expanduser().resolve().read_text(encoding="utf-8")) if args.insights else None
    res = compile_deliverables(payload, pathlib.Path(args.output_dir), ai_insights=ai_ins, emit_pdf=args.pdf)
    print_json(res)
    if not res["ok"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
