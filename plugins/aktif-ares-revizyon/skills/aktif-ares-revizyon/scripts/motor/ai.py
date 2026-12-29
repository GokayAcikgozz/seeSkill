"""Claude ya da ChatGPT ile yorum önerileri ve revizyon kontrolü değerlendirmesi.

İsteğe bağlıdır: AI bağlantısı yoksa araç AI olmadan çalışır. Tüm çağrılar yapılandırılmış
çıktı (JSON şeması) ister; böylece cevaplar doğrudan Excel sütunlarına yazılabilir.

Dört bağlantı yöntemi vardır (iki sağlayıcı x anahtar ya da hesap):
  claude_api      Anthropic API anahtarı (Ayarlar'dan ya da ANTHROPIC_API_KEY).
  openai_api      OpenAI API anahtarı (Ayarlar'dan ya da OPENAI_API_KEY).
  claude_hesabi   Bilgisayarda kurulu, kullanıcının kendi Claude hesabıyla giriş yaptığı Claude Code
                  `claude -p` ile arka planda çalıştırılır.
  chatgpt_hesabi  Aynı şekilde, kullanıcının kendi ChatGPT hesabıyla giriş yaptığı Codex `codex exec`.
Hesap yöntemlerinde program giriş yapmaz, kimlik bilgisini okumaz ya da saklamaz. Giriş, sağlayıcının
kendi komutu (`claude auth login`, `codex login`) arka planda başlatılarak yapılır: tarayıcı açılır ve
kullanıcı giriş işlemini sağlayıcının kendi sayfasında tamamlar. Program sadece durum komutlarının
(`claude auth status`, `codex login status`) çıktısına bakar.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from . import ayarlar, kurallar, plan_guvenligi, yollar
from .oda import _gizli_pencere
from .pano import duzeltme as pano_duzeltme
from .pano import tarif as pano_tarif

TURLER = ["SEE değişikliği", "ARES değişikliği", "Metin cevap", "Soru / belirsiz"]
KONTROL_SONUCLARI = ["karsilandi", "kismen", "karsilanmadi", "metin_cevap_gerekir"]
ES_ZAMANLI = 4
HESAP_ES_ZAMANLI = 2  # abonelik limitlerini ve işlemciyi zorlamamak için
HESAP_ZAMAN_ASIMI_SN = 300
GIRIS_ZAMAN_ASIMI_SN = 600  # tarayıcıda giriş yapması için kullanıcıya verilen süre
MIN_CLAUDE_SURUM = (2, 1, 250)  # --safe-mode ve --restricted bayrakları bu sürümden itibaren
YONTEMLER = {
    "otomatik": "Otomatik (ilk uygun olan)",
    "claude_hesabi": "Claude: hesabım (Claude Code)",
    "claude_api": "Claude: API anahtarı",
    "chatgpt_hesabi": "ChatGPT: hesabım (Codex)",
    "openai_api": "ChatGPT: API anahtarı (OpenAI)",
    "kapali": "Kapalı",
}
OTOMATIK_SIRA = ("claude_api", "openai_api", "claude_hesabi", "chatgpt_hesabi")
# Seçim listesinde her zaman görünen modeller (kimlik, ad); sağlayıcının güncel listesi okunabilirse onunkiler de eklenir
CLAUDE_MODELLERI = [
    ("claude-opus-5-5", "Claude Opus 5.5 (önerilen)"),
    ("claude-fable-5-1", "Claude Fable 5.1 (en yetenekli, daha yavaş)"),
    ("claude-sonnet-5-5", "Claude Sonnet 5.5 (hızlı)"),
    ("claude-haiku-5-5", "Claude Haiku 5.5 (en hızlı, basit işler)"),
    ("claude-opus-5", "Claude Opus 5"),
    ("claude-sonnet-5", "Claude Sonnet 5"),
    ("claude-fable-5", "Claude Fable 5"),
    ("claude-opus-4-8", "Claude Opus 4.8"),
]
OPENAI_MODELLERI = [("gpt-6-astra", "GPT-6 Astra"), ("gpt-6.1-sol", "GPT-6.1 Sol"), ("gpt-6-luna", "GPT-6 Luna (hızlı)")]
# sunucu tarafı yedek model (fallbacks) desteği olan Claude modelleri; ötekilerde parametre gönderilmez
YEDEKLI_MODELLER = {"claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}
_SOHBET_DISI = ("embedding", "tts", "whisper", "dall-e", "audio", "realtime", "transcribe", "image", "moderation", "search",
                "instruct", "babbage", "davinci")

PROJE_BAGLAMI = """\
Aktif Elektroteknik'te orta gerilim metal clad şalt hücrelerinin projelerini hazırlayan \
mühendislere yardım ediyorsun. Müşteri, onaya gönderilen proje PDF'inin üzerine İngilizce \
notlar düşüyor; personel bu notlara göre revizyon yapıyor ve müşteriye cevap listesi gönderiyor.

Çizimler iki programda hazırlanıyor:
- ARES (DWG): primer çizimler. Tek hat şeması, hücre/pano görünüşleri ve yerleşimleri, \
malzeme listeleri, ark sensör yerleşimi gibi hücre düzeyindeki çizimler.
- SEE Electrical: sekonder (kumanda) şemaları. AC/DC dağıtım, akım ve gerilim trafosu \
devreleri, ölçü, koruma rölesi, sinyal, açma-kapama, röle giriş/çıkışları, alarm, klemens planları.
"""

YORUM_SISTEMI = PROJE_BAGLAMI + """
Görevin: verilen müşteri notu için ne yapılması gerektiğini önermek. Personel önerini \
kontrol edip uygulayacak; emin olmadığın bilgiyi uydurma, teyit gereken yeri \
[kontrol edin: ...] şeklinde belirt.

Tür:
- "ARES değişikliği": primer çizimde değişiklik gerekiyor.
- "SEE değişikliği": sekonder şemada değişiklik gerekiyor.
- "Metin cevap": çizim değişmeden yazılı cevap ya da ayrı doküman (ör. fonksiyon açıklaması) yeterli.
- "Soru / belirsiz": not anlaşılmıyor ya da müşteriye soru sorulması gerekiyor.
Müşteri soru soruyor ama soru çizimdeki bir eksikliği gösteriyorsa (ör. "bu sinyal nereden \
geliyor?" ve çizimde bağlantı yok), uygun değişiklik türünü seç.

Alanlar:
- onerilen_islem: Türkçe, kısa ve somut; personelin yapacağı iş. İlgili cihaz, klemens ve \
etiketleri çizimdeki adıyla an.
- cevap_en: müşteriye yazılacak kısa, profesyonel İngilizce cevap taslağı. Değişikliği \
yapılmış gibi geçmiş zamanla yaz ("Busbar VT MCB status has been added.").
- bul / yeni / yakin: yalnızca ARES değişikliğinde ve not çizimdeki belirli bir yazının başka \
bir yazıyla değiştirilmesini istiyorsa doldur. bul: çizimde şu an yazan metin, görüntüde \
gördüğün haliyle birebir. yeni: yerine yazılacak metin. yakin: değişikliğin yapılacağı \
sütunun/hücrenin kodu (ör. MVS-102-0100) görünüyorsa. Diğer durumlarda üçünü de boş bırak.
- rev_aciklama_en / rev_aciklama_tr: değişiklik türlerinde revizyon listesine yazılacak tek \
cümle (ör. "CT ratio of Genset 1 cubicle has been revised as per customer request." / \
"Genset 1 hücresinin akım trafosu oranı müşteri talebine göre revize edildi."). Metin cevap \
ve soru türlerinde boş bırak.
- guven: önerinden ne kadar emin olduğun.
"""

YORUM_SEMASI = {
    "type": "object",
    "properties": {
        "tur": {"type": "string", "enum": TURLER},
        "onerilen_islem": {"type": "string"},
        "cevap_en": {"type": "string"},
        "bul": {"type": "string"},
        "yeni": {"type": "string"},
        "yakin": {"type": "string"},
        "rev_aciklama_en": {"type": "string"},
        "rev_aciklama_tr": {"type": "string"},
        "guven": {"type": "string", "enum": ["dusuk", "orta", "yuksek"]},
    },
    "required": ["tur", "onerilen_islem", "cevap_en", "bul", "yeni", "yakin",
                 "rev_aciklama_en", "rev_aciklama_tr", "guven"],
    "additionalProperties": False,
}

KONTROL_SISTEMI = PROJE_BAGLAMI + """
Görevin: müşteri notuna karşılık yeni revizyonda yapılanı değerlendirmek. Notun düştüğü \
bölgenin eski hali, yeni hali ve fark görüntüsü verilir. Fark görüntüsünde kırmızı silinen, \
yeşil eklenen, siyah değişmeyen çizgilerdir; iki PDF farklı programlarla basıldığı için \
yazıların kenarlarında küçük renkli gürültü olabilir, bunu değişiklik sayma. Değişiklik notun \
tam yerinde olmayabilir; görüntünün tamamına bak.

Sonuç:
- "karsilandi": not çizimde karşılanmış.
- "kismen": ilgili bir değişiklik var ama not tam karşılanmamış.
- "karsilanmadi": not bir çizim değişikliği istiyor ve yapılmamış.
- "metin_cevap_gerekir": not soru ya da doküman talebi; çizim değişikliği gerekmiyor ama \
müşteriye yazılı cevap verilmeli.

Alanlar:
- aciklama_tr: bölgede ne değiştiğini ve notun karşılanıp karşılanmadığını Türkçe 1-2 cümleyle anlat.
- cevap_en: müşteriye kısa İngilizce cevap taslağı. Yapılan değişikliği somut anlat \
(cihaz/klemens adlarıyla). Değişiklik yoksa ve yazılı cevap gerekiyorsa cevabın iskeletini \
yaz, bilinmeyen kısmı [to be completed] olarak bırak.
"""

KONTROL_SEMASI = {
    "type": "object",
    "properties": {
        "sonuc": {"type": "string", "enum": KONTROL_SONUCLARI},
        "aciklama_tr": {"type": "string"},
        "cevap_en": {"type": "string"},
    },
    "required": ["sonuc", "aciklama_tr", "cevap_en"],
    "additionalProperties": False,
}

LISTE_SISTEMI = PROJE_BAGLAMI + """
Görevin: proje PDF'inin bir sayfasında eski ve yeni revizyon arasındaki farklardan, revizyon \
takip listesine yazılacak maddeleri çıkarmak. Fark görüntüsünde kırmızı silinen, yeşil \
eklenen, siyah değişmeyen çizgilerdir; yazıların kenarlarındaki küçük renkli gürültü değişiklik \
değildir. Antetteki revizyon satırı, tarih ve sayfa numarası değişikliklerini madde yapma.

Her madde tek cümle olsun; İngilizce ve Türkçe karşılığıyla. Örnek:
"A terminal block has been added to the XVT group." / "XVT grubuna klemens eklendi."
"Supply of signalling circuit has been moved to dedicated MCB -FS." / \
"Sinyal devresi beslemesi ayrı sigortaya (-FS) taşındı."
Anlamlı değişiklik yoksa boş liste döndür.
"""

LISTE_SEMASI = {
    "type": "object",
    "properties": {
        "maddeler": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"en": {"type": "string"}, "tr": {"type": "string"}},
                "required": ["en", "tr"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["maddeler"],
    "additionalProperties": False,
}


PLAN_TURLERI = ["ARES değişikliği", "Metin cevap", "Soru / belirsiz"]
ISLEMLER = ["yazi_degistir", "proje_geneli", "satir_ekle", "yazi_sil", "hucre_sirala", "yazi_ekle", "cizim", "alan_sil", "tasi",
            "kopyala", "renk", "blok_ekle", "onceki_revizyonlari_sil",
            "on_proje_damgasini_sil", "elle"]
SEKILLER = ["", "cizgi", "ok", "kutu", "daire"]

# Yazı ve çizim işlemlerinin ortak tarifi (not planı ve personel revizesi aynı işlemleri kullanır)
ISLEM_TARIFI = """\
İşlemler (islem):
- "yazi_degistir": listedeki bir yazının içeriğini değiştirir. hedef: kimlik; eski: yazının şu anki \
hali (listedeki gibi); yeni: yeni tam hali. Aynı değişiklik başka paftalarda da yapılmalıysa (ör. hücre \
adı hem tek hat hem görünüş paftasında geçiyor) her_yerde=true: program aynı yazıyı tüm paftalarda \
değiştirir; yakin bir hücre etiketiyse (ör. "TA.T1+MV_GI") sadece o etiketin sütunundakileri değiştirir \
(aynı yazı başka hücrelerde de varsa yakin mutlaka dolu olmalı). Antetteki alanlar (müşteri, son \
kullanıcı, proje adı/no) her paftanın antetinde tekrarlanır: bunları değiştirirken her_yerde=true kullan; \
yazı "- - -" ya da "_ _ _" gibi bir yer tutucuysa program sadece diğer paftalardaki aynı antet alanını \
değiştirir.
- "proje_geneli": bir değerin projenin birçok yerinde, farklı yazılarda değişmesi (ör. "tüm gerilim \
trafolarının sekonderi 110 V"). arama: bu değeri içeren yazıları bulacak 1-6 kısa ifade; listedeki \
yazılardan türet ve olası diğer yazım biçimlerini de ekle (ör. "0.1/√3", "100/√3", "100V"). eski/yeni: \
listeden bir örnek yazının şu anki ve olması gereken hali; aciklama_tr: değişikliğin kuralı. Program \
adayları bulup sana ayrıca sorar.
- "satir_ekle": bir liste ya da tabloya yeni satır ekler (ör. kapağa yeni teknik bilgi satırı). hucreler: \
kopyalanacak mevcut satırın hücreleri, soldan sağa; her biri {id: kopyalanacak yazının kimliği, yeni: \
yeni satırdaki yazı}. Program yeni satırı o satırın altındaki ilk boş satıra koyar.
- "yazi_sil": hedef yazıyı siler.
- "hucre_sirala": hücrelerin soldan sağa sırasını değiştirir. sira: TÜM hücrelerin yeni sıradaki \
etiketleri (hücre listesindeki ilk etiketler); sayfalar: ilgili sayfa (program aynı hücre dizisinin \
bulunduğu diğer paftaları da kendisi aynı sıraya getirir).
Tarif edilerek çizim işlemleri (konum: hedef bir yazı kimliğiyse o yazının yeri; hedef boşsa x, y = paftanın solundan / \
üstünden yüzde, görüntüyle ve yazı listesiyle aynı çerçeve; dx, dy = kâğıtta mm kaydırma, dx sağa, dy AŞAĞI doğru artı):
- "yazi_ekle": metin = eklenecek yazı. hedef verilirse yazı tipi, yükseklik ve katman o yazıdan alınır (ör. bir yazının 5 mm \
altına: hedef + dy=5). yukseklik: yazı yüksekliği mm (0: komşu yazınınki). renk isteğe bağlı.
- "cizim": sekil = "cizgi" | "ok" | "kutu" | "daire". Başlangıç noktası konumdur; bitiş: hedef2 (başka bir yazının yeri) ya da \
x2, y2 (yüzde) ya da başlangıçtan genislik (sağa, mm) ve yukseklik (aşağı, mm; yukarı için eksi). Kutu: konum sol üst köşe, \
genislik x yukseklik. Daire: konum merkez, genislik = çap. renk isteğe bağlı.
- "alan_sil": hedef bir yazıysa o yazı; yoksa (x, y) sol üst ve (x2, y2) sağ alt köşe yüzdeleriyle çizilen dikdörtgenin TAMAMEN \
içinde kalan her şey (sembol, çizgi, yazı) silinir. Alanı silinecek şeyi saracak, komşularını kapsamayacak kadar ver.
- "tasi" / "kopyala": hedef yazı ya da alan (alan_sil gibi seçilir) dx, dy mm kadar taşınır / kopyası konur.
- "renk": hedef yazı ya da alandaki öğelerin rengi; renk = "kırmızı", "mavi", "yeşil", "sarı", "turuncu", "mor", "gri", "siyah" \
ya da ACI numarası.
- "blok_ekle": çizimdeki bir bloğu (sembolü) konuma ekler; metin = blok adı (paftadaki bloklar listesinden). Ölçek ve nitelikler \
aynı bloğun paftadaki bir örneğinden alınır.
- "elle": programın yapamayacağı ya da bilgisi eksik iş (ör. tamamen yeni bir pafta tasarımı). aciklama_tr: personelin yapacağı \
işi somut yaz.
sayfa: işlemin yapılacağı sayfa numarası (verilen paftalar listesindeki numara; 0 = notun kendi sayfası). not_no: işlem bir \
müşteri notunu düzeltiyorsa o notun numarası, değilse 0. Kullanmadığın alanları boş bırak ("", 0, [], false).
"""

PLAN_SISTEMI = PROJE_BAGLAMI + """
Bu görevde çizim ARES (DWG) çizimidir. Görevin: müşterinin onay PDF'ine düştüğü bir notu, DWG'de \
yapılacak somut işlemlere çevirmek. Program işlemleri DWG'ye kendisi uygular; revizyon üçgenlerini, \
antetteki revizyon satırını ve revizyon takip listesini de kendisi yazar. Personel sadece sonucu kontrol \
eder; bu yüzden işlemleri eksiksiz ve kesin ver.

Sana verilenler:
- Notun düştüğü sayfanın görüntüsü: not kırmızı kutu ve numarasıyla; müşterinin nottan hedefe çektiği \
çizgi/kutu işaretleri turuncu kutuyla. Ayrıca notun çevresinin yakın görüntüsü.
- Bu sayfaya karşılık gelen DWG paftasındaki yazılar: kimlik (T0123), konum (x: soldan %, y: üstten %, \
görüntüyle aynı çerçeve), yazı yüksekliği (mm) ve yazı.
- Paftada hücre (pano) sütunları bulunduysa soldan sağa hücre listesi.
- Projedeki tüm paftalar (sayfa numarasıyla) ve diğer notlar (bağlam için).

""" + ISLEM_TARIFI + """Bir not birden çok işlem gerektirebilir.

Kurallar:
- Yazı kimliklerini sadece verilen listeden al. Hedef kimliği kullanan her işlemde hedefteki şu anki yazıyı ``eski`` alanına listeden birebir kopyala; hedef belirsizse aynı metni taşıyan başka yazıyı seçme, ``elle`` kullan. Program kimlik/metin/sayfa uyuşmazlığını uygulamadan önce engeller.
- Sembol, çizgi veya yeni yazı ekleme; alan silme; taşıma/kopyalama isteyen notlarda hedefi güncel yazı kimliğiyle ya da konumu açık yüzde/ölçüyle ver. Konum ya da hedef kesin değilse işlem üretme; ``elle`` kullan ve soruda hangi yerin işaretlenmesi gerektiğini söyle. Varsayılan (0,0) konumuna çizim yapma.
- Yeni değerleri çizimdeki yazım biçimine uydur (birim, boşluk, ondalık ayırıcı).
- Not soru soruyor ya da bilgi istiyorsa ve çizim değişmeyecekse islemler boş, tur "Metin cevap".
- Emin olmadığın DEĞERİ uydurma (ör. bilinmeyen bir oran): "elle" ile personele bırak ve guven "dusuk" ver.
- Revizyon üçgeni, antet ve revizyon listesi için işlem yazma.
- Hücre sırası değişince seri numaraları (SN ...-01, -02) ve grup sayfalarının antetindeki SN alanları programca \
güncellenir; bunlar için işlem yazma.
- Hücre/ürün adı değişiyorsa: tablodaki yazı için yazi_degistir (her_yerde=true, yakin=hücre etiketi), ayrıca \
proje_geneli ekle (arama: eski ad). Çünkü ad, o hücrelerin grup sayfalarının antetinde (ürün adı) de geçer; \
program yalnızca değişmeden kalan yazıları, sayfanın seri no / hücre bilgisiyle birlikte sana aday olarak \
sorar. Aynı adı taşıyan iki hücrenin ortak antetinde ad "No:1/2" gibi birleşik yazılır.
- Aynı sayfadaki notlar birbirini tamamlayabilir (ör. hücrelerin üstüne yazılmış kısa kodlar ve "VM3 ve SP1 için \
600A" notu). Önce tüm notları birlikte oku, hangi notun hangi hücreye (sütuna) düştüğünü kutu konumlarından \
çıkar. Bir hücre sütununun üstüne yazılmış kısa bir kod ya da ad (ör. "VM3", "SP1") o hücrenin müşterideki \
kodudur: hücrenin tablodaki kodu/adı yazısına eklenir (örnek: "H01" → "H01 - VM3") ve aynı hücrenin başka \
paftalardaki aynı yazısı da değişir. Müşteri hücre için bir tanım yazmışsa ("incoming trafo") hücrenin tablodaki \
tanım satırı (ör. "Incoming Feeder") değişir.
- "Yazılı talimat" notları PDF'te işaretli değildir: müşteri ya da personel yazılı vermiştir, notun yeri bilinmez. \
Sana program tarafından seçilen paftalar (görüntü + yazı listesi) verilir. İlgili yazıyı bu paftalarda ara, \
bulamazsan "elle" kullan.
- "Personel yönlendirmesi" verilmişse öncelikli talimattır. "Önceki deneme" verilmişse aynı girdilerle daha önce \
yapılanlar ve sonuçlarıdır: personelin bildirdiği hataları düzelten yeni plan ver, hata bildirilmeyen kısımları \
aynı şekilde planla. Yönlendirme senin önceki yorumunla çelişiyorsa yönlendirmeyi uygula.

Diğer alanlar: tur; ozet_tr: notun istediği (Türkçe, tek cümle); cevap_en: müşteriye kısa İngilizce \
cevap, yapılmış gibi geçmiş zamanla ("The VT secondary voltage has been revised as 110 V."); \
rev_aciklama_en / rev_aciklama_tr: revizyon listesine tek cümle (çizim değişmiyorsa boş); guven.
"""

_ISLEM_SEMASI = {
    "type": "object",
    "properties": {
        "islem": {"type": "string", "enum": ISLEMLER},
        "hedef": {"type": "string"},
        "eski": {"type": "string"},
        "yeni": {"type": "string"},
        "yakin": {"type": "string"},
        "her_yerde": {"type": "boolean"},
        "arama": {"type": "array", "items": {"type": "string"}},
        "hucreler": {
            "type": "array",
            "items": {"type": "object", "properties": {"id": {"type": "string"}, "yeni": {"type": "string"}},
                      "required": ["id", "yeni"], "additionalProperties": False},
        },
        "sira": {"type": "array", "items": {"type": "string"}},
        "sayfalar": {"type": "array", "items": {"type": "integer"}},
        "hedef2": {"type": "string"},
        "x": {"type": "number"}, "y": {"type": "number"}, "x2": {"type": "number"}, "y2": {"type": "number"},
        "dx": {"type": "number"}, "dy": {"type": "number"}, "genislik": {"type": "number"}, "yukseklik": {"type": "number"},
        "sekil": {"type": "string", "enum": SEKILLER},
        "metin": {"type": "string"},
        "renk": {"type": "string"},
        "sayfa": {"type": "integer"},
        "not_no": {"type": "integer"},
        "aciklama_tr": {"type": "string"},
    },
    "required": ["islem", "hedef", "eski", "yeni", "yakin", "her_yerde", "arama", "hucreler", "sira", "sayfalar", "hedef2",
                 "x", "y", "x2", "y2", "dx", "dy", "genislik", "yukseklik", "sekil", "metin", "renk", "sayfa", "not_no",
                 "aciklama_tr"],
    "additionalProperties": False,
}

PLAN_SEMASI = {
    "type": "object",
    "properties": {
        "tur": {"type": "string", "enum": PLAN_TURLERI},
        "ozet_tr": {"type": "string"},
        "islemler": {"type": "array", "items": _ISLEM_SEMASI},
        "cevap_en": {"type": "string"},
        "rev_aciklama_en": {"type": "string"},
        "rev_aciklama_tr": {"type": "string"},
        "guven": {"type": "string", "enum": ["dusuk", "orta", "yuksek"]},
    },
    "required": ["tur", "ozet_tr", "islemler", "cevap_en", "rev_aciklama_en", "rev_aciklama_tr", "guven"],
    "additionalProperties": False,
}

ADAY_SISTEMI = PROJE_BAGLAMI + """
Görevin: projede bir değerin her yerde değiştirilmesi isteniyor. Program, arama ifadeleriyle projedeki \
aday yazıları buldu. Her aday için değişip değişmeyeceğine ve yeni haline karar ver. Sadece istenen \
değişikliğin kapsamındaki yazıları değiştir; aynı sayıyı içeren ama başka bir büyüklüğü ifade eden yazılara \
(ör. akım, kesit, sipariş kodu) dokunma. Yeni hali yazının mevcut biçimini (birim, boşluk, ayraç) koruyarak \
yaz; değişmeyecekse degistir=false ve yeni boş.
"""

ADAY_SEMASI = {
    "type": "object",
    "properties": {
        "kararlar": {
            "type": "array",
            "items": {"type": "object",
                      "properties": {"id": {"type": "string"}, "degistir": {"type": "boolean"},
                                     "yeni": {"type": "string"}},
                      "required": ["id", "degistir", "yeni"], "additionalProperties": False},
        },
    },
    "required": ["kararlar"],
    "additionalProperties": False,
}

BIRLESTIR_SISTEMI = PROJE_BAGLAMI + """
Görevin: revizyon takip listesine yazılacak açıklamayı hazırlamak. Birkaç müşteri notundan gelen cümleler verilir (İngilizce ve Türkçe). Aynı değişikliği anlatanları tek cümlede birleştir (ör. üç ayrı not "son kullanıcı eklendi", "proje no eklendi" diyorsa tek cümle), tekrarları at. Her cümle kısa, geçmiş zamanlı ve şirketin listelerindeki kalıba uygun olsun: "Voltage transformers secondary value have been changed as 110Vac." / "Gerilim trafoları sekonder değeri 110Vac olarak revize edildi." Türkçe cümle İngilizcenin karşılığı olsun. Sadece verilen cümlelerdeki işleri yaz; yeni bilgi uydurma.
"""

LOKASYON_SISTEMI = PROJE_BAGLAMI + """
Görevin: PDF'te işaretli olmayan, yazılı verilmiş bir talimatın hangi paftalarla ilgili olduğunu seçmek. Sana \
projedeki paftaların özeti verilir (sayfa no, ad, antet bilgisi, örnek yazılar, hücre etiketleri). Talimatın \
uygulanacağı ya da bakılması gereken en fazla 3 sayfayı seç (en ilgili ilk sırada). Çoğu değişiklik tek hat/panel \
görünüşü, kapak ya da malzeme listesi paftalarındadır; aynı hücre dizisi birden çok paftada tekrarlanıyorsa asıl \
tablonun bulunduğu sayfayı seç, program benzer paftalara kendisi yayar. Talimat çizim değişikliği değil bilgi ya da \
cevap istiyorsa ya da hiçbir sayfaya bağlanamıyorsa boş liste ver.
"""

LOKASYON_SEMASI = {
    "type": "object",
    "properties": {"sayfalar": {"type": "array", "items": {"type": "integer"}}, "gerekce": {"type": "string"}},
    "required": ["sayfalar", "gerekce"],
    "additionalProperties": False,
}

KURAL_SISTEMI = PROJE_BAGLAMI + """
Görevin: bir düzeltme turundan, ileride aynı hataları önleyecek GENEL kurallar çıkarmak. Sana önceki denemede \
yapılanlar, personelin bildirdiği hatalar ve yeni denemede yapılanlar verilir. Bu projeye özgü değerleri (belirli \
bir hücre kodu, sayı, müşteri adı) değil, benzer her projede geçerli olacak çizim, adlandırma ve yorumlama kurallarını \
yaz. Her kural tek cümle, emir kipinde, Türkçe ve somut olsun. Yeni denemede "uygulanamadı" ya da "hedef yazı bulunamadı" gibi sonuçlar programın teknik sorunudur; bunlardan kural çıkarma. Sadece personelin yönlendirmesinden ve senin yorumlama hatalarından çıkar. Genel bir ders çıkmıyorsa boş liste ver. En fazla 3 kural.
"""

KURAL_SEMASI = {
    "type": "object",
    "properties": {"kurallar": {"type": "array", "items": {"type": "string"}}},
    "required": ["kurallar"],
    "additionalProperties": False,
}


PANO_SISTEMI = """Aktif Elektroteknik'te hastane izole güç sistemi (IPS / IT panoları) haberleşme şemalarını hazırlayan mühendislere yardım ediyorsun.

Program, kat planındaki (DWG) IT panolarını (planda "IPS" adıyla geçer) ve cihazları okuyup şablon çizimin diline çeviren bir haberleşme şeması çizer:
- IPS = izole güç sistemi panosu; şemada "IT n" kutusu. Bir bölgedeki IT panoları plandaki hat güzergâhında sıralanır, komşu IT'ler birbirine bağlanır.
- LAP (lokal alarm paneli) şemada RAI-70 sembolüdür. RAI/LAP, en yakın IT panosunun üstüne konur ve ona bağlanır.
- MK = merkezi kontrol ünitesi, AKP = ameliyathane kontrol paneli (şemada OCP-10P). Bunlar yalnızca istenirse çizilir.
- Kablolar yeşil çizgidir; damar sayısı kadar çentik ve "4x1 mm2 LIHCH" gibi kısa bir etiket taşır. Uzun açıklaması (blendajlı, besleme, Modbus...) bantta not olarak yazılır.

Çizimi program yapar. Senin işin, mühendisin yazdığı yönlendirmeyi iki araçtan birine ya da ikisine birden çevirmektir; başka bir şey yapma:
1. ÇİZİM TARİFİ alanları (en altta): bütün bölgelere ve katlara uygulanan genel kurallar (kablo tanımı, RAI'ların IT'lere dağılım yöntemi, MK/AKP çizimi, adlandırma düzeni...). Tarif öğrenilir, sonraki katlara taşınır.
2. DÜZELTMELER: belirli bölge/pano/cihaz/bağlantılar için yapılan değişiklikler ve mühendisin TARİF ETTİĞİ her türlü ek çizim (bir RAI'ı başka bir IT'ye bağlamak, IT sırası, tek bir bağlantının kablosu, bir panoyu çizmemek, ad değiştirmek, cihaz eklemek, not; renk değiştirmek, yeni sembol türü, ek hat, kat arası (yükselti) bağlantısı, serbest çizgi/ok/kutu/daire/yazı). Düzeltmeler etiketlere başvurur. Tam etiketli (MH-7-1K-IPS3) düzeltme yalnız bu katı etkiler; jokerli (*-IPS1, '*') ya da sınıfa göre (tüm kablolar) yazılan düzeltme genel bir tariftir: mühendis onaylarsa sonraki katlara da uygulanır.

Mühendis çizimi adım adım tarif ederek öğretir; bir kez öğretilen tarif çoğu katta aynı uygulanır, farklı katlar için o kata özel revize yazar. Bu yüzden:
- Burası mühendisin revizyon ekranıdır: mümkün olan her isteği işlemlerle ifade et. Ancak bağlamdaki planda/çapada bulunmayan bir hedefi ASLA uydurma, benzer adlı başka bir hedefi seçme ve çizimde değişiklik yapma. Böyle bir durumda ``sorular`` alanında, mühendisin verebileceği tek ve somut bilgiyi Türkçe sor (ör. "MH-7-1K-LAP12 planda yok; hangi LAP kastedildi?"). Teknik olarak "desteklenmiyor" deme; hedef veya ölçü belirsizliğini açıkça belirt. ``uygulanamayan`` alanına tahmin yazma.
  * sil, kaldır -> bir bölge/pano/cihaz hiç olmasın: "cizme"; bir kablo, yazı, sembol, not, çizgi silinsin: "sil" (süzgeçle ya da alanla; şablondan gelenler dahil);
  * adını/yazısını değiştir -> pano/cihaz/bölge adı: "yazi"; çizimdeki herhangi bir yazı (IT numarası, başlık, not, şablon yazısı): "metin_degistir";
  * taşı, kaydır, yazıyı büyüt/küçült -> "tasi" (eklenen sembol/şekil için o düzeltmeyi kaldırıp yeni konumla yeniden yazmak da olur);
  * ortala, ortaya al, iki şeyin arasına ortala -> "ortala" (konumu program hesaplar; "tasi" ile miktar tahmin etme). Kablonun "2x1 mm2 LIHCH" gibi yazısı = kablo_yazisi, damar çentiği ('\\\\' işaretleri) = kablo_centigi, ikisi birlikte = kablo_etiketi; yalnız birini isterse ("çentiği kaydır", "yazıyı kırmızı yap") o sınıfı kullan;
  * bağla -> cihazı bir IT'ye: "bagla" (IT başka bölgede olsa da olur); iki pano/cihaz/sembol arası: "hat"; başka kattaki bir şeyle: "hat" (uç 'KATKODU:etiket', ör. 'ZK:MH-7-ZK-IPS1'; o kat bu oturumda çizilmiyorsa program oklu uç çizer) ya da aynı adlı panolar için "kat_arasi";
  * yeni cihaz/sembol türü -> "sembol"; çizgi, ok, çerçeve, yazı -> "serbest"; renk -> "renk"; çizgi kalınlığı -> "kalinlik"; kablo -> "kablo"; sıra/yerleşim -> "it_sirala", "bolge_sirasi", "satir_basi", "tasi".
- YALNIZ istenen değişikliği ver. Yönlendirme renk, kalınlık, taşıma, ortalama, yazı değiştirme, silme, sembol, şekil, hat ya da kat arası \
istiyorsa tarif alanlarına ve yerleşim düzeltmelerine (bagla, ekle, it_sirala, kablo, cizme, bolge_sirasi, satir_basi, bolge_kurali) \
dokunma: o zaman revize mevcut çizimin üzerine uygulanır ve başka hiçbir şey değişmez. Tarif alanı ya da yerleşim düzeltmesi katı \
yeniden yerleştirir (panoların yeri değişebilir); bunları yalnız mühendis açıkça istediğinde ver. İstenmeyen bir alanı "aynı değerle" \
de yazma.
- Kendi kafana göre hiçbir şey ekleme, süsleme, renklendirme ya da yerleştirme: yalnız mühendisin söylediğini çiz. Hedef kesin, yalnız konum/ölçü eksikse sade bir varsayılan kullan (sembol: hedefin sağında 24x12 kutu) ve "anlasilan"da nereye koyduğunu yaz. Hedefin kendisi, değişecek bağlantı veya kapsam belirsizse varsayım yapma; çizme ve "sorular"a yaz.
- Mühendis genel konuşuyorsa ("her bölgenin ilk IT'sine", "bütün IT'lere", "her katta", "tüm RAI kabloları") jokerle yaz (*-IPS1, *-IPS*, *-LAP*, bölge için '*') ki onaylanınca diğer katlara da uygulansın; belirli bir pano söylüyorsa tam etiket yaz.

Kurallar:
- İstek bütün bölgelere/katlara uygulanan genel bir kuralsa tarif alanına, belirli bir bölge/pano/cihaz/bağlantı içinse düzeltmeye çevir. Tarif alanıyla yapılabilen şeyi düzeltmelere tek tek dökme (ör. "her IT'ye bir RAI bağlansın" için 9 ayrı "bagla" yazma, it_basina_rai = 1 kullan). Hangi RAI'nın hangi IT'ye gideceğini mühendis kendisi söylüyorsa ("LAP12 şu IT'ye") "bagla" kullan.
- Bir kural yalnızca belirli bir bölge için isteniyorsa ("MH-5-1K bölgesinde RAI kabloları 2x1,5 olsun", "MH-8-1K'da RAI'lar numara sırasıyla bağlansın") tarif alanını değiştirme: "bolge_kurali" kullan (bolge, hedef = tarif alanının adı, metin = değer); öteki bölgeler genel tarifle çizilir. Bölgeye özel olamayan bir alan söz konusuysa (satır genişliği gibi) mühendise sor.
- Yalnızca yönlendirmede açıkça istenen ya da kesin olarak çıkan değişiklikleri yap. Tarif alanında her değişiklik için alan adı, yeni değer ve kısa (Türkçe) gerekçe ver; değeri zaten aynı olan alanı listeleme.
- Değer alanın türüne uymalı: seçenek alanında listedeki değerlerden biri, evet_hayir alanında "evet" ya da "hayir", sayı alanında tam sayı.
- Kablo alanının değeri kablonun tam tanımıdır: "<damar sayısı>x<kesit> mm2 <blendajlı> <tip> (<açıklama>)". Mühendisin verdiği açıklamayı (ör. "2'si 24 Vdc besleme, 2'si Modbus haberleşme") parantez içinde aynen koru; kesitte virgül kullan (1,5).
- RAI/LAP'ların hangi IT'ye bağlandığı: "bir IT'ye çok RAI bağlanmış", "RAI'lar tek IT'de toplanmış", "her IT'ye bir RAI", \
"RAI'ları IT'lere eşit dağıt" -> it_basina_rai (her IT'ye bir tane için "1", dengeli dağıtım için "otomatik"). "Sırayla bağla / \
LAP1 IPS1'e, LAP2 IPS2'ye" -> rai_baglanti = numara_sirasi. "Eski gibi, hepsi en yakın IT'ye" -> it_basina_rai = sinirsiz.
- "RAI ya da LAP'a en yakın IT panodan ... kablo gidecek" -> kablo_rai (ve rai_baglanti = en_yakin_it). "IT panolar arasında ... kablo" -> kablo_it_arasi.
- Düzeltmelerde plandaki etiketleri (ör. MH-7-1K-IPS3, MH-7-1K-LAP5) tam ve aynen yaz; planda olmayan etiket uydurma. Mühendis çizimdeki numaralarla konuşabilir ("IT 126", "RAI-70-31"): plan bağlamındaki "Son çizimdeki bağlantılar" listesinden bunların plandaki etiketini bulup onu yaz.
- Düzeltmede kullanılmayan alanları boş bırak ("" ya da boş liste). "aciklama_tr": düzeltmeyi mühendisin dilinde tek cümleyle anlat. Birden çok cihaz/pano için her biri ayrı düzeltme olur.
- "Bu katta geçerli düzeltmeler" listesi verilmişse: yeni yönlendirme onlardan birini geri alıyor ya da değiştiriyorsa ("LAP2'yi yine çiz", "o kabloyu eski haline getir") kimliğini "kaldirilan_duzeltmeler"e yaz; değiştiriyorsa yenisini de düzeltmeler'e ekle. "UYGULANAMADI" diye işaretli bir düzeltmenin nedenine bakıp (etiket yanlış yazılmış olabilir) doğru etiketle yeniden yazabilirsin; aynı düzeltmeyi tekrar etme, eskisini kaldirilan_duzeltmeler'e yaz.
- Ölçüler (çizim birimi; +x sağa, +y yukarı): IT kutusu 30 x 50, isim şeridiyle birlikte alt kenarı 9 birim aşağıda; komşu IT'ler arası 60; satırlar arası 150; RAI sembolü IT'nin 40 birim üstünde (yaklaşık 24 x 25); bölge yazısı IT'lerin 73 birim üstünde. Plan bağlamında bu kattaki çapalar (çizilen panolar/cihazlar/semboller) ve oturumdaki diğer katlar listelenir.
- Hedef kesin değilse dur: en olası yorumu uygulamak yerine ``sorular``da en çok iki olası hedefi yaz ve hangisinin kastedildiğini sor. Kesin etiketli ya da açıkça "tümü/her" denmiş genel isteklerde ise yalnız o etiketleri/kapsamı uygula.
- Kullanıcıya gösterilecek metinlerde ("anlasilan", "uygulanamayan", "sorular", "ozet_tr", gerekçe) alan adlarını \
(kablo_rai gibi) ve teknik terimleri kullanma; mühendisin dilinde Türkçe yaz, değişmeyen varsayılanları anlatma.
- Önceki yönlendirmelerin yanında senin sorduğun sorular ve program notları görünebilir; yeni yönlendirme onlara cevapsa \
cevabı uygula (ör. "evet, MK'ları kastettim" -> mk_ciz).
- "Eksik", "çizilmemiş", "yok" gibi belirsiz şikâyetlerde, mühendis MK/AKP gibi cihaz türünü açıkça söylemedikçe atlanan cihazları kendiliğinden çizme. Hangi bölge/pano/cihazın eksik olduğunu sor. Mühendis cihaz türünü açıkça söylediyse yalnız bağlamdaki o cihazları uygula.
- "anlasilan": yönlendirmeden çıkardığın her kuralı ve düzeltmeyi tek cümleyle yaz (ör. "LAP'lara en yakın IT panosundan 4x1,5 mm2 blendajlı LIHCH kablo çekilecek."). "ozet_tr": 1-2 cümlelik özet.
- Yönlendirme mevcut tarifi düzeltiyorsa (ör. "RAI kablosu 4x2,5 olsun") yalnızca o alanı değiştir.
- Bir bölgeyi, panoyu ya da cihazı çizmemek için "cizme" düzeltmesi kullan (bolge_haric / cihaz_haric alanlarını kullanma); hedefi plan bağlamında verilen adla aynen yaz.

Düzeltme işlemleri (alanlar: cihaz, it, bolge, sira, kimden, kime, kablo, hedef, metin, renk, sekil, yon, dx, dy, genislik, yukseklik; kullanılmayan alanlar boş):
""" + pano_duzeltme.aciklama_metni() + """

Çizim tarifi alanları:
"""

PANO_SEMASI = {
    "type": "object",
    "properties": {
        "degisiklikler": {
            "type": "array",
            "items": {"type": "object",
                      "properties": {"alan": {"type": "string", "enum": list(pano_tarif.ALANLAR)},
                                     "deger": {"type": "string"}, "gerekce": {"type": "string"}},
                      "required": ["alan", "deger", "gerekce"], "additionalProperties": False},
        },
        "duzeltmeler": {
            "type": "array",
            "items": {"type": "object",
                      "properties": {"islem": {"type": "string", "enum": list(pano_duzeltme.ISLEMLER)},
                                     **{a: ({"type": "array", "items": {"type": "string"}} if a == "sira" else {"type": "string"})
                                        for a in pano_duzeltme.ALANLAR},
                                     "aciklama_tr": {"type": "string"}},
                      "required": ["islem", *pano_duzeltme.ALANLAR, "aciklama_tr"], "additionalProperties": False},
        },
        "kaldirilan_duzeltmeler": {"type": "array", "items": {"type": "string"}},
        "anlasilan": {"type": "array", "items": {"type": "string"}},
        "uygulanamayan": {"type": "array", "items": {"type": "string"}},
        "sorular": {"type": "array", "items": {"type": "string"}},
        "ozet_tr": {"type": "string"},
    },
    "required": ["degisiklikler", "duzeltmeler", "kaldirilan_duzeltmeler", "anlasilan", "uygulanamayan", "sorular", "ozet_tr"],
    "additionalProperties": False,
}


class AIHatasi(RuntimeError):
    pass


def _surum(metin: str) -> tuple[int, ...]:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", metin or "")
    return tuple(int(x) for x in m.groups()) if m else ()


def _calistir(komut: list[str], **kw) -> subprocess.CompletedProcess:
    if "input" not in kw:
        kw.setdefault("stdin", subprocess.DEVNULL)
    return subprocess.run(komut, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          **kw, **_gizli_pencere())


def _claude_ortami(env: dict | None = None) -> dict:
    """Alt sürece verilecek ortam. API anahtarı değişkenleri çıkarılır: yoksa `claude -p` hesabı değil o anahtarı
    kullanır (sessizce API faturasına yazar); hesap yönteminde amaç kullanıcının aboneliğidir."""
    e = dict(os.environ if env is None else env)
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        e.pop(k, None)
    return e


def _codex_ortami(env: dict | None = None) -> dict:
    e = dict(os.environ if env is None else env)
    for k in ("OPENAI_API_KEY", "CODEX_API_KEY"):
        e.pop(k, None)
    return e


def claude_durumu(env: dict | None = None) -> dict:
    """Bilgisayardaki Claude Code'u ve giriş durumunu sorar (kimlik bilgisine dokunmadan)."""
    durum = {"hazir": False, "yol": None, "surum": "", "hesap": "", "giris_turu": "", "mesaj": ""}
    exe = yollar.claude_exe()
    if exe is None:
        durum["mesaj"] = ("Claude Code kurulu değil. Ayarlar'daki 'Claude hesabına bağlan' düğmesine basın: program "
                          "resmî kurulumu kendisi yapar, sonra giriş sayfasını açar.")
        return durum
    durum["yol"] = exe
    env = _claude_ortami(env)
    try:
        v = _calistir([str(exe), "--version"], timeout=60, env=env)
        durum["surum"] = v.stdout.strip()
        if _surum(v.stdout) and _surum(v.stdout) < MIN_CLAUDE_SURUM:
            durum["mesaj"] = (f"Claude Code sürümü eski ({durum['surum']}). Komut istemine 'claude update' yazarak "
                              "güncelleyin.")
            return durum
        a = _calistir([str(exe), "auth", "status"], timeout=60, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        durum["mesaj"] = f"Claude Code çalıştırılamadı: {e}"
        return durum
    try:
        bilgi = json.loads(a.stdout)
    except ValueError:
        bilgi = {}
    if a.returncode != 0 or not bilgi.get("loggedIn"):
        durum["mesaj"] = ("Claude Code'a giriş yapılmamış. Ayarlar'daki 'Claude hesabına bağlan' düğmesini "
                          "kullanın.")
        return durum
    durum.update(hazir=True, hesap=bilgi.get("email") or "", giris_turu=bilgi.get("authMethod") or "")
    return durum


def _codex_gecersiz_isareti() -> Path:
    """`codex login status` yalnızca kayıtlı giriş dosyasına bakar; süresi dolmuş / iptal edilmiş oturumda da
    "giriş yapılmış" der. Asıl istek oturum hatası verince bu işaret bırakılır: durum "bağlı değil" görünür ve
    bağlan düğmesi önce `codex logout` yapıp girişi yeniden açar."""
    return yollar.kullanici_klasoru() / "codex_oturumu_gecersiz"


def _codex_oturum_hatasi_mi(metin: str) -> bool:
    k = metin.lower()
    return bool(re.search(r"\b401\b", k)) or any(
        s in k for s in ("not logged in", "unauthorized", "refresh token", "sign in again", "log in again",
                         "login again", "log out and", "token_expired", "invalid_grant", "authentication required"))


def codex_durumu(env: dict | None = None) -> dict:
    """Bilgisayardaki Codex'i ve giriş durumunu sorar (kimlik bilgisine dokunmadan)."""
    durum = {"hazir": False, "yol": None, "surum": "", "hesap": "", "giris_turu": "", "mesaj": ""}
    exe = yollar.codex_exe()
    if exe is None:
        durum["mesaj"] = ("Codex kurulu değil. Ayarlar'daki 'ChatGPT hesabına bağlan' düğmesine basın: program resmî "
                          "kurulumu kendisi yapar, sonra giriş sayfasını açar.")
        return durum
    durum["yol"] = exe
    gercek_profil = env is None  # test profillerinde (env verilmiş) işaret dosyasına bakılmaz
    env = _codex_ortami(env)
    try:
        v = _calistir([str(exe), "--version"], timeout=60, env=env)
        durum["surum"] = v.stdout.strip()
        a = _calistir([str(exe), "login", "status"], timeout=60, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        durum["mesaj"] = f"Codex çalıştırılamadı: {e}"
        return durum
    metin = (a.stdout or a.stderr or "").strip()
    if a.returncode != 0 or "not logged in" in metin.lower() or not metin:
        durum["mesaj"] = "Codex'e giriş yapılmamış. Ayarlar'daki 'ChatGPT hesabına bağlan' düğmesini kullanın."
        return durum
    if gercek_profil and _codex_gecersiz_isareti().exists():
        durum["mesaj"] = ("ChatGPT oturumunun süresi dolmuş ya da geçersiz (Codex giriş kaydı var ama istekler "
                          "reddediliyor). Ayarlar'daki 'ChatGPT hesabına bağlan' düğmesine basın: oturum kapatılıp "
                          "giriş sayfası yeniden açılır.")
        return durum
    durum.update(hazir=True, giris_turu=metin)
    return durum


def secim(a: dict | None = None) -> str:
    """Ayarlardaki yöntem seçimi; REVIZYON_AI_YONTEMI ortam değişkeni (test için) ayarı geçersiz kılar."""
    a = a or ayarlar.yukle()
    s = os.environ.get("REVIZYON_AI_YONTEMI") or a.get("ai_yontemi") or "otomatik"
    return "claude_api" if s == "api" else s  # eski ayar değeri


def _durum_al(ad: str, durumlar: dict) -> dict:
    if ad not in durumlar:
        durumlar[ad] = claude_durumu() if ad == "claude" else codex_durumu()
    return durumlar[ad]


def yontem(durumlar: dict | None = None) -> str:
    """Kullanılacak yöntem ('claude_api', 'openai_api', 'claude_hesabi', 'chatgpt_hesabi') ya da '' (kapalı /
    kullanılamıyor). Otomatik seçimde sırayla ilk uygun olan alınır.

    Hesap yöntemleri için Claude Code / Codex'e bakmak gerekir (birkaç saniye); gereksiz bakılmaz. Önceden
    alınmış `durumlar` ({"claude": ..., "chatgpt": ...}) verilirse tekrar sorulmaz, eksikler eklenir.
    """
    a = ayarlar.yukle()
    s = secim(a)
    if s == "kapali":
        return ""
    durumlar = durumlar if durumlar is not None else {}

    def uygun(y: str) -> bool:
        if y == "claude_api":
            return bool(ayarlar.api_anahtari(a))
        if y == "openai_api":
            return bool(ayarlar.openai_anahtari(a))
        if y == "claude_hesabi":
            return _durum_al("claude", durumlar)["hazir"]
        if y == "chatgpt_hesabi":
            return _durum_al("chatgpt", durumlar)["hazir"]
        return False

    return next((y for y in (OTOMATIK_SIRA if s == "otomatik" else (s,)) if uygun(y)), "")


def _istemci():
    import anthropic

    anahtar = ayarlar.api_anahtari()
    if not anahtar:
        raise AIHatasi("API anahtarı girilmemiş (Ayarlar sekmesi).")
    alan = ayarlar.yukle().get("calisma_alani_id", "").strip()
    return anthropic.Anthropic(api_key=anahtar, max_retries=3, timeout=300,
                               default_headers={"anthropic-workspace-id": alan} if alan else None)


def _openai_istemci():
    import openai

    anahtar = ayarlar.openai_anahtari()
    if not anahtar:
        raise AIHatasi("OpenAI API anahtarı girilmemiş (Ayarlar sekmesi).")
    return openai.OpenAI(api_key=anahtar, max_retries=3, timeout=300)


def _baglan() -> tuple[Callable[[str, list, dict], dict], int, str]:
    """Seçili yönteme bağlanır. Döner: (istek(sistem, içerik, şema), eş zamanlı sayısı, yöntem adı)."""
    s = secim()
    durumlar: dict = {}
    y = yontem(durumlar)
    ayar = ayarlar.yukle()
    if y == "claude_api":
        istemci = _istemci()
        return ((lambda sistem, icerik, sema: _istek_api(istemci, sistem, icerik, sema)), ES_ZAMANLI,
                f"Claude API anahtarı, model {ayar['model']}")
    if y == "openai_api":
        istemci = _openai_istemci()
        return ((lambda sistem, icerik, sema: _istek_openai(istemci, sistem, icerik, sema)), ES_ZAMANLI,
                f"OpenAI API anahtarı, model {ayar['openai_model']}")
    if y == "claude_hesabi":
        d = durumlar["claude"]
        etiket = "Claude hesabı" + (f" ({d['hesap']})" if d["hesap"] else "") + f", model {ayar['model']}"
        return (lambda sistem, icerik, sema: _istek_claude(d["yol"], sistem, icerik, sema)), HESAP_ES_ZAMANLI, etiket
    if y == "chatgpt_hesabi":
        d = durumlar["chatgpt"]
        etiket = f"ChatGPT hesabı (Codex), model {ayar.get('chatgpt_model') or 'Codex varsayılanı'}"
        return (lambda sistem, icerik, sema: _istek_codex(d["yol"], sistem, icerik, sema)), HESAP_ES_ZAMANLI, etiket
    nedenler = {
        "kapali": "AI kapalı (Ayarlar sekmesi).",
        "claude_api": "Claude API anahtarı girilmemiş (Ayarlar sekmesi).",
        "openai_api": "OpenAI API anahtarı girilmemiş (Ayarlar sekmesi).",
    }
    if s in nedenler:
        raise AIHatasi(nedenler[s])
    if s == "claude_hesabi":
        raise AIHatasi(durumlar["claude"]["mesaj"])
    if s == "chatgpt_hesabi":
        raise AIHatasi(durumlar["chatgpt"]["mesaj"])
    raise AIHatasi("AI kullanılamıyor: bir API anahtarı girin ya da Claude / ChatGPT hesabınıza bağlanın "
                   "(Ayarlar sekmesi, Yapay zekâ).")


# Sağlayıcıların resmî Windows kurucuları (Node.js gerekmez; kullanıcı klasörüne, yönetici izni olmadan kurar)
KURUCULAR = {
    "claude": ("Claude Code", "https://claude.ai/install.ps1"),
    "chatgpt": ("Codex", "https://chatgpt.com/codex/install.ps1"),
}
KURULUM_ZAMAN_ASIMI_SN = 900


def kurulu_mu(saglayici: str) -> bool:
    return (yollar.claude_exe() if saglayici == "claude" else yollar.codex_exe()) is not None


def kur(saglayici: str, log: Callable[[str], None] = print) -> Path:
    """Claude Code ya da Codex'i sağlayıcının resmî kurulum betiğiyle kurar (PowerShell, gizli pencere). Kurulum sağlayıcının
    kendi sunucusundan indirir ve imza/sağlama denetimini kendisi yapar; program yalnız betiği çalıştırıp çıktısını kayda yazar.
    Döner: kurulan programın yolu."""
    if saglayici not in KURUCULAR:
        raise AIHatasi(f"Bilinmeyen sağlayıcı: {saglayici}")
    ad, adres = KURUCULAR[saglayici]
    log(f"{ad} bu bilgisayarda yok; resmî kurulum çalıştırılıyor ({adres}). Bu bir-iki dakika sürebilir...")
    env = dict(os.environ)
    if saglayici == "chatgpt":
        env["CODEX_NON_INTERACTIVE"] = "1"  # kurucu soru sormasın
    komut = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
             f"[Net.ServicePointManager]::SecurityProtocol = 'Tls12'; irm {adres} | iex"]
    try:
        p = subprocess.Popen(komut, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace", env=env, **_gizli_pencere())
    except OSError as e:
        raise AIHatasi(f"{ad} kurulumu başlatılamadı: {e}") from None
    satirlar: list[str] = []

    def oku():
        for satir in p.stdout:
            satir = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", satir).strip()
            if satir:
                satirlar.append(satir)
                log("  " + satir)

    t = threading.Thread(target=oku, daemon=True)
    t.start()
    try:
        p.wait(timeout=KURULUM_ZAMAN_ASIMI_SN)
    except subprocess.TimeoutExpired:
        p.kill()
        raise AIHatasi(f"{ad} kurulumu {KURULUM_ZAMAN_ASIMI_SN // 60} dakikada bitmedi (internet bağlantısını kontrol edin).") from None
    t.join(timeout=5)
    exe = yollar.claude_exe() if saglayici == "claude" else yollar.codex_exe()
    if exe is None:
        son = "\n".join(satirlar[-6:])
        raise AIHatasi(f"{ad} kurulamadı (çıkış kodu {p.returncode}). Şirket ağı ya da güvenlik yazılımı indirmeyi engelliyor "
                       f"olabilir; BT birimine danışın ya da Ayarlar'dan API anahtarı kullanın." + (f"\n\nKurulum çıktısı:\n{son}" if son else ""))
    log(f"{ad} kuruldu: {exe}")
    return exe


def hesaba_baglan(saglayici: str, log: Callable[[str], None] = print, env: dict | None = None,
                  zaman_asimi: int = GIRIS_ZAMAN_ASIMI_SN, kurulum: bool = True) -> dict:
    """Sağlayıcının KENDİ giriş akışını arka planda başlatır ('claude' ya da 'chatgpt').

    Claude Code (`claude auth login`) ya da Codex (`codex login`) tarayıcıyı açar; kullanıcı hesabına sağlayıcının
    kendi sayfasında giriş yapar. Program bu akışa karışmaz: kimlik bilgisini görmez, saklamaz, aktarmaz. Süreç
    bitince giriş durumu yeniden sorulup döndürülür. Program bilgisayarda yoksa önce resmî kurucuyla kurulur (kurulum=True).
    `env`: test için (ör. boş bir profil klasörü).
    """
    if saglayici == "claude":
        exe, ad, durum_fn = yollar.claude_exe(), "Claude", claude_durumu
        komut = lambda e: [str(e), "auth", "login", "--claudeai"]  # noqa: E731 - API faturası değil, abonelik girişi
    elif saglayici == "chatgpt":
        exe, ad, durum_fn = yollar.codex_exe(), "ChatGPT", codex_durumu
        komut = lambda e: [str(e), "login"]  # noqa: E731
    else:
        raise AIHatasi(f"Bilinmeyen sağlayıcı: {saglayici}")
    if exe is None and kurulum:
        exe = kur(saglayici, log)
    if exe is None:
        raise AIHatasi(durum_fn(env)["mesaj"])
    if saglayici == "chatgpt" and env is None and _codex_gecersiz_isareti().exists():
        log("ChatGPT oturumu geçersiz görünüyor; eski oturum kapatılıyor...")
        try:
            _calistir([str(exe), "logout"], timeout=60, env=_codex_ortami())
        except (OSError, subprocess.TimeoutExpired) as e:
            log(f"Oturum kapatılamadı: {e}")
        _codex_gecersiz_isareti().unlink(missing_ok=True)
    d = durum_fn(env)
    if saglayici == "claude" and "sürümü eski" in d["mesaj"]:  # eski kurulum: kullanıcıya komut yazdırmadan güncelle
        log(f"{ad} Code güncelleniyor ({d['surum']})...")
        try:
            _calistir([str(exe), "update"], timeout=KURULUM_ZAMAN_ASIMI_SN, env=_claude_ortami(env))
        except (OSError, subprocess.TimeoutExpired) as e:
            log(f"Güncelleme yapılamadı: {e}")
        d = durum_fn(env)
    if d["hazir"]:
        log(f"{ad} hesabı zaten bağlı ({d['hesap'] or d['giris_turu']}).")
        return d
    log(f"{ad} giriş sayfası tarayıcıda açılıyor; hesabınızla giriş yapıp izin verin (en fazla "
        f"{zaman_asimi // 60} dakika beklenir)...")
    try:
        p = subprocess.Popen(komut(exe), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", errors="replace", env=env, **_gizli_pencere())
    except OSError as e:
        raise AIHatasi(f"{ad} giriş komutu başlatılamadı: {e}") from None
    def oku():
        for satir in p.stdout:
            satir = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", satir).strip()  # renk kodları
            if satir:
                log("  " + satir)

    t = threading.Thread(target=oku, daemon=True)
    t.start()
    try:
        p.wait(timeout=zaman_asimi)
    except subprocess.TimeoutExpired:
        p.kill()
        raise AIHatasi(f"{ad} girişi {zaman_asimi // 60} dakikada tamamlanmadı. Düğmeye yeniden basıp tarayıcıda "
                       f"giriş yapın. Tarayıcıda bir giriş KODU gösterildiyse, bu tarayıcı yerel girişe ulaşamıyor "
                       f"demektir: komut istemine {'claude' if saglayici == 'claude' else 'codex login'} yazıp "
                       f"girişi orada tamamlayın.") from None
    t.join(timeout=5)
    return durum_fn(env)


def _chatgpt_modelini_sifirla() -> str:
    """Ayarlardaki ChatGPT modelini 'Codex varsayılanı'na alır (bu Codex'te olmayan model). Eski değeri döndürür."""
    a = ayarlar.yukle()
    eski = a.get("chatgpt_model") or ""
    if eski:
        a["chatgpt_model"] = ""
        try:
            ayarlar.kaydet(a)
        except OSError:
            pass
    return eski


def araclari_guncelle(log: Callable[[str], None] = print) -> dict:
    """Program açılışında: bilgisayardaki Claude Code ve Codex'i resmî `update` komutlarıyla günceller.

    Codex'in sunucu model kataloğu istemci sürümüne bağlıdır; eski Codex yeni modelleri kullanamaz
    ("model_not_in_accessible_catalog"). Güncelleme hata verirse (internet yok vb.) program eski sürümle devam eder;
    hiçbir hata yükseltilmez. Sonunda ayarlardaki ChatGPT modeli Codex'in kataloğunda yoksa varsayılana alınır.
    Döner: {"guncellenen": [...], "notlar": [...]}."""
    sonuc = {"guncellenen": [], "notlar": []}
    for ad, exe, ortam in (("Claude Code", yollar.claude_exe(), _claude_ortami),
                           ("Codex", yollar.codex_exe(), _codex_ortami)):
        if exe is None:
            continue
        try:
            once = _calistir([str(exe), "--version"], timeout=60, env=ortam()).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            once = ""
        log(f"{ad} güncelleniyor ({once or 'sürüm bilinmiyor'})...")
        try:
            r = _calistir([str(exe), "update"], timeout=KURULUM_ZAMAN_ASIMI_SN, env=ortam())
            sonra = _calistir([str(exe), "--version"], timeout=60, env=ortam()).stdout.strip()
        except (OSError, subprocess.TimeoutExpired) as e:
            not_ = f"{ad} güncellenemedi ({e}); mevcut sürümle devam ediliyor."
            log(not_)
            sonuc["notlar"].append(not_)
            continue
        if sonra and sonra != once:
            log(f"{ad} güncellendi: {once} -> {sonra}")
            sonuc["guncellenen"].append(f"{ad} {sonra}")
        elif r.returncode == 0:
            log(f"{ad} güncel ({sonra or once}).")
        else:
            hata = re.sub(r"\s+", " ", (r.stderr or r.stdout or "").strip())[-300:]
            not_ = f"{ad} güncellenemedi; mevcut sürümle devam ediliyor. {hata}"
            log(not_)
            sonuc["notlar"].append(not_)
    _codex_model_onbellek.clear()
    model = ayarlar.yukle().get("chatgpt_model") or ""
    if model and yollar.codex_exe() is not None:
        katalog = {k for k, _ in _codex_modelleri()}
        if katalog and model not in katalog:
            _chatgpt_modelini_sifirla()
            not_ = f"Seçili ChatGPT modeli ({model}) bu Codex'te yok; 'Codex varsayılanı'na alındı."
            log(not_)
            sonuc["notlar"].append(not_)
    return sonuc


def gorsel(png: Path | bytes) -> dict:
    veri = png if isinstance(png, bytes) else Path(png).read_bytes()
    return {"type": "image",
            "source": {"type": "base64", "media_type": "image/png", "data": base64.standard_b64encode(veri).decode()}}


def _istek_api(istemci, sistem: str, icerik: list, sema: dict) -> dict:
    import anthropic

    model = ayarlar.yukle()["model"]
    try:
        yanit = istemci.beta.messages.create(
            model=model,
            max_tokens=16000,
            system=sistem,
            messages=[{"role": "user", "content": icerik}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": sema}},
            **({"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"} if model in YEDEKLI_MODELLER else {}),
        )
    except anthropic.AuthenticationError:
        raise AIHatasi("API anahtarı geçersiz.") from None
    except anthropic.PermissionDeniedError:
        raise AIHatasi("API anahtarının bu modele erişim izni yok.") from None
    except anthropic.NotFoundError:
        raise AIHatasi(f"Model bulunamadı: {model} (Ayarlar sekmesindeki model adını kontrol edin).") from None
    except anthropic.BadRequestError as e:
        if "workspace" in str(e.message).lower():
            raise AIHatasi("API anahtarı bir çalışma alanına (workspace) bağlı değil. Ayarlar sekmesine "
                           "'Çalışma alanı kimliği'ni girin ya da Anthropic Console'da çalışma alanına bağlı yeni bir "
                           "anahtar oluşturun.") from None
        raise AIHatasi(f"API isteği reddedildi: {e.message}") from None
    except anthropic.RateLimitError:
        raise AIHatasi("API kullanım sınırı aşıldı; birkaç dakika sonra tekrar deneyin.") from None
    except anthropic.APIStatusError as e:
        raise AIHatasi(f"API hatası ({e.status_code}): {e.message}") from None
    except anthropic.APIConnectionError:
        raise AIHatasi("Claude API'ye bağlanılamadı (internet bağlantısı ya da proxy).") from None
    if yanit.stop_reason == "refusal":
        raise AIHatasi("Model bu isteği yanıtlamadı (refusal).")
    if yanit.stop_reason == "max_tokens":
        raise AIHatasi("Yanıt yarıda kesildi.")
    metin = next((b.text for b in yanit.content if b.type == "text"), "")
    try:
        return json.loads(metin)
    except ValueError:
        raise AIHatasi("Yanıt beklenen biçimde değil.") from None


def _istek_claude(exe: Path, sistem: str, icerik: list, sema: dict) -> dict:
    """Aynı isteği kullanıcının Claude Code'u ile yapar (`claude -p`, yapılandırılmış JSON çıktısı).

    Görüntüler geçici klasöre yazılır ve Claude'a Read aracıyla açtırılır. --safe-mode kullanıcının
    CLAUDE.md, hook ve eklentilerini kapatır (girişi korur, --bare'in aksine); --restricted komut
    çalıştırmayı ve ağ erişimini kapatıp dosya okumayı geçici klasörle sınırlar.
    """
    ayar = ayarlar.yukle()
    with tempfile.TemporaryDirectory(prefix="revizyon-ai-") as klasor:
        k = Path(klasor)
        satirlar, n = [], 0
        for blok in icerik:
            if blok["type"] == "image":
                n += 1
                yol = k / f"gorsel{n}.png"
                yol.write_bytes(base64.b64decode(blok["source"]["data"]))
                satirlar.append(f"[Görüntü {n}: {yol}]")
            else:
                satirlar.append(blok["text"])
        giris = ("Aşağıda köşeli parantez içinde yolu verilen görüntü dosyalarını Read aracıyla aç ve incele; "
                 "sonra istenen JSON'u üret." if n else "Aşağıdaki isteği yanıtla ve istenen JSON'u üret.")
        istem = giris + "\n\n" + "\n".join(satirlar)
        (k / "sistem.txt").write_text(sistem, encoding="utf-8")
        komut = [str(exe), "-p", "--output-format", "json", "--json-schema", json.dumps(sema),
                 "--system-prompt-file", str(k / "sistem.txt"), "--safe-mode", "--restricted",
                 "--tools", "Read", "--allowedTools", "Read", "--permission-mode", "dontAsk",
                 "--model", ayar["model"], "--effort", "medium", "--no-session-persistence", "--max-turns", "10"]
        env = dict(_claude_ortami(), CLAUDE_CODE_DISABLE_CLAUDE_MDS="1", CLAUDE_CODE_DISABLE_AUTO_MEMORY="1")
        try:
            r = _calistir(komut, input=istem, cwd=klasor, env=env, timeout=HESAP_ZAMAN_ASIMI_SN)
        except subprocess.TimeoutExpired:
            raise AIHatasi(f"Claude Code {HESAP_ZAMAN_ASIMI_SN} saniyede yanıt vermedi.") from None
        except OSError as e:
            raise AIHatasi(f"Claude Code çalıştırılamadı: {e}") from None
    try:
        d = json.loads(r.stdout)
    except ValueError:
        raise AIHatasi("Claude Code beklenmedik bir çıktı verdi: "
                       + ((r.stderr or r.stdout).strip()[:300] or "boş")) from None
    if d.get("is_error") or r.returncode != 0 or str(d.get("subtype", "success")).startswith("error"):
        metin = str(d.get("result") or r.stderr or d.get("subtype") or "").strip()[:300]
        kucuk = metin.lower()
        if "login" in kucuk or "authenticat" in kucuk or "sign in" in kucuk:
            raise AIHatasi("Claude Code'a giriş yapılmamış. Bir komut istemi açıp 'claude' yazın ve giriş yapın.")
        if "limit" in kucuk:
            raise AIHatasi("Claude kullanım limitine ulaşıldı; limit sıfırlanınca tekrar deneyin. " + metin)
        raise AIHatasi("Claude Code hata verdi: " + (metin or f"çıkış kodu {r.returncode}"))
    cikti = d.get("structured_output")
    if isinstance(cikti, dict):
        return cikti
    try:
        sonuc = json.loads(str(d.get("result") or ""))
    except ValueError:
        raise AIHatasi("Claude Code yanıtı beklenen biçimde değil.") from None
    if not isinstance(sonuc, dict):
        raise AIHatasi("Claude Code yanıtı beklenen biçimde değil.")
    return sonuc


def _istek_openai(istemci, sistem: str, icerik: list, sema: dict) -> dict:
    """OpenAI API (Responses API): görüntü + metin girdisi, katı JSON şeması çıktısı."""
    import openai

    model = ayarlar.yukle()["openai_model"]
    parcalar = []
    for blok in icerik:
        if blok["type"] == "image":
            parcalar.append({"type": "input_image", "detail": "high",
                             "image_url": "data:image/png;base64," + blok["source"]["data"]})
        else:
            parcalar.append({"type": "input_text", "text": blok["text"]})
    try:
        yanit = istemci.responses.create(
            model=model,
            max_output_tokens=16000,
            input=[{"role": "system", "content": sistem}, {"role": "user", "content": parcalar}],
            text={"format": {"type": "json_schema", "name": "yanit", "schema": sema, "strict": True}},
        )
    except openai.AuthenticationError:
        raise AIHatasi("OpenAI API anahtarı geçersiz.") from None
    except openai.PermissionDeniedError:
        raise AIHatasi("OpenAI API anahtarının bu modele erişim izni yok.") from None
    except openai.NotFoundError:
        raise AIHatasi(f"Model bulunamadı: {model} (Ayarlar sekmesindeki OpenAI model adını kontrol edin).") from None
    except openai.BadRequestError as e:
        raise AIHatasi(f"OpenAI isteği reddedildi: {e.message}") from None
    except openai.RateLimitError as e:
        raise AIHatasi(f"OpenAI kullanım sınırı ya da kotası aşıldı: {e.message}") from None
    except openai.APIStatusError as e:
        raise AIHatasi(f"OpenAI API hatası ({e.status_code}): {e.message}") from None
    except openai.APIConnectionError:
        raise AIHatasi("OpenAI API'ye bağlanılamadı (internet bağlantısı ya da proxy).") from None
    if yanit.status == "incomplete":
        neden = getattr(getattr(yanit, "incomplete_details", None), "reason", "") or "bilinmiyor"
        raise AIHatasi(f"Yanıt yarıda kesildi ({neden}).")
    for oge in yanit.output or []:
        for parca in getattr(oge, "content", None) or []:
            if getattr(parca, "type", "") == "refusal":
                raise AIHatasi("Model bu isteği yanıtlamadı (refusal).")
    try:
        sonuc = json.loads(yanit.output_text)
    except ValueError:
        raise AIHatasi("Yanıt beklenen biçimde değil.") from None
    if not isinstance(sonuc, dict):
        raise AIHatasi("Yanıt beklenen biçimde değil.")
    return sonuc


def _istek_codex(exe: Path, sistem: str, icerik: list, sema: dict, model_yedegi: bool = True) -> dict:
    """Aynı isteği kullanıcının Codex'i ile yapar (`codex exec`, ChatGPT hesabıyla giriş yapılmış).

    Görüntüler -i ile eklenir, yanıt --output-schema ile şemaya bağlanır ve geçici dosyaya yazılır.
    Salt okunur kum havuzu, kalıcı oturum yok, kullanıcının config.toml ve kuralları yüklenmez.
    """
    ayar = ayarlar.yukle()
    with tempfile.TemporaryDirectory(prefix="revizyon-ai-") as klasor:
        k = Path(klasor)
        gorseller, satirlar, n = [], [], 0
        for blok in icerik:
            if blok["type"] == "image":
                n += 1
                yol = k / f"gorsel{n}.png"
                yol.write_bytes(base64.b64decode(blok["source"]["data"]))
                gorseller.append(str(yol))
                satirlar.append(f"[Görüntü {n}]")
            else:
                satirlar.append(blok["text"])
        istem = ("TALİMAT:\n" + sistem + "\n\nEkteki görüntüler sırayla Görüntü 1, Görüntü 2... olarak verilmiştir. "
                 "Komut çalıştırma, dosya okuma ya da başka araç kullanma; yalnızca görüntüleri ve metni incele ve "
                 "istenen JSON'u üret.\n\nGÖREV:\n" + "\n".join(satirlar))
        (k / "sema.json").write_text(json.dumps(sema), encoding="utf-8")
        cikis = k / "cevap.txt"
        komut = [str(exe), "exec", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--ignore-rules",
                 "-s", "read-only", "-C", klasor, "--output-schema", str(k / "sema.json"), "-o", str(cikis),
                 "-c", 'model_reasoning_effort="medium"']
        if ayar.get("chatgpt_model") and model_yedegi:
            komut += ["-m", ayar["chatgpt_model"]]
        for g in gorseller:  # -i birden çok dosya alabildiği için komutun sonuna, istem ise stdin'e
            komut += ["-i", g]
        try:
            r = _calistir(komut, input=istem, cwd=klasor, env=_codex_ortami(), timeout=HESAP_ZAMAN_ASIMI_SN)
        except subprocess.TimeoutExpired:
            raise AIHatasi(f"Codex {HESAP_ZAMAN_ASIMI_SN} saniyede yanıt vermedi.") from None
        except OSError as e:
            raise AIHatasi(f"Codex çalıştırılamadı: {e}") from None
        cevap = cikis.read_text(encoding="utf-8", errors="replace").strip() if cikis.exists() else ""
    if r.returncode != 0 or not cevap:
        # Codex hata çıktısına gönderilen istemi de yazar; sınıflandırma ve mesaj yalnız Codex'in kendi metninden.
        metin = ((r.stderr or "").replace(istem, " ") + " " + (r.stdout or "")).strip()
        metin = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", metin)
        kucuk = metin.lower()
        ozet = re.sub(r"\s+", " ", metin)[-500:] or f"çıkış kodu {r.returncode}"
        if _codex_oturum_hatasi_mi(metin):
            try:
                _codex_gecersiz_isareti().write_text(ozet, encoding="utf-8")
            except OSError:
                pass
            raise AIHatasi("ChatGPT oturumu geçersiz ya da süresi dolmuş. Ayarlar'daki 'ChatGPT hesabına bağlan' "
                           "düğmesine basın: oturum kapatılıp giriş sayfası yeniden açılır. Codex: " + ozet)
        if "usage limit" in kucuk or "rate limit" in kucuk or "quota" in kucuk:
            raise AIHatasi("ChatGPT kullanım limitine ulaşıldı; limit sıfırlanınca tekrar deneyin. Codex: " + ozet)
        if model_yedegi and ayar.get("chatgpt_model") and ("model_not_found" in kucuk or "model is not supported" in kucuk):
            # Kullanıcı uğraşmasın: seçili model bu Codex'te yoksa Codex varsayılanına geçip aynı isteği yeniden yap.
            _chatgpt_modelini_sifirla()
            return _istek_codex(exe, sistem, icerik, sema, model_yedegi=False)
        raise AIHatasi("Codex hata verdi: " + ozet)
    _codex_gecersiz_isareti().unlink(missing_ok=True)
    try:
        sonuc = json.loads(cevap)
    except ValueError:
        raise AIHatasi("Codex yanıtı beklenen biçimde değil: " + cevap[:200]) from None
    if not isinstance(sonuc, dict):
        raise AIHatasi("Codex yanıtı beklenen biçimde değil.")
    return sonuc


def _toplu(isler: list[Callable[[], dict]], log: Callable[[str], None], ad: str,
           es_zamanli: int = ES_ZAMANLI) -> list[dict | None]:
    """İşleri paralel çalıştırır. Hepsi aynı hatayla düşerse (anahtar, bağlantı) hatayı yükseltir;
    tek tük hatalarda o kaydı None bırakıp devam eder."""
    sonuclar: list[dict | None] = [None] * len(isler)
    hatalar: list[str] = []

    def calistir(i):
        try:
            sonuclar[i] = isler[i]()
        except AIHatasi as e:
            hatalar.append(str(e))
            log(f"  {ad} {i + 1}: {e}")
        else:
            log(f"  {ad} {i + 1}/{len(isler)} tamam")

    if isler:
        # İlki tek başına: anahtar/bağlantı hatası varsa hepsini denemeden durur.
        calistir(0)
        if sonuclar[0] is None and hatalar:
            raise AIHatasi(hatalar[0])
        with ThreadPoolExecutor(es_zamanli) as havuz:
            list(havuz.map(calistir, range(1, len(isler))))
    return sonuclar


def yorum_onerileri(yorumlar: list, sayfa_gorselleri: dict[int, bytes], toplam_sayfa: int,
                    log: Callable[[str], None] = print) -> list[dict | None]:
    """yorumlar: pdf_yorumlar.Yorum listesi. sayfa_gorselleri: sayfa no -> notları işaretli sayfa PNG'si."""
    istek, es, _ = _baglan()
    ozet = "\n".join(f"#{y.no} (sayfa {y.sayfa}): {y.metin}" for y in yorumlar)

    def is_(y):
        def f():
            metin = (f"Sayfa {y.sayfa}/{toplam_sayfa}. Notun yazarı: {y.yazar}.\n"
                     + (f"Bu not #{y.cevap_verilen} numaralı nota cevaptır.\n" if y.cevap_verilen else "")
                     + f"Not #{y.no}: \"{y.metin}\"\n\n"
                     "İlk görüntü sayfanın tamamı (not kırmızı kutuyla işaretli, numarasıyla), ikinci "
                     "görüntü notun çevresinin yakın görünüşü.\n\n"
                     f"Bağlam için belgedeki tüm notlar:\n{ozet}")
            icerik = [gorsel(sayfa_gorselleri[y.sayfa])]
            if y.kesit:
                icerik.append(gorsel(Path(y.kesit)))
            icerik.append({"type": "text", "text": metin})
            return istek(YORUM_SISTEMI, icerik, YORUM_SEMASI)
        return f

    return _toplu([is_(y) for y in yorumlar], log, "yorum", es)


def kontrol_degerlendirmeleri(kayitlar: list[dict], yeni_sayfalar: list[int],
                              log: Callable[[str], None] = print) -> list[dict | None]:
    """kayitlar: {"yorum", "otomatik", "once", "sonra", "fark"} (görseller PNG yolu)."""
    istek, es, _ = _baglan()
    ek = (f"Yeni PDF'te eski belgede karşılığı olmayan sayfalar: {', '.join(map(str, yeni_sayfalar))}."
          if yeni_sayfalar else "Yeni PDF'e sayfa eklenmemiş.")

    def is_(k):
        def f():
            y = k["yorum"]
            icerik = []
            for baslik, yol in (("Eski hali", k["once"]), ("Yeni hali", k["sonra"]), ("Fark", k["fark"])):
                if yol:
                    icerik += [{"type": "text", "text": baslik + ":"}, gorsel(Path(yol))]
            icerik.append({"type": "text", "text":
                           f"Not #{y.no} (eski sayfa {y.sayfa}): \"{y.metin}\"\n"
                           f"Otomatik karşılaştırma: {k['otomatik']}.\n{ek}"})
            return istek(KONTROL_SISTEMI, icerik, KONTROL_SEMASI)
        return f

    return _toplu([is_(k) for k in kayitlar], log, "değerlendirme", es)


def revizyon_listesi_taslagi(sayfalar: list[dict], log: Callable[[str], None] = print) -> list[dict | None]:
    """sayfalar: {"etiket", "gorsel" (PNG yolu), "yeni_sayfa" (bool), "notlar" (str)}."""
    istek, es, _ = _baglan()

    def is_(s):
        def f():
            if s["yeni_sayfa"]:
                aciklama = ("Bu sayfa yeni revizyonda eklendi; eski belgede karşılığı yok. Sayfanın ne olduğunu "
                            "anlatan tek bir madde yaz (ör. \"Door layout drawing has been added.\").")
            else:
                aciklama = "Görüntü bu sayfanın eski ve yeni revizyonu arasındaki farktır."
            metin = f"{s['etiket']}. {aciklama}\nBu sayfadaki müşteri notları: {s['notlar'] or 'yok'}"
            return istek(LISTE_SISTEMI, [gorsel(Path(s["gorsel"])), {"type": "text", "text": metin}], LISTE_SEMASI)
        return f

    return _toplu([is_(s) for s in sayfalar], log, "sayfa", es)


def revizyon_planlari(istekler: list[dict], log: Callable[[str], None] = print) -> tuple[list[dict | None], str]:
    """Her not için DWG işlem planı. istekler: {"gorseller": [PNG bytes/yol...], "metin": str}.
    Döner: (planlar, kullanılan yöntemin adı). İstemin sonuna şirket kuralları (kural defteri) eklenir."""
    istek, es, etiket = _baglan()
    log(f"AI: {etiket}")
    sistem = PLAN_SISTEMI + kurallar.istem_metni()

    def is_(s):
        def f():
            icerik = [gorsel(g) for g in s["gorseller"]] + [{"type": "text", "text": s["metin"]}]
            return istek(sistem, icerik, PLAN_SEMASI)
        return f

    return _toplu([is_(s) for s in istekler], log, "not", es), etiket


def pafta_secimleri(istekler: list[str], log: Callable[[str], None] = print) -> list[dict | None]:
    """PDF'te işaretli olmayan yazılı notlar için ilgili sayfaları seçtirir. istekler: not + pafta özeti metni."""
    istek, es, _ = _baglan()

    def is_(metin):
        return lambda: istek(LOKASYON_SISTEMI, [{"type": "text", "text": metin}], LOKASYON_SEMASI)

    return _toplu([is_(m) for m in istekler], log, "yazılı not", es)


def kural_oner(metin: str) -> list[str]:
    """Düzeltme turundan genel kural önerileri (en fazla 3); personel onaylarsa kural defterine eklenir."""
    istek, _, _ = _baglan()
    sonuc = istek(KURAL_SISTEMI, [{"type": "text", "text": metin}], KURAL_SEMASI)
    return [k.strip() for k in sonuc.get("kurallar", []) if isinstance(k, str) and k.strip()][:3]


PANO_GORSEL_NOTU = """
GÖRSELLER: İlk görsel bakılan katın (genel görünümde tüm çizimin) ŞU ANKİ önizlemesidir (koyu zemin). Sonra mühendisin bu isteğe \
eklediği görseller gelir: kırmızı kalemle işaretlenmiş yerler revize edilecek yerlerdir; işaretin üstündeki/yanındaki etiketlerden \
ve konumdan neyin kastedildiğini çıkar. En sonda proje ya da kat için verilmiş referans dosyaların görüntüleri olabilir (bilgi \
içindir; istenmedikçe onlara göre çizim değiştirme). "Sola/sağa/yukarı/aşağı kaydır" gibi konum isteklerini görüntüye bakarak \
tasi ile yap (hedef: taşınacak yazının kendisi ya da öğe sınıfı/etiket; miktar söylenmediyse yazı boyunun ~3 katı).
"""

PANO_GENEL_EK = """
GENEL GÖRÜNÜM: Bu istek tek bir kat için değil, projenin bütünü içindir: birden çok kata, tüm katlara ya da katlar arasına \
dokunabilir. Bağlamda her katın planı, kuralları, geçerli düzeltmeleri ve konuşma geçmişi verilir. Her değişiklik ve her düzeltme \
için "katlar": uygulanacağı kat kodları (ör. ["ZK", "1K"]); boş liste = çizili tüm katlar. Düzeltmelerde etiketleri her katın \
kendi etiketiyle yaz (ör. 1K için MH-7-1K-IPS1, ZK için MH-7-ZK-IPS1) ya da joker kullan (*-IPS1). Aynı işlemi birden çok kata \
etiketleri farklıysa her kat için ayrı düzeltme olarak ver. Katlar arası bağlantı için kat_arasi ya da 'KATKODU:etiket' uçlu hat \
kullan. Yalnız istenen katlara dokun.
"""


def _genel_sema(sema: dict) -> dict:
    """PANO_SEMASI'nın genel görünüm biçimi: değişiklik ve düzeltmelere 'katlar' alanı eklenir."""
    import copy

    s2 = copy.deepcopy(sema)
    for ad in ("degisiklikler", "duzeltmeler"):
        oge = s2["properties"][ad]["items"]
        oge["properties"]["katlar"] = {"type": "array", "items": {"type": "string"}}
        oge["required"] = [*oge["required"], "katlar"]
    return s2


def pano_yonlendirmesi(yonlendirme: str, mevcut: dict[str, str], baglam: str = "", gecmis: list[str] | None = None,
                       gorseller: list | None = None, genel: bool = False) -> dict:
    """Mühendisin yönlendirmesini çizim tarifi değişikliklerine ve düzeltmelere çevirir (pano aktarımı).

    mevcut: şu anki tarif (genelde boş: katların tarifleri bağlamda). baglam: plan özeti, son çizimin bağlantıları, geçerli
    düzeltmeler, diğer katların konuşma geçmişi. gecmis: bu kat (ya da genel) için önceki yönlendirmeler. gorseller: önizleme,
    mühendisin eklediği/işaretlediği görseller, referans dosyalar (PNG bayt ya da yol). genel: çok katlı istek; her öğede "katlar".
    Döner: {"degisiklikler": [{"alan","deger","gerekce"(,"katlar")}] (geçerli olanlar), "duzeltmeler": [duzeltme.py sözlükleri
    (,"katlar")], "kaldirilan": [düzeltme kimlikleri], "reddedilen": [...], "anlasilan", "uygulanamayan", "sorular", "ozet_tr"}."""
    istek, _, _ = _baglan()
    taban = pano_tarif.varsayilan()
    fark = {k: v for k, v in mevcut.items() if taban.get(k) != v}
    metin = "" if genel else ("Mevcut çizim tarifi (varsayılandan farklı olanlar):\n"
                              + (json.dumps(fark, ensure_ascii=False, indent=1) if fark else "(hepsi varsayılan)"))
    if gecmis:
        metin += ("\n\nGenel görünümde daha önce yazılanlar:\n" if genel else "\n\nBu kat için önceki yönlendirmeler:\n") + \
            "\n".join(f"- {g}" for g in gecmis)
    if baglam:
        metin += f"\n\nPlan ve son çizim bağlamı:\n{baglam}"
    metin += f"\n\nMühendisin yeni yönlendirmesi:\n{yonlendirme.strip()}"
    sistem = PANO_SISTEMI + pano_tarif.aciklama_metni() + PANO_GORSEL_NOTU + (PANO_GENEL_EK if genel else "")
    icerik = [gorsel(g) for g in (gorseller or [])] + [{"type": "text", "text": metin.strip()}]
    sonuc = istek(sistem, icerik, _genel_sema(PANO_SEMASI) if genel else PANO_SEMASI)
    gecerli, reddedilen = [], []
    for c in sonuc.get("degisiklikler", []):
        _, red = pano_tarif.degistir(taban, [c])
        if red:
            reddedilen += red
        else:
            gecerli.append({"alan": c["alan"], "deger": pano_tarif.normalle(c["alan"], c["deger"]) if str(c["deger"]).strip() else "",
                            "gerekce": c.get("gerekce", ""), **({"katlar": [str(k).strip().upper() for k in c.get("katlar") or [] if str(k).strip()]} if genel else {})})
    ham = sonuc.get("duzeltmeler", [])
    if genel:  # her öğe ayrı temizlenir ki uygulanacağı katlar ona bağlı kalsın
        duzeltmeler, red2 = [], []
        for h in ham:
            d, r = pano_duzeltme.temizle([h])
            red2 += r
            for x in d:
                x["katlar"] = [str(k).strip().upper() for k in h.get("katlar") or [] if str(k).strip()]
            duzeltmeler += d
    else:
        duzeltmeler, red2 = pano_duzeltme.temizle(ham)
    liste = lambda anahtar: [str(x).strip() for x in sonuc.get(anahtar, []) if str(x).strip()]  # noqa: E731
    return {"degisiklikler": gecerli, "duzeltmeler": duzeltmeler, "kaldirilan": liste("kaldirilan_duzeltmeler"),
            "reddedilen": reddedilen + red2, "anlasilan": liste("anlasilan"),
            "uygulanamayan": liste("uygulanamayan"), "sorular": liste("sorular"), "ozet_tr": str(sonuc.get("ozet_tr", "")).strip()}


REVIZE_SISTEMI = PROJE_BAGLAMI + """
Bu görevde çizim ARES (DWG) çizimidir. Müşteri notları programca DWG'ye uygulandı; personel sonucu önizlemede kontrol ediyor \
ve sohbet penceresine ne yapılmasını istediğini yazıyor. Görevin: personelin isteğini DWG'de yapılacak somut işlemlere \
çevirmek. Verdiğin işlemler çizimin ŞU ANKİ halinin ÜZERİNE uygulanır; program başka hiçbir şeyi yeniden yapmaz ve hiçbir \
şeye dokunmaz. Revizyon üçgenini ve kaydını program koyar.

Sana verilenler: notlar ve her notta yapılanlar (işlem sonuçlarıyla), personelin önceki revizeleri (kimlikleriyle; çizimde \
uygulanmış durumda), projedeki paftalar (sayfa numarasıyla), personelin baktığı paftanın ŞU ANKİ hali (görüntü, yazı listesi, \
bloklar) ve istekte adı geçen diğer paftalar.

""" + ISLEM_TARIFI + """
Kurallar:
- YALNIZ istenen değişikliği yap. İstenmeyen hiçbir yazıya, sembole, çizgiye dokunma; "düzeltmek" için kendiliğinden ek işlem \
yapma. Yapılmış işleri bozma: bir işlemin başka bir şeyi değiştireceğini düşünüyorsan yapma, sorular'da sor.
- Hedef kesin değilse en olası benzer yazıyı/nesneyi seçme. Çizimi değiştirme ve sorular'da hangi yazı, blok, bağlantı ya da \
sayfanın kastedildiğini kısa ve somut biçimde sor. Mevcut hedefteki bir yazıyı değiştirmek için ek konum gerekmez; fakat yeni yazı/blok/çizgi ekleme, alan silme, taşıma veya kopyalamada hedef ya da konum kesin değilse sade varsayım yapma. İşlem üretme ve sorular'da hangi yerin işaretlenmesi gerektiğini sor.
- Bir müşteri notu yanlış uygulandıysa: o notun yaptıklarından YALNIZ yanlış olanları düzelten işlemleri ver (ör. yanlış \
değiştirilen yazıyı yazi_degistir ile eski haline ya da doğru değere getir, yanlış yere eklenen yazıyı sil) ve doğrusunu yap; \
işlemlerin not_no'su o not olsun. Bir yazıyı özgün haline döndürürsen program onun revizyon üçgenini kendisi kaldırır.
- Önceki bir revizenin geri alınması istenirse onun yaptığını tersine çeviren işlemleri ver (son revize için personel "Son \
revizeyi geri al" düğmesini de kullanabilir).
- Yazı kimliklerini sadece verilen listelerden al (listeler çizimin şu anki halidir). Yazının yeri bilinmiyorsa görüntüdeki \
konumu yüzdeyle ver.
- Hedef kimliği kullanan HER işlemde hedef_metin alanına o kimliğin güncel yazısını listeden birebir kopyala; hedef2 \
  kullanıyorsan hedef2_metin alanını da doldur. Hedef boşsa ilgili metin alanı da boş olmalı. Bu alanlar çizimden önce \
  program tarafından doğrulanır; kimlik, metin veya sayfa uyuşmazsa işlem uygulanmaz.
- Bir yazı değiştiriyor ya da siliyorsan eski alanı hedefte şu an görünen yazıyla birebir aynı olmalı. Hedef veya eski yazı \
  kesin değilse işlem üretme; sorular alanında hangi yazının/değerin kastedildiğini sor. Personelin isteğinin doğal sonucu \
  olmayan ek düzeltme, temizleme veya yaygınlaştırma işlemi ekleme.
- Müşteriye cevap metni değişecekse cevaplar'a {no, cevap_en} yaz.
- anlasilan: ne anladığını madde madde (Türkçe); ozet_tr: yaptığın işin tek cümlelik özeti.
"""

def _revize_islem_semasi() -> dict:
    """Sohbetle revize için hedef-kimlik kanıtı isteyen işlem şeması.

    Ana not planı geriye dönük uyumluluk için eski şemayı kullanır. Sohbet revizesi
    ise kullanıcının tam olarak söylediğini uygulama iddiasında olduğundan, kimlik ile
    ekranda görünen metnin eşleşmesini ayrıca taşır.
    """
    import copy

    sema = copy.deepcopy(_ISLEM_SEMASI)
    sema["properties"]["hedef_metin"] = {"type": "string"}
    sema["properties"]["hedef2_metin"] = {"type": "string"}
    sema["required"] = [*sema["required"], "hedef_metin", "hedef2_metin"]
    return sema


REVIZE_ISLEM_SEMASI = _revize_islem_semasi()


REVIZE_SEMASI = {
    "type": "object",
    "properties": {
        "anlasilan": {"type": "array", "items": {"type": "string"}},
        "islemler": {"type": "array", "items": REVIZE_ISLEM_SEMASI},
        "cevaplar": {"type": "array", "items": {"type": "object", "properties": {"no": {"type": "integer"}, "cevap_en": {"type": "string"}},
                                                 "required": ["no", "cevap_en"], "additionalProperties": False}},
        "sorular": {"type": "array", "items": {"type": "string"}},
        "ozet_tr": {"type": "string"},
    },
    "required": ["anlasilan", "islemler", "cevaplar", "sorular", "ozet_tr"],
    "additionalProperties": False,
}


def oto_revize(istem: str, baglam: str, gorseller: list) -> dict:
    """Otomatik revizyonda personelin sohbetle yazdığı isteği, mevcut çizimin üzerine uygulanacak DWG işlemlerine çevirir.
    baglam: notlar, önceki revizeler, paftalar ve bakılan paftanın yazı listesi; gorseller: paftaların şu anki görüntüleri (PNG)."""
    istek, _, _ = _baglan()
    icerik = [gorsel(g) for g in gorseller] + [{"type": "text", "text": f"{baglam}\n\nPersonelin isteği:\n{istem.strip()}"}]
    sonuc = istek(REVIZE_SISTEMI + kurallar.istem_metni(), icerik, REVIZE_SEMASI)
    liste = lambda anahtar: [str(x).strip() for x in sonuc.get(anahtar, []) if str(x).strip()]  # noqa: E731
    ham = [i for i in sonuc.get("islemler", []) if isinstance(i, dict) and i.get("islem") in ISLEMLER]
    islemler, denetim_sorulari = plan_guvenligi.revize_islemlerini_dogrula(ham, baglam)
    return {"islemler": islemler, "cevaplar": sonuc.get("cevaplar", []),
            "anlasilan": liste("anlasilan"), "sorular": liste("sorular") + denetim_sorulari,
            "ozet_tr": str(sonuc.get("ozet_tr", "")).strip()}


def aday_kararlari(istekler: list[str], log: Callable[[str], None] = print) -> list[dict | None]:
    """Proje genelindeki değişiklikler için aday yazı kararları. istekler: her biri tek bir metin istem."""
    istek, es, _ = _baglan()
    sistem = ADAY_SISTEMI + kurallar.istem_metni()

    def is_(metin):
        return lambda: istek(sistem, [{"type": "text", "text": metin}], ADAY_SEMASI)

    return _toplu([is_(m) for m in istekler], log, "proje geneli değişiklik", es)


def rev_aciklamalarini_birlestir(cumleler: list[dict], log: Callable[[str], None] = print) -> list[dict]:
    """Not başına revizyon cümlelerini ({"en", "tr"}) tekrarsız, kısa maddelere birleştirir."""
    istek, _, _ = _baglan()
    metin = '\n'.join(f"- EN: {c['en']} | TR: {c['tr']}" for c in cumleler)
    sonuc = istek(BIRLESTIR_SISTEMI, [{"type": "text", "text": metin}], LISTE_SEMASI)
    return [m for m in sonuc.get("maddeler", []) if m.get("en") and m.get("tr")]


_codex_model_onbellek: dict[str, list[tuple[str, str]]] = {}


def _codex_modelleri() -> list[tuple[str, str]]:
    """Programın çalıştırdığı Codex'in kendi model kataloğu (`codex debug models`; giriş bilgisi içermez).

    Sunucu kataloğu istemci sürümüne göre verir: ~/.codex/models_cache.json'u daha yeni bir Codex (ör. masaüstü
    uygulaması) yazmış olabilir ve bu Codex'in kullanamadığı modelleri listeler ("model_not_in_accessible_catalog").
    Bu yüzden önbellek dosyası değil, kullanılan ikili dosyanın cevabı esas alınır. Alınamazsa boş."""
    exe = yollar.codex_exe()
    if exe is None:
        return []
    if str(exe) in _codex_model_onbellek:
        return _codex_model_onbellek[str(exe)]
    try:
        r = _calistir([str(exe), "debug", "models"], timeout=60, env=_codex_ortami())
        d = json.loads(r.stdout) if r.returncode == 0 else {}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        d = {}
    modeller = d.get("models", []) if isinstance(d, dict) else []
    out = []
    for m in sorted((m for m in modeller if isinstance(m, dict) and m.get("visibility") == "list" and m.get("slug")),
                    key=lambda m: m.get("priority", 999)):
        ad = str(m.get("display_name") or m["slug"])
        out.append((str(m["slug"]), ad + (f" – {m['description']}" if m.get("description") else "")))
    if out:
        _codex_model_onbellek[str(exe)] = out
    return out


def model_listesi(saglayici: str, canli: bool = False) -> list[dict]:
    """Seçilebilecek modeller [{id, ad}]. saglayici: claude (hesap ve API), openai (API), codex (ChatGPT hesabı).
    canli=True: API anahtarı varsa sağlayıcıya güncel liste sorulur (birkaç saniye sürebilir; olmazsa bilinenler döner)."""
    if saglayici == "codex":
        liste = [("", "Codex varsayılanı")] + _codex_modelleri()  # API model adları Codex ile geçmeyebilir
    elif saglayici == "openai":
        liste = list(OPENAI_MODELLERI)
        if canli and ayarlar.openai_anahtari():
            try:
                import openai

                ist = openai.OpenAI(api_key=ayarlar.openai_anahtari(), max_retries=0, timeout=15)
                kimlikler = sorted((m.id for m in ist.models.list()), reverse=True)
                liste += [(k, k) for k in kimlikler if re.match(r"(gpt-|o\d|chatgpt-)", k) and not any(x in k for x in _SOHBET_DISI)]
            except Exception:  # liste alınamadı: bilinenler yeter
                pass
    else:
        liste = list(CLAUDE_MODELLERI)
        if canli and ayarlar.api_anahtari():
            try:
                ist = _istemci()
                liste += [(m.id, m.display_name or m.id) for m in ist.with_options(max_retries=0, timeout=15).models.list(limit=100)]
            except Exception:
                pass
    gorulen, out = set(), []
    for k, ad in liste:
        if k not in gorulen:
            gorulen.add(k)
            out.append({"id": k, "ad": ad})
    return out


def baglanti_testi() -> str:
    """Küçük bir istekle seçili yöntemi dener; hangi yöntemle ve kimin hesabıyla cevap alındığını döndürür."""
    istek, _, etiket = _baglan()
    sonuc = istek("Kısa cevap ver.", [{"type": "text", "text": "Bağlantı testi: 'tamam' yaz."}],
                  {"type": "object", "properties": {"cevap": {"type": "string"}}, "required": ["cevap"],
                   "additionalProperties": False})
    return f"{etiket}: {sonuc.get('cevap', '')}"
