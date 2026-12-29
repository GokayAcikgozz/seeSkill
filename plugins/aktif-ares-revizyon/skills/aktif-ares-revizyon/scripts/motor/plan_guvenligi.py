"""Yapay zekâdan gelen ARES revize planları için deterministik ön kontrol.

Dil modeli, bir yazı kimliğini yanlış seçtiğinde ya da seçtiği yazının eski halini
yanlış hatırladığında çizimde yine de bir işlem yapılması, sohbetle düzeltme
akışındaki en pahalı hatadır. Bu modül modeli yeniden yorumlamaz; yalnızca modelin
verilen güncel yazı listesiyle çelişen işlemlerini çizime ulaşmadan eler.

Bağlam, :meth:`envanter.Envanter.pafta_metni` çıktısını içerir. Bu biçim bilinçli
olarak burada da okunur: ``T0123 [x=…] \"yazı\"``. Böylece denetim hem sağlayıcıdan
(Claude / ChatGPT) bağımsız hem de çizim motorundan önce çalışır.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from typing import Iterable


_SAYFA = re.compile(r"^Sayfa\s+(\d+)\b", re.IGNORECASE)
_KIMLIK = re.compile(r'^\s*(T\d+)\s+\[x=[^\]]*\]\s+"(.*)"\s*$')
_SERBEST_ISLEMLER = frozenset({"yazi_ekle", "blok_ekle", "cizim", "alan_sil", "tasi", "kopyala", "renk"})
_KONUM_ALANLARI = ("x", "y", "x2", "y2", "dx", "dy", "genislik", "yukseklik")
_SAYISAL_ALANLAR = ("sayfa", *_KONUM_ALANLARI)


@dataclass(frozen=True)
class YazıKanıtı:
    """AI'ya görünen güncel bir yazı ve ait olduğu sayfa."""

    metin: str
    sayfa: int | None


def _normal(metin: object) -> str:
    """Yazı karşılaştırması için biçim farklarını eleyen dar normalleştirme."""
    s = unicodedata.normalize("NFKC", str(metin or "")).casefold()
    return re.sub(r"\s+", "", s)


def baglam_yazilari(baglam: str) -> dict[str, YazıKanıtı]:
    """Revize bağlamındaki ``Txxxx`` kayıtlarını ``kimlik -> kanıt`` olarak okur.

    Bağlam kısaltılmışsa yalnız gerçekten modele verilen kayıtlar döner. Bu önemli:
    modele gösterilmeyen bir kimlik için çizim yapılması yerine kullanıcıya net bir
    soru dönmelidir.
    """
    sonuc: dict[str, YazıKanıtı] = {}
    sayfa: int | None = None
    for satir in str(baglam or "").splitlines():
        m = _SAYFA.match(satir.strip())
        if m:
            sayfa = int(m.group(1))
            continue
        m = _KIMLIK.match(satir)
        if m:
            sonuc[m.group(1).upper()] = YazıKanıtı(m.group(2), sayfa)
    return sonuc


def baglam_sayfalari(baglam: str) -> set[int]:
    """Modele gerçekten gösterilen sayfa numaralarını döndürür.

    Hedefsiz serbest çizim işlemlerinde motorun geçersiz bir sayfayı notun
    varsayılan sayfasına düşürmesini önlemek için kullanılır. Bağlamda hiç
    sayfa yoksa kesin olmayan bilgiyle işlem reddedilmez.
    """
    return {int(m.group(1)) for satir in str(baglam or "").splitlines()
            if (m := _SAYFA.match(satir.strip()))}


def _sayi(deger: object) -> float:
    try:
        return float(deger or 0)
    except (TypeError, ValueError):
        return 0.0


def _sonlu_sayi_mi(deger: object) -> bool:
    """Boş şema alanını kabul et, ama NaN/∞ ve sayı olmayan değeri reddet.

    Python'un ``float`` ve ``json.loads`` işlevleri ``NaN`` / ``Infinity``
    değerlerini kabul eder. Bunlar DXF koordinatlarına taşınırsa çizimi
    bozabilir; boş alan ise mevcut şemada bilinçli olarak varsayılan sıfırdır.
    """
    if deger is None or (isinstance(deger, str) and not deger.strip()):
        return True
    if isinstance(deger, bool):
        return False
    try:
        return math.isfinite(float(deger))
    except (TypeError, ValueError):
        return False


def _sayilari_dogrula(islem: dict) -> str | None:
    """Çizim motoruna ulaşacak koordinatların sonlu olmasını zorunlu kıl."""
    for alan in _SAYISAL_ALANLAR:
        if alan in islem and not _sonlu_sayi_mi(islem[alan]):
            return f"{alan} değeri sonlu bir sayı değil"
    return None


def _alan_var(islem: dict) -> bool:
    """Hedefsiz alan seçimi gerçek bir dikdörtgen mi?"""
    return abs(_sayi(islem.get("x2")) - _sayi(islem.get("x"))) > 1e-9 and abs(_sayi(islem.get("y2")) - _sayi(islem.get("y"))) > 1e-9


def _acik_konum_var(islem: dict) -> bool:
    """AI şemasının boş bıraktığı sayısal alanları gerçek konumdan ayırır.

    Şema tüm koordinatları zorunlu tuttuğu için model konumu bilmediğinde
    sıfır yazar. Hedefsiz yeni öğeyi bu değerle `(0, 0)`'a koymak kullanıcı
    tarifinin sessizce yanlış uygulanmasıdır. Üst-sol köşe gerçekten istenirse
    hedef/çapa verilerek açıkça tarif edilebilir; bu dar kapı varsayılanı
    güvenli kılar.
    """
    return any(abs(_sayi(islem.get(alan))) > 1e-9 for alan in _KONUM_ALANLARI)


def _metin_ekle(hedef: str, ad: str, kanit: YazıKanıtı, islem: dict) -> str | None:
    """Kimliğin metin kanıtını doğrular; boş kanıtı güvenle güncel değerle tamamlar."""
    alan = f"{ad}_metin"
    verilen = str(islem.get(alan) or "").strip()
    if verilen and _normal(verilen) != _normal(kanit.metin):
        return (f"{ad} {hedef} için verilen metin ('{verilen}') güncel çizimdeki yazıyla "
                f"('{kanit.metin}') uyuşmuyor")
    # Model eski sürüm şemasıyla dönerse doğru, görünen metni biz ekleriz. Yeni şemada
    # bu alan modelin kendi kontrol kanıtıdır ve kullanıcıya da raporlanabilir.
    islem[alan] = kanit.metin
    return None


def _hedef_dogrula(islem: dict, ad: str, yazilar: dict[str, YazıKanıtı]) -> tuple[YazıKanıtı | None, str | None]:
    ham = str(islem.get(ad) or "").strip()
    if not ham:
        return None, None
    hedef = ham.upper()
    kanit = yazilar.get(hedef)
    if kanit is None:
        return None, f"{ad} '{ham}' bu revizede gösterilen güncel yazı listesinde yok"
    sorun = _metin_ekle(hedef, ad, kanit, islem)
    if sorun:
        return None, sorun
    islem[ad] = hedef
    return kanit, None


def _sayfayi_dogrula(islem: dict, kanitlar: Iterable[YazıKanıtı]) -> str | None:
    """Kimliğin ait olduğu sayfayı yanlış sayfada uygulamayı önler.

    Sayfa boş/0 ise hedefin sayfası otomatik yazılır. Bu, UI tarafında seçili paftayı
    varsayılan sayfa yapan eski davranışın, başka bir paftadaki hedefi ezmesini önler.
    """
    sayfalar = {k.sayfa for k in kanitlar if k is not None and k.sayfa is not None}
    if len(sayfalar) > 1:
        return "aynı işlemdeki hedefler farklı sayfalarda"
    if not sayfalar:
        return None
    hedef_sayfa = next(iter(sayfalar))
    verilen = int(_sayi(islem.get("sayfa")))
    if verilen and verilen != hedef_sayfa:
        return f"işlem sayfası {verilen}, hedefin bulunduğu sayfa ise {hedef_sayfa}"
    islem["sayfa"] = hedef_sayfa
    return None


def _zorunlu_kontrol(islem: dict) -> str | None:
    """Çizim motorunun varsayımla geniş işlem yapmasını engelleyen en dar kontroller."""
    tur = str(islem.get("islem") or "").strip()
    hedef = str(islem.get("hedef") or "").strip()
    if tur == "yazi_degistir":
        if not hedef:
            return "yazı değişikliği için hedef kimlik verilmedi"
        if not str(islem.get("yeni") or "").strip():
            return "yazı değişikliği için yeni metin verilmedi"
    elif tur == "yazi_sil" and not hedef:
        return "yazı silme için hedef kimlik verilmedi"
    elif tur == "satir_ekle" and not list(islem.get("hucreler") or []):
        return "satır ekleme için kopyalanacak hücreler verilmedi"
    elif tur in {"tasi", "kopyala"}:
        if not hedef and not _alan_var(islem):
            return "taşınacak/kopyalanacak hedef ya da seçim alanı verilmedi"
        if not _sayi(islem.get("dx")) and not _sayi(islem.get("dy")):
            return "taşıma miktarı verilmedi"
    elif tur in {"renk", "alan_sil"} and not hedef and not _alan_var(islem):
        return "işlem için hedef kimlik ya da seçim alanı verilmedi"
    elif tur == "renk" and not str(islem.get("renk") or "").strip():
        return "renk değişikliği için renk belirtilmedi"
    elif tur == "yazi_ekle" and not str(islem.get("metin") or islem.get("yeni") or "").strip():
        return "eklenecek yazı belirtilmedi"
    elif tur == "blok_ekle" and not str(islem.get("metin") or "").strip():
        return "eklenecek blok adı belirtilmedi"
    elif tur == "proje_geneli" and not [x for x in islem.get("arama") or [] if str(x).strip()]:
        return "proje genelindeki değişiklik için aranacak ifade verilmedi"
    if tur in {"yazi_ekle", "blok_ekle", "cizim"} and not hedef and not _acik_konum_var(islem):
        return "yeni öğe için hedef yazı ya da açık konum/ölçü verilmedi"
    return None


def _hedefsiz_serbest_sayfayi_dogrula(islem: dict, sayfalar: set[int]) -> str | None:
    """Hedefsiz serbest işlemin açık sayfasının bağlamda var olduğunu denetler."""
    tur = str(islem.get("islem") or "").strip()
    if tur not in _SERBEST_ISLEMLER or str(islem.get("hedef") or "").strip():
        return None
    sayfa = int(_sayi(islem.get("sayfa")))
    if sayfa and sayfalar and sayfa not in sayfalar:
        return f"işlem sayfası {sayfa}, verilen çizim bağlamındaki sayfalardan biri değil"
    return None


def revize_islemlerini_dogrula(islemler: Iterable[dict], baglam: str) -> tuple[list[dict], list[str]]:
    """Güncel bağlamla çelişen revize işlemlerini ayırır.

    Dönen ikinci liste kullanıcıya gösterilebilecek Türkçe sorulardır. Amaç planı
    tahmin ederek onarmak değildir: hedef açık değilse yanlış çizmektense kullanıcıdan
    tek, somut açıklama istenir.
    """
    yazilar = baglam_yazilari(baglam)
    sayfalar = baglam_sayfalari(baglam)
    gecerli: list[dict] = []
    sorular: list[str] = []
    for sira, ham in enumerate(islemler or [], 1):
        if not isinstance(ham, dict):
            sorular.append(f"{sira}. işlem okunamadı; hangi yazı veya alanın değişeceğini tekrar belirtin.")
            continue
        islem = dict(ham)
        tur = str(islem.get("islem") or "").strip()
        sorun = _sayilari_dogrula(islem)
        if sorun is None:
            sorun = _zorunlu_kontrol(islem)
        kanitlar: list[YazıKanıtı] = []
        if sorun is None:
            for alan in ("hedef", "hedef2"):
                kanit, hata = _hedef_dogrula(islem, alan, yazilar)
                if hata:
                    sorun = hata
                    break
                if kanit is not None:
                    kanitlar.append(kanit)
        if sorun is None and tur == "satir_ekle":
            for hucre in islem.get("hucreler") or []:
                if not isinstance(hucre, dict):
                    sorun = "satır eklenecek hücre bilgisi okunamadı"
                    break
                kimlik = str(hucre.get("id") or "").strip().upper()
                kanit = yazilar.get(kimlik)
                if kanit is None:
                    sorun = f"satır kopyası için {kimlik or 'boş kimlik'} güncel yazı listesinde yok"
                    break
                kanitlar.append(kanit)
        if sorun is None:
            sorun = _sayfayi_dogrula(islem, kanitlar)
        if sorun is None:
            sorun = _hedefsiz_serbest_sayfayi_dogrula(islem, sayfalar)
        if sorun is None and tur in {"yazi_degistir", "yazi_sil"}:
            hedef = str(islem.get("hedef") or "").upper()
            eski = str(islem.get("eski") or "").strip()
            if eski and hedef in yazilar and _normal(eski) != _normal(yazilar[hedef].metin):
                sorun = (f"hedef {hedef} için eski metin ('{eski}') güncel çizimdeki yazıyla "
                         f"('{yazilar[hedef].metin}') uyuşmuyor")
            elif not eski and hedef in yazilar:
                # Eski şemayla gelen boş alanı güvenli biçimde güncel kanıtla
                # tamamla; uygulayıcı daha sonra aynı metni yeniden denetler.
                islem["eski"] = yazilar[hedef].metin
        if sorun:
            sorular.append(f"{sira}. {tur or 'İşlem'} uygulanmadı: {sorun}. Hedefi çizimde görünen yazıyla veya işaretleyerek belirtin.")
            continue
        # Uygulama motoru bu işaretli hedefi sonradan "aynı metni buldum"
        # diyerek başka bir yazıya düşürmemelidir. Kullanıcı onayından önce
        # alınan kanıt, hedefin kimliğiyle birlikte sonraki aşamaya taşınır.
        if kanitlar:
            islem["_hedef_dogrulandi"] = True
        gecerli.append(islem)
    return gecerli, sorular
