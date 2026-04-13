from app.agent import DqnRouter
from app.models import ChoiceRequest, FeedbackRequest, ServiceSnapshot


def make_service(name: str, avg_latency: float, inflight: int, error_rate: float) -> ServiceSnapshot:
    return ServiceSnapshot(
        service=name,
        avgLatencyMs=avg_latency,
        p95LatencyMs=avg_latency + 10,
        inflightRequests=inflight,
        errorRate=error_rate,
        cpuUsage=0.2,
        totalRequests=20,
        totalErrors=int(20 * error_rate),
    )


def test_router_prefers_lower_scored_service() -> None:
    router = DqnRouter(epsilon=0.0)
    request = ChoiceRequest(
        services=[
            make_service("service-a", 80, 4, 0.08),
            make_service("service-b", 25, 1, 0.01),
        ],
        queueLength=2,
    )

    index, policy = router.choose(request)

    assert index == 1
    assert policy in {"heuristic-bootstrap", "heuristic-fallback"}


def test_feedback_populates_replay_buffer_and_stats() -> None:
    router = DqnRouter(epsilon=0.0, batch_size=2, warmup_experiences=1)
    snapshot = make_service("service-a", 20, 1, 0.0)
    feedback = FeedbackRequest(
        service="service-a",
        latencyMs=18,
        ok=True,
        queueLength=1,
        strategy="rl",
        snapshots={"service-a": snapshot.model_dump(by_alias=True)},
    )

    reward = router.remember(feedback)
    stats = router.stats()

    assert reward < 0
    assert stats["bufferSize"] == 1
