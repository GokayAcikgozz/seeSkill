#!/usr/bin/env python3
"""ARES (DWG/DXF) revizyon aracı: ChatGPT skill'i için komut satırı.

Yapay zekâ işi (notu anlamak, işlem planı yazmak) ChatGPT'nindir; bu araç çizimi okur, ChatGPT'ye
paftaların yazı listesini ve görüntüsünü verir, ChatGPT'nin yazdığı planı skill'in kendi motoruyla (scripts/motor)
uygular (revizyon üçgenleri, antet revizyon satırı, revizyon takip listesi dahil) ve yeni DXF + kontrol
raporu + müşteri cevap listesi üretir. Her şey ChatGPT'nin kod ortamında çalışır; bilgisayarda program gerekmez.
Skill kendini geliştirir: öğrendiği kuralları ve kendi koduna yaptığı düzeltmeleri yeni bir skill sürümü (zip) yapar.

Komutlar (ayrıntı: python aresrev.py <komut> -h):
  hazirla  çizimi (DWG ya da DXF) ve notları okur, paftaları basar, müşteri PDF sayfalarını paftalarla eşler
  pafta    bir paftanın yazı listesi (kimlikli) + ızgaralı görüntüsü
  ara      tüm projede yazı arar
  uygula   plan.json'u uygular; yeni DXF, rapor.html, yorum-cevaplari.xlsx, kontrol görüntüleri
  ogren    kalıcı kural ekler (öğrenilenler; yeni skill sürümüne girer)
  gelistir skill'in kendisini geliştirir: baslat (düzenlenebilir kopya) / dene (son işi yeni kodla yeniden koş,
           sonucu karşılaştır) / paketle (yeni skill sürümü zip'i)
  pdf      çizimi değiştirmeden filigranlı PDF'e basar
  ortam    (Windows) gerekli Python paketleri ve DWG yazıcı kurulu mu; --kur eksikleri kurar

Masaüstü uygulamasında (Aktif ARES eklentisi) komutları yerel araç sunucusu çalıştırır: çizim ARES açılmadan işlenir, yeni
DWG + PDF + rapor asıl çizimin yanına yazılır ('uygula --teslim').
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
from dataclasses import asdict
from pathlib import Path

KOK = Path(__file__).resolve().parent
VARSAYILAN_CALISMA = "/mnt/data/aresrev" if Path("/mnt/data").is_dir() else str(Path.cwd() / "aresrev")
VARSAYILAN_GELISIM = "/mnt/data/aresrev-gelisim" if Path("/mnt/data").is_dir() else str(Path.cwd() / "aresrev-gelisim")
SKILL_KOKU = KOK.parent  # SKILL.md'nin klasörü


# ---- kurulum: eksik kütüphaneler skill içindeki tekerleklerden açılır (ChatGPT ortamında internet yok) -------
def _kur() -> None:
    gerekli = {"ezdxf": "ezdxf", "pymupdf": "pymupdf", "openpyxl": "openpyxl", "fontTools": "fonttools",
               "pyparsing": "pyparsing", "typing_extensions": "typing_extensions", "et_xmlfile": "et_xmlfile"}
    hedef = Path(tempfile.gettempdir()) / "aresrev_lib"
    if hedef.is_dir():
        sys.path.insert(0, str(hedef))
    eksik = []
    for modul, paket in gerekli.items():
        try:
            __import__(modul)
        except Exception:
            eksik.append(paket)
    tekerlekler = KOK / "tekerlekler"
    if eksik and tekerlekler.is_dir() and sys.platform != "win32":  # paketteki derlenmiş tekerlekler Linux içindir
        hedef.mkdir(parents=True, exist_ok=True)
        for paket in eksik:
            for whl in tekerlekler.glob(f"{paket.replace('-', '_')}-*.whl"):
                with zipfile.ZipFile(whl) as z:
                    z.extractall(hedef)
        if str(hedef) not in sys.path:
            sys.path.insert(0, str(hedef))
        for k in list(sys.modules):
            if k.split(".")[0] in gerekli:
                del sys.modules[k]
    if sys.platform == "win32":
        yok = [p for p in eksik_paketler() if not p.startswith("wasmtime")]  # o yalnız DWG okurken gerekir (dwg_oku)
        if yok:
            sys.exit(f"HATA: Python paketi eksik ({', '.join(yok)}). Kurmak için: ares_ortam aracı, paketleri_kur=true (komut "
                     "satırında: aresrev.py ortam --kur).")
    for modul in ("numpy", "PIL"):
        __import__(modul)  # ChatGPT ortamında hazır gelir
    try:
        import pymupdf  # noqa: F401
    except ImportError:
        import fitz  # eski PyMuPDF yalnız 'fitz' adıyla gelir

        sys.modules["pymupdf"] = fitz
    if sys.platform != "win32":
        _yazi_tipleri()
    if str(KOK) not in sys.path:  # skill'in kendi motoru: scripts/motor
        sys.path.insert(0, str(KOK))


PAKETLER = {"ezdxf": "ezdxf==1.4.4", "pymupdf": "pymupdf==1.28.2", "openpyxl": "openpyxl", "fontTools": "fonttools", "numpy": "numpy",
            "PIL": "pillow", "wasmtime": "wasmtime==51.0.0"}


def eksik_paketler(hepsi: bool = False) -> list[str]:
    """Kurulu olmayan paketler. wasmtime yalnız ODA File Converter yokken (DWG okumak için) gerekir."""
    import importlib.util

    return [p for m, p in PAKETLER.items() if importlib.util.find_spec(m) is None
            and (hepsi or m != "wasmtime" or _oda_yolu() is None)]


def _yazi_tipleri() -> None:
    """Linux'ta sistem yazı tipi azsa paftalardaki yazılar görüntüde çıkmaz: matplotlib'in DejaVu yazı tipleri de
    ezdxf'e tanıtılır (bir kez; önbellek ~/.cache/ezdxf, alt süreçler de kullanır)."""
    import ezdxf
    from ezdxf.fonts import fonts

    isaret = Path(tempfile.gettempdir()) / "aresrev_yazi_tipi_tamam"
    if isaret.exists():
        return
    try:
        import matplotlib

        mpl = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
        if mpl.is_dir():
            ezdxf.options.support_dirs = list(ezdxf.options.support_dirs) + [str(mpl)]
        fonts.build_system_font_cache()
        fonts.font_manager.build()
        isaret.write_text("1")
    except Exception as e:  # görüntü yazısız kalabilir ama işlem sürer
        print(f"(uyarı) yazı tipleri hazırlanamadı: {e}", file=sys.stderr)


# ---- DWG okuma: skill içindeki LibreDWG dwg2dxf, WebAssembly modülü (bin/dwg2dxf.wasm; GPLv3, bin/KAYNAK.md) ------
# Modül yerel bir çalıştırılabilir dosya değildir: Python'dan wasmtime ile, yalnız girdi/çıktı klasörlerine erişebilen
# korumalı alanda (WASI) çalışır. ARESREV_DWG2DXF verilirse (yerel deneme) onun gösterdiği program kullanılır.
def _wasm_yolu() -> Path | None:
    adaylar = [Path(os.environ["ARESREV_DWG2DXF_WASM"])] if os.environ.get("ARESREV_DWG2DXF_WASM") else []
    adaylar += [KOK / "bin" / "dwg2dxf.wasm", KOK.parents[2] / "tools" / "libredwg" / "wasm" / "dwg2dxf.wasm"]
    return next((a for a in adaylar if a.exists()), None)


def _wasmtime():
    try:
        import wasmtime

        return wasmtime
    except ImportError:
        pass
    tekerlekler = sorted((KOK / "tekerlekler").glob("wasmtime-*.whl"))
    if not tekerlekler:
        raise ImportError("wasmtime yok (skill içinde tekerlekler/wasmtime-*.whl bulunamadı)")
    # Yerel kütüphane (.so) açılabilen bir klasöre çıkarılmalı: /tmp 'noexec' olabilir, sonra /mnt/data denenir.
    son_hata: Exception | None = None
    for kok in (Path(tempfile.gettempdir()), Path("/mnt/data"), Path.home()):
        hedef = kok / "aresrev_lib_wasm"
        try:
            for whl in tekerlekler:
                with zipfile.ZipFile(whl) as z:
                    z.extractall(hedef)
            sys.path.insert(0, str(hedef))
            import wasmtime

            return wasmtime
        except Exception as e:  # noqa: BLE001
            son_hata = e
            if str(hedef) in sys.path:
                sys.path.remove(str(hedef))
            for k in list(sys.modules):
                if k.split(".")[0] == "wasmtime":
                    del sys.modules[k]
    raise ImportError(f"wasmtime yüklenemedi: {son_hata}")


def _wasm_calistir(wasm: Path, dwg: Path, dxf: Path) -> tuple[int, str]:
    wt = _wasmtime()
    motor = wt.Engine()
    modul = wt.Module.from_file(motor, str(wasm))
    baglayici = wt.Linker(motor)
    baglayici.define_wasi()
    depo = wt.Store(motor)
    w = wt.WasiConfig()
    w.argv = ["dwg2dxf", "-y", "--as", "r2018", "-o", f"/cikti/{dxf.name}", f"/girdi/{dwg.name}"]
    w.preopen_dir(str(dwg.parent.resolve()), "/girdi")
    w.preopen_dir(str(dxf.parent.resolve()), "/cikti")
    gunluk = dxf.parent / "dwg-okuma.log"
    w.stderr_file = str(gunluk)
    w.stdout_file = str(dxf.parent / "dwg-okuma.out")
    depo.set_wasi(w)
    kod = 0
    try:
        baglayici.instantiate(depo, modul).exports(depo)["_start"](depo)
    except wt.ExitTrap as e:
        kod = e.code
    return kod, gunluk.read_text(encoding="utf-8", errors="replace") if gunluk.exists() else ""


def _utf8_onar(dxf: Path) -> int:
    """LibreDWG, DXF 2018 (UTF-8) yazarken tablo kayıt adlarını (ör. çizgi tipi 'SLD-Katı') çizimin eski kod sayfasıyla
    bırakabiliyor; geçersiz UTF-8 baytı olan DXF'i ODA/ARES 'Bad Dxf file' diye reddeder. Geçersiz satırlar
    $DWGCODEPAGE'den (ör. ANSI_1254 -> cp1254) UTF-8'e çevrilir. Düzeltilen satır sayısını döndürür."""
    import codecs

    veri = dxf.read_bytes()
    try:
        veri.decode("utf-8")
        return 0
    except UnicodeDecodeError:
        pass
    satirlar = veri.split(b"\n")
    kod = "cp1252"
    for k, satir in enumerate(satirlar[:4000]):
        if satir.strip() == b"$DWGCODEPAGE" and k + 2 < len(satirlar):
            aday = satirlar[k + 2].strip().decode("ascii", "replace").lower().replace("ansi_", "cp")
            try:
                codecs.lookup(aday)
                kod = aday
            except LookupError:
                pass
            break
    sayi = 0
    for k, satir in enumerate(satirlar):
        try:
            satir.decode("utf-8")
        except UnicodeDecodeError:
            satirlar[k] = satir.decode(kod, "replace").encode("utf-8")
            sayi += 1
    dxf.write_bytes(b"\n".join(satirlar))
    return sayi


def dwg_oku(dwg: Path, dxf: Path) -> str:
    """DWG'yi DXF 2018'e (UTF-8: Türkçe karakterler ve √ gibi semboller olduğu gibi) çevirir; özet döndürür."""
    import subprocess
    import time

    dxf.unlink(missing_ok=True)
    bas = time.time()
    if not os.environ.get("ARESREV_DWG2DXF"):
        try:
            from motor import oda

            oda.dwg_to_dxf(dwg, dxf)
            if dxf.stat().st_size > 1000:
                return f"DWG okundu ({time.time() - bas:.0f} sn)"
        except Exception:  # ODA yok ya da okuyamadı: aşağıdaki LibreDWG
            dxf.unlink(missing_ok=True)
    oneri = ("Kullanıcıdan çizimi ARES'te 'Farklı Kaydet > DXF' ile kaydedip DXF olarak "
             + ("vermesini iste; ARES'i kendin açma." if os.environ.get("ARESREV_MASAUSTU") else "yüklemesini isteyin."))
    if sys.platform == "win32" and not os.environ.get("ARESREV_DWG2DXF") and any(p.startswith("wasmtime") for p in eksik_paketler()):
        sys.exit("HATA: DWG okuyucu kurulu değil. ares_ortam aracını paketleri_kur=true ile çalıştır, sonra yeniden dene (komut "
                 "satırında: aresrev.py ortam --kur).")
    try:
        if os.environ.get("ARESREV_DWG2DXF"):  # yerel deneme: verilen program
            r = subprocess.run([os.environ["ARESREV_DWG2DXF"], "-y", "--as", "r2018", "-o", str(dxf), str(dwg)],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
            kod, cikti = r.returncode, (r.stdout or "") + (r.stderr or "")
            (dxf.parent / "dwg-okuma.log").write_text(cikti, encoding="utf-8")
        else:
            wasm = _wasm_yolu()
            if wasm is None:
                raise FileNotFoundError("skill'in scripts/bin/dwg2dxf.wasm dosyası eksik")
            kod, cikti = _wasm_calistir(wasm, dwg, dxf)
    except Exception as e:
        sys.exit(f"HATA: DWG okunamadı ({type(e).__name__}: {e}). {oneri}")
    if kod != 0 or not dxf.exists() or dxf.stat().st_size < 1000:
        son = "\n".join(cikti.strip().splitlines()[-5:])
        sys.exit(f"HATA: DWG okunamadı (dwg2dxf çıkış kodu {kod}).\n{son}\n{oneri}")
    _utf8_onar(dxf)
    return f"DWG okundu ({time.time() - bas:.0f} sn; LibreDWG ile DXF'e çevrildi)"


# ---- çalışma klasörü durumu -------------------------------------------------------------------------------
def _durum_oku(calisma: Path) -> dict:
    yol = calisma / "durum.json"
    if not yol.exists():
        sys.exit(f"HATA: {yol} yok. Önce 'hazirla' komutunu çalıştırın.")
    return json.loads(yol.read_text(encoding="utf-8"))


def _durum_yaz(calisma: Path, d: dict) -> None:
    (calisma / "durum.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def _haritalar(d: dict) -> tuple[dict[int, int], dict[int, int], dict[int, int]]:
    """sayfa -> pafta indisi, pafta indisi -> sayfa, pafta indisi -> once.pdf sayfası."""
    sayfa_pafta = {int(s): int(v[0]) for s, v in d["eslesme"].items()}
    pafta_sayfa = {i: s for s, i in sayfa_pafta.items()}
    once_sayfa = {i: n for n, i in enumerate(d["tahmini"], 1)}
    return sayfa_pafta, pafta_sayfa, once_sayfa


def _cizim_oku(yol: Path):
    import ezdxf

    from motor.ares import Cizim

    return Cizim(ezdxf.readfile(yol))


def _yuzde_izgara(png: Path, kesit: tuple[float, float, float, float] = (0, 0, 100, 100)) -> None:
    """Görüntünün üstüne soldan/üstten % ızgarası çizer (çizim işlemlerinde x, y vermek için)."""
    from PIL import Image, ImageDraw

    from motor.pdf_yorumlar import yazi_tipi

    img = Image.open(png).convert("RGB")
    d = ImageDraw.Draw(img, "RGBA")
    g, y = img.size
    x0, y0, x1, y1 = kesit
    adim = 10 if (x1 - x0) > 40 else (5 if (x1 - x0) > 15 else 1)
    font = yazi_tipi(max(11, g // 110))
    v = (int(x0 // adim) + 1) * adim
    while v < x1:
        px = (v - x0) / (x1 - x0) * g
        d.line([(px, 0), (px, y)], fill=(0, 120, 255, 70), width=1)
        d.text((px + 2, 2), f"{v:g}", fill=(0, 90, 220, 255), font=font)
        v += adim
    v = (int(y0 // adim) + 1) * adim
    while v < y1:
        py = (v - y0) / (y1 - y0) * y
        d.line([(0, py), (g, py)], fill=(0, 120, 255, 70), width=1)
        d.text((2, py + 1), f"{v:g}", fill=(0, 90, 220, 255), font=font)
        v += adim
    img.save(png)


def _kesit_png(pdf_yolu: Path, sayfa_no: int, hedef: Path, bolge: tuple | None, dpi: int) -> Path:
    import pymupdf

    with pymupdf.open(pdf_yolu) as pdf:
        s = pdf[sayfa_no - 1]
        if bolge:
            r = s.rect
            x0, y0, x1, y1 = bolge
            klip = pymupdf.Rect(r.x0 + r.width * x0 / 100, r.y0 + r.height * y0 / 100,
                                r.x0 + r.width * x1 / 100, r.y0 + r.height * y1 / 100)
            pix = s.get_pixmap(dpi=dpi, clip=klip, annots=False)
        else:
            pix = s.get_pixmap(dpi=dpi, annots=False)
        hedef.parent.mkdir(parents=True, exist_ok=True)
        pix.save(hedef)
    _yuzde_izgara(hedef, bolge or (0, 0, 100, 100))
    return hedef


def _bolge(metin: str | None) -> tuple[float, float, float, float] | None:
    if not metin:
        return None
    try:
        a = [float(v) for v in metin.replace(";", ",").split(",")]
        assert len(a) == 4 and a[0] < a[2] and a[1] < a[3]
    except (ValueError, AssertionError):
        sys.exit("HATA: --bolge 'x0,y0,x1,y1' biçiminde, soldan/üstten yüzde olmalı (ör. 40,20,80,60).")
    return tuple(max(0.0, min(100.0, v)) for v in a)  # type: ignore[return-value]


def _hucre_ozetleri(c, env) -> tuple[dict[int, str], dict[int, list[str]]]:
    from motor import hucreler

    ozet: dict[int, str] = {}
    adlar: dict[int, list[str]] = {}
    for i, p in enumerate(c.paftalar):
        if not env.hucre_listesi_gerekli(p):
            continue
        try:
            dizi = hucreler.hucreleri_bul(c, p)
        except Exception:
            dizi = None
        if dizi:
            ozet[i] = "\n".join(
                f"H{s.no}: " + " | ".join(s.etiketler)
                + (f"   (konum etiketi, hücreyle taşınmaz: {', '.join(s.sira_etiketleri)})" if s.sira_etiketleri else "")
                for s in dizi.sutunlar)
            adlar[i] = [s.ad for s in dizi.sutunlar]
    return ozet, adlar


# ---- hazirla ----------------------------------------------------------------------------------------------
SORU_KODU = 3  # iş başlamadı: önce kullanıcıya sorulacak


def hazirla(a) -> None:
    import pymupdf

    from motor import yazdir
    from motor.ares import REV_KODU, antet_tanisi, rev_sirasi
    from motor.envanter import Envanter
    from motor.otomatik import sayfalari_eslestir, yazili_notlari_ayir
    from motor.pdf_yorumlar import sayfa_gorselleri, yorumlari_cikar
    from motor.talep import sonraki_kod

    calisma = Path(a.calisma)
    kaynak = Path(a.cizim or a.dxf or "")
    if not kaynak.name:
        sys.exit("HATA: çizim verilmedi (--cizim ÇİZİM.dwg ya da ÇİZİM.dxf).")
    if not kaynak.exists():
        sys.exit(f"HATA: {kaynak} bulunamadı.")
    if kaynak.suffix.lower() not in (".dwg", ".dxf"):
        sys.exit(f"HATA: {kaynak.name} DWG ya da DXF değil.")
    if os.environ.get("ARESREV_MASAUSTU") and not a.bastan:
        import dosyalar

        bulunan = dosyalar.onceki_revizyonlar(kaynak, calisma.parent / "uretilen.json")
        if bulunan:
            print(dosyalar.soru(kaynak, bulunan))
            sys.exit(SORU_KODU)
    if calisma.exists():
        shutil.rmtree(calisma, ignore_errors=True)
    calisma.mkdir(parents=True, exist_ok=True)
    once_dxf = calisma / "once.dxf"
    okuma = ""
    if kaynak.suffix.lower() == ".dwg":
        okuma = dwg_oku(kaynak, once_dxf)
    else:
        shutil.copyfile(kaynak, once_dxf)

    # notlar
    yorumlar = []
    sayfa_sayisi, sayfa_boyutlari = 0, {}
    pdf = Path(a.pdf) if a.pdf else None
    if pdf:
        if not pdf.exists():
            sys.exit(f"HATA: {pdf} bulunamadı.")
        yorumlar = yorumlari_cikar(pdf, calisma / "kesitler")
        with pymupdf.open(pdf) as dosya:
            sayfa_sayisi = len(dosya)
            sayfa_boyutlari = {i + 1: (p.rect.width, p.rect.height) for i, p in enumerate(dosya)}
    yazili_metin = "\n".join(a.not_ or [])
    if a.notlar_dosyasi:
        yazili_metin += "\n" + Path(a.notlar_dosyasi).read_text(encoding="utf-8")
    yazili = yazili_notlari_ayir(yazili_metin, len(yorumlar) + 1)

    c = _cizim_oku(once_dxf)
    if not c.paftalar:
        sys.exit("HATA: Çizimde antet bloğu ('Aktif Antet' / 'Aktif Cover-1') olan pafta bulunamadı. "
                 + antet_tanisi(c.doc))
    kodlar = [s["kod"] for p in c.paftalar for s in c.rev_satirlari(p) if s["kod"]]
    rev = {"kod": a.kod or sonraki_kod(kodlar) or "1T", "tarih": a.tarih or dt.date.today().strftime("%d.%m.%Y"),
           "talep_eden": a.talep_eden or "Customer"}
    # imza alanları verilmezse antetteki en son revizyon satırından alınır (aynı ekip)
    son = None
    for p in c.paftalar:
        for s in c.rev_satirlari(p):
            if s["kod"] and REV_KODU.match(s["kod"]) and len(s["hucreler"]) >= 6:
                if son is None or rev_sirasi(s["kod"]) > rev_sirasi(son["kod"]):
                    son = s
    onceki = [m.yazi for m in son["hucreler"][2:6]] if son else ["", "", "", ""]
    for k, alan in enumerate(("tasarlayan", "cizen", "kontrol", "onaylayan")):
        rev[alan] = getattr(a, alan) or onceki[k]
    rev["yapan"] = rev["cizen"]
    uyarilar = []
    if any(REV_KODU.match(k) and rev_sirasi(k) >= rev_sirasi(rev["kod"]) for k in kodlar):
        uyarilar.append(f"Antetlerde {rev['kod']} ya da daha yeni bir revizyon zaten var.")

    tahmini = yazdir.sayfa_sirasi(c)
    once_pdf = calisma / "once.pdf"
    yazdir.pdf_bas(once_dxf, once_pdf, sira=tahmini, cizim=c, hafif=True, log=lambda m: None)
    if pdf:
        eslesme = sayfalari_eslestir(pdf, once_pdf, tahmini)
        if len(eslesme) < 0.5 * sayfa_sayisi and sayfa_sayisi == len(tahmini):
            uyarilar.append(f"Müşteri PDF'inin yalnız {len(eslesme)}/{sayfa_sayisi} sayfası görüntüyle eşleşti; sayfa "
                            "sayıları eşit olduğu için sayfalar antet sırasına göre eşlendi.")
            eslesme = {s: (i, eslesme.get(s, (i, 0.0))[1]) for s, i in enumerate(tahmini, 1)}
    else:
        sayfa_sayisi = len(tahmini)
        eslesme = {s: (i, 1.0) for s, i in enumerate(tahmini, 1)}
    sayfa_pafta = {s: i for s, (i, _) in eslesme.items()}
    pafta_sayfa = {i: s for s, i in sayfa_pafta.items()}

    env = Envanter(c)
    hucre_ozetleri, hucre_adlari = _hucre_ozetleri(c, env)
    pafta_listesi = "\n".join(
        [f"Sayfa {s}: {c.paftalar[i].ad}" for s, i in sorted(sayfa_pafta.items())]
        + [f"(müşteri PDF'inde yok, sayfa numarası yok) {c.paftalar[i].ad}"
           for i in range(len(c.paftalar)) if i not in pafta_sayfa])
    (calisma / "paftalar.txt").write_text(
        "\n".join(f"Sayfa {s}: {c.paftalar[i].ad} — {env.ozet(i, hucre_adlari.get(i))}" for s, i in sorted(sayfa_pafta.items())),
        encoding="utf-8")

    # PDF notlarının bağlamı: sayfa görüntüsü (not kırmızı kutuyla), yakın görüntü, paftanın yazı listesi
    from motor.otomatik import NotSonucu, _istek_metni

    tum_notlar = "\n".join([f"#{y.no} (sayfa {y.sayfa}): {y.metin}" for y in yorumlar]
                           + [f"#{y.no} (yazılı): {y.metin}" for y in yazili])
    not_klasoru = calisma / "notlar"
    not_klasoru.mkdir(exist_ok=True)
    gorseller = sayfa_gorselleri(pdf, yorumlar, dpi=110) if yorumlar else {}
    for s, png in gorseller.items():
        (not_klasoru / f"musteri-sayfa{s}.png").write_bytes(png)
    satirlar = []
    for y in yorumlar:
        i = sayfa_pafta.get(y.sayfa)
        ns = NotSonucu(y, i, eslesme.get(y.sayfa, (None, 0.0))[1])
        metin = _istek_metni(y, sayfa_sayisi, sayfa_boyutlari[y.sayfa], ns, c, env, hucre_ozetleri, tum_notlar,
                             pafta_listesi)
        (not_klasoru / f"not{y.no}.txt").write_text(metin, encoding="utf-8")
        pafta = c.paftalar[i].ad if i is not None else "EŞLEŞMEDİ"
        satirlar.append(f"#{y.no} sayfa {y.sayfa} ({pafta}): {y.metin}\n"
                        f"    bağlam: {not_klasoru / f'not{y.no}.txt'}\n"
                        f"    görüntü: {not_klasoru / f'musteri-sayfa{y.sayfa}.png'}"
                        + (f"\n    yakın görüntü: {y.kesit}" if y.kesit else ""))
    for y in yazili:
        satirlar.append(f"#{y.no} (yazılı, yeri belirsiz): {y.metin}")

    _durum_yaz(calisma, {
        "kaynak_ad": kaynak.name, "kaynak": str(kaynak.resolve()), "onceki_kod": son["kod"] if son else "", "notlu_pdf": str(pdf) if pdf else None, "rev": rev,
        "tahmini": tahmini, "eslesme": {str(s): [i, v] for s, (i, v) in eslesme.items()},
        "sayfa_sayisi": sayfa_sayisi, "sayfa_boyutlari": {str(k): v for k, v in sayfa_boyutlari.items()},
        "yorumlar": [asdict(y) for y in yorumlar], "yazili": [asdict(y) for y in yazili],
        "hucre_ozetleri": {str(k): v for k, v in hucre_ozetleri.items()}, "pafta_listesi": pafta_listesi,
        "uyarilar": uyarilar, "hazirla_argv": _hazirla_argv(a),
    })
    if okuma:
        print(okuma + ".")
    print(f"Çizim: {kaynak.name} — {len(c.paftalar)} pafta. Yeni revizyon: {rev['kod']} ({rev['tarih']}); "
          f"imzalar: tasarlayan={rev['tasarlayan'] or '-'}, çizen={rev['cizen'] or '-'}, kontrol={rev['kontrol'] or '-'}, "
          f"onaylayan={rev['onaylayan'] or '-'}.")
    if pdf:
        print(f"Müşteri PDF'i: {sayfa_sayisi} sayfa, {len(eslesme)} sayfa paftayla eşleşti.")
    for u in uyarilar:
        print("UYARI:", u)
    print("\nPaftalar:\n" + pafta_listesi)
    print(f"\nNotlar ({len(yorumlar) + len(yazili)}):")
    print("\n".join(satirlar) if satirlar else "  (not yok: kullanıcıdan notları isteyin ya da 'hazirla --not' ile verin)")
    if yazili:
        print(f"\nYazılı notlar için pafta özetleri: {calisma / 'paftalar.txt'} (ilgili paftayı seçip 'pafta' ile açın)")
    print(f"\nÇalışma klasörü: {calisma}")
    ogrenilen = ogrenilenleri_oku(Path(a.gelisim))
    if ogrenilen:
        print("\nÖĞRENİLENLER (önceki işlerden kalıcı kurallar; planı yazarken uygula):\n" + ogrenilen)


# ---- pafta ------------------------------------------------------------------------------------------------
def _sonra_cizim(calisma: Path):
    """Son 'uygula'nın çıktısı ve aynı yazı kimlikleri."""
    from motor.envanter import Envanter

    bilgi_yol = calisma / "sonra.json"
    if not bilgi_yol.exists():
        sys.exit("HATA: Henüz 'uygula' çalıştırılmadı (--sonra için uygulanmış çizim yok).")
    bilgi = json.loads(bilgi_yol.read_text(encoding="utf-8"))
    c = _cizim_oku(Path(bilgi["dxf"]))
    env = Envanter(c, bilgi["kimlikler"], bilgi["son_no"])
    # paftalar yeniden okununca sıraları değişebilir (yeni pafta): sayfalar kayıtlı konumlarından eşlenir
    sayfa_pafta = {}
    for s, (x0, y0) in bilgi.get("sayfalar", {}).items():
        i = next((j for j, p in enumerate(c.paftalar) if abs(p.x0 - x0) < 1e-3 * max(1.0, abs(x0)) + 0.5
                  and abs(p.y0 - y0) < 1e-3 * max(1.0, abs(y0)) + 0.5), None)
        if i is not None:
            sayfa_pafta[int(s)] = i
    return c, env, sayfa_pafta


def pafta(a) -> None:
    from motor import ares_cizim, yazdir
    from motor.envanter import Envanter

    calisma = Path(a.calisma)
    d = _durum_oku(calisma)
    sayfa_pafta, _, once_sayfa = _haritalar(d)
    ilk_i = sayfa_pafta.get(a.sayfa)
    if a.sonra:
        c, env, sayfa_pafta = _sonra_cizim(calisma)
    if a.sayfa not in sayfa_pafta:
        sys.exit(f"HATA: sayfa {a.sayfa} yok. Geçerli sayfalar: {', '.join(map(str, sorted(sayfa_pafta)))}")
    i = sayfa_pafta[a.sayfa]
    bolge = _bolge(a.bolge)
    if a.sonra:
        tam = calisma / "gorsel" / f"sayfa{a.sayfa}-sonra-tam.png"
        yazdir.pafta_png(c, i, tam, dpi=a.dpi if not bolge else max(a.dpi, 200))
        png = calisma / "gorsel" / (f"sayfa{a.sayfa}-sonra" + ("-kesit" if bolge else "") + ".png")
        _kesit_png(tam.with_suffix(".pdf"), 1, png, bolge, a.dpi if not bolge else max(a.dpi, 220))
    else:
        c = _cizim_oku(calisma / "once.dxf")
        env = Envanter(c)
        png = calisma / "gorsel" / (f"sayfa{a.sayfa}" + ("-kesit" if bolge else "") + ".png")
        _kesit_png(calisma / "once.pdf", once_sayfa[i], png, bolge, a.dpi if not bolge else max(a.dpi, 220))
    p = c.paftalar[i]
    gen, yuk = (p.x1 - p.x0) / p.olcek, (p.y1 - p.y0) / p.olcek
    from motor.ares import ANTET_UST_Y

    antet_ust = (p.y1 - (p.iy + ANTET_UST_Y * p.olcek)) / p.olcek
    print(f"Sayfa {a.sayfa}: {p.ad}" + (" (uygulanmış hali)" if a.sonra else ""))
    print(f"Kâğıt: {gen:.0f} x {yuk:.0f} mm (betikte x = yüzde x {gen / 100:.2f}, y = yüzde y {yuk / 100:.2f}); "
          f"antet şeridi y > {antet_ust:.1f} mm, çizim alanı üstünde.")
    hucre = d["hucre_ozetleri"].get(str(ilk_i)) if ilk_i is not None else None
    if hucre:
        print("Hücreler (soldan sağa; ilk etiket hücre etiketi):\n" + hucre)
    if bolge:  # yalnız bölgedeki yazılar (kenarda 2 % pay)
        x0, y0, x1, y1 = bolge
        kayitlar = [k for k in env.pafta_kayitlari[i] if x0 - 2 <= k.fx <= x1 + 2 and y0 - 2 <= k.fy <= y1 + 2]
        kisa = len(kayitlar) > a.en_fazla
        liste = "\n".join(
            f'{k.id} [x={k.fx:.1f} y={k.fy:.1f} h={k.h_mm:.1f}' + (f" aci={k.aci:.0f}" if abs(k.aci) > 0.5 else "")
            + f'] "{k.m.yazi.replace(chr(10), " / ")}"' for k in sorted(kayitlar, key=lambda k: (k.fy, k.fx))[:a.en_fazla])
    else:
        liste, kisa = env.pafta_metni(i, None, en_fazla=a.en_fazla, ilgi=a.ilgi)
    print("Yazılar" + (" (kısaltıldı: --bolge ya da --ilgi ile daraltın)" if kisa else "")
          + " — kimlik [x=soldan %, y=üstten %, h=yükseklik mm] \"yazı\":")
    print(liste)
    bloklar = ares_cizim.SerbestCizim(c, env).bloklar(i)
    if bloklar:
        print("Paftadaki bloklar (blok_ekle için): " + ", ".join(bloklar))
    print(f"Görüntü (mavi ızgara: soldan/üstten %): {png}")


# ---- ara --------------------------------------------------------------------------------------------------
def ara(a) -> None:
    from motor.envanter import Envanter

    calisma = Path(a.calisma)
    d = _durum_oku(calisma)
    _, pafta_sayfa, _ = _haritalar(d)
    if a.sonra:
        c, env, sp = _sonra_cizim(calisma)
        pafta_sayfa = {i: s for s, i in sp.items()}
    else:
        c = _cizim_oku(calisma / "once.dxf")
        env = Envanter(c)
    gruplar = env.ara(a.ifade, en_fazla=200)
    if not gruplar:
        print("Bulunamadı.")
        return
    for g in gruplar:
        print(f'"{g["yazi"]}" — {len(g["kayitlar"])} yerde:')
        for k in sorted(g["kayitlar"], key=lambda k: (pafta_sayfa.get(k.pafta_i, 999), k.fy, k.fx)):
            s = pafta_sayfa.get(k.pafta_i)
            yer = f"Sayfa {s}" if s else f"(sayfa numarası yok) {c.paftalar[k.pafta_i].ad}"
            etiket = env.hucre_etiketi(k) if str(k.pafta_i) in d["hucre_ozetleri"] else ""
            print(f'   {yer}: {k.id} [x={k.fx:.1f} y={k.fy:.1f} h={k.h_mm:.1f}]' + (f" hücre {etiket}" if etiket else ""))


# ---- uygula -----------------------------------------------------------------------------------------------
def _baglam(c, env, pafta_sayfa: dict[int, int]) -> str:
    """Plan doğrulaması için: tüm numaralı paftaların tam yazı listesi (her kimlik kendi 'Sayfa N' başlığı altında)."""
    parcalar = []
    for i in range(len(c.paftalar)):
        if i in pafta_sayfa:
            parcalar.append(f"Sayfa {pafta_sayfa[i]}\n" + env.pafta_metni(i, None, en_fazla=10 ** 6)[0])
    return "\n".join(parcalar)


def _plan_kontrol(plan: dict, no: int) -> list[str]:
    from motor.ai import ISLEMLER

    sorunlar = []
    if not isinstance(plan.get("islemler", []), list):
        return [f"Not #{no}: 'islemler' liste olmalı."]
    for k, isl in enumerate(plan.get("islemler", []), 1):
        ad = isl.get("islem")
        if ad == "betik":
            if not str(isl.get("kod") or "").strip() and not str(isl.get("dosya") or "").strip():
                sorunlar.append(f"Not #{no} işlem {k}: betik için 'kod' ya da 'dosya' verin.")
        elif ad == "proje_geneli":
            sorunlar.append(f"Not #{no} işlem {k}: 'proje_geneli' bu skill'de yok; 'ara' ile bulup her yazı için "
                            "yazi_degistir yazın.")
        elif ad not in ISLEMLER + ["betik"]:
            sorunlar.append(f"Not #{no} işlem {k}: bilinmeyen işlem '{ad}'.")
    return sorunlar


def _plan_bicimi_denetle(v) -> None:
    """Yanlış yere yazılan işlemler sessizce atlanmasın: plan biçimi bozuksa hiçbir şey yapılmadan söylenir."""
    ornek = ('Doğrusu: {"notlar": [{"no": 1, "plan": {"tur": "ARES değişikliği", "ozet_tr": "...", "islemler": '
             '[{"islem": "...", ...}], "cevap_en": "...", "guven": "yuksek"}}], "revizyon": {"aciklama": ""}}')
    sorun = []
    if not isinstance(v, dict):
        sorun.append("plan bir JSON nesnesi değil")
    else:
        fazla = sorted(set(v) - {"notlar", "revizeler", "revizyon"})
        if fazla:
            sorun.append(f"üst düzeyde bilinmeyen alan: {', '.join(fazla)} (işlemler notun 'plan' alanına yazılır)")
        for n in v.get("notlar") or []:
            if not isinstance(n, dict) or not isinstance(n.get("plan"), dict):
                sorun.append(f"not {n.get('no', '?') if isinstance(n, dict) else '?'}: 'plan' alanı yok")
                continue
            for k in n["plan"].get("islemler") or []:
                if not isinstance(k, dict) or not k.get("islem"):
                    sorun.append(f"not {n.get('no', '?')}: 'islem' adı yazılmamış işlem var")
                    break
        if not (v.get("notlar") or v.get("revizeler")):
            sorun.append("planda not yok")
    if sorun:
        sys.exit("HATA: Plan biçimi yanlış, HİÇBİR ŞEY UYGULANMADI:\n- " + "\n- ".join(sorun) + "\n" + ornek)


def uygula(a) -> None:
    from motor import dxf_kayit, yazdir
    from motor.ares import Cizim  # noqa: F401
    from motor.otomatik import (ELLE, HATA, UYARI, UYGULANDI, Hazirlik, NotSonucu, _excel_yaz,
                                   _plani_guncel_baglamla_dogrula, _rapor_degisiklikleri, _rapor_yaz, plan_sozlugu,
                                   revize_uygula)
    from motor.otomatik import uygula as motor_uygula
    from motor.pdf_yorumlar import Yorum
    from motor.plan_guvenligi import revize_islemlerini_dogrula

    calisma = Path(a.calisma)
    d = _durum_oku(calisma)
    sayfa_pafta, pafta_sayfa, once_sayfa = _haritalar(d)
    plan_veri = json.loads(Path(a.plan).read_text(encoding="utf-8"))
    _plan_bicimi_denetle(plan_veri)
    if Path(a.plan).resolve() != (calisma / "son-plan.json").resolve():
        shutil.copyfile(a.plan, calisma / "son-plan.json")  # 'gelistir dene' aynı planı yeni kodla yeniden koşar
    not_planlari = {int(n["no"]): n for n in plan_veri.get("notlar", [])}
    yorumlar = [Yorum(**y) for y in d["yorumlar"]] + [Yorum(**y) for y in d["yazili"]]
    bilinen = {y.no for y in yorumlar}
    sorunlar = [f"plan.json'da #{n} var ama böyle bir not yok (notlar: {sorted(bilinen)})." for n in not_planlari
                if n not in bilinen]
    for n, v in not_planlari.items():
        sorunlar += _plan_kontrol(v.get("plan") or {}, n)
    for r in plan_veri.get("revizeler", []):
        sorunlar += _plan_kontrol(r, int(r.get("no", 0)))
    if sorunlar:
        print("PLAN DÜZELTİLMELİ, hiçbir şey uygulanmadı:\n- " + "\n- ".join(sorunlar))
        sys.exit(2)

    c0 = _cizim_oku(calisma / "once.dxf")
    from motor.envanter import Envanter

    baglam = _baglam(c0, Envanter(c0), pafta_sayfa)
    notlar = []
    for y in yorumlar:
        ns = NotSonucu(y, sayfa_pafta.get(y.sayfa) if y.sayfa else None,
                       d["eslesme"].get(str(y.sayfa), [None, 0.0])[1] if y.sayfa else 0.0)
        girdi = not_planlari.get(y.no)
        if girdi is not None:
            plan = json.loads(json.dumps(girdi.get("plan") or {}))
            plan.setdefault("tur", "ARES değişikliği" if plan.get("islemler") else "Metin cevap")
            for alan in ("ozet_tr", "cevap_en", "rev_aciklama_en", "rev_aciklama_tr"):
                plan.setdefault(alan, "")
            plan.setdefault("guven", "orta")
            plan.setdefault("islemler", [])
            ns.plan = _plani_guncel_baglamla_dogrula(plan, baglam)
            if not y.sayfa:  # yazılı not: ChatGPT'nin baktığı paftalar
                sayfalar = [int(s) for s in girdi.get("sayfalar", []) if int(s) in sayfa_pafta]
                sayfalar += [int(i.get("sayfa") or 0) for i in plan["islemler"] if int(i.get("sayfa") or 0) in sayfa_pafta]
                sayfalar = list(dict.fromkeys(sayfalar))
                ns.paftalar = [sayfa_pafta[s] for s in sayfalar]
                if sayfalar:
                    ns.pafta_i, y.sayfa = ns.paftalar[0], sayfalar[0]
        notlar.append(ns)

    rev = dict(d["rev"])
    for alan in ("aciklama", "aciklama_en", "aciklama_tr", "sayfa"):
        if (plan_veri.get("revizyon") or {}).get(alan):
            rev[alan] = plan_veri["revizyon"][alan]
    eslesme = {int(s): (int(v[0]), float(v[1])) for s, v in d["eslesme"].items()}
    h = Hazirlik(dwg=calisma / d["kaynak_ad"], notlu_pdf=Path(d["notlu_pdf"]) if d["notlu_pdf"] else None, calisma=calisma,
                 once_dxf=calisma / "once.dxf", once_pdf=calisma / "once.pdf", rev=rev, tahmini=d["tahmini"],
                 once_sayfa=once_sayfa, eslesme=eslesme, sayfa_pafta=sayfa_pafta, pafta_sayfa=pafta_sayfa,
                 sayfa_sayisi=d["sayfa_sayisi"], pafta_adlari=[], hucre_ozetleri={}, pafta_listesi=d["pafta_listesi"],
                 notlar=notlar, proje=Path(d["kaynak_ad"]).stem, ai_etiketi="ChatGPT (ARES revizyon skill'i)",
                 hafizadan=0, sorulacak=len(not_planlari), hafiza=None, ai_cagrilabilir=False)
    # serbest çizim ('betik') işlemi motora bağlanır
    import motor.otomatik as oto
    import serbest

    if "betik" not in oto.CIZIM_ISLEMLERI:
        oto.CIZIM_ISLEMLERI = oto.CIZIM_ISLEMLERI + ("betik",)
    ortam = {"h": h, "calisma": calisma}
    oto.Uygulayici.betik = lambda self, ns, isl: serbest.betik_isle(self, ns, isl, ortam)
    u = motor_uygula(h, log=lambda m: None)

    # personelin düzeltme istekleri (revizeler): notlardan sonra, uygulanmış çizimin üzerine
    revizeler = []
    for k, r in enumerate(plan_veri.get("revizeler", []), 1):
        r = json.loads(json.dumps(r))
        r["no"] = int(r.get("no") or 1000 + k)
        r["islemler"], denetim = revize_islemlerini_dogrula(r.get("islemler", []), _baglam(u.c, u.env, pafta_sayfa))
        rns = revize_uygula(h, u, r, log=lambda m: None)
        for mesaj in denetim:
            from motor.otomatik import IslemSonucu

            rns.islemler.append(IslemSonucu("ön kontrol", "Belirsiz hedef uygulanmadı", HATA, [mesaj]))
        revizeler.append(r)

    # kayıt
    cikti = Path(a.cikti) if a.cikti else calisma / "cikti"
    if cikti.exists():
        shutil.rmtree(cikti, ignore_errors=True)
    cikti.mkdir(parents=True, exist_ok=True)
    ad = re.sub(r"[\\/:*?\"<>|]+", "_", Path(d["kaynak_ad"]).stem)
    yeni_dxf = cikti / f"{ad} - {u.rev['kod']}.dxf"
    dxf_kayit.kaydet(u.c.doc, yeni_dxf)
    (calisma / "sonra.json").write_text(json.dumps(
        {"dxf": str(yeni_dxf), "kimlikler": u.env.kimlik_haritasi(), "son_no": u.env._son_no,
         "sayfalar": {str(s): [u.c.paftalar[i].x0, u.c.paftalar[i].y0] for s, i in h.sayfa_pafta.items()}}),
        encoding="utf-8")
    tum = h.notlar + u.revize_notlari
    pafta_indis = {p.ad: i for i, p in enumerate(u.c.paftalar)}
    gerekli = sorted({pafta_indis[x.pafta] for x in _rapor_degisiklikleri(tum, u.sonuc) if x.pafta in pafta_indis},
                     key=lambda i: u.yeni_sayfa.get(i, 0))
    sonra_pdf = calisma / "sonra.pdf"
    dwg_isi = None
    if a.teslim:  # yeni çizimin tamamı teslim kalitesinde, filigranlı basılır; DWG aynı anda yazılır
        from concurrent.futures import ThreadPoolExecutor

        from motor.otomatik import son_sira

        dwg_isi = ThreadPoolExecutor(1).submit(_dwg_yaz, yeni_dxf, Path(d["kaynak"]))
        hepsi = son_sira(h.eslesme, yazdir.sayfa_sirasi(u.c))
        yazdir.pdf_bas(yeni_dxf, sonra_pdf, sira=hepsi, filigran=a.filigran, log=lambda m: print("  " + m, flush=True))
        sonra_sayfa = {i: n for n, i in enumerate(hepsi, 1)}
    else:
        if gerekli:
            yazdir.pdf_bas(yeni_dxf, sonra_pdf, sira=gerekli, hafif=True, log=lambda m: None)
        sonra_sayfa = {i: n for n, i in enumerate(gerekli, 1)}
    _rapor_yaz(cikti / "rapor.html", cikti, u.c, tum, u.sonuc, u.genel_uyarilar, u.rev, h.once_pdf, h.once_sayfa,
               sonra_pdf, sonra_sayfa, u.yeni_sayfa, u.elle_cumleleri,
               {"Kaynak çizim": d["kaynak_ad"],
                "Müşteri notlu PDF": Path(d["notlu_pdf"]).name if d["notlu_pdf"] else "verilmedi (yazılı notlar)",
                "Yeni çizim": (yeni_dxf.with_suffix(".dwg") if a.teslim else yeni_dxf).name, "AI": h.ai_etiketi,
                "Personel revizeleri": len(u.revize_notlari) or "yok"})
    _excel_yaz(cikti / "yorum-cevaplari.xlsx", h.notlar)
    (cikti / "plan.json").write_text(json.dumps(plan_sozlugu(h, u, revizeler), ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    # ChatGPT'nin kendi kontrolü için değişen paftaların tam görüntüleri (ızgaralı)
    kontrol = calisma / "kontrol"
    shutil.rmtree(kontrol, ignore_errors=True)
    for i in gerekli:
        n, s = sonra_sayfa[i], pafta_sayfa.get(i)
        if s is None:
            continue
        _kesit_png(sonra_pdf, n, kontrol / f"sayfa{s}-sonra.png", None, 110)
        if i in once_sayfa:
            _kesit_png(calisma / "once.pdf", once_sayfa[i], kontrol / f"sayfa{s}-once.png", None, 110)
    paket = cikti.parent / f"{ad} - {u.rev['kod']} - revizyon.zip"
    teslim_ozeti = _teslim_et(calisma, d, u.rev["kod"], cikti, yeni_dxf, sonra_pdf, dwg_isi) if a.teslim else ""
    if not a.teslim:
        with zipfile.ZipFile(paket, "w", zipfile.ZIP_DEFLATED) as z:
            for f in cikti.rglob("*"):
                if f.is_file():
                    z.write(f, f.relative_to(cikti))

    # özet (ChatGPT kullanıcıya bunu anlatır ve gerekirse planı düzeltir)
    print(f"Revizyon {u.rev['kod']} ({u.rev['tarih']}) uygulandı. Revizyon açıklaması: {u.rev.get('aciklama_en', '')}")
    sayac: dict[str, int] = {}
    for ns in tum:
        etiket = f"#{ns.yorum.no}" if ns in h.notlar else f"Revize #{ns.yorum.no}"
        sayac[ns.durum] = sayac.get(ns.durum, 0) + (1 if ns in h.notlar else 0)
        print(f"\n{etiket} [{ns.durum}] {ns.yorum.metin[:160]}")
        for i in ns.islemler:
            print(f"   - {i.durum}: {i.islem}: {i.aciklama}")
            for ay in i.ayrinti[:4]:
                print(f"       · {ay}")
    for g in u.genel_uyarilar + d.get("uyarilar", []):
        print("GENEL UYARI:", g)
    print("\nNot durumları: " + ", ".join(f"{v} {k.lower()}" for k, v in sayac.items() if v))
    eksik = [y.no for y in yorumlar if y.no not in not_planlari]
    if eksik:
        print("Planı verilmeyen notlar (hiçbir şey yapılmadı): " + ", ".join(f"#{n}" for n in eksik))
    if u.rev["kod"].endswith("F"):
        damga = len(u.c.on_proje_damgalari())
        if damga:
            print(f"\nDİKKAT: {u.rev['kod']} final revizyon ama {damga} yerde 'PRELIMINARY DRAWING' damgası duruyor. Kaldırılsın mı "
                  "diye kullanıcıya sor; evet derse plana 'on_proje_damgasini_sil' işlemini ekleyip yeniden uygula.")
    plansiz = sorted({n.yorum.no for n in h.notlar} - {int(k["no"]) for k in plan_veri.get("notlar") or []})
    if plansiz:
        print(f"\nDİKKAT: {len(plansiz)} nota plan verilmedi, çizimde karşılıkları YOK: #" + ", #".join(map(str, plansiz))
              + ". Kullanıcı yalnız bir kısmını istemediyse bunları da planlayıp yeniden uygula.")
    print(f"\nKontrol görüntüleri (önce/sonra, ızgaralı): {kontrol}" if gerekli else "\nÇizimde değişiklik yok.")
    if a.teslim:
        print(teslim_ozeti)
    else:
        print(f"Yeni DXF: {yeni_dxf}")
        print(f"Rapor: {cikti / 'rapor.html'}")
        print(f"Cevap listesi: {cikti / 'yorum-cevaplari.xlsx'}")
        print(f"Hepsi tek dosyada: {paket}")
    _ = (UYGULANDI, UYARI, ELLE)
    (calisma / "son-cikti.json").write_text(json.dumps({"dxf": str(yeni_dxf)}), encoding="utf-8")


# ---- teslim (masaüstü): yeni DWG + PDF + rapor asıl çizimin yanına ------------------------------------------------
def _yazi_sayilari(dxf: Path) -> dict[str, int]:
    import ezdxf

    say = {"TEXT": 0, "MTEXT": 0, "INSERT": 0, "LINE": 0}
    for e in ezdxf.readfile(dxf).modelspace():
        if e.dxftype() in say:
            say[e.dxftype()] += 1
    return say


def _dwg_yaz(dxf: Path, kaynak: Path) -> tuple[Path | None, str]:
    """DXF'i kaynak çizimin sürümünde DWG'ye çevirir ve geri okuyarak denetler. Döner: (dwg ya da None, sorun)."""
    from motor import oda

    dwg = dxf.with_name("yeni.dwg")
    try:
        oda.dxf_to_dwg(dxf, dwg, oda.dwg_surumu(kaynak) if kaynak.suffix.lower() == ".dwg" else "ACAD2004")
        geri = dxf.with_name("geri-okuma.dxf")
        oda.dwg_to_dxf(dwg, geri)
        beklenen, bulunan = _yazi_sayilari(dxf), _yazi_sayilari(geri)
        geri.unlink(missing_ok=True)
        if beklenen != bulunan:
            return None, f"yazılan DWG geri okununca eksik çıktı (beklenen {beklenen}, bulunan {bulunan})"
        return dwg, ""
    except FileNotFoundError:
        return None, "DWG yazıcı (ODA File Converter) kurulu değil: ares_ortam, paketleri_kur=true"
    except Exception as e:  # noqa: BLE001
        return None, f"DWG yazılamadı ({type(e).__name__}: {e})"


def _teslim_et(calisma: Path, d: dict, kod: str, cikti: Path, yeni_dxf: Path, pdf: Path, dwg_isi) -> str:
    import dosyalar

    kaynak = Path(d["kaynak"])
    dwg, sorun = dwg_isi.result()
    cizim = dwg or yeni_dxf
    ekler = [cizim.suffix, ".pdf", " - rapor"]
    kayit = calisma.parent / "uretilen.json"
    bizim = {str(y).casefold() for y in d.get("uretilen") or []}
    ad = dosyalar.yeni_ad(kaynak.stem, kod, d.get("onceki_kod", ""))
    klasor = kaynak.parent
    rapor = None
    for deneme in (klasor, Path.home() / "Documents" / "Aktif ARES revizyonları"):
        try:
            deneme.mkdir(parents=True, exist_ok=True)
            son_ad = dosyalar.bos_ad(deneme, ad, ekler, bizim)
            hedefler = [deneme / (son_ad + e) for e in ekler]
            shutil.copyfile(cizim, hedefler[0])
            shutil.copyfile(pdf, hedefler[1])
            rapor = hedefler[2]
            rapor.mkdir(exist_ok=True)
            for f in cikti.rglob("*"):
                if f.is_file() and f.suffix.lower() not in (".dxf", ".dwg"):
                    (rapor / f.relative_to(cikti)).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(f, rapor / f.relative_to(cikti))
            break
        except OSError as e:
            hata, rapor = e, None
    if rapor is None:
        sys.exit(f"HATA: yeni dosyalar yazılamadı: {hata}. Sonuç çalışma klasöründe: {cikti}")
    d["uretilen"] = list(dict.fromkeys((d.get("uretilen") or []) + [str(h) for h in hedefler]))
    _durum_yaz(calisma, d)
    dosyalar.uretilenlere_ekle(kayit, hedefler)
    tur = "DWG" if dwg else "DXF"
    satirlar = [f"Yeni {tur}: {hedefler[0]}", f"Yeni PDF: {hedefler[1]}", f"Rapor: {rapor / 'rapor.html'}",
                f"Cevap listesi: {rapor / 'yorum-cevaplari.xlsx'}", f"Asıl çizim değişmedi: {kaynak}"]
    if sorun:
        satirlar.insert(1, f"UYARI: çizim DXF olarak verildi; {sorun}.")
    return "\n".join(satirlar)


def pdf_yap(a) -> None:
    """Çizimi değiştirmeden PDF'e basar (filigranlı), çizimin yanına yazar."""
    import dosyalar

    from motor import yazdir
    from motor.ares import antet_tanisi

    kaynak = Path(a.cizim)
    if not kaynak.is_file() or kaynak.suffix.lower() not in (".dwg", ".dxf"):
        sys.exit(f"HATA: DWG ya da DXF bulunamadı: {kaynak}")
    calisma = Path(a.calisma)
    calisma.mkdir(parents=True, exist_ok=True)
    dxf = calisma / "pdf-icin.dxf"
    if kaynak.suffix.lower() == ".dwg":
        dwg_oku(kaynak, dxf)
    else:
        shutil.copyfile(kaynak, dxf)
    c = _cizim_oku(dxf)
    if not c.paftalar:
        sys.exit("HATA: Çizimde antet bloğu olan pafta bulunamadı. " + antet_tanisi(c.doc))
    gecici = calisma / "pdf-icin.pdf"
    yazdir.pdf_bas(dxf, gecici, cizim=c, filigran=a.filigran, log=lambda m: print("  " + m, flush=True))
    hedef = kaynak.parent / (dosyalar.bos_ad(kaynak.parent, kaynak.stem, [".pdf"], set()) + ".pdf")
    shutil.copyfile(gecici, hedef)
    dosyalar.uretilenlere_ekle(calisma.parent / "uretilen.json", [hedef])
    print(f"Yeni PDF: {hedef} ({len(c.paftalar)} sayfa" + (f", filigran: {a.filigran}" if a.filigran else ", filigransız") + ")")


# ---- ortam (Windows) ----------------------------------------------------------------------------------------------
ODA_ADRESI = "https://www.opendesign.com/guestfiles/get?filename=ODAFileConverter_QT6_vc16_amd64dll.msi"


def _oda_kur() -> str:
    """ODA File Converter'ı (ücretsiz DWG/DXF dönüştürücü) üreticisinin sitesinden indirir, dijital imzasını doğrular ve
    dosyalarını %LOCALAPPDATA%\\AktifSkills\\oda altına çıkarır (sisteme program kurulmaz, yönetici izni gerekmez)."""
    import subprocess

    hedef = Path(os.environ["LOCALAPPDATA"]) / "AktifSkills" / "oda"
    betik = r"""
$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$hedef = $env:ODA_HEDEF; $yeni = "$hedef-yeni"; $msi = Join-Path $env:TEMP ("oda-" + [guid]::NewGuid().ToString('N') + ".msi")
try {
  Invoke-WebRequest -UseBasicParsing $env:ODA_ADRES -OutFile $msi
  $imza = Get-AuthenticodeSignature $msi
  if ($imza.Status -ne 'Valid' -or $imza.SignerCertificate.Subject -notmatch 'O=OPEN DESIGN ALLIANCE') { throw "imza dogrulanamadi: $($imza.Status)" }
  if (Test-Path $yeni) { Remove-Item -Recurse -Force $yeni }
  New-Item -ItemType Directory -Force $yeni | Out-Null
  $p = Start-Process msiexec.exe -ArgumentList @('/a', "`"$msi`"", '/qn', "TARGETDIR=`"$yeni`"") -Wait -PassThru -WindowStyle Hidden
  if ($p.ExitCode -ne 0) { throw "msiexec $($p.ExitCode)" }
  $exe = Get-ChildItem $yeni -Recurse -Filter ODAFileConverter.exe | Select-Object -First 1
  if (-not $exe) { throw 'ODAFileConverter.exe cikmadi' }
  if (Test-Path $hedef) { Remove-Item -Recurse -Force $hedef }
  if ($exe.DirectoryName -eq (Get-Item $yeni).FullName) { Move-Item $yeni $hedef } else { Move-Item $exe.DirectoryName $hedef; Remove-Item -Recurse -Force $yeni }
  Get-ChildItem $hedef -Filter *.msi | Remove-Item -Force
} finally { if (Test-Path $msi) { Remove-Item -Force $msi } }
"""
    hedef.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", betik],
                       env=dict(os.environ, ODA_HEDEF=str(hedef), ODA_ADRES=ODA_ADRESI), stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=1500, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode or not (hedef / "ODAFileConverter.exe").is_file():
        return "kurulamadı: " + ((r.stderr or r.stdout).decode("utf-8", "replace").strip()[:400] or f"kod {r.returncode}")
    sorun = _oda_dene(hedef)
    if sorun:  # çalışmayan kopya kalırsa her işte yeniden denenir ve "DWG yazma: var" denir
        import shutil

        shutil.rmtree(hedef, ignore_errors=True)
        return "kurulamadı: " + sorun
    return "kuruldu ve denendi"


VC_DOSYALARI = ("vcruntime140_1.dll", "msvcp140_1.dll", "msvcp140_2.dll")  # ODA'nın istediği ama yanında getirmediği dosyalar


def _oda_dene(klasor: Path) -> str:
    """İndirilen ODA ile küçük bir çizimi DWG'ye çevirip geri okur. Döner: sorun ("" = çalışıyor)."""
    import importlib.util
    import shutil
    import tempfile

    sistem = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    eksik = [d for d in VC_DOSYALARI if not (klasor / d).is_file() and not (sistem / d).is_file()]
    for d in list(eksik):
        if (Path(sys.base_prefix) / d).is_file():  # Python kendi kopyasıyla gelir
            shutil.copyfile(Path(sys.base_prefix) / d, klasor / d)
            eksik.remove(d)
    if importlib.util.find_spec("ezdxf") is None:
        return ""  # Python paketleri kurulamamış: o zaten ayrıca bildiriliyor
    if str(KOK) not in sys.path:
        sys.path.insert(0, str(KOK))
    try:
        import ezdxf

        from motor import oda

        with tempfile.TemporaryDirectory() as g:
            belge = ezdxf.new("R2018")
            belge.modelspace().add_text("DENEME ğüşİ")
            belge.saveas(Path(g) / "a.dxf")
            oda.dxf_to_dwg(Path(g) / "a.dxf", Path(g) / "a.dwg")
            oda.dwg_to_dxf(Path(g) / "a.dwg", Path(g) / "b.dxf")
            if [e.dxf.text for e in ezdxf.readfile(Path(g) / "b.dxf").modelspace().query("TEXT")] != ["DENEME ğüşİ"]:
                return "deneme çizimi bozuk çıktı"
    except Exception as e:  # noqa: BLE001
        if eksik:
            return (f"bilgisayarda Windows bileşeni eksik ({', '.join(eksik)}). Bilgi işlem 'Microsoft Visual C++ 2015-2022 "
                    "Redistributable (x64)' kurunca DWG yazılabilir; o zamana kadar yeni çizim DXF olarak verilir")
        return f"program bu bilgisayarda çalışmadı ({type(e).__name__}: {str(e)[:200]})"
    return ""


def _oda_yolu() -> Path | None:
    if str(KOK) not in sys.path:
        sys.path.insert(0, str(KOK))
    from motor.yollar import oda_exe

    try:
        return oda_exe()
    except FileNotFoundError:
        return None


def ortam(a) -> None:
    import platform
    import subprocess

    if str(KOK) not in sys.path:
        sys.path.insert(0, str(KOK))
    eksik = eksik_paketler(hepsi=a.kur)
    if a.kur and eksik:
        print("Python paketleri kuruluyor: " + ", ".join(eksik), flush=True)
        komut = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--quiet"]
        r = subprocess.run(komut + eksik, stdin=subprocess.DEVNULL, capture_output=True, timeout=1500)
        if r.returncode:  # bu Python sürümü için o sürüm yoksa sürümsüz dene
            r = subprocess.run(komut + [p.split("==")[0] for p in eksik], stdin=subprocess.DEVNULL, capture_output=True, timeout=1500)
        if r.returncode:
            print("pip hatası: " + (r.stderr or r.stdout).decode("utf-8", "replace").strip()[-800:])
        import importlib

        importlib.invalidate_caches()
        eksik = eksik_paketler()
    if a.kur and sys.platform == "win32" and _oda_yolu() is None:
        print("DWG yazıcı (ODA File Converter) indiriliyor...", flush=True)
        print("DWG yazıcı " + _oda_kur(), flush=True)
    oda = _oda_yolu()
    print(f"Python {platform.python_version()} ({platform.architecture()[0]})")
    print("Eksik Python paketleri: " + (", ".join(eksik) or "yok"))
    print("DWG okuma: " + ("var" if oda or (_wasm_yolu() and "wasmtime==51.0.0" not in eksik) else "yok"))
    print("DWG yazma: " + ("var" if oda else "yok (yeni çizim DXF olarak verilir)"))
    print("ARES Commander gerekmez: çizim dosyası doğrudan işlenir.")
    if eksik or not oda:
        print("\nEKSİK VAR: ares_ortam aracını paketleri_kur=true ile çalıştır (komut satırında: ortam --kur).")
    else:
        print("\nHAZIR: ares_hazirla ile başlayın.")


# ---- öğrenme ve kendini geliştirme -----------------------------------------------------------------------------
OGRENILENLER = "references/ogrenilenler.md"


def _hazirla_argv(a) -> list[str]:
    """'gelistir dene' için hazirla'nın argümanları (yollar mutlak)."""
    argv = ["hazirla", "--cizim", str(Path(a.cizim or a.dxf).resolve())]
    if a.pdf:
        argv += ["--pdf", str(Path(a.pdf).resolve())]
    for n in a.not_ or []:
        argv += ["--not", n]
    if a.notlar_dosyasi:
        argv += ["--notlar-dosyasi", str(Path(a.notlar_dosyasi).resolve())]
    for alan in ("kod", "tarih", "tasarlayan", "cizen", "kontrol", "onaylayan", "talep_eden"):
        if getattr(a, alan):
            argv += [f"--{alan.replace('_', '-')}", getattr(a, alan)]
    return argv


def ogrenilenleri_oku(gelisim: Path) -> str:
    """Kalıcı kurallar: skill'in references/ogrenilenler.md'si + bu sohbette eklenenler (geliştirme kopyası) +
    kullanıcının yüklediği ogrenilenler*.md (skill henüz güncellenmediyse önceki sohbetten getirilen dosya)."""
    kaynaklar = [SKILL_KOKU / OGRENILENLER, gelisim / "skill" / OGRENILENLER]
    if Path("/mnt/data").is_dir():
        kaynaklar += sorted(Path("/mnt/data").glob("ogrenilenler*.md"))
    gorulen, satirlar = set(), []
    for k in kaynaklar:
        if not k.exists():
            continue
        for satir in k.read_text(encoding="utf-8").splitlines():
            if satir.startswith("- ") and satir.strip() not in gorulen:
                gorulen.add(satir.strip())
                satirlar.append(satir.strip())
    return "\n".join(satirlar)


def _gelisim_kopyasi(gelisim: Path) -> Path:
    """Skill'in düzenlenebilir kopyası (ChatGPT'de skill klasörü salt okunurdur)."""
    hedef = gelisim / "skill" / SKILL_KOKU.name
    if not hedef.exists():
        shutil.copytree(SKILL_KOKU, hedef, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for f in Path("/mnt/data").glob("ogrenilenler*.md") if Path("/mnt/data").is_dir() else []:
            mevcut = (hedef / OGRENILENLER).read_text(encoding="utf-8")
            ekler = [s for s in f.read_text(encoding="utf-8").splitlines() if s.startswith("- ") and s not in mevcut]
            if ekler:
                (hedef / OGRENILENLER).write_text(mevcut.rstrip() + "\n" + "\n".join(ekler) + "\n", encoding="utf-8")
    # ogrenilenleri_oku'nun baktığı yer
    bag = gelisim / "skill" / OGRENILENLER
    bag.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(hedef / OGRENILENLER, bag)
    return hedef


def ogren(a) -> None:
    gelisim = Path(a.gelisim)
    kopya = _gelisim_kopyasi(gelisim)
    dosya = kopya / OGRENILENLER
    metin = dosya.read_text(encoding="utf-8")
    kural = " ".join(a.kural.split())
    satir = f"- {kural}" + (f" (neden: {' '.join(a.neden.split())})" if a.neden else "") + f" [{dt.date.today():%d.%m.%Y}]"
    if f"- {kural}" in metin:
        print("Bu kural zaten var; eklenmedi.")
        return
    dosya.write_text(metin.rstrip() + "\n" + satir + "\n", encoding="utf-8")
    shutil.copyfile(dosya, gelisim / "skill" / OGRENILENLER)
    disari = Path("/mnt/data/ogrenilenler.md") if Path("/mnt/data").is_dir() else gelisim / "ogrenilenler.md"
    shutil.copyfile(dosya, disari)
    if os.environ.get("ARESREV_MASAUSTU"):
        print(f"Kural eklendi: {satir}\nBu bilgisayarda sonraki işlerde de geçerli.")
        return
    print(f"Kural eklendi: {satir}\nBu sohbette hemen geçerli. Kalıcı olması için 'gelistir paketle' ile yeni skill sürümü "
          f"yapılmalı. Ara çözüm: {disari} dosyası bir sonraki sohbete çizimle birlikte yüklenirse orada da uygulanır.")


def _derleme_denetimi(kok: Path) -> list[str]:
    hatalar = []
    for f in sorted((kok / "scripts").rglob("*.py")):
        if "tekerlekler" in f.parts:
            continue
        try:  # bellekte derlenir: diske .pyc yazılmaz (Windows'ta ortak geçici dosya kilitlenebiliyordu)
            compile(f.read_bytes(), str(f), "exec")
        except (SyntaxError, ValueError) as e:
            hatalar.append(f"{f.relative_to(kok)}: {type(e).__name__}: {getattr(e, 'msg', None) or e}")
    return hatalar


def _yazilar(dxf: Path):
    from collections import Counter

    import ezdxf

    c = Counter()
    doc = ezdxf.readfile(dxf)
    for lay in doc.layouts:
        for e in lay:
            t = e.dxftype()
            if t == "TEXT":
                c[e.dxf.text.strip()] += 1
            elif t == "MTEXT":
                c[e.plain_text().strip()] += 1
            elif t == "INSERT":
                for at in e.attribs:
                    c[at.dxf.text.strip()] += 1
    return c


def gelistir(a) -> None:
    import subprocess

    gelisim = Path(a.gelisim)
    if a.eylem == "baslat":
        kopya = _gelisim_kopyasi(gelisim)
        print(f"Skill'in düzenlenebilir kopyası: {kopya}\n"
              f"  araç: {kopya / 'scripts' / 'aresrev.py'}\n  serbest çizim: {kopya / 'scripts' / 'serbest.py'}\n"
              f"  motor: {kopya / 'scripts' / 'motor'}\n  talimatlar: {kopya / 'SKILL.md'}, {kopya / 'references'}\n"
              f"  öğrenilenler: {kopya / OGRENILENLER}\n"
              "Değişikliği bu kopyada yap, sonra 'gelistir dene' ile son işi yeni kodla yeniden koş.")
        return
    kopya = _gelisim_kopyasi(gelisim)
    hatalar = _derleme_denetimi(kopya)
    if hatalar:
        print("SÖZDİZİMİ HATASI, düzelt:\n- " + "\n- ".join(hatalar))
        sys.exit(2)
    if a.eylem == "dene":
        calisma = Path(a.calisma)
        d = _durum_oku(calisma)
        if not d.get("hazirla_argv"):
            sys.exit("HATA: son 'hazirla' bilgisi yok; önce hazirla/uygula çalıştırın.")
        deneme = gelisim / "deneme"
        arac = [sys.executable, str(kopya / "scripts" / "aresrev.py")]
        ortam = dict(os.environ, PYTHONIOENCODING="utf-8")
        if _wasm_yolu():  # yeni kod da aynı DWG okuyucusunu kullansın
            ortam.setdefault("ARESREV_DWG2DXF_WASM", str(_wasm_yolu()))
        r = subprocess.run(arac + d["hazirla_argv"] + ["--calisma", str(deneme), "--gelisim", str(gelisim)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=ortam)
        if r.returncode:
            print("YENİ KODLA 'hazirla' BAŞARISIZ:\n" + (r.stdout + r.stderr)[-4000:])
            sys.exit(2)
        plan = Path(a.plan) if a.plan else calisma / "son-plan.json"
        if not plan.exists():
            print("Yeni kodla 'hazirla' çalıştı (uygulanacak plan yok).\n" + r.stdout[-3000:])
            return
        r = subprocess.run(arac + ["uygula", "--plan", str(plan), "--calisma", str(deneme), "--gelisim", str(gelisim)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=ortam)
        print(("YENİ KODLA 'uygula' BAŞARISIZ:\n" if r.returncode else "Yeni kodla sonuç:\n") + (r.stdout + r.stderr)[-6000:])
        if r.returncode:
            sys.exit(2)
        once, sonra = calisma / "son-cikti.json", deneme / "son-cikti.json"
        if once.exists() and sonra.exists() and not a.plan:
            eski = _yazilar(Path(json.loads(once.read_text(encoding="utf-8"))["dxf"]))
            yeni = _yazilar(Path(json.loads(sonra.read_text(encoding="utf-8"))["dxf"]))
            giden, gelen = eski - yeni, yeni - eski
            print(f"\nKARŞILAŞTIRMA (aynı plan, eski kod -> yeni kod): {sum(giden.values())} yazı gitti, "
                  f"{sum(gelen.values())} yazı geldi.")
            for t, n in list(giden.items())[:15]:
                print(f"  - gitti ({n}): {t[:120]}")
            for t, n in list(gelen.items())[:15]:
                print(f"  + geldi ({n}): {t[:120]}")
            print("Fark yalnız amaçladığın değişiklikse geliştirme tamam; değilse kodu düzelt ve yeniden dene. "
                  f"Kontrol görüntüleri: {deneme / 'kontrol'}")
        return
    # paketle
    if not a.aciklama:
        sys.exit("HATA: --aciklama gerekli (bu sürümde ne değişti, kullanıcının anlayacağı dille).")
    on_bilgi = (kopya / "SKILL.md").read_text(encoding="utf-8").split("---", 2)
    aciklama = next((s.split(":", 1)[1].strip() for s in (on_bilgi[1] if len(on_bilgi) > 2 else "").splitlines()
                     if s.startswith("description:")), "")
    if not 1 <= len(aciklama) <= 1024:
        sys.exit(f"HATA: SKILL.md açıklaması (description) {len(aciklama)} karakter; ChatGPT 1-1024 karakter kabul "
                 "ediyor, yoksa zip 'Geçersiz beceri' diye reddedilir. Kısaltıp yeniden çalıştır.")
    surum_dosyasi = kopya / "SURUM"
    try:
        no = int(surum_dosyasi.read_text(encoding="utf-8").split()[0]) + 1
    except Exception:
        no = 2
    bugun = dt.date.today().strftime("%d.%m.%Y")
    surum_dosyasi.write_text(f"{no} ({bugun})\n", encoding="utf-8")
    deg = kopya / "DEGISIKLIKLER.md"
    eski = deg.read_text(encoding="utf-8") if deg.exists() else "# Değişiklikler\n"
    baslik, _, govde = eski.partition("\n")
    deg.write_text(f"{baslik}\n\n## Sürüm {no} — {bugun}\n- {' '.join(a.aciklama.split())}\n{govde}", encoding="utf-8")
    hedef = (Path("/mnt/data") if Path("/mnt/data").is_dir() else gelisim) / f"{SKILL_KOKU.name}-s{no}.zip"
    with zipfile.ZipFile(hedef, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(kopya.rglob("*")):
            if not f.is_file() or "__pycache__" in f.parts or f.suffix == ".pyc":
                continue
            ad = (Path(SKILL_KOKU.name) / f.relative_to(kopya)).as_posix()
            bilgi = zipfile.ZipInfo.from_file(f, ad)
            bilgi.external_attr = (0o100755 if f.name == "dwg2dxf" else 0o100644) << 16
            bilgi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(bilgi, f.read_bytes())
    print(f"Yeni skill sürümü {no}: {hedef} ({hedef.stat().st_size / 1e6:.1f} MB)\n"
          f"Kullanıcıya ver: ChatGPT çalışma alanının yöneticisi bu zip ile Skills sayfasındaki {SKILL_KOKU.name} skill'ini "
          "güncellediğinde değişiklik herkes için kalıcı olur (o zamana kadar yalnız bu sohbette geçerli).")


def main(argv=None) -> None:
    ana = argparse.ArgumentParser(prog="aresrev", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    alt = ana.add_subparsers(dest="komut", required=True)

    h = alt.add_parser("hazirla", help="çizimi ve notları oku, paftaları bas, sayfaları eşle")
    h.add_argument("--cizim", help="ARES çizimi: DWG (doğrudan) ya da DXF")
    h.add_argument("--dxf", help="eski ad: --cizim ile aynı")
    h.add_argument("--pdf", help="müşterinin notlu PDF'i (PDF yorumları)")
    h.add_argument("--not", dest="not_", action="append", help="yazılı not (birden çok verilebilir; her satır bir not)")
    h.add_argument("--notlar-dosyasi", help="yazılı notlar dosyası (her satır bir not)")
    h.add_argument("--kod", help="yeni revizyon kodu (varsayılan: antetteki son revizyondan bir sonraki, ör. 1T)")
    h.add_argument("--tarih", help="revizyon tarihi GG.AA.YYYY (varsayılan: bugün)")
    for alan in ("tasarlayan", "cizen", "kontrol", "onaylayan"):
        h.add_argument(f"--{alan}", help="antet imza alanı (varsayılan: son revizyon satırındaki)")
    h.add_argument("--talep-eden", help="revizyon listesindeki talep eden (varsayılan: Customer)")

    h.add_argument("--bastan", action="store_true", help="projenin daha önce hazırlanmış revizyonu olsa da baştan yap")

    p = alt.add_parser("pafta", help="paftanın yazı listesi ve ızgaralı görüntüsü")
    p.add_argument("--sayfa", type=int, required=True, help="sayfa numarası (müşteri PDF'indeki; PDF yoksa antet sırası)")
    p.add_argument("--bolge", help="yakınlaştırma: x0,y0,x1,y1 (soldan/üstten %%)")
    p.add_argument("--ilgi", help="yazı çoksa bu metinle ilgili olanları öne al")
    p.add_argument("--en-fazla", type=int, default=700, help="listelenecek en fazla yazı")
    p.add_argument("--dpi", type=int, default=130)
    p.add_argument("--sonra", action="store_true", help="son 'uygula' sonrasındaki hali (revize için kimlikler)")

    r = alt.add_parser("ara", help="projede yazı ara")
    r.add_argument("ifade", nargs="+", help="aranacak ifadeler (büyük/küçük harf ve boşluk önemsiz)")
    r.add_argument("--sonra", action="store_true", help="son 'uygula' sonrasındaki halde ara")

    u = alt.add_parser("uygula", help="plan.json'u uygula, yeni DXF + rapor üret")
    u.add_argument("--plan", required=True, help="plan.json (biçim: references/plan-bicimi.md)")
    u.add_argument("--cikti", help="çıktı klasörü (varsayılan: <calisma>/cikti)")
    u.add_argument("--teslim", action="store_true", help="(masaüstü) yeni DWG + filigranlı PDF + rapor asıl çizimin yanına")
    u.add_argument("--filigran", default="www.aktif.net", help="--teslim PDF'inin filigranı ('' = filigransız)")

    y = alt.add_parser("pdf", help="çizimi değiştirmeden PDF'e bas (çizimin yanına)")
    y.add_argument("--cizim", required=True)
    y.add_argument("--filigran", default="www.aktif.net", help="'' = filigransız")

    k = alt.add_parser("ortam", help="gerekli paketler ve DWG yazıcı kurulu mu")
    k.add_argument("--kur", action="store_true", help="eksikleri kur")

    o = alt.add_parser("ogren", help="kalıcı kural ekle (öğrenilenler)")
    o.add_argument("--kural", required=True, help="genel kural: benzer her projede doğru olan, tek cümle")
    o.add_argument("--neden", help="kuralın çıktığı durum (kısa)")

    g = alt.add_parser("gelistir", help="skill'in kendisini geliştir")
    g.add_argument("eylem", choices=["baslat", "dene", "paketle"],
                   help="baslat: düzenlenebilir kopya; dene: son işi yeni kodla koş ve karşılaştır; paketle: yeni sürüm zip'i")
    g.add_argument("--plan", help="dene: son plan yerine bu planı koş (yeni özelliği denemek için)")
    g.add_argument("--aciklama", help="paketle: bu sürümde ne değişti")

    for alt_ayr in (h, p, r, u, y, k, o, g):
        alt_ayr.add_argument("--calisma", default=VARSAYILAN_CALISMA, help=f"çalışma klasörü (varsayılan {VARSAYILAN_CALISMA})")
        alt_ayr.add_argument("--gelisim", default=VARSAYILAN_GELISIM,
                             help=f"skill geliştirme klasörü (varsayılan {VARSAYILAN_GELISIM})")
    a = ana.parse_args(argv)
    if a.komut == "ortam":
        ortam(a)
        return
    _kur()
    {"hazirla": hazirla, "pafta": pafta, "ara": ara, "uygula": uygula, "ogren": ogren,
     "gelistir": gelistir, "pdf": pdf_yap}[a.komut](a)


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass
    main()
