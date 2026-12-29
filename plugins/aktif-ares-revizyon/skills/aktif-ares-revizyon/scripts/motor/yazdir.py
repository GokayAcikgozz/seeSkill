"""DWG paftalarını PDF'e basar (ARES gerekmeden).

ezdxf çizim motoru (Frontend) varlıkları çizgi ve dolgu yollarına çevirir; buradaki arka uç bu yolları
doğrudan PDF içerik akışına yazar. ezdxf'in kendi PDF arka ucu (PyMuPDF şekilleri) büyük paftalarda
dakikalar sürüyordu; doğrudan yazmak pafta başına birkaç saniye sürer ve dosya küçük kalır.

Her pafta bir sayfadır; sayfa boyutu antet bloğunun kâğıt ölçüsüdür (örneklerde A4 yatay). Yazılar
çizimdeki gibi eğri olarak basılır; üzerine görünmez bir yazı katmanı eklenir, böylece PDF'te arama
(Ctrl+F) yapılabilir ve yazılar programla okunabilir. Çok paftalı çizimlerde paftalar paralel süreçlerde
basılır.
"""
from __future__ import annotations

import os
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Callable

import numpy as np
import pymupdf

MM_PT = 72 / 25.4
FILIGRAN = "www.aktif.net"
FILIGRAN_RENK = (0.78, 0.78, 0.78)
FILIGRAN_ACI = 34.0  # derece, soldan sağa yükselen
MIN_CIZGI_MM = 0.09
ARAMA_FONTLARI = (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\tahoma.ttf")

Log = Callable[[str], None]


# ---- arka uç: ezdxf çizim komutları -> PDF içerik akışı ------------------------
def _arka_uc_sinifi():
    """BackendInterface'i ancak gerektiğinde içe aktarır (alt süreçlerde de)."""
    from ezdxf.addons.drawing.backend import BackendInterface

    class PdfAkisi(BackendInterface):
        def __init__(self, x0: float, y0: float, s: float, renkli: bool = False):
            self.x0, self.y0, self.s = x0, y0, s
            self.renkli = renkli
            self.parcalar: list[str] = ["1 J 1 j\n"]
            self._kalinlik = None
            self._cizgi_rengi = None
            self._dolgu_rengi = None
            self.gorseller: list[tuple[tuple[float, float, float, float], bytes]] = []
            self.olcek_kalinlik = 1.0
            self.min_kalinlik = MIN_CIZGI_MM

        # -- durum --
        def configure(self, config) -> None:
            self.olcek_kalinlik = config.lineweight_scaling or 1.0

        def enter_entity(self, entity, properties) -> None:
            pass

        def exit_entity(self, entity) -> None:
            pass

        def set_background(self, color) -> None:
            pass

        def clear(self) -> None:
            pass

        def finalize(self) -> None:
            pass

        def _rgb(self, renk: str) -> str:
            """Tek renkli baskı (monochrome.ctb gibi): renkli her şey siyah, gri tonlar gri kalır. Renkli (önizleme): çizimdeki
            renkler; beyaz zeminde okunsun diye açık renkler (sarı, camgöbeği...) koyulaştırılır."""
            r, g, b = int(renk[1:3], 16), int(renk[3:5], 16), int(renk[5:7], 16)
            if r == g == b and r < 250:
                return f"{r / 255:.3g}"
            if not self.renkli or r == g == b:
                return "0"
            parlaklik = (0.299 * r + 0.587 * g + 0.114 * b) / 255
            k = min(1.0, 0.5 / parlaklik) if parlaklik > 0.5 else 1.0
            return f"{r * k / 255:.3g} {g * k / 255:.3g} {b * k / 255:.3g}"

        def _kalem(self, p) -> None:
            w = max(p.lineweight, self.min_kalinlik) * MM_PT * self.olcek_kalinlik
            if w != self._kalinlik:
                self._kalinlik = w
                self.parcalar.append(f"{w:.2f} w\n")
            renk = self._rgb(p.color)
            if renk != self._cizgi_rengi:
                self._cizgi_rengi = renk
                self.parcalar.append(renk + (" G\n" if " " not in renk else " RG\n"))

        def _firca(self, p) -> None:
            renk = self._rgb(p.color)
            if renk != self._dolgu_rengi:
                self._dolgu_rengi = renk
                self.parcalar.append(renk + (" g\n" if " " not in renk else " rg\n"))

        def _xy(self, x: float, y: float) -> str:
            return f"{(x - self.x0) * self.s:.2f} {(y - self.y0) * self.s:.2f}"

        # -- çizim --
        def draw_point(self, pos, properties) -> None:
            self._kalem(properties)
            n = self._xy(pos.x, pos.y)
            self.parcalar.append(f"{n} m {n} l S\n")

        def draw_line(self, start, end, properties) -> None:
            self._kalem(properties)
            self.parcalar.append(f"{self._xy(start.x, start.y)} m {self._xy(end.x, end.y)} l S\n")

        def draw_solid_lines(self, lines, properties) -> None:
            self._kalem(properties)
            ek = self.parcalar.append
            for a, b in lines:
                ek(f"{self._xy(a.x, a.y)} m {self._xy(b.x, b.y)} l\n")
            ek("S\n")

        def _yol(self, path, kapat: bool) -> None:
            v = path.np_vertices()
            if len(v) == 0:
                return
            v = (v - (self.x0, self.y0)) * self.s
            k = [f"{x:.2f} {y:.2f}" for x, y in v.tolist()]
            out = [k[0] + " m"]
            i = 1
            for kod in path.command_codes():
                if kod == 1:  # LINE_TO
                    out.append(k[i] + " l")
                    i += 1
                elif kod == 3:  # CURVE4_TO: ctrl1, ctrl2, end
                    out.append(f"{k[i]} {k[i + 1]} {k[i + 2]} c")
                    i += 3
                elif kod == 2:  # CURVE3_TO: ctrl, end -> kübik
                    (ax, ay), (cx, cy), (bx, by) = v[i - 1], v[i], v[i + 1]
                    c1 = (ax + 2 / 3 * (cx - ax), ay + 2 / 3 * (cy - ay))
                    c2 = (bx + 2 / 3 * (cx - bx), by + 2 / 3 * (cy - by))
                    out.append(f"{c1[0]:.2f} {c1[1]:.2f} {c2[0]:.2f} {c2[1]:.2f} {k[i + 1]} c")
                    i += 2
                elif kod == 4:  # MOVE_TO
                    if kapat:
                        out.append("h")
                    out.append(k[i] + " m")
                    i += 1
            if kapat:
                out.append("h")
            self.parcalar.append(" ".join(out) + "\n")

        def draw_path(self, path, properties) -> None:
            if len(path) == 0:
                return
            self._kalem(properties)
            self._yol(path, False)
            self.parcalar.append("S\n")

        def draw_filled_paths(self, paths, properties) -> None:
            self._firca(properties)
            bos = True
            for p in paths:
                if len(p):
                    self._yol(p, True)
                    bos = False
            if not bos:
                self.parcalar.append("f*\n")

        def draw_filled_polygon(self, points, properties) -> None:
            v = points.np_vertices() if hasattr(points, "np_vertices") else np.array(points.to_list())
            if len(v) < 3:
                return
            self._firca(properties)
            v = (v - (self.x0, self.y0)) * self.s
            k = [f"{x:.2f} {y:.2f}" for x, y in v.tolist()]
            self.parcalar.append(k[0] + " m " + " ".join(n + " l" for n in k[1:]) + " h f\n")

        def draw_image(self, image_data, properties) -> None:
            try:
                from PIL import Image
                import io

                h, w = image_data.image.shape[:2]
                koseler = list(image_data.transform.transform_vertices([(0, 0), (w, 0), (w, h), (0, h)]))
                xs = [(p.x - self.x0) * self.s for p in koseler]
                ys = [(p.y - self.y0) * self.s for p in koseler]
                resim = Image.fromarray(image_data.image, mode="RGBA")
                if image_data.transform.determinant() > 0:
                    resim = resim.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
                tampon = io.BytesIO()
                resim.save(tampon, format="PNG")
                self.gorseller.append(((min(xs), min(ys), max(xs), max(ys)), tampon.getvalue()))
            except Exception:
                pass  # görüntü basılamazsa pafta yine basılır

    return PdfAkisi


# ---- pafta seçimi ve basma -----------------------------------------------------
def _ayar(birim_mm: float):
    """birim_mm: bir çizim biriminin kâğıttaki karşılığı (mm). Eğriler kâğıtta 0.02 mm hassasiyetle
    düzleştirilir; ezdxf'in varsayılanı (0.01 çizim birimi) büyük ölçekli paftalarda gereksiz yere
    binlerce nokta üretiyordu."""
    from ezdxf.addons.drawing.config import (BackgroundPolicy, ColorPolicy, Configuration, LineweightPolicy)

    return Configuration(background_policy=BackgroundPolicy.WHITE, color_policy=ColorPolicy.COLOR,
                         lineweight_policy=LineweightPolicy.ABSOLUTE,
                         max_flattening_distance=0.02 / birim_mm, circle_approximation_count=64)


def temsil_noktasi(e) -> tuple[float, float] | None:
    """Varlığın hangi paftada olduğunu belirlemek için ucuz bir nokta (ekleme noktası, başlangıç, merkez)."""
    t = e.dxftype()
    try:
        if t == "LINE":
            n = e.dxf.start
        elif t in ("CIRCLE", "ARC", "ELLIPSE"):
            n = e.dxf.center
        elif t in ("TEXT", "MTEXT", "INSERT", "ATTRIB"):
            n = e.dxf.insert
        elif t == "LWPOLYLINE":
            x, y = next(iter(e.get_points("xy")))
            return x, y
        elif t == "DIMENSION":
            n = e.dxf.defpoint
        else:
            from ezdxf import bbox

            b = bbox.extents([e], fast=True)
            if not b.has_data:
                return None
            return (b.extmin.x + b.extmax.x) / 2, (b.extmin.y + b.extmax.y) / 2
        return n.x, n.y
    except Exception:
        return None


def pafta_varliklari(msp, paftalar) -> list[list]:
    """Model alanındaki her varlığı, temsil noktasının düştüğü paftaya atar. Nokta hiçbir paftada değilse
    (ör. ekleme noktası paftanın dışında olan antet bloğu) sınır kutusunun merkezine bakılır."""
    from ezdxf import bbox

    def bul(x, y):
        for i, p in enumerate(paftalar):
            if p.x0 <= x <= p.x1 and p.y0 <= y <= p.y1:
                return i
        return None

    gruplar: list[list] = [[] for _ in paftalar]
    for e in msp:
        n = temsil_noktasi(e)
        i = bul(*n) if n else None
        if i is None:
            try:
                b = bbox.extents([e], fast=True)
            except Exception:
                continue
            if not b.has_data:
                continue
            i = bul((b.extmin.x + b.extmax.x) / 2, (b.extmin.y + b.extmax.y) / 2)
        if i is not None:
            gruplar[i].append(e)
    return gruplar


def _akisi_ciz(doc, varliklar, x0: float, y0: float, s: float, renkli: bool = False):
    from ezdxf.addons.drawing import Frontend, RenderContext

    sinif = _arka_uc_sinifi()
    arka = sinif(x0, y0, s, renkli)
    Frontend(RenderContext(doc), arka, config=_ayar(s / MM_PT)).draw_entities(varliklar)
    return arka


def _arama_yazilari(varliklar, x0: float, y0: float, s: float) -> list[tuple]:
    """Görünmez yazı katmanı için (x, y, yükseklik, açı, yazı); sayfa koordinatında (pt, y yukarı)."""
    sonuc = []
    for e in varliklar:
        t = e.dxftype()
        try:
            if t == "TEXT":
                yazi, h, aci = e.dxf.text, e.dxf.height, e.dxf.rotation
                if e.dxf.halign in (1, 2, 4) or e.dxf.valign != 0:
                    from ezdxf import bbox

                    b = bbox.extents([e], fast=True)
                    if not b.has_data:
                        continue
                    if abs(aci) < 1e-6:
                        x, y = b.extmin.x, b.extmin.y
                    else:
                        x, y = b.extmax.x, b.extmin.y
                else:
                    x, y = e.dxf.insert.x, e.dxf.insert.y
            elif t == "MTEXT":
                yazi, h, aci = e.plain_text(), e.dxf.char_height, e.get_rotation()
                from ezdxf import bbox

                b = bbox.extents([e], fast=True)
                if not b.has_data:
                    continue
                x, y = b.extmin.x, b.extmax.y - h
            else:
                continue
        except Exception:
            continue
        for i, satir in enumerate(str(yazi).splitlines()):
            if satir.strip():
                sonuc.append(((x - x0) * s, (y - y0 - i * h * 1.6) * s, h * s, aci, satir.strip()))
    return sonuc


def _pafta_bas(doc, varliklar, kutu, kagit_mm, hafif: bool = False, renkli: bool = False) -> dict:
    x0, y0, x1, y1 = kutu
    gen_pt, yuk_pt = kagit_mm[0] * MM_PT, kagit_mm[1] * MM_PT
    s = min(gen_pt / (x1 - x0), yuk_pt / (y1 - y0))
    arka = _akisi_ciz(doc, varliklar, x0, y0, s, renkli)
    return {"akis": "".join(arka.parcalar).encode("latin-1", "replace"), "gorseller": arka.gorseller,
            "yazilar": [] if hafif else _arama_yazilari(varliklar, x0, y0, s), "boyut": (gen_pt, yuk_pt)}


# ---- alt süreç ---------------------------------------------------------------
_ISCI: dict = {}


def _isci_baslat(dxf_yolu: str, hafif: bool = False) -> None:
    import ezdxf

    from .ares import Cizim

    doc = ezdxf.readfile(dxf_yolu)
    c = Cizim(doc)
    _ISCI.update(doc=doc, paftalar=c.paftalar, gruplar=pafta_varliklari(c.msp, c.paftalar), hafif=hafif)


def _isci_bas(i: int) -> dict:
    p = _ISCI["paftalar"][i]
    return _pafta_bas(_ISCI["doc"], _ISCI["gruplar"][i], (p.x0, p.y0, p.x1, p.y1), kagit_boyutu(p), _ISCI["hafif"])


# ---- dışa açık -----------------------------------------------------------------
def kagit_boyutu(p) -> tuple[float, float]:
    """Antet bloğunun kâğıt ölçüsü (mm); standart A boyutlarına yuvarlanır."""
    g, y = (p.x1 - p.x0) / p.olcek, (p.y1 - p.y0) / p.olcek
    for a, b in ((297, 210), (420, 297), (594, 420), (841, 594), (210, 148)):
        for gg, yy in ((a, b), (b, a)):
            if abs(g - gg) < 0.03 * gg and abs(y - yy) < 0.03 * yy:
                return float(gg), float(yy)
    return g, y


ISCI_BELLEK_GB = 0.5  # bir basma işleminin yaklaşık bellek ihtiyacı (yoğun pafta, 20 MB DXF)


def _bos_bellek_gb() -> float:
    try:
        import ctypes
        from ctypes import wintypes

        class Durum(ctypes.Structure):
            _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD)] + \
                       [(ad, ctypes.c_ulonglong) for ad in ("toplam", "bos", "a", "b", "c", "d", "e")]

        d = Durum()
        d.dwLength = ctypes.sizeof(d)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(d)):
            return d.bos / 1e9
    except Exception:
        pass
    return 4.0


def es_zamanli_sayisi(pafta_sayisi: int, dxf_mb: float = 20.0) -> int:
    """Paralel basma işlemi sayısı: işlemci sayısı, boş bellek ve pafta sayısıyla sınırlı."""
    bellek = max(1, int(_bos_bellek_gb() / (ISCI_BELLEK_GB * max(1.0, dxf_mb / 20.0))))
    return max(1, min(pafta_sayisi, (os.cpu_count() or 2) - 1, 6, bellek))


def pdf_bas(dxf_yolu: Path, hedef: Path, sira: list[int] | None = None, log: Log = print,
            es_zamanli: int | None = None, cizim=None, hafif: bool = False, filigran: str = FILIGRAN) -> Path:
    """DXF'teki paftaları PDF'e basar.

    sira: basılacak paftaların Cizim.paftalar içindeki indisleri, sayfa sırasıyla (varsayılan: sayfa_sirasi()).
    cizim: önceden okunmuş Cizim (tek süreçte basarken tekrar okumamak için).
    hafif: iç kullanım (sayfa eşleme, rapor görüntüleri) için; aranabilir yazı katmanı ve yazı tipi gömme yok,
    daha hızlı ve küçük. Teslim edilecek bir PDF için kullanılmaz.
    filigran: sayfalara çapraz yazılan yazı ("" = filigransız).
    """
    import ezdxf

    from .ares import Cizim

    t = time.time()
    if cizim is None:
        cizim = Cizim(ezdxf.readfile(dxf_yolu))
    if sira is None:
        sira = sayfa_sirasi(cizim)
    es = es_zamanli if es_zamanli is not None else es_zamanli_sayisi(len(sira), Path(dxf_yolu).stat().st_size / 1e6)
    log(f"{len(sira)} pafta PDF'e basılıyor" + (f" ({es} paralel işlem)" if es > 1 else "") + "...")
    sonuclar: dict[int, dict] = {}
    if es > 1 and len(sira) > 2:
        try:
            with ProcessPoolExecutor(es, initializer=_isci_baslat, initargs=(str(dxf_yolu), hafif)) as havuz:
                for n, (i, r) in enumerate(zip(sira, havuz.map(_isci_bas, sira)), 1):
                    sonuclar[i] = r
                    if n % 5 == 0 or n == len(sira):
                        log(f"  {n}/{len(sira)} pafta basıldı")
        except Exception as e:  # paralel çalışma kurulamazsa tek süreçte devam
            log(f"  paralel basma kullanılamadı ({e}); tek tek basılıyor...")
            sonuclar.clear()
    if not sonuclar:
        gruplar = pafta_varliklari(cizim.msp, cizim.paftalar)
        for n, i in enumerate(sira, 1):
            p = cizim.paftalar[i]
            sonuclar[i] = _pafta_bas(cizim.doc, gruplar[i], (p.x0, p.y0, p.x1, p.y1), kagit_boyutu(p), hafif)
            if n % 5 == 0 or n == len(sira):
                log(f"  {n}/{len(sira)} pafta basıldı")
    pdf = pymupdf.open()
    font = None if hafif else next((f for f in ARAMA_FONTLARI if Path(f).exists()), None)
    for i in sira:
        _sayfa_ekle(pdf, sonuclar[i], font, filigran)
    if font:
        pdf.subset_fonts()
    hedef.parent.mkdir(parents=True, exist_ok=True)
    pdf.save(hedef, garbage=3, deflate=True)
    log(f"PDF hazır ({len(sira)} sayfa, {hedef.stat().st_size / 1e6:.1f} MB, {time.time() - t:.0f} sn): {hedef.name}")
    return hedef


def pafta_png(cizim, i: int, hedef: Path, dpi: int = 150, bolgeler: list[tuple] | None = None, renkli: bool = True) -> Path:
    """Bellekteki çizimin bir paftasını PNG'ye basar (önizleme; kaydetmeden). bolgeler: dünya koordinatında kutular
    (x0, y0, x1, y1); verilirse değişen yerler yarı saydam yeşil çerçeveyle işaretlenir. renkli: çizimdeki renklerle (renk
    değişiklikleri görünsün); teslim PDF'i gibi tek renk için False."""
    p = cizim.paftalar[i]
    varliklar = pafta_varliklari(cizim.msp, [p])[0]
    r = _pafta_bas(cizim.doc, varliklar, (p.x0, p.y0, p.x1, p.y1), kagit_boyutu(p), hafif=True, renkli=renkli)
    pdf = pymupdf.open()
    _sayfa_ekle(pdf, r, None)
    sayfa = pdf[0]
    if bolgeler:
        gen, yuk = r["boyut"]
        s = min(gen / (p.x1 - p.x0), yuk / (p.y1 - p.y0))
        for x0, y0, x1, y1 in bolgeler:
            kutu = pymupdf.Rect((x0 - p.x0) * s, yuk - (y1 - p.y0) * s, (x1 - p.x0) * s, yuk - (y0 - p.y0) * s) & sayfa.rect
            if not kutu.is_empty:
                sayfa.draw_rect(kutu, color=(0, 0.68, 0.26), fill=(0, 0.68, 0.26), fill_opacity=0.08, width=1.2)
    hedef.parent.mkdir(parents=True, exist_ok=True)
    sayfa.get_pixmap(dpi=dpi, annots=False).save(hedef)
    pdf.save(hedef.with_suffix(".pdf"))  # yakınlaştırınca net kesit için (vektör)
    pdf.close()
    return hedef


def pdf_kesit(pdf_yolu: Path, kesir: tuple[float, float, float, float], genislik_px: int) -> bytes:
    """pafta_png'nin yazdığı PDF'ten bir bölge (kesir: sol, üst, sağ, alt; 0..1), genislik_px genişliğinde PNG."""
    with pymupdf.open(pdf_yolu) as d:
        r = d[0].rect
        f0, f1, f2, f3 = (max(0.0, min(1.0, float(v))) for v in kesir)
        klip = pymupdf.Rect(r.x0 + f0 * r.width, r.y0 + f1 * r.height, r.x0 + f2 * r.width, r.y0 + f3 * r.height)
        olcek = max(0.5, min(40.0, genislik_px / max(klip.width, 1e-6)))
        return d[0].get_pixmap(matrix=pymupdf.Matrix(olcek, olcek), clip=klip, annots=False).tobytes("png")


def _sayfa_ekle(pdf, r: dict, font: str | None, filigran: str = FILIGRAN) -> None:
    gen, yuk = r["boyut"]
    sayfa = pdf.new_page(width=gen, height=yuk)
    xref = pdf.get_new_xref()
    pdf.update_object(xref, "<<>>")
    pdf.update_stream(xref, r["akis"], compress=True)
    pdf.xref_set_key(sayfa.xref, "Contents", f"{xref} 0 R")
    for (x0, y0, x1, y1), png in r["gorseller"]:
        sayfa.insert_image(pymupdf.Rect(x0, yuk - y1, x1, yuk - y0), stream=png, keep_proportion=False)
    if filigran:
        _filigran(sayfa, filigran)
    _arama_katmani(sayfa, r["yazilar"], font)


def _filigran(sayfa, yazi: str) -> None:
    """Şirket PDF'lerindeki gibi çapraz, ince çizgili yazı (varsayılan 'www.aktif.net'); uzun yazı sayfaya sığacak boya iner."""
    r = sayfa.rect
    boy = r.width * 0.09
    uzunluk = pymupdf.get_text_length(yazi, fontname="helv", fontsize=boy)
    if uzunluk > 0.8 * r.width:
        boy *= 0.8 * r.width / uzunluk
        uzunluk = 0.8 * r.width
    merkez = pymupdf.Point(r.width * 0.5, r.height * 0.47)
    sayfa.insert_text(pymupdf.Point(merkez.x - uzunluk / 2, merkez.y + boy * 0.35), yazi, fontsize=boy,
                      fontname="helv", render_mode=1, color=FILIGRAN_RENK, border_width=0.4 / boy,
                      morph=(merkez, pymupdf.Matrix(-FILIGRAN_ACI)))


def _arama_katmani(sayfa, yazilar: list[tuple], font: str | None) -> None:
    """Basılan yazıların üstüne görünmez yazı koyar (PDF'te arama ve metin çıkarma için)."""
    if not yazilar:
        return
    yuk = sayfa.rect.height
    tw = pymupdf.TextWriter(sayfa.rect)
    # Latin-1 yazılarda gömülmeyen Helvetica (tire gibi karakterler aramada doğru çıkar), Türkçe karakterli
    # yazılarda gömülü TrueType yazı tipi.
    helv = pymupdf.Font("helv")
    ttf = pymupdf.Font(fontfile=font) if font else helv
    for x, y, h, aci, yazi in yazilar:
        boy = max(h / 0.72, 1.0)
        nokta = pymupdf.Point(x, yuk - y)
        yazi_font = helv if all(ord(k) < 256 for k in yazi) else ttf
        try:
            if abs(aci) < 0.5:
                tw.append(nokta, yazi, font=yazi_font, fontsize=boy)
            else:
                tek = pymupdf.TextWriter(sayfa.rect)
                tek.append(nokta, yazi, font=yazi_font, fontsize=boy)
                tek.write_text(sayfa, morph=(nokta, pymupdf.Matrix(-aci)), render_mode=3)
        except Exception:
            continue
    tw.write_text(sayfa, render_mode=3)


def pafta_gruplari(cizim) -> list[list[int]]:
    """Paftaları antetteki PROJECT-SHEET alanına ('01 - 03 / 04') ve seri numarasına göre gruplar.

    Aynı seri numarası ve toplamı taşıyan, sayfa numaraları tekrarlanmayan paftalar bir gruptur (ör. kapak,
    malzeme listesi, tek hat). Gruplar çizimde ilk göründükleri sırayla, grup içindeki paftalar sayfa numarasıyla
    sıralı döner (Cizim.paftalar indisleri).
    """
    from .ares import pafta_numarasi

    gruplar: list[dict] = []
    for i, p in enumerate(cizim.paftalar):
        b = pafta_numarasi(cizim, p)
        anahtar, no = (b.get("grup", ""), b.get("toplam")), b.get("sayfa")
        g = next((g for g in gruplar if g["anahtar"] == anahtar and no not in g["nolar"]
                  and len(g["uyeler"]) < (anahtar[1] or 1)), None) if no else None
        if g is None:
            g = {"anahtar": anahtar, "nolar": set(), "uyeler": [], "ilk": p.sira}
            gruplar.append(g)
        g["nolar"].add(no)
        g["uyeler"].append((no or 0, p.sira, i))
        g["ilk"] = min(g["ilk"], p.sira)
    gruplar.sort(key=lambda g: g["ilk"])
    return [[i for _, _, i in sorted(g["uyeler"])] for g in gruplar]


def sayfa_sirasi(cizim) -> list[int]:
    """PDF sayfa sırası (Cizim.paftalar indisleri), müşterinin PDF'i yokken kullanılır: pafta_gruplari sırası."""
    return [i for g in pafta_gruplari(cizim) for i in g]
