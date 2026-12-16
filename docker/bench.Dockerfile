# Benchmark image (docs/spec/bench.md §10).
# Every language is built and run inside this one image, under identical
# container limits, so that toolchains, libraries and resources are the same
# for AXP, C, Rust and Zig. Toolchain versions are pinned; checksums verified.
#
# Build:  docker build -f docker/bench.Dockerfile -t axp-bench .
# Run:    sh tools/bench_docker.sh          (applies the resource limits)

FROM ubuntu:24.04@sha256:2cdbdced2e493da98397988c0b9d4da21e8d4e4294a9bda51ee17d2df95e246a

ARG RUST_VERSION=1.100.1
ARG RUST_SHA256=cf0d1dc00dbccc0bc63ec0bdb3da8bafe3e969cb3fbfa36dc5e6205467a50fea

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    PYTHONDONTWRITEBYTECODE=1

# C toolchains (gcc 14, clang 18 from Ubuntu 24.04), Python 3.12 for the
# drivers, binutils as test oracles, perf when the host kernel allows it.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates curl xz-utils util-linux \
      gcc-14 g++-14 clang-18 lld-18 \
      python3 binutils linux-tools-generic \
 && ln -sf /usr/bin/gcc-14 /usr/local/bin/gcc \
 && ln -sf /usr/bin/g++-14 /usr/local/bin/g++ \
 && ln -sf /usr/bin/clang-18 /usr/local/bin/clang \
 && PERF_BIN="$(ls -d /usr/lib/linux-tools/*/perf 2>/dev/null | head -n 1)" \
 && if [ -n "$PERF_BIN" ]; then ln -sf "$PERF_BIN" /usr/local/bin/perf; fi \
 && rm -rf /var/lib/apt/lists/*

# Rust: standalone pinned release, checksum-verified, std only.
RUN curl -fsSL --retry 3 -o /tmp/rust.tar.xz \
      "https://static.rust-lang.org/dist/rust-${RUST_VERSION}-x86_64-unknown-linux-gnu.tar.xz" \
 && echo "${RUST_SHA256}  /tmp/rust.tar.xz" | sha256sum -c - \
 && mkdir /tmp/rust && tar -xJf /tmp/rust.tar.xz -C /tmp/rust --strip-components=1 \
 && /tmp/rust/install.sh --prefix=/opt/rust --components=rustc,rust-std-x86_64-unknown-linux-gnu \
 && rm -rf /tmp/rust /tmp/rust.tar.xz
ENV PATH=/opt/rust/bin:$PATH

# Zig: same pinned version and checksum as CI (tools/install_zig.sh).
COPY tools/install_zig.sh /tmp/install_zig.sh
RUN ZIG_BIN="$(sh /tmp/install_zig.sh /opt/zig | tail -n 1)" \
 && ln -sf "$ZIG_BIN/zig" /usr/local/bin/zig \
 && rm /tmp/install_zig.sh

# The repository is mounted at /work at run time; tools/bench_docker.sh runs
# the container as the invoking host user so build/ stays writable.
WORKDIR /work

RUN gcc --version | head -n 1 && clang --version | head -n 1 \
 && rustc --version && zig version && python3 --version
