#!/bin/sh
# Run the benchmarks inside the pinned benchmark image with identical resource
# limits for every language (docs/spec/bench.md §10).
#
# Every implementation (AXP, C, Rust, Zig) runs in the same container, on the
# same pinned CPU set, with the same memory cap, no swap, no network.
#
# Usage: sh tools/bench_docker.sh [extra bench.py args]
# Environment (defaults in brackets):
#   AXP_BENCH_IMAGE   image tag                         [axp-bench]
#   AXP_BENCH_CPUSET  host CPUs, pinned and exclusive   [1]   (one core: single-thread benches)
#   AXP_BENCH_MEMORY  memory cap, swap disabled         [4g]
#   AXP_BENCH_PIDS    process limit                     [256]
#   AXP_BENCH_RUNNER  runner label (shared|bench-x86_64) [shared]
#   AXP_BENCH_BUILD   1 = build the image first          [1]
set -eu

IMAGE="${AXP_BENCH_IMAGE:-axp-bench}"
CPUSET="${AXP_BENCH_CPUSET:-1}"
MEMORY="${AXP_BENCH_MEMORY:-4g}"
PIDS="${AXP_BENCH_PIDS:-256}"
RUNNER="${AXP_BENCH_RUNNER:-shared}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if [ "${AXP_BENCH_BUILD:-1}" = "1" ]; then
    docker build -f "$ROOT/docker/bench.Dockerfile" -t "$IMAGE" "$ROOT"
fi

mkdir -p "$ROOT/build/bench"

# Limits:
#   --cpuset-cpus       pin to fixed cores (no CFS quota: quotas cause throttling noise)
#   --memory/-swap      same cap for every language, swap disabled
#   --pids-limit        bound fork bombs from a broken harness
#   --network none      no network during measurement
#   --cap-add PERFMON   allow perf_event_open for hardware counters when the host permits
#   --read-only + tmpfs immutable image, scratch space in RAM-backed /tmp
exec docker run --rm \
    --user "$(id -u):$(id -g)" \
    --cpuset-cpus="$CPUSET" \
    --memory="$MEMORY" --memory-swap="$MEMORY" \
    --pids-limit="$PIDS" \
    --network none \
    --cap-add PERFMON \
    --security-opt seccomp=unconfined \
    --read-only --tmpfs /tmp:rw,exec,size=1g \
    -e AXP_BENCH_CONTAINER=1 \
    -e AXP_BENCH_CPUSET="$CPUSET" \
    -e AXP_BENCH_MEMORY="$MEMORY" \
    -e AXP_BENCH_RUNNER="$RUNNER" \
    -e HOME=/tmp \
    -v "$ROOT:/work" \
    "$IMAGE" \
    python3 tools/bench.py --out build/bench/report.json "$@"
