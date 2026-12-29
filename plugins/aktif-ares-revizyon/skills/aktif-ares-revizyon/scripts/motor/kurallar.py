"""Kural defteri: personelin onayladığı, geçmiş düzeltmelerden çıkan genel kurallar.

Yapay zekâ modeli çağrılar arasında kendiliğinden öğrenmez; her istek sıfırdan başlar. Program bu eksiği kural defteriyle
kapatır: kurallar bir metin dosyasında tutulur (satır başına bir kural, '#' ile başlayanlar yorum) ve her AI isteğine
"şirket kuralları" olarak eklenir. Kurallar iki yerden okunur ve birleştirilir:
  1. exe'nin yanındaki kurallar.txt: şirket geneli, dağıtımla gelir (salt okunur sayılır)
  2. kullanıcının kural dosyası: varsayılan %APPDATA%\\RevizyonAsistani\\kurallar.txt; Ayarlar'dan başka bir yol
     (ör. ortak bir ağ klasörü) verilirse herkes aynı defteri paylaşır.
Yeni kurallar sadece personel onayıyla eklenir (düzeltme turundan sonra AI önerir, personel onaylar ya da Ayarlar'daki
Kurallar sekmesinde elle yazar). Çok uzayan ya da çelişen kurallar istemi şişirir; defter düzenli temizlenmelidir.
"""
from __future__ import annotations

from pathlib import Path

from . import ayarlar
from .yollar import kullanici_klasoru, uygulama_koku

DOSYA_ADI = "kurallar.txt"
EN_FAZLA_KURAL = 60  # istemde tutulacak en son kural sayısı
EN_FAZLA_KARAKTER = 8000


def ortak_dosya() -> Path:
    return uygulama_koku() / DOSYA_ADI


def kullanici_dosyasi(a: dict | None = None) -> Path:
    """Yazılabilir kural dosyası: Ayarlar'daki yol ya da kullanıcı klasöründeki varsayılan."""
    a = a or ayarlar.yukle()
    yol = (a.get("kurallar_dosyasi") or "").strip()
    return Path(yol) if yol else kullanici_klasoru() / DOSYA_ADI


def _satirlar(yol: Path) -> list[str]:
    try:
        ham = yol.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [s.strip().lstrip("-•* ").strip() for s in ham if s.strip() and not s.strip().startswith("#")]


def ortak_kurallar() -> list[str]:
    return _satirlar(ortak_dosya())


def oku(a: dict | None = None) -> list[str]:
    """Ortak ve kullanıcı kuralları, tekrarsız, ortaklar önce."""
    gorulen, sonuc = set(), []
    for yol in (ortak_dosya(), kullanici_dosyasi(a)):
        for s in _satirlar(yol):
            if s.lower() not in gorulen:
                gorulen.add(s.lower())
                sonuc.append(s)
    return sonuc


def istem_metni(a: dict | None = None) -> str:
    """AI sistem istemine eklenecek bölüm; kural yoksa boş."""
    k = oku(a)[-EN_FAZLA_KURAL:]
    while k and sum(len(s) for s in k) > EN_FAZLA_KARAKTER:
        k = k[1:]
    if not k:
        return ""
    return ("\n\nŞİRKET KURALLARI (personelin onayladığı, geçmiş düzeltmelerden çıkan kurallar; yukarıdaki genel "
            "kurallardan önceliklidir, notla açıkça çelişiyorsa notu uygula ve nedenini yaz):\n"
            + "\n".join(f"- {s}" for s in k) + "\n")


def kullanici_metni(a: dict | None = None) -> str:
    """Ayarlar'daki düzenleyici için: kullanıcı dosyasının ham metni."""
    try:
        return kullanici_dosyasi(a).read_text(encoding="utf-8")
    except OSError:
        return ""


def kaydet_metin(metin: str, a: dict | None = None) -> None:
    yol = kullanici_dosyasi(a)
    yol.parent.mkdir(parents=True, exist_ok=True)
    yol.write_text(metin.strip() + "\n" if metin.strip() else "", encoding="utf-8")


def ekle(yeni: list[str], a: dict | None = None) -> int:
    """Kuralları kullanıcı dosyasının sonuna ekler (zaten olanlar atlanır). Döner: eklenen sayısı."""
    mevcut = {s.lower() for s in oku(a)}
    eklenecek = []
    for s in yeni:
        s = " ".join(s.split())
        if s and s.lower() not in mevcut:
            mevcut.add(s.lower())
            eklenecek.append(s)
    if eklenecek:
        eski = kullanici_metni(a)
        kaydet_metin((eski.rstrip("\n") + "\n" if eski.strip() else "") + "\n".join(eklenecek), a)
    return len(eklenecek)
