"""Değişiklik raporu: her değişen bölgenin önce/sonra görüntüsü ve HTML özet."""
from __future__ import annotations

import html
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from ezdxf import bbox  # noqa: E402
from ezdxf.addons.drawing import Frontend, RenderContext  # noqa: E402
from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration  # noqa: E402
from ezdxf.addons.drawing.matplotlib import MatplotlibBackend  # noqa: E402

from .ares import Degisiklik, Sonuc  # noqa: E402

GORUNTU_GENISLIK_INC = 10
GORUNTU_DPI = 120


def bolgeleri_ciz(doc, bolgeler: list[tuple[float, float, float, float]], klasor: Path, onek: str) -> list[Path]:
    """Sadece bölgeyle kesişen varlıkları çizer; tüm çizimi her seferinde çizmekten çok daha hızlı."""
    klasor.mkdir(parents=True, exist_ok=True)
    msp = doc.modelspace()
    onbellek = bbox.Cache()
    ayar = Configuration(background_policy=BackgroundPolicy.WHITE, color_policy=ColorPolicy.BLACK)
    dosyalar = []
    for i, (x0, y0, x1, y1) in enumerate(bolgeler, start=1):
        def filtre(e, x0=x0, y0=y0, x1=x1, y1=y1):
            b = bbox.extents([e], cache=onbellek)
            return b.has_data and not (b.extmax.x < x0 or b.extmin.x > x1 or b.extmax.y < y0 or b.extmin.y > y1)

        oran = (y1 - y0) / (x1 - x0)
        fig = plt.figure(figsize=(GORUNTU_GENISLIK_INC, max(1.0, GORUNTU_GENISLIK_INC * oran)))
        ax = fig.add_axes([0, 0, 1, 1])
        Frontend(RenderContext(doc), MatplotlibBackend(ax), config=ayar).draw_layout(msp, finalize=True, filter_func=filtre)
        ax.set_aspect("equal", adjustable="box")
        ax.set_xlim(x0, x1)
        ax.set_ylim(y0, y1)
        dosya = klasor / f"{onek}_{i:02d}.png"
        fig.savefig(dosya, dpi=GORUNTU_DPI)
        plt.close(fig)
        dosyalar.append(dosya)
    return dosyalar


def gorsel_secimi(degisiklikler: list[Degisiklik], antet_ornek: int = 2) -> list[Degisiklik]:
    """Antet değişiklikleri her paftada aynıdır; raporda sadece birkaç örneği gösterilir."""
    antet = [d for d in degisiklikler if d.tur == "antet"][:antet_ornek]
    return [d for d in degisiklikler if d.tur != "antet"] + antet


def html_yaz(hedef: Path, baslik: str, ozet: dict, sonuc: Sonuc, gorseller: list[tuple[Degisiklik, Path, Path]]) -> None:
    e = html.escape
    satirlar = "".join(
        f"<tr><td>{e(d.tur)}</td><td>{e(d.pafta)}</td><td>{e(d.aciklama)}</td></tr>" for d in sonuc.degisiklikler)
    uyarilar = "".join(f"<li>{e(u)}</li>" for u in sonuc.uyarilar) or "<li>Yok</li>"
    ozet_html = "".join(f"<tr><th>{e(k)}</th><td>{e(str(v))}</td></tr>" for k, v in ozet.items())
    kartlar = "".join(
        f"""<section class="kart"><h3>{e(d.tur)} — {e(d.pafta)}</h3><p>{e(d.aciklama)}</p>
        <div class="ikili"><figure><figcaption>Önce</figcaption><img src="{e(once.name)}"></figure>
        <figure><figcaption>Sonra</figcaption><img src="{e(sonra.name)}"></figure></div></section>"""
        for d, once, sonra in gorseller)
    hedef.write_text(f"""<!doctype html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{e(baslik)}</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#1b1b1b;background:#fff}}
table{{border-collapse:collapse;margin:8px 0 20px}}td,th{{border:1px solid #ccc;padding:4px 8px;text-align:left;vertical-align:top}}
th{{background:#f1f3f6}}.kart{{border:1px solid #ddd;border-radius:6px;padding:12px;margin:16px 0}}
.ikili{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}figure{{margin:0}}img{{width:100%;border:1px solid #eee}}
figcaption{{font-weight:600;margin-bottom:4px}}li{{margin:2px 0}}
@media (max-width:800px){{.ikili{{grid-template-columns:1fr}}}}
</style></head><body>
<h1>{e(baslik)}</h1>
<table>{ozet_html}</table>
<h2>Yapılan değişiklikler ({len(sonuc.degisiklikler)})</h2>
<table><tr><th>Tür</th><th>Pafta</th><th>Açıklama</th></tr>{satirlar}</table>
<h2>Kontrol edilmesi gerekenler</h2><ul>{uyarilar}</ul>
<h2>Önce / sonra</h2>{kartlar}
</body></html>""", encoding="utf-8")
