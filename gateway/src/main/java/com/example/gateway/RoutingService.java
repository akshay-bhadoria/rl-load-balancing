package com.example.gateway;

import com.example.gateway.GatewayModels.ChoiceRequest;
import com.example.gateway.GatewayModels.ChoiceResponse;
import com.example.gateway.GatewayModels.RouteDecision;
import com.example.gateway.GatewayModels.ServiceSnapshot;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.atomic.AtomicInteger;

@Service
public class RoutingService {

    private final RoutingProperties properties;
    private final ServiceMetricsRepository metricsRepository;
    private final RlAgentClient rlAgentClient;
    private final GatewayObservationMetrics observationMetrics;
    private final AtomicInteger roundRobinCursor = new AtomicInteger();

    public RoutingService(
            RoutingProperties properties,
            ServiceMetricsRepository metricsRepository,
            RlAgentClient rlAgentClient,
            GatewayObservationMetrics observationMetrics
    ) {
        this.properties = properties;
        this.metricsRepository = metricsRepository;
        this.rlAgentClient = rlAgentClient;
        this.observationMetrics = observationMetrics;
    }

    public RouteDecision chooseService(String requestedStrategy, String payload) {
        Map<String, ServiceSnapshot> snapshots = metricsRepository.snapshot();
        List<String> serviceNames = properties.services().stream().map(RoutingProperties.ServiceDefinition::name).toList();
        String strategy = normalizeStrategy(requestedStrategy);

        RouteDecision decision = switch (strategy) {
            case "round-robin" -> new RouteDecision(serviceNames.get(Math.floorMod(roundRobinCursor.getAndIncrement(), serviceNames.size())), strategy);
            case "least-connections" -> new RouteDecision(leastConnections(snapshots, serviceNames), strategy);
            case "rl" -> chooseWithRl(snapshots, payload, serviceNames).orElseGet(() ->
                    new RouteDecision(leastConnections(snapshots, serviceNames), "least-connections-fallback"));
            default -> new RouteDecision(leastConnections(snapshots, serviceNames), "least-connections-fallback");
        };
        observationMetrics.recordRoutingDecision(decision.strategy(), decision.service());
        return decision;
    }

    private Optional<RouteDecision> chooseWithRl(Map<String, ServiceSnapshot> snapshots, String payload, List<String> serviceNames) {
        List<ServiceSnapshot> orderedSnapshots = new ArrayList<>();
        for (String serviceName : serviceNames) {
            orderedSnapshots.add(snapshots.get(serviceName));
        }
        ChoiceRequest request = new ChoiceRequest(orderedSnapshots, metricsRepository.totalInflight(), "rl", payload);
        return rlAgentClient.choose(request)
                .map(choice -> resolveService(choice, serviceNames))
                .filter(Optional::isPresent)
                .map(Optional::get);
    }

    private Optional<RouteDecision> resolveService(ChoiceResponse choice, List<String> serviceNames) {
        if (choice.routeTo() != null && serviceNames.contains(choice.routeTo())) {
            return Optional.of(new RouteDecision(choice.routeTo(), choice.policy() == null ? "rl" : choice.policy()));
        }
        if (choice.selectedIndex() != null && choice.selectedIndex() >= 0 && choice.selectedIndex() < serviceNames.size()) {
            return Optional.of(new RouteDecision(serviceNames.get(choice.selectedIndex()), choice.policy() == null ? "rl" : choice.policy()));
        }
        return Optional.empty();
    }

    private String leastConnections(Map<String, ServiceSnapshot> snapshots, List<String> serviceNames) {
        return serviceNames.stream()
                .min(Comparator.comparingInt(service -> snapshots.get(service).inflightRequests()))
                .orElse(serviceNames.getFirst());
    }

    private String normalizeStrategy(String requestedStrategy) {
        String raw = requestedStrategy == null || requestedStrategy.isBlank()
                ? properties.defaultStrategy()
                : requestedStrategy;
        return raw.toLowerCase(Locale.ROOT);
    }

    /**
     * Reset internal routing state (e.g. round-robin cursor).
     * Called between strategy runs during experiments.
     */
    public void resetState() {
        roundRobinCursor.set(0);
    }
}
