# Aktif Skills

ChatGPT / Codex eklenti (plugin) deposu.

- `.agents/plugins/marketplace.json`: eklenti listesi.
- `plugins/aktif-see-revizyon/`: SEE Electrical şema projelerini müşteri notlarına göre revize eden skill ve programları.
  Sürüm geçmişi: `plugins/aktif-see-revizyon/skills/aktif-see-revizyon/DEGISIKLIKLER.md`.

**Yerel araç sunucusu:** eklenti, ChatGPT masaüstü uygulamasının başlattığı bir MCP sunucusu (`mcp/sunucu.py`) içerir.
Kullanıcının kendi yetkisiyle, komutların kısıtlı ortamının (sandbox) dışında çalışır; yalnız SEE revizyon işlemlerini
sunar, genel komut çalıştırma aracı yoktur. Python 3 ve SEE Electrical bilgisayarda kurulu olmalıdır.

**Çalışma alanına ekleme (yönetici):** ChatGPT'de Admin > Plugins > Add > Import marketplace, kaynak olarak bu deponun
adresi. Yeni sürümler günlük eşitlemeyle ya da "Sync now" ile gelir.

**Releases** bölümündeki `aktif-see-revizyon-s<N>.zip` dosyaları, skill eklenti olarak değil tek başına yüklendiğinde
kullanılır. Yayınlanmış dosyalar değiştirilmez: yüklü skill'ler onları SHA-256 parmak iziyle doğrular.
