package com.example.gateway;

import jakarta.validation.constraints.NotBlank;

import java.time.Instant;
import java.util.List;
import java.util.Map;

public final class GatewayModels {

    private GatewayModels() {
    }

    public record ComputeRequest(@NotBlank String payload) {
    }

    public record ComputeResponse(
            String service,
            long latencyMs,
            boolean ok,
            String strategy,
            String message
    ) {
    }

    public record ServiceComputeResponse(long latencyMs, boolean ok, String message) {
    }

    public record ServiceSnapshot(
            String service,
            double avgLatencyMs,
            double p95LatencyMs,
            int inflightRequests,
            double errorRate,
            double cpuUsage,
            long totalRequests,
            long totalErrors,
            Instant updatedAt
    ) {
    }

    public record ChoiceRequest(
            List<ServiceSnapshot> services,
            int queueLength,
            String strategyHint,
            String requestPayload
    ) {
    }

    public record ChoiceResponse(String routeTo, Integer selectedIndex, String policy) {
    }

    public record FeedbackRequest(
            String service,
            long latencyMs,
            boolean ok,
            int queueLength,
            Map<String, ServiceSnapshot> snapshots,
            String strategy
    ) {
    }

    public record RouteDecision(String service, String strategy) {
    }

    public record RoutingStats(
            int registeredServices,
            int totalInflight,
            long totalRequests,
            long totalErrors
    ) {
    }
}
