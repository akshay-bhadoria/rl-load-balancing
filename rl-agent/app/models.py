from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class ServiceSnapshot(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    service: str
    avg_latency_ms: float = Field(alias="avgLatencyMs")
    p95_latency_ms: float = Field(alias="p95LatencyMs")
    inflight_requests: int = Field(alias="inflightRequests")
    error_rate: float = Field(alias="errorRate")
    cpu_usage: float = Field(alias="cpuUsage")
    total_requests: int = Field(alias="totalRequests")
    total_errors: int = Field(alias="totalErrors")


class ChoiceRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    services: list[ServiceSnapshot]
    queue_length: int = Field(alias="queueLength")
    strategy_hint: str | None = Field(default=None, alias="strategyHint")
    request_payload: str | None = Field(default=None, alias="requestPayload")


class ChoiceResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    route_to: str = Field(alias="routeTo")
    selected_index: int = Field(alias="selectedIndex")
    policy: str


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    service: str
    latency_ms: int = Field(alias="latencyMs")
    ok: bool
    queue_length: int = Field(alias="queueLength")
    snapshots: dict[str, ServiceSnapshot] = Field(default_factory=dict)
    strategy: str


class AgentStats(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    buffer_size: int = Field(alias="bufferSize")
    training_steps: int = Field(alias="trainingSteps")
    last_loss: float | None = Field(alias="lastLoss")
    model_status: str = Field(alias="modelStatus")


class FeedbackResponse(AgentStats):
    reward: float
