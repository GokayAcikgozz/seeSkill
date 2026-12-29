"""DWG'deki yazıların AI'ya verilecek listesi (envanter) ve proje genelinde yazı arama.

Her yazıya bir kimlik verilir (T0001...). AI, işlem planında yazılara bu kimliklerle başvurur;
böylece "hangi yazı" sorusu konumdan ya da metin eşleşmesinden tahmin edilmez.
Konumlar AI'nın gördüğü sayfa görüntüsüyle aynı çerçevede verilir: soldan ve üstten yüzde.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from .ares import ANTET_UST_Y, Cizim, Metin, Pafta

EN_FAZLA_YAZI = 700  # bir paftada AI'ya verilecek en fazla yazı (yoğun tek hat paftaları için)
HUCRE_BASLIKLARI = ("single line", "panel", "view", "layout", "arrangement", "front", "tek hat", "görünüş",
                    "yerleşim", "arc sensor")


@dataclass
class Kayit:
    id: str
    pafta_i: int
    m: Metin
    fx: float  # soldan %
    fy: float  # üstten %
    h_mm: float
    aci: float


class Envanter:
    def __init__(self, c: Cizim, kimlikler: dict[str, str] | None = None, son_no: int = 0):
        """kimlikler: {DXF tutamacı: kimlik} (kimlik_haritasi()); verilirse yazılar o kimlikleri alır (kaydedilip yeniden okunan
        çizimde kimlikler değişmesin), haritada olmayanlar son_no'dan devam eder."""
        self.c = c
        self.kayitlar: dict[str, Kayit] = {}
        self.pafta_kayitlari: list[list[Kayit]] = [[] for _ in c.paftalar]
        self._kimlik_no: dict[int, str] = {}
        self._antet_degisken: dict[int, list[str]] | None = None
        self._hucre: dict[int, object] = {}
        self._son_no = son_no
        for m in sorted(c.metinler, key=lambda m: (-m.y, m.x)):
            i = self._pafta(m)
            if i is None:
                continue
            kimlik = (kimlikler or {}).get(m.e.dxf.handle)
            if kimlik is None:
                self._son_no += 1
                kimlik = f"T{self._son_no:04d}"
            self._kaydet(kimlik, i, m)
        if kimlikler:
            for liste in self.pafta_kayitlari:
                liste.sort(key=lambda k: (k.fy, k.fx))

    def kimlik_haritasi(self) -> dict[str, str]:
        return {k.m.e.dxf.handle: k.id for k in self.kayitlar.values() if k.m.e.is_alive}

    def _pafta(self, m: Metin) -> int | None:
        if not m.yazi:
            return None
        return next((i for i, p in enumerate(self.c.paftalar) if p.icinde(m.x, m.y)), None)

    def _kaydet(self, kimlik: str, i: int, m: Metin) -> None:
        p = self.c.paftalar[i]
        aci = m.e.dxf.get("rotation", 0.0) if m.e.dxftype() == "TEXT" else 0.0
        k = Kayit(kimlik, i, m, 100 * (m.x - p.x0) / (p.x1 - p.x0), 100 * (p.y1 - m.y) / (p.y1 - p.y0), m.h / p.olcek, aci)
        self.kayitlar[k.id] = k
        self.pafta_kayitlari[i].append(k)
        self._kimlik_no[id(m.e)] = k.id

    def guncelle(self) -> None:
        """Çizim değiştikten sonra: silinen yazılar çıkar, taşınan/değişen yazıların konumu ve içeriği güncellenir, eskiler
        kimliklerini korur; yeni yazılar sıradaki kimlikleri alır (konuma göre sıralı: aynı işlemler aynı kimlikleri üretir)."""
        c = self.c
        eski = dict(self._kimlik_no)
        self.kayitlar, self._kimlik_no = {}, {}
        self.pafta_kayitlari = [[] for _ in c.paftalar]
        self._antet_degisken, self._hucre = None, {}
        yeniler = []
        for m in sorted(c.metinler, key=lambda m: (-m.y, m.x)):
            i = self._pafta(m) if m.e.is_alive else None
            if i is None:
                continue
            if id(m.e) in eski:
                self._kaydet(eski[id(m.e)], i, m)
            else:
                yeniler.append((i, m))
        for i, m in yeniler:
            self._son_no += 1
            self._kaydet(f"T{self._son_no:04d}", i, m)
        for liste in self.pafta_kayitlari:
            liste.sort(key=lambda k: (k.fy, k.fx))

    def bul(self, kimlik: str) -> Kayit | None:
        return self.kayitlar.get(kimlik.strip().upper())

    def kimlik(self, e) -> str | None:
        return self._kimlik_no.get(id(e))

    def pafta_metni(self, i: int, odak: tuple[float, float, float, float] | None = None,
                    en_fazla: int = EN_FAZLA_YAZI, ilgi: str | None = None) -> tuple[str, bool]:
        """Paftadaki yazıların AI için listesi. odak: notun bölgesi (soldan/üstten %, x0, y0, x1, y1).
        Yazı çoksa odağa yakın olanlar alınır; yeri bilinmeyen yazılı notlarda 'ilgi' metniyle (notun kendisi) ortak
        sözcük taşıyan yazılar öne alınır. Döner: (metin, kısaltıldı mı)."""
        kayitlar = self.pafta_kayitlari[i]
        kisaltildi = False
        if len(kayitlar) > en_fazla and odak:
            ox, oy = (odak[0] + odak[2]) / 2, (odak[1] + odak[3]) / 2
            kayitlar = sorted(kayitlar, key=lambda k: abs(k.fx - ox) + abs(k.fy - oy))[:en_fazla]
            kayitlar.sort(key=lambda k: (k.fy, k.fx))
            kisaltildi = True
        elif len(kayitlar) > en_fazla and ilgi:
            belirtec = _belirtecler(ilgi)
            sirali = sorted(range(len(kayitlar)), key=lambda j: (-len(belirtec & _belirtecler(kayitlar[j].m.yazi)), j))
            kayitlar = [kayitlar[j] for j in sorted(sirali[:en_fazla])]
            kisaltildi = True
        elif len(kayitlar) > en_fazla:
            kayitlar = kayitlar[:en_fazla]
            kisaltildi = True
        satirlar = []
        for k in kayitlar:
            ek = f" aci={k.aci:.0f}" if abs(k.aci) > 0.5 else ""
            yazi = k.m.yazi.replace("\n", " / ")
            satirlar.append(f'{k.id} [x={k.fx:.1f} y={k.fy:.1f} h={k.h_mm:.1f}{ek}] "{yazi}"')
        return "\n".join(satirlar), kisaltildi

    def ozet(self, i: int, hucre_etiketleri: list[str] | None = None) -> str:
        """Pafta özeti (yeri bilinmeyen yazılı notlarda AI'nın sayfa seçmesi için): antetin değişen alanları, hücre
        etiketleri ve en bilgi taşıyan birkaç yazı."""
        parcalar = []
        antet = self.antet_degisken(i)[:4]
        if antet:
            parcalar.append("antet: " + "; ".join(antet))
        if hucre_etiketleri:
            parcalar.append("hücreler: " + ", ".join(hucre_etiketleri[:24]))
        p = self.c.paftalar[i]
        govde = {}
        for k in self.pafta_kayitlari[i]:
            if p.yerel(k.m.x, k.m.y)[1] >= ANTET_UST_Y and len(k.m.yazi) >= 8:
                govde.setdefault(_norm(k.m.yazi), k.m.yazi.replace("\n", " / "))
        ornek = sorted(govde.values(), key=len, reverse=True)[:10]
        if ornek:
            parcalar.append("örnek yazılar: " + " | ".join(y[:60] for y in ornek))
        return " — ".join(parcalar)

    def hucre_listesi_gerekli(self, p: Pafta) -> bool:
        b = p.baslik.lower()
        return any(s in b for s in HUCRE_BASLIKLARI)

    def antet_degisken(self, i: int) -> list[str]:
        """Pafta antetinin sağ bölümündeki (ürün adı, seri no, not, başlık) paftadan pafta değişen yazıları.
        Grup sayfalarında hangi hücrelerin sayfası olduğunu gösterir (ör. 'SN 123456-01/02')."""
        if self._antet_degisken is None:
            sayim: Counter = Counter()
            ham: dict[int, list[tuple[float, str]]] = {}
            for j, p in enumerate(self.c.paftalar):
                satirlar, goruldu = [], set()
                for k in self.pafta_kayitlari[j]:
                    lx, ly = p.yerel(k.m.x, k.m.y)
                    n = _norm(k.m.yazi)
                    if ly < ANTET_UST_Y and lx >= 600 and len(n) > 3 and n not in goruldu:
                        goruldu.add(n)
                        satirlar.append((-ly, k.m.yazi))
                ham[j] = sorted(satirlar)
                sayim.update(goruldu)
            esik = max(2, 0.5 * len(self.c.paftalar))
            self._antet_degisken = {j: [y for _, y in v if sayim[_norm(y)] < esik] for j, v in ham.items()}
        return self._antet_degisken.get(i, [])

    def hucre_etiketi(self, k: Kayit) -> str:
        """Yazının bulunduğu hücre sütununun ilk etiketi (hücre dizisi olan paftalarda), yoksa ''."""
        from . import hucreler

        if k.pafta_i not in self._hucre:
            try:
                self._hucre[k.pafta_i] = hucreler.hucreleri_bul(self.c, self.c.paftalar[k.pafta_i])
            except Exception:
                self._hucre[k.pafta_i] = None
        d = self._hucre[k.pafta_i]
        if d is None:
            return ""
        return next((s.ad for s in d.sutunlar if s.sol < k.m.x < s.sag and k.m.y < d.ust), "")  # type: ignore[attr-defined]

    def ara(self, ifadeler: list[str], en_fazla: int = 150) -> list[dict]:
        """Projede ifadelerden birini içeren yazılar, benzersiz değerlere göre gruplanmış.
        Karşılaştırma büyük/küçük harf, boşluk ve '√'/'V' gibi yazım farklarına duyarsızdır."""
        aranan = [_norm(s) for s in ifadeler if _norm(s)]
        gruplar: dict[str, dict] = {}
        for k in self.kayitlar.values():
            n = _norm(k.m.yazi)
            if not any(a in n for a in aranan):
                continue
            g = gruplar.setdefault(k.m.yazi, {"yazi": k.m.yazi, "kayitlar": []})
            g["kayitlar"].append(k)
        sonuc = sorted(gruplar.values(), key=lambda g: -len(g["kayitlar"]))[:en_fazla]
        for i, g in enumerate(sonuc, 1):
            g["id"] = f"A{i}"
        return sonuc


def _belirtecler(s: str) -> set[str]:
    """Metindeki sözcükler (3+ karakter, küçük harf); yazılı notla yazı listesini eşleştirmek için."""
    return {b for b in re.findall(r"[^\W_]{3,}", unicodedata.normalize("NFKC", s or "").lower())}


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = s.replace(",", ".")
    return re.sub(r"\s+", "", s)
