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

### 1.1 Product positioning and ownership

The product is **orjson-first native execution, a Python stdlib-shaped public API, and on-demand UniversalSerializer type extension**. The intended adoption path is:

```python
# Before
import json

# After
from cells import json
```

Users should not need to learn backend differences to obtain performance for ordinary calls. This is a product direction, not a claim of complete stdlib compatibility; the explicit backend constraints in Section 4 still apply.

| Component | Responsibility |
|---|---|
| JSONAdapter | API compatibility, backend selection, parameter mapping and output/error contracts |
| orjson | Default native encoder and decoder |
| UniversalSerializer | On-demand conversion of non-native Python types, not a second encoder or a decoder |
| stdlib json | Native compatibility capabilities not provided by orjson |
| _dependencies.py | Third-party availability flags and module references only |
| Benchmark | Measure real public API value, not just auxiliary backend performance |

### 1.2 Historical source anchors

These identify the original handoff and experiments, not the baseline to check out for new measurements.

| Reference | Commit |
|---|---|
| Original dev/v0.4.0 base | `3578509454043c4dafb4e6618298f5b49b073ffc` |
| Option B: allow_nan fallback | `6b883a287eda22ec926829dc3b49110c2f00a0e6` |
| Native stdlib strict | `136492e42ef5b14a13250ce505658ff438d0aafc` |
| Original PR control | `f4100902f430d2f3199e2d0140ede6cbbf824783` |
| Product benchmark introduction | `1dcb18f0bca707386e99ad7817bf92dac73cb2f1` |
| Original product benchmark | `197bf2b5f9cf4855335058dd913b59beb9486579` |

Before any authorized work, re-read the actual PR HEAD, source and workflow; never overwrite newer maintainer commits or infer current behavior from an old conversation.

## 2. Engineering Principles

The following optimization principles have been established through multiple rounds of actual benchmarking in this project. They are standing engineering requirements, not merely a summary of the v0.4.0 experiments.

**The essence of high-performance Python is not to write more complex or elaborate Python code, but to minimize the work performed by the Python interpreter.**

**Do not traverse when traversal can be avoided; do not copy when copying can be avoided; if computation can be deferred until an exception occurs, do not perform it on the normal execution path.**

**Stop trying to make redundant computation more efficient. Eliminate redundant computation altogether.**

Specific requirements:

- Prefer native C/Rust capabilities.
- Prefer existing functions, Type Cache and Handler mechanisms.
- Select the backend and policy at the entry point whenever possible.
- Avoid repeated type checks and policy dispatch at every node.
- Avoid unnecessary Python object materialization.
- Do not increase the computational cost of frequent normal execution paths to accommodate extremely rare exceptional cases.
- Do not mistake fewer functions for higher execution efficiency.
- Do not introduce new generic Visitors, Policy Caches or complex runtime controllers unless benchmarks demonstrate an actual benefit.
- Do not reintroduce the generic `_convert_tree()` traversal structure, which previous experiments showed to have insufficient benefit.
- Do not change business contracts or impose usage restrictions that the user did not request merely to make tests pass.

Any additional restriction on the release process must provide more than three (i.e., at least four) clear, independent practical benefits. Otherwise, it must not be introduced.

This requirement must not be interpreted more broadly as a requirement to introduce new restrictions or validation gates in runtime code.

### Project-specific implications

- JSONAdapter must not become a second Python JSON encoder or decoder.
- Do not introduce a generic Fast Path Framework without benchmark-proven benefit.
- Never select a backend by catching an encoding failure and retrying; never silently discard meaningful parameters or re-execute user callbacks.
- Do not introduce arbitrary hard performance gates.

## 3. Evidence ledger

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

## 4. Completed work — do not repeat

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

### 4.1 Accepted runtime contracts and compatibility boundaries

- Public non-finite policies are `non_finite="null"` and `non_finite="error"`. Explicit non_finite takes precedence over allow_nan; allow_nan=False selects error, and allow_nan=True without override selects the stdlib native behavior before encoding, even for an explicitly requested orjson backend. Preserve str/bytes requirements; reject nonzero orjson-only option flags when fallback cannot represent them. Decode grammar follows the actual backend.
- Native stdlib strict encoding uses allow_nan=False rather than a full pre-validation traversal on its normal dumps path. On failure, reuse recorded callback results for delayed diagnostics; never invoke the user's callback again. The original handoff recorded strict mixed 327.4 -> 1035.1 ops/s (3.16x), strict mixed_builtin 243.3 -> 802.7 ops/s (3.30x), and streaming peak 174.7 -> 5.7 KiB (96.7% reduction; native 5.0 KiB). These belong to the historical strict/streaming experiment, not the final tag.
- Keep the original ensure_ascii default, BMP/non-BMP characters, surrogate pairs, emoji, escaped quotes, backslashes and control-character behavior. Do not mask the Unicode cost by changing the default to False or by reparsing all JSON. Avoid unnecessary bytes -> str -> bytes -> str conversions.
- Preserve the existing normalized null-key collision rejection. Cover ordinary string keys, None and literal "null", NaN/Infinity keys, nested mappings, mappings returned by default callbacks, long strings and numeric sequences. Any proposal to change that accepted semantic contract requires separate maintainer approval.
- `indent=None/2` uses the native orjson path in auto when available and otherwise applicable; other indentation values select stdlib in auto. Explicit orjson restrictions remain except for the pre-existing allow_nan fallback. Custom separators, custom cls and decoder callbacks are not general auto-fallback triggers. Preserve existing sort_keys, skipkeys and check_circular behavior; do not invent new restrictions. Keep prettify_json on safe_json_dumps.
- UniversalSerializer.default() remains a single-level conversion callback. Preserve its existing Type Cache and Handler design; no speculative new cache or homogeneous-input pre-scan. If future evidence justifies studying it, distinguish native engine handling, actual conversion and fixed adapter overhead across Decimal, UUID, datetime, Enum, Path, set, dataclass, NumPy, Pandas and custom objects.

### 4.2 Historical product baseline (before P0; reference only)

Source: [benchmark_product.py at 197bf2b](https://github.com/pylab-me/cells-json/blob/197bf2b5f9cf4855335058dd913b59beb9486579/tests/benchmark_product.py). Run 46639184325, docker-runner-LHR-01, Python 3.14.10, orjson 3.13.0, NumPy 2.5.5, Pandas 3.1.2, Linux 6.18.58-x64v3-xanmod1; 229 tests passed. The product harness covers dumps, loads, dump and load. The following source-handoff measurements are preserved to explain why P0 existed, not to require repeating the historical experiment.

| Default dumps workload (ops/s) | v0.3.3 | Pre-P0 control | Native stdlib | Native orjson + decode |
|---|---:|---:|---:|---:|
| Small API | 257380.3 | 343509.7 | 267878.5 | 1263835.8 |
| ASCII Records | 8863.4 | 8623.4 | 1900.1 | 9447.5 |
| Unicode Records | 250.4 | 249.3 | 1620.6 | 6408.6 |
| Unicode Long | 144.0 | 142.9 | 4947.5 | 8188.3 |
| Large Numeric | 1556.0 | 1567.3 | 153.4 | 1602.0 |
| Native Types | 8069.1 | 7651.4 | 572.2 | 8479.3 |
| Extended Types | 2014.5 | 1631.1 | 473.5 | 1151.4 |
| NumPy | 13993.9 | 14439.8 | 2239.1 | 15012.0 |
| Non-finite | 53630.5 | 57650.4 | n/a | 67384.6 |
| Pandas | 796.2 | 815.3 | 1123.5 | 1306.3 |

Native orjson UTF-8 output is only decoded-content equivalent to ASCII-escaped output; the extended-types native comparison uses a dataset-specific callback, not an identical universal conversion implementation.

Original bottleneck signals: small default dumps 2.91 us/op vs native orjson str 0.79; small loads 2.12 vs native 0.61 us/op. Unicode long UTF-8 bytes 10584.8 ops/s vs historical 19658.1 and native 20403.3; collision scan was suspected, then isolated in P0. Do not confuse these pre-P0 figures with the final release.

### 4.3 P0 combined experiment (not final tag)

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

## 5. Final v0.4.0 release benchmark and stop decision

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

## 6. Restart protocol — only with maintainer approval

1. **Use installed distributions, not historical Git worktrees, as the normal release baseline.** Select the latest maintainer-approved published stable version (currently intended to be 0.4.0), resolve and pin it from PyPI with `pip download --no-deps cells-json==<baseline_version>`, then install it into a clean isolated environment. Build and install the candidate wheel into a separate environment using the same Python and pinned backend dependencies; verify distribution version, import location and wheel hash. Use native stdlib and native orjson as additional references in the same environment where semantically comparable. v0.3.3 and earlier control commits are historical evidence, not mandatory reruns. PyPI availability of the intended version was not independently verified during this documentation revision; verify it when running the benchmark. If unavailable, use the verified released wheel for that version, explicitly recording provenance, or stop with a clear blocker. Never silently substitute source code or an unpinned latest package.
2. Consider selectively porting `tests/benchmark_product.py` and `tests/benchmark_native.py` after review; keep `benchmark_p0.py` and the hardcoded historical SHA workflow historical. A long-term benchmark should accept a published baseline version and a candidate wheel or source ref to build, not require old Git checkouts. No benchmark on every PR; manual/tag only. Do not change release workflows in this handoff.
3. If a real production workload demonstrates a material bottleneck, isolate it and try at most two independent experiments per hypothesis. Prioritize measurable reductions in existing work, not new generic dispatch/visitor/cache frameworks. Preserve output types, ASCII behavior, callback ordering/count and exceptions.
4. For streaming, compare finite and non-finite lists, nested mappings, literal/special null keys, custom callbacks, circular references and text streams. Assert no output on known pre-write collision. Retain copy-on-first-change and avoid whole-output materialization.
5. Only promote an independently validated candidate with positive ROI and unchanged correctness. If no such candidate emerges, leave the item HOLD. Do not add dependencies, fork Rust/orjson, introduce compatibility constraints, remove existing features or alter Python support without separate maintainer approval.

## 7. Benchmark methodology and execution contract

Three reference roles remain: native stdlib (benefit of replacing import), native orjson (cost of adaptation), and the installed approved stable cells-json release (incremental product improvement). The current candidate control is a pinned commit or wheel from the current PR, not the old v0.4.0 experimental control.

- Use identical inputs, distinguish decoded semantic equivalence from exact textual/byte equality, and validate correctness first. Separate str/bytes, ASCII-escaped/UTF-8, native/extended types and successful/failure paths. Do not report a fast exception as successful encoding throughput.
- Report median and observed range, latency, throughput and traced peak memory. Use us/op for small inputs, ops/s for large workloads, optionally MiB/s. tracemalloc is not RSS or total native allocation. Record environment, dependency versions, output mode, commit/wheel identity and all non-negligible regressions. Do not claim native orjson + UTF-8 decode performs ASCII escaping or treat different contracts as equivalent.
- Alternate control/candidate execution on the same Runner, using isolated interpreters/environments to prevent import contamination. Measure noisy streaming/native_types/numeric_tail cases only when relevant to an authorized investigation; do not require replaying the entire historical matrix or claim noise as a breakthrough.
- For future independent benchmark workflows, use exactly `runs-on: self-hosted`, not `[self-hosted, Linux]` (AND label matching); the self-hosted pool has no Windows Runner. Do not change production Delivery or its Windows compatibility checks.
- Use unique temporary directories and cleanup traps. When Git worktrees are needed for source-only experiments or building a candidate, use `mktemp -d "$RUNNER_TEMP/cells-json-bench-$label.XXXXXX"`, `git worktree add --detach "$source" "$ref"`, and `git worktree remove --force "$source"` on exit. The earlier failed run demonstrates why fixed persistent worktree paths are unsafe.

### Execution phases when explicitly resumed

| Phase | Action |
|---|---|
| A — Inspect | Re-read actual HEAD, implementation, benchmark scripts and workflow; verify pinned release baseline availability. |
| B — Isolate | One hypothesis per independently reviewable commit, dedicated benchmark branch, never mix experimental runtime changes into the formal PR. |
| C — Measure | Correctness first; measure before/after throughput, latency, memory, native retention and released-baseline delta, including unfavorable cases. At most two unsuccessful experiments per hypothesis; then record and stop. |
| D — Retain or revert | Promote only proven positive-ROI changes, independently reversible, preserving contracts. Discard failed changes and record why. |
| E — Compatibility | Only study separately approved capability or type-conversion improvements after core performance work; use existing mechanisms rather than a new framework. |

### Acceptance direction (not a new release gate)

The original success criteria continue to apply: remove the Python per-character Unicode bottleneck; reduce fixed small API cost; quantify and safely reduce collision detection overhead; avoid unnecessary default orjson regressions from compatibility changes; provide practical benefit from replacing import; preserve non-finite, strict, streaming and callback correctness; retain only proven improvements. The historical P0 results satisfy the first three for their tested workloads, not every release workload. Do not force new code to meet a numerical target.

**Optimize how Python exits JSON encoding, not how Python performs JSON encoding.**

## 8. Repository governance and handoff boundaries

- No implementation change is authorized by this handoff. Use PR #6 for authorized v0.4.1 follow-up; do not create additional formal PRs without need or approval. Preserve the independent experimental branch history; do not merge it.
- Keep semantic commit messages and the exact trailer `AI-assisted-by: ChatGPT (GPT-6.2)`. Log every experiment, result, failure and SHA in the PR journal. Never fabricate measurements or present projected numbers as measured results.
- Do not add meaningless unit tests, CI or runtime restrictions, unrelated documentation, or new document files without maintainer request; necessary updates belong in existing README, this approved handoff or the PR journal. Do not reopen workflow redesign, generic recursion controllers or Rust forks.
- No version bump, release, merge or experimental branch deletion.
- Final-tag product benchmark, native comparisons and focused streaming replication remain outstanding; do not claim final v0.4.0 was tested across all 72 P0 groups.
- Next agent should start with this file and the linked evidence, not rerun the complete historical search. Preserve PR journal and experimental history as the audit trail.
