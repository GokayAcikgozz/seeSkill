# plan.json biçimi

```json
{
  "notlar": [
    {
      "no": 1,
      "tur": "SEE değişikliği",
      "ozet_tr": "-FAC iki kutuplu sigorta tek kutuplu yapılır; N hattı kesilmeden geçer.",
      "cevap_en": "-FAC has been changed to a single pole MCB; the N line is no longer switched.",
      "rev_aciklama_en": "-FAC changed to single pole MCB.",
      "guven": "orta",
      "islemler": [
        {"islem": "sembol_sil", "sayfa": 5, "urun": "-FAC"},
        {"islem": "sembol_ekle", "sayfa": 5, "sembol": "mcb_1k", "x": 105, "y": 200, "urun": "-FAC",
         "uclar": ["1", "2"], "yeni": "Isıtıcı ve aydınlatma sigortası C 1x2A",
         "ozellikler": {"Equipment": "Eaton/PL6-C2/1 + ZP-IHK"}},
        {"islem": "tel_ciz", "sayfa": 5, "noktalar": [[115, 200], [115, 190]]}
      ]
    },
    {"no": 3, "tur": "Metin cevap", "ozet_tr": "SCB anahtar tipi sorusu", "cevap_en": "...", "guven": "yuksek",
     "islemler": []}
  ],
  "revizeler": [],
  "revizyon": {"kod": "1T", "tarih": "17.12.2026"},
  "autogen": null
}
```

- `notlar`: hazirla'daki her not için bir kayıt (`no` aynı). `tur`: "SEE değişikliği" | "Metin cevap" | "Soru / belirsiz".
  `guven`: "yuksek" | "orta" | "dusuk". `cevap_en`: müşteriye İngilizce cevap (değişiklik notlarında da kısa yaz).
- `revizeler`: kullanıcının sohbette sonradan istediği ek işler (`no` 1001, 1002 ...; `metin` = isteğin kendisi).
- `revizyon`: verilmezse hazirla'daki yeni revizyon (kod, tarih, imzalar) antete yazılır. Kod/tarih/imza değiştirmek için
  alanlarını ver (`kod`, `tarih`, `tasarlayan`, `cizen`, `kontrol`, `onaylayan`). `false`: antete yazma (ör. aynı
  revizyonun ikinci turu, kullanıcı ilk dosyayı zaten içe aktardıysa).
- Koordinatlar **SEE mm**: orijin sayfanın sol alt köşesi, x sağa, y yukarı (`sayfa` görüntüsündeki ızgara). A3 = 420 x 297.
  SEE 5 mm ızgara kullanır: sembol ve tel noktalarını tam sayı, mümkünse 5'in katı ver; mevcut uçlara (görüntüde ve
  yazı koordinatlarında görülen) tam denk getir.
- `sayfa`: PDF sayfa numarası (= SEE kitap no, `hazirla`daki listedeki numara).

## İşlemler

Aynı plan iki modda da geçerlidir. **Yerel SEE modunda** tüm işlemler (aşağıdaki "Elle" başlığındakiler dahil) SEE'de
otomatik uygulanır ve doğrulanır; yalnız `elle` işlemi ve Autogen elle kalır. **Dosya modunda** Open Data işlemleri dosyaya
girer, çizim işlemleri işaretli PDF'e.

### Otomatik (Open Data; yerel modda SEE'de)

**alan_degistir** — bir listede alan değeri.
`{"islem": "alan_degistir", "liste": 4010, "eslesme": {"160010": "-FC"}, "alan": "160030", "yeni": "..."}`
- `liste`: 4001 sayfalar, 4010 bileşenler, 4020 klemensler, 4030 kablolar, 4031 kablo damarları, 4050/4052 PLC,
  4060 teller, 4070 sinyaller.
- `eslesme`: satır(lar)ı bulan alan=değer çiftleri; değerleri `liste`/`sayfa` çıktısından **birebir** kopyala. Değerdeki
  satır sonu listede " / " görünür, öyle yazılabilir. Eşleşen **tüm** satırlar değişir (bir bileşen birçok satırda
  olabilir: kontakları, sinyalin iki ucu; hepsi aynı değeri almalı, bu doğru davranıştır). Tek satır istiyorsan ayırt
  edici alan ekle (ör. 120042 sayfa, 160400 klemens no, 182000/182001 tel uçları).
- `alan`: değişecek alanın kimliği; yalnız `tarif`te listelenen (içe aktarılabilen) alanlar. Sayfa alanları için eşleşme
  `{"$PageCounter": "<sayfa satırındaki değer>"}`.
- Bileşen adını değiştirmek (`160010`) adı her yerde (kontaklar, çapraz referans) değiştirir.
- İçe aktarılamayanlar: damar rengi/kesiti (4031'in 160220/160230), sayfa numarası/kitap no. Bunlar `elle`.

**alan_doldur** — bir alanı listedeki **tüm** satırlarda, aynı satırın başka alanlarından doldurur (çeviri, toplu işler).
`{"islem": "alan_doldur", "liste": 4010, "alan": "160030", "sablon": "{165170} /\n{165165}"}`
- `sablon`: `{alan kimliği}` yerine o satırın değeri konur; aradaki yazı ve `\n` (alt satır) aynen yazılır. En az bir
  `{...}` olmalı. `alan` içe aktarılabilen bir alan olmalı (`tarif`), kaynak alanlar listedeki herhangi bir sütun olabilir.
- `eslesme` (isteğe bağlı): yalnız bu değerleri taşıyan satırlar (ör. `{"120042": "5"}` = 5. sayfa).
- Kaynak alanlarından biri boş olan satır doldurulmaz, raporda adıyla yazılır: onlara `alan_degistir` ile değer ver.
- Aynı alan için planda ayrıca `alan_degistir`i olan satırlara `alan_doldur` dokunmaz (istisnaları böyle yaz).
- Raporda `1.2.1`, `1.2.2` ... diye değer gruplarına açılır.

**proje_degistir** — proje bilgisi (antet) alanı: `{"islem": "proje_degistir", "alan": "100020", "yeni": "..."}`.
Alanlar `liste --proje` ile görünür. Revizyon satırını bununla yazma (araç yazar).

### Çizim (yerel modda SEE'de otomatik; dosya modunda işaretli PDF + adım listesi, mühendis SEE'de uygular)

Yerel modda nasıl uygulandıkları ve sınırları:
- Her işlemden sonra sayfanın DXF'i SEE'den alınıp sonuç doğrulanır; tutmayan işlem "uygulanamadı" ya da "kontrol edin"
  olarak nedeniyle raporlanır, diğerleri devam eder.
- `sembol_ekle`: sembol `x,y`'ye ilk ucu gelecek şekilde konur; ad, açıklama (`yeni`) ve `ozellikler` (SEE özellik
  kimliğiyle: {"160040": "Eaton/..."}) yazılır. SEE bazı sembollerde özellik penceresini açar: ad ve uç numaraları oraya
  yazılır. `kutuphane_yolu` SEE kütüphanesindeki tam yol olmalı.
- `tel_ciz` / `tel_sil`: noktalar **tam mm** (kesirli mm SEE API'sine verilemez, işlem elle kalır).
- `sembol_tasi`: kaydırma 5 mm ızgaraya yuvarlanır (5 mm'den küçükse elle kalır).
- `yazi_degistir`: SEE'nin Bul ve Değiştir'i ile yalnız o sayfadaki serbest yazılarda.
- Kilitli (salt okunur) sayfadaki çizim işlemleri uygulanmaz ve raporlanır.

- **sembol_ekle**: `sembol`: katalog kimliği (`tarif`), `x`, `y`: yerleştirme noktası = sembolün İLK ucu (mm);
  `urun`: yeni bileşen adı (projede olmayan, adlandırmaya uygun; değiştirilen sembolde aynı ad); `uclar`: uç numaraları
  sırayla (bilinmiyorsa []); `yeni`: açıklama; `ozellikler`: başka özellikler, SEE özellik kimliğiyle
  {"160040": "Eaton/PL6-C6/2"} (kimlikler `tarif`te ve liste başlıklarında). Katalogda olmayan
  sembol: `sembol` yerine `kutuphane_yolu` ("Electrical & Automation\\Klasör\\Sembol" gibi, bildiğin kadar) yaz.
- **sembol_sil**: `urun`: silinecek bileşenin sayfadaki adı ("-K1"). Araç adı sayfada bulup işaretler.
- **sembol_tasi**: `urun`, `dx_mm`, `dy_mm` (sağ ve yukarı artı).
- **tel_ciz**: `noktalar`: köşe noktaları [[x,y],...]; ardışık iki nokta aynı x'te ya da aynı y'de (yalnız yatay/dikey).
  Uçlar bir sembol ucuna ya da mevcut bir tele tam denk gelmeli. `numara`: tel no (yoksa yazma).
- **tel_sil**: `noktalar`: silinecek tel parçasının iki ucu [[x1,y1],[x2,y2]].
- **yazi_degistir**: sayfadaki serbest yazı: `eski` (sayfadaki yazımla, ayırt edici), `yeni`. Bileşen/klemens/kablo
  adları serbest yazı değildir: onlar için `alan_degistir`.
- **elle** (her iki modda elle): yukarıdakilerle anlatılamayan iş (yeni kablo, damar rengi, katalog dışı karmaşık çizim, ürün seçimi):
  `aciklama_tr`: ne yapılacağı, somut; `sayfa` ve `konum` [x0,y0,x1,y1] mm (işaretlenecek alan) ver.

Bir sembolün türünü değiştirmek (ör. iki kutuplu sigortayı tek kutupluya) = `sembol_sil` + aynı yere `sembol_ekle` (aynı
ad, yeni değerler `yeni`/`ozellikler`te) + kopan/değişen bağlantılar için `tel_sil`/`tel_ciz`. Bu bileşen için ayrıca
`alan_degistir` yazma: silinen bileşene gider (araç reddeder).

## autogen (isteğe bağlı: makrolardan yeni sayfalar)

Yalnız kullanıcı makro kütüphanesini (`--kutuphane X.ses`) verdiyse; makro adları `hazirla`nın yazdığı
`kutuphane-*.txt`'te (klasör, ad, açıklama).

```json
"autogen": {
  "kutuphane": "Aktif Makrolar.ses", "klasor": "STANDART", "sablon": "A3-autogen-Main",
  "sayfa": {"120100": "Test plug circuit"},
  "baslangic": {"x": 50, "y": 250, "max_x": 405, "min_y": 30},
  "moduller": [
    {"makro": "test-fisi", "degerler": {"V0": "-XT1", "A1": "1", "A2": "2", "F1": "Test plug"}},
    {"makro": "motor1", "sablon": "A3-autogen-Main", "degerler": {"Component name": "-M1"}}
  ]
}
```
- `degerler` anahtarları: takma ad kodu (V0 bileşen adı, V1 =fonksiyon, V2 +yer, V3/A1..A25 uç yazıları, F1..F3,
  T1..T3, TN1/TNR1 klemens adı/no ...), Symbols sütun başlığı ("Component name") ya da sütun harfi ("E").
- Modüller sırayla `baslangic`tan sağa, sonra alta dizilir; sayfa dolunca Autogen yeni sayfa açar.
- `proje` alanı verme (mevcut projenin bilgisini ezebilir).
