"""Aktif ARES araç sunucusu (MCP, stdio): ChatGPT masaüstü uygulaması bu süreci eklentiyle birlikte başlatır.

Yapay zekâ ARES çizimlerini (DWG/DXF) ekranda ARES açıp fareyle değil bu araçlarla revize eder. ARES Commander hiç
açılmaz: çizim dosyası arka planda doğrudan işlenir, asıl dosya değişmez, yeni DWG + PDF + rapor asıl çizimin yanına yazılır.
Araçlar yalnız skill'in aresrev.py komutlarını çalıştırır; genel komut çalıştırma ya da dosya okuma/yazma aracı YOKTUR ve
plandaki 'betik' yalnız çizim yapabilir (scripts/guvenli_betik.py).

Uzun işler arka planda sürer: araç en çok BEKLEME sn bekler, bitmediyse "SÜRÜYOR" der; sonuç ares_is_durumu ile alınır
(uygulamanın araç zaman aşımı 60 sn).
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

EKLENTI = Path(__file__).resolve().parent.parent
SKILL = EKLENTI / "skills" / "aktif-ares-revizyon"
ARESREV = SKILL / "scripts" / "aresrev.py"
VERI = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "AktifSkills"
DURUM = VERI / "ares-son-is.json"
GUNLUK = VERI / "ares-son-is.txt"
ISLER = VERI / "ares-is"  # her iş kendi klasöründe; bu aracın yazdığı dosyaların listesi de burada (uretilen.json)
GELISIM = VERI / "gelisim-ares"  # öğrenilen kurallar eklenti güncellense de kalır
SAKLANAN_IS = 5
BEKLEME = 45.0
SORU_KODU = 3  # aresrev: iş başlamadı, önce kullanıcıya sorulacak
EN_UZUN_IS = float(os.environ.get("ARES_EN_UZUN_IS") or 1800)  # sn
ESKI_IS = 600.0  # sonucu bundan uzun süre önce verilmiş iş yeniden sorulursa eski olduğu söylenir (sn)
EN_FAZLA_METIN = 60000
EN_FAZLA_GORSEL = 4
CIZIM = (".dwg", ".dxf")
FILIGRAN = "www.aktif.net"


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
        raise AracHatasi("Hazırlanmış çizim yok. Önce ares_hazirla aracını çizimin yolu ya da adıyla çalıştır.")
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
    return [sys.executable, "-u", str(ARESREV), *argv, "--gelisim", str(GELISIM), "--calisma", str(calisma or ISLER / "yok")]


def _ayar() -> dict:
    ortam = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", ARESREV_MASAUSTU="1")
    return {"stdin": subprocess.DEVNULL, "env": ortam, "cwd": str(VERI),
            "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}


def _kisa_ham(komut: list[str]) -> str:
    VERI.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(komut, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=55, **_ayar())
    metin = r.stdout.decode("utf-8", "replace").replace("\r\n", "\n").strip()
    if r.returncode:
        raise AracHatasi(metin or f"aresrev çıkış kodu {r.returncode}")
    return metin


def _kisa(calisma: Path | None, *argv: str) -> str:
    return _kisa_ham(_komut(calisma, *argv))


def _uzun(tur: str, calisma: Path, *argv: str, once: str = "") -> list[dict]:
    """once: sonucun başına eklenecek bilgi (ör. dosyanın nerede bulunduğu)."""
    global _surec
    with _kilit:
        eski = _durum()
        if _calisiyor(eski):
            raise AracHatasi("Önceki ARES işi sürüyor; ares_is_durumu ile bitmesini bekle.")
        VERI.mkdir(parents=True, exist_ok=True)
        with open(GUNLUK, "wb") as f:
            _surec = subprocess.Popen(_komut(calisma, *argv), stdout=f, stderr=subprocess.STDOUT, **_ayar())
        # PDF basma ve kurulum, üzerinde çalışılan revizyonun kaydını değiştirmez (kullanıcı ona devam edebilir)
        _durum_yaz({"tur": tur, "calisma": str(calisma) if tur in ("hazirla", "uygula") else eski.get("calisma"), "once": once,
                    "pid": _surec.pid, "basladi": time.time()})
        threading.Thread(target=_sonucu_yaz, args=(_surec, _durum()), daemon=True).start()
    return is_durumu({})


def _sonucu_yaz(surec: subprocess.Popen, d: dict) -> None:
    """Çıkış kodu dosyaya yazılır: sunucu yeniden başlasa da iş bitti mi, yarıda mı kesildi bilinir. Bitmeyen iş (ör. betikte
    sonsuz döngü) durdurulur; yoksa sonraki işler hep "sürüyor" cevabı alırdı."""
    try:
        kod = surec.wait(timeout=EN_UZUN_IS)
    except subprocess.TimeoutExpired:
        surec.kill()
        kod = surec.wait()
        with open(GUNLUK, "ab") as f:
            f.write(f"\nHATA: iş {EN_UZUN_IS / 60:.0f} dakikada bitmedi ve durduruldu (betikte sonsuz döngü olabilir). Asıl "
                    "çizim değişmedi.".encode("utf-8"))
    _durum_ekle(d.get("basladi"), kod=kod)


def is_durumu(_a: dict) -> list[dict]:
    d = _durum()
    if not d.get("tur"):
        raise AracHatasi("Başlatılmış iş yok.")
    bitis = time.monotonic() + BEKLEME
    while _calisiyor(d) and time.monotonic() < bitis:
        time.sleep(0.3)
    metin = GUNLUK.read_bytes().decode("utf-8", "replace").replace("\r\n", "\n").strip()
    if _calisiyor(d):
        gecen = int(time.time() - d.get("basladi", time.time()))
        son = "\n".join(metin.splitlines()[-12:])
        return [_metin(f"SÜRÜYOR ({gecen} sn). Kullanıcıya bir şey sormadan ares_is_durumu aracını hemen yeniden çağır.\n\n{son}")]
    kod = _surec.returncode if _surec is not None else d.get("kod")
    if kod is None:
        raise AracHatasi("İş yarıda kesildi (ChatGPT uygulaması kapanmış olabilir). Asıl çizim değişmedi; aynı aracı yeniden "
                         "çalıştır.\n\n" + metin[-3000:])
    if kod == SORU_KODU:
        return [_metin(metin)]
    onceki = d.get("verildi")
    if not onceki:
        _durum_ekle(d.get("basladi"), kod=kod, verildi=time.time())
    if kod:
        raise AracHatasi(metin or f"aresrev çıkış kodu {kod}")
    bas = "BİTTİ."
    if onceki and time.time() - onceki > ESKI_IS:
        bas = (f"DİKKAT: bu sonuç ÖNCEKİ bir işin ({time.strftime('%d.%m.%Y %H:%M', time.localtime(d.get('basladi', onceki)))}). "
               "Kullanıcının şimdiki isteğinin sonucu diye verme; yeni istek için ares_hazirla ile başla.")
    icerik = [_metin(bas + (f"\n{d['once']}" if d.get("once") else "") + "\n\n" + metin)]
    if d["tur"] == "uygula":
        yeni = sorted((Path(d["calisma"]) / "kontrol").glob("*-sonra*.png"),
                      key=lambda g: int((re.search(r"\d+", g.stem) or [0])[0]))
        icerik += [_gorsel(g) for g in yeni[:EN_FAZLA_GORSEL]]
        if len(yeni) > EN_FAZLA_GORSEL:
            icerik.append(_metin(f"{len(yeni) - EN_FAZLA_GORSEL} sayfa daha değişti; ares_sayfa (sonra=true) ile bak."))
    return icerik


# ---- içerik ve dosyalar --------------------------------------------------------------------------------------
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
    import dosyalar

    return dosyalar


def _satir(p: Path) -> str:
    b = p.stat()
    return f"- {p} ({time.strftime('%d.%m.%Y %H:%M', time.localtime(b.st_mtime))}, {b.st_size / 1024:.0f} KB)"


def _dosya(verilen: str, uzantilar: tuple[str, ...]) -> tuple[Path, str]:
    """Tam yol, klasör ya da yalnız dosya adı -> (dosya, kullanıcıya söylenecek bilgi). Kullanıcı dosyayı sohbete eklediyse
    yapay zekâ yolunu bilmez; dosya bilgisayarda adıyla aranır."""
    p = Path(os.path.expandvars(str(verilen).strip().strip('"')))
    tur = uzantilar[0]
    if p.is_absolute():
        if p.is_dir():
            adaylar = sorted((x for x in p.iterdir() if x.suffix.lower() in uzantilar and x.is_file()),
                             key=lambda x: x.stat().st_mtime, reverse=True)
            if len(adaylar) == 1:
                return adaylar[0], ""
            raise AracHatasi(f"{p} bir klasör; içindeki {tur} dosyaları:\n" + ("\n".join(map(_satir, adaylar[:20])) or "yok")
                             + "\nHangisiyle çalışılacağını kullanıcıya sor, tam yolunu ver; bulduğun dosyayı sonuç diye verme.")
        if p.is_file() and p.suffix.lower() in uzantilar:
            return p, ""
    if p.suffix.lower() not in uzantilar:
        raise AracHatasi(f"{' ya da '.join(uzantilar)} dosyası gerekli: {verilen}")
    bulunan = _dosyalar().adiyla_bul(p.name)
    if not bulunan:
        raise AracHatasi(f"{p.name} bu bilgisayarda bulunamadı (Masaüstü, Belgeler, İndirilenler, OneDrive ve disklerin üst "
                         "klasörlerine bakıldı). Kullanıcıdan dosyanın bulunduğu klasörü iste; ARES'i ya da Gezgin'i açma.")
    if len(bulunan) == 1 and bulunan[0].name.casefold() == p.name.casefold():
        return bulunan[0], f"Bulunan dosya: {bulunan[0]} (kullanıcıya bu yolu söyle)"
    raise AracHatasi(f"{p.name} için bulunan dosyalar:\n" + "\n".join(map(_satir, bulunan[:10]))
                     + "\nHangisiyle çalışılacağını kullanıcıya bir kez sor ve o dosyanın tam yolunu ver.")


def _yeni_is() -> Path:
    """Yeni işin çalışma klasörü; eskilerin son birkaçı saklanır."""
    ISLER.mkdir(parents=True, exist_ok=True)
    eskiler = sorted(x for x in ISLER.iterdir() if x.is_dir() and re.fullmatch(r"\d{8}-\d{6}(-\d+)?", x.name))
    suren = _durum().get("calisma")
    for x in eskiler[:-SAKLANAN_IS]:
        if str(x) != suren:
            shutil.rmtree(x, ignore_errors=True)
    ad = time.strftime("%Y%m%d-%H%M%S")
    yol, n = ISLER / ad, 1
    while yol.exists():
        n += 1
        yol = ISLER / f"{ad}-{n}"
    return yol


# ---- araçlar ------------------------------------------------------------------------------------------------
def kisitli_mi() -> bool:
    """Bu süreç kullanıcının kayıt defterine yazamıyorsa kısıtlı ortamdadır; kullanıcının klasörüne yazamayabilir."""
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
    bas = f"Aktif ARES eklentisi {surum}. Çalışma ortamı: " + (
        "KISITLI (kullanıcının dosyalarına yazılamayabilir, bunu kullanıcıya aynen bildir)" if kisitli_mi() else "kısıtsız")
    if a.get("paketleri_kur"):
        return _uzun("ortam", ISLER / "ortam", "ortam", "--kur", once=bas)
    return [_metin(bas + "\n" + _kisa(None, "ortam"))]


def hazirla(a: dict) -> list[dict]:
    cizim, bilgi = _dosya(a["cizim"], CIZIM)
    argv = ["hazirla", "--cizim", str(cizim)]
    if a.get("notlu_pdf"):
        pdf, pdf_bilgi = _dosya(a["notlu_pdf"], (".pdf",))
        argv += ["--pdf", str(pdf)]
        bilgi = "\n".join(b for b in (bilgi, pdf_bilgi) if b)
    for n in a.get("notlar") or []:
        argv.append("--not=" + " ".join(str(n).split()))
    if a.get("bastan"):
        argv.append("--bastan")
    for ad in ("kod", "tarih", "tasarlayan", "cizen", "kontrol", "onaylayan", "talep_eden"):
        if a.get(ad):
            argv.append(f"--{ad.replace('_', '-')}={a[ad]}")
    return _uzun("hazirla", _yeni_is(), *argv, once=bilgi)


def not_oku(a: dict) -> list[dict]:
    calisma, no = _calisma(), int(a["no"])
    yol = calisma / "notlar" / f"not{no}.txt"
    if not yol.is_file():
        yazili = calisma / "paftalar.txt"
        if not yazili.is_file():
            raise AracHatasi(f"{no} numaralı not yok.")
        return [_metin("Yazılı not: yeri bilinmez. İlgili sayfaları aşağıdaki özetlerden seç, ares_sayfa ile aç; bir değerin "
                       "projede geçtiği yerleri ares_ara ile bul.\n\n" + yazili.read_text(encoding="utf-8"))]
    metin = yol.read_text(encoding="utf-8")
    gorseller = [g for g in map(Path, dict.fromkeys(re.findall(r"[A-Za-z]:\\[^\n:*?\"<>|]+?\.(?:png|jpg)", metin))) if g.is_file()]
    return [_metin(metin)] + [_gorsel(g) for g in gorseller[:EN_FAZLA_GORSEL]]


def sayfa(a: dict) -> list[dict]:
    argv = ["pafta", "--sayfa", str(int(a["sayfa"]))]
    if a.get("bolge"):
        argv.append("--bolge=" + ",".join(f"{float(x):g}" for x in a["bolge"]))
    if a.get("ilgi"):
        argv.append(f"--ilgi={a['ilgi']}")
    if a.get("sonra"):
        argv.append("--sonra")
    metin = _kisa(_calisma(), *argv)
    m = re.search(r"^Görüntü .*?\): (.+\.png)$", metin, re.M)
    return [_metin(metin)] + ([_gorsel(Path(m.group(1).strip()))] if m and Path(m.group(1).strip()).is_file() else [])


def ara(a: dict) -> list[dict]:
    ifadeler = [str(x) for x in a["ifadeler"] if str(x).strip()][:12]
    if not ifadeler:
        raise AracHatasi("Aranacak ifade yok.")
    # "-K1" gibi ifadeler seçenek sanılmasın: seçenekler önce, ifadeler "--"dan sonra
    calisma = _calisma()
    r = _kisa_ham([sys.executable, "-u", str(ARESREV), "ara", "--gelisim", str(GELISIM), "--calisma", str(calisma)]
                  + (["--sonra"] if a.get("sonra") else []) + ["--", *ifadeler])
    return [_metin(r)]


def tarif(a: dict) -> list[dict]:
    dosyalar = ["plan-bicimi.md"] + (["serbest-cizim.md"] if a.get("serbest_cizim") else [])
    return [_metin((SKILL / "references" / d).read_text(encoding="utf-8")) for d in dosyalar]


def _filigran(a: dict) -> str:
    return "--filigran=" + str(FILIGRAN if a.get("filigran") is None else a["filigran"]).strip()


def uygula(a: dict) -> list[dict]:
    calisma = _calisma()
    plan = a["plan"]
    if isinstance(plan, str):
        try:
            plan = json.loads(plan)
        except ValueError as e:
            raise AracHatasi(f"plan geçerli JSON değil: {e}") from None
    if not isinstance(plan, dict):
        raise AracHatasi("plan bir JSON nesnesi olmalı (biçim: ares_tarif).")
    yol = calisma / "plan.json"
    yol.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    return _uzun("uygula", calisma, "uygula", "--plan", str(yol), "--teslim", _filigran(a))


def pdf(a: dict) -> list[dict]:
    cizim, bilgi = _dosya(a["cizim"], CIZIM)
    return _uzun("pdf", _yeni_is(), "pdf", "--cizim", str(cizim), _filigran(a), once=bilgi)


def ogren(a: dict) -> list[dict]:
    argv = ["ogren", f"--kural={a['kural']}"] + ([f"--neden={a['neden']}"] if a.get("neden") else [])
    return [_metin(_kisa(None, *argv))]


def _sema(ozellikler: dict, *zorunlu: str) -> dict:
    return {"type": "object", "properties": ozellikler, "required": list(zorunlu), "additionalProperties": False}


_M, _S, _B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
_OKUR = {"readOnlyHint": True, "openWorldHint": False}
_YAZAR = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}
_CIZIM = {**_M, "description": "çizimin tam yolu; yol bilinmiyorsa (dosya sohbete eklendiyse) yalnız dosya adı: araç bilgisayarda "
                              "kendisi arar"}
_FILIGRAN = {**_M, "description": f"PDF filigranı (varsayılan: {FILIGRAN}; boş metin: filigransız)"}
ARACLAR = {
    "ares_ortam": (ortam, _YAZAR, "Bilgisayarın ARES çizimi revizyonuna hazır olup olmadığını gösterir. paketleri_kur=true: eksik "
                   "Python paketlerini ve DWG yazıcıyı internetten kurar.", _sema({"paketleri_kur": _B})),
    "ares_hazirla": (hazirla, _YAZAR, "İşe başlar: DWG/DXF çizimini ARES açmadan arka planda okur, paftaları basar, notları "
                     "hazırlar. Asıl dosyaya dokunmaz. ARES lisansı ya da 'Sadece Görüntüleme modu' bunu etkilemez.",
                     _sema({"cizim": _CIZIM,
                            "notlar": {"type": "array", "items": _M, "description": "kullanıcının yazılı istekleri, her biri ayrı"},
                            "notlu_pdf": {**_M, "description": "müşterinin yorumlu PDF'inin yolu ya da adı (varsa)"},
                            "bastan": {**_B, "description": "projenin daha önce hazırlanmış revizyonu olsa da baştan yap; yalnız "
                                                            "kullanıcı bunu istediyse ya da sorunca onayladıysa true"},
                            "kod": {**_M, "description": "yeni revizyon kodu, ör. 1T, 7L, 7F (varsayılan: sıradaki)"},
                            "tarih": {**_M, "description": "GG.AA.YYYY (varsayılan: bugün)"},
                            "tasarlayan": _M, "cizen": _M, "kontrol": _M, "onaylayan": _M, "talep_eden": _M}, "cizim")),
    "ares_is_durumu": (is_durumu, _OKUR, "Süren ares_hazirla / ares_uygula / ares_pdf işinin sonucunu bekler ve verir. 'SÜRÜYOR' "
                       "dönerse yeniden çağır.", _sema({})),
    "ares_not": (not_oku, _OKUR, "Bir notun ayrıntısı: PDF notunda yeri, çevresindeki yazılar ve görüntüleri; yazılı notta tüm "
                 "sayfaların özeti.", _sema({"no": _S}, "no")),
    "ares_sayfa": (sayfa, _OKUR, "Sayfanın yazıları (kimlikleriyle) ve yüzde ızgaralı görüntüsü. sonra=true: son ares_uygula "
                   "sonrasındaki hali.",
                   _sema({"sayfa": _S, "bolge": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4,
                                                  "description": "yakınlaştırma x0,y0,x1,y1 (soldan/üstten yüzde)"},
                          "ilgi": {**_M, "description": "bu metinle ilgili yazıları öne al"}, "sonra": _B}, "sayfa")),
    "ares_ara": (ara, _OKUR, "Tüm sayfalarda yazı arar; her yazının sayfasını ve kimliğini verir.",
                 _sema({"ifadeler": {"type": "array", "items": _M, "minItems": 1}, "sonra": _B}, "ifadeler")),
    "ares_tarif": (tarif, _OKUR, "Plan biçimi ve işlemler. ares_uygula'dan önce bir kez oku. serbest_cizim=true: yeni pafta, sembol, "
                   "şema çizmek için 'betik' tarifi de gelir.", _sema({"serbest_cizim": _B})),
    "ares_uygula": (uygula, _YAZAR, "Planı çizime arka planda uygular; yeni revizyonu DWG + filigranlı PDF + rapor olarak asıl "
                    "çizimin yanına yazar (asıl dosya değişmez). Her seferinde asıl çizimden baştan uygular.",
                    _sema({"plan": {"type": "object", "description": "plan nesnesi (biçim: ares_tarif)"}, "filigran": _FILIGRAN},
                          "plan")),
    "ares_pdf": (pdf, _YAZAR, "Çizimi DEĞİŞTİRMEDEN filigranlı PDF'e basar ve çizimin yanına yazar. ares_uygula zaten PDF verir; "
                 "bunu yalnız revizyonsuz PDF istenince kullan.", _sema({"cizim": _CIZIM, "filigran": _FILIGRAN}, "cizim")),
    "ares_ogren": (ogren, _YAZAR, "Sonraki işlerde de geçerli genel bir kuralı kaydeder.", _sema({"kural": _M, "neden": _M}, "kural")),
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
            "serverInfo": {"name": "aktif-ares", "version": "1"},
            "instructions": "ARES çizimlerini (DWG/DXF) arka planda revize eder; ARES Commander gerekmez ve AÇILMAZ. Bu iş için fareyi, "
                            "klavyeyi, ekran görüntüsünü ya da bilgisayar kullanımını KULLANMA; yalnız ares_ araçlarını kullan. ARES'in "
                            "lisansı ya da 'Sadece Görüntüleme modu' önemsizdir. Dosya sohbete eklendiyse yalnız adını ver, araç "
                            "bilgisayarda bulur. Sıra: ares_hazirla, ares_is_durumu, ares_not/ares_sayfa/ares_ara, ares_tarif, "
                            "ares_uygula, ares_is_durumu. Yeni DWG ve filigranlı PDF asıl çizimin yanına yazılır. Bilgisayarda "
                            "bulduğun eski revizyon dosyasını isteğin sonucu diye verme."}})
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
