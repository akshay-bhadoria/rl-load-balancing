from __future__ import annotations

import os

from locust import HttpUser, between, task


class GatewayUser(HttpUser):
    scenario = os.getenv("LOCUST_SCENARIO", "mixed")
    wait_time = between(0.01, 0.2)

    @task(1)
    def rl_route(self) -> None:
        if self.scenario not in {"mixed", "steady", "bursty", "degradation"}:
            return
        self.client.post("/api?strategy=rl", json={"payload": f"{self.scenario}-research-request"})

    @task(1)
    def round_robin_route(self) -> None:
        if self.scenario not in {"mixed", "baseline"}:
            return
        self.client.post("/api?strategy=round-robin", json={"payload": "baseline-request"})

    @task(1)
    def least_connections_route(self) -> None:
        if self.scenario not in {"mixed", "baseline", "degradation"}:
            return
        self.client.post("/api?strategy=least-connections", json={"payload": "fallback-request"})

    @task(1)
    def bursty_probe(self) -> None:
        if self.scenario != "bursty":
            return
        for _ in range(4):
            self.client.post("/api?strategy=rl", json={"payload": "bursty-spike"})
