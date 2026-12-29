"""Revizyon kontrolü: müşteri notlu PDF (eski revizyon) ile yeni revizyon PDF'ini karşılaştırır.

Her notun çevresinde değişiklik olup olmadığına bakılır; değişiklik görülmeyen notlar ya
yazılı cevapla kapatılmalı ya da gözden kaçmıştır. Ayrıca yeni eklenen sayfalar ve hiçbir
notla açıklanmayan değişiklikler listelenir (revizyon listesi eksiksiz mi?).

Yöntem: yazılar PDF'lerde çoğunlukla eğri olarak basıldığı için metin karşılaştırması
yapılamaz; sayfalar görüntüye çevrilir. Sayfalar içerik benzerliğiyle, sıraları korunarak
eşlenir (araya sayfa eklenmiş ya da bir sayfa ikiye bölünmüş olabilir). Eşlenen sayfalar
hizalanıp piksel farkı alınır. İki PDF farklı programlarla basıldığında yazı kenarlarında
oluşan küçük farklar, ±1 piksel tolerans ve küçük parçaları atan bölge filtresiyle elenir.
Hemen her sayfada aynı yerde olan değişiklikler (antetteki revizyon satırı, sayfa sayısı)
"antet değişikliği" sayılır ve notların değerlendirilmesine katılmaz.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
import pymupdf
from PIL import Image, ImageDraw, ImageFilter

from .pdf_yorumlar import Yorum, yazi_tipi, yorumlari_cikar

IMZA_DPI, IMZA_TOLERANS, ESLEME_ESIK = 30, 5, 0.2
FARK_DPI = 150
MUREKKEP = 200  # bu gri değerin altı çizgi sayılır
TOLERANS = 3  # MaxFilter boyutu: ±1 piksel
HUCRE, HUCRE_MIN, BOLGE_MIN = 6, 4, 3  # bölge filtresi: hücre boyu (px), sıcak hücre için piksel, bölge için hücre
ORTAK_ORAN = 0.6  # eşlenen sayfaların bu kadarında değişen hücre "antet değişikliği" sayılır
PENCERE = (100, 70)  # notun çevresinde bakılan alan, yarım genişlik/yükseklik (pt)
DEGISIKLIK_ESIK = 25  # penceredeki değişen piksel (FARK_DPI'da); tek karakterlik etiket değişikliği ~40 px
KESIT = (200, 130)  # rapordaki önce/sonra görüntüsü, yarım genişlik/yükseklik (pt)
GENEL_DPI, AI_DPI = 75, 110

DEGISIKLIK_VAR = "Değişiklik var"
DEGISIKLIK_YOK = "Değişiklik yok"
SAYFA_YOK = "Sayfa bulunamadı"


@dataclass
class YorumKontrolu:
    yorum: Yorum
    yeni_sayfa: int | None  # 1 tabanlı
    piksel: int
    durum: str
    once: str = ""
    sonra: str = ""
    fark: str = ""
    ai: dict | None = None


@dataclass
class SayfaKontrolu:
    eski: int | None  # 1 tabanlı; None: yeni eklenen sayfa
    yeni: int | None  # None: eski sayfa yeni PDF'te bulunamadı
    bolge: int = 0  # antet dışı değişiklik bölgesi sayısı
    yorumsuz: int = 0  # hiçbir notun çevresine düşmeyen bölge
    notlar: list[int] = field(default_factory=list)
    gorsel: str = ""
    ai_gorsel: str = ""
    maddeler: list[dict] | None = None  # AI revizyon listesi taslağı


@dataclass
class KontrolSonucu:
    yorumlar: list[YorumKontrolu]
    sayfalar: list[SayfaKontrolu]
    eski_sayfa: int
    yeni_sayfa: int

    @property
    def yeni_eklenen(self) -> list[int]:
        return [s.yeni for s in self.sayfalar if s.eski is None]


# ---- görüntü yardımcıları ---------------------------------------------------
def _gri(page, dpi: int, boyut: tuple[int, int] | None = None) -> np.ndarray:
    """Gri görüntü. boyut (genişlik, yükseklik) verilirse sayfa o piksel boyutuna ölçeklenir."""
    if boyut:
        m = pymupdf.Matrix(boyut[0] / page.rect.width, boyut[1] / page.rect.height)
    else:
        m = pymupdf.Matrix(dpi / 72, dpi / 72)
    pix = page.get_pixmap(matrix=m, annots=False, colorspace=pymupdf.csGRAY)
    g = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]
    if boyut:
        g = _boyutla(g, boyut[1], boyut[0])
    return g


def _boyutla(g: np.ndarray, h: int, w: int) -> np.ndarray:
    out = np.full((h, w), 255, np.uint8)
    hh, ww = min(h, g.shape[0]), min(w, g.shape[1])
    out[:hh, :ww] = g[:hh, :ww]
    return out


def _genislet(m: np.ndarray, n: int) -> np.ndarray:
    return np.asarray(Image.fromarray(m.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(n))) > 0


def _kaydir(m: np.ndarray, dy: int, dx: int) -> np.ndarray:
    return np.roll(np.roll(m, dy, 0), dx, 1)


# ---- sayfa eşleme -----------------------------------------------------------
def _imza(page) -> np.ndarray:
    g = _gri(page, IMZA_DPI)
    h, w = g.shape
    # Antet ve çerçeve her sayfada aynı; benzerliği çizim alanı belirlesin.
    alan = g[int(h * 0.03):int(h * 0.82), int(w * 0.04):int(w * 0.96)] < MUREKKEP
    return _genislet(alan, IMZA_TOLERANS)


def _benzerlik(a: np.ndarray, b: np.ndarray) -> float:
    h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
    a, b = a[:h, :w], b[:h, :w]
    t = a.sum() + b.sum()
    return 2 * (a & b).sum() / t if t else 1.0


def sayfalari_esle(eski, yeni) -> dict[int, int]:
    """Eski sayfa -> yeni sayfa (0 tabanlı). Sıra korunur; eşi olmayan sayfa eşlenmez."""
    ia = [_imza(p) for p in eski]
    ib = [_imza(p) for p in yeni]
    n, m = len(ia), len(ib)
    s = np.array([[_benzerlik(a, b) for b in ib] for a in ia]) if n and m else np.zeros((n, m))
    dp = np.zeros((n + 1, m + 1))
    geri = np.zeros((n + 1, m + 1), np.int8)
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            dp[i, j], geri[i, j] = max((dp[i - 1, j - 1] + s[i - 1, j - 1] - ESLEME_ESIK, 0),
                                       (dp[i - 1, j], 1), (dp[i, j - 1], 2))
    es = {}
    i, j = n, m
    while i > 0 and j > 0:
        if geri[i, j] == 0:
            es[i - 1] = j - 1
            i, j = i - 1, j - 1
        elif geri[i, j] == 1:
            i -= 1
        else:
            j -= 1
    return es


# ---- sayfa farkı ------------------------------------------------------------
def _hizala(a: np.ndarray, b: np.ndarray) -> tuple[int, int]:
    """b'nin a'ya göre kaydırması (dy, dx): önce 1/3 ölçekte kaba, sonra tam ölçekte ince arama."""
    h, w = a.shape[0] // 3 * 3, a.shape[1] // 3 * 3
    a3 = a[:h, :w].reshape(h // 3, 3, w // 3, 3).any(axis=(1, 3))
    b3 = b[:h, :w].reshape(h // 3, 3, w // 3, 3).any(axis=(1, 3))
    _, dy, dx = max(((a3 & _kaydir(b3, dy, dx)).sum(), dy, dx) for dy in range(-5, 6) for dx in range(-5, 6))
    _, dy, dx = max(((a & _kaydir(b, y, x)).sum(), y, x)
                    for y in range(3 * dy - 2, 3 * dy + 3) for x in range(3 * dx - 2, 3 * dx + 3))
    return dy, dx


def _bolgeler(d: np.ndarray) -> np.ndarray:
    """Değişen pikselleri hücrelere toplar; küçük, dağınık parçaları atar. Döner: tutulan hücreler."""
    gh, gw = math.ceil(d.shape[0] / HUCRE), math.ceil(d.shape[1] / HUCRE)
    p = np.zeros((gh * HUCRE, gw * HUCRE), bool)
    p[:d.shape[0], :d.shape[1]] = d
    sicak = p.reshape(gh, HUCRE, gw, HUCRE).sum(axis=(1, 3)) >= HUCRE_MIN
    komsu = _genislet(sicak, 3)  # bir hücre aralıklı parçalar aynı bölge sayılır
    tut = np.zeros_like(sicak)
    gorulen = np.zeros_like(sicak)
    for y0, x0 in zip(*np.nonzero(sicak)):
        if gorulen[y0, x0]:
            continue
        parca, kuyruk = [], deque([(y0, x0)])
        gorulen[y0, x0] = True
        while kuyruk:
            y, x = kuyruk.popleft()
            parca.append((y, x))
            for yy in (y - 1, y, y + 1):
                for xx in (x - 1, x, x + 1):
                    if 0 <= yy < gh and 0 <= xx < gw and komsu[yy, xx] and not gorulen[yy, xx]:
                        gorulen[yy, xx] = True
                        kuyruk.append((yy, xx))
        sicaklar = [(y, x) for y, x in parca if sicak[y, x]]
        if len(sicaklar) >= BOLGE_MIN:
            ys, xs = zip(*sicaklar)
            tut[list(ys), list(xs)] = True
    return tut


def _hucreden_piksel(h: np.ndarray, shape) -> np.ndarray:
    return np.kron(h, np.ones((HUCRE, HUCRE), bool))[:shape[0], :shape[1]].astype(bool)


def _kutular(hucreler: np.ndarray, olcek: float, birlestir_pt: float = 8) -> list[list[float]]:
    """Hücre kümelerinin sınır kutuları (pt); birbirine yakın kutular birleştirilir."""
    if not hucreler.any():
        return []
    etiket = np.zeros(hucreler.shape, int)
    kutular = []
    for y0, x0 in zip(*np.nonzero(hucreler)):
        if etiket[y0, x0]:
            continue
        etiket[y0, x0] = len(kutular) + 1
        kuyruk, kutu = deque([(y0, x0)]), [x0, y0, x0, y0]
        while kuyruk:
            y, x = kuyruk.popleft()
            kutu = [min(kutu[0], x), min(kutu[1], y), max(kutu[2], x), max(kutu[3], y)]
            for yy in (y - 1, y, y + 1):
                for xx in (x - 1, x, x + 1):
                    if (0 <= yy < hucreler.shape[0] and 0 <= xx < hucreler.shape[1]
                            and hucreler[yy, xx] and not etiket[yy, xx]):
                        etiket[yy, xx] = etiket[y0, x0]
                        kuyruk.append((yy, xx))
        kutular.append([v * HUCRE / olcek for v in (kutu[0], kutu[1], kutu[2] + 1, kutu[3] + 1)])
    degisti = True
    while degisti:
        degisti = False
        for i in range(len(kutular)):
            for j in range(i + 1, len(kutular)):
                a, b = kutular[i], kutular[j]
                if (a[0] - birlestir_pt <= b[2] and b[0] - birlestir_pt <= a[2]
                        and a[1] - birlestir_pt <= b[3] and b[1] - birlestir_pt <= a[3]):
                    kutular[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    del kutular[j]
                    degisti = True
                    break
            if degisti:
                break
    return kutular


@dataclass
class _Fark:
    eski: int
    yeni: int
    kayma: tuple[int, int]
    shape: tuple[int, int]
    silinen: np.ndarray  # paketli bit dizisi (np.packbits)
    eklenen: np.ndarray
    hucreler: np.ndarray  # tutulan hücreler

    def maske(self, hangi: str) -> np.ndarray:
        n = self.shape[0] * self.shape[1]
        return np.unpackbits(getattr(self, hangi))[:n].reshape(self.shape).astype(bool)


def _sayfa_farki(eski_sayfa, yeni_sayfa, i: int, j: int) -> _Fark:
    a_g = _gri(eski_sayfa, FARK_DPI)
    b_g = _gri(yeni_sayfa, FARK_DPI, boyut=(a_g.shape[1], a_g.shape[0]))
    a, b = a_g < MUREKKEP, b_g < MUREKKEP
    dy, dx = _hizala(a, b)
    b = _kaydir(b, dy, dx)
    silinen = a & ~_genislet(b, TOLERANS)
    eklenen = b & ~_genislet(a, TOLERANS)
    hucreler = _bolgeler(silinen | eklenen)
    tut = _hucreden_piksel(hucreler, a.shape)
    return _Fark(i, j, (dy, dx), a.shape, np.packbits(silinen & tut), np.packbits(eklenen & tut), hucreler)


# ---- görseller --------------------------------------------------------------
def _bindirme(a_g: np.ndarray, b_g: np.ndarray, silinen: np.ndarray, eklenen: np.ndarray) -> Image.Image:
    """Değişmeyen çizgiler gri, silinenler kırmızı, eklenenler yeşil."""
    taban = np.minimum(a_g, b_g).astype(np.float32)
    taban = 255 - (255 - taban) * 0.55  # değişmeyenleri soluklaştır
    rgb = np.stack([taban] * 3, -1).astype(np.uint8)
    rgb[silinen] = (215, 25, 25)
    rgb[eklenen] = (20, 150, 40)
    return Image.fromarray(rgb)


def _kirp(img: Image.Image, merkez_pt: tuple[float, float], olcek: float) -> tuple[Image.Image, tuple[int, int]]:
    cx, cy = merkez_pt[0] * olcek, merkez_pt[1] * olcek
    gw, gh = KESIT[0] * olcek, KESIT[1] * olcek
    x0 = int(min(max(0, cx - gw), max(0, img.width - 2 * gw)))
    y0 = int(min(max(0, cy - gh), max(0, img.height - 2 * gh)))
    return img.crop((x0, y0, int(x0 + 2 * gw), int(y0 + 2 * gh))), (x0, y0)


def _not_isareti(img: Image.Image, yorum: Yorum, olcek: float, ofset=(0, 0), renk=(30, 90, 220), yazi=None):
    x0, y0, x1, y1 = (v * olcek for v in yorum.konum)
    x0, x1 = x0 - ofset[0], x1 - ofset[0]
    y0, y1 = y0 - ofset[1], y1 - ofset[1]
    d = ImageDraw.Draw(img)
    d.rectangle([x0 - 4, y0 - 4, x1 + 4, y1 + 4], outline=renk, width=3)
    d.text((x1 + 7, y0 - 4), f"#{yorum.no}", fill=renk, font=yazi)


# ---- ana akış ---------------------------------------------------------------
def kontrol_et(eski_pdf: Path, yeni_pdf: Path, klasor: Path, ai_gorsel: bool = False,
               log: Callable[[str], None] = print) -> KontrolSonucu:
    gorsel_klasoru = klasor / "gorseller"
    gorsel_klasoru.mkdir(parents=True, exist_ok=True)
    eski, yeni = pymupdf.open(eski_pdf), pymupdf.open(yeni_pdf)
    yorumlar = yorumlari_cikar(eski_pdf)
    log(f"Eski PDF: {len(eski)} sayfa, {len(yorumlar)} not. Yeni PDF: {len(yeni)} sayfa.")

    log("Sayfalar eşleniyor...")
    es = sayfalari_esle(eski, yeni)
    ters = {j: i for i, j in es.items()}
    log(f"  {len(es)} sayfa eşlendi, yeni PDF'te {len(yeni) - len(es)} yeni sayfa, "
        f"eski PDF'te {len(eski) - len(es)} eşi bulunmayan sayfa.")

    log("Eşlenen sayfalar karşılaştırılıyor...")
    farklar: dict[int, _Fark] = {}
    for n, (i, j) in enumerate(sorted(es.items()), start=1):
        farklar[i] = _sayfa_farki(eski[i], yeni[j], i, j)
        if n % 5 == 0 or n == len(es):
            log(f"  {n}/{len(es)} sayfa")

    # Sayfaların çoğunda aynı yerde değişen hücreler: antet (revizyon satırı, sayfa sayısı...)
    ortak = None
    if len(farklar) >= 3:
        boyut = max((f.hucreler.shape for f in farklar.values()), key=lambda s: s[0] * s[1])
        sayac = np.zeros(boyut, int)
        for f in farklar.values():
            sayac[:f.hucreler.shape[0], :f.hucreler.shape[1]] += f.hucreler
        ortak = _genislet(sayac >= max(3, math.ceil(ORTAK_ORAN * len(farklar))), 3)

    olcek = FARK_DPI / 72
    yazi = yazi_tipi(22)
    sonuclar: list[YorumKontrolu] = []
    sayfalar: list[SayfaKontrolu] = []

    for j in range(len(yeni)):
        if j not in ters:
            s = SayfaKontrolu(eski=None, yeni=j + 1)
            s.gorsel = _yeni_sayfa_gorseli(yeni[j], gorsel_klasoru / f"sayfa_y{j + 1:02d}.png", GENEL_DPI)
            if ai_gorsel:
                s.ai_gorsel = _yeni_sayfa_gorseli(yeni[j], gorsel_klasoru / f"sayfa_y{j + 1:02d}_ai.png", AI_DPI)
            sayfalar.append(s)
            continue
        i = ters[j]
        f = farklar[i]
        hucre = f.hucreler.copy()
        if ortak is not None:
            hucre &= ~ortak[:hucre.shape[0], :hucre.shape[1]]
        gecerli = _hucreden_piksel(hucre, f.shape)
        silinen, eklenen = f.maske("silinen") & gecerli, f.maske("eklenen") & gecerli
        degisen = silinen | eklenen
        a_g = _gri(eski[i], FARK_DPI)
        b_g = _kaydir(_gri(yeni[j], FARK_DPI, boyut=(f.shape[1], f.shape[0])), *f.kayma)
        bindirme = _bindirme(a_g, b_g, silinen, eklenen)

        sayfa_notlari = [y for y in yorumlar if y.sayfa == i + 1]
        for y in sayfa_notlari:
            cx, cy = (y.konum[0] + y.konum[2]) / 2, (y.konum[1] + y.konum[3]) / 2
            pk = degisen[max(0, int((cy - PENCERE[1]) * olcek)):int((cy + PENCERE[1]) * olcek),
                         max(0, int((cx - PENCERE[0]) * olcek)):int((cx + PENCERE[0]) * olcek)]
            piksel = int(pk.sum())
            k = YorumKontrolu(y, j + 1, piksel, DEGISIKLIK_VAR if piksel >= DEGISIKLIK_ESIK else DEGISIKLIK_YOK)
            onek = gorsel_klasoru / f"yorum_{y.no:02d}"
            once, ofset = _kirp(Image.fromarray(a_g).convert("RGB"), (cx, cy), olcek)
            _not_isareti(once, y, olcek, ofset, renk=(220, 0, 0), yazi=yazi)
            sonra, _ = _kirp(Image.fromarray(b_g).convert("RGB"), (cx, cy), olcek)
            fark, _ = _kirp(bindirme.copy(), (cx, cy), olcek)
            _not_isareti(fark, y, olcek, ofset, yazi=yazi)
            for ad, img in (("once", once), ("sonra", sonra), ("fark", fark)):
                yol = onek.with_name(f"{onek.name}_{ad}.png")
                img.save(yol)
                setattr(k, ad, str(yol))
            sonuclar.append(k)

        kutular = _kutular(hucre, olcek)
        s = SayfaKontrolu(eski=i + 1, yeni=j + 1, bolge=len(kutular), notlar=[y.no for y in sayfa_notlari])
        s.yorumsuz = sum(1 for kt in kutular if not any(_pencereye_degiyor(kt, y, 1.5) for y in sayfa_notlari))
        genel = bindirme.resize((int(bindirme.width * GENEL_DPI / FARK_DPI), int(bindirme.height * GENEL_DPI / FARK_DPI)),
                                Image.LANCZOS)
        g_olcek = GENEL_DPI / 72
        d = ImageDraw.Draw(genel)
        for kt in kutular:
            d.rectangle([v * g_olcek for v in (kt[0] - 3, kt[1] - 3, kt[2] + 3, kt[3] + 3)], outline=(240, 140, 0), width=2)
        for y in sayfa_notlari:
            _not_isareti(genel, y, g_olcek, yazi=yazi_tipi(14))
        s.gorsel = str(gorsel_klasoru / f"sayfa_y{j + 1:02d}.png")
        genel.save(s.gorsel)
        if ai_gorsel and kutular:
            ai_img = bindirme.resize((int(bindirme.width * AI_DPI / FARK_DPI), int(bindirme.height * AI_DPI / FARK_DPI)),
                                     Image.LANCZOS)
            s.ai_gorsel = str(gorsel_klasoru / f"sayfa_y{j + 1:02d}_ai.png")
            ai_img.save(s.ai_gorsel)
        sayfalar.append(s)

    for i in range(len(eski)):
        if i not in es:
            sayfalar.append(SayfaKontrolu(eski=i + 1, yeni=None, notlar=[y.no for y in yorumlar if y.sayfa == i + 1]))
            for y in yorumlar:
                if y.sayfa == i + 1:
                    sonuclar.append(YorumKontrolu(y, None, 0, SAYFA_YOK))
    sonuclar.sort(key=lambda k: k.yorum.no)
    return KontrolSonucu(sonuclar, sayfalar, len(eski), len(yeni))


def _pencereye_degiyor(kutu: list[float], y: Yorum, kat: float) -> bool:
    cx, cy = (y.konum[0] + y.konum[2]) / 2, (y.konum[1] + y.konum[3]) / 2
    wx, wy = PENCERE[0] * kat, PENCERE[1] * kat
    return kutu[0] <= cx + wx and kutu[2] >= cx - wx and kutu[1] <= cy + wy and kutu[3] >= cy - wy


def _yeni_sayfa_gorseli(page, yol: Path, dpi: int) -> str:
    page.get_pixmap(dpi=dpi, annots=False).save(yol)
    return str(yol)
