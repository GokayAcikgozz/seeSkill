"""ARES (DWG) çizimlerinde revizyon işlemleri, çizim DXF'e çevrildikten sonra.

Örnek projelerde tüm paftalar model alanında yan yana durur ve her pafta bir
antet/kapak bloğu ("Aktif Antet", "Aktif Cover-1") ile çerçevelenir. Bloklarda
öznitelik yoktur; antet ve listelerdeki bilgiler bloğun üstüne konmuş düz
yazılardır. Bu yüzden alanlar, antet bloğuna göre konumlarından bulunur:
blok yerel koordinatı = (dünya - ekleme noktası) / ölçek, ve bu koordinatlar
her pafta için aynıdır.
"""
from __future__ import annotations

import re
import textwrap
from dataclasses import dataclass, field

from ezdxf import bbox
from ezdxf.document import Drawing
from ezdxf.enums import TextEntityAlignment

from . import dxf_kayit

ANTET_BLOKLARI = ("Aktif Antet", "Aktif Cover-1")
_ANTET_NORMAL = {re.sub(r"[\s_\-]+", "", a).casefold(): a for a in ANTET_BLOKLARI}
_XREF_ONEKI = re.compile(r"^.*(\$\d+\$|\|)")


def blok_etkin_adi(ins) -> str:
    """INSERT'in gerçek blok adı. Dinamik blokta (parametresi değişmiş) ARES/AutoCAD bloğu '*U12' gibi
    anonim bir kopyaya bağlar; asıl ad kopyanın blok kaydındaki AcDbBlockRepBTag'den bulunur."""
    ad = ins.dxf.name
    doc = ins.doc
    if ad.startswith("*") and doc is not None:
        try:
            kayit = doc.blocks.get(ad).block_record
            if kayit.has_xdata("AcDbBlockRepBTag"):
                for t in kayit.get_xdata("AcDbBlockRepBTag"):
                    if t.code == 1005:
                        asil = doc.entitydb.get(t.value)
                        if asil is not None:
                            return asil.dxf.name
        except Exception:
            pass
    return ad


# Antet şablonu adından değil içeriğinden tanınır: aynı şablon farklı adla ('Antet SCK-2') ve blok içinde
# kaydırılmış olarak kopyalanabiliyor. İmza: blokta bulunması gereken etiket yazıları; çapa: konumu referans
# şablondakiyle (Aktif Antet / Aktif Cover-1, aşağıdaki sabitlerin ölçüldüğü blok) kıyaslanan etiket.
SABLON_IMZALARI = (
    ("Aktif Antet", ("REV. NR", "PROJECT-SHEET"), "PROJECT-SHEET", (667.723892636831, 1271.048411952592)),
    ("Aktif Cover-1", ("OUR PROJECT NR /", "TOTAL SHEETS /"), "OUR PROJECT NR /", (445.3549020380493, 1380.986813318622)),
)


def antet_adi_str(ad: str) -> str | None:
    return _ANTET_NORMAL.get(re.sub(r"[\s_\-]+", "", _XREF_ONEKI.sub("", ad)).casefold())


def antet_sablonlari(doc: Drawing) -> dict[str, tuple[str, float, float]]:
    """Blok adı -> (şablon adı, dx, dy). Blok içindeki konum = şablon konumu + (dx, dy) + taban noktası;
    yani dünya = ekleme noktası + ölçek * (şablon konumu + (dx, dy))."""
    onbellek = getattr(doc, "_antet_sablonlari", None)
    if onbellek and onbellek[0] == len(doc.blocks):
        return onbellek[1]
    sonuc: dict[str, tuple[str, float, float]] = {}
    for b in doc.blocks:
        if b.name.lower() in ("*model_space", "*paper_space") or b.name.lower().startswith("*paper_space"):
            continue
        yazilar: dict[str, list] = {}
        for x in b.query("TEXT"):
            yazilar.setdefault(x.dxf.text.strip(), []).append(x.dxf.insert)
        taban = b.block.dxf.base_point
        for ad, imza, capa, (rx, ry) in SABLON_IMZALARI:
            if all(k in yazilar for k in imza) and len(yazilar[capa]) == 1:
                n = yazilar[capa][0]
                sonuc[b.name] = (ad, n.x - taban.x - rx, n.y - taban.y - ry)
                break
        else:
            ad = antet_adi_str(b.name)
            if ad:  # adı şablon adı ama etiketleri farklı/eksik: eski davranış, kaymasız
                sonuc[b.name] = (ad, -taban.x, -taban.y)
    try:
        doc._antet_sablonlari = (len(doc.blocks), sonuc)
    except AttributeError:
        pass
    return sonuc


def antet_sablonu(ins) -> tuple[str, float, float] | None:
    """INSERT bir antet/kapak bloğuysa (şablon adı, dx, dy), değilse None. Dinamik blok (anonim kopya),
    bağlanmış xref öneki ('Dosya$0$Aktif Antet') ve farklı adla kopyalanmış şablon tanınır."""
    if ins.doc is None:
        ad = antet_adi_str(blok_etkin_adi(ins))
        return (ad, 0.0, 0.0) if ad else None
    s = antet_sablonlari(ins.doc)
    return s.get(ins.dxf.name) or s.get(blok_etkin_adi(ins))


def antet_adi(ins) -> str | None:
    """INSERT bir antet/kapak bloğuysa şablon adı ('Aktif Antet' / 'Aktif Cover-1'), değilse None."""
    t = antet_sablonu(ins)
    return t[0] if t else None


def antet_tanisi(doc: Drawing) -> str:
    """Hiç pafta bulunamayınca nedenini anlatan kısa metin (hata mesajına eklenir)."""
    msp = doc.modelspace()
    nedenler: list[str] = []
    ins_list = list(msp.query("INSERT"))
    antetler = [i for i in ins_list if antet_adi(i)]
    if antetler:
        nedenler.append(f"Model alanında {len(antetler)} antet bloğu var ama hepsi döndürülmüş, aynalanmış ya da "
                        "x/y ölçeği farklı yerleştirilmiş; program yalnız düz ve eşit ölçekli antetleri okuyabilir.")
    duzenler = []
    for lay in doc.layouts:
        if lay.name.lower() == "model":
            continue
        n = sum(1 for i in lay.query("INSERT") if antet_adi(i))
        if n:
            duzenler.append(f"{lay.name} ({n})")
    if duzenler:
        nedenler.append("Antet blokları kâğıt alanında (Düzen sekmeleri: " + ", ".join(duzenler[:8]) + "). Program "
                        "paftaları model alanında arar; antetler model alanındaki paftaların etrafında olmalı.")
    if not antetler:
        ic_ice = sorted({b.name for b in doc.blocks if not b.name.lower().startswith(("*model", "*paper"))
                         and any(e.dxftype() == "INSERT" and antet_adi(e) for e in b)})
        if ic_ice:
            nedenler.append("Antet bloğu başka bir bloğun içinde: " + ", ".join(ic_ice[:5]) + ". Bu bloğu ARES'te "
                            "patlatıp (EXPLODE) antetleri model alanına çıkarın.")
    if not nedenler:
        tanimli = list(antet_sablonlari(doc))
        sayac: dict[str, int] = {}
        for i in ins_list:
            ad = blok_etkin_adi(i)
            sayac[ad] = sayac.get(ad, 0) + 1
        en_cok = ", ".join(f"{a} ({n})" for a, n in sorted(sayac.items(), key=lambda t: -t[1])[:8])
        nedenler.append(("Antet bloğu çizimde tanımlı ama hiçbir yerde kullanılmamış. " if tanimli else
                         "Bu çizim Aktif antet şablonuyla çizilmemiş görünüyor (pano/kat planı gibi başka bir DWG "
                         "ya da müşteri şablonu olabilir). ")
                        + (f"Model alanındaki bloklar: {en_cok}." if en_cok else
                           f"Model alanında hiç blok yok ({len(msp)} öğe); DWG'nin doğru dosya olduğunu kontrol edin."))
    return " ".join(nedenler)

# Antet şablonundaki konumlar (blok yerel birimi, mm); örnek projeden ölçüldü.
REV_SATIR_Y = (1264.9, 1259.9, 1254.9, 1249.9, 1244.9)  # üstten alta 5 revizyon satırı
REV_SATIR_X = (508.0, 600.0)  # rev no .. onaylayan sütunları
REV_KOD_X = 513.7
SATIR_TOLERANS = 1.5
BASLIK_YERI = (607.4, 1255.6)  # TITLE alanı
SAYFA_NO_Y, SAYFA_NO_X = 1269.9, (680.0, 705.0)  # PROJECT-SHEET alanı: "01 - 03 / 04"
SERI_NO_YERI = (686.5, 1255.3)  # SERIAL NR. alanı: "SN 123456-0x"
ANTET_UST_Y = 1276.0  # antet şeridinin üst kenarı (blok yerel); altı antet tablosu

# Revizyon işareti (üçgen + kod), antet ölçeği başına
UCGEN_TABAN, UCGEN_YUKSEKLIK, UCGEN_YAZI = 3.326, 1.663, 0.7228
UCGEN_YAZI_DX, UCGEN_YAZI_DY = 0.098, 0.66

REVIZYON_LISTESI_BASLIGI = "Project Revision Tracking List"
LISTE_SATIR_KARAKTER = 125  # açıklama sütununa sığan yaklaşık karakter

REV_KODU = re.compile(r"^(\d{1,2})([TLF])$")  # T: onay öncesi, L: onaylı, F: final


def rev_sirasi(kod: str) -> tuple[int, int]:
    """0T < 1T < ... < 3T < 3L < 3F < 4L: aynı numarada T (onay öncesi) L'den, L de F'den (final) önce gelir."""
    m = REV_KODU.match(kod)
    if not m:
        return (-1, -1)
    return (int(m.group(1)), "TLF".index(m.group(2)))


@dataclass
class Metin:
    e: object  # TEXT / MTEXT
    x: float  # hizalama noktası (ortalı yazılarda merkez)
    y: float  # ekleme noktası y
    yazi: str
    h: float


@dataclass
class Pafta:
    blok: object
    x0: float
    y0: float
    x1: float
    y1: float
    olcek: float
    ix: float
    iy: float
    sira: int = 0  # çizimde üstten alta, soldan sağa
    baslik: str = ""
    antet: str = "Aktif Antet"  # şablon adı: "Aktif Antet" ya da "Aktif Cover-1" (kapak)

    @property
    def ad(self) -> str:
        return f"#{self.sira:02d} {self.baslik or 'başlıksız pafta'}"

    def yerel(self, x: float, y: float) -> tuple[float, float]:
        return (x - self.ix) / self.olcek, (y - self.iy) / self.olcek

    def dunya(self, lx: float, ly: float) -> tuple[float, float]:
        return self.ix + lx * self.olcek, self.iy + ly * self.olcek

    def icinde(self, x: float, y: float) -> bool:
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1


@dataclass
class Degisiklik:
    pafta: str
    tur: str
    aciklama: str
    bolge: tuple[float, float, float, float]  # önce/sonra görüntüsü için dünya koordinatı
    once_bolge: tuple[float, float, float, float] | None = None  # öğe taşındıysa (hücre sırası) eski yeri


@dataclass
class Sonuc:
    degisiklikler: list[Degisiklik] = field(default_factory=list)
    uyarilar: list[str] = field(default_factory=list)


class Cizim:
    def __init__(self, doc: Drawing):
        self.doc = doc
        self.msp = doc.modelspace()
        self.metinler = self._metinleri_topla()
        self.paftalar = self._paftalari_bul()
        self._bbox_onbellek = bbox.Cache()
        self._engel = None

    # ---- okuma -------------------------------------------------------------
    def _metinleri_topla(self) -> list[Metin]:
        sonuc = []
        for e in self.msp.query("TEXT MTEXT"):
            if e.dxftype() == "TEXT":
                yazi = e.dxf.text
                hizali = e.dxf.halign in (1, 2, 4) or e.dxf.valign != 0
                x = e.dxf.align_point.x if hizali and e.dxf.hasattr("align_point") else e.dxf.insert.x
                h = e.dxf.height
            else:
                yazi = e.plain_text()
                x = e.dxf.insert.x
                h = e.dxf.char_height
            sonuc.append(Metin(e, x, e.dxf.insert.y, yazi.strip(), h))
        return sonuc

    def _paftalari_bul(self) -> list[Pafta]:
        paftalar = []
        for ins in self.msp.query("INSERT"):
            sablon = antet_sablonu(ins)
            if sablon is None:
                continue
            ad, kx, ky = sablon
            if (abs(ins.dxf.rotation % 360) > 1e-6 and abs(ins.dxf.rotation % 360 - 360) > 1e-6) \
                    or abs(ins.dxf.xscale - ins.dxf.yscale) > 1e-6 or ins.dxf.xscale <= 0:
                continue  # şablon dışı yerleşim; konum hesabı geçersiz olur
            b = bbox.extents([ins])
            if not b.has_data:
                continue
            s = ins.dxf.xscale
            p = Pafta(ins, b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y,
                      s, ins.dxf.insert.x + s * kx, ins.dxf.insert.y + s * ky, antet=ad)
            paftalar.append(p)
        for p in paftalar:
            for m in self.metinler:
                if not p.icinde(m.x, m.y):
                    continue
                lx, ly = p.yerel(m.x, m.y)
                if not p.baslik and abs(lx - BASLIK_YERI[0]) < 4 and abs(ly - BASLIK_YERI[1]) < 2:
                    p.baslik = m.yazi
        paftalar.sort(key=lambda p: (-round(p.y1, -2), p.x0))
        for i, p in enumerate(paftalar, start=1):
            p.sira = i
        return paftalar

    def pafta_bul(self, x: float, y: float) -> Pafta | None:
        for p in self.paftalar:
            if p.icinde(x, y):
                return p
        return None

    def rev_satirlari(self, p: Pafta) -> list[dict]:
        satirlar = []
        for sy in REV_SATIR_Y:
            hucreler = []
            for m in self.metinler:
                if not p.icinde(m.x, m.y):
                    continue
                lx, ly = p.yerel(m.x, m.y)
                if REV_SATIR_X[0] <= lx <= REV_SATIR_X[1] and abs(ly - sy) < SATIR_TOLERANS:
                    hucreler.append(m)
            hucreler.sort(key=lambda m: m.x)
            kod = next((m for m in hucreler if REV_KODU.match(m.yazi)
                        and abs(p.yerel(m.e.dxf.insert.x, m.y)[0] - REV_KOD_X) < 3), None)
            y = p.yerel(0, kod.y)[1] if kod else sy
            satirlar.append({"y": y, "hucreler": hucreler, "kod": kod.yazi if kod else None})
        return satirlar

    # ---- yazma -------------------------------------------------------------
    def _kopyala(self, e, dy: float, yazi: str | None = None, dx: float = 0.0):
        yeni = e.copy()
        yeni.translate(dx, dy, 0)
        if yazi is not None:
            if yeni.dxftype() == "TEXT":
                yeni.dxf.text = yazi
                dxf_kayit.yazi_degisti(yeni)
            else:
                yeni.text = yazi
        self.msp.add_entity(yeni)
        return yeni

    def _yazi_ayarla(self, m: Metin, yeni: str) -> None:
        if m.e.dxftype() == "TEXT":
            m.e.dxf.text = yeni
            dxf_kayit.yazi_degisti(m.e)
        else:
            m.e.text = yeni
        m.yazi = yeni

    def revizyonu_antetlere_yaz(self, rev: dict, sonuc: Sonuc, yalniz: bool = False) -> None:
        """Her paftanın antetindeki 5 satırlık revizyon tablosuna yeni revizyonu yazar.

        Boş satır varsa ilk boş satıra, yoksa en eski revizyonun üzerine yazılır
        (örnek projelerdeki dönüşümlü kullanım).
        yalniz: önceki revizyonlar silinir, tabloda ilk satırda yalnız bu revizyon kalır (final projesi).
        """
        if yalniz:
            self._antetlerde_yalniz(rev, sonuc)
            return
        degerler = [rev["kod"], rev["tarih"], rev["tasarlayan"], rev["cizen"], rev["kontrol"], rev["onaylayan"]]
        for p in self.paftalar:
            satirlar = self.rev_satirlari(p)
            if any(s["kod"] == rev["kod"] for s in satirlar):
                sonuc.uyarilar.append(f"{p.ad}: {rev['kod']} antette zaten var, atlandı.")
                continue
            dolu = [s for s in satirlar if s["kod"] and len(s["hucreler"]) >= 6]
            if not dolu:
                sonuc.uyarilar.append(f"{p.ad}: antette şablon olarak kullanılacak dolu revizyon satırı yok, atlandı.")
                continue
            sablon = max(dolu, key=lambda s: rev_sirasi(s["kod"]))
            bos = [s for s in satirlar if not s["kod"]]
            hedef = bos[0] if bos else min(dolu, key=lambda s: rev_sirasi(s["kod"]))
            for m in hedef["hucreler"]:
                self.msp.delete_entity(m.e)
            dy = (hedef["y"] - sablon["y"]) * p.olcek
            hucreler = sablon["hucreler"][:6]
            for m, deger in zip(hucreler, degerler):
                self._kopyala(m.e, dy, deger)
            eski = hedef["kod"] or "boş satır"
            bx0, by0 = p.dunya(REV_SATIR_X[0] - 3, REV_SATIR_Y[-1] - 3)
            bx1, by1 = p.dunya(REV_SATIR_X[1] + 2, REV_SATIR_Y[0] + 4)
            sonuc.degisiklikler.append(Degisiklik(
                p.ad, "antet", f"Antet revizyon satırı: {eski} yerine {rev['kod']} yazıldı.", (bx0, by0, bx1, by1)))
        self.metinler = self._metinleri_topla()

    def _antetlerde_yalniz(self, rev: dict, sonuc: Sonuc) -> None:
        degerler = [rev["kod"], rev["tarih"], rev["tasarlayan"], rev["cizen"], rev["kontrol"], rev["onaylayan"]]
        for p in self.paftalar:
            satirlar = self.rev_satirlari(p)
            dolu = [s for s in satirlar if s["kod"] and len(s["hucreler"]) >= 6]
            if not dolu:
                sonuc.uyarilar.append(f"{p.ad}: antette şablon olarak kullanılacak dolu revizyon satırı yok, atlandı.")
                continue
            sablon, ilk = max(dolu, key=lambda s: rev_sirasi(s["kod"])), satirlar[0]
            eskiler = [s["kod"] for s in satirlar if s["kod"] and s["kod"] != rev["kod"]]
            dy = (ilk["y"] - sablon["y"]) * p.olcek
            for m, deger in zip(sablon["hucreler"][:6], degerler):
                self._kopyala(m.e, dy, deger)
            for m in ilk["hucreler"]:
                self.msp.delete_entity(m.e)
            for k, s in enumerate(satirlar[1:], 1):
                if not s["kod"]:
                    continue
                if len(s["hucreler"]) == 6:  # antet şablonunun boş satırı: '._._.', '_._._', '_-_-_', '-_-_-'
                    n = 6 - k
                    bos = ["_".join("." * n), ".".join("_" * n), "-".join("_" * n), "-".join("_" * n), "_".join("-" * n),
                           "_".join("-" * n)]
                    for m, yazi in zip(s["hucreler"], bos):
                        self._yazi_ayarla(m, yazi)
                else:
                    for m in s["hucreler"]:
                        self.msp.delete_entity(m.e)
            bx0, by0 = p.dunya(REV_SATIR_X[0] - 3, REV_SATIR_Y[-1] - 3)
            bx1, by1 = p.dunya(REV_SATIR_X[1] + 2, REV_SATIR_Y[0] + 4)
            sonuc.degisiklikler.append(Degisiklik(
                p.ad, "antet", f"Antet revizyon tablosunda yalnız {rev['kod']} bırakıldı"
                + (f" (silinen: {', '.join(eskiler)})." if eskiler else "."), (bx0, by0, bx1, by1)))
        self.metinler = self._metinleri_topla()

    def revizyon_listesine_ekle(self, rev: dict, sonuc: Sonuc, yalniz: bool = False) -> None:
        """'Project Revision Tracking List' paftasına iki dilli yeni satır ekler.
        yalniz: listedeki önceki satırlar silinir, tek satır olarak bu revizyon yazılır (final projesi)."""
        baslik = next((m for m in self.metinler if m.yazi.startswith(REVIZYON_LISTESI_BASLIGI)), None)
        if baslik is None:
            sonuc.uyarilar.append("Revizyon takip listesi paftası bulunamadı; liste güncellenmedi.")
            return
        p = self.pafta_bul(baslik.x, baslik.y)
        nr_baslik = next(m for m in self.metinler if p.icinde(m.x, m.y) and m.yazi == "Nr")
        tol = 4 * p.olcek
        girdiler = [m for m in self.metinler if p.icinde(m.x, m.y) and re.fullmatch(r"\d{2}", m.yazi)
                    and abs(m.x - nr_baslik.x) < tol and m.y < nr_baslik.y]
        if not girdiler:
            sonuc.uyarilar.append("Revizyon listesinde mevcut satır bulunamadı; liste güncellenmedi.")
            return

        def satir_hucreleri(g):
            return sorted((m for m in self.metinler if p.icinde(m.x, m.y) and abs(m.y - g.y) < 0.3 * p.olcek), key=lambda m: m.x)

        son = min(girdiler, key=lambda m: m.y)
        if yalniz:  # şablon satır: 7 hücreli herhangi bir satır (sonuncusu tercih edilir)
            son = min((g for g in girdiler if len(satir_hucreleri(g)) == 7), key=lambda m: m.y, default=son)
        satir = satir_hucreleri(son)
        if not yalniz and any(m.yazi == rev["kod"] for m in satir):
            sonuc.uyarilar.append(f"Revizyon listesinde {rev['kod']} zaten var, eklenmedi.")
            return
        if len(satir) != 7:
            sonuc.uyarilar.append(f"Revizyon listesinin son satırı beklenen 7 hücre yerine {len(satir)} hücre içeriyor; "
                                  "liste güncellenmedi.")
            return
        nr, kod, tarih, aciklama, sayfa, talep, yapan = satir

        yatay = sorted({round(l.dxf.start.y, 2): l for l in self.msp.query("LINE")
                        if p.icinde(l.dxf.start.x, l.dxf.start.y) and abs(l.dxf.start.y - l.dxf.end.y) < 0.01
                        and abs(l.dxf.start.x - l.dxf.end.x) > 0.4 * (p.x1 - p.x0)}.items())
        ys = [y for y, _ in yatay]
        farklar = [b - a for a, b in zip(ys, ys[1:]) if b - a > 2 * p.olcek]
        satir_h = min(farklar)
        ust = min(y for y in ys if y > son.y)
        alt_y, alt_cizgi = max(((y, l) for y, l in yatay if y < son.y), key=lambda t: t[0])
        tablo_alt = ys[0]
        ofset = ust - son.y

        # Sütun sınırları (dikey çizgiler) ve çizimin yazı tipiyle ölçülen genişlik: satırlar sütuna sığacak
        # şekilde kaydırılır; ölçülemezse karakter sayısıyla.
        dikey = sorted({round(l.dxf.start.x, 2) for l in self.msp.query("LINE")
                        if p.icinde(l.dxf.start.x, l.dxf.start.y) and abs(l.dxf.start.x - l.dxf.end.x) < 0.01
                        and abs(l.dxf.start.y - l.dxf.end.y) > 2 * satir_h})
        ax = aciklama.e.dxf.insert.x
        aciklama_sag = min((x for x in dikey if x > ax + aciklama.h), default=None)
        sayfa_sol = max((x for x in dikey if x < sayfa.x - 0.5 * sayfa.h), default=None)
        sayfa_sag = min((x for x in dikey if x > sayfa.x + 0.5 * sayfa.h), default=None)
        olc = self._olcer(aciklama.e)
        pay = 1.0 * aciklama.h
        satirlar = []
        for metin in [t for t in (rev["aciklama_en"], rev["aciklama_tr"]) if t] or [""]:
            if olc and aciklama_sag:
                satirlar += _sar(metin, aciklama_sag - ax - pay, olc)
            else:
                satirlar += textwrap.wrap(metin, LISTE_SATIR_KARAKTER) or [""]
        sayfa_metni = str(rev.get("sayfa", "-") or "-")
        olc_s = self._olcer(sayfa.e)
        if olc_s and sayfa_sol is not None and sayfa_sag is not None:
            sayfa_satirlari = _sar(sayfa_metni, sayfa_sag - sayfa_sol - pay, olc_s, ayrac=", ")
        else:
            sayfa_satirlari = textwrap.wrap(sayfa_metni, 14) or ["-"]
        n = max(len(satirlar), len(sayfa_satirlari))
        silinecek: list = []
        kodlar: list[str] = []
        if yalniz:
            # tablonun gövdesi: ilk satırın üst çizgisi ile tablo altı arasındaki yazılar ve satır çizgileri
            ilk = max(girdiler, key=lambda m: m.y)
            govde_ust = min(y for y in ys if y > ilk.y)
            silinecek = [m.e for m in self.metinler if p.icinde(m.x, m.y) and tablo_alt < m.y < govde_ust]
            silinecek += [l for l in self.msp.query("LINE") if p.icinde(l.dxf.start.x, l.dxf.start.y)
                          and abs(l.dxf.start.y - l.dxf.end.y) < 0.01 and tablo_alt + 0.05 < l.dxf.start.y < govde_ust - 0.05
                          and abs(l.dxf.start.x - l.dxf.end.x) > 0.4 * (p.x1 - p.x0)]
            kodlar = [m.yazi for g in girdiler for m in satir_hucreleri(g) if REV_KODU.match(m.yazi)]
            cizgi_y, alt_y = alt_y, govde_ust
        else:
            cizgi_y = alt_y
        yeni_alt = alt_y - n * satir_h
        if yeni_alt <= tablo_alt + 1:
            sonuc.uyarilar.append("Revizyon listesi paftası dolu; yeni satır sığmıyor. Liste güncellenmedi.")
            return
        dy0 = (alt_y - ofset) - son.y
        yeni_no = "01" if yalniz else f"{int(nr.yazi) + 1:02d}"
        self._kopyala(nr.e, dy0, yeni_no)
        self._kopyala(kod.e, dy0, rev["kod"])
        self._kopyala(tarih.e, dy0, rev["tarih"])
        for i, s in enumerate(sayfa_satirlari):
            self._kopyala(sayfa.e, dy0 - i * satir_h, s)
        self._kopyala(talep.e, dy0, rev.get("talep_eden", "Customer"))
        self._kopyala(yapan.e, dy0, rev.get("yapan", rev["cizen"]))
        for i, s in enumerate(satirlar):
            self._kopyala(aciklama.e, dy0 - i * satir_h, s)
        self._kopyala(alt_cizgi, yeni_alt - cizgi_y)
        for e in silinecek:
            self.msp.delete_entity(e)
        sonuc.degisiklikler.append(Degisiklik(
            p.ad, "revizyon listesi",
            (f"Revizyon listesinde yalnız {yeni_no} / {rev['kod']} satırı bırakıldı"
             + (f" (silinen: {', '.join(kodlar)})." if kodlar else ".")) if yalniz else
            f"Revizyon listesine {yeni_no} / {rev['kod']} satırı eklendi ({n} satır açıklama).",
            (p.x0, tablo_alt if yalniz else yeni_alt - 3 * satir_h, p.x1, (alt_y if yalniz else ust) + 2 * satir_h)))
        self.metinler = self._metinleri_topla()

    def _olcer(self, e):
        """TEXT varlığının yazı tipi ve yüksekliğiyle bir metnin genişliğini ölçen fonksiyon (çizim birimi);
        yazı tipi bulunamazsa None."""
        if e.dxftype() != "TEXT":
            return None
        try:
            from ezdxf.fonts import fonts

            stil = self.doc.styles.get(e.dxf.get("style", "Standard"))
            font_adi = (stil.dxf.get("font", "") if stil else "") or "arial.ttf"
            genislik = e.dxf.get("width", 1.0) or 1.0
            f = fonts.make_font(font_adi, e.dxf.height, genislik)
            f.text_width("deneme")
            return f.text_width
        except Exception:
            return None

    def _bos_yer_bul(self, hedef_bbox, olcek: float) -> tuple[float, float]:
        """Revizyon üçgeni için, değişen yazıya en yakın ve hiçbir şeyle çakışmayan yeri bulur.

        Döner: üçgenin sol alt köşesi. Boş yer yoksa yazının sağına konur.
        """
        taban, yuk = UCGEN_TABAN * olcek, UCGEN_YUKSEKLIK * olcek
        pay = 0.3 * olcek
        tx0, ty0, tx1, ty1 = hedef_bbox.extmin.x, hedef_bbox.extmin.y, hedef_bbox.extmax.x, hedef_bbox.extmax.y
        ty = (ty0 + ty1) / 2
        ara = 4 * taban
        engeller = self._engeller(tx0 - ara - taban, ty - ara, tx1 + ara + taban, ty + ara)
        adim = taban / 4
        adaylar = []
        for i in range(-16, 17):
            for j in range(-16, 17):
                x0 = tx1 + pay + i * adim
                y0 = ty - yuk / 2 + j * adim / 2
                adaylar.append((abs(x0 - tx1) + abs(y0 + yuk / 2 - ty) * 1.5, x0, y0))
        adaylar.sort()
        for _, x0, y0 in adaylar:
            kutu = (x0 - pay, y0 - pay, x0 + taban + pay, y0 + yuk + pay)
            if not any(_kesisir(kutu, en) for en in engeller):
                return x0, y0
        return tx1 + pay, ty - yuk / 2

    def engelleri_sifirla(self) -> None:
        """Varlıklar taşındıktan sonra (ör. hücre sıralaması) engel dizini yeniden kurulsun."""
        self._engel = None

    def _engel_dizini(self):
        """Tüm çizim öğeleri bir kez taranır: çizgi/polilin parçaları ve diğerlerinin sınır kutuları (numpy)."""
        if getattr(self, "_engel", None) is not None:
            return self._engel
        import numpy as np

        parcalar, kutular, insert = [], [], []

        def kenarlar(e) -> bool:
            """Taramanın sınır çizgilerini parça olarak ekler (büyük taramanın kutusu her şeyi kapatmasın)."""
            try:
                from ezdxf import path as ezpath

                for yol in ezpath.from_hatch(e):
                    n = [(v.x, v.y) for v in yol.flattening(2.0)]
                    parcalar.extend((a[0], a[1], b[0], b[1]) for a, b in zip(n, n[1:]))
                return True
            except Exception:
                return False

        def ekle(e, derinlik: int = 0):
            t = e.dxftype()
            if t == "LINE":
                parcalar.append((e.dxf.start.x, e.dxf.start.y, e.dxf.end.x, e.dxf.end.y))
                return
            if t == "LWPOLYLINE":
                n = list(e.get_points("xy"))
                for (ax, ay), (bx, by) in zip(n, n[1:] + ([n[0]] if e.closed else [])):
                    parcalar.append((ax, ay, bx, by))
                return
            if t == "INSERT" and (derinlik > 0 or antet_adi(e)) and derinlik < 3:
                # Antet/kapak bloğunun içi (çerçeve, tablo çizgileri, bantlar, şablon yazıları) da engeldir.
                try:
                    for v in e.virtual_entities():
                        ekle(v, derinlik + 1)
                except Exception:
                    pass
                return
            if t == "HATCH" and derinlik > 0 and kenarlar(e):
                return
            try:
                b = bbox.extents([e], cache=None if derinlik else self._bbox_onbellek, fast=True)
            except Exception:
                return
            if not b.has_data:
                return
            if t == "HATCH" and (b.extmax.x - b.extmin.x) * (b.extmax.y - b.extmin.y) > 0 and kenarlar(e):
                return
            kutular.append((b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y))
            insert.append(t == "INSERT" and not derinlik)

        for e in self.msp:
            ekle(e)
        self._engel = {"parca": np.array(parcalar, float).reshape(-1, 4),
                       "kutu": np.array(kutular, float).reshape(-1, 4), "insert": np.array(insert, bool),
                       "ek": []}
        return self._engel

    def _engeller(self, x0, y0, x1, y1):
        """Bölgedeki çizim öğeleri; çizgi ve polilinler parça parça, diğerleri sınır kutusuyla."""
        import numpy as np

        d = self._engel_dizini()
        sonuc = []
        bolge = (x0, y0, x1, y1)
        p = d["parca"]
        if len(p):
            px0, px1 = np.minimum(p[:, 0], p[:, 2]), np.maximum(p[:, 0], p[:, 2])
            py0, py1 = np.minimum(p[:, 1], p[:, 3]), np.maximum(p[:, 1], p[:, 3])
            sec = (px0 <= x1) & (px1 >= x0) & (py0 <= y1) & (py1 >= y0)
            sonuc += [("parca", tuple(r)) for r in p[sec].tolist()]
        k = d["kutu"]
        if len(k):
            buyuk = d["insert"] & ((k[:, 2] - k[:, 0]) > (x1 - x0))  # antet/çerçeve gibi büyük bloklar
            sec = (k[:, 0] <= x1) & (k[:, 2] >= x0) & (k[:, 1] <= y1) & (k[:, 3] >= y0) & ~buyuk
            sonuc += [("kutu", tuple(r)) for r in k[sec].tolist()]
        sonuc += [("kutu", r) for r in d["ek"] if _kesisir(r, bolge)]
        return sonuc

    def on_proje_damgalari(self) -> list:
        """Paftalardaki "PRELIMINARY DRAWING" damgaları (blok örnekleri ya da serbest yazılar)."""
        damga = re.compile(r"PRELIMINARY(\s+DRAWINGS?)?", re.I)

        def yazi(e) -> str:
            return e.dxf.text if e.dxftype() == "TEXT" else e.plain_text() if e.dxftype() == "MTEXT" else ""

        def damga_mi(ad: str) -> bool:
            blok = self.doc.blocks.get(ad)
            if blok is None or len(blok) > 40:
                return False
            yazilar = [yazi(e).strip() for e in blok if yazi(e).strip()]
            return bool(yazilar) and any(damga.fullmatch(y) for y in yazilar) and len(yazilar) <= 3

        bloklar = {ad: damga_mi(ad) for ad in {e.dxf.name for e in self.msp.query("INSERT")}}
        return [e for e in self.msp if (e.dxftype() == "INSERT" and bloklar.get(e.dxf.name))
                or damga.fullmatch(yazi(e).strip())]

    def rev_isareti_ekle(self, x0: float, y0: float, olcek: float, kod: str) -> list:
        """x0, y0: üçgenin sol alt köşesi. Döner: üçgenin varlıkları (3 çizgi ve kod yazısı)."""
        taban, yuk = UCGEN_TABAN * olcek, UCGEN_YUKSEKLIK * olcek
        tepe = (x0 + taban / 2, y0 + yuk)
        if getattr(self, "_engel", None) is not None:
            self._engel["ek"].append((x0, y0, x0 + taban, y0 + yuk))  # sonraki üçgenler bunun üstüne binmesin
        nitelik = {"layer": "0"}
        cizgiler = [self.msp.add_line(tepe, (x0 + taban, y0), dxfattribs=nitelik),
                    self.msp.add_line(tepe, (x0, y0), dxfattribs=nitelik),
                    self.msp.add_line((x0, y0), (x0 + taban, y0), dxfattribs=nitelik)]
        stil = "Tahoma" if "Tahoma" in self.doc.styles else "Standard"
        t = self.msp.add_text(kod, height=UCGEN_YAZI * olcek, dxfattribs={"layer": "0", "style": stil})
        t.set_placement((tepe[0] + UCGEN_YAZI_DX * olcek, y0 + UCGEN_YAZI_DY * olcek),
                        align=TextEntityAlignment.MIDDLE_CENTER)
        return cizgiler + [t]

    def eslesenler(self, bul: str, yakin: str | None = None) -> list[tuple[Metin, Pafta]]:
        """Tam olarak 'bul' olan yazılar. 'yakin' verilirse sadece o etiketin (ör. hücre kodu) sütunundaki ve
        altındaki eşleşmeler; etiket birden çok paftada varsa hepsinde."""
        adaylar = [m for m in self.metinler if m.yazi == bul]
        secilen: list[tuple[Metin, Pafta]] = []
        if yakin:
            for capa in (m for m in self.metinler if m.yazi == yakin):
                p = self.pafta_bul(capa.x, capa.y)
                if p is None:
                    continue
                komsu = [abs(m.x - capa.x) for m in self.metinler
                         if m is not capa and p.icinde(m.x, m.y) and abs(m.y - capa.y) < 0.5 * capa.h
                         and abs(m.h - capa.h) < 0.05 * capa.h]
                genislik = min(komsu) if komsu else 30 * p.olcek
                for m in adaylar:
                    if p.icinde(m.x, m.y) and m.y < capa.y and abs(m.x - capa.x) <= genislik / 2:
                        secilen.append((m, p))
        else:
            for m in adaylar:
                p = self.pafta_bul(m.x, m.y)
                if p:
                    secilen.append((m, p))
        return secilen

    def metni_degistir(self, bul: str, yeni: str, rev_kodu: str, sonuc: Sonuc,
                       yakin: str | None = None) -> None:
        """'bul' yazısını 'yeni' ile değiştirir ve yanına revizyon üçgeni koyar.

        'yakin' verilirse (ör. hücre kodu MVS-102-0100), sadece o yazının
        sütunundaki ve altındaki eşleşmeler değişir; aynı değer başka hücrelerde
        de geçebileceği için önerilen kullanım budur.
        """
        secilen = self.eslesenler(bul, yakin)
        if not secilen:
            sonuc.uyarilar.append(f"'{bul}' yazısı" + (f" '{yakin}' sütununda" if yakin else "") + " bulunamadı; değişiklik yapılmadı.")
            return
        degisen = set()
        for m, p in secilen:
            if m.e.dxftype() == "TEXT":
                m.e.dxf.text = yeni
                dxf_kayit.yazi_degisti(m.e)
            else:
                m.e.text = yeni
            degisen.add(id(m.e))
            b = bbox.extents([m.e])
            self.rev_isareti_ekle(*self._bos_yer_bul(b, p.olcek), p.olcek, rev_kodu)
            pay = 12 * p.olcek
            sonuc.degisiklikler.append(Degisiklik(
                p.ad, "yazı", f"'{bul}' → '{yeni}'" + (f" ({yakin})" if yakin else ""),
                (b.extmin.x - pay, b.extmin.y - pay, b.extmax.x + pay + 4 * p.olcek, b.extmax.y + pay)))
        diger = [m for m in self.metinler if bul in m.yazi and id(m.e) not in degisen]
        for m in diger:
            p = self.pafta_bul(m.x, m.y)
            sonuc.uyarilar.append(f"Kontrol edin: '{m.yazi}' değişmedi ({p.ad if p else 'pafta dışı'}).")
        self.metinler = self._metinleri_topla()

    # ---- AI planındaki işlemler ------------------------------------------------
    def yaziyi_yaz(self, m: Metin, yeni: str) -> str:
        """Yazının içeriğini değiştirir; MTEXT biçim kodları korunmaya çalışılır. Döner: uyarı ('' = sorun yok)."""
        e = m.e
        if e.dxftype() == "TEXT":
            e.dxf.text = yeni
            dxf_kayit.yazi_degisti(e)
            m.yazi = yeni
            return ""
        ham, duz = e.text, e.plain_text().strip()
        if duz and duz in ham:
            e.text = ham.replace(duz, yeni.replace("\n", "\\P"), 1)
        else:
            # Sadece değişen orta kısmı ham metinde değiştir (ortak baş ve son korunur).
            bas = 0
            while bas < min(len(duz), len(yeni)) and duz[bas] == yeni[bas]:
                bas += 1
            son = 0
            while son < min(len(duz), len(yeni)) - bas and duz[-1 - son] == yeni[-1 - son]:
                son += 1
            eski_orta, yeni_orta = duz[bas:len(duz) - son], yeni[bas:len(yeni) - son]
            if eski_orta and ham.count(eski_orta) == 1:
                e.text = ham.replace(eski_orta, yeni_orta)
            else:
                e.text = yeni.replace("\n", "\\P")
                m.yazi = yeni
                return "çok satırlı yazının biçimi (kalın/renk vb.) korunamadı"
        m.yazi = yeni
        return ""

    def isaretle(self, e, p: Pafta, rev_kodu: str, sonuc: Sonuc, tur: str, aciklama: str,
                 ucgen: bool = True) -> list:
        """Değişen varlığın yanına revizyon üçgeni koyar ve değişikliği kaydeder. Döner: üçgenin varlıkları (yoksa [])."""
        try:
            b = bbox.extents([e])
        except Exception:
            b = None
        if b is None or not b.has_data:
            sonuc.degisiklikler.append(Degisiklik(p.ad, tur, aciklama, (p.x0, p.y0, p.x1, p.y1)))
            return []
        ucgen_varliklari = self.rev_isareti_ekle(*self._bos_yer_bul(b, p.olcek), p.olcek, rev_kodu) if ucgen else []
        pay = 12 * p.olcek
        sonuc.degisiklikler.append(Degisiklik(
            p.ad, tur, aciklama,
            (b.extmin.x - pay, b.extmin.y - pay, b.extmax.x + pay + 4 * p.olcek, b.extmax.y + pay)))
        return ucgen_varliklari

    def satir_ekle(self, hucreler: list[tuple[Metin, str]], rev_kodu: str, sonuc: Sonuc, etiket: str = "") -> bool:
        """Bir tablo/liste satırını kopyalayarak altına yeni satır ekler. hucreler: (kopyalanacak yazı, yeni yazı).
        Yeni satır, kaynak satırın altındaki ilk boş satır yerine konur."""
        ref = hucreler[0][0]
        p = self.pafta_bul(ref.x, ref.y)
        if p is None:
            sonuc.uyarilar.append(f"{etiket}: satır eklenecek yazı bir paftada değil; eklenmedi.")
            return False
        satir_ys = {round(m.y, 3) for m, _ in hucreler}
        if max(satir_ys) - min(satir_ys) > 0.6 * ref.h:
            sonuc.uyarilar.append(f"{etiket}: kopyalanacak hücreler aynı satırda değil; yine de eklendi, kontrol edin.")
        x0 = min(m.x for m, _ in hucreler) - 2 * ref.h
        x1 = max(m.x for m, _ in hucreler) + 2 * ref.h
        # Satır aralığı: aynı sütundaki komşu satırlar
        araliklar = sorted(abs(m.y - ref.y) for m in self.metinler
                           if m is not ref and p.icinde(m.x, m.y) and abs(m.x - ref.x) < 3 * ref.h
                           and abs(m.h - ref.h) < 0.2 * ref.h and abs(m.y - ref.y) > 0.8 * ref.h)
        aralik = araliklar[0] if araliklar else 1.8 * ref.h

        def dolu(y: float) -> bool:
            return any(p.icinde(m.x, m.y) and x0 <= m.x <= x1 and abs(m.y - y) < 0.5 * ref.h for m in self.metinler)

        k = 1
        while dolu(ref.y - k * aralik) and k < 30:
            k += 1
        if k > 1:
            sonuc.uyarilar.append(f"{etiket}: hemen alttaki satır dolu; yeni satır {k} satır aşağıya kondu, "
                                  "yerini kontrol edin.")
        dy = -k * aralik
        self._engel_dizini()  # yeni yazılar eklenmeden önce kurulsun (kendileriyle çakışmasınlar)
        yeniler = [self._kopyala(m.e, dy, yeni) for m, yeni in hucreler]
        # Yeni yazılar mevcut bir çizgiye ya da öğeye (kutu kenarı, kalın bant) değiyor mu?
        carpisma = False
        for e in yeniler:
            try:
                b = bbox.extents([e])
            except Exception:
                continue
            if not b.has_data:
                continue
            kx, ky = 0.05 * (b.extmax.x - b.extmin.x), 0.1 * (b.extmax.y - b.extmin.y)
            kutu = (b.extmin.x + kx, b.extmin.y + ky, b.extmax.x - kx, b.extmax.y - ky)
            if any(_kesisir(kutu, en) for en in self._engeller(*kutu)):
                carpisma = True
        if carpisma:
            sonuc.uyarilar.append(f"{etiket}: yeni satır mevcut bir çizgi ya da yazıyla çakışıyor (yer yok); "
                                  "yerini DWG'de düzeltin.")
        if self._engel is not None:
            for e in yeniler:
                try:
                    b = bbox.extents([e])
                    self._engel["ek"].append((b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y))
                except Exception:
                    pass
        self.metinler = self._metinleri_topla()
        self.isaretle(yeniler[-1], p, rev_kodu, sonuc, "satır ekleme",
                      "Yeni satır: " + " ".join(y for _, y in hucreler))
        return True

    def yaziyi_sil(self, m: Metin, p: Pafta, rev_kodu: str, sonuc: Sonuc) -> None:
        try:
            b = bbox.extents([m.e])
        except Exception:
            b = None
        self.msp.delete_entity(m.e)
        self.metinler = [x for x in self.metinler if x is not m]
        if b is not None and b.has_data:
            self.rev_isareti_ekle(*self._bos_yer_bul(b, p.olcek), p.olcek, rev_kodu)
            pay = 12 * p.olcek
            bolge = (b.extmin.x - pay, b.extmin.y - pay, b.extmax.x + pay, b.extmax.y + pay)
        else:
            bolge = (p.x0, p.y0, p.x1, p.y1)
        sonuc.degisiklikler.append(Degisiklik(p.ad, "silme", f"'{m.yazi}' silindi", bolge))


def _sar(metin: str, genislik: float, olc, ayrac: str = " ") -> list[str]:
    """Metni, ölçülen genişliği 'genislik'i aşmayacak satırlara böler (ayraçtan; ayraç satır sonunda kalır)."""
    parcalar = metin.split(ayrac) if ayrac != " " else metin.split()
    satirlar, satir = [], ""
    for i, parca in enumerate(parcalar):
        ek = parca + (ayrac.rstrip() if ayrac != " " and i < len(parcalar) - 1 else "")
        aday = (satir + " " + ek).strip() if satir else ek
        if satir and olc(aday) > genislik:
            satirlar.append(satir)
            satir = ek
        else:
            satir = aday
    if satir:
        satirlar.append(satir)
    return satirlar or [""]


def pafta_numarasi(c: Cizim, p: Pafta) -> dict:
    """Antetteki PROJECT-SHEET ('01 - 03 / 04' -> bölüm 1, sayfa 3, toplam 4) ve seri numarası (grup)."""
    hucre, grup = [], ""
    for m in c.metinler:
        if not p.icinde(m.x, m.y):
            continue
        lx, ly = p.yerel(m.x, m.y)
        if abs(ly - SAYFA_NO_Y) < 1.5 and SAYFA_NO_X[0] <= lx <= SAYFA_NO_X[1]:
            hucre.append(m)
        elif not grup and abs(lx - SERI_NO_YERI[0]) < 8 and abs(ly - SERI_NO_YERI[1]) < 1.5:
            grup = m.yazi
    metin = " ".join(m.yazi for m in sorted(hucre, key=lambda m: m.x))
    s = re.search(r"(\d+)\s*-\s*(\d+)\s*/\s*(\d+)", metin)
    if not s:
        return {"grup": grup}
    return {"grup": grup, "bolum": int(s.group(1)), "sayfa": int(s.group(2)), "toplam": int(s.group(3))}


def _kesisir(a, b) -> bool:
    """a: (x0, y0, x1, y1) kutu. b: kutu ya da _engeller() kaydı ("kutu"/"parca", değer)."""
    if isinstance(b[0], str):
        tur, deger = b
        if tur == "parca":
            return _parca_kutuyu_keser(deger, a)
        b = deger
    return a[0] <= b[2] and a[2] >= b[0] and a[1] <= b[3] and a[3] >= b[1]


def _parca_kutuyu_keser(parca, kutu) -> bool:
    """Liang-Barsky: doğru parçası kutuya değiyor mu."""
    ax, ay, bx, by = parca
    x0, y0, x1, y1 = kutu
    dx, dy = bx - ax, by - ay
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
        if p == 0:
            if q < 0:
                return False
            continue
        r = q / p
        if p < 0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 > t1:
            return False
    return True
