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
- **Storage**: `PSENN001TA87QC0` (NVMe, measured `fsync` barrier: `0.22 ms` mean / `0.21 ms` p50 across 50 flushes)
- **OS**: `Windows 11 (AMD64)`
- **SQLite**: `SQLite 3.51.3` (`rusqlite` 0.39 native Rust, prepared cached statements; `SELECT 1` call floor = `25.0 ns/op` in `:memory:`, `26.1 ns/op` in WAL)

> **Why `rusqlite` matters:** Earlier Python `sqlite3` runs carried a `~2,367 ns/op` interpreter + driver floor on `SELECT 1`. Removing Python drops native SQLite `:memory:` point lookups down to `324 ns` p50 (`2.60M ops/s`), putting both engines on an apples-to-apples native-code footing.

---

## Head-to-Head Results (1,000,000 Rows, Native Rust)

| Workload | QWE (Rust) | SQLite `:memory:` (`rusqlite`) | SQLite WAL `NORMAL` (`rusqlite`) |
| :--- | ---: | ---: | ---: |
| **Point Lookup** (`p50` / ops/s, 200-op windows) | **257 ns** (`3,746,785/s`) | 324 ns (`2,601,445/s`) | 1,843 ns (`511,952/s`) |
| **1M Table Ingestion** | **3,961,675/s** (`252.9 ms`) | 3,427,197/s (`291.9 ms`) | 1,883,620/s (`531.1 ms`) |
| **Column `SUM(value)` Scan** (100 passes) | **0.8450 ms** | 21.4441 ms | 20.5397 ms |
| **`GROUP BY` (1,000 groups)** | **40.560 ms** | 165.680 ms | 263.939 ms |
| **Conditional `UPDATE ... WHERE`** (5,000 rows/pass) | **11.834 ms** | 19.506 ms | 55.812 ms |
| **8-Thread Un-fsynced Writes** | **2,559,782 Tx/s** | 440,574 Tx/s | 48,693 Tx/s |
| **Durable 1-Row Sync (`fsync`)** | **4,420.1 Tx/s** (`p50 0.21 ms`) | N/A | 4,153.7 Tx/s (`p50 0.22 ms`) |
| **AEAD Decrypt (64 KiB block)** | **45.1 us** (`1,387.6 MiB/s`) | N/A (plaintext) | N/A (plaintext) |

- Cross-engine `SUM(value)` matched identically at `749,999,250,000.00` across QWE, SQLite `:memory:`, and SQLite WAL; `GROUP BY` matched `1,000` groups everywhere.

## Persistent Encrypted Volume CoordFlow vs. Native Rust SQLite `:memory:` (100,000 Rows, `p50`)

QWE runs against an AEAD-encrypted persistent `.qwe` volume; SQLite runs completely volatile in `:memory:`:

| Workload | QWE (`p50`) | SQLite `:memory:` (`rusqlite` `p50`) | Ratio |
| :--- | ---: | ---: | ---: |
| **All-6 Window Kernels** (`\| lanes val` vs 6x `OVER()`) | **33.33 ms** | 151.69 ms | **4.55x QWE** |
| **FK Identity Join** (`REF` -> `key`) | **1.53 ms** | 2.08 ms | **1.36x QWE** |
| **Non-REF Equality Join** (indexed `sku`) | **10.65 ms** | 14.33 ms | **1.35x QWE** |
| **`UNION`** (`merge`) | **3.66 ms** | 16.64 ms | **4.55x QWE** |
| **`EXCEPT`** (`subtract`) | **3.40 ms** | 12.07 ms | **3.55x QWE** |
| **`INTERSECT`** (`common`) | **3.20 ms** | 20.22 ms | **6.32x QWE** |

---

## Where QWE Beats SQLite (All 13 Benchmarked Workloads)

1. **Multi-threaded un-fsynced writes (`2.56M Tx/s` vs `441k :memory:` / `48.7k WAL`)**: QWE scales with optimistic per-slot OCC (`5.8x` ahead of SQLite `:memory:` and `52.6x` ahead of SQLite on-disk WAL here) instead of serializing writers behind a single lock.
2. **Columnar `SUM` scan (`0.845 ms` vs `21.44 ms :memory:` / `20.54 ms WAL`)**: Dense f64 vectors with AVX2 beat row-oriented B-tree + VDBE bytecode scanning by `25.4x` (`:memory:`) and `24.3x` (`WAL`).
3. **`GROUP BY` & Bulk Conditional `UPDATE ... WHERE`**: Columnar aggregation (`40.56 ms` vs `165.68 ms :memory:` / `263.94 ms WAL`) and direct columnar predicate filtering + OCC (`11.83 ms` vs `19.51 ms :memory:` / `55.81 ms WAL`) beat SQLite in both volatile memory and WAL mode.
4. **Point lookups & 1M Ingestion (`257 ns` / `3.96M rows/s`)**: Beats native `rusqlite` SQLite `:memory:` (`324 ns` / `3.43M rows/s`) and WAL (`1,843 ns` / `1.88M rows/s`) even with the Python driver overhead completely removed.
5. **Single-barrier Durable Sync (`fsync`) (`4,420.1 Tx/s`, `p50 0.21 ms`)**: Single-flush WAL commit + batched AEAD audit accounting edges out SQLite WAL `synchronous=FULL` (`4,153.7 Tx/s`, `p50 0.22 ms`) right near the NVMe hardware barrier (`0.21 ms` p50).
6. **Analytical multi-kernel pipelines on persistent encrypted storage**: `| lanes` computes all 6 window kernels in one sorted pass (`4.55x` faster than SQLite `:memory:`), `| merge`/`subtract`/`common` execute in `3.20-3.66 ms` (`3.55x-6.32x` faster than SQLite `:memory:`), and joins lead even while paying persistent AEAD-encrypted volume overhead against volatile `:memory:`.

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
