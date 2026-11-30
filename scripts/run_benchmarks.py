#!/usr/bin/env python3
"""
End-to-end comparative benchmark runner:
  1. Invokes standalone Rust binary `bin/qwe-bench.exe` (QWE vs native Rust rusqlite)
  2. Cross-checks SUM / GROUP BY / cardinality parity between QWE and SQLite
  3. Prints an unfabricated Markdown report

Usage:
    py -3 scripts/run_benchmarks.py --scale 1000000 --threads 8 --trials 3 --warmup 1
"""

import argparse
import json
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_PATH = REPO_ROOT / "bin" / ("qwe-bench.exe" if platform.system() == "Windows" else "qwe-bench")


def get_system_hardware() -> Dict[str, str]:
    hw = {
        "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "python": sys.version.split()[0],
        "cpu": platform.processor() or "Unknown CPU",
        "ram": "Unknown",
        "disk": "Unknown",
    }
    if platform.system() == "Windows":
        try:
            hw["cpu"] = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor | Select-Object -First 1).Name"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip() or hw["cpu"]
        except Exception:
            pass
        try:
            ps_mem = (
                "$m = Get-CimInstance Win32_PhysicalMemory; "
                "$cap = [math]::Round(($m | Measure-Object -Property Capacity -Sum).Sum / 1GB); "
                "$f = $m | Select-Object -First 1; "
                "$spd = if ($f.ConfiguredClockSpeed) { $f.ConfiguredClockSpeed } else { $f.Speed }; "
                "Write-Output \"$cap GB DDR5-$spd MT/s\""
            )
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", ps_mem],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            if out:
                hw["ram"] = out
        except Exception:
            pass
        try:
            hw["disk"] = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_DiskDrive | Select-Object -First 1).Model"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip() or hw["disk"]
        except Exception:
            pass
    return hw


def run_json_cmd(cmd: list) -> Dict[str, Any]:
    cp = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
    return json.loads(cp.stdout)


def verify_parity(core: Dict[str, Any]) -> None:
    q_sum = core["qwe"]["agg_sum"]["mean"]
    s_mem_sum = core["sqlite_mem"]["agg_sum"]["mean"]
    s_wal_sum = core["sqlite_wal"]["agg_sum"]["mean"]
    for label, s_sum in [(":memory:", s_mem_sum), ("WAL", s_wal_sum)]:
        rel = abs(q_sum - s_sum) / max(abs(s_sum), 1.0)
        if rel > 1e-6:
            raise RuntimeError(f"QWE vs rusqlite ({label}) SUM mismatch: {q_sum} vs {s_sum}")

    if core["qwe"]["group_groups"] != core["sqlite_mem"]["group_groups"]:
        raise RuntimeError(
            f"GROUP BY cardinality mismatch: QWE={core['qwe']['group_groups']} vs SQLite={core['sqlite_mem']['group_groups']}"
        )


def render_markdown(
    hw: Dict[str, str],
    core: Dict[str, Any],
    analytical: Optional[Dict[str, Any]],
) -> str:
    q = core["qwe"]
    sm = core["sqlite_mem"]
    sw = core["sqlite_wal"]
    qd = core["qwe_durable_sync"]
    sd = core["sqlite_durable_sync"]
    b = core["barrier"]

    lines = [
        f"# Empirical Comparative Benchmark ({core['scale']:,} Rows)",
        "",
        "## Environment",
        f"- CPU: `{hw['cpu']}`",
        f"- Memory: `{hw['ram']}`",
        f"- Disk: `{hw['disk']}`",
        f"- OS: `{hw['os']}`",
        f"- SQLite Engine: `{sm['engine']}`",
        f"- Physical fsync barrier (`{b['iterations']}` flushes): mean `{b['latency_ms']['mean']:.2f} ms`, p50 `{b['latency_ms']['p50']:.2f} ms`",
        f"- Rust `rusqlite` `SELECT 1` floor: `{sm['floor_select1_mean_ns']['mean']:.1f} ns/op` (`:memory:`), `{sw['floor_select1_mean_ns']['mean']:.1f} ns/op` (WAL)",
        "",
        "## Core Workloads (Native Rust on Both Engines)",
        "",
        "| Workload | QWE (Rust) | SQLite :memory: (rusqlite) | SQLite WAL NORMAL (rusqlite) |",
        "| :--- | ---: | ---: | ---: |",
        f"| Point Lookup (p50 / mean ops/s) | {q['lookup_p50_ns']['mean']:.0f} ns ({q['lookup_qps']['mean']:,.0f}/s) | {sm['lookup_p50_ns']['mean']:.0f} ns ({sm['lookup_qps']['mean']:,.0f}/s) | {sw['lookup_p50_ns']['mean']:.0f} ns ({sw['lookup_qps']['mean']:,.0f}/s) |",
        f"| Table Ingestion | {q['ingest_tps']['mean']:,.0f}/s ({q['ingest_ms']['mean']:.1f} ms) | {sm['ingest_tps']['mean']:,.0f}/s ({sm['ingest_ms']['mean']:.1f} ms) | {sw['ingest_tps']['mean']:,.0f}/s ({sw['ingest_ms']['mean']:.1f} ms) |",
        f"| Column SUM(value) Scan | {q['agg_scan_ms']['mean']:.4f} ms | {sm['agg_scan_ms']['mean']:.4f} ms | {sw['agg_scan_ms']['mean']:.4f} ms |",
        f"| GROUP BY (1,000 groups) | {q['group_ms']['mean']:.3f} ms | {sm['group_ms']['mean']:.3f} ms | {sw['group_ms']['mean']:.3f} ms |",
        f"| UPDATE WHERE (5k rows) | {q['update_ms']['mean']:.3f} ms | {sm['update_ms']['mean']:.3f} ms | {sw['update_ms']['mean']:.3f} ms |",
        f"| {core['threads']}-Thread Un-fsynced Writes | {q['concur_tps']['mean']:,.0f} Tx/s | {sm['concur_tps']['mean']:,.0f} Tx/s | {sw['concur_tps']['mean']:,.0f} Tx/s |",
        f"| Durable 1-Row Sync (fsync) | {qd['tx_sec']['mean']:,.1f} Tx/s (p50 {qd['p50_ms']['mean']:.2f} ms) | — | {sd['tx_sec']['mean']:,.1f} Tx/s (p50 {sd['p50_ms']['mean']:.2f} ms) |",
        f"| AEAD Decrypt (64 KiB) | {q['aead_us']['mean']:.1f} us ({q['aead_mib_sec']['mean']:,.1f} MiB/s) | N/A | N/A |",
    ]

    if analytical is not None:
        w = analytical["windows"]
        j = analytical["joins"]
        s = analytical["setops"]
        lines.extend([
            "",
            f"## Persistent Encrypted Volume CoordFlow vs Native Rust rusqlite ({analytical['scale']:,} Rows)",
            "",
            "| Analytical Workload | QWE p50 (ms) | SQLite :memory: rusqlite p50 (ms) |",
            "| :--- | ---: | ---: |",
            f"| All-6 Window Kernels (`lanes` vs 6x `OVER()`) | {w['qwe_lanes_all6_ms']['p50']:.2f} | {w['sqlite_all6_ms']['p50']:.2f} |",
            f"| FK Identity Join (`REF` -> key) | {j['qwe_fk_join_ms']['p50']:.2f} | {j['sqlite_fk_join_ms']['p50']:.2f} |",
            f"| Non-REF Equality Join (indexed `sku`) | {j['qwe_xp_join_ms']['p50']:.2f} | {j['sqlite_xp_join_ms']['p50']:.2f} |",
            f"| `UNION` / `merge` | {s['qwe_union_ms']['p50']:.2f} | {s['sqlite_union_ms']['p50']:.2f} |",
            f"| `EXCEPT` / `subtract` | {s['qwe_except_ms']['p50']:.2f} | {s['sqlite_except_ms']['p50']:.2f} |",
            f"| `INTERSECT` / `common` | {s['qwe_intersect_ms']['p50']:.2f} | {s['sqlite_intersect_ms']['p50']:.2f} |",
        ])

    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run full QWE vs native Rust rusqlite benchmarks")
    parser.add_argument("--scale", type=int, default=1_000_000)
    parser.add_argument("--analytical-scale", type=int, default=100_000)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--skip-analytical", action="store_true")
    parser.add_argument("--json-out", type=str)
    parser.add_argument("--md-out", type=str)
    args = parser.parse_args()

    if not BIN_PATH.is_file():
        raise SystemExit(f"Compiled binary not found: {BIN_PATH}")

    hw = get_system_hardware()
    print(f"[*] Running {BIN_PATH.name} core (scale={args.scale:,}, threads={args.threads})...", file=sys.stderr)
    core = run_json_cmd([
        str(BIN_PATH), "core",
        "--scale", str(args.scale),
        "--threads", str(args.threads),
        "--trials", str(args.trials),
        "--warmup", str(args.warmup),
        "--json",
    ])

    analytical = None
    if not args.skip_analytical:
        print(f"[*] Running {BIN_PATH.name} analytical (scale={args.analytical_scale:,})...", file=sys.stderr)
        analytical = run_json_cmd([
            str(BIN_PATH), "analytical",
            "--scale", str(args.analytical_scale),
            "--trials", str(args.trials),
            "--warmup", str(args.warmup),
            "--json",
        ])

    verify_parity(core)
    md = render_markdown(hw, core, analytical)
    print(md)

    if args.json_out:
        payload = {"hardware": hw, "core": core, "analytical": analytical}
        Path(args.json_out).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    if args.md_out:
        Path(args.md_out).write_text(md, encoding="utf-8")


if __name__ == "__main__":
    main()
