package com.example.gateway;

import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Tag;
import io.micrometer.core.instrument.Tags;
import io.micrometer.core.instrument.Timer;
import org.springframework.stereotype.Component;

import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;

@Component
public class GatewayObservationMetrics {

    private final MeterRegistry meterRegistry;
    private final AtomicInteger totalInflightGauge = new AtomicInteger();
    private final AtomicInteger totalServicesGauge = new AtomicInteger();
    private final Map<String, AtomicInteger> inflightByService = new ConcurrentHashMap<>();

    public GatewayObservationMetrics(MeterRegistry meterRegistry) {
        this.meterRegistry = meterRegistry;
        Gauge.builder("gateway.inflight.total", totalInflightGauge, AtomicInteger::get)
                .description("Current total in-flight requests across all services")
                .register(meterRegistry);
        Gauge.builder("gateway.services.registered", totalServicesGauge, AtomicInteger::get)
                .description("Configured backend service count")
                .register(meterRegistry);
    }

    public void registerService(String service) {
        inflightByService.computeIfAbsent(service, key -> {
            AtomicInteger gauge = new AtomicInteger();
            Gauge.builder("gateway.service.inflight", gauge, AtomicInteger::get)
                    .description("Current in-flight requests for a backend service")
                    .tags("service", service)
                    .register(meterRegistry);
            return gauge;
        });
        totalServicesGauge.set(inflightByService.size());
    }

    public void updateInflight(String service, int inflightRequests, int totalInflight) {
        AtomicInteger gauge = inflightByService.get(service);
        if (gauge != null) {
            gauge.set(inflightRequests);
        }
        totalInflightGauge.set(totalInflight);
    }

    public void recordGatewayOutcome(String service, String strategy, long latencyMs, boolean ok) {
        Tags tags = Tags.of(Tag.of("service", service), Tag.of("strategy", strategy));
        Timer.builder("gateway.request.latency")
                .description("Observed gateway routing latency")
                .tags(tags)
                .register(meterRegistry)
                .record(latencyMs, java.util.concurrent.TimeUnit.MILLISECONDS);

        meterRegistry.counter("gateway.request.count", tags.and("outcome", ok ? "success" : "error")).increment();
    }

    public void recordRoutingDecision(String strategy, String service) {
        meterRegistry.counter(
                "gateway.routing.decision.count",
                "strategy",
                strategy,
                "service",
                service
        ).increment();
    }
}
