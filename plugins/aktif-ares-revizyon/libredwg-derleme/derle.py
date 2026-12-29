"""LibreDWG'nin dwg2dxf aracını derler (ChatGPT ARES skill'i DWG'yi bununla okur).

    python araclar/libredwg/derle.py

Kaynak (GNU LibreDWG 0.15, GPLv3) GitHub sürümünden indirilir ve SHA-256 ile doğrulanır; derleyici olarak pip'teki
`ziglang` (zig cc) kullanılır, başka kurulum gerekmez. configure çalıştırılmaz: yanındaki config.h elle yazılmıştır.
Çıktılar (tools/ git dışıdır):
  tools/libredwg/linux-x64/dwg2dxf     statik (musl) Linux ikilisi -> skill'e girer (ChatGPT kod ortamı Linux x86_64)
  tools/libredwg/win-x64/dwg2dxf.exe   aynı kaynak ve ayarlarla Windows ikilisi -> yalnız yerel deneme için
  tools/libredwg/wasm/dwg2dxf.wasm     WebAssembly (WASI) modülü -> skill'e girer; Python'dan wasmtime ile korumalı
                                       alanda çalışır (yerel çalıştırılabilir dosya değil)
  tools/libredwg/COPYING               GPLv3 metni (skill'de ikilinin yanına konur)
Doğrulama (16.12.2026): Windows ikilisinin DXF çıktısı resmî libredwg-0.15-win64 dwg2dxf ile bayt bayt aynı.
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

BURASI = Path(__file__).resolve().parent
DEPO = BURASI.parents[1]
CIKTI = DEPO / "tools" / "libredwg"
ISKELE = CIKTI / "_derleme"
SURUM = "0.15"
URL = f"https://github.com/LibreDWG/libredwg/releases/download/{SURUM}/libredwg-{SURUM}.tar.xz"
SHA256 = "fa24ad4798fcb68ac3432bc6658f037a58d094bde764fa2ca32d86a25266b48d"
LIB = ["dwg.c", "common.c", "codepages.c", "bits.c", "mman.c", "logging.c", "decode.c", "decode2.c", "decode_r11.c",
       "decode_r2007.c", "downconvert.c", "reedsolomon.c", "print.c", "free.c", "acds.c", "hash.c", "dynapi.c",
       "classes.c", "dwg_api.c", "objects.c", "geom.c", "out_dxf.c", "out_dxfb.c", "out_json.c", "out_geojson.c",
       "in_dxf.c", "in_json.c", "encode.c", "encode2.c", "encode_acds.c", "encode_r2007.c", "dxfclasses.c"]
HEDEFLER = {"x86_64-linux-musl": ("linux-x64", "dwg2dxf"), "x86_64-windows-gnu": ("win-x64", "dwg2dxf.exe"),
            "wasm32-wasi": ("wasm", "dwg2dxf.wasm")}


def kaynak() -> Path:
    ISKELE.mkdir(parents=True, exist_ok=True)
    arsiv = ISKELE / f"libredwg-{SURUM}.tar.xz"
    if not arsiv.exists():
        urllib.request.urlretrieve(URL, arsiv)
    if hashlib.sha256(arsiv.read_bytes()).hexdigest() != SHA256:
        arsiv.unlink()
        sys.exit("HATA: indirilen kaynak arşivinin SHA-256'sı tutmuyor.")
    kok = ISKELE / f"libredwg-{SURUM}"
    if not kok.is_dir():
        with tarfile.open(arsiv) as t:
            t.extractall(ISKELE, filter="data")
    shutil.copyfile(BURASI / "config.h", kok / "src" / "config.h")  # programs/*.c "../src/config.h" arar
    return kok


def zig() -> list[str]:
    venv = ISKELE / "zigenv"
    py = venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not py.exists():
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        subprocess.run([str(py), "-m", "pip", "install", "-q", "ziglang==0.17.1"], check=True)
    return [str(py), "-m", "ziglang"]


def derle(kok: Path, zig_komut: list[str], hedef: str) -> Path:
    obj = ISKELE / "obj" / hedef
    obj.mkdir(parents=True, exist_ok=True)
    (obj / "version.c").write_text((kok / "src" / "version.c.in").read_text().replace("@PACKAGE_VERSION@", SURUM))
    bayrak = ["-target", hedef, "-O2", "-std=gnu11", "-DHAVE_CONFIG_H", f"-I{kok / 'src'}", f"-I{kok / 'include'}",
              "-w", "-fno-sanitize=undefined"]

    def bir(c: Path):
        o = obj / (c.stem + ".o")
        r = subprocess.run(zig_komut + ["cc", *bayrak, "-c", str(c), "-o", str(o)], capture_output=True, text=True)
        return c.name, r.returncode, r.stderr[-1500:], str(o)

    nesneler = []
    with cf.ThreadPoolExecutor(8) as ex:
        for ad, rc, hata, o in ex.map(bir, [kok / "src" / f for f in LIB] + [obj / "version.c"]):
            if rc:
                sys.exit(f"HATA ({hedef}) {ad}:\n{hata}")
            nesneler.append(o)
    klasor, ad = HEDEFLER[hedef]
    cikti = CIKTI / klasor / ad
    cikti.parent.mkdir(parents=True, exist_ok=True)
    statik = ["-static"] if "linux" in hedef else []
    if "wasm" in hedef:  # büyük yığın: LibreDWG yerel diziler ve alloca kullanır
        statik = ["-Wl,-z,stack-size=16777216"]
    r = subprocess.run(zig_komut + ["cc", *bayrak, *statik, "-s", str(kok / "programs" / "dwg2dxf.c"), *nesneler, "-lm",
                                    "-o", str(cikti)], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"BAĞLAMA HATASI ({hedef}):\n{r.stderr[-3000:]}")
    return cikti


def main() -> None:
    kok = kaynak()
    z = zig()
    for hedef in HEDEFLER:
        yol = derle(kok, z, hedef)
        print(f"{yol} ({yol.stat().st_size / 1e6:.1f} MB) sha256={hashlib.sha256(yol.read_bytes()).hexdigest()}")
    shutil.copyfile(kok / "COPYING", CIKTI / "COPYING")


if __name__ == "__main__":
    main()
