"""Koridor Sarajevo – Tuzla preko Nišića: autoput i pruga (idejni nivo, za raspravu).

Ista ideja kao 37 (trasa i uzdužni profil se optimizuju zajedno po cijeni gradnje), ali za cijeli koridor, po
dionicama, i za tri sistema (SISTEMI):
  autoput   4 trake (26 m), nagib ≤ 5%, R ≥ 500 m (~100 km/h); petlja Jošanica – terminal Nišići – Olovo – Kladanj – Živinice
  pruga25   jednokolosiječna, elektrificirana, putnička: nagib ≤ 25‰, R ≥ 700 m (~120 km/h), preko aerodroma
  pruga12   ista, ali za mješoviti saobraćaj: ≤ 12,5‰, bez aerodroma (ispod visoravni dugim tunelom)
Pruga koristi postojeće pruge Sarajevo – Semizovac i Živinice – Tuzla; autoput od Živinica nastavlja planirana brza cesta.
Jedinične cijene su PRETPOSTAVKE (bez PDV-a). Teren GLO-30 (površinski model), bez geologije.
Ulaz: raw/cop_dem_n43e018.tif, raw/cop_dem_n44e018.tif, raw/overture_tuzla/{building,segment}.parquet
      (overturemaps download --bbox=18.25,43.83,18.86,44.58)
Izlaz: out/koridor_tuzla.json, .geojson, _profil.csv      Pokretanje: python 38_koridor_tuzla.py [sekundi=10]
"""
from __future__ import annotations

import json
import sys
import time
from multiprocessing import Pool

import geopandas as gpd
import numba as nb
import numpy as np
import pandas as pd
import rasterio
from rasterio.features import rasterize
from rasterio.merge import merge
from rasterio.transform import from_origin
from scipy.interpolate import BSpline
from scipy.ndimage import gaussian_filter, grey_opening, map_coordinates
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra
from shapely.geometry import LineString, Point

from common import CRS_M, CRS_WGS, OUT, RAW

RES, DS, DZ = 25.0, 80.0, 0.5
VD = 4000.0            # vrijednost dužine u cilju (KM/m), ne ulazi u cijenu
K_M18 = 20000.0        # kazna u cilju za otvorenu trasu do 60 m od M18 (postojeća cesta mora ostati u funkciji)
# tačke: lon, lat, kota nivelete (None = teren)
T = {"Jošanica": (18.3292, 43.9048, None), "Semizovac": (18.3141, 43.9215, None), "Nišići": (18.4685, 44.0715, None),
     "Olovo": (18.5817, 44.1275, None), "Kladanj": (18.6925, 44.2264, None), "Živinice": (18.6460, 44.4470, None)}
SISTEMI = {
    "autoput": dict(put=["Jošanica", "Nišići", "Olovo", "Kladanj", "Živinice"], nagib=0.05, R=500.0, sir=26.0,
                    osnova=9000.0, tunel=60000.0, vijadukt=70000.0, portal=3e6, dugi=0.0),
    "pruga25": dict(put=["Semizovac", "Nišići", "Olovo", "Kladanj", "Živinice"], nagib=0.025, R=700.0, sir=8.0,
                    osnova=5500.0, tunel=32000.0, vijadukt=28000.0, portal=1.5e6, dugi=10000.0),
    "pruga12": dict(put=["Semizovac", "Olovo", "Kladanj", "Živinice"], nagib=0.0125, R=700.0, sir=8.0,
                    osnova=5500.0, tunel=32000.0, vijadukt=28000.0, portal=1.5e6, dugi=10000.0)}
# brza cesta 2+1 na trasi autoputa (samo cijena, za poređenje); kao u 37
BRZA = {**SISTEMI["autoput"], "sir": 13.0, "osnova": 4000.0, "tunel": 28000.0, "vijadukt": 36000.0, "portal": 1.5e6}
ISKOP, NASIP, ZGRADA_STANICA, STRMO = 14.0, 10.0, 600e3, 3000.0
D: dict = {}


def podloge():
    f = RAW / "koridor_tuzla.npz"
    k = gpd.GeoSeries([Point(18.27, 43.87), Point(18.84, 44.56)], crs=CRS_WGS).to_crs(CRS_M)
    x0, y0, x1, y1 = k.x[0], k.y[0], k.x[1], k.y[1]
    if not f.exists():
        z, t = merge([rasterio.open(RAW / f"cop_dem_n{n}e018.tif") for n in (43, 44)], bounds=(18.25, 43.85, 18.87, 44.58))
        z = gaussian_filter(grey_opening(z[0].astype(float), size=(3, 3)), 0.7)
        nx, ny = int((x1 - x0) / RES), int((y1 - y0) / RES)
        XX, YY = np.meshgrid(x0 + (np.arange(nx) + .5) * RES, y1 - (np.arange(ny) + .5) * RES)
        ll = gpd.GeoSeries(gpd.points_from_xy(XX.ravel(), YY.ravel()), crs=CRS_M).to_crs(CRS_WGS)
        H = map_coordinates(z, [(ll.y.to_numpy() - t.f) / t.e - .5, (ll.x.to_numpy() - t.c) / t.a - .5], order=1).reshape(ny, nx)
        tr = from_origin(x0, y1, RES, RES)
        b = gpd.read_parquet(RAW / "overture_tuzla" / "building.parquet")[["geometry"]].to_crs(CRS_M).geometry.buffer(15)
        B = rasterize(((g, 1) for g in b), out_shape=(ny, nx), transform=tr, fill=0).astype(np.uint8)
        s = gpd.read_parquet(RAW / "overture_tuzla" / "segment.parquet")
        m = s[s.routes.map(lambda x: x is not None and any((y.get("ref") or "") == "M-18" for y in x))].to_crs(CRS_M).geometry.buffer(60)
        M = rasterize(((g, 1) for g in m), out_shape=(ny, nx), transform=tr, fill=0).astype(np.uint8)
        np.savez(f, H=H.astype(np.float32), B=B, M=M)
    a = np.load(f)
    H = a["H"].astype(float)
    return dict(H=H, B=a["B"], M=a["M"], S=np.hypot(*np.gradient(H, RES)), x0=x0, y1=y1)


@nb.njit(cache=True)
def stanje(d, s, w, osn, tun, vij):
    pad = 0.5 * w * w * min(s, 0.6) * ISKOP + (STRMO if s > 0.35 else 0.0)
    if d >= 0:
        c = (w * d + d * d) * ISKOP + pad + osn
        return (tun, 1) if (d > 14 and tun < c) or d > 30 else (c, 0)
    h = -d
    c = (w * h + 1.5 * h * h) * NASIP + pad + osn
    return (vij * max(1.0, h / 50), 2) if (h > 8 and vij < c) or h > 25 else (c, 0)


@nb.njit(cache=True)
def profil(hz, s, b, ds, nag, w, osn, tun, vij, za, zb):
    n = len(hz)
    z0 = np.floor(min(hz.min(), za, zb)) - 30
    m = int((hz.max() + 90 - z0) / DZ) + 1
    kor = int(np.floor(nag * ds / DZ + 1e-6))
    INF = 1e18
    cost = np.full(m, INF); cost[int(round((za - z0) / DZ))] = 0.0
    back = np.zeros((n, m), np.int16)
    nov = np.empty(m)
    lo = hi = int(round((za - z0) / DZ))
    for i in range(1, n):
        nov[:] = INF
        lo, hi = max(0, lo - kor), min(m - 1, hi + kor)
        for j in range(max(lo, int((hz[i] - 900 - z0) / DZ)), min(hi, int((hz[i] + 90 - z0) / DZ)) + 1):
            best, arg = INF, 0
            for q in range(max(0, j - kor), min(m, j + kor + 1)):
                if cost[q] < best:
                    best, arg = cost[q], q
            if best < INF:
                c, v = stanje(hz[i] - (z0 + j * DZ), s[i], w, osn, tun, vij)
                nov[j] = best + c * ds + (ZGRADA_STANICA if b[i] and v == 0 else 0.0)
                back[i, j] = arg
        cost[:] = nov
    # meki kraj: odstupanje od zadane kote je skupo, ali dozvoljeno (da pretraga može krenuti od neizvodljive trase)
    jb, cb = 0, INF
    for j in range(m):
        c = cost[j] + 1e6 * abs(z0 + j * DZ - zb)
        if c < cb:
            jb, cb = j, c
    zr = np.empty(n); vr = np.empty(n, np.int8)
    j = jb
    for i in range(n - 1, -1, -1):
        zr[i] = z0 + j * DZ
        vr[i] = stanje(hz[i] - zr[i], s[i], w, osn, tun, vij)[1]
        j = back[i, j]
    return cost[jb], abs(z0 + jb * DZ - zb), zr, vr


def splajn(P):
    n = len(P)
    f = BSpline(np.r_[[0] * 3, np.linspace(0, 1, n - 2), [1] * 3], P, 3)(np.linspace(0, 1, n * 30))
    L = np.r_[0, np.cumsum(np.hypot(*np.diff(f, axis=0).T))]
    s = np.linspace(0, L[-1], int(L[-1] / DS) + 1)
    return np.c_[np.interp(s, L, f[:, 0]), np.interp(s, L, f[:, 1])], L[-1]


def uzorak(q):
    return (D["y1"] - q[:, 1]) / RES - .5, (q[:, 0] - D["x0"]) / RES - .5


def tuneli(vr, ds):
    x = np.flatnonzero(np.diff(np.r_[0, (vr == 1).astype(int), 0]))
    return (x[1::2] - x[::2]) * ds


def ocijeni(P, c, za, zb):
    q, L = splajn(P)
    r, k = uzorak(q)
    H = D["H"]
    if r.min() < 1 or k.min() < 1 or r.max() > H.shape[0] - 2 or k.max() > H.shape[1] - 2:
        return 1e18, None
    hz = map_coordinates(H, [r, k], order=1); s = map_coordinates(D["S"], [r, k], order=1)
    i, j = r.round().astype(int), k.round().astype(int)
    ds = L / (len(q) - 1)
    # nagib se zadaje po stvarnom koraku (ds ≥ DS)
    cj, odst, zr, vr = profil(hz, s, D["B"][i, j], ds, c["nagib"], c["sir"], c["osnova"], c["tunel"], c["vijadukt"], za, zb)
    tn = tuneli(vr, ds)
    cj += 2 * len(tn) * c["portal"] + c["dugi"] * np.clip(tn - 3000, 0, None).sum()
    a, b, e = q[:-4], q[2:-2], q[4:]
    v, w = b - a, e - a
    R = np.hypot(*v.T) * np.hypot(*(e - b).T) * np.hypot(*w.T) / np.maximum(2 * np.abs(v[:, 0] * w[:, 1] - v[:, 1] * w[:, 0]), 1e-6)
    f = cj + VD * L + 1e6 * odst + 2e7 * np.clip(c["R"] / R - 1, 0, 5).sum() + K_M18 * ds * D["M"][i, j][vr != 1].sum()
    return f, dict(q=q, L=L, ds=ds, hz=hz, s=s, zr=zr, vr=vr, R=R, cijena=cj, odst=odst, tn=tn)


def xy(n):
    p = gpd.GeoSeries([Point(T[n][:2])], crs=CRS_WGS).to_crs(CRS_M).iloc[0]
    return np.array([p.x, p.y])


def kota(n):
    if T[n][2] is not None:
        return float(T[n][2])
    r, k = uzorak(xy(n)[None])
    return float(round(map_coordinates(D["H"], [r, k], order=1)[0]))


def pocetna(a, b, c, tezina):
    k = 6
    h, zg = D["H"][::k, ::k], D["B"][::k, ::k].astype(float)
    A, B = xy(a), xy(b)
    ny, nx = h.shape
    idx = np.arange(nx * ny).reshape(ny, nx)
    r_, c_, w_ = [], [], []
    for dy, dx in ((0, 1), (1, 0), (1, 1), (1, -1), (1, 2), (2, 1), (1, -2), (2, -1)):
        u = idx[:ny - dy, max(0, -dx):nx - max(0, dx)].ravel(); v = idx[dy:, max(0, dx):nx - max(0, -dx)].ravel()
        L = RES * k * np.hypot(dx, dy)
        w = L + tezina * np.clip(np.abs(h.ravel()[u] - h.ravel()[v]) - c["nagib"] * L, 0, None) + 300 * zg.ravel()[v]
        r_ += [u, v]; c_ += [v, u]; w_ += [w, w]
    G = coo_matrix((np.concatenate(w_), (np.concatenate(r_), np.concatenate(c_))), shape=(nx * ny,) * 2).tocsr()
    cel = [int((D["y1"] - p[1]) / RES / k) * nx + int((p[0] - D["x0"]) / RES / k) for p in (A, B)]
    _, P = dijkstra(G, indices=cel[0], return_predecessors=True)
    sg = [cel[1]]
    while sg[-1] != cel[0]:
        sg.append(P[sg[-1]])
    g = LineString([(D["x0"] + (i % nx + .5) * RES * k, D["y1"] - (i // nx + .5) * RES * k) for i in sg[::-1]])
    n = max(int(g.length / 1500) + 2, 7)
    Q = np.array([g.interpolate(x, normalized=True).coords[0] for x in np.linspace(0, 1, n)])
    Q[0], Q[-1] = A, B
    return Q


def kaljenje(arg):
    sis, a, b, sjeme, sek = arg
    c = SISTEMI[sis]
    za, zb = kota(a), kota(b)
    P = pocetna(a, b, c, (4.0, 15.0)[sjeme % 2])
    rng = np.random.default_rng(sjeme)
    f, _ = ocijeni(P, c, za, zb); bf, bP = f, P.copy()
    t0 = time.time(); n = 0
    while (u := (time.time() - t0) / sek) < 1:
        Tm = 1.5e7 * (1 - u) ** 2 + 5e4
        Q = P.copy(); kor = 900 * (1 - u) + 60
        i = rng.integers(1, len(P) - 1)
        if rng.random() < .4:                                  # pomjeri susjedne tačke zajedno (glatka promjena)
            d = rng.normal(0, kor, 2)
            for j in range(1, len(P) - 1):
                Q[j] += d * np.exp(-((j - i) / 1.5) ** 2)
        else:
            Q[i] += rng.normal(0, kor, 2)
        g, _ = ocijeni(Q, c, za, zb); n += 1
        if g < f or rng.random() < np.exp((f - g) / Tm):
            P, f = Q, g
            if f < bf:
                bf, bP = f, P.copy()
    return sis, a, b, sjeme, bf, bP, n


def main() -> None:
    sek = float(sys.argv[1]) if len(sys.argv) > 1 else 10
    D.update(podloge())
    ocijeni(pocetna("Olovo", "Kladanj", SISTEMI["autoput"], 4.0), SISTEMI["autoput"], 500, 500)     # numba prije fork-a
    zad = [(s, a, b, sj, sek) for sj in range(2) for s, c in SISTEMI.items() for a, b in zip(c["put"][:-1], c["put"][1:])]
    with Pool(4) as p:
        rez = p.map(kaljenje, zad, chunksize=1)
    red, rows, prof, zbir = [], [], [], {}
    for s, c in SISTEMI.items():
        km0 = 0.0
        for a, b in zip(c["put"][:-1], c["put"][1:]):
            x = sorted((r for r in rez if r[:3] == (s, a, b)), key=lambda r: r[4])
            _, r = ocijeni(x[0][5], c, kota(a), kota(b))
            vr, ds = r["vr"], r["ds"]
            i_, j_ = (v.round().astype(int) for v in uzorak(r["q"]))
            red.append({"sistem": s, "dionica": f"{a} – {b}", "km": round(r["L"] / 1000, 1), "tunel_km": round(r["tn"].sum() / 1000, 1),
                        "najduzi_tunel_km": round(max(r["tn"], default=0) / 1000, 1), "vijadukt_km": round((vr == 2).sum() * ds / 1000, 1),
                        "mil_KM": round(r["cijena"] / 1e6),
                        "mil_KM_2+1": round(ocijeni(x[0][5], BRZA, kota(a), kota(b))[1]["cijena"] / 1e6) if s == "autoput" else None, "min_R": round(r["R"].min()),
                        "max_nagib_pct": round(np.abs(np.diff(r["zr"])).max() / ds * 100, 2), "odstupanje_kote_m": round(r["odst"], 1),
                        "najvisa_kota": round(r["zr"].max()), "stanica_uz_zgrade_m": round(float((D["B"][i_, j_][vr == 0]).sum() * ds)),
                        "drugo_pokretanje_mil": round(ocijeni(x[1][5], c, kota(a), kota(b))[1]["cijena"] / 1e6), "iter": x[0][6]})
            d = r["hz"] - r["zr"]
            prof.append(pd.DataFrame({"sistem": s, "km": (km0 + np.arange(len(vr)) * ds / 1000).round(2), "teren_m": r["hz"].round(1),
                                      "niveleta_m": r["zr"].round(1), "vrsta": np.array(["otvoreno", "tunel", "vijadukt"])[vr]}))
            i = 0
            while i < len(vr) - 1:
                j = i
                while j < len(vr) - 1 and vr[j] == vr[i]:
                    j += 1
                rows.append({"sistem": s, "vrsta": ["otvoreno", "tunel", "vijadukt"][vr[i]], "od_km": round(km0 + i * ds / 1000, 2),
                             "duzina_m": round((j - i) * ds), "geometry": LineString(r["q"][i:j + 1])})
                i = j
            km0 += r["L"] / 1000
        q = pd.DataFrame([y for y in red if y["sistem"] == s])
        zbir[s] = {"km": round(float(q.km.sum()), 1), "tunel_km": round(float(q.tunel_km.sum()), 1), "vijadukt_km": round(float(q.vijadukt_km.sum()), 1),
                   "gradnja_mil_KM": int(q.mil_KM.sum()),
                   **({"gradnja_2+1_mil_KM": int(q["mil_KM_2+1"].sum())} if s == "autoput" else {})}
    t = pd.DataFrame(red)
    pd.set_option("display.width", 260); pd.set_option("display.max_columns", 30)
    print(t.to_string(index=False)); print(json.dumps(zbir, ensure_ascii=False))
    json.dump({"zbir": zbir, "dionice": json.loads(t.to_json(orient="records", force_ascii=False)), "sistemi": SISTEMI},
              open(OUT / "koridor_tuzla.json", "w"), ensure_ascii=False, indent=1)
    pd.concat(prof).to_csv(OUT / "koridor_tuzla_profil.csv", index=False)
    gpd.GeoDataFrame(rows, crs=CRS_M).to_crs(CRS_WGS).to_file(OUT / "koridor_tuzla.geojson", driver="GeoJSON", COORDINATE_PRECISION=5)


if __name__ == "__main__":
    main()
