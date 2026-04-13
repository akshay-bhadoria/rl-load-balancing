package com.example.gateway;

import com.example.gateway.GatewayModels.ChoiceRequest;
import com.example.gateway.GatewayModels.ChoiceResponse;
import com.example.gateway.GatewayModels.FeedbackRequest;
import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.http.RequestEntity;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestTemplate;

import java.net.URI;
import java.util.Optional;

@Component
public class RlAgentClient {

    private final RestTemplate restTemplate;
    private final RoutingProperties properties;

    public RlAgentClient(RestTemplateBuilder builder, RoutingProperties properties) {
        this.restTemplate = builder.build();
        this.properties = properties;
    }

    public Optional<ChoiceResponse> choose(ChoiceRequest request) {
        try {
            RequestEntity<ChoiceRequest> entity = RequestEntity
                    .post(URI.create(properties.rlAgentUrl() + "/choose"))
                    .contentType(MediaType.APPLICATION_JSON)
                    .body(request);
            return Optional.ofNullable(restTemplate.exchange(entity, ChoiceResponse.class).getBody());
        } catch (RestClientException exception) {
            return Optional.empty();
        }
    }

    public void sendFeedback(FeedbackRequest feedbackRequest) {
        try {
            HttpEntity<FeedbackRequest> entity = new HttpEntity<>(feedbackRequest);
            restTemplate.exchange(properties.rlAgentUrl() + "/feedback", HttpMethod.POST, entity, Void.class);
        } catch (RestClientException ignored) {
        }
    }
}
