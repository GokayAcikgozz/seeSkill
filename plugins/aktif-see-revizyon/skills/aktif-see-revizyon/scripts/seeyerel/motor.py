"""SEE Electrical'da revizyon işlemlerini arka planda uygulayan motor.

SEE'yi motor kendisi başlatır (bkz. masaustu.py: görünmeyen masaüstü); AktifSeeKopru eklentisi yüklü olmalı. Motor projenin
çalışma kopyasını açar, ana pencereyi gizler ve işlemleri uygular:

| İşlem          | Yol                                                                         |
|----------------|-----------------------------------------------------------------------------|
| alan_degistir  | Open Data (Excel gidiş-dönüşü; `opendata.uygula`)                           |
| sembol_sil     | sayfa DXF'inden konum -> görünüme tık mesajı (seç) -> Sil (41033)             |
| sembol_tasi    | seç -> Taşı (41034) -> taban noktası -> hedef noktası                         |
| yazi_degistir  | Bul ve Değiştir (41231, Replace All; yalnız etkin sayfa) -> DXF ile doğrulama   |
| sembol_ekle    | köprü InsertSymbol (imleç modu) -> görünüme tık (yerleşim noktası = ilk uç)  |
|                | -> açılırsa Component Properties ızgarasına ad/uç no -> DXF ile doğrulama    |
| tel_ciz        | köprü InsertWire (köşe noktaları, tam mm) -> DXF ile doğrulama                |
| tel_sil        | tel parçasının ortasına tık (seç) -> Sil (41033) -> DXF ile doğrulama         |
| proje özelliği | köprü `proje_yaz` (antetteki revizyon satırları)                             |

Konum gerektiren işlemlerde SEE penceresi ekran DIŞINDA (görünmez bölgede) gösterilir: görüntü alınabilsin diye. Gerçek
fare/klavye kullanılmaz, SEE öne gelmez, odak alınmaz. Her işlem sonradan doğrulanır (DXF ya da Open Data tekrar okunur).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import kopru as see_kopru
from . import masaustu
from . import konum, opendata
from . import pencere as p

Log = Callable[[str], None]

KOMUT_SIL = 41033
KOMUT_TASI = 41034
KOMUT_PDF = 43834  # Export pages to PDF file (Generate PDF; bir sayfa açıkken çalışır)
KOMUT_BUL = 41231  # Find And Replace (yalnız serbest yazılar; bileşen etiketlerini bulmaz)
BM_SETCHECK = 0x00F1
BM_GETCHECK = 0x00F0
GW_OWNER = 4
SAYFA_LISTESI = 4001
IZGARA_MM = 5.0  # SEE şema ızgarası (taşımalar bu adıma yaslanır)
# n. revizyon satırı (1'den): 102100 + 60*(n-1) + alan
REV_TABAN, REV_ADIM, REV_SATIR_SAYISI = 102100, 60, 4
REV_ALANLARI = {"kod": 0, "tarih": 10, "tasarlayan": 20, "cizen": 30, "kontrol": 40, "onaylayan": 50}

UYGULANDI, UYARI, ELLE, HATA = "uygulandı", "kontrol edin", "elle yapılacak", "uygulanamadı"


class SeeHatasi(RuntimeError):
    pass


# SEE pencereleri denetim kimlikleriyle tanınır: başlıklar SEE'nin arayüz diline göre değişir (V8R4 kaynaklarında İngilizce
# ve Türkçe karşılaştırıldı, 27 Ara 2026: kimlikler aynı).
def _ipucu_penceresi(h: int) -> bool:  # Tip Of The Day / Günün İpucu
    return p.denetimli(h, 1, 198, 199, 201, 202)


def _bul_penceresi(h: int) -> bool:  # Find And Replace / Bul ve Değiştir
    return p.denetimli(h, 19330, 19331, 2155)


def _ozellik_penceresi(h: int) -> bool:  # Component Properties / Komponent Özellikleri (41004: özellik ızgarası)
    return p.denetimli(h, 41004, 1, 2) and not any(p.denetimli(h, k) for k in (41239, 17163, 19250))


def pdf_mesaji(metin: str) -> bool | None:
    """SEE'nin PDF sonucu: True başarılı, False başarısız, None başka bir mesaj."""
    if re.search(r"not successful|başarısız", metin, re.I):
        return False
    return True if re.search(r"success|başarılı", metin, re.I) else None


def _kullanici_ortami() -> dict[str, str]:
    """Kullanıcının tam Windows ortam değişkenleri. ChatGPT uygulaması eklentinin sürecine kısaltılmış bir ortam verir
    (COMPUTERNAME, CommonProgramFiles, PUBLIC, ALLUSERSPROFILE ... yok; ölçüldü, 27 Ara 2026); SEE kullanıcının kendi
    açtığı gibi başlasın diye eksikler Windows'tan tamamlanır."""
    ortam = dict(os.environ)
    try:
        k32, adv, ue = (ctypes.WinDLL(ad, use_last_error=True) for ad in ("kernel32", "advapi32", "userenv"))
        k32.GetCurrentProcess.restype = wt.HANDLE
        adv.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
        ue.CreateEnvironmentBlock.argtypes = [ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.BOOL]
        ue.DestroyEnvironmentBlock.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.argtypes = [wt.HANDLE]
        kimlik, blok = wt.HANDLE(), ctypes.c_void_p()
        if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x0008, ctypes.byref(kimlik)):  # TOKEN_QUERY
            return ortam
        try:
            if not ue.CreateEnvironmentBlock(ctypes.byref(blok), kimlik, False):
                return ortam
        finally:
            k32.CloseHandle(kimlik)
        var = {ad.upper() for ad in ortam}
        adres = blok.value
        while adres and (satir := ctypes.wstring_at(adres)):
            ad, _, deger = satir.partition("=")
            if ad and ad.upper() not in var:
                ortam[ad] = deger
            adres += ctypes.sizeof(ctypes.c_wchar) * (len(satir) + 1)
        ue.DestroyEnvironmentBlock(blok)
    except (OSError, AttributeError):
        pass
    return ortam


@dataclass
class Sayfa:
    sira: int  # belge listesindeki sıra (SEE'den basılan PDF'te sayfa no)
    kimlik: int  # köprünün sayfa kimliği ($PageCounter)
    tur: str  # Kind of Document
    kitap: str  # 120042: listelerde "Book Number"
    no: str  # 120010: türü içindeki sayfa no
    baslik: str

    @property
    def ad(self) -> str:
        return f"{self.tur} {self.no}" + (f" ({self.baslik})" if self.baslik else "")


@dataclass
class Sonuc:
    durum: str
    aciklama: str
    ayrinti: list[str] = field(default_factory=list)


def _ayni_yol(a: str | Path, b: str | Path) -> bool:
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return str(a).lower() == str(b).lower()


def see_exe() -> Path | None:
    """SEE.exe yolu: AKTIF_SEE_EXE ortam değişkeni, yoksa Program Files altındaki en yeni SEE Electrical sürümü."""
    ortam = os.environ.get("AKTIF_SEE_EXE")
    if ortam and Path(ortam).is_file():
        return Path(ortam)
    adaylar = []
    for kok in {os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), r"C:\Program Files (x86)"}:
        if kok and (Path(kok) / "IGE+XAO").is_dir():
            adaylar += sorted((Path(kok) / "IGE+XAO").glob("SEE Electrical*/SEE.exe"))
    return adaylar[-1] if adaylar else None


EKLENTI_CLSID = "{6E1B3C2A-4F7D-4B8E-9A51-2C7E0D9F3A11}"  # see_eklenti/derle.ps1 ile aynı
EKLENTI_KAYNAK = Path(__file__).resolve().parents[1] / "see_eklenti"  # skill: scripts/see_eklenti
EKLENTI_KLASORU = Path(os.environ.get("LOCALAPPDATA", "")) / "AktifSeeKopru"


def _kaynak_imzasi() -> str:
    import hashlib

    return hashlib.sha256((EKLENTI_KAYNAK / "AktifSeeKopru.cs").read_bytes()).hexdigest()


def eklenti_guncel() -> bool:
    """Kayıtlı eklenti bu skill'in kaynağından mı derlendi (başka bir sürümden kalmış olabilir)."""
    try:
        return (EKLENTI_KLASORU / "kaynak.sha256").read_text().strip() == _kaynak_imzasi()
    except OSError:
        return False


def eklenti_kurulu() -> bool:
    """Aktif köprü eklentisi bu kullanıcı için SEE'ye kayıtlı ve DLL'i yerinde mi."""
    import winreg

    dll = Path(os.environ.get("LOCALAPPDATA", "")) / "AktifSeeKopru" / "AktifSeeKopru.dll"
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Software\IGE+XAO\See Electrical\Addins\{EKLENTI_CLSID}"))
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\CLSID\{EKLENTI_CLSID}\InprocServer32"))
    except OSError:
        return False
    return dll.is_file()


def eklenti_kur(see_klasoru: Path, log: Log = print) -> None:
    """Köprü eklentisini derleyip yalnız bu kullanıcı için kaydeder (yönetici izni gerekmez; SEE kapalıyken)."""
    betik = EKLENTI_KAYNAK / "derle.ps1"
    if not betik.is_file():
        raise SeeHatasi(f"SEE eklentisinin kurulum dosyası bulunamadı: {betik}")
    log("  Aktif SEE eklentisi bu bilgisayara kuruluyor (bir kez)...")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(betik),
                            "-SeeKlasoru", str(see_klasoru)], capture_output=True, text=True, timeout=180,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as e:
        raise SeeHatasi(f"SEE eklentisi kurulamadı: {e}") from None
    if r.returncode != 0 or not eklenti_kurulu():
        raise SeeHatasi("SEE eklentisi kurulamadı: " + ((r.stderr or r.stdout or "").strip()[-600:] or f"çıkış {r.returncode}"))
    (EKLENTI_KLASORU / "kaynak.sha256").write_text(_kaynak_imzasi())
    log("  Eklenti kuruldu.")


def see_surecleri() -> list[int]:
    """Bu kullanıcı oturumunda çalışan SEE.exe süreçleri."""
    try:
        cikti = subprocess.run(["tasklist", "/FI", "IMAGENAME eq SEE.exe", "/FO", "CSV", "/NH"], capture_output=True,
                               text=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [int(r[1]) for r in (x.split('","') for x in cikti.splitlines()) if len(r) > 1 and r[1].isdigit()]


def _bosluk_duzelt(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def yazi_eslestir(yazilar: list[str], eski: str) -> tuple[str, int]:
    """`eski`nin sayfadaki gerçek yazımı ve kaç yazıda geçtiği. Önce birebir, sonra büyük/küçük harf ve boşluk farkı
    gözetmeden aranır (AI yazıyı PDF görüntüsünden okur; SEE'deki gerçek yazım kullanılmalı)."""
    eski = (eski or "").strip()
    if not eski:
        return "", 0
    n = sum(eski in y for y in yazilar)
    if n:
        return eski, n
    desen = re.compile(r"\s+".join(re.escape(w) for w in eski.split()), re.IGNORECASE)
    for y in yazilar:
        m = desen.search(y)
        if m:
            gercek = m.group(0)
            return gercek, sum(gercek in z for z in yazilar)
    return eski, 0


def _benzer(yazi: str, eski: str) -> bool:
    a = {w.lower() for w in re.findall(r"\w{3,}", eski)}
    return bool(a) and len(a & {w.lower() for w in re.findall(r"\w{3,}", yazi)}) >= max(1, len(a) // 2)


def izgara_hedefi(deger_mm: float, izgara: float = IZGARA_MM) -> float:
    """Taşımada imlecin gönderileceği koordinat: SEE (V8R4) imleci ızgaraya yaslarken negatif koordinatlarda sıfıra doğru
    keser (ölçüm, 4 Ara 2026: -40 mm hedef -35'e, -20 mm hedef -15'e düştü; pozitifler doğru). Bu yüzden istenen ızgara
    noktasının yaslanma aralığının ortası hedeflenir: n>0 için 5n, n=0 için -2,5, n<0 için 5n-5."""
    n = round(deger_mm / izgara)
    if n > 0:
        return n * izgara
    if n == 0:
        return -izgara / 2
    return n * izgara - izgara


def _bos_nokta(c: konum.SayfaCizimi, pay: float = 4.0) -> tuple[int, int] | None:
    """Sayfada sembol, tel ve yazıdan uzak, 5 mm'lik deneme teline yetecek tam mm bir nokta (çizim alanının içinde)."""
    kutular = [sb.kutu for sb in c.semboller]
    teller = c.teller
    yazilar = [(x, y) for _, x, y in c.konumlu_yazilar]
    def bos(x: float, y: float) -> bool:
        x0, y0, x1, y1 = x - pay, y - pay, x + 5 + pay, y + pay
        if any(k[0] < x1 and x0 < k[2] and k[1] < y1 and y0 < k[3] for k in kutular):
            return False
        for (ax, ay), (bx, by) in teller:
            if min(ax, bx) < x1 and x0 < max(ax, bx) and min(ay, by) < y1 and y0 < max(ay, by):
                return False
        return not any(x0 - 10 < tx < x1 + 10 and y0 - 3 < ty < y1 + 3 for tx, ty in yazilar)
    for y in range(int(c.yukseklik * 0.5), int(c.yukseklik * 0.12), -5):
        for x in range(int(c.genislik * 0.15), int(c.genislik * 0.85), 5):
            if bos(x, y):
                return x, y
    return None


def _parca_kapsaniyor(a: tuple[float, float], b: tuple[float, float], teller: list) -> bool:
    """(a)-(b) yatay/dikey parçası çizimdeki bir tel parçasının üzerinde mi (SEE uzun teli birleştirebilir)."""
    for p1, p2 in teller:
        if a[1] == b[1] == p1[1] == p2[1]:  # yatay
            lo, hi = sorted((p1[0], p2[0]))
            if lo - 0.05 <= min(a[0], b[0]) and max(a[0], b[0]) <= hi + 0.05:
                return True
        if a[0] == b[0] == p1[0] == p2[0]:  # dikey
            lo, hi = sorted((p1[1], p2[1]))
            if lo - 0.05 <= min(a[1], b[1]) and max(a[1], b[1]) <= hi + 0.05:
                return True
        if {a, b} == {tuple(p1), tuple(p2)}:
            return True
    return False


class SeeMotoru:
    def __init__(self, calisma: Path, log: Log = print):
        self.calisma = Path(calisma).resolve()
        self.calisma.mkdir(parents=True, exist_ok=True)
        self.log = log
        self.see: p.See | None = None
        self.k: float | None = None
        self.sayfalar: list[Sayfa] = []
        self._cizim_no = 0
        self._duzenlenebilir: dict[int, tuple[bool, str]] = {}
        self.see_bizim = False  # SEE'yi bu motor mu başlattı

    # ------------------------------------------------------------------ bağlantı / proje
    def baglan(self, baslat: bool = True, sure: float = 300) -> None:
        """SEE'ye bağlanır. SEE açık değilse program kendisi başlatır ve ana penceresini gizler (kullanıcı SEE'yi açmaz).
        Deneme lisansının açılış penceresi "değerlendirme modunda devam" ile geçilir; tam lisansta bu pencere çıkmaz."""
        self.see = p.See.bul()
        see_kopru.SAHIP = self.see.pid if self.see else 0
        if self.see is None:
            if not baslat:
                raise SeeHatasi("SEE Electrical açık değil.")
            self._see_baslat(sure)
        self._acilis_pencereleri()
        try:
            see_kopru.komut("ping", zaman_asimi=15)
        except see_kopru.SeeKopruHatasi as e:
            acik = self._acik_pencereler()
            if not self.see.gorunur_mu():
                # Gizli SEE'yi yalnız program bırakır (önceki bir denemede takılı kalmış; kullanıcı SEE'yi gizleyemez).
                # İçinde yalnız programın çalışma kopyası vardır: kapatılır, SEE yeniden başlatılır.
                self.log("Önceki denemeden kalan gizli SEE cevap vermiyor"
                         + (f" (SEE'de açık pencere: “{' / '.join(acik)}”)" if acik else "") + "; kapatılıp yeniden başlatılıyor.")
                self._sonlandir()
                if not baslat:
                    raise SeeHatasi("SEE Electrical açık değil.") from None
                self._see_baslat(sure)
                self._acilis_pencereleri()
            elif isinstance(e, see_kopru.SeeKopruIzin):
                raise SeeHatasi("Açık SEE'deki Aktif eklentisi eski sürüm: bu çalışma ortamının (sandbox) SEE'ye "
                                "yazmasına izin vermiyor. SEE'yi kapatın (kaydedilmemiş işiniz varsa önce kaydedin); "
                                "program SEE'yi kendisi açıp eklentiyi günceller.") from None
            elif isinstance(e, see_kopru.SeeKopruMesgul):
                raise SeeHatasi("SEE cevap vermiyor: SEE'de cevap bekleyen bir pencere var"
                                + (f" (“{' / '.join(acik)}”)" if acik else "")
                                + ". SEE'deki pencereyi kapatın (ya da SEE'yi kapatın) ve tekrar deneyin.") from None
            else:
                raise SeeHatasi("SEE açık ama Aktif eklentisi bu SEE'de yüklü değil (SEE eklentiyi açılışta yükler). "
                                "SEE'yi kapatın; program SEE'yi kendisi başlatacak. Sorun sürerse eklentinin kaydını "
                                f"yenileyin (see_eklenti/derle.ps1). Ayrıntı: {e}") from None
        if not p.u32.IsWindowEnabled(self.see.ana):
            acik = self._acik_pencereler()
            raise SeeHatasi("SEE'de cevap bekleyen bir pencere açık" + (f": “{' / '.join(acik)}”" if acik else "")
                            + ". Pencereyi kapatıp tekrar deneyin."
                            + (" (SEE Live Update SEE'nin kendi lisans/güncelleme penceresidir; program ona dokunmaz.)"
                               if any("Live Update" in a for a in acik) else ""))

    def _acilis_pencereleri(self, sure: float = 0.0) -> None:
        """SEE'nin açılışta gösterdiği "Tip Of The Day" (Günün İpucu) penceresi kapatılır (ipucu ayarına dokunulmaz).
        Açılış sırasında geç gelebildiği için `sure` sn izlenir."""
        assert self.see
        bitis = time.monotonic() + sure
        while True:
            for h in self.see.diyaloglar():
                if _ipucu_penceresi(h):
                    p.ekrandan_al(h)
                    p.dugme(h, 1)
                    self._bekle_kapansin(h, 5)
            if time.monotonic() >= bitis:
                return
            time.sleep(0.3)

    def _see_baslat(self, sure: float) -> None:
        exe = see_exe()
        if exe is None:
            raise SeeHatasi("SEE Electrical bu bilgisayarda bulunamadı (SEE.exe). Kurulu değilse kurun.")
        self.log(f"SEE Electrical arka planda başlatılıyor ({exe.parent.name})...")
        # SW_HIDE ile başlatma KULLANILMAZ: Windows onu sürecin ilk penceresine uygular, o da deneme lisansı penceresi
        # (7 Ara 2026: lisans penceresi görünmez oldu, SEE hiç açılmadı). Ana pencere belirir belirmez gizlenir.
        if see_surecleri():
            # SEE süreci var ama ana penceresi yok: açılıyor (ör. lisans penceresinde bekliyor). İkincisi başlatılmaz.
            self.log("  SEE zaten açılıyor; hazır olması bekleniyor.")
            surec = None
        else:
            if not eklenti_kurulu() or not eklenti_guncel():
                eklenti_kur(exe.parent, self.log)
            surec = subprocess.Popen([str(exe)], cwd=str(exe.parent), env=_kullanici_ortami(), close_fds=True)
            self.see_bizim = True
        basla = time.monotonic()
        bitis = basla + sure
        son_bakis, gorulen, kopru_hatasi = basla, None, ""
        son_yoklama, ileti, ileti_basi, kapandi = basla, [], None, ""
        denenen: dict[int, int] = {}
        while time.monotonic() < bitis:
            time.sleep(0.1)
            if time.monotonic() - son_yoklama > 2:  # SEE hata verip kapandıysa boşuna beklenmez, iletisi söylenir
                son_yoklama = time.monotonic()
                bekleyen = self._acilista_bekleyen(yalniz_ileti=True)
                ileti_basi = (ileti_basi or son_yoklama) if bekleyen else None
                ileti = bekleyen or ileti
                if (surec is None or surec.poll() is not None) and not see_surecleri():
                    kapandi = "SEE açılırken kendiliğinden kapandı."
                    break
                if ileti_basi and masaustu.gizli_mi() and son_yoklama - ileti_basi > 20:
                    kapandi = "SEE açılırken bir ileti gösterip cevap bekledi."  # kullanıcı göremez: beklemek boşuna
                    break
                self._deneme_lisansi(denenen)
            if time.monotonic() - son_bakis > 20:  # uzun sürüyorsa ekranda ne beklediği söylenir (değiştikçe)
                son_bakis = time.monotonic()
                acik = self._acilista_bekleyen()
                if acik != gorulen:
                    gorulen = acik
                    self.log(f"  SEE {son_bakis - basla:.0f} sn'dir açılıyor. " + (
                        f"SEE'nin açık penceresi: “{' / '.join(acik)}”." + (
                            " Bekleniyor." if masaustu.gizli_mi() else " Cevap istiyorsa kullanıcı cevaplamalı.") if acik
                        else "Cevap bekleyen pencere yok; kullanıcının bir şey yapması gerekmiyor, bekleniyor."))
            see = p.See.bul()
            if see is None:
                continue
            see.gizle()
            self.see, see_kopru.SAHIP = see, see.pid
            self._acilis_pencereleri()  # ipucu penceresi eklentinin cevap vermesini bekletmesin
            try:
                see_kopru.komut("ping", zaman_asimi=3)
            except see_kopru.SeeKopruHatasi as e:
                kopru_hatasi = str(e)
                continue
            for _ in range(10):  # MFC açılışın sonunda pencereyi yeniden gösterebiliyor
                time.sleep(0.3)
                see.gizle()
            self._acilis_pencereleri(sure=6)
            self.log("  SEE hazır (gizli).")
            return
        if kapandi:
            self._yarim_see_kapat(surec)
            raise SeeHatasi(kapandi + (f" İletisi: “{' / '.join(ileti)}”." if ileti else "")
                            + " Kullanıcı SEE'yi kendisi açıp açılabildiğine baksın (proje açmadan; SEE hangi dildeyse öyle "
                            "kalsın). Açılıyorsa aynı iş yeniden başlatılsın: program açık SEE'ye bağlanır.")
        acik = self._acilista_bekleyen()
        ana_acildi, self.see = self.see is not None, None
        neden = (f"SEE'nin açık penceresi: “{' / '.join(acik)}”" if acik
                 else f"SEE açıldı ama Aktif eklentisi cevap vermedi ({kopru_hatasi})" if ana_acildi
                 else "SEE'nin ana penceresi hiç açılmadı" if see_surecleri() else "SEE açılırken kapandı")
        self._yarim_see_kapat(surec)
        raise SeeHatasi(f"SEE {sure:.0f} sn içinde hazır olmadı. {neden}. Kullanıcı SEE'yi kendisi açsın (proje açmadan; SEE "
                        "hangi dildeyse öyle kalsın), sonra aynı iş yeniden başlatılsın: program açık SEE'ye bağlanır.")

    def _yarim_see_kapat(self, surec) -> None:
        """Bu motorun başlattığı, yarım açılmış SEE kalmasın: sonraki deneme ona takılır."""
        if surec is not None and surec.poll() is None:
            subprocess.run(["taskkill", "/PID", str(surec.pid), "/F"], capture_output=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.see, self.see_bizim, see_kopru.SAHIP = None, False, 0

    def _deneme_lisansi(self, denenen: dict[int, int]) -> None:
        for pid in see_surecleri():
            for h in p.ust_pencereler(pid):
                if p.sinif(h).startswith("HwndWrapper") and denenen.get(h, 0) < 3:
                    denenen[h] = denenen.get(h, 0) + 1
                    if p.deneme_lisansini_gec(h):
                        self.log("  Deneme lisansı penceresi geçildi (değerlendirme modunda devam).")

    @staticmethod
    def _acilista_bekleyen(yalniz_ileti: bool = False) -> list[str]:
        """Açılmakta olan SEE'nin ekranda duran pencerelerinin yazıları (lisans penceresi, uyarı ...).
        yalniz_ileti: yalnız ileti kutuları (#32770); sık yoklamak için ucuzdur."""
        yazilar = []
        for pid in see_surecleri():
            for h in p.ust_pencereler(pid):
                if yalniz_ileti and (p.sinif(h) != "#32770" or _ipucu_penceresi(h)):
                    continue
                parcalar = [p.metin(h)]
                if p.yanit_veriyor(h):  # yüklenirken cevap vermeyen pencereye metin sorulursa beklenir
                    parcalar += [p.kontrol_metni(c) for c in p.cocuklar(h) if p.sinif(c) in ("Static", "Button")]
                yazi = " | ".join(x for x in (" ".join(y.split()) for y in parcalar) if x)
                yazilar.append((yazi or (p.erisim_metni(h) if p.sinif(h).startswith("HwndWrapper") else ""))[:300])
        return [y for y in dict.fromkeys(yazilar) if y]

    def kapat(self) -> None:
        """İş bitince: açık proje kapatılır (çıktı dosyası kilitli kalmasın); SEE'yi program başlattıysa SEE de kapatılır."""
        if not self.see:
            return
        try:
            aktif = see_kopru.komut("aktif_proje", zaman_asimi=15)
            if aktif.get("var"):
                self._soru_izleyerek("kapat", 60)
        except (see_kopru.SeeKopruHatasi, SeeHatasi) as e:
            self.log(f"  Proje SEE'de kapatılamadı: {e}")
            if self.see_bizim and not self.see.gorunur_mu():
                # Programın gizli SEE'si takılı kaldı (ör. bir pencere cevap bekliyor): gizli ve açık bırakılmaz,
                # yoksa sonraki deneme "SEE cevap vermiyor" der. İçinde yalnız çalışma kopyası vardır.
                acik = self._acik_pencereler()
                self.log("  Programın başlattığı SEE kapatılıyor" + (f" (açık pencere: “{' / '.join(acik)}”)" if acik else "") + ".")
                self._sonlandir()
            return
        if self.see_bizim:
            p.u32.PostMessageW(self.see.ana, p.WM_CLOSE, 0, 0)
            self.see = None

    def _acik_pencereler(self) -> list[str]:
        """SEE'de açık diyalogların yazıları (hata iletisi/günlük için)."""
        if not self.see:
            return []
        try:
            # Diyaloglar (#32770) ve SEE'nin diğer görünür pencereleri (ör. "SEE Live Update" lisans sihirbazı)
            pencereler = [h for h in p.ust_pencereler(self.see.pid) if h != self.see.ana]
            yazilar = [" ".join((p.mesaj_kutusu_metni(h) or p.metin(h) or "").split())[:200] for h in pencereler]
            return [y for y in dict.fromkeys(yazilar) if y]
        except Exception:  # noqa: BLE001 — yalnız bilgi amaçlı
            return []

    def _sonlandir(self) -> None:
        """Takılı SEE sürecini kapatır (yalnız programın gizli SEE'si için kullanılır)."""
        assert self.see
        pid = self.see.pid
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=30,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        bitis = time.monotonic() + 20
        while pid in see_surecleri() and time.monotonic() < bitis:
            time.sleep(0.3)
        self.see = None
        self.see_bizim = False

    def proje_ac(self, sep: Path) -> None:
        """Projeyi (çalışma kopyası) açar. SEE'de başka proje açıksa kapatılır; SEE kaydetmeyi sorarsa iş durur ve
        soru ekranda kalır (kullanıcının projesi adına cevap verilmez)."""
        assert self.see
        aktif = see_kopru.komut("aktif_proje")
        if aktif.get("var") and aktif.get("yol") and _ayni_yol(aktif["yol"], sep):
            self.log("Proje SEE'de zaten açık.")
            self.see.gizle()
            return
        if aktif.get("var"):
            self.log(f"SEE'deki açık proje kapatılıyor: {aktif.get('ad') or aktif.get('yol')}")
            self._soru_izleyerek("kapat", 60)
        self.log(f"Çalışma kopyası SEE'de açılıyor: {sep.name}")
        self._soru_izleyerek("proje_ac", 300, yol=str(sep))
        aktif = see_kopru.komut("aktif_proje")
        if not (aktif.get("var") and _ayni_yol(aktif.get("yol", ""), sep)):
            raise SeeHatasi(f"Proje açılamadı: {sep}")
        self.see = p.See.bul() or self.see
        self.see.gizle()

    def _soru_izleyerek(self, komut: str, sinir: float, **alanlar) -> dict:
        """Köprü komutunu çalıştırır; bu sırada SEE bir soru penceresi açarsa dokunmadan hata verir."""
        assert self.see
        once = set(self.see.diyaloglar())
        sonuc: dict = {}

        def calis():
            try:
                sonuc["c"] = see_kopru.komut(komut, zaman_asimi=sinir, **alanlar)
            except Exception as e:  # noqa: BLE001
                sonuc["h"] = e

        t = threading.Thread(target=calis, daemon=True)
        t.start()
        while t.is_alive():
            t.join(0.3)
            yeni = [h for h in self.see.diyaloglar() if h not in once]
            if yeni and t.is_alive():
                metin = p.mesaj_kutusu_metni(yeni[0]) or p.metin(yeni[0])
                raise SeeHatasi(f"SEE bir soru sordu ve cevabınızı bekliyor: “{metin}”. SEE'de cevaplayıp tekrar deneyin.")
        if "h" in sonuc:
            raise SeeHatasi(str(sonuc["h"]))
        return sonuc.get("c") or {}

    def proje_kapat(self) -> None:
        """Açık projeyi kapatır (SEE açık kalır): .sep dosyası kopyalanabilsin/geri yüklenebilsin diye."""
        assert self.see
        aktif = see_kopru.komut("aktif_proje", zaman_asimi=15)
        if aktif.get("var"):
            self._soru_izleyerek("kapat", 60)

    def kaydet(self) -> None:
        see_kopru.komut("kaydet", zaman_asimi=300)

    def pdf_aktar(self, hedef: Path, sure: float = 1200) -> Path:
        """Projenin tüm sayfalarını SEE'nin kendi "Generate PDF" komutuyla basar (yazılar aranabilir, kâğıt 1:1).
        Pencere ekran dışında doldurulur; komut yalnız bir sayfa açıkken çalışır."""
        assert self.see
        hedef = Path(hedef).resolve()
        hedef.parent.mkdir(parents=True, exist_ok=True)
        hedef.unlink(missing_ok=True)
        if not self.sayfalar:
            self.sayfalari_oku()
        self.sayfa_ac(self.sayfalar[0])
        pid = self.see.pid
        once = set(p.ust_pencereler(pid, yalniz_gorunur=False))
        self.see.komut(KOMUT_PDF)
        dlg, bitis = None, time.monotonic() + 40
        while not dlg and time.monotonic() < bitis:
            time.sleep(0.3)
            for h in p.ust_pencereler(pid, yalniz_gorunur=False):
                if h not in once and p.sinif(h) == "#32770" and p.u32.GetDlgItem(h, 1021) and p.u32.GetDlgItem(h, 277):
                    dlg = h
                    break
        if not dlg:
            raise SeeHatasi("SEE PDF penceresini (Generate PDF) açmadı.")
        p.ekrandan_al(dlg)

        def isaretle(kimlik: int) -> None:
            c = p.u32.GetDlgItem(dlg, kimlik)
            if c and not p.u32.SendMessageW(c, BM_GETCHECK, 0, 0):
                p.u32.SendMessageW(c, p.BM_CLICK, 0, 0)

        p.yaz(dlg, 1021, str(hedef))
        isaretle(1040)  # Export all texts as searchable: araç yazıları PDF'ten okuyor
        # All (277): tüm sayfalar. Önceki seçim "All" kalsa bile sayfa listesi (222) "Active page"e göre dolu
        # gelebiliyor (21 Ara 2026: yeni PDF tek sayfa çıktı); önce Active page (278), sonra All tıklanıp liste yenilenir
        for kimlik in (278, 277):
            c = p.u32.GetDlgItem(dlg, kimlik)
            if c:
                p.u32.SendMessageW(c, p.BM_CLICK, 0, 0)
        time.sleep(0.3)
        satir = p.u32.SendMessageW(p.u32.GetDlgItem(dlg, 222), 0x1004, 0, 0)  # LVM_GETITEMCOUNT
        if satir < len(self.sayfalar):
            self.log(f"  UYARI: PDF penceresi {satir} sayfa gösteriyor (proje {len(self.sayfalar)} sayfa).")
        goruldu = set(p.ust_pencereler(pid, yalniz_gorunur=False))
        p.dugme(dlg, 1)  # Generate
        mesajlar: list[str] = []
        basarili = basarisiz = False
        son, durgun = -1, 0
        bitis = time.monotonic() + sure
        while time.monotonic() < bitis:
            time.sleep(0.5)
            for h in p.ust_pencereler(pid, yalniz_gorunur=False):
                if h in goruldu or h == dlg or p.sinif(h) != "#32770":
                    continue
                goruldu.add(h)
                p.ekrandan_al(h)
                metin = " ".join((p.mesaj_kutusu_metni(h) or p.metin(h) or "").split())
                mesajlar.append(metin)
                sonuc = pdf_mesaji(metin)
                basarili = basarili or bool(sonuc)
                basarisiz = basarisiz or sonuc is False
                p.dugme(h, 1) if p.u32.GetDlgItem(h, 1) else p.dugme(h, 2)
            if basarisiz:
                break
            if hedef.exists():
                boyut = hedef.stat().st_size
                durgun = durgun + 1 if boyut == son and boyut > 0 else 0
                son = boyut
                # SEE bitince "Export to PDF was successful" der; dosya sayfa aralarında uzun süre büyümeyebilir
                # (büyük kapak sayfası), o yüzden mesaj gelmeden yalnız çok uzun durgunlukta bırakılır
                if (basarili and durgun >= 2) or durgun >= 240:
                    break
        if p.u32.IsWindow(dlg):
            p.dugme(dlg, 2)  # Close
            self._bekle_kapansin(dlg, 10)
        self.gizle()
        if not hedef.exists() or hedef.stat().st_size == 0:
            raise SeeHatasi("SEE PDF üretmedi" + (f" (SEE: “{' / '.join(mesajlar)}”)" if mesajlar else "") + ".")
        if not basarili:
            self.log("  UYARI: SEE PDF'in bittiğini bildirmedi; PDF eksik olabilir"
                     + (f" (SEE: “{' / '.join(mesajlar)}”)" if mesajlar else "") + ".")
        return hedef

    def gizle(self) -> None:
        if self.see:
            self.see.gizle()

    # ------------------------------------------------------------------ sayfalar
    def sayfalari_oku(self) -> list[Sayfa]:
        v = opendata.disa_aktar(self.calisma / "sayfalar.xls", [SAYFA_LISTESI], self.log)
        t = v.liste(SAYFA_LISTESI)
        if t is None or "$PageCounter" not in t.alanlar:
            raise SeeHatasi("SEE sayfa listesi okunamadı (View, Documents).")
        self.sayfalar = []
        for n, s in enumerate(t.satirlar, 1):
            kimlik = t.deger(s, "$PageCounter")
            if not kimlik.isdigit():
                continue
            baslik = (t.deger(s, "120130") or t.deger(s, "120100")).replace("\r", " ").replace("\n", " ").strip()
            self.sayfalar.append(Sayfa(n, int(kimlik), t.deger(s, "180010"), t.deger(s, "120042"),
                                       t.deger(s, "120010"), baslik))
        return self.sayfalar

    def sayfa(self, sira: int) -> Sayfa:
        for s in self.sayfalar:
            if s.sira == sira:
                return s
        raise SeeHatasi(f"{sira}. sayfa projede yok (proje {len(self.sayfalar)} sayfa).")

    def sayfa_ac(self, s: Sayfa) -> None:
        r = see_kopru.komut("sayfa_ac", sayfa=s.kimlik)
        if not r.get("var"):
            raise SeeHatasi(f"Sayfa açılamadı: {s.ad}")
        time.sleep(0.8)
        aktif = see_kopru.komut("aktif_sayfa")
        if aktif.get("id") != s.kimlik:
            raise SeeHatasi(f"Sayfa etkinleşmedi: {s.ad} (etkin sayfa {aktif.get('id')})")

    # ------------------------------------------------------------------ konum gerektiren işlemler
    def _goster(self) -> None:
        """Ekran dışında görünür yap (görüntü alınabilsin); k bir kez ölçülür."""
        assert self.see
        if not self.see.gorunur_mu():
            self.see.ekran_disinda_goster()
            time.sleep(0.8)
        if self.k is None:
            self.k = konum.olcek_kalibre(self.see, self.log)
            self.log(f"  SEE görünüm ölçeği: {self.k:.3f}")

    def sayfa_cizimi(self, sira: int) -> konum.SayfaCizimi:
        """Sayfanın şu anki hali (DXF; önizleme ve yapay zekâ için yazı/sembol listesi)."""
        s = self.sayfa(sira)
        try:
            self.sayfa_ac(s)
            self._goster()
            return self._cizim(s)
        finally:
            self.gizle()

    def _cizim(self, s: Sayfa) -> konum.SayfaCizimi:
        self._cizim_no += 1
        return konum.sayfa_cizimi(self.see, self.calisma / "sayfalar", f"s{s.kimlik}-{self._cizim_no}")

    def _sec(self, s: Sayfa, urun: str) -> tuple[konum.SayfaCizimi, konum.Sembol, konum.Eslem]:
        """Sayfayı açar, sembolü bulup seçer (seçim vurgusu görüntüde doğrulanır)."""
        assert self.see
        self.sayfa_ac(s)
        self._goster()
        cizim = self._cizim(s)
        adaylar = cizim.bul(urun)
        if not adaylar:
            yakin = sorted({x.urun for x in cizim.semboller if x.urun})
            raise SeeHatasi(f"{s.ad}: '{urun}' sembolü yok. Sayfadaki semboller: {', '.join(yakin[:40])}")
        if len(adaylar) > 1:
            raise SeeHatasi(f"{s.ad}: '{urun}' adında {len(adaylar)} sembol var; hangisi olduğu belirsiz.")
        sembol = adaylar[0]
        e = konum.eslem_olustur(self.see, cizim, self.k or 1.0)
        once = konum.goruntu_dizisi(self.see)
        x, y = e.mesaj(*sembol.nokta)
        self.see.tik(x, y)
        time.sleep(0.4)
        sonra = konum.goruntu_dizisi(self.see)
        fark = konum.fark_kutusu(once, sonra)
        gx0, gy1 = e.goruntu(sembol.kutu[0], sembol.kutu[1])
        gx1, gy0 = e.goruntu(sembol.kutu[2], sembol.kutu[3])
        pay = 12
        if not fark or fark[2] < gx0 - pay or fark[0] > gx1 + pay or fark[3] < gy0 - pay or fark[1] > gy1 + pay:
            self._esc()
            raise SeeHatasi(f"{s.ad}: '{urun}' seçilemedi (seçim vurgusu görünmedi).")
        return cizim, sembol, e

    def _esc(self) -> None:
        assert self.see
        for _ in range(2):
            self.see.komut(konum.KOMUT_ESC)
            time.sleep(0.15)

    def _beklenmeyen_diyalog(self, once: set[int]) -> str:
        """İşlem sırasında açılan bilinmeyen pencereyi kapatır (İptal) ve metnini döndürür."""
        assert self.see
        for h in self.see.diyaloglar():
            if h in once:
                continue
            p.ekrandan_al(h)
            metin = p.mesaj_kutusu_metni(h) or p.metin(h)
            p.dugme(h, 2) if p.u32.GetDlgItem(h, 2) else p.dugme(h, 1)
            return metin
        return ""

    def sembol_sil(self, sira: int, urun: str) -> Sonuc:
        s = self.sayfa(sira)
        assert self.see
        try:
            _, sembol, _ = self._sec(s, urun)
            once = set(self.see.diyaloglar())
            self.see.komut(KOMUT_SIL)
            time.sleep(0.8)
            soru = self._beklenmeyen_diyalog(once)
            self._esc()
            if soru:
                return Sonuc(HATA, f"{s.ad}: '{urun}' silinmedi; SEE sordu: “{soru}”")
            kalan = self._cizim(s).bul(urun)
        finally:
            self.gizle()
        if kalan:
            return Sonuc(HATA, f"{s.ad}: '{urun}' silme komutundan sonra hâlâ sayfada (sayfa kilitli olabilir).")
        return Sonuc(UYGULANDI, f"{s.ad}: '{urun}' silindi.")

    def _tasi_bir(self, s: Sayfa, urun: str, dx_mm: float, dy_mm: float) -> tuple[konum.Sembol, list[konum.Sembol], str]:
        """Tek taşıma denemesi. SEE'de (V8R4) "Taşı" komutundan sonra ilk tık sürüklemeyi başlatır ve taban noktası her
        zaman sayfa orijinidir; ikinci tıkın sayfa koordinatı doğrudan kaydırma vektörü olur (ızgaraya yaslanır).
        Taşımadan sonra SEE bileşen özellik penceresini açabiliyor: değişiklik yapmadan OK ile kapatılır.
        Döner: (önceki sembol, sonraki eşleşmeler, SEE'nin beklenmeyen sorusu)."""
        assert self.see
        _, sembol, e = self._sec(s, urun)
        once = set(self.see.diyaloglar())
        self.see.komut(KOMUT_TASI)
        time.sleep(0.5)
        x0, y0 = e.mesaj(*sembol.nokta)
        x1, y1 = e.mesaj(izgara_hedefi(dx_mm), izgara_hedefi(dy_mm))
        self.see.tik(x0, y0)
        for t in (0.25, 0.5, 0.75):
            self.see.tasi(round(x0 + (x1 - x0) * t), round(y0 + (y1 - y0) * t))
        self.see.tik(x1, y1)
        time.sleep(0.8)
        soru = ""
        for h in self.see.diyaloglar():
            if h in once:
                continue
            p.ekrandan_al(h)
            if _ozellik_penceresi(h):
                p.dugme(h, 1)
                time.sleep(0.5)
            elif not soru:
                soru = p.mesaj_kutusu_metni(h) or p.metin(h)
                p.dugme(h, 2) if p.u32.GetDlgItem(h, 2) else p.dugme(h, 1)
        self._esc()
        return sembol, ([] if soru else self._cizim(s).bul(urun)), soru

    def sembol_tasi(self, sira: int, urun: str, dx_mm: float, dy_mm: float) -> Sonuc:
        """Sembolü (dx, dy) mm kaydırır (ızgaraya yuvarlanır); sonuç sayfa DXF'inden ölçülür, sapma varsa bir kez düzeltilir."""
        s = self.sayfa(sira)
        dx_mm, dy_mm = round(dx_mm / IZGARA_MM) * IZGARA_MM, round(dy_mm / IZGARA_MM) * IZGARA_MM
        if not dx_mm and not dy_mm:
            return Sonuc(ELLE, f"{s.ad}: '{urun}' için kaydırma ızgara adımından ({IZGARA_MM:g} mm) küçük.")
        try:
            ilk, yeni, soru = self._tasi_bir(s, urun, dx_mm, dy_mm)
            if soru:
                return Sonuc(HATA, f"{s.ad}: '{urun}' taşınmadı; SEE sordu: “{soru}”")
            for _ in range(2):  # SEE ilk taşımada bazen başka bir taban noktası alıyor: sonuç ölçülüp düzeltilir
                if soru or len(yeni) != 1:
                    break
                kx = dx_mm - (yeni[0].kutu[0] - ilk.kutu[0])
                ky = dy_mm - (yeni[0].kutu[1] - ilk.kutu[1])
                if abs(kx) <= 1 and abs(ky) <= 1:
                    break
                self.log(f"  {urun}: konum {kx:+.1f}, {ky:+.1f} mm sapmalı; düzeltiliyor.")
                _, yeni, soru = self._tasi_bir(s, urun, kx, ky)
        finally:
            self.gizle()
        if soru:
            return Sonuc(HATA, f"{s.ad}: '{urun}' düzeltme taşımasında SEE sordu: “{soru}”")
        if len(yeni) != 1:
            return Sonuc(HATA, f"{s.ad}: '{urun}' taşıma sonrası sayfada bulunamadı.")
        gx = yeni[0].kutu[0] - ilk.kutu[0]
        gy = yeni[0].kutu[1] - ilk.kutu[1]
        if abs(gx) < 0.5 and abs(gy) < 0.5:
            return Sonuc(HATA, f"{s.ad}: '{urun}' yerinden oynamadı (sayfa kilitli olabilir).")
        ayr = f"istenen ({dx_mm:+.1f}, {dy_mm:+.1f}) mm, gerçekleşen ({gx:+.1f}, {gy:+.1f}) mm"
        if abs(gx - dx_mm) > 3 or abs(gy - dy_mm) > 3:
            return Sonuc(UYARI, f"{s.ad}: '{urun}' taşındı ama konum farklı: {ayr}.")
        return Sonuc(UYGULANDI, f"{s.ad}: '{urun}' taşındı ({ayr}).")

    # ------------------------------------------------------------------ çizim: sembol / tel ekleme, tel silme
    def _yeni_diyaloglar(self, once: set[int]) -> list[int]:
        assert self.see
        return [h for h in self.see.diyaloglar() if h not in once]

    def sembol_ekle(self, sira: int, yol: str, x: float, y: float, urun: str, uclar: list[str] | None = None,
                    aciklama: str = "", beklenen_uclar: list[tuple[float, float]] | None = None,
                    ozellikler: dict | None = None) -> Sonuc:
        """Kütüphane sembolünü (x, y) mm noktasına (= ilk ucu) yerleştirir; ad (160010) ve açıklama (160030) köprüyle
        verilir. SEE bazı sembollerde (kontaklar) Component Properties penceresini açar ve adı varsayılanla ezer:
        o zaman ad ve uç numaraları ızgaraya yazılır. Sonuç DXF'ten doğrulanır."""
        s = self.sayfa(sira)
        assert self.see
        urun = urun.strip()
        uclar = [u.strip() for u in (uclar or [])]
        notlar: list[str] = []
        try:
            self.sayfa_ac(s)
            self._goster()
            once_c = self._cizim(s)
            e = konum.eslem_olustur(self.see, once_c, self.k or 1.0)
            onceki = {(sb.urun, tuple(round(v, 1) for v in sb.kutu)) for sb in once_c.semboller}
            once = set(self.see.diyaloglar())
            oz = {str(k): str(v) for k, v in (ozellikler or {}).items() if str(k).isdigit()}
            oz["160010"] = urun
            if aciklama.strip():
                oz["160030"] = aciklama.strip()
            for deneme in range(5):  # InsertSymbol Windows panosunu kullanır; pano başka programdaysa bekle
                try:
                    see_kopru.komut("sembol_ekle", sayfa=s.kimlik, yol=yol, imlec=True, urun=urun, ozellikler=oz)
                    break
                except see_kopru.SeeKopruHatasi as ex:
                    if "CLIPBRD" not in str(ex) or deneme == 4:
                        raise
                    time.sleep(1.5)
            time.sleep(0.8)
            mx, my = e.mesaj(x, y)
            self.see.tasi(mx - 20, my)
            self.see.tasi(mx, my)
            time.sleep(0.3)
            self.see.tik(mx, my)
            time.sleep(1.2)
            for h in self._yeni_diyaloglar(once):
                p.ekrandan_al(h)
                if _ozellik_penceresi(h):
                    time.sleep(0.4)
                    try:
                        satir = p.izgara_satir_sayisi(h)
                        p.izgara_yaz(h, 1, urun, satir)
                        # yalnız "Product, Connection 00.., Name Lock" düzeninde uç satırlarının yeri kesindir
                        if uclar and satir == len(uclar) + 2:
                            for i, u in enumerate(uclar):
                                p.izgara_yaz(h, 2 + i, u, satir)
                        elif uclar:
                            notlar.append("uç numaraları SEE'nin varsayılanında kaldı")
                    except (RuntimeError, OSError) as ex:
                        notlar.append(f"özellik penceresi doldurulamadı ({ex})")
                    p.dugme(h, 1)
                    time.sleep(0.8)
                else:
                    metin = p.mesaj_kutusu_metni(h) or p.metin(h)
                    p.dugme(h, 2) if p.u32.GetDlgItem(h, 2) else p.dugme(h, 1)
                    self._esc()
                    return Sonuc(HATA, f"{s.ad}: {urun} eklenemedi; SEE sordu: “{metin}”")
            self._esc()
            sonra_c = self._cizim(s)
        finally:
            self.gizle()
        yeniler = [sb for sb in sonra_c.semboller if (sb.urun, tuple(round(v, 1) for v in sb.kutu)) not in onceki]
        if not yeniler:
            return Sonuc(HATA, f"{s.ad}: {urun} eklenemedi (sayfa salt okunur olabilir: SEE deneme sürümünde 4. "
                               "sayfadan sonrası kilitlidir).")
        yeni = next((sb for sb in yeniler if sb.urun.strip() == urun), yeniler[0])
        if yeni.urun.strip() != urun:
            notlar.append(f"SEE adı “{yeni.urun.strip()}” verdi (istenen {urun})")
        if beklenen_uclar:
            gercek = {(round(ux, 1), round(uy, 1)) for ux, uy, _ in yeni.uclar}
            eksik = [b for b in beklenen_uclar if (round(b[0], 1), round(b[1], 1)) not in gercek]
            if eksik and yeni.uclar:
                notlar.append("uç konumu beklenenden farklı: " + ", ".join(f"({a:g},{b:g})" for a, b in eksik))
        gorulen = [n for _, _, n in yeni.uclar if n]
        if uclar and gorulen and sorted(gorulen) == sorted(uclar):
            notlar = [n for n in notlar if "uç numaraları" not in n]  # SEE'nin varsayılanı zaten istenenmiş
        if uclar and gorulen and sorted(gorulen) != sorted(uclar) and not any("uç numaraları" in n for n in notlar):
            notlar.append(f"uç numaraları SEE'de {'/'.join(gorulen)} (istenen {'/'.join(uclar)})")
        for k, v in (ozellikler or {}).items():  # sayfa DXF'inde görünen özellikler doğrulanır
            gercek = yeni.oznitelik.get(f"$TAG{k}")
            if gercek is not None and " ".join(str(gercek).split()) != " ".join(str(v).split()):
                notlar.append(f"özellik {k} SEE'de “{gercek}” (istenen “{v}”)")
        no = f", uçlar {'/'.join(gorulen or uclar)}" if uclar else ""
        metin = f"{s.ad}: {yeni.urun.strip()} eklendi ({x:g},{y:g}){no}"
        return Sonuc(UYARI, f"{metin}; {'; '.join(notlar)}.") if notlar else Sonuc(UYGULANDI, metin + ".")

    def duzenlenebilir_mi(self, sira: int) -> tuple[bool, str]:
        """Sayfaya çizim yapılabiliyor mu? SEE deneme sürümü (ve kilitli sayfalar) sayfayı salt okunur açar: tel
        aracı açılmaz, seçim yapılamaz; yalnız API'nin sembol ekleme yolu çalışır (bu da sayfada yarım iş bırakır).
        Boş bir yere 5 mm deneme teli çizilip silinerek anlaşılır. Döner: (düzenlenebilir, not)."""
        if sira in self._duzenlenebilir:
            return self._duzenlenebilir[sira]
        s = self.sayfa(sira)
        try:
            self.sayfa_ac(s)
            c = self._cizim(s)
        finally:
            self.gizle()
        nokta = _bos_nokta(c)
        if nokta is None:
            sonuc = (True, "")  # sınanamadı: işlemler kendi doğrulamalarıyla denenir
        else:
            a, b = nokta, (nokta[0] + 5, nokta[1])
            try:
                r = see_kopru.komut("tel_ekle", sayfa=s.kimlik, noktalar=[list(a), list(b)])
            except see_kopru.SeeKopruHatasi:
                r = {}
            finally:
                self.gizle()
            if not r.get("sonuc"):
                sonuc = (False, "")
            else:
                sil = self.tel_sil(sira, a, b)
                sonuc = (True, "" if sil.durum == UYGULANDI else
                         f"{s.ad}: düzenlenebilirlik sınaması için çizilen ({a[0]:g},{a[1]:g})-({b[0]:g},{b[1]:g}) "
                         "deneme teli silinemedi; elle silin.")
        self._duzenlenebilir[sira] = sonuc
        return sonuc

    def tel_ciz(self, sira: int, noktalar: list[tuple[float, float]], numara: str = "") -> Sonuc:
        """Köşe noktalarından geçen teli çizer (köprü InsertWire; noktalar tam mm). Tel ucu bir sembol ucuna denk
        gelirse SEE bağlantıyı kurar. Sonuç DXF'ten doğrulanır."""
        s = self.sayfa(sira)
        nk = [(float(a), float(b)) for a, b in noktalar]
        if len(nk) < 2:
            return Sonuc(HATA, f"{s.ad}: tel için en az iki nokta gerekir.")
        if any(abs(v - round(v)) > 0.01 for q in nk for v in q):
            return Sonuc(ELLE, f"{s.ad}: tel noktaları tam mm değil ({nk}); SEE API'si yalnız tam mm kabul ediyor.")
        try:
            self.sayfa_ac(s)
            r = see_kopru.komut("tel_ekle", sayfa=s.kimlik, noktalar=[[round(a), round(b)] for a, b in nk],
                                **({"numara": numara} if numara.strip() else {}))
            self._goster()
            sonra = self._cizim(s)
        finally:
            self.gizle()
        parcalar = {frozenset(t) for t in sonra.teller}
        eksik = [(a, b) for a, b in zip(nk, nk[1:]) if frozenset((a, b)) not in parcalar
                 and not _parca_kapsaniyor(a, b, sonra.teller)]
        yol = " → ".join(f"({a:g},{b:g})" for a, b in nk)
        if not r.get("sonuc"):
            return Sonuc(HATA, f"{s.ad}: tel çizilemedi {yol} (sayfa salt okunur olabilir).")
        if eksik:
            return Sonuc(UYARI, f"{s.ad}: tel çizildi ama {len(eksik)} parça çizimde görünmüyor: {yol}")
        return Sonuc(UYGULANDI, f"{s.ad}: tel çizildi {yol}" + (f" ({numara})" if numara.strip() else "") + ".")

    def tel_sil(self, sira: int, a: tuple[float, float], b: tuple[float, float]) -> Sonuc:
        """(a)-(b) tel parçasını içeren teli siler: parçanın ortasına tıklanır (seçim görüntüde doğrulanır), Sil."""
        s = self.sayfa(sira)
        assert self.see
        a, b = (float(a[0]), float(a[1])), (float(b[0]), float(b[1]))
        try:
            self.sayfa_ac(s)
            self._goster()
            once_c = self._cizim(s)
            if not _parca_kapsaniyor(a, b, once_c.teller):
                return Sonuc(HATA, f"{s.ad}: ({a[0]:g},{a[1]:g})-({b[0]:g},{b[1]:g}) tel parçası sayfada yok.")
            e = konum.eslem_olustur(self.see, once_c, self.k or 1.0)
            orta = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            img0 = konum.goruntu_dizisi(self.see)
            self.see.tik(*e.mesaj(*orta))
            time.sleep(0.4)
            fark = konum.fark_kutusu(img0, konum.goruntu_dizisi(self.see))
            if not fark:
                self._esc()
                return Sonuc(HATA, f"{s.ad}: tel seçilemedi (seçim vurgusu görünmedi).")
            once = set(self.see.diyaloglar())
            self.see.komut(KOMUT_SIL)
            time.sleep(0.8)
            soru = self._beklenmeyen_diyalog(once)
            self._esc()
            if soru:
                return Sonuc(HATA, f"{s.ad}: tel silinmedi; SEE sordu: “{soru}”")
            sonra_c = self._cizim(s)
        finally:
            self.gizle()
        giden = {frozenset(t) for t in once_c.teller} - {frozenset(t) for t in sonra_c.teller}
        if _parca_kapsaniyor(a, b, sonra_c.teller) or not giden:
            return Sonuc(HATA, f"{s.ad}: tel silme komutundan sonra hâlâ sayfada (sayfa kilitli olabilir).")
        return Sonuc(UYGULANDI, f"{s.ad}: ({a[0]:g},{a[1]:g})-({b[0]:g},{b[1]:g}) teli silindi ({len(giden)} parça).")

    # ------------------------------------------------------------------ serbest yazı
    def _bul_degistir(self, eski: str, yeni: str, buyuk_kucuk: bool = True, sure: float = 90) -> list[str]:
        """SEE'nin "Find And Replace" (41231) penceresiyle etkin sayfada Replace All. Döner: SEE'nin gösterdiği mesajlar.

        Dikkat (4 Ara 2026, SEE çöktü): Replace All sırasında SEE kendi "Find And Replace" kopyasını açıp iş bitince
        (8 sn'den de geç) bir mesaj kutusu gösterebiliyor. Mesaj kutusu açıkken sahibi olan pencereye İptal basmak SEE'yi
        düşürüyor. Bu yüzden: mesaj kutularına yalnız OK basılır ve kapanması beklenir; "Find And Replace" pencereleri en
        sonda, yalnız etkinse (üstünde kalıcı mesaj yoksa) ve birer birer kapatılır; tanınmayan pencerelere dokunulmaz."""
        assert self.see
        self._esc()
        once = set(self.see.diyaloglar())
        self.see.komut(KOMUT_BUL)
        d = self.see.diyalog_bekle(once, _bul_penceresi, sure=15)
        if not d:
            raise SeeHatasi("SEE'de Bul ve Değiştir penceresi açılmadı.")
        bul_pencereleri = [d]
        mesajlar: list[str] = []
        try:
            p.yaz(d, 19330, eski)
            p.yaz(d, 19331, yeni)
            for kimlik, isaret in ((41503, buyuk_kucuk), (41504, False), (2128, False)):
                h = p.u32.GetDlgItem(d, kimlik)
                if h:
                    p.u32.SendMessageW(h, BM_SETCHECK, 1 if isaret else 0, 0)
            goruldu = set(self.see.diyaloglar())
            p.dugme(d, 2155)
            # SEE iş bitince bazen mesaj kutusu gösteriyor, bazen göstermiyor (4 Ara 2026). Bitiş: mesajdan sonra 2 sn
            # sessizlik; mesaj yoksa SEE yeniden mesaj işler hâle geldikten (meşgul değil) sonra 5 sn sessizlik.
            basla = son = time.monotonic()
            while True:
                time.sleep(0.3)
                simdi = time.monotonic()
                for h in self.see.diyaloglar():
                    if h in goruldu:
                        continue
                    goruldu.add(h)
                    p.ekrandan_al(h)
                    son = time.monotonic()
                    if _bul_penceresi(h):
                        bul_pencereleri.append(h)
                        continue
                    metin = p.mesaj_kutusu_metni(h)
                    if not metin:  # mesaj kutusu değil: dokunma
                        self.log(f"  (Bul ve Değiştir: tanınmayan pencere “{p.metin(h)}”, dokunulmadı)")
                        continue
                    mesajlar.append(metin)
                    self._mesaj_kapat(h)
                    son = time.monotonic()
                if mesajlar and simdi - son > 2.0:
                    break
                # Replace All sırasında SEE pencereyi yeniden oluşturabiliyor: eski tutamaç ölü olabilir, yalnız canlılar sorulur
                bos = p.yanit_veriyor(self.see.ana) and all(p.yanit_veriyor(h) for h in bul_pencereleri if p.u32.IsWindow(h))
                if not mesajlar and simdi - basla > 2.0 and bos:
                    if simdi - son > 5.0:
                        break
                else:
                    son = son if mesajlar else simdi
                if not mesajlar and simdi - basla > sure:
                    self.log("  (Bul ve Değiştir: SEE sonuç mesajı göstermedi)")
                    break
            return mesajlar
        finally:
            for h in reversed(bul_pencereleri):
                self._pencere_kapat(h)
            self._gec_mesajlar(mesajlar, set(bul_pencereleri))

    def _gec_mesajlar(self, mesajlar: list[str], haric: set[int], sure: float = 6.0) -> None:
        """Pencere kapandıktan sonra gelen geç sonuç mesajlarını (yalnız mesaj kutuları) OK ile kapatır."""
        assert self.see
        bitis = time.monotonic() + sure
        while time.monotonic() < bitis:
            for h in self.see.diyaloglar():
                if h in haric or _bul_penceresi(h):
                    continue
                metin = p.mesaj_kutusu_metni(h)
                if metin:
                    p.ekrandan_al(h)
                    mesajlar.append(metin)
                    self._mesaj_kapat(h)
                haric.add(h)
            time.sleep(0.3)

    @staticmethod
    def _bekle_kapansin(h: int, sure: float) -> bool:
        bitis = time.monotonic() + sure
        while time.monotonic() < bitis:
            if not p.u32.IsWindow(h):
                return True
            time.sleep(0.1)
        return not p.u32.IsWindow(h)

    def _mesaj_kapat(self, h: int) -> None:
        for kimlik in (1, 2):
            if p.u32.IsWindow(h) and p.u32.GetDlgItem(h, kimlik):
                p.dugme(h, kimlik)
                if self._bekle_kapansin(h, 5):
                    return
        if p.u32.IsWindow(h):
            self.log(f"  (mesaj kutusu kapanmadı: “{p.mesaj_kutusu_metni(h)}”)")

    def _pencere_kapat(self, h: int) -> None:
        """Bul ve Değiştir penceresini İptal ile kapatır; üstünde kalıcı (modal) bir pencere varken dokunmaz."""
        if not p.u32.IsWindow(h):
            return
        bitis = time.monotonic() + 10
        while p.u32.IsWindow(h) and not p.u32.IsWindowEnabled(h) and time.monotonic() < bitis:
            # üstte mesaj kutusu var: önce o (yalnız OK) kapatılır
            for m in self.see.diyaloglar() if self.see else []:
                if m != h and p.u32.GetWindow(m, GW_OWNER) == h and p.mesaj_kutusu_metni(m):
                    self._mesaj_kapat(m)
            time.sleep(0.3)
        if not p.u32.IsWindow(h):
            return
        if not p.u32.IsWindowEnabled(h):
            self.log("  (Bul ve Değiştir penceresi meşgul; açık bırakıldı)")
            return
        if p.u32.GetDlgItem(h, 2):
            p.dugme(h, 2)
            self._bekle_kapansin(h, 5)

    def metin_degistir(self, sira: int, eski: str, yeni: str) -> Sonuc:
        """Sayfadaki serbest yazıda `eski` -> `yeni` (SEE Bul ve Değiştir, yalnız o sayfa); sonuç sayfa DXF'inden doğrulanır.
        Bileşen/klemens etiketleri serbest yazı değildir: onlar alan_degistir ile değişir."""
        s = self.sayfa(sira)
        if not eski.strip():
            return Sonuc(HATA, f"{s.ad}: değiştirilecek yazı verilmedi.")
        try:
            self.sayfa_ac(s)
            self._goster()
            once = self._cizim(s).yazilar
            gercek, sayi = yazi_eslestir(once, eski)
            if not sayi:
                benzer = [y for y in once if _benzer(y, eski)][:5]
                return Sonuc(HATA, f"{s.ad}: “{eski}” serbest yazısı sayfada yok"
                                   + (f" (benzerleri: {' / '.join(benzer)})" if benzer else "")
                                   + ". Bileşen etiketiyse alan değişikliği gerekir.")
            mesajlar = self._bul_degistir(gercek, yeni)
            self.sayfa_ac(s)
            sonra = self._cizim(s).yazilar
        finally:
            self.gizle()
        ek = f" SEE: “{' / '.join(mesajlar)}”" if mesajlar else ""
        kalan = sum(gercek in y for y in sonra)
        yeni_sayi = sum(yeni in y for y in sonra) if yeni else sayi - kalan
        if gercek in yeni:
            tamam = yeni_sayi >= sayi
        else:
            tamam = kalan == 0 and (yeni_sayi >= 1 or not yeni)
        if tamam:
            return Sonuc(UYGULANDI, f"{s.ad}: “{gercek}” → “{yeni}” ({sayi} yazı).")
        if kalan == sayi and gercek not in yeni:
            return Sonuc(HATA, f"{s.ad}: “{gercek}” değişmedi (sayfa kilitli olabilir).{ek}")
        return Sonuc(UYARI, f"{s.ad}: “{gercek}” → “{yeni}” kısmen uygulandı ({sayi - kalan}/{sayi}).{ek}")

    # ------------------------------------------------------------------ Open Data ve proje özellikleri
    def alanlari_degistir(self, degisiklikler: list[opendata.Degisiklik]) -> list[opendata.DegisiklikSonucu]:
        if not degisiklikler:
            return []
        sonuclar, _, _ = opendata.uygula(degisiklikler, self.calisma, self.log)
        return sonuclar

    def proje_ozellikleri(self, kimlikler: list[int]) -> dict[int, str]:
        if not kimlikler:
            return {}
        r = see_kopru.komut("proje_oku", idler=kimlikler)
        return {int(k): str(v or "") for k, v in (r.get("ozellikler") or {}).items()}

    def proje_ozelligi_yaz(self, kimlik: int, metin: str) -> bool:
        r = see_kopru.komut("proje_yaz", id=kimlik, metin=metin)
        return str(r.get("okunan", "")) == metin

    def revizyon_satirlari(self) -> list[dict]:
        ids = [REV_TABAN + REV_ADIM * n + a for n in range(REV_SATIR_SAYISI) for a in REV_ALANLARI.values()]
        oz = self.proje_ozellikleri(ids)
        return [{ad: oz.get(REV_TABAN + REV_ADIM * n + a, "") for ad, a in REV_ALANLARI.items()}
                for n in range(REV_SATIR_SAYISI)]

    def revizyon_yaz(self, rev: dict) -> Sonuc:
        """Antetin revizyon tablosuna yeni satır (aynı kodlu satır varsa o satır güncellenir)."""
        satirlar = self.revizyon_satirlari()
        n = next((i for i, s in enumerate(satirlar) if s["kod"].strip() == rev["kod"]), None)
        if n is None:
            n = next((i for i, s in enumerate(satirlar) if not s["kod"].strip()), None)
        if n is None:
            return Sonuc(ELLE, f"Antetteki {REV_SATIR_SAYISI} revizyon satırı dolu; {rev['kod']} revizyonunu elle yazın.")
        yazilan, hatali = [], []
        for ad, a in REV_ALANLARI.items():
            deger = str(rev.get(ad) or "")
            if not deger:
                continue
            (yazilan if self.proje_ozelligi_yaz(REV_TABAN + REV_ADIM * n + a, deger) else hatali).append(ad)
        try:
            see_kopru.komut("yenile", zaman_asimi=300)
        except see_kopru.SeeKopruHatasi as e:
            self.log(f"  antetler yenilenemedi: {e}")
        if hatali:
            return Sonuc(UYARI, f"Antet revizyon satırı {n + 1}: {', '.join(hatali)} yazılamadı.")
        return Sonuc(UYGULANDI, f"Antet revizyon satırı {n + 1}: {rev['kod']} {rev.get('tarih', '')} yazıldı.")
