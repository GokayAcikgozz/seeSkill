# Değişiklikler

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
