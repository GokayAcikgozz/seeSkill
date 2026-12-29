"""ARES revizyon talebi: yorum Excel'inden (ya da talep JSON'undan) değişiklik listesi."""
from __future__ import annotations

import json
from pathlib import Path

from .ares import REV_KODU, rev_sirasi
from .pdf_yorumlar import excel_oku

ARES = "ARES değişikliği"
GENEL_ACIKLAMA = ("Drawings have been revised as per customer comments.",
                  "Çizimler müşteri yorumlarına göre revize edildi.")


def excelden_degisiklikler(xlsx: Path) -> tuple[list[dict], list[str]]:
    """Tür'ü 'ARES değişikliği' olan, Bul ve Yeni'si dolu, reddedilmemiş satırlar.

    Döner: (değişiklikler, uyarılar). Bul/Yeni'si boş ARES satırları otomatik
    uygulanamaz; uyarı olarak döner ki personel elle yapsın.
    """
    degisiklikler, uyarilar = [], []
    for s in excel_oku(xlsx):
        if s.get("Tür") != ARES or s.get("Durum") == "Reddedildi":
            continue
        no = s.get("No", "?")
        bul, yeni = s.get("Bul", ""), s.get("Yeni", "")
        if not bul or not yeni:
            uyarilar.append(f"#{no}: ARES değişikliği ama Bul/Yeni boş; otomatik uygulanamaz, elle yapılmalı "
                            f"({s.get('Önerilen işlem') or s.get('Müşteri yorumu', '')}).")
            continue
        degisiklikler.append({
            "tur": "metin_degistir", "bul": bul, "yeni": yeni, "yakin": s.get("Yakın (hücre kodu)") or None,
            "yorum_no": no, "rev_aciklama_en": s.get("Rev. açıklaması (EN)", ""),
            "rev_aciklama_tr": s.get("Rev. açıklaması (TR)", ""),
        })
    return degisiklikler, uyarilar


def tur_ozeti(xlsx: Path) -> dict[str, int]:
    """Excel'deki notların türe göre sayısı; Tür'ü seçilmemişler 'Boş' anahtarında."""
    sayac: dict[str, int] = {}
    for s in excel_oku(xlsx):
        tur = s.get("Tür") or "Boş"
        sayac[tur] = sayac.get(tur, 0) + 1
    return sayac


def talep_oku(yol: Path) -> tuple[dict, list[str]]:
    """Talep JSON'u ({"revizyon": {...}, "degisiklikler": [...]}) ya da yorum Excel'i."""
    if yol.suffix.lower() in (".xlsx", ".xlsm"):
        degisiklikler, uyarilar = excelden_degisiklikler(yol)
        return {"degisiklikler": degisiklikler}, uyarilar
    return json.loads(yol.read_text(encoding="utf-8")), []


def aciklamalari_birlestir(degisiklikler: list[dict]) -> tuple[str, str]:
    """Satırlardaki revizyon açıklamaları tekrarsız birleştirilir; hiç yoksa genel cümle."""
    def birlestir(anahtar):
        gorulen = []
        for d in degisiklikler:
            m = (d.get(anahtar) or "").strip()
            if m and m not in gorulen:
                gorulen.append(m)
        return " ".join(gorulen)
    en, tr = birlestir("rev_aciklama_en"), birlestir("rev_aciklama_tr")
    return en or GENEL_ACIKLAMA[0], tr or GENEL_ACIKLAMA[1]


def sonraki_kod(kodlar: list[str]) -> str:
    """Antetlerdeki en yeni revizyondan bir sonraki: 7L -> 8L, 3T -> 4T."""
    gecerli = [k for k in kodlar if k and REV_KODU.match(k)]
    if not gecerli:
        return ""
    son = max(gecerli, key=rev_sirasi)
    m = REV_KODU.match(son)
    return f"{int(m.group(1)) + 1}{m.group(2)}"
