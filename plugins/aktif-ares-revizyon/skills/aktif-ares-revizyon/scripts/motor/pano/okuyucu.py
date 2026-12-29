"""Haberleşme (IZT) kat planını okur: bölgeler, IPS panoları, cihazlar (LAP, MK/MAP, AKP) ve bağlantı topolojisi.

Plan çiziminde (model alanı):
  - Yazılar 'MH-5-ZK-IPS3', 'MH-5-ZK-LAP1', 'MH-5-ZK-MAP1', 'MH-1-ZK-AKP2': bölge (MH-5-ZK), tür ve numara.
  - LAP / MK / AKP cihazları blok olarak yerleştirilir (Lokal_Alarm_Paneli, Merkezi_Kontrol, AKP5); etiketi yanındaki yazıdır.
  - IPS panoları taraktır: bir bara hattı (polylineler) boyunca dizilmiş yazılar; panolar baradaki boşluklara oturur ya da
    parantezle sarılır, yani panonun yeri baranın üzerindeki konumudur. Cihazlar da hattın ortasında durabilir.
  - Haberleşme hatları IPS-COM katmanında polylinedir (örneklerde pembe ACI 6 ya da camgöbeği ACI 4), CAT-6A ağ hattı
    katman rengindedir (ByLayer, turuncu).
Topoloji, panoların ve cihazların hat güzergâhı üzerindeki konumundan çıkarılır: güzergâh grafiği kurulur, uç noktaları
15 birimden yakın polylineler birleşik sayılır, cihazlar kutularına değen tüm hat uçlarını birleştiren düğümdür, IPS
yazıları en yakın güzergâh noktasına bağlanır. Düğümler arasındaki güzergâh mesafelerinden en küçük kapsayan ağaç alınır:
düz bir bara zincire, dallanan bara ağaca dönüşür. Cihazlar etiketlerine değil bağlı oldukları hat ağına göre bölgeye
atanır; etiketle ağın çeliştiği yerler (çizim hatası) uyarı olarak bildirilir.
"""
from __future__ import annotations

import heapq
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import ezdxf
from ezdxf import bbox

OKUYUCU_SURUM = 1  # okuyucunun çıktısı değişirse artırın: oturumdaki plan önbelleği geçersiz olur
ETIKET = re.compile(r"^([A-Za-zÇĞİÖŞÜ]{1,6}-\d+-[0-9A-Za-z]+)-(IPS|LAP|MAP|AKP)(\d+)$")
BOLGE_AD = re.compile(r"^[A-Za-zÇĞİÖŞÜ]{1,6}-(\d+)-([0-9A-Za-z]+)$")
HABERLESME_KATMANI = "IPS-COM"
AG_RENGI = 256  # ByLayer: katman renginde (turuncu) çizilen CAT-6A ağ hattı
BOSLUK = 15.0  # bu mesafeden yakın uç noktaları birleşik sayılır (panoların oturduğu bara boşluğu 10)
IPS_MENZIL = 140.0  # IPS yazısının baraya en fazla uzaklığı
CIHAZ_PAYI = 12.0  # cihaz sembolünün sınırından bara bağlantısı için pay
ETIKET_MENZIL = 300.0  # cihaz sembolü ile etiketi arasındaki en fazla uzaklık
TUR_AD = {"IPS": "IPS", "LAP": "LAP", "MAP": "MK", "AKP": "AKP"}
BLOK_ROLU = (("lokal", "alarm", "LAP"), ("merkezi", "kontrol", "MAP"), ("akp", "", "AKP"), ("ameliyat", "", "AKP"))


@dataclass
class Dugum:
    ad: str  # çizimdeki etiket (MH-5-ZK-IPS3)
    tur: str  # IPS | LAP | MAP | AKP
    no: int
    bolge: str  # hat ağına göre atanan bölge
    x: float
    y: float
    kutu: tuple[float, float, float, float]
    simge: str = ""  # cihazın blok adı
    yon: str = ""  # IPS yazısının yönü: 'dikey' (döndürülmüş) | 'yatay'
    anahtar: str = ""  # benzersiz anahtar (aynı etiket çizimde iki kez geçerse "#2" eklenir)
    etiket_bolgesi: str = ""  # etiketteki bölge (bolge farklıysa çizim hatası)


@dataclass
class Kenar:
    a: str  # düğüm anahtarı
    b: str
    uzunluk: float  # güzergâh uzunluğu (çizim birimi)


@dataclass
class Bolge:
    ad: str  # MH-5-ZK
    kat: str  # ZK
    no: int
    dugumler: dict[str, Dugum] = field(default_factory=dict)  # anahtar -> düğüm
    kenarlar: list[Kenar] = field(default_factory=list)
    kok: str = ""  # zincirin başladığı düğüm anahtarı (MK varsa o)
    zincir: list[str] = field(default_factory=list)  # kökten başlayarak IPS anahtarları
    mesafe: dict[str, dict[str, float]] = field(default_factory=dict)  # anahtar -> anahtar -> güzergâh mesafesi
    x: float = 0.0
    y: float = 0.0  # bölge etiketinin konumu
    uyarilar: list[str] = field(default_factory=list)
    ag_hatti: bool = False  # MK'dan CAT-6A ağ hattı çizilmiş mi

    def turler(self, tur: str) -> list[Dugum]:
        return sorted((d for d in self.dugumler.values() if d.tur == tur), key=lambda d: (d.no, d.anahtar))


@dataclass
class KatPlani:
    dosya: str
    kat: str  # ZK, 1K ...
    bolgeler: list[Bolge]
    renkler: dict[int, int]  # haberleşme katmanındaki polyline renkleri -> sayı
    uyarilar: list[str] = field(default_factory=list)

    def ozet(self) -> str:
        satirlar = []
        for b in self.bolgeler:
            ips, lap, mk, akp = (len(b.turler(t)) for t in ("IPS", "LAP", "MAP", "AKP"))
            satirlar.append(f"{b.ad}: {ips} IPS, {lap} LAP, {mk} MK, {akp} AKP")
        return "; ".join(satirlar)

    def sayilar(self) -> dict[str, int]:
        return {t: sum(len(b.turler(t)) for b in self.bolgeler) for t in ("IPS", "LAP", "MAP", "AKP")}


# ---- yardımcılar ---------------------------------------------------------------
def _metin(e) -> str:
    return (e.dxf.text if e.dxftype() == "TEXT" else e.plain_text()).strip()


def _kutu(e):
    try:
        b = bbox.extents([e], fast=True)
    except Exception:
        return None
    if not b.has_data:
        return None
    return b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y


def _nokta_kutu_mesafesi(x: float, y: float, k) -> float:
    dx = max(k[0] - x, 0.0, x - k[2])
    dy = max(k[1] - y, 0.0, y - k[3])
    return math.hypot(dx, dy)


def _segmente_yaklas(px, py, ax, ay, bx, by):
    """P noktasının AB doğru parçasına en yakın noktası: (x, y, t, mesafe)."""
    dx, dy = bx - ax, by - ay
    u = dx * dx + dy * dy
    t = 0.0 if u == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / u))
    x, y = ax + t * dx, ay + t * dy
    return x, y, t, math.hypot(px - x, py - y)


def blok_rolu(ad: str, aciklama: str = "") -> str | None:
    """Blok adından (ya da sembol listesindeki açıklamasından) cihaz türü: LAP, MAP, AKP; yoksa None."""
    s = f"{ad} {aciklama}".lower().replace("ı", "i").replace("İ", "i")
    for a, b, rol in BLOK_ROLU:
        if a in s and (not b or b in s):
            return rol
    return None


# ---- sembol listesi ------------------------------------------------------------
def sembol_listesi_oku(dxf: Path | str) -> dict:
    """Sembol listesi çizimi: semboller ile açıklamaları aynı satırdan eşler, notları ve kablo bilgilerini alır.

    Döner: {"semboller": {blok adı: açıklama}, "notlar": [...], "kablolar": {başlık: yazı}, "baslik": str}.
    """
    doc = ezdxf.readfile(dxf)
    msp = doc.modelspace()
    yazilar = []
    for e in msp:
        if e.dxftype() in ("TEXT", "MTEXT"):
            t = _metin(e)
            k = _kutu(e)
            if t and k:
                yazilar.append((t, k))
    baslik = next((t for t, _ in yazilar if "SEMBOL L" in t.upper()), "")
    semboller: dict[str, str] = {}
    for e in msp.query("INSERT"):
        k = _kutu(e)
        if k is None:
            k = (e.dxf.insert.x - 10, e.dxf.insert.y - 10, e.dxf.insert.x + 10, e.dxf.insert.y + 10)
        cy = (k[1] + k[3]) / 2
        sag = [(t, kk) for t, kk in yazilar if kk[0] >= k[2] - 5 and abs((kk[1] + kk[3]) / 2 - cy) < 25]
        if sag:
            semboller[e.dxf.name] = min(sag, key=lambda s: s[1][0])[0]
    notlar = [t for t, _ in yazilar if re.match(r"^\d+\s*-", t) or t.upper().startswith("NOTLAR") or "KABLO" in t.upper()]
    kablolar = {}
    for t in notlar:
        m = re.match(r"^\d+\s*-\s*(.+?):\s*(.+)$", t)
        if m:
            kablolar[m.group(1).strip()] = m.group(2).strip()
    return {"semboller": semboller, "notlar": notlar, "kablolar": kablolar, "baslik": baslik}


def sembol_listelerini_birlestir(listeler: list[dict]) -> dict:
    """Birden çok sembol listesini (ör. haberleşme + elektrik) tek sözlükte birleştirir. Aynı blok adı birden çok listede
    varsa ilk listedeki açıklama kalır."""
    sonuc: dict = {"semboller": {}, "notlar": [], "kablolar": {}, "baslik": ""}
    basliklar = []
    for s in listeler:
        for ad, aciklama in s.get("semboller", {}).items():
            sonuc["semboller"].setdefault(ad, aciklama)
        sonuc["notlar"] += [n for n in s.get("notlar", []) if n not in sonuc["notlar"]]
        for k, v in s.get("kablolar", {}).items():
            sonuc["kablolar"].setdefault(k, v)
        if s.get("baslik"):
            basliklar.append(s["baslik"])
    sonuc["baslik"] = " | ".join(basliklar)
    return sonuc


# ---- kat planı -----------------------------------------------------------------
def kat_plani_oku(dxf: Path | str, sembol: dict | None = None, renkler: set[int] | None = None) -> KatPlani:
    """Haberleşme planı DXF'ini okur. renkler: seri haberleşme hattı sayılacak ACI renkleri (None: katmandaki pembe ve
    camgöbeği gibi tüm renkli hatlar; ByLayer turuncu hat CAT-6A ağıdır)."""
    dxf = Path(dxf)
    doc = ezdxf.readfile(dxf)
    msp = doc.modelspace()
    rol_haritasi = {}
    for ad, aciklama in ((sembol or {}).get("semboller") or {}).items():
        r = blok_rolu(ad, aciklama)
        if r:
            rol_haritasi[ad] = r
    uyarilar: list[str] = []

    # --- yazılar
    etiketler: list[dict] = []
    bolge_yazilari: list[dict] = []
    for e in msp:
        if e.dxftype() not in ("TEXT", "MTEXT"):
            continue
        t = _metin(e)
        k = _kutu(e)
        if not t or k is None:
            continue
        aci = e.dxf.get("rotation", 0.0) if e.dxftype() == "TEXT" else e.get_rotation()
        m = ETIKET.match(t)
        if m:
            etiketler.append({"ad": t, "bolge": m.group(1), "tur": m.group(2), "no": int(m.group(3)), "kutu": k,
                              "yon": "dikey" if abs(math.sin(math.radians(aci))) > 0.7 else "yatay"})
        elif BOLGE_AD.match(t) and (e.dxf.height if e.dxftype() == "TEXT" else e.dxf.char_height) >= 20:
            bolge_yazilari.append({"ad": t, "x": (k[0] + k[2]) / 2, "y": (k[1] + k[3]) / 2})

    # --- cihaz blokları
    cihazlar: list[dict] = []
    for e in msp.query("INSERT"):
        rol = rol_haritasi.get(e.dxf.name) or blok_rolu(e.dxf.name)
        if rol not in ("LAP", "MAP", "AKP"):
            continue
        k = _kutu(e)
        if k is None:
            x, y = e.dxf.insert.x, e.dxf.insert.y
            k = (x - 20, y - 20, x + 20, y + 20)
        cihazlar.append({"tur": rol, "blok": e.dxf.name, "kutu": k, "merkez": ((k[0] + k[2]) / 2, (k[1] + k[3]) / 2)})

    tum: list[Dugum] = []
    sayac: dict[str, int] = {}

    def anahtar(ad: str) -> str:
        sayac[ad] = sayac.get(ad, 0) + 1
        return ad if sayac[ad] == 1 else f"{ad}#{sayac[ad]}"

    # --- cihaz etiketleri: her cihaza en yakın aynı türdeki etiket
    for tur in ("LAP", "MAP", "AKP"):
        ets = [x for x in etiketler if x["tur"] == tur]
        cs = [c for c in cihazlar if c["tur"] == tur]
        cift = sorted((math.hypot(((x["kutu"][0] + x["kutu"][2]) / 2) - c["merkez"][0],
                                  ((x["kutu"][1] + x["kutu"][3]) / 2) - c["merkez"][1]), i, j)
                      for i, x in enumerate(ets) for j, c in enumerate(cs))
        kullanilan_e, kullanilan_c = set(), set()
        for dist, i, j in cift:
            if dist > ETIKET_MENZIL or i in kullanilan_e or j in kullanilan_c:
                continue
            kullanilan_e.add(i)
            kullanilan_c.add(j)
            x, c = ets[i], cs[j]
            tum.append(Dugum(x["ad"], tur, x["no"], x["bolge"], *c["merkez"], c["kutu"], simge=c["blok"],
                             anahtar=anahtar(x["ad"]), etiket_bolgesi=x["bolge"]))
        for j, c in enumerate(cs):
            if j not in kullanilan_c:
                uyarilar.append(f"{TUR_AD[tur]} sembolünün ({c['merkez'][0]:.0f}, {c['merkez'][1]:.0f}) yakınında etiketi "
                                "bulunamadı; atlandı.")
        for i, x in enumerate(ets):
            if i not in kullanilan_e:
                uyarilar.append(f"'{x['ad']}' etiketine ait {TUR_AD[tur]} sembolü bulunamadı; atlandı.")

    # --- IPS panoları (yazı konumu)
    gorulen: set[str] = set()
    for x in etiketler:
        if x["tur"] != "IPS":
            continue
        if x["ad"] in gorulen:
            uyarilar.append(f"'{x['ad']}' etiketi çizimde birden çok kez geçiyor; ilki kullanıldı.")
            continue
        gorulen.add(x["ad"])
        k = x["kutu"]
        tum.append(Dugum(x["ad"], "IPS", x["no"], x["bolge"], (k[0] + k[2]) / 2, (k[1] + k[3]) / 2, k, yon=x["yon"],
                         anahtar=anahtar(x["ad"]), etiket_bolgesi=x["bolge"]))

    # --- haberleşme polylineleri
    parcalar: list[dict] = []
    renk_say: dict[int, int] = {}
    for e in msp.query("LWPOLYLINE"):
        if e.dxf.layer != HABERLESME_KATMANI:
            continue
        pts = [(float(p[0]), float(p[1])) for p in e.get_points("xy")]
        if len(pts) < 2 or e.closed or (math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 0.5 and len(pts) > 2):
            continue  # bölge çerçevesi gibi kapalı şekiller
        renk = e.dxf.color
        if renk == 3:
            continue
        renk_say[renk] = renk_say.get(renk, 0) + 1
        parcalar.append({"pts": pts, "renk": renk})
    seri_renkleri = renkler if renkler is not None else {c for c in renk_say if c not in (AG_RENGI, 3)}
    seri = [p for p in parcalar if p["renk"] in seri_renkleri]
    ag = [p for p in parcalar if p["renk"] == AG_RENGI]

    bolgeler = _topoloji(tum, seri, ag, bolge_yazilari, uyarilar)
    kat = ""
    if bolgeler:
        kat = max({b.kat for b in bolgeler}, key=lambda k: sum(1 for b in bolgeler if b.kat == k))
    return KatPlani(dxf.name, kat, bolgeler, renk_say, uyarilar)


# ---- topoloji ------------------------------------------------------------------
def _topoloji(dugumler: list[Dugum], seri: list[dict], ag: list[dict], bolge_yazilari: list[dict],
              uyarilar: list[str]) -> list[Bolge]:
    """Güzergâh grafiğini kurar, düğümleri bağlar, cihazları hat ağına göre bölgelere atar; her bölge için en küçük
    kapsayan ağacı, kökü ve IPS zincirini üretir."""
    koseler: list[tuple[float, float]] = []
    komsu: list[list[tuple[int, float]]] = []
    segmentler: set[tuple[int, int]] = set()

    def kose(x: float, y: float) -> int:
        for i, (a, b) in enumerate(koseler):
            if abs(a - x) < 0.6 and abs(b - y) < 0.6:
                return i
        koseler.append((x, y))
        komsu.append([])
        return len(koseler) - 1

    def kenar(i: int, j: int, w: float | None = None, segment: bool = False) -> None:
        if i == j:
            return
        w = math.hypot(koseler[i][0] - koseler[j][0], koseler[i][1] - koseler[j][1]) if w is None else w
        komsu[i].append((j, w))
        komsu[j].append((i, w))
        if segment:
            segmentler.add((min(i, j), max(i, j)))

    # T bağlantıları: bir uç noktası başka polylinenin ortasına değiyorsa o parça dokunma noktasında bölünür
    yollar = [list(p["pts"]) for p in seri]
    for pi, p in enumerate(yollar):
        for ucu in (p[0], p[-1]):
            for qi, q in enumerate(yollar):
                if qi == pi:
                    continue
                for si in range(len(q) - 1):
                    x, y, t, mesafe = _segmente_yaklas(ucu[0], ucu[1], *q[si], *q[si + 1])
                    if mesafe < 1.5 and 0.0 < t < 1.0:
                        q.insert(si + 1, (x, y))
                        break
    indeksli = []
    for p in yollar:
        idx = [kose(x, y) for x, y in p]
        for a, b in zip(idx, idx[1:]):
            kenar(a, b, segment=True)
        indeksli.append(idx)
    # boşluk köprüleri: farklı parçaların uç noktaları 15 birimden yakınsa birleştir (panoların oturduğu bara boşluğu)
    uclar = [(idx[0], pi) for pi, idx in enumerate(indeksli)] + [(idx[-1], pi) for pi, idx in enumerate(indeksli)]
    for n, (i, pi) in enumerate(uclar):
        for j, pj in uclar[n + 1:]:
            if pi != pj and i != j:
                d = math.hypot(koseler[i][0] - koseler[j][0], koseler[i][1] - koseler[j][1])
                if d <= BOSLUK:
                    kenar(i, j, d)

    def baglan(d: Dugum) -> int | None:
        """Cihaz: kutusuna değen tüm hat köşelerini birleştiren düğüm. IPS: en yakın güzergâh noktası."""
        if d.tur != "IPS":
            degenler = [i for i, (kx, ky) in enumerate(koseler) if _nokta_kutu_mesafesi(kx, ky, d.kutu) <= CIHAZ_PAYI]
            if degenler:
                merkez = kose(d.x, d.y)
                for i in degenler:
                    kenar(merkez, i)
                return merkez
        en = None
        for a, b in segmentler:
            (ax, ay), (bx, by) = koseler[a], koseler[b]
            sx, sy, t, _ = _segmente_yaklas(d.x, d.y, ax, ay, bx, by)
            m = math.hypot(sx - d.x, sy - d.y) if d.tur == "IPS" else _nokta_kutu_mesafesi(sx, sy, d.kutu)
            if en is None or m < en[0]:
                en = (m, a, b, t, sx, sy)
        if en is None or en[0] > (IPS_MENZIL if d.tur == "IPS" else CIHAZ_PAYI):
            return None
        m, a, b, t, sx, sy = en
        if t <= 1e-9:
            return a
        if t >= 1 - 1e-9:
            return b
        n = kose(sx, sy)  # segmenti dokunma noktasında böl
        komsu[a] = [(j, w) for j, w in komsu[a] if j != b]
        komsu[b] = [(j, w) for j, w in komsu[b] if j != a]
        segmentler.discard((a, b))
        kenar(a, n, segment=True)
        kenar(n, b, segment=True)
        return n

    bagli: dict[str, int] = {}
    for d in dugumler:
        i = baglan(d)
        if i is None:
            uyarilar.append(f"{d.ad}: haberleşme hattına bağlanamadı (hat bulunamadı ya da çok uzak).")
        else:
            bagli[d.anahtar] = i

    # hat ağı bileşenleri: cihazlar etiketlerine değil bağlı oldukları ağın bölgesine atanır
    bilesen = list(range(len(koseler)))

    def bul(i: int) -> int:
        while bilesen[i] != i:
            bilesen[i] = bilesen[bilesen[i]]
            i = bilesen[i]
        return i

    for i, nb in enumerate(komsu):
        for j, _ in nb:
            bilesen[bul(i)] = bul(j)
    agirlik: dict[int, dict[str, int]] = {}
    for d in dugumler:
        if d.anahtar in bagli and d.tur in ("IPS", "MAP"):
            c = bul(bagli[d.anahtar])
            agirlik.setdefault(c, {})
            agirlik[c][d.bolge] = agirlik[c].get(d.bolge, 0) + 1
    bilesen_bolge = {c: max(w, key=w.get) for c, w in agirlik.items()}
    for d in dugumler:
        if d.tur == "IPS" or d.anahtar not in bagli:
            continue
        hedef = bilesen_bolge.get(bul(bagli[d.anahtar]))
        if hedef and hedef != d.bolge:
            uyarilar.append(f"{d.ad}: etiketteki bölge {d.bolge}, ancak çizimde {hedef} haberleşme hattına bağlı; "
                            f"{hedef} bölgesinde ele alındı (etiket hatası olabilir).")
            d.bolge = hedef

    bolgeler: dict[str, Bolge] = {}
    for d in dugumler:
        b = bolgeler.get(d.bolge)
        if b is None:
            m = BOLGE_AD.match(d.bolge)
            b = bolgeler[d.bolge] = Bolge(d.bolge, m.group(2) if m else "", int(m.group(1)) if m else 0)
        b.dugumler[d.anahtar] = d
    for y in bolge_yazilari:
        if y["ad"] in bolgeler:
            bolgeler[y["ad"]].x, bolgeler[y["ad"]].y = y["x"], y["y"]
    for b in bolgeler.values():
        if not b.x:
            ips = b.turler("IPS")
            if ips:
                b.x, b.y = ips[0].x, ips[0].y

    def dijkstra(kaynak: int) -> dict[int, float]:
        uzak = {kaynak: 0.0}
        yig = [(0.0, kaynak)]
        while yig:
            dist, i = heapq.heappop(yig)
            if dist > uzak.get(i, math.inf):
                continue
            for j, w in komsu[i]:
                nd = dist + w
                if nd < uzak.get(j, math.inf):
                    uzak[j] = nd
                    heapq.heappush(yig, (nd, j))
        return uzak

    for b in bolgeler.values():
        for d in b.dugumler.values():
            if d.anahtar not in bagli:
                b.uyarilar.append(f"{d.ad}: haberleşme hattına bağlanamadı.")
        anahtarlar = [a for a in b.dugumler if a in bagli]
        mesafe: dict[str, dict[str, float]] = {}
        for a in anahtarlar:
            u = dijkstra(bagli[a])
            mesafe[a] = {c: u[bagli[c]] for c in anahtarlar if bagli[c] in u}
        b.mesafe = mesafe
        if not anahtarlar:
            continue
        mk = [a for a in anahtarlar if b.dugumler[a].tur == "MAP"]
        ips = [a for a in anahtarlar if b.dugumler[a].tur == "IPS"]
        kok = mk[0] if mk else (min(ips, key=lambda a: b.dugumler[a].no) if ips else anahtarlar[0])
        b.kok = kok
        girdi = {kok}
        kalan = set(anahtarlar) - girdi
        kenarlar: list[Kenar] = []
        while kalan:
            en = None
            for a in girdi:
                for c in kalan:
                    w = mesafe[a].get(c)
                    if w is not None and (en is None or w < en[0]):
                        en = (w, a, c)
            if en is None:
                b.uyarilar.append("Haberleşme hattıyla bağlanmayan düğümler: "
                                  + ", ".join(b.dugumler[a].ad for a in sorted(kalan)))
                break
            kenarlar.append(Kenar(en[1], en[2], en[0]))
            girdi.add(en[2])
            kalan.discard(en[2])
        b.kenarlar = kenarlar
        cocuk: dict[str, list[tuple[float, str]]] = {}
        for k in kenarlar:
            cocuk.setdefault(k.a, []).append((k.uzunluk, k.b))
        sira: list[str] = []

        def gez(a: str) -> None:
            sira.append(a)
            for _, c in sorted(cocuk.get(a, [])):
                gez(c)
        gez(kok)
        b.zincir = [a for a in sira if b.dugumler[a].tur == "IPS"]

    # CAT-6A ağ hattı: MK'ya bağlanan turuncu polyline var mı
    for b in bolgeler.values():
        for d in b.dugumler.values():
            if d.tur == "MAP":
                for p in ag:
                    for ucu in (p["pts"][0], p["pts"][-1]):
                        if _nokta_kutu_mesafesi(ucu[0], ucu[1], d.kutu) <= CIHAZ_PAYI + 3:
                            b.ag_hatti = True
    return sorted(bolgeler.values(), key=lambda b: (b.no, b.ad))
