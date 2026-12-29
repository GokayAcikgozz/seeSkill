"""'betik' işleminin denetimi: masaüstü eklentisinde araç kullanıcının kendi yetkisiyle çalışır, bu yüzden plandaki Python
betiği yalnız çizim yapabilir. Dosya, internet, program çalıştırma ve ezdxf belgesine doğrudan erişim yoktur; izin verilenler
aşağıdaki listelerdir (listede olmayan ad ya da alan reddedilir)."""
from __future__ import annotations

import ast

ADLAR = {"range", "len", "enumerate", "zip", "min", "max", "sum", "abs", "round", "sorted", "reversed", "list", "dict", "tuple",
         "set", "str", "int", "float", "bool", "isinstance", "print", "map", "filter", "any", "all", "divmod", "ValueError",
         "Exception"}
_KALEM = {"W", "H", "antet_ust", "sayfa_no", "cizgi", "polilin", "dikdortgen", "daire", "yay", "ok", "tarama", "yazi",
          "yazi_genisligi", "sembol", "blok_tanimla", "blok", "bloklar", "kagit", "yuzde", "secim", "sil", "sil_alan", "tasi",
          "tasi_alan", "yazilar", "yazi_bul", "isaretle"}
_MATEMATIK = {"pi", "tau", "e", "inf", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sqrt", "hypot", "radians", "degrees",
              "floor", "ceil", "fabs", "pow", "exp", "log", "log10", "dist", "isclose", "fmod", "trunc"}
_VERI = {"append", "extend", "insert", "pop", "sort", "reverse", "index", "count", "copy", "clear", "remove", "get", "items", "keys",
         "values", "update", "setdefault", "add", "union", "split", "rsplit", "splitlines", "strip", "lstrip", "rstrip", "upper",
         "lower", "title", "capitalize", "replace", "startswith", "endswith", "join", "find", "rfind", "isdigit", "isalpha",
         "isalnum", "zfill", "center", "ljust", "rjust"}
# öğenin görünüm özellikleri (varlik.dxf.<ad>)
_OZELLIK = {"dxf", "dxftype", "color", "layer", "linetype", "lineweight", "ltscale", "text", "height", "rotation", "style", "insert",
            "start", "end", "radius", "x", "y", "z"}
HAZIR = {"P", "sayfa", "yeni_pafta", "math", "SEMBOLLER"}
ALANLAR = _KALEM | _MATEMATIK | _VERI | _OZELLIK
_YASAK = (ast.Import, ast.ImportFrom, ast.ClassDef, ast.Global, ast.Nonlocal, ast.AsyncFunctionDef, ast.Await, ast.AsyncFor,
          ast.AsyncWith, ast.With, ast.Delete, ast.Match)


class BetikReddi(ValueError):
    pass


def denetle(kod: str) -> ast.Module:
    """Betiği çözümler; izin verilmeyen bir şey varsa satırıyla BetikReddi verir. `import math` satırı zararsızdır, atlanır."""
    try:
        agac = ast.parse(kod, "betik")
    except SyntaxError as e:
        raise BetikReddi(f"yazım hatası, satır {e.lineno}: {e.msg}") from None
    agac.body = [d for d in agac.body if not (isinstance(d, ast.Import) and all(a.name == "math" and not a.asname for a in d.names))]
    for d in ast.walk(agac):
        satir = getattr(d, "lineno", "?")
        if isinstance(d, _YASAK):
            raise BetikReddi(f"satır {satir}: '{type(d).__name__}' bu ortamda kullanılamaz (yalnız kalem ve math ile çizim).")
        if isinstance(d, ast.Attribute) and d.attr not in ALANLAR:
            raise BetikReddi(f"satır {satir}: '.{d.attr}' bu ortamda kullanılamaz. Kalem yöntemleri: {', '.join(sorted(_KALEM))}.")
        for ad in ([d.id] if isinstance(d, ast.Name) else [d.name] if isinstance(d, ast.FunctionDef) else
                   [d.arg] if isinstance(d, (ast.arg, ast.keyword)) and d.arg else
                   [d.name] if isinstance(d, ast.ExceptHandler) and d.name else []):
            if ad.startswith("__") or ad.endswith("__"):
                raise BetikReddi(f"satır {satir}: '{ad}' adı kullanılamaz.")
    tanimli = ADLAR | HAZIR | {d.id for d in ast.walk(agac) if isinstance(d, ast.Name) and isinstance(d.ctx, ast.Store)} \
        | {d.arg for d in ast.walk(agac) if isinstance(d, ast.arg)} | {d.name for d in ast.walk(agac) if isinstance(d, ast.FunctionDef)} \
        | {d.name for d in ast.walk(agac) if isinstance(d, ast.ExceptHandler) and d.name}
    for d in ast.walk(agac):
        if isinstance(d, ast.Name) and d.id not in tanimli:
            raise BetikReddi(f"satır {d.lineno}: '{d.id}' bu ortamda yok (yalnız kalem, math ve temel Python).")
    return agac


def yerlesikler() -> dict:
    import builtins

    return {ad: getattr(builtins, ad) for ad in ADLAR}
