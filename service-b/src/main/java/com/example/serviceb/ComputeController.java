package com.example.serviceb;

import com.sun.management.OperatingSystemMXBean;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

import java.lang.management.ManagementFactory;
import java.util.concurrent.ThreadLocalRandom;

import static org.springframework.http.HttpStatus.SERVICE_UNAVAILABLE;

@RestController
public class ComputeController {

    private final SimulationProperties properties;
    private final ServiceObservationMetrics observationMetrics;

    public ComputeController(SimulationProperties properties, ServiceObservationMetrics observationMetrics) {
        this.properties = properties;
        this.observationMetrics = observationMetrics;
    }

    @PostMapping("/compute")
    public ComputeResponse compute(@Valid @RequestBody ComputeRequest request) throws InterruptedException {
        observationMetrics.markStarted();
        long simulatedLatency = properties.baseLatencyMs() + ThreadLocalRandom.current().nextLong(properties.jitterMs() + 1L);
        try {
            Thread.sleep(simulatedLatency);

            boolean ok = ThreadLocalRandom.current().nextDouble() >= properties.errorRate();
            observationMetrics.markFinished(simulatedLatency, ok);
            if (!ok) {
                throw new ResponseStatusException(SERVICE_UNAVAILABLE, properties.serviceName() + " simulated failure");
            }

            return new ComputeResponse(simulatedLatency, true, properties.serviceName() + " processed payload");
        } catch (InterruptedException exception) {
            observationMetrics.markFinished(simulatedLatency, false);
            Thread.currentThread().interrupt();
            throw exception;
        }
    }

    @GetMapping("/metrics/snapshot")
    public MetricsSnapshot snapshot() {
        OperatingSystemMXBean osBean = ManagementFactory.getPlatformMXBean(OperatingSystemMXBean.class);
        double cpu = osBean == null ? 0.0 : Math.max(0.0, osBean.getProcessCpuLoad());
        return new MetricsSnapshot(properties.serviceName(), cpu);
    }

    public record ComputeRequest(@NotBlank String payload) {
    }

    public record ComputeResponse(long latencyMs, boolean ok, String message) {
    }

    public record MetricsSnapshot(String service, double cpuUsage) {
    }
}
