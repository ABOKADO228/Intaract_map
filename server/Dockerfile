# syntax=docker/dockerfile:1
FROM rust:1.97.1-trixie AS build
WORKDIR /build
COPY Cargo.toml Cargo.lock ./
COPY src ./src
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/usr/local/cargo/git \
    cargo build --release --locked --bins \
    && mkdir /out \
    && cp target/release/intaract-map-server target/release/import-legacy /out/ \
    && strip /out/*

FROM debian:trixie-slim AS runtime
ARG VERSION=dev
LABEL org.opencontainers.image.title="Intaract Map Server" \
      org.opencontainers.image.description="Well mapping, offline synchronization and shared data API" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.source="https://github.com/ABOKADO228/Intaract_map"
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl libgcc-s1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 map \
    && useradd --uid 10001 --gid map --no-create-home --shell /usr/sbin/nologin map
COPY --from=build /out/ /usr/local/bin/
COPY icon.svg /usr/share/intaract-map/icon.svg
USER 10001:10001
WORKDIR /tmp
ENV MAP_SERVER_BIND=0.0.0.0:8080
EXPOSE 8080
STOPSIGNAL SIGINT
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl --fail --silent --show-error --max-time 4 --user "map:${MAP_SERVER_PASSWORD:-$MAP_API_TOKEN}" http://127.0.0.1:8080/health > /dev/null || exit 1
ENTRYPOINT ["/usr/local/bin/intaract-map-server"]
