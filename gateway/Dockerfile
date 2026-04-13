FROM gradle:8.10-jdk21 AS build

WORKDIR /workspace
COPY build.gradle settings.gradle ./
COPY gateway ./gateway
RUN gradle :gateway:bootJar --no-daemon

FROM eclipse-temurin:21-jre

WORKDIR /app
COPY --from=build /workspace/gateway/build/libs/gateway-0.0.1-SNAPSHOT.jar app.jar

ENTRYPOINT ["java", "-jar", "app.jar"]
