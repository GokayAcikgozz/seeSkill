# Aktif Skills

ChatGPT / Codex eklenti (plugin) deposu.

- `.agents/plugins/marketplace.json`: eklenti listesi.
- `plugins/aktif-see-revizyon/`: SEE Electrical şema projelerini müşteri notlarına göre revize eden skill ve programları.
  Sürüm geçmişi: `plugins/aktif-see-revizyon/skills/aktif-see-revizyon/DEGISIKLIKLER.md`.
- `plugins/aktif-ares-revizyon/`: ARES (DWG/DXF) proje çizimlerini arka planda revize eden skill ve programları. ARES
  Commander gerekmez ve açılmaz. Sürüm geçmişi: `plugins/aktif-ares-revizyon/skills/aktif-ares-revizyon/DEGISIKLIKLER.md`.
  İçindeki `dwg2dxf.wasm` GNU LibreDWG'dir (GPLv3); lisansı ve kaynağı `scripts/bin/`, derleme tarifi `libredwg-derleme/`
  klasöründedir. DWG yazmak için ODA File Converter, kullanıcının bilgisayarına üreticisinin sitesinden indirilir.

**Yerel araç sunucusu:** her eklenti, ChatGPT masaüstü uygulamasının başlattığı bir MCP sunucusu (`mcp/sunucu.py`) içerir.
Kullanıcının kendi yetkisiyle, komutların kısıtlı ortamının (sandbox) dışında çalışır; yalnız revizyon işlemlerini sunar, genel
komut çalıştırma aracı yoktur. Bilgisayarda Python 3, SEE eklentisi için ayrıca SEE Electrical kurulu olmalıdır.

**Çalışma alanına ekleme (yönetici):** ChatGPT'de Admin > Plugins > Add > Import marketplace, kaynak olarak bu deponun
adresi. Yeni sürümler günlük eşitlemeyle ya da "Sync now" ile gelir.

**Releases** bölümündeki `aktif-see-revizyon-s<N>.zip` dosyaları, skill eklenti olarak değil tek başına yüklendiğinde
kullanılır. Yayınlanmış dosyalar değiştirilmez: yüklü skill'ler onları SHA-256 parmak iziyle doğrular.
