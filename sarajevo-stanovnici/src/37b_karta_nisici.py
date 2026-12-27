"""Karta i uzdužni profil cesta do aerodroma na Nišićima (iz 37_cesta_nisici.py) -> out/karta_cesta_nisici.png"""
import geopandas as gpd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from matplotlib.colors import LightSource
from rasterio.merge import merge

from common import CRS_WGS, OUT, RAW

x0, y0, x1, y1 = 18.27, 43.845, 18.55, 44.105
z, t = merge([rasterio.open(RAW / f"cop_dem_n{n}e018.tif") for n in (43, 44)], bounds=(x0, y0, x1, y1))
z = z[0].astype(float)
g = gpd.read_file(OUT / "cesta_nisici.geojson")
p = pd.read_csv(OUT / "cesta_nisici_profil.csv")
s = gpd.read_parquet(RAW / "overture_nisici" / "segment.parquet").rename(columns={"class": "klasa"}).set_crs(CRS_WGS, allow_override=True)
ima = lambda x, r: x is not None and any((y.get("ref") or "") == r for y in x)
BOJA = {"A": "#1f6fb2", "B": "#d1495b"}
fig = plt.figure(figsize=(9, 13), facecolor="white")
ax = fig.add_axes([0.07, 0.35, 0.9, 0.6])
ax.imshow(LightSource(315, 45).hillshade(z, vert_exag=1.5, dx=22, dy=31), extent=(x0, x1, y0, y1), cmap="gray", alpha=.45, vmin=-.3, vmax=1.1)
s[s.klasa.isin(["primary", "secondary"])].plot(ax=ax, color="#999", lw=.7)
s[s.klasa == "motorway"].plot(ax=ax, color="#e08a00", lw=2.2)
s[s.routes.map(lambda x: ima(x, "M-18"))].plot(ax=ax, color="#333", lw=1.6)
for v, b in BOJA.items():
    q = g[g.varijanta == v]
    q.plot(ax=ax, color=b, lw=3)
    q[q.vrsta == "tunel"].plot(ax=ax, color="white", lw=1.4)
d = np.array([np.sin(np.radians(5)) * 1500 / 80100, np.cos(np.radians(5)) * 1500 / 111100])
c = np.array([18.476, 44.078])
ax.plot(*np.array([c - d, c + d]).T, color="black", lw=7, solid_capstyle="butt")
ax.plot(*np.array([c - d, c + d]).T, color="white", lw=1, ls=(0, (6, 5)))
for n, lo, la, ha in (("Marijin Dvor", 18.4005, 43.8563, "left"), ("Petlja Jošanica (A1)", 18.3292, 43.9048, "right"), ("Srednje", 18.4345, 44.0105, "right"),
                      ("Nišići", 18.4799, 44.0596, "left"), ("Pista 3.000 m", 18.4785, 44.086, "left"), ("Semizovac", 18.317, 43.9217, "right")):
    if "Pista" not in n:
        ax.plot(lo, la, "o", ms=6, mfc="white", mec="black")
    ax.annotate(n, (lo, la), xytext=(9 if ha == "left" else -9, 4), textcoords="offset points", ha=ha, fontsize=11, weight="bold",
                bbox=dict(fc="white", ec="none", alpha=.75, pad=1.2))
ax.set_xlim(x0, x1); ax.set_ylim(y0, y1); ax.set_aspect(1 / np.cos(np.radians(43.97))); ax.set_xticks([]); ax.set_yticks([]); ax.set_xlabel(""); ax.set_ylabel("")
h = [plt.Line2D([], [], color=BOJA["A"], lw=3), plt.Line2D([], [], color=BOJA["B"], lw=3), plt.Line2D([], [], color="#333", lw=1.6),
     plt.Line2D([], [], color="#e08a00", lw=2.2)]
ax.legend(h, ["A: proširen koridor M18", "B: nova trasa (bijela sredina = tunel)", "postojeći M18", "autoput A1"], loc="upper left", fontsize=10, framealpha=.95)
m = 5000 / 80100
ax.plot([x0 + .012, x0 + .012 + m], [y0 + .01] * 2, color="black", lw=3); ax.text(x0 + .012 + m / 2, y0 + .013, "5 km", ha="center", fontsize=10)
fig.suptitle("Brza cesta do aerodroma na Nišićima: idejne trase", fontsize=15, weight="bold", y=.975)
for k, v in enumerate("AB"):
    a = fig.add_axes([0.07, 0.2 - .16 * k, 0.9, 0.115]); q = p[p.varijanta == v]
    a.fill_between(q.km, 400, q.teren_m, color="#ddd6c8"); a.plot(q.km, q.cesta_m, color=BOJA[v], lw=2)
    for vr, bo in (("tunel", "black"), ("vijadukt", "#2a9d5c")):
        a.plot(q.km, q.cesta_m.where(q.vrsta == vr), color=bo, lw=5, solid_capstyle="butt")
    a.set_ylim(440, max(1060, q.teren_m.max() + 20)); a.set_xlim(0, q.km.max()); a.grid(alpha=.3); a.tick_params(labelsize=9); a.set_ylabel("m n. v.", fontsize=9)
    a.set_title(f"Profil {v}: crno = tunel, zeleno = vijadukt", fontsize=10, loc="left")
    if k: a.set_xlabel("km od petlje Jošanica", fontsize=9)
fig.savefig(OUT / "karta_cesta_nisici.png", dpi=150)
