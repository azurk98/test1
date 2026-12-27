"""Karta i profili koridora Sarajevo – Tuzla (iz 38_koridor_tuzla.py) -> out/karta_koridor_tuzla.png"""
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

x0, y0, x1, y1 = 18.23, 43.84, 18.86, 44.56
z, t = merge([rasterio.open(RAW / f"cop_dem_n{n}e018.tif") for n in (43, 44)], bounds=(x0, y0, x1, y1), res=0.0006)
g = gpd.read_file(OUT / "koridor_tuzla.geojson")
p = pd.read_csv(OUT / "koridor_tuzla_profil.csv")
s = gpd.read_parquet(RAW / "overture_tuzla" / "segment.parquet").rename(columns={"class": "klasa"}).set_crs(CRS_WGS, allow_override=True)
SIS = {"autoput": ("#d1495b", "autoput"), "pruga25": ("#1f6fb2", "pruga preko aerodroma (25‰)")}
fig = plt.figure(figsize=(9, 14), facecolor="white")
ax = fig.add_axes([0.05, 0.33, 0.9, 0.62])
ax.imshow(LightSource(315, 45).hillshade(z[0].astype(float), vert_exag=1.5, dx=48, dy=67), extent=(x0, x1, y0, y1), cmap="gray", alpha=.4, vmin=-.3, vmax=1.1)
s[(s.subtype == "rail") & (s.klasa == "standard_gauge")].plot(ax=ax, color="#1f6fb2", lw=1.3, ls=(0, (3, 1.5)))
s[s.klasa == "motorway"].plot(ax=ax, color="#e08a00", lw=2)
s[s.routes.map(lambda x: x is not None and any((y.get("ref") or "") == "M-18" for y in x))].plot(ax=ax, color="#555", lw=.9)
for v, (b, _) in SIS.items():
    q = g[g.sistem == v]
    q.plot(ax=ax, color=b, lw=3.4); q[q.vrsta == "tunel"].plot(ax=ax, color="white", lw=1.5)
d = np.array([np.sin(np.radians(5)) * 1500 / 80100, np.cos(np.radians(5)) * 1500 / 111100]); c = np.array([18.476, 44.078])
ax.plot(*np.array([c - d, c + d]).T, color="black", lw=5, solid_capstyle="butt")
for n, lo, la, ha in (("Sarajevo (stanica)", 18.3985, 43.8600, "left"), ("Jošanica", 18.3292, 43.9048, "left"), ("Semizovac", 18.3141, 43.9215, "right"),
                      ("Aerodrom Nišići", 18.4685, 44.0715, "right"), ("Olovo", 18.5817, 44.1275, "left"), ("Kladanj", 18.6925, 44.2264, "left"),
                      ("Živinice", 18.646, 44.447, "left"), ("Tuzla", 18.67, 44.538, "left")):
    ax.plot(lo, la, "o", ms=6, mfc="white", mec="black", zorder=5)
    ax.annotate(n, (lo, la), xytext=(9 if ha == "left" else -9, -4), textcoords="offset points", ha=ha, fontsize=11, weight="bold",
                bbox=dict(fc="white", ec="none", alpha=.75, pad=1.2), zorder=6)
ax.set_xlim(x0, x1); ax.set_ylim(y0, y1); ax.set_aspect(1 / np.cos(np.radians(44.2))); ax.set_xticks([]); ax.set_yticks([]); ax.set_xlabel(""); ax.set_ylabel("")
h = [plt.Line2D([], [], color=b, lw=3.4) for b, _ in SIS.values()] + [plt.Line2D([], [], color="#1f6fb2", lw=1.3, ls=(0, (3, 1.5))),
     plt.Line2D([], [], color="#e08a00", lw=2), plt.Line2D([], [], color="#555", lw=.9)]
ax.legend(h, [n + (" (bijelo = tunel)" if i == 0 else "") for i, (_, n) in enumerate(SIS.values())] + ["postojeće pruge", "postojeći autoput", "postojeći M18"],
          loc="upper left", fontsize=9.5, framealpha=.95)
ax.plot([x1 - .15, x1 - .15 + 10 / 79.8], [y0 + .015] * 2, color="black", lw=3); ax.text(x1 - .15 + 5 / 79.8, y0 + .021, "10 km", ha="center", fontsize=10)
fig.suptitle("Koridor Sarajevo – Tuzla preko Nišića: idejne trase", fontsize=15, weight="bold", y=.972)
for k, (v, (b, n)) in enumerate(SIS.items()):
    a = fig.add_axes([0.07, 0.185 - .15 * k, 0.88, 0.105]); q = p[p.sistem == v]
    a.fill_between(q.km, 150, q.teren_m, color="#ddd6c8"); a.plot(q.km, q.niveleta_m, color=b, lw=2)
    a.plot(q.km, q.niveleta_m.where(q.vrsta == "tunel"), color="black", lw=4.5, solid_capstyle="butt")
    a.plot(q.km, q.niveleta_m.where(q.vrsta == "vijadukt"), color="#2a9d5c", lw=4.5, solid_capstyle="butt")
    a.set_ylim(150, 1150); a.set_xlim(0, q.km.max()); a.grid(alpha=.3); a.tick_params(labelsize=9); a.set_ylabel("m n. v.", fontsize=9)
    a.set_title(f"Profil, {n}: crno = tunel, zeleno = vijadukt", fontsize=10, loc="left")
a.set_xlabel("km od početka (autoput: Jošanica, pruga: Semizovac)", fontsize=9)
fig.savefig(OUT / "karta_koridor_tuzla.png", dpi=140)
