package com.example.gateway;

import org.springframework.stereotype.Component;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.time.Instant;

@Component
public class MetricsCsvLogger {

    private static final String HEADER = "timestamp,service,latency_ms,success,queue_len,strategy%n";

    private final Path logPath;

    public MetricsCsvLogger(RoutingProperties properties) {
        this.logPath = Path.of(properties.metricsLogPath());
        initialize();
    }

    public synchronized void log(String service, long latencyMs, boolean success, int queueLength, String strategy) {
        String row = "%s,%s,%d,%s,%d,%s%n".formatted(
                Instant.now(),
                service,
                latencyMs,
                success,
                queueLength,
                strategy
        );
        try {
            Files.writeString(logPath, row, StandardOpenOption.CREATE, StandardOpenOption.APPEND);
        } catch (IOException exception) {
            throw new IllegalStateException("Failed to write gateway metrics log", exception);
        }
    }

    private void initialize() {
        try {
            Files.createDirectories(logPath.getParent());
            if (!Files.exists(logPath)) {
                Files.writeString(logPath, HEADER, StandardOpenOption.CREATE_NEW);
            }
        } catch (IOException exception) {
            throw new IllegalStateException("Failed to initialize metrics log", exception);
        }
    }
}
