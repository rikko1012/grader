"""Write DATA.md: sha256 of every pulled file (PREREG section 3 / 9 step 1). Run before any outcome is read."""
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import data  # noqa: E402


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def main():
    L = ["# cs2-balance-1220 data files", "", f"Raw pulls live outside the repo in `{data.DATA}` (read-only admin exports through the "
         "esports service). sha256 per file; each paged set also gets a digest = sha256 of its sorted 'name sha' lines.", ""]
    L += ["## Local extract (PREREG section 3, hashes frozen there)", ""]
    for rel in ("work/player_map.csv.gz", "work/team_match_ctx.csv.gz", "proj_full/baseline.pkl"):
        L.append(f"- `{rel}` `{sha(os.path.join(data.FULL, rel))}`")
    L += ["", "## /admin/hltv_export windows", ""]
    for a, b in data.WINDOWS:
        p = data.export_path(a, b)
        L.append(f"- `{os.path.basename(p)}` `{sha(p)}`")
    for sub in ("picks", "fcompact", "finputs"):
        d = os.path.join(data.DATA, sub)
        fs = sorted(f for f in os.listdir(d) if f.endswith(".json.gz"))
        lines = [f"{f} {sha(os.path.join(d, f))}" for f in fs]
        dig = hashlib.sha256("\n".join(lines).encode()).hexdigest()
        L += ["", f"## {sub}: {len(fs)} page files, digest `{dig}`", ""]
        L += [f"- `{x.split()[0]}` `{x.split()[1]}`" for x in lines] if sub != "finputs" else [
            f"- (per-file list in `{d}`; {len(fs)} files)"]
    open(os.path.join(HERE, "DATA.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
