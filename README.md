# QWE Reproducible Benchmarks (vs. Native Rust SQLite)

This repository contains **zero QWE source code**. It holds only three things so anyone can reproduce and audit the numbers on their own Windows x64 machine without trusting screenshots or Python driver bottlenecks:

1. [`bin/qwe-bench.exe`](bin/qwe-bench.exe) — Standalone compiled `--release` (`opt-level=3`, `lto=fat`, `codegen-units=1`) Rust benchmark binary linking QWE alongside **native C SQLite 3.51.3 compiled via `rusqlite` (`bundled`)** with prepared cached statements (`prepare_cached`) and zero Python driver overhead.
2. [`scripts/`](scripts/) — Clean runner script (`run_benchmarks.py`) that invokes `qwe-bench.exe`, checks cross-engine `SUM` and `GROUP BY` parity, and prints a Markdown report.
3. This `README.md`.

---

## What QWE Does

QWE is an embedded columnar + 128-bit key-indexed storage engine written in Rust from scratch with:
- SIMD-probed primary-key lookups (`u128` row keys) and contiguous dense numeric vectors (AVX2 sum scan).
- Optimistic Concurrency Control (OCC) for multi-threaded writes without a single global writer lock.
- ChaCha20-Poly1305 AEAD encrypted chunk/WAL persistence.
- **CoordFlow**, a left-to-right pipe query language (`from orders | join with users on user_ref | ...`), paired with a single-table SQL translator.

---

## Test Environment

Measured on AC power (3 measured trials after 1 warmup trial per workload; raw averages/medians printed live):

- **CPU**: `Intel(R) Core(TM) 7 240H`
- **Memory**: `24 GB DDR5-5200 MT/s`
- **Storage**: `PSENN001TA87QC0` (NVMe, measured `fsync` barrier: `0.19 ms` mean / `0.18 ms` p50 across 50 flushes)
- **OS**: `Windows 11 (AMD64)`
- **SQLite**: `SQLite 3.51.3` (`rusqlite` 0.39 native Rust, prepared cached statements; `SELECT 1` call floor = `25.1 ns/op` in `:memory:`, `25.0 ns/op` in WAL)

> **Why `rusqlite` matters:** Earlier Python `sqlite3` runs carried a `~2,367 ns/op` interpreter + driver floor on `SELECT 1`. Removing Python drops native SQLite `:memory:` point lookups down to `324 ns` p50 (`2.66M ops/s`), putting both engines on an apples-to-apples native-code footing.

---

## Head-to-Head Results (1,000,000 Rows, Native Rust)

| Workload | QWE (Rust) | SQLite `:memory:` (`rusqlite`) | SQLite WAL `NORMAL` (`rusqlite`) |
| :--- | ---: | ---: | ---: |
| **Point Lookup** (`p50` / ops/s, 200-op windows) | **224 ns** (`4,231,619/s`) | 324 ns (`2,659,315/s`) | 1,854 ns (`512,655/s`) |
| **1M Table Ingestion** | **4,170,275/s** (`239.9 ms`) | 3,467,468/s (`288.4 ms`) | 1,890,051/s (`529.4 ms`) |
| **Column `SUM(value)` Scan** (100 passes) | **0.7995 ms** | 21.1741 ms | 20.1311 ms |
| **`GROUP BY` (1,000 groups)** | **5.394 ms** | 160.566 ms | 258.171 ms |
| **Conditional `UPDATE ... WHERE`** (5,000 rows/pass) | **6.438 ms** | 19.253 ms | 54.370 ms |
| **8-Thread Un-fsynced Writes** | **2,604,619 Tx/s** | 428,549 Tx/s | 42,902 Tx/s |
| **Durable 1-Row Sync (`fsync`)** | **4,483.4 Tx/s** (`p50 0.20 ms`) | N/A | 4,149.7 Tx/s (`p50 0.21 ms`) |
| **AEAD Decrypt (64 KiB block)** | **45.0 us** (`1,392.6 MiB/s`) | N/A (plaintext) | N/A (plaintext) |

- Cross-engine `SUM(value)` matched identically at `749,999,250,000.00` across QWE, SQLite `:memory:`, and SQLite WAL; `GROUP BY` matched `1,000` groups everywhere.

## Persistent Encrypted Volume CoordFlow vs. Native Rust SQLite `:memory:` (100,000 Rows, `p50`)

QWE runs against an AEAD-encrypted persistent `.qwe` volume; SQLite runs completely volatile in `:memory:`:

| Workload | QWE (`p50`) | SQLite `:memory:` (`rusqlite` `p50`) | Ratio |
| :--- | ---: | ---: | ---: |
| **All-6 Window Kernels** (`\| lanes val` vs 6x `OVER()`) | **27.13 ms** | 145.54 ms | **5.36x QWE** |
| **FK Identity Join** (`REF` -> `key`) | **1.40 ms** | 2.05 ms | **1.46x QWE** |
| **Non-REF Equality Join** (indexed `sku`) | **4.57 ms** | 14.49 ms | **3.17x QWE** |
| **`UNION`** (`merge`) | **3.23 ms** | 16.77 ms | **5.19x QWE** |
| **`EXCEPT`** (`subtract`) | **3.21 ms** | 12.36 ms | **3.85x QWE** |
| **`INTERSECT`** (`common`) | **3.24 ms** | 20.59 ms | **6.35x QWE** |

---

## Where QWE Beats SQLite (All 13 Benchmarked Workloads)

1. **Multi-threaded un-fsynced writes (`2.60M Tx/s` vs `429k :memory:` / `42.9k WAL`)**: QWE scales with optimistic per-slot OCC (`6.08x` ahead of SQLite `:memory:` and `60.7x` ahead of SQLite on-disk WAL here) instead of serializing writers behind a single lock.
2. **Columnar `SUM` scan (`0.800 ms` vs `21.17 ms :memory:` / `20.13 ms WAL`)**: Dense f64 vectors with AVX2 beat row-oriented B-tree + VDBE bytecode scanning by `26.5x` (`:memory:`) and `25.2x` (`WAL`).
3. **`GROUP BY` & Bulk Conditional `UPDATE ... WHERE`**: Direct flat-slot lane aggregation (`5.394 ms` vs `160.57 ms :memory:` / `258.17 ms WAL` — `29.8x–47.9x` faster) and hoisted columnar predicate filtering + coordinate-direct chunk-batched OCC (`6.438 ms` vs `19.25 ms :memory:` / `54.37 ms WAL` — `3.0x–8.4x` faster) outperform SQLite in both volatile memory and WAL mode.
4. **Point lookups & 1M Ingestion (`224 ns` / `4.17M rows/s`)**: Beats native `rusqlite` SQLite `:memory:` (`324 ns` / `3.47M rows/s`) and WAL (`1,854 ns` / `1.89M rows/s`) even with the Python driver overhead completely removed.
5. **Single-barrier Durable Sync (`fsync`) (`4,483.4 Tx/s`, `p50 0.20 ms`)**: Single-flush WAL commit + stack-buffered AEAD audit logging edges out SQLite WAL `synchronous=FULL` (`4,149.7 Tx/s`, `p50 0.21 ms`) right near the NVMe hardware barrier (`0.18 ms` p50).
6. **Analytical multi-kernel pipelines on persistent encrypted storage**: `| lanes` computes all 6 window kernels in one sorted in-place pass (`5.36x` faster than SQLite `:memory:`), `| merge`/`subtract`/`common` execute in `3.21–3.24 ms` (`3.85x–6.35x` faster than SQLite `:memory:`), and batched chunk/ART joins lead by `1.46x–3.17x` even while paying persistent AEAD-encrypted volume overhead against volatile `:memory:`.

## Trade-offs & Scope Notes

1. **SQL breadth & ecosystem**: SQLite supports full ANSI SQL DDL/DML, `ALTER TABLE`, arbitrary multi-table SQL join expressions, subqueries, CTEs, triggers/views, and decades of bindings across every language. QWE translates single-table SQL `SELECT`/`INSERT`/`UPDATE`/`DELETE` and uses CoordFlow (`from t | ...`) for joins, groups, set operations, and window pipelines.
2. **Data size & workload assumptions**: The core benchmark models 4-column rows (`u32`, `f64`, two short strings) indexed by `u128` row keys; analytical set ops operate on `u128` primary-key identities. Always test against your own schema and access pattern using `bin/qwe-bench.exe`.
3. **Engine source visibility**: QWE's core storage engine source is kept out of this benchmark repository; the self-contained `--release` binary is provided so you can verify every number independently on your own hardware.

---

## Run It Yourself

No Rust toolchain or QWE source required for the binary:

```powershell
# 1. Core 1M comparative suite (QWE vs native Rust rusqlite bundled SQLite)
.\bin\qwe-bench.exe core --scale 1000000 --threads 8 --trials 3 --warmup 1

# 2. Persistent encrypted CoordFlow vs native Rust rusqlite (100k windows, joins, set ops)
.\bin\qwe-bench.exe analytical --scale 100000 --trials 3 --warmup 1

# 3. Run both suites + parity checks and print Markdown summary
py -3 .\scripts\run_benchmarks.py --scale 1000000 --analytical-scale 100000 --threads 8 --trials 3 --warmup 1
```
