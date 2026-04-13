# Reinforcement Learning-Based Load Balancing for Distributed Microservices

A reinforcement learning framework for adaptive request routing in distributed microservice architectures. An online linear reward model observes per-service health metrics (latency, CPU, queue depth, error rate) and learns a dynamic routing policy that outperforms round-robin and least-connections baselines.

## Key Results

Evaluated across **20 independent trials** with fresh agent state, full Docker stack restarts between trials, strategy-level state resets, and randomized execution order. All differences statistically significant (p < 0.001, Welch's t-test).

| Scenario | Metric | Round-Robin | Least-Conn. | RL Agent | Improvement |
|----------|--------|-------------|-------------|----------|-------------|
| Normal | Avg Latency (ms) | 61.6 +/- 1.2 | 55.4 +/- 1.6 | **42.6 +/- 2.3** | -30.8% vs RR |
| Normal | P95 Latency (ms) | 107.2 +/- 1.3 | 103.3 +/- 2.2 | **68.9 +/- 6.9** | -35.7% vs RR |
| Degraded | Avg Latency (ms) | 118.6 +/- 0.4 | 92.6 +/- 0.4 | **61.9 +/- 0.5** | -47.8% vs RR |
| Degraded | Failures | 396.0 +/- 17.2 | 280.5 +/- 17.1 | **184.3 +/- 12.7** | -53.5% vs RR |

**Adaptive routing:** Under degradation, the RL agent shifts traffic from 89.7% service-a (normal) to just 3.8% service-a, redirecting 92.8% to service-b — the next best healthy instance.

## Architecture

```
Client --> [API Gateway (Spring Boot)]
                |
                |--> REST --> [RL Agent (Python FastAPI)]  <-- sidecar
                |                  |
                |          routing decision
                |
                |--> [service-a]  (25ms base, 1% error)
                |--> [service-b]  (40ms base, 3% error)
                |--> [service-c]  (60ms base, 5% error)
```

The RL agent runs as a **decoupled sidecar** communicating with the gateway via REST. This enables polyglot deployment (Python ML + Java gateway), independent scaling, and zero-downtime agent updates.

### RL Model

- **Model:** Linear regression (8-dim feature vector -> predicted reward)
- **Training:** Online SGD after every request, no batched training required
- **Exploration:** Epsilon-greedy (epsilon = 0.1)
- **Cold start:** Heuristic bootstrap for the first 24 requests
- **Reward:** `r = -(alpha * latency + beta * queue + gamma * error_penalty)`
- **Overhead:** Single dot product per decision (~microseconds)

## Repository Structure

```
rl-load-balancing/
  gateway/              # Spring Boot API gateway (Java 21)
  service-a/            # Microservice instance (25ms base latency, 1% error)
  service-b/            # Microservice instance (40ms base latency, 3% error)
  service-c/            # Microservice instance (60ms base latency, 5% error)
  rl-agent/             # Python FastAPI RL agent
    app/agent.py        # OnlineRewardModel, routing logic
    app/main.py         # FastAPI endpoints (/choose, /feedback, /stats)
    tests/              # Unit tests
  experiments/
    scripts/            # Experiment automation
      run_full_report.py      # Single-trial experiment runner
      run_multi_trial.py      # Multi-trial runner with Docker restarts
      plot_gateway_metrics.py # Visualization
    reports/            # Raw experiment data (JSON)
  load/                 # Locust load testing configuration
  observability/        # Prometheus config
  docs/                 # Architecture docs and pseudocode
  docker-compose.yml    # Full stack orchestration
```

## Quick Start

### Prerequisites

- Docker and Docker Compose
- Java 21+ (for local development)
- Python 3.10+ (for experiments and RL agent development)

### Run the Full Stack

```bash
docker compose up --build
```

This starts all 7 services: 3 microservices, API gateway, RL agent, Prometheus, and Grafana.

### Verify

```bash
# Gateway health
curl http://localhost:8080/routing/stats

# RL agent stats
curl http://localhost:8000/stats

# Send a request using RL routing
curl -X POST "http://localhost:8080/api?strategy=rl" \
  -H "Content-Type: application/json" \
  -d '{"payload":"test"}'
```

### Monitoring

- **Prometheus:** http://localhost:9090
- **Grafana:** http://localhost:3000 (admin/admin)

## Reproducing Experiments

### Prerequisites

- Docker and Docker Compose running
- Python 3.10+ with `scipy` installed (`pip install scipy`)

### Full Reproduction (both scenarios, 20 trials)

```bash
python experiments/scripts/run_multi_trial.py --trials 20 --run-both --seed 42
```

This runs both normal and degraded scenarios across 20 independent trials. Between each trial, the Docker stack is torn down and rebuilt from scratch. Within each trial, strategies are run in randomized order (seeded for reproducibility) with state resets between each strategy to prevent leakage. The `--seed 42` ensures identical execution order across runs.

Results are saved as JSON in `experiments/reports/`.

### Single Trial

```bash
cd experiments/scripts
python run_full_report.py --scenario normal --requests 1000 --concurrency 16
```

### Multi-Trial Options

```bash
python experiments/scripts/run_multi_trial.py \
  --trials 20 \
  --run-both \
  --seed 42 \
  --normal-requests 1000 \
  --degraded-requests 5000 \
  --concurrency 16
```

| Flag | Description |
|------|-------------|
| `--trials N` | Number of independent trials (default: 20) |
| `--run-both` | Run both normal and degraded scenarios |
| `--seed N` | Random seed for strategy order and RL agent reproducibility |
| `--normal-requests N` | Requests per strategy in normal scenario (default: 1000) |
| `--degraded-requests N` | Requests per strategy in degraded scenario (default: 5000) |
| `--concurrency N` | Concurrent request threads (default: 16) |
| `--no-shuffle` | Disable strategy order randomization |

### Degradation Scenario

Service-a is degraded via Docker Compose override:
- Base latency: 25ms -> 180ms (7.2x increase)
- Jitter: 20ms -> 60ms
- Error rate: 1% -> 15% (15x increase)

## Run Tests

```bash
# RL agent unit tests
cd rl-agent
python -m pytest tests/test_agent.py -v

# Load tests (requires running stack)
pip install -r load/requirements.txt
locust -f load/locustfile.py --host http://localhost:8080
```

## Configuration

### Service Parameters

| Instance | Base Latency | Jitter | Error Rate |
|----------|-------------|--------|------------|
| service-a | 25 ms | 20 ms | 1% |
| service-b | 40 ms | 25 ms | 3% |
| service-c | 60 ms | 50 ms | 5% |

### Agent Hyperparameters

| Parameter | Value |
|-----------|-------|
| Learning rate | 0.001 |
| Exploration (epsilon) | 0.1 |
| Replay buffer | 2,048 |
| Warmup threshold | 24 |
| Reward weights (alpha, beta, gamma) | 1.0, 0.2, 2.5 |

## Citation

If you use this code in your research, please cite:

```bibtex
@article{bhadoria2026rl-load-balancing,
  title={Reinforcement Learning-Based Load Balancing for AI-Driven Research Workflows in Distributed Microservices},
  author={Bhadoria, Akshay},
  year={2026},
  note={Source code: \url{https://github.com/akshay-bhadoria/rl-load-balancing}}
}
```

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.
