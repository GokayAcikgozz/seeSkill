"""Arayüzün ve komut satırının ortak kullandığı işlemler.

Her işlem ilerlemeyi log() ile bildirir ve sonuçlarını (çıktı klasörü, rapor yolu, sayılar)
sözlük olarak döndürür. Her çalıştırma yeni bir çıktı klasörüne yazar.
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Callable

import pymupdf

from . import ai as ai_mod
from . import ayarlar, dxf_kayit, oda
from .yollar import bos_klasor, cikti_klasoru, kisa_ad

Log = Callable[[str], None]


def _klasor(cikti: str | Path | None, girdi: Path, ek: str) -> Path:
    if cikti:
        return bos_klasor(cikti)
    return cikti_klasoru(girdi, ek, ayarlar.yukle().get("cikti_koku") or None)


# ---- 1) müşteri yorumları ---------------------------------------------------
def yorumlari_isle(pdf: Path, ai: bool = False, cikti=None, log: Log = print) -> dict:
    from .pdf_yorumlar import excel_yaz, sayfa_gorselleri, yorumlari_cikar

    klasor = _klasor(cikti, pdf, "-yorumlar")
    log(f"Notlar okunuyor: {pdf.name}")
    yorumlar = yorumlari_cikar(pdf, klasor / "kesitler")
    sayfalar = sorted({y.sayfa for y in yorumlar})
    log(f"{len(yorumlar)} not bulundu" + (f", sayfalar: {', '.join(map(str, sayfalar))}." if sayfalar else "."))
    oneriler, ai_durumu = None, "kullanılmadı"
    if ai and yorumlar:
        log("AI önerileri hazırlanıyor (not başına birkaç saniye)...")
        try:
            gorseller = sayfa_gorselleri(pdf, yorumlar)
            oneriler = ai_mod.yorum_onerileri(yorumlar, gorseller, len(pymupdf.open(pdf)), log)
            eksik = sum(1 for o in oneriler if o is None)
            ai_durumu = "tamam" + (f" ({eksik} not için öneri alınamadı)" if eksik else "")
        except ai_mod.AIHatasi as e:
            ai_durumu = f"hata: {e}"
            log(f"AI önerileri alınamadı: {e}. Excel AI olmadan yazılıyor.")
    excel = klasor / "yorumlar.xlsx"
    excel_yaz(yorumlar, excel, pdf.name, oneriler)
    kayit = [dict(asdict(y), ai=(oneriler[i] if oneriler else None)) for i, y in enumerate(yorumlar)]
    (klasor / "yorumlar.json").write_text(json.dumps(kayit, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"Excel: {excel}")
    return {"klasor": klasor, "excel": excel, "rapor": excel, "sayi": len(yorumlar), "ai": ai_durumu}


# ---- 2) ARES revizyonu ------------------------------------------------------
def _dxf_hazirla(dwg: Path, hedef_klasor: Path, hazir_dxf: Path | None, log: Log) -> Path:
    hedef = hedef_klasor / "kaynak.dxf"  # kısa ad: Windows yol sınırı
    hedef_klasor.mkdir(parents=True, exist_ok=True)
    if dwg.suffix.lower() == ".dxf":
        shutil.copyfile(dwg, hedef)
    elif hazir_dxf and Path(hazir_dxf).exists():
        shutil.copyfile(hazir_dxf, hedef)
    else:
        log("DWG, DXF'e çevriliyor (ODA)...")
        oda.dwg_to_dxf(dwg, hedef)
    return hedef


def ares_bilgi(dwg: Path, log: Log = print) -> dict:
    """Paftaları ve antetteki revizyonları okur. Çevrilen DXF geçici klasörde kalır;
    ares_revizyon'a hazir_dxf olarak verilirse tekrar çevrilmez."""
    import ezdxf

    from .ares import REV_KODU, Cizim, rev_sirasi
    from .talep import sonraki_kod

    gecici = Path(tempfile.mkdtemp(prefix="revizyon-"))
    dxf = _dxf_hazirla(dwg, gecici, None, log)
    log("Çizim okunuyor...")
    c = Cizim(ezdxf.readfile(dxf))
    paftalar, kodlar = [], []
    for p in c.paftalar:
        k = [s["kod"] for s in c.rev_satirlari(p) if s["kod"]]
        kodlar += k
        paftalar.append({"ad": p.ad, "olcek": p.olcek, "revler": k})
    onerilen = sonraki_kod(kodlar)
    son = max((k for k in kodlar if REV_KODU.match(k)), key=rev_sirasi, default="")
    log(f"{len(paftalar)} pafta bulundu. Antetteki en yeni revizyon: {son or '-'}; önerilen yeni kod: {onerilen or '-'}.")
    return {"paftalar": paftalar, "son_kod": son, "onerilen_kod": onerilen, "dxf": dxf}


def ares_revizyon(dwg: Path, talep: dict, cikti=None, hazir_dxf: Path | None = None, log: Log = print) -> dict:
    import ezdxf

    from .ares import Cizim, Sonuc
    from .rapor import bolgeleri_ciz, gorsel_secimi, html_yaz

    rev = dict(talep["revizyon"])
    klasor = _klasor(cikti, dwg, f"-{rev['kod']}")
    once_dxf = _dxf_hazirla(dwg, klasor / "_once", hazir_dxf, log)
    log("Çizim okunuyor...")
    once_doc = ezdxf.readfile(once_dxf)
    sonra_doc = ezdxf.readfile(once_dxf)
    c = Cizim(sonra_doc)
    sonuc = Sonuc()
    degisiklikler = talep.get("degisiklikler", [])
    log(f"{len(degisiklikler)} yazı değişikliği uygulanıyor...")
    for d in degisiklikler:
        if d["tur"] == "metin_degistir":
            c.metni_degistir(d["bul"], d["yeni"], rev["kod"], sonuc, yakin=d.get("yakin"))
        else:
            sonuc.uyarilar.append(f"Bilinmeyen değişiklik türü atlandı: {d['tur']}")
    if not str(rev.get("sayfa") or "").strip():
        siralar = sorted({int(m.group(1)) for d in sonuc.degisiklikler if (m := re.match(r"#(\d+)", d.pafta))})
        rev["sayfa"] = ", ".join(map(str, siralar)) or "-"
    log("Antetler ve revizyon listesi güncelleniyor...")
    c.revizyonu_antetlere_yaz(rev, sonuc)
    c.revizyon_listesine_ekle(rev, sonuc)

    yeni_dwg = kisa_ad(klasor, dwg.stem, ".dwg", f" - {rev['kod']}")
    yeni_dxf = yeni_dwg.with_suffix(".dxf")
    dxf_kayit.kaydet(sonra_doc, yeni_dxf)
    log("DWG kaydediliyor (ODA)...")
    yeni_dwg = oda.dxf_to_dwg(yeni_dxf, yeni_dwg)

    log("Önce/sonra görüntüleri çiziliyor...")
    secim = gorsel_secimi(sonuc.degisiklikler)
    bolgeler = [d.bolge for d in secim]
    once = bolgeleri_ciz(once_doc, bolgeler, klasor, "once")
    sonra = bolgeleri_ciz(sonra_doc, bolgeler, klasor, "sonra")
    ozet = {
        "Kaynak çizim": dwg.name,
        "Yeni çizim": yeni_dwg.name,
        "Revizyon": f"{rev['kod']} — {rev['tarih']}",
        "Açıklama (EN)": rev["aciklama_en"],
        "Açıklama (TR)": rev["aciklama_tr"],
        "Revizyon listesindeki sayfa": rev["sayfa"],
        "Pafta sayısı": len(c.paftalar),
    }
    rapor = klasor / "rapor.html"
    html_yaz(rapor, f"Revizyon {rev['kod']} raporu", ozet, sonuc, list(zip(secim, once, sonra)))
    (klasor / "degisiklikler.json").write_text(
        json.dumps({"revizyon": rev, "degisiklikler": [asdict(d) for d in sonuc.degisiklikler],
                    "uyarilar": sonuc.uyarilar}, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"{len(sonuc.degisiklikler)} değişiklik, {len(sonuc.uyarilar)} uyarı.")
    for u in sonuc.uyarilar[:30]:
        log(f"  UYARI: {u}")
    if len(sonuc.uyarilar) > 30:
        log(f"  ... ve {len(sonuc.uyarilar) - 30} uyarı daha (raporda).")
    log(f"Yeni çizim: {yeni_dwg}")
    return {"klasor": klasor, "dwg": yeni_dwg, "rapor": rapor, "degisiklik": len(sonuc.degisiklikler),
            "uyarilar": sonuc.uyarilar}


# ---- 3) revizyon kontrolü ---------------------------------------------------
def revizyon_kontrol(eski_pdf: Path, yeni_pdf: Path, yorum_excel: Path | None = None, ai: bool = False,
                     cikti=None, log: Log = print) -> dict:
    from . import kontrol_rapor
    from .kontrol import DEGISIKLIK_VAR, DEGISIKLIK_YOK, SAYFA_YOK, kontrol_et
    from .pdf_yorumlar import excel_oku

    klasor = _klasor(cikti, yeni_pdf, "-kontrol")
    sonuc = kontrol_et(eski_pdf, yeni_pdf, klasor, ai_gorsel=ai, log=log)
    liste, ai_durumu = None, "kullanılmadı"
    if ai:
        try:
            kayitlar = [k for k in sonuc.yorumlar if k.once]
            if kayitlar:
                log("AI notları değerlendiriyor...")
                degerler = ai_mod.kontrol_degerlendirmeleri(
                    [{"yorum": k.yorum, "otomatik": f"{k.durum} ({k.piksel} değişen piksel)", "once": k.once,
                      "sonra": k.sonra, "fark": k.fark} for k in kayitlar], sonuc.yeni_eklenen, log)
                for k, v in zip(kayitlar, degerler):
                    k.ai = v
            sayfalar = [s for s in sonuc.sayfalar if s.ai_gorsel]
            if sayfalar:
                log("AI revizyon listesi taslağını hazırlıyor...")
                maddeler = ai_mod.revizyon_listesi_taslagi(
                    [{"etiket": f"Yeni PDF sayfa {s.yeni}" + (f" (eski sayfa {s.eski})" if s.eski else ""),
                      "gorsel": s.ai_gorsel, "yeni_sayfa": s.eski is None,
                      "notlar": "; ".join(f"#{k.yorum.no}: {k.yorum.metin}" for k in sonuc.yorumlar
                                          if k.yorum.no in s.notlar)} for s in sayfalar], log)
                liste = []
                for s, m in zip(sayfalar, maddeler):
                    s.maddeler = (m or {}).get("maddeler")
                    for madde in s.maddeler or []:
                        liste.append({"sayfa": s.yeni, "en": madde["en"], "tr": madde["tr"]})
            ai_durumu = "tamam"
        except ai_mod.AIHatasi as e:
            ai_durumu = f"hata: {e}"
            log(f"AI kullanılamadı: {e}. Rapor AI olmadan yazılıyor.")

    sayac = {d: sum(1 for k in sonuc.yorumlar if k.durum == d) for d in (DEGISIKLIK_VAR, DEGISIKLIK_YOK, SAYFA_YOK)}
    yeni = sonuc.yeni_eklenen
    ozet = {
        "Eski PDF (müşteri notlu)": f"{eski_pdf.name} — {sonuc.eski_sayfa} sayfa",
        "Yeni PDF": f"{yeni_pdf.name} — {sonuc.yeni_sayfa} sayfa",
        "Yeni eklenen sayfalar": _araliklar(yeni) or "yok",
        "Notlar": f"{len(sonuc.yorumlar)} not: {sayac[DEGISIKLIK_VAR]} değişiklik var, "
                  f"{sayac[DEGISIKLIK_YOK]} değişiklik yok, {sayac[SAYFA_YOK]} sayfası bulunamadı",
        "Yorum Excel'i": yorum_excel.name if yorum_excel else "verilmedi",
        "AI": ai_durumu,
    }
    excel = klasor / "kontrol.xlsx"
    kontrol_rapor.excel_yaz(sonuc, excel, excel_oku(yorum_excel) if yorum_excel else None, liste)
    rapor = klasor / "kontrol.html"
    kontrol_rapor.html_yaz(sonuc, rapor, ozet, liste)
    for k, v in ozet.items():
        log(f"  {k}: {v}")
    log(f"Rapor: {rapor}")
    return {"klasor": klasor, "rapor": rapor, "excel": excel, "ozet": ozet,
            "dikkat": [k.yorum.no for k in sonuc.yorumlar if k.durum != DEGISIKLIK_VAR]}


def _araliklar(sayilar: list[int]) -> str:
    """[4, 5, 6, 27, 28, 29] -> '4-6, 27-29'"""
    parcalar, i = [], 0
    while i < len(sayilar):
        j = i
        while j + 1 < len(sayilar) and sayilar[j + 1] == sayilar[j] + 1:
            j += 1
        parcalar.append(str(sayilar[i]) if i == j else f"{sayilar[i]}-{sayilar[j]}")
        i = j + 1
    return ", ".join(parcalar)
