package com.example.gateway;

import com.example.gateway.GatewayModels.ComputeRequest;
import com.example.gateway.GatewayModels.ServiceComputeResponse;
import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpMethod;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpStatusCodeException;
import org.springframework.web.client.RestTemplate;
import org.springframework.web.client.RestClientException;

import java.util.LinkedHashMap;
import java.util.Map;

@Component
public class ServiceClient {

    private final RestTemplate restTemplate;
    private final Map<String, String> serviceUrls = new LinkedHashMap<>();

    public ServiceClient(RestTemplateBuilder builder, RoutingProperties properties, ServiceMetricsRepository metricsRepository) {
        this.restTemplate = builder.build();
        for (RoutingProperties.ServiceDefinition service : properties.services()) {
            serviceUrls.put(service.name(), service.baseUrl());
            metricsRepository.registerService(service.name());
        }
    }

    public ServiceComputeResponse compute(String service, ComputeRequest request) {
        String url = serviceUrls.get(service) + "/compute";
        try {
            ServiceComputeResponse response = restTemplate.exchange(
                    url,
                    HttpMethod.POST,
                    new HttpEntity<>(request),
                    ServiceComputeResponse.class
            ).getBody();
            return response == null
                    ? new ServiceComputeResponse(0, false, service + " returned an empty response")
                    : response;
        } catch (HttpStatusCodeException exception) {
            String message = exception.getResponseBodyAsString();
            if (message == null || message.isBlank()) {
                message = service + " returned HTTP " + exception.getStatusCode().value();
            }
            return new ServiceComputeResponse(0, false, message);
        }
    }

    public double fetchCpuUsage(String service) {
        String url = serviceUrls.get(service) + "/metrics/snapshot";
        try {
            ServiceMetricsSnapshot snapshot = restTemplate.getForObject(url, ServiceMetricsSnapshot.class);
            return snapshot == null ? 0.0 : snapshot.cpuUsage();
        } catch (RestClientException exception) {
            return 0.0;
        }
    }

    public Map<String, String> serviceUrls() {
        return Map.copyOf(serviceUrls);
    }

    private record ServiceMetricsSnapshot(String service, double cpuUsage) {
    }
}
