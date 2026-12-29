# Değişiklikler

## Sürüm 2 — 29.12.2026
- ChatGPT masaüstü uygulaması için eklenti: yerel araç sunucusu (`ares_` araçları). Çizim ARES açılmadan, arka planda işlenir;
  ChatGPT fareyi kullanmaz.
- Masaüstünde sonuç asıl çizimin yanına yazılır: yeni DWG (asıl dosyanın sürümünde, yazıldıktan sonra geri okunup denetlenir),
  "www.aktif.net" filigranlı PDF ve rapor klasörü. Yalnız PDF basma aracı.
- Final revizyon: F kodu (7F), önceki revizyon satırlarını silme, açıklamayı aynen yazma, "PRELIMINARY DRAWING" damgasını kaldırma.
- DWG yazıcı (ODA File Converter) ilk kullanımda üreticisinden indirilir ve denenir; çalışmazsa nedeni söylenir, çizim DXF verilir.
- Dosyayı adıyla bulma; aynı projenin eski revizyonu varsa işe başlamadan kullanıcıya sorma; biçimi bozuk planı reddetme.

## Sürüm 1 — 16.12.2026
- İlk bağımsız sürüm (skill adı: aktif-ares-revizyon): DWG doğrudan okunur (LibreDWG), motor skill'in içinde (scripts/motor), öğrenme ve kendini geliştirme (ogren, gelistir).
