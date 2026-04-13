# Architecture

The platform contains three Spring Boot worker services, one Spring Boot gateway, and one Python FastAPI RL agent.

1. Clients send `POST /api` to the gateway.
2. The gateway snapshots its observed service metrics and asks the RL agent to choose a backend when `strategy=rl`.
3. The gateway forwards the request to the selected microservice.
4. Each microservice simulates latency and failures with configurable environment variables.
5. The gateway records outcomes to a CSV log and posts feedback back to the RL agent.
