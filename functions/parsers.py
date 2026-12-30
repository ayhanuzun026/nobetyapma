"""
Request verisi parse fonksiyonları — endpoint'ler arası tekrarı kaldırır.
"""

import math
from datetime import date, timedelta
from typing import List, Dict, Set

from utils import (
    _safe_int, get_days_in_month, gun_adi_bul, gun_tipi_hesapla,
    _extract_mazeret_gunleri, _extract_izin_turleri,
    _resolve_personel_id, _find_duplicate_personel_ids,
    normalize_id, ids_match, build_personel_lookup, GUN_TIPLERI,
)
from solver_models import (
    SolverPersonel, SolverGorev, SolverKural, SolverAtama, kisit_nobet_araligi,
)


def _parse_optional_int(value, default=None):
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


def _parse_non_negative_float(value, default: float = 1.0) -> float:
    try:
        parsed = float(value)
    except (ValueError, TypeError):
        return default
    if not math.isfinite(parsed):
        return default
    return min(10.0, max(0.0, parsed))


def parse_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "evet", "yes"}:
            return True
        if normalized in {"false", "0", "hayir", "hayır", "no", ""}:
            return False
    return default


def parse_kurum_profili(value, default: str = "genel") -> str:
    """Kurum profili bayragini normalize eder: "genel" | "112".

    112'ye ozel domain kurallari (mesai-bazli min nobet, max ara gun,
    gece/gunduz dinlenme, izin yerlesimi, yetkinlik) yalniz "112" profilinde
    aktiflesir. Taninmayan/bos deger -> ``default`` ("genel"): boylece bayrak
    gonderilmeyen mevcut istekler eskisi gibi calisir (geriye tam uyumlu).
    """
    if value is None:
        return default
    normalized = str(value).strip().lower()
    if not normalized:
        return default
    if "112" in normalized or "ambulans" in normalized:
        return "112"
    if "genel" in normalized or "hastane" in normalized:
        return "genel"
    return default


def _parse_string_set(value) -> Set[str]:
    if not isinstance(value, (list, tuple, set)):
        return set()
    return {
        str(item).strip()
        for item in value
        if item is not None and str(item).strip()
    }


def _gecmis_donemini_dogrula(raw, data: Dict) -> Dict:
    """Toplamlar ay bazında ayrıştırılamaz. Hatalı bir paydayla hedef üretme."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("Geçmiş dönem bilgisi geçersiz.")
    if 'aylar' not in raw:
        return dict(raw)  # Eski çeteleler yalnız yıllık toplamı taşır.
    aylar = raw['aylar']
    if not isinstance(aylar, list):
        raise ValueError("Geçmiş aylar liste olmalıdır.")
    yil = _safe_int(data.get('yil'), 0)
    ay = _safe_int(data.get('ay'), 13)
    for key in ('baslangicYil', 'bitisYil', 'yil'):
        if yil and key in raw and str(raw[key]) != str(yil):
            raise ValueError("Geçmiş aylar seçilen yıla ait olmalıdır.")
    kayitli = []
    for a in aylar:
        if (isinstance(a, bool) or not isinstance(a, (int, str))
                or not str(a).isascii() or not str(a).isdigit()
                or len(str(a)) > 2 or not 1 <= int(a) < min(ay, 13)):
            raise ValueError("Geçmişe yalnızca seçilen aydan önceki aylar dahil edilebilir.")
        if int(a) in kayitli:
            raise ValueError("Geçmiş ay listesinde tekrarlanan ay var.")
        kayitli.append(int(a))
    return {**raw, 'aylar': sorted(kayitli)}


def _parse_personel_adalet_alanlari(p_data: Dict, data: Dict) -> Dict:
    min_nobet = max(0, _parse_optional_int(p_data.get("minNobet"), 0) or 0)
    max_nobet = _parse_optional_int(p_data.get("maxNobet"), None)
    if max_nobet is not None:
        max_nobet = max(0, max_nobet)
    adalet_grubu = str(p_data.get("adaletGrubu") or "normal").strip() or "normal"
    gecmis_veri_durumu = str(
        p_data.get("gecmisVeriDurumu") or "bilinmiyor"
    ).strip().lower()
    if gecmis_veri_durumu not in {"tam", "kismi", "yeni", "bilinmiyor"}:
        gecmis_veri_durumu = "bilinmiyor"
    gecmis_donem_raw = p_data.get("gecmisDonem")
    besinci_nobet_yuku = p_data.get("besinciNobetYuku")
    if type(besinci_nobet_yuku) is not int or not 0 <= besinci_nobet_yuku <= 100:
        besinci_nobet_yuku = None
    son_besinci = p_data.get("sonBesinciNobetAyFarki")
    if not besinci_nobet_yuku or type(son_besinci) is not int or not 1 <= son_besinci <= 12:
        son_besinci = None
    return {
        "yetkili_gorevler": _parse_string_set(p_data.get("yetkiliGorevler")),
        "is_yuku_katsayisi": _parse_non_negative_float(p_data.get("isYukuKatsayisi"), 1.0),
        "min_nobet": min_nobet,
        "max_nobet": max_nobet,
        "esitlemeden_muaf": parse_bool(p_data.get("esitlemedenMuaf"), False),
        "adalet_grubu": adalet_grubu,
        "gecmis_veri_durumu": gecmis_veri_durumu,
        "gecmis_donem": _gecmis_donemini_dogrula(gecmis_donem_raw, data),
        "besinci_nobet_yuku": besinci_nobet_yuku,
        "son_besinci_nobet_ay_farki": son_besinci,
    }


def _parse_gorev_politikasi(g_data: Dict, base_name: str) -> Dict:
    ayri_bina = parse_bool(g_data.get("ayriBina"), False)
    raw_bina_id = g_data.get("binaId")
    if raw_bina_id is not None and str(raw_bina_id).strip():
        bina_id = str(raw_bina_id).strip()
    elif ayri_bina:
        bina_id = f"AYRI_BINA:{base_name}"
    else:
        bina_id = "ANA_BINA"

    kritik = parse_bool(g_data.get("kritik"), False)
    default_politika = "asla" if kritik else "kullanici_onayli"
    istisna_politikasi = str(
        g_data.get("istisnaPolitikasi") or default_politika
    ).strip().lower()
    if istisna_politikasi not in {"asla", "kullanici_onayli", "otomatik", "soft"}:
        istisna_politikasi = default_politika

    alternatifler = g_data.get("alternatifGorevler", [])
    if not isinstance(alternatifler, list):
        alternatifler = []

    raw_ailesi = g_data.get("gorevAilesi")
    if raw_ailesi is None:
        raw_ailesi = g_data.get("gorev_ailesi")
    gorev_ailesi = str(raw_ailesi or base_name).strip() or base_name

    return {
        "ayri_bina": ayri_bina,
        "bina_id": bina_id,
        "kritik": kritik,
        "istisna_politikasi": istisna_politikasi,
        "alternatif_gorevler": [dict(item) for item in alternatifler if isinstance(item, dict)],
        "fiziksel_kapasiteye_dahil": parse_bool(
            g_data.get("fizikselKapasiteyeDahil", g_data.get("fiziksel_kapasiteye_dahil")),
            True,
        ),
        "adalet_hesabina_dahil": parse_bool(
            g_data.get("adaletHesabinaDahil", g_data.get("adalet_hesabina_dahil")),
            True,
        ),
        "gorev_ailesi": gorev_ailesi,
        "dis_gorev": parse_bool(
            g_data.get("disGorev", g_data.get("dis_gorev")),
            False,
        ),
    }


# ============================================
# TAKVİM VE GÜN TİPLERİ
# ============================================

def build_gun_tipleri(yil: int, ay: int, gun_sayisi: int, resmi_tatiller: list) -> Dict[int, str]:
    """Gün tipi haritası oluştur {gün_no: 'hici'|'prs'|'cum'|'cmt'|'pzr'}"""
    return {g: gun_tipi_hesapla(yil, ay, g, resmi_tatiller) for g in range(1, gun_sayisi + 1)}


def _takvimi_uygula(data: Dict, personeller: List[SolverPersonel]) -> List[SolverPersonel]:
    """Sadece seçili aydan hemen önceki iki tarihteki aktif kadro kimliklerini kabul et."""
    kayit = data.get("oncekiAyNobetleri", {})
    if not isinstance(kayit, dict):
        raise ValueError("Önceki ayın nöbetleri tarih ve personel listesi biçiminde olmalı.")
    if not kayit and ("ay" not in data or "yil" not in data):
        return personeller
    try:
        ilk = date(int(data["yil"]), int(data["ay"]), 1)
        gunler = {(ilk - timedelta(days=k)).isoformat(): 1 - k for k in (1, 2)}
    except (KeyError, ValueError, TypeError, OverflowError) as exc:
        raise ValueError("Nöbet takvimi için geçerli bir yıl ve ay gerekli.") from exc
    kisiler = {p.id: p for p in personeller}
    for p in personeller:
        p.ayin_ilk_hafta_gunu = ilk.weekday()
    for tarih, kimlikler in kayit.items():
        if tarih not in gunler:
            raise ValueError("Önceki ayın yalnızca son iki gününe ait nöbetler kullanılabilir.")
        if not isinstance(kimlikler, list):
            raise ValueError(f"{tarih} nöbetçileri liste olmalı.")
        for kimlik in kimlikler:
            if (type(kimlik) not in (str, int, float)
                    or isinstance(kimlik, str) and not kimlik.strip()
                    or isinstance(kimlik, float) and not math.isfinite(kimlik)):
                raise ValueError(f"{tarih} için geçersiz personel kimliği.")
            kisi = kisiler.get(normalize_id(kimlik))
            if kisi is None:
                raise ValueError(f"{tarih} için kadroda bulunmayan nöbetçi var. Önceki ayı kontrol edin.")
            if gunler[tarih] in kisi.onceki_ay_nobetleri:
                raise ValueError(f"{tarih} nöbetçilerinde aynı kişi iki kez seçilmiş.")
            kisi.onceki_ay_nobetleri.add(gunler[tarih])
    return personeller


# ============================================
# KAPASİTE (nobet_kapasite) PARSERLERİ
# ============================================

def parse_kapasite_personeller(data: Dict) -> List[SolverPersonel]:
    """Kapasite hesabı için personelleri parse et"""
    personeller = []
    for p_data in data.get("personeller", []):
        if not p_data.get("ad"):
            continue

        mazeretler = _extract_mazeret_gunleri(p_data)

        yillik_gerceklesen = _parse_yillik_gerceklesen(p_data)
        adalet_alanlari = _parse_personel_adalet_alanlari(p_data, data)

        personeller.append(SolverPersonel(
            id=normalize_id(p_data.get("id", len(personeller))),
            ad=p_data.get("ad"),
            mazeret_gunleri=mazeretler,
            izin_turleri=_extract_izin_turleri(p_data),
            kisitli_gorev=p_data.get("kisitliGorev"),
            yillik_gerceklesen=yillik_gerceklesen,
            **adalet_alanlari,
        ))

    return _takvimi_uygula(data, personeller)


# ============================================
# OR-TOOLS SOLVER PARSERLERİ
# ============================================

def parse_solver_gorevler(data: Dict, key: str = "gorevler") -> List[SolverGorev]:
    """OR-Tools çözücü için görevleri parse et"""
    gorevler = []
    for idx, g_data in enumerate(data.get(key, [])):
        gorev_ad = g_data.get("ad") or f"Görev {idx}"
        base_name = str(g_data.get("baseName") or "").strip() or gorev_ad
        politika = _parse_gorev_politikasi(g_data, base_name)
        gorevler.append(SolverGorev(
            id=g_data.get("id", idx),
            ad=gorev_ad,
            slot_idx=idx,
            base_name=base_name,
            exclusive=parse_bool(g_data.get("exclusive"), False) or politika["kritik"],
            **politika,
        ))
    return gorevler


def parse_solver_gorevler_nobet_coz(data: Dict, slot_sayisi: int) -> List[SolverGorev]:
    """nobet_coz için görevleri parse et (exclusive + ayrı bina desteği)"""
    gorev_kisitlamalari_raw = data.get("gorevKisitlamalari", [])
    exclusive_gorevler = set()
    for k in gorev_kisitlamalari_raw:
        if not isinstance(k, dict):
            continue
        gorev_adi = k.get("gorevAdi")
        if parse_bool(k.get("exclusive"), False) and gorev_adi:
            exclusive_gorevler.add(gorev_adi)

    gorevler = []
    for idx, g_data in enumerate(data.get("gorevler", [])):
        if isinstance(g_data, dict):
            gorev_id = g_data.get("id", idx)
            gorev_ad = g_data.get("ad") or f"Nöbetçi {idx + 1}"
            fallback_base_name = gorev_ad.split(" #")[0] if " #" in gorev_ad else gorev_ad
            base_name = str(g_data.get("baseName") or "").strip() or fallback_base_name
            politika = _parse_gorev_politikasi(g_data, base_name)
            exclusive = (
                parse_bool(g_data.get("exclusive"), False)
                or politika["kritik"]
                or gorev_ad in exclusive_gorevler
                or base_name in exclusive_gorevler
            )
        else:
            gorev_id = idx
            gorev_ad = str(g_data)
            base_name = gorev_ad.split(" #")[0] if " #" in gorev_ad else gorev_ad
            exclusive = gorev_ad in exclusive_gorevler or base_name in exclusive_gorevler
            politika = _parse_gorev_politikasi({}, base_name)

        gorevler.append(SolverGorev(
            id=gorev_id,
            ad=gorev_ad,
            slot_idx=idx,
            base_name=base_name,
            exclusive=exclusive,
            **politika,
        ))

    # Defansif üst sınır (OOM backstop): main.py slot_sayisi'ni zaten doğruluyor,
    # ama bu parser başka bir çağırandan devasa slot_sayisi alırsa bellek patlamasın.
    _MAX_GENERATED_SLOTS = 200
    while len(gorevler) < slot_sayisi and len(gorevler) < _MAX_GENERATED_SLOTS:
        idx = len(gorevler)
        gorevler.append(SolverGorev(
            id=idx,
            ad=f"Nöbetçi {idx + 1}",
            slot_idx=idx,
            base_name=f"Nöbetçi {idx + 1}",
            **_parse_gorev_politikasi({}, f"Nöbetçi {idx + 1}"),
            sentetik=True,
        ))

    return gorevler


def parse_solver_personeller_hedef(data: Dict) -> List[SolverPersonel]:
    """nobet_hedef_hesapla için personelleri parse et"""
    personeller = []
    for p_data in data.get("personeller", []):
        pid = normalize_id(p_data.get("id", len(personeller)))
        mazeret_set = _extract_mazeret_gunleri(p_data)
        yillik_gerceklesen = _parse_yillik_gerceklesen(p_data)
        gecmis_gorevler = _parse_gecmis_gorevler(p_data)
        adalet_alanlari = _parse_personel_adalet_alanlari(p_data, data)

        personeller.append(SolverPersonel(
            id=pid,
            ad=p_data.get("ad", ""),
            mazeret_gunleri=mazeret_set,
            izin_turleri=_extract_izin_turleri(p_data),
            kisitli_gorev=p_data.get("kisitliGorev"),
            yillik_gerceklesen=yillik_gerceklesen,
            gecmis_gorevler=gecmis_gorevler,
            **adalet_alanlari,
        ))

    return _takvimi_uygula(data, personeller)


def parse_solver_personeller_coz(data: Dict, gorevler: List[SolverGorev]) -> List[SolverPersonel]:
    """nobet_coz için personelleri parse et (hedef_tipler + gorev_kotalari dahil)"""

    def _normalize_gorev_adi(raw_gorev_adi):
        if not raw_gorev_adi:
            return None
        for g in gorevler:
            if g.ad == raw_gorev_adi or g.base_name == raw_gorev_adi:
                return g.base_name if g.base_name else g.ad
        return raw_gorev_adi

    personeller = []
    for p_data in data.get("personeller", []):
        if not p_data.get("ad"):
            continue

        raw_id = p_data.get("id", len(personeller))
        pid = normalize_id(raw_id)

        mazeretler = _extract_mazeret_gunleri(p_data)

        # Görev kısıtlaması
        kisitli_gorev = None
        tasma_gorevi = None
        kisitli_exclusive = False
        gorev_gun_tipi_dagilimlari = {}
        for k in data.get("gorevKisitlamalari", []):
            if not isinstance(k, dict):
                continue
            k_pid = k.get("personelId")
            k_pid_matches = ids_match(k_pid, pid)
            if isinstance(k_pid, str) and k_pid.strip() == p_data.get("ad", ""):
                k_pid_matches = True

            if k_pid_matches:
                raw_gorev_adi = k.get("gorevAdi")
                kisitli_gorev = _normalize_gorev_adi(raw_gorev_adi)
                kisitli_exclusive = parse_bool(k.get("exclusive"), False)
                raw_tasma = k.get("tasmaGorevi")
                if raw_tasma:
                    tasma_gorevi = _normalize_gorev_adi(raw_tasma)
                raw_dagilim = k.get("gunTipiDagilimi")
                if isinstance(raw_dagilim, dict) and kisitli_gorev:
                    dagilim = {
                        tip: max(0, _safe_int(raw_dagilim.get(tip), 0))
                        for tip in GUN_TIPLERI
                    }
                    if any(dagilim.values()):
                        gorev_gun_tipi_dagilimlari[kisitli_gorev] = dagilim
                break

        # Gün tipi hedefleri
        hedef_tipler = {}
        for tip in ['hici', 'prs', 'cum', 'cmt', 'pzr']:
            val = p_data.get(tip)
            if val is not None:
                try:
                    hedef_tipler[tip] = int(val)
                except (ValueError, TypeError):
                    hedef_tipler[tip] = 0

        # Görev kotaları
        gorev_kotalari = {}
        gk_raw = p_data.get("gorevKotalari", {})
        if isinstance(gk_raw, dict):
            for gorev_adi, kota in gk_raw.items():
                try:
                    gorev_kotalari[gorev_adi] = int(kota)
                except (ValueError, TypeError):
                    pass

        yillik_gerceklesen = _parse_yillik_gerceklesen(p_data)
        gecmis_gorevler = _parse_gecmis_gorevler(p_data)
        adalet_alanlari = _parse_personel_adalet_alanlari(p_data, data)

        personeller.append(SolverPersonel(
            id=pid,
            ad=p_data.get("ad"),
            mazeret_gunleri=mazeretler,
            izin_turleri=_extract_izin_turleri(p_data),
            kisitli_gorev=kisitli_gorev,
            tasma_gorevi=tasma_gorevi,
            kisitli_exclusive=kisitli_exclusive,
            hedef_tipler=hedef_tipler,
            gorev_kotalari=gorev_kotalari,
            gorev_gun_tipi_dagilimlari=gorev_gun_tipi_dagilimlari,
            yillik_gerceklesen=yillik_gerceklesen,
            gecmis_gorevler=gecmis_gorevler,
            **adalet_alanlari,
        ))

    # Kapasite ve son çizelge modelleri doğrudan SolverPersonel kullanır.
    if any(isinstance(k, dict) and k.get("nobetSayisi") is not None
           for k in data.get("gorevKisitlamalari", [])):
        kisitlar = parse_gorev_kisitlamalari(data, personeller)
        roller = {g.base_name or g.ad for g in gorevler}
        for p in personeller:
            kisit = kisitlar.get(p.id)
            p.kisit_nobet_sayisi = kisit_nobet_araligi(kisit)
            if p.kisit_nobet_sayisi and (p.kisitli_gorev not in roller
                    or p.kisitli_gorev != _normalize_gorev_adi(kisit["gorevAdi"])):
                raise ValueError(f"{p.ad} için nöbet sayısı girilen görev bulunamadı.")
    _yedek_sinirlarini_uygula(data, gorevler, personeller)
    _ekip_desteklerini_uygula(data, gorevler, personeller)
    _aylik_alt_sinir_onaylarini_uygula(data, gorevler, personeller)
    return _takvimi_uygula(data, personeller)


def _aylik_alt_sinir_onaylarini_uygula(data, gorevler, personeller):
    """Onayı yalnız gerçek takvimdeki zorunlu fazlalık kadar uygula."""
    onaylar = data.get("aylikAltSinirOnaylari", [])
    if not isinstance(onaylar, list):
        raise ValueError("Aylık alt sınır onayları liste olmalı.")
    if not onaylar:
        return
    try:
        yil, ay = int(data["yil"]), int(data["ay"])
        gun = get_days_in_month(yil, ay)
        if not 1 <= ay <= 12 or int(data.get("gunSayisi", gun)) != gun:
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Aylık alt sınır onayı için geçerli ay ve tam takvim gerekir.") from exc
    istisnali = {k['personel_id'] for k in parse_kisitlama_istisnalari(data, personeller, gorevler)}
    sabit = {}
    for atama in parse_manuel_atamalar(data, personeller, gorevler, gun):
        sabit.setdefault(atama.personel_id, set()).add(atama.gun)
    kilitler = data.get("kilitliHedefler") or {}
    kotalar = data.get("gorevKotaOverrides") or {}
    if not isinstance(kilitler, dict) or not isinstance(kotalar, dict):
        raise ValueError("Aylık alt sınır onayında kilit ve kota bilgisi geçersiz.")
    korunan = {normalize_id(pid) for pid in kilitler}
    korunan.update(normalize_id(pid) for pid, kota in kotalar.items() if kota)
    roller = set()
    for onay in onaylar:
        if (not isinstance(onay, dict) or set(onay) != {"yil", "ay", "gorevAdi", "adet", "personelIds"}
                or any(type(onay[k]) is not int for k in ("yil", "ay", "adet"))
                or (onay["yil"], onay["ay"]) != (yil, ay)
                or not isinstance(onay["gorevAdi"], str) or onay["gorevAdi"] in roller
                or not isinstance(onay["personelIds"], list)
                or not 1 <= onay["adet"] <= len(onay["personelIds"])):
            raise ValueError("Aylık alt sınır onayının ayını, görevini, adaylarını ve sayısını kontrol edin.")
        rol, adet = onay["gorevAdi"], onay["adet"]
        roller.add(rol)
        sutun = sum((g.base_name or g.ad) == rol and not g.sentetik for g in gorevler)
        asil = {p.id: p for p in personeller if p.kisitli_gorev == rol}
        if (not sutun or not asil or any(
                not p.kisit_nobet_sayisi or p.tasma_gorevi or p.ikinci_tasma_gorevi or p.id in istisnali
                for p in asil.values())):
            raise ValueError(f"{rol} için aylık uyarlama yalnız sayısı belirli, taşmasız ve istisnasız ekipte geçerlidir.")
        alt = sum(p.kisit_nobet_sayisi[0] for p in asil.values())
        alt += sum(p.yedek_sinirlari[rol][0] for p in personeller if rol in p.yedek_sinirlari)
        if alt - gun * sutun != adet:
            raise ValueError(f"{rol} için aylık alt sınır onayı bu ayın görev ihtiyacıyla uyuşmuyor.")
        for raw in onay["personelIds"]:
            if (type(raw) not in (int, float, str) or isinstance(raw, float) and not math.isfinite(raw)
                    or isinstance(raw, str) and not raw.strip()):
                raise ValueError("Aylık alt sınır onayında geçersiz personel kimliği.")
            p = asil.get(normalize_id(raw))
            if not p or p.aylik_alt_sinir_payi:
                raise ValueError(f"{rol} için aylık alt sınır adayları tekil ve asıl ekipten olmalı.")
            minimum, maksimum = p.kisit_nobet_sayisi
            if (not 2 <= minimum < maksimum or p.min_nobet >= minimum or p.id in korunan
                    or len(sabit.get(p.id, ())) >= minimum):
                raise ValueError(f"{p.ad} için aylık uyarlama sınır, kilit, kota veya sabit nöbetlerle uyuşmuyor.")
            p.aylik_alt_sinir_payi = adet


def _yedek_sinirlarini_uygula(data, gorevler, personeller):
    """Yalnızca editörde seçilmiş yedeklere, o görev için kişi başı aralık koy."""
    sinirlar = data.get("gorevHavuzSinirlari", {})
    if not isinstance(sinirlar, dict):
        raise ValueError("Yedek nöbet sınırları görev bazında girilmelidir.")
    if not sinirlar:
        return
    havuzlar = data.get("gorevHavuzlari")
    if not isinstance(havuzlar, dict) or str(data.get("gorevHavuzlariModu")).strip().upper() != "YEDEK":
        raise ValueError("Nöbet sınırı için görev yedek havuzu seçin.")
    roller = {ad: g.base_name or g.ad for g in gorevler for ad in (g.ad, g.base_name) if ad}
    cache = build_personel_lookup(personeller)
    kisiler = {p.id: p for p in personeller}
    for ad, sinir in sinirlar.items():
        rol = roller.get(ad)
        uyeler = havuzlar.get(ad)
        if not rol or not isinstance(uyeler, list) or not uyeler:
            raise ValueError(f"{ad} için geçerli bir görev ve yedek personel seçin.")
        if (not isinstance(sinir, dict) or not sinir or set(sinir) - {"min", "max"}
                or any(type(n) is not int for n in sinir.values())
                or not 0 <= sinir.get("min", 0) <= sinir.get("max", 31) <= 31):
            raise ValueError(f"{rol} yedek nöbet sınırları 0 ile 31 arasında tam sayı olmalı. "
                             "En fazla değeri en az değerinden küçük olamaz.")
        # parse_gorev_havuzlari ana grubu sonradan ekler. Eski kayıtta iki
        # listede birden bulunan ana personele de yedek sınırı uygulanmaz.
        for uye in uyeler:
            pid = _resolve_personel_id(uye, personeller, require_existing=True, _cache=cache)
            if pid is None:
                raise ValueError(f"{rol} yedek havuzunda listede olmayan personel var.")
            p = kisiler[pid]
            if p.kisitli_gorev != rol:
                p.yedek_sinirlari[rol] = (sinir.get("min", 0), sinir.get("max", 31))


def _ekip_desteklerini_uygula(data, gorevler, personeller):
    """Taşma yetkisini kişiden, günlük tercih sırasını ana görevden al."""
    destekler = data.get("ekipDestekleri", {})
    if not isinstance(destekler, dict):
        raise ValueError("Ekip desteği ana görev bazında girilmelidir.")
    roller = {ad: g.base_name or g.ad for g in gorevler for ad in (g.ad, g.base_name) if ad}
    kisiler = {p.id: p for p in personeller}
    cache = build_personel_lookup(personeller)
    for k in data.get("gorevKisitlamalari", []):
        if not isinstance(k, dict) or k.get("ikinciTasmaGorevi") is None:
            continue
        pid = _resolve_personel_id(k.get("personelId"), personeller, _cache=cache)
        p = kisiler.get(pid)
        ikinci = k["ikinciTasmaGorevi"]
        if (not p or not isinstance(ikinci, str) or ikinci not in roller
                or p.kisitli_gorev not in roller or p.tasma_gorevi not in roller
                or len({p.kisitli_gorev, p.tasma_gorevi, roller[ikinci]}) != 3):
            raise ValueError("İkinci taşma için kişi ve birbirinden farklı üç geçerli görev seçin.")
        p.ikinci_tasma_gorevi = roller[ikinci]
    for ana, tercihler in destekler.items():
        if ana not in roller or not isinstance(tercihler, list) or len(tercihler) > 2:
            raise ValueError("Ekip desteği için ana görev ve en fazla iki tercih seçin.")
        ekip = [p for p in personeller if p.kisitli_gorev == roller[ana]]
        if not ekip:
            raise ValueError(f"{ana} için önce Kişi-Görev Kısıtlaması bölümünden ekip oluşturun.")
        sira = []
        for tercih in tercihler:
            if not isinstance(tercih, dict) or set(tercih) - {"gorevAdi", "slotIdx"}:
                raise ValueError(f"{ana} ekip desteği tercihini kontrol edin.")
            ad, slot = tercih.get("gorevAdi"), tercih.get("slotIdx")
            if (not isinstance(ad, str) or ad not in roller or roller[ad] == roller[ana]
                    or roller[ad] in sira):
                raise ValueError(f"{ana} ekibi için ana görevden farklı, geçerli destek görevleri seçin.")
            # Eski istemcinin gönderdiği sütunu doğrula, tercihi görevin tüm sütunlarına uygula.
            if slot is not None and (type(slot) is not int or not 0 <= slot < len(gorevler)
                    or (gorevler[slot].base_name or gorevler[slot].ad) != roller[ad]):
                raise ValueError(f"{ana} ekibinin {ad} için seçtiği sütunu kontrol edin.")
            sira.append(roller[ad])
        for p in ekip:
            p.ekip_destegi = tuple(sira)


def parse_kurallar(data: Dict, personeller) -> List[SolverKural]:
    """OR-Tools çözücü için kuralları parse et (ayri + birlikte)"""
    _cache = build_personel_lookup(personeller)
    kurallar = []
    for k_data in data.get("kurallar", []):
        tur = k_data.get("tur")
        if tur not in ['ayri', 'birlikte']:
            continue

        kisiler = []
        kisiler_raw = k_data.get("kisiler", [])
        if isinstance(kisiler_raw, list):
            for v in kisiler_raw:
                pid = _resolve_personel_id(v, personeller, require_existing=True, _cache=_cache)
                if pid is not None and pid not in kisiler:
                    kisiler.append(pid)

        if len(kisiler) == 0:
            for key in ['p1', 'p2', 'p3']:
                pid = _resolve_personel_id(k_data.get(key), personeller, require_existing=True, _cache=_cache)
                if pid is not None and pid not in kisiler:
                    kisiler.append(pid)

        if len(kisiler) >= 2:
            # Arayüzde oluşturulan eski "birlikte" kayıtlarında politika alanı
            # yoktu. Bu kayıtları doğrudan günlük eşitlik hard kısıtı saymak,
            # Excel/VBA'daki anlamdan farklı olarak grubun her gün aynı anda
            # çalışmasını zorunlu kılar ve hedef gün tipi kotalarıyla kolayca
            # çözümsüzlük üretir. Politika açıkça verilmediyse birlikte kuralı
            # bir tercih (soft) kabul edilir; kullanıcının açıkça `hard` veya
            # `aslaGevsetme` seçtiği kayıtlar aynı şekilde korunur.
            politika_raw = k_data.get("politika")
            if not str(politika_raw or "").strip() and tur == "birlikte" and not parse_bool(k_data.get("aslaGevsetme"), False):
                politika = "soft"
            else:
                politika = str(politika_raw or "kullanici_onayli").strip().lower()
            if politika not in {"hard", "kullanici_onayli", "soft"}:
                politika = "kullanici_onayli"
            kurallar.append(SolverKural(
                tur=tur,
                kisiler=kisiler,
                politika=politika,
                asla_gevsetme=parse_bool(k_data.get("aslaGevsetme"), False) or politika == "hard",
                hedef_gun_sayisi=k_data.get("hedefGunSayisi"),
            ))

    return kurallar


def parse_gorev_kisitlamalari(data: Dict, personeller) -> Dict[int, dict]:
    """Görev kısıtlamalarını dict formatında parse et {personel_id: {gorevAdi, tasmaGorevi}}"""
    _cache = build_personel_lookup(personeller)
    gorev_kisitlamalari = {}
    for k_data in data.get("gorevKisitlamalari", []):
        if not isinstance(k_data, dict):
            continue
        pid = _resolve_personel_id(k_data.get("personelId"), personeller, require_existing=True, _cache=_cache)
        gorev_adi = k_data.get("gorevAdi")
        sayi = kisit_nobet_araligi(k_data)
        if sayi and pid is None:
            raise ValueError("Nöbet sayısı girilen personel bulunamadı.")
        if pid is not None and gorev_adi:
            if pid in gorev_kisitlamalari and (sayi or gorev_kisitlamalari[pid].get("nobetSayisi")):
                raise ValueError("Aynı kişi için birden fazla görev kısıtlaması var.")
            raw_dagilim = k_data.get("gunTipiDagilimi")
            dagilim = None
            if isinstance(raw_dagilim, dict):
                dagilim = {
                    tip: max(0, _safe_int(raw_dagilim.get(tip), 0))
                    for tip in GUN_TIPLERI
                }
                if not any(dagilim.values()):
                    dagilim = None
            gorev_kisitlamalari[pid] = {
                "gorevAdi": gorev_adi,
                "tasmaGorevi": k_data.get("tasmaGorevi"),
                **({"ikinciTasmaGorevi": k_data["ikinciTasmaGorevi"]} if k_data.get("ikinciTasmaGorevi") else {}),
                "gunTipiDagilimi": dagilim,
                "exclusive": parse_bool(k_data.get("exclusive"), False),
                **({"nobetSayisi": {"min": sayi[0], "max": sayi[1]}} if sayi else {}),
            }
    return gorev_kisitlamalari


def parse_manuel_atamalar(data: Dict, personeller, gorevler: List[SolverGorev],
                          gun_sayisi: int) -> List[SolverAtama]:
    """OR-Tools çözücü için manuel atamaları parse et"""
    _cache = build_personel_lookup(personeller)
    manuel_atamalar = []
    for m_data in data.get("manuelAtamalar", []):
        p_ad = m_data.get("personel") or m_data.get("personelAd")
        p_raw_id = m_data.get("personelId")
        p_id = _resolve_personel_id(p_raw_id, personeller, require_existing=True, _cache=_cache)
        if p_id is None:
            p_id = _resolve_personel_id(p_ad, personeller, require_existing=True, _cache=_cache)

        if p_id is None:
            continue

        gun = m_data.get("gun")
        if gun is None:
            continue
        try:
            gun = int(gun)
        except (ValueError, TypeError):
            continue

        if gun < 1 or gun > gun_sayisi:
            continue

        gorev_id = m_data.get("gorevId")
        gorev_adi = m_data.get("gorevAdi")
        gorev_base_adi = m_data.get("gorevBaseAdi")
        mazeret_onayli = parse_bool(m_data.get("mazeretOnayli"), False)
        slot_idx = None

        if gorev_id is not None:
            for g in gorevler:
                if ids_match(g.id, gorev_id):
                    slot_idx = g.slot_idx
                    break

        # slotIdx / gorevIdx fallback — bulunan slot'un base_name tutarlılığını doğrula
        if slot_idx is None:
            _raw_slot = _safe_int(m_data.get("slotIdx"), None)
            if _raw_slot is not None and 0 <= _raw_slot < len(gorevler):
                _found_base = gorevler[_raw_slot].base_name or gorevler[_raw_slot].ad
                if not gorev_base_adi or _found_base == gorev_base_adi:
                    slot_idx = _raw_slot
        if slot_idx is None:
            _raw_slot = _safe_int(m_data.get("gorevIdx"), None)
            if _raw_slot is not None and 0 <= _raw_slot < len(gorevler):
                _found_base = gorevler[_raw_slot].base_name or gorevler[_raw_slot].ad
                if not gorev_base_adi or _found_base == gorev_base_adi:
                    slot_idx = _raw_slot

        if slot_idx is None and gorev_adi:
            exact_matches = [g.slot_idx for g in gorevler if g.ad == gorev_adi]
            if len(exact_matches) == 1:
                slot_idx = exact_matches[0]

        if slot_idx is None and gorev_base_adi:
            base_matches = [
                g.slot_idx for g in gorevler
                if g.base_name == gorev_base_adi or g.ad == gorev_base_adi
            ]
            if len(base_matches) == 1:
                slot_idx = base_matches[0]

        if slot_idx is None and gorev_adi:
            for g in gorevler:
                if g.ad == gorev_adi:
                    slot_idx = g.slot_idx
                    break

        # Son fallback: base_name ile ilk match — SADECE gorev_base_adi yoksa kullan
        if slot_idx is None and gorev_base_adi:
            for g in gorevler:
                if g.base_name == gorev_base_adi or g.ad == gorev_base_adi:
                    slot_idx = g.slot_idx
                    break

        if slot_idx is not None and 0 <= slot_idx < len(gorevler):
            manuel_atamalar.append(SolverAtama(
                personel_id=p_id,
                gun=gun,
                slot_idx=slot_idx,
                gorev_adi=gorev_adi or "",
                mazeret_onayli=mazeret_onayli
            ))

    return manuel_atamalar


def parse_gorev_havuzlari(data: Dict, gorevler: List[SolverGorev],
                          personeller) -> Dict[str, Set[int]]:
    """nobet_coz için görev havuzlarını parse et.

    ``gorevHavuzlari`` alanı gönderilmişse authoritative kabul edilir; her rol
    yalnızca açıkça listelenen mevcut personelleri içerir ve boş liste deny-all
    anlamına gelir. Alan hiç gönderilmemişse eski
    ``gorevKisitlamalari[].havuzIds`` formatına geri dönülür.
    """

    def _normalize_gorev_adi(raw_gorev_adi):
        if not raw_gorev_adi:
            return None
        for g in gorevler:
            if g.ad == raw_gorev_adi or g.base_name == raw_gorev_adi:
                return g.base_name if g.base_name else g.ad
        return raw_gorev_adi

    _cache = build_personel_lookup(personeller)
    if "gorevHavuzlari" in data:
        gorev_havuzlari_raw = data.get("gorevHavuzlari")
        if not isinstance(gorev_havuzlari_raw, dict):
            raise ValueError("gorevHavuzlari nesne olmalı")

        gorev_havuzlari = {}
        for raw_role, ids in gorev_havuzlari_raw.items():
            role = _normalize_gorev_adi(raw_role)
            if not role:
                continue
            allowed_ids = set()
            raw_ids = ids if isinstance(ids, list) else []
            for raw_id in raw_ids:
                pid = _resolve_personel_id(raw_id, personeller, require_existing=True, _cache=_cache)
                if pid is not None:
                    allowed_ids.add(pid)
            gorev_havuzlari[role] = allowed_ids

        # Frontend's pool editor is a *backup* pool: constrained principals
        # are intentionally omitted from that list because they are already
        # assigned to the role.  A present ``gorevHavuzlari`` object used to
        # be interpreted as a complete allow-list, which silently excluded
        # those principals in the final solver (and could leave an otherwise
        # available person with zero candidate days).  Keep the strict
        # allow-list contract for API callers, but opt into the UI contract
        # explicitly with ``gorevHavuzlariModu: YEDEK``.
        if str(data.get("gorevHavuzlariModu") or "").strip().upper() == "YEDEK":
            for k_data in data.get("gorevKisitlamalari", []) or []:
                if not isinstance(k_data, dict):
                    continue
                role = _normalize_gorev_adi(k_data.get("gorevAdi"))
                if not role or role not in gorev_havuzlari:
                    continue
                pid = _resolve_personel_id(
                    k_data.get("personelId"), personeller,
                    require_existing=True, _cache=_cache,
                )
                if pid is not None:
                    gorev_havuzlari[role].add(pid)

        return gorev_havuzlari

    # ESKİ FORMAT: gorevKisitlamalari içindeki havuzIds (geriye uyumluluk)
    gorev_kisitlamalari_raw = data.get("gorevKisitlamalari", [])
    gorev_havuz_kayitlari = {}
    for k_data in gorev_kisitlamalari_raw:
        role = _normalize_gorev_adi(k_data.get("gorevAdi"))
        if not role:
            continue

        kayit = gorev_havuz_kayitlari.setdefault(role, {
            "kisitlilar": set(),
            "havuz": set(),
            "has_pool": False
        })

        kisit_pid = _resolve_personel_id(k_data.get("personelId"), personeller, require_existing=True, _cache=_cache)
        if kisit_pid is not None:
            kayit["kisitlilar"].add(kisit_pid)

        havuz_ids_raw = k_data.get("havuzIds", [])
        eklenen_havuz_id = False
        if isinstance(havuz_ids_raw, list):
            for raw_id in havuz_ids_raw:
                pid = _resolve_personel_id(raw_id, personeller, require_existing=True, _cache=_cache)
                if pid is not None:
                    kayit["havuz"].add(pid)
                    eklenen_havuz_id = True
        if eklenen_havuz_id:
            kayit["has_pool"] = True

    gorev_havuzlari = {}
    for role, kayit in gorev_havuz_kayitlari.items():
        if not kayit["has_pool"]:
            continue
        allowed_ids = kayit["kisitlilar"] | kayit["havuz"]
        if allowed_ids:
            gorev_havuzlari[role] = allowed_ids

    return gorev_havuzlari


def parse_kisitlama_istisnalari(data: Dict, personeller,
                                gorevler: List[SolverGorev]) -> List[Dict]:
    """Kisitlama istisnalarini parse et (manuel atama bazli gun/gorev izinleri)."""

    def _normalize_gorev_adi(raw_gorev_adi):
        if not raw_gorev_adi:
            return None
        for g in gorevler:
            if g.ad == raw_gorev_adi or g.base_name == raw_gorev_adi:
                return g.base_name if g.base_name else g.ad
        return str(raw_gorev_adi).strip() or None

    istisnalar = []
    seen = set()
    _cache = build_personel_lookup(personeller)
    for raw in data.get("kisitlamaIstisnalari", []):
        pid = _resolve_personel_id(raw.get("personelId"), personeller, require_existing=True, _cache=_cache)
        gun = _safe_int(raw.get("gun"), 0)
        istisna_gorev = _normalize_gorev_adi(raw.get("istisnaGorev") or raw.get("gorevAdi"))
        kisitli_gorev = _normalize_gorev_adi(raw.get("kisitliGorev"))
        if pid is None or gun < 1 or not istisna_gorev:
            continue

        key = (pid, gun, istisna_gorev)
        if key in seen:
            continue
        seen.add(key)

        istisnalar.append({
            "personel_id": pid,
            "gun": gun,
            "istisna_gorev": istisna_gorev,
            "kisitli_gorev": kisitli_gorev,
            "onay_tarihi": raw.get("onayTarihi")
        })

    return istisnalar


def parse_birlikte_istisnalari(data: Dict, personeller) -> List[Dict]:
    """Birlikte kurali + ayri bina istisnalarini parse et."""
    istisnalar = []
    seen = set()
    _cache = build_personel_lookup(personeller)
    for raw in data.get("birlikteIstisnalari", []):
        pid = _resolve_personel_id(raw.get("personelId"), personeller, require_existing=True, _cache=_cache)
        gun = _safe_int(raw.get("gun"), 0)
        if pid is None or gun < 1:
            continue
        key = (pid, gun)
        if key in seen:
            continue
        seen.add(key)
        istisnalar.append({
            "personel_id": pid,
            "gun": gun,
        })
    return istisnalar


def parse_aragun_istisnalari(data: Dict, personeller) -> List[Dict]:
    """Ara gun istisnalarini parse et."""
    istisnalar = []
    seen = set()
    _cache = build_personel_lookup(personeller)
    for raw in data.get("araGunIstisnalari", []):
        pid = _resolve_personel_id(raw.get("personelId"), personeller, require_existing=True, _cache=_cache)
        gun1 = _safe_int(raw.get("gun1"), 0)
        gun2 = _safe_int(raw.get("gun2"), 0)
        if pid is None or gun1 < 1 or gun2 < 1:
            continue
        g1, g2 = min(gun1, gun2), max(gun1, gun2)
        key = (pid, g1, g2)
        if key in seen:
            continue
        seen.add(key)
        istisnalar.append({
            "personel_id": pid,
            "gun1": g1,
            "gun2": g2,
        })
    return istisnalar


# ============================================
# YARDIMCI (İÇ)
# ============================================

def _parse_yillik_gerceklesen(p_data: Dict) -> Dict[str, int]:
    """Yıllık gerçekleşen verisini parse et"""
    yillik_gerceklesen = {}
    yg_raw = p_data.get("yillikGerceklesen", {})
    if isinstance(yg_raw, dict):
        for key, val in yg_raw.items():
            try:
                yillik_gerceklesen[key] = int(val)
            except (ValueError, TypeError):
                yillik_gerceklesen[key] = 0
    return yillik_gerceklesen


def _parse_gecmis_gorevler(p_data: Dict) -> Dict[str, int]:
    """Geçmiş özel görev verilerini parse et"""
    gecmis_gorevler = {}
    gg_raw = p_data.get("gecmisGorevler", {})
    if isinstance(gg_raw, dict):
        for key, val in gg_raw.items():
            try:
                gecmis_gorevler[key] = int(val)
            except (ValueError, TypeError):
                gecmis_gorevler[key] = 0
    return gecmis_gorevler
