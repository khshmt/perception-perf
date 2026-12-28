#!/usr/bin/env python3
# tools/record.py  —  usage: pixi run python tools/record.py results/raw/backproject.json
import csv, json, platform, subprocess, sys, datetime, pathlib

def sh(cmd):
    try: return subprocess.check_output(cmd, shell=True, text=True).strip()
    except Exception: return "n/a"

env = {
    "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
    "git_commit": sh("git rev-parse --short HEAD"),
    "git_dirty": sh("git status --porcelain | wc -l"),
    "cpu": platform.processor() or sh("lscpu | grep 'Model name' | cut -d: -f2"),
    "os": platform.platform(),
    "gpu": sh("nvidia-smi --query-gpu=name,driver_version --format=csv,noheader"),
    "gpu_clock_temp": sh("nvidia-smi --query-gpu=clocks.sm,temperature.gpu --format=csv,noheader"),
    "cuda": sh("nvcc --version | tail -1"),
    "compiler": sh("c++ --version | head -1"),
}

data = json.load(open(sys.argv[1]))
out = pathlib.Path("results/results.csv")
rows = [b for b in data["benchmarks"] if b.get("aggregate_name") in ("median", "stddev")]

with out.open("a", newline="") as f:
    w = csv.DictWriter(f, fieldnames=["benchmark", "stat", "real_time", "time_unit", *env])
    if out.stat().st_size == 0: w.writeheader()
    for b in rows:
        w.writerow({"benchmark": b["run_name"], "stat": b["aggregate_name"],
                    "real_time": b["real_time"], "time_unit": b["time_unit"], **env})