from __future__ import annotations

import random as _random
from collections import deque
from dataclasses import dataclass, field
from math import fsum, isfinite

from .models import ChoiceRequest, FeedbackRequest

# Module-level RNG for reproducibility; seeded via set_seed()
_rng = _random.Random()


@dataclass
class Experience:
    features: list[float]
    reward: float


@dataclass
class OnlineRewardModel:
    input_dim: int
    learning_rate: float = 0.001
    weights: list[float] = field(init=False)
    bias: float = field(default=0.0, init=False)

    def __post_init__(self) -> None:
        self.weights = [0.0] * self.input_dim

    def predict(self, features: list[float]) -> float:
        value = fsum(weight * feature for weight, feature in zip(self.weights, features)) + self.bias
        return value if isfinite(value) else 0.0

    def update(self, features: list[float], target: float) -> float:
        prediction = self.predict(features)
        if not isfinite(target):
            return 0.0
        error = prediction - target
        if not isfinite(error):
            return 0.0
        error = max(min(error, 10_000.0), -10_000.0)
        scale = self.learning_rate / max(len(features), 1)
        for index, feature in enumerate(features):
            updated = self.weights[index] - scale * error * feature
            self.weights[index] = max(min(updated, 1000.0), -1000.0)
        self.bias = max(min(self.bias - self.learning_rate * error, 1000.0), -1000.0)
        return error * error


@dataclass
class DqnRouter:
    alpha: float = 1.0
    beta: float = 0.2
    gamma: float = 2.5
    epsilon: float = 0.1
    batch_size: int = 32
    warmup_experiences: int = 24
    replay_buffer: deque[Experience] = field(default_factory=lambda: deque(maxlen=2048))
    model: OnlineRewardModel | None = field(default=None, init=False)
    loss_value: float | None = field(default=None, init=False)
    training_steps: int = field(default=0, init=False)

    def choose(self, request: ChoiceRequest) -> tuple[int, str]:
        if not request.services:
            raise ValueError("No services provided")

        if self.should_explore(request.services):
            return _rng.randrange(len(request.services)), "epsilon-explore"

        if self.model is not None and len(self.replay_buffer) >= self.warmup_experiences:
            best_index = max(range(len(request.services)), key=lambda index: self.predict_reward(request, index))
            policy = "learned-reward-model"
        else:
            best_index = min(
                range(len(request.services)),
                key=lambda index: self.score_service(request, index),
            )
            policy = "heuristic-bootstrap"
        return best_index, policy

    def score_service(self, request: ChoiceRequest, index: int) -> float:
        service = request.services[index]
        return (
            self.alpha * service.avg_latency_ms
            + 0.6 * service.p95_latency_ms
            + self.beta * (service.inflight_requests + request.queue_length)
            + 40.0 * service.cpu_usage
            + self.gamma * 100.0 * service.error_rate
        )

    def reward(self, feedback: FeedbackRequest) -> float:
        error_penalty = 1.0 if feedback.ok else 8.0
        return -(
            self.alpha * feedback.latency_ms
            + self.beta * feedback.queue_length
            + self.gamma * error_penalty
        )

    def remember(self, feedback: FeedbackRequest) -> float:
        reward = self.reward(feedback)
        features = self.features_from_feedback(feedback)
        if features is not None:
            self.ensure_model(len(features))
            self.replay_buffer.append(Experience(features=features, reward=reward))
            if self.model is not None and len(self.replay_buffer) >= self.batch_size:
                self.train_step()
        return reward

    def stats(self) -> dict[str, float | int | str | None]:
        return {
            "bufferSize": len(self.replay_buffer),
            "trainingSteps": self.training_steps,
            "lastLoss": self.loss_value if self.loss_value is not None and isfinite(self.loss_value) else None,
            "modelStatus": "trained" if self.model is not None else "heuristic-only",
        }

    def reset(self) -> None:
        """Clear all learned state so the agent starts fresh.

        Used between strategy runs within a trial to prevent state leakage.
        """
        self.replay_buffer.clear()
        self.model = None
        self.loss_value = None
        self.training_steps = 0

    def should_explore(self, services) -> bool:
        return _rng.random() < self.epsilon and len(services) > 1

    def ensure_model(self, input_dim: int) -> None:
        if self.model is not None:
            return
        self.model = OnlineRewardModel(input_dim=input_dim)

    def predict_reward(self, request: ChoiceRequest, index: int) -> float:
        if self.model is None:
            return -self.score_service(request, index)
        predicted = self.model.predict(self.features_from_choice(request, index))
        return predicted if isfinite(predicted) else -self.score_service(request, index)

    def features_from_choice(self, request: ChoiceRequest, index: int) -> list[float]:
        service = request.services[index]
        return [
            service.avg_latency_ms / 100.0,
            service.p95_latency_ms / 100.0,
            float(service.inflight_requests) / 10.0,
            service.error_rate * 10.0,
            service.cpu_usage,
            float(service.total_requests) / 1000.0,
            float(service.total_errors) / 100.0,
            float(request.queue_length) / 10.0,
        ]

    def features_from_feedback(self, feedback: FeedbackRequest) -> list[float] | None:
        snapshot = feedback.snapshots.get(feedback.service)
        if snapshot is None:
            return None
        return [
            snapshot.avg_latency_ms / 100.0,
            snapshot.p95_latency_ms / 100.0,
            float(snapshot.inflight_requests) / 10.0,
            snapshot.error_rate * 10.0,
            snapshot.cpu_usage,
            float(snapshot.total_requests) / 1000.0,
            float(snapshot.total_errors) / 100.0,
            float(feedback.queue_length) / 10.0,
        ]

    def train_step(self) -> None:
        if self.model is None:
            return
        batch = list(self.replay_buffer)[-self.batch_size:]
        losses = [self.model.update(experience.features, experience.reward) for experience in batch]
        finite_losses = [loss for loss in losses if isfinite(loss)]
        self.loss_value = fsum(finite_losses) / max(len(finite_losses), 1) if finite_losses else None
        self.training_steps += 1
