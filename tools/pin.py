#!/usr/bin/env python3
"""
tools/pin.py — run a command pinned to one CPU core, on Linux and Windows.

Usage:
    pixi run python tools/pin.py [--cpu N] -- <command> [args...]

The core comes from --cpu, or else from the BENCH_CPU environment variable (the same variable
record.py reads, so the recorded core always matches the one used). With neither, the command
runs unpinned. The affinity is set on this process and inherited by the command it starts.

Requires psutil (pixi add psutil).
"""
import argparse
import os
import subprocess
import sys

import psutil


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cpu", type=int, default=None, help="logical CPU index (default: $BENCH_CPU)")
    ap.add_argument("command", nargs=argparse.REMAINDER, help="command to run, after --")
    args = ap.parse_args()

    cmd = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not cmd:
        ap.error("no command given (put it after --)")

    cpu = args.cpu
    if cpu is None and os.environ.get("BENCH_CPU", "").strip().isdigit():
        cpu = int(os.environ["BENCH_CPU"])

    if cpu is None:
        print("pin.py: warning: no --cpu or BENCH_CPU; running unpinned.", file=sys.stderr)
    else:
        available = list(range(psutil.cpu_count(logical=True)))
        if cpu not in available:
            sys.exit(f"pin.py: CPU {cpu} does not exist (0-{available[-1]}).")
        psutil.Process().cpu_affinity([cpu])
        os.environ["BENCH_CPU"] = str(cpu)        # so a record.py run in the same chain sees it

    sys.exit(subprocess.call(cmd))


if __name__ == "__main__":
    main()
