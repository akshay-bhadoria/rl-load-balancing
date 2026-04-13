# Routing Pseudocode

```text
for each incoming request:
    snapshots = gateway.service_metrics()
    state = flatten(latency, p95, inflight, cpu, error for each service) + queue_length

    if routing_strategy == "round-robin":
        service = next_service()
    else if routing_strategy == "least-connections":
        service = service_with_min_inflight()
    else:
        service = rl_agent.choose(state)
        if rl_agent unavailable:
            service = service_with_min_inflight()

    response = call(service, request)
    reward = -(alpha * latency + beta * queue_length + gamma * error_penalty)
    rl_agent.feedback(service, latency, ok, queue_length, reward)
    append_csv(timestamp, service, latency, ok, queue_length, strategy)
```
