# aktif-see-revizyon

SEE Electrical revizyon skill'inin (ChatGPT) programları.

ChatGPT masaüstü uygulaması skill'in talimatlarını kullanır ama programlarını kullanıcının bilgisayarına koymaz. Skill bu
yüzden programları, gerektiğinde bu deponun **Releases** bölümündeki `aktif-see-revizyon-s<N>.zip` dosyasından kendisi
indirir, SHA-256 parmak izini doğrular ve `%LOCALAPPDATA%\AktifSkills` altına kurar. Kullanıcının bir şey yapması
gerekmez.

- `SKILL.md`: ChatGPT'ye yüklenen talimatlar (yüklenen sürümde indirme adresi ve parmak izi doludur).
- `scripts/seerev.py`: araç; `scripts/seeyerel/`: SEE'yi süren yerel motor; `scripts/seemotor/`: dosya işleri;
  `scripts/see_eklenti/`: SEE eklentisinin kaynağı (ilk çalıştırmada bilgisayarda derlenir).
- Python paketleri (numpy, ezdxf, pymupdf, pillow, xlrd, xlwt) bilgisayara `seerev.py ortam --kur` ile kurulur.

Sürüm geçmişi: `DEGISIKLIKLER.md`.
