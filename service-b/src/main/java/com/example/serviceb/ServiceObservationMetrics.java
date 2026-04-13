package com.example.serviceb;

import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import org.springframework.stereotype.Component;

import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

@Component
public class ServiceObservationMetrics {

    private final MeterRegistry meterRegistry;
    private final SimulationProperties properties;
    private final AtomicInteger inflightGauge = new AtomicInteger();

    public ServiceObservationMetrics(MeterRegistry meterRegistry, SimulationProperties properties) {
        this.meterRegistry = meterRegistry;
        this.properties = properties;
        Gauge.builder("worker.inflight", inflightGauge, AtomicInteger::get)
                .description("Current in-flight worker requests")
                .tag("service", properties.serviceName())
                .register(meterRegistry);
    }

    public void markStarted() {
        inflightGauge.incrementAndGet();
    }

    public void markFinished(long latencyMs, boolean ok) {
        inflightGauge.updateAndGet(value -> Math.max(0, value - 1));
        Timer.builder("worker.compute.latency")
                .description("Worker compute latency")
                .tag("service", properties.serviceName())
                .register(meterRegistry)
                .record(latencyMs, TimeUnit.MILLISECONDS);
        meterRegistry.counter("worker.compute.count", "service", properties.serviceName(), "outcome", ok ? "success" : "error")
                .increment();
    }
}
