#!/usr/bin/env python3
"""V2 Step 1 — Collect, clean & model domain data into clean data.json.

Unified V2 CLI entrypoint for `enterprise-skill` (works from any host workspace CWD).
Delegates real MCP collection + domain hygiene + L3/L4 forensics to `compose_report.py`,
never emits legacy V1 report.html / report.md or draft yellow banners, and
optionally invokes `build_deliverables.py` when `--build` is passed.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
from typing import List


def main() -> None:
    parser = argparse.ArgumentParser(
        description="V3 Step 1: Collect, clean & model data into data.json (pass-through domain flags supported).",
        add_help=True,
    )
    parser.add_argument("--output", help="Output data.json path")
    parser.add_argument("--output-dir", help="Output directory (writes data.json inside)")
    parser.add_argument("--mode", choices=("default", "conflict_check", "portfolio"), default="default", help="Analysis scenario mode")
    parser.add_argument("--entities", help="Comma-separated enterprise names for --mode conflict_check")
    parser.add_argument("--partner", help="Optional second enterprise full name for two-entity hidden relationship check")
    parser.add_argument("--max-bid-pages", type=int, default=None, help="Max bidding pages per entity (default 3 in conflict_check, otherwise 6)")
    parser.add_argument("--deep-bid-pages", type=int, help="主要主体公开标讯采集范围，每主体 1–20 页")
    parser.add_argument("--invest-max-pages", type=int, help="主要主体对外投资明细采集范围，每主体 1–100 页")
    parser.add_argument("--build", action="store_true", help="Compile the V3 deliverables for this mode immediately after collection")
    parser.add_argument("--pdf", action="store_true", help="Compatibility flag. V3 deliverables exclude standalone PDF.")
    args, passthrough = parser.parse_known_args()

    script_dir = pathlib.Path(__file__).resolve().parent
    collector = script_dir / 'compose_report.py'

    out_path = None
    if args.output:
        out_path = pathlib.Path(args.output).expanduser().resolve()
    elif args.output_dir:
        out_path = pathlib.Path(args.output_dir).expanduser().resolve() / "data.json"

    cmd: List[str] = [sys.executable, str(collector), *passthrough]
    if args.mode and args.mode != "default":
        cmd.extend(["--mode", args.mode])
    if args.entities:
        cmd.extend(["--entities", args.entities])
    if args.partner:
        cmd.extend(["--partner", args.partner])
    if args.max_bid_pages is not None:
        cmd.extend(["--max-bid-pages", str(args.max_bid_pages)])
    if args.deep_bid_pages is not None:
        cmd.extend(["--deep-bid-pages", str(args.deep_bid_pages)])
    if args.invest_max_pages is not None:
        cmd.extend(["--invest-max-pages", str(args.invest_max_pages)])
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        cmd.extend(["--output", str(out_path)])
    if "--no-deliverables" not in passthrough:
        cmd.append("--no-deliverables")

    # Keep structured output captured and show collection warnings as they happen.
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.exit(proc.returncode)

    if out_path is None:
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            data = None
        if not isinstance(data, dict) or not isinstance(data.get("data_source"), dict):
            sys.stdout.write(proc.stdout)
            return
    else:
        data = json.loads(out_path.read_text(encoding="utf-8"))

    # Strip any legacy semantic_review draft key & tag schema_version=v2
    data["schema_version"] = "v2"
    if isinstance(data.get("data_source"), dict):
        data["data_source"].pop("semantic_review", None)
    from report_evidence import enrich_report
    enrich_report(data, "enterprise")
    if out_path is None:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    sys.path.insert(0, str(script_dir)) if str(script_dir) not in sys.path else None

    from no_data_guard import abort_if_no_data as _abort_if_no_data

    _abort_if_no_data(data, domain_slug="enterprise-skill", domain_label="企业股权穿透与关联排查", is_dry_run=('--dry-run' in passthrough), cleanup_paths=[out_path] if out_path is not None else ())

    result = {
        "ok": True,
        "data_json": str(out_path),
        "subject": (data.get("subject") or {}).get("enterprise") or (data.get("subject") or {}).get("keywords") or (data.get("subject") or {}).get("matchKeyword"),
        "quality_report": (data.get("data_source") or {}).get("quality_report"),
    }
    if args.build:
        sys.path.insert(0, str(script_dir))
        from build_deliverables import compile_deliverables
        built = compile_deliverables(data, out_path.parent, emit_pdf=args.pdf)
        result["deliverables"] = built["deliverables"]
        result["verify_gate"] = built["verify_gate"]
        if not built["ok"]:
            print(json.dumps(result, ensure_ascii=False, indent=2))
            sys.exit(1)

    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
