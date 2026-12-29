"""Kullanıcı ayarları: API anahtarı, model, varsayılan isimler, çıktı klasörü.

İki kaynak birleştirilir (sonraki öncekini ezer):
  1. exe'nin (ya da depo kökünün) yanındaki ayarlar.json: dağıtırken herkes için ortak
     değerler, ör. şirketin API anahtarı
  2. %APPDATA%\\RevizyonAsistani\\ayarlar.json: kullanıcının Ayarlar sekmesinde kaydettikleri
API anahtarı ikisinde de yoksa ANTHROPIC_API_KEY ortam değişkenine bakılır.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .yollar import kullanici_klasoru, uygulama_koku

VARSAYILAN = {
    # otomatik | claude_hesabi | claude_api | chatgpt_hesabi | openai_api | kapali
    "ai_yontemi": "otomatik",
    "api_anahtari": "",  # Claude API anahtarı
    "calisma_alani_id": "",  # Claude anahtarı bir çalışma alanına bağlı değilse API bu kimliği ister
    "model": "claude-opus-5-5",  # Claude (API ve hesap)
    "openai_api_anahtari": "",
    "openai_model": "gpt-6-astra",  # OpenAI API
    "chatgpt_model": "",  # ChatGPT hesabı (Codex); boşsa Codex'in varsayılanı
    "tasarlayan": "",
    "cizen": "",
    "kontrol": "",
    "onaylayan": "",
    "yapan": "",
    "talep_eden": "Customer",
    "cikti_koku": "",
    "kurallar_dosyasi": "",  # kural defteri; boşsa %APPDATA%\RevizyonAsistani\kurallar.txt, ortak bir yol verilebilir
    "pano_profili": "Varsayılan",  # Pano aktarımı: öğrenilenlerin kaydedildiği kişi/profil adı
    "pano_sekmesi": "evet",  # evet | hayir: Pano aktarımı sekmesini göster
    "revizyon_profili": "Ortak",  # Otomatik revizyon: onaylanan notların kaydedildiği profil (ofis için ortak)
    "hafiza_klasoru": "",  # öğrenilenlerin klasörü; boşsa %APPDATA%\RevizyonAsistani\hafiza (ortak kullanım için ağ klasörü)
}


def _oku(yol: Path) -> dict:
    try:
        return json.loads(yol.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def ortak_dosya() -> Path:
    return uygulama_koku() / "ayarlar.json"


def kullanici_dosyasi() -> Path:
    return kullanici_klasoru() / "ayarlar.json"


def yukle() -> dict:
    a = dict(VARSAYILAN)
    for kaynak in (_oku(ortak_dosya()), _oku(kullanici_dosyasi())):
        a.update({k: v for k, v in kaynak.items() if k in VARSAYILAN and v not in (None, "")})
    return a


def kaydet(degerler: dict) -> None:
    """Sadece ortak dosyadan farklı olan değerler kullanıcı dosyasına yazılır."""
    ortak = dict(VARSAYILAN)
    ortak.update(_oku(ortak_dosya()))
    yaz = {k: v for k, v in degerler.items() if k in VARSAYILAN and v != ortak.get(k)}
    kullanici_dosyasi().write_text(json.dumps(yaz, ensure_ascii=False, indent=2), encoding="utf-8")


def api_anahtari(a: dict | None = None) -> str:
    """Claude API anahtarı."""
    a = a or yukle()
    return (a.get("api_anahtari") or os.environ.get("ANTHROPIC_API_KEY") or "").strip()


def openai_anahtari(a: dict | None = None) -> str:
    a = a or yukle()
    return (a.get("openai_api_anahtari") or os.environ.get("OPENAI_API_KEY") or "").strip()
