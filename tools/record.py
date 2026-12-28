#!/usr/bin/env python3
"""
tools/record.py — append Google Benchmark results plus the full environment to results/results.csv.

Usage:
    pixi run python tools/record.py build/bench_out.json [--allow-dirty] [--note "text"]

What it does:
  1. Refuses to record if the git tree has uncommitted changes (override with --allow-dirty;
     the row is then marked dirty so it can be filtered out later).
  2. Copies the raw benchmark JSON to results/raw/<name>_<timestamp>_<commit>.json so no run
     is ever overwritten and every CSV row can be traced back to its raw data.
  3. Captures the environment automatically: git, CPU, governor, turbo, OS, GPU (NVIDIA or AMD),
     CUDA/ROCm, compiler, build type and flags from the CMake cache.
  4. Writes one row per benchmark with median, mean, stddev, CV, p90, min, max of real time,
     median CPU time, items/s and the repetition count.
"""
import argparse
import csv
import datetime
import json
import pathlib
import platform
import re
import shutil
import socket
import statistics
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
RESULTS_CSV = ROOT / "results" / "results.csv"
RAW_DIR = ROOT / "results" / "raw"
CMAKE_CACHE = ROOT / "build" / "CMakeCache.txt"


def sh(cmd: str) -> str:
    """Run a shell command; return stripped stdout, or 'n/a' if it fails or prints nothing."""
    try:
        out = subprocess.run(cmd, shell=True, text=True, capture_output=True, cwd=ROOT, timeout=10)
        text = out.stdout.strip()
        return text if out.returncode == 0 and text else "n/a"
    except Exception:
        return "n/a"


def read_file(path: str) -> str:
    try:
        return pathlib.Path(path).read_text().strip()
    except Exception:
        return "n/a"


def cmake_cache_value(key: str) -> str:
    """Read one entry from build/CMakeCache.txt (e.g. CMAKE_BUILD_TYPE)."""
    if not CMAKE_CACHE.exists():
        return "n/a"
    m = re.search(rf"^{re.escape(key)}:[A-Z]+=(.*)$", CMAKE_CACHE.read_text(), re.MULTILINE)
    return m.group(1).strip() if m and m.group(1).strip() else "n/a"


def gpu_info() -> dict:
    """NVIDIA first, then AMD. Clock/temperature are read AFTER the run, so they are idle values."""
    if sh("command -v nvidia-smi") != "n/a":
        return {
            "gpu": sh("nvidia-smi --query-gpu=name,driver_version --format=csv,noheader"),
            "gpu_idle_clock_temp": sh("nvidia-smi --query-gpu=clocks.sm,temperature.gpu --format=csv,noheader"),
            "gpu_toolkit": sh("nvcc --version | tail -1"),
        }
    if sh("command -v rocm-smi") != "n/a":
        return {
            "gpu": sh("rocm-smi --showproductname | grep -m1 'Card series' | cut -d: -f3"),
            "gpu_idle_clock_temp": sh("rocm-smi --showclocks --showtemp | grep -E 'sclk|Temperature' | head -2 | tr '\\n' ' '"),
            "gpu_toolkit": sh("hipcc --version | grep -m1 'HIP version'"),
        }
    return {"gpu": "none", "gpu_idle_clock_temp": "n/a", "gpu_toolkit": "n/a"}


def environment(bench_context: dict) -> dict:
    commit = sh("git rev-parse --short HEAD")
    if commit == "n/a":
        sys.exit("record.py: cannot read the git commit. Is git in the pixi env and is there at least one commit?")
    dirty = sh("git status --porcelain")
    dirty_count = 0 if dirty == "n/a" else len(dirty.splitlines())

    no_turbo = read_file("/sys/devices/system/cpu/intel_pstate/no_turbo")
    env = {
        "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
        "host": socket.gethostname(),
        "git_commit": commit,
        "git_dirty_files": dirty_count,
        "cpu": sh("lscpu | grep -m1 'Model name' | cut -d: -f2 | xargs"),
        "cpu_governor": read_file("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"),
        "cpu_turbo": "n/a" if no_turbo == "n/a" else ("off" if no_turbo == "1" else "on"),
        "cpu_scaling_reported": bench_context.get("cpu_scaling_enabled", "n/a"),
        "load_avg_1m": (bench_context.get("load_avg") or ["n/a"])[0],
        "os": platform.platform(),
        **gpu_info(),
        "compiler": sh("c++ --version | head -1"),
        "build_type": cmake_cache_value("CMAKE_BUILD_TYPE"),
        "cxx_flags": " ".join(v for v in (cmake_cache_value("CMAKE_CXX_FLAGS"),
                                          cmake_cache_value("CMAKE_CXX_FLAGS_RELEASE")) if v != "n/a") or "n/a",
        "cuda_flags": " ".join(v for v in (cmake_cache_value("CMAKE_CUDA_FLAGS"),
                                           cmake_cache_value("CMAKE_CUDA_FLAGS_RELEASE")) if v != "n/a") or "n/a",
        "cuda_arch": cmake_cache_value("CMAKE_CUDA_ARCHITECTURES"),
        "benchmark_lib": bench_context.get("library_version", "n/a"),
    }
    return env


def percentile(values, q):
    """Linear-interpolation percentile, q in [0, 100]."""
    xs = sorted(values)
    if len(xs) == 1:
        return xs[0]
    pos = (len(xs) - 1) * q / 100
    lo, hi = int(pos), min(int(pos) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def summarize(benchmarks: list) -> list:
    """Group per-repetition rows by benchmark name and compute the statistics ourselves."""
    groups = {}
    for b in benchmarks:
        if b.get("run_type") == "iteration" and not b.get("error_occurred"):
            groups.setdefault(b["run_name"], []).append(b)

    rows = []
    for name, reps in groups.items():
        real = [r["real_time"] for r in reps]
        cpu = [r["cpu_time"] for r in reps]
        items = [r["items_per_second"] for r in reps if "items_per_second" in r]
        mean = statistics.fmean(real)
        std = statistics.stdev(real) if len(real) > 1 else 0.0
        rows.append({
            "benchmark": name,
            "time_unit": reps[0]["time_unit"],
            "repetitions": len(reps),
            "iterations_per_rep": reps[0]["iterations"],
            "real_median": statistics.median(real),
            "real_mean": mean,
            "real_stddev": std,
            "real_cv_pct": 100 * std / mean if mean else 0.0,
            "real_p90": percentile(real, 90),
            "real_min": min(real),
            "real_max": max(real),
            "cpu_median": statistics.median(cpu),
            "items_per_second_median": statistics.median(items) if items else "n/a",
        })
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("json", type=pathlib.Path, help="Google Benchmark JSON output")
    ap.add_argument("--allow-dirty", action="store_true", help="record even with uncommitted changes")
    ap.add_argument("--note", default="", help="free-text note stored with every row of this run")
    args = ap.parse_args()

    data = json.loads(args.json.read_text())
    env = environment(data.get("context", {}))

    if env["git_dirty_files"] and not args.allow_dirty:
        sys.exit(f"record.py: {env['git_dirty_files']} uncommitted change(s). Commit first, "
                 "or pass --allow-dirty (the rows will be marked dirty).")
    if env["cpu_governor"] not in ("performance", "n/a"):
        print(f"record.py: warning: CPU governor is '{env['cpu_governor']}', not 'performance'. "
              "Timings may be noisy (sudo cpupower frequency-set -g performance).", file=sys.stderr)

    rows = summarize(data.get("benchmarks", []))
    if not rows:
        sys.exit("record.py: no per-repetition results found. Run the benchmark with --benchmark_repetitions=N "
                 "and without --benchmark_report_aggregates_only.")

    # Keep the raw file: never overwritten, traceable from every CSV row.
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    stamp = env["timestamp"].replace(":", "").replace("-", "")
    raw_copy = RAW_DIR / f"{args.json.stem}_{stamp}_{env['git_commit']}.json"
    shutil.copy2(args.json, raw_copy)

    fieldnames = list(rows[0].keys()) + list(env.keys()) + ["note", "raw_file"]
    RESULTS_CSV.parent.mkdir(parents=True, exist_ok=True)
    new_file = not RESULTS_CSV.exists() or RESULTS_CSV.stat().st_size == 0
    if not new_file:
        with RESULTS_CSV.open(newline="") as f:
            existing = next(csv.reader(f), [])
        if existing != fieldnames:
            sys.exit(f"record.py: {RESULTS_CSV} has a different column layout. Rename it "
                     "(e.g. results_v1.csv) and run again to start a new file.")

    with RESULTS_CSV.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        if new_file:
            w.writeheader()
        for r in rows:
            w.writerow({**r, **env, "note": args.note, "raw_file": raw_copy.relative_to(ROOT).as_posix()})

    print(f"record.py: {len(rows)} benchmark(s) recorded at {env['git_commit']}"
          f"{' (dirty)' if env['git_dirty_files'] else ''} -> {RESULTS_CSV.relative_to(ROOT)}")
    for r in rows:
        print(f"  {r['benchmark']:<32} median {r['real_median']:>14.1f} {r['time_unit']}  "
              f"p90 {r['real_p90']:>14.1f}  cv {r['real_cv_pct']:.1f}%")


if __name__ == "__main__":
    main()