"""Aktif SEE araç sunucusu (MCP, stdio): ChatGPT masaüstü uygulaması bu süreci eklentiyle birlikte başlatır.

Yapay zekâ SEE işini komut satırıyla değil bu araçlarla yapar. Araçlar yalnız skill'in seerev.py komutlarını çalıştırır;
genel komut çalıştırma ya da dosya okuma/yazma aracı YOKTUR. SEE'yi seerev.py gizli açar ve projenin kopyasında çalışır.

Uzun işler (SEE'den okuma, SEE'de uygulama) arka planda sürer: araç en çok BEKLEME sn bekler, bitmediyse "sürüyor" der;
sonuç see_is_durumu ile alınır (uygulamanın araç zaman aşımı 60 sn).
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

EKLENTI = Path(__file__).resolve().parent.parent
SKILL = EKLENTI / "skills" / "aktif-see-revizyon"
SEEREV = SKILL / "scripts" / "seerev.py"
VERI = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "AktifSkills"
DURUM = VERI / "son-is.json"
GELISIM = VERI / "gelisim"  # öğrenilen kurallar eklenti güncellense de kalır
BEKLEME = 45.0
SORU_KODU = 3  # seerev: iş başlamadı, önce kullanıcıya sorulacak
ESKI_IS = 600.0  # sonucu bundan uzun süre önce verilmiş iş yeniden sorulursa eski olduğu söylenir (sn)
EN_FAZLA_METIN = 60000
EN_FAZLA_GORSEL = 4


class AracHatasi(Exception):
    pass


# ---- iş durumu ----------------------------------------------------------------------------------------------
_surec: subprocess.Popen | None = None
_kilit = threading.Lock()
_durum_kilidi = threading.Lock()


def _durum() -> dict:
    try:
        return json.loads(DURUM.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _durum_yaz(d: dict) -> None:
    VERI.mkdir(parents=True, exist_ok=True)
    DURUM.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def _durum_ekle(basladi, **alanlar) -> None:
    """Aynı işin kaydına alan ekler; bu sırada başka iş başladıysa dokunmaz."""
    with _durum_kilidi:
        d = _durum()
        if d.get("basladi") == basladi:
            _durum_yaz({**d, **alanlar})


def _calisma() -> Path:
    c = _durum().get("calisma")
    if not c or not (Path(c) / "durum.json").is_file():
        raise AracHatasi("Hazırlanmış proje yok. Önce see_hazirla aracını .sep dosyasının yoluyla çalıştır.")
    return Path(c)


def _calisiyor(d: dict) -> bool:
    if _surec is not None:
        return _surec.poll() is None
    pid = d.get("pid")
    if not pid or "kod" in d or sys.platform != "win32":
        return False
    k = ctypes.WinDLL("kernel32")
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x1000, False, int(pid))
    if not h:
        return False
    kod = ctypes.c_ulong()
    k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(kod))
    k.CloseHandle(ctypes.c_void_p(h))
    return kod.value == 259


def _komut(calisma: Path | None, *argv: str) -> list[str]:
    ek = ["--gelisim", str(GELISIM)] + (["--calisma", str(calisma)] if calisma else [])
    return [sys.executable, "-u", str(SEEREV), *argv, *ek]


def _ayar() -> dict:
    ortam = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    return {"stdin": subprocess.DEVNULL, "env": ortam, "cwd": str(VERI),
            "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}


def _kisa(calisma: Path | None, *argv: str) -> str:
    VERI.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(_komut(calisma, *argv), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=55, **_ayar())
    metin = r.stdout.decode("utf-8", "replace").replace("\r\n", "\n").strip()
    if r.returncode:
        raise AracHatasi(metin or f"seerev çıkış kodu {r.returncode}")
    return metin


def _uzun(tur: str, calisma: Path, *argv: str) -> list[dict]:
    global _surec
    with _kilit:
        if _calisiyor(_durum()):
            raise AracHatasi("Önceki SEE işi sürüyor; see_is_durumu ile bitmesini bekle.")
        VERI.mkdir(parents=True, exist_ok=True)
        gunluk = VERI / "son-is.txt"
        with open(gunluk, "wb") as f:
            _surec = subprocess.Popen(_komut(calisma, *argv), stdout=f, stderr=subprocess.STDOUT, **_ayar())
        _durum_yaz({"tur": tur, "calisma": str(calisma), "gunluk": str(gunluk), "pid": _surec.pid, "basladi": time.time()})
        threading.Thread(target=_sonucu_yaz, args=(_surec, _durum()), daemon=True).start()
    return is_durumu({})


def _sonucu_yaz(surec: subprocess.Popen, d: dict) -> None:
    """Çıkış kodu dosyaya yazılır: sunucu yeniden başlasa da iş bitti mi, yarıda mı kesildi bilinir."""
    _durum_ekle(d.get("basladi"), kod=surec.wait())


def is_durumu(_a: dict) -> list[dict]:
    d = _durum()
    if not d.get("gunluk"):
        raise AracHatasi("Başlatılmış iş yok.")
    bitis = time.monotonic() + BEKLEME
    while _calisiyor(d) and time.monotonic() < bitis:
        time.sleep(0.3)
    metin = Path(d["gunluk"]).read_bytes().decode("utf-8", "replace").replace("\r\n", "\n").strip()
    if _calisiyor(d):
        gecen = int(time.time() - d.get("basladi", time.time()))
        son = "\n".join(metin.splitlines()[-12:])
        return [_metin(f"SÜRÜYOR ({gecen} sn). Kullanıcıya bir şey sormadan see_is_durumu aracını hemen yeniden çağır.\n\n{son}")]
    kod = _surec.returncode if _surec is not None else d.get("kod")
    if kod is None:
        raise AracHatasi("İş yarıda kesildi (ChatGPT uygulaması kapanmış olabilir). Asıl proje değişmedi; aynı aracı yeniden "
                         "çalıştır.\n\n" + metin[-3000:])
    if kod == SORU_KODU:
        return [_metin(metin)]
    onceki = d.get("verildi")
    if not onceki:
        _durum_ekle(d.get("basladi"), kod=kod, verildi=time.time())
    if kod:
        raise AracHatasi(metin or f"seerev çıkış kodu {kod}")
    bas = "BİTTİ."
    if onceki and time.time() - onceki > ESKI_IS:
        bas = (f"DİKKAT: bu sonuç ÖNCEKİ bir işin ({time.strftime('%d.%m.%Y %H:%M', time.localtime(d.get('basladi', onceki)))}). "
               "Kullanıcının şimdiki isteğinin sonucu diye verme; yeni istek için see_hazirla ile başla.")
    icerik = [_metin(bas + "\n\n" + metin)]
    if d["tur"] == "uygula":
        kontrol = Path(d["calisma"]) / "kontrol"
        yeni = sorted(kontrol.glob("yeni-s*.png")) or sorted(kontrol.glob("*.png"))
        icerik += [_gorsel(g) for g in yeni[:EN_FAZLA_GORSEL]]
        if len(yeni) > EN_FAZLA_GORSEL:
            icerik.append(_metin(f"{len(yeni) - EN_FAZLA_GORSEL} sayfa daha değişti; see_sayfa (yeni=true) ile bak."))
    return icerik


# ---- içerik -------------------------------------------------------------------------------------------------
def _metin(s: str) -> dict:
    if len(s) > EN_FAZLA_METIN:
        s = s[:EN_FAZLA_METIN] + f"\n... ({len(s) - EN_FAZLA_METIN} karakter kesildi; aramayı daralt)"
    return {"type": "text", "text": s}


def _gorsel(yol: Path) -> dict:
    tur = "image/jpeg" if yol.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    return {"type": "image", "data": base64.b64encode(yol.read_bytes()).decode("ascii"), "mimeType": tur}


def _dosyalar():
    if str(SKILL / "scripts") not in sys.path:
        sys.path.insert(0, str(SKILL / "scripts"))
    from seeyerel import dosyalar

    return dosyalar


def _dosya(yol: str, uzanti: str) -> Path:
    p = Path(str(yol).strip().strip('"'))
    if not p.is_absolute():
        raise AracHatasi(f"Tam yol gerekli (ör. C:\\Proje\\dosya{uzanti}): {yol}")
    if p.is_dir():
        adaylar = sorted(x for x in p.iterdir() if x.suffix.lower() == uzanti)
        if len(adaylar) == 1:
            return adaylar[0]
        if len(adaylar) > 1 and uzanti == ".sep":
            asil = _dosyalar().asil_proje(adaylar)  # kalanı aynı projenin sonraki revizyonları: hazirla kullanıcıya sordurur
            if asil:
                return asil
        raise AracHatasi(f"{p} bir klasör; içindeki {uzanti} dosyaları: "
                         + (", ".join(x.name for x in adaylar) or "yok") + ". Hangisinin revize edileceğini kullanıcıya sor, tam "
                         "yolla ver; bulduğun dosyayı sonuç diye verme.")
    if p.suffix.lower() != uzanti or not p.is_file():
        raise AracHatasi(f"{uzanti} dosyası bulunamadı: {p}")
    return p


# ---- araçlar ------------------------------------------------------------------------------------------------
def kisitli_mi() -> bool:
    """Bu süreç kullanıcının kayıt defterine yazamıyorsa kısıtlı ortamdadır; SEE sürülemez."""
    if sys.platform != "win32":
        return True
    import winreg

    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Software", 0, winreg.KEY_READ | winreg.KEY_WRITE))
        return False
    except OSError:
        return True


def ortam(a: dict) -> list[dict]:
    try:
        surum = json.loads((EKLENTI / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        surum = "?"
    bas = f"Aktif SEE eklentisi {surum}. Çalışma ortamı: " + (
        "KISITLI (kayıt defterine yazılamıyor; SEE sürülemez, bunu kullanıcıya aynen bildir)" if kisitli_mi() else "kısıtsız")
    if a.get("paketleri_kur"):
        return _uzun("ortam", VERI / "ortam", "ortam", "--kur")
    return [_metin(bas + "\n" + _kisa(None, "ortam"))]


def hazirla(a: dict) -> list[dict]:
    sep = _dosya(a["proje"], ".sep")
    argv = ["hazirla", "--sep", str(sep)]
    if a.get("notlu_pdf"):
        argv += ["--pdf", str(_dosya(a["notlu_pdf"], ".pdf"))]
    for n in a.get("notlar") or []:
        argv.append("--not=" + " ".join(str(n).split()))
    if a.get("bastan"):
        argv.append("--bastan")
    for ad in ("kod", "tarih", "tasarlayan", "cizen", "kontrol", "onaylayan"):
        if a.get(ad):
            argv.append(f"--{ad}={a[ad]}")
    return _uzun("hazirla", sep.parent / f"{sep.stem} - revizyon calismasi", *argv)


def not_oku(a: dict) -> list[dict]:
    klasor = _calisma() / "notlar"
    no = int(a["no"])
    yol = klasor / f"not{no}.txt"
    if not yol.is_file():
        raise AracHatasi(f"{no} numaralı not yok.")
    metin = yol.read_text(encoding="utf-8")
    gorseller = [g for g in map(Path, dict.fromkeys(re.findall(r"[A-Za-z]:\\[^\n:*?\"<>|]+?\.png", metin))) if g.is_file()]
    return [_metin(metin)] + [_gorsel(g) for g in gorseller[:EN_FAZLA_GORSEL]]


def sayfa(a: dict) -> list[dict]:
    calisma = _calisma()
    argv = ["sayfa", "--sayfa", str(int(a["sayfa"]))]
    if a.get("bolge"):
        argv.append("--bolge=" + ",".join(f"{float(x):g}" for x in a["bolge"]))
    if a.get("ilgi"):
        argv.append(f"--ilgi={a['ilgi']}")
    if a.get("yeni"):
        argv.append("--yeni")
    metin = _kisa(calisma, *argv)
    m = re.search(r"^Görüntü .*\): (.+\.png)$", metin, re.M)
    return [_metin(metin)] + ([_gorsel(Path(m.group(1).strip()))] if m and Path(m.group(1).strip()).is_file() else [])


def liste(a: dict) -> list[dict]:
    calisma = _calisma()
    argv = ["liste"]
    if a.get("liste"):
        argv += ["--liste", str(int(a["liste"]))]
    if a.get("sayfa"):
        argv += ["--sayfa", str(int(a["sayfa"]))]
    if a.get("proje"):
        argv.append("--proje")
    # "-K1" gibi adlar seçenek sanılmasın: arama süreç içinde yapılmadığından her sözcük ayrı çağrılır
    sozcukler = [str(x) for x in a.get("ara") or []]
    if not sozcukler:
        return [_metin(_kisa(calisma, *argv))]
    return [_metin("\n\n".join(f"[{s}]\n" + _kisa(calisma, *argv, f"--ara={s}") for s in sozcukler[:6]))]


def tarif(_a: dict) -> list[dict]:
    bicim = (SKILL / "references" / "plan-bicimi.md").read_text(encoding="utf-8")
    return [_metin(bicim), _metin(_kisa(_calisma(), "tarif"))]


def uygula(a: dict) -> list[dict]:
    calisma = _calisma()
    plan = a["plan"]
    if isinstance(plan, str):
        try:
            plan = json.loads(plan)
        except ValueError as e:
            raise AracHatasi(f"plan geçerli JSON değil: {e}") from None
    if not isinstance(plan, dict):
        raise AracHatasi("plan bir JSON nesnesi olmalı (biçim: see_tarif).")
    yol = calisma / "plan.json"
    yol.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    return _uzun("uygula", calisma, "uygula", "--plan", str(yol))


def ogren(a: dict) -> list[dict]:
    argv = ["ogren", f"--kural={a['kural']}"] + ([f"--neden={a['neden']}"] if a.get("neden") else [])
    return [_metin(_kisa(None, *argv))]


def _sema(ozellikler: dict, *zorunlu: str) -> dict:
    return {"type": "object", "properties": ozellikler, "required": list(zorunlu), "additionalProperties": False}


_M, _S, _B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
_OKUR = {"readOnlyHint": True, "openWorldHint": False}
_YAZAR = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}
ARACLAR = {
    "see_ortam": (ortam, _YAZAR, "Bilgisayarın SEE Electrical revizyonuna hazır olup olmadığını gösterir. paketleri_kur=true: "
                  "eksik Python paketlerini internetten kurar.", _sema({"paketleri_kur": _B})),
    "see_hazirla": (hazirla, _YAZAR, "İşe başlar: SEE Electrical'ı gizli açar, .sep projesinin KOPYASINDAN tüm listeleri ve "
                    "PDF'i alır, notları okur. Asıl dosyaya dokunmaz. Birkaç dakika sürebilir.",
                    _sema({"proje": {**_M, "description": ".sep dosyasının (ya da içinde tek .sep olan klasörün) tam yolu"},
                           "notlar": {"type": "array", "items": _M, "description": "kullanıcının yazılı istekleri, her biri ayrı"},
                           "notlu_pdf": {**_M, "description": "müşterinin yorumlu PDF'inin tam yolu (varsa)"},
                           "bastan": {**_B, "description": "projenin daha önce hazırlanmış revizyonu olsa da baştan yap; yalnız "
                                                           "kullanıcı bunu istediyse ya da sorunca onayladıysa true"},
                           "kod": {**_M, "description": "yeni revizyon kodu (varsayılan: sıradaki)"},
                           "tarih": {**_M, "description": "GG.AA.YYYY (varsayılan: bugün)"},
                           "tasarlayan": _M, "cizen": _M, "kontrol": _M, "onaylayan": _M}, "proje")),
    "see_is_durumu": (is_durumu, _OKUR, "Süren see_hazirla / see_uygula işinin sonucunu bekler ve verir. 'SÜRÜYOR' dönerse "
                      "yeniden çağır.", _sema({})),
    "see_not": (not_oku, _OKUR, "Bir notun ayrıntısı: yeri, çevresindeki yazılar (mm), ilgili liste satırları ve görüntüleri.",
                _sema({"no": _S}, "no")),
    "see_sayfa": (sayfa, _OKUR, "Şema sayfasının mm ızgaralı görüntüsü, yazıları ve liste satırları. yeni=true: see_uygula "
                  "sonrası SEE'nin bastığı yeni hali.",
                  _sema({"sayfa": _S, "bolge": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4,
                                                 "description": "yakınlaştırma x0,y0,x1,y1 (mm, orijin sol alt)"},
                         "ilgi": {**_M, "description": "bu metni içeren yazıları öne al"}, "yeni": _B}, "sayfa")),
    "see_liste": (liste, _OKUR, "Proje listelerinde arar (4001 sayfa, 4010 bileşen, 4020 klemens, 4030 kablo, 4060 tel, 4070 "
                  "sinyal). proje=true: proje bilgisi ve antet alanları.",
                  _sema({"liste": _S, "ara": {"type": "array", "items": _M}, "sayfa": _S, "proje": _B})),
    "see_tarif": (tarif, _OKUR, "Plan biçimi, değiştirilebilen alanlar ve sembol kataloğu. see_uygula'dan önce bir kez oku.",
                  _sema({})),
    "see_uygula": (uygula, _YAZAR, "Planı SEE Electrical'da uygular ve yeni revizyonu .sep + PDF olarak asıl projenin yanına "
                   "yazar (asıl dosya değişmez). Her seferinde asıl projeden baştan uygular. Birkaç dakika sürebilir.",
                   _sema({"plan": {"type": "object", "description": "plan nesnesi (biçim: see_tarif)"}}, "plan")),
    "see_ogren": (ogren, _YAZAR, "Sonraki işlerde de geçerli genel bir kuralı kaydeder.", _sema({"kural": _M, "neden": _M}, "kural")),
}


# ---- MCP (satır başına bir JSON-RPC iletisi) ------------------------------------------------------------------
_yaz_kilidi = threading.Lock()


def _gonder(ileti: dict) -> None:
    with _yaz_kilidi:
        sys.stdout.buffer.write(json.dumps({"jsonrpc": "2.0", **ileti}, ensure_ascii=False).encode("utf-8") + b"\n")
        sys.stdout.buffer.flush()


def _cagir(kimlik, ad: str, argumanlar: dict) -> None:
    try:
        sonuc = {"content": ARACLAR[ad][0](argumanlar), "isError": False}
    except AracHatasi as e:
        sonuc = {"content": [_metin(str(e))], "isError": True}
    except subprocess.TimeoutExpired:
        sonuc = {"content": [_metin("Komut 55 sn içinde bitmedi.")], "isError": True}
    except Exception as e:  # noqa: BLE001
        sonuc = {"content": [_metin(f"{type(e).__name__}: {e}")], "isError": True}
    _gonder({"id": kimlik, "result": sonuc})


def isle(m: dict) -> None:
    yontem, kimlik, p = m.get("method"), m.get("id"), m.get("params") or {}
    if kimlik is None or yontem is None:
        return  # bildirim ya da bizim göndermediğimiz isteğin cevabı
    if yontem == "initialize":
        _gonder({"id": kimlik, "result": {
            "protocolVersion": p.get("protocolVersion") or "2025-06-18", "capabilities": {"tools": {}},
            "serverInfo": {"name": "aktif-see", "version": "1"},
            "instructions": "SEE Electrical .sep projelerini, SEE kullanıcının ekranında görünmeden revize eder. Sıra: see_hazirla, see_is_durumu, "
                            "see_not/see_sayfa/see_liste, see_tarif, see_uygula, see_is_durumu. SEE her arayüz dilinde "
                            "çalışır: SEE'nin dilini, kayıt defterini değiştirme; SEE'yi kendin başlatıp kapatma. Bilgisayarda "
                            "bulduğun eski revizyon dosyasını isteğin sonucu diye verme: her istek see_hazirla ile "
                            "başlar; önceki revizyon varsa araç kullanıcıya ne soracağını söyler."}})
    elif yontem == "ping":
        _gonder({"id": kimlik, "result": {}})
    elif yontem == "tools/list":
        _gonder({"id": kimlik, "result": {"tools": [
            {"name": ad, "description": t[2], "inputSchema": t[3], "annotations": t[1]} for ad, t in ARACLAR.items()]}})
    elif yontem == "tools/call" and p.get("name") in ARACLAR:
        threading.Thread(target=_cagir, args=(kimlik, p["name"], p.get("arguments") or {}), daemon=True).start()
    else:
        _gonder({"id": kimlik, "error": {"code": -32601, "message": f"bilinmeyen: {yontem} {p.get('name', '')}".strip()}})


def main() -> None:
    for satir in sys.stdin.buffer:
        if satir.strip():
            try:
                isle(json.loads(satir.decode("utf-8")))
            except ValueError:
                _gonder({"id": None, "error": {"code": -32700, "message": "geçersiz JSON"}})


if __name__ == "__main__":
    main()
