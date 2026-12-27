"""SEE pencerelerine Win32 mesajlarıyla erişim (ctypes).

Kurallar (kullanıcı isteği: SEE görünmesin, fare/odak alınmasın):
- Gerçek imleç ve klavye kullanılmaz; her şey PostMessage/SendMessage ile ilgili pencereye gönderilir.
- SEE ana penceresi gizli tutulur; açılan diyaloglar görünür olur olmaz ekran dışına taşınır.
- SEE "sistem DPI farkında" bir uygulamadır; koordinatlar onun uzayında olsun diye bu modüldeki tüm ölçüm ve mesajlar
  iş parçacığı DPI bağlamı SYSTEM_AWARE iken yapılır (`dpi_baglami`). DPI farkında olmayan bir süreçten bakınca görünüm
  1/ölçek oranında küçük görünür ve tıklar kayar (4 Ara 2026 testinde ölçek 1,25 idi).
- SEE'nin pencere başlıkları ve düğme yazıları arayüz diline göre değişir (Türkçe, Fransızca ... SEE); denetim kimlikleri
  her dilde aynıdır. Pencereler ve düğmeler yazılarıyla değil kimlikleriyle tanınır (`denetimli`, `onayla`).
"""
from __future__ import annotations

import contextlib
import ctypes
import ctypes.wintypes as wt
import subprocess
import time
from dataclasses import dataclass
from typing import Callable, Iterator

u32 = ctypes.WinDLL("user32", use_last_error=True)
gdi = ctypes.WinDLL("gdi32", use_last_error=True)

_ENUM = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
u32.EnumWindows.argtypes = [_ENUM, wt.LPARAM]
u32.EnumChildWindows.argtypes = [wt.HWND, _ENUM, wt.LPARAM]
u32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
u32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
u32.IsWindowVisible.argtypes = [wt.HWND]
u32.IsWindow.argtypes = [wt.HWND]
u32.IsWindowEnabled.argtypes = [wt.HWND]
u32.GetWindow.argtypes = [wt.HWND, wt.UINT]
u32.GetWindow.restype = wt.HWND
u32.GetDlgCtrlID.argtypes = [wt.HWND]
u32.GetDlgItem.argtypes = [wt.HWND, ctypes.c_int]
u32.GetDlgItem.restype = wt.HWND
u32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
u32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
u32.SendMessageW.restype = wt.LPARAM
u32.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT, ctypes.POINTER(ctypes.c_size_t)]
u32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
u32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
u32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
u32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
u32.FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
u32.FindWindowExW.restype = wt.HWND
u32.GetForegroundWindow.restype = wt.HWND
u32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
u32.GetDC.argtypes = [wt.HWND]
u32.GetDC.restype = wt.HDC
u32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
try:
    u32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    u32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    u32.GetDpiForWindow.argtypes = [wt.HWND]
    u32.GetDpiForWindow.restype = wt.UINT
except AttributeError:  # Windows 10 1607 öncesi
    pass

WM_SETTEXT, WM_GETTEXT, WM_GETTEXTLENGTH = 0x000C, 0x000D, 0x000E
WM_KEYDOWN, WM_KEYUP, WM_CHAR = 0x0100, 0x0101, 0x0102
WM_COMMAND = 0x0111
WM_CLOSE = 0x0010
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK = 0x0200, 0x0201, 0x0202, 0x0203
WM_SETFOCUS = 0x0007
WM_MDIGETACTIVE = 0x0229
BM_CLICK = 0x00F5
MK_LBUTTON = 0x0001
SWP_NOSIZE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x0001, 0x0004, 0x0010, 0x0040
EKRAN_DISI = (-32000, -32000)

DPI_SISTEM = ctypes.c_void_p(-2)  # DPI_AWARENESS_CONTEXT_SYSTEM_AWARE


@contextlib.contextmanager
def dpi_baglami() -> Iterator[None]:
    """Bu iş parçacığını SEE ile aynı DPI uzayına (sistem farkında) alır."""
    eski = None
    try:
        eski = u32.SetThreadDpiAwarenessContext(DPI_SISTEM)
    except AttributeError:
        pass
    try:
        yield
    finally:
        if eski:
            u32.SetThreadDpiAwarenessContext(ctypes.c_void_p(eski))


def metin(h) -> str:
    b = ctypes.create_unicode_buffer(1024)
    u32.GetWindowTextW(h, b, 1024)
    return b.value


def kontrol_metni(h) -> str:
    """Başka süreçteki bir denetimin metni (WM_GETTEXT; GetWindowText başka süreçte boş döner)."""
    n = u32.SendMessageW(h, WM_GETTEXTLENGTH, 0, 0)
    b = ctypes.create_unicode_buffer(int(n) + 1)
    u32.SendMessageW(h, WM_GETTEXT, int(n) + 1, ctypes.cast(b, ctypes.c_void_p).value)
    return b.value


def sinif(h) -> str:
    b = ctypes.create_unicode_buffer(256)
    u32.GetClassNameW(h, b, 256)
    return b.value


def surec(h) -> int:
    p = wt.DWORD()
    u32.GetWindowThreadProcessId(h, ctypes.byref(p))
    return p.value


def ust_pencereler(pid: int, yalniz_gorunur: bool = True) -> list[int]:
    r: list[int] = []

    def f(h, _l):
        if surec(h) == pid and (not yalniz_gorunur or u32.IsWindowVisible(h)):
            r.append(h)
        return True

    u32.EnumWindows(_ENUM(f), 0)
    return r


def cocuklar(h) -> list[int]:
    r: list[int] = []

    def f(c, _l):
        r.append(c)
        return True

    u32.EnumChildWindows(h, _ENUM(f), 0)
    return r


def xy(x: int, y: int) -> int:
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


@dataclass
class See:
    ana: int
    pid: int

    @staticmethod
    def bul() -> "See | None":
        bulunan: list[int] = []

        def f(h, _l):
            # proje açıkken "SEE Electrical - <proje>", kapalıyken yalnız "SEE Electrical"
            if metin(h).startswith("SEE Electrical") and sinif(h).startswith("Afx:"):
                bulunan.append(h)
            return True

        u32.EnumWindows(_ENUM(f), 0)
        return See(bulunan[0], surec(bulunan[0])) if bulunan else None

    # ---- ana pencere -----------------------------------------------------------
    def gizle(self) -> None:
        u32.ShowWindow(self.ana, 0)  # SW_HIDE

    def gorunur_mu(self) -> bool:
        return bool(u32.IsWindowVisible(self.ana))

    def goster(self) -> None:
        u32.ShowWindow(self.ana, 5)
        u32.ShowWindow(self.ana, 9)

    def ekran_disinda_goster(self, gen: int = 1600, yuk: int = 900) -> None:
        """Hata ayıklama/önizleme için: ana pencereyi etkinleştirmeden ekran dışında görünür yapar (görüntü alınabilir)."""
        with dpi_baglami():
            if u32.IsIconic(self.ana):
                # Simge durumundaki pencere SetWindowPos ile açılmaz (görüntü siyah kalır). Geri yükleme konumu
                # baştan ekran dışına ayarlanıp etkinleştirmeden (SW_SHOWNOACTIVATE) geri yüklenir: ekranda belirmez.
                class _Yer(ctypes.Structure):
                    _fields_ = [("length", wt.UINT), ("flags", wt.UINT), ("showCmd", wt.UINT),
                                ("ptMin", wt.POINT), ("ptMax", wt.POINT), ("rcNormal", wt.RECT)]

                yer = _Yer()
                yer.length = ctypes.sizeof(_Yer)
                u32.GetWindowPlacement(self.ana, ctypes.byref(yer))
                yer.showCmd = 4  # SW_SHOWNOACTIVATE
                yer.rcNormal = wt.RECT(-4000, 0, -4000 + gen, yuk)
                u32.SetWindowPlacement(self.ana, ctypes.byref(yer))
            u32.SetWindowPos(self.ana, 0, -4000, 0, gen, yuk, SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW)

    def komut(self, kimlik: int) -> None:
        u32.PostMessageW(self.ana, WM_COMMAND, kimlik, 0)

    def gorunum(self) -> int:
        mdi = u32.FindWindowExW(self.ana, None, "MDIClient", None)
        etkin = u32.SendMessageW(mdi, WM_MDIGETACTIVE, 0, 0) if mdi else 0
        for c in cocuklar(etkin or self.ana):
            if sinif(c) == "AfxFrameOrView140u":
                return c
        raise RuntimeError("SEE çizim görünümü bulunamadı (açık sayfa yok mu?)")

    # ---- diyaloglar --------------------------------------------------------------
    def diyaloglar(self) -> list[int]:
        return [h for h in ust_pencereler(self.pid) if sinif(h) == "#32770"]

    def diyalog_bekle(self, once: list[int] | set[int], kosul: Callable[[int], bool] | None = None,
                      sure: float = 10.0, ekran_disi: bool = True) -> int | None:
        """`once` listesinde olmayan (ve `kosul`a uyan) yeni bir #32770 diyaloğu bekler; bulunca ekran dışına alır."""
        once = set(once)
        bitis = time.monotonic() + sure
        while time.monotonic() < bitis:
            for h in self.diyaloglar():
                if h in once:
                    continue
                if kosul is None or kosul(h):
                    if ekran_disi:
                        ekrandan_al(h)
                    return h
            time.sleep(0.01)
        return None

    # ---- görünüm fare mesajları ------------------------------------------------------
    def tasi(self, x: int, y: int, gorunum: int | None = None) -> None:
        u32.PostMessageW(gorunum or self.gorunum(), WM_MOUSEMOVE, 0, xy(x, y))
        time.sleep(0.15)

    def tik(self, x: int, y: int, gorunum: int | None = None, isinma: bool = True) -> None:
        g = gorunum or self.gorunum()
        if isinma:  # SEE ilk tıktan önce birkaç fare hareketi bekliyor
            for dx, dy in ((-12, -6), (-5, -2), (0, 0)):
                self.tasi(x + dx, y + dy, g)
        u32.PostMessageW(g, WM_LBUTTONDOWN, MK_LBUTTON, xy(x, y))
        time.sleep(0.06)
        u32.PostMessageW(g, WM_LBUTTONUP, 0, xy(x, y))
        time.sleep(0.35)

    def cift_tik(self, x: int, y: int, gorunum: int | None = None) -> None:
        g = gorunum or self.gorunum()
        for dx, dy in ((-12, -6), (-5, -2)):
            self.tasi(x + dx, y + dy, g)
        for m, wp in ((WM_MOUSEMOVE, 0), (WM_LBUTTONDOWN, MK_LBUTTON), (WM_LBUTTONUP, 0),
                      (WM_LBUTTONDBLCLK, MK_LBUTTON), (WM_LBUTTONUP, 0)):
            u32.PostMessageW(g, m, wp, xy(x, y))
            time.sleep(0.04)

    def istemci_boyutu(self) -> tuple[int, int]:
        r = wt.RECT()
        with dpi_baglami():
            u32.GetClientRect(self.gorunum(), ctypes.byref(r))
        return r.right, r.bottom

    def goruntu(self, hwnd: int | None = None):
        """Pencerenin görüntüsü (PIL.Image). Gizli pencerede siyah döner; ekran dışında görünürken çalışır."""
        from PIL import Image

        h = hwnd or self.gorunum()
        with dpi_baglami():
            r = wt.RECT()
            u32.GetWindowRect(h, ctypes.byref(r))
            gen, yuk = r.right - r.left, r.bottom - r.top
            dc = u32.GetDC(h)
            mdc = gdi.CreateCompatibleDC(dc)
            bmp = gdi.CreateCompatibleBitmap(dc, gen, yuk)
            gdi.SelectObject(mdc, bmp)
            u32.PrintWindow(h, mdc, 2)

            class BIH(ctypes.Structure):
                _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                            ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                            ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                            ("biClrImportant", wt.DWORD)]

            bi = BIH(ctypes.sizeof(BIH), gen, -yuk, 1, 32, 0, 0, 0, 0, 0, 0)
            tampon = ctypes.create_string_buffer(gen * yuk * 4)
            gdi.GetDIBits(mdc, bmp, 0, yuk, tampon, ctypes.byref(bi), 0)
            gdi.DeleteObject(bmp)
            gdi.DeleteDC(mdc)
            u32.ReleaseDC(h, dc)
        return Image.frombuffer("RGBA", (gen, yuk), tampon, "raw", "BGRA", 0, 1).convert("RGB")


gdi.CreateCompatibleDC.argtypes = [wt.HDC]
gdi.CreateCompatibleDC.restype = wt.HDC
gdi.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
gdi.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi.SelectObject.restype = wt.HGDIOBJ
gdi.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]
gdi.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi.DeleteDC.argtypes = [wt.HDC]


def ekrandan_al(h) -> None:
    u32.SetWindowPos(h, 0, EKRAN_DISI[0], EKRAN_DISI[1], 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)


def dugme(dlg: int, kimlik: int) -> None:
    h = u32.GetDlgItem(dlg, kimlik)
    if not h:
        raise RuntimeError(f"Düğme {kimlik} bulunamadı ({metin(dlg)!r})")
    u32.PostMessageW(h, BM_CLICK, 0, 0)


def denetimli(dlg: int, *kimlikler: int) -> bool:
    """Pencerede bu denetim kimliklerinin hepsi var mı (SEE pencereleri dile bağlı olmadan böyle tanınır)."""
    return set(kimlikler) <= {u32.GetDlgCtrlID(c) for c in cocuklar(dlg)}


def onayla(dlg: int, iptal: str = "") -> bool:
    """Mesaj kutusunda Evet (6) ya da Tamam (1) düğmesine, tek düğmeliyse o düğmeye basar. Basacak düğme yoksa False.
    Windows tek "Tamam"lı kutuda düğmeye 2 (iptal) kimliği verir; yalnız iptal düğmesi olan ilerleme penceresi onunla
    karışmasın diye yazısı `iptal` olan tek düğmeye basılmaz."""
    dugmeler = {u32.GetDlgCtrlID(c): c for c in cocuklar(dlg) if sinif(c) == "Button"}
    h = dugmeler.get(6) or dugmeler.get(1)
    if not h and len(dugmeler) == 1:
        tek = next(iter(dugmeler.values()))
        h = tek if not iptal or kontrol_metni(tek).replace("&", "") != iptal.replace("&", "") else None
    if h:
        u32.PostMessageW(h, BM_CLICK, 0, 0)
    return bool(h)


def yaz(dlg: int, kimlik: int, deger: str) -> None:
    h = u32.GetDlgItem(dlg, kimlik)
    if not h:
        raise RuntimeError(f"Alan {kimlik} bulunamadı ({metin(dlg)!r})")
    b = ctypes.create_unicode_buffer(deger)
    u32.SendMessageW(h, WM_SETTEXT, 0, ctypes.cast(b, ctypes.c_void_p).value)


def denetimler(dlg: int) -> list[dict]:
    return [{"h": c, "id": u32.GetDlgCtrlID(c), "sinif": sinif(c), "metin": metin(c)} for c in cocuklar(dlg)]


def mesaj_kutusu_metni(dlg: int) -> str:
    parcalar = []
    for c in cocuklar(dlg):
        if sinif(c) in ("Static", "RICHEDIT50W") and u32.GetDlgCtrlID(c) in (65535, -1, 0xFFFF):
            t = kontrol_metni(c).strip()
            if t:
                parcalar.append(t)
    return " ".join(parcalar)


def erisim_metni(h: int) -> str:
    """Penceredeki yazılar, Windows erişilebilirlik arayüzüyle (salt okuma). SEE'nin lisans penceresi WPF'tir: başlığı boş,
    içindeki yazı ve düğmeler ayrı pencere değildir, yukarıdaki yollarla görünmez."""
    betik = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes;"
             f"$e=[Windows.Automation.AutomationElement]::FromHandle([IntPtr]{int(h)});"
             "$e.FindAll([Windows.Automation.TreeScope]::Descendants,[Windows.Automation.Condition]::TrueCondition)|"
             "%{$_.Current.Name}|?{$_}|select -Unique")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", betik], capture_output=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return ""
    return " | ".join(" ".join(s.split()) for s in r.stdout.decode("utf-8", "replace").splitlines() if s.strip())


def deneme_lisansini_gec(h: int) -> bool:
    """SEE'nin deneme lisansı penceresinde "değerlendirme modunda devam et"i seçip İleri'ye basar (kullanıcının isteği,
    27 Ara 2026). Yalnız bu iki düğme de varsa ve açıksa; kimlikleri her dilde aynıdır. Süresi dolmuş lisansta seçenek
    kapalıdır: dokunulmaz. Lisans etkinleştirmeye hiç dokunulmaz."""
    betik = ("Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes;"
             f"$e=[Windows.Automation.AutomationElement]::FromHandle([IntPtr]{int(h)});"
             "function B($k){$e.FindFirst([Windows.Automation.TreeScope]::Descendants,(New-Object "
             "Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::AutomationIdProperty,$k)))};"
             "$s=B 'RADIOBUTT_CONTINUE_EVALUATION';$i=B 'NEXT_BUTTON';"
             "if($s -and $i -and $s.Current.IsEnabled){"
             "$s.GetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern).Select();Start-Sleep -m 200;"
             "if($i.Current.IsEnabled){$i.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke();'GECILDI'}}")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", betik], capture_output=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return False
    return b"GECILDI" in r.stdout


def yanit_veriyor(h: int, ms: int = 500) -> bool:
    """Pencerenin iş parçacığı mesaj işliyor mu (SEE uzun bir işi yürütürken cevap vermez)."""
    sonuc = ctypes.c_size_t()
    return bool(u32.SendMessageTimeoutW(h, 0, 0, 0, 0x0002, ms, ctypes.byref(sonuc)))  # WM_NULL, SMTO_ABORTIFHUNG


def tus(h: int, vk: int) -> None:
    u32.PostMessageW(h, WM_KEYDOWN, vk, 1)
    u32.PostMessageW(h, WM_KEYUP, vk, 0xC0000001)
    time.sleep(0.06)


def karakterler(h: int, s: str) -> None:
    for ch in s:
        u32.PostMessageW(h, WM_CHAR, ord(ch), 1)
        time.sleep(0.03)


# ---------------------------------------------------------------------------- özellik ızgarası (GXWND)
def _izgara_hatlari(h: int) -> tuple[list[float], list[float]]:
    """Component Properties ızgarasının satır ve sütun çizgileri (istemci pikseli), ızgaranın kendi görüntüsünden."""
    import numpy as np

    img = np.asarray(See.goruntu(None, h).convert("L")).astype(int)  # type: ignore[arg-type]
    H, W = img.shape
    koyu = img < 200
    satirlar = [y for y in range(H) if koyu[y, : W // 2].mean() > 0.6]
    sutunlar = [x for x in range(W) if koyu[: min(H, 80), x].mean() > 0.5]

    def birlestir(v: list[int]) -> list[float]:
        gruplar: list[list[int]] = []
        for a in v:
            if gruplar and a - gruplar[-1][-1] <= 1:
                gruplar[-1].append(a)
            else:
                gruplar.append([a])
        return [sum(g) / len(g) for g in gruplar]

    return birlestir(satirlar), birlestir(sutunlar)


def _istemci_tik(h: int, x: float, y: float) -> None:
    for m, wp in ((WM_MOUSEMOVE, 0), (WM_LBUTTONDOWN, MK_LBUTTON), (WM_LBUTTONUP, 0)):
        u32.PostMessageW(h, m, wp, xy(int(x), int(y)))
        time.sleep(0.05)
    time.sleep(0.3)


def izgara_satir_sayisi(dlg: int, kimlik: int = 41004) -> int:
    """Özellik ızgarasındaki veri satırı sayısı (başlık hariç)."""
    satirlar, _ = _izgara_hatlari(u32.GetDlgItem(dlg, kimlik))
    return max(0, len(satirlar) - 3)  # üst kenar, başlık altı ve son satır altı çizgileri arasındaki satırlar


def izgara_yaz(dlg: int, satir: int, deger: str, onay_satiri: int, kimlik: int = 41004) -> None:
    """Özellik ızgarasında `satir`. veri satırının (1 = ilk) değer hücresine yazar: hücreye tık, eski metni sil
    (END + BACK/DELETE tuşları), yaz, başka bir satıra tıklayarak onayla. Pencere ekran dışında olabilir."""
    g = u32.GetDlgItem(dlg, kimlik)
    ys, xs = _izgara_hatlari(g)
    if len(ys) < satir + 2 or len(xs) < 3:
        raise RuntimeError("Özellik ızgarası okunamadı.")
    x = (xs[1] + xs[2]) / 2
    _istemci_tik(g, x, (ys[satir] + ys[satir + 1]) / 2)
    for vk in [0x23] + [0x08] * 24 + [0x2E] * 24:  # END, BACKSPACE, DELETE
        u32.PostMessageW(g, WM_KEYDOWN, vk, 1)
        time.sleep(0.01)
        u32.PostMessageW(g, WM_KEYUP, vk, 0xC0000001)
        time.sleep(0.01)
    karakterler(g, deger)
    time.sleep(0.2)
    _istemci_tik(g, x, (ys[onay_satiri] + ys[onay_satiri + 1]) / 2)
