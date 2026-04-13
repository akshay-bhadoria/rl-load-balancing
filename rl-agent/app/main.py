from __future__ import annotations

from fastapi import FastAPI
from pydantic import BaseModel

from .agent import DqnRouter, _rng
from .models import AgentStats, ChoiceRequest, ChoiceResponse, FeedbackRequest, FeedbackResponse

app = FastAPI(title="RL Load Balancing Agent", version="0.1.0")
router = DqnRouter()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/choose", response_model=ChoiceResponse)
def choose(request: ChoiceRequest) -> ChoiceResponse:
    index, policy = router.choose(request)
    service = request.services[index].service
    return ChoiceResponse(routeTo=service, selectedIndex=index, policy=policy)


@app.post("/feedback", response_model=FeedbackResponse)
def feedback(request: FeedbackRequest) -> FeedbackResponse:
    reward = router.remember(request)
    return FeedbackResponse(reward=reward, **router.stats())


@app.get("/stats", response_model=AgentStats)
def stats() -> AgentStats:
    return AgentStats(**router.stats())


@app.post("/reset")
def reset() -> dict[str, str]:
    """Reset all learned state so the agent starts fresh.

    Called between strategy runs to prevent state leakage.
    """
    router.reset()
    return {"status": "reset"}


class SeedRequest(BaseModel):
    seed: int


@app.post("/seed")
def seed(request: SeedRequest) -> dict[str, str | int]:
    """Set the random seed for reproducible experiments."""
    _rng.seed(request.seed)
    return {"status": "seeded", "seed": request.seed}
