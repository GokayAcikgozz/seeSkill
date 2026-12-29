"""Çizimde 'Project Revision Tracking List' sayfası yoksa (ilk revizyon) oluşturur.

Şablon: revizyon/sablon/revizyon_listesi.dxf (araclar/sablon_olustur.py ile bir çizimden çıkarılır; gövde, 0T satırı
dahil). Antet, ilk grubun (proje geneli: kapak + tek hatlar) bir sayfasından kopyalanır. Sayfa tüm paftaların altına
yerleşir ve ilk grubun 2. sayfası olur: sonraki sayfaların numaraları ve toplamlar (antet ve kapaktaki
'TOTAL SHEETS') bir artar. Yerleşim, çizimin sıralamasında sonuncu olacak şekilde seçilir: DXF yeniden okunduğunda
pafta indisleri değişmez.
"""
from __future__ import annotations

import re
from pathlib import Path

import ezdxf
from ezdxf.math import Matrix44

from . import dxf_kayit
from .ares import (ANTET_UST_Y, BASLIK_YERI, REVIZYON_LISTESI_BASLIGI, SAYFA_NO_Y, Cizim, Degisiklik, Metin, Pafta,
                   Sonuc, rev_sirasi)

SABLON = Path(__file__).parent / "sablon" / "revizyon_listesi.dxf"
ANTET_BASLIGI = "Revision Tracking List , Revizyon Takip Listesi"
# şablondaki 0T satırının örnek değerleri; kaynağın antetindeki 0T satırıyla değiştirilir
SABLON_DEGERLERI = ("0T", "02.06.2026", "A.Soyad")


def var_mi(c: Cizim) -> bool:
    return any(m.yazi.startswith(REVIZYON_LISTESI_BASLIGI) for m in c.metinler)


def _sayfa_alanlari(c: Cizim, p: Pafta) -> dict[str, Metin]:
    """Antetteki PROJECT-SHEET alanı ('01 - 03 / 04'): bolum, sayfa, toplam yazıları."""
    alan = {}
    for ad, x in (("bolum", 687.0), ("sayfa", 694.8), ("toplam", 699.8)):
        for m in c.metinler:
            if p.icinde(m.x, m.y):
                lx, ly = p.yerel(m.x, m.y)
                if abs(ly - SAYFA_NO_Y) < 1.5 and abs(lx - x) < 1.5 and re.fullmatch(r"\d+", m.yazi):
                    alan[ad] = m
    return alan


def _ayarla(m: Metin, yeni: str) -> None:
    if m.e.dxftype() == "TEXT":
        m.e.dxf.text = yeni
        dxf_kayit.yazi_degisti(m.e)
    else:
        m.e.text = yeni
    m.yazi = yeni


def _kapak_toplami(c: Cizim, p: Pafta, eski: int, yeni: int) -> None:
    """Kapaktaki 'TOTAL SHEETS / Sayfa toplamı : 03' değeri (etiket kapak bloğunun içinde, değer dışında)."""
    etiket_y = None
    try:
        for v in p.blok.virtual_entities():
            if v.dxftype() in ("TEXT", "MTEXT"):
                t = v.dxf.text if v.dxftype() == "TEXT" else v.plain_text()
                if "TOTAL SHEETS" in t.upper():
                    etiket_y = p.yerel(v.dxf.insert.x, v.dxf.insert.y)[1]
    except Exception:
        return
    if etiket_y is None:
        return
    for m in c.metinler:
        if p.icinde(m.x, m.y) and m.yazi == f"{eski:02d}" and abs(p.yerel(m.x, m.y)[1] - etiket_y) < 1.5:
            _ayarla(m, f"{yeni:02d}")


def olustur(c: Cizim, sonuc: Sonuc) -> Pafta | None:
    from . import yazdir
    from .yazdir import temsil_noktasi

    if not SABLON.exists():
        sonuc.uyarilar.append("Revizyon listesi şablonu bulunamadı; liste sayfası oluşturulamadı.")
        return None
    gruplar = yazdir.pafta_gruplari(c)
    if not gruplar:
        return None
    uyeler = [c.paftalar[i] for i in gruplar[0]]
    kaynak = next((p for p in uyeler if p.antet == "Aktif Antet"), uyeler[0])
    s = kaynak.olcek
    yuk = kaynak.y1 - kaynak.y0
    ys = sorted({round(p.y0) for p in c.paftalar})
    bosluk = (ys[1] - ys[0]) - yuk if len(ys) > 1 and 0 < (ys[1] - ys[0]) - yuk < yuk else 0.1 * yuk
    x0 = min(p.x0 for p in c.paftalar)
    y0 = min(p.y0 for p in c.paftalar) - yuk - bosluk
    dx, dy = x0 - kaynak.x0, y0 - kaynak.y0

    ins = kaynak.blok.copy()
    ins.translate(dx, dy, 0)
    c.msp.add_entity(ins)
    for e in list(c.msp):
        if e is kaynak.blok or e is ins or e.dxftype() == "INSERT":
            continue
        n = temsil_noktasi(e)
        if n and kaynak.icinde(*n) and kaynak.yerel(*n)[1] < ANTET_UST_Y:
            c._kopyala(e, 0.0).translate(dx, dy, 0)  # kopya çizime eklenir, sonra yeni sayfanın yerine kaydırılır
    yeni = Pafta(ins, kaynak.x0 + dx, kaynak.y0 + dy, kaynak.x1 + dx, kaynak.y1 + dy, s,
                 kaynak.ix + dx, kaynak.iy + dy, sira=len(c.paftalar) + 1, baslik=ANTET_BASLIGI,
                 antet=kaynak.antet)

    # gövde: yerel birim -> dünya = ekleme noktası + yerel * ölçek
    sd = ezdxf.readfile(SABLON)
    m = Matrix44.scale(s, s, s) @ Matrix44.translate(yeni.ix, yeni.iy, 0)
    satirlar = [r for r in c.rev_satirlari(kaynak) if r["kod"] and len(r["hucreler"]) >= 4]
    degerler: dict[str, str] = {}
    if satirlar:
        r0 = min(satirlar, key=lambda r: rev_sirasi(r["kod"]))
        degerler = dict(zip(SABLON_DEGERLERI, (r0["kod"], r0["hucreler"][1].yazi, r0["hucreler"][3].yazi)))
    for e in sd.modelspace():
        k = e.copy()
        k.transform(m)
        c.msp.add_entity(k)
        if k.dxf.layer not in c.doc.layers:
            kat = sd.layers.get(k.dxf.layer)
            c.doc.layers.add(k.dxf.layer, color=kat.dxf.color if kat else 7)
        if k.dxftype() == "TEXT":
            stil = k.dxf.get("style", "Standard")
            if stil not in c.doc.styles:
                kay = sd.styles.get(stil)
                c.doc.styles.add(stil, font=kay.dxf.font if kay else "calibri.ttf")
            if k.dxf.text in degerler:
                k.dxf.text = degerler[k.dxf.text]
                dxf_kayit.yazi_degisti(k)
    c.paftalar.append(yeni)
    c.metinler = c._metinleri_topla()
    c.engelleri_sifirla()

    # antet: başlık ve sayfa numaraları
    for mt in c.metinler:
        if yeni.icinde(mt.x, mt.y):
            lx, ly = yeni.yerel(mt.x, mt.y)
            if abs(lx - BASLIK_YERI[0]) < 4 and abs(ly - BASLIK_YERI[1]) < 2:
                _ayarla(mt, ANTET_BASLIGI)
    yeni_no = 2 if uyeler[0].antet != "Aktif Antet" else 1  # kapak varsa 2. sayfa
    alanlar = _sayfa_alanlari(c, yeni)
    eski_toplam = int(alanlar["toplam"].yazi) if "toplam" in alanlar else len(uyeler)
    for q in uyeler:  # sayfa >= yeni_no olanlar bir artar, toplam her yerde bir artar
        al = _sayfa_alanlari(c, q)
        if "sayfa" in al and int(al["sayfa"].yazi) >= yeni_no:
            _ayarla(al["sayfa"], f"{int(al['sayfa'].yazi) + 1:0{len(al['sayfa'].yazi)}d}")
        if "toplam" in al:
            _ayarla(al["toplam"], f"{int(al['toplam'].yazi) + 1:0{len(al['toplam'].yazi)}d}")
        if q.antet != "Aktif Antet":
            _kapak_toplami(c, q, eski_toplam, eski_toplam + 1)
    if "sayfa" in alanlar:
        _ayarla(alanlar["sayfa"], f"{yeni_no:0{len(alanlar['sayfa'].yazi)}d}")
    if "toplam" in alanlar:
        _ayarla(alanlar["toplam"], f"{eski_toplam + 1:0{len(alanlar['toplam'].yazi)}d}")
    sonuc.degisiklikler.append(Degisiklik(
        yeni.ad, "yeni pafta", f"Revizyon takip listesi sayfası oluşturuldu (ilk grubun {yeni_no}. sayfası); "
        "grubun sayfa numaraları ve toplamı güncellendi.", (yeni.x0, yeni.y0, yeni.x1, yeni.y1)))
    return yeni
