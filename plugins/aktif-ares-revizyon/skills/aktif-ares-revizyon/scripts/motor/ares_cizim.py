"""ARES (DWG) çiziminde tarif edilerek yapılan serbest değişiklikler: yazı ekleme, çizgi/ok/kutu/daire çizme, bir alandaki
öğeleri silme, taşıma, kopyalama, renk değiştirme ve çizimde bulunan bir bloğu (sembolü) ekleme.

Konumlar paftaya göredir; yapay zekâya verilen yazı listesiyle aynı çerçeve kullanılır:
  - hedef: yazı kimliği (T0123); konum o yazının hizalama noktasıdır,
  - yoksa x, y: paftanın solundan / üstünden yüzde,
  - dx, dy: kâğıtta mm kaydırma (dx sağa, dy AŞAĞI doğru artı).
Alan seçimi (sil / taşı / kopyala / renk): hedef verilirse yalnız o yazı; yoksa (x, y) sol üst ve (x2, y2) sağ alt köşe yüzdesiyle
çizilen dikdörtgenin TAMAMEN içinde kalan öğeler (çerçeve, antet bloğu gibi alanı aşan öğelere dokunulmaz).
"""
from __future__ import annotations

from ezdxf import bbox
from ezdxf.enums import TextEntityAlignment

from .ares import Cizim, Degisiklik, Pafta, Sonuc, antet_adi
from .pano.duzeltme import renk_coz, sayi

SEKILLER = ("cizgi", "ok", "kutu", "daire", "polilin")
VARSAYILAN_YAZI_MM = 2.5


class SecimHatasi(ValueError):
    pass


def _kutu(varliklar) -> tuple[float, float, float, float] | None:
    try:
        b = bbox.extents(varliklar, fast=True)
    except Exception:
        return None
    if not b.has_data:
        return None
    return b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y


class SerbestCizim:
    def __init__(self, c: Cizim, env):
        self.c, self.env = c, env

    # ---- konum ---------------------------------------------------------------
    def yuzde(self, p: Pafta, x: float, y: float) -> tuple[float, float]:
        return p.x0 + x / 100 * (p.x1 - p.x0), p.y1 - y / 100 * (p.y1 - p.y0)

    def nokta(self, p: Pafta, hedef: str, x, y, dx=0.0, dy=0.0) -> tuple[float, float]:
        if str(hedef or "").strip():
            k = self.env.bul(hedef)
            if k is None or not k.m.e.is_alive:
                raise SecimHatasi(f"Yazı bulunamadı: {hedef}")
            wx, wy = k.m.x, k.m.y
        else:
            wx, wy = self.yuzde(p, sayi(x), sayi(y))
        return wx + sayi(dx) * p.olcek, wy - sayi(dy) * p.olcek

    def secim(self, p: Pafta, isl: dict) -> list:
        """Seçilen öğeler (bkz. modül açıklaması)."""
        if str(isl.get("hedef") or "").strip():
            k = self.env.bul(isl["hedef"])
            if k is None or not k.m.e.is_alive:
                raise SecimHatasi(f"Yazı bulunamadı: {isl['hedef']}")
            return [k.m.e]
        x0, y0 = self.yuzde(p, sayi(isl.get("x")), sayi(isl.get("y")))
        x1, y1 = self.yuzde(p, sayi(isl.get("x2")), sayi(isl.get("y2")))
        ax0, ax1, ay0, ay1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
        if ax1 - ax0 < 0.5 * p.olcek or ay1 - ay0 < 0.5 * p.olcek:
            raise SecimHatasi("Seçim alanı verilmedi (hedef yazı ya da x, y – x2, y2 köşeleri gerekli).")
        tol = 0.2 * p.olcek
        from .yazdir import temsil_noktasi

        sonuc = []
        for e in self.c.msp:
            if e.dxftype() == "INSERT" and antet_adi(e):
                continue
            n = temsil_noktasi(e)
            if n is None or not (ax0 - tol <= n[0] <= ax1 + tol and ay0 - tol <= n[1] <= ay1 + tol):
                continue
            k = _kutu([e])
            if k and k[0] >= ax0 - tol and k[2] <= ax1 + tol and k[1] >= ay0 - tol and k[3] <= ay1 + tol:
                sonuc.append(e)
        if not sonuc:
            raise SecimHatasi("Seçilen alanda tamamen içinde kalan bir öğe yok; alanı biraz büyütün ya da hedef yazıyı verin.")
        return sonuc

    def _benzer_yazi(self, p: Pafta, wx: float, wy: float):
        """Konuma en yakın yazı (yeni yazının yazı tipi, katmanı ve yüksekliği ondan alınır)."""
        adaylar = [m for m in self.c.metinler if p.icinde(m.x, m.y) and m.e.dxftype() == "TEXT" and m.e.is_alive]
        return min(adaylar, key=lambda m: abs(m.x - wx) + abs(m.y - wy), default=None)

    # ---- işlemler: her biri (açıklama, etkilenen varlıklar ya da kutu, uyarılar) döner ----------------------------------------
    def yazi_ekle(self, p: Pafta, isl: dict) -> tuple[str, list, list[str]]:
        metin = str(isl.get("metin") or isl.get("yeni") or "").strip()
        if not metin:
            raise SecimHatasi("Eklenecek yazı verilmedi.")
        wx, wy = self.nokta(p, isl.get("hedef"), isl.get("x"), isl.get("y"), isl.get("dx"), isl.get("dy"))
        h_mm = sayi(isl.get("yukseklik"))
        ref = self.env.bul(isl["hedef"]).m if str(isl.get("hedef") or "").strip() else self._benzer_yazi(p, wx, wy)
        if ref is not None and ref.e.dxftype() == "TEXT":
            yeni = ref.e.copy()
            yeni.dxf.text = metin
            if h_mm > 0:
                yeni.dxf.height = h_mm * p.olcek
            self.c.msp.add_entity(yeni)
            hizali = yeni.dxf.halign in (1, 2, 4) or yeni.dxf.valign != 0
            yeni.dxf.insert = (wx, wy)
            if hizali:
                yeni.dxf.align_point = (wx, wy)
        else:
            stil = "Tahoma" if "Tahoma" in self.c.doc.styles else "Standard"
            yeni = self.c.msp.add_text(metin, height=(h_mm or VARSAYILAN_YAZI_MM) * p.olcek, dxfattribs={"layer": "0", "style": stil})
            yeni.set_placement((wx, wy), align=TextEntityAlignment.MIDDLE_LEFT)
        renk = renk_coz(isl.get("renk"))
        if renk:
            yeni.dxf.color = renk
        self.c.metinler = self.c._metinleri_topla()
        return f"Yazı eklendi: '{metin}'", [yeni], []

    def cizim(self, p: Pafta, isl: dict) -> tuple[str, list, list[str]]:
        sekil = str(isl.get("sekil") or "cizgi").strip().lower()
        if sekil not in SEKILLER:
            sekil = "cizgi"
        a = self.nokta(p, isl.get("hedef"), isl.get("x"), isl.get("y"), isl.get("dx"), isl.get("dy"))
        gen, yuk = sayi(isl.get("genislik")), sayi(isl.get("yukseklik"))
        if str(isl.get("hedef2") or "").strip():
            b = self.nokta(p, isl["hedef2"], 0, 0)
        elif sayi(isl.get("x2")) or sayi(isl.get("y2")):
            b = self.yuzde(p, sayi(isl.get("x2")), sayi(isl.get("y2")))
        else:
            b = (a[0] + gen * p.olcek, a[1] - yuk * p.olcek)
        nit = {"layer": "0"}
        renk = renk_coz(isl.get("renk"))
        if renk:
            nit["color"] = renk
        msp = self.c.msp
        varliklar = []
        if sekil == "daire":
            cap = gen or yuk or (((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 / p.olcek)
            if cap <= 0:
                raise SecimHatasi("Dairenin çapı verilmedi (genislik, mm).")
            varliklar.append(msp.add_circle(a, cap * p.olcek / 2, dxfattribs=nit))
        elif sekil == "kutu":
            if abs(b[0] - a[0]) < 1e-9 or abs(b[1] - a[1]) < 1e-9:
                raise SecimHatasi("Kutunun genişliği ve yüksekliği verilmedi (mm).")
            varliklar.append(msp.add_lwpolyline([a, (b[0], a[1]), b, (a[0], b[1])], close=True, dxfattribs=nit))
        else:
            if abs(b[0] - a[0]) < 1e-9 and abs(b[1] - a[1]) < 1e-9:
                raise SecimHatasi("Çizginin bitiş noktası verilmedi (genislik/yukseklik mm ya da hedef2 / x2, y2).")
            varliklar.append(msp.add_line(a, b, dxfattribs=nit))
            if sekil == "ok":
                import math

                aci = math.atan2(b[1] - a[1], b[0] - a[0])
                boy, yari = 2.5 * p.olcek, 0.8 * p.olcek
                taban = (b[0] - boy * math.cos(aci), b[1] - boy * math.sin(aci))
                sol = (taban[0] - yari * math.sin(aci), taban[1] + yari * math.cos(aci))
                sag = (taban[0] + yari * math.sin(aci), taban[1] - yari * math.cos(aci))
                varliklar.append(msp.add_solid([b, sol, sag], dxfattribs=nit))
        ad = {"cizgi": "Çizgi", "ok": "Ok", "kutu": "Kutu", "daire": "Daire", "polilin": "Çizgi"}[sekil]
        return f"{ad} çizildi", varliklar, []

    def alan_sil(self, p: Pafta, isl: dict) -> tuple[str, tuple | None, list[str]]:
        sec = self.secim(p, isl)
        kutu = _kutu(sec)
        yazilar = [e.dxf.text if e.dxftype() == "TEXT" else e.plain_text() for e in sec if e.dxftype() in ("TEXT", "MTEXT")]
        for e in sec:
            self.c.msp.delete_entity(e)
        self.c.metinler = [m for m in self.c.metinler if m.e.is_alive]
        self.c.engelleri_sifirla()
        ozet = f"{len(sec)} öğe silindi" + (f" (yazılar: {', '.join(repr(y.strip()) for y in yazilar[:5])})" if yazilar else "")
        return ozet, kutu, []

    def tasi(self, p: Pafta, isl: dict, kopya: bool = False) -> tuple[str, list, list[str]]:
        sec = self.secim(p, isl)
        dx, dy = sayi(isl.get("dx")) * p.olcek, -sayi(isl.get("dy")) * p.olcek
        if not dx and not dy:
            raise SecimHatasi("Kaydırma verilmedi (dx, dy mm).")
        hedefler = []
        for e in sec:
            hedef = e.copy() if kopya else e
            if kopya:
                self.c.msp.add_entity(hedef)
            hedef.translate(dx, dy, 0)
            hedefler.append(hedef)
        self.c.metinler = self.c._metinleri_topla()
        self.c.engelleri_sifirla()
        yon = f"{sayi(isl.get('dx')):+.0f} / {-sayi(isl.get('dy')):+.0f} mm"
        return f"{len(sec)} öğe {'kopyalandı' if kopya else 'taşındı'} ({yon})", hedefler, []

    def renk(self, p: Pafta, isl: dict) -> tuple[str, list, list[str]]:
        renk = renk_coz(isl.get("renk"))
        if not renk:
            raise SecimHatasi(f"Renk anlaşılamadı: '{isl.get('renk')}'")
        sec = self.secim(p, isl)
        for e in sec:
            e.dxf.color = renk
        return f"{len(sec)} öğenin rengi değişti ({isl.get('renk')})", sec, []

    def blok_ekle(self, p: Pafta, isl: dict) -> tuple[str, list, list[str]]:
        ad = str(isl.get("metin") or "").strip()
        bloklar = {b.name.lower(): b.name for b in self.c.doc.blocks if not b.name.startswith("*")}
        if ad.lower() not in bloklar:
            raise SecimHatasi(f"Çizimde '{ad}' adlı blok yok.")
        ad = bloklar[ad.lower()]
        wx, wy = self.nokta(p, isl.get("hedef"), isl.get("x"), isl.get("y"), isl.get("dx"), isl.get("dy"))
        ornek = next((e for e in self.c.msp.query("INSERT") if e.dxf.name == ad and p.icinde(e.dxf.insert.x, e.dxf.insert.y)), None)
        if ornek is None:
            ornek = next((e for e in self.c.msp.query("INSERT") if e.dxf.name == ad), None)
        if ornek is not None:
            yeni = ornek.copy()  # ölçek, açı, katman ve nitelikler (ATTRIB) örnekteki gibi
            self.c.msp.add_entity(yeni)
            yeni.translate(wx - ornek.dxf.insert.x, wy - ornek.dxf.insert.y, 0)
        else:
            yeni = self.c.msp.add_blockref(ad, (wx, wy), dxfattribs={"xscale": p.olcek, "yscale": p.olcek, "layer": "0"})
        return f"'{ad}' bloğu eklendi", [yeni], []

    def bloklar(self, i: int) -> list[str]:
        """Paftada kullanılan bloklar (yapay zekâya bağlam): 'ad (adet)'."""
        p = self.c.paftalar[i]
        sayac: dict[str, int] = {}
        for e in self.c.msp.query("INSERT"):
            if antet_adi(e) or e.dxf.name.startswith("*") or not p.icinde(e.dxf.insert.x, e.dxf.insert.y):
                continue
            sayac[e.dxf.name] = sayac.get(e.dxf.name, 0) + 1
        return [f"{a} ({n})" for a, n in sorted(sayac.items(), key=lambda t: -t[1])[:60]]


def isaretle(c: Cizim, p: Pafta, kutu: tuple | None, kod: str, sonuc: Sonuc, tur: str, aciklama: str, ucgen: bool = True) -> None:
    """Değişen bölgenin yanına revizyon üçgeni koyar ve değişikliği (önce/sonra görüntüsü için) kaydeder."""
    if kutu is None:
        sonuc.degisiklikler.append(Degisiklik(p.ad, tur, aciklama, (p.x0, p.y0, p.x1, p.y1)))
        return
    if ucgen:
        from ezdxf.math import BoundingBox

        c.rev_isareti_ekle(*c._bos_yer_bul(BoundingBox([kutu[:2], kutu[2:]]), p.olcek), p.olcek, kod)
    pay = 12 * p.olcek
    sonuc.degisiklikler.append(Degisiklik(p.ad, tur, aciklama, (kutu[0] - pay, kutu[1] - pay, kutu[2] + pay + 4 * p.olcek, kutu[3] + pay)))
