"""Üretilmiş liste sayfaları (Malzeme Listesi gibi): SEE bunları kendiliğinden yenilemez.

Bileşen açıklaması değişince liste sayfasında eskisi kalır; oradaki yazılar serbest yazı olmadığından Bul/Değiştir de
tutmaz. Burada SEE'nin kendi "Oluştur" (Generate) komutu yalnız o liste türü için çalıştırılır, sonuç PDF'ten denetlenir ve
yalnız sağlamsa kaydedilir. Bozuksa proje KAYDEDİLMEDEN kapatılıp geri alınır (27 Ara 2026: şablonu açılamayan bir liste
"ERROR in Page Template" ile bomboş üretildi).

Ağaçtaki "Sipariş / İmalat Listeleri" (Graphical Lists) düğümünün penceresi yalnız türlerin sırasını okumak için açılır:
oradan üretmek işaretsiz türleri de üretiyor (20 sayfalık proje 58 sayfa oldu)."""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import kopru as see_kopru
from . import pencere as p

KOMUT_TURLER = 32781  # Graphical Lists düğümü > Generate: tür seçme penceresi
KOMUT_URET = 32779  # tek liste düğümü > Generate: yalnız o tür, penceresiz
CALISMA_ALANI = 19384  # "Çalışma Alanı" (Workspace) bölmesi
WM_KEYDOWN, WM_KEYUP = 0x100, 0x101
SOL, YUKARI, SAG, ASAGI, SON = 0x25, 0x26, 0x27, 0x28, 0x23
ELLE = ("yeni projeyi SEE'de açın, soldaki ağaçta 'Sipariş / İmalat Listeleri' (Graphical Lists) altında o listeye sağ "
        "tıklayıp 'Oluştur' (Generate) deyin, sonucu kontrol edip PDF'i yeniden basın")


class ListeHatasi(RuntimeError):
    pass


# ---- PDF denetimi --------------------------------------------------------------------------------------------
def _sade(x: str) -> str:
    return " ".join(x.split())


def pdf_turleri(d, belgeler: list[str] | None = None) -> dict[int, str]:
    """SEE'nin bastığı PDF'te sayfa no -> belge türü. `belgeler`: SEE'nin belge listesindeki türler (sayfa sırasıyla); PDF'e
    her sayfa basılmadıysa (deneme lisansı) sıra tutmaz, içindekiler bölümünün ilk düzeyi kullanılır."""
    if belgeler and len(belgeler) == len(d):
        return dict(enumerate(belgeler, 1))
    basliklar = [(ad.strip(), s) for duzey, ad, s in d.get_toc() if duzey == 1 and s > 0]
    turler = {}
    for (ad, bas), son in zip(basliklar, [s for _, s in basliklar[1:]] + [len(d) + 1]):
        turler.update({n: ad for n in range(bas, son)})
    return turler


def eski_sayfalar(pdf: Path, degisen: list[tuple[str, str]], belgeler: list[str] | None = None) -> dict[int, str]:
    """Değiştirilen açıklamaların eski hâlinin yeni PDF'te durduğu sayfalar: {sayfa no: belge türü ya da ""}."""
    import pymupdf

    aranan = {_sade(e) for e, y in degisen if len(_sade(e)) >= 5 and _sade(e) not in _sade(y)}
    if not aranan:
        return {}
    with pymupdf.open(str(pdf)) as d:
        turler = pdf_turleri(d, belgeler)
        return {n: turler.get(n, "") for n, s in enumerate(d, 1) if any(a in _sade(s.get_text()) for a in aranan)}


def eski_yazi_uyarisi(kalan: dict[int, str]) -> str:
    if not kalan:
        return ""
    yer = ", ".join(f"{n} ({t})" if t else str(n) for n, t in list(kalan.items())[:12]) + (" ..." if len(kalan) > 12 else "")
    return (f"Değiştirilen açıklamaların eski hâli yeni PDF'in şu sayfalarında duruyor: {yer}. Bunlar Malzeme Listesi gibi "
            f"üretilmiş liste sayfalarıysa: {ELLE}.")


def pdf_ozeti(pdf: Path, belgeler: list[str] | None = None) -> dict[str, list[int]]:
    """Belge türü -> sayfalarının yazı uzunlukları."""
    import pymupdf

    ozet: dict[str, list[int]] = {}
    with pymupdf.open(str(pdf)) as d:
        turler = pdf_turleri(d, belgeler)
        for n, s in enumerate(d, 1):
            ozet.setdefault(turler.get(n, ""), []).append(len(_sade(s.get_text())))
    return ozet


def sonuc_kusuru(tur: str, once: dict[str, list[int]], sonra: dict[str, list[int]], eski_kaldi: bool) -> str:
    """Yeniden üretilen listenin PDF'i önceki PDF ile karşılaştırılır. Boş döner: sağlam."""
    if not sonra.get(tur):
        return "liste sayfası oluşmadı"
    if min(sonra[tur]) < 0.5 * min(once[tur]) or sum(sonra[tur]) < 0.5 * sum(once[tur]):
        return "SEE listeyi boş ya da eksik oluşturdu"
    if {t: len(s) for t, s in once.items() if t != tur} != {t: len(s) for t, s in sonra.items() if t != tur}:
        return "başka sayfalar da değişti"
    return "eski açıklamalar yine duruyor" if eski_kaldi else ""


# ---- SEE -----------------------------------------------------------------------------------------------------
_TURLERI_OKU = r"""
[Console]::OutputEncoding=[Text.Encoding]::UTF8;Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$A=[Windows.Automation.AutomationElement];$T=[Windows.Automation.TreeScope];$e=$A::FromHandle([IntPtr]PENCERE)
function Bul($k){$e.FindFirst($T::Descendants,(New-Object Windows.Automation.PropertyCondition($A::AutomationIdProperty,$k)))}
$satir=New-Object Windows.Automation.PropertyCondition($A::ControlTypeProperty,[Windows.Automation.ControlType]::DataItem)
$g=Bul 'grdEqControl';$kay=$g.GetCurrentPattern([Windows.Automation.ScrollPattern]::Pattern);$adlar=@()
for($n=0;$n -lt 15;$n++){
 foreach($r in $g.FindAll($T::Descendants,$satir)){
  $h=$r.FindAll($T::Children,[Windows.Automation.Condition]::TrueCondition)
  $v=$h[1].GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value
  if($adlar -cnotcontains $v){$adlar+=$v}}
 $y=$kay.Current.VerticalScrollPercent
 if($y -lt 0 -or $y -ge 99.9){break}
 $kay.Scroll([Windows.Automation.ScrollAmount]::NoAmount,[Windows.Automation.ScrollAmount]::LargeIncrement);Start-Sleep -m 150}
$adlar|%{"TUR:$_"}
(Bul 'PART_CloseButton').GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
"""


def _pencereler(m) -> set[int]:
    return {h for h in p.ust_pencereler(m.see.pid) if "Shadow" not in p.sinif(h)}


def _agac(m) -> int:
    for c in p.cocuklar(m.see.ana):
        if p.u32.GetDlgCtrlID(c) == CALISMA_ALANI:
            for a in p.cocuklar(c):
                if p.sinif(a).startswith("AfxWnd"):
                    return a
    raise ListeHatasi("SEE'nin Çalışma Alanı ağacı bulunamadı")


def _tus(h: int, vk: int, n: int = 1) -> None:
    for _ in range(n):
        p.u32.PostMessageW(h, WM_KEYDOWN, vk, 0)
        p.u32.PostMessageW(h, WM_KEYUP, vk, 0)
        time.sleep(0.08)


def _turler_penceresi(m, sure: float) -> int:
    once = _pencereler(m)
    m.see.komut(KOMUT_TURLER)
    bitis = time.monotonic() + sure
    while time.monotonic() < bitis:
        yeni = [h for h in _pencereler(m) - once if p.sinif(h).startswith("HwndWrapper")]
        if yeni:
            time.sleep(0.8)
            return yeni[0]
        time.sleep(0.2)
    return 0


def _tur_sirasi(m) -> tuple[int, bool, list[str]]:
    """Ağaçta listeler düğümünü seçer. Döner: (ağaç, düğüm açık mı, türlerin adları ağaçtaki sırayla)."""
    agac = _agac(m)
    _tus(agac, SON)  # en sondaki düğüm (Veritabanı); üstündeki, listeler düğümü ya da açıksa onun son çocuğudur
    _tus(agac, YUKARI)
    time.sleep(0.3)
    acik = False
    h = _turler_penceresi(m, 6)
    if not h:
        _tus(agac, SOL)
        time.sleep(0.3)
        acik = True
        h = _turler_penceresi(m, 6)
    if not h:
        raise ListeHatasi("SEE ağacında listeler düğümü bulunamadı")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", _TURLERI_OKU.replace("PENCERE", str(int(h)))],
                           capture_output=True, timeout=45, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        adlar = [s[4:].strip() for s in r.stdout.decode("utf-8", "replace").splitlines() if s.startswith("TUR:")]
    except (OSError, subprocess.SubprocessError):
        adlar = []
    bitis = time.monotonic() + 5
    while p.u32.IsWindow(h) and time.monotonic() < bitis:
        time.sleep(0.2)
    if p.u32.IsWindow(h):
        p.u32.PostMessageW(h, 0x10, 0, 0)  # WM_CLOSE
        time.sleep(0.5)
    if not adlar or p.u32.IsWindow(h):
        raise ListeHatasi("SEE'nin liste türleri okunamadı")
    return agac, acik, adlar


def turler(m) -> list[str]:
    m._goster()
    return _tur_sirasi(m)[2]


def _uret(m, tur: str, sure: float = 300) -> list[str]:
    """Yalnız `tur` listesini üretir. Döner: SEE'nin gösterdiği iletiler."""
    m.sayfa_ac(m.sayfalar[0])
    m._goster()
    agac, acik, adlar = _tur_sirasi(m)
    if tur not in adlar:
        raise ListeHatasi(f"“{tur}” SEE'nin liste türleri arasında yok")
    if not acik:
        _tus(agac, SAG)
        time.sleep(0.5)
    _tus(agac, ASAGI, adlar.index(tur) + 1)
    time.sleep(0.3)
    once = _pencereler(m)
    iletiler: list[str] = []
    m.see.komut(KOMUT_URET)
    bitis, sakin = time.monotonic() + sure, time.monotonic()
    while time.monotonic() - sakin < 5:
        if time.monotonic() > bitis:
            raise ListeHatasi("SEE listeyi oluşturmayı bitirmedi")
        time.sleep(0.25)
        yeni = [h for h in _pencereler(m) - once if p.sinif(h) == "#32770"]
        for h in yeni:
            iletiler.append(_sade(p.mesaj_kutusu_metni(h) or p.metin(h)))
            if len(iletiler) > 40:
                raise ListeHatasi("SEE art arda ileti gösteriyor: " + iletiler[0])
            if p.u32.GetDlgItem(h, 2) and p.u32.GetDlgItem(h, 1):
                p.dugme(h, 2)  # seçim penceresi: başka tür üretilmesin
            else:
                p.onayla(h)
            time.sleep(0.4)
        if yeni or not p.yanit_veriyor(m.see.ana):
            sakin = time.monotonic()
    return iletiler


def _kaydetmeden_kapat(m) -> None:
    """Aracın kendi kopyasını kaydetmeden kapatır (kullanıcının projesi değil): "kaydedilsin mi" sorusuna Hayır (7)."""
    hata: list[Exception] = []

    def calis():
        try:
            see_kopru.komut("kapat", zaman_asimi=60)
        except Exception as e:  # noqa: BLE001
            hata.append(e)

    once = set(m.see.diyaloglar())
    t = threading.Thread(target=calis, daemon=True)
    t.start()
    while t.is_alive():
        t.join(0.3)
        for h in m.see.diyaloglar():
            if h not in once and p.u32.GetDlgItem(h, 7):
                p.dugme(h, 7)
                time.sleep(0.5)
    if hata:
        raise ListeHatasi(f"proje kapatılamadı: {hata[0]}")


def _iz(yol: Path) -> str:
    return hashlib.md5(yol.read_bytes()).hexdigest()


def yenile(m, sep: Path, pdf: Path, degisen: list[tuple[str, str]], calisma: Path, log=print) -> list[tuple[bool, str]]:
    """Açık ve kaydedilmiş `sep`te eski açıklaması kalan liste türlerini yeniden üretir. `pdf`: son basılan; sonuç sağlamsa
    yenisiyle değişir. Döner: [(başarılı mı, açıklama)]. Dönüşte proje açık ve kaydedilmiş haldedir."""
    kalan = eski_sayfalar(pdf, degisen, [s.tur for s in m.sayfalar])
    adaylar = list(dict.fromkeys(t for t in kalan.values() if t))
    if not adaylar:
        return []
    log("Eski açıklamanın kaldığı liste sayfaları denetleniyor...")
    try:
        bilinen = turler(m)
    except (ListeHatasi, RuntimeError) as e:
        log(f"  (liste türleri okunamadı: {e})")
        return []
    finally:
        m.gizle()
    sonuc: list[tuple[bool, str]] = []
    for tur in [t for t in adaylar if t in bilinen]:
        log(f"  “{tur}” SEE'de yeniden oluşturuluyor...")
        once = {s.kimlik: s for s in m.sayfalar}
        onceki_ozet = pdf_ozeti(pdf, [s.tur for s in m.sayfalar])
        yedek, deneme = calisma / "liste-oncesi.sep", calisma / "liste-deneme.pdf"
        shutil.copy2(sep, yedek)
        try:
            iletiler = _uret(m, tur)
            m.gizle()
            m.sayfalari_oku()
            diger = [k for k, s in once.items() if s.tur != tur]
            if [s.kimlik for s in m.sayfalar if s.tur != tur] != diger:
                kusur = "başka sayfalar da değişti"
            elif any(s.baslik for s in once.values() if s.tur == tur) and not any(s.baslik for s in m.sayfalar if s.tur == tur):
                kusur = "liste sayfalarının başlıkları kayboldu"
            else:
                m.pdf_aktar(deneme)
                belgeler = [s.tur for s in m.sayfalar]
                kusur = sonuc_kusuru(tur, onceki_ozet, pdf_ozeti(deneme, belgeler),
                                     tur in eski_sayfalar(deneme, degisen, belgeler).values())
            if kusur and iletiler:
                kusur += f" (SEE: “{iletiler[0]}”)"
        except Exception as e:  # noqa: BLE001 — ne olursa olsun geri alınır
            kusur = str(e)
        if not kusur:
            m.kaydet()
            shutil.copy2(deneme, pdf)
            n = sum(s.tur == tur for s in m.sayfalar)
            sonuc.append((True, f"“{tur}” yeni açıklamalarla yeniden oluşturuldu ({n} sayfa)."))
            continue
        log(f"  “{tur}” geri alınıyor: {kusur}")
        _kaydetmeden_kapat(m)
        if _iz(sep) != _iz(yedek):
            shutil.copy2(yedek, sep)
        m.proje_ac(sep)
        m.sayfalari_oku()
        sonuc.append((False, f"“{tur}” kendiliğinden yenilenemedi, eski hâliyle bırakıldı: {kusur}. Elle: {ELLE}."))
    return sonuc
