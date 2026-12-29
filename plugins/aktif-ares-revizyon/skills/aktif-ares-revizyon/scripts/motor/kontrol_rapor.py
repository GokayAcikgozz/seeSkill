"""Revizyon kontrolünün HTML raporu ve Excel'i."""
from __future__ import annotations

import html
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from .kontrol import DEGISIKLIK_VAR, DEGISIKLIK_YOK, SAYFA_YOK, KontrolSonucu, YorumKontrolu
from .pdf_yorumlar import DURUMLAR, _baslik_bicimi, _resim_ekle

AI_SONUC = {"karsilandi": "Karşılandı", "kismen": "Kısmen", "karsilanmadi": "Karşılanmadı",
            "metin_cevap_gerekir": "Yazılı cevap gerekli"}
DIKKAT_AI = {"kismen", "karsilanmadi", "metin_cevap_gerekir"}

CSS = """
:root{--zemin:#fff;--yazi:#1b1b1b;--ince:#5f6670;--cizgi:#d9dde3;--kart:#f7f8fa;--yesil:#1e7d34;--turuncu:#b45f00;--kirmizi:#b3261e;--mavi:#1f4e9c;--baglanti:#1f4e9c}
@media (prefers-color-scheme: dark){:root{--zemin:#16181b;--yazi:#e8eaed;--ince:#a3a9b2;--cizgi:#343a42;--kart:#1f2226;--baglanti:#8ab4f8}}
a{color:var(--baglanti)}
body{font-family:Segoe UI,Arial,sans-serif;margin:24px auto;max-width:1400px;padding:0 16px;color:var(--yazi);background:var(--zemin);line-height:1.45}
h1{margin-bottom:4px}h2{margin-top:32px;border-bottom:1px solid var(--cizgi);padding-bottom:4px}
table{border-collapse:collapse;margin:8px 0 16px}td,th{border:1px solid var(--cizgi);padding:4px 8px;text-align:left;vertical-align:top}
th{background:var(--kart)}.ince{color:var(--ince)}
.kart{border:1px solid var(--cizgi);border-radius:8px;padding:12px 14px;margin:14px 0;background:var(--kart)}
.kart h3{margin:0 0 6px;font-size:1.05em}.yorum{font-size:1.05em;margin:4px 0 8px}
.uclu{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}figure{margin:0}
figure img{width:100%;border:1px solid var(--cizgi);background:#fff}figcaption{font-weight:600;font-size:.9em;margin-bottom:3px}
.rozet{display:inline-block;border-radius:10px;padding:1px 9px;font-size:.85em;font-weight:600;color:#fff;margin-left:6px}
.var{background:var(--yesil)}.yok{background:var(--turuncu)}.bulunamadi{background:var(--kirmizi)}.ai{background:var(--mavi)}
.ai-kutu{border-left:3px solid var(--mavi);padding:4px 10px;margin:8px 0}
.sayfalar{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:12px}
.sayfalar img{width:100%;border:1px solid var(--cizgi);background:#fff}
@media (max-width:900px){.uclu{grid-template-columns:1fr}}
"""


def _rozet(durum: str) -> str:
    sinif = {DEGISIKLIK_VAR: "var", DEGISIKLIK_YOK: "yok", SAYFA_YOK: "bulunamadi"}[durum]
    return f'<span class="rozet {sinif}">{html.escape(durum)}</span>'


def _goreli(yol: str, kok: Path) -> str:
    return html.escape(Path(yol).relative_to(kok).as_posix()) if yol else ""


def _baglanti(yol: str, kok: Path) -> str:
    return f"<a href='{_goreli(yol, kok)}'>görüntü</a>" if yol else ""


def _dikkat_mi(k: YorumKontrolu) -> bool:
    return k.durum != DEGISIKLIK_VAR or bool(k.ai and k.ai.get("sonuc") in DIKKAT_AI)


def html_yaz(sonuc: KontrolSonucu, hedef: Path, ozet: dict, liste: list[dict] | None) -> None:
    e = html.escape
    kok = hedef.parent
    yeni_eklenen = sonuc.yeni_eklenen
    ozet_html = "".join(f"<tr><th>{e(k)}</th><td>{e(str(v))}</td></tr>" for k, v in ozet.items())

    def kart(k: YorumKontrolu) -> str:
        y = k.yorum
        sayfa = f"sayfa {y.sayfa} → {k.yeni_sayfa}" if k.yeni_sayfa else f"sayfa {y.sayfa}"
        not_ = ""
        if k.durum == DEGISIKLIK_YOK:
            not_ = ("<p class='ince'>Notun çevresinde değişiklik bulunamadı. Not soru ya da doküman talebiyse yazılı "
                    "cevap yeterli olabilir; değilse yorum gözden kaçmış olabilir."
                    + (f" Yeni PDF'e {len(yeni_eklenen)} sayfa eklendi; not yeni çizim istiyorsa onlara bakın."
                       if yeni_eklenen else "") + "</p>")
        elif k.durum == SAYFA_YOK:
            not_ = "<p class='ince'>Bu sayfanın yeni PDF'teki karşılığı bulunamadı (silinmiş ya da tamamen değişmiş).</p>"
        ai = ""
        if k.ai:
            ai = (f"<div class='ai-kutu'><b>AI:</b> <span class='rozet ai'>{e(AI_SONUC.get(k.ai.get('sonuc'), ''))}</span> "
                  f"{e(k.ai.get('aciklama_tr', ''))}<br><b>Cevap taslağı (EN):</b> {e(k.ai.get('cevap_en', ''))}</div>")
        gorseller = ""
        if k.once:
            gorseller = "<div class='uclu'>" + "".join(
                f"<figure><figcaption>{baslik}</figcaption><a href='{_goreli(yol, kok)}'><img src='{_goreli(yol, kok)}' loading='lazy'></a></figure>"
                for baslik, yol in (("Önce", k.once), ("Sonra", k.sonra), ("Fark (kırmızı silinen, yeşil eklenen)", k.fark))
            ) + "</div>"
        return (f"<section class='kart' id='y{y.no}'><h3>#{y.no} · {e(sayfa)} {_rozet(k.durum)}</h3>"
                f"<div class='yorum'>“{e(y.metin)}” <span class='ince'>— {e(y.yazar)}</span></div>{not_}{ai}{gorseller}</section>")

    dikkat = [k for k in sonuc.yorumlar if _dikkat_mi(k)]
    dikkat_html = "".join(
        f"<li><a href='#y{k.yorum.no}'>#{k.yorum.no}</a> (sayfa {k.yorum.sayfa}) {e(k.yorum.metin[:90])} — {e(k.durum)}"
        + (f", AI: {e(AI_SONUC.get(k.ai.get('sonuc'), ''))}" if k.ai else "") + "</li>" for k in dikkat) or "<li>Yok</li>"
    yorumsuz_html = ", ".join(str(s.yeni) for s in sonuc.sayfalar if s.yorumsuz) or "yok"

    sayfa_satir = "".join(
        f"<tr><td>{s.yeni or '—'}</td><td>{s.eski or '—'}</td>"
        f"<td>{'Yeni sayfa' if s.eski is None else ('Bulunamadı' if s.yeni is None else 'Eşlendi')}</td>"
        f"<td>{s.bolge if s.eski and s.yeni else ''}</td><td>{s.yorumsuz if s.eski and s.yeni else ''}</td>"
        f"<td>{', '.join(f'#{n}' for n in s.notlar)}</td>"
        f"<td>{_baglanti(s.gorsel, kok)}</td></tr>"
        for s in sonuc.sayfalar)
    kucuk = "".join(
        f"<figure><figcaption>Yeni sayfa {s.yeni}" + (f" (eski {s.eski})" if s.eski else " — yeni eklendi")
        + f"</figcaption><a href='{_goreli(s.gorsel, kok)}'><img src='{_goreli(s.gorsel, kok)}' loading='lazy'></a></figure>"
        for s in sonuc.sayfalar if s.gorsel and (s.eski is None or s.bolge))
    liste_html = ""
    if liste:
        liste_html = ("<h2>Revizyon listesi taslağı (AI)</h2><p class='ince'>Antetteki revizyon satırı hariç, sayfalardaki "
                      "farklardan çıkarıldı. Kontrol edip revizyon listesine aktarın.</p><table><tr><th>Sayfa</th>"
                      "<th>Açıklama (EN)</th><th>Açıklama (TR)</th></tr>"
                      + "".join(f"<tr><td>{e(str(m['sayfa']))}</td><td>{e(m['en'])}</td><td>{e(m['tr'])}</td></tr>" for m in liste)
                      + "</table>")

    hedef.write_text(f"""<!doctype html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Revizyon kontrolü</title>
<style>{CSS}</style></head><body>
<h1>Revizyon kontrolü</h1>
<p class="ince">Müşteri notlarının yeni revizyonda karşılanıp karşılanmadığını gösterir. Otomatik sonuç sadece notun
çevresinde çizim değişikliği olup olmadığına bakar; kararı görüntülere bakarak siz verin.</p>
<table>{ozet_html}</table>
<h2>Dikkat edilmesi gerekenler</h2>
<p><b>Değişiklik görülmeyen ya da tam karşılanmamış notlar ({len(dikkat)}):</b></p><ul>{dikkat_html}</ul>
<p><b>Müşteri notuyla açıklanmayan değişiklik içeren sayfalar</b> (yeni PDF sayfa no): {e(yorumsuz_html)}.
Bu değişikliklerin revizyon listesinde yer aldığından emin olun (aşağıda sayfa görüntüleri).</p>
{liste_html}
<h2>Notlar ({len(sonuc.yorumlar)})</h2>
{''.join(kart(k) for k in sonuc.yorumlar) or '<p>Eski PDF’te not yok.</p>'}
<h2>Sayfalar</h2>
<table><tr><th>Yeni sayfa</th><th>Eski sayfa</th><th>Durum</th><th>Değişiklik bölgesi</th><th>Notla açıklanmayan</th><th>Notlar</th><th></th></tr>{sayfa_satir}</table>
<p class="ince">Turuncu kutular değişiklik bölgeleri, mavi kutular müşteri notlarıdır.</p>
<div class="sayfalar">{kucuk}</div>
</body></html>""", encoding="utf-8")


def excel_yaz(sonuc: KontrolSonucu, hedef: Path, yorum_satirlari: list[dict] | None,
              liste: list[dict] | None) -> None:
    eski = {str(s.get("No", "")): s for s in (yorum_satirlari or [])}
    wb = Workbook()
    ws = wb.active
    ws.title = "Kontrol"
    sutunlar = [("No", 5), ("Eski sayfa", 7), ("Yeni sayfa", 7), ("Müşteri yorumu", 40), ("Önce", 36), ("Sonra", 36),
                ("Otomatik sonuç", 14), ("AI sonucu", 14), ("AI açıklaması", 40), ("Tür", 16), ("Önerilen işlem", 36),
                ("Cevap (EN)", 45), ("Durum", 13)]
    ws.append([b for b, _ in sutunlar])
    _baslik_bicimi(ws, sutunlar)
    durum_dv = DataValidation(type="list", formula1='"' + ",".join(DURUMLAR) + '"', allow_blank=True)
    ws.add_data_validation(durum_dv)
    renk = {DEGISIKLIK_VAR: "D9EAD3", DEGISIKLIK_YOK: "FCE5CD", SAYFA_YOK: "F4CCCC"}
    cevaplar = []
    for k in sonuc.yorumlar:
        y = k.yorum
        e = eski.get(str(y.no), {})
        ai = k.ai or {}
        cevap = e.get("Cevap (EN)") or ai.get("cevap_en", "")
        cevaplar.append((y.no, k.yeni_sayfa or y.sayfa, y.metin, cevap))
        ws.append([y.no, y.sayfa, k.yeni_sayfa or "", y.metin, "", "", k.durum, AI_SONUC.get(ai.get("sonuc"), ""),
                   ai.get("aciklama_tr", ""), e.get("Tür", ""), e.get("Önerilen işlem", ""), cevap, e.get("Durum") or "Açık"])
        satir = ws.max_row
        for c in ws[satir]:
            c.alignment = Alignment(vertical="top", wrap_text=True)
        ws.cell(satir, 7).fill = PatternFill("solid", fgColor=renk[k.durum])
        durum_dv.add(f"M{satir}")
        if k.once:
            h = _resim_ekle(ws, k.once, f"E{satir}", 250)
            _resim_ekle(ws, k.sonra, f"F{satir}", 250)
            ws.row_dimensions[satir].height = h

    s2 = wb.create_sheet("Sayfalar")
    s2_sutun = [("Yeni sayfa", 10), ("Eski sayfa", 10), ("Durum", 14), ("Değişiklik bölgesi", 12),
                ("Notla açıklanmayan bölge", 14), ("Notlar", 20)]
    s2.append([b for b, _ in s2_sutun])
    _baslik_bicimi(s2, s2_sutun)
    for s in sonuc.sayfalar:
        durum = "Yeni sayfa" if s.eski is None else ("Bulunamadı" if s.yeni is None else "Eşlendi")
        s2.append([s.yeni or "", s.eski or "", durum, s.bolge if s.eski and s.yeni else "",
                   s.yorumsuz if s.eski and s.yeni else "", ", ".join(f"#{n}" for n in s.notlar)])

    s3 = wb.create_sheet("Revizyon listesi taslağı")
    s3_sutun = [("Sayfa", 8), ("Açıklama (EN)", 70), ("Açıklama (TR)", 70)]
    s3.append([b for b, _ in s3_sutun])
    _baslik_bicimi(s3, s3_sutun)
    if liste:
        for m in liste:
            s3.append([m["sayfa"], m["en"], m["tr"]])
    else:
        for s in sonuc.sayfalar:
            if s.eski is None:
                s3.append([s.yeni, "(Yeni sayfa: açıklama yazın)", "(Yeni sayfa: açıklama yazın)"])
            elif s.yeni and s.bolge:
                s3.append([s.yeni, f"({s.bolge} değişiklik bölgesi: açıklama yazın)", ""])

    s4 = wb.create_sheet("Comment response sheet")
    s4_sutun = [("No", 5), ("Sheet", 7), ("Comment", 60), ("Response", 70)]
    s4.append([b for b, _ in s4_sutun])
    _baslik_bicimi(s4, s4_sutun)
    for no, sayfa, metin, cevap in cevaplar:
        s4.append([no, sayfa, metin, cevap])
    for ws_ in (s2, s3, s4):
        for satir in ws_.iter_rows(min_row=2):
            for c in satir:
                c.alignment = Alignment(vertical="top", wrap_text=True)
    wb.save(hedef)
