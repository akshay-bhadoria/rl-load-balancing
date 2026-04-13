package com.example.gateway;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.NotNull;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.validation.annotation.Validated;

import java.util.List;

@Validated
@ConfigurationProperties(prefix = "routing")
public record RoutingProperties(
        @NotBlank String defaultStrategy,
        @NotBlank String rlAgentUrl,
        @NotBlank String metricsLogPath,
        @NotEmpty List<ServiceDefinition> services
) {

    public record ServiceDefinition(
            @NotBlank String name,
            @NotBlank String baseUrl
    ) {
    }
}
