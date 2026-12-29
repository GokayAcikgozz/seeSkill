# plan.json biçimi, işlemler ve kurallar

## Dosya

```json
{
  "notlar": [
    {
      "no": 1,
      "sayfalar": [1],
      "plan": {
        "tur": "ARES değişikliği",
        "ozet_tr": "Kapaktaki müşteri proje numarası P-4521 olacak.",
        "islemler": [
          {"islem": "yazi_degistir", "hedef": "T0008", "eski": "_ _ _", "yeni": "P-4521", "her_yerde": true, "sayfa": 1}
        ],
        "cevap_en": "Your project number P-4521 has been added to the drawings.",
        "rev_aciklama_en": "Customer project number has been added.",
        "rev_aciklama_tr": "Müşteri proje numarası eklendi.",
        "guven": "yuksek"
      }
    }
  ],
  "revizeler": [],
  "revizyon": {"aciklama": "", "aciklama_en": "", "aciklama_tr": ""}
}
```

- `notlar`: `hazirla`'nın listelediği her not için bir kayıt (`no` aynı numara). Planı verilmeyen nota hiçbir şey yapılmaz.
- `sayfalar`: yalnız yazılı notlarda; incelediğin paftaların sayfa numaraları (raporda notun yeri olarak görünür).
- `plan` alanları:
  - `tur`: `"ARES değişikliği"` | `"Metin cevap"` | `"Soru / belirsiz"`.
  - `ozet_tr`: notun istediği, Türkçe tek cümle.
  - `islemler`: aşağıdaki işlemler; bir not birden çok işlem gerektirebilir.
  - `cevap_en`: müşteriye kısa İngilizce cevap, yapılmış gibi geçmiş zamanla ("The VT secondary voltage has been revised
    as 110 V."). Metin cevaplarda sorunun cevabı.
  - `rev_aciklama_en` / `rev_aciklama_tr`: revizyon takip listesine tek cümle (çizim değişmiyorsa boş). Araç tüm notların
    cümlelerini tekrarsız birleştirir; istersen üst düzeydeki `revizyon.aciklama_en/tr` ile tüm açıklamayı kendin ver.
    Kullanıcı açıklamayı kelimesi kelimesine verdiyse (ör. "Final project./Final projesi") onu `revizyon.aciklama`'ya yaz: araç
    ne çevirir ne böler, tek satır olarak aynen basar.
  - `guven`: `"yuksek"` | `"orta"` | `"dusuk"`. "orta" ve "dusuk" notlardaki değişiklikler raporda "kontrol edin" olarak
    işaretlenir.
- Kullanmadığın alanları hiç yazma ya da boş bırak.

## Konum ve sayfa

- `sayfa`: işlemin yapılacağı sayfa numarası (`hazirla`'nın pafta listesindeki numara). Hedef kimlikli işlemlerde araç
  sayfayı kimlikten bulur; yazarsan kimliğin sayfasıyla aynı olmalı.
- Yazı kimlikleri (`T0123`) yalnız `notN.txt`, `pafta` ve `ara` çıktılarından alınır. Kimlik kullanan her işlemde `eski`
  alanına yazının **şu anki halini** listeden birebir kopyala. Araç kimlik/yazı/sayfa uyuşmazlığında işlemi uygulamaz.
- Konum: `hedef` bir yazı kimliğiyse o yazının yeri. Hedef yoksa `x`, `y` = paftanın solundan / üstünden yüzde (görüntüdeki
  mavi ızgara ve yazı listesindeki x, y ile aynı çerçeve). `dx`, `dy` = kâğıtta mm kaydırma; `dx` sağa, `dy` **aşağı** artı.
  Yazı yüksekliği `h` mm olarak listede; satır aralığını komşu yazıların y farkından çıkar, yeni yazıyı boş yere koy.

## İşlemler (`islem`)

### Yazı işlemleri
- **`yazi_degistir`**: bir yazının içeriğini değiştirir. `hedef`: kimlik; `eski`: şu anki hali; `yeni`: yeni tam hali.
  - Aynı değişiklik başka paftalarda da yapılmalıysa (ör. hücre adı hem tek hat hem görünüş paftasında geçiyor)
    `her_yerde: true`: araç aynı yazıyı tüm paftalarda değiştirir. `yakin` bir hücre etiketiyse (ör. `"TA.T1+MV_GI"`)
    yalnız o etiketin sütunundakileri değiştirir. Aynı yazı başka hücrelerde de varsa `yakin` mutlaka dolu olmalı.
  - Antetteki alanlar (müşteri, son kullanıcı, proje adı/no) her paftanın antetinde tekrarlanır: bunları değiştirirken
    `her_yerde: true` kullan. Yazı `"- - -"` ya da `"_ _ _"` gibi bir yer tutucuysa araç yalnız diğer paftalardaki aynı
    antet alanını doldurur.
  - Bir değer projenin birçok yerinde **farklı yazılarda** geçiyorsa (ör. "tüm gerilim trafolarının sekonderi 110 V"):
    `ara` ile tüm yazıları bul ve değişmesi gereken her farklı yazı için ayrı bir `yazi_degistir` yaz. Aynı yazı birçok
    yerde aynen geçiyorsa tek işlem + `her_yerde: true` yeter.
- **`satir_ekle`**: bir liste ya da tabloya yeni satır ekler (ör. kapağa yeni teknik bilgi satırı, malzeme listesine yeni
  kalem). `hucreler`: kopyalanacak mevcut satırın hücreleri, soldan sağa; her biri `{"id": kopyalanacak yazının kimliği,
  "yeni": yeni satırdaki yazı}`. Araç yeni satırı o satırın altındaki ilk boş satıra koyar.
- **`yazi_sil`**: `hedef` yazıyı siler (`eski` ile).
- **`hucre_sirala`**: hücrelerin soldan sağa sırasını değiştirir. `sira`: TÜM hücrelerin yeni sıradaki etiketleri (hücre
  listesindeki ilk etiketler); `sayfalar`: ilgili sayfa. Araç aynı hücre dizisinin bulunduğu diğer paftaları da aynı sıraya
  getirir; seri numaralarını (SN ...-01, -02) ve grup sayfalarının antetlerini kendisi günceller.

### Çizim işlemleri
- **`yazi_ekle`**: `metin` = eklenecek yazı. `hedef` verilirse yazı tipi, yükseklik ve katman o yazıdan alınır (ör. bir
  yazının 5 mm altına: `hedef` + `dy: 5`). `yukseklik`: yazı yüksekliği mm (0: komşu yazınınki). `renk` isteğe bağlı.
- **`cizim`**: `sekil` = `"cizgi"` | `"ok"` | `"kutu"` | `"daire"`. Başlangıç noktası konumdur; bitiş: `hedef2` (başka bir
  yazının yeri) ya da `x2`, `y2` (yüzde) ya da başlangıçtan `genislik` (sağa, mm) ve `yukseklik` (aşağı, mm; yukarı için
  eksi). Kutu: konum sol üst köşe, `genislik` x `yukseklik`. Daire: konum merkez, `genislik` = çap.
- **`alan_sil`**: `hedef` bir yazıysa o yazı; yoksa (`x`, `y`) sol üst ve (`x2`, `y2`) sağ alt köşe yüzdeleriyle çizilen
  dikdörtgenin TAMAMEN içinde kalan her şey (sembol, çizgi, yazı) silinir. Alanı silinecek şeyi saracak, komşularını
  kapsamayacak kadar ver; önce `pafta --bolge` ile yakından bak.
- **`tasi`** / **`kopyala`**: hedef yazı ya da alan (`alan_sil` gibi seçilir) `dx`, `dy` mm kadar taşınır / kopyası konur.
- **`renk`**: hedef yazı ya da alandaki öğelerin rengi; `renk` = "kırmızı", "mavi", "yeşil", "sarı", "turuncu", "mor",
  "gri", "siyah" ya da ACI numarası.
- **`blok_ekle`**: çizimdeki bir bloğu (sembolü) konuma ekler; `metin` = blok adı (`pafta` çıktısındaki bloklar listesinden).
  Ölçek ve nitelikler aynı bloğun paftadaki bir örneğinden alınır.

### Serbest çizim
- **`betik`**: Python betiğiyle her türlü çizim: yeni pafta, yeni ya da değişen sembol, tek hat şeması, görünüş, tablo, not
  kutusu... `{"islem": "betik", "sayfa": N, "dosya": "betikler/notN.py", "aciklama_tr": "..."}`. Ayrıntı ve örnekler:
  [serbest-cizim.md](serbest-cizim.md). Yukarıdaki tek adımlık çizim işlemleri (yazi_ekle, cizim, ...) kısa işler için
  durur; birden fazla öğe, hizalı yerleşim ya da sembol gerekiyorsa `betik` kullan.

### Elle
- **`onceki_revizyonlari_sil`**: antetlerdeki revizyon tablosunda ve revizyon takip listesinde önceki satırları siler, yalnız bu
  revizyonun satırı kalır ("sadece 7F kalsın, diğerlerini sil"). `nerede`: `"antet"` | `"liste"` | boş (ikisi). Yalnız kullanıcı
  istediğinde kullan. Yeni satırı araç yazar; `yazi_sil` ile revizyon satırı silmeye çalışma.
- **`on_proje_damgasini_sil`**: tüm paftalardaki "PRELIMINARY DRAWING" damgasını kaldırır (final revizyonda, kullanıcı onaylayınca).
- **`elle`**: yalnız gereken bir bilgi yoksa (notta ya da çizimde olmayan bir değer, ürün kodu, ölçü) ve kullanıcı o an
  veremiyorsa. `aciklama_tr`: hangi bilginin eksik olduğunu ve personelin ne yapacağını somut yaz. Çizim zorluğu `elle`
  sebebi değildir.

Her işleme isteğe bağlı `aciklama_tr` (raporda görünür) yazabilirsin.

## Kurallar

- Yeni değerleri çizimdeki yazım biçimine uydur (birim, boşluk, ondalık ayırıcı: çizimde "6,6kV" ise "6,6kV").
- Konum ya da hedef kesin değilse önce `pafta --bolge` ile yakından bak; yine de belirsizse en makul yeri seç, `guven`
  "orta" ver. Varsayılan (0,0) konumuna çizim yapma.
- Revizyon üçgeni, antet revizyon satırı ve revizyon takip listesi için işlem yazma; araç kendisi yazar.
- Hücre sırası değişince seri numaraları ve grup sayfalarının antetindeki SN alanları araçça güncellenir; bunlar için
  işlem yazma.
- Hücre/ürün adı değişiyorsa: tablodaki yazı için `yazi_degistir` (`her_yerde: true`, `yakin` = hücre etiketi); ayrıca
  `ara` ile adın geçtiği diğer yazıları (grup sayfalarının antetindeki ürün adı gibi) bulup ayrı `yazi_degistir` yaz. Aynı
  adı taşıyan iki hücrenin ortak antetinde ad "No:1/2" gibi birleşik yazılır.
- Bir hücre sütununun üstüne yazılmış kısa bir kod ya da ad (ör. "VM3", "SP1") o hücrenin müşterideki kodudur: hücrenin
  tablodaki kodu/adı yazısına eklenir (örnek: "H01" → "H01 - VM3") ve aynı hücrenin başka paftalardaki aynı yazısı da
  değişir. Müşteri hücre için bir tanım yazmışsa ("incoming trafo") hücrenin tablodaki tanım satırı değişir.
- Notta ya da çizimde olmayan değeri uydurma: kullanıcıya sor; cevap yoksa `elle` + `guven: "dusuk"`.
- Not soru soruyor ya da bilgi istiyorsa ve çizim değişmeyecekse `islemler` boş, `tur` "Metin cevap".
- `yazisiz işaret` notu: müşteri yalnız bir çizgi/kutu koymuş. Neyi gösterdiği açık değilse `tur` "Soru / belirsiz".

## Revizeler (kullanıcının düzeltme istekleri)

Notlar uygulandıktan sonra, uygulanmış çizimin üzerine sırayla uygulanır. Kimlikleri `pafta --sonra` / `ara --sonra`
çıktısından al (eklenen yazılar yeni kimlikler alır).

```json
"revizeler": [
  {
    "no": 1001,
    "metin": "Kullanıcının isteği, olduğu gibi",
    "ozet_tr": "Eklenen not 3 mm sağa kaydırıldı.",
    "islemler": [{"islem": "tasi", "hedef": "T0680", "dx": 3, "sayfa": 1}],
    "cevaplar": [{"no": 2, "cevap_en": "Düzeltilmiş müşteri cevabı (isteğe bağlı)"}]
  }
]
```

- `no`: 1001, 1002, ... (not numaralarıyla çakışmasın). Önceki revizeleri silme; yenisini sona ekle.
- `cevaplar`: yalnız bir notun müşteri cevabını değiştirmek için.
- Yanlış olan bir notun kendi yorumuysa revize yerine o notun planını düzeltmek daha temizdir.
