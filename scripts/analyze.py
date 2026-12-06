import csv
import statistics
from pathlib import Path
from collections import Counter

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def read_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def summarize(rows: list[dict], key: str) -> dict:
    vals = []
    for r in rows:
        v = r.get(key, "")
        if v in ("", None, "True", "False", "SKIP_TARGET_IN_TABLE", "SKIP_NO_CONTACTS"):
            continue
        try:
            vals.append(float(v))
        except ValueError:
            continue
    if not vals:
        return {}
    vals_sorted = sorted(vals)
    return {
        "n": len(vals),
        "min": min(vals),
        "max": max(vals),
        "median": statistics.median(vals),
        "mean": statistics.mean(vals),
        "p95": vals_sorted[int(len(vals_sorted) * 0.95)] if len(vals_sorted) >= 20 else None,
    }


def main():
    results = Path("results")
    out = Path("results/plots")
    out.mkdir(parents=True, exist_ok=True)

    # Lookup stats: star vs ring
    for scheme in ["star", "ring"]:
        path = results / f"lookups_{scheme}_N13.csv"
        if not path.exists():
            print(f"[skip] {path} not found")
            continue
        rows = read_csv(path)
        print(f"\n=== {scheme.upper()} lookups ({len(rows)} rows) ===")
        for k in ["iters", "rpc_count", "duration_ms"]:
            s = summarize(rows, k)
            if s:
                p95 = f"{s['p95']}" if s["p95"] is not None else "n/a (<20)"
                print(f"  {k}: n={s['n']}, min={s['min']}, median={s['median']}, "
                      f"mean={s['mean']:.1f}, max={s['max']}, p95={p95}")
        success = sum(1 for r in rows if r.get("target_found") == "True")
        if rows:
            print(f"  success rate: {success}/{len(rows)} = {success * 100 // len(rows)}%")

    # Failure stats
    fail_path = results / "failures_star_N13.csv"
    if fail_path.exists():
        rows = read_csv(fail_path)
        print(f"\n=== FAILURES ({len(rows)} rows) ===")
        for ftype in ["replica_failure", "relay_failure", "bootstrap_failure"]:
            subset = [r for r in rows if r.get("failure_type") == ftype]
            if not subset:
                continue
            times = [float(r["recovery_time_ms"]) for r in subset if r.get("recovery_time_ms")]
            ok = sum(1 for r in subset if r.get("success") == "True")
            if times:
                print(f"  {ftype}: n={len(subset)}, ok={ok}, "
                      f"median={statistics.median(times):.0f}ms, max={max(times):.0f}ms")

    # Plot 1: duration histogram (star vs ring)
    fig, ax = plt.subplots()
    for scheme in ["star", "ring"]:
        path = results / f"lookups_{scheme}_N13.csv"
        if not path.exists():
            continue
        rows = read_csv(path)
        durations = [float(r["duration_ms"]) for r in rows if r.get("duration_ms")]
        ax.hist(durations, bins=15, alpha=0.6, label=scheme)
    ax.set_xlabel("lookup duration, ms")
    ax.set_ylabel("count")
    ax.set_title("Lookup duration: star vs ring (N=13)")
    ax.legend()
    plt.tight_layout()
    plt.savefig(out / "lookup_duration_hist.png", dpi=120)
    plt.close()
    print(f"\nSaved {out / 'lookup_duration_hist.png'}")

    # Plot 2: iters histogram
    fig, ax = plt.subplots()
    for scheme in ["star", "ring"]:
        path = results / f"lookups_{scheme}_N13.csv"
        if not path.exists():
            continue
        rows = read_csv(path)
        iters = [int(r["iters"]) for r in rows if r.get("iters")]
        c = Counter(iters)
        labels = [f"{k}" for k in sorted(c.keys())]
        values = [c[int(k)] for k in labels]
        ax.bar([f"{l} ({scheme})" for l in labels], values, alpha=0.6)
    ax.set_ylabel("count")
    ax.set_title("Lookup iterations: star vs ring (N=13)")
    plt.xticks(rotation=45, ha="right")
    plt.tight_layout()
    plt.savefig(out / "lookup_iters_hist.png", dpi=120)
    plt.close()
    print(f"Saved {out / 'lookup_iters_hist.png'}")

    # Plot 3: recovery times by failure type
    if fail_path.exists():
        rows = read_csv(fail_path)
        types = ["replica_failure", "relay_failure", "bootstrap_failure"]
        data = []
        labels = []
        for t in types:
            d = [float(r["recovery_time_ms"]) for r in rows
                 if r.get("failure_type") == t and r.get("recovery_time_ms")]
            if d:
                data.append(d)
                labels.append(t)
        if data:
            fig, ax = plt.subplots()
            ax.boxplot(data, tick_labels=labels)
            ax.set_ylabel("recovery time, ms")
            ax.set_title("Recovery time by failure type")
            plt.xticks(rotation=15, ha="right")
            plt.tight_layout()
            plt.savefig(out / "recovery_times.png", dpi=120)
            plt.close()
            print(f"Saved {out / 'recovery_times.png'}")


if __name__ == "__main__":
    main()