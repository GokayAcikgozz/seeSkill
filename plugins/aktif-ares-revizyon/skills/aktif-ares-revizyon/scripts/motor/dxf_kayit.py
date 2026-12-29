"""DXF kaydı: ortalı / sağa yaslı TEXT'lerin başlangıç noktasının (DXF 10 kodu) yazı genişliğinden hesaplanması.

DXF'te sola yaslı olmayan bir TEXT'in yeri hizalama noktasıdır (11 kodu); başlangıç noktasını CAD programının hesaplaması beklenir.
ezdxf ikisini aynı yazar ve ODA dönüştürücüsü DWG'ye öyle taşır. Bazı programlar (ARES) yazıyı başlangıç noktasından çizer:
ortalı yazı yarı genişliği kadar sağa, sağa yaslı yazı da tamamen hizalama noktasının sağına kayar. Önizleme (ezdxf) ise hizalama
noktasını kullanır; DWG ile önizleme bu yüzden farklı görünürdü. Kaydetmeden önce başlangıç noktası yazı tipiyle ölçülerek doğru
yazılır: hizalama noktası ve hizalama bilgisi değişmez (CAD'de yazı düzenlenince yine ortalı kalır), önizleme değişmez.
Yalnız hesaplanmamış yazılara (başlangıç = hizalama noktası: programın eklediği ya da yazısını/boyunu değiştirdiği, bkz.
yazi_degisti) dokunulur; CAD programının hesapladığı başlangıç noktaları (çizimin geri kalanı) olduğu gibi kalır.
"""
from __future__ import annotations

import math
from pathlib import Path

# halign: 0 sol, 1 orta, 2 sağ, 3 hizalı, 4 tam orta, 5 sığdır; valign: 0 taban çizgisi, 1 alt, 2 orta, 3 üst
_YATAY = {0: 0.0, 1: -0.5, 2: -1.0, 4: -0.5}


def _hizali(t) -> bool:
    return t.dxftype() == "TEXT" and bool(t.dxf.get("halign", 0) or t.dxf.get("valign", 0)) and t.dxf.hasattr("align_point")


def yazi_degisti(t) -> None:
    """Yazısı, boyu ya da stili değişen TEXT: hizalıysa başlangıç noktası kaydederken yeniden hesaplansın."""
    if _hizali(t):
        t.dxf.insert = t.dxf.align_point


def yazi_hizalarini_duzelt(doc) -> int:
    """Model alanındaki hesaplanmamış ortalı/sağa yaslı TEXT'lerin başlangıç noktasını hesaplar. Döner: düzeltilen yazı sayısı."""
    from ezdxf.math import Vec3
    from ezdxf.tools.text_size import text_size

    n = 0
    for t in doc.modelspace().query("TEXT"):
        h = t.dxf.get("halign", 0)
        if h in (3, 5) or not _hizali(t) or t.dxf.get("text_generation_flag", 0):
            continue  # iki noktalı hizalar, sola yaslı yazılar ve aynalı yazılar olduğu gibi kalır
        if Vec3(t.dxf.insert).distance(Vec3(t.dxf.align_point)) > 1e-6 * max(1.0, t.dxf.get("height", 1.0)):
            continue  # başlangıç noktası zaten hesaplanmış (CAD programı ya da önceki kayıt)
        v = t.dxf.get("valign", 0)
        try:
            olcu = text_size(t)
        except Exception:  # yazı tipi ölçülemedi: dokunma
            continue
        dx = _YATAY.get(h, 0.0) * olcu.width
        if h == 4:  # "tam orta": yazının ortası
            dy = -olcu.cap_height / 2
        else:
            dy = {0: 0.0, 1: olcu.total_height - olcu.cap_height, 2: -olcu.cap_height / 2, 3: -olcu.cap_height}.get(v, 0.0)
        aci = math.radians(t.dxf.get("rotation", 0.0))
        ox = dx * math.cos(aci) - dy * math.sin(aci)
        oy = dx * math.sin(aci) + dy * math.cos(aci)
        a = Vec3(t.dxf.align_point)
        t.dxf.insert = Vec3(a.x + ox, a.y + oy, a.z)
        n += 1
    return n


def kaydet(doc, yol: Path | str) -> Path:
    """Yazı başlangıç noktalarını düzeltip DXF'i kaydeder."""
    yazi_hizalarini_duzelt(doc)
    doc.saveas(yol)
    return Path(yol)
