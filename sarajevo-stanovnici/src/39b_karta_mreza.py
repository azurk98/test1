"""Karta mreže „od nule“ (iz 39_mreza_bih.py) -> out/karta_mreza_bih.png"""
import json

import geopandas as gpd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import LightSource

from common import OUT, RAW

CRS = "+proj=tmerc +lat_0=44 +lon_0=17.8 +k=1 +datum=WGS84 +units=m"
a = np.load(RAW / "mreza_bih.npz"); H, P = a["H"], a["P"]
ex = (-205e3, 185e3, -192e3, 178e3)
g = gpd.read_file(OUT / "mreza_bih.geojson").to_crs(CRS)
c = json.load(open(OUT / "mreza_bih.json"))["cvorovi"]
pt = gpd.GeoSeries(gpd.points_from_xy([x["lon"] for x in c], [x["lat"] for x in c]), crs=4326).to_crs(CRS)
VANI = {"Zagreb ↖": (15.85, 45.33), "Beograd →": (19.72, 44.93), "Split": (16.62, 43.52), "Ploče": (17.42, 43.02)}
v = gpd.GeoSeries(gpd.points_from_xy(*zip(*VANI.values())), crs=4326).to_crs(CRS)
r, k = np.nonzero(P > 15)
fig, osi = plt.subplots(1, 2, figsize=(17, 8.9), facecolor="white")
hs = LightSource(315, 45).hillshade(H, vert_exag=4, dx=500, dy=500)
LIJ = {"Travnik–Vitez", "Široki Brijeg", "Tešanj", "Bihać", "Bugojno", "Jajce"}
IME = {"Travnik–Vitez": "Travnik", "Široki Brijeg": "Š. Brijeg", "Velika Kladuša": "V. Kladuša"}
for ax, vrsta in zip(osi, ("cesta", "pruga")):
    ax.imshow(hs, extent=ex, cmap="gray", alpha=.33, vmin=-.2, vmax=1.1)
    ax.scatter(ex[0] + (k + .5) * 500, ex[3] - (r + .5) * 500, s=P[r, k] / 260, color="#b8860b", alpha=.45, lw=0)
    q = g[g.vrsta == vrsta]
    if vrsta == "cesta":
        for et, b in (("povezanost", "#5b8fc7"), ("veza s morem i EU", "#2a9d5c"), ("isplativost", "#c9304a")):
            for tip, lw in (("2+1", 2.4), ("4 trake", 6)):
                x = q[(q.etapa == et) & (q.tip == tip)]
                if len(x): x.plot(ax=ax, color=b, lw=lw)
        h = [plt.Line2D([], [], color="#c9304a", lw=6), plt.Line2D([], [], color="#c9304a", lw=2.4), plt.Line2D([], [], color="#2a9d5c", lw=2.4), plt.Line2D([], [], color="#5b8fc7", lw=2.4)]
        t = ["autoput, najveća korist", "brza cesta 2+1, najveća korist", "veza s morem i EU (2+1)", "povezivanje ostalih gradova (2+1)"]
    else:
        q.plot(ax=ax, color="#333", lw=3.6); q.plot(ax=ax, color="white", lw=1.4, ls=(0, (4, 4)))
        h, t = [plt.Line2D([], [], color="#333", lw=3.6)], ["nova pruga, 120–160 km/h"]
    h.append(plt.Line2D([], [], color="#b8860b", marker="o", lw=0, alpha=.6)); t.append("stanovništvo")
    ax.legend(h, t, loc="lower left", fontsize=11, framealpha=.95)
    for x, p in zip(c, pt):
        if x["stanovnika_regije"] > 60000 or x["ime"] in ("Bihać", "Trebinje", "Goražde", "Livno", "Konjic", "Jajce", "Foča", "Kakanj"):
            ax.plot(p.x, p.y, "o", ms=4 + x["stanovnika_regije"] / 60000, mfc="white", mec="black", zorder=5)
            ax.annotate(IME.get(x["ime"], x["ime"]), (p.x, p.y), xytext=((-6 if x["ime"] in LIJ else 6), 5), ha="right" if x["ime"] in LIJ else "left", textcoords="offset points", fontsize=9.5, weight="bold", zorder=6,
                        bbox=dict(fc="white", ec="none", alpha=.6, pad=.6))
    for n, p in zip(VANI, v):
        ax.annotate(n, (p.x, p.y), fontsize=10, style="italic", color="#444", ha="center")
    ax.set_title("Ceste" if vrsta == "cesta" else "Pruge", fontsize=15, weight="bold")
    ax.set_xlim(-180e3, 172e3); ax.set_ylim(-165e3, 160e3); ax.set_xticks([]); ax.set_yticks([]); ax.set_xlabel(""); ax.set_ylabel("")
fig.suptitle("Bosna i Hercegovina od nule: mreža prema stanovništvu i reljefu", fontsize=18, weight="bold", y=.985)
fig.subplots_adjust(left=.01, right=.99, top=.92, bottom=.02, wspace=.02)
fig.savefig(OUT / "karta_mreza_bih.png", dpi=115)
