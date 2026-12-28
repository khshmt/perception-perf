# perception-perf

Profiling, benchmarking and optimizing SLAM and 3D perception workloads across CPU and GPU (CUDA, HIP), with reproducible, measured results.

Every benchmark run is pinned to one CPU core and recorded with its full environment (commit, CPU, GPU, compiler flags, power policy) in `results/results.csv`, with the raw output kept in `results/raw/`.

## Requirements

- [pixi](https://pixi.sh)
- NVIDIA GPU with a recent driver
- Windows only: Visual Studio Build Tools (MSVC); run commands from a Developer Command Prompt

## Install

```bash
git clone https://github.com/khshmt/perception-perf.git
cd perception-perf
pixi install
```

## Build

```bash
pixi run build
```

## Run

```bash
pixi run bench-backproject
```

The benchmark runs pinned to the core set by `BENCH_CPU` in `pixi.toml`. On hybrid CPUs, choose a P-core (on Linux: `cat /sys/devices/cpu_core/cpus`).

For stable timings on Linux, set the performance governor first:

```bash
sudo cpupower frequency-set -g performance
```

Results are only recorded from a clean git tree. Commit first, or pass `--allow-dirty` to `tools/record.py`.

## Layout

| Path | Contents |
|---|---|
| `benchmarks/` | Benchmark sources (Google Benchmark) |
| `tools/record.py` | Records results and environment to `results/results.csv` |
| `tools/pin.py` | Runs a command pinned to one CPU core (Linux and Windows) |
| `results/` | Recorded results and raw benchmark output |
