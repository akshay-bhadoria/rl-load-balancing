"""
Multi-trial experiment runner for statistical rigor.

Runs the full experiment pipeline N times with fresh Docker state between each trial.
After all trials complete, aggregates results and outputs mean ± std for all metrics,
along with 95% confidence intervals and pairwise significance tests.

Usage:
  # Normal operation - 5 trials
  python experiments/scripts/run_multi_trial.py --trials 5 --requests 1000 --concurrency 16

  # Degradation - 5 trials with warmup
  python experiments/scripts/run_multi_trial.py --trials 5 --requests 5000 --concurrency 16 \
      --warmup-rl 1000 --degrade-service service-a \
      --degrade-latency 180 --degrade-jitter 60 --degrade-error-rate 0.15

  # Both scenarios in one run
  python experiments/scripts/run_multi_trial.py --trials 5 --run-both

  # Reproducible run with explicit seed
  python experiments/scripts/run_multi_trial.py --trials 5 --requests 1000 --seed 42
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from math import sqrt
from pathlib import Path
from statistics import mean, stdev


REPO_ROOT = Path(__file__).resolve().parents[2]
RUN_SCRIPT = REPO_ROOT / "experiments" / "scripts" / "run_full_report.py"
REPORTS_DIR = REPO_ROOT / "experiments" / "reports"

# Canonical strategy order for consistent output
CANONICAL_STRATEGY_ORDER = ["round-robin", "least-connections", "rl"]

# Maximum fraction of trials that can fail before aborting
MAX_FAILURE_RATE = 0.4


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run multiple experiment trials for statistical rigor.")
    parser.add_argument("--trials", type=int, default=5, help="Number of independent trials (default: 5)")
    parser.add_argument("--requests", type=int, default=1000, help="Requests per strategy per trial")
    parser.add_argument("--concurrency", type=int, default=16, help="Concurrent requests")
    parser.add_argument("--warmup-rl", type=int, default=0, help="RL warmup requests")
    parser.add_argument("--degrade-service", default="", help="Service to degrade")
    parser.add_argument("--degrade-latency", type=int, default=0, help="Override latency for degraded service")
    parser.add_argument("--degrade-jitter", type=int, default=0, help="Override jitter for degraded service")
    parser.add_argument("--degrade-error-rate", type=float, default=0.0, help="Override error rate for degraded service")
    parser.add_argument("--run-both", action="store_true", help="Run both normal and degradation scenarios")
    parser.add_argument("--compose-file", default="docker-compose.yml", help="Docker compose file")
    parser.add_argument("--seed", type=int, default=None, help="Base random seed for reproducibility (each trial gets seed + trial_num)")
    return parser.parse_args()


def restart_docker_fresh(compose_file: str) -> None:
    """Fully restart Docker environment with fresh state."""
    print("\n>>> Restarting Docker with fresh state...")
    subprocess.run(
        ["docker", "compose", "-f", compose_file, "down", "-v"],
        cwd=REPO_ROOT, check=True, capture_output=True,
    )
    subprocess.run(
        ["docker", "compose", "-f", compose_file, "up", "--build", "-d"],
        cwd=REPO_ROOT, check=True, capture_output=True,
    )
    # Poll gateway until responsive (no fixed sleep — purely health-check based)
    print(">>> Waiting for services to come up...")
    _poll_service("http://localhost:8080/routing/stats", label="gateway", timeout=120)
    _poll_service("http://localhost:8000/stats", label="rl-agent", timeout=60)
    # Verify end-to-end routing actually works (health endpoints can respond
    # before backend services accept connections)
    _verify_routing_ready("http://localhost:8080", timeout=60)
    print(">>> Services are up.\n")


def _poll_service(url: str, label: str, timeout: int = 120) -> None:
    """Poll a service URL until it responds, with a configurable timeout."""
    import urllib.request
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=3)
            return
        except Exception:
            time.sleep(2)
    print(f"  WARNING: {label} at {url} did not respond within {timeout}s")


def _verify_routing_ready(gateway_url: str, timeout: int = 60) -> None:
    """Send probe requests through the gateway until a real service name is returned.

    Health endpoints can respond before backend services accept connections.
    This ensures end-to-end routing actually works before measurements begin.
    """
    import urllib.request as _urllib
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            body = json.dumps({"payload": "readiness-probe"}).encode("utf-8")
            req = _urllib.Request(
                f"{gateway_url}/api?strategy=round-robin",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with _urllib.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read())
                service = data.get("service", "unknown")
                if service != "unknown":
                    return
        except Exception:
            pass
        time.sleep(2)
    print("  WARNING: End-to-end routing did not become ready within timeout")


def _seed_agent(seed: int) -> None:
    """Set the RL agent's random seed for reproducibility."""
    try:
        import urllib.request
        body = json.dumps({"seed": seed}).encode("utf-8")
        req = urllib.request.Request(
            "http://localhost:8000/seed",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=5)
    except Exception as e:
        print(f"  WARNING: Could not seed agent: {e}")


def run_single_trial(trial_num: int, label: str, args: argparse.Namespace,
                     is_degradation: bool = False) -> Path:
    """Run a single trial and return the path to its report.json."""
    trial_label = f"{label}-trial-{trial_num}"

    cmd = [
        sys.executable, str(RUN_SCRIPT),
        "--requests", str(args.requests),
        "--concurrency", str(args.concurrency),
        "--compose-file", args.compose_file,
        "--label", trial_label,
    ]

    # Pass seed to run_full_report.py for reproducible strategy ordering
    if args.seed is not None:
        trial_seed = args.seed + trial_num
        cmd += ["--seed", str(trial_seed)]

    if args.warmup_rl > 0 and is_degradation:
        cmd += ["--warmup-rl", str(args.warmup_rl)]

    if is_degradation and args.degrade_service:
        cmd += [
            "--degrade-service", args.degrade_service,
            "--degrade-latency", str(args.degrade_latency or 180),
            "--degrade-jitter", str(args.degrade_jitter or 60),
            "--degrade-error-rate", str(args.degrade_error_rate or 0.15),
            "--skip-compose-restart",  # We handle restarts ourselves
        ]

    print(f"  Running trial {trial_num}: {trial_label}")
    result = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True)

    if result.returncode != 0:
        print(f"  WARNING: Trial {trial_num} exited with code {result.returncode}")
        if result.stderr:
            print(f"  stderr: {result.stderr[:500]}")

    # Find the report.json
    report_path = REPORTS_DIR / trial_label / "report.json"
    if not report_path.exists():
        print(f"  ERROR: report.json not found at {report_path}")
        # Try to find it
        for p in REPORTS_DIR.glob(f"{trial_label}*/report.json"):
            report_path = p
            break

    return report_path


def extract_metrics(report_path: Path) -> dict:
    """Extract key metrics from a report.json file."""
    with open(report_path) as f:
        report = json.load(f)

    metrics = {}
    for strat_data in report.get("runs", []):
        strategy = strat_data["strategy"]
        raw_success_rate = strat_data.get("successRate", 0)
        # successRate from run_full_report.py is in 0-1 range; convert to percentage
        success_pct = raw_success_rate * 100 if raw_success_rate <= 1.0 else raw_success_rate
        metrics[strategy] = {
            "avg_latency": strat_data.get("averageLatencyMs", 0),
            "p95_latency": strat_data.get("p95LatencyMs", 0),
            "throughput": strat_data.get("throughputRps", 0),
            "success_rate": success_pct,
            "failures": strat_data.get("failureCount", 0),
            "service_selection": strat_data.get("serviceSelectionCounts", {}),
        }

    return metrics


def aggregate_trials(trial_metrics: list[dict]) -> dict:
    """Compute mean, std, and 95% CI across trials for each strategy and metric."""
    if not trial_metrics:
        return {}

    strategies = set()
    for tm in trial_metrics:
        strategies.update(tm.keys())

    agg = {}
    numeric_keys = ["avg_latency", "p95_latency", "throughput", "success_rate", "failures"]

    # Sort strategies in canonical order
    sorted_strategies = sorted(strategies, key=lambda s: CANONICAL_STRATEGY_ORDER.index(s) if s in CANONICAL_STRATEGY_ORDER else 999)

    for strategy in sorted_strategies:
        agg[strategy] = {}
        for key in numeric_keys:
            values = [tm[strategy][key] for tm in trial_metrics if strategy in tm and key in tm[strategy]]
            if values:
                n = len(values)
                m = mean(values)
                s = stdev(values) if n > 1 else 0.0
                # 95% CI using t-distribution approximation (1.96 for large n, conservative for small n)
                t_crit = {2: 12.706, 3: 4.303, 4: 3.182, 5: 2.776, 6: 2.571, 7: 2.447, 8: 2.365, 9: 2.306, 10: 2.262}.get(n, 1.96)
                ci_half = t_crit * s / sqrt(n) if n > 1 else 0.0
                agg[strategy][key] = {
                    "mean": round(m, 2),
                    "std": round(s, 2),
                    "ci95_low": round(m - ci_half, 2),
                    "ci95_high": round(m + ci_half, 2),
                    "n": n,
                    "values": [round(v, 2) for v in values],
                }

        # Aggregate service selection as percentages
        all_selections = [tm[strategy].get("service_selection", {}) for tm in trial_metrics if strategy in tm]
        if all_selections:
            all_services = set()
            for sel in all_selections:
                all_services.update(sel.keys())
            svc_agg = {}
            for svc in sorted(all_services):
                counts = [sel.get(svc, 0) for sel in all_selections]
                totals = [sum(sel.values()) for sel in all_selections]
                pcts = [c / t * 100 if t > 0 else 0 for c, t in zip(counts, totals)]
                svc_agg[svc] = {"mean_pct": round(mean(pcts), 1), "std_pct": round(stdev(pcts) if len(pcts) > 1 else 0, 1)}
            agg[strategy]["service_selection"] = svc_agg

    return agg


def compute_significance_tests(trial_metrics: list[dict]) -> dict:
    """Compute pairwise Welch's t-test between strategies for key metrics.

    Returns a dict of {metric: {pair: {t_stat, p_value, significant}}} for reporting.
    """
    if len(trial_metrics) < 2:
        return {}

    strategies = set()
    for tm in trial_metrics:
        strategies.update(tm.keys())

    sorted_strategies = sorted(strategies, key=lambda s: CANONICAL_STRATEGY_ORDER.index(s) if s in CANONICAL_STRATEGY_ORDER else 999)
    test_metrics = ["avg_latency", "p95_latency", "throughput", "success_rate"]
    results = {}

    for key in test_metrics:
        results[key] = {}
        for i, s1 in enumerate(sorted_strategies):
            for s2 in sorted_strategies[i + 1:]:
                vals1 = [tm[s1][key] for tm in trial_metrics if s1 in tm and key in tm[s1]]
                vals2 = [tm[s2][key] for tm in trial_metrics if s2 in tm and key in tm[s2]]
                if len(vals1) >= 2 and len(vals2) >= 2:
                    t_stat, p_value = _welch_t_test(vals1, vals2)
                    results[key][f"{s1} vs {s2}"] = {
                        "t_statistic": round(t_stat, 4),
                        "p_value": round(p_value, 6),
                        "significant_at_005": p_value < 0.05,
                        "significant_at_001": p_value < 0.01,
                    }

    return results


def _welch_t_test(x: list[float], y: list[float]) -> tuple[float, float]:
    """Compute Welch's t-test statistic and approximate p-value.

    Uses the Welch-Satterthwaite degrees-of-freedom approximation.
    p-value approximated via the regularized incomplete beta function.
    """
    n1, n2 = len(x), len(y)
    m1, m2 = mean(x), mean(y)
    v1 = stdev(x) ** 2 if n1 > 1 else 0.0
    v2 = stdev(y) ** 2 if n2 > 1 else 0.0

    se = sqrt(v1 / n1 + v2 / n2) if (v1 / n1 + v2 / n2) > 0 else 1e-10
    t_stat = (m1 - m2) / se

    # Welch-Satterthwaite degrees of freedom
    num = (v1 / n1 + v2 / n2) ** 2
    denom = (v1 / n1) ** 2 / max(n1 - 1, 1) + (v2 / n2) ** 2 / max(n2 - 1, 1)
    df = num / denom if denom > 0 else 1.0

    # Approximate two-tailed p-value using t-distribution
    p_value = _t_distribution_p_value(abs(t_stat), df)
    return t_stat, p_value


def _t_distribution_p_value(t: float, df: float) -> float:
    """Compute two-tailed p-value for t-distribution using scipy."""
    from scipy import stats
    return float(2 * stats.t.sf(t, df))


def print_results(agg: dict, scenario_name: str) -> None:
    """Pretty-print aggregated results with confidence intervals."""
    print(f"\n{'='*80}")
    print(f"  {scenario_name} — Aggregated Results")
    print(f"{'='*80}\n")

    # Use canonical ordering
    strategy_list = [s for s in CANONICAL_STRATEGY_ORDER if s in agg]
    strategy_list += [s for s in agg if s not in CANONICAL_STRATEGY_ORDER]

    header = f"{'Metric':<25}"
    for strategy in strategy_list:
        header += f"  {strategy:>25}"
    print(header)
    print("-" * (25 + 27 * len(strategy_list)))

    for key, label in [
        ("avg_latency", "Avg Latency (ms)"),
        ("p95_latency", "P95 Latency (ms)"),
        ("throughput", "Throughput (req/s)"),
        ("success_rate", "Success Rate (%)"),
        ("failures", "Failures"),
    ]:
        row = f"{label:<25}"
        for strategy in strategy_list:
            data = agg[strategy].get(key, {})
            m = data.get("mean", 0)
            s = data.get("std", 0)
            row += f"  {m:>8.1f} ± {s:<7.1f}   "
        print(row)

    # Print 95% CIs
    print()
    print("95% Confidence Intervals:")
    for key, label in [
        ("avg_latency", "Avg Latency"),
        ("p95_latency", "P95 Latency"),
        ("throughput", "Throughput"),
        ("success_rate", "Success Rate"),
    ]:
        row = f"  {label:<23}"
        for strategy in strategy_list:
            data = agg[strategy].get(key, {})
            lo = data.get("ci95_low", 0)
            hi = data.get("ci95_high", 0)
            row += f"  [{lo:>7.1f}, {hi:>7.1f}]   "
        print(row)

    print()
    print("Service Selection (% of traffic):")
    for strategy in strategy_list:
        svc_sel = agg[strategy].get("service_selection", {})
        parts = [f"{svc}: {d['mean_pct']:.1f}±{d['std_pct']:.1f}%" for svc, d in sorted(svc_sel.items())]
        print(f"  {strategy}: {', '.join(parts)}")
    print()


def print_significance_tests(sig_tests: dict, scenario_name: str) -> None:
    """Print pairwise significance test results."""
    if not sig_tests:
        return
    print(f"Statistical Significance Tests ({scenario_name}):")
    print("-" * 70)
    for metric, pairs in sig_tests.items():
        print(f"\n  {metric}:")
        for pair, result in pairs.items():
            sig_marker = "***" if result["significant_at_001"] else ("*" if result["significant_at_005"] else "n.s.")
            print(f"    {pair}: t={result['t_statistic']:.3f}, p={result['p_value']:.4f} {sig_marker}")
    print()


def main():
    args = parse_args()
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")

    scenarios = []

    if args.run_both:
        # Set default degradation parameters when --run-both is used
        if not args.degrade_service:
            args.degrade_service = "service-a"
        if not args.degrade_latency:
            args.degrade_latency = 180
        if not args.degrade_jitter:
            args.degrade_jitter = 60
        if not args.degrade_error_rate:
            args.degrade_error_rate = 0.15
        # Use --requests as the base count; default to 1000 if not specified
        normal_requests = args.requests
        degraded_requests = args.requests * 5 if args.requests == 1000 else args.requests
        normal_warmup = 0
        degraded_warmup = args.warmup_rl if args.warmup_rl > 0 else 1000
        scenarios.append(("normal", False, normal_requests, normal_warmup))
        scenarios.append(("degraded", True, degraded_requests, degraded_warmup))
        print(f"NOTE: --run-both mode using {normal_requests} requests (normal) and "
              f"{degraded_requests} requests (degraded)")
    elif args.degrade_service:
        scenarios.append(("degraded", True, args.requests, args.warmup_rl))
    else:
        scenarios.append(("normal", False, args.requests, 0))

    all_results = {}

    for scenario_name, is_degradation, req_count, warmup in scenarios:
        print(f"\n{'#'*70}")
        print(f"#  Scenario: {scenario_name.upper()} — {args.trials} trials × {req_count} requests")
        if args.seed is not None:
            print(f"#  Base seed: {args.seed}")
        print(f"{'#'*70}")

        # Save original values so we can restore after this scenario
        orig_requests = args.requests
        orig_warmup = args.warmup_rl

        # Set scenario-specific values
        args.requests = req_count
        args.warmup_rl = warmup

        trial_metrics = []
        trial_timings = []
        failed_trials = []

        for trial in range(1, args.trials + 1):
            print(f"\n--- Trial {trial}/{args.trials} ---")
            trial_start = time.time()

            # Seed the RL agent for this trial
            if args.seed is not None:
                trial_seed = args.seed + trial
                print(f"  Seeding RL agent with seed {trial_seed}")

            # Fresh Docker restart for each trial
            restart_docker_fresh(args.compose_file)

            # Seed the agent after Docker restart
            if args.seed is not None:
                _seed_agent(args.seed + trial)

            # If degradation, apply it after fresh restart
            if is_degradation and args.degrade_service:
                print(f">>> Applying degradation override: {args.degrade_service} → "
                      f"latency={args.degrade_latency}ms, jitter={args.degrade_jitter}ms, "
                      f"error_rate={args.degrade_error_rate}")
                override_dir = REPORTS_DIR / f"multi-{scenario_name}-{timestamp}"
                override_dir.mkdir(parents=True, exist_ok=True)
                override_path = override_dir / f"degradation-trial-{trial}.override.yml"

                override_content = "\n".join([
                    "services:",
                    f"  {args.degrade_service}:",
                    "    environment:",
                    f"      BASE_LATENCY_MS: {args.degrade_latency or 180}",
                    f"      JITTER_MS: {args.degrade_jitter or 60}",
                    f"      ERROR_RATE: {args.degrade_error_rate or 0.15}",
                    "",
                ])
                override_path.write_text(override_content)

                subprocess.run(
                    ["docker", "compose", "-f", args.compose_file, "-f", str(override_path), "up", "--build", "-d"],
                    cwd=REPO_ROOT, check=True, capture_output=True,
                )
                print(">>> Waiting for degraded services...")
                _poll_service("http://localhost:8080/routing/stats", label="gateway", timeout=120)

                # Verify degradation took effect
                verify_url = "http://localhost:8080/api?strategy=round-robin"
                print(">>> Verifying degradation with probe requests...")
                probe_latencies = []
                for _ in range(10):
                    try:
                        import urllib.request
                        import json as _json
                        start_t = time.time()
                        req = urllib.request.Request(
                            verify_url,
                            data=_json.dumps({"payload": "probe"}).encode(),
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            body = _json.loads(resp.read())
                            elapsed = (time.time() - start_t) * 1000
                            svc = body.get("service", "?")
                            lat = body.get("latencyMs", elapsed)
                            probe_latencies.append((svc, float(lat)))
                    except Exception:
                        probe_latencies.append(("error", 0))
                degraded_svc_probes = [lat for svc, lat in probe_latencies if svc == args.degrade_service]
                if degraded_svc_probes:
                    avg_probe = sum(degraded_svc_probes) / len(degraded_svc_probes)
                    print(f">>> Degradation check: {args.degrade_service} avg probe latency = {avg_probe:.0f}ms "
                          f"(expected ~{args.degrade_latency}ms) — "
                          f"{'OK' if avg_probe > args.degrade_latency * 0.5 else 'WARNING: degradation may not have applied!'}")
                else:
                    print(f">>> Degradation check: no probes hit {args.degrade_service} (round-robin sent to: "
                          f"{[svc for svc, _ in probe_latencies]})")

            # Run trial
            label = f"multi-{scenario_name}-{timestamp}"
            report_path = run_single_trial(trial, label, args, is_degradation)
            trial_elapsed = time.time() - trial_start

            if report_path.exists():
                try:
                    metrics = extract_metrics(report_path)
                    trial_metrics.append(metrics)
                    trial_timings.append(round(trial_elapsed, 1))
                    print(f"  ✓ Trial {trial} complete in {trial_elapsed:.1f}s. Metrics extracted.")
                except Exception as e:
                    print(f"  ✗ Trial {trial} failed to parse: {e}")
                    failed_trials.append({"trial": trial, "reason": f"parse error: {e}", "elapsed": trial_elapsed})
            else:
                print(f"  ✗ Trial {trial} — report not found at {report_path}")
                failed_trials.append({"trial": trial, "reason": "report not found", "elapsed": trial_elapsed})

            # Check if we've exceeded the failure threshold
            total_attempted = trial
            total_failed = len(failed_trials)
            if total_failed > 0 and total_failed / total_attempted > MAX_FAILURE_RATE and total_attempted >= 3:
                print(f"\n  ABORTING: {total_failed}/{total_attempted} trials failed "
                      f"({total_failed/total_attempted:.0%} > {MAX_FAILURE_RATE:.0%} threshold)")
                break

        # Restore original values
        args.requests = orig_requests
        args.warmup_rl = orig_warmup

        # Report on failures
        if failed_trials:
            print(f"\n  WARNING: {len(failed_trials)}/{args.trials} trials failed:")
            for ft in failed_trials:
                print(f"    Trial {ft['trial']}: {ft['reason']}")

        # Aggregate
        if trial_metrics:
            agg = aggregate_trials(trial_metrics)
            sig_tests = compute_significance_tests(trial_metrics)
            all_results[scenario_name] = {
                "aggregated": agg,
                "significance_tests": sig_tests,
                "trial_count": len(trial_metrics),
                "failed_trial_count": len(failed_trials),
                "failed_trials": failed_trials,
                "trial_timings_seconds": trial_timings,
                "individual_trials": trial_metrics,
                "seed": args.seed,
            }
            print_results(agg, scenario_name)
            print_significance_tests(sig_tests, scenario_name)
        else:
            print(f"\n  ERROR: No successful trials for scenario '{scenario_name}'")

    # Save aggregated results
    flat_results = {}
    for scenario_name, data in all_results.items():
        agg = data["aggregated"]
        flat_results[scenario_name] = {
            "trial_count": data["trial_count"],
            "failed_trial_count": data["failed_trial_count"],
            "seed": data["seed"],
            "trial_timings_seconds": data["trial_timings_seconds"],
            "strategies": {
                strategy: {
                    k: {"mean": v["mean"], "std": v["std"], "ci95_low": v["ci95_low"], "ci95_high": v["ci95_high"], "n": v["n"]}
                    for k, v in metrics.items()
                    if k != "service_selection" and isinstance(v, dict) and "mean" in v
                }
                for strategy, metrics in agg.items()
            },
            "significance_tests": data["significance_tests"],
        }
        # Include service selection in flat output
        for strategy, metrics in agg.items():
            if "service_selection" in metrics:
                flat_results[scenario_name]["strategies"][strategy]["service_selection"] = metrics["service_selection"]

    output_path = REPORTS_DIR / f"multi-trial-{timestamp}" / "aggregated_results.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w") as f:
        json.dump(flat_results, f, indent=2)
    print(f"\nAggregated results saved to: {output_path}")

    # Print summary for copy-paste into paper
    print(f"\n{'='*80}")
    print("  PAPER-READY SUMMARY (mean ± std, [95% CI])")
    print(f"{'='*80}")
    for scenario_name, data in all_results.items():
        agg = data["aggregated"]
        n = data["trial_count"]
        n_failed = data["failed_trial_count"]
        seed_info = f", seed={data['seed']}" if data["seed"] is not None else ""
        failure_note = f", {n_failed} failed" if n_failed > 0 else ""
        print(f"\n{scenario_name.upper()} ({n} trials{failure_note}{seed_info}):")

        # Print in canonical order
        strategy_list = [s for s in CANONICAL_STRATEGY_ORDER if s in agg]
        strategy_list += [s for s in agg if s not in CANONICAL_STRATEGY_ORDER]

        for strategy in strategy_list:
            print(f"\n  {strategy}:")
            for key in ["avg_latency", "p95_latency", "throughput", "success_rate", "failures"]:
                d = agg[strategy].get(key, {})
                m = d.get("mean", 0)
                s = d.get("std", 0)
                lo = d.get("ci95_low", 0)
                hi = d.get("ci95_high", 0)
                print(f"    {key}: {m:.2f} ± {s:.2f}  [95% CI: {lo:.2f}, {hi:.2f}]")

        # Print significance summary
        sig = data.get("significance_tests", {})
        if sig:
            print(f"\n  Significance (Welch's t-test):")
            for metric, pairs in sig.items():
                for pair, result in pairs.items():
                    sig_marker = "***" if result["significant_at_001"] else ("*" if result["significant_at_005"] else "n.s.")
                    print(f"    {metric} — {pair}: p={result['p_value']:.4f} {sig_marker}")

    if all_results:
        timings = []
        for data in all_results.values():
            timings.extend(data.get("trial_timings_seconds", []))
        if timings:
            print(f"\nTotal experiment time: {sum(timings):.0f}s")
            print(f"Average trial time: {mean(timings):.1f}s")


if __name__ == "__main__":
    main()
