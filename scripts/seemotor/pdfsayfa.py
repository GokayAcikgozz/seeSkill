"""SEE'den basılmış proje PDF'i: sayfa geometrisi SEE koordinatıyla (mm, orijin sol alt), yazılar, ızgaralı görüntü,
sayfaya vektör işaret çizimi.

SEE PDF'i kâğıdı 1:1 basar (A3 yatay = 420 x 297 mm); bu yüzden PDF puanı * 25,4/72 = SEE mm, y ekseni ters.
PDF başka ölçekte basılmışsa (ör. A3 çizim A4'e sığdırılmış) koordinatlar o oranda kayar: `olcek` uyarısı verilir.

pymupdf'te üç koordinat düzeni var; burada hep şunlar kullanılır:
- "görünen" (visible): döndürme uygulanmış sayfa, puan, orijin sol üst (pdf_yorumlar'daki not kutuları da böyle)
- "SEE mm": görünen düzenin mm'si, y aşağıdan yukarı
Döndürülmüş sayfaya çizerken görünen nokta `page.derotation_matrix` ile döndürülmemiş düzene çevrilir.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont

K = 25.4 / 72  # puan -> mm
STANDART = {"A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594), "A0": (1189, 841)}


def yazi_tipi_dosyasi() -> str | None:
    """Türkçe harfleri olan bir TTF (PDF'e yazı ve görüntü için). ChatGPT (Linux): matplotlib'in DejaVuSans'ı."""
    adaylar = []
    try:
        import matplotlib

        adaylar.append(Path(matplotlib.get_data_path()) / "fonts" / "ttf" / "DejaVuSans.ttf")
    except Exception:  # noqa: BLE001
        pass
    adaylar += [Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), Path("/usr/share/fonts/dejavu/DejaVuSans.ttf"),
                Path(r"C:\Windows\Fonts\arial.ttf"), Path(r"C:\Windows\Fonts\segoeui.ttf")]
    for a in adaylar:
        if a.exists():
            return str(a)
    return None


_TTF = yazi_tipi_dosyasi()


def pil_yazi(boyut: int):
    if _TTF:
        try:
            return ImageFont.truetype(_TTF, boyut)
        except OSError:
            pass
    return ImageFont.load_default()


@dataclass
class Yazi:
    metin: str
    kutu: tuple[float, float, float, float]  # SEE mm: x0, y0 (alt), x1, y1 (üst)

    @property
    def merkez(self) -> tuple[float, float]:
        return (self.kutu[0] + self.kutu[2]) / 2, (self.kutu[1] + self.kutu[3]) / 2


class Sayfa:
    def __init__(self, page: pymupdf.Page, no: int):
        self.page = page
        self.no = no
        r = page.rect  # görünen
        self.w_pt, self.h_pt = r.width, r.height
        self.w, self.h = self.w_pt * K, self.h_pt * K

    # ---- dönüşümler
    def mm(self, xv: float, yv: float) -> tuple[float, float]:
        """görünen puan -> SEE mm"""
        return xv * K, self.h - yv * K

    def pt(self, x: float, y: float) -> tuple[float, float]:
        """SEE mm -> görünen puan"""
        return x / K, (self.h - y) / K

    def kutu_mm(self, r) -> tuple[float, float, float, float]:
        x0, y1 = self.mm(r[0], r[1])
        x1, y0 = self.mm(r[2], r[3])
        return round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)

    def kutu_pt(self, k) -> pymupdf.Rect:
        x0, y0 = self.pt(k[0], k[3])
        x1, y1 = self.pt(k[2], k[1])
        return pymupdf.Rect(x0, y0, x1, y1)

    def kagit(self) -> str:
        for ad, (w, h) in STANDART.items():
            if abs(self.w - w) < 3 and abs(self.h - h) < 3 or abs(self.w - h) < 3 and abs(self.h - w) < 3:
                return ad
        return f"{self.w:.0f}x{self.h:.0f} mm"

    # ---- yazılar
    def yazilar(self) -> list[Yazi]:
        """Satır satır yazılar (SEE mm). Yazılar PDF'te gerçek metin olmalı (SEE'nin PDF'i öyle basar)."""
        mat = self.page.rotation_matrix
        sonuc = []
        for blok in self.page.get_text("dict")["blocks"]:
            for satir in blok.get("lines", []):
                metin = "".join(s["text"] for s in satir["spans"]).strip()
                if not metin:
                    continue
                r = pymupdf.Rect(satir["bbox"]) * mat
                sonuc.append(Yazi(metin, self.kutu_mm(r)))
        return sonuc

    def ara(self, metin: str, tam: bool = False) -> list[tuple[float, float, float, float]]:
        """Sayfada metni arar; bulunan her yerin SEE mm kutusu. tam=True: satırın tamamı eşit olmalı."""
        aranan = metin.strip()
        if not aranan:
            return []
        if tam:
            return [y.kutu for y in self.yazilar() if y.metin.strip() == aranan]
        mat = self.page.rotation_matrix
        return [self.kutu_mm(pymupdf.Rect(q.rect) * mat) for q in self.page.search_for(aranan, quads=True)]

    # ---- görüntü
    def goruntu(self, hedef: Path, bolge: tuple[float, float, float, float] | None = None, genislik_px: int = 2200,
                cizim=None, annots: bool = True) -> Path:
        """mm ızgaralı PNG. bolge: SEE mm (x0, y0, x1, y1); verilmezse tüm sayfa. cizim(d, px): PIL çizimi (px(x,y) =
        SEE mm -> piksel)."""
        x0, y0, x1, y1 = bolge or (0.0, 0.0, self.w, self.h)
        x0, y0, x1, y1 = max(0.0, x0), max(0.0, y0), min(self.w, x1), min(self.h, y1)
        if x1 - x0 < 1 or y1 - y0 < 1:
            sys.exit(f"HATA: bölge sayfanın dışında (sayfa {self.w:.0f} x {self.h:.0f} mm).")
        dpi = int(max(40, min(600, genislik_px / ((x1 - x0) / 25.4))))
        klip = self.kutu_pt((x0, y0, x1, y1))
        pix = self.page.get_pixmap(dpi=dpi, clip=klip, annots=annots)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        sx, sy = pix.width / (x1 - x0), pix.height / (y1 - y0)

        def px(x: float, y: float) -> tuple[float, float]:
            return (x - x0) * sx, (y1 - y) * sy

        d = ImageDraw.Draw(img, "RGBA")
        en = x1 - x0
        ince, kalin = (10, 50) if en > 150 else ((5, 25) if en > 40 else (1, 5))
        yazi = pil_yazi(max(11, int(pix.width / 130)))
        v = int(x0 // ince) * ince
        while v <= x1:
            k = v % kalin == 0
            d.line([px(v, y0), px(v, y1)], fill=(40, 120, 255, 170 if k else 70), width=2 if k else 1)
            if k:
                for yy in (y0, y1):
                    p = px(v, yy)
                    d.text((p[0] + 3, p[1] - (yazi.size + 4 if yy == y0 else -2)), f"{v:g}", fill=(20, 70, 230), font=yazi)
            v += ince
        v = int(y0 // ince) * ince
        while v <= y1:
            k = v % kalin == 0
            d.line([px(x0, v), px(x1, v)], fill=(40, 120, 255, 170 if k else 70), width=2 if k else 1)
            if k:
                for xx in (x0, x1):
                    p = px(xx, v)
                    d.text((p[0] + (3 if xx == x0 else -yazi.size * 2.6), p[1] - yazi.size - 2), f"{v:g}",
                           fill=(20, 70, 230), font=yazi)
            v += ince
        if cizim:
            cizim(d, px)
        hedef = Path(hedef)
        hedef.parent.mkdir(parents=True, exist_ok=True)
        img.save(hedef)
        return hedef


class Proje:
    def __init__(self, yol: Path):
        self.yol = Path(yol)
        try:
            self.doc = pymupdf.open(self.yol)
        except Exception as e:  # noqa: BLE001
            sys.exit(f"HATA: {self.yol.name} PDF olarak açılamadı ({e}).")

    def __len__(self) -> int:
        return len(self.doc)

    def sayfa(self, no: int) -> Sayfa:
        if not 1 <= no <= len(self.doc):
            sys.exit(f"HATA: PDF'te {no}. sayfa yok (PDF {len(self.doc)} sayfa).")
        return Sayfa(self.doc[no - 1], no)


# ---------------------------------------------------------------------------- PDF'e vektör işaret çizimi
class Kalem:
    """Bir PDF sayfasına SEE mm ile vektör işaret çizer (görünen düzende; döndürülmüş sayfada da doğru)."""

    def __init__(self, page: pymupdf.Page):
        self.page = page
        self.s = Sayfa(page, 0)
        self.der = page.derotation_matrix
        self.dolu: list[tuple[float, float, float, float]] = []  # konmuş etiketler (çakışmasın)
        self.font = "dejavu"
        if _TTF:
            try:
                page.insert_font(fontname=self.font, fontfile=_TTF)
            except Exception:  # noqa: BLE001
                self.font = "helv"
        else:
            self.font = "helv"

    def _p(self, x: float, y: float) -> pymupdf.Point:
        return pymupdf.Point(*self.s.pt(x, y)) * self.der

    def cizgi(self, noktalar, renk=(0.85, 0, 0), kalinlik=0.8, kesik: str | None = None) -> None:
        sh = self.page.new_shape()
        for a, b in zip(noktalar, noktalar[1:]):
            sh.draw_line(self._p(*a), self._p(*b))
        sh.finish(color=renk, width=kalinlik, dashes=kesik, closePath=False)
        sh.commit()

    def kutu(self, k, renk=(0.85, 0, 0), kalinlik=0.9, kesik: str | None = None, dolgu=None, opak: float = 1) -> None:
        x0, y0, x1, y1 = k
        sh = self.page.new_shape()
        sh.draw_polyline([self._p(x0, y0), self._p(x1, y0), self._p(x1, y1), self._p(x0, y1), self._p(x0, y0)])
        sh.finish(color=renk, width=kalinlik, dashes=kesik, fill=dolgu, fill_opacity=opak, closePath=True)
        sh.commit()

    def daire(self, x: float, y: float, r: float, renk=(0.85, 0, 0), dolgu=None) -> None:
        sh = self.page.new_shape()
        sh.draw_circle(self._p(x, y), r / K)
        sh.finish(color=renk, fill=dolgu, width=0.8)
        sh.commit()

    def carpi(self, k, renk=(0.85, 0, 0)) -> None:
        x0, y0, x1, y1 = k
        self.cizgi([(x0, y0), (x1, y1)], renk, 1.2)
        self.cizgi([(x0, y1), (x1, y0)], renk, 1.2)

    def yazi(self, x: float, y: float, metin: str, boy_mm: float = 2.5, renk=(0.85, 0, 0)) -> None:
        """Sol alt köşesi (x, y) olan tek satır yazı."""
        self.page.insert_text(self._p(x, y), metin, fontname=self.font, fontsize=boy_mm / K, color=renk,
                              rotate=self.page.rotation)

    def etiket(self, x: float, y: float, metin: str, boy_mm: float = 2.5, renk=(0.85, 0, 0)) -> None:
        """Beyaz zeminli kutulu etiket (sol alt köşe x, y)."""
        try:
            f = pymupdf.Font(fontfile=_TTF) if _TTF and self.font != "helv" else pymupdf.Font("helv")
            gen = f.text_length(metin, fontsize=boy_mm / K) * K
        except Exception:  # noqa: BLE001
            gen = len(metin) * boy_mm * 0.6
        def cakisir(k):
            return any(k[0] < d[2] and d[0] < k[2] and k[1] < d[3] and d[1] < k[3] for d in self.dolu)

        k = (x - 0.8, y - 0.8, x + gen + 0.8, y + boy_mm + 0.6)
        for _ in range(12):  # üst üste binmesin: aşağı kaydır
            if not cakisir(k):
                break
            y -= boy_mm + 1.6
            k = (x - 0.8, y - 0.8, x + gen + 0.8, y + boy_mm + 0.6)
        self.dolu.append(k)
        self.kutu(k, renk, 0.6, dolgu=(1, 1, 1), opak=0.9)
        self.yazi(x, y + 0.1, metin, boy_mm, renk)
