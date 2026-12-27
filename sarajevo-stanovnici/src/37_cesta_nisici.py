"""Idejna trasa brze ceste do aerodroma na Nišićima: petlja Jošanica (A1/M18, Vogošća) – Nišići.

Koncept za raspravu, ne projekat. Za razliku od 34, trasa i uzdužni profil se optimizuju zajedno, po
procijenjenoj cijeni gradnje.
1. Početne trase: najjeftiniji put po terenu (direktno i preko Srednjeg), kontrolne tačke na ~1 km,
   kubni B-splajn.
2. Uzdužni profil: dinamičko programiranje na 50 m, nagib ≤ MAX_NAGIB, visine u koraku 0,5 m. Na svakoj
   stanici se bira jeftinije: usjek ili tunel, nasip ili vijadukt.
3. Kontrolne tačke se pomjeraju simuliranim kaljenjem (više pokretanja paralelno); kazna za R < R_MIN.
Jedinične cijene (KOSTI) su PRETPOSTAVKE za profil 2+1 (13 m, dvije trake + traka za spora vozila),
bez PDV-a. Orijentir: prva dionica brze ceste Bihać – Cazin ~295 mil. KM za ~18 km (~16 mil. KM/km).
Teren: Copernicus GLO-30 (površinski model: u šumi viši od tla), pa su dubine i nagibi grubi.
Ulaz:  raw/cop_dem_n43e018.tif, raw/cop_dem_n44e018.tif (preuzimaju se), raw/overture_nisici/{building,segment}.parquet
       (overturemaps download --bbox=18.28,43.84,18.56,44.12 --type=...)
Izlaz: out/cesta_nisici.json, out/cesta_nisici.geojson, out/cesta_nisici_profil.csv
(kaljenje je vremenski ograničeno, pa se rezultat između pokretanja razlikuje za nekoliko posto)
Pokretanje: python 37_cesta_nisici.py [sekundi_po_pokretanju=50]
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
import requests
from rasterio.features import rasterize
from rasterio.merge import merge
from rasterio.transform import from_origin
from scipy.interpolate import BSpline
from scipy.ndimage import gaussian_filter, grey_opening, map_coordinates
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra
from shapely.geometry import LineString, Point

from common import CRS_M, CRS_WGS, OUT, RAW

POCETAK = (18.3292, 43.9048)     # M18 kod petlje Jošanica (A1); tu se predviđa i kraj Prve transverzale
KRAJ = (18.4685, 44.0715)        # terminal zapadno od predložene piste (18,476 / 44,078, smjer 005°), da je cesta ne siječe
VIA = {"direktno": [], "preko Srednjeg": [(18.4335, 44.0080)]}
RES, DS, DZ = 25.0, 50.0, 0.5
MAX_NAGIB, R_MIN, SIRINA = 0.055, 300.0, 13.0      # na koraku od 0,5 m / 50 m stvarni najveći nagib je 5%
KOTA_MAX = 1000.0                # iznad toga kazna u cilju: nepotreban uspon i zimsko održavanje
# KM po metru, odnosno po m³ (pretpostavke)
KOSTI = {"osnova_m": 4000.0, "iskop_m3": 14.0, "nasip_m3": 10.0, "tunel_m": 28000.0, "vijadukt_m": 36000.0,
         "portal": 1.5e6, "zgrada": 400e3, "strma_padina_m": 3000.0}
# četiri trake (22 m, dvije tunelske cijevi, dva vijadukta) na istoj trasi, samo za poređenje cijene
SIRINA_4 = 22.0
KOSTI_4 = {**KOSTI, "osnova_m": 7500.0, "tunel_m": 55000.0, "vijadukt_m": 64000.0, "portal": 3e6, "strma_padina_m": 5000.0}
VD = 3000.0                      # vrijednost dužine (KM/m) samo u cilju optimizacije (vrijeme korisnika), ne ulazi u cijenu
# kazna (KM/m) za otvorenu trasu do 120 m od M18, takođe samo u cilju: A smije pratiti M18, B je nova trasa mimo njega
VARIJANTE = {"A uz M18": 0.0, "B nova trasa": 30000.0}


def teren():
    fs = []
    for n in (43, 44):
        f = RAW / f"cop_dem_n{n}e018.tif"
        if not f.exists():
            u = f"Copernicus_DSM_COG_10_N{n}_00_E018_00_DEM"
            f.write_bytes(requests.get(f"https://copernicus-dem-30m.s3.amazonaws.com/{u}/{u}.tif", timeout=600).content)
        fs.append(rasterio.open(f))
    z, t = merge(fs, bounds=(18.27, 43.85, 18.57, 44.12))
    z = gaussian_filter(grey_opening(z[0].astype(float), size=(3, 3)), 0.7)
    k = gpd.GeoSeries([Point(18.29, 43.87), Point(18.55, 44.11)], crs=CRS_WGS).to_crs(CRS_M)
    x0, y0, x1, y1 = k.x[0], k.y[0], k.x[1], k.y[1]
    nx, ny = int((x1 - x0) / RES), int((y1 - y0) / RES)
    XX, YY = np.meshgrid(x0 + (np.arange(nx) + .5) * RES, y1 - (np.arange(ny) + .5) * RES)
    ll = gpd.GeoSeries(gpd.points_from_xy(XX.ravel(), YY.ravel()), crs=CRS_M).to_crs(CRS_WGS)
    H = map_coordinates(z, [(ll.y.to_numpy() - t.f) / t.e - .5, (ll.x.to_numpy() - t.c) / t.a - .5], order=1).reshape(ny, nx)
    zg = gpd.read_parquet(RAW / "overture_nisici" / "building.parquet")[["geometry"]].to_crs(CRS_M)
    B = rasterize(((g.buffer(12), 1) for g in zg.geometry), out_shape=(ny, nx), transform=from_origin(x0, y1, RES, RES),
                  fill=0).astype(np.uint8)
    S = np.hypot(*np.gradient(H, RES))
    sg = gpd.read_parquet(RAW / "overture_nisici" / "segment.parquet")
    m18 = sg[sg.routes.map(lambda x: x is not None and any("".join(c for c in (y.get("ref") or "") if c.isdigit()) == "18" for y in x))]
    m18 = m18.to_crs(CRS_M).union_all()
    # krajevi (1 km) se spajaju na postojeće ceste, tamo nema kazne
    kr = gpd.GeoSeries([Point(POCETAK), Point(KRAJ)], crs=CRS_WGS).to_crs(CRS_M).buffer(1000).union_all()
    M = rasterize([(m18.buffer(120).difference(kr), 1)], out_shape=(ny, nx), transform=from_origin(x0, y1, RES, RES), fill=0).astype(np.uint8)
    return H, S, B, x0, y1, M, zg, m18


@nb.njit(cache=True)
def stanje(d, s, sir, k):
    """(cijena po m, vrsta) za razliku teren - cesta; 0 teren/usjek/nasip, 1 tunel, 2 vijadukt."""
    pad = 0.5 * sir * sir * min(s, 0.6) * k[1] + (k[6] if s > 0.35 else 0.0)
    if d >= 0:
        c = (sir * d + d * d) * k[1] + pad
        if d > 14 and k[3] < c or d > 30:
            return k[3], 1
        return c + k[0], 0
    h = -d
    c = (sir * h + 1.5 * h * h) * k[2] + pad
    if h > 8 and k[4] < c or h > 25:
        return k[4], 2
    return c + k[0], 0


@nb.njit(cache=True)
def profil(hz, s, b, ds, dz, nag, sir, k, zgr, povratak):
    n = len(hz)
    z0 = np.floor(hz.min()) - 60
    m = int((hz.max() + 60 - z0) / dz) + 1
    kor = int(np.floor(nag * ds / dz + 1e-9))
    INF = 1e18
    cost = np.full(m, INF)
    cost[int(round((hz[0] - z0) / dz))] = 0.0
    back = np.zeros((n, m), np.int16)
    nov = np.empty(m)
    for i in range(1, n):
        nov[:] = INF
        for j in range(max(0, int((hz[i] - 220 - z0) / dz)), min(m, int((hz[i] + 60 - z0) / dz) + 1)):
            best, arg = INF, 0
            for q in range(max(0, j - kor), min(m, j + kor + 1)):
                if cost[q] < best:
                    best, arg = cost[q], q
            if best < INF:
                d = hz[i] - (z0 + j * dz)
                c, v = stanje(d, s[i], sir, k)
                best += c * ds + (zgr if b[i] and v == 0 else 0.0)
            nov[j] = best
            back[i, j] = arg
        cost[:] = nov
    kraj = int(round((hz[-1] - z0) / dz))
    zr = np.empty(n)
    j = kraj
    if povratak:
        for i in range(n - 1, -1, -1):
            zr[i] = z0 + j * dz
            j = back[i, j]
    return cost[kraj], zr


def splajn(P):
    """Kubni B-splajn s učvršćenim krajevima, tačke na DS m."""
    n = len(P)
    t = np.r_[[0] * 3, np.linspace(0, 1, n - 2), [1] * 3]
    f = BSpline(t, P, 3)(np.linspace(0, 1, n * 40))
    L = np.r_[0, np.cumsum(np.hypot(*np.diff(f, axis=0).T))]
    m = max(int(L[-1] / DS), 10)
    s = np.linspace(0, L[-1], m + 1)
    return np.c_[np.interp(s, L, f[:, 0]), np.interp(s, L, f[:, 1])], L[-1]


def radijusi(q):
    a, b, c = q[:-4], q[2:-2], q[4:]
    v, w = b - a, c - a
    cr = np.abs(v[:, 0] * w[:, 1] - v[:, 1] * w[:, 0])
    return np.hypot(*v.T) * np.hypot(*(c - b).T) * np.hypot(*w.T) / np.maximum(2 * cr, 1e-6)


def ocijeni(P, D, kM=0.0, K=KOSTI, sir=SIRINA):
    H, S, B, x0, y1 = D[:5]
    q, L = splajn(P)
    r, c = (y1 - q[:, 1]) / RES - .5, (q[:, 0] - x0) / RES - .5
    if r.min() < 1 or c.min() < 1 or r.max() > H.shape[0] - 2 or c.max() > H.shape[1] - 2:
        return (1e18, None)
    hz = map_coordinates(H, [r, c], order=1)
    s = map_coordinates(S, [r, c], order=1)
    b = B[r.round().astype(int), c.round().astype(int)]
    k = np.array([K["osnova_m"], K["iskop_m3"], K["nasip_m3"], K["tunel_m"], K["vijadukt_m"], 0, K["strma_padina_m"]])
    ds = L / (len(q) - 1)
    cj, zr = profil(hz, s, b, ds, DZ, MAX_NAGIB, sir, k, K["zgrada"], True)
    if cj > 1e17:
        return (1e18, None)
    vr = np.array([stanje(d, x, sir, k)[1] for d, x in zip(hz - zr, s)])
    portali = int(np.sum(np.abs(np.diff((vr == 1).astype(int)))))
    cj += portali * K["portal"]
    R = radijusi(q)
    kazna = 4e6 * np.sum(np.clip(R_MIN / R - 1, 0, 5)) + 3e5 * max(0.0, zr.max() - KOTA_MAX)
    return cj + VD * L + kazna + kM * ds * np.sum(D[5][r.round().astype(int), c.round().astype(int)][(vr != 1)]), dict(q=q, L=L, ds=ds, hz=hz, s=s, zr=zr, vr=vr, b=b, R=R, cijena=cj, portali=portali)


def pocetna(D, via, kM):
    H, S, B, x0, y1 = D[:5]
    k = 4                                                            # mreža 100 m
    h, zg = H[::k, ::k], B[::k, ::k]
    ny, nx = h.shape
    idx = np.arange(nx * ny).reshape(ny, nx)
    r_, c_, w_ = [], [], []
    for dy, dx in ((0, 1), (1, 0), (1, 1), (1, -1), (1, 2), (2, 1), (1, -2), (2, -1)):
        a = idx[:ny - dy, max(0, -dx):nx - max(0, dx)].ravel(); b = idx[dy:, max(0, dx):nx - max(0, -dx)].ravel()
        L = RES * k * np.hypot(dx, dy); dh = np.abs(h.ravel()[a] - h.ravel()[b])
        w = L + 25 * np.clip(dh - MAX_NAGIB * L, 0, None) + 300.0 * zg.ravel()[b].astype(float) + (kM > 0) * 3 * L * D[5][::k, ::k].ravel()[b]
        r_ += [a, b]; c_ += [b, a]; w_ += [w, w]
    G = coo_matrix((np.concatenate(w_), (np.concatenate(r_), np.concatenate(c_))), shape=(nx * ny,) * 2).tocsr()
    t = gpd.GeoSeries([Point(p) for p in [POCETAK, *via, KRAJ]], crs=CRS_WGS).to_crs(CRS_M)
    cel = [int((y1 - p.y) / RES / k) * nx + int((p.x - x0) / RES / k) for p in t]
    put = []
    for a, b in zip(cel[:-1], cel[1:]):
        _, P = dijkstra(G, indices=a, return_predecessors=True)
        sg = [b]
        while sg[-1] != a:
            sg.append(P[sg[-1]])
        put += sg[::-1]
    g = LineString([(x0 + (i % nx + .5) * RES * k, y1 - (i // nx + .5) * RES * k) for i in put])
    n = int(g.length / 1000) + 2
    P = np.array([g.interpolate(x, normalized=True).coords[0] for x in np.linspace(0, 1, n)])
    P[0], P[-1] = (t.iloc[0].x, t.iloc[0].y), (t.iloc[-1].x, t.iloc[-1].y)
    return P


def kaljenje(arg):
    naziv, var, P, sjeme, sek, D = arg
    kM = VARIJANTE[var]
    rng = np.random.default_rng(sjeme)
    f, _ = ocijeni(P, D, kM); bf, bP = f, P.copy()
    t0 = time.time(); n = 0
    while (u := (time.time() - t0) / sek) < 1:
        T = 6e6 * (1 - u) ** 2 + 2e4
        Q = P.copy()
        i = rng.integers(1, len(P) - 1)
        kor = 500 * (1 - u) + 40
        Q[i] += rng.normal(0, kor, 2)
        if rng.random() < .3 and i + 1 < len(P) - 1:
            Q[i + 1] += rng.normal(0, kor, 2)
        g, _ = ocijeni(Q, D, kM); n += 1
        if g < f or rng.random() < np.exp((f - g) / T):
            P, f = Q, g
            if f < bf:
                bf, bP = f, P.copy()
    return naziv, var, sjeme, bf, bP, n


def main() -> None:
    sek = float(sys.argv[1]) if len(sys.argv) > 1 else 50
    *D, zg, m18 = teren()
    D = tuple(D)
    poc = {(v, n): pocetna(D, t, kM) for v, kM in VARIJANTE.items() for n, t in VIA.items()}
    with Pool(4) as p:
        rez = p.map(kaljenje, [(n, v, P, sj, sek, D) for sj in range(2) for (v, n), P in poc.items()], chunksize=1)
    tab, izlaz, rows, prof = [], {}, [], []
    for var in VARIJANTE:
        for x in sorted((x for x in rez if x[1] == var), key=lambda x: x[3]):
            _, r = ocijeni(x[4], D)
            vr, ds = r["vr"], r["ds"]
            d = r["hz"] - r["zr"]
            van = gpd.GeoSeries([LineString(r["q"][i:i + 2]) for i in range(len(vr) - 1) if vr[i] == 0], crs=CRS_M).buffer(12).union_all()
            sr = zg[zg.intersects(van)]
            tun = np.flatnonzero(np.diff(np.r_[0, (vr == 1).astype(int), 0]))
            info = {"varijanta": var, "polazna": x[0], "duzina_km": round(r["L"] / 1000, 1),
                    "tunel_km": round(float((vr == 1).sum() * ds / 1000), 1), "vijadukt_km": round(float((vr == 2).sum() * ds / 1000), 1),
                    "gradnja_mil_KM": round(r["cijena"] / 1e6), "min_R": round(float(r["R"].min())),
                    "R<250_m_duzine": round(float((r["R"] < 250).sum() * ds)),
                    "max_nagib_pct": round(float(np.abs(np.diff(r["zr"])).max() / ds * 100), 1),
                    "zgrada_u_pojasu": len(sr), "od_toga_>60m2": int((sr.area > 60).sum()), "iteracija": x[5]}
            tab.append(info)
            if var in izlaz:
                continue
            _, r4 = ocijeni(x[4], D, K=KOSTI_4, sir=SIRINA_4)
            prof.append(pd.DataFrame({"varijanta": var[0], "km": np.arange(len(vr)) * ds / 1000, "teren_m": r["hz"].round(1),
                                      "cesta_m": r["zr"].round(1), "vrsta": np.array(["cesta", "tunel", "vijadukt"])[vr]}))
            izlaz[var] = {**info, "gradnja_4_trake_mil_KM": round(r4["cijena"] / 1e6), "do_120m_od_M18_pct": round(100 * float(
                              gpd.GeoSeries(gpd.points_from_xy(*r["q"].T), crs=CRS_M).distance(m18).lt(120).mean())), "tuneli_m": [int(round((b - a) * ds)) for a, b in zip(tun[::2], tun[1::2])],
                          "najvisa_kota": round(float(r["zr"].max())),
                          "iskop_mil_m3": round(float(((SIRINA * d + d * d) * ds)[(vr == 0) & (d > 0)].sum() / 1e6), 2),
                          "nasip_mil_m3": round(float(((SIRINA * -d + 1.5 * d * d) * ds)[(vr == 0) & (d < 0)].sum() / 1e6), 2)}
            nz = np.where(vr == 1, "tunel", np.where(vr == 2, "vijadukt", np.where(d > 3, "usjek", np.where(d < -3, "nasip", "teren"))))
            i = 0
            while i < len(nz) - 1:
                j = i
                while j < len(nz) - 1 and nz[j] == nz[i]:
                    j += 1
                rows.append({"varijanta": var[0], "vrsta": nz[i], "od_km": round(i * ds / 1000, 2), "duzina_m": round((j - i) * ds),
                             "visina_m": round(float(r["zr"][i])), "geometry": LineString(r["q"][i:j + 1])})
                i = j
    print(pd.DataFrame(tab).to_string(index=False))
    json.dump({"varijante": izlaz, "jedinicne_cijene_KM": KOSTI}, open(OUT / "cesta_nisici.json", "w"), ensure_ascii=False, indent=1)
    print(json.dumps(izlaz, ensure_ascii=False, indent=1))
    pd.concat(prof).to_csv(OUT / "cesta_nisici_profil.csv", index=False)
    gpd.GeoDataFrame(rows, crs=CRS_M).to_crs(CRS_WGS).to_file(OUT / "cesta_nisici.geojson", driver="GeoJSON", COORDINATE_PRECISION=5)


if __name__ == "__main__":
    main()
