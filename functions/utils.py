"""
Ortak yardımcı fonksiyonlar — proje bağımlılığı yok (yaprak modül).
"""

from datetime import date, timedelta
from typing import Dict, List, Optional, Set
import math
import hashlib
import re


# ============================================
# SABITLER
# ============================================

GUN_TIPLERI = ['hici', 'prs', 'cum', 'cmt', 'pzr']

SAAT_DEGERLERI = {
    'hici': 8, 'prs': 8, 'cum': 16, 'cmt': 24, 'pzr': 16
}

BIRLIKTE_ESDEGER_GOREV_AILESI = frozenset({
    'AMELIYATHANE',
    'MAVI KOD',
    'KVC',
})
BIRLIKTE_ESDEGER_GOREV_AILE_ADI = 'AMELIYATHANE_MAVI_KOD_KVC'

# JSON numbers are parsed as JavaScript Number values in the frontend.
# Thirteen hexadecimal digits stay within the exact 52-bit integer range.
JS_MAX_SAFE_INTEGER = (1 << 53) - 1
_ID_HASH_HEX_LENGTH = 13


def normalize_saat_degerleri(values) -> Dict[str, int]:
    """Arayüz gibi sıfır dahil tam saatleri kabul eder. Eksik tiplerde varsayılanı korur."""
    saatler = SAAT_DEGERLERI.copy()
    if not isinstance(values, dict):
        return saatler
    for tip in GUN_TIPLERI:
        raw = values.get(tip)
        if isinstance(raw, bool):
            continue
        try:
            saat = float(raw)
        except (TypeError, ValueError, OverflowError):
            continue
        if saat.is_integer() and 0 <= saat <= JS_MAX_SAFE_INTEGER:
            saatler[tip] = int(saat)
    return saatler


def esdeger_tip_gruplari(saatler: Dict[str, int]) -> Dict[str, List[str]]:
    """Gün tipi tercihleri yalnız aynı süreli nöbetler arasında geçişe öncelik verir."""
    return {
        tip: [aday for aday in GUN_TIPLERI if aday != tip and saatler[aday] == saatler[tip]]
        for tip in GUN_TIPLERI
    }


_TURKCE_ASCII_TRANSLATION = str.maketrans({
    'Ç': 'C', 'Ğ': 'G', 'İ': 'I', 'Ö': 'O', 'Ş': 'S', 'Ü': 'U',
    'ç': 'C', 'ğ': 'G', 'ı': 'I', 'i': 'I', 'ö': 'O', 'ş': 'S', 'ü': 'U',
})


# ============================================
# ID NORMALİZASYON
# ============================================

def _safe_hashed_id(token: str) -> int:
    return int(hashlib.sha1(token.encode("utf-8")).hexdigest()[:_ID_HASH_HEX_LENGTH], 16)


def _normalize_integer_id(value: int) -> int:
    if -JS_MAX_SAFE_INTEGER <= value <= JS_MAX_SAFE_INTEGER:
        return value
    return _safe_hashed_id(f"int:{value}")


def normalize_id(pid) -> Optional[int]:
    """ID'yi JavaScript ile kayıpsız taşınabilen bir int'e normalize et."""
    if pid is None:
        return None
    if isinstance(pid, bool):
        return int(pid)

    if isinstance(pid, int):
        return _normalize_integer_id(pid)

    if isinstance(pid, float):
        if math.isfinite(pid) and pid.is_integer():
            return _normalize_integer_id(int(pid))
        token = f"float:{pid:.15g}" if math.isfinite(pid) else f"float:{pid}"
        return _safe_hashed_id(token)

    raw = str(pid).strip()
    if not raw:
        return _safe_hashed_id("text:")

    if raw.lstrip("+-").isdigit():
        return _normalize_integer_id(int(raw, 10))

    try:
        numeric = float(raw)
        if math.isfinite(numeric) and numeric.is_integer():
            return _normalize_integer_id(int(numeric))
        if math.isfinite(numeric):
            token = f"float:{numeric:.15g}"
            return _safe_hashed_id(token)
    except (ValueError, TypeError, OverflowError):
        pass

    token = f"text:{raw}"
    return _safe_hashed_id(token)


def ids_match(id1, id2) -> bool:
    """İki ID'nin eşit olup olmadığını kontrol et"""
    if id1 is None or id2 is None:
        return False
    return normalize_id(id1) == normalize_id(id2)


def find_matching_id(target_id, id_collection):
    """Bir ID'yi koleksiyonda bul"""
    target_norm = normalize_id(target_id)
    for pid in id_collection:
        if normalize_id(pid) == target_norm:
            return pid
    return None


def canonicalize_role_name(role_name) -> str:
    """Görev adını birlikte/eşdeğerlik kontrolleri için normalize et."""
    if role_name is None:
        return ""

    raw = re.sub(r"\s+#\d+$", "", str(role_name)).strip()
    if not raw:
        return ""

    upper = re.sub(r"\s+", " ", raw.upper().translate(_TURKCE_ASCII_TRANSLATION)).strip()
    if upper == 'AMELIYATHANE':
        return 'AMELIYATHANE'
    if upper == 'MAVI KOD':
        return 'MAVI KOD'
    if upper == 'KVC':
        return 'KVC'
    return upper


def birlikte_aile_anahtari(role_name) -> str:
    """Birlikte kuralları için görev ailesi anahtarını döndür."""
    canonical = canonicalize_role_name(role_name)
    if canonical in BIRLIKTE_ESDEGER_GOREV_AILESI:
        return BIRLIKTE_ESDEGER_GOREV_AILE_ADI
    return canonical


def ayri_kural_gruplari(gorevler):
    """Her grupta 'Birlikte Tutamazlar' çiftinden en çok bir kişi çalışır.

    Bina kimliğini koru. Mavi Kod ile Ameliyathane/KVC farklı ekiplerdir.
    Aynı binadaki diğer görevler iki gruba da girer, böylece yalnız istenen
    eşleşmeler serbest kalır. Sütunlar görev listesindeki konumlarıdır.
    """
    binalar = {}
    for i, gorev in enumerate(gorevler):
        bina = str(gorev.bina_id or 'ANA_BINA')
        binalar.setdefault(bina, []).append(i)
    roller = [canonicalize_role_name(g.base_name or g.ad) for g in gorevler]
    gruplar = []
    for bina, sutunlar in binalar.items():
        mavi = {s for s in sutunlar if roller[s] == 'MAVI KOD'}
        ameliyat = {s for s in sutunlar if roller[s] in ('AMELIYATHANE', 'KVC')}
        if mavi and ameliyat:
            gruplar.append((bina, [s for s in sutunlar if s not in mavi]))
            gruplar.append((bina, [s for s in sutunlar if s not in ameliyat]))
        else:
            gruplar.append((bina, sutunlar))
    return gruplar


def ayri_slot_cakismalari(gruplar):
    """Ayrı çalışma kontrolünde her sütunla çakışan sütunların birleşimi."""
    cakisanlar = {}
    for _, sutunlar in gruplar:
        for s in sutunlar:
            cakisanlar.setdefault(s, set()).update(sutunlar)
    return cakisanlar


def gorev_aile_anahtari(gorev_or_role) -> str:
    """Açık görev ailesini, yoksa mevcut eşdeğer aile politikasını kullanır."""
    if hasattr(gorev_or_role, "gorev_ailesi"):
        explicit = str(getattr(gorev_or_role, "gorev_ailesi", "") or "").strip()
        base = str(
            getattr(gorev_or_role, "base_name", "")
            or getattr(gorev_or_role, "ad", "")
            or ""
        ).strip()
        if explicit and canonicalize_role_name(explicit) != canonicalize_role_name(base):
            return canonicalize_role_name(explicit)
        return birlikte_aile_anahtari(base)
    return birlikte_aile_anahtari(gorev_or_role)


# ============================================
# GENEL YARDIMCILAR
# ============================================

def _safe_int(value, default=0):
    try:
        return int(value)
    except (ValueError, TypeError, OverflowError):
        try:
            return int(float(value))
        except (ValueError, TypeError, OverflowError):
            return default


def get_days_in_month(yil, ay):
    if ay == 12:
        d = date(yil + 1, 1, 1)
    else:
        d = date(yil, ay + 1, 1)
    return (d - timedelta(days=1)).day


def gun_adi_bul(yil, ay, gun, resmi_tatiller):
    for rt in resmi_tatiller:
        if _safe_int(rt.get('gun', 0), 0) == gun:
            tip = rt.get('tip', '')
            if tip == "pzr": return "Pazar"
            if tip == "cmt": return "Cumartesi"
            if tip == "cum": return "Cuma"
            if tip == "prs": return "Persembe"
    dt = date(yil, ay, gun)
    gunler = ["Pazartesi", "Sali", "Carsamba", "Persembe", "Cuma", "Cumartesi", "Pazar"]
    return gunler[dt.weekday()]


def gun_tipi_hesapla(yil: int, ay: int, gun: int, resmi_tatiller: list) -> str:
    """Gün tipini hesapla (hici, prs, cum, cmt, pzr)"""
    for rt in resmi_tatiller:
        if _safe_int(rt.get('gun', 0), 0) == gun:
            tip = rt.get('tip', '')
            if tip == 'pzr': return 'pzr'
            if tip == 'cmt': return 'cmt'
            if tip == 'cum': return 'cum'
            if tip == 'prs': return 'prs'

    dt = date(yil, ay, gun)
    weekday = dt.weekday()

    if weekday == 6:
        return 'pzr'
    elif weekday == 5:
        return 'cmt'
    elif weekday == 4:
        return 'cum'
    elif weekday == 3:
        return 'prs'
    else:
        return 'hici'


# İzin türü kaynak anahtarları (frontend) -> tür etiketi.
# Sıra = öncelik: bir gün birden çok anahtarda görünürse ÜSTTEKİ (mesai
# borcunu düşüren izin/rapor/eğitim) düz mazereti yener. "izin/egitim/rapor"
# mesaiye sayılır (madde 2); "mazeret" sayılmaz. "nobet_izni" ayrı tutulur.
_IZIN_TURU_KAYNAKLARI = [
    ('raporlar', 'rapor'),
    ('yillikIzinler', 'izin'),
    ('egitimler', 'egitim'),
    ('nobetIzinleri', 'nobet_izni'),
    ('mazeretler', 'mazeret'),
]


def _gunleri_ayikla(raw) -> list:
    """list veya dict-anahtarı biçimindeki ham gün verisini int listeye çevirir."""
    gunler = []
    if isinstance(raw, list):
        kaynak = raw
    elif isinstance(raw, dict):
        kaynak = raw.keys()
    else:
        return gunler
    for x in kaynak:
        try:
            gunler.append(int(x))
        except (ValueError, TypeError):
            continue
    return gunler


def _extract_mazeret_gunleri(personel_data: Dict) -> Set[int]:
    """Schedule'ı bloklayan tüm müsait-olmama günlerinin birleşimi.

    Tür fark etmez: izin/rapor/eğitim/nöbet-izni/mazeret hepsi o gün nöbet
    yazılamaz demektir. Tür bilgisi için ``_extract_izin_turleri`` kullanılır.
    """
    mazeretler = set()
    for key, _tur in _IZIN_TURU_KAYNAKLARI:
        for g in _gunleri_ayikla(personel_data.get(key, [])):
            mazeretler.add(g)
    return mazeretler


def _extract_izin_turleri(personel_data: Dict) -> Dict[int, str]:
    """Gün -> izin türü haritası ("izin"/"egitim"/"rapor"/"nobet_izni"/"mazeret").

    Aynı gün birden çok kaynakta ise öncelik sırası (``_IZIN_TURU_KAYNAKLARI``)
    belirler; ``setdefault`` ile ilk (yüksek öncelikli) kaynak kazanır.
    Boş girdi -> boş harita (geriye tam uyumlu; kimse tüketmezse etkisiz).
    """
    turler: Dict[int, str] = {}
    for key, tur in _IZIN_TURU_KAYNAKLARI:
        for g in _gunleri_ayikla(personel_data.get(key, [])):
            turler.setdefault(g, tur)
    return turler


def build_personel_lookup(personeller) -> Dict:
    """Personel listesinden ad->id ve normalized_id->id lookup tablosu oluştur.
    Aynı personel listesi ile çok sayıda _resolve_personel_id çağrısı yapılacaksa
    bu fonksiyonla önceden cache oluşturup parametre olarak verin."""
    ad_map = {}
    id_map = {}
    for p in personeller:
        ad = getattr(p, "ad", None)
        pid = getattr(p, "id", None)
        if ad and ad not in ad_map:
            ad_map[ad] = pid
        if pid is not None:
            norm = normalize_id(pid)
            if norm not in id_map:
                id_map[norm] = pid
    return {"ad_map": ad_map, "id_map": id_map}


def _resolve_personel_id(raw_ref, personeller, require_existing=True, _cache=None):
    if raw_ref is None:
        return None

    if isinstance(raw_ref, str):
        ref = raw_ref.strip()
        if not ref:
            return None
        # Cache varsa O(1) ad lookup
        if _cache:
            found = _cache["ad_map"].get(ref)
            if found is not None:
                return found
        else:
            for p in personeller:
                if getattr(p, "ad", None) == ref:
                    return getattr(p, "id", None)
        raw_ref = ref

    normalized = normalize_id(raw_ref)
    if not require_existing:
        return normalized

    # Cache varsa O(1) id lookup
    if _cache:
        found = _cache["id_map"].get(normalized)
        if found is not None:
            return found
        return None

    for p in personeller:
        if ids_match(getattr(p, "id", None), normalized):
            return getattr(p, "id", None)
    return None


def _find_duplicate_personel_ids(personeller) -> List[int]:
    seen = set()
    duplicates = []
    for p in personeller:
        pid = getattr(p, "id", None)
        if pid in seen and pid not in duplicates:
            duplicates.append(pid)
        seen.add(pid)
    return duplicates
