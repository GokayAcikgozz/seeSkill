"""SEE Autogen (Automatic Diagram Generation) dosyaları: makro kütüphanesini okuma, yeni sayfalar için Excel + .AutoGen.

Autogen, Excel'deki her satır için kütüphanedeki bir MAKROYU (hazır devre modülü: sembolleri, telleri, takma ad
işaretleriyle) sayfaya yerleştirir; satırdaki değerler makronun takma ad işaretlerine (V0 = bileşen adı, A1 = uç yazısı
1 ...) yazılır. Modüller StartX/StartY'den başlayıp sağa doğru, MaxX'e gelince alta dizilir; sayfa dolunca yeni sayfa açılır.

Dosya düzeni SEE V8R4'ün kendi örneğiyle aynıdır (Templates\\Auto Generation - demo.xls / .AutoGen): sayfalar Project,
Page, Symbols, Alias. Bu modülün ürettiği dosyalar SEE'de henüz denenmedi; ilk kullanımda projenin bir KOPYASINDA
denenmeli.
"""
from __future__ import annotations

import re
from pathlib import Path

# Symbols sayfasının sütun başlıkları (A..HA, 209 sütun), SEE örneğindeki sırayla. Boş başlıklı sütunlar boş kalır.
_B = ["Symbol", "Code", "Templates", "", "Component name", "Function(=)", "Location(+)"]
_B += [f"Connection text {i}" for i in range(26)]
_B += ["Function 1", "Function 2", "Function 3", "Type1", "Type2", "Type3", "X-coordinate", "Y-coordinate"]
_B += [f"Extra {i:02d}" for i in range(1, 11)]
_B += ["", "PLC Operand", "PLC symbolic adress", "PLC Description"] + [f"PLC operand {i:02d}" for i in range(33)]
_B += [""] * 16 + [f"Page {i}" for i in range(1, 11)] + [""] * 3 + ["Page function(=)", "Page location(+)"] + [""] * 11
for _i in range(1, 11):
    _B += [f"Terminal name {_i}", f"Terminal number {_i}", f"Terminal sorting {_i}"]
_B += [""] * 22
for _i in range(2, 11):
    _B += [f"Component name {_i}", f"Component Function(=) {_i}", f"Component Location(+) {_i}"]
SUTUNLAR: list[str] = _B
assert len(SUTUNLAR) == 209, len(SUTUNLAR)


def harf(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


# Takma ad kodu -> sütun başlığı (SEE örneğindeki Alias tablosu)
TAKMA_ADLAR: dict[str, str] = {"V0": "Component name", "V1": "Function(=)", "V2": "Location(+)", "V3": "Connection text 0"}
TAKMA_ADLAR.update({f"A{i}" if i < 9 or i > 9 else "A09": f"Connection text {i}" for i in range(1, 26)})
TAKMA_ADLAR.update({f"F{i}": f"Function {i}" for i in (1, 2, 3)})
TAKMA_ADLAR.update({f"T{i}": f"Type{i}" for i in (1, 2, 3)})
TAKMA_ADLAR.update({"CX": "X-coordinate", "CY": "Y-coordinate"})
TAKMA_ADLAR.update({f"extra{i}": f"Extra {i:02d}" for i in range(1, 11)})
TAKMA_ADLAR.update({f"POP{i:02d}": f"PLC operand {i:02d}" for i in range(33)})
for _i in range(1, 10):
    TAKMA_ADLAR.update({f"TN{_i}": f"Terminal name {_i}", f"TNR{_i}": f"Terminal number {_i}", f"TS{_i}": f"Terminal sorting {_i}"})
TAKMA_ADLAR.update({"TN10": "Terminal name 10", "TNR29": "Terminal number 10", "TS30": "Terminal sorting 10"})  # SEE örneğindeki yazımla
for _i in range(2, 11):
    TAKMA_ADLAR.update({f"CN{_i}" if _i < 10 else "N10": f"Component name {_i}", f"CF{_i}": f"Component Function(=) {_i}",
                        f"CL{_i}": f"Component Location(+) {_i}"})


def sutun_bul(anahtar: str) -> int | None:
    """Başlık adı, takma ad kodu (V0, A1, F1...) ya da sütun harfi (E, AH) -> sütun sırası."""
    a = str(anahtar).strip()
    if a in TAKMA_ADLAR:
        a = TAKMA_ADLAR[a]
    for i, b in enumerate(SUTUNLAR):
        if b and b.casefold() == a.casefold():
            return i
    if re.fullmatch(r"[A-Z]{1,2}", a):
        n = 0
        for ch in a:
            n = n * 26 + ord(ch) - 64
        return n - 1 if n - 1 < len(SUTUNLAR) else None
    return None


def kutuphane_oku(ses: Path) -> list[dict]:
    """.ses sembol kütüphanesindeki klasörler ve makrolar/semboller (parolasız Access veritabanı)."""
    from access_parser import AccessParser

    db = AccessParser(str(ses))
    klasorler = {}
    try:
        f = db.parse_table("Folder")
        for sayac, ad in zip(f.get("Counter", []), f.get("Folder", [])):
            klasorler[str(sayac)] = str(ad)
    except Exception:  # noqa: BLE001
        pass
    g = db.parse_table("Group")
    sonuc = []
    for sayac, ad, aciklama in zip(g.get("FolderCounter", []), g.get("GroupName", []), g.get("GroupDescription", [])):
        sonuc.append({"klasor": klasorler.get(str(sayac), str(sayac)), "ad": str(ad or ""),
                      "aciklama": "" if aciklama in (None, "None") else str(aciklama)})
    return sonuc


def _xml(deger: str) -> str:
    return str(deger).replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")


def yaz(tanim: dict, klasor: Path, ad: str = "autogen") -> tuple[Path, Path, list[str]]:
    """tanim (plan.json'daki "autogen"):
      kutuphane: makroların .ses dosyasının adı (SEE'nin Symbols klasöründe), klasor: kütüphanedeki klasör,
      sablon: varsayılan sayfa şablonu, baslangic: {x, y, max_x, min_y} mm, cizim_turu: SEE çizim türü (1000 = devre şeması),
      sayfa: {alan_kimliği: değer} (yeni sayfalara yazılır, ör. 120100 başlık), proje: {alan: değer} (boş bırak: mevcut
      projenin bilgisini ezmesin), moduller: [{makro, kod, sablon, degerler: {başlık | takma ad | sütun harfi: değer}}].
    Döner: (xls, .AutoGen, uyarılar)."""
    import xlwt

    uyarilar: list[str] = []
    moduller = tanim.get("moduller") or []
    if not moduller:
        raise ValueError("autogen.moduller boş")
    kitap = xlwt.Workbook(encoding="utf-8")
    metin = xlwt.easyxf(num_format_str="@")

    def sayfa_yaz(sh, satirlar):
        for r, satir in enumerate(satirlar):
            for c, v in enumerate(satir):
                if v not in (None, ""):
                    sh.write(r, c, v, metin)

    proje = [["TEXTID", "Workspace Description (info only)", "Project information, written to the generated project"]]
    for alan, v in (tanim.get("proje") or {}).items():
        proje.append([str(alan), "", str(v)])
    sayfa_yaz(kitap.add_sheet("Project"), proje)
    sayfa = [["TEXTID", "Description (Info only )", "Description to use on page "]]
    for alan, v in (tanim.get("sayfa") or {}).items():
        sayfa.append([str(alan), "", str(v)])
    sayfa_yaz(kitap.add_sheet("Page"), sayfa)
    semboller = [list(SUTUNLAR)]
    for n, m in enumerate(moduller, 1):
        satir = [""] * len(SUTUNLAR)
        if not m.get("makro"):
            uyarilar.append(f"modül {n}: makro adı yok")
            continue
        satir[0] = str(m["makro"])
        satir[1] = str(m.get("kod") or "")
        satir[2] = str(m.get("sablon") or tanim.get("sablon") or "")
        for anahtar, v in (m.get("degerler") or {}).items():
            i = sutun_bul(anahtar)
            if i is None or i < 3:
                uyarilar.append(f"modül {n} ({m['makro']}): '{anahtar}' sütunu tanınmadı")
                continue
            satir[i] = str(v)
        semboller.append(satir)
    sayfa_yaz(kitap.add_sheet("Symbols"), semboller)
    alias = [["ALIAS code component", 'Look up in table "symbols" in column :', 'Description column in "Symbols" ']]
    for kod, baslik in TAKMA_ADLAR.items():
        alias.append([kod, harf(SUTUNLAR.index(baslik)), baslik])
    sayfa_yaz(kitap.add_sheet("Alias"), alias)
    klasor.mkdir(parents=True, exist_ok=True)
    xls = klasor / f"{ad}.xls"
    kitap.save(str(xls))

    b = tanim.get("baslangic") or {}
    ayar = {
        "ProjectRangeFrom": "A2", "ProjectRangeTo": "C40", "PageRangeFrom": "A2", "PageRangeTo": "C20",
        "ModuleRangeFrom": "A2", "ModuleRangeTo": f"HA{len(semboller) + 1}", "CodeCol": "B", "NormsheetCol": "C",
        "SymbolCol": "A", "SymbolDb": tanim.get("kutuphane") or "", "SymbolFolder": tanim.get("klasor") or "",
        "ExcelFileName": xls.name, "StartX": f"{float(b.get('x', 50)):.2f}", "StartY": f"{float(b.get('y', 250)):.2f}",
        "MaxX": f"{float(b.get('max_x', 405)):.2f}", "MinY": f"{float(b.get('min_y', 30)):.2f}", "StartPage": "1",
        "SheetNameAlias": "Alias", "SheetNameProject": "Project", "SheetNamePage": "Page", "SheetNameData": "Symbols",
        "AliasCol": "A", "AliasDataCol": "B", "ProjectTextIdCol": "A", "ProjectTextCol": "C", "PageTextIdCol": "A",
        "PageTextCol": "C", "AliasRangeFrom": "A2", "AliasRangeTo": f"C{len(alias) + 1}", "USEMARKERS": "On",
        "USESYMBOLGROUP": "Off", "UseFunctionAsFolder": "On", "UnlockComponentNames": "On", "StartXPOS": "",
        "StartYPOS": "", "RefreshData": "Off", "SymbolIDCol": "", "PageCounterCol": "", "PageCol": "",
        "PageIndexCol": "", "DrawingType": str(tanim.get("cizim_turu") or 1000),
    }
    if not ayar["SymbolDb"]:
        uyarilar.append("autogen.kutuphane (makroların .ses dosyası) verilmedi: SEE'de Autogen penceresinde seçilmeli")
    xml = "<Attributes>\n" + "".join(f'\t<Attribute name="ExcelAutogen\\{k}" value="{_xml(v)}"/>\n'
                                     for k, v in ayar.items()) + "</Attributes>\n"
    cfg = klasor / f"{ad}.AutoGen"
    cfg.write_text(xml, encoding="utf-8")
    return xls, cfg, uyarilar
