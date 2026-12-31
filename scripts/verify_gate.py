#!/usr/bin/env python3
"""V3 Step 3 — Deliverable Quality Gate for `enterprise-skill`.

Enforces the confirmed V3 deliverable matrix across ALL `enterprise-skill` modes
(`default`/`enterprise`, `conflict_check`, `portfolio`):
  - REQUIRED on disk: `data.json`, `*.docx`, `*.xlsx`
  - RETIRED (MUST be absent): `*.html`, `*.md`, `*.pdf`, plus legacy `report.html` / `report.md`
  - Deep Word (.docx) verification: `docx_images >= 1`, `docx_tables >= 4`, colored `数据洞察`,
    `口径与边界`, `术语注释`, zero `数据问题发现以及处理方式`, zero raw `**` markdown markers,
    and zero MCP / Skill-meta / internal tier / forbidden-phrase leaks.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from typing import Any, Dict, List

from report_layout_flow import has_ordered_insight_copy

_VISIBLE_MCP_RE = re.compile(r"(?:\bMCP\b|[a-z]+(?:-[a-z]+)*-mcp-server)", re.I)


def _find_visible_mcp_leaks(text: str) -> List[str]:
    if not text or "mcp" not in text.lower():
        return []
    hits: List[str] = []
    for m in _VISIBLE_MCP_RE.finditer(text):
        s = max(0, m.start() - 10)
        e = min(len(text), m.end() + 12)
        frag = " ".join(text[s:e].split())
        if frag not in hits:
            hits.append(frag)
        if len(hits) >= 4:
            break
    return hits


_VISIBLE_SKILL_META_RE = re.compile(
    r"(?:智能模式识别|当前自动启用|自动路由依据|识别依据：自动识别"
    r"|\b[a-z]+(?:-[a-z]+)+-skill\b|本\s*Skill|专项\s*Skill"
    r"|--max-pages|--deep-probe|--sweep-top|china-geo\.json|无外链\s*CDN|回归审查工具"
    r"|公开接口(?:返回|不返回|不覆盖|原始)|接口返回|上游接口|未调用[^\n，。；]{0,16}接口|扩展接口|静态接口记录|登记接口返回|名录接口)",
    re.I,
)

_DRY_BODY_BADGE_RE = re.compile(
    r"(?:【样例(?:演练)?[^】]*】|[（(]样例(?:演练|数据|注销|返回值)?[）)]|[（(]离线样例[^）)]*[）)]|\[样例\])"
)

_DISABLED_DEEP_PHRASES = (
    "核心关联方司法风险传导",
    "集团关联风险传导",
    "集团同甲方招采协同",
    "集团联合招采",
    "同标协同核查",
    "关联主体风险传导",
    "关联方司法及招投标记录",
    "集团下属主体涉及的共同招标方",
    "循环持股与关联风险",
)


def _find_visible_skill_meta_leaks(text: str) -> List[str]:
    if not text:
        return []
    hits: List[str] = []
    for m in _VISIBLE_SKILL_META_RE.finditer(text):
        s = max(0, m.start() - 10)
        e = min(len(text), m.end() + 12)
        frag = " ".join(text[s:e].split())
        if frag not in hits:
            hits.append(frag)
        if len(hits) >= 4:
            break
    return hits


FORBIDDEN_PHRASES = (
    "MCP 回数质检与清洗",
    "回数质检与清洗",
    "MCP回数质检与清洗",
    "不能据此推断总体",
    "明细含未完整采集的来源",
    "数据草稿（待AI语义审校）",
    "严禁将样本金额",
    "V2 旗舰",
    "旗舰出版级",
    "出版级",
    "作战驾驶舱",
    "按需模块直隐",
    "未选即直隐",
    "零空壳",
    "严禁甩锅",
    "草稿黄条",
    "宿主 AI",
    "跨源核验",
    "跨源穿透",
    "上游开放标记",
    "-公开数据源",
    "AI 潜在机会",
    "AI 机会排雷",
    "多因子智能研判",
    "客户心智占位",
    "商业落地抓手",
)

_VISIBLE_TIER_LEAK_RE = re.compile(
    r"(?:(?:穿透|核验|核查|投资|股东|关联|风控|传导|取证)\s*[（(]L[1-4][)）]"
    r"|(?<![A-Za-z0-9/-])L[34](?![店层楼号铺室区座馆期门])(?=[\u4e00-\u9fff]{2}))"
)


def _find_visible_tier_leaks(text: str) -> List[str]:
    if not text:
        return []
    hits: List[str] = []
    for m in _VISIBLE_TIER_LEAK_RE.finditer(text):
        s = max(0, m.start() - 8)
        e = min(len(text), m.end() + 12)
        frag = " ".join(text[s:e].split())
        if frag not in hits:
            hits.append(frag)
        if len(hits) >= 4:
            break
    return hits


def _find_matches(rx: re.Pattern[str], text: str) -> List[str]:
    if not text:
        return []
    hits: List[str] = []
    for m in rx.finditer(text):
        s = max(0, m.start() - 10)
        e = min(len(text), m.end() + 12)
        frag = " ".join(text[s:e].split())
        if frag not in hits:
            hits.append(frag)
        if len(hits) >= 4:
            break
    return hits


def _mask_raw_titles(text: str, data: Dict[str, Any]) -> str:
    if not text or not data:
        return text
    titles: set[str] = set()
    subj = data.get("subject") or {}
    for k in ("enterprise", "matchKeyword", "match_raw", "partner"):
        v = subj.get(k)
        if isinstance(v, str) and len(v.strip()) >= 4:
            titles.add(v.strip())
    core = data.get("core_analysis") or {}
    for r in (core.get("bidding_summary") or {}).get("records") or []:
        if isinstance(r, dict):
            for k in ("title", "buyer"):
                v = r.get(k)
                if isinstance(v, str) and len(v.strip()) >= 4:
                    titles.add(v.strip())
    masked = text
    for t in sorted(titles, key=len, reverse=True):
        if t in masked:
            masked = masked.replace(t, " ")
    return masked


def _scan_core_sample_badges(obj: Any, path: str, hits: List[str]) -> None:
    if len(hits) >= 6:
        return
    if isinstance(obj, str):
        m = _DRY_BODY_BADGE_RE.search(obj)
        if m:
            hits.append(f"{path}:{m.group(0)}")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _scan_core_sample_badges(v, f"{path}.{k}", hits)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _scan_core_sample_badges(item, f"{path}[{idx}]", hits)


def _check_module_switch_and_sample_hygiene(
    data: Dict[str, Any],
    *,
    scenario_mode: str,
    deep_enabled: bool,
    docx_text: str,
    xlsx_text: str,
    xlsx_sheets: List[str],
    errors: List[str],
    checks: Dict[str, Any],
) -> None:
    switch_errs: List[str] = []
    sample_errs: List[str] = []
    core = data.get("core_analysis") or {}

    core_badge_hits: List[str] = []
    _scan_core_sample_badges(core, "core_analysis", core_badge_hits)
    _scan_core_sample_badges(data.get("risk_dual_track") or {}, "risk_dual_track", core_badge_hits)
    if core_badge_hits:
        sample_errs.append(f"data.json 业务记录混入样例徽章：{'；'.join(core_badge_hits[:4])}")
    for label, txt in (("Word 专报", docx_text), ("Excel 台账", xlsx_text)):
        if txt:
            hits = _find_matches(_DRY_BODY_BADGE_RE, txt)
            if hits:
                sample_errs.append(f"{label} 正文/表格残留演练伪业务徽章：{'；'.join(hits)}")

    if scenario_mode == "enterprise" and not deep_enabled:
        forensics = core.get("equity_forensics") or {}
        if isinstance(forensics, dict):
            if forensics.get("contagion_matrix"):
                switch_errs.append("data.json 已关闭深度核查但 equity_forensics.contagion_matrix 非空")
            if forensics.get("group_bidding_synergy"):
                switch_errs.append("data.json 已关闭深度核查但 equity_forensics.group_bidding_synergy 非空")
        if any(sn == "循环持股与关联风险" for sn in xlsx_sheets):
            switch_errs.append("Excel 已关闭深度核查但仍输出「循环持股与关联风险」工作表")
        for label, raw_txt in (("Word 专报", docx_text), ("Excel 台账", xlsx_text)):
            if not raw_txt:
                continue
            masked_txt = _mask_raw_titles(raw_txt, data)
            hits = [p for p in _DISABLED_DEEP_PHRASES if p in masked_txt]
            if hits:
                switch_errs.append(f"{label} 已关闭深度核查但残留关联传导/同标内容：{'、'.join(hits[:5])}")

    checks["module_switch_hygiene_ok"] = len(switch_errs) == 0
    checks["sample_fact_separation_ok"] = len(sample_errs) == 0
    for err in switch_errs + sample_errs:
        if err not in errors:
            errors.append(err)


def _resolve_mode(data: Dict[str, Any]) -> str:
    ds = data.get("data_source") or {}
    core = data.get("core_analysis") or {}
    raw = str(ds.get("scenario_mode") or core.get("scenario_mode") or "").strip().lower()
    if raw in ("conflict_check", "portfolio", "enterprise", "default"):
        return "enterprise" if raw in ("enterprise", "default") else raw
    if core.get("conflict_check"):
        return "conflict_check"
    if core.get("portfolio_audit"):
        return "portfolio"
    return "enterprise"


def verify_directory(out_dir: pathlib.Path, *, require_ai_insights: bool = False) -> Dict[str, Any]:
    out_dir = out_dir.expanduser().resolve()
    errors: List[str] = []
    warnings: List[str] = []
    checks: Dict[str, Any] = {}

    data_json = out_dir / "data.json"
    html_files = sorted(p for p in out_dir.glob("*.html") if p.is_file())
    md_files = sorted(p for p in out_dir.glob("*.md") if p.is_file())
    pdf_files = sorted(p for p in out_dir.glob("*.pdf") if p.is_file())
    xlsx_files = sorted(p for p in out_dir.glob("*.xlsx") if p.is_file() and not p.name.startswith("~$"))
    docx_files = sorted(p for p in out_dir.glob("*.docx") if p.is_file() and not p.name.startswith("~$"))
    pptx_files = sorted(p for p in out_dir.glob("*.pptx") if p.is_file() and not p.name.startswith("~$"))

    files_found = {
        "data_json": str(data_json) if data_json.is_file() else None,
        "docx": str(docx_files[0]) if docx_files else None,
        "xlsx": str(xlsx_files[0]) if xlsx_files else None,
        "html": [str(p) for p in html_files],
        "md": [str(p) for p in md_files],
        "pdf": [str(p) for p in pdf_files],
        "pptx": [str(p) for p in pptx_files],
    }

    # --- V3 Exact Presence & Absence Matrix (ALL enterprise-skill modes: Word + Excel + data.json) ---
    for req_k, label in (("data_json", "data.json"), ("docx", "Word 专报 (.docx)"), ("xlsx", "Excel 台账 (.xlsx)")):
        if not files_found[req_k]:
            errors.append(f"缺少 V3 必需交付物：{label}")

    if html_files:
        errors.append(f"存在已退场格式 HTML 文件（V3 仅交付 Word + Excel + data.json）：{', '.join(p.name for p in html_files)}")
    if md_files:
        errors.append(f"存在已退场格式 Markdown 文件（V3 不再交付 .md）：{', '.join(p.name for p in md_files)}")
    if pdf_files:
        errors.append(f"存在已退场格式 PDF 文件（V3 不再交付 .pdf）：{', '.join(p.name for p in pdf_files)}")

    data: Dict[str, Any] = {}
    is_dry = False
    scenario_mode = "enterprise"
    deep_enabled = True
    if data_json.is_file():
        data = json.loads(data_json.read_text(encoding="utf-8"))
        ds = data.get("data_source") or {}
        core = data.get("core_analysis") or {}
        is_dry = bool(ds.get("dry_run"))
        scenario_mode = _resolve_mode(data)
        enabled = ds.get("enabled_modules") or {}
        forensics = core.get("equity_forensics") if isinstance(core.get("equity_forensics"), dict) else {}
        deep_enabled = bool(
            forensics.get("deep_probe_enabled")
            if "deep_probe_enabled" in forensics
            else enabled.get("deep_probe_enabled", True)
        )
        checks["scenario_mode"] = scenario_mode
        checks["schema_version"] = data.get("schema_version") or "v3"
        checks["deep_probe_enabled"] = deep_enabled
        checks["ai_insights_applied"] = bool(ds.get("ai_insights_applied"))
        if require_ai_insights and not checks["ai_insights_applied"]:
            errors.append("未检测到宿主 AI 深度研判注入（ai_insights_applied=false）")
        # Verify data["deliverables"] does not reference retired formats
        delivs = data.get("deliverables") or []
        bad_delivs = [
            str(d.get("path") or "")
            for d in delivs
            if isinstance(d, dict) and pathlib.Path(str(d.get("path") or "")).suffix.lower() in (".html", ".md", ".pdf")
        ]
        if bad_delivs:
            errors.append(f"data.json 的 deliverables 清单仍引用已退场格式：{', '.join(bad_delivs)}")

    # --- Excel Verification ---
    x_joined = ""
    xlsx_sheets: List[str] = []
    if xlsx_files:
        try:
            import openpyxl
            wb = openpyxl.load_workbook(xlsx_files[0])
            xlsx_sheets = list(wb.sheetnames)
            checks["excel_sheets"] = len(wb.sheetnames)
            checks["excel_sheetnames"] = xlsx_sheets
            if len(wb.sheetnames) < 2:
                errors.append("Excel 工作表数量过少（须 ≥2 表）")
            x_parts = list(wb.sheetnames)
            for ws in wb.worksheets:
                for row in ws.iter_rows(values_only=True):
                    for cell in row:
                        if isinstance(cell, str):
                            x_parts.append(cell)
            x_joined = "\n".join(x_parts)
            if not is_dry and "样例演练" in x_joined:
                errors.append("Excel 台账残留演练占位文本（样例演练），与实采 data.json 不一致")
            mcp_leaks = _find_visible_mcp_leaks(x_joined)
            if mcp_leaks:
                errors.append(f"Excel 台账残留底层术语 MCP：{'；'.join(mcp_leaks)}")
            meta_leaks = _find_visible_skill_meta_leaks(x_joined)
            if meta_leaks:
                errors.append(f"Excel 台账残留 Skill 自述/工程元描述：{'；'.join(meta_leaks)}")
            tier_leaks = _find_visible_tier_leaks(x_joined)
            if tier_leaks:
                errors.append(f"Excel 台账残留内部层级标签：{'；'.join(tier_leaks)}")
            for bad in FORBIDDEN_PHRASES:
                if bad in x_joined:
                    errors.append(f"Excel 台账残留禁用文案：{bad}")
        except Exception as exc:
            errors.append(f"Excel 打开校验失败：{exc}")

    # --- Deep Word (.docx) Verification ---
    d_joined = ""
    if docx_files:
        try:
            import docx
            d = docx.Document(str(docx_files[0]))
            checks["docx_paragraphs"] = len(d.paragraphs)
            checks["docx_tables"] = len(d.tables)
            checks["docx_images"] = len(d.inline_shapes)

            if checks["docx_images"] < 1:
                errors.append(f"Word 专报缺少嵌入高清图表（docx_images={checks['docx_images']}，须 ≥1）")
            if checks["docx_tables"] < 4:
                errors.append(f"Word 专报结构化表格不足（docx_tables={checks['docx_tables']}，须 ≥4）")

            para_joined = "\n".join(
                [p.text for p in d.paragraphs if p.text]
                + [c.text for t in d.tables for r in t.rows for c in r.cells if c.text]
            )
            d_parts = [p.text for p in d.paragraphs if p.text]
            for tb in d.tables:
                for row in tb.rows:
                    for c in row.cells:
                        if c.text:
                            d_parts.append(c.text)
            d_joined = "\n".join(d_parts)

            from data_insights_engine import INSIGHTS_INSUFFICIENT_NOTICE

            has_dx_di = "数据洞察" in para_joined and (
                has_ordered_insight_copy(para_joined, data)
                or INSIGHTS_INSUFFICIENT_NOTICE in para_joined
            )
            checks["data_insights_docx_ok"] = has_dx_di
            if not has_dx_di:
                errors.append("Word 专报缺少「数据洞察」先事实后判断的条目")
            if "口径与边界" not in d_joined:
                errors.append("Word 专报缺少「口径与边界」附录")
            if "术语注释" not in d_joined:
                errors.append("Word 专报缺少「术语注释」附录")
            if "数据问题发现以及处理方式" in d_joined:
                errors.append("Word 专报可见正文残留已精简板块「数据问题发现以及处理方式」")
            if "**" in d_joined:
                errors.append("Word 专报残留未渲染的 Markdown 粗体符号（**）")
            if not is_dry and "样例演练" in d_joined:
                errors.append("Word 专报残留演练占位文本（样例演练），与实采 data.json 不一致")

            mcp_leaks = _find_visible_mcp_leaks(d_joined)
            if mcp_leaks:
                errors.append(f"Word 文档残留底层术语 MCP：{'；'.join(mcp_leaks)}")
            meta_leaks = _find_visible_skill_meta_leaks(d_joined)
            if meta_leaks:
                errors.append(f"Word 文档残留 Skill 自述/工程元描述：{'；'.join(meta_leaks)}")
            tier_leaks = _find_visible_tier_leaks(d_joined)
            if tier_leaks:
                errors.append(f"Word 文档残留内部层级标签：{'；'.join(tier_leaks)}")
            for bad in FORBIDDEN_PHRASES:
                if bad in d_joined:
                    errors.append(f"Word 文档残留禁用文案：{bad}")
        except Exception as exc:
            errors.append(f"Word DOCX 校验失败：{exc}")

    if data:
        _check_module_switch_and_sample_hygiene(
            data,
            scenario_mode=scenario_mode,
            deep_enabled=deep_enabled,
            docx_text=d_joined,
            xlsx_text=x_joined,
            xlsx_sheets=xlsx_sheets,
            errors=errors,
            checks=checks,
        )

    # Universal V3 30-point Word (.docx) + HTML JS hard-gate (cover, font, insights, appendices, zero leaks)
    _vg_scripts_dir = str(pathlib.Path(__file__).resolve().parent)
    if _vg_scripts_dir not in sys.path:
        sys.path.insert(0, _vg_scripts_dir)
    from report_layout_flow import enforce_v3_directory_quality
    enforce_v3_directory_quality(out_dir, checks, errors, files_map=files_found)

    return {
        "ok": len(errors) == 0,
        "dir": str(out_dir),
        "files": files_found,
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle_dir", nargs="?", help="V3 deliverable output directory (positional)")
    parser.add_argument("--dir", dest="dir_flag", help="V3 deliverable output directory (optional flag)")
    parser.add_argument("--require-ai-insights", action="store_true")
    args = parser.parse_args()
    target = args.dir_flag or args.bundle_dir
    if not target:
        parser.error("请提供交付物目录（位置参数 <bundle_dir> 或 --dir <bundle_dir>）")
    res = verify_directory(pathlib.Path(target), require_ai_insights=args.require_ai_insights)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if not res["ok"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
