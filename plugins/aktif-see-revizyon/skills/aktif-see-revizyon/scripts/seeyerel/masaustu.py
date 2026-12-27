"""SEE'yi kullanıcının ekranında hiç göstermeden çalıştırmak: iş, Windows'ta ayrı (görünmeyen) bir masaüstünde yürür.

Bir sürecin bütün pencereleri başladığı masaüstünde açılır ve pencere mesajları yalnız aynı masaüstündeki süreçler arasında
geçer. Bu yüzden yalnız SEE değil, onu süren komut da orada başlatılır; SEE ve öbür alt süreçler masaüstünü ondan alır.
Kullanıcının masaüstü, odağı ve faresi hiç etkilenmez."""
from __future__ import annotations

import ctypes
import msvcrt
import os
import subprocess
import sys
import time
from ctypes import wintypes as wt

AD = "AktifSee"
ISARET = "AKTIF_SEE_GIZLI_MASAUSTU"  # alt süreçte 1: görünmeyen masaüstündeyiz
_TAM_YETKI = 0x10000000  # GENERIC_ALL


class _Baslangic(ctypes.Structure):  # STARTUPINFOW
    _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR), ("lpTitle", wt.LPWSTR),
                ("dwX", wt.DWORD), ("dwY", wt.DWORD), ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD),
                ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
                ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", wt.HANDLE), ("hStdOutput", wt.HANDLE),
                ("hStdError", wt.HANDLE)]


class _Surec(ctypes.Structure):  # PROCESS_INFORMATION
    _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE), ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]


class _IsSiniri(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [("sureler", ctypes.c_int64 * 2), ("LimitFlags", wt.DWORD), ("calisma", ctypes.c_size_t * 2),
                ("ActiveProcessLimit", wt.DWORD), ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD),
                ("SchedulingClass", wt.DWORD), ("io", ctypes.c_uint64 * 6), ("bellek", ctypes.c_size_t * 4)]


class _IsSayimi(ctypes.Structure):  # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
    _fields_ = [("sureler", ctypes.c_int64 * 4), ("TotalPageFaultCount", wt.DWORD), ("TotalProcesses", wt.DWORD),
                ("ActiveProcesses", wt.DWORD), ("TotalTerminatedProcesses", wt.DWORD)]


def gizli_mi() -> bool:
    return os.environ.get(ISARET) == "1"


def calistir(komut: list[str]) -> int | None:
    """Komutu görünmeyen masaüstünde çalıştırır, bitmesini bekler; çıktısı bu sürecin çıktısına gider. Döner: çıkış kodu;
    masaüstü oluşturulamazsa ya da süreç başlatılamazsa None (çağıran işi olağan yolla yapar).

    Alt süreçler bir iş nesnesine (job) bağlanır: bu süreç yarıda kesilirse (ör. ChatGPT kapatıldı) Windows onları da
    kapatır; kullanıcının göremediği bir SEE açık kalmaz. O SEE'de yalnız çalışma kopyası açıktır."""
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    u32.CreateDesktopW.argtypes = [wt.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.c_void_p]
    u32.CreateDesktopW.restype = wt.HANDLE
    u32.CloseDesktop.argtypes = [wt.HANDLE]
    k32.CreateProcessW.argtypes = [wt.LPCWSTR, wt.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wt.BOOL, wt.DWORD,
                                   ctypes.c_void_p, wt.LPCWSTR, ctypes.POINTER(_Baslangic), ctypes.POINTER(_Surec)]
    k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    k32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    k32.CloseHandle.argtypes = [wt.HANDLE]
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
    k32.CreateJobObjectW.restype = wt.HANDLE
    k32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
    k32.QueryInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p]
    k32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    k32.ResumeThread.argtypes = [wt.HANDLE]
    masa = u32.CreateDesktopW(AD, None, None, 0, _TAM_YETKI, None)
    if not masa:
        return None
    acilan = []
    isn = k32.CreateJobObjectW(None, None)
    if isn:
        sinir = _IsSiniri(LimitFlags=0x2000)  # KILL_ON_JOB_CLOSE
        k32.SetInformationJobObject(isn, 9, ctypes.byref(sinir), ctypes.sizeof(sinir))
    try:
        sys.stdout.flush()
        sys.stderr.flush()
        tutamac = []
        for akis in (sys.stdout, sys.stderr):
            fd = os.dup(akis.fileno())
            acilan.append(fd)
            h = msvcrt.get_osfhandle(fd)
            os.set_handle_inheritable(h, True)
            tutamac.append(h)
        bas = _Baslangic(cb=ctypes.sizeof(_Baslangic), lpDesktop=f"WinSta0\\{AD}", dwFlags=0x100,  # STARTF_USESTDHANDLES
                         hStdOutput=tutamac[0], hStdError=tutamac[1])
        ortam = dict(os.environ, **{ISARET: "1", "PYTHONIOENCODING": "utf-8"})
        blok = ctypes.create_unicode_buffer("".join(f"{a}={d}\0" for a, d in ortam.items()) + "\0")
        satir = ctypes.create_unicode_buffer(subprocess.list2cmdline(komut))
        s = _Surec()
        if not k32.CreateProcessW(None, satir, None, None, True, 0x08000404, blok, None,  # NO_WINDOW | UNICODE_ENV | SUSPENDED
                                  ctypes.byref(bas), ctypes.byref(s)):
            return None
        if isn:
            k32.AssignProcessToJobObject(isn, s.hProcess)
        k32.ResumeThread(s.hThread)
        k32.WaitForSingleObject(s.hProcess, 0xFFFFFFFF)
        kod = wt.DWORD()
        k32.GetExitCodeProcess(s.hProcess, ctypes.byref(kod))
        k32.CloseHandle(s.hThread)
        k32.CloseHandle(s.hProcess)
        sayim, bitis = _IsSayimi(), time.monotonic() + 30  # SEE kapanırken ayarlarını yazar: kendi kapanması beklenir
        while isn and time.monotonic() < bitis:
            if not k32.QueryInformationJobObject(isn, 1, ctypes.byref(sayim), ctypes.sizeof(sayim), None) \
                    or not sayim.ActiveProcesses:
                break
            time.sleep(0.2)
        return kod.value
    except (OSError, ValueError):
        return None
    finally:
        for fd in acilan:
            os.close(fd)
        if isn:
            k32.CloseHandle(isn)
        u32.CloseDesktop(masa)
