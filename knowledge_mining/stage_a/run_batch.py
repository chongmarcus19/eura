"""Read cells.csv (the query-control file) -> per-cell config -> discover, with spacing.

cells.csv is the ONE place you/Marcus edit to control queries — a spreadsheet, no code.
Each row becomes configs/<run_name>.json, which stage_a.py uses for extract/ingest.

Usage:
  python run_batch.py sync                  # just (re)write configs/*.json from cells.csv
  python run_batch.py discover              # sync + run discover on ALL cells (spaced)
  python run_batch.py discover <run_name>   # sync + discover one cell only
"""
import sys, csv, json, time, subprocess, pathlib

CELLS = pathlib.Path("cells.csv")
PAUSE = 20  # seconds between cells, eases Pinterest throttling

def load_cells():
    cells = []
    with open(CELLS, newline="", encoding="utf-8") as fh:
        for i, row in enumerate(csv.DictReader(fh)):
            rn = (row.get("run_name") or "").strip()
            if not rn or rn.startswith("#"):
                continue
            tc = {k: ((row.get(k) or "").strip() or None)
                  for k in ("item", "aesthetic", "occasion", "coloring", "region", "persona", "muse")}
            cells.append({
                "run_name": rn,
                "out": f"runs/{rn}",
                "query": (row.get("query") or "").strip(),
                "scrolls": int(row.get("scrolls") or 6),
                "limit": int(row.get("limit") or 12),
                "session": f"s{i}",            # bland session label (telemetry: never identifying)
                "target_conditions": tc,
            })
    return cells

def sync(cells):
    pathlib.Path("configs").mkdir(exist_ok=True)
    for c in cells:
        pathlib.Path(f"configs/{c['run_name']}.json").write_text(json.dumps(c, indent=2))
    print(f"synced {len(cells)} configs from {CELLS}")

def main():
    args = sys.argv[1:]
    cmd = args[0] if args else "discover"
    only = args[1] if len(args) > 1 else None
    cells = load_cells()
    if only:
        cells = [c for c in cells if c["run_name"] == only]
        if not cells:
            sys.exit(f"no cell named {only} in cells.csv")
    sync(cells)
    if cmd == "sync":
        return
    for i, c in enumerate(cells):
        if i:
            print(f"... pause {PAUSE}s ..."); time.sleep(PAUSE)
        print(f"\n===== {c['run_name']} :: {c['query']} =====")
        subprocess.run([sys.executable, "stage_a.py", "discover", "--config", f"configs/{c['run_name']}.json"])
    print("\n===== YIELD =====")
    for c in cells:
        man = pathlib.Path(c["out"]) / "manifest.json"
        n = len(json.loads(man.read_text())) if man.exists() else 0
        print(f"  {c['run_name']:26s} {n}")

if __name__ == "__main__":
    main()
