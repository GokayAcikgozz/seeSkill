"""SEE Open Data: veritabanı listelerini Excel'e aktarma / Excel'den geri alma (DBListsExcel uzantısı).

Akış: `disa_aktar` -> `Veri` (xlrd) -> `Degisiklik` listesi -> `ice_aktarma_dosyasi` (xlwt) -> `ice_aktar`.
Diyaloglar eklenti köprüsünün `uzanti` komutuyla açılır, Win32 mesajlarıyla doldurulur ve görünür olur olmaz ekran
dışına alınır. Liste/sütun seçimi SEE'nin kayıt defteri ayarlarıyla yapılır.

Deneyle öğrenilen kurallar (4 Ara 2026):
- SEE yalnız .xls (BIFF8) kabul eder.
- İçe aktarma dosyasının "Internal Data" sayfası, dosyada sayfası olmayan bir listeyi gösterirse SEE içe aktarmayı
  SESSİZCE atlar. Bu yüzden Internal Data yalnız dosyadaki listeleri içerir.
- Yalnız değişen satırlar konur (değişmeyen satırlar yan etki yapabiliyor: ör. sinyal adlarındaki satır sonları kırpıldı).
- Aynı bileşen birden çok satırda görünüyorsa (ör. sinyalin iki ucu) hepsi aynı değeri almalı.
- Damar düzeyindeki alanlar (damar rengi 160220, damar kesiti 160230) içe aktarılmaz; kablo özellik penceresi gerekir.
"""
from __future__ import annotations

import re
import threading
import time
import winreg
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import kopru as see_kopru
from . import pencere as p

Log = Callable[[str], None]

# Open Data uzantısının lisans uyarısı (İngilizce SEE: "not licenced version"; Türkçe SEE: "Lisanslı olmayan sürüm")
LISANS_UYARISI = re.compile(r"licen[cs]|lisans", re.I)

DISA_BASLIK = "Export Database Lists To Excel"
ICE_BASLIK = "Import Data From Excel To Database Lists"

from seemotor.opendata import ICE_ALANLAR, LISTELER  # noqa: E402,F401 — saf tanımlar skill'in motorunda


class OpenDataHatasi(RuntimeError):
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
    proje_bilgisi: list[list[str]]  # "Project Information" satırları
    tablolar: dict[str, Tablo] = field(default_factory=dict)  # sayfa adı -> Tablo

    def liste(self, liste_id: int) -> Tablo | None:
        return self.tablolar.get(LISTELER[liste_id][1])

    def liste_id(self, sayfa: str) -> int | None:
        for lid, (_, s) in LISTELER.items():
            if s == sayfa:
                return lid
        for r in self.ic_veri:
            if len(r) > 3 and r[3].replace("/", " ") == sayfa and r[2].isdigit():
                return int(r[2])
        return None


def _metin(v) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def oku(dosya: Path) -> Veri:
    import xlrd

    kitap = xlrd.open_workbook(str(dosya))
    v = Veri(Path(dosya), [], [])
    for sh in kitap.sheets():
        satirlar = [[_metin(sh.cell_value(r, c)) for c in range(sh.ncols)] for r in range(sh.nrows)]
        if sh.name == "Internal Data":
            v.ic_veri = satirlar
        elif sh.name == "Project Information":
            v.proje_bilgisi = satirlar
        elif len(satirlar) >= 2:
            v.tablolar[sh.name] = Tablo(sh.name, satirlar[0], satirlar[1], satirlar[2:])
    return v


# ---------------------------------------------------------------------------- değişiklik
@dataclass
class Degisiklik:
    liste_id: int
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


def degisiklikleri_hazirla(v: Veri, degisiklikler: list[Degisiklik]) -> tuple[dict[str, dict[int, list[str]]], list[DegisiklikSonucu]]:
    """Değişiklikleri satırlara uygular (kopya üzerinde). Döner: ({sayfa: {satır_no: yeni_satır}}, sonuçlar)."""
    degisen: dict[str, dict[int, list[str]]] = {}
    sonuclar = []
    for d in degisiklikler:
        r = DegisiklikSonucu(d)
        sonuclar.append(r)
        t = v.liste(d.liste_id)
        if t is None:
            r.hata = f"{LISTELER.get(d.liste_id, (d.liste_id,))[0]} listesi dışa aktarılmamış"
            continue
        if d.alan not in t.alanlar:
            r.hata = f"{t.sayfa}: '{d.alan}' sütunu yok"
            continue
        if d.alan not in ICE_ALANLAR.get(d.liste_id, set()):
            r.hata = f"{t.sayfa}: '{t.baslik(d.alan)}' ({d.alan}) alanı Open Data ile içe aktarılamıyor"
            continue
        eksik = [a for a in d.eslesme if a not in t.alanlar]
        if eksik:
            r.hata = f"{t.sayfa}: eşleşme sütunu yok: {', '.join(eksik)}"
            continue
        i = t.sutun(d.alan)
        for n, satir in enumerate(t.satirlar):
            if all(t.deger(satir, a) == str(b) for a, b in d.eslesme.items()):
                hedef = degisen.setdefault(t.sayfa, {}).setdefault(n, list(satir))
                while len(hedef) <= i:
                    hedef.append("")
                r.eskiler.append(hedef[i])
                hedef[i] = d.yeni
                r.satir_sayisi += 1
        if not r.satir_sayisi:
            r.hata = f"{t.sayfa}: eşleşen satır yok ({', '.join(f'{t.baslik(a)}={b}' for a, b in d.eslesme.items())})"
    # gerçekten değişmeyen satırları çıkar
    for sayfa, satirlar in list(degisen.items()):
        t = v.tablolar[sayfa]
        for n in [n for n, s in satirlar.items() if s[:len(t.satirlar[n])] == t.satirlar[n] and len(s) <= len(t.satirlar[n])]:
            del satirlar[n]
        if not satirlar:
            del degisen[sayfa]
    return degisen, sonuclar


def ice_aktarma_dosyasi_yaz(v: Veri, degisen: dict[str, dict[int, list[str]]], hedef: Path) -> Path:
    """Yalnız değişen satırları içeren .xls (xlwt). Internal Data yalnız dosyadaki listeleri gösterir."""
    import xlwt

    kitap = xlwt.Workbook(encoding="utf-8")
    metin_bicimi = xlwt.easyxf(num_format_str="@")

    def yaz(sh, satirlar):
        # Boş hücreler de metin ('') olarak yazılır: SEE'nin dışa aktardığı dosyada da öyle; boş bırakılınca
        # SEE dosyayı "başka projeden üretilmiş" sayıp reddetti (4 Ara 2026).
        for r, satir in enumerate(satirlar):
            for c, deger in enumerate(satir):
                sh.write(r, c, deger, metin_bicimi)

    sayfalar = set(degisen) | {"Project Information"}
    # Satır bir sayfayı gösteriyorsa (4. sütun) yalnız o sayfa dosyada varsa kalır; ilk satır proje kimliğidir
    # ("Project Identifier", GUID, 1, "Project Information") ve her zaman kalmalı.
    ic = [r for r in v.ic_veri if not (len(r) > 3 and r[3]) or r[3].replace("/", " ") in sayfalar]
    yaz(kitap.add_sheet("Internal Data"), ic)
    yaz(kitap.add_sheet("Project Information"), v.proje_bilgisi)
    for sayfa, satirlar in degisen.items():
        t = v.tablolar[sayfa]
        yaz(kitap.add_sheet(sayfa), [t.alanlar, t.basliklar] + [satirlar[n] for n in sorted(satirlar)])
    hedef.parent.mkdir(parents=True, exist_ok=True)
    kitap.save(str(hedef))
    return hedef


# ---------------------------------------------------------------------------- kayıt defteri
def _kok() -> str:
    taban = r"Software\IGE+XAO\SEE Electrical"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, taban) as a:
            surumler = []
            i = 0
            while True:
                try:
                    ad = winreg.EnumKey(a, i)
                except OSError:
                    break
                if ad.startswith("Version"):
                    surumler.append(ad)
                i += 1
    except FileNotFoundError:
        surumler = []
    surum = sorted(surumler)[-1] if surumler else "Version V8R4"
    return rf"{taban}\{surum}\DBListInfo\Excel"


def _degerler(yol: str) -> dict[str, int]:
    r = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, yol) as a:
            i = 0
            while True:
                try:
                    ad, d, tur = winreg.EnumValue(a, i)
                except OSError:
                    break
                if tur == winreg.REG_DWORD:
                    r[ad] = d
                i += 1
    except FileNotFoundError:
        pass
    return r


def _alt_anahtarlar(yol: str) -> list[str]:
    r = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, yol) as a:
            i = 0
            while True:
                try:
                    r.append(winreg.EnumKey(a, i))
                except OSError:
                    break
                i += 1
    except FileNotFoundError:
        pass
    return r


def _ayarla(yol: str, degerler: dict) -> None:
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, yol, 0, winreg.KEY_ALL_ACCESS) as a:
        for ad, d in degerler.items():
            winreg.SetValueEx(a, str(ad), 0, winreg.REG_DWORD, int(d))


# ---------------------------------------------------------------------------- diyalog otomasyonu
def _calistir(komut_adi: str, baslik: str, dosya: Path, eylem: str, disa: bool, log: Log, sinir: float = 900) -> list[str]:
    see = p.See.bul()
    if see is None:
        raise OpenDataHatasi("SEE Electrical çalışmıyor.")
    sonuc: dict = {}
    once = set(see.diyaloglar())

    def cagir():
        try:
            sonuc["c"] = see_kopru.komut("uzanti", zaman_asimi=sinir, ad=komut_adi, parametre="")
        except Exception as e:  # noqa: BLE001
            sonuc["h"] = e

    t = threading.Thread(target=cagir, daemon=True)
    t.start()
    dlg, goruldu0, bitis, beklenmeyen = None, set(once), time.monotonic() + 30, []
    while not dlg and time.monotonic() < bitis:
        h = see.diyalog_bekle(goruldu0, sure=max(0.1, bitis - time.monotonic()))
        if not h:
            break
        goruldu0.add(h)
        if p.metin(h) == baslik:
            dlg = h
            continue
        # Open Data lisanslı değilse uzantı diyalog yerine uyarı verir ("You are using not licenced version of the extension")
        yazi = p.mesaj_kutusu_metni(h) or p.metin(h)
        beklenmeyen.append(f"[{p.metin(h)}] {' '.join(yazi.split())[:200]}")
        log(f"  SEE penceresi: {beklenmeyen[-1]}")
        if LISANS_UYARISI.search(yazi):
            secim = _dugme(h, "OK", "Tamam")
            if secim:
                p.u32.PostMessageW(secim, p.BM_CLICK, 0, 0)
            t.join(10)
            raise OpenDataHatasi("Bu bilgisayardaki SEE lisansında Open Data modülü yok (SEE: “" + " ".join(yazi.split())[:160]
                                 + "”). Program proje listelerini Open Data ile okur; Open Data lisanslı bir SEE gerekir.")
    if not dlg:
        if t.is_alive() and not beklenmeyen:  # uzantı hiç pencere açmadan takıldı: SEE'nin ana penceresine bağlı uyarı var mı
            beklenmeyen = [f"[{p.metin(h)}] {' '.join((p.mesaj_kutusu_metni(h) or '').split())[:200]}"
                           for h in see.diyaloglar() if h not in once]
        raise OpenDataHatasi(f"Open Data '{baslik}' penceresi açılmadı"
                             + (f"; SEE şunu gösterdi: {' / '.join(beklenmeyen)}" if beklenmeyen else "")
                             + (f" (SEE: {sonuc['h']})" if "h" in sonuc else "") + ".")
    edit = next((c for c in p.cocuklar(dlg) if "Edit" in p.sinif(c)), None)
    if not edit:
        raise OpenDataHatasi(f"'{baslik}': dosya alanı bulunamadı.")
    b = __import__("ctypes").create_unicode_buffer(str(dosya))
    p.u32.SendMessageW(edit, p.WM_SETTEXT, 0, __import__("ctypes").cast(b, __import__("ctypes").c_void_p).value)
    eylem_dugmesi = _dugme(dlg, eylem)
    if not eylem_dugmesi:
        raise OpenDataHatasi(f"'{baslik}': '{eylem}' düğmesi yok.")
    p.u32.PostMessageW(eylem_dugmesi, p.BM_CLICK, 0, 0)
    bas = time.monotonic()
    son_boyut, durgun, mesajlar, son_kapat = -1, 0, [], 0.0
    goruldu = {dlg} | once
    while t.is_alive() and time.monotonic() - bas < sinir:
        time.sleep(0.25)
        for h in see.diyaloglar():
            if h in goruldu or p.metin(h) == baslik:
                continue
            p.ekrandan_al(h)
            yazi = p.mesaj_kutusu_metni(h) or " / ".join(
                p.kontrol_metni(c) for c in p.cocuklar(h) if p.sinif(c) == "Static" and p.kontrol_metni(c))
            mesajlar.append(f"[{p.metin(h)}] {yazi}")
            log(f"  SEE mesajı: {yazi}")
            secim = _dugme(h, "OK", "Yes", "Evet", "Tamam")
            if secim:
                p.u32.PostMessageW(secim, p.BM_CLICK, 0, 0)
            else:
                goruldu.add(h)
        if disa and dosya.exists():
            boyut = dosya.stat().st_size
            durgun = durgun + 1 if boyut == son_boyut and boyut > 0 else 0
            son_boyut = boyut
        if p.u32.IsWindow(dlg) and p.u32.IsWindowVisible(dlg):
            hazir = (durgun >= 12 if disa else bool(mesajlar)) and time.monotonic() - bas > 2
            dg = _dugme(dlg, eylem)
            if hazir and dg and p.u32.IsWindowEnabled(dg) and time.monotonic() - son_kapat > 10:
                son_kapat = time.monotonic()
                kapat = _dugme(dlg, "Close", "Cancel", "Kapat")
                if kapat:
                    p.u32.PostMessageW(kapat, p.BM_CLICK, 0, 0)
    t.join(10)
    if "h" in sonuc:
        raise OpenDataHatasi(f"SEE uzantı komutu başarısız: {sonuc['h']}")
    if t.is_alive():
        raise OpenDataHatasi(f"'{baslik}' {sinir:.0f} sn'de bitmedi.")
    return mesajlar


p.u32.IsWindowEnabled.argtypes = [p.wt.HWND]


def _dugme(dlg: int, *adlar: str) -> int | None:
    for c in p.cocuklar(dlg):
        if p.sinif(c) == "Button" and p.kontrol_metni(c).replace("&", "") in adlar:
            return c
    return None


def disa_aktar(dosya: Path, listeler: list[int], log: Log = print) -> Veri:
    dosya = Path(dosya).resolve()  # SEE'nin çalışma klasörü farklı: göreli yol başka yere yazılır
    kok = _kok() + r"\Export"
    ayar = {a: 0 for a in _degerler(kok) if a.isdigit()}
    ayar.update({str(lid): 1 for lid in listeler})
    _ayarla(kok, ayar)
    dosya.parent.mkdir(parents=True, exist_ok=True)
    dosya.unlink(missing_ok=True)
    log(f"Open Data: {', '.join(LISTELER[lid][0] for lid in listeler if lid in LISTELER)} dışa aktarılıyor…")
    _calistir("DBListsToExcel", DISA_BASLIK, dosya, "Export", True, log)
    if not dosya.exists():
        raise OpenDataHatasi("Dışa aktarma dosyası oluşmadı.")
    return oku(dosya)


def ice_aktar(dosya: Path, secim: dict[int, set[str]], log: Log = print) -> list[str]:
    """secim: {liste_id: {alan, ...}} — yalnız bu listeler/sütunlar içe aktarılır."""
    kok = _kok() + r"\Import"
    for l in _alt_anahtarlar(kok):
        if not l.isdigit():
            continue
        yol = kok + "\\" + l
        degerler = {ad: 0 for ad in _degerler(yol)}
        if int(l) in secim:
            degerler["0"] = 1
            for alan in secim[int(l)]:
                degerler[str(alan)] = 1
        _ayarla(yol, degerler)
    for l, alanlar in secim.items():  # anahtarı hiç oluşmamış listeler
        if str(l) not in _alt_anahtarlar(kok):
            _ayarla(kok + "\\" + str(l), {"0": 1, **{a: 1 for a in alanlar}})
    log("Open Data: değişiklikler SEE'ye aktarılıyor…")
    return _calistir("DBListsFromExcel", ICE_BASLIK, Path(dosya).resolve(), "Import", False, log)


def uygula(degisiklikler: list[Degisiklik], calisma: Path, log: Log = print) -> tuple[list[DegisiklikSonucu], Veri, Veri]:
    """Dışa aktar -> değiştir -> içe aktar -> tekrar dışa aktar ve doğrula. Döner: (sonuçlar, önce, sonra)."""
    listeler = sorted({d.liste_id for d in degisiklikler})
    once = disa_aktar(calisma / "opendata_once.xls", listeler, log)
    degisen, sonuclar = degisiklikleri_hazirla(once, degisiklikler)
    if not degisen:
        return sonuclar, once, once
    dosya = ice_aktarma_dosyasi_yaz(once, degisen, calisma / "opendata_ice.xls")
    secim: dict[int, set[str]] = {}
    for r in sonuclar:
        if not r.hata and r.satir_sayisi:
            secim.setdefault(r.d.liste_id, set()).add(r.d.alan)
    ice_aktar(dosya, secim, log)
    sonra = disa_aktar(calisma / "opendata_sonra.xls", listeler, log)
    dogrula(sonuclar, once, sonra)
    return sonuclar, once, sonra


def dogrula(sonuclar: list[DegisiklikSonucu], once: Veri, sonra: Veri) -> None:
    """Her değişikliğin yeni değerle sonra-listesinde göründüğünü denetler; görünmüyorsa hata yazar.
    Eşleşme alanı değiştirilen alansa (ör. ad değişikliği) yeni değerle aranır."""
    for r in sonuclar:
        if r.hata or not r.satir_sayisi:
            continue
        t = sonra.liste(r.d.liste_id)
        if t is None:
            r.hata = "doğrulama: liste tekrar okunamadı"
            continue
        eslesme = dict(r.d.eslesme)
        if r.d.alan in eslesme:
            eslesme[r.d.alan] = r.d.yeni
        bulunan = [s for s in t.satirlar if all(t.deger(s, a) == str(b) for a, b in eslesme.items())]
        tutan = [s for s in bulunan if t.deger(s, r.d.alan) == r.d.yeni]
        if not tutan:
            r.hata = "SEE değişikliği uygulamadı (tekrar dışa aktarmada yeni değer yok)"
        elif len(tutan) < r.satir_sayisi:
            r.hata = f"yalnız {len(tutan)}/{r.satir_sayisi} satırda uygulandı"
