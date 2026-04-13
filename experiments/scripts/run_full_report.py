from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import random
import statistics
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


DEFAULT_STRATEGIES = ["round-robin", "least-connections", "rl"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run one or more routing strategies and generate a self-contained HTML report."
    )
    parser.add_argument("--gateway-url", default="http://localhost:8080", help="Gateway base URL")
    parser.add_argument("--agent-url", default="http://localhost:8000", help="RL agent base URL")
    parser.add_argument(
        "--strategies",
        default=",".join(DEFAULT_STRATEGIES),
        help="Comma-separated routing strategies to evaluate",
    )
    parser.add_argument("--requests", type=int, default=120, help="Requests per strategy")
    parser.add_argument("--concurrency", type=int, default=12, help="Concurrent in-flight requests per strategy")
    parser.add_argument("--payload", default="research-task", help="Payload value to send")
    parser.add_argument("--delay-ms", type=int, default=0, help="Delay between requests in milliseconds")
    parser.add_argument("--warmup-rl", type=int, default=0, help="Optional RL warmup requests to send before evaluated strategies")
    parser.add_argument("--output-root", default="experiments/reports", help="Directory for generated reports")
    parser.add_argument("--label", default="", help="Optional report label")
    parser.add_argument("--degrade-service", default="", help="Service to degrade, for example service-a")
    parser.add_argument("--degrade-latency", type=int, default=0, help="Override BASE_LATENCY_MS for the degraded service")
    parser.add_argument("--degrade-jitter", type=int, default=0, help="Override JITTER_MS for the degraded service")
    parser.add_argument("--degrade-error-rate", type=float, default=0.0, help="Override ERROR_RATE for the degraded service")
    parser.add_argument("--compose-file", default="docker-compose.yml", help="Primary docker compose file")
    parser.add_argument("--skip-compose-restart", action="store_true", help="Skip automatic docker compose restart even when degradation is requested")
    parser.add_argument("--no-shuffle", action="store_true", help="Disable strategy order randomization (for debugging)")
    parser.add_argument("--warmup-services", type=int, default=30, help="Warmup requests per service before measurement (warms JVM/connections)")
    parser.add_argument("--seed", type=int, default=None, help="Random seed for reproducibility")
    return parser.parse_args()


def http_get_json(url: str) -> dict[str, Any]:
    with urlopen(url) as response:
        return json.loads(response.read().decode("utf-8"))


def http_post_json(url: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    body = json.dumps(payload).encode("utf-8")
    request = Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request) as response:
            return response.getcode(), json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        response_text = error.read().decode("utf-8")
        try:
            parsed = json.loads(response_text)
        except json.JSONDecodeError:
            parsed = {"message": response_text or str(error)}
        return error.code, parsed


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * pct) - 1))
    return float(ordered[index])


def write_degradation_override(destination: Path, service: str, latency: int, jitter: int, error_rate: float) -> None:
    destination.write_text(
        "\n".join(
            [
                "services:",
                f"  {service}:",
                "    environment:",
                f"      BASE_LATENCY_MS: {latency}",
                f"      JITTER_MS: {jitter}",
                f"      ERROR_RATE: {error_rate}",
                "",
            ]
        ),
        encoding="utf-8",
    )


def wait_for_json(url: str, timeout_seconds: int = 120) -> dict[str, Any]:
    deadline = time.time() + timeout_seconds
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            return http_get_json(url)
        except (HTTPError, URLError, TimeoutError, ConnectionError) as error:
            last_error = error
            time.sleep(2)
    raise RuntimeError(f"Timed out waiting for {url}") from last_error


def maybe_apply_degradation(args: argparse.Namespace, report_dir: Path) -> dict[str, Any] | None:
    if not args.degrade_service:
        return None

    settings = {
        "service": args.degrade_service,
        "baseLatencyMs": args.degrade_latency if args.degrade_latency > 0 else 180,
        "jitterMs": args.degrade_jitter if args.degrade_jitter > 0 else 60,
        "errorRate": args.degrade_error_rate if args.degrade_error_rate > 0 else 0.15,
    }

    override_path = report_dir / "degradation.override.yml"
    write_degradation_override(
        override_path,
        settings["service"],
        settings["baseLatencyMs"],
        settings["jitterMs"],
        settings["errorRate"],
    )

    settings["overrideFile"] = str(override_path)

    if args.skip_compose_restart:
        settings["restartApplied"] = False
        return settings

    repo_root = Path(__file__).resolve().parents[2]
    compose_command = [
        "docker",
        "compose",
        "-f",
        args.compose_file,
        "-f",
        str(override_path),
        "up",
        "--build",
        "-d",
    ]
    subprocess.run(compose_command, cwd=repo_root, check=True)
    wait_for_json(f"{args.gateway_url}/routing/stats")
    wait_for_json(f"{args.agent_url}/stats")
    settings["restartApplied"] = True
    return settings


def reset_experiment_state(gateway_url: str, agent_url: str) -> None:
    """Reset gateway metrics and RL agent state between strategy runs.

    This prevents state leakage (accumulated metrics, learned weights)
    from one strategy's run biasing the next strategy's results.
    """
    try:
        body = json.dumps({}).encode("utf-8")
        req = Request(f"{gateway_url}/admin/reset", data=body,
                      headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(req, timeout=5) as resp:
            resp.read()
    except Exception as e:
        print(f"  WARNING: Could not reset gateway state: {e}")

    try:
        body = json.dumps({}).encode("utf-8")
        req = Request(f"{agent_url}/reset", data=body,
                      headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(req, timeout=5) as resp:
            resp.read()
    except Exception as e:
        print(f"  WARNING: Could not reset agent state: {e}")


def warmup_services(gateway_url: str, count_per_service: int, payload: str) -> None:
    """Send warmup requests to each service to warm JVM, connection pools, and TCP.

    Uses round-robin to distribute evenly. These requests are NOT measured.
    """
    if count_per_service <= 0:
        return
    print(f"  >>> Warming up services with {count_per_service} requests (round-robin)...")
    for _ in range(count_per_service):
        try:
            http_post_json(f"{gateway_url}/api?strategy=round-robin", {"payload": f"{payload}-warmup"})
        except Exception:
            pass
    print("  >>> Warmup complete.")


def verify_services_ready(gateway_url: str, agent_url: str, timeout_seconds: int = 60) -> None:
    """Verify that the gateway, RL agent, and all backend services are responsive.

    Sends probe requests through the gateway and waits until they return a real
    service name (not 'unknown'). This catches cases where health endpoints respond
    but actual routing still fails.
    """
    # First verify the agent is responsive
    try:
        wait_for_json(f"{agent_url}/stats", timeout_seconds=30)
    except RuntimeError:
        print("  WARNING: RL agent not responsive")

    # Then verify end-to-end routing works
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            status, response = http_post_json(
                f"{gateway_url}/api?strategy=round-robin",
                {"payload": "readiness-probe"},
            )
            service = response.get("service", "unknown")
            if service != "unknown" and status == 200:
                return
        except Exception:
            pass
        time.sleep(1)
    print("  WARNING: Services did not become ready within timeout")


def run_strategy(
    gateway_url: str,
    agent_url: str,
    strategy: str,
    request_count: int,
    concurrency: int,
    payload: str,
    delay_ms: int,
) -> dict[str, Any]:
    before_gateway = http_get_json(f"{gateway_url}/routing/stats")
    before_agent = http_get_json(f"{agent_url}/stats")

    request_results: list[dict[str, Any]] = []
    started_at_dt = datetime.now(timezone.utc)

    def invoke_request(index: int) -> dict[str, Any]:
        sent_at = datetime.now(timezone.utc).isoformat()
        status, response = http_post_json(
            f"{gateway_url}/api?strategy={strategy}",
            {"payload": payload},
        )
        if delay_ms > 0:
            time.sleep(delay_ms / 1000)
        return {
            "index": index + 1,
            "sentAt": sent_at,
            "httpStatus": status,
            "service": response.get("service", "unknown"),
            "latencyMs": float(response.get("latencyMs", 0) or 0),
            "ok": bool(response.get("ok")),
            "strategy": response.get("strategy", strategy),
            "message": response.get("message", ""),
        }

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, concurrency)) as executor:
        futures = [executor.submit(invoke_request, index) for index in range(request_count)]
        for future in concurrent.futures.as_completed(futures):
            request_results.append(future.result())

    request_results.sort(key=lambda item: item["index"])

    finished_at_dt = datetime.now(timezone.utc)
    after_gateway = http_get_json(f"{gateway_url}/routing/stats")
    after_agent = http_get_json(f"{agent_url}/stats")

    latencies = [entry["latencyMs"] for entry in request_results]
    service_counts = Counter(entry["service"] for entry in request_results)
    ok_count = sum(1 for entry in request_results if entry["ok"])
    status_counts = Counter(str(entry["httpStatus"]) for entry in request_results)
    duration_seconds = max((finished_at_dt - started_at_dt).total_seconds(), 0.001)

    return {
        "strategy": strategy,
        "startedAt": started_at_dt.isoformat(),
        "finishedAt": finished_at_dt.isoformat(),
        "requestCount": request_count,
        "concurrency": concurrency,
        "durationSeconds": duration_seconds,
        "throughputRps": request_count / duration_seconds,
        "successCount": ok_count,
        "failureCount": request_count - ok_count,
        "successRate": (ok_count / request_count) if request_count else 0.0,
        "averageLatencyMs": statistics.mean(latencies) if latencies else 0.0,
        "p95LatencyMs": percentile(latencies, 0.95),
        "httpStatusCounts": dict(status_counts),
        "serviceSelectionCounts": dict(service_counts),
        "gatewayBefore": before_gateway,
        "gatewayAfter": after_gateway,
        "agentBefore": before_agent,
        "agentAfter": after_agent,
        "requestResults": request_results,
    }


def generate_html_report(report: dict[str, Any]) -> str:
    payload = json.dumps(report)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>RL Load Balancing Report</title>
  <style>
    :root {{
      --bg: #f3eee6;
      --panel: #fffaf4;
      --ink: #1f1a15;
      --muted: #6c6258;
      --border: #dccdb8;
      --accent: #0f766e;
      --accent-2: #b45309;
      --accent-3: #2563eb;
      --bad: #b91c1c;
      --shadow: 0 18px 44px rgba(47, 37, 22, 0.09);
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: Georgia, "Times New Roman", serif;
      color: var(--ink);
      background:
        radial-gradient(circle at top left, rgba(15,118,110,0.10), transparent 35%),
        radial-gradient(circle at top right, rgba(180,83,9,0.10), transparent 30%),
        linear-gradient(180deg, #f9f4ec 0%, var(--bg) 100%);
    }}
    .shell {{ width: min(1200px, calc(100% - 32px)); margin: 24px auto 48px; }}
    .hero, .panel {{
      background: rgba(255,250,244,0.95);
      border: 1px solid var(--border);
      border-radius: 24px;
      box-shadow: var(--shadow);
    }}
    .hero {{ padding: 28px; }}
    .hero h1 {{ margin: 0 0 10px; font-size: clamp(2rem, 4vw, 3.8rem); letter-spacing: -0.04em; }}
    .hero p {{ margin: 0; color: var(--muted); line-height: 1.6; max-width: 760px; }}
    .grid {{ display: grid; grid-template-columns: repeat(12, 1fr); gap: 18px; margin-top: 18px; }}
    .panel {{ padding: 18px; }}
    .span-12 {{ grid-column: span 12; }}
    .span-8 {{ grid-column: span 8; }}
    .span-6 {{ grid-column: span 6; }}
    .span-4 {{ grid-column: span 4; }}
    @media (max-width: 900px) {{
      .span-8, .span-6, .span-4 {{ grid-column: span 12; }}
    }}
    h2 {{
      margin: 0 0 14px;
      font-size: 1rem;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--muted);
    }}
    .kpis {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
      gap: 12px;
    }}
    .kpi {{
      border: 1px solid var(--border);
      border-radius: 18px;
      padding: 15px;
      background: linear-gradient(180deg, #fff, #f8f1e8);
    }}
    .kpi .label {{ color: var(--muted); font-size: 0.8rem; text-transform: uppercase; letter-spacing: 0.08em; }}
    .kpi .value {{ margin-top: 8px; font-size: 1.8rem; font-weight: 700; letter-spacing: -0.04em; }}
    .chart-wrap {{
      height: 300px;
      border: 1px solid var(--border);
      border-radius: 18px;
      background: linear-gradient(180deg, rgba(255,255,255,0.85), rgba(240,227,210,0.45));
      padding: 12px;
    }}
    canvas {{ width: 100%; height: 100%; display: block; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 0.95rem; }}
    th, td {{ padding: 10px 8px; border-bottom: 1px solid var(--border); text-align: left; }}
    th {{ color: var(--muted); font-size: 0.82rem; letter-spacing: 0.08em; text-transform: uppercase; }}
    .run-block {{ border: 1px solid var(--border); border-radius: 18px; padding: 16px; background: rgba(255,255,255,0.55); margin-top: 14px; }}
    .run-title {{ display: flex; justify-content: space-between; gap: 12px; align-items: center; margin-bottom: 10px; flex-wrap: wrap; }}
    .pill {{
      display: inline-flex;
      align-items: center;
      border-radius: 999px;
      padding: 7px 12px;
      background: #efe4d5;
      color: var(--ink);
      font-size: 0.9rem;
    }}
    .muted {{ color: var(--muted); }}
  </style>
</head>
<body>
  <div class="shell">
    <section class="hero">
      <h1>RL Load Balancing Report</h1>
      <p>This report was generated by one Python script. It includes multi-strategy comparisons, request-level timelines, service selection counts, and RL training deltas without any external frontend dependencies.</p>
    </section>

    <div class="grid">
      <section class="panel span-12">
        <h2>Overview</h2>
        <div class="kpis" id="overviewKpis"></div>
      </section>

      <section class="panel span-8">
        <h2>Strategy Comparison</h2>
        <div class="chart-wrap"><canvas id="comparisonChart"></canvas></div>
      </section>

      <section class="panel span-4">
        <h2>Strategy Table</h2>
        <table>
          <thead>
            <tr>
              <th>Strategy</th>
              <th>Avg Latency</th>
              <th>Success</th>
              <th>Throughput</th>
              <th>Train Steps</th>
            </tr>
          </thead>
          <tbody id="summaryTable"></tbody>
        </table>
      </section>

      <section class="panel span-12">
        <h2>Run Details</h2>
        <div id="runDetails"></div>
      </section>
    </div>
  </div>

  <script id="report-data" type="application/json">{payload}</script>
  <script>
    const report = JSON.parse(document.getElementById("report-data").textContent);

    function sum(values) {{
      return values.reduce((acc, value) => acc + Number(value || 0), 0);
    }}

    function average(values) {{
      return values.length ? sum(values) / values.length : 0;
    }}

    function escapeHtml(value) {{
      return String(value)
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;")
        .replaceAll("'", "&#039;");
    }}

    function kpi(label, value) {{
      return `
        <div class="kpi">
          <div class="label">${{escapeHtml(label)}}</div>
          <div class="value">${{escapeHtml(value)}}</div>
        </div>
      `;
    }}

    function setupCanvas(canvas) {{
      const ratio = window.devicePixelRatio || 1;
      const rect = canvas.getBoundingClientRect();
      canvas.width = Math.max(320, rect.width * ratio);
      canvas.height = Math.max(220, rect.height * ratio);
      const ctx = canvas.getContext("2d");
      ctx.scale(ratio, ratio);
      return ctx;
    }}

    function drawFrame(ctx, width, height, padding) {{
      const plotWidth = width - padding.left - padding.right;
      const plotHeight = height - padding.top - padding.bottom;
      ctx.strokeStyle = "rgba(108,98,88,0.18)";
      ctx.lineWidth = 1;
      for (let i = 0; i <= 4; i += 1) {{
        const y = padding.top + (plotHeight / 4) * i;
        ctx.beginPath();
        ctx.moveTo(padding.left, y);
        ctx.lineTo(padding.left + plotWidth, y);
        ctx.stroke();
      }}
    }}

    function roundRect(ctx, x, y, width, height, radius) {{
      const r = Math.min(radius, width / 2, height / 2);
      ctx.beginPath();
      ctx.moveTo(x + r, y);
      ctx.arcTo(x + width, y, x + width, y + height, r);
      ctx.arcTo(x + width, y + height, x, y + height, r);
      ctx.arcTo(x, y + height, x, y, r);
      ctx.arcTo(x, y, x + width, y, r);
      ctx.closePath();
      ctx.fill();
    }}

    function drawGroupedBarChart(canvas, runs, series) {{
      const ctx = setupCanvas(canvas);
      const width = canvas.width / (window.devicePixelRatio || 1);
      const height = canvas.height / (window.devicePixelRatio || 1);
      const padding = {{ top: 24, right: 18, bottom: 40, left: 50 }};
      const plotWidth = width - padding.left - padding.right;
      const plotHeight = height - padding.top - padding.bottom;
      ctx.clearRect(0, 0, width, height);
      drawFrame(ctx, width, height, padding);

      const values = runs.flatMap((run) => series.map((item) => Number(item.value(run))));
      const maxValue = Math.max(...values, 1);
      const groupWidth = plotWidth / Math.max(runs.length, 1);
      const barWidth = Math.max(14, (groupWidth - 20) / Math.max(series.length, 1));

      runs.forEach((run, runIndex) => {{
        series.forEach((item, itemIndex) => {{
          const value = Number(item.value(run));
          const scaled = (value / maxValue) * plotHeight;
          const x = padding.left + runIndex * groupWidth + 10 + itemIndex * barWidth;
          const y = padding.top + plotHeight - scaled;
          ctx.fillStyle = item.color;
          roundRect(ctx, x, y, barWidth - 6, scaled, 8);
        }});

        ctx.fillStyle = "#6c6258";
        ctx.font = "12px Georgia";
        ctx.textAlign = "center";
        ctx.fillText(run.strategy, padding.left + runIndex * groupWidth + groupWidth / 2, height - 12);
      }});

      ctx.font = "12px Georgia";
      series.forEach((item, index) => {{
        const x = width - 165;
        const y = 18 + index * 18;
        ctx.fillStyle = item.color;
        ctx.fillRect(x, y, 12, 12);
        ctx.fillStyle = "#6c6258";
        ctx.textAlign = "left";
        ctx.fillText(item.label, x + 18, y + 10);
      }});
    }}

    function drawLineChart(canvas, values, stroke, fill, label, maxOverride = null) {{
      const ctx = setupCanvas(canvas);
      const width = canvas.width / (window.devicePixelRatio || 1);
      const height = canvas.height / (window.devicePixelRatio || 1);
      const padding = {{ top: 24, right: 18, bottom: 30, left: 48 }};
      const plotWidth = width - padding.left - padding.right;
      const plotHeight = height - padding.top - padding.bottom;
      ctx.clearRect(0, 0, width, height);
      drawFrame(ctx, width, height, padding);
      const maxValue = maxOverride ?? Math.max(...values, 1);
      const stepX = values.length > 1 ? plotWidth / (values.length - 1) : plotWidth;

      ctx.beginPath();
      values.forEach((value, index) => {{
        const x = padding.left + index * stepX;
        const y = padding.top + plotHeight - (value / maxValue) * plotHeight;
        if (index === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }});
      ctx.lineWidth = 2.2;
      ctx.strokeStyle = stroke;
      ctx.stroke();
      ctx.lineTo(padding.left + (values.length - 1) * stepX, padding.top + plotHeight);
      ctx.lineTo(padding.left, padding.top + plotHeight);
      ctx.closePath();
      ctx.fillStyle = fill;
      ctx.fill();

      ctx.fillStyle = "#6c6258";
      ctx.font = "12px Georgia";
      ctx.textAlign = "left";
      ctx.fillText(label, padding.left, 16);
    }}

    function render() {{
      const runs = report.runs;
      const totalRequests = sum(runs.map((run) => run.requestCount));
      const totalSuccess = sum(runs.map((run) => run.successCount));
      const totalFailures = sum(runs.map((run) => run.failureCount));
      const avgLatency = average(runs.map((run) => run.averageLatencyMs));
      const totalTraining = sum(runs.map((run) => Number(run.agentAfter.trainingSteps || 0)));
      const avgThroughput = average(runs.map((run) => run.throughputRps || 0));

      document.getElementById("overviewKpis").innerHTML = [
        kpi("Report Label", report.label || "experiment-report"),
        kpi("Strategies", runs.length),
        kpi("Requests", totalRequests),
        kpi("Concurrency", report.concurrency),
        kpi("Successes", totalSuccess),
        kpi("Failures", totalFailures),
        kpi("Avg Latency", `${{avgLatency.toFixed(1)}} ms`),
        kpi("Avg Throughput", `${{avgThroughput.toFixed(1)}} rps`),
        kpi("Training Steps", totalTraining),
      ].join("");

      document.getElementById("summaryTable").innerHTML = runs.map((run) => `
        <tr>
          <td><strong>${{escapeHtml(run.strategy)}}</strong></td>
          <td>${{run.averageLatencyMs.toFixed(1)}} ms</td>
          <td>${{(run.successRate * 100).toFixed(1)}}%</td>
          <td>${{(run.throughputRps || 0).toFixed(1)}} rps</td>
          <td>${{Number(run.agentAfter.trainingSteps || 0)}}</td>
        </tr>
      `).join("");

      drawGroupedBarChart(document.getElementById("comparisonChart"), runs, [
        {{ label: "Avg Latency", color: "#0f766e", value: (run) => run.averageLatencyMs }},
        {{ label: "Failures", color: "#b91c1c", value: (run) => run.failureCount }},
        {{ label: "Throughput", color: "#2563eb", value: (run) => Number(run.throughputRps || 0) }},
      ]);

      document.getElementById("runDetails").innerHTML = runs.map((run, index) => `
        <div class="run-block">
          <div class="run-title">
            <div>
              <strong>${{escapeHtml(run.strategy)}}</strong>
              <span class="pill">${{escapeHtml(run.requestCount)}} requests</span>
              <span class="pill">${{escapeHtml(run.concurrency)}} concurrent</span>
              <span class="pill">${{escapeHtml((run.successRate * 100).toFixed(1))}}% success</span>
              <span class="pill">${{escapeHtml((run.throughputRps || 0).toFixed(1))}} rps</span>
            </div>
            <div class="muted">${{escapeHtml(run.startedAt)}} to ${{escapeHtml(run.finishedAt)}}</div>
          </div>

          <div class="grid">
            <div class="span-6">
              <div class="chart-wrap"><canvas id="latency-${{index}}"></canvas></div>
            </div>
            <div class="span-6">
              <div class="chart-wrap"><canvas id="success-${{index}}"></canvas></div>
            </div>
            <div class="span-6">
              <h2>Service Selection</h2>
              <table>
                <thead>
                  <tr><th>Service</th><th>Count</th></tr>
                </thead>
                <tbody>
                  ${{Object.entries(run.serviceSelectionCounts).map(([service, count]) => `
                    <tr><td>${{escapeHtml(service)}}</td><td>${{count}}</td></tr>
                  `).join("")}}
                </tbody>
              </table>
            </div>
            <div class="span-6">
              <h2>RL Delta</h2>
              <table>
                <thead>
                  <tr><th>Metric</th><th>Before</th><th>After</th></tr>
                </thead>
                <tbody>
                  <tr><td>Buffer Size</td><td>${{run.agentBefore.bufferSize ?? ""}}</td><td>${{run.agentAfter.bufferSize ?? ""}}</td></tr>
                  <tr><td>Training Steps</td><td>${{run.agentBefore.trainingSteps ?? ""}}</td><td>${{run.agentAfter.trainingSteps ?? ""}}</td></tr>
                  <tr><td>Last Loss</td><td>${{run.agentBefore.lastLoss ?? ""}}</td><td>${{run.agentAfter.lastLoss ?? ""}}</td></tr>
                  <tr><td>P95 Latency</td><td></td><td>${{run.p95LatencyMs.toFixed(1)}} ms</td></tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
      `).join("");

      runs.forEach((run, index) => {{
        drawLineChart(
          document.getElementById(`latency-${{index}}`),
          run.requestResults.map((item) => item.latencyMs),
          "#0f766e",
          "rgba(15, 118, 110, 0.14)",
          "Latency (ms)"
        );
        drawLineChart(
          document.getElementById(`success-${{index}}`),
          run.requestResults.map((item) => item.ok ? 1 : 0),
          "#b45309",
          "rgba(180, 83, 9, 0.14)",
          "Success (1=true, 0=false)",
          1
        );
      }});
    }}

    window.addEventListener("resize", render);
    render();
  </script>
</body>
</html>
"""


def main() -> None:
    args = parse_args()
    strategies = [item.strip() for item in args.strategies.split(",") if item.strip()]
    invalid = [item for item in strategies if item not in DEFAULT_STRATEGIES]
    if invalid:
        raise SystemExit(f"Unsupported strategies: {', '.join(invalid)}")

    # Seed the RNG for reproducible strategy ordering
    if args.seed is not None:
        random.seed(args.seed)

    # Randomize strategy execution order to eliminate ordering bias
    original_order = list(strategies)
    if not args.no_shuffle:
        random.shuffle(strategies)
        print(f"  Strategy execution order (shuffled): {strategies}")
    else:
        print(f"  Strategy execution order (fixed): {strategies}")

    run_label = args.label or f"report-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    report_dir = Path(args.output_root) / run_label
    report_dir.mkdir(parents=True, exist_ok=True)

    degradation = maybe_apply_degradation(args, report_dir)

    report = {
        "label": run_label,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "gatewayUrl": args.gateway_url,
        "agentUrl": args.agent_url,
        "requestsPerStrategy": args.requests,
        "concurrency": args.concurrency,
        "degradation": degradation,
        "strategyOrder": strategies,
        "seed": args.seed,
        "runs": [],
    }

    # Pre-measurement warmup: warm JVM, connection pools, TCP for all services
    # This runs BEFORE any strategy is measured, eliminating cold-start bias
    warmup_services(args.gateway_url, args.warmup_services, args.payload)
    # Reset state after warmup so measurements start clean
    reset_experiment_state(args.gateway_url, args.agent_url)

    if args.warmup_rl > 0:
        warmup_run = run_strategy(
            gateway_url=args.gateway_url,
            agent_url=args.agent_url,
            strategy="rl",
            request_count=args.warmup_rl,
            concurrency=args.concurrency,
            payload=f"{args.payload}-warmup",
            delay_ms=args.delay_ms,
        )
        report["warmup"] = {
            "strategy": "rl",
            "requestCount": warmup_run["requestCount"],
            "durationSeconds": warmup_run["durationSeconds"],
            "throughputRps": warmup_run["throughputRps"],
            "agentAfter": warmup_run["agentAfter"],
        }
        # Reset after RL warmup so the measured runs start with clean gateway state
        # but the RL agent retains its warmed-up model
        try:
            body = json.dumps({}).encode("utf-8")
            req = Request(f"{args.gateway_url}/admin/reset", data=body,
                          headers={"Content-Type": "application/json"}, method="POST")
            with urlopen(req, timeout=5) as resp:
                resp.read()
        except Exception:
            pass

    for strategy in strategies:
        # Reset gateway metrics and RL agent state between each strategy run
        # to prevent accumulated state from biasing the next strategy
        reset_experiment_state(args.gateway_url, args.agent_url)

        # Verify all services are responsive before starting the measured run
        verify_services_ready(args.gateway_url, args.agent_url)
        # Reset again to clear any metrics from the probe requests
        reset_experiment_state(args.gateway_url, args.agent_url)

        report["runs"].append(
            run_strategy(
                gateway_url=args.gateway_url,
                agent_url=args.agent_url,
                strategy=strategy,
                request_count=args.requests,
                concurrency=args.concurrency,
                payload=args.payload,
                delay_ms=args.delay_ms,
            )
        )

    # Sort runs back to canonical order for consistent reporting
    strategy_order = {s: i for i, s in enumerate(original_order)}
    report["runs"].sort(key=lambda run: strategy_order.get(run["strategy"], 999))

    (report_dir / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (report_dir / "report.html").write_text(generate_html_report(report), encoding="utf-8")

    print(json.dumps({"reportDir": str(report_dir), "reportHtml": str(report_dir / "report.html")}, indent=2))


if __name__ == "__main__":
    main()
