# Değişiklikler

## Sürüm 6 — 27.12.2026
- SEE'nin arayüz dili ne olursa olsun çalışır (Türkçe, İngilizce, Fransızca ...). Önceden Open Data, Bul ve Değiştir,
  özellik ve ipucu pencereleri İngilizce başlıklarıyla aranıyordu; Türkçe SEE'de "pencere açılmadı" deniyordu. Pencereler
  denetim kimlikleriyle, Excel sayfaları dosyanın kendi içindekiler sayfasıyla (Internal Data / İç Veriler) bulunur.
- Yeni işlem `alan_doldur`: bir alan, listedeki tüm satırlarda başka alanlardan tek işlemle doldurulur (ör. görünen
  açıklamaları İngilizce/Fransızca yapmak).
- SEE, kullanıcının tam Windows ortam değişkenleriyle başlatılır (ChatGPT uygulaması eklentiye kısaltılmış ortam veriyor).
- SEE uzun sürede açılırsa ekranda hangi pencerenin beklediği yazılır; tam lisanslı kullanıcıya deneme lisansı adımları
  söylenmez. Yarım açılmış SEE bırakılmaz.
- SEE "PDF başarısız" derse başarılı sayılmaz.
- SEE açılırken hata verip kapanırsa beklenmez; ekrandaki iletisi aynen söylenir.
- Çeviri isteğinde SEE'nin diline dokunulmaz; projedeki yazılar çevrilir.
- SEE kullanıcının ekranında hiç görünmez: Windows'un ayrı, görünmeyen bir masaüstünde çalışır (odak ve fare etkilenmez).
  İş yarıda kesilirse oradaki SEE de kapanır. Kullanıcının kendi açtığı bir SEE varsa eskisi gibi ona bağlanılır.
- Üç ve daha çok liste (ör. sayfa başlığı + bileşen + klemens) birlikte değişince bazıları SEE'de sessizce atlanıyordu:
  Excel sayfaları artık SEE'nin beklediği sırayla yazılıyor. Yine de atlanan olursa tek tek yeniden aktarılır.
- Sayfa başlığı için yanlış alan (120100) seçilirse plan SEE açılmadan reddedilir, doğru alan (120130) söylenir.
- Açıklamalar değişince eski yazının kaldığı liste sayfaları (Malzeme Listesi gibi) SEE'nin kendi "Oluştur" komutuyla,
  yalnız o liste türü için yenilenir. Sonuç PDF'ten denetlenir; liste boş ya da bozuk çıkarsa kaydedilmeden geri alınır ve
  ne yapılacağı bildirilir.
- Projenin yanında daha önce hazırlanmış bir revizyon varsa iş başlamadan kullanıcıya sorulur (baştan mı, üstüne mi).
  Önceden o dosya "zaten var" diye iş yapılmadan sunulabiliyordu. Eski bir işin sonucu yeniden okunursa eski olduğu söylenir.
- Deneme lisansının açılış penceresi "değerlendirme modunda devam" ile kendiliğinden geçilir (tam lisansta yoktur).
- Komutlar yalnız işin SEE'sine gider: bilgisayarda ikinci bir SEE açılırsa ona karışmaz.

## Sürüm 5 — 23.12.2026
- SEE eklentisinin iletişim kanalı ChatGPT'nin kısıtlı çalışma ortamına (sandbox) da açık: önceden yalnız okuma izni
  verdiği için "Permission denied \\.\pipe\AktifSeeKopru" hatası alınıyordu. Ağdan erişim kapalı. Eklenti ilk
  çalıştırmada kendiliğinden güncellenir (SEE kapalıyken).
- Açık SEE'de eski eklenti varsa ne yapılacağını söyleyen açık hata mesajı.

## Sürüm 4 — 23.12.2026
- Masaüstü uygulamasında program kurulumu (GitHub'dan indirme) skill'in olağan ilk adımı: ChatGPT kullanıcıdan onay ya da
  dosya beklemeden kurar.

## Sürüm 3 — 23.12.2026
- Masaüstü uygulamasında komutlar kullanıcının bilgisayarında çalışırken skill programları orada yoktu ("motor
  dosyalarına erişemiyorum"). Skill programlarını GitHub'daki deposundan (GokayAcikgozz/seeSkill) indirir, SHA-256 ile
  doğrular ve %LOCALAPPDATA%\AktifSkills altına kurar; sürümü eskiyse yeniler. `ortam` skill'in yerini ve sürümünü yazar.

## Sürüm 2 — 21.12.2026
- Yerel SEE modu: ChatGPT masaüstü uygulaması kodu SEE'nin kurulu olduğu Windows bilgisayarda çalıştırınca .sep doğrudan
  verilir. SEE gizli açılır (kopya üzerinde), listeler Open Data ile ve PDF SEE'nin Generate PDF'iyle alınır; plan SEE'de
  uygulanır (sembol ekle/sil/taşı, tel çiz/sil, yazı, Open Data alanları, proje bilgisi, antet), yeni revizyon .sep + .pdf
  asıl projenin yanına yazılır, değişen sayfaların yeni görüntüleri üretilir.
- Yeni komut `ortam` (mod ve bilgisayar durumu; `--kur` eksik Python paketlerini kurar), `hazirla --sep`, `sayfa --yeni`,
  `uygula --see-yok`. SEE eklentisinin kaynağı skill'de (scripts/see_eklenti), ilk çalıştırmada derlenir.
- Sayfa çizimi SEE'den doğrudan DXF olarak alınır (ek dönüştürücü gerekmez).
- `sembol_ekle.ozellikler` anahtarları SEE özellik kimliği olmalı (plan denetimi).

## Sürüm 1 — 17.12.2026
- İlk sürüm: Open Data dışa aktarımı + proje PDF'i girdi; Open Data içe aktarma dosyası (alanlar + antet revizyon satırı), Autogen dosyaları, işaretli PDF + adım listesi, rapor, cevap listesi; öğrenme ve kendini geliştirme.
