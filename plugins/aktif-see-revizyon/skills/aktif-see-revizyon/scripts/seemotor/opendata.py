"""SEE Open Data dosyaları (SEE'siz): dışa aktarımı okuma, değişiklikleri satırlara uygulama, içe aktarma dosyası yazma.

Kullanıcı SEE'de `Open Data > Export Database Lists To Excel` ile listeleri .xls olarak dışa aktarır; bu modül o dosyayı
okur ve yalnız değişen satırları içeren bir içe aktarma dosyası yazar. Kullanıcı onu SEE'de
`Open Data > Import Data From Excel To Database Lists` ile geri alır.

SEE V8R4'te deneyle öğrenilen kurallar (4-17 Ara 2026, Aktif AI Tool geliştirmesi sırasında):
- SEE yalnız .xls (BIFF8) kabul eder.
- İçe aktarma dosyasının "Internal Data" sayfası, dosyada sayfası olmayan bir listeyi gösterirse SEE içe aktarmayı
  SESSİZCE atlar. Bu yüzden Internal Data yalnız dosyadaki listeleri içerir (ilk satır = proje kimliği, hep kalır).
- Yalnız değişen satırlar konur (değişmeyen satırlar yan etki yapabiliyor: ör. sinyal adlarındaki satır sonları kırpıldı).
- Aynı bileşen birden çok satırda görünüyorsa (ör. sinyalin iki ucu) hepsi aynı değeri almalı.
- Boş hücreler de metin ('') yazılır; boş bırakılınca SEE dosyayı "başka projeden" sayıp reddetti.
- "Project Information" sayfası da içe aktarılır: antetin revizyon satırları (Revizyon n No/Tarihi/... 102100+60*(n-1))
  ve proje alanları bu sayfadan yazılabilir (17 Ara 2026, örnek bir projenin kopyasında doğrulandı).
- Damar düzeyindeki alanlar (damar rengi 160220, damar kesiti 160230) içe aktarılmaz.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

# Liste kimliği -> (Türkçe ad, Excel sayfası adı)
LISTELER: dict[int, tuple[str, str]] = {
    4001: ("Sayfalar", "View, Documents"),
    4010: ("Bileşenler", "View, Components"),
    4020: ("Klemensler", "View, Terminals"),
    4030: ("Kablolar", "View, Cables"),
    4031: ("Kablo damarları", "View, Cable Cores"),
    4050: ("PLC giriş/çıkışları", "View, PLC I O"),
    4052: ("PLC kart giriş/çıkışları", "View, PLC Card I O"),
    4060: ("Teller", "View, Wires"),
    4070: ("Sinyaller", "View, Signals"),
}
PROJE = 1  # "Project Information" sayfası (Internal Data'da liste kimliği 1)

# İçe aktarılabilen alanlar: SEE V8R4 içe aktarma diyaloğunun sunduğu alanlar (kayıt defteri
# DBListInfo\Excel\Import\<liste>, 4 Ara 2026). Diğer sütunlar salt okunur sayılır.
_ACIKLAMALAR = {str(165150 + 5 * i) for i in range(50)}  # Description 01..50
ICE_ALANLAR: dict[int, set[str]] = {
    # Sayfalar: sayfa no/indeks/kitap gibi numaralandırma alanları bilerek dışarıda (sayfa sırası bozulmasın)
    4001: {"120030", "120040", "120041", "120050", "120051", "120052", "120060", "140020", "140050",
           *(str(a) for a in range(120100, 120300, 10) if a not in (120160, 120170))},
    4010: {"140020", "140050", "160010", "160030", "160040", "160101", *_ACIKLAMALAR},
    4020: {"140020", "140050", "180110", "160400", "160410", "160040", "160450", "160060", "160061", "160062",
           "160030", *_ACIKLAMALAR},
    4030: {"140020", "140050", "160010", "160030", "160040", "160101", "160200"},
    4031: {"140020", "140050", "160010", "160030", "160040", "160101", "160200"},
    4050: {"140020", "140050", "160010", "175000", "175100", "175110", "175120", "175101",
           *(f"1760{i:02d}" for i in range(10))},
    4052: {"140020", "140050", "160010", "175000", "175100", "175110", "175120", "175101",
           *(f"1760{i:02d}" for i in range(10))},
    4060: {"175150", "175151", "175152", "175153", "175154", "175159", "175155", "175157", "175158", "175160"},
    4070: {"140020", "140050", "160010"},
}

# Antet revizyon satırları (Project Information). Satır 0 = ilk çizim; 1..4 = revizyonlar.
REV_ALANLARI = ("kod", "tarih", "tasarlayan", "cizen", "kontrol", "onaylayan")
REV0 = {"kod": "100090", "tarih": "100100", "tasarlayan": "100050", "cizen": "100060", "kontrol": "100070",
        "onaylayan": "100080"}


def rev_alanlari(n: int) -> dict[str, str]:
    """n. revizyon satırının alan kimlikleri (n=0 ilk çizim, 1..4 revizyonlar)."""
    if n == 0:
        return dict(REV0)
    taban = 102100 + 60 * (n - 1)
    return {ad: str(taban + 10 * i) for i, ad in enumerate(REV_ALANLARI)}


class OpenDataHatasi(ValueError):
    pass


# ---------------------------------------------------------------------------- veri modeli
@dataclass
class Tablo:
    sayfa: str
    alanlar: list[str]  # 1. satır: alan kimlikleri (160010, $CompCounter ...)
    basliklar: list[str]  # 2. satır: görünen adlar
    satirlar: list[list[str]]  # 3. satırdan itibaren

    def sutun(self, alan: str) -> int:
        return self.alanlar.index(alan)

    def deger(self, satir: list[str], alan: str) -> str:
        i = self.alanlar.index(alan) if alan in self.alanlar else -1
        return satir[i] if 0 <= i < len(satir) else ""

    def baslik(self, alan: str) -> str:
        return self.basliklar[self.alanlar.index(alan)] if alan in self.alanlar else alan


@dataclass
class Veri:
    dosya: Path
    ic_veri: list[list[str]]  # "Internal Data" satırları
    proje_bilgisi: list[list[str]]  # "Project Information" satırları: [alanlar, başlıklar, değerler]
    tablolar: dict[str, Tablo] = field(default_factory=dict)  # sayfa adı -> Tablo

    def liste(self, liste_id: int) -> Tablo | None:
        if liste_id not in LISTELER:
            return None
        ad = LISTELER[liste_id][1]
        return self.tablolar.get(ad) or self.tablolar.get(ad.replace("I O", "I/O"))

    def proje(self, alan: str) -> str:
        if len(self.proje_bilgisi) < 3 or alan not in self.proje_bilgisi[0]:
            return ""
        i = self.proje_bilgisi[0].index(alan)
        return self.proje_bilgisi[2][i] if i < len(self.proje_bilgisi[2]) else ""

    def proje_basligi(self, alan: str) -> str:
        if len(self.proje_bilgisi) < 2 or alan not in self.proje_bilgisi[0]:
            return alan
        return self.proje_bilgisi[1][self.proje_bilgisi[0].index(alan)]

    def proje_ara(self, *basliklar: str) -> str:
        """Başlığı verilenlerden birini içeren ilk dolu proje alanı (şablonlar alan adlarını farklı koyar)."""
        if len(self.proje_bilgisi) < 3:
            return ""
        for aranan in basliklar:
            for alan, baslik in zip(self.proje_bilgisi[0], self.proje_bilgisi[1]):
                if aranan.casefold() in str(baslik).casefold() and self.proje(alan).strip():
                    return self.proje(alan).strip()
        return ""

    def revizyonlar(self) -> list[dict[str, str]]:
        """Antetin revizyon satırları (0..4); şablonda olmayan satırlar atlanır."""
        sonuc = []
        for n in range(5):
            alanlar = rev_alanlari(n)
            if alanlar["kod"] not in (self.proje_bilgisi[0] if self.proje_bilgisi else []):
                continue
            if n and "rev" not in self.proje_basligi(alanlar["kod"]).casefold():
                continue  # bu şablonda o kimlik revizyon alanı değil
            sonuc.append({"satir": n, **{ad: self.proje(a).strip() for ad, a in alanlar.items()}})
        return sonuc


def _metin(v) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def oku(dosya: Path) -> Veri:
    import xlrd

    try:
        kitap = xlrd.open_workbook(str(dosya))
    except Exception as e:  # noqa: BLE001
        raise OpenDataHatasi(f"{Path(dosya).name} okunamadı ({e}). SEE'nin Open Data dışa aktarımı (.xls) olmalı.") from e
    v = Veri(Path(dosya), [], [])
    for sh in kitap.sheets():
        # Sayfa adlarında "/" Excel'de yasak: SEE "PLC I/O" listesini "PLC I O" diye yazar
        satirlar = [[_metin(sh.cell_value(r, c)) for c in range(sh.ncols)] for r in range(sh.nrows)]
        if sh.name == "Internal Data":
            v.ic_veri = satirlar
        elif sh.name == "Project Information":
            v.proje_bilgisi = satirlar
        elif len(satirlar) >= 2:
            v.tablolar[sh.name] = Tablo(sh.name, satirlar[0], satirlar[1], satirlar[2:])
    if not v.ic_veri or not v.ic_veri[0] or v.ic_veri[0][0] != "Project Identifier":
        raise OpenDataHatasi(f"{Path(dosya).name} SEE Open Data dışa aktarımı değil ('Internal Data' sayfası yok). "
                             "SEE'de Open Data > Export Database Lists To Excel ile dışa aktarılan .xls gerekir.")
    if len(v.proje_bilgisi) < 3:
        v.proje_bilgisi = (v.proje_bilgisi + [[], [], []])[:3]
    return v


# ---------------------------------------------------------------------------- değişiklik
@dataclass
class Degisiklik:
    liste_id: int  # 1 = Project Information (eslesme boş)
    eslesme: dict[str, str]  # alan -> değer; eşleşen TÜM satırlar değişir
    alan: str
    yeni: str
    aciklama: str = ""


@dataclass
class DegisiklikSonucu:
    d: Degisiklik
    satir_sayisi: int = 0
    eskiler: list[str] = field(default_factory=list)
    hata: str = ""


def _ad(lid: int) -> str:
    return "Proje bilgisi" if lid == PROJE else LISTELER.get(lid, (str(lid),))[0]


def degisiklikleri_hazirla(v: Veri, degisiklikler: list[Degisiklik]) \
        -> tuple[dict[str, dict[int, list[str]]], list[DegisiklikSonucu], list[str] | None]:
    """Değişiklikleri satırlara uygular (kopya üzerinde).
    Döner: ({sayfa: {satır_no: yeni_satır}}, sonuçlar, yeni proje bilgisi değer satırı ya da None)."""
    degisen: dict[str, dict[int, list[str]]] = {}
    sonuclar = []
    proje: list[str] | None = None
    for d in degisiklikler:
        r = DegisiklikSonucu(d)
        sonuclar.append(r)
        if d.liste_id == PROJE:
            alanlar = v.proje_bilgisi[0]
            if d.alan not in alanlar:
                r.hata = f"Proje bilgisinde '{d.alan}' alanı yok"
                continue
            if proje is None:
                proje = list(v.proje_bilgisi[2])
            i = alanlar.index(d.alan)
            while len(proje) <= i:
                proje.append("")
            r.eskiler.append(proje[i])
            proje[i] = d.yeni
            r.satir_sayisi = 1
            continue
        t = v.liste(d.liste_id)
        if t is None:
            r.hata = (f"{_ad(d.liste_id)} listesi dışa aktarımda yok" if d.liste_id in LISTELER
                      else f"bilinmeyen liste {d.liste_id}")
            continue
        if d.alan not in t.alanlar:
            r.hata = f"{t.sayfa}: '{d.alan}' sütunu yok"
            continue
        if d.alan not in ICE_ALANLAR.get(d.liste_id, set()):
            r.hata = f"{t.sayfa}: '{t.baslik(d.alan)}' ({d.alan}) alanı Open Data ile içe aktarılamıyor"
            continue
        if not d.eslesme:
            r.hata = f"{t.sayfa}: eşleşme (eslesme) boş"
            continue
        eksik = [a for a in d.eslesme if a not in t.alanlar]
        if eksik:
            r.hata = f"{t.sayfa}: eşleşme sütunu yok: {', '.join(eksik)}"
            continue
        i = t.sutun(d.alan)
        for n, satir in enumerate(t.satirlar):
            if all(t.deger(satir, a).strip() == str(b).strip() for a, b in d.eslesme.items()):
                hedef = degisen.setdefault(t.sayfa, {}).setdefault(n, list(satir))
                while len(hedef) <= i:
                    hedef.append("")
                r.eskiler.append(hedef[i])
                hedef[i] = d.yeni
                r.satir_sayisi += 1
        if not r.satir_sayisi:
            r.hata = f"{t.sayfa}: eşleşen satır yok ({', '.join(f'{t.baslik(a)}={b}' for a, b in d.eslesme.items())})"
    for sayfa, satirlar in list(degisen.items()):  # gerçekten değişmeyen satırları çıkar
        t = v.tablolar[sayfa]
        for n in [n for n, s in satirlar.items() if s[:len(t.satirlar[n])] == t.satirlar[n] and len(s) <= len(t.satirlar[n])]:
            del satirlar[n]
        if not satirlar:
            del degisen[sayfa]
    if proje is not None and proje[:len(v.proje_bilgisi[2])] == v.proje_bilgisi[2]:
        proje = None
    return degisen, sonuclar, proje


def ice_aktarma_dosyasi_yaz(v: Veri, degisen: dict[str, dict[int, list[str]]], hedef: Path,
                            proje: list[str] | None = None) -> Path:
    """Yalnız değişen satırları içeren .xls (xlwt). Internal Data yalnız dosyadaki listeleri gösterir."""
    import xlwt

    kitap = xlwt.Workbook(encoding="utf-8")
    metin_bicimi = xlwt.easyxf(num_format_str="@")

    def yaz(sh, satirlar):
        for r, satir in enumerate(satirlar):
            for c, deger in enumerate(satir):
                sh.write(r, c, deger, metin_bicimi)

    sayfalar = set(degisen) | {"Project Information"}
    ic = [r for r in v.ic_veri if not (len(r) > 3 and r[3]) or r[0] == "Project Identifier"
          or r[3].replace("/", " ") in sayfalar]
    yaz(kitap.add_sheet("Internal Data"), ic)
    pb = [list(v.proje_bilgisi[0]), list(v.proje_bilgisi[1]), list(proje if proje is not None else v.proje_bilgisi[2])]
    yaz(kitap.add_sheet("Project Information"), pb)
    for sayfa, satirlar in degisen.items():
        t = v.tablolar[sayfa]
        yaz(kitap.add_sheet(sayfa), [t.alanlar, t.basliklar] + [satirlar[n] for n in sorted(satirlar)])
    hedef.parent.mkdir(parents=True, exist_ok=True)
    kitap.save(str(hedef))
    return hedef


def sonraki_kod(kod: str) -> str:
    """0T -> 1T, 1T -> 2T, A -> B, R01 -> R02. Boşsa 1T."""
    kod = (kod or "").strip()
    if not kod:
        return "1T"
    m = re.search(r"(\d+)(?!.*\d)", kod)
    if m:
        sayi = str(int(m.group(1)) + 1).zfill(len(m.group(1)))
        return kod[:m.start(1)] + sayi + kod[m.end(1):]
    if len(kod) == 1 and kod.isalpha() and kod.upper() != "Z":
        return chr(ord(kod) + 1)
    return kod + "1"
