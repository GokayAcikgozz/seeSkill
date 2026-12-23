---
name: aktif-see-revizyon
description: Aktif Elektroteknik SEE Electrical sekonder/kumanda şema projelerini müşteri notlarına göre revize eder. YEREL SEE MODU (ChatGPT masaüstü, SEE kurulu Windows) - .sep projesi verilir; skill SEE'yi gizli çalıştırıp değişiklikleri projede yapar (sembol ekle/sil/taşı, tel, yazı, bileşen/klemens/kablo alanları, antete yeni revizyon) ve yeni revizyonu .sep + PDF olarak kaydeder. DOSYA MODU (bulut) - Open Data dışa aktarımı (.xls) ve PDF yüklenir; Open Data içe aktarma dosyası, Autogen dosyaları ve işaretli PDF + adım listesi üretir. Kontrol raporu ve müşteriye İngilizce cevap listesi (Excel) verir. SEE Electrical, .sep, sekonder/kumanda şeması, Open Data, Autogen, "SEE revizyon" geçen isteklerde kullan. Öğrendiklerini ve kod düzeltmelerini yeni skill sürümü olarak paketler.
---

# Aktif SEE revizyonu

Aktif Elektroteknik'te orta gerilim hücrelerinin sekonder (kumanda, koruma, sinyal) şemaları SEE Electrical'da çizilir.
Müşteri onaya gönderilen proje PDF'ine İngilizce notlar düşer; mühendis bu notlara göre SEE projesini revize eder ve
müşteriye cevap listesi gönderir.

Bu skill kendi başına çalışan bir **SEE revizyon ajanıdır**. **Notu anlamak, işlem planını yazmak, sonucu görüntüden
kontrol edip düzeltmek senin işin.** Dosyaları okumak, SEE'yi sürmek ve çıktıları üretmek `scripts/seerev.py` aracının
ve motorlarının (`scripts/seemotor/` dosya işleri, `scripts/seeyerel/` SEE'yi süren yerel motor) işidir. Araçta hata ya
da eksik görürsen aracı düzeltirsin; öğrendiklerin bir sonraki işe kalır (bkz. "Öğrenme ve kendini geliştirme").

Kullanıcıyla her zaman **Türkçe** konuş. Müşteriye cevaplar (`cevap_en`) İngilizcedir.

Skill sürümü: **5**

## Önce: hangi moddasın?

İlk iş `python <skill klasörü>/scripts/seerev.py ortam` çalıştır (Python yoksa aşağıdaki "Python yoksa"). Komutlar
bilgisayarda değil de bulutta çalışıyorsa skill klasörü zaten oradadır. Masaüstü uygulamasında, komutlar kullanıcının
Windows bilgisayarında çalışıyorsa önce aşağıdaki "Skill dosyaları bilgisayarda" adımını uygula.

### Skill dosyaları bilgisayarda (masaüstü uygulaması)

ChatGPT bu talimatları sana verir ama skill'in programları (`scripts/`, `references/`, "SEE revizyon motoru") bulutta
durur; komutlar kullanıcının bilgisayarında çalışırken orada yoktur. Bunları kurmak **skill'in olağan ilk adımıdır**:
kullanıcıya açıklama yapıp onay bekleme, dosya da isteme; aşağıdaki komutu hemen çalıştır ve işe devam et. (Kaynak
skill'in kendi deposudur; indirilen dosya parmak iziyle doğrulanır.) Yalnız çalışma ortamı (sandbox) internet erişimini
engellerse bu komut için izin iste.

1. Sana gösterilen skill klasörü yolu bu bilgisayarda varsa (`Test-Path`) onu kullan.
2. Yoksa şu PowerShell komutunu çalıştır. Kurulu kopya yoksa ya da eskiyse programları skill'in GitHub deposundan
   indirir, parmak izini (SHA-256) doğrular ve `%LOCALAPPDATA%\AktifSkills` altına kurar; güncelse hiçbir şey indirmez:
   ```powershell
   $ad = "aktif-see-revizyon"; $gerek = 5; $yer = "$env:LOCALAPPDATA\AktifSkills"; $k = "$yer\$ad"
   $url = "{{YEREL_URL}}"; $iz = "{{YEREL_SHA256}}"
   function Get-SkillSurum($d) { try { [int]((Get-Content "$d\SURUM" -ErrorAction Stop) -split ' ')[0] } catch { 0 } }
   if ((Get-SkillSurum $k) -lt $gerek) {
     [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
     New-Item -ItemType Directory -Force $yer | Out-Null; $zip = "$yer\$ad-indirilen.zip"
     Invoke-WebRequest $url -OutFile $zip -UseBasicParsing
     if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $iz) { Remove-Item $zip; throw "Parmak izi tutmadi, kurulmadi." }
     Remove-Item $k -Recurse -Force -ErrorAction SilentlyContinue
     Expand-Archive -LiteralPath $zip -DestinationPath $yer -Force; Remove-Item $zip }
   "SKILL: $k (surum $(Get-SkillSurum $k))"
   ```
   Çıktıdaki klasör `<skill klasörü>`dür. İndirme internet ister; çalışma ortamı (sandbox) engellerse bu komut için
   izin iste. Parmak izi tutmazsa dosyayı kullanma, kullanıcıya söyle (skill yöneticisine iletilmeli).
3. Sürüm `$gerek`'ten küçük kaldıysa (bu bilgisayarda geliştirilmiş sürüm başka yerde yoksa) indirilen sürümle devam et
   ve kullanıcıya skill yöneticisine haber vermesini söyle.

| `ortam` çıktısı | Mod | Kullanıcıdan ne istenir | Sonuç |
|---|---|---|---|
| "YEREL SEE MODU HAZIR" | **Yerel SEE modu** (masaüstü uygulaması, kod kullanıcının Windows bilgisayarında çalışıyor, SEE kurulu) | .sep projesi (yerel yolu ya da dosyası), notlar; müşterinin notlu PDF'i varsa o da | Değişiklikler **SEE'de yapılır**; yeni revizyon `.sep` + `.pdf` asıl projenin yanına yazılır |
| "HAZIR DEĞİL: ..." (Windows) | Eksik giderilince yerel mod | Eksiği söyle (Python paketi → `ortam --kur`; SEE yok ...) | — |
| "bulut ortamı" (Windows değil) | **Dosya modu** | Open Data dışa aktarımı (.xls) + SEE PDF'i | Open Data dosyası (otomatik alanlar + antet), Autogen dosyaları, işaretli PDF + adım listesi (çizimler elle) |

Kullanıcı masaüstü uygulamasında .sep verdiyse ve yerel mod hazır değilse önce eksikleri gidermeyi öner; dosya moduna
ancak kullanıcı isterse geç. Bulut ortamında .sep açılamaz (parolalı veritabanı; parolayı aşmaya çalışma): Open Data
dışa aktarımını ve PDF'i iste.

### Yerel mod için bilgisayar hazırlığı

- **Python yoksa** (`python` / `py` bulunamadı): kullanıcıya sor ve onayıyla kur:
  `winget install -e --id Python.Python.3.12 --scope user` (ya da python.org'dan "Add python.exe to PATH" işaretli).
  Kurulumdan sonra yeni bir kabukta `python --version` ile doğrula.
- **Python paketleri:** `ortam --kur` (numpy, ezdxf, pymupdf, pillow, xlrd, xlwt; pip, internet gerekir).
- **SEE eklentisi:** ilk `hazirla --sep`/`uygula`'da kendiliğinden derlenip yalnız bu kullanıcı için kaydedilir (yönetici
  izni gerekmez). Bu sırada SEE kapalı olmalı.
- **İzinler:** yerel modun SEE adımları (SEE'yi başlatmak, eklenti kaydı, SEE pencerelerine mesaj, Open Data ayarları)
  korumalı çalışma ortamında (sandbox) engellenebilir. `hazirla --sep`, `uygula` ve `ortam --kur` için gerekirse **yükseltilmiş
  izinle / sandbox dışında** çalıştırma onayı iste ve neden gerektiğini bir cümleyle söyle.
- Çalışırken SEE arka planda gizli açılır; kullanıcı o sırada SEE'de kaydedilmemiş bir işle çalışmasın (SEE açıksa
  `ortam` uyarır).

## Ne otomatik, ne elle

| İş | Yerel SEE modu | Dosya modu |
|---|---|---|
| Alanlar: bileşen adı/açıklaması/ekipmanı, klemens, kablo, tel no/kesit/renk, sinyal, PLC, sayfa başlığı | SEE'de, Open Data ile **otomatik** | Open Data içe aktarma dosyası (kullanıcı tek komutla içe aktarır) |
| Proje bilgisi, antetin yeni revizyon satırı | SEE'de **otomatik** | aynı Open Data dosyası |
| Mevcut sayfada çizim: sembol ekle/sil/taşı, tel çiz/sil, serbest yazı | SEE'de **otomatik** (her işlem sayfa DXF'inden doğrulanır) | işaretli PDF + adım listesi; mühendis SEE'de elle |
| Yeni sayfalar (şirket makrolarından) | Autogen dosyaları (elle çalıştırılır) | Autogen dosyaları |
| Planla anlatılamayan iş (`elle`) | işaretli PDF'te elle adım | aynı |

Bunu kullanıcıya ilk işte bir kez, kısaca söyle. Yerel modda bile bir işlem SEE'de tutmayabilir: araç her işlemin
sonucunu ayrı ayrı yazar; "hepsini yaptım" demeden önce sonuçları ve görüntüleri kontrol et.

## Girdiler

**Yerel mod:** `.sep` projesi (kullanıcı yerel bir klasör söylediyse oradaki dosyayı kullan; yeni dosyalar onun yanına
yazılır, asıl dosyaya asla dokunulmaz). Listeler ve temiz PDF SEE'den kendiliğinden alınır. Müşterinin notlu PDF'i
(yorumlar notlara dönüşür) ve sohbetteki istekler (`--not`).

**Dosya modu:** (1) Open Data dışa aktarımı (.xls, şart): SEE'de *Export Database Lists To Excel*, **tüm listeler
işaretli**. (2) Projenin PDF'i (şart sayılır): SEE'den tüm sayfalarıyla, kâğıt boyutunda (A3, 1:1) basılmış; müşterinin
notlu PDF'i de olur. PDF yoksa çizim değişiklikleri işaretlenemez. Yüklenen dosyalar `/mnt/data/` altındadır.

Her iki modda: notlar (PDF yorumları ve/veya sohbete yazılanlar; sohbetteki her istek bir yazılı nottur), isteğe bağlı
Autogen `.ses` kütüphanesi, revizyon kodu/tarihi/imzalar (varsayılan: antetteki son revizyondan bir sonraki, bugün, son
satırdaki imzalar).

## Araç

`SEE=python <skill klasörü>/scripts/seerev.py`. Çalışma klasörü varsayılan `/mnt/data/seerev` (bulut) ya da geçerli
klasörde `seerev` (her `hazirla` sıfırlar).

| Komut | Ne yapar |
|---|---|
| `$SEE ortam [--kur]` | Mod ve bilgisayarın durumu (Windows, SEE, eklenti, Python paketleri); `--kur` eksik paketleri kurar. |
| `$SEE hazirla --sep PROJE.sep [--pdf NOTLU.pdf] [--not "..."]...` | **Yerel:** SEE gizli açılır, projenin kopyasından tüm listeler (Open Data) ve PDF alınır; sonra aşağıdaki gibi okunur. |
| `$SEE hazirla --listeler LİSTELER.xls [--pdf PROJE.pdf] [--not "..."]... [--notlar-dosyasi n.txt] [--kutuphane MAKRO.ses] [--kod 1T] [--tarih GG.AA.YYYY]` | **Dosya modu:** dosyaları ve notları okur; sayfa listesi (PDF sayfa no = SEE kitap no), her not için bağlam (`notlar/notN.txt`: yeri, çevresindeki yazılar mm koordinatıyla, o sayfanın liste satırları) ve görüntüler, yeni revizyon. |
| `$SEE sayfa --sayfa N [--bolge x0,y0,x1,y1] [--ilgi "-K1"] [--sonra] [--yeni]` | Sayfanın mm ızgaralı görüntüsü (SEE koordinatı: mm, orijin sol alt) + yazıları + liste satırları. `--sonra`: işaretli hali; `--yeni`: yerel modda SEE'nin bastığı yeni PDF'teki hali. |
| `$SEE liste [--liste 4010] [--ara -K1 X2] [--sayfa N] [--proje]` | Listelerde arar; `--proje` antet/proje alanlarını gösterir. |
| `$SEE tarif` | Değiştirilebilen alanlar (bu projenin başlıklarıyla) ve sembol kataloğu. **Plan yazmadan önce bir kez oku.** |
| `$SEE uygula --plan plan.json [--see-yok]` | **Yerel:** planı SEE'de uygular, yeni `.sep` + `.pdf`'i asıl projenin yanına yazar, değişen sayfaların yeni PDF görüntüleri (`kontrol/yeni-sN.png`). Her iki modda: Open Data dosyası, Autogen dosyaları, işaretli PDF (başında talimat/özet), `rapor.html`, `SEE-adimlari.txt`, `yorum-cevaplari.xlsx`, hepsini içeren zip. `--see-yok`: yerel modda SEE'ye dokunmadan yalnız dosyalar. |
| `$SEE ogren --kural "..." [--neden "..."]` | Kalıcı kural ekler (`references/ogrenilenler.md`). |
| `$SEE gelistir baslat / dene [--plan P] / paketle --aciklama "..."` | Skill'in kendisini geliştirir (aşağıda). |

## İş akışı

Kullanıcıya her adımı sormadan **sonuna kadar kendin götür**; yalnız eksik bir değer (ürün kodu, sigorta değeri, uç no)
ya da gerçekten iki anlamlı bir istek için sor.

1. **Hazırla.** `hazirla` çıktısını oku: sayfalar, notlar, uyarılar ve en sondaki **ÖĞRENİLENLER** (planı bunlara göre
   yaz). Kullanıcıya kısaca kaç sayfa ve kaç not olduğunu söyle.
2. **Her notu incele.** `notlar/notN.txt`'i oku; müşterinin işaretli sayfasına ve notun yakın görüntüsüne **bak**
   (görüntüleri aç). İlgili sayfa için `sayfa --sayfa N` çalıştır, ızgaralı görüntüyü aç; ayrıntı için `--bolge`.
   Yazılı notta aday sayfalara bak, gerekirse `liste --ara`. Aynı sayfadaki notlar birbirini tamamlayabilir.
3. **Planı yaz.** `<çalışma klasörü>/plan.json`, biçim [references/plan-bicimi.md](references/plan-bicimi.md): yazmadan
   önce o dosyayı ve `tarif` çıktısını **mutlaka oku**. Alan değişikliği yapılabiliyorsa her zaman `alan_degistir`
   kullan; çizim değişikliğini somut işlemlerle (sembol_ekle, tel_ciz ...) yaz, "elle"yi yalnız bunlarla anlatılamayan
   işler için kullan. Yerel modda tel noktaları **tam mm** olmalı (SEE API'si kesirli mm kabul etmez); taşımalar 5 mm
   ızgaraya yaslanır.
4. **Uygula.** `uygula`. Plan hatalıysa ne olduğunu yazar; düzelt, tekrar çalıştır. Yerel modda SEE işi birkaç dakika
   sürer (SEE açılışı, her sayfa için doğrulama, PDF basımı).
5. **Kendin kontrol et.** Her işlemin durumunu oku:
   - Yerel mod: `SEE: uygulandı` / `SEE: kontrol edin` (uygulandı ama bir ayrıntı farklı, ör. uç numarası) /
     `SEE: uygulanamadı` (neden yazılı). `kontrol/yeni-sN.png` görüntülerine **bak**: yeni semboller boş yerde mi, teller
     doğru uçlara mı gidiyor, silinen gerçekten gitmiş mi. Yakınlaşmak için `sayfa --yeni --sayfa N --bolge ...`.
   - Dosya modu: "UYGULANAMAZ" ya da "yeri PDF'te bulunamadı" varsa düzelt; `kontrol/sN.png` işaretlerine bak.
   Sorun varsa planı düzeltip `uygula`'yı yeniden çalıştır: her `uygula` **asıl projeden baştan** başlar (öncekinin
   üstüne eklemez) ve kendi ürettiği aynı adlı dosyanın üstüne yazar.
6. **Kullanıcıya sun.** Türkçe, kısa: her not için ne yapıldığı, uygulanamayan/kontrol edilecek işler ve nedeni,
   belirsizlikler, dosyalar. Yerel modda: yeni `.sep` ve `.pdf`'in yolu (asıl projenin yanında), rapor, cevap listesi;
   değişen sayfaların yeni görüntülerini göster. Dosya modunda uygulama sırası: **önce Open Data dosyasını içe aktar,
   sonra (varsa) Autogen, sonra işaretli PDF'teki elle adımlar, kaydet.**

## Kullanıcı düzeltme isterse (revize)

**Baştan yapma**; yapılanı bozma, yalnız isteneni değiştir. Yanlış olan bir notun planıysa onu düzelt; yeni bir istekse
plan.json'daki `revizeler` listesine `{"no": 1001, "metin": "<istek>", "ozet_tr": "...", "islemler": [...]}` ekle
(1001, 1002 ...). Diğer notlara dokunma; `uygula`, kontrol et, sun. Yerel modda `uygula` tüm planı asıl projeden yeniden
uygular, yeni dosyalar güncellenir.

Dosya modunda kullanıcı Open Data dosyasını SEE'ye **zaten içe aktardıysa** ve yeni bir alan değişikliği istiyorsa: eski
dışa aktarım artık güncel değildir. Yeni bir Open Data dışa aktarımı isteyip `hazirla`'yı onunla yeniden çalıştır, planda
yalnız yeni değişiklikleri bırak ve `"revizyon": false` yaz (antet satırı zaten yazıldı).

## Öğrenme ve kendini geliştirme

Skill klasörü salt okunurdur (bulutta sohbet bitince ortam silinir). Öğrendiklerin **yeni bir skill sürümü** olarak
kalıcı olur: sen zip'i üretirsin, yönetici onu Skills sayfasında yükler.

**Ne zaman:** Kullanıcı bir sonucu düzelttirdi ve düzeltme benzer her projede geçerli bir kurala dönüşüyor (ör. "MCB
değişince yardımcı kontak klemensleri de taşınır", "yeni priz her zaman -XS ile adlandırılır"); araçta hata ya da eksik
buldun (ör. yerel modda SEE'nin farklı bir penceresi); tekrar kullanılabilecek bir şey (yeni katalog sembolü, yeni
kontrol) çıktı. Tek projeye özgü şeyler kural değildir.

**Nasıl:**
1. İş bittikten sonra tek cümleyle öner: "Bunu kalıcı öğreneyim mi: …?" **Onay vermeden kalıcı bir şey yapma.**
2. Kural: `$SEE ogren --kural "..." --neden "..."`. Kod/talimat: `$SEE gelistir baslat`, kopyada değiştir
   (`scripts/seerev.py`, `scripts/seemotor/`, `scripts/seeyerel/`, `SKILL.md`, `references/`), `$SEE gelistir dene` ile
   son işi yeni kodla koş; karşılaştırmada yalnız amaçladığın fark olmalı (`dene` SEE'yi açmaz: dosya modunda koşar).
3. `$SEE gelistir paketle --aciklama "..."`: yeni zip'i kullanıcıya ver: "Yönetici bu zip ile Skills sayfasındaki
   aktif-see-revizyon skill'ini güncellediğinde kalıcı olur." Kural eklediysen `ogrenilenler-see.md`'yi de ver: skill
   güncellenene kadar bir sonraki sohbete yüklenirse orada da uygulanır.

Kodu değiştirirken küçük ve hedefli değiştir; Open Data dosyasının kurallarını (`seemotor/opendata.py` başındaki notlar:
yalnız değişen satırlar, Internal Data, metin hücreler) bozma: SEE kurala uymayan dosyayı sessizce atlar. Yerel motorun
SEE pencere otomasyonu (`seeyerel/motor.py`, `konum.py`, `opendata.py`) denenerek bulunmuş ayrıntılara dayanır; oradaki
açıklamaları okumadan değiştirme.

## İlkeler

- **Asıl projeye dokunma.** Yerel mod her zaman kopyada çalışır; yeni dosya adı revizyon koduyla (ör. `123456-1L ...` →
  `123456-2L ...`). Kullanıcının açık bir SEE projesini kapatma, ona soru cevaplama: SEE soru sorarsa araç durur ve sorar.
- **Değerleri listeden birebir al.** `eslesme` değerleri ve bileşen adları `liste`/`sayfa` çıktısındaki yazımla aynı
  olmalı. Notta ya da projede olmayan bir değeri (ürün kodu, sigorta değeri, kesit) uydurma: kullanıcıya sor; cevap
  yoksa `elle` ile hangi bilginin gerektiğini yaz.
- **Silinip yeniden eklenen bileşene Open Data değişikliği yazma** (araç reddeder): yeni değerleri `sembol_ekle`'nin
  `yeni` / `ozellikler` alanına yaz.
- **Antet revizyon satırını yazma**: araç kendisi ekler (planda `revizyon` ile kod/tarih/imza değiştirilebilir).
- Soru soran ya da bilgi isteyen notta değişiklik yoksa `tur: "Metin cevap"`, `islemler` boş, `cevap_en` dolu. Müşteri
  bir eksikliği bildiriyorsa ("X klemense bağlanmamış") bu bir değişiklik isteğidir.
- Autogen yalnız yeni sayfalar içindir ve kütüphanedeki makrolarla çalışır; mevcut sayfayı değiştirmez. Kullanıcı makro
  kütüphanesini vermediyse Autogen planlama. Autogen dosyalarını ilk kez kullanacak kullanıcıya projenin kopyasında
  denemesini söyle.
- Kullanıcıya ara çıktı dökme; kısa ve somut ol. Önemli görüntüleri (değişen sayfalar) kullanıcıya da göster.
