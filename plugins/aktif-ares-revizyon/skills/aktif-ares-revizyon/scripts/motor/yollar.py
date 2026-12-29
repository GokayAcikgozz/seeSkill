"""Dosya yolları: geliştirme ortamında depo kökü, exe olarak çalışırken exe'nin klasörü."""
from __future__ import annotations

import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

PROJE_KOKU = Path(__file__).resolve().parent.parent
CIKTI_KLASOR_ADI = "Revizyon Asistanı çıktıları"


def exe_mi() -> bool:
    return getattr(sys, "frozen", False)


def uygulama_koku() -> Path:
    return Path(sys.executable).resolve().parent if exe_mi() else PROJE_KOKU


def oda_exe() -> Path:
    """ODA File Converter: ARESREV_ODA ("yok" = kullanma), bu aracın kurduğu kopya (%LOCALAPPDATA%\\AktifSkills\\oda) ya da
    sistem kurulumu."""
    secilen = os.environ.get("ARESREV_ODA", "")
    if secilen.lower() == "yok":
        raise FileNotFoundError("ODA File Converter kapalı (ARESREV_ODA=yok).")
    adaylar = [Path(secilen)] if secilen else []
    if os.environ.get("LOCALAPPDATA"):
        adaylar.append(Path(os.environ["LOCALAPPDATA"]) / "AktifSkills" / "oda" / "ODAFileConverter.exe")
    adaylar += [uygulama_koku() / "oda" / "ODAFileConverter.exe",
               PROJE_KOKU / "tools" / "oda" / "ODAFileConverter.exe"]
    for kok in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if kok and (Path(kok) / "ODA").is_dir():
            adaylar += sorted((Path(kok) / "ODA").glob("*/ODAFileConverter.exe"), reverse=True)
    for a in adaylar:
        if a.exists():
            return a
    raise FileNotFoundError(
        "ODA File Converter bulunamadı. Programın yanındaki 'oda' klasörü silinmiş olabilir; "
        "programı yeniden çıkarın ya da ODA File Converter'ı kurun.")


def kullanici_klasoru() -> Path:
    """Ayar ve hata kayıtları: %APPDATA%\\RevizyonAsistani."""
    kok = Path(os.environ.get("APPDATA") or Path.home())
    k = kok / "RevizyonAsistani"
    k.mkdir(parents=True, exist_ok=True)
    return k


def cikti_klasoru(girdi: Path, ek: str, kok: str | Path | None = None) -> Path:
    """Her çalıştırma boş, yeni bir klasöre yazar.

    Bu makinelerdeki Acronis fidye yazılımı koruması, art arda çok sayıda dosyanın
    üzerine yazan süreci hiçbir hata vermeden durduruyor (.RECOVERED dosyaları);
    bu yüzden var olan çıktıların üzerine asla yazılmaz.

    kok verilmezse girdi dosyasının yanındaki "Revizyon Asistanı çıktıları" klasörü
    kullanılır; oraya yazılamıyorsa Belgeler klasörü.
    """
    # Windows'ta yol 260 karakteri geçemez: klasör adında dosya adı kısaltılır, girdinin yanındaki klasör
    # zaten çok derinse Belgeler'e yazılır (içine uzun adlı DWG/PDF ve alt klasörler gelecek).
    ad = f"{girdi.stem[:40].rstrip(' .')}{ek}-{datetime.now():%Y%m%d-%H%M%S}"
    adaylar = [Path(kok)] if kok else [girdi.resolve().parent / CIKTI_KLASOR_ADI]
    adaylar.append(Path.home() / "Documents" / CIKTI_KLASOR_ADI)
    son_hata = None
    for a in adaylar:
        klasor = a / ad
        if len(str(klasor)) > YOL_SINIRI and a is not adaylar[-1]:
            son_hata = f"yol çok uzun ({len(str(klasor))} karakter)"
            continue
        try:
            klasor.mkdir(parents=True, exist_ok=False)
            return klasor
        except OSError as e:
            son_hata = e
    raise OSError(f"Çıktı klasörü oluşturulamadı: {son_hata}")


YOL_SINIRI = 200  # çıktı klasörü yolu en fazla; içindeki kesit/görsel yollarına ~40 karakter, DWG/PDF adı kısaltılır


def kisa_ad(klasor: Path, ad: str, uzanti: str, son_ek: str = "", sinir: int = 250) -> Path:
    """klasor/ad+son_ek+uzanti; yol Windows sınırını aşacaksa 'ad' kısaltılır, son_ek (ör. ' - 8L') korunur."""
    fazla = len(str(klasor / (ad + son_ek + uzanti))) - sinir
    if fazla > 0:
        ad = ad[:max(12, len(ad) - fazla)].rstrip(" .-")
    return klasor / (ad + son_ek + uzanti)


def bos_klasor(yol: str | Path) -> Path:
    """Kullanıcının verdiği çıktı klasörü: yoksa oluşturulur, doluysa reddedilir."""
    klasor = Path(yol)
    if klasor.exists() and any(klasor.iterdir()):
        raise OSError(f"Çıktı klasörü boş değil: {klasor} (üzerine yazılmaz; yeni bir klasör verin)")
    klasor.mkdir(parents=True, exist_ok=True)
    return klasor


def codex_exe() -> Path | None:
    """Kullanıcının kendi kurduğu Codex (OpenAI). REVIZYON_CODEX_EXE ile değiştirilebilir (test)."""
    ezme = os.environ.get("REVIZYON_CODEX_EXE")
    if ezme and Path(ezme).exists():
        return Path(ezme)
    adaylar: list[Path] = []
    bulunan = shutil.which("codex")
    if bulunan and Path(bulunan).suffix.lower() == ".exe":
        adaylar.append(Path(bulunan))
    if os.environ.get("LOCALAPPDATA"):
        adaylar.append(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe")
    adaylar.append(Path.home() / ".codex" / "bin" / "codex.exe")
    return next((a for a in adaylar if a.exists()), None)


def claude_exe() -> Path | None:
    """Kullanıcının kendi kurduğu Claude Code (değiştirilmemiş ikili dosya).

    Windows'ta npm kurulumu `claude.cmd` kısayolu bırakır; uzun argümanları bozmaması için
    kısayolun gösterdiği gerçek claude.exe aranır. REVIZYON_CLAUDE_EXE ile değiştirilebilir (test).
    """
    ezme = os.environ.get("REVIZYON_CLAUDE_EXE")
    if ezme and Path(ezme).exists():
        return Path(ezme)
    npm_yolu = Path("node_modules") / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
    adaylar: list[Path] = []
    bulunan = shutil.which("claude")
    if bulunan:
        p = Path(bulunan)
        if p.suffix.lower() == ".exe":
            adaylar.append(p)
        adaylar.append(p.parent / npm_yolu)
    if os.environ.get("APPDATA"):
        adaylar.append(Path(os.environ["APPDATA"]) / "npm" / npm_yolu)
    adaylar += [Path.home() / ".local" / "bin" / "claude.exe", Path.home() / ".claude" / "local" / "claude.exe"]
    return next((a for a in adaylar if a.exists()), None)
