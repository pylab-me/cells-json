# cells-json v0.4.1 — Performance engineering handoff

**Status: HOLD — v0.4.0 is the accepted production baseline.**  
**Handoff date:** 2026-12-01  
**Scope:** Preserve evidence, decisions and a bounded restart plan. This is not approval to optimize, change runtime semantics, bump the package version or publish v0.4.1.

## 1. Starting point

- Released baseline: [v0.4.0](https://github.com/pylab-me/cells-json/tree/v0.4.0), commit `983275efd6b5a89b407dcf483ac1f57a790200c9`.
- Historical comparison: [v0.3.3](https://github.com/pylab-me/cells-json/tree/v0.3.3), commit `7c7bd82016be7c15086e2ce02ea7b2ad14552ceb`.
- [PR #4](https://github.com/pylab-me/cells-json/pull/4): backend contracts, non-finite policy, performance experiments and accepted optimizations.
- [PR #5](https://github.com/pylab-me/cells-json/pull/5): v0.4.0 integration into main.
- [Historical benchmark branch](https://github.com/pylab-me/cells-json/tree/bench/non-finite-roi-20261201), frozen head `8fb2c00e8a452fcda8ea6318f915a36742aea896`. Do not merge or rebase this experiment history into production: it includes an intentionally unsafe collision-guard ablation, older runtime files and a workflow pinned to experimental commits.

The product is an orjson-first JSON adapter with a stdlib-shaped API and on-demand UniversalSerializer type conversion. Keep native engines responsible for encoding/decoding. Avoid redundant traversal, copies, retries and custom Python JSON encoders.

## 2. Evidence ledger

All linked runs below were checked against GitHub Actions; historical experiments are not measurements of the final v0.4.0 tag. Throughput is operations per second; peak memory is Python-traced allocation, not process RSS or total native memory.

| Run / job | Tested revision | Result / purpose |
|---|---|---|
| [46614769110 / 142528857153](https://github.com/pylab-me/cells-json/actions/runs/46614769110/job/142528857153) | `b1743fc` | SUCCESS: strict and streaming experiments; unchanged-sequence reuse reduced one measured streaming candidate's peak from 174.7 KiB in the earlier stage to 5.7 KiB in the later stage (native reference 5.0 KiB). Throughput varied. |
| [46624332812 / 142561956749](https://github.com/pylab-me/cells-json/actions/runs/46624332812/job/142561956749) | `1dcb18f` | FAILED: stale registered worktree, exit 128. Not a valid complete performance comparison. |
| [46639184325 / 142613558346](https://github.com/pylab-me/cells-json/actions/runs/46639184325/job/142613558346) | `197bf2b` | SUCCESS: product API baseline; identified small-call, Unicode ASCII escaping and collision-scan costs. |
| [46643405621 / 142628201644](https://github.com/pylab-me/cells-json/actions/runs/46643405621/job/142628201644) | `5e7f08a` | SUCCESS: independent P0 candidates; 64 workload/mode groups. |
| [46644722107 / 142632805890](https://github.com/pylab-me/cells-json/actions/runs/46644722107/job/142632805890) | `8fb2c00` | SUCCESS: refined Unicode and collision candidates, combined validation; 72 groups, 229 tests each for control and four production candidates. |
| [46663635100 / 142699811871](https://github.com/pylab-me/cells-json/actions/runs/46663635100/job/142699811871) | `1800905` | FAILED: Python 3.10 import after Ruff introduced PEP 695 syntax. Fixed with scoped UP047 suppression. |
| [46665160713](https://github.com/pylab-me/cells-json/actions/runs/46665160713) | `bdbce35` | SUCCESS: installed-wheel CI on Linux Python 3.14 and 3.10 and Windows Python 3.14. |
| [46666769499 / 142710751928](https://github.com/pylab-me/cells-json/actions/runs/46666769499/job/142710751928) | `983275e` | SUCCESS: final v0.4.0 tag regression benchmark against v0.3.3. [Report artifact](https://github.com/pylab-me/cells-json/actions/runs/46666769499/artifacts/15499365354). |

Detailed PR journals: [round 1](https://github.com/pylab-me/cells-json/pull/4#issuecomment-7310752202), [round 2](https://github.com/pylab-me/cells-json/pull/4#issuecomment-7310939463), [P0 retention](https://github.com/pylab-me/cells-json/pull/4#issuecomment-7312228047), [P1 scope and compatibility](https://github.com/pylab-me/cells-json/pull/4#issuecomment-7313943011).

## 3. Completed work — do not repeat

| Item | Decision | Evidence |
|---|---|---|
| P0-01 Unicode ASCII escaping | RETAINED | [303ea93](https://github.com/pylab-me/cells-json/commit/303ea936412c1bb9a433df52544deeceead8c196); refined native string escaping of safe runs; no full reparse. First attempt improved Unicode but regressed small ASCII calls; second attempt restored small-call performance. |
| P0-02 Default API fast path | RETAINED | [db38b1f](https://github.com/pylab-me/cells-json/commit/db38b1f04975c5430b407765e462f628aeaeb9ae); reduce dispatch overhead without changing non-default paths. |
| P0-03 Null-key collision detection | RETAINED | [519c4ef](https://github.com/pylab-me/cells-json/commit/519c4eff506508e0f1f8f96c01ad47ccb88b2a31); cheap necessary-token scan, first-member proof, full validation when uncertain. [Unsafe ablation](https://github.com/pylab-me/cells-json/commit/95afa801c1b95a385e60ce4c7c0b97221f904ce3) is diagnostic only and must never ship. |
| Native strict / low-memory streaming | RETAINED, further tuning HOLD | Native strict stdlib validation with delayed diagnostics; no repeated user callback; copy sequences only after first change. |
| Dependencies | RETAINED | [b5be58e](https://github.com/pylab-me/cells-json/commit/b5be58e1b2601bd0987c43a3776f66aada5c3189): consolidate optional dependency detection in `_dependencies.py`. |
| Indentation | RETAINED | [88ae470](https://github.com/pylab-me/cells-json/commit/88ae470ec5ecf946baf070e2b7dcc960e554b588): auto uses orjson for None/2, stdlib for other indentation; explicit orjson restrictions remain, except existing native-policy fallback. |
| Python floor | RETAINED | [bdbce35](https://github.com/pylab-me/cells-json/commit/bdbce3555904a15164a352c0f72aa6507c64a309): restore Python 3.10 TypeVar syntax without changing Ruff target. |
| Separators | HOLD / unchanged | Compact tuple supported; custom formatting needs stdlib (or existing applicable fallback). No post-encoding string replacements or separate automatic fallback. |
| Decode callbacks | HOLD / unchanged | `parse_float`, `parse_int`, `parse_constant`, `object_hook`, `object_pairs_hook` and custom decoder already available through explicit stdlib backend. No new UniversalDeserializer. |
| UniversalSerializer cache/handlers | HOLD | Existing type cache and native callback remain; no new abstraction without measured need. |

### P0 combined experiment (not final tag)

Round 2 used docker-runner-LHR-01, Python 3.14.10 and orjson 3.13.0. All timed production candidate outputs matched control; 206 ASCII helper cases per tested candidate and collision checks passed. Ratios are within that run, relative to the original PR control `f410090`; combined candidate `1e47c12`.

| Workload | Control | Combined | Ratio |
|---|---:|---:|---:|
| Small default dumps (ops/s) | 334244.8 | 486161.1 | 1.455x |
| Small loads str (us/op) | 2.14 | 1.10 | 1.943x throughput |
| Unicode records ASCII str (ops/s) | 246.0 | 845.9 | 3.439x |
| Unicode long ASCII str (ops/s) | 138.8 | 496.1 | 3.574x |
| Pandas ASCII str (us/op) | 1244.41 | 939.20 | 1.325x throughput |
| Separate null keys UTF-8 bytes (ops/s) | 2989.3 | 12435.0 | 4.160x |
| Non-first null keys UTF-8 bytes (ops/s) | 2890.3 | 5329.0 | 1.844x |

Unicode records traced peak: 846.9 -> 488.6 KiB; Unicode long: 2216.6 -> 1648.5 KiB. Native stdlib remained faster for default Unicode long (4814.3 ops/s), so do not claim universal speed superiority.

Unresolved noisy measurements: native_types ASCII bytes 7630.0 -> 4852.7 ops/s (control range 4859.1–7823.9; combined 4826.7–7672.0); numeric_tail UTF-8 bytes 6941.4 -> 6099.9 ops/s (5827.9–9266.4 vs 805.0–10254.0). Overlapping ranges suggest environmental variance but do not establish absence of regression. Final-tag benchmark did not cover these scenarios.

## 4. Final v0.4.0 release benchmark and stop decision

Run 46666769499 used GitHub-hosted Ubuntu, Python 3.14.10, orjson 3.13.0, median of five repeats, matched decoded output. It explicitly selected backend, ensure_ascii=False and compact separators for encoding tests. Streaming used UniversalSerializer.dump to a discarding sink with 20,000 floats. Strict rejection passed for both backends. Baseline strict policy is unavailable; do not calculate a version-to-version strict ratio.

| Backend / workload | v0.3.3 ops/s | v0.4.0 ops/s | Ratio | Peak KiB before / after | Disposition |
|---|---:|---:|---:|---:|---|
| orjson finite | 16112.8 | 16303.2 | 1.012x | 519.7 / 519.1 | CLOSE |
| orjson mixed | 3949.8 | 3987.9 | 1.010x | 165.7 / 165.2 | CLOSE |
| orjson non-finite | 120133.0 | 131422.6 | 1.094x | 262.9 / 262.2 | CLOSE |
| orjson large | 1707.9 | 1702.6 | 0.997x | 4183.9 / 4183.3 | CLOSE |
| stdlib finite | 2366.9 | 2335.6 | 0.987x | 14.5 / 14.4 | CLOSE |
| stdlib mixed | 1586.1 | 1561.5 | 0.984x | 42.6 / 42.6 | CLOSE |
| stdlib large | 218.0 | 211.1 | 0.968x | 132.9 / 132.8 | HOLD |
| stdlib streaming | 77.3 | 70.5 | 0.913x | 4.9 / 5.0 | HOLD |

CLOSE means no further tuning justified by present evidence, not proof of zero regression. Streaming lost approximately 8.8% throughput (12.94 -> 14.18 ms/op). The known structural cost is pre-write policy normalization and collision validation in `UniversalSerializer.dump` -> `_prepare_stdlib_encoding` -> `_normalize_null` before `iterencode`. v0.3.3 streamed directly without this policy guarantee. The full 8.8% has not been isolated as attributable to that traversal: runner variance and other changes may contribute.

Collision-guard enabled/disabled throughput ratios in the release run: finite 0.991x, mixed 0.963x, non-finite 0.962x, large 0.997x. These are workload-specific, not a universal maximum overhead. Strict orjson throughput on finite/mixed/large was 4815.1/662.3/507.4 ops/s; explicit strict policy has a legitimate extra validation cost.

**Stop decision:** retain v0.4.0, accept the known trade-off, do not reopen core optimization for small differences. Streaming must preserve pre-write collision rejection (empty output stream on collision), callback-once behavior, low-memory operation and non-finite semantics. Do not remove validation or replace native encoding just to recover 8.8%. Loop branch/index micro-optimizations were discussed; no reproducible local probe artifact or end-to-end candidate measurement is available to this handoff, so treat those as unverified ideas, not accepted evidence.

## 5. Restart protocol — only with maintainer approval

1. First reproduce the released baseline, not the older experimental control. Run v0.3.3 and v0.4.0 plus any candidate in the same environment, preferably self-hosted, with pinned dependency versions and alternating order. Report median and range, exact output/policy equivalence, latency, throughput and traced peak memory. Recheck streaming and the two noisy P0 cases. No arbitrary throughput gate.
2. Consider selectively porting `tests/benchmark_product.py` and `tests/benchmark_native.py` from the experiment branch after review; keep `benchmark_p0.py` and hardcoded candidate SHA workflow historical. Long-term benchmark inputs should be baseline/candidate refs, with isolated temporary worktrees and cleanup. No benchmark on every PR; manual/tag only. Do not change release workflows in this handoff.
3. If a real production workload demonstrates a material bottleneck, isolate it and try at most two independent experiments per hypothesis. Prioritize measurable reductions in existing work, not new generic dispatch/visitor/cache frameworks. Preserve output types, ASCII behavior, callback ordering/count and exceptions.
4. For streaming, compare finite and non-finite lists, nested mappings, literal/special null keys, custom callbacks, circular references and text streams. Assert no output on known pre-write collision. Retain copy-on-first-change and avoid whole-output materialization.
5. Only promote an independently validated candidate with positive ROI and unchanged correctness. If no such candidate emerges, leave the item HOLD. Do not add dependencies, fork Rust/orjson, introduce compatibility constraints, remove existing features or alter Python support without separate maintainer approval.

## 6. Handoff boundaries

- No implementation change is authorized by this handoff.
- No version bump, release, merge or experimental branch deletion.
- Final-tag product benchmark, native comparisons and focused streaming replication remain outstanding; do not claim final v0.4.0 was tested across all 72 P0 groups.
- Next agent should start with this file and the linked evidence, not rerun the complete historical search. Preserve PR journal and experimental history as the audit trail.
