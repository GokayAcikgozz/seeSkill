"""SEE Electrical koprusu istemcisi (deneysel).

SEE'nin icinde calisan eklentiyle (see_eklenti/AktifSeeKopru.cs) "\\\\.\\pipe\\AktifSeeKopru"
borusu uzerinden konusur: her istekte tek satir JSON gonderir, tek satir JSON alir.
SEE acik olmali ve eklenti kayitli olmali (see_eklenti/derle.ps1).

Komut satiri:
    python -m revizyon.see_kopru ping
    python -m revizyon.see_kopru aktif_proje
    python -m revizyon.see_kopru proje_ac "C:\\...\\proje.sep"
    python -m revizyon.see_kopru proje_oku 100000 130000
    python -m revizyon.see_kopru sayfa_oku 1 100000 130000
    python -m revizyon.see_kopru ham '{"komut": "sayfa_yaz", "sayfa": 1, "id": 120100, "metin": "X"}'
"""
from __future__ import annotations

import json
import sys
import threading
import time

BORU = r"\\.\pipe\AktifSeeKopru"


class SeeKopruHatasi(RuntimeError):
    pass


class SeeKopruMesgul(SeeKopruHatasi):
    """Boru var (eklenti yuklu) ama tek baglantisi baska bir istekte: SEE onceki bir komutta takili
    (cogunlukla SEE'de cevap bekleyen bir pencere var, eklenti SEE arayuzunu bekliyor)."""


class SeeKopruIzin(SeeKopruHatasi):
    """Boru var ama bu surec yazamiyor: SEE'de eski eklenti yuklu (varsayilan boru izinleri kisitli calisma
    ortamina -sandbox- yalniz okuma verir). Yeni eklenti boruyu kisitli istemcilere de acar."""


def _mesgul_mu(e: OSError) -> bool:
    # ERROR_PIPE_BUSY (231): Python open() bunu errno 22 (EINVAL) olarak verir, winerror bos kalir.
    return getattr(e, "winerror", None) == 231 or (not isinstance(e, FileNotFoundError) and e.errno == 22)


def _gonder(istek: dict) -> dict:
    son_hata: Exception | None = None
    bitis = time.monotonic() + 3.0
    while True:
        try:
            with open(BORU, "r+b", buffering=0) as boru:
                boru.write((json.dumps(istek, ensure_ascii=False) + "\n").encode("utf-8"))
                parcalar = []
                while True:
                    p = boru.read(65536)
                    if not p:
                        break
                    parcalar.append(p)
                    if p.endswith(b"\n"):
                        break
            return json.loads(b"".join(parcalar).decode("utf-8"))
        except PermissionError as e:
            raise SeeKopruIzin(
                "SEE koprusune yazma izni yok (Permission denied): bu SEE'de eklentinin eski surumu yuklu ve kisitli "
                "calisma ortamina (sandbox) izin vermiyor. SEE'yi kapatin; program SEE'yi kendisi acar ve eklentiyi "
                "gunceller.") from e
        except OSError as e:
            # Eklenti her istekten sonra boruyu yeniden acar; arada boru kisa sure yoktur
            # (FileNotFoundError) ya da mesguldur (ERROR_PIPE_BUSY). Birkac saniye yeniden dene.
            son_hata = e
            if time.monotonic() > bitis:
                if isinstance(e, FileNotFoundError):
                    raise SeeKopruHatasi(
                        "SEE koprusune baglanilamadi: SEE Electrical acik mi, eklenti kayitli mi "
                        "(see_eklenti/derle.ps1)?") from e
                if _mesgul_mu(e):
                    raise SeeKopruMesgul("SEE cevap vermiyor: eklenti onceki bir komutta takili "
                                         "(SEE'de cevap bekleyen bir pencere olabilir).") from e
                raise SeeKopruHatasi(f"SEE koprusune baglanilamadi: {son_hata}") from e
            time.sleep(0.05)


def komut(ad: str, /, zaman_asimi: float = 120.0, **alanlar) -> dict:
    """Bir komut gonderir; basariliysa 'sonuc' sozlugunu dondurur, degilse SeeKopruHatasi atar.

    `ad` yalniz konumsal: komut alanlari arasinda da "ad" olabilir (ör. uzanti komutu)."""
    istek = {"komut": ad, **alanlar}
    kutu: dict = {}

    def calis():
        try:
            kutu["cevap"] = _gonder(istek)
        except Exception as e:  # noqa: BLE001 - ana is parcacigina tasinir
            kutu["hata"] = e

    t = threading.Thread(target=calis, daemon=True)
    t.start()
    t.join(zaman_asimi)
    if t.is_alive():
        raise SeeKopruHatasi(
            f"'{ad}' {zaman_asimi:.0f} sn icinde cevap vermedi (SEE'de acik bir pencere/uyari olabilir).")
    if "hata" in kutu:
        raise kutu["hata"]
    cevap = kutu["cevap"]
    if not cevap.get("tamam"):
        raise SeeKopruHatasi(f"'{ad}' basarisiz: {cevap.get('hata')}")
    return cevap.get("sonuc") or {}


def _ana(argv: list[str]) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if not argv:
        print(__doc__)
        return 2
    ad, *a = argv
    if ad == "ham":
        istek = json.loads(a[0])
        sonuc = komut(istek.pop("komut"), **istek)
    elif ad == "proje_ac":
        sonuc = komut("proje_ac", yol=a[0])
    elif ad == "proje_oku":
        sonuc = komut("proje_oku", bas=int(a[0]), son=int(a[1]))
    elif ad == "sayfa_oku":
        sonuc = komut("sayfa_oku", sayfa=int(a[0]), bas=int(a[1]), son=int(a[2]))
    elif ad in ("sayfa_ac",):
        sonuc = komut(ad, sayfa=int(a[0]))
    else:
        sonuc = komut(ad)
    print(json.dumps(sonuc, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(_ana(sys.argv[1:]))
    except SeeKopruHatasi as e:
        print(f"HATA: {e}", file=sys.stderr)
        raise SystemExit(1)
