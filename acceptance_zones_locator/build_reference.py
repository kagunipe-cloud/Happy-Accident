"""Step 3 — from zone geometry to the reported answer: nodes, marks, places.

mci.c emits only the geometry of each zone (a, b, lo, hi, band, done, rl, ru). Everything
else in the answer key is derived here.

  nodes / marks      Business done at each tick inside the zone — that is the node set.
                     The top five by business done, heaviest first, are the marks. No
                     bucketing and no grid: the tick is the unit, so a node is a single
                     printable price. A zone with fewer than five occupied ticks reports
                     what it has.

  share_of_segment   The zone's business done as a percentage of the whole segment.

  place              Zones nest, and the set is deliberately not de-duplicated: one stretch
                     of tape shows up many times as a one-tick comb of near-identical bands.
                     `place` groups a comb back into the stretch it describes, so the 186
                     rows resolve to 7 stretches. Places are numbered by business done,
                     largest first; rows within a place are listed the same way.

                     >>> READ THE README ON THIS ONE. The grouping threshold below is the
                     >>> one number in this chain that was fitted rather than derived.

Writes ZONES_at_30pct.csv. verify.py diffs it against the stored answer key.
"""
import pathlib

import numpy as np
import pandas as pd

TICK = 0.01

# Two zones belong to the same place when their print ranges overlap this much, measured as
# intersection over union. See README "The one fitted number".
OVERLAP = 0.90

HERE = pathlib.Path(__file__).resolve().parent
z = pd.read_csv(HERE / "z_30.csv").sort_values(["a", "b"]).reset_index(drop=True)

d = pd.read_csv(HERE / "trades.csv")
tk = np.round(d["price"] / TICK).astype(np.int64).to_numpy()
sz = d["size"].to_numpy().astype(np.int64)
TOT = int(sz.sum())
MIN, MAX = tk.min(), tk.max()

a = z.a.to_numpy()
b = z.b.to_numpy()
first = a
last = b - 1
n = len(z)

# --- nodes and marks -----------------------------------------------------------------------
marks, spread = [], []
for i in range(n):
    w = np.bincount(tk[a[i]:b[i]] - MIN, weights=sz[a[i]:b[i]], minlength=MAX - MIN + 1)
    k = min(5, int((w > 0).sum()))
    idx = np.argpartition(w, -k)[-k:]
    idx = idx[np.argsort(-w[idx])]                      # heaviest first
    t = [int(j) + MIN for j in idx]
    marks.append([round(v * TICK, 2) for v in t] + [None] * (5 - len(t)))
    spread.append(max(t) - min(t))

# --- places: connected components under print-range overlap ---------------------------------
par = list(range(n))


def find(x):
    while par[x] != x:
        par[x] = par[par[x]]
        x = par[x]
    return x


for i in range(n):
    for j in range(i + 1, n):
        inter = max(0, min(last[i], last[j]) - max(first[i], first[j]))
        union = max(last[i], last[j]) - min(first[i], first[j])
        if union and inter / union >= OVERLAP:
            par[find(i)] = find(j)

comp = np.array([find(i) for i in range(n)])

out = pd.DataFrame({
    "place": comp,
    "low": np.round(z.lo * TICK, 2),
    "high": np.round(z.hi * TICK, 2),
    "band_ticks": z.band,
    "business_done": z.done,
    "share_of_segment": np.round(z.done / TOT * 100, 2),
    "first_print": first,
    "last_print": last,
    "rejections_low": z.rl,
    "rejections_high": z.ru,
    **{f"mark_{i+1}": [m[i] for m in marks] for i in range(5)},
    "top5_spread_ticks": spread,
})

# number places by business done, largest first; same ordering for rows inside a place
rank = (out.groupby("place").business_done.max()
           .sort_values(ascending=False).index)
out["place"] = out.place.map({c: i + 1 for i, c in enumerate(rank)})

# first_print/last_print are the tiebreak. Business done ties inside a place — 7 groups
# covering 13 rows here — otherwise leave those rows in whatever order the scan happened to
# emit them, which makes the file non-reproducible for no reason. Values are unaffected;
# this only fixes the sequence.
out = (out.sort_values(["place", "business_done", "first_print", "last_print"],
                       ascending=[True, False, True, True])
          .reset_index(drop=True))

out.to_csv(HERE / "ZONES_at_30pct.csv", index=False)
print(f"wrote ZONES_at_30pct.csv — {len(out)} zones across {out.place.nunique()} places, "
      f"{len(set(np.concatenate([out[f'mark_{i+1}'].dropna().to_numpy() for i in range(5)])))} distinct marks")
