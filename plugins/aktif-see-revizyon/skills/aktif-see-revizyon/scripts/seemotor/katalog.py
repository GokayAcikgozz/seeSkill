"""Yeni sembol eklemede yapay zekâya sunulan SEE kütüphane sembolleri.

SEE V8R4 standart kütüphanesi "Electrical & Automation" (her kurulumda aynı). Uç konumları gizli SEE'de sembol
yerleştirilip sayfa DXF'inden ölçüldü (14 Ara 2026): yerleştirme noktası her zaman ilk ucudur (Connection 00) ve
uçlar ondan (dx, dy) mm uzaklıktadır (sağ ve yukarı artı). Sembol 0° açıyla yerleşir; teller uçlara tam bu
noktalardan bağlanınca SEE bağlantıyı tel listesine yazar (-K1:13 -> -X1:1 gibi).
"""
from __future__ import annotations

KUTUPHANE = "Electrical & Automation"


# kimlik: yapay zekânın kullandığı kısa ad; yol: kütüphane içindeki klasör\sembol; uclar: (dx, dy) mm, bağlantı
# sırasıyla; varsayilan: SEE'nin uçlara verdiği numaralar; kutu: yerleştirme noktasına göre (x0, y0, x1, y1) mm.
SEMBOLLER: list[dict] = [
    {"kimlik": "kontak_na", "yol": r"Relay-contacts, NO\1-pole NO", "ad": "Röle / yardımcı NA kontak",
     "uclar": [(0, 0), (0, -10)], "varsayilan": ["", ""], "kutu": (-13.5, -10, 0, 0)},
    {"kimlik": "kontak_nk", "yol": r"Relay-contacts, NC\1-pole NC", "ad": "Röle / yardımcı NK kontak",
     "uclar": [(0, 0), (0, -10)], "varsayilan": ["", ""], "kutu": (-13.5, -10, 2.5, 0)},
    {"kimlik": "buton_na", "yol": r"Switchgear, one pole\NO push & return", "ad": "NA buton (yay geri dönüşlü)",
     "uclar": [(0, 0), (0, -10)], "varsayilan": ["3", "4"], "kutu": (-19, -10, 0, 0)},
    {"kimlik": "buton_nk", "yol": r"Switchgear, one pole\NC push & return", "ad": "NK buton (yay geri dönüşlü)",
     "uclar": [(0, 0), (0, -10)], "varsayilan": ["1", "2"], "kutu": (-19, -10, 2.5, 0)},
    {"kimlik": "secici_na", "yol": r"Switchgear, one pole\NO turn", "ad": "Döner seçici anahtar NA kontağı",
     "uclar": [(0, 0), (0, -10)], "varsayilan": ["3", "4"], "kutu": (-19, -10, 0, 0)},
    {"kimlik": "mcb_1k", "yol": r"Switchgear, one pole\1-pole magn-therm. CB",
     "ad": "Tek kutuplu otomatik sigorta (MCB, manyetik-termik)",
     "uclar": [(0, 0), (0, -20)], "varsayilan": ["1", "2"], "kutu": (-13.7, -21, 2.5, 1.6)},
    {"kimlik": "mcb_2k_na", "yol": r"Automatic tripping\2-pole trip + NO",
     "ad": "İki kutuplu otomatik sigorta + NA yardımcı kontak (uçlar: 1, 2, 3, 4)",
     "uclar": [(0, 0), (0, -10), (5, 0), (5, -10)], "varsayilan": ["1", "2", "3", "4"], "kutu": (-15.6, -10, 29.3, 6.6)},
    {"kimlik": "klemens_dikey", "yol": r"Terminals\1 terminal 90° vertical", "ad": "Klemens (dikey tel geçer)",
     "uclar": [(0, 0), (0, -5)], "varsayilan": [], "kutu": (-12.4, -5, 0.8, 0)},
    {"kimlik": "klemens_yatay", "yol": r"Terminals\1 terminal 0° horizontal", "ad": "Klemens (yatay tel geçer)",
     "uclar": [(0, 0), (5, 0)], "varsayilan": [], "kutu": (-8.9, -0.8, 5.1, 2.9)},
    {"kimlik": "fis_priz_asagi", "yol": r"Plugs (Components)\Plug and socket down",
     "ad": "Fiş-priz kontağı (test fişi / soket kontağı), aşağı yönlü",
     "uclar": [(0, 0), (0, -20)], "varsayilan": ["", ""], "kutu": (-13.6, -20, 2, 0)},
    {"kimlik": "fis_priz_yukari", "yol": r"Plugs (Components)\Plug and socket up",
     "ad": "Fiş-priz kontağı (test fişi / soket kontağı), yukarı yönlü",
     "uclar": [(0, 0), (0, -20)], "varsayilan": ["", ""], "kutu": (-13.6, -20, 2, 0)},
    {"kimlik": "priz", "yol": r"Plug-in sockets\1P+N+G diff", "ad": "Priz 1P+N+PE (Schuko); uçlar: L, N",
     "uclar": [(0, 0), (10, 0)], "varsayilan": ["1", "2"], "kutu": (-14.9, -36, 12.5, 0.7)},
    {"kimlik": "lamba", "yol": r"Lamps\Signal lamp", "ad": "Sinyal lambası",
     "uclar": [(0, 0), (0, -10)], "varsayilan": ["1", "2"], "kutu": (-14.1, -10, 7.5, 0)},
    {"kimlik": "role_bobini", "yol": r"Relay coils\1-pole", "ad": "Röle bobini (A1 üstte, A2 altta)",
     "uclar": [(0, 0), (0, -10)], "varsayilan": ["A1", "A2"], "kutu": (-16.6, -12, 5, 1.3)},
    {"kimlik": "kopru", "yol": r"Connection, general\Connection LINK", "ad": "Köprü bağlantısı (link)",
     "uclar": [(0, 0), (0, -10)], "varsayilan": ["", ""], "kutu": (-13.4, -10, 1.4, 0)},
]
_KIMLIK = {s["kimlik"]: s for s in SEMBOLLER}


def bul(kimlik: str) -> dict | None:
    return _KIMLIK.get((kimlik or "").strip())


def tam_yol(s: dict) -> str:
    return f"{KUTUPHANE}\\{s['yol']}"


def uc_konumlari(s: dict, x: float, y: float) -> list[tuple[float, float]]:
    return [(x + dx, y + dy) for dx, dy in s["uclar"]]


def katalog_metni() -> str:
    satirlar = []
    for s in SEMBOLLER:
        uc = ", ".join(f"({dx:+g},{dy:+g})" for dx, dy in s["uclar"])
        no = f"; varsayılan uç no: {'/'.join(s['varsayilan'])}" if any(s["varsayilan"]) else ""
        x0, y0, x1, y1 = s["kutu"]
        satirlar.append(f"- {s['kimlik']}: {s['ad']} | uçlar (yerleştirme noktasına göre mm): {uc}{no} | "
                        f"kapladığı alan: x {x0:+g}..{x1:+g}, y {y0:+g}..{y1:+g} (etiket solda)")
    return "\n".join(satirlar)
