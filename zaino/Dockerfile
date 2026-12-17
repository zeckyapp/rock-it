# Zaino for Zecky Rock it: the upstream release with one small Rock it patch.
#
# Builds for the platform it runs on (arm64 on a Raspberry Pi, amd64 on a PC).
# Upstream: https://github.com/umbriel-sys/zaino (Apache-2.0, ZingoLabs and
# contributors). Only an amd64 image is published there, so Rock it builds its
# own. The build fetches one exact commit and checks it.

# NU8: Zaino 0.12.0 knows NU8 (Mainnet block 3,685,000). Until 0.10.2 Rock it
# carried two patches for subtree roots and tree states without an index.
# patches/0001: at start, Zaino 0.12.0 fetches every side-chain tip Zakura
# lists in getchaintips, and stops if one is not served; Zakura lists side
# tips its getblock does not serve. The patch skips such a tip.
# patches/0002: GetSubtreeRoots fetched each root's completing block in full
# from the node (over a thousand for Sapling) and timed out after 120 s on a
# Pi; the patch sends the height and leaves the hash empty, as Rock it did
# with Zaino 0.10.2. Wallets on the ECC SDK do not use the hash.
# The tag is for reference only; the commit decides what is built.
ARG ZAINO_TAG=zainod-0.12.0
ARG ZAINO_COMMIT=daf93adb955dee6ad62e40df4d5da5a32a72d161
# The toolchain Zaino 0.12.0 names in its rust-toolchain.toml.
ARG RUST_TOOLCHAIN=1.96.0

# The digests pin the exact base images; the tags say what they are. To
# update: look up each tag's current digest on Docker Hub and replace both.
FROM docker.io/library/rust:1.98.0-bookworm@sha256:82150a52ec202c1b14d7817e14516c392bb7f5cfebd88f1ed531cb37ebd39922 AS builder
ARG ZAINO_COMMIT
ARG RUST_TOOLCHAIN
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      pkg-config clang cmake make protobuf-compiler git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
RUN rustup toolchain install "${RUST_TOOLCHAIN}" --profile minimal
WORKDIR /src
RUN git init -q . \
 && git remote add origin https://github.com/umbriel-sys/zaino.git \
 && git fetch -q --depth 1 origin "${ZAINO_COMMIT}" \
 && git checkout -q FETCH_HEAD \
 && test "$(git rev-parse HEAD)" = "${ZAINO_COMMIT}"
COPY patches/ /patches/
RUN git apply /patches/*.patch
RUN cargo install --locked --path packages/zainod --bin zainod --root /out

FROM docker.io/library/debian:bookworm-slim@sha256:7c7b2c966bc9ee8cedfeef67e0e279108992c77681fa595db4a9d65c06ccc587
LABEL org.opencontainers.image.source="https://github.com/zeckyapp/rock-it" \
      org.opencontainers.image.description="Zaino light-wallet server (upstream 0.12.0, unchanged) for Zecky Rock it" \
      org.opencontainers.image.licenses="Apache-2.0"
# Zaino's RPC client loads the system root certificates when it starts, even
# for a plain connection to the node, and fails without them.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates \
 && rm -rf /var/lib/apt/lists/*
# Zaino refuses to run as root.
RUN groupadd --gid 1000 zaino \
 && useradd --uid 1000 --gid 1000 --home-dir /home/zaino --create-home zaino \
 && mkdir -p /app/config /app/data \
 && chown -R 1000:1000 /app
COPY --from=builder /out/bin/zainod /usr/local/bin/zainod
USER 1000:1000
ENV HOME=/home/zaino
EXPOSE 8137
ENTRYPOINT ["zainod"]
CMD ["start", "--config", "/app/config/zainod.toml"]
