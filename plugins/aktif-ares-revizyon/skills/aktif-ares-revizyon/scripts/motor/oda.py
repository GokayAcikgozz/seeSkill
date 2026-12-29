"""ODA File Converter ile DWG <-> DXF dönüşümü.

ODA klasör bazlı çalışır: giriş klasöründeki dosyaları çıkış klasörüne çevirir.
Bu yüzden her dönüşüm kendi geçici klasörlerinde yapılır.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .yollar import oda_exe


def _gizli_pencere() -> dict:
    """Arayüzden çağrıldığında ODA'nın pencere açmaması için."""
    if sys.platform != "win32":
        return {}
    import ctypes

    ctypes.windll.kernel32.SetErrorMode(0x8003)  # ODA başlayamaz ya da çökerse Windows hata penceresi açılmasın (alt süreç devralır)
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    return {"startupinfo": si, "creationflags": subprocess.CREATE_NO_WINDOW}


def _cevir(kaynak: Path, hedef: Path, surum: str, tur: str) -> Path:
    exe = oda_exe()
    ortam = {k: v for k, v in os.environ.items() if not k.upper().startswith("QT_")}
    with tempfile.TemporaryDirectory() as giris, tempfile.TemporaryDirectory() as cikis:
        ara = Path(giris) / ("dosya" + kaynak.suffix.lower())
        shutil.copyfile(kaynak, ara)
        filtre = "*" + kaynak.suffix.upper()
        # argümanlar: giriş, çıkış, çıkış sürümü, çıkış türü, alt klasör (0), denetim/onarım (1), filtre
        subprocess.run([str(exe), giris, cikis, surum, tur, "0", "1", filtre], check=True,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600, env=ortam,
                       **_gizli_pencere())
        uretilen = Path(cikis) / ("dosya." + tur.lower())
        if not uretilen.exists():
            raise RuntimeError(f"ODA çıktı üretmedi: {kaynak.name}")
        hedef.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(uretilen, hedef)
    return hedef


def dwg_to_dxf(dwg: Path, dxf: Path) -> Path:
    return _cevir(dwg, dxf, "ACAD2018", "DXF")


SURUMLER = {b"AC1012": "ACAD13", b"AC1014": "ACAD14", b"AC1015": "ACAD2000", b"AC1018": "ACAD2004", b"AC1021": "ACAD2007",
            b"AC1024": "ACAD2010", b"AC1027": "ACAD2013", b"AC1032": "ACAD2018"}


def dwg_surumu(dwg: Path) -> str:
    """DWG'nin ODA sürüm adı: yeni revizyon kaynakla aynı sürümde yazılır (bilinmiyorsa şirketin kullandığı 2004)."""
    with open(dwg, "rb") as f:
        return SURUMLER.get(f.read(6), "ACAD2004")


def dxf_to_dwg(dxf: Path, dwg: Path, surum: str = "ACAD2004") -> Path:
    """Varsayılan sürüm ACAD2004: örnek projeler bu formatta (AC1018) kaydediliyor."""
    return _cevir(dxf, dwg, surum, "DWG")
