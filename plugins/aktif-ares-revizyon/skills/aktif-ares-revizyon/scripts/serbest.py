"""Serbest çizim: ChatGPT'nin yazdığı Python betiğini paftaya bağlı bir 'kalem'le çalıştırır.

Plan işlemi:  {"islem": "betik", "sayfa": N, "dosya": "betikler/not5.py" | "kod": "...", "aciklama_tr": "..."}
Betikte hazır adlar:
  P              işlemin sayfasının kalemi (sayfa verilmediyse None)
  sayfa(n)       n numaralı sayfanın kalemi
  yeni_pafta(baslik, sablon=None)  antetiyle yeni pafta açar (sablon: antedi kopyalanacak sayfa no), kalemini döner
  math, cizim (Cizim), msp (model alanı), ezdxf
Kalem koordinatları kâğıt üzerinde mm: sol üst köşe (0, 0), x sağa, y AŞAĞI. Açılar derece, saat yönünün tersine.

Uygulama motoruna bağlantı: betikle eklenen/silinen/taşınan her şey bulunur, değişen bölgenin yanına revizyon üçgeni konur
ve değişiklik rapora girer (yeni paftalar 'yeni pafta' olarak). Aynı plan her uygulamada aynı sonucu verir.
"""
from __future__ import annotations

import math
import os
import traceback
from pathlib import Path

from ezdxf import bbox
from ezdxf.enums import TextEntityAlignment

from motor import ares_cizim, yazdir
from motor.ares import ANTET_UST_Y, BASLIK_YERI, Degisiklik, Pafta
from motor.pano.duzeltme import renk_coz

HIZA = {("sol", "alt"): TextEntityAlignment.BOTTOM_LEFT, ("orta", "alt"): TextEntityAlignment.BOTTOM_CENTER,
        ("sag", "alt"): TextEntityAlignment.BOTTOM_RIGHT, ("sol", "orta"): TextEntityAlignment.MIDDLE_LEFT,
        ("orta", "orta"): TextEntityAlignment.MIDDLE_CENTER, ("sag", "orta"): TextEntityAlignment.MIDDLE_RIGHT,
        ("sol", "ust"): TextEntityAlignment.TOP_LEFT, ("orta", "ust"): TextEntityAlignment.TOP_CENTER,
        ("sag", "ust"): TextEntityAlignment.TOP_RIGHT}


class BetikHatasi(ValueError):
    pass


# ---- çizim yüzeyi -----------------------------------------------------------------------------------------
class Yuzey:
    """Ortak çizim yöntemleri. Alt sınıf: _w(x, y) kâğıt mm -> çizim birimi, self.birim (mm başına çizim birimi),
    self.yer (model alanı ya da blok tanımı), self.doc."""

    birim = 1.0
    varsayilan_stil = "Standard"

    def _w(self, x: float, y: float) -> tuple[float, float]:
        raise NotImplementedError

    def _nit(self, renk=None, katman=None, tip=None) -> dict:
        nit = {"layer": katman or "0"}
        if katman and katman not in self.doc.layers:
            self.doc.layers.add(katman)
        r = renk_coz(renk) if renk not in (None, "") else None
        if r:
            nit["color"] = r
        elif isinstance(self, BlokKalemi):
            nit["color"] = 0  # BYBLOCK: blok eklendiği yerin rengini alır
        if tip:
            if tip not in self.doc.linetypes:
                raise BetikHatasi(f"Çizgi tipi yok: {tip}. Var olanlar: {', '.join(lt.dxf.name for lt in self.doc.linetypes)}")
            nit["linetype"] = tip
        return nit

    def _ekle(self, e):
        return e

    # çizgiler ve şekiller
    def cizgi(self, x1, y1, x2, y2, renk=None, katman=None, kalinlik=0.0, tip=None):
        """Çizgi. kalinlik > 0 ise o kalınlıkta (mm) dolu polilin (ör. bara)."""
        if kalinlik:
            return self.polilin([(x1, y1), (x2, y2)], renk=renk, katman=katman, kalinlik=kalinlik, tip=tip)
        return self._ekle(self.yer.add_line(self._w(x1, y1), self._w(x2, y2), dxfattribs=self._nit(renk, katman, tip)))

    def polilin(self, noktalar, kapali=False, renk=None, katman=None, kalinlik=0.0, tip=None):
        nit = self._nit(renk, katman, tip)
        if kalinlik:
            nit["const_width"] = kalinlik * self.birim
        pts = [self._w(x, y) for x, y in noktalar]
        return self._ekle(self.yer.add_lwpolyline(pts, close=kapali, dxfattribs=nit))

    def dikdortgen(self, x, y, genislik, yukseklik, renk=None, katman=None, kalinlik=0.0, tip=None):
        """Sol üst köşe (x, y), genişlik sağa, yükseklik aşağı (mm)."""
        return self.polilin([(x, y), (x + genislik, y), (x + genislik, y + yukseklik), (x, y + yukseklik)], kapali=True,
                            renk=renk, katman=katman, kalinlik=kalinlik, tip=tip)

    def daire(self, x, y, cap, renk=None, katman=None, tip=None):
        return self._ekle(self.yer.add_circle(self._w(x, y), cap / 2 * self.birim, dxfattribs=self._nit(renk, katman, tip)))

    def yay(self, x, y, yaricap, bas_aci, bit_aci, renk=None, katman=None, tip=None):
        """Merkez (x, y); açılar derece, saat yönünün tersine, 0 = sağ."""
        return self._ekle(self.yer.add_arc(self._w(x, y), yaricap * self.birim, bas_aci, bit_aci,
                                           dxfattribs=self._nit(renk, katman, tip)))

    def ok(self, x1, y1, x2, y2, renk=None, katman=None, uc=2.5):
        """(x1, y1)'den (x2, y2)'ye ok; uç (x2, y2)'de."""
        cizgi = self.cizgi(x1, y1, x2, y2, renk=renk, katman=katman)
        aci = math.atan2(-(y2 - y1), x2 - x1)
        tx, ty = x2 - uc * math.cos(aci), y2 + uc * math.sin(aci)
        yari = uc * 0.32
        sol = (tx - yari * math.sin(aci), ty - yari * math.cos(aci))
        sag = (tx + yari * math.sin(aci), ty + yari * math.cos(aci))
        dolgu = self._ekle(self.yer.add_solid([self._w(x2, y2), self._w(*sol), self._w(*sag)], dxfattribs=self._nit(renk, katman)))
        return [cizgi, dolgu]

    def tarama(self, noktalar, renk=None, katman=None):
        """Kapalı çokgeni düz dolgu ile tarar."""
        h = self.yer.add_hatch(dxfattribs=self._nit(renk, katman))
        h.set_solid_fill(color=renk_coz(renk) or 7)
        h.paths.add_polyline_path([self._w(x, y) for x, y in noktalar], is_closed=True)
        return self._ekle(h)

    # yazı
    def yazi(self, x, y, metin, yukseklik=2.5, hiza="sol", dikey="alt", aci=0.0, stil=None, renk=None, katman=None,
             satir_araligi=1.6):
        """Yazı. hiza: sol | orta | sag; dikey: alt | orta | ust (x, y bu hizalama noktasıdır). Çok satırlıysa (\\n)
        satırlar alt alta yazılır."""
        hz = HIZA.get((hiza, dikey))
        if hz is None:
            raise BetikHatasi("hiza 'sol'|'orta'|'sag', dikey 'alt'|'orta'|'ust' olmalı.")
        stil = stil or self.varsayilan_stil
        if stil not in self.doc.styles:
            stil = "Standard"
        sonuc = []
        for k, satir in enumerate(str(metin).split("\n")):
            yy = y + k * yukseklik * satir_araligi
            nit = self._nit(renk, katman)
            nit.update({"style": stil, "rotation": aci})
            t = self.yer.add_text(satir, height=yukseklik * self.birim, dxfattribs=nit)
            t.set_placement(self._w(x, yy), align=hz)
            sonuc.append(self._ekle(t))
        return sonuc if len(sonuc) > 1 else sonuc[0]

    def yazi_genisligi(self, metin, yukseklik=2.5, stil=None) -> float:
        """Yazının yaklaşık genişliği (mm)."""
        try:
            from ezdxf.fonts import fonts

            s = self.doc.styles.get(stil or self.varsayilan_stil)
            f = fonts.make_font((s.dxf.get("font", "") if s else "") or "arial.ttf", yukseklik)
            return f.text_width(str(metin))
        except Exception:
            return 0.6 * yukseklik * len(str(metin))

    # semboller
    def sembol(self, tur, x, y, aci=0.0, olcek=1.0, etiket=None, renk=None, katman=None, etiket_yuksekligi=2.0):
        """Hazır IEC tek hat sembolü. (x, y) üst bağlantı noktası; sembol aşağı doğru uzanır (aci=0). aci: derece, saat
        yönünün tersine (90: sembol sağa doğru, -90: sola doğru uzanır). etiket: sembolün sağına (yatayda üstüne) yazı.
        Döner: {'ust': (x, y), 'alt': (x, y), 'boy': mm, 'blok': varlık}."""
        tanim = SEMBOLLER.get(tur)
        if tanim is None:
            raise BetikHatasi(f"Sembol yok: {tur}. Var olanlar: {', '.join(sorted(SEMBOLLER))}")
        ad = f"AKTIF_IEC_{tur.upper()}"
        if ad not in self.doc.blocks:
            blk = self.doc.blocks.new(ad)
            tanim["ciz"](BlokKalemi(self.doc, blk))
        nit = self._nit(renk, katman)
        nit.update({"xscale": olcek * self.birim, "yscale": olcek * self.birim, "rotation": aci})
        ins = self._ekle(self.yer.add_blockref(ad, self._w(x, y), dxfattribs=nit))
        boy = tanim["boy"] * olcek
        r = math.radians(aci)
        alt = (x + boy * math.sin(r), y + boy * math.cos(r))
        if etiket:
            ox, oy = x + boy / 2 * math.sin(r), y + boy / 2 * math.cos(r)  # sembolün ortası
            self.yazi(ox + 5 * olcek * math.cos(r), oy - 5 * olcek * math.sin(r), etiket, yukseklik=etiket_yuksekligi,
                      dikey="orta", renk=renk, katman=katman)
        return {"ust": (x, y), "alt": alt, "boy": boy, "blok": ins}

    def blok_tanimla(self, ad, ciz):
        """Yeni blok (sembol) tanımlar: ciz(k) fonksiyonu k kalemiyle, ekleme noktası (0, 0) olan mm koordinatında çizer
        (x sağa, y aşağı). Sonra blok(ad, x, y) ile eklenir. Ad zaten varsa yeniden tanımlanmaz."""
        if ad not in self.doc.blocks:
            ciz(BlokKalemi(self.doc, self.doc.blocks.new(ad)))
        return ad


class BlokKalemi(Yuzey):
    def __init__(self, doc, blok):
        self.doc, self.yer, self.birim = doc, blok, 1.0

    def _w(self, x, y):
        return (float(x), -float(y))


class Kalem(Yuzey):
    """Bir paftaya bağlı kalem."""

    def __init__(self, c, p: Pafta, i: int, sayfa_no: int, env=None):
        self.c, self.p, self.i, self.sayfa_no, self.env = c, p, i, sayfa_no, env
        self.doc, self.yer, self.birim = c.doc, c.msp, p.olcek
        self.W = (p.x1 - p.x0) / p.olcek
        self.H = (p.y1 - p.y0) / p.olcek
        self.antet_ust = (p.y1 - (p.iy + ANTET_UST_Y * p.olcek)) / p.olcek  # antet şeridinin üst kenarı (y, mm)
        self.eklenen: list = []
        self.kutular: list[tuple] = []  # silinen/taşınan öğelerin eski yerleri (çizim birimi)
        self.isaretler: list[tuple] = []  # betiğin açıkça istediği revizyon üçgeni bölgeleri
        self.yeni = False
        sayac: dict[str, int] = {}
        for m in c.metinler:
            if p.icinde(m.x, m.y) and m.e.dxftype() == "TEXT":
                s = m.e.dxf.get("style", "Standard")
                sayac[s] = sayac.get(s, 0) + 1
        self.varsayilan_stil = max(sayac, key=sayac.get) if sayac else ("Tahoma" if "Tahoma" in c.doc.styles else "Standard")

    def _w(self, x, y):
        return (self.p.x0 + float(x) * self.birim, self.p.y1 - float(y) * self.birim)

    def kagit(self, wx, wy) -> tuple[float, float]:
        """Çizim koordinatı -> kâğıt mm."""
        return (wx - self.p.x0) / self.birim, (self.p.y1 - wy) / self.birim

    def yuzde(self, x, y) -> tuple[float, float]:
        """Yazı listesindeki / ızgaradaki yüzde -> kâğıt mm."""
        return x / 100 * self.W, y / 100 * self.H

    def _ekle(self, e):
        self.eklenen.append(e)
        return e

    # seçim
    def _kutu_ici(self, x0, y0, x1, y1) -> list:
        ax0, ay1 = self._w(x0, y0)
        ax1, ay0 = self._w(x1, y1)
        sec = []
        for e in self.c.msp:
            if e is self.p.blok or (e.dxftype() == "INSERT" and ares_cizim.antet_adi(e)):
                continue
            n = yazdir.temsil_noktasi(e)
            if n is None or not (ax0 <= n[0] <= ax1 and ay0 <= n[1] <= ay1):
                continue
            try:
                b = bbox.extents([e], fast=True)
            except Exception:
                continue
            if b.has_data and ax0 <= b.extmin.x and b.extmax.x <= ax1 and ay0 <= b.extmin.y and b.extmax.y <= ay1:
                sec.append(e)
        return sec

    def secim(self, x0, y0, x1, y1) -> list:
        """(x0, y0) sol üst - (x1, y1) sağ alt dikdörtgenin TAMAMEN içindeki öğeler (antet/çerçeve hariç)."""
        return self._kutu_ici(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))

    def sil(self, varliklar) -> int:
        varliklar = [varliklar] if not isinstance(varliklar, (list, tuple)) else list(varliklar)
        k = ares_cizim._kutu(varliklar)
        if k:
            self.kutular.append(k)
        for e in varliklar:
            if e.is_alive:
                self.c.msp.delete_entity(e)
        return len(varliklar)

    def sil_alan(self, x0, y0, x1, y1) -> int:
        """Dikdörtgenin tamamen içindeki her şeyi siler; silinen öğe sayısını döner."""
        return self.sil(self.secim(x0, y0, x1, y1))

    def tasi(self, varliklar, dx, dy, kopya=False) -> list:
        """Öğeleri dx sağa, dy aşağı (mm) taşır ya da kopyalar."""
        varliklar = [varliklar] if not isinstance(varliklar, (list, tuple)) else list(varliklar)
        k = ares_cizim._kutu(varliklar)
        if k and not kopya:
            self.kutular.append(k)
        sonuc = []
        for e in varliklar:
            h = e.copy() if kopya else e
            if kopya:
                self.c.msp.add_entity(h)
            h.translate(dx * self.birim, -dy * self.birim, 0)
            sonuc.append(h)
            self.eklenen.append(h)
        return sonuc

    def tasi_alan(self, x0, y0, x1, y1, dx, dy, kopya=False) -> list:
        return self.tasi(self.secim(x0, y0, x1, y1), dx, dy, kopya=kopya)

    def yazilar(self, x0=0.0, y0=0.0, x1=None, y1=None) -> list[dict]:
        """Paftadaki (ya da dikdörtgendeki) yazılar: {'id', 'yazi', 'x', 'y', 'h', 'varlik'} (mm)."""
        x1 = self.W if x1 is None else x1
        y1 = self.H if y1 is None else y1
        sonuc = []
        for m in self.c.metinler:
            if not m.e.is_alive or not self.p.icinde(m.x, m.y):
                continue
            x, y = self.kagit(m.x, m.y)
            if x0 <= x <= x1 and y0 <= y <= y1:
                sonuc.append({"id": self.env.kimlik(m.e) if self.env else None, "yazi": m.yazi, "x": round(x, 2),
                              "y": round(y, 2), "h": round(m.h / self.birim, 2), "varlik": m.e})
        return sorted(sonuc, key=lambda d: (d["y"], d["x"]))

    def yazi_bul(self, kimlik_ya_da_yazi):
        """Kimlik (T0123) ya da birebir yazıyla TEXT/MTEXT varlığını bulur (yoksa hata)."""
        hedef = str(kimlik_ya_da_yazi).strip()
        for d in self.yazilar():
            if (d["id"] or "").upper() == hedef.upper() or d["yazi"] == hedef:
                return d
        raise BetikHatasi(f"Sayfa {self.sayfa_no}'da yazı bulunamadı: {hedef}")

    def blok(self, ad, x, y, olcek=None, aci=0.0, renk=None, katman=None):
        """Çizimde tanımlı bir bloğu ekler. olcek verilmezse paftadaki (yoksa çizimdeki) bir örneğinin ölçeği."""
        if ad not in self.doc.blocks:
            raise BetikHatasi(f"Çizimde '{ad}' bloğu yok.")
        if olcek is None:
            ornek = next((e for e in self.c.msp.query("INSERT") if e.dxf.name == ad and self.p.icinde(*e.dxf.insert.vec2)), None) \
                or next((e for e in self.c.msp.query("INSERT") if e.dxf.name == ad), None)
            sx = ornek.dxf.xscale if ornek is not None else self.birim
            sy = ornek.dxf.yscale if ornek is not None else self.birim
        else:
            sx = sy = olcek * self.birim
        nit = self._nit(renk, katman)
        nit.update({"xscale": sx, "yscale": sy, "rotation": aci})
        return self._ekle(self.c.msp.add_blockref(ad, self._w(x, y), dxfattribs=nit))

    def bloklar(self) -> list[str]:
        """Çizimde tanımlı (kullanılabilir) bloklar."""
        return sorted(b.name for b in self.doc.blocks if not b.name.startswith("*") and not b.name.startswith("A$"))

    def isaretle(self, x0, y0, x1, y1):
        """Bu dikdörtgenin yanına revizyon üçgeni konsun (verilmezse değişen her şeyin çevresine bir tane konur)."""
        a = self._w(min(x0, x1), max(y0, y1))
        b = self._w(max(x0, x1), min(y0, y1))
        self.isaretler.append((a[0], a[1], b[0], b[1]))


# ---- hazır IEC tek hat sembolleri (mm, üst bağlantı (0,0), aşağı doğru) ----------------------------------------
def _hat(k, y0, y1):
    k.cizgi(0, y0, 0, y1)


def _kesici(k):
    _hat(k, 0, 7)
    k.cizgi(0, 13, -4, 7.6)
    _hat(k, 13, 20)
    k.cizgi(-1, 6, 1, 8)
    k.cizgi(-1, 8, 1, 6)


def _ayirici(k):
    _hat(k, 0, 7)
    k.cizgi(0, 13, -4, 7.6)
    _hat(k, 13, 20)
    k.cizgi(-1.5, 7, 1.5, 7)


def _yuk_ayirici(k):
    _ayirici(k)
    k.daire(0, 7.8, 1.6)


def _cekmeceli_kesici(k):
    _hat(k, 0, 3)
    k.cizgi(-1.5, 2, 0, 3.5)
    k.cizgi(1.5, 2, 0, 3.5)
    k.cizgi(0, 3.5, 0, 7)
    k.cizgi(0, 13, -4, 7.6)
    k.cizgi(-1, 6, 1, 8)
    k.cizgi(-1, 8, 1, 6)
    k.cizgi(0, 13, 0, 16.5)
    k.cizgi(-1.5, 18, 0, 16.5)
    k.cizgi(1.5, 18, 0, 16.5)
    _hat(k, 17, 20)


def _toprak(k):
    _hat(k, 0, 4)
    k.cizgi(-3, 4, 3, 4)
    k.cizgi(-2, 5.2, 2, 5.2)
    k.cizgi(-1, 6.4, 1, 6.4)


def _toprak_ayirici(k):
    _hat(k, 0, 7)
    k.cizgi(0, 13, -4, 7.6)
    k.cizgi(-1.5, 7, 1.5, 7)
    _hat(k, 13, 16)
    k.cizgi(-3, 16, 3, 16)
    k.cizgi(-2, 17.2, 2, 17.2)
    k.cizgi(-1, 18.4, 1, 18.4)


def _sigorta(k):
    _hat(k, 0, 20)
    k.dikdortgen(-1.5, 6, 3, 8)


def _akim_trafosu(k):
    _hat(k, 0, 20)
    k.daire(0, 10, 5)


def _gerilim_trafosu(k):
    _hat(k, 0, 6)
    k.daire(0, 9, 6)
    k.daire(0, 13.5, 6)


def _trafo(k):
    _hat(k, 0, 3)
    k.daire(0, 8, 10)
    k.daire(0, 15, 10)
    _hat(k, 20, 23)


def _parafudr(k):
    _hat(k, 0, 5)
    k.dikdortgen(-1.5, 5, 3, 7)
    k.cizgi(0, 6.5, 0, 10.5)
    k.cizgi(-0.8, 9.3, 0, 10.5)
    k.cizgi(0.8, 9.3, 0, 10.5)
    _hat(k, 12, 15)
    k.cizgi(-3, 15, 3, 15)
    k.cizgi(-2, 16.2, 2, 16.2)
    k.cizgi(-1, 17.4, 1, 17.4)


def _kondansator(k):
    _hat(k, 0, 9)
    k.cizgi(-4, 9, 4, 9)
    k.cizgi(-4, 11, 4, 11)
    _hat(k, 11, 20)


def _reaktor(k):
    _hat(k, 0, 6)
    for i in range(3):
        k.yay(0, 7.5 + 3 * i, 1.5, -90, 90)
    _hat(k, 15, 20)


def _kablo_basligi(k):
    _hat(k, 0, 4)
    k.polilin([(-2.5, 4), (2.5, 4), (0, 8)], kapali=True)
    _hat(k, 8, 12)


def _gerilim_gostergesi(k):
    _hat(k, 0, 5)
    k.daire(0, 8, 6)
    k.cizgi(-2.1, 5.9, 2.1, 10.1)
    k.cizgi(-2.1, 10.1, 2.1, 5.9)
    _hat(k, 11, 14)
    k.cizgi(-3, 14, 3, 14)
    k.cizgi(-2, 15.2, 2, 15.2)
    k.cizgi(-1, 16.4, 1, 16.4)


def _harf_dairesi(harf):
    def ciz(k):
        _hat(k, 0, 5)
        k.daire(0, 10, 10)
        k.yazi(0, 10, harf, yukseklik=4, hiza="orta", dikey="orta")
    return ciz


def _role(k):
    k.dikdortgen(-5, 0, 10, 7)
    k.yazi(0, 3.5, "R", yukseklik=3, hiza="orta", dikey="orta")


def _yuk(k):
    _hat(k, 0, 6)
    k.ok(0, 6, 0, 10)


SEMBOLLER = {
    "kesici": {"ciz": _kesici, "boy": 20.0},
    "cekmeceli_kesici": {"ciz": _cekmeceli_kesici, "boy": 20.0},
    "ayirici": {"ciz": _ayirici, "boy": 20.0},
    "yuk_ayirici": {"ciz": _yuk_ayirici, "boy": 20.0},
    "toprak_ayirici": {"ciz": _toprak_ayirici, "boy": 18.4},
    "toprak": {"ciz": _toprak, "boy": 6.4},
    "sigorta": {"ciz": _sigorta, "boy": 20.0},
    "akim_trafosu": {"ciz": _akim_trafosu, "boy": 20.0},
    "gerilim_trafosu": {"ciz": _gerilim_trafosu, "boy": 16.5},
    "trafo": {"ciz": _trafo, "boy": 23.0},
    "parafudr": {"ciz": _parafudr, "boy": 17.4},
    "kondansator": {"ciz": _kondansator, "boy": 20.0},
    "reaktor": {"ciz": _reaktor, "boy": 20.0},
    "kablo_basligi": {"ciz": _kablo_basligi, "boy": 12.0},
    "gerilim_gostergesi": {"ciz": _gerilim_gostergesi, "boy": 16.4},
    "motor": {"ciz": _harf_dairesi("M"), "boy": 15.0},
    "jenerator": {"ciz": _harf_dairesi("G"), "boy": 15.0},
    "role": {"ciz": _role, "boy": 7.0},
    "yuk": {"ciz": _yuk, "boy": 10.0},
}


# ---- yeni pafta --------------------------------------------------------------------------------------------
def yeni_pafta_ac(c, kaynak_i: int, baslik: str) -> int:
    """kaynak paftanın antet bloğunu ve antet yazılarını, aynı sıradaki son paftanın sağındaki boş yere kopyalar; başlığı
    yazar, grubun sayfa numaralarını/toplamını günceller. Döner: yeni paftanın indisi (c.paftalar'ın sonuna eklenir)."""
    from motor import liste_sayfasi as ls

    kaynak = c.paftalar[kaynak_i]
    gen, yuk = kaynak.x1 - kaynak.x0, kaynak.y1 - kaynak.y0
    # Yer: tüm paftaların altındaki yeni bir satır (bu koşuda açılan paftalar aynı satırda soldan sağa). Kayıtlı çizim
    # yeniden okunduğunda paftalar üstten alta / soldan sağa sıralanır; yeni paftalar böylece hep sona düşer ve bellekteki
    # sırayla aynı kalır (motorun revizyon listesi sayfası da aynı yöntemle en alta açılır).
    ys = sorted({round(p.y0) for p in c.paftalar})
    bosluk = (ys[1] - ys[0]) - yuk if len(ys) > 1 and 0 < (ys[1] - ys[0]) - yuk < yuk else 0.1 * yuk
    oncekiler = getattr(c, "_skill_yeni_paftalar", [])
    if oncekiler:
        son = oncekiler[-1]
        x0, y0 = son.x1 + 0.1 * gen, son.y0
    else:
        x0, y0 = min(p.x0 for p in c.paftalar), min(p.y0 for p in c.paftalar) - yuk - bosluk
    noktalar = [n for n in (yazdir.temsil_noktasi(e) for e in c.msp) if n]
    while any(x0 <= nx <= x0 + gen and y0 <= ny <= y0 + yuk for nx, ny in noktalar):
        y0 -= yuk + bosluk  # o yer doluysa bir satır daha aşağı
    dx, dy = x0 - kaynak.x0, y0 - kaynak.y0
    ins = kaynak.blok.copy()
    ins.translate(dx, dy, 0)
    c.msp.add_entity(ins)
    for e in list(c.msp):
        if e is kaynak.blok or e is ins or e.dxftype() == "INSERT":
            continue
        n = yazdir.temsil_noktasi(e)
        if n and kaynak.icinde(*n) and kaynak.yerel(*n)[1] < ANTET_UST_Y:
            c._kopyala(e, 0.0).translate(dx, dy, 0)
    yeni = Pafta(ins, kaynak.x0 + dx, kaynak.y0 + dy, kaynak.x1 + dx, kaynak.y1 + dy, kaynak.olcek, kaynak.ix + dx,
                 kaynak.iy + dy, sira=len(c.paftalar) + 1, baslik=baslik, antet=kaynak.antet)
    c._skill_yeni_paftalar = oncekiler + [yeni]
    c.paftalar.append(yeni)
    c.metinler = c._metinleri_topla()
    c.engelleri_sifirla()
    for mt in c.metinler:
        if yeni.icinde(mt.x, mt.y):
            lx, ly = yeni.yerel(mt.x, mt.y)
            if abs(lx - BASLIK_YERI[0]) < 4 and abs(ly - BASLIK_YERI[1]) < 2:
                ls._ayarla(mt, baslik)
    # sayfa numarası: grubun sonuna eklenir; toplam grubun her paftasında ve kapakta bir artar
    grup = next((g for g in yazdir.pafta_gruplari(c) if kaynak_i in g), [kaynak_i])
    uyeler = [c.paftalar[i] for i in grup if c.paftalar[i] is not yeni]
    alanlar = ls._sayfa_alanlari(c, yeni)
    if "toplam" in alanlar:
        eski = int(alanlar["toplam"].yazi)
        hane = len(alanlar["toplam"].yazi)
        for q in uyeler:
            al = ls._sayfa_alanlari(c, q)
            if "toplam" in al:
                ls._ayarla(al["toplam"], f"{eski + 1:0{hane}d}")
            if q.antet != "Aktif Antet":
                ls._kapak_toplami(c, q, eski, eski + 1)
        ls._ayarla(alanlar["toplam"], f"{eski + 1:0{hane}d}")
        if "sayfa" in alanlar:
            ls._ayarla(alanlar["sayfa"], f"{eski + 1:0{len(alanlar['sayfa'].yazi)}d}")
    c.metinler = c._metinleri_topla()
    return len(c.paftalar) - 1


# ---- plan işlemi -------------------------------------------------------------------------------------------
def betik_isle(u, ns, isl: dict, ortam: dict):
    """Uygulayici'ye 'betik' işlemi olarak bağlanır. ortam: {'h': Hazirlik, 'calisma': Path}."""
    from motor.otomatik import HATA, IslemSonucu

    h, calisma = ortam["h"], Path(ortam["calisma"])
    aciklama = str(isl.get("aciklama_tr") or "Serbest çizim")
    r = IslemSonucu("betik", aciklama, HATA)
    kod = str(isl.get("kod") or "")
    guvenli = bool(os.environ.get("ARESREV_MASAUSTU"))  # masaüstü eklentisi: betik yalnız çizim yapabilir
    if guvenli and not kod:
        r.uyar("Bu ortamda betik yalnız 'kod' alanıyla verilir ('dosya' okunmaz).")
        return r
    if not kod and isl.get("dosya"):
        yol = Path(str(isl["dosya"]))
        yol = yol if yol.is_absolute() else calisma / yol
        if not yol.exists():
            r.uyar(f"Betik dosyası yok: {yol}")
            return r
        kod = yol.read_text(encoding="utf-8")
    if not kod.strip():
        r.uyar("Betik boş: 'kod' ya da 'dosya' verin.")
        return r
    c, env = u.c, u.env
    kalemler: dict[int, Kalem] = {}

    def sayfa(n):
        n = int(n)
        if n not in h.sayfa_pafta:
            raise BetikHatasi(f"Sayfa {n} yok. Sayfalar: {', '.join(map(str, sorted(h.sayfa_pafta)))}")
        i = h.sayfa_pafta[n]
        if i not in kalemler:
            kalemler[i] = Kalem(c, c.paftalar[i], i, n, env)
        return kalemler[i]

    def yeni_pafta(baslik, sablon=None):
        if sablon is not None:
            kaynak_i = h.sayfa_pafta[int(sablon)]
        elif isl.get("sayfa") and int(isl["sayfa"]) in h.sayfa_pafta:
            kaynak_i = h.sayfa_pafta[int(isl["sayfa"])]
        else:
            kaynak_i = next((i for i in reversed(range(len(c.paftalar))) if c.paftalar[i].antet == "Aktif Antet"), 0)
        i = yeni_pafta_ac(c, kaynak_i, str(baslik))
        n = max(h.sayfa_pafta) + 1
        h.sayfa_pafta[n] = i
        h.pafta_sayfa[i] = n
        k = Kalem(c, c.paftalar[i], i, n, env)
        k.yeni = True
        kalemler[i] = k
        r.ayrinti.append(f"Yeni pafta açıldı: sayfa {n} ({c.paftalar[i].ad}).")
        return k

    import ezdxf

    once = {e.dxf.handle for e in c.msp}
    P = sayfa(isl["sayfa"]) if isl.get("sayfa") else None
    genel = {"P": P, "sayfa": sayfa, "yeni_pafta": yeni_pafta, "math": math, "cizim": c, "msp": c.msp, "ezdxf": ezdxf,
             "SEMBOLLER": sorted(SEMBOLLER), "__name__": "betik"}
    try:
        if guvenli:
            import guvenli_betik

            genel = {k: genel[k] for k in ("P", "sayfa", "yeni_pafta", "math", "SEMBOLLER")}
            genel["__builtins__"] = guvenli_betik.yerlesikler()
            try:
                agac = guvenli_betik.denetle(kod)
            except guvenli_betik.BetikReddi as e:
                r.uyar(f"Betik çalıştırılmadı: {e}")
                return r
            exec(compile(agac, "betik", "exec"), genel)
        else:
            exec(compile(kod, str(isl.get("dosya") or "betik"), "exec"), genel)
    except Exception as e:
        iz = traceback.format_exc().strip().splitlines()
        r.uyar(f"Betik hatası: {type(e).__name__}: {e}. " + " | ".join(s.strip() for s in iz[-4:-1]))
    c.metinler = c._metinleri_topla()
    c.engelleri_sifirla()

    # değişen yerler: kalemlerin eklediği/sildiği + betiğin doğrudan msp'ye eklediği
    yeni_varliklar = [e for e in c.msp if e.dxf.handle not in once]
    bilinen = {id(e) for k in kalemler.values() for e in k.eklenen}
    for e in yeni_varliklar:
        if id(e) in bilinen:
            continue
        n = yazdir.temsil_noktasi(e)
        i = next((j for j, p in enumerate(c.paftalar) if n and p.icinde(*n)), None)
        if i is not None:
            if i not in kalemler:
                kalemler[i] = Kalem(c, c.paftalar[i], i, h.pafta_sayfa.get(i, 0), env)
            kalemler[i].eklenen.append(e)
    for i, k in kalemler.items():
        p = c.paftalar[i]
        canli = [e for e in k.eklenen if e.is_alive]
        disari = ares_cizim._kutu(canli) if canli else None
        if disari and (disari[0] < p.x0 or disari[1] < p.y0 or disari[2] > p.x1 or disari[3] > p.y1):
            x0, y1 = k.kagit(disari[0], disari[1])
            x1, y0 = k.kagit(disari[2], disari[3])
            r.uyar(f"Sayfa {k.sayfa_no}: çizilenler kâğıdın dışına taşıyor (x {x0:.0f}..{x1:.0f}, y {y0:.0f}..{y1:.0f} mm; "
                   f"kâğıt {k.W:.0f} x {k.H:.0f} mm).")
        if k.yeni:
            r.degisiklikler.append(len(u.sonuc.degisiklikler))
            u.sonuc.degisiklikler.append(Degisiklik(p.ad, "yeni pafta", f"Yeni pafta: {p.baslik} ({aciklama})",
                                                    (p.x0, p.y0, p.x1, p.y1)))
            continue
        if not canli and not k.kutular:
            continue
        bolgeler = list(k.isaretler)
        if not bolgeler:
            kutu = ares_cizim._kutu(canli) if canli else None
            for kk in k.kutular:
                kutu = kk if kutu is None else (min(kutu[0], kk[0]), min(kutu[1], kk[1]), max(kutu[2], kk[2]), max(kutu[3], kk[3]))
            bolgeler = [kutu]
        for b in bolgeler:
            r.degisiklikler.append(len(u.sonuc.degisiklikler))
            ares_cizim.isaretle(c, p, b, u.kod, u.sonuc, "çizim", aciklama)
    env.guncelle()
    if not r.degisiklikler and not r.sorun:
        r.uyar("Betik çizimde hiçbir şey değiştirmedi.")
    return r.sonuclandir()
