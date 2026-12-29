"""Açık düzeltmeler: yönlendirmeden çıkan, belirli bölge/pano/cihaz/bağlantılara uygulanan değişiklikler.

Genel çizim kuralları (kablo tanımı, RAI bağlantı yöntemi...) tarif.py'deki alanlardır. Ama her katta farklı durumlar çıkar
("şu RAI şu IT'ye bağlansın", "bu bölgede IT sırası şöyle olsun", "şu bağlantının kablosu farklı"); her biri için yazılıma yeni bir
kural eklemek yerine yapay zekâ bunları açık düzeltmelere çevirir: küçük bir işlem sözlüğü (aşağıda) ve plandaki etiketlere
başvuran alanlar. Motor (ciz.py) düzeltmeleri aynen uygular, her birinin uygulanıp uygulanmadığını (ve nedenini) bildirir.
Düzeltmeler katın geçmişinde durur; onaylanınca o plan dosyası için kaydedilir (kat kaydı), böylece aynı dosya aynı çizimi verir.
"""
from __future__ import annotations

import fnmatch
import json
import math
import re
import uuid
from decimal import Decimal, InvalidOperation

from . import tarif as T
from .okuyucu import Bolge, Dugum, KatPlani

# bölge içinde işleyen tarif alanları: 'bolge_kurali' yalnız bunları tek bir bölgeye daraltabilir (öteki alanlar tüm katı etkiler)
BOLGE_ALANLARI = ("kablo_it_arasi", "kablo_rai", "kablo_rai_rai", "kablo_mk", "kablo_akp", "rai_baglanti", "it_basina_rai", "en_yakin_olcut",
                  "zincir_duzeni", "mk_ciz", "akp_ciz", "rai_rai_hatti")

# işlem -> yapay zekâya anlatılan açıklama (alanlar: cihaz, it, bolge, sira, kimden, kime, kablo, hedef, metin)
ISLEMLER: dict[str, str] = {
    "bagla": "Planda olan bir cihazı (LAP/RAI, AKP, MK) belirli bir IT panosuna bağlar. Alanlar: cihaz (plandaki etiket, "
             "ör. MH-3-ZK-LAP2), it (aynı bölgedeki IPS etiketi, ör. MH-3-ZK-IPS4). Birkaç cihaz için her biri ayrı işlem olur.",
    "ekle": "Planda olmayan bir cihazı bir IT panosuna bağlı olarak ekler. Alanlar: hedef (RAI, AKP ya da MK), it (IPS etiketi), "
            "metin (isteğe bağlı: cihaza yazılacak ad). Her cihaz ayrı işlem olur.",
    "it_sirala": "Bir bölgedeki IT panolarının soldan sağa sırasını belirler. Alanlar: bolge (ör. MH-3-ZK), sira (IPS etiketleri "
                 "soldan sağa; bölgedeki hepsini yaz, yazılmayanlar sona eklenir).",
    "kablo": "Belirli bağlantıların kablosunu değiştirir. Alanlar: kimden ve kime (bağlantının iki ucu, plandaki etiketler; yalnız "
             "biri verilirse o ucun tüm bağlantıları değişir), kablo (tam tanım, ör. '4x2,5 mm2 blendajlı LIHCH (açıklama)').",
    "cizme": "Bir bölgeyi ya da bir panoyu/cihazı bu katta çizmez. Alan: hedef (bölge adı ya da plandaki etiket).",
    "yazi": "Bir bölgenin, panonun (IPS) ya da cihazın (LAP/AKP/MK) çizimde görünen adını değiştirir. Alanlar: hedef (bölge adı ya da "
            "plandaki etiket), metin.",
    "not": "Bantta kablo açıklamalarının yanına bir not satırı ekler. Alan: metin.",
    "bolge_sirasi": "Bölgelerin çizimdeki sırasını belirler. Alan: sira (bölge adları, istenen sırayla; yazılmayanlar sona eklenir).",
    "satir_basi": "Bir bölgeyi yeni satırdan başlatır. Alan: bolge.",
    "bolge_kurali": "Bir çizim tarifi alanını yalnızca tek bir bölge için değiştirir; öteki bölgeler genel tarifle çizilir (ör. bir bölgede "
                    "kablo ya da RAI bağlantı yöntemi farklıysa). Alanlar: bolge, hedef (tarif alanının adı), metin (yeni değer). Yalnız "
                    "bölge içinde işleyen alanlarda geçerli: " + ", ".join(BOLGE_ALANLARI) + ".",
    "renk": "Çizimdeki öğelerin rengini değiştirir. Alanlar: hedef (öğe sınıfı: kablo, kablo_etiketi (kablo yazısı + damar "
            "çentikleri), kablo_yazisi (yalnız '2x1 mm2 LIHCH' gibi yazı), kablo_centigi (yalnız çentik işaretleri '\\\\'), it, rai, "
            "cihaz, plan_adi, bolge_etiketi, kat_yazisi, not, ek (düzeltmelerle eklenenler), hepsi), renk (kırmızı, sarı, yeşil, camgöbeği, mavi, "
            "pembe/mor, beyaz, gri, turuncu ya da ACI renk numarası). Süzgeçler (isteğe bağlı): cihaz (bir pano/cihaz etiketi ya da "
            "joker; onun sembolü ve bağlantıları), bolge (bölge adı ya da joker), kimden+kime (tek bir bağlantı).",
    "sembol": "Yeni bir sembol (programın bilmediği bir cihaz türü dahil: HMI, ASSET, buton, sensör...) çizer ve isteğe bağlı olarak "
              "bir panoya/cihaza kabloyla bağlar. Alanlar: hedef (yanına konacağı pano/cihaz etiketi ya da joker, bölge adı ya da "
              "'bant'), metin (sembolün içindeki yazı; aynı zamanda sembolün adı olur, sonraki düzeltmeler bu adla başvurabilir), "
              "sekil (kutu, daire, ucgen, ya da şablondaki bir blok için 'blok:<blok adı>'), yon (hedefin neresine: ust, alt, sag, "
              "sol; varsayılan sag), dx/dy (ek kaydırma, çizim birimi), genislik/yukseklik (varsayılan 24 x 12), kablo (verilirse "
              "hedefle sembol arasına bu kabloyla bağlantı çizilir), renk.",
    "hat": "İki pano/cihaz/sembol arasına bir bağlantı hattı çizer (zincirde olmayan bir bağlantı, RAI'dan RAI'ya, IT'den başka bir "
           "bölgedeki IT'ye...). Alanlar: kimden, kime (etiketler; başka bir kattaki için 'KATKODU:etiket', ör. 'ZK:MH-7-ZK-IPS1'; "
           "kimden joker ise her biri kime'ye, ikisi de eşit sayıda eşleşen jokerse sırayla ikişer bağlanır), kablo (etiketi), yon "
           "(güzergâh: alt = isim şeritlerinin altından, ust = üstten, duz = düz; varsayılan alt), dy (güzergâhı kaydır), renk.",
    "kat_arasi": "Kat arası (yükselti) bağlantısı çizer: bu kattaki panoları başka bir kattaki aynı adlı (yalnız kat kodu farklı) "
                 "panolara bağlar; o kat bu oturumda çizilmemişse panodan bant kenarına oklu bir uç ve yazı çizer. Alanlar: kimden "
                 "(bu kattaki etiket ya da joker), hedef (hedef kat kodu: ZK, 1K... ya da ust/alt), kablo, metin (ok ucundaki yazı; "
                 "boşsa hedef kat), renk.",
    "serbest": "Tarif edilen her şeyi çizebilmek için serbest çizim: bir referansa göre konumlanan tek bir şekil (birden çok şekil "
               "için birden çok işlem). Alanlar: sekil (cizgi, ok, kutu, daire, yazi), hedef (referans: pano/cihaz/sembol etiketi ya "
               "da joker, bölge adı ya da 'bant' = bandın içerik alanının sol üst köşesi), yon (referansın hangi noktası: ust, alt, "
               "sol, sag, orta; varsayılan orta), dx/dy (referans noktasından uzaklık, çizim birimi; +x sağa, +y yukarı), "
               "genislik/yukseklik (kutu boyu; çizgi/ok için bitiş ucunun başlangıca göre x/y farkı; daire için çap; yazı için "
               "yazı yüksekliği), metin (yazı ya da kutu içi yazı), renk.",
}
ISLEMLER.update({
    "sil": "Çizimden bir şeyi siler. Süzgeçle: hedef (öğe sınıfı: kablo, kablo_etiketi, kablo_yazisi, kablo_centigi, it, rai, cihaz, "
           "plan_adi, bolge_etiketi, kat_yazisi, not, ek, hepsi), cihaz (pano/cihaz/sembol etiketi ya da joker), bolge, kimden+kime (tek bir bağlantı: kablosu "
           "ve etiketi için hedef 'hepsi'). Ya da alanla (şablondan gelenler dahil her şey): sekil = 'alan', kimden = referans "
           "(etiket ya da 'bant'), yon (referans noktası), dx/dy (alanın sol alt köşesinin referansa uzaklığı), genislik/yukseklik "
           "(alan boyu); alanın içinde kalan her şey silinir. Bir bölgeyi/panoyu/cihazı numaraları ve bağlantılarıyla birlikte hiç "
           "çizmemek için 'cizme' kullan.",
    "tasi": "Seçilen öğeleri dx/dy kadar taşır (çizim birimi; +x sağa, +y yukarı; miktar söylenmediyse yazı yüksekliğinin ~3 katı); "
            "yukseklik verilirse seçilen yazıların yüksekliğini o değere getirir (yazıyı büyütmek/küçültmek için). Seçim: sil ile "
            "aynı süzgeçler (hedef, cihaz, bolge, kimden, kime); ya da hedef = bir YAZININ KENDİSİ (çizimde göründüğü gibi, ör. "
            "'KABLO AÇIKLAMALARI', 'MH-7-1K', şablondaki bir not; bu katın bandında aranır); ya da sekil = 'alan' (sil'deki gibi "
            "kimden/yon/dx/dy/genislik/yukseklik dikdörtgeni; içindeki her şey taşınır, bu durumda taşıma miktarı için metin = "
            "'dx,dy' yaz). Bir şeyi bir bağlantının / iki şeyin ORTASINA almak için tasi değil 'ortala' kullan.",
    "kalinlik": "Süzgeçle seçilen öğelerin (sil ile aynı süzgeçler: hedef, cihaz, bolge, kimden, kime) çizgi kalınlığını "
                "değiştirir. Alan: genislik (mm cinsinden kalınlık, ör. 0.5 kalın, 0.25 ince, 1.0 çok kalın).",
    "ortala": "ORTALAR (miktar tahmini gerekmez; program kendisi hesaplar). (1) Kablo etiketi: hedef = kablo_etiketi (yazı ve "
              "çentik birlikte), kablo_yazisi (yalnız yazı) ya da kablo_centigi (yalnız çentik); her biri kendi bağlantısının (ör. iki IT "
              "arasındaki kablonun) tam ortasına alınır; kablonun yönüne dik konumu değişmez. Süzgeçler: kimden+kime (tek bağlantı), "
              "cihaz, bolge; hiçbiri yoksa bu kattaki hepsi. Yalnız IT'lerin arasındaki bağlantılar için kimden = 'IT*', kime = 'IT*' "
              "(ör. 'IT'ler arasındaki 2x1 yazısını ve çentiğini ortala'); 'kablo yazılarını ortala' için süzgeçsiz. (2) Bir yazıyı iki şeyin arasına: hedef = yazının kendisi (çizimde göründüğü gibi), kimden ve "
              "kime = iki referans (pano/cihaz etiketi); yazı ikisinin arasının ortasına alınır.",
    # renk/sil/taşı/kalınlık: hedef bir öğe sınıfı değilse bandtaki o yazı da seçilebilir (ekcizim.sec_veya_yazi)
    "metin_degistir": "Bu katın bandındaki (şablondan gelenler dahil) bir yazıyı değiştirir: hedef = eski yazı (tamamı ya da bir "
                      "parçası; ör. 'IT 126', 'KABLO AÇIKLAMALARI'), metin = yeni yazı (boşsa o yazı silinir). Panonun/cihazın "
                      "plandaki adı için 'yazi' da kullanılabilir.",
})
ALANLAR = ("cihaz", "it", "bolge", "sira", "kimden", "kime", "kablo", "hedef", "metin", "renk", "sekil", "yon", "dx", "dy", "genislik",
           "yukseklik")
SAYISAL_ALANLAR = ("dx", "dy", "genislik", "yukseklik")
SINIFLAR = ("kablo", "kablo_etiketi", "kablo_yazisi", "kablo_centigi", "it", "rai", "cihaz", "plan_adi", "bolge_etiketi", "kat_yazisi",
            "not", "ek", "hepsi")
RENKLER = {"kırmızı": 1, "kirmizi": 1, "sarı": 2, "sari": 2, "yeşil": 3, "yesil": 3, "camgöbeği": 4, "camgobegi": 4, "turkuaz": 4,
           "mavi": 5, "pembe": 6, "mor": 6, "magenta": 6, "eflatun": 6, "beyaz": 7, "siyah": 7, "gri": 8, "açık gri": 9, "acik gri": 9,
           "turuncu": 30, "kahverengi": 33, "lacivert": 170, "koyu yeşil": 94, "koyu yesil": 94}
ETIKET_ALANLARI = ("cihaz", "it", "bolge", "kimden", "kime", "hedef")


def renk_coz(metin: str) -> int | None:
    """'kırmızı' / '1' / 'renk 30' -> ACI renk numarası; anlaşılmazsa None."""
    s = str(metin or "").strip().lower()
    if not s:
        return None
    if s in RENKLER:
        return RENKLER[s]
    m = re.search(r"\d+", s)
    if m and 0 < int(m.group()) < 256:
        return int(m.group())
    return next((v for k, v in RENKLER.items() if k in s), None)


def sayi(metin, varsayilan: float = 0.0) -> float:
    """Sonlu sayı döndür; AI/öğrenilen JSON'daki NaN/Infinity DXF'e sızmasın."""
    try:
        sonuc = float(str(metin).replace(",", ".").strip())
        return sonuc if math.isfinite(sonuc) else varsayilan
    except (TypeError, ValueError):
        return varsayilan


def _sonlu_sayi_mi(deger: object) -> bool:
    """Boş varsayılanlar geçerli, verilen her sayı ise sonlu olmalı."""
    metin = str(deger or "").strip()
    if not metin:
        return True
    try:
        return math.isfinite(float(metin.replace(",", ".")))
    except (TypeError, ValueError):
        return False


def _sayisal_hata(d: dict) -> str | None:
    """Çizim koordinatları ve alan-taşımasının serbest sayılarını doğrula.

    ``tasi`` + ``sekil=alan`` eski sözleşmede taşıma vektörünü ``metin``
    alanındaki ``dx,dy`` biçiminden alır. Bu istisna da kontrol edilmezse
    ``nan`` doğrudan ``translate`` çağrısına ulaşabilir.
    """
    for alan in SAYISAL_ALANLAR:
        if not _sonlu_sayi_mi(d.get(alan, "")):
            return f"{alan} değeri sonlu bir sayı değil"
    if d.get("islem") == "tasi" and str(d.get("sekil") or "").strip().lower() == "alan":
        parcalar = [p for p in re.split(r"[;,\s]+", str(d.get("metin") or "").strip()) if p]
        if not parcalar:
            return "alan taşımasının dx,dy değeri verilmedi"
        for parca in parcalar:
            if not _sonlu_sayi_mi(parca):
                return "alan taşımasının dx,dy değeri sonlu bir sayı değil"
    return None


def joker_mi(s: str) -> bool:
    return "*" in str(s) or "?" in str(s)


def eslesir(girdi: str, ad: str, anahtar: str = "", diger: tuple[str, ...] = ()) -> bool:
    """Etiket girdisi bu ada uyuyor mu: tam etiket/anahtar, joker (ör. *-IPS1, MH-7-*-LAP*) ya da ek adlardan biri (çizimdeki ad)."""
    n = norm(girdi)
    if not n:
        return False
    adlar = [norm(x) for x in (ad, anahtar, *diger) if x]
    if joker_mi(n):
        return any(fnmatch.fnmatchcase(a, n) for a in adlar)
    return n in adlar
EKLENEN_TUR = {"RAI": "LAP", "AKP": "AKP", "MK": "MAP"}  # ekle işlemindeki ad -> plandaki düğüm türü


def norm(s: str) -> str:
    """Etiket karşılaştırması için: boşluksuz, küçük harf."""
    return re.sub(r"\s+", "", str(s or "")).lower()


def etiket_adaylari(girdi: str, adaylar: list[Dugum], sonek: bool = True) -> list[Dugum]:
    """Girilen etiketle eşleşen düğümler: tam etiket ya da anahtar ('X#2'; aynı etiket çizimde birden çok geçebilir — kaynak
    çizimdeki etiket hataları), joker (*-IPS1: her bölgenin IPS1'i); yoksa, sonek açıksa, 'IPS4' gibi kısa biçim (adayların yalnız
    birinin sonuyla örtüşüyorsa)."""
    n = norm(girdi)
    if not n:
        return []
    if joker_mi(n):
        return [d for d in adaylar if eslesir(n, d.ad, d.anahtar)]
    tam = [d for d in adaylar if norm(d.ad) == n or norm(d.anahtar) == n]
    if tam or not sonek:
        return tam
    m = [d for d in adaylar if norm(d.ad).endswith("-" + n)]
    return m if len(m) == 1 else []


def etiket_esle(girdi: str, adaylar: list[Dugum], sonek: bool = True, yakin: Dugum | None = None) -> Dugum | None:
    """Girilen etiketi aday düğümlerden biriyle eşler.

    Birden fazla aday varsa tahminle ilk adayı seçmez. Yalnız ``yakin``
    düğümünün bölgesinde *tek* bir aday kalıyorsa onu çözer; aksi durumda
    ``None`` döner. Böylece aynı kısa etiket iki farklı bölgedeyken bir
    revizyonun yanlış çizime uygulanması engellenir.
    """
    a = etiket_adaylari(girdi, adaylar, sonek)
    if not a:
        return None
    if len(a) == 1:
        return a[0]
    if yakin is not None:
        ayni = [d for d in a if d.bolge == yakin.bolge]
        if len(ayni) == 1:
            return ayni[0]
    return None


def yeni_duzeltme(islem: str, **alan) -> dict:
    """Tam alanlı, kimlikli bir düzeltme sözlüğü (boş alanlar '' ya da [])."""
    d = {"id": uuid.uuid4().hex[:8], "islem": islem, "aciklama_tr": ""}
    for a in ALANLAR:
        d[a] = [] if a == "sira" else ""
    d.update(alan)
    return d


def _eksik(d: dict) -> bool:
    return {"bagla": not (d["cihaz"] and d["it"]), "ekle": d["hedef"] not in EKLENEN_TUR or not d["it"],
            "it_sirala": not (d["bolge"] and d["sira"]), "kablo": not ((d["kimden"] or d["kime"]) and d["kablo"]),
            "cizme": not d["hedef"], "yazi": not (d["hedef"] and d["metin"]), "not": not d["metin"],
            "bolge_sirasi": not d["sira"], "satir_basi": not d["bolge"],
            "bolge_kurali": not (d["bolge"] and d["hedef"] and d["metin"]),
            "renk": renk_coz(d["renk"]) is None, "sembol": not d["hedef"], "hat": not (d["kimden"] and d["kime"]),
            "kat_arasi": not (d["kimden"] and d["hedef"]),
            "serbest": d["sekil"] not in ("cizgi", "ok", "kutu", "daire", "yazi") or (d["sekil"] == "yazi" and not d["metin"]),
            "sil": (not (d["genislik"] and d["yukseklik"])) if d["sekil"] == "alan"
            else not (d["hedef"] or d["cihaz"] or d["bolge"] or d["kimden"] or d["kime"]),
            "tasi": (not (d["metin"] and d["genislik"] and d["yukseklik"])) if d["sekil"] == "alan"
            else not (d["dx"] or d["dy"] or d["yukseklik"]), "metin_degistir": not d["hedef"],
            "ortala": bool(d["hedef"]) and d["hedef"].lower() not in ("kablo_etiketi", "kablo_yazisi", "kablo_centigi")
            and not (d["kimden"] and d["kime"]),
            "kalinlik": sayi(d["genislik"]) <= 0}[d["islem"]]


def _genel_joker_mi(deger: str) -> bool:
    """Kat/proje adı içermeyen, anlamı diğer katlara taşınabilir jokerler.

    ``MH-7-1K-IPS*`` gibi jokerler birden çok nesneyi seçer ama yine de
    belirli bir kat/bölgeye bağlıdır; otomatik olarak bütün katlar için
    öğrenme seçeneğine dönüştürülmemelidir.
    """
    n = norm(deger)
    return bool(n == "*" or re.fullmatch(r"\*-(?:ips|lap|map|akp)(?:\d+|\*|\?)", n)
                or re.fullmatch(r"(?:it|rai|ocp|mk)\*", n))


def genel_mi(d: dict) -> bool:
    """Düzeltme bu katın belirli etiketlerine bağlı değil mi (joker, sınıf, 'bant', üst/alt kat)? Öyleyse öğrenilip diğer katlara
    da uygulanabilir (ör. 'her bölgenin IPS1'ine HMI sembolü', 'kabloları kırmızı yap')."""
    if d["islem"] in ("bagla", "it_sirala", "bolge_sirasi"):
        return False
    for a in ETIKET_ALANLARI:
        v = str(d.get(a, "")).strip()
        if not v or _genel_joker_mi(v):
            continue
        if a == "hedef" and (d["islem"] in ("renk", "sil", "tasi", "kalinlik", "ortala") and v.lower() in SINIFLAR or v.lower() == "bant"
                             or d["islem"] in ("ekle", "bolge_kurali") or d["islem"] == "metin_degistir" and not re.search(r"\d", v)
                             or d["islem"] == "kat_arasi" and v.lower() in ("ust", "alt", "üst")):
            continue
        return False
    return True


def anlamsal_anahtar(d: dict) -> str:
    """Aynı genel düzeltmeyi, rastgele kimlik/açıklama farkından bağımsız tanı.

    Hedef, kapsam, işlem sırası ve çizilecek yazı aynen korunur; yalnız
    eşleştirme alanlarındaki harf/boşluk farkı ve eşit sayısal biçimler
    normalize edilir. Gelecekte eklenen alanları da anahtara dahil etmek,
    henüz bilinmeyen farklı işlemlerin yanlışlıkla birleşmesini önler.
    Bu anahtar eşit işlemlerin tek kat içinde tekrar uygulanmasının bilinçli
    olup olmadığına karar vermez; çağıran buna yalnız öğrenme kapsamında karar
    vermelidir.
    """
    anlam = {}
    for alan in ("islem", *ALANLAR):
        ham = d.get(alan, [] if alan == "sira" else "")
        if alan == "sira":
            anlam[alan] = [norm(v) for v in ham] if isinstance(ham, (list, tuple)) else ham
        elif alan in ETIKET_ALANLARI or alan in ("islem", "sekil", "yon", "renk"):
            anlam[alan] = norm(ham)
        elif alan in SAYISAL_ALANLAR:
            metin = str(ham if ham is not None else "").strip().replace(",", ".")
            try:
                sayisal = Decimal(metin)
                anlam[alan] = str(sayisal.normalize()) if metin and sayisal.is_finite() else metin
            except InvalidOperation:
                anlam[alan] = metin
        else:
            # Yazı ve kablo tanımında büyük/küçük harf veya iç boşluk çizim
            # içeriğini değiştirebilir. Bu nedenle onları olduğu gibi tut.
            anlam[alan] = str(ham or "").strip()
    haric = {"id", "aciklama_tr", "_adim", *anlam}
    for alan, deger in d.items():
        if alan not in haric:
            anlam[alan] = deger
    return json.dumps(anlam, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _bolge_kurali_denetle(d: dict) -> str:
    """'bolge_kurali' düzeltmesinin alanı/değeri geçerli mi? Geçerliyse '' ve değer normalleşir; değilse nedeni döner."""
    alan = d["hedef"]
    if alan not in BOLGE_ALANLARI:
        return (f"'{alan}' alanı bölgeye özel olamaz (tüm katı etkiler); bölgeye özel olabilenler: " + ", ".join(BOLGE_ALANLARI)
                if alan in T.ALANLAR else f"bilinmeyen tarif alanı: {alan}")
    _, red = T.degistir(T.varsayilan(), [{"alan": alan, "deger": d["metin"]}])
    if red:
        return "; ".join(red)
    d["metin"] = T.normalle(alan, d["metin"])
    return ""


def temizle(ham: list[dict]) -> tuple[list[dict], list[str]]:
    """Yapay zekâdan gelen düzeltmeleri doğrular: bilinmeyen işlemi atar, alanları tamamlar, kimlik verir.
    Döner: (düzeltmeler, reddedilenler)."""
    sonuc, red = [], []
    for h in ham or []:
        islem = str(h.get("islem", "")).strip()
        if islem not in ISLEMLER:
            red.append(f"Bilinmeyen düzeltme işlemi atlandı: {islem or '(boş)'}")
            continue
        d = yeni_duzeltme(islem, aciklama_tr=str(h.get("aciklama_tr", "")).strip())
        for a in ALANLAR:
            v = h.get(a, [] if a == "sira" else "")
            d[a] = [str(x).strip() for x in v if str(x).strip()] if a == "sira" else str(v or "").strip()
        if islem == "ekle":
            d["hedef"] = d["hedef"].upper()
        if islem in ("sembol", "serbest"):
            d["sekil"] = d["sekil"].lower() or ("kutu" if islem == "sembol" else "")
        if islem in ("sil", "tasi"):
            d["sekil"] = d["sekil"].lower()
        if islem in ("renk", "sil", "tasi", "kalinlik", "ortala") and d["hedef"].lower() in SINIFLAR:
            d["hedef"] = d["hedef"].lower()
        sayisal_hata = _sayisal_hata(d)
        if sayisal_hata:
            red.append(f"Geçersiz sayısal değerli düzeltme atlandı ({islem}): {sayisal_hata}.")
            continue
        if _eksik(d):
            red.append(f"Eksik alanlı düzeltme atlandı ({islem}): {d['aciklama_tr'] or h}")
            continue
        if islem == "bolge_kurali":
            neden = _bolge_kurali_denetle(d)
            if neden:
                red.append(f"Bölge kuralı atlandı ({d['bolge']}): {neden}")
                continue
        sonuc.append(d)
    return sonuc, red


# ---- çizimden önce hedef doğrulama --------------------------------------------
def _plan_dugumleri(plan: KatPlani) -> list[Dugum]:
    return [d for b in plan.bolgeler for d in b.dugumler.values()]


def _dugum_hatasi(plan: KatPlani, etiket: str, *, turler: tuple[str, ...] = (),
                  alan: str = "hedef", katlar_arasi: bool = False) -> str | None:
    """Bir AI düzeltmesindeki kaynak etiketinin tek ve doğru çözüldüğünü denetler.

    Çizim motoru geçmişte aynı adlı birden çok öğede ilkini seçebiliyordu. Bu
    yardımcı yalnızca hedef kesin olduğunda çizime izin verir; jokerler ise en
    az bir kaynak öğeye uyuyorsa açıkça çoklu kapsam olarak kalır.
    """
    etiket = str(etiket or "").strip()
    if not etiket:
        return None
    if katlar_arasi and ":" in etiket:
        # Başka kata başvuru, o katın kendi ön denetiminde çözülür.
        return None
    adaylar = etiket_adaylari(etiket, _plan_dugumleri(plan))
    if not adaylar:
        return f"{alan} '{etiket}' plandaki tekil bir etikete karşılık gelmiyor"
    if joker_mi(etiket):
        uygun = [d for d in adaylar if not turler or d.tur in turler]
        if not uygun:
            return f"{alan} '{etiket}' beklenen türde bir öğeye uymuyor"
        return None
    if len(adaylar) != 1:
        return f"{alan} '{etiket}' birden çok öğeye karşılık geliyor; tam etiketi yazın"
    if turler and adaylar[0].tur not in turler:
        return f"{alan} '{etiket}' {', '.join(turler)} türünde değil"
    return None


def _bolge_hatasi(plan: KatPlani, ad: str, alan: str = "bölge") -> str | None:
    ad = str(ad or "").strip()
    if not ad:
        return None
    if joker_mi(ad):
        if any(eslesir(ad, b.ad) for b in plan.bolgeler):
            return None
        return f"{alan} '{ad}' plandaki hiçbir bölgeye uymuyor"
    n = norm(ad)
    tam = [b for b in plan.bolgeler if norm(b.ad) == n]
    if len(tam) == 1:
        return None
    kisa = [b for b in plan.bolgeler if norm(b.ad).endswith("-" + n)] if not tam else tam
    if len(kisa) == 1:
        return None
    if len(kisa) > 1:
        return f"{alan} '{ad}' birden çok bölgeye karşılık geliyor; tam bölge etiketini yazın"
    return f"{alan} '{ad}' planda bulunamadı"


def _dugum_veya_bolge_hatasi(plan: KatPlani, hedef: str, alan: str = "hedef") -> str | None:
    """Bir cizme/yazi/sembol hedefi ya düğüm ya da bölge olabilir."""
    hedef = str(hedef or "").strip()
    if not hedef or hedef.lower() == "bant":
        return None
    dugum = _dugum_hatasi(plan, hedef, alan=alan)
    if dugum is None:
        return None
    bolge = _bolge_hatasi(plan, hedef, alan)
    return None if bolge is None else dugum


def _gorsel_suzgec_hatasi(plan: KatPlani, etiket: str, alan: str) -> str | None:
    """Çizimdeki genel sınıf jokerlerini canlı çizim kayıtları çözer.

    ``IT*`` gibi adlar kaynak planda IPS olarak bulunmaz; bunlar çizim
    üretilirken oluşur. Sadece sınırsız genel jokerlere izin verilir;
    tekil IT 126 gibi hedefler için tahmini eşleştirme yapılmaz.
    Gerçek eşleşme çizim aşamasında denetlenip bulunamazsa rapora yazılır.
    """
    if re.fullmatch(r"(?:it|rai|ocp|mk)\*", norm(etiket)):
        return None
    return _dugum_hatasi(plan, etiket, alan=alan, katlar_arasi=True)


def on_kontrol(plan: KatPlani, duzeltmeler: list[dict]) -> tuple[list[dict], list[str]]:
    """AI planını çizimden önce kaynak planla karşılaştırır.

    Dönen ``gecerli`` liste motorun normal sözleşmesini korur. Hatalı hedefler
    tahmin edilip başka bir öğeye uygulanmaz; kullanıcıya gösterilecek Türkçe
    açıklama ikinci listede kalır. Bu bir çizim doğrulaması değil, *niyetin
    hedefe sadakati* için bir kapıdır; sonrasında ``denetim.py`` çıktı DRC'si
    çalışır.
    """
    gecerli: list[dict] = []
    red: list[str] = []
    for d in duzeltmeler:
        if not isinstance(d, dict):
            red.append("Düzeltme uygulanmadı: kayıt okunamıyor.")
            continue
        islem = d.get("islem", "")
        hata: str | None = None
        sayisal_hata = _sayisal_hata(d)
        if sayisal_hata:
            hata = sayisal_hata
        elif islem == "bagla":
            hata = _dugum_hatasi(plan, d.get("cihaz", ""), turler=("LAP", "MAP", "AKP"), alan="cihaz")
            hata = hata or _dugum_hatasi(plan, d.get("it", ""), turler=("IPS",), alan="IT panosu")
        elif islem == "ekle":
            hata = _dugum_hatasi(plan, d.get("it", ""), turler=("IPS",), alan="IT panosu")
        elif islem == "it_sirala":
            hata = _bolge_hatasi(plan, d.get("bolge", ""))
            if hata is None:
                for etiket in d.get("sira", []):
                    hata = _dugum_hatasi(plan, etiket, turler=("IPS",), alan="IT sırası")
                    if hata:
                        break
        elif islem in ("bolge_sirasi",):
            for ad in d.get("sira", []):
                hata = _bolge_hatasi(plan, ad, "bölge sırası")
                if hata:
                    break
        elif islem in ("satir_basi", "bolge_kurali"):
            hata = _bolge_hatasi(plan, d.get("bolge", ""))
        elif islem in ("cizme", "yazi"):
            hata = _dugum_veya_bolge_hatasi(plan, d.get("hedef", ""))
        elif islem == "kablo":
            hata = _dugum_hatasi(plan, d.get("kimden", ""), alan="bağlantının ilk ucu")
            hata = hata or _dugum_hatasi(plan, d.get("kime", ""), alan="bağlantının ikinci ucu")
        elif islem == "kat_arasi":
            hata = _dugum_hatasi(plan, d.get("kimden", ""), alan="bağlantının ilk ucu", katlar_arasi=True)
            if str(d.get("hedef", "")).strip().lower() not in ("ust", "üst", "alt"):
                # Kat kodu doğrudan yazılabilir; yalnız boş hedefi engelle.
                hata = hata or ("katlar arası bağlantı için hedef kat belirtilmedi" if not str(d.get("hedef", "")).strip() else None)
        else:
            # Görsel işlemlerde sınıf/yazı hedefi meşru olabilir; yalnız açık
            # cihaz/bölge/bağlantı süzgeçleri varsa onların doğruluğunu zorla.
            hata = _gorsel_suzgec_hatasi(plan, d.get("cihaz", ""), alan="cihaz")
            hata = hata or _bolge_hatasi(plan, d.get("bolge", ""))
            hata = hata or _gorsel_suzgec_hatasi(plan, d.get("kimden", ""), alan="bağlantının ilk ucu")
            hata = hata or _gorsel_suzgec_hatasi(plan, d.get("kime", ""), alan="bağlantının ikinci ucu")
        if hata:
            aciklama = tanim(d)
            red.append(f"{aciklama} uygulanmadı: {hata}. Çizimde görünen tam etiketi yazın.")
        else:
            gecerli.append(d)
    return gecerli, red


def _kisa(etiket: str) -> str:
    return re.sub(r"^.*?-(?=(?:IPS|LAP|AKP|MAP)\d)", "", etiket)


def tanim(d: dict) -> str:
    """Düzeltmenin kısa Türkçe tanımı (kullanıcıya gösterilir)."""
    i = d["islem"]
    if i == "bagla":
        return f"{d['cihaz']} → {_kisa(d['it'])} panosuna bağla"
    if i == "ekle":
        return f"{_kisa(d['it'])} panosuna {d['hedef']} ekle" + (f" ({d['metin']})" if d["metin"] else "")
    if i == "it_sirala":
        return f"{d['bolge']}: IT sırası " + ", ".join(_kisa(x) for x in d["sira"][:14]) + (" …" if len(d["sira"]) > 14 else "")
    if i == "kablo":
        return f"{' – '.join(x for x in (d['kimden'], d['kime']) if x)} bağlantısının kablosu: {d['kablo']}"
    if i == "cizme":
        return f"{d['hedef']} çizilmesin"
    if i == "yazi":
        return f"{d['hedef']} adı: {d['metin']}"
    if i == "not":
        return f"Not: {d['metin']}"
    if i == "bolge_sirasi":
        return "Bölge sırası: " + ", ".join(d["sira"])
    if i == "bolge_kurali":
        return f"{d['bolge']} bölgesinde {T.baslik(d['hedef'], d['metin'])}" if d["hedef"] in T.ALANLAR else f"{d['bolge']}: {d['hedef']} = {d['metin']}"
    if i == "renk":
        suz = ", ".join(x for x in (d["cihaz"], d["bolge"], " – ".join(y for y in (d["kimden"], d["kime"]) if y)) if x)
        return f"{d['hedef'] or 'hepsi'} rengi: {d['renk']}" + (f" ({suz})" if suz else "")
    if i == "sembol":
        yer = {"ust": "üstüne", "alt": "altına", "sol": "soluna"}.get(d["yon"].lower().replace("ü", "u"), "sağına")
        return (f"{d['hedef']} {yer} {d['sekil'] or 'kutu'} sembol" + (f" '{d['metin']}'" if d["metin"] else "")
                + (f", {d['kablo']} ile bağlı" if d["kablo"] else ""))
    if i == "hat":
        return f"{d['kimden']} – {d['kime']} arasına hat" + (f" ({d['kablo']})" if d["kablo"] else "")
    if i == "kat_arasi":
        return f"{d['kimden']} → {d['hedef']} katı arası bağlantı" + (f" ({d['kablo']})" if d["kablo"] else "")
    if i in ("sil", "tasi"):
        if d["sekil"] == "alan":
            ne = f"{d['kimden'] or 'bant'} çevresinde {d['genislik']}x{d['yukseklik']} alandakiler"
        else:
            suz = ", ".join(x for x in (d["cihaz"], d["bolge"], " – ".join(y for y in (d["kimden"], d["kime"]) if y)) if x)
            ne = (d["hedef"] or "hepsi") + (f" ({suz})" if suz else "")
        if i == "sil":
            return f"Sil: {ne}"
        return f"Taşı: {ne}" + (f" dx={d['dx']}" if d["dx"] else "") + (f" dy={d['dy']}" if d["dy"] else "") + \
            (f", yazı boyu {d['yukseklik']}" if d["yukseklik"] else "")
    if i == "kalinlik":
        suz = ", ".join(x for x in (d["cihaz"], d["bolge"], " – ".join(y for y in (d["kimden"], d["kime"]) if y)) if x)
        return f"{d['hedef'] or 'hepsi'} çizgi kalınlığı: {d['genislik']} mm" + (f" ({suz})" if suz else "")
    if i == "metin_degistir":
        return f"'{d['hedef']}' yazısı → " + (f"'{d['metin']}'" if d["metin"] else "(silinsin)")
    if i == "ortala":
        ne = {"kablo_etiketi": "kablo yazısı ve çentiği", "kablo_yazisi": "kablo yazısı", "kablo_centigi": "kablo çentiği"}.get(
            (d["hedef"] or "kablo_etiketi").lower())
        if ne is None:
            return f"Ortala: '{d['hedef']}' → {d['kimden']} ile {d['kime']} arası"
        suz = ", ".join(x for x in (d["cihaz"], d["bolge"], " – ".join(y for y in (d["kimden"], d["kime"]) if y)) if x)
        return f"Ortala: {ne} bağlantının ortasına" + (f" ({suz})" if suz else "")
    if i == "serbest":
        return (f"{d['sekil']} çiz ({d['hedef'] or 'bant'}" + (f" {d['yon']}" if d["yon"] else "") + ")"
                + (f": {d['metin']}" if d["metin"] else ""))
    return f"{d['bolge']} yeni satırdan başlasın"


def aciklama_metni() -> str:
    """Yapay zekâya verilen işlem sözlüğü."""
    return "\n".join(f"- {ad}: {ac}" for ad, ac in ISLEMLER.items())


class Duzeltmeler:
    """Motorun kullandığı düzeltme kümesi: planın etiketlerine göre çözümleme ve her düzeltmenin uygulanma durumu."""

    def __init__(self, liste: list[dict] | None, plan: KatPlani | None = None):
        self.liste = [d for d in (liste or []) if d.get("islem") in ISLEMLER]
        for d in self.liste:
            d.setdefault("id", uuid.uuid4().hex[:8])
            for a in ALANLAR:  # eski kayıtlar: sonradan eklenen alanlar boş
                d.setdefault(a, [] if a == "sira" else "")
        self.bolgeler: list[Bolge] = list(plan.bolgeler) if plan else []
        self._dugumler = [d for b in self.bolgeler for d in b.dugumler.values()]
        self._say: dict[str, int] = {}
        self._red: dict[str, str] = {}
        self._uclar: dict[str, tuple[list[Dugum], bool]] = {}
        self._bt: dict[str, dict[str, str]] = {}  # bölge adı -> bölgeye özel kurallar uygulanmış tarif
        self.ek_hatlar: list[tuple[dict, str, str, str]] = []  # 'bagla' ile pano-pano ya da başka bölgeye: (düzeltme, kimden, kime, kablo)
        self.uzak: dict[str, dict] = {}  # başka bölgedeki IT'ye bağlanan cihaz anahtarı -> düzeltme (kablosu ek hat olarak çizilir)

    def al(self, islem: str) -> list[dict]:
        return [d for d in self.liste if d["islem"] == islem]

    # çözümleme
    def dugum(self, girdi: str, yakin: Dugum | None = None) -> Dugum | None:
        """Planın bir düğümü: tam etiket ya da planda benzersiz kısa biçim (ör. IPS4 tek bölgede varsa). Aynı etiket birden çok
        düğümde geçiyorsa (kaynak çizimdeki etiket hatası) `yakin` düğümün bölgesindeki tercih edilir."""
        return etiket_esle(girdi, self._dugumler, yakin=yakin)

    def dugumler(self, girdi: str) -> list[Dugum]:
        """Etikete (ya da jokere) uyan tüm düğümler."""
        return etiket_adaylari(girdi, self._dugumler)

    def bolge_uyar(self, girdi: str, b: Bolge) -> bool:
        """Bölge girdisi (ad, kısa ad ya da joker: '*' tüm bölgeler) bu bölgeye uyuyor mu?"""
        if joker_mi(girdi):
            return eslesir(girdi, b.ad)
        return self.bolge(girdi) is b

    def bolge(self, girdi: str) -> Bolge | None:
        n = norm(girdi)
        if not n:
            return None
        tam = [b for b in self.bolgeler if norm(b.ad) == n]
        if len(tam) == 1:
            return tam[0]
        if tam:
            return None
        m = [b for b in self.bolgeler if norm(b.ad).endswith("-" + n)]
        return m[0] if len(m) == 1 else None

    # durum
    def uygula(self, d: dict, n: int = 1) -> None:
        self._say[d["id"]] = self._say.get(d["id"], 0) + n

    def red(self, d: dict, neden: str) -> None:
        self._red[d["id"]] = neden

    def uygulandi(self, d: dict) -> bool:
        return self._say.get(d["id"], 0) > 0

    def red_var(self, d: dict) -> bool:
        return d["id"] in self._red

    def bolge_tarifi(self, b: Bolge, tarif: dict[str, str]) -> dict[str, str]:
        """Bölgeye özel kurallar uygulanmış tarif (listede sonraki, öncekini ezer); kural yoksa aynı tarif döner."""
        if b.ad in self._bt:
            return self._bt[b.ad]
        olanlar = [d for d in self.al("bolge_kurali") if self.bolge_uyar(d["bolge"], b)]
        t = tarif
        if olanlar:
            t = dict(tarif)
            for d in olanlar:
                t, _ = T.degistir(t, [{"alan": d["hedef"], "deger": d["metin"]}])
                self.uygula(d)
        self._bt[b.ad] = t
        return t

    # kablo düzeltmesi
    def _kablo_uclari(self, d: dict) -> tuple[list[Dugum], bool]:
        if d["id"] not in self._uclar:
            uclar, tamam = [], True
            for x in (d["kimden"], d["kime"]):
                if not x.strip():
                    continue
                n = self.dugum(x)
                if n is None:
                    tamam = False
                    self.red(d, f"'{x}' etiketi planda bulunamadı")
                else:
                    uclar.append(n)
            if len(uclar) == 2:  # aynı etiket birden çok düğümdeyse iki uç aynı bölgede aranır
                uclar = [self.dugum(d["kimden"], yakin=uclar[1]), self.dugum(d["kime"], yakin=uclar[0])]
            self._uclar[d["id"]] = (uclar, tamam)
        return self._uclar[d["id"]]

    def kablo_duzeltmesi(self, n1: Dugum, n2: Dugum) -> dict | None:
        """İki düğüm arasındaki bağlantıya uyan kablo düzeltmesi (listede sonraki, öncekini ezer); yoksa None."""
        bag = {n1.anahtar, n2.anahtar}
        for d in reversed(self.al("kablo")):
            uclar_g = [x for x in (d["kimden"], d["kime"]) if x.strip()]
            if any(joker_mi(x) for x in uclar_g):  # joker: her uç iki düğümden birine uymalı (ör. *-IPS1 – *-LAP*)
                if len(uclar_g) == 1:
                    ok = any(eslesir(uclar_g[0], n.ad, n.anahtar) for n in (n1, n2))
                else:
                    ok = any(eslesir(uclar_g[0], a.ad, a.anahtar) and eslesir(uclar_g[1], c.ad, c.anahtar) for a, c in ((n1, n2), (n2, n1)))
                if ok:
                    return d
                continue
            uclar, tamam = self._kablo_uclari(d)
            if tamam and uclar and all(u.anahtar in bag for u in uclar):
                return d
        return None

    def sonuc(self) -> list[dict]:
        """Her düzeltme için {id, islem, aciklama, uygulandi, neden}."""
        cikti = []
        for d in self.liste:
            n = self._say.get(d["id"], 0)
            neden = f"{n} yerde uygulandı" if n > 1 else ("" if n else self._red.get(d["id"], "hedef bu çizimde bulunamadı"))
            cikti.append({"id": d["id"], "islem": d["islem"], "aciklama": tanim(d), "uygulandi": n > 0, "neden": neden})
        return cikti
