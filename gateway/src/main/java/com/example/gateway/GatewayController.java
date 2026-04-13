package com.example.gateway;

import com.example.gateway.GatewayModels.ComputeRequest;
import com.example.gateway.GatewayModels.ComputeResponse;
import com.example.gateway.GatewayModels.FeedbackRequest;
import com.example.gateway.GatewayModels.RouteDecision;
import com.example.gateway.GatewayModels.ServiceComputeResponse;
import com.example.gateway.GatewayModels.ServiceSnapshot;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

@RestController
public class GatewayController {

    private final RoutingService routingService;
    private final ServiceClient serviceClient;
    private final ServiceMetricsRepository metricsRepository;
    private final MetricsCsvLogger csvLogger;
    private final RlAgentClient rlAgentClient;
    private final GatewayObservationMetrics observationMetrics;

    public GatewayController(
            RoutingService routingService,
            ServiceClient serviceClient,
            ServiceMetricsRepository metricsRepository,
            MetricsCsvLogger csvLogger,
            RlAgentClient rlAgentClient,
            GatewayObservationMetrics observationMetrics
    ) {
        this.routingService = routingService;
        this.serviceClient = serviceClient;
        this.metricsRepository = metricsRepository;
        this.csvLogger = csvLogger;
        this.rlAgentClient = rlAgentClient;
        this.observationMetrics = observationMetrics;
    }

    @PostMapping("/api")
    public ComputeResponse route(
            @Valid @RequestBody ComputeRequest request,
            @RequestParam(required = false) String strategy
    ) {
        RouteDecision decision = routingService.chooseService(strategy, request.payload());
        String service = decision.service();
        metricsRepository.markRequestStarted(service);
        int queueLength = metricsRepository.totalInflight();
        long startedAt = System.currentTimeMillis();

        try {
            ServiceComputeResponse response = serviceClient.compute(service, request);
            long observedLatency = System.currentTimeMillis() - startedAt;
            double cpuUsage = serviceClient.fetchCpuUsage(service);
            metricsRepository.recordResult(service, observedLatency, response.ok(), cpuUsage);
            observationMetrics.recordGatewayOutcome(service, decision.strategy(), observedLatency, response.ok());
            csvLogger.log(service, observedLatency, response.ok(), queueLength, decision.strategy());
            rlAgentClient.sendFeedback(new FeedbackRequest(
                    service,
                    observedLatency,
                    response.ok(),
                    queueLength,
                    metricsRepository.snapshot(),
                    decision.strategy()
            ));
            return new ComputeResponse(service, observedLatency, response.ok(), decision.strategy(), response.message());
        } catch (RuntimeException exception) {
            long observedLatency = System.currentTimeMillis() - startedAt;
            metricsRepository.recordResult(service, observedLatency, false, 0.0);
            observationMetrics.recordGatewayOutcome(service, decision.strategy(), observedLatency, false);
            csvLogger.log(service, observedLatency, false, queueLength, decision.strategy());
            rlAgentClient.sendFeedback(new FeedbackRequest(
                    service,
                    observedLatency,
                    false,
                    queueLength,
                    metricsRepository.snapshot(),
                    decision.strategy()
            ));
            throw exception;
        }
    }

    @GetMapping("/metrics/snapshot")
    public Map<String, ServiceSnapshot> snapshot() {
        return metricsRepository.snapshot();
    }

    @GetMapping("/routing/stats")
    public GatewayModels.RoutingStats routingStats() {
        return metricsRepository.routingStats();
    }

    @PostMapping("/admin/reset")
    public Map<String, String> resetState() {
        metricsRepository.reset();
        routingService.resetState();
        return Map.of("status", "reset");
    }
}
