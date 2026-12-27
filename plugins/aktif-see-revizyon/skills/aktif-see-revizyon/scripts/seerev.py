#!/usr/bin/env python3
"""SEE Electrical revizyon aracı: ChatGPT skill'i için komut satırı (bağımsız; bilgisayarda program gerekmez).

SEE projesi (.sep) parolalı, kapalı bir veritabanıdır: açılmaz. Onun yerine SEE'nin kendi modüllerinin dosyaları
kullanılır. Kullanıcı SEE'den iki dosya verir: Open Data dışa aktarımı (.xls; bileşen, klemens, kablo, tel, sinyal, PLC,
sayfa listeleri ve proje/antet bilgisi) ve projenin PDF'i (müşterinin notlu PDF'i de olur). Araç bunları okur;
ChatGPT'nin yazdığı planı şu dosyalara çevirir:
  - Open Data içe aktarma dosyası (.xls): alan değişiklikleri + antetin yeni revizyon satırı. SEE'de tek komutla uygulanır.
  - Autogen dosyaları (.xls + .AutoGen): makro kütüphanesinden yeni sayfalar (isteğe bağlı).
  - İşaretli PDF + adım listesi: Excel'le yapılamayan çizim değişiklikleri (sembol ekle/sil/taşı, tel çiz/sil, serbest
    yazı) sayfanın üstünde numaralı ve önizlemeli; mühendis SEE'de uygular.
  - rapor.html, yorum-cevaplari.xlsx (müşteriye İngilizce cevaplar), hepsini içeren zip.
Skill kendini geliştirir: öğrendiği kuralları ve koduna yaptığı düzeltmeleri yeni bir skill sürümü (zip) yapar.

YEREL SEE MODU (ChatGPT masaüstü uygulaması kodu kullanıcının Windows bilgisayarında çalıştırıyorsa ve SEE kuruluysa):
.sep doğrudan verilir (hazirla --sep). SEE gizli açılır, projenin kopyasından listeler ve PDF kendiliğinden alınır;
uygula planı SEE'nin içinde uygular (sembol/tel/yazı/alan/antet), yeni revizyonu .sep olarak kaydeder ve PDF'ini basar.
Asıl .sep'e dokunulmaz. Önce: seerev.py ortam (eksik Python paketleri: ortam --kur).

Komutlar (ayrıntı: python seerev.py <komut> -h):
  ortam    yerel SEE modu için bilgisayarın durumu (Windows, SEE, Python paketleri; --kur eksikleri kurar)
  hazirla  Open Data dışa aktarımını (ya da --sep ile doğrudan SEE projesini), PDF'i ve notları okur
  sayfa    bir sayfanın mm ızgaralı görüntüsü + yazıları (SEE koordinatı) + o sayfanın liste satırları
  liste    proje listelerinde arar
  tarif    değiştirilebilen alanlar ve sembol kataloğu (plan yazmadan önce bir kez oku)
  uygula   plan.json'dan Open Data / Autogen dosyalarını, işaretli PDF'i, raporu ve zip'i üretir; yerel modda
           planı SEE'de uygular, yeni .sep ve PDF'i yazar
  ogren    kalıcı kural ekler (öğrenilenler)
  gelistir skill'in kendisini geliştirir: baslat / dene / paketle
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

KOK = Path(__file__).resolve().parent
SKILL_KOKU = KOK.parent
VARSAYILAN_CALISMA = "/mnt/data/seerev" if Path("/mnt/data").is_dir() else str(Path.cwd() / "seerev")
VARSAYILAN_GELISIM = "/mnt/data/seerev-gelisim" if Path("/mnt/data").is_dir() else str(Path.cwd() / "seerev-gelisim")
OGRENILENLER = Path("references") / "ogrenilenler.md"

# Notlarda ve 'sayfa' çıktısında gösterilen liste sütunları; sayfa sütunu 120042 (kitap no = PDF sayfa no)
BAGLAM = {
    4010: ["120042", "160010", "160030", "160040", "140020", "140050", "160021"],
    4020: ["120042", "180110", "160400", "160010", "182000", "182001", "160030"],
    4030: ["120042", "160010", "182000", "182001", "160030", "160040", "160101", "160200"],
    4031: ["120042", "160010", "160210", "200028", "182000", "200031", "182001", "160030"],
    4050: ["120042", "160010", "175000", "175100", "175110", "175120", "175101"],
    4052: ["120042", "160010", "175000", "175100", "175110", "175120", "175101"],
    4060: ["120042", "182000", "182001", "175150", "175151", "175152"],
    4070: ["120042", "160010", "160021"],
}
ELLE_ISLEMLER = ("sembol_ekle", "sembol_sil", "sembol_tasi", "tel_ciz", "tel_sil", "yazi_degistir", "elle")
KIRMIZI, MAVI, TURUNCU, YESIL = (0.85, 0, 0), (0, 0.35, 0.9), (0.95, 0.45, 0), (0, 0.55, 0.2)


# ---- kurulum: eksik kütüphaneler skill içindeki tekerleklerden açılır (ChatGPT ortamında internet yok) -------
def _kur(kurulum_komutu: bool = False) -> None:
    gerekli = {"pymupdf": "pymupdf", "openpyxl": "openpyxl", "et_xmlfile": "et_xmlfile", "xlrd": "xlrd", "xlwt": "xlwt",
               "access_parser": "access_parser", "construct": "construct", "tabulate": "tabulate"}
    hedef = Path(tempfile.gettempdir()) / f"seerev_lib_{sys.platform}"
    if hedef.is_dir():
        sys.path.insert(0, str(hedef))
    eksik = []
    for modul, paket in gerekli.items():
        try:
            __import__(modul)
        except Exception:  # noqa: BLE001
            eksik.append(paket)
    tekerlekler = KOK / "tekerlekler"
    if eksik and tekerlekler.is_dir():
        hedef.mkdir(parents=True, exist_ok=True)
        for paket in eksik:
            for whl in tekerlekler.glob(f"{paket}-*.whl"):
                if sys.platform != "linux" and "linux" in whl.name:
                    continue  # derlenmiş Linux paketi bu bilgisayarda çalışmaz (Windows: ortam --kur)
                with zipfile.ZipFile(whl) as z:
                    z.extractall(hedef)
        if str(hedef) not in sys.path:
            sys.path.insert(0, str(hedef))
        for k in list(sys.modules):
            if k.split(".")[0] in gerekli:
                del sys.modules[k]
    try:
        __import__("PIL")  # ChatGPT ortamında hazır gelir
        try:
            import pymupdf  # noqa: F401
        except ImportError:
            import fitz  # eski PyMuPDF yalnız 'fitz' adıyla gelir

            sys.modules["pymupdf"] = fitz
    except ImportError as e:
        if not kurulum_komutu:
            sys.exit(f"HATA: Python paketi eksik ({e.name or e}). Kurmak için: \"{sys.executable}\" "
                     f"\"{Path(__file__).resolve()}\" ortam --kur")
    if str(KOK) not in sys.path:
        sys.path.insert(0, str(KOK))


# ---- çalışma klasörü ---------------------------------------------------------------------------------------
def _durum_oku(calisma: Path) -> dict:
    yol = calisma / "durum.json"
    if not yol.exists():
        sys.exit(f"HATA: {yol} yok. Önce 'hazirla' komutunu çalıştırın.")
    return json.loads(yol.read_text(encoding="utf-8"))


def _durum_yaz(calisma: Path, d: dict) -> None:
    (calisma / "durum.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def _tek(s) -> str:
    return re.sub(r"\s*[\r\n]+\s*", " / ", str(s or "")).strip()


def _veri(d: dict):
    from seemotor import opendata

    return opendata.oku(Path(d["listeler"]))


def _pdf(d: dict):
    from seemotor.pdfsayfa import Proje

    if not d.get("pdf"):
        sys.exit("HATA: Bu işte proje PDF'i yok. SEE'den basılmış PDF'i (müşterinin notlu PDF'i de olur) --pdf ile verin.")
    return Proje(Path(d["pdf"]))


def _bolge(metin: str | None) -> tuple[float, float, float, float] | None:
    if not metin:
        return None
    p = [float(v) for v in re.split(r"[,; ]+", metin.strip()) if v]
    if len(p) != 4 or p[2] <= p[0] or p[3] <= p[1]:
        sys.exit("HATA: --bolge 'x0,y0,x1,y1' (SEE mm, orijin sol alt; x0<x1, y0<y1) olmalı.")
    return p[0], p[1], p[2], p[3]


# ---- listeler ----------------------------------------------------------------------------------------------
def _tablo_metni(t, satirlar: list[list[str]], alanlar: list[str] | None, degisir: set[str]) -> str:
    sut = [a for a in (alanlar or t.alanlar) if a in t.alanlar and not a.startswith("$")]
    sut = [a for a in sut if any(_tek(t.deger(s, a)) for s in satirlar)] or sut
    bas = " | ".join(f"{a}:{_tek(t.baslik(a))}{'*' if a in degisir else ''}" for a in sut)
    gorulen, govde = set(), []
    for s in satirlar:
        r = " | ".join(_tek(t.deger(s, a)) for a in sut)
        if r not in gorulen:
            gorulen.add(r)
            govde.append(r)
    return bas + "\n" + "\n".join(govde)


def _sayfa_satirlari(v, kitap: str, sinir: int = 120) -> str:
    from seemotor.opendata import ICE_ALANLAR, LISTELER

    parca = []
    for lid, alanlar in BAGLAM.items():
        t = v.liste(lid)
        if not t:
            continue
        satirlar = [s for s in t.satirlar if t.deger(s, "120042") == kitap]
        if satirlar:
            ek = f" (ilk {sinir})" if len(satirlar) > sinir else ""
            parca.append(f"### {lid} {LISTELER[lid][0]}, {len(satirlar)} satır{ek}\n"
                         + _tablo_metni(t, satirlar[:sinir], alanlar, ICE_ALANLAR.get(lid, set())))
    return "\n\n".join(parca) or "(bu sayfa için listelerde satır yok)"


def _ara_satirlar(v, sozcukler: set[str], lid: int | None = None, kitap: str | None = None, sinir: int = 200) -> str:
    from seemotor.opendata import ICE_ALANLAR, LISTELER

    parca = []
    for l in ([lid] if lid else list(BAGLAM)):
        t = v.liste(l)
        if not t:
            continue
        satirlar = [s for s in t.satirlar
                    if (kitap is None or t.deger(s, "120042") == kitap)
                    and (not sozcukler or any(any(w in _tek(h).upper() for w in sozcukler) for h in s))]
        if satirlar:
            ek = f" (ilk {sinir})" if len(satirlar) > sinir else ""
            parca.append(f"### {l} {LISTELER[l][0]}, {len(satirlar)} satır{ek}\n"
                         + _tablo_metni(t, satirlar[:sinir], None if lid else BAGLAM[l], ICE_ALANLAR.get(l, set())))
    return "\n\n".join(parca) or "(eşleşen satır yok)"


def _proje_adi(v, yedek: str) -> str:
    return (v.proje_ara("aktif proje no", "proje no", "project no", "proje adı", "project name", "workspace-name")
            or v.proje("100010") or yedek)


def _sayfalar(v) -> list[dict]:
    t = v.liste(4001)
    if t is None:
        return []
    sonuc = []
    for s in t.satirlar:
        kitap = t.deger(s, "120042").strip()
        if not kitap.isdigit():
            continue
        baslik = _tek(t.deger(s, "120130")) or _tek(t.deger(s, "120100"))
        sonuc.append({"kitap": int(kitap), "sayfa_no": t.deger(s, "120010"), "indeks": t.deger(s, "120020"),
                      "fonksiyon": t.deger(s, "180015"), "yer": t.deger(s, "180018"), "baslik": baslik,
                      "sayac": t.deger(s, "$PageCounter"), "tur": t.deger(s, "180010")})
    return sorted(sonuc, key=lambda x: x["kitap"])


def _sayfa_adi(d: dict, kitap: int) -> str:
    for s in d.get("sayfalar", []):
        if s["kitap"] == kitap:
            ek = "".join(f" {k}{s[a]}" for k, a in (("=", "fonksiyon"), ("+", "yer")) if s.get(a))
            return f"{s['sayfa_no']}{('.' + s['indeks']) if s.get('indeks') else ''}{ek} {s['baslik']}".strip()
    return ""


def _aday_sayfalar(metin: str, d: dict, v) -> list[int]:
    """Sayfası yazılmamış notun sayfaları: başlığı geçen sayfalar, sonra adı geçen bileşenlerin en çok geçtiği sayfalar."""
    kucuk = metin.casefold()
    sonuc: list[int] = []
    for s in d["sayfalar"]:
        for parca in re.split(r"\s*/\s*", s.get("baslik") or ""):
            if len(parca.strip()) >= 8 and parca.strip().casefold() in kucuk:
                sonuc.append(s["kitap"])
                break
    adlar = set(re.findall(r"(?<![\w])[-+=][A-Za-z][\w.]*(?::\w+)?", metin))
    say: dict[int, int] = {}
    if adlar:
        for lid in BAGLAM:
            t = v.liste(lid)
            if not t:
                continue
            for satir in t.satirlar:
                k = t.deger(satir, "120042")
                if k.isdigit() and any(_tek(h) in adlar for h in satir):
                    say[int(k)] = say.get(int(k), 0) + 1
    sonuc += [x for x, _ in sorted(say.items(), key=lambda kv: (-kv[1], kv[0])) if x not in sonuc]
    return sonuc[:6]


def _yakin_yazilar(sayfa, kutu_mm, pay: float = 45, sinir: int = 80) -> str:
    x0, y0, x1, y1 = kutu_mm
    bolge = (x0 - pay, y0 - pay, x1 + pay, y1 + pay)
    secilen = [y for y in sayfa.yazilar() if bolge[0] <= y.merkez[0] <= bolge[2] and bolge[1] <= y.merkez[1] <= bolge[3]]
    secilen.sort(key=lambda y: (-round(y.merkez[1]), y.merkez[0]))
    return "\n".join(f"  ({y.kutu[0]:.0f},{y.kutu[1]:.0f})-({y.kutu[2]:.0f},{y.kutu[3]:.0f}) {y.metin}"
                     for y in secilen[:sinir]) or "  (yazı yok)"


# ---- hazirla ------------------------------------------------------------------------------------------------
# ---- yerel SEE modu -----------------------------------------------------------------------------------------
def ortam(a) -> None:
    import importlib
    import site

    from seeyerel import calistir

    o = calistir.ortam()
    surum = (SKILL_KOKU / "SURUM").read_text(encoding="utf-8").strip() if (SKILL_KOKU / "SURUM").exists() else "?"
    print(f"Skill: {SKILL_KOKU} (sürüm {surum})")
    print(f"Python {o['python']} ({o['bit']} bit): {o['python_yolu']}")
    if not o["windows"]:
        print("Ortam: ChatGPT'nin bulut ortamı (Windows değil). SEE burada çalışmaz: dosya modu kullanılır (SEE'den "
              "alınmış Open Data .xls + PDF).")
        return
    if a.kur and o["eksik_paketler"]:
        import subprocess

        komut = [sys.executable, "-m", "pip", "install", "--user", "--disable-pip-version-check", *o["eksik_paketler"]]
        print("Kuruluyor: " + " ".join(komut), flush=True)
        if subprocess.run(komut).returncode != 0:
            sys.exit("HATA: pip kurulumu başarısız. İnternet bağlantısı / çalıştırma izni gerekir; komutu kullanıcı kendi "
                     "PowerShell'inde de çalıştırabilir:\n  " + " ".join(f'"{x}"' if " " in x else x for x in komut))
        site.addsitedir(site.getusersitepackages())
        importlib.invalidate_caches()
        o = calistir.ortam()
    print(f"Eksik Python paketleri: {', '.join(o['eksik_paketler']) or 'yok'}")
    print(f"SEE Electrical: {o['see'] or 'BULUNAMADI'}" + ("" if o["see_api"] or not o["see"] else " (SEE API'si yok)"))
    if o.get("eklenti") is not None:
        print("Aktif SEE eklentisi: " + ("kurulu" + ("" if o["eklenti_guncel"] else ", eski sürüm (ilk çalıştırmada "
                                                     "yenilenir)") if o["eklenti"] else "kurulu değil (ilk çalıştırmada "
                                                     "derlenip yalnız bu kullanıcıya kaydedilir; SEE kapalı olmalı)"))
        print("SEE şu an açık: " + ("EVET (çalışırken SEE'yi kapatın ya da kaydedilmemiş işiniz olmasın)" if o["see_acik"]
                                    else "hayır"))
    print(f".NET derleyicisi: {'var' if o['csc'] else 'YOK'}")
    sorun = calistir.hazir_mi()
    print("\n" + ("YEREL SEE MODU HAZIR: hazirla --sep <proje.sep> ile başlayın." if not sorun else f"HAZIR DEĞİL: {sorun}"))


SORU_KODU = 3  # iş başlamadı: önce kullanıcıya sorulacak


def _yerel_oku(a) -> None:
    """hazirla --sep: listeler ve PDF SEE'den alınır (hazırlamanın silmediği kardeş klasöre)."""
    from seeyerel import calistir, dosyalar

    sep = Path(a.sep)
    if not sep.is_file():
        sys.exit(f"HATA: {sep} yok.")
    if sep.suffix.lower() != ".sep":
        sys.exit(f"HATA: {sep.name} bir SEE projesi (.sep) değil.")
    if a.listeler and (a.pdf or False):
        return  # ikisi de verildi: SEE açılmaz (ör. gelistir dene)
    bulunan = [] if getattr(a, "bastan", False) else dosyalar.onceki_revizyonlar(sep)
    if bulunan:
        print(dosyalar.soru(sep, bulunan))
        sys.exit(SORU_KODU)
    sorun = calistir.hazir_mi()
    if sorun:
        sys.exit("HATA: yerel SEE modu çalışamıyor: " + sorun)
    klasor = Path(a.calisma).resolve().with_name(Path(a.calisma).resolve().name + "-see") / re.sub(r"\W+", "_", sep.stem)[:50]
    print(f"SEE projesi okunuyor (gizli SEE, kopya üzerinde): {sep.name}", flush=True)
    try:
        r = calistir.proje_oku(sep, klasor, lambda m: print("  " + m, flush=True))
    except Exception as e:  # noqa: BLE001
        sys.exit(f"HATA: SEE'den okunamadı: {e}")
    if not a.listeler:
        a.listeler = r["listeler"]
    a.see_pdf = r["pdf"]
    if not a.pdf:
        a.pdf = r["pdf"]


def _hazirla_argv(a) -> list[str]:
    argv = ["hazirla", "--listeler", str(Path(a.listeler).resolve())]
    if getattr(a, "sep", None):
        argv += ["--sep", str(Path(a.sep).resolve())]
    if a.pdf:
        argv += ["--pdf", str(Path(a.pdf).resolve())]
    for n in a.not_ or []:
        argv += ["--not", n]
    if a.notlar_dosyasi:
        argv += ["--notlar-dosyasi", str(Path(a.notlar_dosyasi).resolve())]
    for k in a.kutuphane or []:
        argv += ["--kutuphane", str(Path(k).resolve())]
    for ad in ("kod", "tarih", "tasarlayan", "cizen", "kontrol", "onaylayan"):
        if getattr(a, ad):
            argv += [f"--{ad}", getattr(a, ad)]
    return argv


def hazirla(a) -> None:
    from seemotor import opendata
    from seemotor.pdf_yorumlar import sayfa_gorselleri, yorumlari_cikar

    calisma = Path(a.calisma)
    if a.sep:
        _yerel_oku(a)
    elif not a.listeler:
        sys.exit("HATA: --listeler (SEE Open Data dışa aktarımı .xls) ya da yerel modda --sep (SEE projesi) gerekli.")
    if calisma.exists():
        shutil.rmtree(calisma)
    (calisma / "girdi").mkdir(parents=True)
    kaynak = Path(a.listeler)
    if not kaynak.exists():
        sys.exit(f"HATA: {kaynak} yok.")
    if kaynak.suffix.lower() != ".xls":
        sys.exit(f"HATA: {kaynak.name} .xls değil. SEE'de Open Data > Export Database Lists To Excel ile dışa aktarılan "
                 ".xls dosyası gerekir (SEE yalnız .xls yazar ve okur).")
    listeler = calisma / "girdi" / kaynak.name
    shutil.copy2(kaynak, listeler)
    try:
        v = opendata.oku(listeler)
    except opendata.OpenDataHatasi as e:
        sys.exit(f"HATA: {e}")
    d: dict = {"calisma": str(calisma), "listeler": str(listeler), "pdf": "", "notlar": [], "uyarilar": [],
               "zaman": dt.datetime.now().isoformat(timespec="seconds"), "hazirla_argv": _hazirla_argv(a)}
    if a.sep:
        d["sep"] = str(Path(a.sep).resolve())
        d["see_pdf"] = str(Path(getattr(a, "see_pdf", "") or a.pdf).resolve()) if (getattr(a, "see_pdf", "") or a.pdf) else ""
    d["sayfalar"] = _sayfalar(v)
    uyarilar = d["uyarilar"]
    eksik = [opendata.LISTELER[l][0] for l in (4001, 4010, 4020, 4060) if v.liste(l) is None]
    if eksik:
        uyarilar.append("Open Data dışa aktarımında şu listeler yok: " + ", ".join(eksik) + ". Dışa aktarırken tüm "
                        "listeleri işaretlemesini isteyin (eksik listedeki alanlar değiştirilemez).")
    nk = calisma / "notlar"
    nk.mkdir()
    notlar: list[dict] = d["notlar"]
    pr = None
    if a.pdf:
        pdf = calisma / "girdi" / Path(a.pdf).name
        shutil.copy2(a.pdf, pdf)
        d["pdf"] = str(pdf)
        from seemotor.pdfsayfa import Proje

        pr = Proje(pdf)
        if d["sayfalar"] and len(pr) != len(d["sayfalar"]):
            uyarilar.append(f"PDF {len(pr)} sayfa, SEE projesi {len(d['sayfalar'])} sayfa: PDF bu projeden ya da tüm "
                            "sayfalarıyla basılmamış olabilir; not sayfalarını görüntüden doğrulayın.")
        kagitlar = {pr.sayfa(i).kagit() for i in range(1, len(pr) + 1)}
        if any("x" in k for k in kagitlar):
            uyarilar.append(f"PDF sayfa boyutu standart değil ({', '.join(sorted(kagitlar))}): SEE kâğıdı 1:1 basılmamışsa "
                            "mm koordinatları o oranda kayar; işaretler yine doğru yerde görünür ama mm değerleri yaklaşık olur.")
        if not any(pr.sayfa(i).yazilar() for i in range(1, min(len(pr), 3) + 1)):
            uyarilar.append("PDF'te seçilebilir yazı yok (taranmış ya da yazılar eğriye çevrilmiş): yazı arama ve "
                            "işaretleme görüntüye dayanır.")
        yorumlar = yorumlari_cikar(pdf, nk / "kesitler")
        for s, veri in (sayfa_gorselleri(pdf, yorumlar, dpi=110) if yorumlar else {}).items():
            (nk / f"musteri-sayfa{s}.png").write_bytes(veri)
        for y in yorumlar:
            sayfa = pr.sayfa(y.sayfa)
            notlar.append({"no": y.no, "sayfa": y.sayfa, "yazar": y.yazar, "tarih": y.tarih, "metin": y.metin,
                           "tur_pdf": y.tur_pdf, "kesit": y.kesit, "cevap_verilen": y.cevap_verilen,
                           "konum_mm": list(sayfa.kutu_mm(y.kapsayan()))})
    else:
        uyarilar.append("Proje PDF'i verilmedi: çizim değişiklikleri sayfa üstünde işaretlenemez. SEE'den PDF basıp "
                        "(ya da müşterinin notlu PDF'ini) yüklemesini isteyin.")
    metin = ""
    if a.notlar_dosyasi:
        metin = Path(a.notlar_dosyasi).read_text(encoding="utf-8-sig")
    for n in a.not_ or []:
        metin += "\n" + n
    for satir in metin.splitlines():
        satir = re.sub(r"^\s*(?:[•*]\s+|-\s+|\d+[.)]\s*)", "", satir).strip()  # madde işareti; "-K1" gibi adlar korunur
        if satir:
            notlar.append({"no": len(notlar) + 1, "sayfa": 0, "yazar": "Yazılı", "tarih": "", "metin": satir,
                           "tur_pdf": "Yazılı", "kesit": ""})
    if not notlar:
        uyarilar.append("Not yok: notlu PDF'i (--pdf) ya da yazılı notları (--not) verin.")

    for n in notlar:
        parca = [f"Not #{n['no']} ({n['yazar']}): \"{n['metin']}\""]
        if n.get("cevap_verilen"):
            parca.append(f"(Bu not #{n['cevap_verilen']} notuna cevap.)")
        if n["sayfa"]:
            k = n["sayfa"]
            parca.append(f"PDF sayfa {k} = SEE sayfası: {_sayfa_adi(d, k) or '(belge listesinde yok)'}")
            if pr is not None:
                parca.append(f"Notun yeri (SEE mm, orijin sol alt): {n['konum_mm']}")
                if (nk / f"musteri-sayfa{k}.png").exists():
                    parca.append(f"Müşterinin işaretli sayfası: {nk / f'musteri-sayfa{k}.png'}")
                if n.get("kesit"):
                    parca.append(f"Notun yakın görüntüsü: {n['kesit']}")
                parca.append("Notun çevresindeki yazılar ((x0,y0)-(x1,y1) mm):\n" + _yakin_yazilar(pr.sayfa(k), n["konum_mm"]))
            diger = [m for m in notlar if m["sayfa"] == k and m["no"] != n["no"]]
            if diger:
                parca.append("Aynı sayfadaki diğer notlar:\n" + "\n".join(f"  #{m['no']}: {m['metin'][:200]}" for m in diger))
            parca.append("Bu sayfanın liste satırları (* = Open Data ile değiştirilebilir alan):\n"
                         + _sayfa_satirlari(v, str(k)))
        else:
            n["aday_sayfalar"] = _aday_sayfalar(n["metin"], d, v)
            parca.append("Yazılı not: sayfası bilinmiyor. Aday sayfalar: "
                         + (", ".join(f"{x} ({_sayfa_adi(d, x)})" for x in n["aday_sayfalar"]) or "(bulunamadı — 'liste --ara')"))
            sozcuk = {w.upper() for w in re.findall(r"(?<![\w])[-+=][A-Za-z][\w.]*(?::\w+)?", n["metin"])}
            if sozcuk:
                parca.append("Adı geçen bileşenlerin liste satırları:\n" + _ara_satirlar(v, sozcuk, sinir=60))
        (nk / f"not{n['no']}.txt").write_text("\n\n".join(parca), encoding="utf-8")

    # revizyon
    revler = v.revizyonlar()
    dolu = [r for r in revler if r.get("kod")]
    son = dolu[-1] if dolu else None
    satir = (son["satir"] + 1) if son else 0
    if not revler:
        uyarilar.append("Proje bilgisinde antet revizyon alanları (Revizyon n No ...) yok: revizyon satırı yazılamaz.")
    elif satir > max(r["satir"] for r in revler):
        uyarilar.append("Antetteki revizyon satırlarının hepsi dolu: yeni revizyon satırı yazılamaz (SEE'de elle).")
    rev = {"kod": a.kod or opendata.sonraki_kod(son["kod"] if son else ""),
           "tarih": a.tarih or dt.date.today().strftime("%d.%m.%Y"), "satir": satir}
    for ad in ("tasarlayan", "cizen", "kontrol", "onaylayan"):
        rev[ad] = getattr(a, ad) or (son or {}).get(ad, "")
    d["rev"] = rev
    d["revizyonlar"] = revler

    # Autogen makro kütüphaneleri
    d["kutuphaneler"] = []
    for k in a.kutuphane or []:
        from seemotor import autogen

        hedef = calisma / "girdi" / Path(k).name
        shutil.copy2(k, hedef)
        try:
            makrolar = autogen.kutuphane_oku(hedef)
        except Exception as e:  # noqa: BLE001
            uyarilar.append(f"{Path(k).name} okunamadı ({type(e).__name__}: {e}).")
            continue
        yol = calisma / f"kutuphane-{hedef.stem}.txt"
        yol.write_text("\n".join(f"{m['klasor']}\t{m['ad']}\t{m['aciklama']}" for m in makrolar), encoding="utf-8")
        d["kutuphaneler"].append({"dosya": hedef.name, "liste": str(yol), "sayi": len(makrolar),
                                  "klasorler": sorted({m["klasor"] for m in makrolar})})
    _durum_yaz(calisma, d)

    proje_adi = _proje_adi(v, kaynak.stem)
    print(f"Proje: {proje_adi} — müşteri: {v.proje_ara('müşteri', 'customer') or '?'} — {len(d['sayfalar'])} sayfa"
          + (f"; PDF {len(pr)} sayfa." if pr is not None else "."))
    print("Antetteki revizyonlar: " + (", ".join(f"{r['kod']} {r.get('tarih', '')}" for r in dolu) or "yok")
          + f". Yeni revizyon: {rev['kod']} ({rev['tarih']}), antet satırı {rev['satir']}; imzalar: "
          + ", ".join(f"{ad}={rev[ad] or '-'}" for ad in ("tasarlayan", "cizen", "kontrol", "onaylayan")) + ".")
    for u in uyarilar:
        print("UYARI: " + u)
    print("\nSayfalar (PDF sayfa no = SEE kitap no):")
    for s in d["sayfalar"]:
        print(f"  {s['kitap']:>3}: {_sayfa_adi(d, s['kitap'])}")
    print(f"\n{len(notlar)} not (ayrıntı: {nk}/notN.txt):")
    for n in notlar:
        yer = f"s.{n['sayfa']}" if n["sayfa"] else ("yazılı → aday s. " + ",".join(map(str, n.get("aday_sayfalar", [])[:4]))
                                                    if n.get("aday_sayfalar") else "yazılı")
        print(f"  #{n['no']} ({yer}) {n['metin'][:200]}")
    for k in d["kutuphaneler"]:
        print(f"\nAutogen kütüphanesi {k['dosya']}: {k['sayi']} makro/sembol, klasörler: {', '.join(k['klasorler'])} "
              f"(liste: {k['liste']})")
    ogr = ogrenilenleri_oku(Path(a.gelisim))
    if ogr:
        print("\nÖĞRENİLENLER (önceki işlerden kalıcı kurallar; planı bunlara göre yaz):\n" + ogr)
    if d.get("sep"):
        print(f"\nYEREL SEE MODU: {Path(d['sep']).name}. 'uygula' planı SEE'de uygular; yeni revizyon .sep ve PDF olarak "
              "asıl projenin yanına yazılır (asıl dosyaya dokunulmaz).")
    print(f"\nÇalışma klasörü: {calisma}")


# ---- sayfa / liste / tarif ----------------------------------------------------------------------------------
def sayfa(a) -> None:
    calisma = Path(a.calisma)
    d = _durum_oku(calisma)
    v = _veri(d)
    if a.yeni:
        son = calisma / "son-cikti.json"
        yol = Path(json.loads(son.read_text(encoding="utf-8")).get("see_pdf") or "") if son.exists() else Path()
        if not yol.is_file():
            sys.exit("HATA: SEE'nin bastığı yeni PDF yok (yerel modda 'uygula' çalıştırın).")
        from seemotor.pdfsayfa import Proje

        pr, no = Proje(yol), a.sayfa
    elif a.sonra:
        yol = calisma / "cikti" / "isaretli.pdf"
        if not yol.exists():
            sys.exit("HATA: önce 'uygula' çalıştırın (işaretli PDF yok).")
        from seemotor.pdfsayfa import Proje

        pr = Proje(yol)
        no = a.sayfa + int(json.loads((calisma / "son-cikti.json").read_text(encoding="utf-8")).get("on_sayfa", 0))
    else:
        pr, no = _pdf(d), a.sayfa
    s = pr.sayfa(no)
    bolge = _bolge(a.bolge)
    ad = f"s{a.sayfa}" + ("-yeni" if a.yeni else "-sonra" if a.sonra else "") + ("-" + "-".join(f"{x:g}" for x in bolge) if bolge else "")
    png = s.goruntu(calisma / "gorsel" / f"{ad}.png", bolge)
    print(f"PDF sayfa {a.sayfa}: {_sayfa_adi(d, a.sayfa)} — kâğıt {s.kagit()} ({s.w:.0f} x {s.h:.0f} mm)")
    print(f"Görüntü (mm ızgaralı, SEE koordinatı: orijin sol alt, x sağa, y yukarı): {png}")
    yazilar = s.yazilar()
    if bolge:
        yazilar = [y for y in yazilar if bolge[0] <= y.merkez[0] <= bolge[2] and bolge[1] <= y.merkez[1] <= bolge[3]]
    if a.ilgi:
        ilgi = a.ilgi.casefold()
        yazilar.sort(key=lambda y: ilgi not in y.metin.casefold())
    yazilar = yazilar[:a.en_fazla]
    print(f"\nYazılar ({len(yazilar)}; (x0,y0)-(x1,y1) mm):")
    for y in yazilar:
        print(f"  ({y.kutu[0]:.1f},{y.kutu[1]:.1f})-({y.kutu[2]:.1f},{y.kutu[3]:.1f}) {y.metin}")
    if not (a.sonra or a.yeni):
        print("\nBu sayfanın liste satırları (* = Open Data ile değiştirilebilir):\n" + _sayfa_satirlari(v, str(a.sayfa)))


def liste(a) -> None:
    d = _durum_oku(Path(a.calisma))
    v = _veri(d)
    if a.proje:
        print("Proje bilgisi (liste 1; * = revizyon satırı alanı):")
        from seemotor.opendata import rev_alanlari

        rev = {x for n in range(5) for x in rev_alanlari(n).values()}
        for alan, baslik in zip(v.proje_bilgisi[0], v.proje_bilgisi[1]):
            print(f"  {alan}:{_tek(baslik)}{'*' if alan in rev else ''} = {_tek(v.proje(alan))}")
        return
    sozcuk = {w.upper() for w in (a.ara or [])}
    print(_ara_satirlar(v, sozcuk, a.liste, str(a.sayfa) if a.sayfa else None, a.en_fazla))


def tarif(a) -> None:
    from seemotor import katalog
    from seemotor.opendata import ICE_ALANLAR, LISTELER

    d = _durum_oku(Path(a.calisma))
    v = _veri(d)
    print("Open Data ile değiştirilebilen alanlar (alan_degistir, alan_doldur; liste: alan kimliği:başlık):")
    for lid, alanlar in ICE_ALANLAR.items():
        t = v.liste(lid)
        if t is None:
            print(f"- {lid} {LISTELER[lid][0]}: (dışa aktarımda yok)")
            continue
        var = [f"{x}:{_tek(t.baslik(x))}" for x in t.alanlar if x in alanlar]
        print(f"- {lid} {LISTELER[lid][0]}: " + ", ".join(var))
    print("- 1 Proje bilgisi (proje_degistir): tüm alanlar; liste için 'liste --proje'. Antet revizyon satırını araç yazar.")
    print("\nSembol kataloğu (sembol_ekle; SEE V8R4 'Electrical & Automation' kütüphanesi, uçlar yerleştirme noktasına göre):")
    print(katalog.katalog_metni())
    for k in d.get("kutuphaneler", []):
        print(f"\nAutogen makroları: {k['dosya']} ({k['sayi']}; {k['liste']})")


# ---- uygula -------------------------------------------------------------------------------------------------
class _Adim:
    def __init__(self, kimlik: str, not_no: int, islem: dict):
        self.kimlik, self.not_no, self.islem = kimlik, not_no, islem
        self.tur = islem.get("islem", "")
        self.sayfa = int(islem.get("sayfa") or 0)
        self.metin = ""
        self.durum = ""
        self.isaret = False
        self.see = ""  # yerel modda SEE'nin sonucu (durum)


def _kisa(s, n: int = 60) -> str:
    s = _tek(s)
    return s if len(s) <= n else s[:n - 1] + "…"


def _islem_metni(i: dict) -> str:
    from seemotor import katalog

    t = i.get("islem")
    if t == "sembol_ekle":
        k = katalog.bul(i.get("sembol", ""))
        yol = katalog.tam_yol(k) if k else (i.get("kutuphane_yolu") or i.get("sembol") or "?")
        uc = ", ".join(f"{no or '?'}@({x:g},{y:g})" for no, (x, y) in
                       zip(i.get("uclar") or (k["varsayilan"] if k else []), katalog.uc_konumlari(k, float(i["x"]), float(i["y"])))
                       ) if k else ""
        oz = "; ".join(f"{x}: {y}" for x, y in (i.get("ozellikler") or {}).items())
        return (f"Sembol ekle: {i.get('urun', '')} = {yol}, yerleştirme noktası (ilk uç) x={i.get('x')}, y={i.get('y')} mm"
                + (f"; uçlar {uc}" if uc else "") + (f"; açıklama: {i['yeni']}" if i.get("yeni") else "")
                + (f"; özellikler: {oz}" if oz else ""))
    if t == "sembol_sil":
        return f"Sembolü sil: {i.get('urun', '')}" + (f" ({i['aciklama_tr']})" if i.get("aciklama_tr") else "")
    if t == "sembol_tasi":
        return f"Sembolü taşı: {i.get('urun', '')}, dx={i.get('dx_mm', 0)} mm, dy={i.get('dy_mm', 0)} mm"
    if t == "tel_ciz":
        return ("Tel çiz: " + " → ".join(f"({p[0]:g},{p[1]:g})" for p in i.get("noktalar") or [])
                + (f", tel no {i['numara']}" if i.get("numara") else ""))
    if t == "tel_sil":
        return "Tel parçasını sil: " + " – ".join(f"({p[0]:g},{p[1]:g})" for p in i.get("noktalar") or [])
    if t == "yazi_degistir":
        return f"Yazıyı değiştir: \"{i.get('eski', '')}\" → \"{i.get('yeni', '')}\" (SEE: Find and Replace / Bul ve Değiştir)"
    if t == "elle":
        return str(i.get("aciklama_tr") or "")
    return json.dumps(i, ensure_ascii=False)


def _plan_denetimi(plan: dict, d: dict) -> list[str]:
    from seemotor import katalog

    sorunlar = []
    sayfa_sayisi = max([s["kitap"] for s in d.get("sayfalar", [])] or [0])
    notlar = plan.get("notlar")
    if not isinstance(notlar, list):
        return ["plan.json'da 'notlar' listesi yok (biçim: references/plan-bicimi.md)"]
    tum = notlar + list(plan.get("revizeler") or [])
    silinen = {str(i.get("urun", "")).strip() for n in tum for i in n.get("islemler") or [] if i.get("islem") == "sembol_sil"}
    for n in tum:
        no = n.get("no")
        for k, i in enumerate(n.get("islemler") or [], 1):
            t = i.get("islem")
            yer = f"not #{no} işlem {k} ({t})"
            if t not in ("alan_degistir", "alan_doldur", "proje_degistir", *ELLE_ISLEMLER):
                sorunlar.append(f"{yer}: bilinmeyen işlem")
                continue
            if t in ELLE_ISLEMLER and t != "elle":
                s = int(i.get("sayfa") or 0)
                if s < 1 or (sayfa_sayisi and s > sayfa_sayisi):
                    sorunlar.append(f"{yer}: geçerli 'sayfa' yok (1..{sayfa_sayisi or '?'})")
            if t == "alan_degistir" and (i.get("liste") in (None, "") or not i.get("alan") or not i.get("eslesme")
                                         or "yeni" not in i):
                sorunlar.append(f"{yer}: liste, eslesme, alan, yeni gerekli")
            if t == "alan_degistir" and str((i.get("eslesme") or {}).get("160010", "")).strip() in silinen - {""}:
                sorunlar.append(f"{yer}: {i['eslesme']['160010']} planda elle silinip yeniden ekleniyor; Open Data değişikliği "
                                "silinen bileşene gider. Yeni değerleri sembol_ekle'nin 'yeni' / 'ozellikler' alanına yaz")
            if t == "alan_doldur" and not (str(i.get("liste") or "").isdigit() and i.get("alan") and i.get("sablon")):
                sorunlar.append(f"{yer}: liste, alan, sablon gerekli")
            if t == "proje_degistir" and not (i.get("alan") and "yeni" in i):
                sorunlar.append(f"{yer}: alan, yeni gerekli")
            if t == "sembol_ekle":
                if not (katalog.bul(i.get("sembol", "")) or i.get("kutuphane_yolu")):
                    sorunlar.append(f"{yer}: '{i.get('sembol')}' katalogda yok; katalog dışı sembol için 'kutuphane_yolu' yaz")
                if i.get("x") is None or i.get("y") is None:
                    sorunlar.append(f"{yer}: x, y gerekli")
                kotu = [k for k in (i.get("ozellikler") or {}) if not str(k).isdigit()]
                if kotu:
                    sorunlar.append(f"{yer}: ozellikler anahtarları SEE özellik kimliği olmalı (ör. 160040 ekipman), "
                                    f"ad değil: {', '.join(map(str, kotu))}")
            if t in ("tel_ciz", "tel_sil"):
                p = i.get("noktalar") or []
                if len(p) < 2:
                    sorunlar.append(f"{yer}: en az iki nokta gerekli")
                elif t == "tel_ciz" and any(a[0] != b[0] and a[1] != b[1] for a, b in zip(p, p[1:])):
                    sorunlar.append(f"{yer}: tel parçaları yatay ya da dikey olmalı (ardışık noktalar aynı x ya da aynı y)")
            if t in ("sembol_sil", "sembol_tasi") and not i.get("urun"):
                sorunlar.append(f"{yer}: urun (bileşen adı, ör. -F3) gerekli")
            if t == "yazi_degistir" and not (i.get("eski") and "yeni" in i):
                sorunlar.append(f"{yer}: eski, yeni gerekli")
            if t == "elle" and not i.get("aciklama_tr"):
                sorunlar.append(f"{yer}: aciklama_tr gerekli")
    return sorunlar


def _isaretle(kalem, sayfa, adim: _Adim) -> bool:
    """Adımı PDF sayfasına çizer. Döner: yerini bulup çizebildi mi."""
    from seemotor import katalog

    i = adim.islem
    t = adim.tur
    etiket = adim.kimlik

    def bul(metin: str):
        kutular = sayfa.ara(metin, tam=True) or sayfa.ara(metin)
        return kutular

    if t == "sembol_ekle":
        x, y = float(i["x"]), float(i["y"])
        k = katalog.bul(i.get("sembol", ""))
        kx0, ky0, kx1, ky1 = (k["kutu"] if k else (-12, -20, 2, 0))
        kalem.kutu((x + kx0, y + ky0, x + kx1, y + ky1), MAVI, 0.8, kesik="[2 1] 0", dolgu=(0.85, 0.92, 1), opak=0.35)
        for ux, uy in (katalog.uc_konumlari(k, x, y) if k else [(x, y)]):
            kalem.daire(ux, uy, 0.7, MAVI, dolgu=MAVI)
        kalem.etiket(x + kx1 + 1.5, y + ky1 - 3, f"{etiket} EKLE {i.get('urun', '')} ({k['kimlik'] if k else 'sembol'})",
                     2.2, MAVI)
        return True
    if t == "tel_ciz":
        p = [(float(a), float(b)) for a, b in i["noktalar"]]
        kalem.cizgi(p, MAVI, 1.0)
        for q in (p[0], p[-1]):
            kalem.daire(*q, 0.7, MAVI, dolgu=MAVI)
        kalem.etiket(p[0][0] + 1.5, p[0][1] + 1.0, f"{etiket} TEL" + (f" {i['numara']}" if i.get("numara") else ""), 2.0, MAVI)
        return True
    if t == "tel_sil":
        p = [(float(a), float(b)) for a, b in i["noktalar"]]
        kalem.cizgi(p, KIRMIZI, 1.6, kesik="[1.5 1] 0")
        mx, my = (p[0][0] + p[1][0]) / 2, (p[0][1] + p[1][1]) / 2
        kalem.carpi((mx - 1.5, my - 1.5, mx + 1.5, my + 1.5))
        kalem.etiket(mx + 2, my + 1, f"{etiket} TELİ SİL", 2.0)
        return True
    if t in ("sembol_sil", "sembol_tasi"):
        kutular = bul(str(i["urun"]))
        if not kutular:
            return False
        x0, y0, x1, y1 = kutular[0]
        if t == "sembol_sil":
            kalem.kutu((x0 - 1, y0 - 1, x1 + 1, y1 + 1), KIRMIZI, 1.0)
            kalem.carpi((x0 - 1, y0 - 1, x1 + 1, y1 + 1))
            kalem.etiket(x1 + 2, y1, f"{etiket} SİL {i['urun']}", 2.2)
        else:
            dx, dy = float(i.get("dx_mm") or 0), float(i.get("dy_mm") or 0)
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            kalem.kutu((x0 - 1, y0 - 1, x1 + 1, y1 + 1), TURUNCU, 1.0)
            kalem.cizgi([(mx, my), (mx + dx, my + dy)], TURUNCU, 1.0)
            kalem.kutu((x0 - 1 + dx, y0 - 1 + dy, x1 + 1 + dx, y1 + 1 + dy), TURUNCU, 0.8, kesik="[2 1] 0")
            kalem.etiket(x1 + 2, y1, f"{etiket} TAŞI {i['urun']} ({dx:+g}, {dy:+g} mm)", 2.2, TURUNCU)
        return True
    if t == "yazi_degistir":
        kutular = bul(str(i["eski"]))
        if not kutular:
            return False
        for x0, y0, x1, y1 in kutular[:6]:
            kalem.kutu((x0 - 0.8, y0 - 0.8, x1 + 0.8, y1 + 0.8), TURUNCU, 1.0)
        x0, y0, x1, y1 = kutular[0]
        kalem.etiket(x1 + 2, y1, f"{etiket} → {_kisa(i.get('yeni', ''), 50)}", 2.2, TURUNCU)
        return True
    if t == "elle":
        k = i.get("konum")
        if not (isinstance(k, list) and len(k) == 4):
            return False
        kalem.kutu(tuple(float(v) for v in k), KIRMIZI, 1.0, kesik="[3 1.5] 0")
        kalem.etiket(float(k[2]) + 1.5, float(k[3]) - 3, f"{etiket} {_kisa(i.get('aciklama_tr', ''), 70)}", 2.2)
        return True
    return False


def _talimat_sayfalari(doc, satirlar: list[tuple[str, str]], boyut) -> int:
    """İşaretli PDF'in başına adım listesi sayfaları ekler. satirlar: (biçim, metin); biçim: h1/h2/p. Döner: eklenen sayfa."""
    import pymupdf

    from seemotor.pdfsayfa import _TTF

    w, h = boyut
    eklenen = 0
    sayfa, y = None, 0.0
    pay = 36
    for bicim, metin in satirlar:
        boy = {"h1": 16, "h2": 12, "p": 9.5}[bicim]
        f = pymupdf.Font(fontfile=_TTF) if _TTF else pymupdf.Font("helv")
        genislik = w - 2 * pay - (14 if bicim == "p" else 0)
        # satırı sar
        kelimeler, parcalar, cari = metin.split(), [], ""
        for k in kelimeler:
            dene = (cari + " " + k).strip()
            if f.text_length(dene, fontsize=boy) > genislik and cari:
                parcalar.append(cari)
                cari = k
            else:
                cari = dene
        parcalar.append(cari)
        gereken = len(parcalar) * boy * 1.3 + (8 if bicim != "p" else 3)
        if sayfa is None or y + gereken > h - pay:
            sayfa = doc.new_page(eklenen, width=w, height=h)
            eklenen += 1
            if _TTF:
                sayfa.insert_font(fontname="dejavu", fontfile=_TTF)
            y = pay
        y += 6 if bicim != "p" else 0
        for p in parcalar:
            y += boy * 1.3
            sayfa.insert_text((pay + (14 if bicim == "p" else 0), y), p, fontname="dejavu" if _TTF else "helv",
                              fontsize=boy, color=(0.1, 0.1, 0.1) if bicim == "p" else (0.6, 0, 0))
        y += 3
    return eklenen


def _yeni_dosya_adi(stem: str, eski_kod: str, yeni_kod: str) -> str:
    """Yeni revizyonun dosya adı: addaki eski revizyon kodu yenisiyle değişir ("123456-1L J02" -> "123456-2L J02");
    kod adda yoksa sona eklenir. ChatGPT'nin yüklemede eklediği "(2)" atılır."""
    stem = re.sub(r"\s*\(\d+\)$", "", stem).strip()
    if eski_kod:
        es = list(re.finditer(rf"(?<![A-Za-z0-9]){re.escape(eski_kod)}(?![A-Za-z0-9])", stem))
        if es:
            k = es[-1]
            return stem[:k.start()] + yeni_kod + stem[k.end():]
    return f"{stem} - {yeni_kod}"


def _yerel_uygula(d: dict, calisma: Path, cikti: Path, adimlar: list, rev: dict, rev_yaz: bool) -> dict:
    """Planı SEE'de uygular (yerel mod). Adımların durumlarını SEE sonucuyla günceller. Döner: {sep, pdf, see_pdf, genel}."""
    from seeyerel import calistir

    sorun = calistir.hazir_mi()
    sep = Path(d["sep"])
    if sorun or not sep.is_file():
        print(f"UYARI: yerel SEE modu çalışamadı ({sorun or f'{sep} yok'}); yalnız dosyalar üretiliyor.", flush=True)
        return {}
    eski = next((r["kod"] for r in reversed(d.get("revizyonlar") or []) if r.get("kod")), "")
    ad = _yeni_dosya_adi(sep.stem, eski, rev["kod"])
    is_klasoru = cikti / "see"
    print(f"SEE'de uygulanıyor: {sep.name} -> {ad}.sep (gizli SEE; asıl projeye dokunulmaz)", flush=True)
    try:
        r = calistir.plani_uygula(sep, is_klasoru / f"{ad}.sep", is_klasoru / f"{ad}.pdf",
                                  [{"kimlik": x.kimlik, "islem": x.islem} for x in adimlar],
                                  {k: rev.get(k, "") for k in ("kod", "tarih", "tasarlayan", "cizen", "kontrol", "onaylayan")}
                                  if rev_yaz else None, calisma / "see-calisma", lambda m: print("  " + m, flush=True))
    except Exception as e:  # noqa: BLE001
        print(f"HATA: SEE'de uygulanamadı: {e}. Dosya modundaki çıktılar (Open Data xls + işaretli PDF) üretiliyor.",
              flush=True)
        return {"genel": [["uygulanamadı", str(e)]]}
    for x in adimlar:
        s = r["sonuclar"].get(x.kimlik)
        if s:
            x.see = s[0]
            x.durum = f"SEE: {s[0]} — {s[1]}"
    # yeni dosyalar asıl projenin yanına (önceki 'uygula'nın ürettiği aynı adlı dosyanın üstüne yazılır; başka dosyanın asla)
    uretilen = set(d.get("uretilen") or [])
    sonuc = {"genel": r["genel"], "see_pdf": r.get("pdf", ""), "sep": r["sep"], "pdf": r.get("pdf", "")}
    for anahtar in ("sep", "pdf"):
        kaynak = Path(sonuc[anahtar]) if sonuc[anahtar] else None
        if not kaynak or not kaynak.is_file():
            continue
        hedef = sep.parent / kaynak.name
        n = 2
        while hedef.exists() and str(hedef) not in uretilen:
            hedef = sep.parent / f"{kaynak.stem} ({n}){kaynak.suffix}"
            n += 1
        try:
            shutil.copy2(kaynak, hedef)
            sonuc[anahtar] = str(hedef)
            uretilen.add(str(hedef))
        except OSError as e:
            print(f"UYARI: {hedef} yazılamadı ({e}); dosya çıktı klasöründe kaldı: {kaynak}", flush=True)
    d["uretilen"] = sorted(uretilen)
    _durum_yaz(calisma, d)
    return sonuc


def _acik_islemler(n: dict, v, plan_notlari: list[dict]) -> list[tuple[str, dict]]:
    """Notun işlemleri (kimlik, işlem). alan_doldur, satır gruplarına düşen alan_degistir işlemlerine açılır; kaynak alanı
    boş satırlar elle/ayrıca yapılacak iş olarak görünür kalır."""
    from seemotor import opendata

    ayrica = [i for m in plan_notlari for i in m.get("islemler") or [] if i.get("islem") == "alan_degistir"]
    sonuc = []
    for k, i in enumerate(n.get("islemler") or [], 1):
        kimlik = f"{n.get('no')}.{k}"
        if i.get("islem") != "alan_doldur":
            sonuc.append((kimlik, i))
            continue
        try:
            acik, bos = opendata.doldur(v, i, ayrica)
        except opendata.OpenDataHatasi as e:
            print(f"PLAN HATALI, düzelt ve yeniden çalıştır:\n- not #{n.get('no')} işlem {k} (alan_doldur): {e}")
            sys.exit(2)
        if bos:
            acik.append({"islem": "elle", "aciklama_tr": f"Kaynak alanı boş olduğu için doldurulamadı ({len(bos)}): "
                         f"{', '.join(bos)}. Bunlara değerlerini ayrıca alan_degistir ile ver."})
        sonuc += [(f"{kimlik}.{m}", x) for m, x in enumerate(acik, 1)]
    return sonuc


def uygula(a) -> None:
    import pymupdf

    from seemotor import autogen, opendata
    from seemotor.pdf_yorumlar import Yorum, excel_yaz
    from seemotor.pdfsayfa import Kalem, Sayfa

    calisma = Path(a.calisma)
    d = _durum_oku(calisma)
    plan_yolu = Path(a.plan)
    try:
        plan = json.loads(plan_yolu.read_text(encoding="utf-8-sig"))
    except Exception as e:  # noqa: BLE001
        sys.exit(f"HATA: plan.json okunamadı: {e}")
    sorunlar = _plan_denetimi(plan, d)
    if sorunlar:
        print("PLAN HATALI, düzelt ve yeniden çalıştır:\n- " + "\n- ".join(sorunlar))
        sys.exit(2)
    v = _veri(d)
    for n in list(plan["notlar"]) + list(plan.get("revizeler") or []):
        for k, i in enumerate(n.get("islemler") or [], 1):
            hata = opendata.baslik_alani_hatasi(v, int(i.get("liste") or 0), str(i.get("alan") or "")) \
                if i.get("islem") in ("alan_degistir", "alan_doldur") else ""
            if hata:
                sorunlar.append(f"not #{n.get('no')} işlem {k} ({i['islem']}): {hata}")
    if sorunlar:
        print("PLAN HATALI, düzelt ve yeniden çalıştır:\n- " + "\n- ".join(sorunlar))
        sys.exit(2)
    cikti = Path(a.cikti) if a.cikti else calisma / "cikti"
    if cikti.exists():
        shutil.rmtree(cikti)
    cikti.mkdir(parents=True)
    shutil.copy2(plan_yolu, calisma / "son-plan.json")
    notlar = {n["no"]: n for n in d["notlar"]}
    plan_notlari = list(plan["notlar"]) + list(plan.get("revizeler") or [])

    # 1) adımlar
    degisiklikler: list[opendata.Degisiklik] = []
    od_adim: list[tuple[_Adim, int]] = []  # (adım, değişiklik sırası)
    adimlar: list[_Adim] = []
    for n in plan_notlari:
        for kimlik, i in _acik_islemler(n, v, plan_notlari):
            ad = _Adim(kimlik, n.get("no"), i)
            adimlar.append(ad)
            if ad.tur in ("alan_degistir", "proje_degistir"):
                lid = int(i.get("liste") or 0) if ad.tur == "alan_degistir" else opendata.PROJE
                eslesme = {str(x): str(y) for x, y in (i.get("eslesme") or {}).items()}
                od_adim.append((ad, len(degisiklikler)))
                degisiklikler.append(opendata.Degisiklik(lid, eslesme, str(i["alan"]), str(i["yeni"]),
                                                          str(i.get("aciklama_tr") or "")))
            else:
                ad.metin = _islem_metni(i)
    rev = dict(d["rev"])
    rev.update({x: str(y) for x, y in (plan.get("revizyon") or {}).items() if x in rev} if isinstance(plan.get("revizyon"), dict) else {})
    rev_yaz = plan.get("revizyon", True) is not False and any(n.get("islemler") for n in plan_notlari)
    rev_degisiklik = []
    if rev_yaz and rev["satir"] <= max([r["satir"] for r in d.get("revizyonlar", [])] or [-1]):
        alanlar = opendata.rev_alanlari(int(rev["satir"]))
        for ad_, alan in alanlar.items():
            if rev.get(ad_):
                rev_degisiklik.append(opendata.Degisiklik(opendata.PROJE, {}, alan, rev[ad_], f"Revizyon {rev['kod']}"))
    degisen, sonuclar, proje = opendata.degisiklikleri_hazirla(v, degisiklikler + rev_degisiklik)
    for ad, sira in od_adim:
        r = sonuclar[sira]
        dd = r.d
        if dd.liste_id == opendata.PROJE:
            yer = f"Proje bilgisi {dd.alan} ({_tek(v.proje_basligi(dd.alan))})"
        else:
            t = v.liste(dd.liste_id)
            yer = (f"{opendata.LISTELER.get(dd.liste_id, ('?',))[0]}: "
                   + ", ".join(f"{(t.baslik(x) if t else x)}={_kisa(y, 50)}" for x, y in dd.eslesme.items())
                   + f" → {(t.baslik(dd.alan) if t else dd.alan)}")
        eski = sorted({_kisa(e, 40) for e in r.eskiler})
        ad.metin = f"{yer}: \"{' / '.join(eski) or '?'}\" → \"{_tek(dd.yeni)}\"" + (f" ({r.satir_sayisi} satır)" if r.satir_sayisi > 1 else "")
        ad.durum = f"UYGULANAMAZ: {r.hata}" if r.hata else "Open Data dosyasında"
    rev_hatalari = [r.hata for r in sonuclar[len(degisiklikler):] if r.hata]
    od_dosyasi = None
    if degisen or proje is not None:
        od_dosyasi = opendata.ice_aktarma_dosyasi_yaz(v, degisen, cikti / "opendata-ice-aktar.xls", proje)

    # 2) Autogen
    ag_dosyalari, ag_uyari = [], []
    if plan.get("autogen"):
        try:
            xls, cfg, ag_uyari = autogen.yaz(plan["autogen"], cikti / "autogen", "yeni-sayfalar")
            ag_dosyalari = [xls, cfg]
        except Exception as e:  # noqa: BLE001
            ag_uyari = [f"Autogen dosyaları yazılamadı: {e}"]

    # 2b) yerel SEE modu: plan SEE'nin içinde uygulanır (yeni .sep + PDF)
    yerel: dict = {}
    if d.get("sep") and not a.see_yok:
        yerel = _yerel_uygula(d, calisma, cikti, adimlar, rev, rev_yaz)
    uygulandi = bool(yerel.get("sep"))

    # 3) işaretli PDF
    on_sayfa = 0
    isaretli = None
    kontrol = calisma / "kontrol"
    shutil.rmtree(kontrol, ignore_errors=True)
    if d.get("pdf"):
        doc = pymupdf.open(d["pdf"])
        sayfa_isaret: dict[int, list[_Adim]] = {}
        for ad in adimlar:
            if ad.tur in ELLE_ISLEMLER:
                if ad.sayfa and 1 <= ad.sayfa <= len(doc):
                    sayfa_isaret.setdefault(ad.sayfa, []).append(ad)
                if not ad.see:
                    ad.durum = "SEE'de elle"
            elif not ad.durum.startswith("UYGULANAMAZ") and ad.tur == "alan_degistir":
                # Open Data değişikliğini, eski değeri sayfada görünüyorsa yeşil işaretle
                r = sonuclar[next(s for a_, s in od_adim if a_ is ad)]
                t = v.liste(r.d.liste_id)
                if t is not None:
                    for satir in t.satirlar:
                        if opendata.eslesir(t, satir, r.d.eslesme):
                            k = t.deger(satir, "120042")
                            if k.isdigit() and 1 <= int(k) <= len(doc):
                                ad.sayfa = ad.sayfa or int(k)
                                if ad not in sayfa_isaret.setdefault(int(k), []):
                                    sayfa_isaret[int(k)].append(ad)
        for no, liste_ in sorted(sayfa_isaret.items()):
            page = doc[no - 1]
            kalem = Kalem(page)
            sayfa = Sayfa(page, no)
            for ad in liste_:
                if ad.tur == "alan_degistir":
                    r = sonuclar[next(s for a_, s in od_adim if a_ is ad)]
                    aranan = [str(y) for x, y in r.d.eslesme.items() if x in ("160010", "180110", "175100", "175152")]
                    aranan += [e for e in r.eskiler if e and len(e) >= 2]
                    for metin in aranan:
                        kutular = sayfa.ara(metin, tam=True) or sayfa.ara(metin)
                        if kutular:
                            x0, y0, x1, y1 = kutular[0]
                            kalem.kutu((x0 - 0.8, y0 - 0.8, x1 + 0.8, y1 + 0.8), YESIL, 1.0)
                            kalem.etiket(x1 + 2, y1, f"{ad.kimlik} OD: {_kisa(r.d.yeni, 40)}", 2.0, YESIL)
                            ad.isaret = True
                            break
                    continue
                try:
                    ad.isaret = _isaretle(kalem, sayfa, ad)
                except Exception as e:  # noqa: BLE001
                    ad.isaret = False
                    ad.durum += f" (işaret çizilemedi: {e})"
                if not ad.isaret and ad.tur != "elle" and not ad.see:
                    ad.durum += " — yeri PDF'te bulunamadı, işaretlenmedi"
        # talimat sayfaları
        satirlar = _talimat_metni(d, v, plan, adimlar, rev, rev_yaz, od_dosyasi, ag_dosyalari, yerel)
        ilk = doc[0].rect
        on_sayfa = _talimat_sayfalari(doc, satirlar, (ilk.width, ilk.height))
        isaretli = cikti / "isaretli.pdf"
        doc.save(isaretli, garbage=3, deflate=True)
        doc.close()
        # kontrol görüntüleri (işaretli sayfalar)
        from seemotor.pdfsayfa import Proje

        pr = Proje(isaretli)
        for no in sorted(sayfa_isaret):
            pr.sayfa(no + on_sayfa).goruntu(kontrol / f"s{no}.png", genislik_px=2000)
    else:
        for ad in adimlar:
            if ad.tur in ELLE_ISLEMLER and not ad.see:
                ad.durum = "SEE'de elle (PDF yok, işaretlenmedi)"
    # yerel mod: SEE'nin bastığı yeni PDF'te değişen sayfalar (ChatGPT sonucu buradan doğrular)
    yeni_goruntuler = []
    if yerel.get("see_pdf") and Path(yerel["see_pdf"]).is_file():
        from seemotor.pdfsayfa import Proje

        yp = Proje(Path(yerel["see_pdf"]))
        for no in sorted({ad.sayfa for ad in adimlar if ad.sayfa and ad.see}):
            if 1 <= no <= len(yp):
                yeni_goruntuler.append(yp.sayfa(no).goruntu(kontrol / f"yeni-s{no}.png", genislik_px=2000))

    # 4) cevap listesi, rapor, adımlar
    yorumlar, oneriler = [], []
    for nd in d["notlar"]:
        y = Yorum(no=nd["no"], sayfa=nd["sayfa"], yazar=nd.get("yazar", ""), tarih=nd.get("tarih", ""),
                  metin=nd["metin"], tur_pdf=nd.get("tur_pdf", ""), konum=[0, 0, 0, 0],
                  cevap_verilen=nd.get("cevap_verilen"), kesit=nd.get("kesit", ""))
        yorumlar.append(y)
        pn = next((n for n in plan["notlar"] if n.get("no") == nd["no"]), {})
        adlar = [ad for ad in adimlar if ad.not_no == nd["no"]]
        oneriler.append({"tur": pn.get("tur", ""), "cevap_en": pn.get("cevap_en", ""), "guven": pn.get("guven", ""),
                         "rev_aciklama_en": pn.get("rev_aciklama_en", ""), "rev_aciklama_tr": pn.get("ozet_tr", ""),
                         "onerilen_islem": (pn.get("ozet_tr", "") + ("\n" if adlar else "")
                                            + "\n".join(f"{ad.kimlik} {ad.metin} [{ad.durum}]" for ad in adlar)).strip()})
    excel_yaz(yorumlar, cikti / "yorum-cevaplari.xlsx", Path(d.get("pdf") or d["listeler"]).name, oneriler)
    satirlar = _talimat_metni(d, v, plan, adimlar, rev, rev_yaz, od_dosyasi, ag_dosyalari, yerel)
    (cikti / "SEE-adimlari.txt").write_text(_duz_metin(satirlar), encoding="utf-8")
    see_mesajlari = [f"SEE: {g[0]} — {g[1]}" for g in yerel.get("genel", []) if g[0] != "uygulandı"]
    _rapor_yaz(cikti / "rapor.html", d, v, plan, adimlar, rev, rev_yaz, rev_hatalari + see_mesajlari, ag_uyari, satirlar,
               kontrol)
    shutil.copy2(plan_yolu, cikti / "plan.json")
    proje_adi = re.sub(r'[\\/:*?"<>|]+', "_", _proje_adi(v, Path(d["listeler"]).stem))[:60].strip()
    paket = cikti / f"{proje_adi} - {rev['kod']} - SEE revizyonu.zip"
    with zipfile.ZipFile(paket, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(cikti.rglob("*")):
            if f.is_file() and f != paket:
                z.write(f, f.relative_to(cikti).as_posix())
        for f in sorted(kontrol.glob("*.png")) if kontrol.exists() else []:
            z.write(f, f"kontrol/{f.name}")
    ozet = {"opendata": str(od_dosyasi or ""), "isaretli": str(isaretli or ""), "on_sayfa": on_sayfa, "zip": str(paket),
            "see_sep": yerel.get("sep", ""), "see_pdf": yerel.get("see_pdf", ""), "see_genel": yerel.get("genel", []),
            "adimlar": [{"kimlik": ad.kimlik, "tur": ad.tur, "metin": ad.metin, "durum": ad.durum} for ad in adimlar]}
    (calisma / "son-cikti.json").write_text(json.dumps(ozet, ensure_ascii=False, indent=1), encoding="utf-8")

    # 5) ekrana özet
    print(f"Revizyon {rev['kod']} ({rev['tarih']})" + ("" if rev_yaz else " — antet revizyon satırı YAZILMADI (plan)")
          + (f"; antet hatası: {'; '.join(rev_hatalari)}" if rev_hatalari else ""))
    for n in plan_notlari:
        adlar = [ad for ad in adimlar if ad.not_no == n.get("no")]
        print(f"\nNot #{n.get('no')} [{n.get('tur', '')}] {n.get('ozet_tr', '')}")
        for ad in adlar:
            print(f"   {ad.kimlik} {ad.tur}: {ad.metin}  [{ad.durum}{'' if ad.isaret or ad.tur not in ELLE_ISLEMLER else ''}]")
        if not adlar and n.get("cevap_en"):
            print(f"   (metin cevap) {n['cevap_en'][:200]}")
    for u in ag_uyari:
        print("AUTOGEN UYARISI: " + u)
    for g in yerel.get("genel", []):
        print(f"SEE: [{g[0]}] {g[1]}")
    hatali = [ad for ad in adimlar if ad.durum.startswith("UYGULANAMAZ") or "bulunamadı" in ad.durum
              or ad.see in ("uygulanamadı", "kontrol edin")]
    if hatali:
        print(f"\nDİKKAT: {len(hatali)} işlem uygulanamadı ya da işaretlenemedi: "
              + ", ".join(ad.kimlik for ad in hatali) + ". Planı düzelt ve yeniden çalıştır.")
    if kontrol.exists():
        print(f"\nKontrol görüntüleri (işaretli sayfalar, mm ızgaralı): {kontrol}")
    if uygulandi:
        print(f"\nSEE'DE UYGULANDI. Yeni proje: {yerel['sep']}\nYeni PDF: {yerel.get('pdf') or '(basılamadı)'}")
        if yeni_goruntuler:
            print("Yeni PDF'te değişen sayfalar (sonucu bunlardan doğrula): " + ", ".join(str(g) for g in yeni_goruntuler))
        print("(Open Data dosyası ve işaretli PDF yalnız yedek / değişiklik özeti olarak üretildi.)")
    print(f"Open Data içe aktarma dosyası: {od_dosyasi or '(değişiklik yok)'}")
    for f in ag_dosyalari:
        print(f"Autogen: {f}")
    if isaretli:
        print(f"İşaretli PDF (ilk {on_sayfa} sayfa uygulama talimatı): {isaretli}")
    print(f"Rapor: {cikti / 'rapor.html'}\nCevap listesi: {cikti / 'yorum-cevaplari.xlsx'}\nHepsi tek dosyada: {paket}")


def _talimat_metni(d, v, plan, adimlar, rev, rev_yaz, od_dosyasi, ag_dosyalari, yerel: dict | None = None
                   ) -> list[tuple[str, str]]:
    s: list[tuple[str, str]] = []
    proje = _proje_adi(v, Path(d["listeler"]).stem)
    if yerel and yerel.get("sep"):
        s.append(("h1", f"SEE revizyonu — {proje} — {rev['kod']} ({rev['tarih']})"))
        s.append(("p", f"Revizyon SEE'de otomatik uygulandı. Yeni proje: {Path(yerel['sep']).name}; yeni PDF: "
                       f"{Path(yerel['pdf']).name if yerel.get('pdf') else '(basılamadı)'}. Asıl projeye dokunulmadı. "
                       "Sonraki sayfalardaki işaretler değişikliklerin yerini gösterir."))
        for g in yerel.get("genel") or []:
            s.append(("p", f"[{g[0]}] {g[1]}"))
        s.append(("h2", "1. SEE'de yapılanlar"))
        for ad in adimlar:
            s.append(("p", f"{ad.kimlik}  {ad.metin}  [{ad.durum}]"))
        kalan = [ad for ad in adimlar if ad.see != "uygulandı"]
        if kalan:
            s.append(("h2", "2. Kontrol edilecek / elle yapılacak"))
            for ad in kalan:
                s.append(("p", f"{ad.kimlik}  sayfa {ad.sayfa or '-'}: {ad.metin}  [{ad.durum}]"))
        if ag_dosyalari:
            s.append(("h2", "Autogen ile yeni sayfalar (elle)"))
            s.append(("p", "Autogen penceresinde autogen/yeni-sayfalar.AutoGen ayarını ve yeni-sayfalar.xls'i seçin; "
                           "mevcut sayfaları silme seçeneği kapalı olsun. Yeni projede (yukarıdaki .sep) uygulayın."))
        cevap = [nn for nn in plan["notlar"] if not nn.get("islemler") and nn.get("cevap_en")]
        if cevap:
            s.append(("h2", "Yalnız metin cevabı olan notlar"))
            for nn in cevap:
                s.append(("p", f"#{nn.get('no')}  {nn.get('cevap_en')}"))
        return s
    s.append(("h1", f"SEE uygulama talimatı — {proje} — revizyon {rev['kod']} ({rev['tarih']})"))
    s.append(("p", "Önce projenin yedeğini alın. Adımları sırayla uygulayın; numaralar (ör. 3.2 = not 3, işlem 2) "
                   "sonraki sayfalardaki işaretlerle aynıdır. Mavi = eklenecek, kırmızı = silinecek, turuncu = "
                   "değişecek/taşınacak, yeşil = Open Data ile kendiliğinden değişecek."))
    n = 1
    od = [ad for ad in adimlar if ad.tur in ("alan_degistir", "proje_degistir") and not ad.durum.startswith("UYGULANAMAZ")]
    if od_dosyasi:
        s.append(("h2", f"{n}. Open Data içe aktarma (otomatik değişiklikler)"))
        s.append(("p", f"SEE'de projeyi açın: Open Data > Import Data From Excel To Database Lists (Excel'den veritabanı "
                       f"listelerine aktar). Dosya: {Path(od_dosyasi).name}. Listelerin hepsi işaretli kalsın, Import'a "
                       "basın. Dosyada yalnız değişen satırlar var."))
        for ad in od:
            s.append(("p", f"{ad.kimlik}  {ad.metin}"))
        if rev_yaz:
            s.append(("p", f"Antet: Revizyon satırı {rev['satir']} = {rev['kod']}, {rev['tarih']}, "
                           f"{rev.get('tasarlayan', '')} / {rev.get('cizen', '')} / {rev.get('kontrol', '')} / "
                           f"{rev.get('onaylayan', '')} (aynı dosyayla yazılır)."))
        n += 1
    if ag_dosyalari:
        s.append(("h2", f"{n}. Autogen ile yeni sayfalar"))
        s.append(("p", "Autogen penceresinde ayar dosyası olarak autogen/yeni-sayfalar.AutoGen'i yükleyin, Excel dosyası "
                       "olarak autogen/yeni-sayfalar.xls'i seçin. Mevcut sayfaları SİLME seçeneği kapalı olsun (yalnız yeni "
                       "sayfa eklenecek). İlk kullanımda projenin bir kopyasında deneyin."))
        n += 1
    elle = [ad for ad in adimlar if ad.tur in ELLE_ISLEMLER]
    if elle:
        s.append(("h2", f"{n}. SEE'de elle yapılacak çizim değişiklikleri"))
        for k in sorted({ad.sayfa for ad in elle}):
            s.append(("p", f"— Sayfa {k}: {_sayfa_adi(d, k)}" if k else "— Sayfası belirtilmemiş"))
            for ad in [x for x in elle if x.sayfa == k]:
                s.append(("p", f"{ad.kimlik}  {ad.metin}" + ("" if ad.isaret or ad.tur == "elle" else "  (PDF'te işaretlenemedi)")))
        n += 1
    s.append(("h2", f"{n}. Kaydet ve kontrol et"))
    s.append(("p", "Projeyi kaydedin, PDF basıp işaretli sayfalarla karşılaştırın. Müşteri cevapları "
                   "yorum-cevaplari.xlsx dosyasında."))
    cevap = [nn for nn in plan["notlar"] if not nn.get("islemler") and nn.get("cevap_en")]
    if cevap:
        s.append(("h2", "Yalnız metin cevabı olan notlar"))
        for nn in cevap:
            s.append(("p", f"#{nn.get('no')}  {nn.get('cevap_en')}"))
    return s


def _duz_metin(satirlar) -> str:
    return "\n".join(("\n" + m if b != "p" else "  " + m) for b, m in satirlar).strip() + "\n"


def _rapor_yaz(hedef: Path, d, v, plan, adimlar, rev, rev_yaz, rev_hatalari, ag_uyari, satirlar, kontrol: Path) -> None:
    e = html.escape
    notlar = {n["no"]: n for n in d["notlar"]}
    govde = [f"<h1>{e(satirlar[0][1])}</h1>"]
    if rev_hatalari:
        govde.append(f"<p class=h>Antet: {e('; '.join(rev_hatalari))}</p>")
    for u in ag_uyari:
        govde.append(f"<p class=h>Autogen: {e(u)}</p>")
    govde.append("<h2>Notlar</h2><table><tr><th>No</th><th>Sayfa</th><th>Müşteri notu</th><th>Tür</th><th>Yapılacak</th>"
                 "<th>Cevap (EN)</th></tr>")
    for n in list(plan["notlar"]) + list(plan.get("revizeler") or []):
        nd = notlar.get(n.get("no"), {})
        adlar = [ad for ad in adimlar if ad.not_no == n.get("no")]
        is_ = "<br>".join(f"<b>{e(ad.kimlik)}</b> {e(ad.metin)} <i class={'h' if 'UYGULANAMAZ' in ad.durum or 'bulunamadı' in ad.durum or ad.see in ('uygulanamadı', 'kontrol edin') else 'd'}>"
                          f"[{e(ad.durum)}]</i>" for ad in adlar)
        govde.append(f"<tr><td>{e(str(n.get('no')))}</td><td>{e(str(nd.get('sayfa') or ''))}</td>"
                     f"<td>{e(nd.get('metin', n.get('metin', '')))}</td><td>{e(n.get('tur', ''))}</td>"
                     f"<td>{e(n.get('ozet_tr', ''))}<br>{is_}</td><td>{e(n.get('cevap_en', ''))}</td></tr>")
    govde.append("</table><h2>SEE'de uygulama</h2>")
    for b, m in satirlar[1:]:
        govde.append(f"<h3>{e(m)}</h3>" if b != "p" else f"<p>{e(m)}</p>")
    if kontrol.exists():
        govde.append("<h2>İşaretli sayfalar</h2>")
        for f in sorted(kontrol.glob("s*.png"), key=lambda p: int(p.stem[1:])):
            govde.append(f"<h3>Sayfa {f.stem[1:]}: {e(_sayfa_adi(d, int(f.stem[1:])))}</h3><img src='kontrol/{f.name}'>")
        yeni = sorted(kontrol.glob("yeni-s*.png"), key=lambda p: int(p.stem[6:]))
        if yeni:
            govde.append("<h2>SEE'nin bastığı yeni PDF (değişen sayfalar)</h2>")
            for f in yeni:
                govde.append(f"<h3>Sayfa {f.stem[6:]}: {e(_sayfa_adi(d, int(f.stem[6:])))}</h3><img src='kontrol/{f.name}'>")
    stil = ("body{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#222}table{border-collapse:collapse}"
            "td,th{border:1px solid #ccc;padding:4px 6px;vertical-align:top;font-size:13px}th{background:#f0f0f0}"
            ".h{color:#b00}.d{color:#555}img{max-width:100%;border:1px solid #ddd}")
    hedef.write_text(f"<!doctype html><html lang=tr><meta charset=utf-8><title>{e(satirlar[0][1])}</title>"
                     f"<style>{stil}</style><body>{''.join(govde)}</body></html>", encoding="utf-8")


# ---- öğrenme ve kendini geliştirme --------------------------------------------------------------------------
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
    disari = Path("/mnt/data/ogrenilenler-see.md") if Path("/mnt/data").is_dir() else gelisim / "ogrenilenler-see.md"
    shutil.copyfile(dosya, disari)
    print(f"Kural eklendi: {satir}\nBu sohbette hemen geçerli. Kalıcı olması için 'gelistir paketle' ile yeni skill sürümü "
          f"yapılmalı. Ara çözüm: {disari} dosyası bir sonraki sohbete dosyalarla birlikte yüklenirse orada da uygulanır.")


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


def gelistir(a) -> None:
    import subprocess

    gelisim = Path(a.gelisim)
    if a.eylem == "baslat":
        kopya = _gelisim_kopyasi(gelisim)
        print(f"Skill'in düzenlenebilir kopyası: {kopya}\n  araç: {kopya / 'scripts' / 'seerev.py'}\n"
              f"  motor: {kopya / 'scripts' / 'seemotor'}\n  talimatlar: {kopya / 'SKILL.md'}, {kopya / 'references'}\n"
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
        deneme = gelisim / "deneme"
        arac = [sys.executable, str(kopya / "scripts" / "seerev.py")]
        ortam = dict(os.environ, PYTHONIOENCODING="utf-8")
        r = subprocess.run(arac + d["hazirla_argv"] + ["--calisma", str(deneme), "--gelisim", str(gelisim)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=ortam)
        if r.returncode:
            print("YENİ KODLA 'hazirla' BAŞARISIZ:\n" + (r.stdout + r.stderr)[-4000:])
            sys.exit(2)
        plan = Path(a.plan) if a.plan else calisma / "son-plan.json"
        if not plan.exists():
            print("Yeni kodla 'hazirla' çalıştı (uygulanacak plan yok).\n" + r.stdout[-3000:])
            return
        r = subprocess.run(arac + ["uygula", "--plan", str(plan), "--calisma", str(deneme), "--gelisim", str(gelisim),
                            "--see-yok"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=ortam)
        print(("YENİ KODLA 'uygula' BAŞARISIZ:\n" if r.returncode else "Yeni kodla sonuç:\n") + (r.stdout + r.stderr)[-6000:])
        if r.returncode:
            sys.exit(2)
        once, sonra = calisma / "son-cikti.json", deneme / "son-cikti.json"
        if once.exists() and sonra.exists() and not a.plan:
            ea = json.loads(once.read_text(encoding="utf-8"))["adimlar"]
            ya = json.loads(sonra.read_text(encoding="utf-8"))["adimlar"]
            # son iş yerel modda SEE'de uygulandıysa durumlar karşılaştırılamaz ('dene' SEE'yi açmaz): yalnız işlemler
            durum = (lambda x: "") if any(str(x["durum"]).startswith("SEE:") for x in ea) else (lambda x: x["durum"])
            eski = {(x["kimlik"], x["metin"], durum(x)) for x in ea}
            yeni = {(x["kimlik"], x["metin"], durum(x)) for x in ya}
            print(f"\nKARŞILAŞTIRMA (aynı plan, eski kod -> yeni kod): {len(eski - yeni)} adım değişti/gitti, "
                  f"{len(yeni - eski)} adım değişti/geldi.")
            for x in sorted(eski - yeni)[:15]:
                print(f"  - eski {x[0]}: {x[1][:110]} [{x[2]}]")
            for x in sorted(yeni - eski)[:15]:
                print(f"  + yeni {x[0]}: {x[1][:110]} [{x[2]}]")
            print("Fark yalnız amaçladığın değişiklikse geliştirme tamam; değilse kodu düzelt ve yeniden dene. "
                  f"Kontrol görüntüleri: {deneme / 'kontrol'}")
        return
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
    except Exception:  # noqa: BLE001
        no = 2
    bugun = dt.date.today().strftime("%d.%m.%Y")
    surum_dosyasi.write_text(f"{no} ({bugun})\n", encoding="utf-8")
    skill_md = kopya / "SKILL.md"
    md = re.sub(r"^Skill sürümü: \*\*\d+\*\*", f"Skill sürümü: **{no}**", skill_md.read_text(encoding="utf-8"),
                count=1, flags=re.M)
    skill_md.write_text(re.sub(r"\$gerek = \d+", f"$gerek = {no}", md, count=1), encoding="utf-8")
    deg = kopya / "DEGISIKLIKLER.md"
    eski = deg.read_text(encoding="utf-8") if deg.exists() else "# Değişiklikler\n"
    baslik, _, govde = eski.partition("\n")
    deg.write_text(f"{baslik}\n\n## Sürüm {no} — {bugun}\n- {' '.join(a.aciklama.split())}\n{govde}", encoding="utf-8")
    hedef = (Path("/mnt/data") if Path("/mnt/data").is_dir() else gelisim) / f"{SKILL_KOKU.name}-s{no}.zip"
    with zipfile.ZipFile(hedef, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(kopya.rglob("*")):
            if not f.is_file() or "__pycache__" in f.parts or f.suffix == ".pyc":
                continue
            z.write(f, (Path(SKILL_KOKU.name) / f.relative_to(kopya)).as_posix())
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):  # masaüstü (yerel) mod: bu bilgisayardaki kopya da yenilenir
        yerel = Path(os.environ["LOCALAPPDATA"]) / "AktifSkills" / SKILL_KOKU.name
        shutil.rmtree(yerel, ignore_errors=True)
        shutil.copytree(kopya, yerel, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        print(f"Bu bilgisayardaki kopya da yeni sürüme geçti: {yerel}")
    if not (kopya / "scripts" / "tekerlekler").is_dir():
        print("UYARI: bu zip'te bulut (dosya modu) için Python paketleri yok ve diğer bilgisayarlar yeni sürümü GitHub'dan "
              "indiremez. Kullanıcıya söyle: zip'i ChatGPT'ye yüklemeden önce skill yöneticisine iletsin (o paketleyip "
              "yayınlar).")
    print(f"Yeni skill sürümü {no}: {hedef} ({hedef.stat().st_size / 1e6:.1f} MB)\n"
          f"Kullanıcıya ver: ChatGPT çalışma alanının yöneticisi bu zip ile Skills sayfasındaki {SKILL_KOKU.name} skill'ini "
          "güncellediğinde değişiklik herkes için kalıcı olur (o zamana kadar yalnız bu sohbette geçerli).")


# ---- komut satırı -------------------------------------------------------------------------------------------
def _gorunmeyen_masaustunde(a) -> int | None:
    """SEE'yi süren komutlar ayrı, görünmeyen bir Windows masaüstünde yeniden başlatılır: SEE, açılış ve lisans pencereleri
    kullanıcının ekranında hiç görünmez. None: gerekmiyor ya da olmuyor, iş burada yapılır (SEE penceresi gizlenerek).
    Kullanıcının kendi açtığı bir SEE varsa ona bağlanılır; o da kullanıcının masaüstündedir."""
    if sys.platform != "win32":
        return None
    from seeyerel import calistir, masaustu

    if masaustu.gizli_mi():
        return None
    if a.komut == "hazirla":
        see_ile = bool(a.sep) and not (a.listeler and a.pdf)
    elif a.komut == "uygula" and not a.see_yok:
        try:
            see_ile = bool(json.loads((Path(a.calisma) / "durum.json").read_text(encoding="utf-8")).get("sep"))
        except (OSError, ValueError):
            see_ile = False
    else:
        see_ile = False
    if not see_ile or calistir.hazir_mi() or calistir.ortam()["see_acik"]:
        return None
    return masaustu.calistir([sys.executable, "-u", str(Path(__file__).resolve()), *sys.argv[1:]])


def main(argv=None, ayri_masaustu: bool = False) -> None:
    ana = argparse.ArgumentParser(prog="seerev", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    alt = ana.add_subparsers(dest="komut", required=True)

    h = alt.add_parser("hazirla", help="Open Data dışa aktarımını, PDF'i ve notları oku")
    h.add_argument("--sep", help="YEREL MOD: SEE projesi (.sep). SEE gizli açılır, listeler ve PDF kopyasından alınır; "
                                 "'uygula' planı SEE'de uygular")
    h.add_argument("--bastan", action="store_true", help="projenin daha önce hazırlanmış revizyonu olsa da bu dosyadan "
                                                         "baştan yap (kullanıcı onayladıysa)")
    h.add_argument("--listeler", help="SEE Open Data dışa aktarımı (.xls; tüm listeler). --sep verilince gerekmez")
    h.add_argument("--pdf", help="projenin SEE'den basılmış PDF'i (müşterinin notlu PDF'i de olur)")
    h.add_argument("--not", dest="not_", action="append", help="yazılı not (birden çok verilebilir; her satır bir not)")
    h.add_argument("--notlar-dosyasi", help="yazılı notlar dosyası (her satır bir not)")
    h.add_argument("--kutuphane", action="append", help="Autogen makrolarının .ses kütüphanesi (yeni sayfa üretilecekse)")
    h.add_argument("--kod", help="yeni revizyon kodu (varsayılan: antetteki son revizyondan bir sonraki, ör. 1T)")
    h.add_argument("--tarih", help="revizyon tarihi GG.AA.YYYY (varsayılan: bugün)")
    for alan in ("tasarlayan", "cizen", "kontrol", "onaylayan"):
        h.add_argument(f"--{alan}", help="antet imza alanı (varsayılan: son revizyon satırındaki)")

    s = alt.add_parser("sayfa", help="sayfanın mm ızgaralı görüntüsü + yazıları + liste satırları")
    s.add_argument("--sayfa", type=int, required=True, help="PDF sayfa no (= SEE kitap no)")
    s.add_argument("--bolge", help="yakınlaştırma: x0,y0,x1,y1 (SEE mm, orijin sol alt)")
    s.add_argument("--ilgi", help="yazı çoksa bu metni içerenleri öne al")
    s.add_argument("--en-fazla", type=int, default=600, help="listelenecek en fazla yazı")
    s.add_argument("--sonra", action="store_true", help="son 'uygula'nın işaretli PDF'indeki hali")
    s.add_argument("--yeni", action="store_true", help="YEREL MOD: son 'uygula'da SEE'nin bastığı yeni PDF'teki hali")

    li = alt.add_parser("liste", help="proje listelerinde ara")
    li.add_argument("--liste", type=int, help="liste kimliği (4010 bileşen, 4020 klemens, 4030 kablo, 4060 tel ...)")
    li.add_argument("--ara", nargs="+", help="aranacak sözcükler (herhangi biri; büyük/küçük harf önemsiz)")
    li.add_argument("--sayfa", type=int, help="yalnız bu sayfanın satırları")
    li.add_argument("--proje", action="store_true", help="proje bilgisi alanlarını (antet) göster")
    li.add_argument("--en-fazla", type=int, default=200)

    t = alt.add_parser("tarif", help="değiştirilebilen alanlar ve sembol kataloğu")

    u = alt.add_parser("uygula", help="plan.json'dan dosyaları üret")
    u.add_argument("--plan", required=True, help="plan.json (biçim: references/plan-bicimi.md)")
    u.add_argument("--cikti", help="çıktı klasörü (varsayılan: <calisma>/cikti)")
    u.add_argument("--see-yok", action="store_true", help="yerel modda bile SEE'ye dokunma; yalnız dosyaları üret")

    o = alt.add_parser("ogren", help="kalıcı kural ekle (öğrenilenler)")
    o.add_argument("--kural", required=True, help="genel kural: benzer her projede doğru olan, tek cümle")
    o.add_argument("--neden", help="kuralın çıktığı durum (kısa)")

    g = alt.add_parser("gelistir", help="skill'in kendisini geliştir")
    g.add_argument("eylem", choices=["baslat", "dene", "paketle"],
                   help="baslat: düzenlenebilir kopya; dene: son işi yeni kodla koş ve karşılaştır; paketle: yeni sürüm zip'i")
    g.add_argument("--plan", help="dene: son plan yerine bu planı koş (yeni özelliği denemek için)")
    g.add_argument("--aciklama", help="paketle: bu sürümde ne değişti")

    e = alt.add_parser("ortam", help="yerel SEE modu için bilgisayarın durumu")
    e.add_argument("--kur", action="store_true", help="eksik Python paketlerini pip ile kur (internet gerekir)")

    for p in (h, s, li, t, u, o, g, e):
        p.add_argument("--calisma", default=VARSAYILAN_CALISMA, help=f"çalışma klasörü (varsayılan {VARSAYILAN_CALISMA})")
        p.add_argument("--gelisim", default=VARSAYILAN_GELISIM, help=f"skill geliştirme klasörü (varsayılan {VARSAYILAN_GELISIM})")
    a = ana.parse_args(argv)
    _kur(kurulum_komutu=a.komut == "ortam")
    if ayri_masaustu:
        kod = _gorunmeyen_masaustunde(a)
        if kod is not None:
            sys.exit(kod)
    {"ortam": ortam, "hazirla": hazirla, "sayfa": sayfa, "liste": liste, "tarif": tarif, "uygula": uygula, "ogren": ogren,
     "gelistir": gelistir}[a.komut](a)


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    main(ayri_masaustu=True)
