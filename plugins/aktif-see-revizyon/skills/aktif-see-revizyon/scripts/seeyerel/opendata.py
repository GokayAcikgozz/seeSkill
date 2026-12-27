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
- Dosyadaki sayfaların sırası Internal Data'dakiyle aynı olmalı; değilse SEE sırası tutmayan listeleri SESSİZCE atlar
  (27 Ara 2026).
- Damar düzeyindeki alanlar (damar rengi 160220, damar kesiti 160230) içe aktarılmaz; kablo özellik penceresi gerekir.
"""
from __future__ import annotations

import re
import threading
import time
import winreg
from pathlib import Path
from typing import Callable

from . import kopru as see_kopru
from . import pencere as p

Log = Callable[[str], None]

# Open Data uzantısının lisans uyarısı (İngilizce SEE: "not licenced version"; Türkçe SEE: "Lisanslı olmayan sürüm")
LISANS_UYARISI = re.compile(r"licen[cs]|lisans", re.I)

import seemotor.opendata as sm  # noqa: E402 — dosya biçimi ve değişiklik kuralları skill'in motorunda (SEE'siz) tanımlı
from seemotor.opendata import LISTELER, Degisiklik, DegisiklikSonucu, Veri, ice_aktarma_dosyasi_yaz  # noqa: E402


class OpenDataHatasi(RuntimeError):
    pass


def oku(dosya: Path) -> Veri:
    try:
        return sm.oku(dosya)
    except sm.OpenDataHatasi as e:
        raise OpenDataHatasi(str(e)) from None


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
DOSYA_ALANI, AYARLAR, EYLEM, KAPAT = 1021, 1029, 1, 2  # denetim kimlikleri; eylem = Export/Import (Türkçe SEE: Ver/Al)
AD = {True: "dışa aktarma (Export Database Lists To Excel / Veritabanı listelerini Excel'e Ver)",
      False: "içe aktarma (Import Data From Excel To Database Lists / Excel'den Veritabanı listelerine veri al)"}


def _od_penceresi(h: int, disa: bool) -> bool:
    """Open Data'nın dışa (ya da içe) aktarma penceresi mi. İkisi aynı denetimleri taşır; "Settings" (1029) yalnız içe
    aktarmada vardır. Başlık SEE'nin arayüz diline göre değiştiği için kullanılmaz."""
    return p.denetimli(h, DOSYA_ALANI, 1022, 1025, 1026, 1028, EYLEM, KAPAT) and p.denetimli(h, AYARLAR) != disa


def _yazi(h: int) -> str:
    yazi = p.mesaj_kutusu_metni(h) or " / ".join(
        p.kontrol_metni(c) for c in p.cocuklar(h) if p.sinif(c) == "Static" and p.kontrol_metni(c))
    return " ".join(f"[{p.metin(h)}] {yazi}".split())[:300]


def _calistir(komut_adi: str, dosya: Path, disa: bool, log: Log, sinir: float = 900) -> list[str]:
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
        for _ in range(10):  # pencere görünür olduğu anda denetimleri henüz oluşmamış olabilir
            if _od_penceresi(h, disa):
                dlg = h
                break
            time.sleep(0.05)
        if dlg:
            break
        goruldu0.add(h)
        # Open Data lisanslı değilse uzantı diyalog yerine uyarı verir ("You are using not licenced version of the extension")
        beklenmeyen.append(_yazi(h))
        log(f"  SEE penceresi: {beklenmeyen[-1]}")
        if LISANS_UYARISI.search(beklenmeyen[-1]):
            p.onayla(h)
            t.join(10)
            raise OpenDataHatasi("Bu bilgisayardaki SEE lisansında Open Data modülü yok (SEE: “" + beklenmeyen[-1]
                                 + "”). Program proje listelerini Open Data ile okur; Open Data lisanslı bir SEE gerekir.")
    if not dlg:
        if t.is_alive() and not beklenmeyen:  # uzantı hiç pencere açmadan takıldı: SEE'nin ana penceresine bağlı uyarı var mı
            beklenmeyen = [_yazi(h) for h in see.diyaloglar() if h not in once]
        raise OpenDataHatasi(f"Open Data {AD[disa]} penceresi açılmadı"
                             + (f"; SEE şunu gösterdi: {' / '.join(beklenmeyen)}" if beklenmeyen else "")
                             + (f" (SEE: {sonuc['h']})" if "h" in sonuc else "") + ".")
    iptal = p.kontrol_metni(p.u32.GetDlgItem(dlg, KAPAT))  # SEE'nin dilindeki "Cancel"
    p.yaz(dlg, DOSYA_ALANI, str(dosya))
    p.dugme(dlg, EYLEM)
    bas = time.monotonic()
    son_boyut, durgun, mesajlar, son_kapat = -1, 0, [], 0.0
    goruldu = {dlg} | once
    while t.is_alive() and time.monotonic() - bas < sinir:
        time.sleep(0.25)
        for h in see.diyaloglar():
            if h in goruldu or _od_penceresi(h, disa):
                continue
            p.ekrandan_al(h)
            mesajlar.append(_yazi(h))
            log(f"  SEE mesajı: {mesajlar[-1]}")
            if not p.onayla(h, iptal):
                goruldu.add(h)
        if disa and dosya.exists():
            boyut = dosya.stat().st_size
            durgun = durgun + 1 if boyut == son_boyut and boyut > 0 else 0
            son_boyut = boyut
        if p.u32.IsWindow(dlg) and p.u32.IsWindowVisible(dlg):
            hazir = (durgun >= 12 if disa else bool(mesajlar)) and time.monotonic() - bas > 2
            dg = p.u32.GetDlgItem(dlg, EYLEM)
            if hazir and dg and p.u32.IsWindowEnabled(dg) and time.monotonic() - son_kapat > 10:
                son_kapat = time.monotonic()
                p.dugme(dlg, KAPAT)
    t.join(10)
    if "h" in sonuc:
        raise OpenDataHatasi(f"SEE uzantı komutu başarısız: {sonuc['h']}")
    if t.is_alive():
        raise OpenDataHatasi(f"Open Data {AD[disa]} {sinir:.0f} sn'de bitmedi.")
    return mesajlar


def disa_aktar(dosya: Path, listeler: list[int], log: Log = print) -> Veri:
    dosya = Path(dosya).resolve()  # SEE'nin çalışma klasörü farklı: göreli yol başka yere yazılır
    kok = _kok() + r"\Export"
    ayar = {a: 0 for a in _degerler(kok) if a.isdigit()}
    ayar.update({str(lid): 1 for lid in listeler})
    _ayarla(kok, ayar)
    dosya.parent.mkdir(parents=True, exist_ok=True)
    dosya.unlink(missing_ok=True)
    log(f"Open Data: {', '.join(LISTELER[lid][0] for lid in listeler if lid in LISTELER)} dışa aktarılıyor…")
    _calistir("DBListsToExcel", dosya, True, log)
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
    return _calistir("DBListsFromExcel", Path(dosya).resolve(), False, log)


def uygula(degisiklikler: list[Degisiklik], calisma: Path, log: Log = print) -> tuple[list[DegisiklikSonucu], Veri, Veri]:
    """Dışa aktar -> değiştir -> içe aktar -> tekrar dışa aktar ve doğrula. Döner: (sonuçlar, önce, sonra)."""
    listeler = sorted({d.liste_id for d in degisiklikler})
    once = disa_aktar(calisma / "opendata_once.xls", listeler, log)
    degisen, sonuclar, _ = sm.degisiklikleri_hazirla(once, degisiklikler)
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
    kalan = [r for r in sonuclar if r.hata and r.satir_sayisi]
    if kalan and sum(len(a) for a in secim.values()) > 1:
        # Emniyet: SEE bir listeyi sessizce atladıysa her biri tek başına yeniden denenir
        log(f"  {len(kalan)} değişiklik SEE'de görünmedi; tek tek yeniden aktarılıyor…")
        for n, (lid, alan) in enumerate(sorted({(r.d.liste_id, r.d.alan) for r in kalan}), 2):
            degisen, _, _ = sm.degisiklikleri_hazirla(sonra, [r.d for r in kalan if (r.d.liste_id, r.d.alan) == (lid, alan)])
            if degisen:
                ice_aktar(ice_aktarma_dosyasi_yaz(sonra, degisen, calisma / f"opendata_ice{n}.xls"), {lid: {alan}}, log)
        sonra = disa_aktar(calisma / "opendata_sonra.xls", listeler, log)
        for r in kalan:
            r.hata = ""
        dogrula(kalan, once, sonra)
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
        tutan = [s for s in t.satirlar if sm.eslesir(t, s, {**eslesme, r.d.alan: r.d.yeni})]
        if not tutan:
            r.hata = "SEE değişikliği uygulamadı (tekrar dışa aktarmada yeni değer yok)"
        elif len(tutan) < r.satir_sayisi:
            r.hata = f"yalnız {len(tutan)}/{r.satir_sayisi} satırda uygulandı"
