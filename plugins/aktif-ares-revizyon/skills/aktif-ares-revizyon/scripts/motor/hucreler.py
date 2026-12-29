"""Tek hat / pano görünüşü paftalarında hücre (pano) sütunlarını bulur ve sırasını değiştirir.

ARES çizimlerinde hücreler blok değildir: her hücre, paftada yan yana dizili bir sütundaki gevşek
çizgi, yazı ve küçük sembol bloklarından oluşur. Sütunlar şöyle bulunur:
  1. Başlık tablosu: aynı hizada, aynı yükseklikte en az 3 yazıdan oluşan satırlar (hücre kodu, tip, ad...).
     En çok üyeli satırın yazı merkezleri sütun merkezleridir.
  2. Sınırlar: iki komşu merkez arasındaki dikey çizgilerden toplam boyu en uzun olan küme (tablo
     ayırıcıları ve hücre gövdesi kenarları); en soldaki ve en sağdaki sınır da aynı yolla bulunur.
  3. Dikey kapsam: sınır çizgilerinin üst ve alt uçları; altına konan ölçü (DIMENSION) varlıkları da dahil.
Sıralama değişince her varlık şuna göre taşınır:
  - tamamen bir sütunun içindeyse sütunuyla birlikte,
  - tam bir sınırın üzerindeki ince dikey çizgiler (tablo ayırıcıları) o sınırın yeni yerine,
  - birden çok sütuna yayılanlar (bara, ortak başlıklar) yerinde kalır,
  - başlıktaki sıra numarası satırı (ör. 'SN 123456-01, -02, ...') yerinde kalır: numaralar konuma göredir.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from ezdxf import bbox

from .ares import ANTET_UST_Y

SATIR_TOL = 0.3  # yazı yüksekliği oranı
SINIR_TOL_MM = 0.15  # kâğıtta; sınır üzerindeki çizgiler
KUME_MM = 0.8  # dikey çizgi kümeleme aralığı (kâğıtta)
OLCU_ALT_MM = 12.0  # hücrelerin altındaki ölçülerin aranacağı mesafe (kâğıtta)


@dataclass
class Sutun:
    no: int  # 1'den başlar, soldan sağa
    sol: float
    sag: float
    merkez: float
    etiketler: list[str] = field(default_factory=list)  # başlık tablosundaki yazılar, yukarıdan aşağı
    sira_etiketleri: list[str] = field(default_factory=list)  # konuma bağlı numaralar ('H01', 'SN 123456-01'); yerinde kalır

    @property
    def ad(self) -> str:
        return self.etiketler[0] if self.etiketler else f"H{self.no}"


@dataclass
class HucreDizisi:
    pafta: object
    sutunlar: list[Sutun]
    alt: float
    ust: float
    sira_satiri: list = field(default_factory=list)  # yerinde kalacak yazı varlıkları

    def ozet(self) -> str:
        return "; ".join(f"H{s.no}: " + " | ".join(s.etiketler)
                         + (f" (konum etiketi: {', '.join(s.sira_etiketleri)})" if s.sira_etiketleri else "")
                         for s in self.sutunlar)


def _satirlar(metinler: list) -> list[list]:
    """Aynı hizada ve aynı yükseklikteki yazı grupları."""
    gruplar: list[list] = []
    for m in sorted(metinler, key=lambda m: (-m.y, m.x)):
        if not m.yazi or abs(m.e.dxf.get("rotation", 0) if m.e.dxftype() == "TEXT" else 0) > 1:
            continue
        for g in gruplar:
            o = g[0]
            if abs(o.y - m.y) < SATIR_TOL * o.h and abs(o.h - m.h) < 0.05 * o.h:
                g.append(m)
                break
        else:
            gruplar.append([m])
    return [sorted(g, key=lambda m: m.x) for g in gruplar if len(g) >= 2]


def _dikey_parcalar(msp, p) -> list[tuple[float, float, float]]:
    """Paftadaki dikey doğru parçaları: (x, y_alt, y_üst)."""
    sonuc = []
    for e in msp.query("LINE LWPOLYLINE"):
        if e.dxftype() == "LINE":
            noktalar = [((e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y))]
        else:
            n = list(e.get_points("xy"))
            noktalar = list(zip(n, n[1:] + ([n[0]] if e.closed else [])))
        for (ax, ay), (bx, by) in noktalar:
            if abs(ax - bx) < 1e-6 * max(1.0, abs(ax)) + 1e-3 and abs(ay - by) > 1e-6:
                if p.icinde(ax, min(ay, by)) and p.icinde(ax, max(ay, by)):
                    sonuc.append((ax, min(ay, by), max(ay, by)))
    return sonuc


def _sinir(parcalar, x0: float, x1: float, mm: float):
    """x0..x1 arasındaki dikey parçalardan toplam boyu en uzun küme: (x, y_alt, y_üst) ya da None."""
    aday = sorted(t for t in parcalar if x0 < t[0] < x1)
    if not aday:
        return None
    # Birbirine çok yakın çizgiler (iki hücrenin gövde kenarları + tablo ayırıcısı) tek sınır bölgesidir;
    # toplam boyu en uzun bölge seçilir, sınır bölgenin ortasıdır.
    kumeler, k = [], [aday[0]]
    for t in aday[1:]:
        if t[0] - k[-1][0] <= KUME_MM * mm:
            k.append(t)
        else:
            kumeler.append(k)
            k = [t]
    kumeler.append(k)
    en = max(kumeler, key=lambda k: sum(t[2] - t[1] for t in k))
    toplam = sum(t[2] - t[1] for t in en)
    x = (en[0][0] + en[-1][0]) / 2
    return x, min(t[1] for t in en), max(t[2] for t in en), toplam


def hucreleri_bul(c, p, msp=None) -> HucreDizisi | None:
    """Paftadaki hücre sütunlarını bulur; bulunamazsa None."""
    msp = msp or c.msp
    mm = p.olcek  # bir kâğıt mm'si kaç çizim birimi
    metinler = [m for m in c.metinler if p.icinde(m.x, m.y)]
    # antetin üstündeki yazılar (antet şablonu satırları sütun sanılmasın)
    antet_ust = p.dunya(0, ANTET_UST_Y)[1]
    metinler = [m for m in metinler if m.y > antet_ust]
    satirlar = _satirlar(metinler)
    if not satirlar:
        return None
    # Başlık tablosu: aynı sayıda üyeli, sütunlara hizalı, birbirine yakın en az 3 satırdan oluşan yığınlardan
    # çizimin en üstündeki (hücre kodu, tip, ad, seri no satırları). Üyeleri birbirinden en az 8 mm uzak olmalı.
    adaylar = []
    for s in satirlar:
        xs = [m.x for m in s]
        if len(s) >= 3 and min(b - a for a, b in zip(xs, xs[1:])) >= 8 * mm:
            adaylar.append(s)
    yiginlar: list[list[list]] = []
    for s in sorted(adaylar, key=lambda s: -s[0].y):
        for y in yiginlar:
            onceki = y[-1]
            if (len(onceki) == len(s) and all(abs(a.x - b.x) < 2 * mm for a, b in zip(onceki, s))
                    and onceki[0].y - s[0].y < 3.5 * max(onceki[0].h, s[0].h)):
                y.append(s)
                break
        else:
            yiginlar.append([s])
    yiginlar = [y for y in yiginlar if len(y) >= 3]
    if not yiginlar:
        return None
    yigin = max(yiginlar, key=lambda y: y[0][0].y)
    baslik = yigin[0]
    merkezler = [m.x for m in baslik]
    tablo_satirlari = list(yigin)
    h = baslik[0].h
    tablo_alt, tablo_ust = tablo_satirlari[-1][0].y - h, baslik[0].y + 2 * h
    # Sınırlar tablo ayırıcılarından bulunur (tek hat çizgileri karışmasın diye sadece tablonun yüksekliğinde).
    parcalar = _dikey_parcalar(msp, p)
    tablodaki = [(x, max(a, tablo_alt), min(b, tablo_ust)) for x, a, b in parcalar if a < tablo_ust and b > tablo_alt]
    sinirlar = []
    ilk_ara = merkezler[1] - merkezler[0]
    son_ara = merkezler[-1] - merkezler[-2]
    araliklar = [(merkezler[0] - ilk_ara, merkezler[0])] + list(zip(merkezler, merkezler[1:])) + \
                [(merkezler[-1], merkezler[-1] + son_ara)]
    for a, b in araliklar:
        s = _sinir(tablodaki, a, b, mm)
        if s is None:
            return None
        sinirlar.append(s)
    xs = [s[0] for s in sinirlar]
    if any(b <= a for a, b in zip(xs, xs[1:])):
        return None
    # Dikey kapsam: sınırlardaki (hücre gövdesi kenarları dahil) uzun çizgilerin en alt ucundan tablonun
    # üst kenarına kadar (tablonun üstündeki revizyon üçgeni gibi şeyler kapsam dışında kalır).
    alt, ust = tablo_alt, baslik[0].y + h
    for x in xs:
        for px, a, b in parcalar:
            if abs(px - x) <= KUME_MM * mm:
                if b - a >= 3 * mm:
                    alt = min(alt, a)
                if a < tablo_ust and b > tablo_alt:
                    ust = max(ust, b)
    sutunlar = [Sutun(i + 1, xs[i], xs[i + 1], merkezler[i]) for i in range(len(merkezler))]
    sira_satiri = []
    for s in tablo_satirlari:
        if _sira_numarasi_mi([m.yazi for m in s]):
            sira_satiri += [m.e for m in s]
            for m in s:
                for sut in sutunlar:
                    if sut.sol < m.x < sut.sag:
                        sut.sira_etiketleri.append(m.yazi)
            continue
        for m in s:
            for sut in sutunlar:
                if sut.sol < m.x < sut.sag:
                    sut.etiketler.append(m.yazi)
    return HucreDizisi(p, sutunlar, alt, ust, sira_satiri)


def _sira_numarasi_mi(yazilar: list[str]) -> bool:
    """'SN 123456-01', 'SN 123456-02', ... gibi soldan sağa artan numaralar."""
    sayilar = []
    for y in yazilar:
        m = re.search(r"(\d+)\D*$", y)
        if not m:
            return False
        sayilar.append(int(m.group(1)))
    on = {re.sub(r"\d+\D*$", "", y) for y in yazilar}
    return len(on) == 1 and all(b == a + 1 for a, b in zip(sayilar, sayilar[1:]))


def _kutu(e, onbellek):
    try:
        b = bbox.extents([e], cache=onbellek, fast=True)
    except Exception:
        return None
    if not b.has_data:
        return None
    return b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y


def eslestir(dizi: HucreDizisi, sira: list[str]) -> tuple[list[int] | None, str]:
    """Yeni sıradaki etiketleri (hücre kodu, adı ya da 'H3') sütunlara eşler.
    Döner: (eski sütun indisleri yeni sırayla, hata mesajı)."""
    def norm(s: str) -> str:
        return re.sub(r"\s+", "", s).lower()

    n = len(dizi.sutunlar)
    if len(sira) != n:
        return None, f"yeni sırada {len(sira)} hücre var, paftada {n} hücre bulundu"
    secilen = []
    for etiket in sira:
        e = norm(etiket)
        m = re.fullmatch(r"h(\d+)", e)
        if m and 1 <= int(m.group(1)) <= n:
            adaylar = [int(m.group(1)) - 1]
        else:
            adaylar = [i for i, s in enumerate(dizi.sutunlar) if any(norm(x) == e for x in s.etiketler)]
            if not adaylar:
                adaylar = [i for i, s in enumerate(dizi.sutunlar) if any(e in norm(x) for x in s.etiketler)]
        adaylar = [i for i in adaylar if i not in secilen]
        if len(adaylar) != 1:
            return None, f"'{etiket}' hücresi " + ("bulunamadı" if not adaylar else "birden çok sütunla eşleşti")
        secilen.append(adaylar[0])
    return secilen, ""


def sirala(c, dizi: HucreDizisi, yeni_sira: list[int]) -> dict:
    """Sütunları yeni sıraya göre taşır. yeni_sira: soldan sağa, eski sütun indisleri (0'dan).
    Döner: {"tasinan": varlık sayısı, "yerinde": yayılan varlık sayısı, "dx": {eski indis: kayma}}."""
    p = dizi.pafta
    mm = p.olcek
    tol = SINIR_TOL_MM * mm
    sut = dizi.sutunlar
    sinirlar = [s.sol for s in sut] + [sut[-1].sag]
    genislik = [s.sag - s.sol for s in sut]
    # Yeni sınırlar: aynı sol kenardan başlayıp yeni sıradaki genişlikler art arda
    yeni_sol = {}
    x = sinirlar[0]
    yeni_sinirlar = [x]
    for i in yeni_sira:
        yeni_sol[i] = x
        x += genislik[i]
        yeni_sinirlar.append(x)
    kayma = {i: yeni_sol[i] - sut[i].sol for i in range(len(sut))}
    sinir_kayma = [b - a for a, b in zip(sinirlar, yeni_sinirlar)]
    sabit = {id(e) for e in dizi.sira_satiri}
    onbellek = bbox.Cache()
    alt_olcu = dizi.alt - OLCU_ALT_MM * mm
    tasinacak: dict[int, list] = defaultdict(list)
    sinir_tasinacak: dict[int, list] = defaultdict(list)
    yerinde = 0
    from .yazdir import temsil_noktasi

    adaylar = []
    for e in c.msp:
        if id(e) in sabit or e is p.blok:
            continue
        n = temsil_noktasi(e)
        if n is not None and not p.icinde(*n):
            continue
        k = _kutu(e, onbellek)
        if k is None:
            continue
        x0, y0, x1, y1 = k
        if not (p.x0 <= x0 and x1 <= p.x1):
            continue
        alt_sinir = alt_olcu if e.dxftype() == "DIMENSION" else dizi.alt - tol
        if y0 < alt_sinir or y1 > dizi.ust + tol:
            continue
        adaylar.append((e, k))
    # Birden çok sütuna yayılan yatay çizgiler (bara vb.); hemen üstlerindeki yazılar (bara etiketi) onlarla kalır.
    yayilan = []
    for e, (x0, y0, x1, y1) in adaylar:
        if e.dxftype() in ("LINE", "LWPOLYLINE") and y1 - y0 <= tol and \
                any(x0 < b - tol and x1 > b + tol for b in sinirlar[1:-1]):
            yayilan.append((x0, x1, (y0 + y1) / 2))
    for e, (x0, y0, x1, y1) in adaylar:
        if e.dxftype() in ("TEXT", "MTEXT"):
            h = y1 - y0
            if any(a - tol <= x0 and x1 <= b + tol and 0 <= y0 - ly <= 1.5 * h for a, b, ly in yayilan):
                yerinde += 1
                continue
        if x1 - x0 <= tol:
            j = next((j for j, b in enumerate(sinirlar) if abs((x0 + x1) / 2 - b) <= tol), None)
            if j is not None:
                sinir_tasinacak[j].append(e)
                continue
        i = next((i for i, s in enumerate(sut) if x0 >= s.sol - tol and x1 <= s.sag + tol), None)
        if i is None:
            yerinde += 1
            continue
        tasinacak[i].append(e)
    # Sıra numarası satırı yerinde kalır ama her yazı, o konuma gelen hücrenin ortasına hizalanır.
    for e in dizi.sira_satiri:
        k = _kutu(e, onbellek)
        if k is None:
            continue
        cx = (k[0] + k[2]) / 2
        j = next((j for j, s in enumerate(sut) if s.sol < cx < s.sag), None)
        if j is not None:
            yeni_merkez = (yeni_sinirlar[j] + yeni_sinirlar[j + 1]) / 2
            eski_merkez = (sinirlar[j] + sinirlar[j + 1]) / 2
            if abs(yeni_merkez - eski_merkez) > 1e-9:
                e.translate(yeni_merkez - eski_merkez, 0, 0)
    n = 0
    varlik_kayma: dict[int, float] = {}
    for i, es in tasinacak.items():
        if abs(kayma[i]) > 1e-9:
            for e in es:
                e.translate(kayma[i], 0, 0)
                varlik_kayma[id(e)] = kayma[i]
                n += 1
    for j, es in sinir_tasinacak.items():
        if abs(sinir_kayma[j]) > 1e-9:
            for e in es:
                e.translate(sinir_kayma[j], 0, 0)
                varlik_kayma[id(e)] = sinir_kayma[j]
                n += 1
    return {"tasinan": n, "yerinde": yerinde, "dx": kayma, "varlik_kayma": varlik_kayma}


SN_KALIP = re.compile(r"^(.*?)(\d+)$")


def sn_listesi(dizi: HucreDizisi) -> list[tuple[str, int, int]] | None:
    """Başlık tablosundaki seri numarası satırı ('SN 123456-01', '-02', ...): sütun başına (önek, sayı, hane).
    Seri numarası konuma bağlıdır; sıra değişince grup sayfalarının antetindeki numaralar da değişmelidir.
    Konuma bağlı birden çok satır varsa (ör. 'H01' ve 'SN ...-01') 'SN' önekli olan seçilir. Bulunamazsa None."""
    onekler: dict[str, list] = {}
    onbellek = bbox.Cache()
    for e in dizi.sira_satiri:
        yazi = (e.dxf.text if e.dxftype() == "TEXT" else e.plain_text()).strip()
        m = SN_KALIP.match(re.sub(r"\s+", " ", yazi))
        k = _kutu(e, onbellek)
        if not m or k is None:
            continue
        cx = (k[0] + k[2]) / 2
        j = next((j for j, s in enumerate(dizi.sutunlar) if s.sol < cx < s.sag), None)
        if j is not None:
            onekler.setdefault(m.group(1), [None] * len(dizi.sutunlar))[j] = (m.group(1), int(m.group(2)), len(m.group(2)))
    tam = {o: v for o, v in onekler.items() if all(x is not None for x in v)}
    if not tam:
        return None
    secilen = next((o for o in tam if o.strip().upper().startswith("SN")), next(iter(tam)))
    return tam[secilen]
