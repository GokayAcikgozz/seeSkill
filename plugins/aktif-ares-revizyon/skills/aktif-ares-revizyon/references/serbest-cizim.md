# Serbest çizim (`betik` işlemi)

Hazır işlemlerin yetmediği her çizim işi bununla yapılır: yeni pafta, yeni sembol, tek hat şemasını yeniden çizmek,
görünüş/yerleşim çizimi, tablo, not kutusu, ok, kot, kullanıcı ne isterse (bir ev bile). Python betiği yazarsın; araç
betiği her `uygula`'da kaynak çizimin üzerinde çalıştırır, değişen yerlere revizyon üçgeni koyar ve rapora ekler.

## Plan işlemi

```json
{"islem": "betik", "sayfa": 4, "dosya": "betikler/not5.py", "aciklama_tr": "Tek hat şemasına parafudr eklendi"}
```

- Betiği `/mnt/data/aresrev/betikler/notN.py` dosyasına yaz (`dosya` çalışma klasörüne göre yol). Kısa betikse `"kod"`
  alanına da yazabilirsin.
- `sayfa`: betikteki `P` kaleminin sayfası. Yalnız yeni pafta açacaksan boş bırakılabilir.
- Betik hata verirse `uygula` çıktısında hatanın satırı görünür; düzeltip yeniden uygula. Kâğıdın dışına taşan çizim
  için de uyarı çıkar.

**Masaüstü eklentisinde** (`ares_uygula`) betik kısıtlıdır: yalnız `"kod"` alanıyla verilir (`dosya` okunmaz) ve yalnız çizim
yapabilir. Kullanılabilenler: `P`, `sayfa(n)`, `yeni_pafta(...)`, `SEMBOLLER`, `math` ve temel Python (döngü, koşul, liste, sözlük,
kendi fonksiyonların, `range`, `len`, `round`...). `import`, dosya/internet, `cizim`, `msp`, `ezdxf` ve `_` ile başlayan adlar
reddedilir; kalem yöntemleri her çizime yeter.

## Koordinatlar

- **Kâğıt mm**: paftanın sol üst köşesi (0, 0); x sağa, **y aşağı** artar. Kâğıt ölçüsü `P.W` x `P.H` (`pafta` çıktısında
  da yazar; A4 yatay 297 x 210, A3 yatay 420 x 297).
- Antet şeridi `P.antet_ust` mm'den aşağısıdır; çizimi onun üstündeki alana yap, kenarlardan ~10 mm pay bırak.
- Yazı listesi ve ızgara **yüzde** verir: `P.yuzde(x_yuzde, y_yuzde)` → mm.
- Açılar derece, saat yönünün tersine (0 = sağ, 90 = yukarı).
- Yazı yüksekliği mm (çizimdeki yazılar genelde 1.8-2.5 mm; başlıklar 3-3.5 mm).

## Hazır adlar

| Ad | Ne |
|---|---|
| `P` | işlemin sayfasının kalemi |
| `sayfa(n)` | n numaralı sayfanın kalemi (bir betikte birden çok sayfaya çizebilirsin) |
| `yeni_pafta(baslik, sablon=None)` | Antetiyle yeni pafta açar, kalemini döner. `sablon`: antedi kopyalanacak sayfa no (verilmezse işlemin sayfası). Başlık antetin TITLE alanına yazılır; grubun sayfa numarası/toplamı ve kapaktaki toplam sayfa güncellenir. Yeni pafta sona eklenir ve yeni bir sayfa numarası alır (çıktıda yazar). |
| `SEMBOLLER` | hazır sembol adları |
| `math`, `cizim`, `msp`, `ezdxf` | ileri kullanım: ezdxf ile doğrudan çalışmak (koordinatlar çizim biriminde; mümkünse kalemi kullan) |

## Kalem yöntemleri

Çizim (hepsi `renk=None, katman=None` alır; renk: "kırmızı", "mavi", "yeşil", "sarı", "turuncu", "mor", "gri", "siyah"
ya da ACI no; katman yoksa oluşturulur):

- `cizgi(x1, y1, x2, y2, kalinlik=0, tip=None)`: `kalinlik` mm (ör. bara için 1-1.5); `tip` çizimdeki çizgi tipi.
- `polilin([(x, y), ...], kapali=False, kalinlik=0)`
- `dikdortgen(x, y, genislik, yukseklik)`: (x, y) sol üst; genişlik sağa, yükseklik aşağı.
- `daire(x, y, cap)`, `yay(x, y, yaricap, bas_aci, bit_aci)`
- `ok(x1, y1, x2, y2, uc=2.5)`: ucu (x2, y2)'de.
- `tarama([(x, y), ...], renk=...)`: düz dolgu.
- `yazi(x, y, metin, yukseklik=2.5, hiza="sol"|"orta"|"sag", dikey="alt"|"orta"|"ust", aci=0, stil=None)`: (x, y)
  hizalama noktası; `\n` ile çok satır. Stil verilmezse paftada en çok kullanılan yazı stili.
- `yazi_genisligi(metin, yukseklik)`: yaklaşık genişlik (mm), yerleşim hesabı için.

Semboller ve bloklar:

- `sembol(tur, x, y, aci=0, olcek=1, etiket=None)`: hazır IEC tek hat sembolü. (x, y) **üst bağlantı noktası**, sembol
  aşağı uzanır (`aci=90` sağa, `aci=-90` sola). Döner `{"ust": (x, y), "alt": (x, y), "boy": mm, "blok": varlık}`:
  sembolleri `alt` noktasından zincirle. Türler (boy mm): `kesici` 20, `cekmeceli_kesici` 20, `ayirici` 20,
  `yuk_ayirici` 20, `toprak_ayirici` 18.4, `toprak` 6.4, `sigorta` 20, `akim_trafosu` 20, `gerilim_trafosu` 16.5,
  `trafo` 23, `parafudr` 17.4, `kondansator` 20, `reaktor` 20, `kablo_basligi` 12, `gerilim_gostergesi` 16.4, `motor` 15,
  `jenerator` 15, `role` 7, `yuk` 10.
- Çizimin kendi sembolleri önce gelir: projede aynı işi gören blok varsa (`pafta` çıktısındaki bloklar listesi,
  `P.bloklar()`), çizimin üslubuna uymak için onu kullan: `blok(ad, x, y, olcek=None, aci=0)` (ölçek verilmezse
  paftadaki bir örneğininki).
- Yeni sembol: `blok_tanimla(ad, ciz)`; `ciz(k)` fonksiyonu `k` kalemiyle (0, 0) ekleme noktalı mm koordinatında çizer;
  sonra `blok(ad, x, y, olcek=1)` ile istediğin kadar eklenir.

Var olanı değiştirme:

- `secim(x0, y0, x1, y1)`: dikdörtgenin TAMAMEN içindeki öğeler (antet/çerçeve hariç).
- `sil(öğeler)`, `sil_alan(x0, y0, x1, y1)`: siler, sayıyı döner.
- `tasi(öğeler, dx, dy, kopya=False)`, `tasi_alan(x0, y0, x1, y1, dx, dy, kopya=False)`: dx sağa, dy aşağı mm.
- `yazilar(x0, y0, x1, y1)`: yazılar `{"id", "yazi", "x", "y", "h", "varlik"}` (mm); `yazi_bul("T0123" | "yazı")`.
  Yazının içeriğini değiştirmek için betik yerine `yazi_degistir` işlemini kullan (revizyon izi doğru tutulur).

Revizyon üçgeni: verilmezse betiğin bu paftada değiştirdiği her şeyin çevresine bir üçgen konur. Değişiklik paftanın
birbirinden uzak yerlerindeyse her yer için `isaretle(x0, y0, x1, y1)` çağır, her birine ayrı üçgen konur. Yeni paftaya
üçgen konmaz (revizyon listesinde "yeni pafta" olarak geçer).

## Örnekler

Yeni tek hat paftası:

```python
K = yeni_pafta("Single Line Diagram / Tek Hat Şeması", sablon=4)
K.cizgi(30, 35, 260, 35, kalinlik=1.2)                     # bara
K.yazi(30, 32, "12kV 630A 25kA BUSBAR", yukseklik=3)
for n, x in enumerate((70, 140, 210), 1):
    a = K.sembol("ayirici", x, 35, etiket=f"Q{n}1")
    b = K.sembol("kesici", *a["alt"], etiket=f"Q{n}0")
    c = K.sembol("akim_trafosu", *b["alt"], etiket="200/5A")
    d = K.sembol("kablo_basligi", *c["alt"])
    K.yazi(x, d["alt"][1] + 4, f"H0{n}", yukseklik=3.5, hiza="orta", dikey="ust")
```

Var olan paftada bir bölgeyi yeniden çizmek (eski çizimi sil, yenisini koy):

```python
x0, y0 = P.yuzde(40, 20)
x1, y1 = P.yuzde(60, 55)
P.sil_alan(x0, y0, x1, y1)
s = P.sembol("parafudr", (x0 + x1) / 2, y0 + 5, etiket="F1")
```

Çizimde olmayan bir sembol:

```python
def priz(k):
    k.yay(0, 0, 3, 180, 360)
    k.cizgi(-3, 0, 3, 0)
    k.cizgi(0, 3, 0, 6)
P.blok_tanimla("AKTIF_PRIZ", priz)
P.blok("AKTIF_PRIZ", 120, 80, olcek=1)
```

## Çizim kalitesi

- Önce `pafta --sayfa N` (gerekirse `--bolge`) ile yerleşime ve boş alana bak; yeni çizim var olanla çakışmasın.
- Çizimin üslubuna uy: aynı yazı yüksekliği, hizalı yerleşim, eşit aralık, aynı katmanlar.
- Uyguladıktan sonra `kontrol/sayfaN-sonra.png` ve `pafta --sonra --sayfa N --bolge ...` ile bak; üst üste binme, taşma,
  kopuk bağlantı varsa betiği düzelt, yeniden uygula.
