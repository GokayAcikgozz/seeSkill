"""Yerel SEE modu: kod kullanıcının Windows bilgisayarında çalışırken (ChatGPT masaüstü uygulaması) skill SEE
Electrical'ı kendisi kullanır.

SEE gizli başlatılır; projenin (.sep) KOPYASI açılır (asıl dosyaya dokunulmaz, parolayı SEE kendisi çözer). Okumada
tüm listeler Open Data ile, tüm sayfalar SEE'nin kendi "Generate PDF" komutuyla dışa aktarılır. Uygulamada plan
işlemleri SEE'nin içinde yapılır (sembol ekle/sil/taşı, tel çiz/sil, yazı, Open Data alanları, proje bilgisi, antet),
proje kaydedilir ve yeni PDF'i basılır. Her işlem sonradan doğrulanır (sayfa DXF'i ya da Open Data tekrar okunur).

Gerekenler: Windows, SEE Electrical (Open Data modülü), Python 3 + numpy, ezdxf, pymupdf, pillow, xlrd, xlwt ve .NET
Framework 4 (Windows'ta hazır; SEE eklentisi ilk çalıştırmada derlenip yalnız bu kullanıcıya kaydedilir).
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Callable

Log = Callable[[str], None]

# Okumada dışa aktarılan listeler (skill'in tanıdığı tümü)
LISTELER = [4001, 4010, 4020, 4030, 4031, 4050, 4052, 4060, 4070]
GEREKLI_PAKETLER = {"numpy": "numpy", "ezdxf": "ezdxf", "pymupdf": "pymupdf", "PIL": "pillow", "xlrd": "xlrd",
                    "xlwt": "xlwt"}
KONUMLU = ("yazi_degistir", "sembol_sil", "sembol_ekle", "tel_ciz", "tel_sil", "sembol_tasi")
CIZIM = ("sembol_ekle", "tel_ciz", "tel_sil", "sembol_sil", "sembol_tasi")


class YerelHata(RuntimeError):
    pass


def windows_mu() -> bool:
    return sys.platform == "win32"


def eksik_paketler() -> list[str]:
    eksik = []
    for modul, paket in GEREKLI_PAKETLER.items():
        try:
            __import__(modul)
        except Exception:  # noqa: BLE001
            eksik.append(paket)
    return eksik


def _see_exe() -> Path | None:
    ortam_ = os.environ.get("AKTIF_SEE_EXE")
    if ortam_ and Path(ortam_).is_file():
        return Path(ortam_)
    adaylar: list[Path] = []
    for kok in {os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), r"C:\Program Files (x86)"}:
        if kok and (Path(kok) / "IGE+XAO").is_dir():
            adaylar += sorted((Path(kok) / "IGE+XAO").glob("SEE Electrical*/SEE.exe"))
    return adaylar[-1] if adaylar else None


def ortam() -> dict:
    """Yerel mod için bilgisayarın durumu (komut: seerev.py ortam)."""
    r: dict = {"windows": windows_mu(), "python": sys.version.split()[0], "python_yolu": sys.executable,
               "bit": 64 if sys.maxsize > 2 ** 32 else 32, "eksik_paketler": eksik_paketler()}
    if not windows_mu():
        return r
    try:
        from . import motor
    except ImportError:  # paketler eksik (numpy ...): SEE'yi yine de bul
        motor = None
    exe = motor.see_exe() if motor else _see_exe()
    r["see"] = str(exe or "")
    r["see_api"] = bool(exe and (exe.parent / "See.API.Manager.dll").is_file())
    r["see_acik"] = bool(motor.see_surecleri()) if motor else None
    r["eklenti"] = motor.eklenti_kurulu() if motor else None
    r["eklenti_guncel"] = bool(r["eklenti"] and motor.eklenti_guncel()) if motor else None
    r["csc"] = (Path(os.environ.get("WINDIR", r"C:\Windows")) / r"Microsoft.NET\Framework\v4.0.30319\csc.exe").is_file()
    return r


def hazir_mi() -> str:
    """Yerel mod çalışabilir mi; çalışamıyorsa nedeni (boş = hazır)."""
    if not windows_mu():
        return ("Bu ortam Windows değil (ChatGPT'nin bulut ortamı): SEE burada çalıştırılamaz. Yerel SEE modu için "
                "ChatGPT masaüstü uygulamasını SEE'nin kurulu olduğu Windows bilgisayarda kullanın.")
    o = ortam()
    if o["eksik_paketler"]:
        return ("Python paketleri eksik: " + ", ".join(o["eksik_paketler"]) + ". Kurmak için: "
                f"\"{sys.executable}\" -m pip install --user " + " ".join(o["eksik_paketler"]))
    if not o["see"]:
        return "SEE Electrical bulunamadı (Program Files\\IGE+XAO\\SEE Electrical*\\SEE.exe). Yolu AKTIF_SEE_EXE ile verin."
    if not o["see_api"]:
        return f"SEE API'si (See.API.Manager.dll) {Path(o['see']).parent} içinde yok: SEE V8R4 ya da yenisi gerekir."
    if not o["csc"] and not o["eklenti"]:
        return ".NET Framework 4 derleyicisi (csc.exe) yok: SEE eklentisi derlenemez."
    return ""


def _motor(calisma: Path, log: Log):
    from .motor import SeeMotoru

    sorun = hazir_mi()
    if sorun:
        raise YerelHata(sorun)
    return SeeMotoru(calisma, log)


def proje_oku(sep: Path, klasor: Path, log: Log = print) -> dict:
    """Asıl projeye dokunmadan kopyasını açar; tüm listeleri Open Data ile (.xls) ve tüm sayfaları PDF'e aktarır.
    Döner: {listeler, pdf, sayfa}."""
    from . import opendata

    sep = Path(sep).resolve()
    if not sep.is_file():
        raise YerelHata(f"{sep} yok.")
    klasor = Path(klasor).resolve()
    calisma = klasor / "see-okuma"
    calisma.mkdir(parents=True, exist_ok=True)
    m = _motor(calisma, log)
    try:
        m.baglan()
        kopya = calisma / sep.name
        shutil.copy2(sep, kopya)
        m.proje_ac(kopya)
        sayfalar = m.sayfalari_oku()
        log(f"{len(sayfalar)} sayfa. Listeler Open Data ile dışa aktarılıyor...")
        listeler = klasor / f"{sep.stem} - listeler.xls"
        opendata.disa_aktar(listeler, LISTELER, log)
        log("Sayfalar PDF'e basılıyor (SEE Generate PDF)...")
        pdf = m.pdf_aktar(klasor / f"{sep.stem}.pdf")
        m.proje_kapat()
    finally:
        m.kapat()
    return {"listeler": str(listeler), "pdf": str(pdf), "sayfa": len(sayfalar)}


def plani_uygula(sep: Path, hedef_sep: Path, hedef_pdf: Path, adimlar: list[dict], rev: dict | None,
                 calisma: Path, log: Log = print) -> dict:
    """Plan adımlarını asıl projenin YENİ kopyasında (hedef_sep) SEE'nin içinde uygular, kaydeder ve PDF basar.

    adimlar: [{"kimlik": "1.2", "islem": {...plan işlemi...}}, ...] (plan sırasıyla). rev: antete yazılacak revizyon
    ({kod, tarih, tasarlayan, cizen, kontrol, onaylayan}) ya da None. Döner: {"sonuclar": {kimlik: [durum, açıklama]},
    "genel": [[durum, açıklama]], "sep", "pdf"}. Durumlar: motor.UYGULANDI / UYARI / ELLE / HATA."""
    from seemotor import katalog

    from . import motor as mt
    from . import listeler, opendata

    sep, hedef_sep, hedef_pdf = Path(sep).resolve(), Path(hedef_sep).resolve(), Path(hedef_pdf).resolve()
    calisma = Path(calisma).resolve()
    calisma.mkdir(parents=True, exist_ok=True)
    hedef_sep.parent.mkdir(parents=True, exist_ok=True)
    sonuclar: dict[str, list[str]] = {}
    genel: list[list[str]] = []
    degisen: list[tuple[str, str]] = []  # Open Data'da değişen (eski, yeni) açıklamalar
    m = _motor(calisma, log)

    def yaz(kimlik: str, r) -> None:
        sonuclar[kimlik] = [r.durum, r.aciklama]
        log(f"  {kimlik} [{r.durum}] {r.aciklama}")

    try:
        m.baglan()
        log(f"Proje kopyalanıyor (asıl projeye dokunulmaz): {hedef_sep.name}")
        shutil.copy2(sep, hedef_sep)
        m.proje_ac(hedef_sep)
        m.sayfalari_oku()
        sira = {}
        for s in m.sayfalar:
            if str(s.kitap).strip().isdigit():
                sira.setdefault(int(str(s.kitap).strip()), s.sira)

        def sayfa_sirasi(i: dict) -> int:
            k = int(i.get("sayfa") or 0)
            return sira.get(k, k)

        # 0) çizim yapılacak sayfalar düzenlenebilir mi (kilitli sayfaya yarım iş bırakılmaz)
        kilitli: set[int] = set()
        for s in sorted({sayfa_sirasi(a["islem"]) for a in adimlar if a["islem"].get("islem") in CIZIM}):
            try:
                acik, uyari = m.duzenlenebilir_mi(s)
            except Exception as e:  # noqa: BLE001 — sınama yapılamadı; işlemler kendi doğrulamalarıyla denenir
                acik, uyari = True, ""
                log(f"Sayfa {s} düzenlenebilirliği sınanamadı: {e}")
                m.gizle()
            if uyari:
                genel.append([mt.UYARI, uyari])
            if not acik:
                kilitli.add(s)
                genel.append([mt.HATA, f"PDF sayfa {s} SEE'de salt okunur açılıyor (kilitli sayfa ya da lisans): "
                                       "bu sayfadaki çizim işlemleri uygulanmadı."])
        # 1) konumlu işlemler (plan sırasıyla; sembol adları Open Data'dan önce)
        for a in adimlar:
            i, kimlik = a["islem"], a["kimlik"]
            t = i.get("islem")
            if t not in KONUMLU:
                continue
            s = sayfa_sirasi(i)
            if t in CIZIM and s in kilitli:
                sonuclar[kimlik] = [mt.HATA, f"sayfa {i.get('sayfa')} salt okunur (kilitli): uygulanmadı"]
                continue
            log(f"{kimlik}: {t} (sayfa {i.get('sayfa')})")
            try:
                if t == "yazi_degistir":
                    r = m.metin_degistir(s, str(i.get("eski") or ""), str(i.get("yeni") or ""))
                elif t == "sembol_sil":
                    r = m.sembol_sil(s, str(i["urun"]).strip())
                elif t == "sembol_ekle":
                    x, y = float(i["x"]), float(i["y"])
                    sb = katalog.bul(i.get("sembol", ""))
                    if sb:
                        yol, beklenen = katalog.tam_yol(sb), katalog.uc_konumlari(sb, x, y)
                    else:
                        yol, beklenen = str(i.get("kutuphane_yolu") or ""), None
                    for deneme in range(2):
                        r = m.sembol_ekle(s, yol, x, y, str(i.get("urun") or "").strip(), list(i.get("uclar") or []),
                                          str(i.get("yeni") or ""), beklenen, i.get("ozellikler") or None)
                        # SEE imleçteki sembolü bazen yerleştirmiyor (21 Ara 2026: aynı plan bir kez tutmadı). Sembol
                        # sayfa çiziminde yoksa hiçbir şey eklenmemiştir: bir kez daha denenir (çift oluşmaz).
                        if not (r.durum == mt.HATA and "eklenemedi (" in r.aciklama) or deneme:
                            break
                        log("  sembol yerleşmedi, bir kez daha deneniyor...")
                elif t == "tel_ciz":
                    r = m.tel_ciz(s, [tuple(q[:2]) for q in i["noktalar"]], str(i.get("numara") or ""))
                elif t == "tel_sil":
                    p0, p1 = i["noktalar"][:2]
                    r = m.tel_sil(s, tuple(p0[:2]), tuple(p1[:2]))
                else:
                    r = m.sembol_tasi(s, str(i["urun"]).strip(), float(i.get("dx_mm") or 0), float(i.get("dy_mm") or 0))
            except Exception as e:  # noqa: BLE001 — tek işlemin hatası diğerlerini durdurmaz
                r = mt.Sonuc(mt.HATA, f"{type(e).__name__}: {e}")
                m.gizle()
            yaz(kimlik, r)
        # 2) alan değişiklikleri: tek Open Data gidiş-dönüşü (dışa aktar -> değiştir -> içe aktar -> doğrula)
        alanlar = [a for a in adimlar if a["islem"].get("islem") == "alan_degistir"]
        if alanlar:
            dl = [opendata.Degisiklik(int(a["islem"]["liste"]),
                                      {str(x): str(y) for x, y in (a["islem"].get("eslesme") or {}).items()},
                                      str(a["islem"]["alan"]), str(a["islem"].get("yeni") or ""),
                                      str(a["islem"].get("aciklama_tr") or "")) for a in alanlar]
            log(f"{len(dl)} alan değişikliği Open Data ile uygulanıyor...")
            try:
                rs = m.alanlari_degistir(dl)
            except (opendata.OpenDataHatasi, mt.SeeHatasi, RuntimeError) as e:
                rs = [opendata.DegisiklikSonucu(d, hata=str(e)) for d in dl]
            for a, r in zip(alanlar, rs):
                if r.hata:
                    yaz(a["kimlik"], mt.Sonuc(mt.HATA, r.hata))
                else:
                    degisen += [(e, r.d.yeni) for e in r.eskiler]
                    eski = ", ".join(sorted({" ".join(e.split()) for e in r.eskiler})) or "boş"
                    yaz(a["kimlik"], mt.Sonuc(mt.UYGULANDI, f"{r.satir_sayisi} satır; eski: {eski}"))
        # 3) proje bilgisi (antet alanları)
        for a in adimlar:
            i = a["islem"]
            if i.get("islem") != "proje_degistir":
                continue
            try:
                ok = m.proje_ozelligi_yaz(int(i["alan"]), str(i.get("yeni") or ""))
                yaz(a["kimlik"], mt.Sonuc(mt.UYGULANDI, "proje bilgisi yazıldı") if ok
                    else mt.Sonuc(mt.HATA, "SEE değeri kabul etmedi (okunan farklı)"))
            except (mt.SeeHatasi, RuntimeError, ValueError) as e:
                yaz(a["kimlik"], mt.Sonuc(mt.HATA, str(e)))
        for a in adimlar:
            if a["islem"].get("islem") == "elle":
                sonuclar[a["kimlik"]] = [mt.ELLE, str(a["islem"].get("aciklama_tr") or "elle yapılacak")]
        # 4) antet revizyon satırı: projede gerçek bir değişiklik olduysa
        degisti = any(d in (mt.UYGULANDI, mt.UYARI) for d, _ in sonuclar.values())
        if rev and degisti:
            log(f"Antete {rev.get('kod')} revizyonu yazılıyor...")
            r = m.revizyon_yaz({k: str(v) for k, v in rev.items() if k in mt.REV_ALANLARI})
            genel.append([r.durum, r.aciklama])
            log(f"  [{r.durum}] {r.aciklama}")
        elif rev:
            genel.append([mt.ELLE, "Projede hiçbir değişiklik uygulanamadı: antete revizyon satırı yazılmadı."])
        log("Proje kaydediliyor...")
        m.kaydet()
        log("Yeni PDF basılıyor...")
        try:
            pdf = str(m.pdf_aktar(hedef_pdf))
        except (mt.SeeHatasi, RuntimeError) as e:
            pdf = ""
            genel.append([mt.HATA, f"PDF basılamadı: {e}. Projeyi SEE'de açıp elle basın."])
        if pdf:
            try:
                for tamam, aciklama in listeler.yenile(m, hedef_sep, Path(pdf), degisen, calisma, log):
                    genel.append([mt.UYGULANDI if tamam else mt.UYARI, aciklama])
                    log(f"  [{genel[-1][0]}] {aciklama}")
                bildirilen = " ".join(x[1] for x in genel)
                kalan = listeler.eski_sayfalar(Path(pdf), degisen, [s.tur for s in m.sayfalar])
                kalan = {n: tur for n, tur in kalan.items() if f"“{tur}”" not in bildirilen}
                if kalan:
                    genel.append([mt.UYARI, listeler.eski_yazi_uyarisi(kalan)])
                    log(f"  [{mt.UYARI}] {genel[-1][1]}")
            except Exception as e:  # noqa: BLE001 — revizyon kaydedildi ve PDF basıldı; yalnız liste yenileme eksik kalır
                genel.append([mt.UYARI, f"Liste sayfaları denetlenemedi ({e}). Malzeme Listesi eski açıklamaları gösteriyor "
                                        f"olabilir: {listeler.ELLE}."])
                log(f"  [{mt.UYARI}] {genel[-1][1]}")
        m.proje_kapat()
    finally:
        try:
            m.kapat()
        except Exception as e:  # noqa: BLE001 — iş bitti; kapatma hatası sonucu bozmaz
            log(f"  SEE kapatılamadı: {e}")
    return {"sonuclar": sonuclar, "genel": genel, "sep": str(hedef_sep), "pdf": pdf}
