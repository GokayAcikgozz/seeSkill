"""Müşterinin PDF üzerine düştüğü notları çıkarır ve yorum Excel'ini yazar/okur.

Çıktı: her not için sayfa, konum, yazar, metin ve notun düştüğü şema kesitinin
görüntüsü. Excel'deki Tür / Önerilen işlem / Cevap sütunları AI adımı ya da
personel tarafından doldurulur; ARES değişikliği satırlarındaki Bul / Yeni / Yakın
sütunları revizyon uygulanırken talep olarak okunur.
"""
from __future__ import annotations

import io
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pymupdf
from openpyxl import Workbook, load_workbook
from openpyxl.drawing.image import Image as XlImage
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from PIL import Image, ImageDraw, ImageFont

TURLER = ["SEE değişikliği", "Metin cevap", "Soru / belirsiz"]

# Sadece "işaret" niteliğindeki notlar; bağlantı, form alanı vb. atlanır.
NOT_TURLERI = {
    "Text", "FreeText", "Highlight", "Underline", "StrikeOut", "Squiggly",
    "Square", "Circle", "Line", "Polygon", "PolyLine", "Ink", "Caret", "Stamp",
}
KESIT_GENISLIK, KESIT_YUKSEKLIK = 320, 200  # PDF puanı (1/72 inç)

DURUMLAR = ["Açık", "Uygulandı", "Cevaplandı", "Reddedildi"]

# (başlık, genişlik); okurken sütunlar başlık adıyla bulunur, sıra değişebilir.
SUTUNLAR = [
    ("No", 5), ("Sayfa", 7), ("Yazar", 16), ("Tarih", 16), ("Müşteri yorumu", 42), ("Şema kesiti", 47),
    ("Tür", 18), ("Önerilen işlem", 42), ("Cevap (EN)", 42),
    ("Bul", 16), ("Yeni", 16), ("Yakın (hücre kodu)", 16),
    ("Rev. açıklaması (EN)", 36), ("Rev. açıklaması (TR)", 36), ("AI güveni", 10), ("Durum", 13),
]
AI_ALANLARI = {
    "Tür": "tur", "Önerilen işlem": "onerilen_islem", "Cevap (EN)": "cevap_en",
    "Bul": "bul", "Yeni": "yeni", "Yakın (hücre kodu)": "yakin",
    "Rev. açıklaması (EN)": "rev_aciklama_en", "Rev. açıklaması (TR)": "rev_aciklama_tr", "AI güveni": "guven",
}
GUVEN = {"dusuk": "düşük", "orta": "orta", "yuksek": "yüksek"}


@dataclass
class Yorum:
    no: int
    sayfa: int
    yazar: str
    tarih: str
    metin: str
    tur_pdf: str
    konum: list[float]
    cevap_verilen: int | None = None  # bu not başka bir nota cevapsa, o notun no'su
    kesit: str = ""
    ek: dict = field(default_factory=dict)
    isaretler: list[list[float]] = field(default_factory=list)  # nota bağlı yazısız çizgi/kutu işaretleri

    def tum_kutular(self) -> list[list[float]]:
        return [self.konum] + self.isaretler

    def kapsayan(self) -> list[float]:
        k = self.tum_kutular()
        return [min(r[0] for r in k), min(r[1] for r in k), max(r[2] for r in k), max(r[3] for r in k)]


YAZISIZ = "(yazısız işaret)"


def _tarih(ham: str) -> str:
    # PDF tarihi: D:20260917090817+03'00'
    if ham and ham.startswith("D:") and len(ham) >= 16:
        return f"{ham[8:10]}.{ham[6:8]}.{ham[2:6]} {ham[10:12]}:{ham[12:14]}"
    return ham or ""


def _uzaklik(a: list[float], b: list[float]) -> float:
    dx = max(0.0, b[0] - a[2], a[0] - b[2])
    dy = max(0.0, b[1] - a[3], a[1] - b[3])
    return (dx * dx + dy * dy) ** 0.5


def yorumlari_cikar(pdf: Path, kesit_klasoru: Path | None = None) -> list[Yorum]:
    """Notları çıkarır. Yazısız çizgi/kutu/ok işaretleri (müşterinin bir nottan hedefe çektiği çizgiler,
    yazısız kutular) ayrı not sayılmaz; aynı sayfadaki en yakın yazılı nota 'isaretler' olarak bağlanır.
    Sayfada yazılı not yoksa işaretler o sayfada tek bir '(yazısız işaret)' notu olur."""
    belge = pymupdf.open(pdf)
    yorumlar: list[Yorum] = []
    xref_no: dict[int, int] = {}
    for s_index, sayfa in enumerate(belge):
        yazili, yazisiz = [], []
        for annot in sayfa.annots() or []:
            tur = annot.type[1]
            if tur not in NOT_TURLERI:
                continue
            bilgi = annot.info
            metin = (bilgi.get("content") or "").replace("\r", "\n").strip()
            if not metin and tur in ("Text", "FreeText"):
                continue
            # Not koordinatları döndürülmemiş sayfaya göredir; çizimler genelde
            # dikey kâğıda 90° döndürülmüş yatay sayfa olarak basılıyor.
            r = annot.rect * sayfa.rotation_matrix
            kutu = [round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)]
            if not metin:
                yazisiz.append((kutu, annot, bilgi, tur))
                continue
            yazili.append((kutu, annot, bilgi, tur, metin))
        sayfa_notlari = []
        for kutu, annot, bilgi, tur, metin in yazili:
            y = Yorum(no=len(yorumlar) + 1, sayfa=s_index + 1, yazar=bilgi.get("title") or "",
                      tarih=_tarih(bilgi.get("modDate") or bilgi.get("creationDate") or ""),
                      metin=metin, tur_pdf=tur, konum=kutu)
            if annot.irt_xref:
                y.ek["irt_xref"] = annot.irt_xref
            xref_no[annot.xref] = y.no
            yorumlar.append(y)
            sayfa_notlari.append(y)
        for kutu, annot, bilgi, tur in yazisiz:
            if sayfa_notlari:
                min(sayfa_notlari, key=lambda y: _uzaklik(y.konum, kutu)).isaretler.append(kutu)
                continue
            y = Yorum(no=len(yorumlar) + 1, sayfa=s_index + 1, yazar=bilgi.get("title") or "",
                      tarih=_tarih(bilgi.get("modDate") or bilgi.get("creationDate") or ""),
                      metin=YAZISIZ, tur_pdf=tur, konum=kutu)
            xref_no[annot.xref] = y.no
            yorumlar.append(y)
            sayfa_notlari.append(y)
        if kesit_klasoru is not None:
            for y in sayfa_notlari:
                _kesit_yaz(sayfa, y, kesit_klasoru)
    for y in yorumlar:
        irt = y.ek.pop("irt_xref", None)
        if irt in xref_no:
            y.cevap_verilen = xref_no[irt]
    return yorumlar


def _kesit_yaz(sayfa, y: Yorum, kesit_klasoru: Path) -> None:
    """Notun (ve bağlı işaretlerinin) çevresinin yakın görüntüsü; notlar kırmızı kutuyla."""
    kesit_klasoru.mkdir(parents=True, exist_ok=True)
    x0, y0, x1, y1 = y.kapsayan()
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    gen, yuk = max(KESIT_GENISLIK, x1 - x0 + 60), max(KESIT_YUKSEKLIK, y1 - y0 + 60)
    oran = KESIT_GENISLIK / KESIT_YUKSEKLIK
    gen, yuk = max(gen, yuk * oran), max(yuk, gen / oran)
    kirp = _sayfaya_sigdir(pymupdf.Rect(mx - gen / 2, my - yuk / 2, mx + gen / 2, my + yuk / 2), sayfa.rect)
    dpi = max(60, min(150, int(150 * KESIT_GENISLIK / max(kirp.width, 1))))
    pix = sayfa.get_pixmap(clip=kirp, dpi=dpi, annots=False)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    k = dpi / 72
    d = ImageDraw.Draw(img)
    for i, r in enumerate(y.tum_kutular()):
        d.rectangle([(r[0] - kirp.x0 - 4) * k, (r[1] - kirp.y0 - 4) * k,
                     (r[2] - kirp.x0 + 4) * k, (r[3] - kirp.y0 + 4) * k],
                    outline=(220, 0, 0) if i == 0 else (240, 120, 0), width=3)
    dosya = kesit_klasoru / f"yorum_{y.no:02d}_s{y.sayfa}.png"
    img.save(dosya)
    y.kesit = str(dosya)


def _sayfaya_sigdir(r: pymupdf.Rect, sayfa: pymupdf.Rect) -> pymupdf.Rect:
    dx = max(0, sayfa.x0 - r.x0) - max(0, r.x1 - sayfa.x1)
    dy = max(0, sayfa.y0 - r.y0) - max(0, r.y1 - sayfa.y1)
    return (r + (dx, dy, dx, dy)) & sayfa


def yazi_tipi(boyut: int):
    for ad in ("arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(ad, boyut)
        except OSError:
            continue
    return ImageFont.load_default()


def sayfa_gorselleri(pdf: Path, yorumlar: list[Yorum], dpi: int = 110) -> dict[int, bytes]:
    """AI için: notların kırmızı kutu ve numarayla işaretlendiği sayfa görüntüleri (PNG)."""
    belge = pymupdf.open(pdf)
    k = dpi / 72
    yazi = yazi_tipi(max(14, int(dpi / 6)))
    sonuc = {}
    for no in sorted({y.sayfa for y in yorumlar}):
        pix = belge[no - 1].get_pixmap(dpi=dpi, annots=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        d = ImageDraw.Draw(img)
        for y in yorumlar:
            if y.sayfa != no:
                continue
            for i, r in enumerate(y.tum_kutular()):
                x0, y0, x1, y1 = (v * k for v in r)
                renk = (220, 0, 0) if i == 0 else (240, 120, 0)
                d.rectangle([x0 - 5, y0 - 5, x1 + 5, y1 + 5], outline=renk, width=3)
                d.text((x1 + 8, y0 - 4), f"#{y.no}", fill=renk, font=yazi)
        tampon = io.BytesIO()
        img.save(tampon, "PNG")
        sonuc[no] = tampon.getvalue()
    return sonuc


def json_yaz(yorumlar: list[Yorum], hedef: Path) -> None:
    hedef.write_text(json.dumps([asdict(y) for y in yorumlar], ensure_ascii=False, indent=2), encoding="utf-8")


def _baslik_bicimi(ws, sutunlar) -> None:
    for i, (_, g) in enumerate(sutunlar, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = g
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="305496")
        c.alignment = Alignment(vertical="center", wrap_text=True)
    ws.freeze_panes = "A2"


def _resim_ekle(ws, yol: str, hucre: str, genislik: int = 320) -> float:
    """Resmi hücreye yerleştirir; satır yüksekliği için resmin puan cinsinden yüksekliğini döndürür."""
    img = XlImage(yol)
    oran = genislik / img.width
    img.width, img.height = int(img.width * oran), int(img.height * oran)
    ws.add_image(img, hucre)
    return img.height * 0.75 + 6


def excel_yaz(yorumlar: list[Yorum], hedef: Path, kaynak_pdf: str,
              oneriler: list[dict | None] | None = None) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Yorumlar"
    basliklar = [b for b, _ in SUTUNLAR]
    ws.append(basliklar)
    _baslik_bicimi(ws, SUTUNLAR)
    harf = {b: ws.cell(1, i).column_letter for i, b in enumerate(basliklar, start=1)}

    tur_dv = DataValidation(type="list", formula1='"' + ",".join(TURLER) + '"', allow_blank=True)
    durum_dv = DataValidation(type="list", formula1='"' + ",".join(DURUMLAR) + '"', allow_blank=True)
    ws.add_data_validation(tur_dv)
    ws.add_data_validation(durum_dv)

    for i, y in enumerate(yorumlar):
        oneri = (oneriler[i] if oneriler else None) or {}
        metin = y.metin if y.cevap_verilen is None else f"(#{y.cevap_verilen} notuna cevap) {y.metin}"
        degerler = {"No": y.no, "Sayfa": y.sayfa, "Yazar": y.yazar, "Tarih": y.tarih, "Müşteri yorumu": metin,
                    "Durum": "Açık"}
        for baslik, anahtar in AI_ALANLARI.items():
            v = oneri.get(anahtar, "")
            degerler[baslik] = GUVEN.get(v, v) if anahtar == "guven" else v
        ws.append([degerler.get(b, "") for b in basliklar])
        satir = ws.max_row
        for c in ws[satir]:
            c.alignment = Alignment(vertical="top", wrap_text=True)
        tur_dv.add(f"{harf['Tür']}{satir}")
        durum_dv.add(f"{harf['Durum']}{satir}")
        if y.kesit:
            ws.row_dimensions[satir].height = _resim_ekle(ws, y.kesit, f"{harf['Şema kesiti']}{satir}")

    bilgi = wb.create_sheet("Bilgi")
    for satir in (
        ["Kaynak PDF", kaynak_pdf],
        ["Yorum sayısı", len(yorumlar)],
        ["AI önerileri", "var (kontrol edilmeli)" if oneriler else "yok"],
        [],
        ["Sütun", "Açıklama"],
        ["Tür", "SEE değişikliği / ARES değişikliği / Metin cevap / Soru. Listeden seçin."],
        ["Önerilen işlem", "Yapılacak iş (Türkçe)."],
        ["Cevap (EN)", "Müşteriye gönderilecek cevap."],
        ["Bul / Yeni / Yakın", "Sadece ARES değişikliği: çizimde 'Bul' yazısı 'Yeni' ile değiştirilir. "
                               "'Yakın' bir hücre kodu ise (ör. MVS-102-0100) sadece o hücrenin sütunu değişir."],
        ["Rev. açıklaması", "Revizyon listesine yazılacak cümle. ARES revizyonunda boş bırakılırsa bunlar birleştirilir."],
        ["Durum", "'Reddedildi' satırları revizyona alınmaz."],
    ):
        bilgi.append(satir)
    bilgi.column_dimensions["A"].width = 20
    bilgi.column_dimensions["B"].width = 100
    wb.save(hedef)


def excel_oku(xlsx: Path) -> list[dict]:
    """'Yorumlar' sayfasının satırları; anahtarlar başlık adları. Boş satırlar atlanır."""
    wb = load_workbook(xlsx, read_only=True, data_only=True)
    ws = wb["Yorumlar"] if "Yorumlar" in wb.sheetnames else wb.active
    satirlar = ws.iter_rows(values_only=True)
    basliklar = [str(b).strip() if b is not None else "" for b in next(satirlar, [])]
    sonuc = []
    for s in satirlar:
        d = {b: ("" if v is None else str(v).strip()) for b, v in zip(basliklar, s) if b}
        if any(d.values()):
            sonuc.append(d)
    wb.close()
    return sonuc
