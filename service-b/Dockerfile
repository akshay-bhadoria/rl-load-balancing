FROM gradle:8.10-jdk21 AS build

WORKDIR /workspace
COPY build.gradle settings.gradle ./
COPY service-b ./service-b
RUN gradle :service-b:bootJar --no-daemon

FROM eclipse-temurin:21-jre

WORKDIR /app
COPY --from=build /workspace/service-b/build/libs/service-b-0.0.1-SNAPSHOT.jar app.jar

ENTRYPOINT ["java", "-jar", "app.jar"]
