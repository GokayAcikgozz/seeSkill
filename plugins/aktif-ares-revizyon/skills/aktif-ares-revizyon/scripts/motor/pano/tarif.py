"""Çizim tarifi: motorun çizerken uyguladığı kurallar (alan adı -> değer).

Personelin yazdığı yönlendirme (prompt) yapay zekâ tarafından bu alanlara çevrilir; motor (ciz.py) yalnızca tarifi uygular.
Bu yüzden onaylanan bir tarif aynı sonucu her seferinde üretir ve "öğrenilen" bir şey, tarifin bir alanıdır: listelenebilir,
açılıp kapatılabilir, sonraki katlara otomatik uygulanır.

Alanlar string olarak saklanır ve okunurken tipine çevrilir (AI ve öğrenilenler listesi için tek biçim).
"""
from __future__ import annotations

import re

# alan: (varsayılan, tür, kısa ad, açıklama). tür: metin | secenek:<a|b|...> | evet_hayir | sayi
ALANLAR: dict[str, tuple[str, str, str, str]] = {
    "kablo_it_arasi": ("4x1 mm2 LIHCH", "metin", "IT panoları arası kablo",
                       "Zincirde komşu IT (IPS) panoları arasındaki kablo. Çizimde kısa biçimi (ör. 2x1,5 mm2 LIHCH) "
                       "yazılır, uzun açıklaması (blendajlı, Modbus...) kablo açıklamaları notunda."),
    "kablo_rai": ("4x1 mm2 LIHCH", "metin", "RAI/LAP – IT panosu kablosu",
                  "RAI (LAP) ile ona bağlanan IT panosu arasındaki kablo."),
    "kablo_rai_rai": ("", "metin", "RAI/LAP'lar arası kablo",
                      "RAI/LAP'lar arasındaki omurga kablosu. Boşsa IT panoları arası kabloyla aynıdır."),
    "kablo_mk": ("CAT-6A S/FTP", "metin", "MK – veri kabini kablosu", "Merkezi kontrol ünitesinden veri kabinine giden kablo."),
    "kablo_akp": ("2x0,75 mm2 LIHCH", "metin", "AKP – medikal gaz panosu kablosu", "Ameliyathane kontrol paneli kablosu."),
    "rai_baglanti": ("en_yakin_it", "secenek:en_yakin_it|numara_sirasi|plan_baglantisi", "RAI/LAP bağlantı yöntemi",
                     "en_yakin_it: her RAI/LAP en yakın IT panosuna bağlanır (bir IT'ye en fazla kaç RAI düşeceğini it_basina_rai "
                     "belirler). numara_sirasi: bölgedeki LAP'lar numara sırasıyla IT panolarına IPS numarası sırasıyla bağlanır "
                     "(LAP1 -> IPS1, LAP2 -> IPS2...; sayılar farklıysa eşit aralıkla yayılır). plan_baglantisi: planda çizilen hat "
                     "topolojisi izlenir (RAI zincirin sonuna ya da bağlı olduğu düğüme bağlanır)."),
    "it_basina_rai": ("otomatik", "secenek:otomatik|sinirsiz|1|2|3|4", "IT başına en fazla RAI/LAP",
                      "Bir IT panosuna bağlanabilecek en fazla RAI/LAP sayısı (en_yakin_it yönteminde). otomatik: bölgedeki LAP sayısına göre "
                      "dengeli; LAP sayısı IT sayısını aşmıyorsa her IT'ye en fazla 1 RAI bağlanır, her RAI en yakın boştaki IT'ye gider. "
                      "sinirsiz: hepsi en yakın IT'ye bağlanır (bir IT'ye yığılabilir). 1-4: elle sınır."),
    "en_yakin_olcut": ("kablo_mesafesi", "secenek:kablo_mesafesi|dogrudan", "En yakın IT ölçütü",
                       "kablo_mesafesi: plandaki hat güzergâhı boyunca; dogrudan: kuş uçuşu."),
    "rai_rai_hatti": ("evet", "evet_hayir", "RAI/LAP haberleşme zinciri",
                      "Şablondaki gibi katın bütün RAI/LAP'ları (bölgeden bölgeye, satırdan satıra) A2/B2 klemensinden sırayla "
                      "birbirine bağlanır; katlar da bu zincirle birbirine (üst katın son RAI'si alt katın ilk RAI'sine) bağlanır."),
    "hmi_baglanti": ("evet", "evet_hayir", "HMI bağlantısı",
                     "Şablonda HMI (alarm-bilgi işlem odası) varsa RAI zincirinin ucu HMI-1'e bağlanır (HMI'ya göre en alttaki katın "
                     "son RAI'si ya da en üstteki katın ilk RAI'si)."),
    "kat_arasi_baglanti": ("ilk_rai", "secenek:ilk_rai|ilk_it|koru|yok", "Kat arası hatlar",
                           "Çizilen bandı kesen kat arası (yükselti) hatları: ilk_rai: bant kenarında kesilip bu katın ilk RAI'sine "
                           "bağlanır (şablondaki gibi katlar arası zincir sürer; RAI yoksa ilk IT'ye); ilk_it: ilk IT panosuna "
                           "bağlanır; koru: olduğu gibi bırakılır, paneller hattın iki yanına dizilir; yok: katlar arası zincir çizilmez."),
    "mk_ciz": ("hayir", "evet_hayir", "Merkezi kontrol ünitesini (MK) çiz", "MK cihazını çizime ekler."),
    "akp_ciz": ("hayir", "evet_hayir", "Ameliyathane kontrol panelini (AKP) çiz", "AKP cihazlarını IT panolarının üstüne ekler."),
    "bolge_etiketi": ("evet", "evet_hayir", "Bölge etiketi", "Her bölgenin üstüne bölge adı (MH-5-ZK) yazılır."),
    "it_numaralandirma": ("devam", "secenek:devam|kat_basina", "IT numaralandırma",
                          "devam: çizimdeki son IT numarasından devam eder (şablondaki gibi çizim boyunca tek sıra); "
                          "kat_basina: her katta 1'den başlar."),
    "zincir_duzeni": ("plan_topolojisi", "secenek:plan_topolojisi|ips_numarasi", "IT zinciri sırası",
                      "plan_topolojisi: planda bara hattında panoların sırası; ips_numarasi: IPS numarası sırası."),
    "kablo_notu": ("evet", "evet_hayir", "Kablo açıklamaları notu",
                   "Çizimde kısa yazılan kabloların uzun açıklamaları bantta not olarak verilir."),
    "uzunluk_yaz": ("hayir", "evet_hayir", "Kablo uzunluğunu yaz", "Kablo etiketine plandaki güzergâh uzunluğunu (m) ekler."),
    "satir_genisligi": ("2330", "sayi", "Satır genişliği", "Bir satıra sığacak en fazla genişlik (çizim birimi)."),
    "rai_adi": ("RAI-70-{n}", "metin", "RAI adı", "RAI/LAP adı; {n} sıra numarasıdır (çizimde son RAI numarasından devam eder)."),
    "plan_adi_yaz": ("evet", "evet_hayir", "Plandaki adı da yaz",
                     "RAI/LAP, MK ve AKP sembollerinin üstüne plandaki etiket (MH-5-ZK-LAP2) küçük yazıyla eklenir; "
                     "kontrol ederken plandakiyle eşleştirmeyi kolaylaştırır."),
    "ips_adi_bicimi": ("plan", "secenek:plan|kat_sirasi", "IPS adı biçimi",
                       "plan: plandaki etiket (MH-5-ZK-IPS3); kat_sirasi: şablondaki gibi katta sıralı (1K-IPS-12)."),
    "it_baslangic": ("0", "sayi", "İlk IT numarası", "0: otomatik (devam ya da 1); başka değer: bu katta IT numaraları o sayıdan başlar."),
    "rai_baslangic": ("0", "sayi", "İlk RAI numarası", "0: otomatik (çizimdeki son RAI numarasından devam); başka değer: o sayıdan başlar."),
    "plan_birimi": ("cm", "secenek:mm|cm|m", "Plan birimi", "Plan çizimindeki 1 birimin uzunluğu; kablo uzunlukları buna göre metreye çevrilir."),
    "bolge_haric": ("", "metin", "Çizilmeyecek bölgeler",
                    "Virgülle ayrılmış bölge adları (ör. MH-3-1K, MH-4-1K); bu katta çizime alınmaz."),
    "cihaz_haric": ("", "metin", "Çizilmeyecek pano/cihazlar",
                    "Virgülle ayrılmış plandaki etiketler (ör. MH-8-1K-LAP2, MH-5-ZK-IPS3); bu katta çizime alınmaz."),
    "haberlesme_renkleri": ("otomatik", "metin", "Haberleşme hattı renkleri",
                            "Plandaki haberleşme hatlarının ACI renkleri (ör. 6 pembe, 4 camgöbeği); 'otomatik' ise "
                            "haberleşme katmanındaki renkli hatların hepsi."),
}
# Yalnız bir kata özgü olanlar: onaylansa da sonraki katlara "öğrenilen" olarak taşınmaz (kullanıcı isterse işaretler)
KAT_OZEL = {"bolge_haric", "cihaz_haric", "it_baslangic", "rai_baslangic"}
EVET = {"evet", "e", "true", "1", "yes", "doğru", "dogru", "var", "aç", "ac"}
HAYIR = {"hayir", "hayır", "h", "false", "0", "no", "yanlış", "yanlis", "yok", "kapat"}


def varsayilan() -> dict[str, str]:
    return {k: v[0] for k, v in ALANLAR.items()}


def gecerli_mi(alan: str, deger: str) -> tuple[bool, str]:
    """Değerin alanın türüne uygun olup olmadığı; uygun değilse kısa neden."""
    if alan not in ALANLAR:
        return False, f"bilinmeyen alan: {alan}"
    tur = ALANLAR[alan][1]
    d = str(deger).strip()
    if tur.startswith("secenek:"):
        izinli = tur.split(":", 1)[1].split("|")
        return (d in izinli, f"{', '.join(izinli)} olmalı")
    if tur == "evet_hayir":
        return (d.lower() in EVET | HAYIR, "evet ya da hayir olmalı")
    if tur == "sayi":
        return (bool(re.fullmatch(r"\d+", d)), "tam sayı olmalı")
    return True, ""


def normalle(alan: str, deger: str) -> str:
    """Değeri alanın saklama biçimine getirir (evet/hayir)."""
    d = str(deger).strip()
    if ALANLAR[alan][1] == "evet_hayir":
        return "evet" if d.lower() in EVET else "hayir"
    return d


def degistir(tarif: dict[str, str], degisiklikler: list[dict]) -> tuple[dict[str, str], list[str]]:
    """Değişiklikleri ({"alan", "deger"}) tarife uygular. Döner: (yeni tarif, reddedilenler). Değeri "" ya da
    "varsayılan" olan alan varsayılana döner."""
    yeni = dict(tarif)
    red: list[str] = []
    for c in degisiklikler:
        alan, deger = c.get("alan", ""), str(c.get("deger", "")).strip()
        if alan not in ALANLAR:
            red.append(f"Bilinmeyen alan atlandı: {alan}")
            continue
        if deger.lower() in ("", "varsayılan", "varsayilan", "default"):
            yeni[alan] = ALANLAR[alan][0]
            continue
        ok, neden = gecerli_mi(alan, deger)
        if not ok:
            red.append(f"{ALANLAR[alan][2]}: '{deger}' geçersiz ({neden}); atlandı.")
            continue
        yeni[alan] = normalle(alan, deger)
    return yeni, red


def fark(tarif: dict[str, str], taban: dict[str, str] | None = None) -> dict[str, str]:
    """Tabandan (varsayılan) farklı alanlar."""
    taban = taban or varsayilan()
    return {k: v for k, v in tarif.items() if k in ALANLAR and v != taban.get(k)}


def evet(tarif: dict[str, str], alan: str) -> bool:
    return str(tarif.get(alan, ALANLAR[alan][0])).strip().lower() in EVET


def sayi(tarif: dict[str, str], alan: str) -> int:
    try:
        return int(str(tarif.get(alan, ALANLAR[alan][0])).strip())
    except ValueError:
        return int(ALANLAR[alan][0])


def baslik(alan: str, deger: str) -> str:
    """Öğrenilenler listesinde gösterilecek okunur başlık."""
    ad = ALANLAR[alan][2]
    if ALANLAR[alan][1] == "evet_hayir":
        return f"{ad}: {'evet' if deger == 'evet' else 'hayır'}"
    return f"{ad}: {deger}"


def aciklama_metni() -> str:
    """AI'ya verilen alan sözlüğü (istem için)."""
    satir = []
    for k, (v, tur, ad, ac) in ALANLAR.items():
        t = tur.split(":", 1)[1].replace("|", " | ") if tur.startswith("secenek:") else {"metin": "serbest metin", "evet_hayir": "evet | hayir", "sayi": "tam sayı"}[tur]
        satir.append(f"- {k} ({ad}; {t}; varsayılan: {v or '(boş)'}): {ac}")
    return "\n".join(satir)


# ---- kablo etiketi -------------------------------------------------------------
_KABLO = re.compile(r"(\d+)\s*x\s*([\d.,]+)\s*(?:mm\s*[²2]?)?", re.I)
_TIP = re.compile(r"\b(LIHCH|LIYCY|LIYY|NHXMH|NYY|N2XH|CAT-?6A?\s*S/FTP|CAT-?6A?|Cat-?7)\b", re.I)


def kisa_kablo(metin: str) -> str:
    """Uzun kablo tanımından çizimde yazılacak kısa etiket: '4x1,5 mm² blendajlı LIHCH (...)' -> '4x1,5 mm2 LIHCH'."""
    t = str(metin or "").strip()
    if not t:
        return ""
    m, tip = _KABLO.search(t), _TIP.search(t)
    if m and tip:
        return f"{m.group(1)}x{m.group(2)} mm2 {tip.group(1).upper()}"
    if tip and not m:
        return re.sub(r"\s+", " ", tip.group(1)).upper().replace("CAT6A", "CAT-6A")
    return t if len(t) <= 24 else t[:23] + "…"


def damar_sayisi(metin: str) -> int:
    """Kablo etiketindeki damar sayısı (çentik sayısı); bulunamazsa 1."""
    m = _KABLO.search(str(metin or ""))
    return max(1, min(8, int(m.group(1)))) if m else 1


def uzun_mu(metin: str) -> bool:
    return len(str(metin or "").strip()) > len(kisa_kablo(metin)) + 2
