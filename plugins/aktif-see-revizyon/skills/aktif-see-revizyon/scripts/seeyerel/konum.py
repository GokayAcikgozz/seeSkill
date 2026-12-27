"""SEE sayfasındaki sembolleri bulma ve ekran koordinatına çevirme.

- Etkin sayfa "Export active page to AutoCAD drawing" (32796) ile DWG'ye aktarılır, ODA ile DXF'e çevrilir.
  SEE her sembolü bir blok olarak yazar; ürün etiketi `$TAG160010` özniteliğindedir. Bloklar (0,0)'a yerleşir,
  geometri doğrudan sayfa mm koordinatındadır (orijin sol alt, A3 = 420 x 297).
- Ekran eşlemesi: görünüm "Zoom extents" (41317) ile sığdırılır, PrintWindow görüntüsünde beyaz sayfa dikdörtgeni
  bulunur (mm -> görüntü pikseli). SEE fare mesajlarını kendi DPI uzayında yorumlar; görüntü pikseli ile mesaj
  koordinatı arasındaki oran (`k`) çizgi aracının artı imleciyle ölçülür (çizime bir şey eklenmez).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import pencere as p

KOMUT_DWG_AKTAR = 32796
KOMUT_CIZGI = 41040
KOMUT_ESC = 41051
KOMUT_SIGDIR = 41317
DWG_KAYDET_BASLIK = "Export an AutoCAD DWG/DXF/DXB Drawing"


class KonumHatasi(RuntimeError):
    pass


# ---------------------------------------------------------------------------- DXF
@dataclass
class Sembol:
    urun: str  # $TAG160010
    blok: str
    kutu: tuple[float, float, float, float]  # mm: x0, y0, x1, y1
    nokta: tuple[float, float]  # tıklama için sembolün kendi çizgisi üzerinde bir nokta (mm)
    oznitelik: dict[str, str] = field(default_factory=dict)
    uclar: list[tuple[float, float, str]] = field(default_factory=list)  # bağlantı ucu adayları (x, y, uç no)

    @property
    def merkez(self) -> tuple[float, float]:
        return (self.kutu[0] + self.kutu[2]) / 2, (self.kutu[1] + self.kutu[3]) / 2


Nokta = tuple[float, float]


@dataclass
class SayfaCizimi:
    dxf: Path
    genislik: float
    yukseklik: float
    semboller: list[Sembol]
    yazilar: list[str] = field(default_factory=list)  # model alanındaki serbest yazılar (TEXT/MTEXT)
    teller: list[tuple[Nokta, Nokta]] = field(default_factory=list)  # model alanındaki çizgiler (teller), mm
    konumlu_yazilar: list[tuple[str, float, float]] = field(default_factory=list)

    def bul(self, urun: str) -> list[Sembol]:
        a = urun.strip()
        return [s for s in self.semboller if s.urun.strip() == a]


def dxf_oku(dxf: Path) -> SayfaCizimi:
    import ezdxf
    from ezdxf import bbox

    doc = ezdxf.readfile(str(dxf))
    lim = doc.header.get("$LIMMAX") or (420.0, 297.0)
    semboller = []
    for e in doc.modelspace().query("INSERT"):
        att = {a.dxf.tag: a.dxf.text for a in e.attribs}
        urun = att.get("$TAG160010")
        if urun is None:
            continue
        b = bbox.extents([e])
        if not b.has_data:
            continue
        en = None
        try:
            for v in e.virtual_entities():
                if v.dxftype() == "LINE":
                    L = (v.dxf.end - v.dxf.start).magnitude
                    if en is None or L > en[0]:
                        orta = (v.dxf.start + v.dxf.end) / 2
                        en = (L, (orta.x, orta.y))
                elif v.dxftype() in ("CIRCLE", "ARC") and en is None:
                    en = (0.0, (v.dxf.center.x + v.dxf.radius, v.dxf.center.y))
        except Exception:  # noqa: BLE001 — bozuk blokta merkeze düş
            en = None
        kutu = (b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y)
        nokta = en[1] if en else ((kutu[0] + kutu[2]) / 2, (kutu[1] + kutu[3]) / 2)
        semboller.append(Sembol(urun, e.dxf.name, kutu, nokta, att, _uclar(e)))
    yazilar, konumlu = [], []
    for e in doc.modelspace().query("TEXT MTEXT"):
        try:
            metin = e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text
        except Exception:  # noqa: BLE001
            continue
        yazilar.append(metin)
        try:
            konumlu.append((metin, float(e.dxf.insert.x), float(e.dxf.insert.y)))
        except Exception:  # noqa: BLE001
            pass
    teller = [((_y(e.dxf.start.x), _y(e.dxf.start.y)), (_y(e.dxf.end.x), _y(e.dxf.end.y)))
              for e in doc.modelspace().query("LINE")]
    return SayfaCizimi(Path(dxf), float(lim[0]), float(lim[1]), semboller, yazilar, teller, konumlu)


def _y(v: float) -> float:
    return round(float(v), 2)


def _izgarada(v: float, adim: float = 2.5) -> bool:
    return abs(v / adim - round(v / adim)) < 0.02


def _uclar(ekleme) -> list[tuple[float, float, str]]:
    """Sembolün bağlantı ucu adayları: dik/yatay kısa çizgilerin (uç çubukları) dış uçları, ızgarada ve başka çizgiye
    değmeyen. Uç numarası, uca 5 mm'den yakın kısa yazı/öznitelikten alınır (yoksa boş)."""
    from collections import Counter

    cizgiler, yazilar = [], []
    try:
        for v in ekleme.virtual_entities():
            t = v.dxftype()
            if t == "LINE":
                cizgiler.append(((_y(v.dxf.start.x), _y(v.dxf.start.y)), (_y(v.dxf.end.x), _y(v.dxf.end.y))))
            elif t in ("TEXT", "ATTRIB") and 0 < len((v.dxf.text or "").strip()) <= 4:
                yazilar.append((v.dxf.text.strip(), float(v.dxf.insert.x), float(v.dxf.insert.y)))
    except Exception:  # noqa: BLE001
        return []
    for a in ekleme.attribs:
        if a.dxf.tag.startswith("$TAG175000") and (a.dxf.text or "").strip():
            yazilar.append((a.dxf.text.strip(), float(a.dxf.insert.x), float(a.dxf.insert.y)))
    if not cizgiler:
        return []
    sayac = Counter(q for c in cizgiler for q in c)
    xs = [q[0] for c in cizgiler for q in c]
    ys = [q[1] for c in cizgiler for q in c]
    mx, my = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    sonuc: list[tuple[float, float, str]] = []
    for a, b in cizgiler:
        if a[0] != b[0] and a[1] != b[1]:
            continue  # eğik çizgi uç çubuğu değildir
        dis, ic = (a, b) if (a[0] - mx) ** 2 + (a[1] - my) ** 2 >= (b[0] - mx) ** 2 + (b[1] - my) ** 2 else (b, a)
        if sayac[dis] != 1 or not (_izgarada(dis[0]) and _izgarada(dis[1])):
            continue
        if any(abs(dis[0] - u[0]) < 0.01 and abs(dis[1] - u[1]) < 0.01 for u in sonuc):
            continue
        yakin = sorted(((dis[0] - x) ** 2 + (dis[1] - y) ** 2, t) for t, x, y in yazilar)
        sonuc.append((dis[0], dis[1], yakin[0][1] if yakin and yakin[0][0] <= 25 else ""))
    return sonuc


def geometri_metni(c: SayfaCizimi, en_fazla_tel: int = 400) -> str:
    """Sayfanın çizim geometrisi (yapay zekâ için): semboller ve uçları, teller, konumlu yazılar. mm, orijin sol alt."""
    tel_uclari = {q for t in c.teller for q in t}
    satirlar = [f"Sayfa {c.genislik:g} x {c.yukseklik:g} mm, orijin sol alt köşe, x sağa y yukarı artar. Izgara 2.5 mm "
                "(yeni semboller 5 mm ızgaraya konur).", "Semboller (ürün adı | kapladığı kutu | bağlantı uçları):"]
    for sb in sorted(c.semboller, key=lambda x: (-x.kutu[3], x.kutu[0])):
        if not sb.urun.strip() and not sb.uclar:
            continue
        uc = ", ".join(f"({x:g},{y:g}){'[' + n + ']' if n else ''}{'*' if (x, y) in tel_uclari else ''}"
                       for x, y, n in sb.uclar) or "-"
        x0, y0, x1, y1 = sb.kutu
        satirlar.append(f"- {sb.urun.strip() or '(adsız)'} | ({x0:.0f},{y0:.0f})-({x1:.0f},{y1:.0f}) | {uc}")
    satirlar.append("(* = o uca bir tel bağlı; [..] = uç numarası)")
    satirlar.append(f"Teller (sayfadaki tel/çizgi parçaları, {len(c.teller)} adet):")
    satirlar.append("; ".join(f"({a[0]:g},{a[1]:g})-({b[0]:g},{b[1]:g})" for a, b in c.teller[:en_fazla_tel]))
    yz = [f"'{_tek(t)}'@({x:.0f},{y:.0f})" for t, x, y in c.konumlu_yazilar if _tek(t)]
    if yz:
        satirlar.append("Serbest yazılar (konumlu): " + "; ".join(yz)[:6000])
    return "\n".join(satirlar)


def _tek(s: str) -> str:
    return " ".join(str(s or "").split())


def cizim_goruntusu(dxf: Path, png: Path, genislik_px: int = 2000) -> Path:
    """DXF'i mm ızgaralı PNG olarak çizer (her 10 mm ince çizgi, her 50 mm koordinat yazısı): yapay zekâ yeni sembol ve
    tellerin koordinatlarını buradan okur."""
    import ezdxf
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend

    doc = ezdxf.readfile(str(dxf))
    lim = doc.header.get("$LIMMAX") or (420.0, 297.0)
    W, H = float(lim[0]), float(lim[1])
    fig = plt.figure(figsize=(genislik_px / 100, genislik_px / 100 * H / W), dpi=100)
    ax = fig.add_axes((0, 0, 1, 1))
    ayar = Configuration(background_policy=BackgroundPolicy.WHITE, color_policy=ColorPolicy.BLACK)
    Frontend(RenderContext(doc), MatplotlibBackend(ax, adjust_figure=False), config=ayar).draw_layout(doc.modelspace())
    for x in range(0, int(W) + 1, 10):
        ax.axvline(x, color=(0.2, 0.5, 1.0, 0.35 if x % 50 else 0.7), linewidth=0.4 if x % 50 else 0.8)
        if x % 50 == 0:
            for yy in (2, H - 6):
                ax.text(x + 0.8, yy, str(x), color=(0.1, 0.3, 0.9), fontsize=9)
    for y in range(0, int(H) + 1, 10):
        ax.axhline(y, color=(0.2, 0.5, 1.0, 0.35 if y % 50 else 0.7), linewidth=0.4 if y % 50 else 0.8)
        if y % 50 == 0:
            for xx in (1, W - 12):
                ax.text(xx, y + 0.8, str(y), color=(0.1, 0.3, 0.9), fontsize=9)
    ax.set_xlim(0, W)
    ax.set_ylim(0, H)
    ax.set_axis_off()
    png = Path(png)
    png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(str(png), dpi=100, facecolor="white")
    plt.close(fig)
    return png


def _dosya_turu_sec(dlg: int, uzanti: str) -> None:
    """Kaydetme diyaloğunun dosya türü kutusunda (1136) uzantıya uyan ilk türü seçer (ör. "DXF v2018 (*.dxf)")."""
    import ctypes

    kutu = next((c for c in p.cocuklar(dlg) if p.u32.GetDlgCtrlID(c) == 1136 and p.sinif(c) == "ComboBox"), None)
    if not kutu:
        raise KonumHatasi("Kaydetme penceresinde dosya türü kutusu yok.")
    for i in range(p.u32.SendMessageW(kutu, 0x146, 0, 0)):  # CB_GETCOUNT
        b = ctypes.create_unicode_buffer(512)
        p.u32.SendMessageW(kutu, 0x148, i, ctypes.cast(b, ctypes.c_void_p).value)  # CB_GETLBTEXT
        if f"*.{uzanti}" in b.value.lower():
            p.u32.SendMessageW(kutu, 0x14E, i, 0)  # CB_SETCURSEL
            # diyaloğa seçimi bildir: önce CBN_SELENDOK (9), sonra CBN_SELCHANGE (1). Yalnız SELCHANGE gönderilince
            # SEE türü almıyor, sayfayı yine DWG yazıyor (21 Ara 2026 denemesi)
            ust = p.u32.GetParent(kutu)
            p.u32.SendMessageW(ust, p.WM_COMMAND, (9 << 16) | 1136, kutu)
            p.u32.SendMessageW(ust, p.WM_COMMAND, (1 << 16) | 1136, kutu)
            return
    raise KonumHatasi(f"Kaydetme penceresinde {uzanti.upper()} türü yok.")


def etkin_sayfayi_aktar(see: p.See, hedef_dwg: Path, sure: float = 120) -> Path:
    """Etkin sayfayı DWG ya da DXF olarak yazar (uzantıya göre; SEE'nin kaydetme diyaloğu ekran dışında doldurulur)."""
    hedef_dwg = Path(hedef_dwg).resolve()
    hedef_dwg.parent.mkdir(parents=True, exist_ok=True)
    hedef_dwg.unlink(missing_ok=True)
    once = set(see.diyaloglar())
    see.komut(KOMUT_DWG_AKTAR)
    bitis = time.monotonic() + 30
    kaydet = None
    goruldu = set(once)
    while time.monotonic() < bitis and not kaydet:
        h = see.diyalog_bekle(goruldu, sure=max(0.1, bitis - time.monotonic()))
        if not h:
            break
        goruldu.add(h)
        if p.metin(h) == DWG_KAYDET_BASLIK or any(p.u32.GetDlgCtrlID(c) == 1136 for c in p.cocuklar(h)):  # başlık dile göre değişir
            kaydet = h
        else:  # ör. "eksik font eşlemesi" uyarısı
            p.dugme(h, 1)
    if not kaydet:
        raise KonumHatasi("SEE sayfayı DWG'ye aktarma penceresini açmadı.")
    _dosya_turu_sec(kaydet, hedef_dwg.suffix.lower().lstrip(".") or "dwg")
    edit = next((c for c in p.cocuklar(kaydet) if p.u32.GetDlgCtrlID(c) == 1148 and p.sinif(c) == "Edit"), None)
    if not edit:
        raise KonumHatasi("DWG kaydetme penceresinde dosya adı alanı yok.")
    import ctypes

    b = ctypes.create_unicode_buffer(str(hedef_dwg))
    p.u32.SendMessageW(edit, p.WM_SETTEXT, 0, ctypes.cast(b, ctypes.c_void_p).value)
    p.dugme(kaydet, 1)
    bitis = time.monotonic() + sure
    son, durgun = -1, 0
    while time.monotonic() < bitis:
        time.sleep(0.25)
        for h in see.diyaloglar():
            if h not in goruldu and h != kaydet:
                goruldu.add(h)
                p.ekrandan_al(h)
                p.dugme(h, 1) if p.u32.GetDlgItem(h, 1) else p.dugme(h, 2)
        if hedef_dwg.exists():
            boyut = hedef_dwg.stat().st_size
            durgun = durgun + 1 if boyut == son and boyut > 0 else 0
            son = boyut
            if durgun >= 4 and not p.u32.IsWindow(kaydet):
                if hedef_dwg.suffix.lower() == ".dxf" and hedef_dwg.read_bytes()[:4] == b"AC10":
                    raise KonumHatasi("SEE sayfayı DXF yerine DWG olarak yazdı (dosya türü seçilemedi).")
                return hedef_dwg
    raise KonumHatasi("Sayfa DWG'ye aktarılamadı (zaman aşımı).")


def sayfa_cizimi(see: p.See, klasor: Path, ad: str) -> SayfaCizimi:
    """Etkin sayfa SEE'nin kendi dışa aktarmasıyla doğrudan DXF yazılır (ODA gibi ek program gerekmez)."""
    return dxf_oku(etkin_sayfayi_aktar(see, Path(klasor) / f"{ad}.dxf"))


# ---------------------------------------------------------------------------- ekran eşlemesi
@dataclass
class Eslem:
    """mm -> görüntü pikseli -> SEE mesaj koordinatı."""
    x0: float
    y_alt: float
    sx: float
    sy: float
    k: float  # görüntü pikseli = k * mesaj koordinatı (+ kenarlık)
    kenar: float = 0.0  # PrintWindow görüntüsü pencere kenarlığını da içerir; mesajlar istemci alanına göredir

    def goruntu(self, x_mm: float, y_mm: float) -> tuple[float, float]:
        return self.x0 + x_mm * self.sx, self.y_alt - y_mm * self.sy

    def mesaj(self, x_mm: float, y_mm: float) -> tuple[int, int]:
        gx, gy = self.goruntu(x_mm, y_mm)
        return round((gx - self.kenar) / self.k), round((gy - self.kenar) / self.k)

    def mm_piksel(self, dx_mm: float, dy_mm: float) -> tuple[int, int]:
        """mm cinsinden kaydırmanın mesaj koordinatı karşılığı (y yukarı artı)."""
        return round(dx_mm * self.sx / self.k), round(-dy_mm * self.sy / self.k)


def goruntu_dizisi(see: p.See) -> np.ndarray:
    return np.asarray(see.goruntu()).astype(np.int16)


def _en_uzun_bolge(maske: np.ndarray, bosluk: int = 2) -> tuple[int, int] | None:
    """True değerlerin en uzun kesintisiz bölgesi (en fazla `bosluk` piksellik boşluklar tolere edilir)."""
    idx = np.nonzero(maske)[0]
    if not len(idx):
        return None
    en, bas, onceki = None, idx[0], idx[0]
    for i in list(idx[1:]) + [None]:
        if i is not None and i - onceki <= bosluk + 1:
            onceki = i
            continue
        if en is None or onceki - bas > en[1] - en[0]:
            en = (int(bas), int(onceki))
        if i is not None:
            bas = onceki = i
    return en


def sayfa_dikdortgeni(img: np.ndarray) -> tuple[int, int, int, int]:
    """Görüntüde sayfa (kâğıt) alanı (x0, y0, x1, y1; dahil). Arka plan rengi kenarlardan bulunur; sayfa, arka plandan
    farklı piksellerin neredeyse tamamen doldurduğu en uzun sütun/satır bölgesidir (sayfa dışındaki tek tük çizgiler
    ve sayfa kenarındaki yazı şeritleri sonucu bozmaz)."""
    H, W, _ = img.shape
    ic = img[3:H - 3, 3:W - 3]
    kenar = np.concatenate([ic[0], ic[-1], ic[:, 0], ic[:, -1]])
    renkler, sayi = np.unique(kenar, axis=0, return_counts=True)
    # Sayfa görünümün iki kenarına dayanabilir (sığdırma boşluk bırakmaz): kenarlarda en sık renk o zaman kâğıdın
    # beyazıdır. Zemin, kenarlardaki beyaz olmayan en sık renktir.
    beyaz = renkler.min(axis=1) >= 245
    zemin = renkler[np.where(beyaz, -1, sayi).argmax()] if (~beyaz).any() else renkler[sayi.argmax()]
    dolu = np.abs(ic - zemin).sum(axis=2) > 12
    sut, sat = dolu.sum(axis=0), dolu.sum(axis=1)
    # görünümü boydan boya kesen ince çizgiler (artı imleci) sayfa değildir; sayfanın kendisi de boydan boya
    # uzanabilir (geniş bölge), o yüzden yalnız birkaç piksellik kesintisiz bölgeler atılır
    def _ince_tam(say: np.ndarray, boy: int) -> np.ndarray:
        tam = say > 0.97 * boy
        sonuc = say.copy()
        i = 0
        while i < len(tam):
            if tam[i]:
                j = i
                while j < len(tam) and tam[j]:
                    j += 1
                if j - i <= 4:
                    sonuc[i:j] = 0
                i = j
            else:
                i += 1
        return sonuc
    sut = _ince_tam(sut, dolu.shape[0])
    sat = _ince_tam(sat, dolu.shape[1])
    if sut.max() < 20 or sat.max() < 20:
        raise KonumHatasi("Görüntüde sayfa bulunamadı (SEE görünümü boş ya da gizli).")
    # sayfa sütunlarının doluluğu: yüksek yüzdelik (sayfa dışındaki uzun tek çizgiler en büyük değeri bozabiliyor)
    xs = _en_uzun_bolge(sut > 0.8 * np.percentile(sut, 92))
    ys = _en_uzun_bolge(sat > 0.8 * np.percentile(sat, 92))
    if not xs or not ys or xs[1] - xs[0] < 40 or ys[1] - ys[0] < 30:
        raise KonumHatasi("Görüntüde sayfa sınırları bulunamadı.")
    return xs[0] + 3, ys[0] + 3, xs[1] + 3, ys[1] + 3


def _kumeler(sayac: np.ndarray) -> list[float]:
    """Boydan boya fark olan sütun/satır kümelerinin merkezleri (artı imlecinin çizgileri 1-2 px kalın olabilir)."""
    idx = np.nonzero(sayac > 0.6 * sayac.max())[0] if sayac.max() else np.array([], int)
    kumeler: list[list[int]] = []
    for i in idx.tolist():
        if kumeler and i - kumeler[-1][-1] <= 2:
            kumeler[-1].append(i)
        else:
            kumeler.append([i])
    return [sum(k) / len(k) for k in kumeler]


def _arti_sutunlari(a: np.ndarray, b: np.ndarray) -> tuple[list[float], list[float]]:
    d = np.abs(a - b).sum(axis=2) > 0
    sut, sat = _kumeler(d.sum(axis=0)), _kumeler(d.sum(axis=1))
    if len(sut) != 2 or len(sat) != 2:
        raise KonumHatasi(f"Artı imleci görüntüde bulunamadı (sütun kümeleri {len(sut)}, satır kümeleri {len(sat)}).")
    return sut, sat


def dpi_olcegi(see: p.See) -> float:
    """SEE görünümünün DPI'ından beklenen oran (ör. 120/96 = 1,25); bilinmiyorsa 0."""
    try:
        return p.u32.GetDpiForWindow(see.gorunum()) / 96
    except AttributeError:
        return 0.0


def _olc(see: p.See, bekle: float) -> float:
    gen, yuk = see.istemci_boyutu()
    see.komut(KOMUT_ESC)
    time.sleep(0.2)
    see.komut(KOMUT_CIZGI)
    time.sleep(bekle)
    try:
        p1 = (int(gen * 0.15), int(yuk * 0.2))
        p2 = (int(gen * 0.55), int(yuk * 0.6))
        see.tasi(*p1)
        time.sleep(bekle)
        a = goruntu_dizisi(see)
        see.tasi(*p2)
        time.sleep(bekle)
        b = goruntu_dizisi(see)
        sut, sat = _arti_sutunlari(a, b)
    finally:
        see.komut(KOMUT_ESC)
        time.sleep(0.2)
        see.komut(KOMUT_ESC)
        time.sleep(0.2)
    kx = (sut[1] - sut[0]) / (p2[0] - p1[0])
    ky = (sat[1] - sat[0]) / (p2[1] - p1[1])
    k = (kx + ky) / 2
    # SEE imleci 5 mm ızgaraya yaslar: iki nokta arası uzun tutulduğu için hata birkaç yüzdeyi geçmez
    if not 0.4 < k < 4 or abs(kx - ky) > 0.1 * k:
        raise KonumHatasi(f"Ölçek kalibrasyonu tutarsız (kx={kx:.3f}, ky={ky:.3f}).")
    return k


def olcek_kalibre(see: p.See, log=None) -> float:
    """Görüntü pikseli / SEE mesaj koordinatı oranı. Çizgi aracında (tıklamadan) imleç iki noktaya götürülür, artı
    imlecinin görüntüdeki yerinden ölçülür; çizime bir şey eklenmez, ESC ile çıkılır. Ölçüm DPI oranına yakınsa kesin
    DPI oranı kullanılır (ızgara yaslaması ölçümü birkaç yüzde kaydırabiliyor); ölçülemezse DPI oranına düşülür
    (yanlış ölçek zaten seçim doğrulamasında yakalanır)."""
    beklenen = dpi_olcegi(see)
    son_hata = None
    for bekle in (0.3, 0.6, 1.0):
        try:
            k = _olc(see, bekle)
        except KonumHatasi as e:
            son_hata = e
            continue
        if beklenen and abs(k - beklenen) < 0.05 * beklenen:
            return beklenen
        return k
    if beklenen:
        if log:
            log(f"  Ölçek ölçülemedi ({son_hata}); DPI oranı kullanılıyor.")
        return beklenen
    raise son_hata or KonumHatasi("Ölçek ölçülemedi.")


def bilgi_kutularini_kapat(see: p.See, once: set[int]) -> None:
    """Sığdırma (41317) bazen "There are no elements placed beyond drawing dimensions." bilgi kutusu açar (metni SEE'nin
    diline göre değişir); açık kalırsa SEE sonraki komutları bekletir. Yalnız tek düğmeli (OK) bilgi kutuları kapatılır."""
    for h in see.diyaloglar():
        if h in once:
            continue
        dugmeler = [d.get("id") for d in p.denetimler(h) if d.get("id") not in (None, 65535)]
        if dugmeler in ([1], [2]) and p.mesaj_kutusu_metni(h):
            p.dugme(h, dugmeler[0])
            time.sleep(0.3)


def eslem_olustur(see: p.See, cizim: SayfaCizimi, k: float) -> Eslem:
    see.komut(KOMUT_ESC)
    time.sleep(0.2)
    once = set(see.diyaloglar())
    see.komut(KOMUT_SIGDIR)
    time.sleep(1.0)
    bilgi_kutularini_kapat(see, once)
    img = goruntu_dizisi(see)
    x0, y0, x1, y1 = sayfa_dikdortgeni(img)
    gen, _ = see.istemci_boyutu()
    kenar = max(0.0, (img.shape[1] - gen) / 2)
    # piksel kenarları: sayfa x0'ın sol kenarından x1'in sağ kenarına kadar
    return Eslem(x0, y1 + 1, (x1 - x0 + 1) / cizim.genislik, (y1 - y0 + 1) / cizim.yukseklik, k, kenar)


def fark_kutusu(a: np.ndarray, b: np.ndarray) -> tuple[int, int, int, int, int] | None:
    d = np.abs(a - b).sum(axis=2) > 0
    ys, xs = np.nonzero(d)
    if not len(xs):
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()), int(d.sum())
