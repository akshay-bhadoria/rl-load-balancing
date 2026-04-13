package com.example.servicec;

import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.validation.annotation.Validated;

@Validated
@ConfigurationProperties(prefix = "simulation")
public record SimulationProperties(
        @NotBlank String serviceName,
        @Min(0) int baseLatencyMs,
        @Min(0) int jitterMs,
        @DecimalMin("0.0") @DecimalMax("1.0") double errorRate
) {
}
