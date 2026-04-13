package com.example.gateway;

import com.example.gateway.GatewayModels.ServiceSnapshot;
import com.example.gateway.GatewayModels.RoutingStats;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

@Component
public class ServiceMetricsRepository {

    private final Map<String, MutableServiceMetrics> metricsByService = new ConcurrentHashMap<>();
    private final GatewayObservationMetrics observationMetrics;

    public ServiceMetricsRepository(GatewayObservationMetrics observationMetrics) {
        this.observationMetrics = observationMetrics;
    }

    public void registerService(String service) {
        metricsByService.computeIfAbsent(service, ignored -> new MutableServiceMetrics());
        observationMetrics.registerService(service);
    }

    public void markRequestStarted(String service) {
        registerService(service);
        int inflight = metricsByService.get(service).inflight.incrementAndGet();
        observationMetrics.updateInflight(service, inflight, totalInflight());
    }

    public void recordResult(String service, long latencyMs, boolean ok, double cpuUsage) {
        registerService(service);
        int inflight = metricsByService.get(service).record(latencyMs, ok, cpuUsage);
        observationMetrics.updateInflight(service, inflight, totalInflight());
    }

    public Map<String, ServiceSnapshot> snapshot() {
        Map<String, ServiceSnapshot> snapshots = new LinkedHashMap<>();
        metricsByService.forEach((service, metrics) -> snapshots.put(service, metrics.toSnapshot(service)));
        return snapshots;
    }

    public int totalInflight() {
        return metricsByService.values().stream().mapToInt(m -> m.inflight.get()).sum();
    }

    public RoutingStats routingStats() {
        long totalRequests = metricsByService.values().stream().mapToLong(m -> m.totalRequests.get()).sum();
        long totalErrors = metricsByService.values().stream().mapToLong(m -> m.totalErrors.get()).sum();
        return new RoutingStats(metricsByService.size(), totalInflight(), totalRequests, totalErrors);
    }

    /**
     * Clear all accumulated metrics but keep services registered.
     * Called between strategy runs during experiments to prevent state leakage
     * while maintaining service registrations needed for routing.
     */
    public void reset() {
        metricsByService.values().forEach(MutableServiceMetrics::reset);
    }

    private static final class MutableServiceMetrics {
        private static final int LATENCY_WINDOW = 100;

        private final AtomicLong totalLatency = new AtomicLong();
        private final AtomicLong totalRequests = new AtomicLong();
        private final AtomicLong totalErrors = new AtomicLong();
        private final AtomicInteger inflight = new AtomicInteger();
        private final Deque<Long> recentLatencies = new ArrayDeque<>();

        private volatile double cpuUsage;
        private volatile Instant updatedAt = Instant.now();

        private synchronized int record(long latencyMs, boolean ok, double cpuUsage) {
            int inflightNow = inflight.updateAndGet(value -> Math.max(0, value - 1));
            totalLatency.addAndGet(latencyMs);
            totalRequests.incrementAndGet();
            if (!ok) {
                totalErrors.incrementAndGet();
            }
            recentLatencies.addLast(latencyMs);
            while (recentLatencies.size() > LATENCY_WINDOW) {
                recentLatencies.removeFirst();
            }
            this.cpuUsage = cpuUsage;
            this.updatedAt = Instant.now();
            return inflightNow;
        }

        private synchronized void reset() {
            totalLatency.set(0);
            totalRequests.set(0);
            totalErrors.set(0);
            inflight.set(0);
            recentLatencies.clear();
            cpuUsage = 0.0;
            updatedAt = Instant.now();
        }

        private synchronized ServiceSnapshot toSnapshot(String service) {
            long requestCount = totalRequests.get();
            long errorCount = totalErrors.get();
            List<Long> sorted = new ArrayList<>(recentLatencies);
            sorted.sort(Long::compareTo);
            double avgLatency = requestCount == 0 ? 0.0 : (double) totalLatency.get() / requestCount;
            double p95Latency = sorted.isEmpty() ? 0.0 : sorted.get(Math.min(sorted.size() - 1, (int) Math.ceil(sorted.size() * 0.95) - 1));
            double errorRate = requestCount == 0 ? 0.0 : (double) errorCount / requestCount;

            return new ServiceSnapshot(
                    service,
                    avgLatency,
                    p95Latency,
                    inflight.get(),
                    errorRate,
                    cpuUsage,
                    requestCount,
                    errorCount,
                    updatedAt
            );
        }
    }
}
