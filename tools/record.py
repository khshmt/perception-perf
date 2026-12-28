#!/usr/bin/env python3
"""
tools/record.py — append Google Benchmark results plus the full environment to results/results.csv.
Runs on Linux and Windows (no shell utilities needed; everything is parsed in Python).

Usage:
    pixi run python tools/record.py build/bench_out.json [--allow-dirty] [--note "text"]

What it does:
  1. Refuses to record if the git tree has uncommitted changes (override with --allow-dirty;
     the row is then marked dirty so it can be filtered out later).
  2. Copies the raw benchmark JSON to results/raw/<name>_<timestamp>_<commit>.json so no run
     is ever overwritten and every CSV row can be traced back to its raw data.
  3. Captures the environment automatically: git, CPU, power policy, turbo, OS, GPU (NVIDIA or AMD),
     CUDA/ROCm, compiler, build type, the exact compile flags (from compile_commands.json),
     and the core the benchmark was pinned to (P-core or E-core on hybrid CPUs, Linux only).
  4. Writes one row per benchmark with median, mean, stddev, CV, p90, min, max of real time,
     median CPU time, items/s and the repetition count.
"""
import argparse
import csv
import datetime
import json
import os
import pathlib
import platform
import re
import shlex
import shutil
import socket
import statistics
import subprocess
import sys

IS_WINDOWS = os.name == "nt"
ROOT = pathlib.Path(__file__).resolve().parent.parent
RESULTS_CSV = ROOT / "results" / "results.csv"
RAW_DIR = ROOT / "results" / "raw"
BUILD_DIR = ROOT / "build"
CMAKE_CACHE = BUILD_DIR / "CMakeCache.txt"
COMPILE_COMMANDS = BUILD_DIR / "compile_commands.json"
NA = "n/a"


# --------------------------------------------------------------------------- helpers

def run(args, use_stderr=False) -> str:
    """Run a program (no shell). Return stripped stdout (or stderr), or 'n/a' if missing or failing."""
    exe = shutil.which(args[0]) if not os.path.isabs(args[0]) else args[0]
    if not exe:
        return NA
    try:
        out = subprocess.run([exe, *args[1:]], text=True, capture_output=True, cwd=ROOT, timeout=15,
                             encoding="utf-8", errors="replace")
        text = (out.stderr if use_stderr else out.stdout).strip()
        return text if text and (out.returncode == 0 or use_stderr) else NA
    except Exception:
        return NA


def first_line(text: str) -> str:
    return text.splitlines()[0].strip() if text and text != NA else NA


def last_line(text: str) -> str:
    return text.splitlines()[-1].strip() if text and text != NA else NA


def read_file(path) -> str:
    try:
        return pathlib.Path(path).read_text(encoding="utf-8").strip() or NA
    except Exception:
        return NA


def cmake_cache_value(key: str) -> str:
    """Read one entry from build/CMakeCache.txt (e.g. CMAKE_BUILD_TYPE)."""
    text = read_file(CMAKE_CACHE)
    if text == NA:
        return NA
    m = re.search(rf"^{re.escape(key)}:[A-Z]+=(.*)$", text, re.MULTILINE)
    return m.group(1).strip() if m and m.group(1).strip() else NA


def in_cpu_list(cpu: int, text: str) -> bool:
    """True if cpu is in a Linux CPU list such as '0-7,16-23'."""
    if text == NA:
        return False
    for part in text.split(","):
        lo, _, hi = part.strip().partition("-")
        if lo.isdigit() and int(lo) <= cpu <= int(hi or lo):
            return True
    return False


# --------------------------------------------------------------------------- environment

def git_info() -> dict:
    commit = run(["git", "rev-parse", "--short", "HEAD"])
    if commit == NA:
        sys.exit("record.py: cannot read the git commit. Is git in the pixi env and is there at least one commit?")
    status = run(["git", "status", "--porcelain"])
    dirty = 0 if status == NA else len(status.splitlines())
    return {"git_commit": commit, "git_dirty_files": dirty}


def cpu_name() -> str:
    if IS_WINDOWS:
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
        except Exception:
            return platform.processor() or NA
    for line in read_file("/proc/cpuinfo").splitlines():
        if line.lower().startswith("model name"):
            return line.split(":", 1)[1].strip()
    return platform.processor() or NA


def cpu_policy() -> dict:
    """Linux: scaling governor and turbo. Windows: active power plan."""
    if IS_WINDOWS:
        scheme = run(["powercfg", "/getactivescheme"])
        m = re.search(r"\((.+)\)", scheme) if scheme != NA else None
        return {"cpu_policy": m.group(1) if m else NA, "cpu_turbo": NA}
    no_turbo = read_file("/sys/devices/system/cpu/intel_pstate/no_turbo")
    if no_turbo == NA:                                    # AMD / acpi-cpufreq
        boost = read_file("/sys/devices/system/cpu/cpufreq/boost")
        turbo = NA if boost == NA else ("on" if boost == "1" else "off")
    else:
        turbo = "off" if no_turbo == "1" else "on"
    return {"cpu_policy": read_file("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"), "cpu_turbo": turbo}


def cpu_pinning() -> dict:
    """Core the benchmark was pinned to (BENCH_CPU, set by the pixi task) and its type on hybrid CPUs."""
    cpu = os.environ.get("BENCH_CPU", "").strip()
    if not cpu.isdigit():
        return {"bench_cpu": "unpinned", "bench_cpu_type": NA}
    n = int(cpu)
    if IS_WINDOWS:
        kind = NA                                         # not detectable here; check Task Manager / docs
    elif in_cpu_list(n, read_file("/sys/devices/cpu_core/cpus")):
        kind = "P-core"
    elif in_cpu_list(n, read_file("/sys/devices/cpu_atom/cpus")):
        kind = "E-core"
    else:
        kind = "uniform"                                  # not a hybrid CPU
    return {"bench_cpu": cpu, "bench_cpu_type": kind}


def gpu_info() -> dict:
    """NVIDIA first, then AMD. Clock/temperature are read AFTER the run, so they are idle values."""
    if shutil.which("nvidia-smi"):
        return {
            "gpu": first_line(run(["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"])),
            "gpu_idle_clock_temp": first_line(run(["nvidia-smi", "--query-gpu=clocks.sm,temperature.gpu",
                                                   "--format=csv,noheader"])),
            "gpu_toolkit": last_line(run(["nvcc", "--version"])),
        }
    if shutil.which("rocm-smi"):
        name = run(["rocm-smi", "--showproductname"])
        m = re.search(r"Card [Ss]eries:\s*(.+)", name) if name != NA else None
        clocks = run(["rocm-smi", "--showclocks", "--showtemp"])
        picked = [l.strip() for l in clocks.splitlines() if re.search(r"sclk|Temperature", l)][:2] if clocks != NA else []
        hip = run(["hipcc", "--version"])
        hip_line = next((l for l in hip.splitlines() if "HIP version" in l), NA) if hip != NA else NA
        return {"gpu": m.group(1).strip() if m else NA,
                "gpu_idle_clock_temp": " | ".join(picked) or NA,
                "gpu_toolkit": hip_line.strip()}
    return {"gpu": "none", "gpu_idle_clock_temp": NA, "gpu_toolkit": NA}


def compiler_version() -> str:
    """Version of the C++ compiler CMake actually used; falls back to whatever is on PATH."""
    path = cmake_cache_value("CMAKE_CXX_COMPILER")
    candidates = [path] if path != NA else []
    candidates += ["c++", "g++", "clang++", "cl"]
    for c in candidates:
        if pathlib.Path(c).stem.lower() == "cl":           # MSVC prints its banner to stderr, has no --version
            v = first_line(run([c], use_stderr=True))
        else:
            v = first_line(run([c, "--version"]))
        if v != NA:
            return v
    return NA


def looks_like_path(token: str) -> bool:
    t = token.strip('"')
    if re.match(r"^[A-Za-z]:[\\/]", t):                    # C:\... or C:/...
        return True
    if t.startswith("/") and ("/" in t[1:] or "\\" in t[1:]):   # /usr/... (MSVC flags like /O2 have no 2nd slash)
        return True
    return t.lower().endswith((".cu", ".cpp", ".cc", ".cxx", ".c", ".o", ".obj", ".d", ".pdb"))


def compile_flags(executable: str) -> str:
    """The flags the benchmark source was ACTUALLY compiled with, from build/compile_commands.json.
    (CMakeCache.txt is not reliable: a set() in CMakeLists.txt shadows the cached value.)
    Needs set(CMAKE_EXPORT_COMPILE_COMMANDS ON) and a Ninja or Makefile generator
    (Visual Studio generators do not write compile_commands.json)."""
    if not COMPILE_COMMANDS.exists():
        return "n/a (enable CMAKE_EXPORT_COMPILE_COMMANDS; use Ninja on Windows)"
    stem = pathlib.Path(executable.replace("\\", "/")).stem
    for entry in json.loads(COMPILE_COMMANDS.read_text(encoding="utf-8")):
        if pathlib.Path(entry["file"].replace("\\", "/")).stem != stem:
            continue
        if "arguments" in entry:
            tokens = entry["arguments"][1:]
        else:
            tokens = shlex.split(entry["command"], posix=not IS_WINDOWS)[1:]
        keep, skip_next = [], False
        takes_value = {"-o", "-isystem", "-I", "-x", "-MT", "-MF", "-include"}
        for t in tokens:
            if skip_next:
                skip_next = False
                continue
            if t in takes_value:
                skip_next = True
                continue
            if t in ("-c", "/c", "-MD", "/nologo") or t.startswith(("-I", "-isystem", "/I", "/Fo", "/Fd", "/Fe", "-Fo")):
                continue
            if looks_like_path(t):
                continue
            keep.append(t)
        return " ".join(keep)
    return f"n/a (no compile command for {stem})"


def environment(bench_context: dict) -> dict:
    return {
        "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
        "host": socket.gethostname(),
        **git_info(),
        "cpu": cpu_name(),
        **cpu_policy(),
        **cpu_pinning(),
        "cpu_scaling_reported": bench_context.get("cpu_scaling_enabled", NA),
        "load_avg_1m": (bench_context.get("load_avg") or [NA])[0],
        "os": platform.platform(),
        **gpu_info(),
        "compiler": compiler_version(),
        "build_type": cmake_cache_value("CMAKE_BUILD_TYPE"),
        "generator": cmake_cache_value("CMAKE_GENERATOR"),
        "compile_flags": compile_flags(bench_context.get("executable", "")),
        "benchmark_lib": bench_context.get("library_version", NA),
    }


# --------------------------------------------------------------------------- statistics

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
            "items_per_second_median": statistics.median(items) if items else NA,
        })
    return rows


# --------------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("json", type=pathlib.Path, help="Google Benchmark JSON output")
    ap.add_argument("--allow-dirty", action="store_true", help="record even with uncommitted changes")
    ap.add_argument("--note", default="", help="free-text note stored with every row of this run")
    args = ap.parse_args()

    data = json.loads(args.json.read_text(encoding="utf-8"))
    env = environment(data.get("context", {}))

    if env["git_dirty_files"] and not args.allow_dirty:
        sys.exit(f"record.py: {env['git_dirty_files']} uncommitted change(s). Commit first, "
                 "or pass --allow-dirty (the rows will be marked dirty).")
    if env["bench_cpu"] == "unpinned":
        print("record.py: warning: benchmark was not pinned to a core (set BENCH_CPU and run through "
              "tools/pin.py). On a hybrid P/E-core CPU, unpinned timings can differ by 2x.", file=sys.stderr)
    elif env["bench_cpu_type"] == "E-core":
        print(f"record.py: warning: BENCH_CPU={env['bench_cpu']} is an E-core.", file=sys.stderr)
    policy = env["cpu_policy"].lower()
    if policy != NA and "performance" not in policy:
        hint = "powercfg /setactive SCHEME_MIN (High performance)" if IS_WINDOWS \
            else "sudo cpupower frequency-set -g performance"
        print(f"record.py: warning: CPU policy is '{env['cpu_policy']}'. Timings may be noisy ({hint}).",
              file=sys.stderr)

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
        with RESULTS_CSV.open(newline="", encoding="utf-8") as f:
            existing = next(csv.reader(f), [])
        if existing != fieldnames:
            sys.exit(f"record.py: {RESULTS_CSV.relative_to(ROOT)} has a different column layout. Rename it "
                     "(e.g. results_v2.csv) and run again to start a new file.")

    with RESULTS_CSV.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        if new_file:
            w.writeheader()
        for r in rows:
            w.writerow({**r, **env, "note": args.note, "raw_file": raw_copy.relative_to(ROOT).as_posix()})

    print(f"record.py: {len(rows)} benchmark(s) recorded at {env['git_commit']}"
          f"{' (dirty)' if env['git_dirty_files'] else ''} -> {RESULTS_CSV.relative_to(ROOT).as_posix()}")
    for r in rows:
        print(f"  {r['benchmark']:<32} median {r['real_median']:>14.1f} {r['time_unit']}  "
              f"p90 {r['real_p90']:>14.1f}  cv {r['real_cv_pct']:.1f}%")


if __name__ == "__main__":
    main()
