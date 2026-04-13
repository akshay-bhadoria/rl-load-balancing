# Experiment Scripts

## Multi-Trial Runner (Recommended)

Run both normal and degraded scenarios across multiple independent trials with full Docker restarts between each trial:

```bash
python experiments/scripts/run_multi_trial.py --trials 20 --run-both --seed 42
```

This produces per-trial report JSONs and an `aggregated_results.json` with mean ± std, 95% confidence intervals, and pairwise significance tests.

### Options

| Flag | Description |
|------|-------------|
| `--trials N` | Number of independent trials (default: 20) |
| `--run-both` | Run both normal and degraded scenarios |
| `--seed N` | Random seed for reproducibility |
| `--requests N` | Requests per strategy per trial (default: 1000) |
| `--concurrency N` | Concurrent request threads (default: 16) |
| `--warmup-rl N` | RL warmup requests before measurement |
| `--no-shuffle` | Disable strategy order randomization |

## Single-Trial Report

For a single trial with an HTML report:

```bash
python experiments/scripts/run_full_report.py \
  --requests 150 \
  --concurrency 16 \
  --warmup-rl 120 \
  --label comparison-report
```

This writes:

- `experiments/reports/<label>/report.json`
- `experiments/reports/<label>/report.html`

The HTML is self-contained and includes comparison charts plus per-strategy request timelines.
Use `--concurrency` to create real in-flight pressure, and `--warmup-rl` to give the RL agent some prior experience before the measured comparison starts.
