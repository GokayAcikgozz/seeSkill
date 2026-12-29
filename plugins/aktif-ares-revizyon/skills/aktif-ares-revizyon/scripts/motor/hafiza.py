"""Öğrenme belleği: onaylanan sonuçlardan kalıcı "öğrenilenler".

Dürüst model: yapay zekâ modelleri çağrılar arasında kendiliğinden öğrenmez. Burada "öğrenme", personelin onayladığı
sonuçların programın kendi belleğine yazılması ve sonraki çalışmalarda otomatik uygulanmasıdır:
  - modül "pano": onaylanan çizim tarifi alanları (ör. RAI kablosu 4x1,5 mm2 LIHCH). Sonraki katlara/çizimlere otomatik
    uygulanır; motor deterministik olduğu için aynı tarif aynı çizimi üretir.
  - modül "revizyon": onaylanan not -> işlem planı vakaları. Aynı not aynı paftada tekrar geldiğinde onaylı plan yeniden
    kullanılır (AI'ya sorulmaz); benzer notlarda örnek olarak AI'ya gösterilir.
Her öğrenilen kayıt listelenir, tek tek açılıp kapatılabilir, silinebilir. Kayıtlar kişiye (profile) özeldir:
%APPDATA%\\RevizyonAsistani\\hafiza\\<profil>.json. Her gün ilk değişiklikten önce dosyanın bir kopyası hafiza\\yedek\\
altına alınır (son 30 gün); dosya bozulmuşsa üzerine yazılmadan önce o da yedeğe kopyalanır.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path

from .yollar import kullanici_klasoru

SURUM = 1
VARSAYILAN_PROFIL = "Varsayılan"
YEDEK_GUN = 30  # profil başına saklanan günlük yedek sayısı
MODULLER = {"pano": "Pano aktarımı", "revizyon": "Otomatik revizyon (ARES)", "see": "Otomatik revizyon (SEE)"}


def hafiza_klasoru() -> Path:
    """Ayarlar'daki ortak klasör (ağ klasörü olabilir); boşsa kullanıcı klasörü altındaki 'hafiza'."""
    from . import ayarlar

    ozel = str(ayarlar.yukle().get("hafiza_klasoru") or "").strip()
    if ozel:
        try:
            Path(ozel).mkdir(parents=True, exist_ok=True)
            return Path(ozel)
        except OSError:  # ağ klasörüne ulaşılamıyor: program açılsın, kullanıcı klasörü kullanılır
            pass
    return kullanici_klasoru() / "hafiza"


def profil_dosyasi(profil: str, klasor: Path | None = None) -> Path:
    klasor = klasor or hafiza_klasoru()
    klasor.mkdir(parents=True, exist_ok=True)
    guvenli = re.sub(r"[^\w\-. ]", "_", (profil or "").strip(), flags=re.UNICODE).strip(" .") or "varsayilan"
    return klasor / f"{guvenli}.json"


def profiller(klasor: Path | None = None) -> list[str]:
    """Kayıtlı profil adları (hafıza klasöründeki dosyalardan)."""
    klasor = klasor or hafiza_klasoru()
    adlar = []
    for d in sorted(klasor.glob("*.json")) if klasor.exists() else []:
        try:
            adlar.append(json.loads(d.read_text(encoding="utf-8")).get("profil") or d.stem)
        except (OSError, ValueError):
            adlar.append(d.stem)
    return adlar


def _normal(metin: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", metin or "").lower()).strip()


def _belirtecler(metin: str) -> set[str]:
    return set(re.findall(r"[^\W_]{2,}", _normal(metin)))


def benzerlik(a: str, b: str) -> float:
    """İki not metninin sözcük kümeleri arasındaki kosinüs benzerliği (0-1). Tek ortak sözcük (ör. "OK") benzerlik
    sayılmaz: en az 2 ortak sözcük gerekir."""
    x, y = _belirtecler(a), _belirtecler(b)
    ortak = len(x & y)
    return ortak / math.sqrt(len(x) * len(y)) if ortak >= 2 else 0.0


def vaka_anahtari(not_metni: str, pafta: str = "", proje: str = "") -> str:
    """Aynı not + aynı pafta + aynı proje için aynı anahtar (birebir yeniden kullanım için)."""
    ham = "|".join(_normal(x) for x in (not_metni, pafta, proje))
    return hashlib.sha1(ham.encode("utf-8")).hexdigest()[:16]


def _vaka_kaynak_eki(kaynak: object) -> str | None:
    """Kaynak kanıtını vakaya özel kararlı anahtara dönüştür; eksikse None."""
    if not isinstance(kaynak, dict) or kaynak.get("surum") != 1:
        return None
    dwg, pdf = kaynak.get("dwg_sha256"), kaynak.get("pdf_sha256")
    if not isinstance(dwg, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", dwg):
        return None
    if pdf is not None and (not isinstance(pdf, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", pdf)):
        return None
    ham = json.dumps({"surum": 1, "dwg_sha256": dwg.lower(), "pdf_sha256": pdf.lower() if pdf else None},
                     sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(ham.encode("utf-8")).hexdigest()[:32]


_son_damga: datetime | None = None


def _damga() -> str:
    """Kayıt zaman damgası: süreç içinde kesin artan (Windows saatinin çözünürlüğü kaba; aynı anda yazılan kayıtların
    damgası eşit çıkınca "en son güncellenen önce" sıralaması bozuluyordu)."""
    global _son_damga
    from datetime import timedelta

    an = datetime.now()
    if _son_damga is not None and an <= _son_damga:
        an = _son_damga + timedelta(microseconds=1)
    _son_damga = an
    return an.isoformat(timespec="microseconds")


def _simdi() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Hafiza:
    """Bir profilin öğrenilenleri. Her değişiklikte dosyaya yazılır (küçük tek dosya, geçici dosya + değiştirme)."""

    def __init__(self, profil: str = VARSAYILAN_PROFIL, yol: Path | None = None):
        self.profil = profil.strip() or VARSAYILAN_PROFIL
        self.yol = yol or profil_dosyasi(self.profil)
        self.ogeler: list[dict] = []
        self.onaylar: list[dict] = []
        self._imza: tuple[int, int] | None = None  # son okunan dosyanın (değişme zamanı, boyutu)
        self.bozuk = False  # dosya var ama okunamadı (üzerine yazmadan önce yedeklenir)
        self.yukle()

    # ---- dosya ---------------------------------------------------------------
    def yukle(self) -> None:
        """Dosyayı okur; son okumadan beri değişmediyse tekrar okumaz (her listede diskten tazelenir)."""
        try:
            st = self.yol.stat()
        except OSError:
            self.ogeler, self.onaylar, self._imza, self.bozuk = [], [], None, False
            return
        imza = (st.st_mtime_ns, st.st_size)
        if imza == self._imza:
            return
        try:
            veri = json.loads(self.yol.read_text(encoding="utf-8"))
            if not isinstance(veri, dict):
                raise ValueError("beklenmeyen biçim")
            self.bozuk = False
        except (OSError, ValueError):
            veri = self._son_yedek()  # bozuk dosya: en yeni günlük yedekten devam (bozuk dosya kaydetmede yedeğe alınır)
            self.bozuk = True
        self.ogeler = [o for o in veri.get("ogeler", []) if isinstance(o, dict) and o.get("id") and o.get("modul")]
        self.onaylar = [o for o in veri.get("onaylar", []) if isinstance(o, dict)]
        self._imza = imza

    def _son_yedek(self) -> dict:
        """En yeni okunabilir günlük yedek (yoksa boş)."""
        klasor = self.yol.parent / "yedek"
        gunluk = sorted((d for d in klasor.glob(f"{self.yol.stem}-*.json") if d.stem[len(self.yol.stem) + 1:].isdigit()),
                        reverse=True) if klasor.exists() else []
        for d in gunluk:
            try:
                veri = json.loads(d.read_text(encoding="utf-8"))
                if isinstance(veri, dict):
                    return veri
            except (OSError, ValueError):
                continue
        return {}

    def _yedekle(self) -> None:
        """Günün ilk değişikliğinden önce dosyanın kopyası (son YEDEK_GUN gün); bozuk dosya ayrıca korunur."""
        if not self.yol.exists():
            return
        klasor = self.yol.parent / "yedek"
        klasor.mkdir(exist_ok=True)
        if self.bozuk:
            shutil.copyfile(self.yol, klasor / f"{self.yol.stem}.bozuk-{datetime.now():%Y%m%d-%H%M%S}.json")
            self.bozuk = False
            return
        hedef = klasor / f"{self.yol.stem}-{datetime.now():%Y%m%d}.json"
        if hedef.exists():
            return
        shutil.copyfile(self.yol, hedef)
        gunluk = sorted(d for d in klasor.glob(f"{self.yol.stem}-*.json") if d.stem[len(self.yol.stem) + 1:].isdigit())
        for d in gunluk[:-YEDEK_GUN]:
            try:
                d.unlink()
            except OSError:
                pass

    def kaydet(self) -> None:
        self._yedekle()
        veri = {"surum": SURUM, "profil": self.profil, "ogeler": self.ogeler, "onaylar": self.onaylar[-200:]}
        gecici = self.yol.with_name(self.yol.name + ".tmp")
        gecici.write_text(json.dumps(veri, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(gecici, self.yol)
        st = self.yol.stat()
        self._imza = (st.st_mtime_ns, st.st_size)

    # ---- öğeler --------------------------------------------------------------
    def liste(self, modul: str | None = None, tur: str | None = None, sadece_acik: bool = False) -> list[dict]:
        self.yukle()
        return [o for o in self.ogeler
                if (modul is None or o["modul"] == modul) and (tur is None or o.get("tur") == tur)
                and (not sadece_acik or o.get("acik", True))]

    def bul(self, id_: str) -> dict | None:
        self.yukle()
        return next((o for o in self.ogeler if o["id"] == id_), None)

    def ekle(self, modul: str, tur: str, anahtar: str, baslik: str, veri: dict, kaynak: str = "") -> dict:
        """Aynı (modül, tür, anahtar) varsa değerini günceller (tekrar öğrenme), yoksa yeni kayıt açar."""
        self.yukle()
        for o in self.ogeler:
            if o["modul"] == modul and o.get("tur") == tur and o.get("anahtar") == anahtar:
                degisti = o.get("veri") != veri
                o.update(veri=veri, baslik=baslik, kaynak=kaynak or o.get("kaynak", ""),
                         guncelleme=_damga())
                if degisti:
                    o["acik"] = True
                self.kaydet()
                return o
        an = _damga()
        o = {"id": uuid.uuid4().hex[:10], "modul": modul, "tur": tur, "anahtar": anahtar, "baslik": baslik, "veri": veri,
             "kaynak": kaynak, "tarih": an, "guncelleme": an, "acik": True, "kullanim": 0}
        self.ogeler.append(o)
        self.kaydet()
        return o

    def ac_kapat(self, id_: str, acik: bool) -> None:
        o = self.bul(id_)  # bul() diskten yükler
        if o is not None and o.get("acik", True) != acik:
            o["acik"] = acik
            self.kaydet()

    def sil(self, id_: str) -> None:
        self.yukle()
        self.ogeler = [o for o in self.ogeler if o["id"] != id_]
        self.kaydet()

    def kullanildi(self, idler: list[str]) -> None:
        self.yukle()
        simdi = _simdi()
        for o in self.ogeler:
            if o["id"] in idler:
                o["kullanim"] = int(o.get("kullanim", 0)) + 1
                o["son_kullanim"] = simdi
        if idler:
            self.kaydet()

    def onay_kaydet(self, modul: str, ozet: dict) -> None:
        self.yukle()
        self.onaylar.append({"modul": modul, "tarih": _simdi(), **ozet})
        self.kaydet()

    # ---- revizyon modülü: onaylı vakalar -----------------------------------------
    def vaka_ekle(self, not_metni: str, pafta: str, proje: str, plan: dict, durum: str = "", paftalar: list[str] | None = None,
                  kaynak: str = "", tekrar_kaynagi: dict | None = None, dogrudan_uygulanabilir: bool = False,
                  duzeltme_istemleri: list[str] | None = None) -> dict:
        """Personelin onayladığı bir notun işlem planını saklar (aynı not+pafta+proje varsa günceller)."""
        ozet = str((plan or {}).get("ozet_tr") or "").strip()
        baslik = f"{not_metni.strip()[:70]}" + (f" → {ozet[:70]}" if ozet else "")
        veri = {"not": not_metni.strip(), "pafta": pafta, "proje": proje, "plan": plan, "durum": durum, "paftalar": paftalar or [],
                "tekrar_kaynagi": tekrar_kaynagi, "dogrudan_uygulanabilir": bool(dogrudan_uygulanabilir),
                "duzeltme_istemleri": list(duzeltme_istemleri or [])}
        temel = vaka_anahtari(not_metni, pafta, proje)
        ek = _vaka_kaynak_eki(tekrar_kaynagi)
        # Kaynak kanıtı eksik bir onay eski kaydı ya da farklı projenin
        # vakasını ezmesin: bu durumda ayrı, yalnız örnek olarak kullanılan
        # bir kayıt açılır. Kanıtlı aynı kaynak ise yeniden onayda güncellenir.
        anahtar = f"{temel}:{ek or 'ornek-' + uuid.uuid4().hex}"
        return self.ekle("revizyon", "vaka", anahtar, baslik, veri, kaynak)

    def vaka_bul(self, anahtar: str, kaynak_kimligi: dict | None = None) -> dict | None:
        """Kaynakla çağrıldığında yalnız aynı kaynaklı açık vakayı bul.

        Kaynaksız eski çağrılar için eski anahtar aranır; uygulama artık
        kaynakla çağırdığı için eski kayıtlar yalnız AI örneğinde kullanılır.
        """
        kayitlar = self.liste("revizyon", "vaka", sadece_acik=True)
        ek = _vaka_kaynak_eki(kaynak_kimligi)
        if ek:
            bulunan = next((o for o in kayitlar if o.get("anahtar") == f"{anahtar}:{ek}"), None)
            if bulunan is not None:
                return bulunan
        if kaynak_kimligi is not None:
            return None
        return next((o for o in kayitlar if o.get("anahtar") == anahtar), None)

    def benzer_vakalar(self, not_metni: str, k: int = 3, esik: float = 0.34, haric: str = "",
                       proje: str = "") -> list[tuple[float, dict]]:
        """Not metnine en benzer açık vakalar (örnek olarak AI'ya gösterilir). haric: bu anahtarlı vaka dışarıda kalır."""
        adaylar = []
        for sira, o in enumerate(self.liste("revizyon", "vaka", sadece_acik=True)):
            if o.get("anahtar") == haric:
                continue
            v = o.get("veri", {})
            skor = (1.0 if _normal(not_metni) and _normal(not_metni) == _normal(v.get("not", ""))
                    else benzerlik(not_metni, v.get("not", "")))
            if skor >= esik:
                ayni_proje = bool(proje and _normal(proje) == _normal(v.get("proje", "")))
                adaylar.append((skor, ayni_proje, str(o.get("guncelleme") or o.get("tarih") or ""), sira, o))
        adaylar.sort(key=lambda t: (t[0], t[1], t[2], t[3]), reverse=True)
        return [(s, o) for s, _, _, _, o in adaylar[:k]]

    def aciklama_bul(self, anahtar: str) -> tuple[str, str] | None:
        """Aynı onaylı notlar kümesi için daha önce kaydedilen revizyon açıklaması (EN, TR)."""
        o = next((o for o in self.liste("revizyon", "aciklama", sadece_acik=True) if o.get("anahtar") == anahtar), None)
        return (o["veri"]["en"], o["veri"]["tr"]) if o else None

    def aciklama_ekle(self, anahtar: str, en: str, tr: str, proje: str = "", kaynak: str = "") -> dict:
        """Onaylanan koşunun revizyon listesi açıklaması; aynı onaylı notlar yeniden işlenince AI birleştirmesi tekrarlanmaz."""
        return self.ekle("revizyon", "aciklama", anahtar, f"Revizyon açıklaması ({proje}): {tr[:90]}",
                         {"en": en, "tr": tr, "proje": proje}, kaynak)

    # ---- pano modülü ---------------------------------------------------------
    def pano_tarifi(self) -> tuple[dict[str, str], list[dict]]:
        """Açık olan öğrenilen tarif alanları: ({alan: değer}, kullanılan kayıtlar)."""
        kayitlar = self.liste("pano", "tarif", sadece_acik=True)
        return {o["veri"]["alan"]: str(o["veri"]["deger"]) for o in kayitlar if o.get("veri", {}).get("alan")}, kayitlar
