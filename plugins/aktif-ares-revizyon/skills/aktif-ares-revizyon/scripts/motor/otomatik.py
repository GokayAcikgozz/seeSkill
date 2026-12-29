"""Otomatik revizyon: müşterinin notlu PDF'i + DWG -> yeni DWG + kontrol raporu + cevap listesi.

Yeni PDF üretilmez: personel DWG'yi düzeltip PDF'i ARES'ten basar. PDF basımı sadece iç kullanım içindir.

Akış:
  1. Notlar PDF'ten çıkarılır (yazısız çizgi/kutu işaretleri en yakın nota bağlanır).
  2. DWG, DXF'e çevrilir; tüm paftalar geçici PDF'e basılır ("önce"). Müşterinin PDF sayfaları bu basımla
     görüntü benzerliğiyle eşlenir: her not hangi paftaya düşüyor bulunur.
  3. Her not için AI'ya sayfa görüntüsü, notun yakın görüntüsü ve paftadaki yazıların listesi (kimlikli)
     verilir; AI işlem planı döndürür (yazı değiştir, proje genelinde değiştir, satır ekle, sil, hücre sırala,
     elle yapılacak).
  4. Proje genelindeki değişiklikler için aday yazılar bulunur ve AI'ya ayrıca sorulur.
  5. İşlemler DWG'ye uygulanır; her değişikliğin yanına revizyon üçgeni konur; antetler ve revizyon takip
     listesi güncellenir.
  6. Yeni DXF/DWG kaydedilir; raporda görünecek paftalar geçici PDF'e basılır (sonra görüntüleri).
  7. Rapor: her not için yapılan işlemler, önce/sonra/fark görüntüleri, elle yapılacaklar; cevap Excel'i.
     Geçici dosyalar silinir: çıktı klasöründe yeni DWG, rapor, cevap listesi ve plan.json kalır.

Öğrenme (hafiza.py): personel bir koşunun sonucunu onaylarsa (vakalari_onayla) notların işlem planları kaydedilir. Sonraki
koşularda aynı not aynı paftada ve projede gelirse onaylı plan AI'ya sorulmadan yeniden kullanılır; benzer notlarda
onaylı örnekler AI'ya gösterilir. Düzeltme turunda (yönlendirme ya da önceki deneme varken) birebir yeniden kullanım yapılmaz.
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import html
import json
import math
import re
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
import pymupdf
from PIL import Image

from . import ai as ai_mod
from . import ayarlar, dxf_kayit, liste_sayfasi, yazdir
from .ares import ANTET_UST_Y, REV_KODU, Cizim, Degisiklik, Sonuc, rev_sirasi
from .envanter import Envanter, _norm
from .hafiza import Hafiza, vaka_anahtari
from .pdf_yorumlar import YAZISIZ, Yorum, sayfa_gorselleri, yorumlari_cikar

Log = Callable[[str], None]

ESLEME_ESIK = 0.25  # sayfa-pafta görüntü benzerliği alt sınırı
GORSEL_DPI = 110
KESIT_DPI = 170
NOT_BASINA_GORSEL = 6

UYGULANDI, UYARI, ELLE, HATA = "uygulandı", "kontrol edin", "elle yapılacak", "uygulanamadı"
REVIZE = "Revize"  # personelin sohbetle yazdığı revize (Yorum.tur_pdf)
# Tarif edilerek çizim işlemleri (ares_cizim.SerbestCizim); yazı işlemleriyle aynı turda uygulanır
CIZIM_ISLEMLERI = ("yazi_ekle", "cizim", "alan_sil", "tasi", "kopyala", "renk", "blok_ekle", "onceki_revizyonlari_sil",
                   "on_proje_damgasini_sil")
# ``proje_geneli`` karari iki asamalidir: adaylar ve AI karari, personel
# onayindan once planin icine sabitlenir. Uygulama asamasi bu manifest
# olmadan ya da manifest guncel adaylarla uyusmadan asla karar uretmez.
PROJE_GENELI_MANIFEST = "_proje_geneli_manifest"
PROJE_GENELI_MANIFEST_SURUM = 1
PROJE_GENELI_EN_FAZLA_ADAY = 150
# Bir plan ayrı bir terminal oturumunda uygulanacaksa AI'dan gelen serbest
# yanıt yerine yalnız bu sürümlü, JSON paketi kabul edilir.  Paket kaynak
# dosyalarının ve DXF'ten üretilen çizim bağlamının parmak izini taşır.
DONDURULMUS_PLAN_TURU = "ares_dondurulmus_uygulama_plani"
DONDURULMUS_PLAN_SURUM = 1
# Revizyon listesindeki "sayfa" sütununa girmeyen değişiklik türleri (personel de antet alanlarını ve boş alan
# doldurmayı sayfa olarak yazmıyor)
TUR_ANTET_ALANI, TUR_ALAN_DOLDURMA = "antet alanı", "alan doldurma"
SAYFA_DISI_TURLER = ("antet", TUR_ANTET_ALANI, TUR_ALAN_DOLDURMA, "yeni pafta")


class OtomatikHata(RuntimeError):
    pass


@dataclass
class IslemSonucu:
    islem: str
    aciklama: str
    durum: str
    ayrinti: list[str] = field(default_factory=list)  # bilgi ve uyarılar
    degisiklikler: list[int] = field(default_factory=list)  # Sonuc.degisiklikler indisleri
    sorun: bool = False  # ayrıntıda personelin bakması gereken bir uyarı var

    def uyar(self, mesaj: str) -> None:
        self.ayrinti.append(mesaj)
        self.sorun = True

    def sonuclandir(self) -> "IslemSonucu":
        self.durum = (UYARI if self.sorun else UYGULANDI) if self.degisiklikler else HATA
        return self


def _ayni(a: str, b: str) -> bool:
    """AI'nın yazdığı 'eski' ile çizimdeki yazı aynı mı (boşluk, büyük/küçük harf, satır sonu farkı önemsiz)."""
    return _norm(a) in (_norm(b), _norm(b.replace("\n", " / ")))


@dataclass
class NotSonucu:
    yorum: Yorum
    pafta_i: int | None
    benzerlik: float
    plan: dict | None = None
    islemler: list[IslemSonucu] = field(default_factory=list)
    paftalar: list[int] = field(default_factory=list)  # yazılı notlarda programın/AI'nın seçtiği paftalar
    cevap: str | None = None  # personelin revizeyle değiştirdiği müşteri cevabı (yoksa planınki)

    def guven_isle(self) -> None:
        """AI bu notu yorumlarken emin değilse uygulanan işlemler 'kontrol edin' olarak işaretlenir."""
        guven = (self.plan or {}).get("guven")
        if guven in ("dusuk", "orta"):
            ad = {"dusuk": "düşük", "orta": "orta"}[guven]
            for i in self.islemler:
                if i.durum == UYGULANDI:
                    i.durum = UYARI
                    i.sorun = True
                    i.ayrinti.append(f"AI bu notu yorumlarken emin değildi (güven: {ad}); yapılan değişikliği "
                                     "müşteri notuyla karşılaştırıp kontrol edin.")

    @property
    def durum(self) -> str:
        if self.plan is None:
            return "AI planı alınamadı"
        if not self.islemler:
            return "Metin cevap" if self.plan.get("tur") != "ARES değişikliği" else "İşlem yok"
        d = {i.durum for i in self.islemler}
        if d == {UYGULANDI}:
            return "Uygulandı"
        if UYGULANDI in d or UYARI in d:
            return "Kısmen uygulandı / kontrol edin"
        return "Elle yapılacak" if d <= {ELLE} else "Uygulanamadı"


# ---- sayfa eşleme --------------------------------------------------------------
def _imza(sayfa) -> np.ndarray:
    from .kontrol import _imza as imza

    return imza(sayfa)


def sayfalari_eslestir(musteri_pdf: Path, once_pdf: Path, once_sira: list[int]) -> dict[int, tuple[int, float]]:
    """Müşteri PDF'inin her sayfasını (1'den) "önce" basımındaki bir paftaya eşler: {sayfa: (pafta indisi, benzerlik)}.
    Sıra koşulu yok (müşteri PDF'inin sayfa sırası çizimdeki sıradan farklı olabilir); en benzer çiftler önce."""
    from .kontrol import _benzerlik

    with pymupdf.open(musteri_pdf) as a, pymupdf.open(once_pdf) as b:
        ia = [_imza(p) for p in a]
        ib = [_imza(p) for p in b]
    s = np.array([[_benzerlik(x, y) for y in ib] for x in ia]) if ia and ib else np.zeros((len(ia), len(ib)))
    ciftler = sorted(((s[i, j], i, j) for i in range(len(ia)) for j in range(len(ib))), reverse=True)
    es: dict[int, tuple[int, float]] = {}
    kullanilan = set()
    for v, i, j in ciftler:
        if v < ESLEME_ESIK:
            break
        if i + 1 in es or j in kullanilan:
            continue
        es[i + 1] = (once_sira[j], float(v))
        kullanilan.add(j)
    return es


def son_sira(eslesme: dict[int, tuple[int, float]], tahmini: list[int]) -> list[int]:
    """Yeni revizyonun sayfa sırası (müşteri PDF numaralaması; revizyon listesinin sayfa sütunu için): müşterinin
    sayfa sırası; PDF'te olmayan paftalar tahmini sıradaki
    önceki paftanın arkasına."""
    sira = [eslesme[s][0] for s in sorted(eslesme)]
    for k, i in enumerate(tahmini):
        if i in sira:
            continue
        onceki = next((tahmini[j] for j in range(k - 1, -1, -1) if tahmini[j] in sira), None)
        sira.insert(sira.index(onceki) + 1 if onceki is not None else 0, i)
    return sira


# ---- yazılı notlar, yönlendirme, önceki deneme ------------------------------------
YAZILI = "Yazılı"


def yazili_notlari_ayir(metin: str, baslangic: int) -> list[Yorum]:
    """Personelin yazdığı notlar (müşteri PDF'te işaretlemediyse ya da PDF yoksa): her dolu satır ayrı bir not."""
    sonuc: list[Yorum] = []
    for satir in (metin or "").splitlines():
        satir = re.sub(r"^\s*(?:[-•*]|\d+[.)])\s*", "", satir).strip()
        if satir:
            sonuc.append(Yorum(no=baslangic + len(sonuc), sayfa=0, yazar="Yazılı talimat", tarih="", metin=satir,
                               tur_pdf=YAZILI, konum=[0.0, 0.0, 0.0, 0.0]))
    return sonuc


def onceki_ozeti(onceki) -> str:
    """Önceki denemenin plan.json'undan (yol ya da sözlük) AI'ya gösterilecek kısa özet; yoksa ''."""
    if not onceki:
        return ""
    if isinstance(onceki, (str, Path)):
        try:
            onceki = json.loads(Path(onceki).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""
    satirlar = []
    for n in onceki.get("notlar", []):
        konum = f"sayfa {n['sayfa']}" if n.get("sayfa") else "yazılı"
        satirlar.append(f'#{n["no"]} ({konum}) "{str(n.get("metin", ""))[:110]}" → {n.get("durum", "")}')
        islemler = n.get("islemler")
        if islemler:
            for i in islemler[:6]:
                ek = f" [{str(i['ayrinti'][0])[:110]}]" if i.get("ayrinti") else ""
                satirlar.append(f'   - {i["durum"]}: {str(i["aciklama"])[:150]}{ek}')
        else:  # sadece plan koşusu: işlemler uygulanmadı, planlananlar
            for i in ((n.get("plan") or {}).get("islemler") or [])[:6]:
                satirlar.append(f'   - planlandı: {str(i.get("islem"))}: {str(i.get("aciklama_tr", ""))[:150]}')
    if onceki.get("yonlendirme"):
        satirlar.append("Önceki turda personelin verdiği yönlendirme: " + str(onceki["yonlendirme"])[:600])
    return "\n".join(satirlar)[:7000]


def _ek_baglam(yonlendirme: str, onceki_metin: str) -> str:
    parcalar = []
    if onceki_metin:
        parcalar.append("Önceki deneme (aynı girdilerle yapıldı; her notun sonucu ve işlemleri):\n" + onceki_metin)
    if yonlendirme:
        parcalar.append("Personel yönlendirmesi (öncelikli):\n" + yonlendirme)
    return "\n\n".join(parcalar)


# ---- AI istekleri --------------------------------------------------------------
def _yuzde(kutu: list[float], gen: float, yuk: float) -> tuple[float, float, float, float]:
    return (100 * kutu[0] / gen, 100 * kutu[1] / yuk, 100 * kutu[2] / gen, 100 * kutu[3] / yuk)


def _istek_metni(y: Yorum, sayfa_sayisi: int, sayfa_boyutu: tuple[float, float], ns: NotSonucu, c: Cizim,
                 env: Envanter, hucre_ozetleri: dict[int, str], tum_notlar: str,
                 pafta_listesi: str, ek: str = "") -> str:
    gen, yuk = sayfa_boyutu
    x0, y0, x1, y1 = _yuzde(y.konum, gen, yuk)
    # Bu satır, AI planından önce çalışan hedef denetiminin yazı kimliklerini
    # doğru PDF/DWG sayfasıyla bağlaması için kasıtlı olarak ayrı tutulur.
    parcalar = [f"Sayfa {y.sayfa}", f'Not #{y.no} (sayfa {y.sayfa}/{sayfa_sayisi}, yazar: {y.yazar or "-"}): "{y.metin}"']
    if y.metin == YAZISIZ:
        parcalar.append("Bu not yazısızdır: müşteri sayfada sadece bir çizgi/kutu işareti koymuş. İşaretin neyi "
                        "gösterdiği açık değilse 'Soru / belirsiz' de.")
    if y.cevap_verilen:
        parcalar.append(f"Bu not #{y.cevap_verilen} numaralı nota cevaptır.")
    parcalar.append(f"Notun kutusu (soldan/üstten %): x {x0:.1f}-{x1:.1f}, y {y0:.1f}-{y1:.1f}.")
    for r in y.isaretler:
        a = _yuzde(r, gen, yuk)
        parcalar.append(f"Notun işareti (turuncu): x {a[0]:.1f}-{a[2]:.1f}, y {a[1]:.1f}-{a[3]:.1f}.")
    if ns.pafta_i is None:
        parcalar.append("Bu sayfa DWG'deki paftalarla eşleştirilemedi; yazı listesi yok. Sadece 'elle' işlemi ya da "
                        "metin cevap verebilirsin.")
    else:
        p = c.paftalar[ns.pafta_i]
        parcalar.append(f"Bu sayfa DWG'de '{p.ad}' paftasıdır (görüntü benzerliği {ns.benzerlik:.2f}).")
        if ns.pafta_i in hucre_ozetleri:
            parcalar.append("Bu paftadaki hücreler (soldan sağa; ilk etiket hücre etiketi):\n"
                            + hucre_ozetleri[ns.pafta_i])
        liste, kisa = env.pafta_metni(ns.pafta_i, (x0, y0, x1, y1))
        parcalar.append("Paftadaki yazılar" + (" (çok olduğu için notun çevresindekiler)" if kisa else "")
                        + " — kimlik [x=soldan %, y=üstten %, h=yükseklik mm] \"yazı\":\n" + liste)
    parcalar.append("Projedeki paftalar (müşteri PDF'indeki sayfa numarasıyla):\n" + pafta_listesi)
    parcalar.append("Belgedeki tüm notlar (bağlam için):\n" + tum_notlar)
    if ek:
        parcalar.append(ek)
    parcalar.append("İlk görüntü sayfanın tamamı, ikinci görüntü notun yakın görünüşü.")
    return "\n\n".join(parcalar)


def _yazili_istek_metni(y: Yorum, ns: NotSonucu, c: Cizim, env: Envanter, hucre_ozetleri: dict[int, str],
                        tum_notlar: str, pafta_listesi: str, pafta_sayfa: dict[int, int], ek: str) -> str:
    """PDF'te işaretli olmayan yazılı not: yeri bilinmediği için AI'nın seçtiği paftaların tamamı verilir."""
    parcalar = [f'Yazılı talimat #{y.no} (yazar: {y.yazar}): "{y.metin}"',
                "Bu talimat PDF'te işaretli değildir; yeri bilinmiyor."]
    if not ns.paftalar:
        parcalar.append("Program bu talimatla ilişkili bir sayfa seçemedi; yazı listesi yok. Sadece 'elle' işlemi ya da "
                        "metin cevap verebilirsin.")
    else:
        parcalar.append("Programın seçtiği paftalar: " + ", ".join(
            f"sayfa {pafta_sayfa.get(i, '?')} ({c.paftalar[i].ad})" for i in ns.paftalar) + ".")
        for i in ns.paftalar:
            ad = f"sayfa {pafta_sayfa.get(i, '?')} {c.paftalar[i].ad}"
            if i in hucre_ozetleri:
                parcalar.append(f"{ad} hücreleri (soldan sağa; ilk etiket hücre etiketi):\n" + hucre_ozetleri[i])
            liste, kisa = env.pafta_metni(i, None, en_fazla=700 if len(ns.paftalar) == 1 else 450, ilgi=y.metin)
            parcalar.append(f"{ad} yazıları" + (" (çok olduğu için notla ilgili olanlar öne alındı)" if kisa else "")
                            + " — kimlik [x=soldan %, y=üstten %, h=yükseklik mm] \"yazı\":\n" + liste)
    parcalar.append("Projedeki paftalar (sayfa numarasıyla):\n" + pafta_listesi)
    parcalar.append("Belgedeki tüm notlar (bağlam için):\n" + tum_notlar)
    if ek:
        parcalar.append(ek)
    if ns.paftalar:
        parcalar.append("Görüntüler seçilen paftaların tamamıdır, yukarıdaki sırayla.")
    return "\n\n".join(parcalar)


def _aday_metni(ns: NotSonucu, islem: dict, adaylar: list[dict], c: Cizim, sayfa_no: dict[int, int],
                env: Envanter) -> str:
    """Proje geneli değişiklikte AI'ya verilen aday listesi: her aday için geçtiği yerler ve bağlamı
    (antette: sayfanın seri no / ürün adı gibi değişen alanları; gövdede: hücre etiketi)."""
    satirlar = []
    for g in adaylar:
        yerler = []
        for k in sorted(g["kayitlar"], key=lambda k: sayfa_no.get(k.pafta_i, 999))[:6]:
            ad = f"s.{sayfa_no[k.pafta_i]}" if k.pafta_i in sayfa_no else c.paftalar[k.pafta_i].ad
            lx, ly = c.paftalar[k.pafta_i].yerel(k.m.x, k.m.y)
            if ly < ANTET_UST_Y:
                diger = [y for y in env.antet_degisken(k.pafta_i) if _norm(y) != _norm(g["yazi"])][:5]
                ad += " antet" + (f" [{'; '.join(diger)}]" if diger else "")
            else:
                etiket = env.hucre_etiketi(k)
                if etiket:
                    ad += f" [hücre {etiket}]"
            yerler.append(ad)
        fazla = len(g["kayitlar"]) - len(yerler)
        satirlar.append(f'{g["id"]}: "{g["yazi"]}" — {len(g["kayitlar"])} yerde: '
                        + ", ".join(yerler) + (f" ve {fazla} yer daha" if fazla > 0 else ""))
    return (f'Müşteri notu #{ns.yorum.no}: "{ns.yorum.metin}"\n'
            f'İstenen değişiklik: {islem.get("aciklama_tr") or ns.plan.get("ozet_tr", "")}\n'
            f'Örnek: "{islem.get("eski", "")}" -> "{islem.get("yeni", "")}"\n\n'
            "Aday yazılar (kimlik: yazı — geçtiği yer sayısı, yerler):\n" + "\n".join(satirlar))


# ---- işlemleri uygulama ----------------------------------------------------------
class Uygulayici:
    def __init__(self, c: Cizim, env: Envanter, rev_kodu: str, sonuc: Sonuc, sayfa_pafta: dict[int, int], iz: dict | None = None):
        self.c, self.env, self.kod, self.sonuc = c, env, rev_kodu, sonuc
        self.sayfa_pafta = sayfa_pafta
        # iz: revizeler boyunca ortak; "ilk_yazi": {tutamaç: yazının özgün hali}, "ucgen": {tutamaç: o yazı için konulan üçgenin
        # varlık tutamaçları}. Bir revize yazıyı özgün haline döndürürse programın koyduğu üçgen de kaldırılır.
        self.iz = iz if iz is not None else {"ilk_yazi": {}, "ucgen": {}}
        self.degisen: set[int] = set()  # id(varlık): aynı yazı iki kez değişmesin
        self.kayma: dict[int, float] = {}  # hücre sıralamasıyla taşınan varlıkların x kayması
        self.sn_yapildi: set[str] = set()  # seri numarası önekleri; aynı numaralama bir kez güncellenir
        self.sn_atla: set[int] = set()  # hücre sıra satırlarının varlıkları (seri no güncellemesinde atlanır)
        self.yalniz_bu: set[str] = set()  # önceki revizyonların silineceği yerler: "antet", "liste"
        self.yalniz_kayitlari: list[IslemSonucu] = []

    def _degistir(self, m, p, yeni: str, tur: str, aciklama: str, r: IslemSonucu, ucgen: bool = True) -> int | None:
        if id(m.e) in self.degisen:
            r.uyar(f"'{m.yazi}' ({p.ad}) başka bir işlemle zaten değişti; atlandı.")
            return None
        eski = m.yazi
        tutamac = m.e.dxf.handle
        ilk = self.iz["ilk_yazi"].setdefault(tutamac, eski)
        uyari = self.c.yaziyi_yaz(m, yeni)
        if uyari:
            r.uyar(f"{p.ad}: {uyari}")
        self.degisen.add(id(m.e))
        if _norm(yeni) == _norm(ilk) and _norm(eski) != _norm(ilk):  # özgün haline döndü: daha önce konulan üçgen kalkar
            for t in self.iz["ucgen"].pop(tutamac, []):
                e = self.c.doc.entitydb.get(t)
                if e is not None and e.is_alive:
                    self.c.msp.delete_entity(e)
            self.c.engelleri_sifirla()
            r.ayrinti.append(f"'{yeni}' özgün haline döndü; revizyon üçgeni kaldırıldı.")
            ucgen = False
        n = len(self.sonuc.degisiklikler)
        # Antet tablosundaki alanlara (müşteri, proje no...) üçgen konmaz; revizyon satırı zaten kayıttır.
        antette = p.yerel(m.x, m.y)[1] < ANTET_UST_Y
        if antette:
            tur = TUR_ANTET_ALANI
        elif not re.search(r"[^\W_]", eski):
            tur = TUR_ALAN_DOLDURMA  # "- - -", "_ _ _" yer tutucusunu doldurma
        ucgenler = self.c.isaretle(m.e, p, self.kod, self.sonuc, tur, aciklama or f"'{eski}' → '{yeni}'",
                                   ucgen=ucgen and not antette)
        if ucgenler:
            self.iz["ucgen"].setdefault(tutamac, []).extend(e.dxf.handle for e in ucgenler)
        dx = self.kayma.get(id(m.e))
        if dx and n < len(self.sonuc.degisiklikler):
            d = self.sonuc.degisiklikler[n]
            d.once_bolge = (d.bolge[0] - dx, d.bolge[1], d.bolge[2] - dx, d.bolge[3])
        return n

    def onceki_revizyonlari_sil(self, ns: NotSonucu, isl: dict) -> IslemSonucu:
        """Antet revizyon tablosunda ve/veya revizyon takip listesinde yalnız bu revizyon kalır. Asıl iş, revizyon satırları
        yazılırken yapılır (uygula'nın sonu); sonucu oradan bu kayda işlenir."""
        nerede = str(isl.get("nerede") or "").strip().lower()
        yerler = {"antet": ("antet",), "liste": ("liste",)}.get(nerede, ("antet", "liste"))
        ad = {"antet": "antetlerdeki revizyon tablosunda", "liste": "revizyon takip listesinde"}
        r = IslemSonucu("onceki_revizyonlari_sil", f"{' ve '.join(ad[y] for y in yerler).capitalize()} yalnız {self.kod} kalır", UYGULANDI)
        self.yalniz_bu.update(yerler)
        self.yalniz_kayitlari.append(r)
        return r

    def on_proje_damgasini_sil(self, ns: NotSonucu, isl: dict) -> IslemSonucu:
        """Final revizyonda tüm paftalardaki "PRELIMINARY DRAWING" damgası kalkar (revizyon üçgeni konmaz)."""
        r = IslemSonucu("on_proje_damgasini_sil", "'PRELIMINARY DRAWING' damgası silinecek", UYGULANDI)
        damgalar = self.c.on_proje_damgalari()
        for e in damgalar:
            self.c.msp.delete_entity(e)
        if damgalar:
            r.ayrinti.append(f"{len(damgalar)} damga silindi.")
        else:
            r.durum = HATA
            r.uyar("Çizimde 'PRELIMINARY DRAWING' damgası bulunamadı.")
        return r

    def yazi_degistir(self, ns: NotSonucu, isl: dict) -> IslemSonucu:
        r = IslemSonucu("yazi_degistir", f"'{isl.get('eski', '')}' → '{isl.get('yeni', '')}'", HATA)
        k = self.env.bul(isl.get("hedef", ""))
        yeni = isl.get("yeni", "")
        if not yeni.strip():
            r.uyar("Yeni yazı boş; değişiklik yapılmadı.")
            return r
        if k is None or (isl.get("eski") and not _ayni(isl["eski"], k.m.yazi)):
            if isl.get("_hedef_dogrulandi"):
                r.uyar(f"Doğrulanmış hedef artık güncel çizimle uyuşmuyor: {isl.get('hedef')}. İşlem uygulanmadı.")
                return r
            # Kimlik yanlışsa notun paftasında 'eski' yazısını ara
            adaylar = [x for x in (self.env.pafta_kayitlari[ns.pafta_i] if ns.pafta_i is not None else [])
                       if _ayni(isl.get("eski", ""), x.m.yazi)]
            if len(adaylar) == 1:
                r.uyar(f"AI'nın verdiği kimlik ({isl.get('hedef')}) yazıyla uyuşmadı; aynı paftadaki "
                       f"'{adaylar[0].m.yazi}' yazısı kullanıldı.")
                k = adaylar[0]
            else:
                r.uyar(f"Hedef yazı bulunamadı (kimlik {isl.get('hedef')}, yazı '{isl.get('eski')}').")
                return r
        p = self.c.paftalar[k.pafta_i]
        eski_yazi = k.m.yazi
        n = self._degistir(k.m, p, yeni, "yazı", f"'{eski_yazi}' → '{yeni}'", r)
        if n is not None:
            r.degisiklikler.append(n)
        if isl.get("her_yerde"):
            yakin = (isl.get("yakin") or "").strip() or None
            ayni_alan = not yakin and not re.search(r"[^\W_]", eski_yazi)  # harf/rakam yok: yer tutucu
            sutun_eslemesi = False
            if ayni_alan:
                # "- - -", "_ _ _" gibi yer tutucular: sadece diğer paftalardaki aynı antet/kapak alanı
                digerleri = self._ayni_alan(k, eski_yazi)
            else:
                kars = self._sutun_karsiliklari(k, eski_yazi)
                if kars is not None:
                    # Yazı bir hücre sütununda: aynı hücrenin diğer paftalardaki sütunundaki aynı yazı değişir. AI'nın
                    # 'yakin' alanı yok sayılır: çoğu zaman tüm hücrelerde ortak bir kod ya da hücrenin kendi adını verir
                    # ve başka hücrelerin yazısını da değiştirir.
                    digerleri, n_diger, n_eslesen = kars
                    sutun_eslemesi = True
                    if n_diger and not n_eslesen:
                        r.uyar("Diğer paftalarda aynı hücrenin sütunu eşlenemedi; aynı yazıyı oralarda elle değiştirin.")
                else:
                    # sütun yok (kapak, antet alanı): yakin varsa o yazının altındakiler, yoksa projedeki tüm aynı yazılar
                    digerleri = [(m, pp) for m, pp in self.c.eslesenler(eski_yazi, yakin) if m.e is not k.m.e]
            for m, pp in digerleri:
                n = self._degistir(m, pp, yeni, "yazı", f"'{eski_yazi}' → '{yeni}'"
                                   + (f" ({yakin} sütunu)" if yakin else ""), r)
                if n is not None:
                    r.degisiklikler.append(n)
            r.ayrinti.append(f"Başka {len(digerleri)} yerde daha değişti"
                             + (f" ('{yakin}' sütununda)" if yakin and not sutun_eslemesi else "")
                             + (" (diğer paftalardaki aynı antet alanı)" if ayni_alan else "")
                             + (" (aynı hücrenin sütunu)" if sutun_eslemesi else "") + ".")
        return r.sonuclandir()

    def _sutun_karsiliklari(self, k, eski: str) -> tuple[list, int, int] | None:
        """Yazı bir hücre sütunundaysa: diğer hücre dizili paftalarda aynı hücrenin sütunundaki aynı yazılar
        (sütunlar başlık tablosu etiketlerinin örtüşmesiyle eşlenir). Döner: (yazılar, hücre dizili diğer pafta sayısı,
        sütunu eşlenen pafta sayısı); yazı hücre sütununda değilse None."""
        from . import hucreler

        def dizi(i):
            p = self.c.paftalar[i]
            if not self.env.hucre_listesi_gerekli(p):
                return None
            try:
                return hucreler.hucreleri_bul(self.c, p)
            except Exception:
                return None

        d1 = dizi(k.pafta_i)
        if d1 is None:
            return None
        j1 = next((j for j, sut in enumerate(d1.sutunlar) if sut.sol < k.m.x < sut.sag and k.m.y < d1.ust), None)
        if j1 is None:
            return None
        digerleri = [(i, d2) for i in range(len(self.c.paftalar)) if i != k.pafta_i and (d2 := dizi(i)) is not None]
        hedef = {_norm(x) for x in d1.sutunlar[j1].etiketler} - {_norm(k.m.yazi), _norm(eski)}
        hedef_konum = {_norm(x) for x in d1.sutunlar[j1].sira_etiketleri}
        if not hedef and not hedef_konum:
            return [], len(digerleri), 0
        sonuc, eslesen = [], 0
        for i, d2 in digerleri:
            # puan: hareketli etiketlerin örtüşmesi; eşitlikte konum etiketlerinin (H01, SN...) örtüşmesi
            puanlar = [((len(hedef & {_norm(x) for x in sut.etiketler}) / len(hedef) if hedef else 0.0,
                         len(hedef_konum & {_norm(x) for x in sut.sira_etiketleri})), sut) for sut in d2.sutunlar]
            en_iyi = max(puanlar, key=lambda t: t[0])
            esit = [sut for puan, sut in puanlar if puan == en_iyi[0]]
            if len(esit) > 1 or (en_iyi[0][0] < 0.5 and not en_iyi[0][1]):
                continue  # sütun belirsiz ya da eşleşmiyor: bu pafta atlanır
            eslesen += 1
            sut = en_iyi[1]
            p2 = self.c.paftalar[i]
            sonuc += [(m, p2) for m in self.c.metinler
                      if _norm(m.yazi) == _norm(eski) and p2.icinde(m.x, m.y) and sut.sol < m.x < sut.sag
                      and m.y < d2.ust and m.e is not k.m.e]
        return sonuc, len(digerleri), eslesen

    def _ayni_alan(self, k, yazi: str) -> list:
        """Hedef yazıyla aynı antet konumunda ve aynı içerikte olan, diğer paftalardaki yazılar (antet ve kapak
        bloklarının yerel koordinatları ortaktır)."""
        p = self.c.paftalar[k.pafta_i]
        lx, ly = p.yerel(k.m.x, k.m.y)
        sonuc = []
        for q in self.c.paftalar:
            if q is p:
                continue
            for m in self.c.metinler:
                if m.yazi == yazi and q.icinde(m.x, m.y):
                    mx, my = q.yerel(m.x, m.y)
                    if abs(mx - lx) < 3 and abs(my - ly) < 1:
                        sonuc.append((m, q))
        return sonuc

    def satir_ekle(self, ns: NotSonucu, isl: dict) -> IslemSonucu:
        hucreler = []
        r = IslemSonucu("satir_ekle", "Yeni satır: " + " ".join(h.get("yeni", "") for h in isl.get("hucreler", [])),
                        HATA)
        for h in isl.get("hucreler", []):
            k = self.env.bul(h.get("id", ""))
            if k is None:
                r.uyar(f"Kopyalanacak yazı bulunamadı: {h.get('id')}")
                return r
            hucreler.append((k.m, h.get("yeni", "")))
        if not hucreler:
            r.uyar("Kopyalanacak satır verilmedi.")
            return r
        uyari_oncesi = len(self.sonuc.uyarilar)
        n = len(self.sonuc.degisiklikler)
        if self.c.satir_ekle(hucreler, self.kod, self.sonuc, etiket=f"Not #{ns.yorum.no}"):
            r.degisiklikler.append(n)
        for u in self.sonuc.uyarilar[uyari_oncesi:]:
            r.uyar(u)
        del self.sonuc.uyarilar[uyari_oncesi:]
        return r.sonuclandir()

    def yazi_sil(self, ns: NotSonucu, isl: dict) -> IslemSonucu:
        k = self.env.bul(isl.get("hedef", ""))
        r = IslemSonucu("yazi_sil", f"'{isl.get('eski') or (k.m.yazi if k else '')}' silinecek", HATA)
        if k is None:
            r.uyar(f"Silinecek yazı bulunamadı: {isl.get('hedef')}")
            return r
        if isl.get("_hedef_dogrulandi") and isl.get("hedef_metin") and not _ayni(isl["hedef_metin"], k.m.yazi):
            r.uyar(f"Doğrulanmış hedef artık güncel çizimle uyuşmuyor: {isl.get('hedef')}. İşlem uygulanmadı.")
            return r
        n = len(self.sonuc.degisiklikler)
        self.c.yaziyi_sil(k.m, self.c.paftalar[k.pafta_i], self.kod, self.sonuc)
        r.degisiklikler.append(n)
        return r.sonuclandir()

    def hucre_sirala(self, ns: NotSonucu, isl: dict) -> IslemSonucu:
        from . import hucreler

        sira = [s for s in isl.get("sira", []) if s.strip()]
        r = IslemSonucu("hucre_sirala", "Hücre sırası: " + " | ".join(sira), HATA)
        sayfalar = isl.get("sayfalar") or [ns.yorum.sayfa]
        paftalar = []
        for s in sayfalar:
            if s in self.sayfa_pafta:
                paftalar.append(self.sayfa_pafta[s])
            else:
                r.uyar(f"Sayfa {s} DWG'de bulunamadı.")
        # Aynı hücre dizisinin (aynı etiketler) bulunduğu diğer paftalar da aynı sıraya getirilir: tek hat,
        # görünüş, ark sensör yerleşimi gibi paftalar tutarlı kalmalı.
        eklenen = []
        for i, p in enumerate(self.c.paftalar):
            if i in paftalar or not self.env.hucre_listesi_gerekli(p):
                continue
            d = hucreler.hucreleri_bul(self.c, p)
            if d is not None and hucreler.eslestir(d, sira)[0] is not None:
                paftalar.append(i)
                eklenen.append(p.ad)
        if eklenen:
            r.ayrinti.append("Aynı hücre dizisi bulunan şu paftalar da aynı sıraya getirildi: " + ", ".join(eklenen))
        sn_bilgi = None  # (sütun başına seri no, yeni sıra) — ilk sıralanan paftadan
        for i in dict.fromkeys(paftalar):
            p = self.c.paftalar[i]
            dizi = hucreler.hucreleri_bul(self.c, p)
            if dizi is None:
                r.uyar(f"{p.ad}: hücre sütunları bulunamadı; sıralama elle yapılmalı.")
                continue
            yeni, hata = hucreler.eslestir(dizi, sira)
            if yeni is None:
                r.uyar(f"{p.ad}: {hata}; sıralama elle yapılmalı. Paftadaki hücreler: {dizi.ozet()}")
                continue
            if yeni == list(range(len(yeni))):
                r.ayrinti.append(f"{p.ad}: sıra zaten istenen gibi.")
                continue
            sn_once = hucreler.sn_listesi(dizi)
            self.sn_atla |= {id(e) for e in dizi.sira_satiri}  # sıra satırları yerinde kalır, sayıları değişmez
            if sn_once and sn_bilgi is None:
                sn_bilgi = (sn_once, list(yeni))
            sonuc = hucreler.sirala(self.c, dizi, yeni)
            for k, v in sonuc["varlik_kayma"].items():
                self.kayma[k] = self.kayma.get(k, 0.0) + v
            self.c.engelleri_sifirla()
            self.c.metinler = self.c._metinleri_topla()
            # Üçgen tablonun sol üst köşesinin yanına; değişiklik bölgesi tüm hücre dizisi
            from ezdxf.math import BoundingBox

            from .ares import UCGEN_TABAN

            ilk = dizi.sutunlar[0]
            mm = p.olcek
            kose = BoundingBox([(ilk.sol, dizi.ust + 0.5 * mm), (ilk.sol + 0.1 * mm, dizi.ust + 0.6 * mm)])
            self.c.rev_isareti_ekle(*self.c._bos_yer_bul(kose, p.olcek), p.olcek, self.kod)
            self.sonuc.degisiklikler.append(Degisiklik(
                p.ad, "hücre sırası", "Hücre sırası değişti: " + " | ".join(dizi.sutunlar[j].ad for j in yeni),
                (ilk.sol - 5 * mm, dizi.alt - 15 * mm, dizi.sutunlar[-1].sag + 5 * mm,
                 dizi.ust + 4 * mm + UCGEN_TABAN * mm)))
            r.degisiklikler.append(len(self.sonuc.degisiklikler) - 1)
            r.uyar(f"{p.ad}: {sonuc['tasinan']} öğe taşındı; birden çok hücreye yayılan {sonuc['yerinde']} öğe "
                   "yerinde kaldı. İlk/son hücrenin çevresindeki ortak etiketleri (bara adı vb.) kontrol edin.")
        if sn_bilgi and sn_bilgi[0][0][0] not in self.sn_yapildi:
            self.sn_yapildi.add(sn_bilgi[0][0][0])
            self._sn_guncelle(sn_bilgi[0], sn_bilgi[1], r)
        return r.sonuclandir()

    def _sn_guncelle(self, sn: list[tuple[str, int, int]], yeni: list[int], r: IslemSonucu) -> None:
        """Hücre sırası değişince seri numaraları konuma göre yeniden verilir: tablodaki SN satırı yerinde kalır
        (numara konuma aittir); grup sayfalarının antetindeki ve gövdesindeki küçük tablolardaki
        'SN 123456-01/02' alanları hücrelerin yeni konumlarına göre güncellenir (hücre eski numarasından yeni
        numarasına gider). Revizyon üçgeni konmaz."""
        onek = sn[0][0]
        harita = {sn[j][1]: sn[konum][1] for konum, j in enumerate(yeni)}  # eski numara -> yeni numara
        if all(k == v for k, v in harita.items()):
            return
        desen = re.compile("^" + re.escape(re.sub(r"\s+", " ", onek)) + r"(\d+(?:/\d+)*)$")
        sayi = 0
        for q in self.c.paftalar:
            for m in list(self.c.metinler):
                if not q.icinde(m.x, m.y) or id(m.e) in self.sn_atla:
                    continue
                es = desen.match(re.sub(r"\s+", " ", m.yazi))
                if not es:
                    continue
                eski_sayilar = es.group(1).split("/")
                if any(int(x) not in harita for x in eski_sayilar):
                    continue
                hane = len(eski_sayilar[0])
                yeni_yazi = onek + "/".join(f"{x:0{hane}d}" for x in sorted({harita[int(x)] for x in eski_sayilar}))
                if yeni_yazi != m.yazi and self._degistir(m, q, yeni_yazi, "seri no",
                                                          f"Seri no: '{m.yazi}' → '{yeni_yazi}'", r, ucgen=False) is not None:
                    sayi += 1
        if sayi:
            r.ayrinti.append(f"Seri numaraları hücrelerin yeni konumuna göre güncellendi: {sayi} yazı "
                             f"({', '.join(f'{k:02d}→{v:02d}' for k, v in harita.items() if k != v)}).")

    def proje_geneli(self, ns: NotSonucu, isl: dict, adaylar: list[dict], karar: dict | None) -> IslemSonucu:
        r = IslemSonucu("proje_geneli", isl.get("aciklama_tr") or f"'{isl.get('eski')}' → '{isl.get('yeni')}'", HATA)
        if not adaylar:
            r.uyar("Projede aranan ifadeleri içeren yazı bulunamadı: " + ", ".join(isl.get("arama", [])))
            return r
        if karar is None:
            r.uyar("AI aday yazılar için karar veremedi; değişiklik elle yapılmalı.")
            return r
        gruplar = {g["id"]: g for g in adaylar}
        sayi = 0
        for k in karar.get("kararlar", []):
            g = gruplar.get(k.get("id", ""))
            if g is None or not k.get("degistir") or not k.get("yeni", "").strip():
                continue
            for kayit in g["kayitlar"]:
                n = self._degistir(kayit.m, self.c.paftalar[kayit.pafta_i], k["yeni"], "yazı",
                                   f"'{g['yazi']}' → '{k['yeni']}'", r)
                if n is not None:
                    r.degisiklikler.append(n)
                    sayi += 1
        degismeyen = [g["yazi"] for g in adaylar
                      if not any(k.get("id") == g["id"] and k.get("degistir") for k in karar.get("kararlar", []))]
        r.ayrinti.append(f"{sayi} yazı değişti. Değiştirilmeyen adaylar: "
                         + (", ".join(f"'{y}'" for y in degismeyen[:15]) or "yok")
                         + (f" ve {len(degismeyen) - 15} tane daha" if len(degismeyen) > 15 else ""))
        if not r.degisiklikler:
            r.uyar("AI adaylardan hiçbirini değiştirmedi.")
            r.durum = UYARI
            return r
        return r.sonuclandir()

    # ---- tarif edilerek çizim (ares_cizim) ----------------------------------------------------
    def _serbest_pafta(self, ns: NotSonucu, isl: dict) -> int | None:
        sayfa = int(isl.get("sayfa") or 0)
        if sayfa in self.sayfa_pafta:
            return self.sayfa_pafta[sayfa]
        k = self.env.bul(str(isl.get("hedef") or "")) if str(isl.get("hedef") or "").strip() else None
        if k is not None:
            return k.pafta_i
        return ns.pafta_i

    def _serbest(self, ad: str, ns: NotSonucu, isl: dict) -> IslemSonucu:
        from . import ares_cizim

        r = IslemSonucu(ad, isl.get("aciklama_tr") or ad, HATA)
        i = self._serbest_pafta(ns, isl)
        if i is None:
            r.uyar(f"Sayfa bulunamadı (sayfa {isl.get('sayfa') or '-'}).")
            return r
        p = self.c.paftalar[i]
        s = ares_cizim.SerbestCizim(self.c, self.env)
        try:
            if ad == "alan_sil":
                aciklama, kutu, uyarilar = s.alan_sil(p, isl)
            else:
                fonk = {"yazi_ekle": s.yazi_ekle, "cizim": s.cizim, "tasi": s.tasi, "renk": s.renk, "blok_ekle": s.blok_ekle,
                        "kopyala": lambda pp, ii: s.tasi(pp, ii, kopya=True)}[ad]
                aciklama, varliklar, uyarilar = fonk(p, isl)
                kutu = ares_cizim._kutu(varliklar)
        except ares_cizim.SecimHatasi as e:
            r.uyar(str(e))
            return r
        for u in uyarilar:
            r.uyar(u)
        if isl.get("aciklama_tr") and aciklama not in isl["aciklama_tr"]:
            r.ayrinti.append(aciklama)
        n = len(self.sonuc.degisiklikler)
        ares_cizim.isaretle(self.c, p, kutu, self.kod, self.sonuc, "çizim", isl.get("aciklama_tr") or aciklama)
        r.degisiklikler.append(n)
        return r.sonuclandir()

    def yazi_ekle(self, ns, isl):
        return self._serbest("yazi_ekle", ns, isl)

    def cizim(self, ns, isl):
        return self._serbest("cizim", ns, isl)

    def alan_sil(self, ns, isl):
        return self._serbest("alan_sil", ns, isl)

    def tasi(self, ns, isl):
        return self._serbest("tasi", ns, isl)

    def kopyala(self, ns, isl):
        return self._serbest("kopyala", ns, isl)

    def renk(self, ns, isl):
        return self._serbest("renk", ns, isl)

    def blok_ekle(self, ns, isl):
        return self._serbest("blok_ekle", ns, isl)


# ---- öğrenme: onaylı vakalar ------------------------------------------------------
def _islem_metni(i: dict) -> str:
    ad = i.get("islem", "")
    if ad in ("yazi_degistir", "proje_geneli"):
        s = f"{ad} '{i.get('eski', '')}' → '{i.get('yeni', '')}'"
        if ad == "proje_geneli" and i.get("arama"):
            s += f" (aranan: {', '.join(map(str, i['arama']))})"
        if i.get("her_yerde"):
            s += " (diğer paftalarda da" + (f", '{i['yakin']}' sütununda" if i.get("yakin") else "") + ")"
        return s
    if ad == "hucre_sirala":
        return "hucre_sirala sıra: " + ", ".join(map(str, i.get("sira", [])))
    return f"{ad}: {i.get('aciklama_tr', '')}"


def _ornek_metni(benzer: list[tuple[float, dict]]) -> str:
    """AI'ya gösterilen, personelin daha önce onayladığı benzer notlar ve işlem planları."""
    satirlar = ["Personelin daha önce ONAYLADIĞI benzer notlar ve işlem planları (yalnız ilgili olan mantığı değerlendir; "
                "güncel proje, müşteri notu ve çizim önceliklidir. Eski hedefleri, kimlikleri, konumları ve değerleri "
                "aynen kopyalama; bu projedeki kanıtlarla yeniden belirle):"]
    for n, (skor, o) in enumerate(benzer, 1):
        v = o.get("veri", {})
        plan = v.get("plan") or {}
        satirlar.append(f'{n}) Not: "{str(v.get("not", ""))[:200]}" (benzerlik {skor:.2f})')
        satirlar.append(f'   Tür: {plan.get("tur", "")}; özet: {str(plan.get("ozet_tr", ""))[:160]}')
        for istem in (v.get("duzeltme_istemleri") or [])[:4]:
            satirlar.append(f'   Personelin onayladığı düzeltme: "{str(istem)[:220]}"')
        # Revize edilmiş vakada ilk plan hatalı olabilir: AI'ya eski hata
        # yerine yalnız onaylanmış düzeltme işlemlerini örnek göster.
        ornek_islemler = plan.get("_duzeltilmis_ornek_islemleri", plan.get("islemler") or [])
        for i in ornek_islemler[:4]:
            satirlar.append("   - " + _islem_metni(i)[:220])
        if plan.get("cevap_en"):
            satirlar.append(f'   Cevap: {str(plan["cevap_en"])[:200]}')
    return "\n".join(satirlar)


def _kayitli_karar(kayitli: list[dict], adaylar: list[dict]) -> dict | None:
    """Daha önce onaylanan proje geneli kararlarını (yazıya göre) bu koşunun adaylarına uygular; kapsanmayan aday varsa None."""
    harita = {_norm(k.get("yazi", "")): k for k in kayitli}
    kararlar = []
    for g in adaylar:
        k = harita.get(_norm(g["yazi"]))
        if k is None:
            return None
        kararlar.append({"id": g["id"], "degistir": bool(k.get("degistir")), "yeni": str(k.get("yeni", ""))})
    return {"kararlar": kararlar}


def _plan_verisi(plan_json: Path | str | dict) -> dict:
    return plan_json if isinstance(plan_json, dict) else json.loads(Path(plan_json).read_text(encoding="utf-8"))


def onay_adaylari(plan_json: Path | str | dict) -> list[dict]:
    """plan.json'daki (ya da aynı biçimdeki sözlükteki) notlar, onay penceresi için: {no, metin, durum, ozet, secili}. Varsayılan
    seçim: programın eksiksiz uyguladığı notlar ve metin cevaplar (uyarılı, elle yapılacak ya da uygulanamayanlar seçili gelmez)."""
    veri = _plan_verisi(plan_json)
    sonuc = []
    for n in veri.get("notlar", []):
        plan = n.get("plan")
        if not plan:
            continue
        durum = n.get("durum", "")
        sonuc.append({"no": n["no"], "metin": n.get("metin", ""), "durum": durum, "ozet": plan.get("ozet_tr", ""),
                      "secili": not n.get("_ogrenme_engeli") and (durum in ("Uygulandı", "Metin cevap") or bool(n.get("revize_ile"))),
                      "hafizadan": bool(plan.get("_hafiza")), "revize": n.get("kaynak") == "revize",
                      "ogrenme_engeli": n.get("_ogrenme_engeli", "")})
    return sonuc


def vakalari_onayla(plan_json: Path | str | dict, notlar: list[int] | None = None, profil: str | None = None,
                    log: Log = print) -> dict:
    """Personelin onayladığı notların işlem planlarını öğrenilenlere yazar. notlar: not numaraları (None: programın
    eksiksiz uyguladıkları). Döner: {"kaydedilen": n, "profil": ad}."""
    veri = _plan_verisi(plan_json)
    profil = profil or ayarlar.yukle().get("revizyon_profili") or "Ortak"
    hafiza = Hafiza(profil)
    proje = veri.get("proje", "")
    secilen = {a["no"] for a in onay_adaylari(plan_json) if a["secili"]} if notlar is None else set(notlar)
    kod = (veri.get("revizyon") or {}).get("kod", "")
    sayi = 0
    idler: dict[int, str] = {}  # not no -> kaydedilen vaka kimliği
    for n in veri.get("notlar", []):
        if n.get("no") not in secilen or not n.get("plan"):
            continue
        if n.get("_ogrenme_engeli"):
            log(f"#{n.get('no')}: {n['_ogrenme_engeli']}")
            continue
        plan = copy.deepcopy(n["plan"])
        plan.pop("_hafiza", None)
        pafta = "" if n.get("kaynak") in ("yazili", "revize") else n.get("pafta", "")
        o = hafiza.vaka_ekle(n.get("metin", ""), pafta, proje, plan, n.get("durum", ""), n.get("paftalar") or [],
                             kaynak=f"{proje} {kod} onayı".strip(), tekrar_kaynagi=veri.get("kaynak_kimligi"),
                             dogrudan_uygulanabilir=(not bool(n.get("revize_ile")) and n.get("kaynak") != "revize"
                                                     and not veri.get("revizeler")
                                                     and n.get("durum") in ("Uygulandı", "Metin cevap")),
                             duzeltme_istemleri=n.get("_duzeltme_istemleri") or [])
        idler[n["no"]] = o["id"]
        sayi += 1
    # Revizyon listesine yazılan açıklama (AI ile birleştirilir) onaylı notlar aynı kümeyle yeniden işlenince aynen kullanılsın
    rev = veri.get("revizyon") or {}
    yapilan = [n for n in veri.get("notlar", []) if n.get("plan")
               and any(i.get("durum") in (UYGULANDI, UYARI) for i in n.get("islemler") or [])]
    if yapilan and all(n["no"] in idler for n in yapilan) and rev.get("aciklama_en"):
        hafiza.aciklama_ekle("|".join(sorted(idler[n["no"]] for n in yapilan)), rev["aciklama_en"], rev.get("aciklama_tr", ""),
                             proje, kaynak=f"{proje} {kod} onayı".strip())
    hafiza.onay_kaydet("revizyon", {"proje": proje, "revizyon": kod, "not_sayisi": sayi})
    log(f"{sayi} not öğrenildi (profil: {profil}).")
    return {"kaydedilen": sayi, "profil": profil}


# ---- ana akış --------------------------------------------------------------------
def varsayilan_revizyon(kodlar: list[str]) -> dict:
    from .talep import sonraki_kod

    a = ayarlar.yukle()
    return {"kod": sonraki_kod(kodlar) or "1T", "tarih": dt.date.today().strftime("%d.%m.%Y"),
            "tasarlayan": a.get("tasarlayan", ""), "cizen": a.get("cizen", ""), "kontrol": a.get("kontrol", ""),
            "onaylayan": a.get("onaylayan", ""), "yapan": a.get("yapan", "") or a.get("cizen", ""),
            "talep_eden": a.get("talep_eden", "Customer") or "Customer"}


@dataclass
class Hazirlik:
    """Revizyonun yapay zekâ planlarına kadar olan kısmı (hazirla). Planlar bir kez alınır; uygula() her çağrıda çizimi kaynak
    DXF'ten baştan okuyup planları (ve personelin sohbetle yazdığı revizeleri) yeniden uygular."""
    dwg: Path
    notlu_pdf: Path | None
    calisma: Path
    once_dxf: Path
    once_pdf: Path
    rev: dict
    tahmini: list[int]
    once_sayfa: dict[int, int]
    eslesme: dict[int, tuple[int, float]]
    sayfa_pafta: dict[int, int]
    pafta_sayfa: dict[int, int]
    sayfa_sayisi: int
    pafta_adlari: list[str]
    hucre_ozetleri: dict[int, str]
    pafta_listesi: str
    notlar: list[NotSonucu]
    proje: str
    ai_etiketi: str
    hafizadan: int
    sorulacak: int
    yonlendirme: str = ""
    onceki_metin: str = ""
    hafiza: Hafiza | None = None
    aciklama_onbellek: dict = field(default_factory=dict)
    # Dondurulmuş plan uygulanırken hiçbir ikinci AI kararı (revizyon
    # açıklamasını birleştirme dahil) alınmamalıdır. Normal oturumların
    # mevcut davranışı varsayılan ``True`` ile korunur.
    ai_cagrilabilir: bool = True
    # Bu onaylı vakanın hangi dosyalardan üretildiği; eski kayıtlarda yoksa
    # örnek olarak kullanılabilir ama doğrudan uygulanmaz.
    kaynak_kimligi: dict | None = None


def _sha256_dosya(yol: Path) -> str:
    """Bir kaynak dosyasını bellekten bağımsız, sabit bloklarla imzala."""
    ozet = hashlib.sha256()
    with Path(yol).open("rb") as f:
        for parca in iter(lambda: f.read(1024 * 1024), b""):
            ozet.update(parca)
    return ozet.hexdigest()


def _ogrenme_kaynak_kimligi(dwg: Path, notlu_pdf: Path | None) -> dict:
    """Aynı adla gelen farklı kaynakların onaylı vakayı kullanmasını engelle."""
    return {"surum": 1, "dwg_sha256": _sha256_dosya(dwg),
            "pdf_sha256": _sha256_dosya(notlu_pdf) if notlu_pdf else None}


def _vaka_dogrudan_uygun(vaka: dict | None, kaynak_kimligi: dict | None) -> bool:
    """Yalnız aynı kaynaklardan gelen, düzeltilmemiş güvenli vaka tekrar edilir."""
    veri = vaka.get("veri", {}) if isinstance(vaka, dict) else {}
    return (isinstance(veri, dict) and veri.get("dogrudan_uygulanabilir") is True
            and isinstance(kaynak_kimligi, dict) and veri.get("tekrar_kaynagi") == kaynak_kimligi)


def _dondurulmus_kaynak_sozlugu(yol: Path) -> dict:
    """Paketin kaynak bağı için taşınabilir olmayan (mutlak) kanıtı üret."""
    p = Path(yol).resolve()
    if not p.is_file():
        raise OtomatikHata(f"Dondurulmuş plan için kaynak dosya bulunamadı: {p}")
    return {"yol": str(p), "boyut": p.stat().st_size, "sha256": _sha256_dosya(p)}


def _dondurulmus_kaynak_oku(veri: object, ad: str, zorunlu: bool) -> Path | None:
    """Paket içindeki kaynak yolunu, boyutunu ve SHA-256'sını fail-closed denetle."""
    if veri is None:
        if zorunlu:
            raise OtomatikHata(f"Dondurulmuş planın {ad} kaynak bilgisi yok.")
        return None
    if not isinstance(veri, dict):
        raise OtomatikHata(f"Dondurulmuş planın {ad} kaynak bilgisi okunamıyor.")
    ham_yol, ham_hash, ham_boyut = veri.get("yol"), veri.get("sha256"), veri.get("boyut")
    if not isinstance(ham_yol, str) or not isinstance(ham_hash, str) or len(ham_hash) != 64:
        raise OtomatikHata(f"Dondurulmuş planın {ad} kaynak kanıtı geçersiz.")
    if isinstance(ham_boyut, bool) or not isinstance(ham_boyut, int) or ham_boyut < 0:
        raise OtomatikHata(f"Dondurulmuş planın {ad} kaynak boyutu geçersiz.")
    yol = Path(ham_yol)
    if not yol.is_absolute():
        raise OtomatikHata(f"Dondurulmuş planın {ad} kaynak yolu mutlak değil.")
    yol = yol.resolve()
    if not yol.is_file():
        raise OtomatikHata(f"Dondurulmuş planın kaynağı bulunamadı: {yol}")
    if yol.stat().st_size != ham_boyut or _sha256_dosya(yol).lower() != ham_hash.lower():
        raise OtomatikHata(f"Dondurulmuş plan uygulanmadı: {ad} kaynak dosyası plan oluşturulduktan sonra değişmiş.")
    return yol


def _dondurulmus_plan_verisi(plan_json: Path | str | dict) -> dict:
    """Yalnız sürümlü JSON paketi kabul et; eski ``plan.json`` uygulanamaz."""
    if isinstance(plan_json, dict):
        veri = plan_json
    else:
        try:
            # Python'un varsayılan JSON çözücüsü standart dışı NaN/Infinity
            # sabitlerini kabul eder. Dondurulmuş paket kullanıcı girdisidir;
            # bunların sayı alanlarından DXF'e sızmasına izin vermeyin.
            veri = json.loads(Path(plan_json).read_text(encoding="utf-8"),
                              parse_constant=lambda sabit: (_ for _ in ()).throw(
                                  ValueError(f"izin verilmeyen JSON sayı sabiti: {sabit}")))
        except (OSError, ValueError) as e:
            raise OtomatikHata(f"Dondurulmuş plan okunamadı: {e}") from None
    _dondurulmus_sonlu_json(veri)
    if not isinstance(veri, dict) or veri.get("tur") != DONDURULMUS_PLAN_TURU:
        raise OtomatikHata("Bu dosya uygulanabilir dondurulmuş ARES planı değil.")
    if veri.get("surum") != DONDURULMUS_PLAN_SURUM:
        raise OtomatikHata("Dondurulmuş plan sürümü desteklenmiyor.")
    if not isinstance(veri.get("kaynaklar"), dict) or not isinstance(veri.get("hazirlik"), dict):
        raise OtomatikHata("Dondurulmuş planın zorunlu bölümleri eksik.")
    if not isinstance(veri.get("cizim"), dict) or not isinstance(veri["cizim"].get("imza"), str):
        raise OtomatikHata("Dondurulmuş planın çizim imzası yok.")
    return veri


def _dondurulmus_sonlu_json(deger: object, yol: str = "paket") -> None:
    """Bellekten verilen pakette de NaN/∞ değerlerini fail-closed reddet."""
    if isinstance(deger, float):
        if not math.isfinite(deger):
            raise OtomatikHata(f"Dondurulmuş planın {yol} alanında sonlu olmayan sayı var.")
        return
    if isinstance(deger, list):
        for i, oge in enumerate(deger):
            _dondurulmus_sonlu_json(oge, f"{yol}[{i}]")
    elif isinstance(deger, dict):
        for anahtar, oge in deger.items():
            _dondurulmus_sonlu_json(oge, f"{yol}.{anahtar}")


def _dondurulmus_cizim_imzasi(c: Cizim, tahmini: list[int], sayfa_pafta: dict[int, int]) -> str:
    """ODA dönüşümünden sonra hedef kimliklerinin aynı çizime ait olduğunu kanıtla.

    Dosya SHA-256'sı kaynak DWG/PDF'nin değişmediğini söyler. Bu ikinci imza ise
    aynı DWG'nin farklı bir ODA sürümünde ya da beklenmedik bir dönüşümde hedef
    ``T`` kimliklerini başka bir metne bağlamasını engeller.
    """
    env = Envanter(c)
    paftalar = []
    for i, p in enumerate(c.paftalar):
        paftalar.append({"i": i, "ad": p.ad,
                         "kutu": [round(float(v), 4) for v in (p.x0, p.y0, p.x1, p.y1)],
                         "olcek": round(float(p.olcek), 6)})
    yazilar = []
    for kimlik, k in sorted(env.kayitlar.items()):
        yazilar.append({"id": kimlik, "pafta_i": k.pafta_i,
                        "sayfa": int(next((s for s, i in sayfa_pafta.items() if i == k.pafta_i), 0)),
                        "metin": k.m.yazi,
                        "konum": [round(float(k.fx), 4), round(float(k.fy), 4), round(float(k.h_mm), 4),
                                   round(float(k.aci), 4)]})
    kanit = {"paftalar": paftalar, "tahmini": [int(i) for i in tahmini],
             "sayfa_pafta": [[int(s), int(i)] for s, i in sorted(sayfa_pafta.items())], "yazilar": yazilar}
    return hashlib.sha256(json.dumps(kanit, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def _dondurulmus_yorum_sozlugu(y: Yorum) -> dict:
    """Uygulama için gereken yorum verisini JSON'a indirger (geçici kesit dosyası taşınmaz)."""
    return {"no": int(y.no), "sayfa": int(y.sayfa), "yazar": str(y.yazar), "tarih": str(y.tarih),
            "metin": str(y.metin), "tur_pdf": str(y.tur_pdf), "konum": list(y.konum),
            "cevap_verilen": y.cevap_verilen, "ek": copy.deepcopy(y.ek),
            "isaretler": [list(i) for i in y.isaretler]}


def _dondurulmus_not_sozlugu(ns: NotSonucu) -> dict:
    return {"yorum": _dondurulmus_yorum_sozlugu(ns.yorum), "pafta_i": ns.pafta_i,
            "benzerlik": ns.benzerlik, "plan": copy.deepcopy(ns.plan),
            "paftalar": [int(i) for i in ns.paftalar], "cevap": ns.cevap}


def dondurulmus_plan_sozlugu(h: Hazirlik) -> dict:
    """Onaydan sonra AI çağırmadan uygulanabilecek, sürümlü plan paketini üret."""
    import ezdxf

    try:
        c = Cizim(ezdxf.readfile(h.once_dxf))
    except Exception as e:
        raise OtomatikHata(f"Dondurulmuş plan için kaynak çizim okunamadı: {e}") from None
    return {
        "tur": DONDURULMUS_PLAN_TURU,
        "surum": DONDURULMUS_PLAN_SURUM,
        "olusturuldu": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "kaynaklar": {"dwg": _dondurulmus_kaynak_sozlugu(h.dwg),
                       "notlu_pdf": _dondurulmus_kaynak_sozlugu(h.notlu_pdf) if h.notlu_pdf else None},
        "cizim": {"imza": _dondurulmus_cizim_imzasi(c, h.tahmini, h.sayfa_pafta)},
        "ayarlar": {"revizyon": copy.deepcopy(h.rev), "yonlendirme": h.yonlendirme,
                      "onceki_metin": h.onceki_metin},
        "hazirlik": {
            "rev": copy.deepcopy(h.rev), "tahmini": [int(i) for i in h.tahmini],
            "once_sayfa": {str(i): int(s) for i, s in h.once_sayfa.items()},
            "eslesme": {str(s): [int(i), float(b)] for s, (i, b) in h.eslesme.items()},
            "sayfa_pafta": {str(s): int(i) for s, i in h.sayfa_pafta.items()},
            "pafta_sayfa": {str(i): int(s) for i, s in h.pafta_sayfa.items()},
            "sayfa_sayisi": int(h.sayfa_sayisi), "pafta_adlari": list(h.pafta_adlari),
            "hucre_ozetleri": {str(i): str(v) for i, v in h.hucre_ozetleri.items()},
            "pafta_listesi": h.pafta_listesi, "notlar": [_dondurulmus_not_sozlugu(ns) for ns in h.notlar],
            "proje": h.proje, "ai_etiketi": h.ai_etiketi, "hafizadan": int(h.hafizadan),
            "sorulacak": int(h.sorulacak), "yonlendirme": h.yonlendirme, "onceki_metin": h.onceki_metin,
        },
    }


def _dondurulmus_tamsayi(deger: object, ad: str, en_az: int | None = None) -> int:
    if isinstance(deger, bool):
        raise OtomatikHata(f"Dondurulmuş planın {ad} alanı geçersiz.")
    if isinstance(deger, int):
        sonuc = deger
    elif isinstance(deger, str) and re.fullmatch(r"[+-]?\d+", deger.strip()):
        sonuc = int(deger)
    else:
        raise OtomatikHata(f"Dondurulmuş planın {ad} alanı geçersiz.")
    if en_az is not None and sonuc < en_az:
        raise OtomatikHata(f"Dondurulmuş planın {ad} alanı geçersiz.")
    return sonuc


def _dondurulmus_tamsayi_haritasi(veri: object, ad: str, anahtar_en_az: int | None = None,
                                  deger_en_az: int | None = None) -> dict[int, int]:
    if not isinstance(veri, dict):
        raise OtomatikHata(f"Dondurulmuş planın {ad} alanı okunamıyor.")
    sonuc: dict[int, int] = {}
    for k, v in veri.items():
        anahtar = _dondurulmus_tamsayi(k, ad, anahtar_en_az)
        if anahtar in sonuc:
            raise OtomatikHata(f"Dondurulmuş planın {ad} alanında yinelenen anahtar var.")
        sonuc[anahtar] = _dondurulmus_tamsayi(v, ad, deger_en_az)
    return sonuc


def _dondurulmus_not_paketten(veri: object, pafta_sayisi: int) -> NotSonucu:
    if not isinstance(veri, dict) or not isinstance(veri.get("yorum"), dict):
        raise OtomatikHata("Dondurulmuş plandaki not okunamıyor.")
    y = veri["yorum"]
    ham_konum, ham_isaretler = y.get("konum", []), y.get("isaretler", [])
    if not isinstance(ham_konum, list) or not isinstance(ham_isaretler, list):
        raise OtomatikHata("Dondurulmuş plandaki not konumu geçersiz.")
    try:
        konum = [float(v) for v in ham_konum]
        isaretler = [[float(v) for v in i] for i in ham_isaretler]
    except (TypeError, ValueError):
        raise OtomatikHata("Dondurulmuş plandaki not konumu geçersiz.") from None
    if len(konum) != 4 or any(len(i) != 4 for i in isaretler):
        raise OtomatikHata("Dondurulmuş plandaki not konumu geçersiz.")
    ek = y.get("ek", {})
    if not isinstance(ek, dict):
        raise OtomatikHata("Dondurulmuş plandaki not ek bilgisi geçersiz.")
    cevap_verilen_ham = y.get("cevap_verilen")
    cevap_verilen = (None if cevap_verilen_ham is None
                      else _dondurulmus_tamsayi(cevap_verilen_ham, "cevap verilen not", 1))
    yorum = Yorum(no=_dondurulmus_tamsayi(y.get("no"), "not no", 1),
                  sayfa=_dondurulmus_tamsayi(y.get("sayfa", 0), "not sayfa", 0),
                  yazar=str(y.get("yazar", "")), tarih=str(y.get("tarih", "")),
                  metin=str(y.get("metin", "")), tur_pdf=str(y.get("tur_pdf", "")), konum=konum,
                  cevap_verilen=cevap_verilen, ek=copy.deepcopy(ek), isaretler=isaretler)
    pafta_i_ham = veri.get("pafta_i")
    pafta_i = None if pafta_i_ham is None else _dondurulmus_tamsayi(pafta_i_ham, "not pafta", 0)
    if pafta_i is not None and pafta_i >= pafta_sayisi:
        raise OtomatikHata("Dondurulmuş plandaki not paftası çizimde yok.")
    try:
        benzerlik = float(veri.get("benzerlik", 0.0))
    except (TypeError, ValueError):
        raise OtomatikHata("Dondurulmuş plandaki not benzerliği geçersiz.") from None
    plan = veri.get("plan")
    if plan is not None and not isinstance(plan, dict):
        raise OtomatikHata("Dondurulmuş plandaki AI planı okunamıyor.")
    paftalar_ham = veri.get("paftalar", [])
    if not isinstance(paftalar_ham, list):
        raise OtomatikHata("Dondurulmuş plandaki not paftaları geçersiz.")
    paftalar = [_dondurulmus_tamsayi(i, "not paftası", 0) for i in paftalar_ham]
    if any(i >= pafta_sayisi for i in paftalar):
        raise OtomatikHata("Dondurulmuş plandaki not paftası çizimde yok.")
    cevap = veri.get("cevap")
    if cevap is not None and not isinstance(cevap, str):
        raise OtomatikHata("Dondurulmuş plandaki not cevabı geçersiz.")
    return NotSonucu(yorum=yorum, pafta_i=pafta_i, benzerlik=benzerlik, plan=copy.deepcopy(plan),
                     paftalar=paftalar, cevap=cevap)


def _dondurulmus_baglam(c: Cizim, sayfa_pafta: dict[int, int]) -> str:
    """Paket planını tekrar denetlemek için kaynak çizimin tüm hedef kanıtları."""
    env = Envanter(c)
    parcalar = []
    for sayfa, pafta_i in sorted(sayfa_pafta.items()):
        metin, _ = env.pafta_metni(pafta_i, en_fazla=1_000_000)
        parcalar.extend((f"Sayfa {sayfa}", metin))
    return "\n".join(parcalar)


def _dondurulmus_planlari_dogrula(notlar: list[NotSonucu], c: Cizim, sayfa_pafta: dict[int, int]) -> None:
    """Paketteki her hedefi kaynak çizimin güncel T/metin/sayfa kanıtıyla tekrar karşılaştır."""
    from .plan_guvenligi import revize_islemlerini_dogrula

    baglam = _dondurulmus_baglam(c, sayfa_pafta)
    for ns in notlar:
        if ns.plan is None:
            continue
        islemler = ns.plan.get("islemler", [])
        if not isinstance(islemler, list):
            raise OtomatikHata(f"Dondurulmuş plandaki #{ns.yorum.no} işlemleri okunamıyor.")
        denetlenmis, sorular = revize_islemlerini_dogrula(copy.deepcopy(islemler), baglam)
        if sorular or denetlenmis != islemler:
            ayrinti = sorular[0] if sorular else "hedef kanıtı planla birebir uyuşmuyor"
            raise OtomatikHata(f"Dondurulmuş plan uygulanmadı: #{ns.yorum.no} için {ayrinti}")


def _dondurulmus_kaynaklar(veri: dict) -> tuple[Path, Path | None]:
    kaynaklar = veri["kaynaklar"]
    return (_dondurulmus_kaynak_oku(kaynaklar.get("dwg"), "DWG", True),
            _dondurulmus_kaynak_oku(kaynaklar.get("notlu_pdf"), "notlu PDF", False))


def dondurulmus_plandan_hazirla(plan_json: Path | str | dict, calisma: Path, log: Log = print) -> Hazirlik:
    """Kaynakları yeniden okuyup dondurulmuş planı AI'sız uygulamaya hazırla."""
    import ezdxf

    from .islemler import _dxf_hazirla

    veri = _dondurulmus_plan_verisi(plan_json)
    dwg, notlu_pdf = _dondurulmus_kaynaklar(veri)
    h_veri = veri["hazirlik"]
    if not isinstance(h_veri.get("rev"), dict) or not isinstance(h_veri.get("notlar"), list):
        raise OtomatikHata("Dondurulmuş planın hazırlık verisi eksik.")
    ayarlar_veri = veri.get("ayarlar")
    if (not isinstance(ayarlar_veri, dict) or not isinstance(ayarlar_veri.get("revizyon"), dict)
            or ayarlar_veri["revizyon"] != h_veri["rev"]):
        raise OtomatikHata("Dondurulmuş planın revizyon ayarları tutarsız.")
    rev = copy.deepcopy(h_veri["rev"])
    zorunlu_rev_alanlari = ("kod", "tarih", "tasarlayan", "cizen", "kontrol", "onaylayan", "yapan", "talep_eden")
    if (not isinstance(rev.get("kod"), str) or not rev["kod"].strip()
            or any(not isinstance(rev.get(alan), str) for alan in zorunlu_rev_alanlari)):
        raise OtomatikHata("Dondurulmuş planın revizyon ayarları eksik veya geçersiz.")
    calisma.mkdir(parents=True, exist_ok=True)
    log("Dondurulmuş plan doğrulanıyor; AI çağrılmayacak.")
    once_dxf = _dxf_hazirla(dwg, calisma, None, log)
    # İlk parmak izi denetimi ile ODA'nın kaynak DWG'yi okuması arasındaki
    # olası değişikliği de yakala. Kaynak dosya dönüştürme sürerken değiştiyse
    # üretilen DXF ne kadar benzer görünürse görünsün paket uygulanmaz.
    _dondurulmus_kaynaklar(veri)
    try:
        c = Cizim(ezdxf.readfile(once_dxf))
    except Exception as e:
        raise OtomatikHata(f"Dondurulmuş plan için kaynak çizim okunamadı: {e}") from None
    tahmini_ham = h_veri.get("tahmini")
    if not isinstance(tahmini_ham, list):
        raise OtomatikHata("Dondurulmuş planın pafta sırası okunamıyor.")
    tahmini = [_dondurulmus_tamsayi(i, "pafta sırası", 0) for i in tahmini_ham]
    guncel_tahmini = [int(i) for i in yazdir.sayfa_sirasi(c)]
    if tahmini != guncel_tahmini:
        raise OtomatikHata("Dondurulmuş plan uygulanmadı: kaynak çizimin pafta sırası değişmiş.")
    sayfa_pafta = _dondurulmus_tamsayi_haritasi(h_veri.get("sayfa_pafta"), "sayfa-pafta", 1, 0)
    pafta_sayfa = _dondurulmus_tamsayi_haritasi(h_veri.get("pafta_sayfa"), "pafta-sayfa", 0, 1)
    if any(i >= len(c.paftalar) for i in sayfa_pafta.values()):
        raise OtomatikHata("Dondurulmuş planın sayfa eşlemesinde çizimde olmayan pafta var.")
    if pafta_sayfa != {i: s for s, i in sayfa_pafta.items()}:
        raise OtomatikHata("Dondurulmuş planın sayfa eşlemesi tutarsız.")
    imza = veri["cizim"].get("imza")
    if _dondurulmus_cizim_imzasi(c, tahmini, sayfa_pafta) != imza:
        raise OtomatikHata("Dondurulmuş plan uygulanmadı: kaynak çizimin hedef kimlik/metin imzası değişmiş.")
    pafta_adlari = h_veri.get("pafta_adlari")
    if not isinstance(pafta_adlari, list) or [str(i) for i in pafta_adlari] != [p.ad for p in c.paftalar]:
        raise OtomatikHata("Dondurulmuş plan uygulanmadı: kaynak çizimin pafta adları değişmiş.")
    once_sayfa = _dondurulmus_tamsayi_haritasi(h_veri.get("once_sayfa"), "önce sayfa", 0, 1)
    if once_sayfa != {i: n for n, i in enumerate(tahmini, 1)}:
        raise OtomatikHata("Dondurulmuş planın önce sayfa eşlemesi tutarsız.")
    eslesme_ham = h_veri.get("eslesme")
    if not isinstance(eslesme_ham, dict):
        raise OtomatikHata("Dondurulmuş planın PDF eşlemesi okunamıyor.")
    eslesme: dict[int, tuple[int, float]] = {}
    for ham_sayfa, ham_deger in eslesme_ham.items():
        sayfa = _dondurulmus_tamsayi(ham_sayfa, "PDF eşlemesi", 1)
        if not isinstance(ham_deger, list) or len(ham_deger) != 2:
            raise OtomatikHata("Dondurulmuş planın PDF eşlemesi geçersiz.")
        pafta_i = _dondurulmus_tamsayi(ham_deger[0], "PDF paftası", 0)
        if pafta_i >= len(c.paftalar):
            raise OtomatikHata("Dondurulmuş planın PDF eşlemesinde çizimde olmayan pafta var.")
        try:
            benzerlik = float(ham_deger[1])
        except (TypeError, ValueError):
            raise OtomatikHata("Dondurulmuş planın PDF benzerliği geçersiz.") from None
        eslesme[sayfa] = (pafta_i, benzerlik)
    if {s: i for s, (i, _) in eslesme.items()} != sayfa_pafta:
        raise OtomatikHata("Dondurulmuş planın PDF/sayfa eşlemesi tutarsız.")
    sayfa_sayisi = _dondurulmus_tamsayi(h_veri.get("sayfa_sayisi"), "sayfa sayısı", 0)
    if notlu_pdf:
        try:
            with pymupdf.open(notlu_pdf) as belge:
                if len(belge) != sayfa_sayisi:
                    raise OtomatikHata("Dondurulmuş plan uygulanmadı: notlu PDF'in sayfa sayısı değişmiş.")
        except (OSError, ValueError) as e:
            raise OtomatikHata(f"Dondurulmuş planın notlu PDF'i okunamadı: {e}") from None
    elif sayfa_sayisi != len(tahmini):
        raise OtomatikHata("Dondurulmuş planın PDF'siz sayfa sayısı tutarsız.")
    hucre_ozetleri_ham = h_veri.get("hucre_ozetleri", {})
    if not isinstance(hucre_ozetleri_ham, dict):
        raise OtomatikHata("Dondurulmuş planın hücre özeti okunamıyor.")
    hucre_ozetleri = {_dondurulmus_tamsayi(i, "hücre özeti", 0): str(v) for i, v in hucre_ozetleri_ham.items()}
    notlar = [_dondurulmus_not_paketten(n, len(c.paftalar)) for n in h_veri["notlar"]]
    _dondurulmus_planlari_dogrula(notlar, c, sayfa_pafta)
    once_pdf = calisma / "once.pdf"
    yazdir.pdf_bas(once_dxf, once_pdf, sira=tahmini, log=log, cizim=c, hafif=True)
    return Hazirlik(dwg=dwg, notlu_pdf=notlu_pdf, calisma=calisma, once_dxf=once_dxf, once_pdf=once_pdf,
                    rev=rev, tahmini=tahmini, once_sayfa=once_sayfa, eslesme=eslesme,
                    sayfa_pafta=sayfa_pafta, pafta_sayfa=pafta_sayfa, sayfa_sayisi=sayfa_sayisi,
                    pafta_adlari=[str(i) for i in pafta_adlari], hucre_ozetleri=hucre_ozetleri,
                    pafta_listesi=str(h_veri.get("pafta_listesi", "")), notlar=notlar,
                    proje=str(h_veri.get("proje", dwg.stem)),
                    ai_etiketi="Dondurulmuş plan: " + str(h_veri.get("ai_etiketi", "ilk plan")),
                    hafizadan=_dondurulmus_tamsayi(h_veri.get("hafizadan", 0), "hafıza sayısı", 0),
                    sorulacak=0, yonlendirme=str(h_veri.get("yonlendirme", "")),
                    onceki_metin=str(h_veri.get("onceki_metin", "")), hafiza=None,
                    aciklama_onbellek={}, ai_cagrilabilir=False)


def dondurulmus_plan_ozeti(plan_json: Path | str | dict) -> str:
    """Terminal onayında gösterilecek, paket okunurken AI çalıştırmayan kısa özet."""
    veri = _dondurulmus_plan_verisi(plan_json)
    h = veri["hazirlik"]
    # Onay metni de uygulama kadar yalnız doğrulanmış kaynakları göstermeli.
    # Aksi halde iyi biçimli görünen fakat iç ``kaynaklar`` bölümü bozuk bir
    # JSON, kullanıcıya OtomatikHata yerine AttributeError traceback'i verir.
    dwg, notlu_pdf = _dondurulmus_kaynaklar(veri)
    notlar = h.get("notlar") if isinstance(h.get("notlar"), list) else []
    rev = h.get("rev") if isinstance(h.get("rev"), dict) else {}
    maddeler: list[str] = []
    for sira, not_veri in enumerate(notlar, 1):
        if not isinstance(not_veri, dict):
            raise OtomatikHata("Dondurulmuş plandaki not özeti okunamıyor.")
        yorum = not_veri.get("yorum") if isinstance(not_veri.get("yorum"), dict) else {}
        no = yorum.get("no", sira)
        plan = not_veri.get("plan")
        if plan is None:
            continue
        if not isinstance(plan, dict) or not isinstance(plan.get("islemler", []), list):
            raise OtomatikHata(f"Dondurulmuş plandaki #{no} notunun işlem özeti okunamıyor.")
        for islem in plan.get("islemler", []):
            if not isinstance(islem, dict):
                raise OtomatikHata(f"Dondurulmuş plandaki #{no} notunda bozuk işlem var.")
            sayfa = islem.get("sayfa") or yorum.get("sayfa") or "?"
            hedef = str(islem.get("hedef") or "").strip()
            aciklama = str(islem.get("aciklama_tr") or _islem_metni(islem)).strip()
            maddeler.append(f"Not #{no}, sayfa {sayfa}" + (f", hedef {hedef}" if hedef else "")
                            + f": {aciklama or str(islem.get('islem') or 'işlem')}")
    gorunen = maddeler[:40]
    islem_ozeti = ("\nİşlemler:\n" + "\n".join(f"• {m}" for m in gorunen)
                   + (f"\n• … {len(maddeler) - len(gorunen)} işlem daha" if len(maddeler) > len(gorunen) else ""))
    if not maddeler:
        islem_ozeti = "\nİşlemler: AI planında DWG'ye yazılacak işlem yok."
    return ("Dondurulmuş ARES uygulama planı (AI yeniden çağrılmayacak)\n"
            f"Kaynak DWG: {dwg.name}\n"
            f"Notlu PDF: {notlu_pdf.name if notlu_pdf else 'verilmedi'}\n"
            f"Revizyon: {rev.get('kod', '?')} ({rev.get('tarih', '?')})\n"
            f"AI planı taşıyan not: {sum(1 for n in notlar if isinstance(n, dict) and n.get('plan'))}\n"
            "Uygulama öncesinde DWG/PDF SHA-256'sı ve çizim hedef imzası yeniden doğrulanacak."
            + islem_ozeti)


def dondurulmus_plan_uygula(plan_json: Path | str, cikti=None, log: Log = print) -> dict:
    """Dondurulmuş paketi, hiçbir AI istek/kararı olmadan uygula ve kaydet."""
    from .islemler import _klasor

    paket = Path(plan_json).resolve()
    veri = _dondurulmus_plan_verisi(paket)
    dwg, _ = _dondurulmus_kaynaklar(veri)
    klasor = _klasor(cikti, dwg, "-otomatik")
    calisma = klasor / "_calisma"
    h = dondurulmus_plandan_hazirla(veri, calisma, log)
    u = uygula(h, log)
    sonuc = kaydet(h, u, klasor, log)
    shutil.rmtree(calisma, ignore_errors=True)
    log(f"Dondurulmuş plan AI çağrısı olmadan uygulandı. Yeni çizim: {sonuc['dwg'].name}")
    return {**sonuc, "dondurulmus_plan": paket, "ai": "0 (dondurulmuş plan)"}


@dataclass
class Uygulama:
    """uygula() sonucu: değiştirilmiş çizim (bellekte) ve raporlanacak her şey."""
    c: Cizim
    env: Envanter
    sonuc: Sonuc
    rev: dict
    genel_uyarilar: list[str]
    yeni_sayfa: dict[int, int]
    elle_cumleleri: list[dict]
    revize_notlari: list[NotSonucu] = field(default_factory=list)  # her revize bir sözde not (rapor ve sohbet için)
    iz: dict = field(default_factory=lambda: {"ilk_yazi": {}, "ucgen": {}})  # Uygulayici.iz


def _plani_guncel_baglamla_dogrula(plan: dict, baglam: str) -> dict:
    """Planı üretildiği zamana değil, şu anki çizime göre güvenli hale getirir.

    Onaylı öğrenilen vaka da olsa yazı kimlikleri başka bir DWG sürümünde
    değişmiş olabilir. Bu nedenle AI planları ve hafızadan gelen planlar aynı
    doğrulama kapısından geçer; geçmişte onay verilmiş olması eski bir kimliğe
    göre sessizce başka bir yazıyı değiştirme yetkisi vermez.
    """
    from .plan_guvenligi import revize_islemlerini_dogrula

    plan["islemler"], plan["_denetim_sorulari"] = revize_islemlerini_dogrula(plan.get("islemler", []), baglam)
    return plan


def _hafiza_plani_gecerli_mi(vaka: dict, baglam: str) -> bool:
    """Eski hedefi bulunamayan vakayı sessiz kısmi tekrar yerine AI örneğine indir."""
    veri = vaka.get("veri", {})
    plan = veri.get("plan") if isinstance(veri, dict) else None
    if not isinstance(plan, dict):
        return False
    try:
        denetlenen = _plani_guncel_baglamla_dogrula(copy.deepcopy(plan), baglam)
    except (TypeError, ValueError, AttributeError):
        return False
    return not denetlenen.get("_denetim_sorulari")


def hazirla(dwg: Path, notlu_pdf: Path | None, calisma: Path, rev: dict | None = None, log: Log = print,
            yazili_notlar: str = "", yonlendirme: str = "", onceki_plan=None, hafiza_kullan: bool = True,
            profil: str | None = None) -> Hazirlik:
    """Notları okur, DWG'yi DXF'e çevirip paftaları basar (sayfa eşleme ve önce görüntüleri), her not için yapay zekâdan işlem
    planı alır (onaylı notlar öğrenilenlerden). calisma: ara dosyaların klasörü (kaynak DXF ve önce PDF'i burada kalır)."""
    import ezdxf

    from .islemler import _dxf_hazirla

    dwg = Path(dwg)
    notlu_pdf = Path(notlu_pdf) if notlu_pdf else None
    calisma.mkdir(parents=True, exist_ok=True)
    kaynak_kimligi = _ogrenme_kaynak_kimligi(dwg, notlu_pdf)

    # 1) notlar
    yorumlar: list[Yorum] = []
    sayfa_sayisi, sayfa_boyutlari = 0, {}
    if notlu_pdf:
        log(f"Notlar okunuyor: {notlu_pdf.name}")
        yorumlar = yorumlari_cikar(notlu_pdf, calisma / "kesitler")
        with pymupdf.open(notlu_pdf) as dosya:
            sayfa_sayisi = len(dosya)
            sayfa_boyutlari = {i + 1: (p.rect.width, p.rect.height) for i, p in enumerate(dosya)}
    yazili = yazili_notlari_ayir(yazili_notlar, len(yorumlar) + 1)
    if not yorumlar and not yazili:
        raise OtomatikHata("PDF'te işaretli müşteri notu yok ve yazılı not girilmemiş." if notlu_pdf else
                           "Not verilmedi: müşterinin notlu PDF'ini seçin ya da notları yazılı girin.")
    if yorumlar:
        log(f"{len(yorumlar)} not, sayfalar: {', '.join(map(str, sorted({y.sayfa for y in yorumlar})))}.")
    if yazili:
        log(f"{len(yazili)} yazılı not.")
    yonlendirme = (yonlendirme or "").strip()
    onceki_metin = onceki_ozeti(onceki_plan)
    if onceki_metin:
        log("Düzeltme turu: önceki denemenin sonucu AI'ya gösterilecek.")

    # AI kullanılabiliyor mu (uzun basma işinden önce anlaşılsın)
    try:
        ai_mod._baglan()
    except ai_mod.AIHatasi as e:
        raise OtomatikHata(f"Otomatik revizyon için AI gerekli: {e}") from None

    # 2) DWG -> DXF, önce PDF'i ve sayfa eşleme
    once_dxf = _dxf_hazirla(dwg, calisma, None, log)
    if _ogrenme_kaynak_kimligi(dwg, notlu_pdf) != kaynak_kimligi:
        raise OtomatikHata("Kaynak DWG veya müşteri PDF'i okunurken değişti; revizyonu yeniden başlatın.")
    log("Çizim okunuyor...")
    c = Cizim(ezdxf.readfile(once_dxf))
    if not c.paftalar:
        from .ares import antet_tanisi

        raise OtomatikHata("DWG'de antet bloğu ('Aktif Antet' / 'Aktif Cover-1') olan pafta bulunamadı. "
                           + antet_tanisi(c.doc))
    kodlar = [s["kod"] for p in c.paftalar for s in c.rev_satirlari(p) if s["kod"]]
    rev = {**varsayilan_revizyon(kodlar), **{k: v for k, v in (rev or {}).items() if v}}
    if any(REV_KODU.match(k) and rev_sirasi(k) >= rev_sirasi(rev["kod"]) for k in kodlar):
        log(f"UYARI: antetlerde {rev['kod']} ya da daha yeni bir revizyon zaten var.")
    log(f"{len(c.paftalar)} pafta. Yeni revizyon: {rev['kod']} ({rev['tarih']}).")
    tahmini = yazdir.sayfa_sirasi(c)
    once_sayfa = {i: n for n, i in enumerate(tahmini, 1)}
    once_pdf = calisma / "once.pdf"
    yazdir.pdf_bas(once_dxf, once_pdf, sira=tahmini, log=log, cizim=c, hafif=True)  # iç kullanım: eşleme + rapor
    if notlu_pdf:
        log("Müşteri PDF'inin sayfaları paftalarla eşleştiriliyor...")
        eslesme = sayfalari_eslestir(notlu_pdf, once_pdf, tahmini)
        if len(eslesme) < 0.5 * sayfa_sayisi and sayfa_sayisi == len(tahmini):
            log(f"UYARI: sayfaların sadece {len(eslesme)}/{sayfa_sayisi} tanesi görüntüyle eşleşti; sayfa sayıları eşit "
                "olduğu için sayfalar antetteki sayfa sırasına göre eşlendi. Raporda notların paftalarını kontrol edin.")
            eslesme = {s: (i, eslesme.get(s, (i, 0.0))[1]) for s, i in enumerate(tahmini, 1)}
        log(f"{len(eslesme)}/{sayfa_sayisi} sayfa eşleşti.")
    else:
        sayfa_sayisi = len(tahmini)
        eslesme = {s: (i, 1.0) for s, i in enumerate(tahmini, 1)}
        log("Müşteri PDF'i verilmedi; sayfalar antetteki sayfa sırasına göre numaralandı.")
    sayfa_pafta = {s: i for s, (i, _) in eslesme.items()}
    pafta_sayfa = {i: s for s, i in sayfa_pafta.items()}

    # 3) AI planları
    env = Envanter(c)
    from . import hucreler

    hucre_ozetleri: dict[int, str] = {}
    hucre_adlari: dict[int, list[str]] = {}
    for i, p in enumerate(c.paftalar):
        if not env.hucre_listesi_gerekli(p):
            continue
        try:
            dizi = hucreler.hucreleri_bul(c, p)
        except Exception:
            dizi = None
        if dizi:
            hucre_ozetleri[i] = "\n".join(
                f"H{s.no}: " + " | ".join(s.etiketler)
                + (f"   (konum etiketi, hücreyle taşınmaz: {', '.join(s.sira_etiketleri)})" if s.sira_etiketleri else "")
                for s in dizi.sutunlar)
            hucre_adlari[i] = [s.ad for s in dizi.sutunlar]
    pafta_listesi = "\n".join(
        [f"Sayfa {s}: {c.paftalar[i].ad}" for s, i in sorted(sayfa_pafta.items())]
        + [f"(müşteri PDF'inde yok) {c.paftalar[i].ad}" for i in range(len(c.paftalar)) if i not in pafta_sayfa])
    tum_notlar = "\n".join([f"#{y.no} (sayfa {y.sayfa}): {y.metin}" for y in yorumlar]
                           + [f"#{y.no} (yazılı): {y.metin}" for y in yazili])
    ek = _ek_baglam(yonlendirme, onceki_metin)
    gorseller = sayfa_gorselleri(notlu_pdf, yorumlar, dpi=GORSEL_DPI) if yorumlar else {}
    proje = dwg.stem
    hafiza = None
    if hafiza_kullan:
        try:
            hafiza = Hafiza(profil or ayarlar.yukle().get("revizyon_profili") or "Ortak")
        except Exception as e:  # öğrenilenler okunamazsa revizyon yine de yapılır
            log(f"Öğrenilenler okunamadı ({e}); onsuz devam ediliyor.")
    duzeltme_turu = bool(yonlendirme or onceki_metin)
    if hafiza is not None and duzeltme_turu:
        log("Düzeltme turu: onaylı planlar birebir yeniden kullanılmayacak; benzer örnekler AI'ya gösterilecek.")
    tekrar_izinli = hafiza is not None and not duzeltme_turu
    hafizadan: dict[int, dict] = {}  # not sırası -> birebir eşleşen onaylı vaka
    kullanilan_vakalar: set[str] = set()

    def ornekle(metin: str, not_metni: str, anahtar: str) -> str:
        """İsteğe, personelin daha önce onayladığı benzer notların planlarını ekler."""
        if hafiza is None:
            return metin
        # Birebir kayıt kaynak uyuşmazlığı veya bir personel düzeltmesi
        # nedeniyle otomatik tekrar edilemiyorsa yine de değerli bir örnektir.
        benzer = hafiza.benzer_vakalar(not_metni, k=3, proje=proje)
        if not benzer:
            return metin
        kullanilan_vakalar.update(o["id"] for _, o in benzer)
        return metin + "\n\n" + _ornek_metni(benzer)

    notlar: list[NotSonucu] = []
    istekler: list[dict | None] = []  # None: onaylı plan hafızadan geldi, AI'ya sorulmayacak
    # Her notun yalnız güncel DWG'den üretilen bağlamı. Öğrenilen planlar da
    # bu bağlama göre doğrulanır; benzer vaka örnekleri eski kimlik kanıtı
    # sayılmamalıdır.
    plan_baglamlari: list[str] = []
    for y in yorumlar:
        i = sayfa_pafta.get(y.sayfa)
        ns = NotSonucu(y, i, eslesme.get(y.sayfa, (None, 0.0))[1])
        notlar.append(ns)
        anahtar = vaka_anahtari(y.metin, c.paftalar[i].ad if i is not None else "", proje)
        metin = _istek_metni(y, sayfa_sayisi, sayfa_boyutlari[y.sayfa], ns, c, env, hucre_ozetleri,
                             tum_notlar, pafta_listesi, ek)
        vaka = hafiza.vaka_bul(anahtar, kaynak_kimligi) if tekrar_izinli else None
        if _vaka_dogrudan_uygun(vaka, kaynak_kimligi) and _hafiza_plani_gecerli_mi(vaka, metin):
            hafizadan[len(notlar) - 1] = vaka
            istekler.append(None)
            plan_baglamlari.append(metin)
            continue
        istekler.append({"gorseller": [gorseller[y.sayfa]] + ([Path(y.kesit)] if y.kesit else []),
                         "metin": ornekle(metin, y.metin, anahtar)})
        plan_baglamlari.append(metin)
    if yazili:
        log("Yazılı notların hangi paftalarla ilgili olduğu belirleniyor...")
        yazili_ns = [NotSonucu(y, None, 0.0) for y in yazili]
        yazili_vaka: dict[int, dict] = {}
        pafta_adi_indis = {p.ad: i for i, p in enumerate(c.paftalar)}
        for k, y in enumerate(yazili):
            v = hafiza.vaka_bul(vaka_anahtari(y.metin, "", proje), kaynak_kimligi) if tekrar_izinli else None
            if _vaka_dogrudan_uygun(v, kaynak_kimligi) and all(a in pafta_adi_indis for a in v["veri"].get("paftalar", [])):
                yazili_vaka[k] = v
        ozet = "\n".join(f"Sayfa {s}: {c.paftalar[i].ad} — {env.ozet(i, hucre_adlari.get(i))}"
                         for s, i in sorted(sayfa_pafta.items()))
        sorular = [f'Yazılı talimat #{y.no}: "{y.metin}"\n\nProjedeki paftalar (sayfa numaralarıyla):\n{ozet}'
                   for k, y in enumerate(yazili) if k not in yazili_vaka]
        try:
            ai_secimleri = iter(ai_mod.pafta_secimleri(sorular, log) if sorular else [])
        except ai_mod.AIHatasi as e:
            raise OtomatikHata(f"AI kullanılamadı: {e}") from None
        secimler = [{"sayfalar": [pafta_sayfa[pafta_adi_indis[a]] for a in yazili_vaka[k]["veri"].get("paftalar", [])
                                  if pafta_adi_indis[a] in pafta_sayfa]} if k in yazili_vaka else next(ai_secimleri)
                    for k in range(len(yazili))]
        once_d = pymupdf.open(once_pdf)
        try:
            for k, (ns, sec) in enumerate(zip(yazili_ns, secimler)):
                sayfalar = list(dict.fromkeys(x for x in (sec or {}).get("sayfalar", []) if x in sayfa_pafta))[:3]
                ns.paftalar = [sayfa_pafta[x] for x in sayfalar]
                if sayfalar:
                    ns.pafta_i, ns.yorum.sayfa, ns.benzerlik = ns.paftalar[0], sayfalar[0], eslesme[sayfalar[0]][1]
                    log(f"  #{ns.yorum.no} → sayfa {', '.join(map(str, sayfalar))}")
                else:
                    log(f"  #{ns.yorum.no} → sayfa seçilemedi")
                notlar.append(ns)
                metin = _yazili_istek_metni(ns.yorum, ns, c, env, hucre_ozetleri, tum_notlar, pafta_listesi,
                                            pafta_sayfa, ek)
                if k in yazili_vaka and _hafiza_plani_gecerli_mi(yazili_vaka[k], metin):
                    hafizadan[len(notlar) - 1] = yazili_vaka[k]
                    istekler.append(None)
                    plan_baglamlari.append(metin)
                    continue
                gor = [once_d[once_sayfa[i] - 1].get_pixmap(dpi=GORSEL_DPI).tobytes("png") for i in ns.paftalar]
                istekler.append({"gorseller": gor,
                                 "metin": ornekle(metin, ns.yorum.metin, vaka_anahtari(ns.yorum.metin, "", proje))})
                plan_baglamlari.append(metin)
        finally:
            once_d.close()
    sorulacak = [n for n, ist in enumerate(istekler) if ist is not None]
    planlar: list[dict | None] = [None] * len(notlar)
    for n, v in hafizadan.items():
        plan = copy.deepcopy(v["veri"]["plan"])
        plan["_hafiza"] = v["id"]
        plan["guven"] = "yuksek"  # personel onayladı
        planlar[n] = _plani_guncel_baglamla_dogrula(plan, plan_baglamlari[n])
        kullanilan_vakalar.add(v["id"])
    if hafizadan:
        log(f"Öğrenilenler: {len(hafizadan)} not daha önce onaylanan planla işlenecek (AI'ya sorulmadı).")
    ai_etiketi = "Öğrenilenler (AI planı istenmedi)"
    if sorulacak:
        log(f"AI {len(sorulacak)} notu inceliyor (not başına yarım-bir dakika sürebilir)...")
        try:
            ai_planlari, ai_etiketi = ai_mod.revizyon_planlari([istekler[n] for n in sorulacak], log)
        except ai_mod.AIHatasi as e:
            raise OtomatikHata(f"AI kullanılamadı: {e}") from None
        for n, plan in zip(sorulacak, ai_planlari):
            if plan is not None:
                # İlk ARES çalıştırmasında da sohbet revizesindeki kadar sıkı
                # hedef kontrolü uygula. Modelin görmediği/yanlış bir T kimliği
                # başka bir yazıya düşürülmez; kullanıcıya görünür hata olur.
                plan = _plani_guncel_baglamla_dogrula(plan, plan_baglamlari[n])
            planlar[n] = plan
    for ns, plan in zip(notlar, planlar):
        ns.plan = plan
    # Geniş kapsamlı adaylar, ilk onay penceresinden ÖNCE çözülür. Aynı
    # uygulama sırasını geçici çizimde izlemek, dar hedef değişikliklerinin
    # aday kümesini etkilemesini de görünür ve tekrar üretilebilir kılar.
    ilk_on_islemler: list[tuple[NotSonucu, dict]] = []
    for tur_sirasi in (("hucre_sirala",), ("yazi_degistir", "satir_ekle", "yazi_sil", "elle") + CIZIM_ISLEMLERI):
        for ns in notlar:
            ilk_on_islemler.extend((ns, islem) for islem in (ns.plan or {}).get("islemler", [])
                                    if islem.get("islem") in tur_sirasi)
    ilk_genel_isler = [(ns, islem) for ns in notlar for islem in (ns.plan or {}).get("islemler", [])
                         if islem.get("islem") == "proje_geneli"]
    proje_geneli_manifestlerini_hazirla(c, env, pafta_sayfa, sayfa_pafta, rev["kod"],
                                        ilk_on_islemler, ilk_genel_isler, log)
    if hafiza is not None and kullanilan_vakalar:
        hafiza.kullanildi(sorted(kullanilan_vakalar))
    return Hazirlik(dwg=dwg, notlu_pdf=notlu_pdf, calisma=calisma, once_dxf=once_dxf, once_pdf=once_pdf, rev=rev, tahmini=tahmini,
                    once_sayfa=once_sayfa, eslesme=eslesme, sayfa_pafta=sayfa_pafta, pafta_sayfa=pafta_sayfa,
                    sayfa_sayisi=sayfa_sayisi, pafta_adlari=[p.ad for p in c.paftalar], hucre_ozetleri=hucre_ozetleri,
                    pafta_listesi=pafta_listesi, notlar=notlar, proje=proje, ai_etiketi=ai_etiketi, hafizadan=len(hafizadan),
                    sorulacak=len(sorulacak), yonlendirme=yonlendirme, onceki_metin=onceki_metin, hafiza=hafiza,
                    kaynak_kimligi=kaynak_kimligi)


def _not_sozlugu(ns: NotSonucu, paftalar: list[str]) -> dict:
    return {"no": ns.yorum.no, "sayfa": ns.yorum.sayfa, "metin": ns.yorum.metin,
            "kaynak": {YAZILI: "yazili", REVIZE: "revize"}.get(ns.yorum.tur_pdf, "pdf"),
            "pafta": ", ".join(paftalar[i] for i in (ns.paftalar or ([ns.pafta_i] if ns.pafta_i is not None else []))),
            "paftalar": [paftalar[i] for i in ns.paftalar],
            "hafiza": (ns.plan or {}).get("_hafiza"),
            "durum": ns.durum, "plan": ns.plan, "islemler": [asdict(i) for i in ns.islemler]}


def _proje_geneli_ifadeleri(islem: dict) -> list[str]:
    """Aramayi plan ve uygulamada ayni, sirali imzayla kur."""
    sonuc: list[str] = []
    gorulen: set[str] = set()
    for ham in list(islem.get("arama") or []) + ([islem.get("eski")] if islem.get("eski") else []):
        metin = str(ham or "").strip()
        anahtar = _norm(metin)
        if anahtar and anahtar not in gorulen:
            sonuc.append(metin)
            gorulen.add(anahtar)
    return sonuc


def _proje_geneli_adaylari(env: Envanter, islem: dict, degisen: set[int] | None = None) -> tuple[list[dict], str | None]:
    """Guncel, degismemis adaylari bulur; kesilmis bir listeyi onaylatmaz."""
    ifadeler = _proje_geneli_ifadeleri(islem)
    if not ifadeler:
        return [], "Proje geneli değişikliği için aranacak ifade yok."
    ham = env.ara(ifadeler, en_fazla=PROJE_GENELI_EN_FAZLA_ADAY + 1)
    if len(ham) > PROJE_GENELI_EN_FAZLA_ADAY:
        return [], (f"Arama {PROJE_GENELI_EN_FAZLA_ADAY}'den fazla farklı aday buldu; "
                    "kapsamı daraltmadan kesilmiş aday listesi onaylanamaz.")
    atla = degisen or set()
    sonuc: list[dict] = []
    for grup in ham:
        kayitlar = [k for k in grup.get("kayitlar", [])
                    if id(k.m.e) not in atla and bool(getattr(k.m.e, "is_alive", True))]
        if kayitlar:
            sonuc.append({"id": str(grup.get("id", "")), "yazi": str(grup.get("yazi", "")), "kayitlar": kayitlar})
    return sonuc, None


def _proje_geneli_manifest_kayitlari(grup: dict, pafta_sayfa: dict[int, int]) -> list[dict]:
    """Bir aday grubunun onayda sabitlenecek tam kimlik/metin listesi."""
    sonuc = []
    for k in grup.get("kayitlar", []):
        pafta_i = int(getattr(k, "pafta_i", 0) or 0)
        sonuc.append({"id": str(getattr(k, "id", "")), "metin": str(getattr(k.m, "yazi", "")),
                       "pafta_i": pafta_i, "sayfa": int(pafta_sayfa.get(pafta_i, 0) or 0)})
    return sorted(sonuc, key=lambda x: (x["id"], x["pafta_i"], x["metin"]))


def _proje_geneli_manifest_olustur(islem: dict, adaylar: list[dict], karar: dict,
                                   pafta_sayfa: dict[int, int]) -> tuple[dict | None, str | None]:
    """AI cevabini tam aday karari olmayan bir cevap kabul etmeyecek sekilde sabitler."""
    ham_kararlar = karar.get("kararlar") if isinstance(karar, dict) else None
    if not isinstance(ham_kararlar, list):
        return None, "AI aday kararlarını okunur biçimde vermedi."
    grup_idleri = {str(g.get("id", "")) for g in adaylar}
    kararlar: dict[str, dict] = {}
    for ham in ham_kararlar:
        if not isinstance(ham, dict):
            return None, "AI aday kararlarından biri okunamadı."
        kimlik = str(ham.get("id", ""))
        if kimlik not in grup_idleri or kimlik in kararlar:
            return None, "AI aday listesindeki her yazıyı tam ve bir kez kararlaştırmadı."
        degistir = ham.get("degistir")
        yeni = ham.get("yeni", "")
        if not isinstance(degistir, bool) or not isinstance(yeni, str):
            return None, "AI aday kararının değiştir/yeni alanları geçersiz."
        if degistir and not yeni.strip():
            return None, "AI değiştirilecek bir aday için yeni metin vermedi."
        kararlar[kimlik] = {"degistir": degistir, "yeni": yeni if degistir else ""}
    if set(kararlar) != grup_idleri:
        return None, "AI aday listesindeki her yazıyı tam ve bir kez kararlaştırmadı."
    aday_manifesti = []
    for grup in adaylar:
        k = kararlar[str(grup["id"])]
        aday_manifesti.append({"yazi": str(grup["yazi"]),
                               "kayitlar": _proje_geneli_manifest_kayitlari(grup, pafta_sayfa),
                               "degistir": k["degistir"], "yeni": k["yeni"]})
    return {"surum": PROJE_GENELI_MANIFEST_SURUM,
            "arama": [_norm(x) for x in _proje_geneli_ifadeleri(islem)],
            "adaylar": aday_manifesti}, None


def _proje_geneli_manifestten_karar(islem: dict, adaylar: list[dict],
                                    pafta_sayfa: dict[int, int]) -> tuple[dict | None, str | None]:
    """Manifestin guncel aday setiyle bire bir uyustugunu denetler ve calisma kararini kurar."""
    manifest = islem.get(PROJE_GENELI_MANIFEST)
    if not isinstance(manifest, dict):
        return None, "Onaylı proje geneli karar manifesti yok."
    if manifest.get("surum") != PROJE_GENELI_MANIFEST_SURUM:
        return None, "Proje geneli karar manifesti sürümü desteklenmiyor."
    if manifest.get("arama") != [_norm(x) for x in _proje_geneli_ifadeleri(islem)]:
        return None, "Onaydan sonraki arama kapsamı karar manifestiyle uyuşmuyor."
    ham_adaylar = manifest.get("adaylar")
    if not isinstance(ham_adaylar, list):
        return None, "Proje geneli karar manifestindeki aday listesi okunamıyor."
    beklenen: dict[str, dict] = {}
    for ham in ham_adaylar:
        if not isinstance(ham, dict):
            return None, "Proje geneli karar manifestindeki adaylardan biri okunamıyor."
        yazi = ham.get("yazi")
        if not isinstance(yazi, str) or yazi in beklenen:
            return None, "Proje geneli karar manifestindeki aday kimliği geçersiz."
        kayitlar = ham.get("kayitlar")
        if not isinstance(kayitlar, list):
            return None, "Proje geneli karar manifestindeki aday kaydı geçersiz."
        duzeltilmis = []
        for k in kayitlar:
            if not isinstance(k, dict) or not isinstance(k.get("id"), str) or not isinstance(k.get("metin"), str):
                return None, "Proje geneli karar manifestindeki aday kaydı geçersiz."
            try:
                pafta_i, sayfa = int(k.get("pafta_i")), int(k.get("sayfa"))
            except (TypeError, ValueError):
                return None, "Proje geneli karar manifestindeki aday sayfası geçersiz."
            duzeltilmis.append({"id": k["id"], "metin": k["metin"], "pafta_i": pafta_i, "sayfa": sayfa})
        degistir, yeni = ham.get("degistir"), ham.get("yeni", "")
        if not isinstance(degistir, bool) or not isinstance(yeni, str) or (degistir and not yeni.strip()):
            return None, "Proje geneli karar manifestindeki değişiklik kararı geçersiz."
        beklenen[yazi] = {"kayitlar": sorted(duzeltilmis, key=lambda x: (x["id"], x["pafta_i"], x["metin"])),
                           "degistir": degistir, "yeni": yeni if degistir else ""}
    guncel = {str(g["yazi"]): g for g in adaylar}
    if set(beklenen) != set(guncel):
        return None, "Onaydan sonraki aday yazı kümesi karar manifestiyle uyuşmuyor."
    kararlar = []
    for yazi, grup in guncel.items():
        kayitlar = _proje_geneli_manifest_kayitlari(grup, pafta_sayfa)
        if kayitlar != beklenen[yazi]["kayitlar"]:
            return None, f"'{yazi}' adayının kimlik/metin/sayfa kaydı onaydan sonra değişmiş."
        kararlar.append({"id": grup["id"], "degistir": beklenen[yazi]["degistir"], "yeni": beklenen[yazi]["yeni"]})
    return {"kararlar": kararlar}, None


def proje_geneli_manifest_ozeti(islem: dict) -> str:
    """Onay metninde gosterilecek, karar manifestinden uretilen dar ozet."""
    manifest = islem.get(PROJE_GENELI_MANIFEST)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("adaylar"), list):
        neden = str(islem.get("_proje_geneli_plan_hatasi") or "onaylı karar manifesti hazırlanmadı")
        return "UYGULANMAYACAK: " + neden
    adaylar = [a for a in manifest["adaylar"] if isinstance(a, dict)]
    degisenler = [a for a in adaylar if a.get("degistir") is True and str(a.get("yeni") or "").strip()]
    konum_sayisi = sum(len(a.get("kayitlar") or []) for a in degisenler)
    ozet = (f"onaylı aday manifesti: {len(adaylar)} aday; {len(degisenler)} adayda "
            f"{konum_sayisi} yazı konumu değişecek")
    ornekler = []
    for aday in degisenler[:2]:
        kayitlar = aday.get("kayitlar") or []
        if not kayitlar:
            continue
        ilk = kayitlar[0]
        sayfa = str(ilk.get("sayfa") or "?")
        kimlik = str(ilk.get("id") or "?")
        ornekler.append(f"s.{sayfa} / {kimlik}: '{aday.get('yazi', '')}' → '{aday.get('yeni', '')}'")
    return ozet + ("; örnek: " + " | ".join(ornekler) if ornekler else "")


def _proje_geneli_plan_hatasi(ns: NotSonucu, islem: dict, neden: str) -> None:
    """Plan ve onay metninde görünür, uygulamada da fail-closed olacak hata."""
    islem.pop(PROJE_GENELI_MANIFEST, None)
    islem["_proje_geneli_plan_hatasi"] = neden
    if ns.plan is not None:
        satir = "proje_geneli uygulanmayacak: " + neden
        denetim = ns.plan.setdefault("_denetim_sorulari", [])
        if isinstance(denetim, list) and satir not in denetim:
            denetim.append(satir)


def _proje_geneli_manifesti_hazirla(ns: NotSonucu, islem: dict, adaylar: list[dict], c: Cizim,
                                    pafta_sayfa: dict[int, int], env: Envanter, log: Log) -> tuple[dict | None, str | None]:
    """Yeni plan için AI kararını alır; öğrenilmiş manifest yalnız tam eşleşirse kullanılır."""
    hafizadan = bool((ns.plan or {}).get("_hafiza"))
    if islem.get(PROJE_GENELI_MANIFEST) is not None:
        karar, hata = _proje_geneli_manifestten_karar(islem, adaylar, pafta_sayfa)
        if hata is None:
            return karar, None
        if hafizadan:
            return None, "Öğrenilmiş planın karar manifesti güncel adaylarla uyuşmuyor: " + hata
    elif hafizadan:
        return None, "Öğrenilmiş eski planda proje geneli karar manifesti yok; otomatik uygulanmayacak."

    if not adaylar:
        manifest, hata = _proje_geneli_manifest_olustur(islem, adaylar, {"kararlar": []}, pafta_sayfa)
        if hata is None:
            islem[PROJE_GENELI_MANIFEST] = manifest
            islem.pop("_proje_geneli_plan_hatasi", None)
        return {"kararlar": []} if hata is None else None, hata
    log("AI proje geneli adaylarını onay planı için inceliyor...")
    try:
        cevaplar = ai_mod.aday_kararlari([_aday_metni(ns, islem, adaylar, c, pafta_sayfa, env)], log)
        karar = cevaplar[0] if isinstance(cevaplar, list) and cevaplar else None
    except Exception as e:
        return None, f"Aday kararları planlama sırasında alınamadı: {e}"
    manifest, hata = _proje_geneli_manifest_olustur(islem, adaylar, karar, pafta_sayfa)
    if hata is None:
        islem[PROJE_GENELI_MANIFEST] = manifest
        islem.pop("_proje_geneli_plan_hatasi", None)
        return _proje_geneli_manifestten_karar(islem, adaylar, pafta_sayfa)
    return None, hata


def proje_geneli_manifestlerini_hazirla(c: Cizim, env: Envanter, pafta_sayfa: dict[int, int],
                                        sayfa_pafta: dict[int, int], rev_kodu: str,
                                        on_islemler: list[tuple[NotSonucu, dict]],
                                        genel_isler: list[tuple[NotSonucu, dict]], log: Log = print,
                                        revize_sayfalari: bool = False) -> None:
    """Gerçek çizime dokunmadan, uygulamadaki sırayı geçici kopyada izleyip manifestleri hazırlar."""
    if not genel_isler:
        return
    try:
        gecici_c = Cizim(copy.deepcopy(c.doc))
        gecici_env = Envanter(gecici_c, env.kimlik_haritasi(), env._son_no)
    except Exception as e:
        for ns, islem in genel_isler:
            _proje_geneli_plan_hatasi(ns, islem, f"Geçici çizim kopyası kurulamadı: {e}")
        return
    gecici_u = Uygulayici(gecici_c, gecici_env, rev_kodu, Sonuc(), sayfa_pafta)

    def sayfaya_bagla(ns: NotSonucu, islem: dict) -> None:
        if not revize_sayfalari:
            return
        sayfa = int(islem.get("sayfa") or 0)
        if sayfa in sayfa_pafta:
            ns.pafta_i, ns.yorum.sayfa = sayfa_pafta[sayfa], sayfa

    for ns, islem in on_islemler:
        sayfaya_bagla(ns, islem)
        _islem_calistir(gecici_u, ns, islem)
    # Silinen/eklenen yazılar ve taşınan adaylar gerçek uygulamayla aynı envaterde görülmeli.
    gecici_env.guncelle()
    for ns, islem in genel_isler:
        sayfaya_bagla(ns, islem)
        adaylar, hata = _proje_geneli_adaylari(gecici_env, islem, gecici_u.degisen)
        if hata is not None:
            _proje_geneli_plan_hatasi(ns, islem, hata)
            continue
        karar, hata = _proje_geneli_manifesti_hazirla(ns, islem, adaylar, gecici_c, pafta_sayfa, gecici_env, log)
        if hata is not None:
            _proje_geneli_plan_hatasi(ns, islem, hata)
            continue
        try:
            gecici_u.proje_geneli(ns, islem, adaylar, karar)
        except Exception as e:
            _proje_geneli_plan_hatasi(ns, islem, f"Geçici aday uygulaması başarısız oldu: {e}")
            continue
        gecici_env.guncelle()


def _proje_geneli_manifestlerini_uygula(u: Uygulayici, env: Envanter, pafta_sayfa: dict,
                                        isler: list, log: Log) -> None:
    """Onaylı manifestleri uygular; burada AI çağrısı yapmak yasaktır."""
    for ns, islem in isler:
        adaylar, hata = _proje_geneli_adaylari(env, islem, u.degisen)
        if hata is None:
            karar, hata = _proje_geneli_manifestten_karar(islem, adaylar, pafta_sayfa)
        if hata is not None:
            neden = str(islem.get("_proje_geneli_plan_hatasi") or hata)
            log(f"  #{ns.yorum.no}: proje geneli uygulanmadı: {neden}")
            ns.islemler.append(IslemSonucu("proje_geneli", islem.get("aciklama_tr", ""), HATA,
                                           ["Proje geneli işlemi atlandı: " + neden]))
            continue
        try:
            ns.islemler.append(u.proje_geneli(ns, islem, adaylar, karar))
        except Exception as e:
            ns.islemler.append(IslemSonucu("proje_geneli", islem.get("aciklama_tr", ""), HATA, [f"Hata: {e}"]))
        env.guncelle()


def _proje_geneli_uygula(u: Uygulayici, env: Envanter, c: Cizim, pafta_sayfa: dict, isler: list, log: Log) -> None:
    """Yalnız onaylı manifestleri uygular; bu aşamada AI kararına başvurulmaz."""
    _proje_geneli_manifestlerini_uygula(u, env, pafta_sayfa, isler, log)


def _islem_calistir(u: Uygulayici, ns: NotSonucu, isl: dict) -> IslemSonucu:
    ad = isl.get("islem")
    if ad == "elle":
        return IslemSonucu("elle", isl.get("aciklama_tr") or "Elle yapılacak iş", ELLE)
    try:
        return getattr(u, ad)(ns, isl)
    except Exception as e:  # tek işlemin hatası tüm revizyonu durdurmasın
        return IslemSonucu(str(ad), str(isl.get("aciklama_tr") or ad), HATA, [f"Hata: {e}"])


def uygula(h: Hazirlik, log: Log = print) -> Uygulama:
    """Kaynak DXF'i okur; notların planlarını uygular; antetleri ve revizyon listesini yazar. Çizim bellekte kalır (önizleme,
    inceleme, kayıt ve personelin revizeleri için: revizeler revize_uygula ile bu çizimin ÜZERİNE uygulanır)."""
    import ezdxf

    log("Çizim kaynaktan okunuyor...")
    c = Cizim(ezdxf.readfile(h.once_dxf))
    env = Envanter(c)
    sonuc = Sonuc()
    rev = dict(h.rev)
    iz = {"ilk_yazi": {}, "ucgen": {}}
    u = Uygulayici(c, env, rev["kod"], sonuc, h.sayfa_pafta, iz)
    for ns in h.notlar:
        ns.islemler = []
        ns.cevap = None
    log("Değişiklikler DWG'ye uygulanıyor...")
    # önce hücre sıralaması (konumlar değişiyor), sonra yazılar ve çizim işlemleri
    for tur_sirasi in (("hucre_sirala",), ("yazi_degistir", "satir_ekle", "yazi_sil", "elle") + CIZIM_ISLEMLERI):
        for ns in h.notlar:
            for isl in (ns.plan or {}).get("islemler", []):
                if isl.get("islem") in tur_sirasi:
                    ns.islemler.append(_islem_calistir(u, ns, isl))
    # Manifest, dar işlemlerden SONRA oluşan canlı aday kümesine bağlıdır.
    env.guncelle()
    _proje_geneli_uygula(u, env, c, h.pafta_sayfa,
                         [(ns, isl) for ns in h.notlar for isl in (ns.plan or {}).get("islemler", []) if isl.get("islem") == "proje_geneli"],
                         log)
    for ns in h.notlar:
        for mesaj in (ns.plan or {}).get("_denetim_sorulari", []):
            ns.islemler.append(IslemSonucu("ön kontrol", "AI planındaki belirsiz hedef uygulanmadı", HATA, [mesaj]))
        ns.guven_isle()
    revize_notlari: list[NotSonucu] = []

    # antet, revizyon listesi. Revizyon listesine sadece programın gerçekten uyguladığı işler yazılır; elle yapılacak işlerin
    # cümleleri raporda ayrıca verilir (personel işi bitirince listeye ekler). AI tekrarları birleştirip kısaltır.
    tum = h.notlar + revize_notlari
    yapilan = [ns.plan for ns in tum if ns.plan and any(i.durum in (UYGULANDI, UYARI) for i in ns.islemler)]
    elle_cumleleri = [{"no": ns.yorum.no, "en": ns.plan.get("rev_aciklama_en", ""), "tr": ns.plan.get("rev_aciklama_tr", "")}
                      for ns in h.notlar if ns.plan and ns.plan.get("rev_aciklama_en")
                      and any(i.durum == ELLE for i in ns.islemler)
                      and not any(i.durum in (UYGULANDI, UYARI) for i in ns.islemler)]
    cumleler = [{"en": p["rev_aciklama_en"], "tr": p["rev_aciklama_tr"]} for p in yapilan if p.get("rev_aciklama_en")]
    from .talep import aciklamalari_birlestir

    en, tr = aciklamalari_birlestir(yapilan)  # AI yoksa: tekrarsız birleştirme
    kayitli_aciklama = None
    if h.hafiza is not None and yapilan and all(p.get("_hafiza") for p in yapilan):
        kayitli_aciklama = h.hafiza.aciklama_bul("|".join(sorted(p["_hafiza"] for p in yapilan)))
    anahtar = json.dumps(cumleler, ensure_ascii=False, sort_keys=True)
    if kayitli_aciklama:
        en, tr = kayitli_aciklama
        log("Revizyon açıklaması onaylı kayıttan alındı.")
    elif anahtar in h.aciklama_onbellek:
        en, tr = h.aciklama_onbellek[anahtar]
    elif cumleler and h.ai_cagrilabilir:
        try:
            maddeler = ai_mod.rev_aciklamalarini_birlestir(cumleler, log)
            if maddeler:
                en, tr = " ".join(m["en"] for m in maddeler), " ".join(m["tr"] for m in maddeler)
            h.aciklama_onbellek[anahtar] = (en, tr)
        except Exception as e:  # isteğe bağlı adım: hata revizyonu durdurmaz
            log(f"Revizyon açıklaması birleştirilemedi ({e}); notlardaki cümleler olduğu gibi yazılıyor.")
    elif cumleler:
        # Dondurulmuş pakette uygulamadan sonra yeni bir AI kararı alınamaz.
        # ``aciklamalari_birlestir`` ile yukarıda kurulan deterministik metin
        # kullanılır; bu da planın aynı yanıtla uygulandığını korur.
        log("Dondurulmuş plan: revizyon açıklaması AI çağrısı olmadan birleştirildi.")
    if rev.get("aciklama"):  # olduğu gibi yazılacak tek açıklama (İngilizce/Türkçe ayrı satır yok)
        rev["aciklama_en"], rev["aciklama_tr"] = rev["aciklama"], ""
    else:
        rev["aciklama_en"], rev["aciklama_tr"] = rev.get("aciklama_en") or en, rev.get("aciklama_tr") or tr
    if not liste_sayfasi.var_mi(c):  # ilk revizyon: çizimde revizyon takip listesi sayfası yok
        log("Revizyon takip listesi sayfası yok; oluşturuluyor...")
        try:
            liste_sayfasi.olustur(c, sonuc)
        except Exception as e:  # sayfa oluşturulamazsa revizyon yine de tamamlanır
            sonuc.uyarilar.append(f"Revizyon takip listesi sayfası oluşturulamadı ({e}); elle eklenmeli.")
    son = son_sira(h.eslesme, yazdir.sayfa_sirasi(c))
    yeni_sayfa = {i: n for n, i in enumerate(son, 1)}
    if not str(rev.get("sayfa") or "").strip():
        degisen_paftalar = {i for i, p in enumerate(c.paftalar)
                            for d in sonuc.degisiklikler if d.pafta == p.ad and d.tur not in SAYFA_DISI_TURLER}
        from .islemler import _araliklar

        rev["sayfa"] = _araliklar(sorted(yeni_sayfa[i] for i in degisen_paftalar)) or "-"
    log("Antetler ve revizyon listesi güncelleniyor...")
    antet_oncesi, deg_oncesi = len(sonuc.uyarilar), len(sonuc.degisiklikler)
    c.revizyonu_antetlere_yaz(rev, sonuc, yalniz="antet" in u.yalniz_bu)
    c.revizyon_listesine_ekle(rev, sonuc, yalniz="liste" in u.yalniz_bu)
    genel_uyarilar = sonuc.uyarilar[antet_oncesi:]
    for r in u.yalniz_kayitlari:
        r.ayrinti += [d.aciklama for d in sonuc.degisiklikler[deg_oncesi:] if "yalnız" in d.aciklama][-1:]
        for m in genel_uyarilar:
            r.uyar(m)
        if genel_uyarilar and r.durum == UYGULANDI:
            r.durum = UYARI
    env.guncelle()  # revizelerde yeni yazılar da kimlikle anılsın; silinenler çıksın
    return Uygulama(c, env, sonuc, rev, genel_uyarilar, yeni_sayfa, elle_cumleleri, revize_notlari, iz)


def revize_uygula(h: Hazirlik, u: Uygulama, r: dict, log: Log = print) -> NotSonucu:
    """Personelin bir revizesini MEVCUT çizimin üzerine uygular: yalnız revizedeki işlemler çalışır; notlar yeniden uygulanmaz,
    çizimin geri kalanına dokunulmaz. r: {no, metin, islemler, cevaplar, ozet_tr}. Döner: revizenin sözde notu (işlem sonuçlarıyla).
    Antet ve revizyon listesi ilk uygulamadaki gibi kalır."""
    uy = Uygulayici(u.c, u.env, u.rev["kod"], u.sonuc, h.sayfa_pafta, u.iz)
    y = Yorum(no=int(r["no"]), sayfa=0, yazar="Personel revizesi", tarih="", metin=str(r.get("metin", "")), tur_pdf=REVIZE,
              konum=[0.0, 0.0, 0.0, 0.0])
    rns = NotSonucu(y, None, 1.0, plan={"tur": "ARES değişikliği", "ozet_tr": r.get("ozet_tr", ""), "islemler": r.get("islemler", []),
                                        "cevap_en": "", "rev_aciklama_en": "", "rev_aciklama_tr": "", "guven": "yuksek"})
    sayfalar = [int(i.get("sayfa") or 0) for i in r.get("islemler", []) if int(i.get("sayfa") or 0) in h.sayfa_pafta]
    rns.paftalar = list(dict.fromkeys(h.sayfa_pafta[s] for s in sayfalar))
    genel = []
    for isl in r.get("islemler", []):
        s = int(isl.get("sayfa") or 0)
        rns.pafta_i = h.sayfa_pafta.get(s, rns.paftalar[0] if rns.paftalar else None)
        y.sayfa = s or (h.pafta_sayfa.get(rns.pafta_i, 0) if rns.pafta_i is not None else 0)
        if isl.get("islem") == "proje_geneli":
            genel.append((rns, isl))
            continue
        rns.islemler.append(_islem_calistir(uy, rns, isl))
        if isl.get("islem") == "hucre_sirala":
            u.c.engelleri_sifirla()
    if genel:
        u.env.guncelle()
        _proje_geneli_uygula(uy, u.env, u.c, h.pafta_sayfa, genel, log)
    notlar = {ns.yorum.no: ns for ns in h.notlar}
    for cv in r.get("cevaplar") or []:
        if int(cv.get("no", 0)) in notlar:
            notlar[int(cv["no"])].cevap = str(cv.get("cevap_en", ""))
    u.env.guncelle()
    u.revize_notlari.append(rns)
    return rns


def plan_sozlugu(h: Hazirlik, u: Uygulama, revizeler: list[dict] | None = None) -> dict:
    """plan.json içeriği (onay ve düzeltme turu için)."""
    paftalar = [p.ad for p in u.c.paftalar]
    return {
        "proje": h.proje,
        "kaynak_kimligi": getattr(h, "kaynak_kimligi", None),
        "revizyon": u.rev,
        "sayfa_eslesmesi": {str(s): {"pafta": paftalar[i], "benzerlik": round(v, 3)} for s, (i, v) in h.eslesme.items()},
        "notlar": [_not_sozlugu(ns, paftalar) for ns in h.notlar],
        "revizeler": [{**{k: v for k, v in r.items() if not k.startswith("_")},
                       "islem_sonuclari": [asdict(i) for i in rns.islemler]} for r, rns in zip(revizeler or [], u.revize_notlari)],
        "yonlendirme": h.yonlendirme,
        "degisiklikler": [asdict(d) for d in u.sonuc.degisiklikler],
        "uyarilar": u.genel_uyarilar,
    }


def kaydet(h: Hazirlik, u: Uygulama, klasor: Path, log: Log = print, revizeler: list[dict] | None = None) -> dict:
    """Yeni DWG, kontrol raporu (önce/sonra görüntüleri), müşteriye cevap listesi ve plan.json'u klasöre yazar. Yeni PDF teslim
    edilmez (personel DWG'yi düzenleyip PDF'i ARES'ten basar); raporda görünecek paftalar iç kullanım için geçici basılır."""
    from . import oda
    from .yollar import kisa_ad

    klasor.mkdir(parents=True, exist_ok=True)
    c = u.c
    yeni_dwg = kisa_ad(klasor, h.dwg.stem, ".dwg", f" - {u.rev['kod']}")
    yeni_dxf = yeni_dwg.with_suffix(".dxf")
    dxf_kayit.kaydet(c.doc, yeni_dxf)
    log("DWG kaydediliyor (ODA) ve rapor görüntüleri basılıyor...")
    dwg_isi = ThreadPoolExecutor(1).submit(oda.dxf_to_dwg, yeni_dxf, yeni_dwg)  # basımla aynı anda
    tum = h.notlar + u.revize_notlari
    pafta_indis = {p.ad: i for i, p in enumerate(c.paftalar)}
    gerekli = sorted({pafta_indis[d.pafta] for d in _rapor_degisiklikleri(tum, u.sonuc) if d.pafta in pafta_indis},
                     key=lambda i: u.yeni_sayfa.get(i, 0))
    sonra_pdf = h.calisma / f"sonra-{dt.datetime.now():%H%M%S}.pdf"
    if gerekli:
        yazdir.pdf_bas(yeni_dxf, sonra_pdf, sira=gerekli, log=log, hafif=True)
    sonra_sayfa = {i: n for n, i in enumerate(gerekli, 1)}
    yeni_dwg = dwg_isi.result()
    log("Rapor hazırlanıyor...")
    rapor = klasor / "rapor.html"
    _rapor_yaz(rapor, klasor, c, tum, u.sonuc, u.genel_uyarilar, u.rev, h.once_pdf, h.once_sayfa, sonra_pdf, sonra_sayfa,
               u.yeni_sayfa, u.elle_cumleleri,
               {"Kaynak çizim": h.dwg.name, "Müşteri notlu PDF": h.notlu_pdf.name if h.notlu_pdf else "verilmedi (yazılı notlar)",
                "Yeni çizim": yeni_dwg.name,
                "AI": h.ai_etiketi + (f"; {h.hafizadan} not öğrenilenlerden" if h.hafizadan else ""),
                "Personel revizeleri": len(u.revize_notlari) or "yok",
                "Sayfa eşleşmesi": f"{len(h.eslesme)}/{h.sayfa_sayisi} sayfa" if h.notlu_pdf else "PDF verilmedi (sayfalar antet sırasına göre)"})
    excel = klasor / "yorum-cevaplari.xlsx"
    _excel_yaz(excel, h.notlar)
    plan = klasor / "plan.json"
    plan.write_text(json.dumps(plan_sozlugu(h, u, revizeler), ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        yeni_dxf.unlink()
        sonra_pdf.unlink(missing_ok=True)
    except OSError:
        pass
    sayac: dict[str, int] = {}
    for ns in h.notlar:
        sayac[ns.durum] = sayac.get(ns.durum, 0) + 1
    log("Notlar: " + ", ".join(f"{v} {k.lower()}" for k, v in sayac.items()) + ".")
    log(f"Yeni çizim: {yeni_dwg}")
    return {"klasor": klasor, "dwg": yeni_dwg, "rapor": rapor, "excel": excel, "ozet": sayac, "kod": u.rev["kod"], "plan": plan,
            "hafiza": {"onayli": h.hafizadan, "ai": h.sorulacak}}


def otomatik_revizyon(dwg: Path, notlu_pdf: Path | None = None, rev: dict | None = None, cikti=None,
                      log: Log = print, sadece_plan: bool = False, yazili_notlar: str = "",
                      yonlendirme: str = "", onceki_plan=None, hafiza_kullan: bool = True,
                      profil: str | None = None) -> dict:
    """Tek seferde revizyon (komut satırı): hazırla + uygula + kaydet.

    notlu_pdf: müşterinin notlu PDF'i (isteğe bağlı). yazili_notlar: PDF'te işaretli olmayan notlar, her satır bir not.
    yonlendirme: personelin AI'ya genel yönlendirmesi / önceki denemedeki hatalar. onceki_plan: önceki denemenin
    plan.json'u (yol ya da sözlük); düzeltme turunda AI'ya gösterilir.
    sadece_plan: geliştirme modu; AI planlarını üretip plan.json yazar, DWG'ye dokunmaz.
    hafiza_kullan: onaylı vakaları yeniden kullan, benzer örnekleri AI'ya göster. profil: öğrenilenlerin profili."""
    from .islemler import _klasor

    t0 = time.time()
    dwg = Path(dwg)
    klasor = _klasor(cikti, dwg, "-otomatik")
    calisma = klasor / "_calisma"
    h = hazirla(dwg, notlu_pdf, calisma, rev, log, yazili_notlar, yonlendirme, onceki_plan, hafiza_kullan, profil)
    if sadece_plan:
        paftalar = h.pafta_adlari
        plan = klasor / "plan.json"
        plan.write_text(json.dumps({
            "proje": h.proje,
            "notlar": [{k: v for k, v in _not_sozlugu(ns, paftalar).items() if k not in ("durum", "islemler")}
                       for ns in h.notlar]}, ensure_ascii=False, indent=2), encoding="utf-8")
        # ``plan.json`` insan incelemesi / öğrenme akışı için eski, uyumlu
        # biçimini korur. Ayrı paket ise bütün hedef kanıtlarını ve kaynak
        # parmak izlerini taşır; yalnız o dosya sonraki bir oturumda uygulanır.
        uygulama_plani = klasor / "uygulama-plani.json"
        uygulama_plani.write_text(json.dumps(dondurulmus_plan_sozlugu(h), ensure_ascii=False, indent=2,
                                             allow_nan=False), encoding="utf-8")
        log(f"Sadece plan: {plan}")
        log(f"AI'sız uygulanabilir dondurulmuş plan: {uygulama_plani}")
        return {"klasor": klasor, "plan": plan, "uygulama_plani": uygulama_plani}
    u = uygula(h, log)
    s = kaydet(h, u, klasor, log)
    onerilen: list[str] = []
    if h.yonlendirme and h.onceki_metin:  # düzeltme turu: personele onaylaması için genel kural önerilir
        try:
            log("Düzeltmeden genel kural çıkarılıyor...")
            onerilen = ai_mod.kural_oner(
                f"ÖNCEKİ DENEME:\n{h.onceki_metin}\n\nPERSONELİN BİLDİRDİĞİ HATALAR / YÖNLENDİRME:\n{h.yonlendirme}\n\n"
                f"YENİ DENEMEDE YAPILANLAR:\n{onceki_ozeti({'notlar': [_not_sozlugu(ns, h.pafta_adlari) for ns in h.notlar]})}")
            for k in onerilen:
                log(f"  Önerilen kural: {k}")
        except Exception as e:  # isteğe bağlı adım
            log(f"Kural önerisi alınamadı ({e}).")
    # Ara dosyalar (DXF'ler ~20 MB, geçici PDF'ler, kesitler) gereksiz: çıktı klasöründe yeni DWG, rapor, cevap listesi ve
    # plan.json kalır.
    shutil.rmtree(calisma, ignore_errors=True)
    log(f"Bitti ({(time.time() - t0) / 60:.1f} dk). Yeni çizim: {s['dwg'].name}")
    return {**s, "onerilen_kurallar": onerilen}


# ---- rapor ---------------------------------------------------------------------
def _pafta_kirp(pdf: pymupdf.Document, sayfa_no: int, p, bolge, dpi: int = KESIT_DPI) -> Image.Image:
    sayfa = pdf[sayfa_no - 1]
    gen, yuk = sayfa.rect.width, sayfa.rect.height
    s = min(gen / (p.x1 - p.x0), yuk / (p.y1 - p.y0))
    x0, y0, x1, y1 = bolge
    r = pymupdf.Rect((x0 - p.x0) * s, yuk - (y1 - p.y0) * s, (x1 - p.x0) * s, yuk - (y0 - p.y0) * s) & sayfa.rect
    if r.is_empty:
        r = sayfa.rect
    pix = sayfa.get_pixmap(clip=r, dpi=dpi, annots=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def _fark(a: Image.Image, b: Image.Image) -> Image.Image:
    w, h = min(a.width, b.width), min(a.height, b.height)
    ga = np.asarray(a.convert("L"))[:h, :w] < 200
    gb = np.asarray(b.convert("L"))[:h, :w] < 200
    out = np.full((h, w, 3), 255, np.uint8)
    out[ga & gb] = (150, 150, 150)
    out[ga & ~gb] = (220, 30, 30)
    out[~ga & gb] = (20, 160, 60)
    return Image.fromarray(out)


def _kaydet(img: Image.Image, yol: Path) -> str:
    img.save(yol, optimize=True)
    return yol.name


def _rapor_degisiklikleri(notlar: list[NotSonucu], sonuc: Sonuc) -> list[Degisiklik]:
    """Raporda önce/sonra görüntüsü gösterilecek değişiklikler: her işlemin ilk NOT_BASINA_GORSEL değişikliği, bir
    revizyon listesi ve bir antet örneği."""
    secilen = [sonuc.degisiklikler[di] for ns in notlar for isl in ns.islemler for di in isl.degisiklikler[:NOT_BASINA_GORSEL]]
    secilen += [d for d in sonuc.degisiklikler if d.tur == "revizyon listesi"][:1]
    secilen += [d for d in sonuc.degisiklikler if d.tur == "antet"][:1]
    return secilen


def _rapor_yaz(hedef: Path, klasor: Path, c: Cizim, notlar: list[NotSonucu], sonuc: Sonuc, genel_uyarilar: list[str],
               rev: dict, once_pdf: Path, once_sayfa: dict[int, int], sonra_pdf: Path, sonra_sayfa: dict[int, int],
               yeni_sayfa: dict[int, int], elle_cumleleri: list[dict], ozet: dict) -> None:
    e = html.escape
    gorsel_klasor = klasor / "rapor-gorselleri"
    gorsel_klasor.mkdir(exist_ok=True)
    pafta_indis = {p.ad: i for i, p in enumerate(c.paftalar)}
    once_d = pymupdf.open(once_pdf)
    yeni_d = pymupdf.open(sonra_pdf) if sonra_pdf.exists() else None

    def ikili(d: Degisiklik, ad: str) -> str:
        i = pafta_indis.get(d.pafta)
        if i is None:
            return ""
        p = c.paftalar[i]
        if yeni_d is None or i not in sonra_sayfa:
            return ""
        b = _pafta_kirp(yeni_d, sonra_sayfa[i], p, d.bolge)
        if i not in once_sayfa:  # revizyonda oluşturulan sayfa: önceki halı yok
            fb = _kaydet(b, gorsel_klasor / f"{ad}_sonra.png")
            return (f'<div class="uclu"><figure><figcaption>Yeni sayfa (sayfa {yeni_sayfa[i]})</figcaption>'
                    f'<img src="rapor-gorselleri/{fb}"></figure></div>')
        a = _pafta_kirp(once_d, once_sayfa[i], p, d.once_bolge or d.bolge)
        fa, fb = _kaydet(a, gorsel_klasor / f"{ad}_once.png"), _kaydet(b, gorsel_klasor / f"{ad}_sonra.png")
        if d.once_bolge:
            ucuncu = ("<figure><figcaption>Fark</figcaption><p class='kucuk'>Hücre sırası değiştiği için 'Önce' "
                      "görüntüsü hücrenin eski yerinden alındı; fark görüntüsü çıkarılmadı.</p></figure>")
        else:
            ff = _kaydet(_fark(a, b), gorsel_klasor / f"{ad}_fark.png")
            ucuncu = (f'<figure><figcaption>Fark: kırmızı silinen, yeşil eklenen</figcaption>'
                      f'<img src="rapor-gorselleri/{ff}"></figure>')
        return (f'<div class="uclu"><figure><figcaption>Önce</figcaption><img src="rapor-gorselleri/{fa}"></figure>'
                f'<figure><figcaption>Sonra (sayfa {yeni_sayfa[i]})</figcaption>'
                f'<img src="rapor-gorselleri/{fb}"></figure>{ucuncu}</div>')

    yapilacaklar = []
    kartlar = []
    for ns in notlar:
        y = ns.yorum
        plan = ns.plan or {}
        yazili_mi = y.tur_pdf in (YAZILI, REVIZE)
        revize_mi = y.tur_pdf == REVIZE
        kisa = "revize" if revize_mi else "yazılı" if yazili_mi else f"s.{y.sayfa}"
        baslik_konum = "personelin revizesi" if revize_mi else "yazılı talimat" if yazili_mi else f"sayfa {y.sayfa}"
        if ns.paftalar:
            pafta = ", ".join(c.paftalar[i].ad for i in ns.paftalar)
        else:
            pafta = c.paftalar[ns.pafta_i].ad if ns.pafta_i is not None else ("seçilemedi" if yazili_mi else "eşleşmedi")
        islem_satirlari = []
        gorsel_html = []
        for k, isl in enumerate(ns.islemler):
            sinif = {UYGULANDI: "ok", UYARI: "uyari", ELLE: "elle", HATA: "hata"}[isl.durum]
            islem_satirlari.append(
                f'<li class="{sinif}"><b>{e(isl.durum)}</b> — {e(isl.aciklama)}'
                + ("".join(f"<div class='ayrinti'>{e(a)}</div>" for a in isl.ayrinti)) + "</li>")
            if isl.durum in (ELLE, HATA, UYARI):
                yapilacaklar.append(f"#{y.no} ({kisa}) {isl.durum}: {isl.aciklama}"
                                    + (f" — {'; '.join(isl.ayrinti)}" if isl.ayrinti else ""))
            for n, di in enumerate(isl.degisiklikler[:NOT_BASINA_GORSEL]):
                d = sonuc.degisiklikler[di]
                gorsel_html.append(f"<p class='alt'>{e(d.pafta)}: {e(d.aciklama)}</p>" + ikili(d, f"n{y.no}_{k}_{n}"))
            if len(isl.degisiklikler) > NOT_BASINA_GORSEL:
                gorsel_html.append(f"<p class='alt'>... ve {len(isl.degisiklikler) - NOT_BASINA_GORSEL} değişiklik "
                                   "daha (tümü aşağıdaki listede).</p>")
        if ns.plan is None:
            yapilacaklar.append(f"#{y.no} ({kisa}): AI planı alınamadı; not elle incelenmeli.")
        kesit = ""
        if y.kesit:
            ad = f"not{y.no}_musteri.png"
            Image.open(y.kesit).save(gorsel_klasor / ad)
            kesit = f'<img class="kesit" src="rapor-gorselleri/{ad}">'
        kartlar.append(f"""<section class="kart" id="not{y.no}">
<h3>{'Revize' if revize_mi else 'Not'} #{y.no} — {baslik_konum} — <span class="durum">{e(ns.durum)}</span></h3>
<div class="ust"><div>{kesit}</div><div>
<p><b>{'Personel' if revize_mi else 'Müşteri'}:</b> {e(y.metin)}</p>
<p><b>Pafta:</b> {e(pafta)}{f' (benzerlik {ns.benzerlik:.2f})' if ns.pafta_i is not None and not yazili_mi else ''}</p>
<p><b>AI'nın anlayışı:</b> {e(plan.get('ozet_tr', '-'))} <span class="kucuk">[{e(plan.get('tur', '-'))}, güven:
{e(plan.get('guven', '-'))}]</span>{" <span class='kucuk'>— daha önce onaylanan plan yeniden kullanıldı (öğrenilen)</span>" if plan.get('_hafiza') else ''}</p>
{'' if revize_mi else f"<p><b>Cevap (EN):</b> {e(ns.cevap if ns.cevap is not None else plan.get('cevap_en', '-'))}</p>"}
</div></div>
<ul class="islemler">{''.join(islem_satirlari) or '<li>Çizimde işlem yok.</li>'}</ul>
{''.join(gorsel_html)}
</section>""")
    antet = [d for d in sonuc.degisiklikler if d.tur in ("antet", "revizyon listesi")]
    antet_html = "".join(f"<p class='alt'>{e(d.pafta)}: {e(d.aciklama)}</p>" + ikili(d, f"antet{k}")
                         for k, d in enumerate([d for d in antet if d.tur == "revizyon listesi"][:1]
                                               + [d for d in antet if d.tur == "antet"][:1]))
    tum = "".join(f"<tr><td>{e(d.tur)}</td><td>{e(d.pafta)}</td><td>{e(d.aciklama)}</td></tr>"
                  for d in sonuc.degisiklikler if d.tur != "antet")
    ozet_html = "".join(f"<tr><th>{e(k)}</th><td>{e(str(v))}</td></tr>" for k, v in ozet.items())
    rev_html = (f"<tr><th>Revizyon</th><td>{e(rev['kod'])} — {e(rev['tarih'])}</td></tr>"
                f"<tr><th>Açıklama (EN)</th><td>{e(rev['aciklama_en'])}</td></tr>"
                f"<tr><th>Açıklama (TR)</th><td>{e(rev['aciklama_tr'])}</td></tr>"
                f"<tr><th>Revizyon listesindeki sayfa</th><td>{e(str(rev.get('sayfa', '')))}</td></tr>")
    liste = "".join(f"<li>{e(m)}</li>" for m in yapilacaklar + genel_uyarilar) or "<li>Yok</li>"
    elle_html = ""
    if elle_cumleleri:
        elle_html = ("<h2>Elle işler bitince revizyon listesine eklenecek cümleler</h2><p>Program revizyon listesine sadece "
                     "kendi yaptığı işleri yazdı. Aşağıdaki işleri yapınca listeye ekleyin:</p><ul>"
                     + "".join(f"<li>Not #{c['no']}: {e(c['en'])} / {e(c['tr'])}</li>" for c in elle_cumleleri) + "</ul>")
    hedef.write_text(f"""<!doctype html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Revizyon {e(rev['kod'])} raporu</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#1b1b1b;background:#fff;max-width:1400px}}
table{{border-collapse:collapse;margin:8px 0 20px}}td,th{{border:1px solid #ccc;padding:4px 8px;text-align:left;vertical-align:top}}
th{{background:#f1f3f6}}.kart{{border:1px solid #ddd;border-radius:6px;padding:12px 16px;margin:18px 0}}
.ust{{display:grid;grid-template-columns:minmax(0,420px) 1fr;gap:16px}}.kesit{{width:100%;border:1px solid #eee}}
.uclu{{display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px;margin-bottom:12px}}figure{{margin:0}}
img{{max-width:100%;border:1px solid #eee}}.uclu img{{width:100%}}figcaption{{font-weight:600;margin-bottom:4px;font-size:13px}}
.islemler li{{margin:4px 0}}.ok b{{color:#1a7f37}}.uyari b{{color:#b26a00}}.elle b{{color:#0b5cad}}.hata b{{color:#c62828}}
.ayrinti{{color:#555;font-size:13px;margin-left:12px}}.alt{{margin:10px 0 4px;font-weight:600}}
.durum{{color:#0b5cad}}.kucuk{{color:#666;font-size:13px}}
@media (max-width:900px){{.ust,.uclu{{grid-template-columns:1fr}}}}
</style></head><body>
<h1>Revizyon {e(rev['kod'])} — otomatik revizyon raporu</h1>
<p>Program notları AI ile yorumlayıp DWG'ye uyguladı. Lütfen her notun önce/sonra görüntüsünü kontrol edin;
yanlış ya da eksik olanı yeni DWG'yi açıp düzeltin. Görüntüler programın kendi PDF basımındandır.</p>
<table>{ozet_html}{rev_html}</table>
<h2>Personelin yapması / kontrol etmesi gerekenler</h2><ul>{liste}</ul>
{elle_html}
<h2>Notlar</h2>{''.join(kartlar)}
<h2>Antet ve revizyon listesi</h2>{antet_html}
<h2>Tüm değişiklikler ({sum(1 for d in sonuc.degisiklikler if d.tur != 'antet')}, antetler hariç)</h2>
<table><tr><th>Tür</th><th>Pafta</th><th>Açıklama</th></tr>{tum}</table>
</body></html>""", encoding="utf-8")
    once_d.close()
    if yeni_d is not None:
        yeni_d.close()


def _excel_yaz(hedef: Path, notlar: list[NotSonucu]) -> None:
    """Müşteriye gönderilecek cevap listesi (comment response sheet) taslağı."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment

    from .pdf_yorumlar import _baslik_bicimi, _resim_ekle

    sutunlar = [("No", 5), ("Page", 7), ("Customer comment", 45), ("Snapshot", 47), ("Response", 50),
                ("Yapılan işlem (TR)", 50), ("Durum", 22), ("AI güveni", 10)]
    wb = Workbook()
    ws = wb.active
    ws.title = "Comment response"
    ws.append([b for b, _ in sutunlar])
    _baslik_bicimi(ws, sutunlar)
    for ns in notlar:
        plan = ns.plan or {}
        yapilan = "; ".join(f"[{i.durum}] {i.aciklama}" for i in ns.islemler) or plan.get("ozet_tr", "")
        cevap = ns.cevap if ns.cevap is not None else plan.get("cevap_en", "")
        ws.append([ns.yorum.no, ns.yorum.sayfa or "-", ns.yorum.metin, "", cevap, yapilan, ns.durum,
                   {"dusuk": "düşük", "yuksek": "yüksek"}.get(plan.get("guven", ""), plan.get("guven", ""))])
        satir = ws.max_row
        for c in ws[satir]:
            c.alignment = Alignment(vertical="top", wrap_text=True)
        if ns.yorum.kesit:
            ws.row_dimensions[satir].height = _resim_ekle(ws, ns.yorum.kesit, f"D{satir}")
    wb.save(hedef)
