"""Projenin yanında duran, daha önce hazırlanmış revizyon dosyaları.

Yapay zekâ bunları bulup "bu revizyon zaten var" diye iş yapmadan sunuyordu (27 Ara 2026). Artık iş başlamadan kullanıcıya
sorulur: asıl projeden baştan mı, var olanın üstüne mi."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

_KOD = re.compile(r"(?<![A-Za-z0-9])(\d{1,2})([A-Z])(?![A-Za-z0-9])")  # 0T, 1L ...


def _ad(yol: Path) -> tuple[str, int]:
    """Dosya adının revizyon kodu ve "(2)" atılmış hâli + revizyon no (kod yoksa -1)."""
    ad = re.sub(r"\s*\(\d+\)$", "", yol.stem)
    kodlar = list(_KOD.finditer(ad))
    if kodlar:
        k = kodlar[-1]
        return re.sub(r"[\W_]+", " ", ad[:k.start()] + " " + ad[k.end():]).strip().casefold(), int(k.group(1))
    return re.sub(r"[\W_]+", " ", ad).strip().casefold(), -1


def _uretilenler(klasor: Path) -> set[str]:
    """Bu aracın `klasor`e yazdığı dosyalar (çalışma klasörlerindeki kayıtlardan)."""
    uretilen: set[str] = set()
    for durum in klasor.glob("*/durum.json"):
        try:
            uretilen |= {str(Path(y)).casefold() for y in json.loads(durum.read_text(encoding="utf-8")).get("uretilen") or []}
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    return uretilen


def onceki_revizyonlar(sep: Path) -> list[Path]:
    """`sep`ten sonra hazırlanmış görünen aynı projenin .sep dosyaları, en yenisi önce."""
    sep = Path(sep).resolve()
    ad, no = _ad(sep)
    uretilen = _uretilenler(sep.parent)
    bulunan = []
    for x in sep.parent.iterdir():
        if x.suffix.lower() != ".sep" or not x.is_file() or x.name.casefold() == sep.name.casefold():
            continue
        x_ad, x_no = _ad(x)
        if x_ad == ad and (x_no > no or (x_no == no and str(x).casefold() in uretilen and str(sep).casefold() not in uretilen)):
            bulunan.append(x)
    return sorted(bulunan, key=lambda x: x.stat().st_mtime, reverse=True)


def asil_proje(adaylar: list[Path]) -> Path | None:
    """Klasördeki .sep'ler tek projenin revizyonlarıysa en eski revizyonu (asıl proje); değilse None."""
    if len({_ad(x)[0] for x in adaylar}) != 1:
        return None
    asil = [x for x in adaylar if len(onceki_revizyonlar(x)) == len(adaylar) - 1]
    return asil[0] if len(asil) == 1 else None


def soru(sep: Path, bulunan: list[Path]) -> str:
    liste = "\n".join(f"- {x.name} ({datetime.fromtimestamp(x.stat().st_mtime):%d.%m.%Y %H:%M})" for x in bulunan[:6])
    return (f"İŞ BAŞLAMADI: ÖNCE KULLANICIYA SOR.\n{sep.name} projesinin yanında daha önce hazırlanmış revizyon var:\n{liste}\n\n"
            "Bu dosyaları istenen işin sonucu diye VERME; istenen değişikliklerin içinde olduğunu varsayma. Kullanıcıya şunu sor "
            "ve cevabını bekle:\n"
            f"“Bu projenin daha önce hazırlanmış revizyonu var: {bulunan[0].name}. Yine de {sep.name} dosyasından baştan "
            "yapayım mı, yoksa var olan revizyonun üstüne mi devam edeyim?”\n"
            "- Baştan: aynı komutu bastan=true (komut satırında --bastan) ile yeniden çalıştır; yeni dosya yazılır, eskisi silinmez.\n"
            f"- Üstüne: proje olarak {bulunan[0]} dosyasını ver.\n"
            "Kullanıcı bu sohbette zaten baştan / yeniden / sıfırdan yapılmasını istediyse sorma, bastan=true ile devam et.")
