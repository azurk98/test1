"""Mreža brzih cesta i pruga BiH „od nule“: samo stanovništvo i reljef, bez postojećih puteva u BiH.

1. Čvorovi: gradska jezgra (WorldPop 2026, gustina > 300/km²) i nekoliko manjih centara da nijedno područje ne ostane
   prazno. Svaki stanovnik pripada čvoru do kojeg najbrže stiže po terenu.
2. Vanjski gradovi (Zagreb, Split, Beograd ...) i postojeći autoputevi VAN BiH (A3, A1 ...) su zadani kao gotovi.
3. Putovanja: gravitacija P_i · P_j / (t + 25)², skalirana na brojač M18 Stupari (5.303 vozila/dan, 2021).
4. Moguće veze: najjeftiniji put po terenu između čvorova (500 m); cijena raste s nagibom, prestrm korak = tunel.
   Cijene su podešene na rezultate 38 (Jošanica – Živinice).
5. Izbor: pohlepno se dodaje veza (ili proširenje 2+1 -> 4 trake) s najvećom koristi po KM; nakon svakog koraka uklanja se
   veza koja je u međuvremenu izgubila smisao. Za prugu isto, samo između većih gradova, uz podjelu putovanja cesta/voz.
Sve je model za poređenje oblika mreže, ne projekat: granice entiteta, okoliš, postojeće trase i teret nisu u računu.
Ulaz: raw/worldpop_2026.tif, raw/dem90/*.tif (Copernicus GLO-90, 42–45 N, 15–19 E)
Izlaz: out/mreza_bih.json, out/mreza_bih.geojson
"""
from __future__ import annotations

import glob
import json

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.merge import merge
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra, floyd_warshall
from shapely.geometry import LineString, Point

from common import OUT, RAW

CRS = "+proj=tmerc +lat_0=44 +lon_0=17.8 +k=1 +datum=WGS84 +units=m"
RES = 500.0
X0, Y1, NX, NY = -205e3, 178e3, 780, 740
GRAD = {"Sarajevo": (18.38, 43.856), "Banja Luka": (17.19, 44.775), "Zenica": (17.91, 44.203), "Tuzla": (18.675, 44.538),
        "Mostar": (17.808, 43.343), "Travnik–Vitez": (17.72, 44.18), "Bijeljina": (19.215, 44.757), "Brčko": (18.81, 44.872),
        "Bihać": (15.87, 44.815), "Prijedor": (16.71, 44.98), "Živinice": (18.65, 44.449), "Visoko": (18.18, 43.99),
        "Kakanj": (18.12, 44.13), "Bugojno": (17.45, 44.057), "Sanski Most": (16.665, 44.766), "Doboj": (18.087, 44.732),
        "Gračanica": (18.31, 44.70), "Cazin": (15.94, 44.967), "Trebinje": (18.345, 42.711), "Gradačac": (18.427, 44.88),
        "Zavidovići": (18.145, 44.446), "Gradiška": (17.25, 45.145), "Zvornik": (19.105, 44.386), "Livno": (17.007, 43.827),
        "Tešanj": (17.99, 44.612), "Jajce": (17.27, 44.342), "Goražde": (18.975, 43.667), "Velika Kladuša": (15.806, 45.185),
        "Modriča": (18.30, 44.957), "Široki Brijeg": (17.593, 43.383), "Derventa": (17.908, 44.978), "Konjic": (17.96, 43.652),
        "Foča": (18.775, 43.505), "Višegrad": (19.29, 43.783), "Drvar": (16.383, 44.374), "Čapljina": (17.70, 43.115),
        "Tomislavgrad": (17.225, 43.716), "Gacko": (18.535, 43.167), "Kladanj": (18.69, 44.226), "Vlasenica": (18.94, 44.182),
        "Mrkonjić Grad": (17.085, 44.417), "Srebrenica–Bratunac": (19.33, 44.18), "Orašje": (18.69, 45.03)}
# vanjski: lon, lat, stanovnika regije (hilj.); 0 = samo čvor na postojećem autoputu
VANI = {"Zagreb": (15.98, 45.60, 1100), "Karlovac": (15.55, 45.46, 0), "Otočac": (15.30, 44.86, 0), "Zadar": (15.45, 44.12, 170),
        "Split": (16.60, 43.57, 420), "Ploče": (17.45, 43.06, 40), "Dubrovnik": (18.12, 42.66, 110), "Okučani": (17.21, 45.255, 60),
        "Slavonski Brod": (18.03, 45.175, 120), "Županja": (18.70, 45.09, 0), "Osijek": (18.68, 45.50, 250), "Kuzmin": (19.40, 45.02, 0),
        "Beograd": (19.95, 44.85, 1900), "Novi Sad": (19.83, 45.25, 500), "Užice": (19.85, 43.86, 250), "Podgorica": (19.26, 42.45, 300)}
VANI_VEZE = [("Zagreb", "Karlovac", 30), ("Karlovac", "Otočac", 50), ("Otočac", "Zadar", 60), ("Zadar", "Split", 75), ("Split", "Ploče", 60),
             ("Ploče", "Dubrovnik", 85), ("Zagreb", "Okučani", 75), ("Okučani", "Slavonski Brod", 35), ("Slavonski Brod", "Županja", 28),
             ("Županja", "Kuzmin", 28), ("Kuzmin", "Beograd", 45), ("Kuzmin", "Novi Sad", 45), ("Slavonski Brod", "Osijek", 55),
             ("Osijek", "Županja", 50), ("Beograd", "Novi Sad", 50), ("Beograd", "Užice", 115)]
GRANICA = 0.15                      # međunarodna putovanja u odnosu na domaća iste veličine i udaljenosti
EKSP, POMAK = 2.0, 25.0           # gravitacija (t + POMAK)^-EKSP: bez pomaka bi kratka putovanja bila precijenjena
ELAST = 0.8                        # koliko putovanja raste kad se vrijeme skrati: (t_prije / t_poslije)^ELAST
PRAG_PRUGA = 0.8                   # pruga se nigdje ne isplati sama po sebi; niži prag = najbolja mreža uz javni/EU grant
# dodato odlukom, ne algoritmom: veza s morem i lukom Ploče (na M17 kod Konjica 10.476 voz/dan 2021; teret i turizam nisu u modelu)
STRATEGIJA = [("Sarajevo", "Konjic"), ("Mostar", "Konjic"), ("Mostar", "Čapljina"), ("Čapljina", "Ploče"),
              ("Doboj", "Derventa"), ("Derventa", "Slavonski Brod"), ("Banja Luka", "Gradiška"), ("Gradiška", "Okučani")]   # izlaz na A3
POVEZI = 38000                     # područja s više stanovnika moraju biti na mreži (etapa „povezanost“)
VOT, RAST, ANUITET = 13.6, 2.0, 0.065   # KM po vozilo-satu; prosječan rast koristi kroz vijek; 5% / 30 g.
TIP = {"2+1": dict(cijena=0.53, brzina=85.0, kap=18000), "4 trake": dict(cijena=1.0, brzina=108.0, kap=70000)}


def rasteri():
    f = RAW / "mreza_bih.npz"
    if not f.exists():
        z, t = merge(sorted(glob.glob(str(RAW / "dem90" / "*.tif"))), res=1 / 1200)
        z = np.nan_to_num(z[0].astype(np.float32))
        gy, gx = np.gradient(z, 111320 / 1200, 111320 / 1200 * np.cos(np.radians(44)))
        s = np.hypot(gx, gy).astype(np.float32)
        tr = from_origin(X0, Y1, RES, RES)
        H, S = np.zeros((NY, NX), np.float32), np.zeros((NY, NX), np.float32)
        reproject(z, H, src_transform=t, src_crs="EPSG:4326", dst_transform=tr, dst_crs=CRS, resampling=Resampling.q1)
        reproject(s, S, src_transform=t, src_crs="EPSG:4326", dst_transform=tr, dst_crs=CRS, resampling=Resampling.average)
        with rasterio.open(RAW / "worldpop_2026.tif") as w:
            a = w.read(1); a = np.where(a > 0, a, 0); r, c = np.nonzero(a)
            p = gpd.GeoSeries(gpd.points_from_xy(w.transform.c + (c + .5) * w.transform.a, w.transform.f + (r + .5) * w.transform.e), crs=4326).to_crs(CRS)
            P = np.zeros((NY, NX))
            np.add.at(P, (((Y1 - p.y) / RES).astype(int), ((p.x - X0) / RES).astype(int)), a[r, c])
        np.savez(f, H=H, S=S, P=P)
    a = np.load(f)
    return a["H"], a["S"], a["P"]


SUS = ((0, 1), (1, 0), (1, 1), (1, -1), (1, 2), (2, 1), (1, -2), (2, -1))


def graf(H, S, fja):
    ix = np.arange(NX * NY).reshape(NY, NX)
    h, s = H.ravel(), S.ravel()
    r, c, w = [], [], []
    for dy, dx in SUS:
        a = ix[:NY - dy, max(0, -dx):NX - max(0, dx)].ravel(); b = ix[dy:, max(0, dx):NX - max(0, -dx)].ravel()
        L = RES / 1000 * np.hypot(dx, dy)
        x = fja(L, np.abs(h[a] - h[b]) / (L * 1000), (s[a] + s[b]) / 2) * np.where((h[a] <= .3) & (h[b] <= .3) & (s[a] < .002), 30, 1)
        r += [a, b]; c += [b, a]; w += [x, x]
    return coo_matrix((np.concatenate(w), (np.concatenate(r), np.concatenate(c))), shape=(NX * NY,) * 2).tocsr()


def main() -> None:
    H, S, P = rasteri()
    ime = list(GRAD) + list(VANI); nb = len(GRAD); n = len(ime)
    g = gpd.GeoSeries([Point(*v[:2]) for v in [*GRAD.values(), *VANI.values()]], crs=4326).to_crs(CRS)
    cel = np.array([int((Y1 - p.y) / RES) * NX + int((p.x - X0) / RES) for p in g])
    # vrijeme običnom lokalnom cestom (min): 60 km/h u ravnici, sporije u brdima, krivudavost u nagibu
    Gt = graf(H, S, lambda L, d, s: L / (60 * np.exp(-2.2 * np.minimum(s, .5))) * 60 * (1 + 4 * np.clip(d - .06, 0, .3)))
    T0 = dijkstra(Gt, indices=cel)
    reg = T0[:nb].argmin(0).reshape(NY, NX)
    pop = np.bincount(reg.ravel(), P.ravel(), nb)
    pristup = float((T0[:nb].min(0) * P.ravel()).sum() / P.sum())
    t0 = T0[:, cel]
    ck = lambda a: ime.index(a)
    # trošak ceste s 4 trake (mil. KM/km, sve bez PDV-a) i pruge
    def cesta(a): return lambda L, d, s: L * np.where(d > .05, 93, np.minimum(14 + a * s, 93))
    def pruga(a): return lambda L, d, s: L * np.where(d > .022, 75, np.minimum(9 + a * s, 75))
    J = gpd.GeoSeries([Point(18.3292, 43.9048), Point(18.646, 44.447)], crs=4326).to_crs(CRS)
    j = [int((Y1 - p.y) / RES) * NX + int((p.x - X0) / RES) for p in J]
    def podesi(fja, cilj):
        lo, hi = 0.0, 600.0
        for _ in range(9):
            m = (lo + hi) / 2
            c = dijkstra(graf(H, S, fja(m)), indices=j[0], limit=8000)[j[1]]
            lo, hi = (m, hi) if c < cilj else (lo, m)
        return m
    ac, ap = podesi(cesta, 2720), podesi(pruga, 2650)
    print(f"stanovnika {P.sum():,.0f}; prosječan pristup čvoru {pristup:.0f} min; nagibni koef. cesta {ac:.0f}, pruga {ap:.0f}; "
          f"Sarajevo–Tuzla lokalno {t0[0, 3]:.0f} min (danas 146)")

    def veze(fja, dod, dozv):
        G = graf(H, S, lambda L, d, s: fja(L, d, s) + dod * L)
        D, Pr = dijkstra(G, indices=cel, return_predecessors=True)
        d = D[:, cel]
        E = []
        for i in range(n):
            for k in range(i + 1, n):
                if not dozv(i, k):
                    continue
                if any(m not in (i, k) and dozv(i, m) and dozv(m, k) and d[i, m] < d[i, k] and d[m, k] < d[i, k] and d[i, m] + d[m, k] < 1.06 * d[i, k] for m in range(n)):
                    continue
                put = [cel[k]]
                while put[-1] != cel[i]:
                    put.append(Pr[i, put[-1]])
                q = np.array(put[::-1]); xy = np.c_[X0 + (q % NX + .5) * RES, Y1 - (q // NX + .5) * RES]
                ln = LineString(xy).simplify(700)
                E.append(dict(i=i, k=k, km=ln.length / 1000, cijena=d[i, k] - dod * LineString(xy).length / 1000, nagib=float(S.ravel()[q].mean()), geom=ln))
        return E

    unutra = lambda i, k: (i < nb or k < nb) and t0[i, k] < 260
    E = veze(cesta(ac), 6.0, unutra)
    # putovanja
    st = np.r_[pop, [v[2] * 1000.0 for v in VANI.values()]]
    F = np.outer(st, st) * np.where(np.arange(n)[:, None] < nb, np.where(np.arange(n)[None] < nb, 1, GRANICA), np.where(np.arange(n)[None] < nb, GRANICA, 0))
    np.fill_diagonal(F, 0)
    baza = t0.copy()
    for a, b, m in VANI_VEZE:
        a, b = ck(a), ck(b); baza[a, b] = baza[b, a] = min(m, baza[a, b])
    van = np.arange(n) >= nb
    baza[np.ix_(van, van)] = np.where(np.isin(np.arange(n * n).reshape(n, n)[np.ix_(van, van)], [x for a, b, _ in VANI_VEZE for x in (ck(a) * n + ck(b), ck(b) * n + ck(a))]), baza[np.ix_(van, van)], 9999)
    vr = lambda B: np.maximum(floyd_warshall(B), 12.0)
    tb = vr(baza)
    sj = [ck(x) for x in ("Tuzla", "Živinice", "Gračanica", "Brčko", "Bijeljina", "Gradačac")]
    ju = [ck(x) for x in ("Sarajevo", "Kladanj", "Goražde", "Foča", "Mostar", "Konjic", "Trebinje")]
    q0 = F / (tb + POMAK) ** EKSP
    q0 *= 5303 / (2 * q0[np.ix_(sj, ju)].sum())
    trips = lambda t: q0 * (tb / t) ** ELAST
    korist = lambda t: float((0.5 * (q0 + trips(t)) * (tb - t)).sum()) * 365 / 60 * VOT * RAST / 1e6   # mil. KM/god.

    def matrica(iz):
        B = baza.copy()
        for e, tip in iz.items():
            x = E[e]; v = TIP[tip]["brzina"] * (1 - .35 * min(x["nagib"], .4))
            B[x["i"], x["k"]] = B[x["k"], x["i"]] = min(B[x["i"], x["k"]], x["km"] / v * 60)
        return B
    trosak = lambda iz: sum(E[e]["cijena"] * TIP[t]["cijena"] for e, t in iz.items())

    def tokovi(iz):
        B = matrica(iz); D_, Pr = dijkstra(B, return_predecessors=True); q = trips(np.maximum(D_, 12)); f = np.zeros((n, n))
        for a in range(n):
            for b in range(n):
                if a != b and q[a, b] > 0:
                    m = b
                    while m != a:
                        p_ = Pr[a, m]; f[p_, m] += q[a, b]; m = p_
        f = f + f.T
        return {e: f[E[e]["i"], E[e]["k"]] for e in iz}

    def linije(E_, gradovi):
        """Najjeftiniji nizovi veza između parova većih gradova: dugi pravac vrijedi tek kao cjelina."""
        W = np.zeros((n, n)); br = {}
        for e, x in enumerate(E_):
            W[x["i"], x["k"]] = W[x["k"], x["i"]] = x["cijena"] + 6 * x["km"]; br[x["i"], x["k"]] = br[x["k"], x["i"]] = e
        _, Pr = dijkstra(W, return_predecessors=True); L = set()
        for a in gradovi:
            for b in gradovi:
                if a < b and Pr[a, b] >= 0:
                    m, l = b, []
                    while m != a:
                        l.append(br[m, Pr[a, m]]); m = Pr[a, m]
                    if 2 <= len(l) <= 7:
                        L.add(tuple(sorted(l)))
        return sorted(L)
    glavni = [i for i in range(nb) if pop[i] > 60000] + [ck(x) for x in ("Zagreb", "Split", "Beograd", "Ploče", "Osijek")]
    Lc = linije(E, glavni)
    iz, red, kb = {}, [], 0.0
    while True:
        naj = None
        for e in range(len(E)):
            for tip in TIP:
                if iz.get(e) == tip or iz.get(e) == "4 trake":
                    continue
                n2 = {**iz, e: tip}
                dc = trosak(n2) - trosak(iz); db = korist(vr(matrica(n2))) - kb
                bc = db / (dc * ANUITET)
                if naj is None or bc > naj[0]:
                    naj = (bc, e, tip, dc, db)
        for l in Lc:
            nove = [e for e in l if e not in iz]
            if len(nove) > 1:
                n2 = {**iz, **{e: "2+1" for e in nove}}
                dc = trosak(n2) - trosak(iz); bc = (korist(vr(matrica(n2))) - kb) / (dc * ANUITET)
                if bc > naj[0]:
                    naj = (bc, tuple(nove), "2+1", dc, bc * dc * ANUITET)
        bc, e, tip, dc, db = naj
        if bc < 0.75 or len(red) > 120:
            break
        if isinstance(e, tuple):
            for x in e:
                iz[x] = tip; red.append(dict(veza=f"{ime[E[x]['i']]} – {ime[E[x]['k']]}", tip=tip, km=round(E[x]["km"]), mil=round(E[x]["cijena"] * TIP[tip]["cijena"]), bc=round(bc, 2), e=x, prosirenje=False))
            kb += db
            continue
        red.append(dict(veza=f"{ime[E[e]['i']]} – {ime[E[e]['k']]}", tip=tip, km=round(E[e]["km"]), mil=round(dc), bc=round(bc, 2), e=e, prosirenje=e in iz))
        iz[e] = tip; kb += db
        for x in list(iz):                                         # veza koja više ne nosi svoj trošak
            n2 = {k_: v for k_, v in iz.items() if k_ != x}
            gub = kb - korist(vr(matrica(n2)))
            if x != e and gub / ((trosak(iz) - trosak(n2)) * ANUITET) < 0.6:
                iz = n2; kb -= gub; red.append(dict(veza="ukinuto: " + f"{ime[E[x]['i']]} – {ime[E[x]['k']]}", tip="", km=0, mil=0, bc=0, e=x, prosirenje=False))
    def zadnje(iz):                                                # 2+1 s previše vozila -> 4 trake
        for _ in range(3):
            t_ = tokovi(iz); iz = {e: ("4 trake" if t_[e] > 18000 else v) for e, v in iz.items()}
        return iz
    isplativo = set(iz)
    print(f"etapa isplativost: {sum(E[e]['km'] for e in iz):.0f} km, {trosak(iz) / 1000:.1f} mlrd KM, korist {kb:.0f} mil/god")
    # provjera glavnog stabla: preko Zenice umjesto direktno Kakanj – Zavidovići
    ve = {frozenset((ime[x["i"]], ime[x["k"]])): e for e, x in enumerate(E)}
    dirk, zen = ve[frozenset(("Kakanj", "Zavidovići"))], ve[frozenset(("Zenica", "Zavidovići"))]
    if dirk in iz and zen not in iz:
        n2 = {k_: v for k_, v in iz.items() if k_ != dirk} | {zen: "4 trake", ve[frozenset(("Zenica", "Kakanj"))]: "4 trake"}
        k2 = korist(vr(matrica(n2)))
        ne1, ne2 = kb - trosak(iz) * ANUITET, k2 - trosak(n2) * ANUITET
        print(f"stablo direktno: korist {kb:.0f}, trošak {trosak(iz):.0f}, neto {ne1:.0f}; preko Zenice: korist {k2:.0f}, trošak {trosak(n2):.0f}, neto {ne2:.0f} mil/god")
        if ne2 > ne1 - 15:                                        # praktično jednako -> dolina i Zenica (130.000 st.) umjesto planine
            iz, kb = n2, k2; isplativo = set(iz); red.append(dict(veza="stablo preko Zenice", tip="", km=0, mil=0, bc=None, e=zen, prosirenje=False))
    for p_ in STRATEGIJA:
        e = ve[frozenset(p_)]
        if e not in iz:
            iz[e] = "2+1"; red.append(dict(veza=" – ".join(p_) + " (strateški)", tip="2+1", km=round(E[e]["km"]), mil=round(E[e]["cijena"] * .53), bc=None, e=e, prosirenje=False))
    strat = {ve[frozenset(p_)] for p_ in STRATEGIJA}
    # povezanost: veći gradovi koji su ostali izvan glavne mreže, najjeftinijim 2+1 vezama
    for _ in range(20):
        W = np.full((n, n), np.inf)
        for e, x in enumerate(E):
            W[x["i"], x["k"]] = W[x["k"], x["i"]] = 1e-3 if e in iz else x["cijena"] * TIP["2+1"]["cijena"]
        D_, Pr = dijkstra(np.where(np.isfinite(W), W, 0), indices=0, return_predecessors=True)
        van_ = [i for i in range(nb) if D_[i] > 1 and pop[i] > POVEZI]
        if not van_:
            break
        i = max(van_, key=lambda i: pop[i] / D_[i]); m = i
        while m != 0:
            e = next(q for q, x in enumerate(E) if {x["i"], x["k"]} == {m, Pr[m]})
            if e not in iz:
                iz[e] = "2+1"; red.append(dict(veza=f"{ime[E[e]['i']]} – {ime[E[e]['k']]}", tip="2+1", km=round(E[e]["km"]), mil=round(E[e]["cijena"] * .53), bc=None, e=e, prosirenje=False))
            m = Pr[m]
    iz = zadnje(iz); kb = korist(vr(matrica(iz)))
    tok = tokovi(iz)
    print(pd.DataFrame(red).drop(columns="e").to_string())
    tk = vr(matrica(iz))
    print(f"K provjera; ceste: {len(iz)} veza, {sum(E[e]['km'] for e in iz):.0f} km, {trosak(iz) / 1000:.1f} mlrd KM; korist {kb:.0f} mil/god")
    # ---- pruga: podjela putovanja prema vremenu na novoj cestovnoj mreži
    veliki = [i for i in range(nb) if pop[i] > 55000] + [ck(x) for x in ("Zagreb", "Okučani", "Slavonski Brod", "Osijek", "Beograd", "Ploče", "Kuzmin", "Split")]
    dz = lambda i, k: i in veliki and k in veliki and (i < nb or k < nb) and t0[i, k] < 330
    R = veze(pruga(ap), 3.0, dz)
    rb = np.full((n, n), np.inf); np.fill_diagonal(rb, 0)
    for a, b, m in (("Zagreb", "Okučani", 75), ("Okučani", "Slavonski Brod", 35), ("Slavonski Brod", "Kuzmin", 55), ("Kuzmin", "Beograd", 45), ("Slavonski Brod", "Osijek", 60)):
        rb[ck(a), ck(b)] = rb[ck(b), ck(a)] = m
    qk = trips(tk) * 1.7
    kmr = tk / 60 * 85
    tk = np.where(np.isfinite(tk), tk, 1e4)

    def rkorist(iz_):
        B = rb.copy()
        for e in iz_:
            x = R[e]; B[x["i"], x["k"]] = B[x["k"], x["i"]] = x["km"] / 115 * 60 + 2
        t = floyd_warshall(B) + 25                                  # pristup i čekanje
        u = 1 / (1 + np.exp(0.035 * (t - tk) + 0.9)) * (tk > 25)     # udio voza; na vrlo kratkim relacijama zanemaren
        u = np.where(np.isfinite(t), u, 0)
        return float((qk * u).sum()), float((qk * u * kmr).sum()) * 365 * 0.45 * RAST / 1e6   # putnika/dan; 0,45 KM/pkm (karta + izbjegnuti troškovi ceste)
    ri, rred, rk, rp = [], [], 0.0, 0.0
    Lr = linije(R, veliki)
    while len(ri) < len(R) and len(rred) < 60:
        c = []
        for l in [(e,) for e in range(len(R))] + Lr:
            nove = [e for e in l if e not in ri]
            if nove:
                p_, k_ = rkorist(ri + nove); c.append(((k_ - rk) / (sum(R[e]["cijena"] for e in nove) * ANUITET), nove, p_, k_))
        bc, nove, p_, k_ = max(c, key=lambda x: x[0])
        if bc < PRAG_PRUGA:
            break
        ri += nove; rk, rp = k_, p_
        rred += [dict(veza=f"{ime[R[e]['i']]} – {ime[R[e]['k']]}", km=round(R[e]["km"]), mil=round(R[e]["cijena"]), bc=round(bc, 2)) for e in nove]
        for x in ri[:-len(nove)]:
            o_ = [q for q in ri if q != x]; k2 = rkorist(o_)[1]
            if (rk - k2) / (R[x]["cijena"] * ANUITET) < 0.6 * PRAG_PRUGA:
                rred.pop(ri.index(x)); ri = o_; rk = k2
    e = next(q for q, x in enumerate(R) if {ime[x["i"]], ime[x["k"]]} == {"Čapljina", "Ploče"})
    if e not in ri:                                                # teret do luke, dodato odlukom
        ri.append(e); rred.append(dict(veza="Čapljina – Ploče", km=round(R[e]["km"]), mil=round(R[e]["cijena"]), bc=None))
    print(pd.DataFrame(rred).to_string()); print("pruga:", round(sum(R[e]["km"] for e in ri)), "km", round(sum(R[e]["cijena"] for e in ri) / 1000, 1), "mlrd; putnika/dan", round(rp))
    par = [("Sarajevo", x) for x in ("Banja Luka", "Tuzla", "Mostar", "Bihać", "Zenica", "Bijeljina", "Split", "Beograd", "Zagreb", "Trebinje")] + [("Banja Luka", "Tuzla"), ("Banja Luka", "Bihać"), ("Banja Luka", "Mostar"), ("Tuzla", "Mostar")]
    vrem = {f"{a} – {b}": [round(tb[ck(a), ck(b)]), round(tk[ck(a), ck(b)])] for a, b in par}
    print(vrem)
    for a, b in (("Sarajevo", "Mostar"), ("Sarajevo", "Zvornik"), ("Sarajevo", "Goražde"), ("Mostar", "Trebinje"), ("Tuzla", "Sarajevo")):   # dobit direktne veze na gotovoj mreži
        l = [e for e in linije(E, [ck(a), ck(b)])[0:1] or [()]][0]; nove = [e for e in l if e not in iz]
        if nove:
            n2 = {**iz, **{e: "2+1" for e in nove}}; dc = trosak(n2) - trosak(iz)
            print("dodatno", a, b, [f"{ime[E[e]['i']]}–{ime[E[e]['k']]}" for e in nove], round(dc), "mil, k/t", round((korist(vr(matrica(n2))) - kb) / (dc * ANUITET), 2))
    # stanovnika do 60 min od brze ceste / unutar 30 min
    na = sorted({x for e in iz for x in (E[e]["i"], E[e]["k"])} & set(range(nb)))
    d30 = float(P.ravel()[T0[na].min(0) <= 30].sum() / P.sum())
    rn = sorted({x for e in ri for x in (R[e]["i"], R[e]["k"])} & set(range(nb)))
    r30 = float(P.ravel()[T0[rn].min(0) <= 30].sum() / P.sum())
    print("izvan 30 min:", {ime[i]: round(float(P.ravel()[(T0[na].min(0) > 30) & (reg.ravel() == i)].sum())) for i in range(nb) if P.ravel()[(T0[na].min(0) > 30) & (reg.ravel() == i)].sum() > 8000})
    print("regije:", {ime[i]: round(pop[i]) for i in np.argsort(-pop)})
    print("stanovnika ≤30 min od čvora: ceste", round(d30, 2), "pruga", round(r30, 2))
    fz = {}
    for i_, x in enumerate(red):
        fz.setdefault(x["e"], i_)
    rows = [dict(vrsta="cesta", tip=t, veza=f"{ime[E[e]['i']]} – {ime[E[e]['k']]}", km=round(E[e]["km"]), mil_KM=round(E[e]["cijena"] * TIP[t]["cijena"]), vozila_dan=round(tok[e], -2), etapa="isplativost" if e in isplativo else "veza s morem i EU" if e in strat else "povezanost",
                 red=sorted(iz, key=lambda q: fz[q]).index(e) + 1, geometry=E[e]["geom"]) for e, t in iz.items()]
    rows += [dict(vrsta="pruga", tip="", veza=x["veza"], km=x["km"], mil_KM=x["mil"], red=i + 1, geometry=R[e]["geom"]) for i, (e, x) in enumerate(zip(ri, rred))]
    o = gpd.GeoDataFrame(rows, crs=CRS)
    print(o[o.vrsta == "cesta"].drop(columns="geometry").sort_values("vozila_dan", ascending=False).to_string(index=False))
    o.to_crs(4326).to_file(OUT / "mreza_bih.geojson", driver="GeoJSON", COORDINATE_PRECISION=4)
    json.dump({"cvorovi": [{"ime": a, "lon": GRAD[a][0], "lat": GRAD[a][1], "stanovnika_regije": round(pop[i])} for i, a in enumerate(GRAD)],
               "vremena_min": vrem, "ceste": {"km": round(sum(E[e]["km"] for e in iz)), "mlrd_KM": round(trosak(iz) / 1000, 1), "do_30min": round(d30, 3)},
               "cijena_po_etapama_mil": {k_: int(v) for k_, v in o[o.vrsta == "cesta"].groupby("etapa").mil_KM.sum().items()}, "km_4_trake": int(o[o.tip == "4 trake"].km.sum()),
               "pruge": {"km": round(sum(R[e]["km"] for e in ri)), "mlrd_KM": round(sum(R[e]["cijena"] for e in ri) / 1000, 1), "do_30min": round(r30, 3)}},
              open(OUT / "mreza_bih.json", "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
