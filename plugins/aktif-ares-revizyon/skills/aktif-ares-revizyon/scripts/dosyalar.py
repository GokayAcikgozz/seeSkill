"""Kullanıcının bilgisayarındaki çizim dosyaları: adıyla bulma, daha önce hazırlanmış revizyonlar, yeni revizyonun adı.

Yapay zekâ klasörde bulduğu eski revizyonu "bu zaten var" diye iş yapmadan sunabiliyordu; iş başlamadan kullanıcıya sorulur:
asıl çizimden baştan mı, var olanın üstüne mi."""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

_KOD = re.compile(r"(?<![A-Za-z0-9])(\d{1,2})([TLF])(?![A-Za-z0-9])")  # 0T, 7L, 7F
_KOPYA = re.compile(r"\s*\(\d+\)$")  # indirme kopyası: "... (1)"
CIZIM = (".dwg", ".dxf")


def _kodsuz(stem: str) -> tuple[str, tuple[int, int]]:
    """Dosya adının revizyon kodu ve "(1)" atılmış hâli + revizyon sırası (kod yoksa (-1, -1))."""
    ad = _KOPYA.sub("", stem)
    kodlar = list(_KOD.finditer(ad))
    sira = (-1, -1)
    if kodlar:
        k = kodlar[-1]
        ad, sira = ad[:k.start()] + " " + ad[k.end():], (int(k.group(1)), "TLF".index(k.group(2)))
    return re.sub(r"[\W_]+", " ", ad).strip().casefold(), sira


def uretilenler(kayit: Path | None) -> set[str]:
    """Bu aracın daha önce yazdığı dosyalar (kayit: uretilen.json)."""
    try:
        return {str(y).casefold() for y in json.loads(Path(kayit).read_text(encoding="utf-8"))} if kayit else set()
    except (OSError, ValueError, TypeError):
        return set()


def uretilenlere_ekle(kayit: Path | None, yollar: list[Path]) -> None:
    if not kayit:
        return
    try:
        eski = json.loads(kayit.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        eski = []
    kayit.parent.mkdir(parents=True, exist_ok=True)
    kayit.write_text(json.dumps(list(dict.fromkeys(eski + [str(y) for y in yollar]))[-500:], ensure_ascii=False, indent=0),
                     encoding="utf-8")


def onceki_revizyonlar(cizim: Path, kayit: Path | None = None) -> list[Path]:
    """`cizim`den sonra hazırlanmış görünen aynı projenin çizimleri (aynı klasör), en yenisi önce."""
    cizim = Path(cizim).resolve()
    ad, sira = _kodsuz(cizim.stem)
    uretilen = uretilenler(kayit)
    bulunan = []
    for x in cizim.parent.iterdir():
        if x.suffix.lower() not in CIZIM or not x.is_file() or x.name.casefold() == cizim.name.casefold():
            continue
        x_ad, x_sira = _kodsuz(x.stem)
        if x_ad == ad and (x_sira > sira or (x_sira == sira and str(x).casefold() in uretilen
                                             and str(cizim).casefold() not in uretilen)):
            bulunan.append(x)
    return sorted(bulunan, key=lambda x: x.stat().st_mtime, reverse=True)


def soru(cizim: Path, bulunan: list[Path]) -> str:
    liste = "\n".join(f"- {x.name} ({datetime.fromtimestamp(x.stat().st_mtime):%d.%m.%Y %H:%M})" for x in bulunan[:6])
    return (f"İŞ BAŞLAMADI: ÖNCE KULLANICIYA SOR.\n{cizim.name} çiziminin yanında daha önce hazırlanmış revizyon var:\n{liste}\n\n"
            "Bu dosyaları istenen işin sonucu diye VERME; istenen değişikliklerin içinde olduğunu varsayma. Kullanıcıya şunu sor "
            "ve cevabını bekle:\n"
            f"“Bu projenin daha önce hazırlanmış revizyonu var: {bulunan[0].name}. Yine de {cizim.name} dosyasından baştan "
            "yapayım mı, yoksa var olan revizyonun üstüne mi devam edeyim?”\n"
            "- Baştan: aynı komutu bastan=true (komut satırında --bastan) ile yeniden çalıştır; yeni dosya yazılır, eskisi silinmez.\n"
            f"- Üstüne: çizim olarak {bulunan[0]} dosyasını ver.\n"
            "Kullanıcı bu sohbette zaten baştan / yeniden / sıfırdan yapılmasını istediyse sorma, bastan=true ile devam et.")


# ---- adıyla bulma (kullanıcı dosyayı sohbete eklediğinde araç yolunu bilmez) ------------------------------------
_ATLA = {"windows", "program files", "program files (x86)", "programdata", "$recycle.bin", "appdata", "node_modules", ".git",
         "system volume information", "recovery", "perflogs", "intel"}


def _aranacak_klasorler() -> list[tuple[Path, int]]:
    """(klasör, derinlik): Masaüstü, Belgeler, İndirilenler (taşınmış olsa da), OneDrive, C:'nin ve ağ sürücülerinin üstü."""
    klasorler: list[tuple[Path, int]] = []
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as a:
                for ad in ("{374DE290-123F-4565-9164-39C4925E467B}", "Desktop", "Personal"):
                    try:
                        klasorler.append((Path(os.path.expandvars(winreg.QueryValueEx(a, ad)[0])), 5))
                    except OSError:
                        pass
        except OSError:
            pass
    ev = Path.home()
    klasorler += [(ev / ad, 5) for ad in ("Downloads", "Desktop", "Documents")]
    klasorler += [(Path(os.environ[a]), 5) for a in ("OneDrive", "OneDriveCommercial") if os.environ.get(a)]
    if os.name == "nt":
        klasorler += [(Path(f"{h}:\\"), 3) for h in "CDEFGHIJKLMNOPQRSTUVWXYZ"]
    return klasorler


def adiyla_bul(ad: str, klasorler: list[tuple[Path, int]] | None = None, sure: float = 20.0) -> list[Path]:
    """Dosyayı adıyla arar: önce birebir ad, yoksa indirme kopyası eki "(1)" dışında aynı ad. En yeni önce; en çok `sure` sn."""
    bitis = time.monotonic() + sure
    hedef = Path(ad).name.casefold()
    uzanti = Path(hedef).suffix
    yalin = _KOPYA.sub("", Path(hedef).stem)
    tam, benzer, gezilen = [], [], set()
    for kok, derinlik in klasorler if klasorler is not None else _aranacak_klasorler():
        yigin = [(str(kok), derinlik)]
        while yigin and time.monotonic() < bitis:
            klasor, kalan = yigin.pop()
            anahtar = os.path.normcase(os.path.abspath(klasor))
            if (anahtar, kalan) in gezilen:
                continue
            gezilen.add((anahtar, kalan))
            try:
                with os.scandir(klasor) as girdiler:
                    for g in girdiler:
                        k = g.name.casefold()
                        if g.is_dir(follow_symlinks=False):
                            if kalan > 1 and k not in _ATLA and not k.startswith("."):
                                yigin.append((g.path, kalan - 1))
                        elif k == hedef:
                            tam.append(Path(g.path))
                        elif k.endswith(uzanti) and _KOPYA.sub("", k[:len(k) - len(uzanti)]) == yalin:
                            benzer.append(Path(g.path))
            except OSError:
                continue
        if tam:
            break
    essiz = {os.path.normcase(str(y)): y for y in (tam or benzer)}
    return sorted(essiz.values(), key=lambda y: y.stat().st_mtime, reverse=True)


# ---- yeni revizyonun adı -----------------------------------------------------------------------------------------
def yeni_ad(stem: str, kod: str, eski_kod: str = "") -> str:
    """'03-1 - 7L - Firma (1)' + 7F -> '03-1 - 7F - Firma'. Adda kod yoksa sona ' - 7F' eklenir."""
    ad = _KOPYA.sub("", stem)
    eslesen = list(_KOD.finditer(ad))
    k = next((m for m in reversed(eslesen) if m.group(0) == eski_kod), eslesen[-1] if eslesen else None)
    return ad[:k.start()] + kod + ad[k.end():] if k else f"{ad} - {kod}"


def _yazilabilir(yol: Path, bizim: set[str]) -> bool:
    if not yol.exists():
        return True
    if str(yol).casefold() not in bizim:
        return False
    if yol.is_dir():
        return True
    try:  # başka programda açıksa (PDF okuyucu, ARES) üstüne yazılamaz
        with open(yol, "r+b"):
            return True
    except OSError:
        return False


def bos_ad(klasor: Path, ad: str, ekler: list[str], bizim: set[str], sinir: int = 240) -> str:
    """Klasörde `ekler`in hiçbiri başkasının dosyasıyla çakışmayan ad: ad, 'ad (2)', ... Bu işin kendi çıktısının üstüne yazılır."""
    fazla = len(str(klasor / ad)) + max(map(len, ekler)) + 5 - sinir
    if fazla > 0:
        ad = ad[:max(12, len(ad) - fazla)].rstrip(" .-")
    for n in range(1, 200):
        aday = ad if n == 1 else f"{ad} ({n})"
        if all(_yazilabilir(klasor / (aday + e), bizim) for e in ekler):
            return aday
    raise OSError(f"{klasor} klasöründe '{ad}' için boş ad bulunamadı.")
