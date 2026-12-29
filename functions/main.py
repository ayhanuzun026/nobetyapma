"""
Nöbet Yapma — Firebase Cloud Functions giriş noktası.
5 endpoint: nobet_dagit, nobet_kapasite, nobet_hedef_hesapla, nobet_coz, debug_event_log
"""

from firebase_functions import https_fn
from firebase_admin import initialize_app, auth as fb_auth
from datetime import datetime, timedelta, timezone
import json
import logging
import time
import uuid

from utils import (
    _safe_int, get_days_in_month,
    normalize_id,
    _find_duplicate_personel_ids,
    GUN_TIPLERI, JS_MAX_SAFE_INTEGER,
)
from kapasite import kapasite_hesapla
from kadro_portal import ADMIN_UIDLER
from http_helpers import _cors_preflight, _json_response, _error_response
from solve_strategy import solve_with_diagnostics
from preflight_analyzer import analyze_preflight
from firestore_logger import log_session
from planlayici import (
    frontend_gorev_kota_override_topla,
    frontend_kilitli_hedefleri_topla,
    plan_sabit_atamalari,
    ortak_plan_uret,
    plan_uygulama_override_from_data,
    plan_hash_bayat_mi,
    plan_girdi_hash,
    gorev_talep_raporu as ortak_gorev_talep_raporu,
    plan_kontrati_snapshot_hazirla,
)
from parsers import (
    build_gun_tipleri,
    parse_solver_gorevler, parse_solver_gorevler_nobet_coz,
    parse_solver_personeller_hedef, parse_solver_personeller_coz,
    parse_kurallar,
    parse_gorev_kisitlamalari, parse_gorev_havuzlari,
    parse_kisitlama_istisnalari,
    parse_birlikte_istisnalari, parse_aragun_istisnalari,
    parse_kurum_profili,
)

initialize_app()
logger = logging.getLogger(__name__)

# Girdi boyut üst sınırları — kimliksiz kaynak tükenmesi / OOM koruması.
# Gerçekçi kullanımın çok üzerinde; milyonlarca slot/personel ile modelin
# belleği patlatmasını (ör. parse_solver_gorevler_nobet_coz while döngüsü) engeller.
MAX_SLOT_SAYISI = 50
MAX_PERSONEL = 1000
MAX_GOREV = 300
MAX_COZUM_SURESI = 480
DEBUG_RETENTION_DAYS = 30


def _validate_request_shape(data: dict) -> None:
    """Reject malformed JSON containers before parser code dereferences them."""
    if not isinstance(data, dict):
        raise ValueError("İstek gövdesi JSON nesnesi olmalıdır.")
    for alan in ("personeller", "gorevler", "resmiTatiller"):
        if alan in data and data[alan] is not None and not isinstance(data[alan], list):
            raise ValueError(f"{alan} liste biçiminde olmalıdır.")
    for alan in ("personeller", "resmiTatiller"):
        for sira, kayit in enumerate(data.get(alan) or [], start=1):
            if not isinstance(kayit, dict):
                raise ValueError(f"{alan}[{sira}] nesne biçiminde olmalıdır.")
    for sira, kayit in enumerate(data.get("gorevler") or [], start=1):
        if not isinstance(kayit, (dict, str)):
            raise ValueError(f"gorevler[{sira}] nesne veya metin olmalıdır.")


def _debug_detay_sinirla(value):
    """Debug endpoint'inde yalnız izinli tanı alanlarını sakla, ham PII alma."""
    if not isinstance(value, dict):
        return {}
    izinli = {"tur", "sayac", "gun_sayisi", "gun", "durum", "asama", "kod", "kaynak"}
    temiz = {}
    for key, val in value.items():
        if str(key) not in izinli:
            continue
        if isinstance(val, (bool, int, float)) or val is None:
            temiz[str(key)] = val
        elif isinstance(val, str):
            temiz[str(key)] = val[:80]
    return temiz


def _gun_tipleri_kapsam_raporu(gun_sayisi: int, gun_tipleri) -> dict:
    """Gün tipi haritasının fiziksel ay kapsamını doğrular.

    Hedef modeli yalnız verilen gün tiplerini saydığı için 30 günlük ayda iki
    gün eksik harita sessizce 240 yerine 224/220 gibi daha küçük bir talep
    üretebilir. Bu rapor, plan kurulmadan önce eksik/fazla/tanımsız kayıtları
    görünür bir sözleşme hatasına dönüştürmek için ortak kullanılır.
    """
    raw = gun_tipleri if isinstance(gun_tipleri, dict) else {}
    beklenen = set(range(1, int(gun_sayisi) + 1))
    sayisal = set()
    sayisal_olmayan = []
    tanimsiz_tipler = []
    for raw_gun, tip in raw.items():
        try:
            gun = int(raw_gun)
        except (TypeError, ValueError):
            sayisal_olmayan.append(str(raw_gun))
            continue
        sayisal.add(gun)
        if tip not in GUN_TIPLERI:
            tanimsiz_tipler.append({"gun": gun, "tip": tip})
    eksik = sorted(beklenen - sayisal)
    fazla = sorted(sayisal - beklenen)
    return {
        "beklenen_gun_sayisi": int(gun_sayisi),
        "verilen_gun_sayisi": len(sayisal),
        "eksik_gunler": eksik,
        "fazladan_gunler": fazla,
        "sayisal_olmayan_gunler": sayisal_olmayan,
        "tanimsiz_tipler": tanimsiz_tipler,
        "tam": not eksik and not fazla and not sayisal_olmayan and not tanimsiz_tipler,
    }


def _gun_tipleri_kapsam_hatasi(gun_sayisi: int, gun_tipleri):
    """Geçersiz gün tipi haritası için endpoint yanıtı, geçerliyse ``None``."""
    rapor = _gun_tipleri_kapsam_raporu(gun_sayisi, gun_tipleri)
    if rapor["tam"]:
        return None
    parcalar = []
    if rapor["eksik_gunler"]:
        parcalar.append(f"eksik günler: {rapor['eksik_gunler']}")
    if rapor["fazladan_gunler"]:
        parcalar.append(f"fazladan günler: {rapor['fazladan_gunler']}")
    if rapor["sayisal_olmayan_gunler"]:
        parcalar.append(f"geçersiz gün anahtarları: {rapor['sayisal_olmayan_gunler']}")
    if rapor["tanimsiz_tipler"]:
        parcalar.append(f"tanımsız gün tipleri: {rapor['tanimsiz_tipler']}")
    return _json_response({
        "error": "Gün tipi haritası ayın tüm günlerini geçerli tiplerle kapsamalıdır. " + "; ".join(parcalar),
        "error_type": "GunTipiKapsamHatasi",
        "gunTipiKapsam": rapor,
    }, status=400)


def _gun_tipleri_istekten_uret(data: dict, yil: int, ay: int, gun_sayisi: int, resmi_tatiller):
    """Gün tipi haritasını ortak biçimde normalize eder.

    Harita gönderilmemişse takvimden üretilir. Açıkça gönderilmiş eksik veya
    tanımsız kayıtlar sessizce tamamlanmaz, kapsam doğrulamasında raporlanır.
    """
    if "gunTipleri" not in data or data.get("gunTipleri") is None:
        return build_gun_tipleri(yil, ay, gun_sayisi, resmi_tatiller)
    raw = data.get("gunTipleri")
    if not isinstance(raw, dict):
        raise ValueError("gunTipleri sözlük biçiminde olmalıdır")
    try:
        return {int(k): v for k, v in raw.items()}
    except (TypeError, ValueError) as exc:
        raise ValueError(f"gunTipleri gün anahtarı geçersiz: {exc}") from exc


def _validate_input_sizes(data: dict, slot_sayisi: int) -> None:
    """Girdi boyutlarını üst sınırlara karşı doğrular; aşımda ValueError fırlatır."""
    if slot_sayisi > MAX_SLOT_SAYISI:
        raise ValueError(f"slotSayisi çok büyük: {slot_sayisi} (üst sınır {MAX_SLOT_SAYISI})")
    n_personel = len(data.get("personeller") or [])
    if n_personel > MAX_PERSONEL:
        raise ValueError(f"Personel sayısı çok büyük: {n_personel} (üst sınır {MAX_PERSONEL})")
    n_gorev = len(data.get("gorevler") or [])
    if n_gorev > MAX_GOREV:
        raise ValueError(f"Görev sayısı çok büyük: {n_gorev} (üst sınır {MAX_GOREV})")


def _solver_suresi(data: dict, default: int, upper_bound: int = MAX_COZUM_SURESI) -> int:
    return max(5, min(_safe_int(data.get("maxSure", default), default), upper_bound))


def _debug_deger_sinirla(value, max_bytes: int = 20_000):
    try:
        raw = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        raw = str(value)
    if len(raw.encode("utf-8")) <= max_bytes:
        return value
    return {"truncated": True, "preview": raw[:4000]}


def _parse_cozum_parametreleri(data: dict, slot_default: int, slot_raw=None):
    yil = _safe_int(data.get("yil", 2025), 2025)
    ay = _safe_int(data.get("ay", 1), 1)
    slot_value = slot_raw if slot_raw is not None else data.get("slotSayisi", slot_default)
    slot_sayisi = _safe_int(slot_value, slot_default)
    ara_gun = _safe_int(data.get("araGun", 2), 2)
    return yil, ay, slot_sayisi, ara_gun


def _istemci_kimliklerini_uygula(cikti, data):
    """Arayüzdeki satırları istek kimlikleriyle eşleştir. İmzalı planı koru."""
    kimlikler = {}
    for kisi in data.get("personeller") or []:
        ham = kisi.get("id")
        if not kisi.get("ad") or ham is None:
            continue
        pid = normalize_id(ham)
        if isinstance(ham, str) and str(pid) != ham:
            kimlikler[str(pid)] = ham
        elif isinstance(ham, int) and abs(ham) > JS_MAX_SAFE_INTEGER:
            kimlikler[str(pid)] = str(ham)
        elif isinstance(ham, float) and ham != pid:
            # Eski sürümde zaman damgasına kesir eklenerek üretilen
            # kimlikleri aynı JSON sayısı olarak geri ver.
            kimlikler[str(pid)] = ham
    if not kimlikler:
        return cikti

    def esle(pid):
        return kimlikler.get(str(pid), pid)

    def satirlar(kayitlar, alan):
        return [{**k, alan: esle(k[alan])} if alan in k else k for k in kayitlar]

    # Aynı nesneler plan ve analiz içinde de bulunabilir. Yalnız arayüze
    # dönen satırları kopyala, çözümde kullanılan kimlikleri değiştirme.
    yanit = dict(cikti)
    for alan, anahtar in (("hedefler", "id"), ("atamalar", "personel_id"), ("kapasiteler", "id")):
        if isinstance(cikti.get(alan), list):
            yanit[alan] = satirlar(cikti[alan], anahtar)
    ist = dict(cikti.get("istatistikler") or {})
    for zarf, alan in ((yanit, "hedefTanisi"), (ist, "hedef_tanisi")):
        tani = zarf.get(alan)
        if isinstance(tani, dict) and "personel_id" in tani:
            zarf[alan] = {**tani, "personel_id": esle(tani["personel_id"])}
    if "kisi_detay" in ist:
        ist["kisi_detay"] = satirlar(ist["kisi_detay"], "personel_id")
    if "birlikte_gruplar" in ist:
        ist["birlikte_gruplar"] = [
            {**grup, "personel_ids": list(map(esle, grup["personel_ids"]))}
            if "personel_ids" in grup else grup for grup in ist["birlikte_gruplar"]
        ]
    if "istatistikler" in cikti:
        yanit["istatistikler"] = ist
    if isinstance(cikti.get("fizibilite"), dict):
        yanit["fizibilite"] = dict(cikti["fizibilite"])
    for zarf in (yanit, yanit.get("fizibilite") or {}):
        kismi = zarf.get("kismi_cozum")
        if kismi and kismi.get("atamalar"):
            zarf["kismi_cozum"] = {**kismi, "atamalar": satirlar(kismi["atamalar"], "personel_id")}
    return yanit


def _cizelge_olustur(gun_sayisi: int, gorevler, atamalar):
    cizelge = {str(g): [None] * len(gorevler) for g in range(1, gun_sayisi + 1)}
    for atama in atamalar:
        cizelge[str(atama['gun'])][atama['slot_idx']] = atama['personel_ad']
    return cizelge


def _hazirlik_analizi_ekle(cikti: dict, plan_kontrati, *, gun_sayisi: int,
                           gun_tipleri: dict, personeller, gorevler, kurallar,
                           gorev_havuzlari, manuel_atamalar, ara_gun: int,
                           kisitlama_istisnalari, aragun_istisnalari=None,
                           kapasite_ayarlari=None, saat_degerleri=None) -> None:
    try:
        _plan_dict = cikti.get('planKontrati') or (
            ((cikti.get('istatistikler') or {}).get('plan') or {}).get('kontrat')
        )
        if not _plan_dict:
            _plan_dict = (
                plan_kontrati.to_dict()
                if hasattr(plan_kontrati, 'to_dict')
                else (plan_kontrati or {})
            )
        _haz = analyze_preflight(
            gun_sayisi=gun_sayisi, gun_tipleri=gun_tipleri, personeller=personeller,
            gorevler=gorevler, kurallar=kurallar, gorev_havuzlari=gorev_havuzlari,
            manuel_atamalar=manuel_atamalar, ara_gun=ara_gun, plan_kontrati=_plan_dict,
            kisitlama_istisnalari=kisitlama_istisnalari,
            aragun_istisnalari=aragun_istisnalari,
            saat_degerleri=saat_degerleri, cozum_istatistikleri=cikti.get("istatistikler"),
            max_preview=30
        )
        cikti['hazirlikAnalizi'] = _haz
        talep_raporu = _gorev_talep_raporu(
            gun_sayisi=gun_sayisi,
            gun_tipleri=gun_tipleri,
            gorevler=gorevler,
            kapasite_ayarlari=kapasite_ayarlari,
        )
        cikti['talepRaporu'] = talep_raporu
        cikti.setdefault('istatistikler', {})['talep_raporu'] = talep_raporu
    except Exception as _e:
        cikti['hazirlikAnalizi'] = {'skor': 0, 'sorunlar': [{'kod': 'ANALIZ_HATA', 'oneri': str(_e)[:120]}]}


def _sonuc_plan_ve_hedefler(sonuc, varsayilan_hedefler: dict):
    """Solver'in fiilen kullandigi son plan kontratini ve hedefleri dondurur."""
    istatistikler = getattr(sonuc, 'istatistikler', None) or {}
    plan = (istatistikler.get('plan') or {}).get('kontrat') or {}
    hedefler = plan.get('hedefler') if isinstance(plan, dict) else None
    return plan, (hedefler or varsayilan_hedefler)


# Tüm endpoint'lerin kullandığı talep sözleşmesi planlayıcıdaki ortak
# yardımcıdır. Eski isim geriye dönük test ve çağrılar için korunur.
_gorev_talep_raporu = ortak_gorev_talep_raporu


# Kimlik doğrulama: endpoint'ler geçerli bir Firebase ID token ister.
# REQUIRE_AUTH=False yaparak (acil durum) geçici kapatılabilir. Anonim (misafir)
# token'lar da kabul edilir — mevcut misafir akışını korumak için. Daha sıkı koruma
# için anonim reddedilebilir veya Firebase App Check eklenebilir.
REQUIRE_AUTH = True


def _authorized(req) -> bool:
    """Authorization: Bearer <Firebase ID token> başlığını doğrular."""
    if not REQUIRE_AUTH:
        return True
    header = req.headers.get("Authorization", "") or ""
    if not header.startswith("Bearer "):
        return False
    token = header[len("Bearer "):].strip()
    if not token:
        return False
    try:
        fb_auth.verify_id_token(token)
        return True
    except Exception as exc:
        logger.warning("Geçersiz kimlik token'ı: %s", exc)
        return False


# ============================================
# ENDPOINT: nobet_dagit (OR-Tools hizli onizleme)
# ============================================

@https_fn.on_request(min_instances=0, max_instances=10, timeout_sec=540, memory=1024)
def nobet_dagit(req: https_fn.Request) -> https_fn.Response:
    if req.method == 'OPTIONS':
        return _cors_preflight()

    if not _authorized(req):
        return _json_response({"error": "Yetkilendirme gerekli (geçersiz veya eksik kimlik)."}, status=401)

    t0 = time.time()
    data = None
    try:
        data = req.get_json(silent=True)
        if not data:
            return _json_response({"error": "Veri gönderilmedi"}, status=400)
        try:
            _validate_request_shape(data)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "GirdiFormati"}, status=400)

        try:
            yil, ay, slot_sayisi, ara_gun = _parse_cozum_parametreleri(
                data,
                slot_default=len(data.get("gorevler") or []) or 8,
                slot_raw=data.get("gunlukSayi"),
            )
        except (ValueError, TypeError) as ve:
            return _json_response({"error": f"Geçersiz parametre değeri: {ve}", "error_type": "ValueError"}, status=400)

        if not (1 <= ay <= 12):
            return _json_response({"error": f"Geçersiz ay değeri: {ay}"}, status=400)
        if not (2000 <= yil <= 2100):
            return _json_response({"error": f"Geçersiz yıl değeri: {yil}"}, status=400)
        if slot_sayisi < 1:
            return _json_response({"error": f"Geçersiz slot sayısı: {slot_sayisi}"}, status=400)

        try:
            _validate_input_sizes(data, slot_sayisi)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "GirdiCokBuyuk"}, status=400)

        resmi_tatiller = data.get("resmiTatiller", [])
        saat_degerleri = data.get("saatDegerleri", None)

        gun_sayisi = get_days_in_month(yil, ay)
        try:
            gun_tipleri = _gun_tipleri_istekten_uret(data, yil, ay, gun_sayisi, resmi_tatiller)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "GunTipiHatasi"}, status=400)
        gun_tipleri_hatasi = _gun_tipleri_kapsam_hatasi(gun_sayisi, gun_tipleri)
        if gun_tipleri_hatasi is not None:
            return gun_tipleri_hatasi
        gorevler = parse_solver_gorevler_nobet_coz(data, slot_sayisi)
        if len(gorevler) > MAX_SLOT_SAYISI:
            return _json_response({
                "error": f"Görev/slot sayısı çok büyük: {len(gorevler)} (üst sınır {MAX_SLOT_SAYISI})",
                "error_type": "GirdiCokBuyuk",
            }, status=400)
        try:
            personeller = parse_solver_personeller_coz(data, gorevler)
            manuel_atamalar = plan_sabit_atamalari(data, personeller, gorevler, gun_sayisi)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "GirdiFormati"}, status=400)

        if not personeller:
            return _json_response({"error": "Personel listesi bos."}, status=400)
        if not gorevler:
            return _json_response({"error": "Gorev listesi bos."}, status=400)

        duplicate_ids = _find_duplicate_personel_ids(personeller)
        if duplicate_ids:
            return _json_response({"error": "Duplicate personel ID", "duplicateIds": duplicate_ids}, status=400)

        try:
            gorev_havuzlari = parse_gorev_havuzlari(data, gorevler, personeller)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "ValueError"}, status=400)
        kisitlama_istisnalari = parse_kisitlama_istisnalari(data, personeller, gorevler)
        birlikte_istisnalari = parse_birlikte_istisnalari(data, personeller)
        aragun_istisnalari = parse_aragun_istisnalari(data, personeller)
        kurallar = parse_kurallar(data, personeller)

        birlikte_kurallar = [k for k in kurallar if k.tur == 'birlikte']
        gorev_kisitlamalari_dict = parse_gorev_kisitlamalari(data, personeller)
        kilitli_hedefler = frontend_kilitli_hedefleri_topla(
            personeller, data.get("kilitliHedefler")
        )
        gorev_kota_overrides = frontend_gorev_kota_override_topla(
            personeller, data.get("gorevKotaOverrides")
        )
        kurum_profili = parse_kurum_profili(data.get("kurumProfili"))
        uygulama_override = plan_uygulama_override_from_data(data)
        planlama = ortak_plan_uret(
            gun_sayisi=gun_sayisi,
            gun_tipleri=gun_tipleri,
            personeller=personeller,
            gorevler=gorevler,
            birlikte_kurallar=birlikte_kurallar,
            kurallar=kurallar,
            gorev_kisitlamalari=gorev_kisitlamalari_dict,
            manuel_atamalar=manuel_atamalar,
            ara_gun=ara_gun,
            saat_degerleri=saat_degerleri,
            kilitli_hedefler=kilitli_hedefler,
            gorev_kota_overrides=gorev_kota_overrides,
            kaynak="nobet_dagit_ortak_plan",
            gorev_havuzlari=gorev_havuzlari,
            kisitlama_istisnalari=kisitlama_istisnalari,
            birlikte_istisnalari=birlikte_istisnalari,
            aragun_istisnalari=aragun_istisnalari,
            kurum_profili=kurum_profili,
            resmi_tatil_gunleri={_safe_int(t.get("gun", 0), 0) for t in (resmi_tatiller or [])},
            gorev_kapasite_ayarlari=data.get("gorevKapasiteAyar"),
            uygulama_override=uygulama_override,
        )
        hedefler = planlama.get("hedefler_map", {})
        plan_kontrati = planlama.get("plan_kontrati")
        if not planlama.get("basarili") or not hedefler:
            ist = getattr(planlama.get("hedef_sonuc"), "istatistikler", None) or {}
            durum = str(ist.get("karar_durumu") or ist.get("status") or "UNKNOWN").upper()
            return _json_response(_istemci_kimliklerini_uygula({
                "error": planlama.get("mesaj") or "Planlama sonucu boş.",
                "error_type": "PlanlamaHatasi",
                "asama": "HEDEF", "durum": durum, "karar_durumu": durum,
                "hedefTanisi": ist.get("hedef_tanisi") or {},
            }, data), status=400)

        max_sure = _solver_suresi(data, 120, 300)

        sonuc, gevsetme_bilgisi, teshis_bilgisi, kullanilan_ara_gun = solve_with_diagnostics(
            gun_sayisi=gun_sayisi, gun_tipleri=gun_tipleri,
            personeller=personeller, gorevler=gorevler,
            kurallar=kurallar, gorev_havuzlari=gorev_havuzlari,
            kisitlama_istisnalari=kisitlama_istisnalari,
            birlikte_istisnalari=birlikte_istisnalari,
            aragun_istisnalari=aragun_istisnalari,
            manuel_atamalar=manuel_atamalar, hedefler=hedefler,
            ara_gun=ara_gun, max_sure=max_sure,
            yil=yil, ay=ay, resmi_tatiller=resmi_tatiller, data=data,
            plan_kontrati=plan_kontrati.to_dict() if plan_kontrati else None,
            saat_degerleri=saat_degerleri,
        )
        son_plan_kontrati, aktif_hedefler = _sonuc_plan_ve_hedefler(sonuc, hedefler)

        cizelge = _cizelge_olustur(gun_sayisi, gorevler, sonuc.atamalar)

        kisi_ozet = []
        eksik_atamalar = []
        kisi_sayac = {}
        for atama in sonuc.atamalar:
            pid = atama.get('personel_id')
            kisi_sayac[pid] = kisi_sayac.get(pid, 0) + 1
        for p in personeller:
            h = aktif_hedefler.get(p.id) or aktif_hedefler.get(normalize_id(p.id)) or {}
            hedef_toplam = h.get('hedef_toplam', 0)
            gerceklesen = kisi_sayac.get(p.id, 0)
            fark = hedef_toplam - gerceklesen
            hedef_tipler = h.get('hedef_tipler', {})
            kisi_ozet.append({
                "ad": p.ad, "hedef": hedef_toplam, "gerceklesen": gerceklesen, "fark": fark,
                "kalanHici": hedef_tipler.get('hici', 0),
                "kalanPrs": hedef_tipler.get('prs', 0),
                "kalanCum": hedef_tipler.get('cum', 0),
                "kalanCmt": hedef_tipler.get('cmt', 0),
                "kalanPzr": hedef_tipler.get('pzr', 0),
            })
            if fark > 0:
                eksik_atamalar.append({
                    "personel": p.ad, "eksik": fark,
                    "detay": {
                        "hici": hedef_tipler.get('hici', 0),
                        "prs": hedef_tipler.get('prs', 0),
                        "cum": hedef_tipler.get('cum', 0),
                        "cmt": hedef_tipler.get('cmt', 0),
                        "pzr": hedef_tipler.get('pzr', 0),
                    }
                })

        excel_url = None
        excel_uyarisi = None
        try:
            from excel_export import create_excel
            from firebase_admin import storage

            excel_file = create_excel(
                yil, ay, cizelge, gorevler, personeller, aktif_hedefler, gun_sayisi,
                resmi_tatiller=resmi_tatiller,
            )
            bucket = storage.bucket()
            dosya_adi = f"sonuclar/{yil}_{ay}/nobet_{uuid.uuid4().hex}.xlsx"
            blob = bucket.blob(dosya_adi)
            blob.upload_from_file(
                excel_file,
                content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
            excel_url = blob.generate_signed_url(
                version="v4", expiration=timedelta(hours=1), method="GET"
            )
        except Exception as excel_err:
            # Çizelge hesabı başarılıysa Storage/export arızası sonucu kaybetmemeli.
            logger.exception("Excel sonucu üretilemedi veya yüklenemedi")
            excel_uyarisi = "Excel dosyası oluşturulamadı. Çizelgeyi yine de kullanabilirsiniz."

        cikti = {
            "basari": sonuc.basarili, "excelUrl": excel_url, "cizelge": cizelge,
            "kisiOzet": kisi_ozet, "eksikAtamalar": eksik_atamalar,
            "gorevler": [g.ad for g in gorevler],
            "istatistikler": sonuc.istatistikler,
            "planKontrati": son_plan_kontrati or (plan_kontrati.to_dict() if plan_kontrati else None),
            "mesaj": sonuc.mesaj, "sureMs": sonuc.sure_ms,
        }
        if excel_uyarisi:
            cikti["uyarilar"] = [excel_uyarisi]
        sure_ms = int((time.time() - t0) * 1000)
        log_session("nobet_dagit", data, cikti, sure_ms,
                    frontend_loglar=data.get("frontendLoglar"))
        # Hazırlık Analizi ekle
        _hazirlik_analizi_ekle(
            cikti, plan_kontrati,
            gun_sayisi=gun_sayisi, gun_tipleri=gun_tipleri,
            personeller=personeller, gorevler=gorevler, kurallar=kurallar,
            gorev_havuzlari=gorev_havuzlari, manuel_atamalar=manuel_atamalar,
            ara_gun=kullanilan_ara_gun, kisitlama_istisnalari=kisitlama_istisnalari,
            aragun_istisnalari=aragun_istisnalari,
            kapasite_ayarlari=data.get('gorevKapasiteAyar'), saat_degerleri=saat_degerleri,
        )
        return _json_response(cikti)

    except Exception as e:
        sure_ms = int((time.time() - t0) * 1000)
        log_session("nobet_dagit", data or {}, None, sure_ms, hata=e,
                    frontend_loglar=(data or {}).get("frontendLoglar"))
        return _error_response(e, "nobet_dagit")


# ============================================
# ENDPOINT: nobet_kapasite
# ============================================

@https_fn.on_request(min_instances=0, max_instances=10, timeout_sec=120, memory=1024)
def nobet_kapasite(req: https_fn.Request) -> https_fn.Response:
    if req.method == 'OPTIONS':
        return _cors_preflight()

    if not _authorized(req):
        return _json_response({"error": "Yetkilendirme gerekli (geçersiz veya eksik kimlik)."}, status=401)

    t0 = time.time()
    data = None
    try:
        data = req.get_json(silent=True)
        if not data:
            return _json_response({"error": "Veri gönderilmedi"}, status=400)
        try:
            _validate_request_shape(data)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "GirdiFormati"}, status=400)

        try:
            yil = _safe_int(data.get("yil", 2025), 2025)
            ay = _safe_int(data.get("ay", 1), 1)
            varsayilan_slot_sayisi = len(data.get("gorevler") or []) or 8
            slot_sayisi = _safe_int(
                data.get("slotSayisi", varsayilan_slot_sayisi),
                varsayilan_slot_sayisi,
            )
            ara_gun = _safe_int(data.get("araGun", 2), 2)
        except (ValueError, TypeError) as ve:
            return _json_response({"error": f"Geçersiz parametre değeri: {ve}", "error_type": "ValueError"}, status=400)

        if not (1 <= ay <= 12):
            return _json_response({"error": f"Geçersiz ay değeri: {ay}"}, status=400)
        if not (2000 <= yil <= 2100):
            return _json_response({"error": f"Geçersiz yıl değeri: {yil}"}, status=400)
        if slot_sayisi < 1:
            return _json_response({"error": f"Geçersiz slot sayısı: {slot_sayisi}"}, status=400)
        if ara_gun < 0:
            return _json_response({"error": f"Geçersiz ara gün değeri: {ara_gun}"}, status=400)
        try:
            _validate_input_sizes(data, slot_sayisi)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "GirdiCokBuyuk"}, status=400)

        resmi_tatiller = data.get("resmiTatiller", [])
        saat_degerleri = data.get("saatDegerleri", None)

        gun_sayisi = get_days_in_month(yil, ay)
        try:
            gun_tipleri = _gun_tipleri_istekten_uret(data, yil, ay, gun_sayisi, resmi_tatiller)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "GunTipiHatasi"}, status=400)
        gun_tipleri_hatasi = _gun_tipleri_kapsam_hatasi(gun_sayisi, gun_tipleri)
        if gun_tipleri_hatasi is not None:
            return gun_tipleri_hatasi
        gorevler = parse_solver_gorevler_nobet_coz(data, slot_sayisi)
        if len(gorevler) > MAX_SLOT_SAYISI:
            return _json_response({
                "error": f"Görev/slot sayısı çok büyük: {len(gorevler)} (üst sınır {MAX_SLOT_SAYISI})",
                "error_type": "GirdiCokBuyuk",
            }, status=400)
        slot_sayisi = len(gorevler)
        try:
            personeller = parse_solver_personeller_coz(data, gorevler)
            manuel_atamalar = plan_sabit_atamalari(data, personeller, gorevler, gun_sayisi)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "GirdiFormati"}, status=400)

        duplicate_ids = _find_duplicate_personel_ids(personeller)
        if duplicate_ids:
            return _json_response({"error": "Duplicate personel ID", "duplicateIds": duplicate_ids}, status=400)

        kurallar = parse_kurallar(data, personeller)
        birlikte_kurallar = [k for k in kurallar if k.tur == 'birlikte']
        gorev_kisitlamalari = parse_gorev_kisitlamalari(data, personeller)
        try:
            gorev_havuzlari = parse_gorev_havuzlari(data, gorevler, personeller)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "ValueError"}, status=400)
        kisitlama_istisnalari = parse_kisitlama_istisnalari(data, personeller, gorevler)
        birlikte_istisnalari = parse_birlikte_istisnalari(data, personeller)
        aragun_istisnalari = parse_aragun_istisnalari(data, personeller)
        kilitli_hedefler = frontend_kilitli_hedefleri_topla(
            personeller, data.get("kilitliHedefler")
        )
        gorev_kota_overrides = frontend_gorev_kota_override_topla(
            personeller, data.get("gorevKotaOverrides")
        )
        kurum_profili = parse_kurum_profili(data.get("kurumProfili"))
        max_ara_gun = _safe_int(data.get("maxAraGun", 0), 0)
        if kurum_profili == "112" and max_ara_gun <= 0:
            max_ara_gun = 5

        # Hedef önizlemesiyle birlikte geçerli bir plan snapshot'ı geldiyse
        # burada hedef CP-SAT'ini yeniden çalıştırma. Aynı snapshot'ı tam
        # görev-slotu kapasite modeline aktar; böylece hedef düğmesine basmak
        # için kapasite beklemek ve hedefleri iki kez üretmek gerekmez.
        gelen_snapshot = data.get("planKontrati") or data.get("planSnapshot")
        gelen_plan_hash = data.get("planHash")
        guncel_plan_hash = plan_girdi_hash(data)
        if plan_hash_bayat_mi(gelen_plan_hash, guncel_plan_hash):
            return _json_response({
                "error": "Plan girdileri değişti. Hedefleri yeniden hesaplayın.",
                "error_type": "PlanBayat",
                "gonderilenPlanHash": gelen_plan_hash,
                "guncelPlanHash": guncel_plan_hash,
            }, status=409)

        plan_snapshot = plan_kontrati_snapshot_hazirla(
            gelen_snapshot, personeller, ara_gun
        )
        if gelen_snapshot is not None and plan_snapshot is None:
            return _json_response({
                "error": "Gönderilen plan kontratı güncel girdilerle doğrulanamadı. Hedefleri yeniden hesaplayın.",
                "error_type": "PlanSnapshotGecersiz",
            }, status=409)

        if plan_snapshot is not None:
            planlama = {
                "basarili": True,
                "mesaj": "Gönderilen plan kontratı kullanıldı",
                "hedef_sonuc": None,
                "plan_kontrati": plan_snapshot,
                "hedefler_map": plan_snapshot.get("hedefler") or {},
            }
        else:
            # Eski istemciler için geriye uyumlu yol: snapshot yoksa ortak plan
            # bir kez üretilir ve kapasite modeline aktarılır.
            planlama = ortak_plan_uret(
                gun_sayisi=gun_sayisi,
                gun_tipleri=gun_tipleri,
                personeller=personeller,
                gorevler=gorevler,
                birlikte_kurallar=birlikte_kurallar,
                kurallar=kurallar,
                gorev_kisitlamalari=gorev_kisitlamalari,
                manuel_atamalar=manuel_atamalar,
                ara_gun=ara_gun,
                saat_degerleri=saat_degerleri,
                kilitli_hedefler=kilitli_hedefler,
                gorev_kota_overrides=gorev_kota_overrides,
                kaynak="nobet_hedef_hesapla_ortak_plan",
                gorev_havuzlari=gorev_havuzlari,
                kisitlama_istisnalari=kisitlama_istisnalari,
                birlikte_istisnalari=birlikte_istisnalari,
                aragun_istisnalari=aragun_istisnalari,
                kurum_profili=kurum_profili,
                resmi_tatil_gunleri={_safe_int(t.get("gun", 0), 0) for t in (resmi_tatiller or [])},
                gorev_kapasite_ayarlari=data.get("gorevKapasiteAyar"),
                uygulama_override=plan_uygulama_override_from_data(data),
            )
        plan_kontrati = planlama.get("plan_kontrati")
        hedefler = planlama.get("hedefler_map") or {}
        if not planlama.get("basarili") or not hedefler or not plan_kontrati:
            hedef_sonuc = planlama.get("hedef_sonuc")
            istatistikler = getattr(hedef_sonuc, "istatistikler", None) or {}
            # Ortak plan hedef modeli çözemediğinde kapasite sonucu fiziksel
            # kapasite katmanına aitmiş gibi ``UNKNOWN`` döndürülmemeli. Hedef
            # modeli kesin INFEASIBLE kanıtladıysa bu bilgi korunur; CP-SAT
            # süre içinde karar veremediyse UNKNOWN olarak kalır. Böylece
            # arayüz hangi aşamada durduğunu ve kararın kesinlik düzeyini
            # ayırt edebilir.
            ham_durum = str(
                istatistikler.get("karar_durumu")
                or istatistikler.get("status")
                or "UNKNOWN"
            ).strip().upper()
            if ham_durum not in {"INFEASIBLE", "UNKNOWN"}:
                ham_durum = "UNKNOWN"
            karar_durumu = ham_durum
            cikti = {
                "basari": False,
                "durum": karar_durumu,
                "karar_durumu": karar_durumu,
                "asama": "HEDEF",
                "uygulanabilir": False if karar_durumu == "INFEASIBLE" else None,
                "tam_doluluk_mumkun": None,
                "mesaj": planlama.get("mesaj") or "Ortak hedef/plan modeli sonuç üretemedi.",
                "hedefTanisi": istatistikler.get("hedef_tanisi", {}),
                "istatistikler": istatistikler,
                "kapsam": {
                    "asama": "HEDEF",
                    "otomatik_plan_hedefleri": "HEDEF_MODELI_BASARISIZ",
                    "plan_kontrati": "YOK",
                },
            }
            cikti["talepRaporu"] = _gorev_talep_raporu(
                gun_sayisi=gun_sayisi,
                gun_tipleri=gun_tipleri,
                gorevler=gorevler,
                kapasite_ayarlari=data.get("gorevKapasiteAyar"),
            )
            cikti.setdefault("istatistikler", {})["talep_raporu"] = cikti["talepRaporu"]
            sure_ms = int((time.time() - t0) * 1000)
            log_session("nobet_kapasite", data, cikti, sure_ms,
                        frontend_loglar=data.get("frontendLoglar"))
            return _json_response(_istemci_kimliklerini_uygula(cikti, data))

        sonuc = kapasite_hesapla(
            gun_sayisi=gun_sayisi, gun_tipleri=gun_tipleri,
            personeller=personeller, slot_sayisi=slot_sayisi,
            ara_gun=ara_gun, manuel_atamalar=manuel_atamalar,
            birlikte_istisnalari=birlikte_istisnalari,
            aragun_istisnalari=aragun_istisnalari,
            gorevler=gorevler, kurallar=kurallar,
            gorev_havuzlari=gorev_havuzlari,
            kisitlama_istisnalari=kisitlama_istisnalari,
            kilitli_hedefler=kilitli_hedefler,
            hedefler=hedefler,
            plan_kontrati=plan_kontrati.to_dict() if hasattr(plan_kontrati, "to_dict") else plan_kontrati,
            kurum_profili=kurum_profili,
            max_sure_saniye=min(20, _solver_suresi(data, 10, upper_bound=20)),
            max_ara_gun=max_ara_gun,
        )

        cikti = {
            "basari": sonuc.get("durum") == "FEASIBLE",
            **sonuc,
            "asama": "KAPASITE",
            "karar_durumu": str(sonuc.get("durum") or "UNKNOWN").upper(),
            # ``planHash`` is the input snapshot hash consumed by
            # ``nobet_coz`` for stale-plan detection.  The contract's
            # content hash remains available as ``planKontrati.plan_hash``;
            # returning that different hash here makes a capacity-approved
            # plan fail the final 409 check even when no input changed.
            "planHash": guncel_plan_hash,
            "planKontrati": plan_kontrati.to_dict() if hasattr(plan_kontrati, "to_dict") else plan_kontrati,
            "hedefler": (
                planlama.get("hedef_sonuc").hedefler
                if planlama.get("hedef_sonuc") else [
                    {
                        "id": pid,
                        "ad": hedef.get("ad", ""),
                        "hedef_toplam": hedef.get("hedef_toplam", 0),
                        **{
                            f"hedef_{tip}": (hedef.get("hedef_tipler") or {}).get(tip, 0)
                            for tip in ("hici", "prs", "cum", "cmt", "pzr")
                        },
                        "hedef_tipler": dict(hedef.get("hedef_tipler") or {}),
                        "gorev_kotalari": dict(hedef.get("gorev_kotalari") or {}),
                        "hedef_we": sum((hedef.get("hedef_tipler") or {}).get(tip, 0) for tip in ("cum", "cmt", "pzr")),
                        "hedef_wd": sum((hedef.get("hedef_tipler") or {}).get(tip, 0) for tip in ("hici", "prs")),
                    }
                    for pid, hedef in sorted(hedefler.items(), key=lambda item: str(item[0]))
                ]
            ),
            "gorevKotalari": (
                planlama.get("hedef_sonuc").gorev_kotalari
                if planlama.get("hedef_sonuc") else {
                    str(pid): dict(hedef.get("gorev_kotalari") or {})
                    for pid, hedef in hedefler.items()
                    if hedef.get("gorev_kotalari")
                }
            ),
        }
        cikti['talepRaporu'] = _gorev_talep_raporu(
            gun_sayisi=gun_sayisi,
            gun_tipleri=gun_tipleri,
            gorevler=gorevler,
            kapasite_ayarlari=data.get('gorevKapasiteAyar'),
        )
        cikti.setdefault('istatistikler', {})['talep_raporu'] = cikti['talepRaporu']
        sure_ms = int((time.time() - t0) * 1000)
        log_session("nobet_kapasite", data, cikti, sure_ms,
                    frontend_loglar=data.get("frontendLoglar"))
        return _json_response(_istemci_kimliklerini_uygula(cikti, data))

    except Exception as e:
        sure_ms = int((time.time() - t0) * 1000)
        log_session("nobet_kapasite", data or {}, None, sure_ms, hata=e,
                    frontend_loglar=(data or {}).get("frontendLoglar"))
        return _error_response(e, "nobet_kapasite")


# ============================================
# ENDPOINT: nobet_hedef_hesapla
# ============================================

@https_fn.on_request(min_instances=0, max_instances=5, timeout_sec=300, memory=1024)
def nobet_hedef_hesapla(req: https_fn.Request) -> https_fn.Response:
    if req.method == 'OPTIONS':
        return _cors_preflight()

    if not _authorized(req):
        return _json_response({"error": "Yetkilendirme gerekli (geçersiz veya eksik kimlik)."}, status=401)

    t0 = time.time()
    data = None
    try:
        data = req.get_json(silent=True)
        if not data:
            return _json_response({"error": "Veri gönderilmedi"}, status=400)
        try:
            _validate_request_shape(data)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "GirdiFormati"}, status=400)

        try:
            yil = _safe_int(data.get("yil", 2025), 2025)
            ay = _safe_int(data.get("ay", 1), 1)
            # İstemci gün sayısını göndermese bile yıl/ay takviminden türet.
            # Sabit 31 varsayımı Şubat ve 30 günlük aylarda hedef talebini
            # sessizce büyütüyordu.
            varsayilan_gun_sayisi = get_days_in_month(yil, ay)
            gun_sayisi_raw = data.get("gunSayisi")
            gun_sayisi = _safe_int(
                varsayilan_gun_sayisi if gun_sayisi_raw is None else gun_sayisi_raw,
                varsayilan_gun_sayisi,
            )
            varsayilan_slot_sayisi = len(data.get("gorevler") or []) or 8
            slot_sayisi = _safe_int(
                data.get("slotSayisi", varsayilan_slot_sayisi),
                varsayilan_slot_sayisi,
            )
            gun_tipleri_raw = data.get("gunTipleri")
            if gun_tipleri_raw is None:
                gun_tipleri = None
            elif not isinstance(gun_tipleri_raw, dict):
                raise ValueError("gunTipleri sözlük biçiminde olmalıdır")
            else:
                gun_tipleri = {int(k): v for k, v in gun_tipleri_raw.items()}
            ara_gun = _safe_int(data.get("araGun", 2), 2)
        except (ValueError, TypeError) as ve:
            return _json_response({"error": f"Geçersiz parametre değeri: {ve}", "error_type": "ValueError"}, status=400)

        if not (1 <= ay <= 12):
            return _json_response({"error": f"Geçersiz ay değeri: {ay}"}, status=400)
        if not (2000 <= yil <= 2100):
            return _json_response({"error": f"Geçersiz yıl değeri: {yil}"}, status=400)
        if slot_sayisi < 1:
            return _json_response({"error": f"Geçersiz slot sayısı: {slot_sayisi}"}, status=400)
        if gun_sayisi < 1 or gun_sayisi > 31:
            return _json_response({"error": f"Geçersiz gün sayısı: {gun_sayisi}"}, status=400)
        if gun_sayisi != get_days_in_month(yil, ay):
            return _json_response({
                "error": (
                    f"Gün sayısı takvimle uyuşmuyor: {yil}-{ay:02d} ayı "
                    f"{get_days_in_month(yil, ay)} gün olmalı, {gun_sayisi} gönderildi."
                ),
                "error_type": "GunSayisiTakvimHatasi",
                "takvimGunSayisi": get_days_in_month(yil, ay),
                "gonderilenGunSayisi": gun_sayisi,
            }, status=400)
        try:
            _validate_input_sizes(data, max(slot_sayisi, len(data.get("gorevler") or [])))
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "GirdiCokBuyuk"}, status=400)

        saat_degerleri = data.get("saatDegerleri", None)
        resmi_tatiller = data.get("resmiTatiller", [])

        if gun_tipleri is None:
            try:
                gun_tipleri = _gun_tipleri_istekten_uret(
                    data, yil, ay,
                    gun_sayisi, resmi_tatiller
                )
            except ValueError as ve:
                return _json_response({"error": str(ve), "error_type": "GunTipiHatasi"}, status=400)
        gun_tipleri_hatasi = _gun_tipleri_kapsam_hatasi(gun_sayisi, gun_tipleri)
        if gun_tipleri_hatasi is not None:
            return gun_tipleri_hatasi

        gorevler = parse_solver_gorevler_nobet_coz(data, slot_sayisi)
        if len(gorevler) > MAX_SLOT_SAYISI:
            return _json_response({
                "error": f"Görev/slot sayısı çok büyük: {len(gorevler)} (üst sınır {MAX_SLOT_SAYISI})",
                "error_type": "GirdiCokBuyuk",
            }, status=400)
        try:
            personeller = parse_solver_personeller_coz(data, gorevler)
            manuel_atamalar = plan_sabit_atamalari(data, personeller, gorevler, gun_sayisi)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "GirdiFormati"}, status=400)

        duplicate_ids = _find_duplicate_personel_ids(personeller)
        if duplicate_ids:
            return _json_response({"error": "Duplicate personel ID", "duplicateIds": duplicate_ids}, status=400)

        kilitli_hedefler = frontend_kilitli_hedefleri_topla(
            personeller, data.get("kilitliHedefler")
        )
        gorev_kota_overrides = frontend_gorev_kota_override_topla(
            personeller, data.get("gorevKotaOverrides")
        )

        kurallar = parse_kurallar(data, personeller)
        birlikte_kurallar = [k for k in kurallar if k.tur == 'birlikte']
        gorev_kisitlamalari = parse_gorev_kisitlamalari(data, personeller)
        try:
            gorev_havuzlari = parse_gorev_havuzlari(data, gorevler, personeller)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "ValueError"}, status=400)

        kisitlama_istisnalari = parse_kisitlama_istisnalari(data, personeller, gorevler)
        birlikte_istisnalari = parse_birlikte_istisnalari(data, personeller)
        aragun_istisnalari = parse_aragun_istisnalari(data, personeller)

        planlama = ortak_plan_uret(
            gun_sayisi=gun_sayisi,
            gun_tipleri=gun_tipleri,
            personeller=personeller,
            gorevler=gorevler,
            birlikte_kurallar=birlikte_kurallar,
            kurallar=kurallar,
            gorev_kisitlamalari=gorev_kisitlamalari,
            manuel_atamalar=manuel_atamalar,
            ara_gun=ara_gun,
            saat_degerleri=saat_degerleri,
            kilitli_hedefler=kilitli_hedefler,
            gorev_kota_overrides=gorev_kota_overrides,
            kaynak="nobet_hedef_hesapla_ortak_plan",
            gorev_havuzlari=gorev_havuzlari,
            kisitlama_istisnalari=kisitlama_istisnalari,
            birlikte_istisnalari=birlikte_istisnalari,
            aragun_istisnalari=aragun_istisnalari,
            kurum_profili=parse_kurum_profili(data.get("kurumProfili")),
            resmi_tatil_gunleri={_safe_int(t.get("gun", 0), 0) for t in (resmi_tatiller or [])},
            gorev_kapasite_ayarlari=data.get("gorevKapasiteAyar"),
            uygulama_override=plan_uygulama_override_from_data(data),
        )
        sonuc = planlama.get("hedef_sonuc")
        plan_kontrati = planlama.get("plan_kontrati")

        cikti = {
            "basari": sonuc.basarili, "hedefler": sonuc.hedefler,
            "birlikteAtamalar": sonuc.birlikte_atamalar,
            "gorevKotalari": sonuc.gorev_kotalari,
            "istatistikler": sonuc.istatistikler, "mesaj": sonuc.mesaj,
            "hedefTanisi": (sonuc.istatistikler or {}).get("hedef_tanisi", {}),
            "planKontrati": plan_kontrati.to_dict() if plan_kontrati else None,
            "planHash": plan_girdi_hash(data) if plan_kontrati else None,
            "asama": "HEDEF",
            "durum": (
                "FEASIBLE" if sonuc.basarili else
                str((sonuc.istatistikler or {}).get("karar_durumu")
                    or (sonuc.istatistikler or {}).get("status") or "UNKNOWN").upper()
            ),
            "karar_durumu": (
                "FEASIBLE" if sonuc.basarili else
                str((sonuc.istatistikler or {}).get("karar_durumu")
                    or (sonuc.istatistikler or {}).get("status") or "UNKNOWN").upper()
            ),
        }
        cikti['talepRaporu'] = _gorev_talep_raporu(
            gun_sayisi=gun_sayisi,
            gun_tipleri=gun_tipleri,
            gorevler=gorevler,
            kapasite_ayarlari=data.get('gorevKapasiteAyar'),
        )
        cikti.setdefault('istatistikler', {})['talep_raporu'] = cikti['talepRaporu']
        sure_ms = int((time.time() - t0) * 1000)
        log_session("nobet_hedef_hesapla", data, cikti, sure_ms,
                    frontend_loglar=data.get("frontendLoglar"))
        return _json_response(_istemci_kimliklerini_uygula(cikti, data))

    except Exception as e:
        sure_ms = int((time.time() - t0) * 1000)
        log_session("nobet_hedef_hesapla", data or {}, None, sure_ms, hata=e,
                    frontend_loglar=(data or {}).get("frontendLoglar"))
        return _error_response(e, "nobet_hedef_hesapla")


# ============================================
# ENDPOINT: nobet_coz
# ============================================

@https_fn.on_request(min_instances=0, max_instances=5, timeout_sec=540, memory=2048)
def nobet_coz(req: https_fn.Request) -> https_fn.Response:
    if req.method == 'OPTIONS':
        return _cors_preflight()

    if not _authorized(req):
        return _json_response({"error": "Yetkilendirme gerekli (geçersiz veya eksik kimlik)."}, status=401)

    t0 = time.time()
    data = None
    try:
        data = req.get_json(silent=True)
        if not data:
            return _json_response({"error": "Veri gönderilmedi"}, status=400)
        try:
            _validate_request_shape(data)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "GirdiFormati"}, status=400)

        try:
            yil, ay, slot_sayisi, ara_gun = _parse_cozum_parametreleri(
                data, slot_default=len(data.get("gorevler") or []) or 8,
            )
            max_sure = _solver_suresi(data, 300)
        except (ValueError, TypeError) as ve:
            return _json_response({"error": f"Geçersiz parametre değeri: {ve}", "error_type": "ValueError"}, status=400)

        if not (1 <= ay <= 12):
            return _json_response({"error": f"Geçersiz ay değeri: {ay}"}, status=400)
        if not (2000 <= yil <= 2100):
            return _json_response({"error": f"Geçersiz yıl değeri: {yil}"}, status=400)
        if slot_sayisi < 1:
            return _json_response({"error": f"Geçersiz slot sayısı: {slot_sayisi}"}, status=400)
        if ara_gun < 0:
            return _json_response({"error": f"Geçersiz ara gün değeri: {ara_gun}"}, status=400)

        try:
            _validate_input_sizes(data, slot_sayisi)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "GirdiCokBuyuk"}, status=400)

        resmi_tatiller = data.get("resmiTatiller", [])
        saat_degerleri = data.get("saatDegerleri", None)

        gun_sayisi = get_days_in_month(yil, ay)
        try:
            gun_tipleri = _gun_tipleri_istekten_uret(data, yil, ay, gun_sayisi, resmi_tatiller)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "GunTipiHatasi"}, status=400)
        gun_tipleri_hatasi = _gun_tipleri_kapsam_hatasi(gun_sayisi, gun_tipleri)
        if gun_tipleri_hatasi is not None:
            return gun_tipleri_hatasi
        gorevler = parse_solver_gorevler_nobet_coz(data, slot_sayisi)
        if len(gorevler) > MAX_SLOT_SAYISI:
            return _json_response({
                "error": f"Görev/slot sayısı çok büyük: {len(gorevler)} (üst sınır {MAX_SLOT_SAYISI})",
                "error_type": "GirdiCokBuyuk",
            }, status=400)
        try:
            personeller = parse_solver_personeller_coz(data, gorevler)
            manuel_atamalar = plan_sabit_atamalari(data, personeller, gorevler, gun_sayisi)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "GirdiFormati"}, status=400)

        logger.info("nobet_coz baslatildi: yil=%d, ay=%d, slot=%d, ara_gun=%d, personel=%d, gorev=%d",
                     yil, ay, slot_sayisi, ara_gun, len(personeller) if personeller else 0,
                     len(gorevler) if gorevler else 0)

        if not personeller:
            return _json_response({"error": "Personel listesi boş. En az 1 personel gereklidir."}, status=400)
        if not gorevler:
            return _json_response({"error": "Görev listesi boş. En az 1 görev tanımı gereklidir."}, status=400)
        if len(personeller) < slot_sayisi:
            logger.warning("Personel sayısı (%d) slot sayısından (%d) az — boş slotlar olabilir.",
                           len(personeller), slot_sayisi)

        duplicate_ids = _find_duplicate_personel_ids(personeller)
        if duplicate_ids:
            return _json_response({"error": "Duplicate personel ID", "duplicateIds": duplicate_ids}, status=400)

        try:
            gorev_havuzlari = parse_gorev_havuzlari(data, gorevler, personeller)
        except ValueError as ve:
            return _json_response({"error": str(ve), "error_type": "ValueError"}, status=400)
        kisitlama_istisnalari = parse_kisitlama_istisnalari(data, personeller, gorevler)
        birlikte_istisnalari = parse_birlikte_istisnalari(data, personeller)
        aragun_istisnalari = parse_aragun_istisnalari(data, personeller)
        kurallar = parse_kurallar(data, personeller)

        # Bayatlığı yeniden optimizasyonun değişebilen sonucuyla karşılaştırma.
        # Aynı girdiler hedef/çözüm endpoint'lerinde aynı imzayı üretir.
        gonderilen_plan_hash = data.get("planHash")
        guncel_plan_hash = plan_girdi_hash(data)
        if plan_hash_bayat_mi(gonderilen_plan_hash, guncel_plan_hash):
            return _json_response({
                "error": "Plan girdileri değişti. Hedefleri yeniden hesaplayın.",
                "error_type": "PlanBayat",
                "gonderilenPlanHash": gonderilen_plan_hash,
                "guncelPlanHash": guncel_plan_hash,
            }, status=409)

        # Hedef önizlemesinin ürettiği kontrat gönderildiyse final solver aynı
        # hedef/kota snapshot'ını tüketir. Böylece CP-SAT'in eşdeğer hedefler
        # arasından farklı bir dağılım seçmesi finalde yeni hedef üretmez.
        gelen_snapshot = data.get("planKontrati") or data.get("planSnapshot")
        plan_snapshot = plan_kontrati_snapshot_hazirla(
            gelen_snapshot, personeller, ara_gun
        )
        if gelen_snapshot is not None and plan_snapshot is None:
            return _json_response({
                "error": "Gönderilen plan kontratı güncel girdilerle doğrulanamadı. Hedefleri yeniden hesaplayın.",
                "error_type": "PlanSnapshotGecersiz",
            }, status=409)

        # Ortak planlayici: preview ve final ayni plani kullansin
        birlikte_kurallar = [k for k in kurallar if k.tur == 'birlikte']
        gorev_kisitlamalari_dict = parse_gorev_kisitlamalari(data, personeller)
        kilitli_hedefler = frontend_kilitli_hedefleri_topla(
            personeller, data.get("kilitliHedefler")
        )
        gorev_kota_overrides = frontend_gorev_kota_override_topla(
            personeller, data.get("gorevKotaOverrides")
        )

        if plan_snapshot is not None:
            planlama = {
                "basarili": True,
                "mesaj": "Gönderilen plan kontratı kullanıldı",
                "hedef_sonuc": None,
                "plan_kontrati": plan_snapshot,
                "hedefler_map": plan_snapshot["hedefler"],
            }
        else:
            try:
                planlama = ortak_plan_uret(
                    gun_sayisi=gun_sayisi,
                    gun_tipleri=gun_tipleri,
                    personeller=personeller,
                    gorevler=gorevler,
                    birlikte_kurallar=birlikte_kurallar,
                    kurallar=kurallar,
                    gorev_kisitlamalari=gorev_kisitlamalari_dict,
                    manuel_atamalar=manuel_atamalar,
                    ara_gun=ara_gun,
                    saat_degerleri=saat_degerleri,
                    kilitli_hedefler=kilitli_hedefler,
                    gorev_kota_overrides=gorev_kota_overrides,
                    gorev_havuzlari=gorev_havuzlari,
                    kisitlama_istisnalari=kisitlama_istisnalari,
                    birlikte_istisnalari=birlikte_istisnalari,
                    aragun_istisnalari=aragun_istisnalari,
                    kurum_profili=parse_kurum_profili(data.get("kurumProfili")),
                    resmi_tatil_gunleri={_safe_int(t.get("gun", 0), 0) for t in (resmi_tatiller or [])},
                    gorev_kapasite_ayarlari=data.get("gorevKapasiteAyar"),
                    uygulama_override=plan_uygulama_override_from_data(data),
                )
            except Exception as hedef_err:
                logger.exception("Ortak planlama basarisiz: %s", hedef_err)
                sure_ms = int((time.time() - t0) * 1000)
                log_session("nobet_coz", data, None, sure_ms, hata=hedef_err,
                            frontend_loglar=data.get("frontendLoglar"))
                return _json_response({
                    "error": f"Planlama sirasinda hata olustu: {str(hedef_err)[:200]}",
                    "error_type": "PlanlamaHatasi"
                }, status=500)

        hesap_sonuc = planlama.get("hedef_sonuc")
        plan_kontrati = planlama.get("plan_kontrati")
        hedefler = planlama.get("hedefler_map", {})
        plan_solver_dict = (
            plan_kontrati.to_dict()
            if hasattr(plan_kontrati, "to_dict")
            else plan_kontrati
        )
        if not hedefler or not plan_kontrati:
            # Hedef modeli cozulemedi. Insan dili tani (hedef_teshis) uretilmisse
            # onu don — "Planlama sonucu bos" jenerik metni kullaniciya hicbir
            # sey anlatmiyordu.
            tani = {}
            if hesap_sonuc is not None:
                tani = (hesap_sonuc.istatistikler or {}).get("hedef_tanisi", {}) or {}
            mesaj = (
                getattr(hesap_sonuc, "mesaj", "")
                or planlama.get("mesaj")
                or "Planlama sonucu bos. Personel ve gorev verilerini kontrol edin."
            )
            logger.error("Ortak planlama sonucu bos dondu: %s", tani.get("neden", "bilinmiyor"))
            ist = getattr(hesap_sonuc, "istatistikler", None) or {}
            durum = str(ist.get("karar_durumu") or ist.get("status") or "UNKNOWN").upper()
            return _json_response(_istemci_kimliklerini_uygula({
                "error": mesaj,
                "hedefTanisi": tani,
                "istatistikler": (
                    hesap_sonuc.istatistikler
                    if hesap_sonuc is not None else {}
                ),
                "talepRaporu": _gorev_talep_raporu(
                    gun_sayisi=gun_sayisi,
                    gun_tipleri=gun_tipleri,
                    gorevler=gorevler,
                    kapasite_ayarlari=data.get("gorevKapasiteAyar"),
                ),
                "asama": "HEDEF",
                "durum": durum, "karar_durumu": durum,
                "error_type": "PlanBos"
            }, data), status=400)

        def _plan_yenileyici(yeni_ara_gun: int):
            return ortak_plan_uret(
                gun_sayisi=gun_sayisi,
                gun_tipleri=gun_tipleri,
                personeller=personeller,
                gorevler=gorevler,
                birlikte_kurallar=birlikte_kurallar,
                kurallar=kurallar,
                gorev_kisitlamalari=gorev_kisitlamalari_dict,
                manuel_atamalar=manuel_atamalar,
                ara_gun=yeni_ara_gun,
                saat_degerleri=saat_degerleri,
                kilitli_hedefler=kilitli_hedefler,
                gorev_kota_overrides=gorev_kota_overrides,
                kaynak=(
                    plan_kontrati.get("kaynak")
                    if isinstance(plan_kontrati, dict)
                    else (plan_kontrati.kaynak if plan_kontrati else None)
                ),
                gorev_havuzlari=gorev_havuzlari,
                kisitlama_istisnalari=kisitlama_istisnalari,
                birlikte_istisnalari=birlikte_istisnalari,
                aragun_istisnalari=aragun_istisnalari,
                kurum_profili=parse_kurum_profili(data.get("kurumProfili")),
                resmi_tatil_gunleri={_safe_int(t.get("gun", 0), 0) for t in (resmi_tatiller or [])},
                gorev_kapasite_ayarlari=data.get("gorevKapasiteAyar"),
                uygulama_override=plan_uygulama_override_from_data(data),
            )

        plan_solver_dict = (
            plan_kontrati.to_dict()
            if hasattr(plan_kontrati, "to_dict")
            else plan_kontrati
        )
        sonuc, gevsetme_bilgisi, teshis_bilgisi, kullanilan_ara_gun = solve_with_diagnostics(
            gun_sayisi=gun_sayisi, gun_tipleri=gun_tipleri,
            personeller=personeller, gorevler=gorevler,
            kurallar=kurallar, gorev_havuzlari=gorev_havuzlari,
            kisitlama_istisnalari=kisitlama_istisnalari,
            birlikte_istisnalari=birlikte_istisnalari,
            aragun_istisnalari=aragun_istisnalari,
            manuel_atamalar=manuel_atamalar, hedefler=hedefler,
            ara_gun=ara_gun, max_sure=max_sure,
            yil=yil, ay=ay, resmi_tatiller=resmi_tatiller, data=data,
            plan_kontrati=plan_solver_dict if plan_solver_dict else None,
            plan_yenileyici=_plan_yenileyici,
            saat_degerleri=saat_degerleri,
        )
        son_plan_kontrati, aktif_hedefler = _sonuc_plan_ve_hedefler(sonuc, hedefler)

        # Çizelge formatına dönüştür
        cizelge = _cizelge_olustur(gun_sayisi, gorevler, sonuc.atamalar)

        hedef_debug = []
        for p in personeller:
            h = aktif_hedefler.get(p.id) or aktif_hedefler.get(normalize_id(p.id)) or {}
            hedef_debug.append({
                'id': p.id, 'ad': p.ad,
                'hedef_toplam': h.get('hedef_toplam', 0),
                'hedef_tipler': h.get('hedef_tipler', {}),
                'mazeret_sayisi': len(p.mazeret_gunleri)
            })

        # Kalite uyarıları oluştur
        kalite_uyarilari = []
        kalite_skoru = sonuc.istatistikler.get('kalite_skoru', {})
        if kalite_skoru:
            if kalite_skoru.get('denge_puani', 0) > 50:
                kalite_uyarilari.append(
                    f"Denge uyarisi: Nobet sayisi farki yuksek (%{kalite_skoru['denge_puani']}). "
                    "Personeller arasi nobet sayisi dengesi bozuk."
                )
            if kalite_skoru.get('doluluk', 100) < 95:
                kalite_uyarilari.append(
                    f"Doluluk uyarisi: Slotlarin %{kalite_skoru['doluluk']}'i dolu. "
                    "Bos kalan slotlar var."
                )
            if kalite_skoru.get('kural_uyumu', 100) < 80:
                kalite_uyarilari.append(
                    f"Hedef uyumu uyarisi: Hedeflerden sapma yuksek (%{kalite_skoru['kural_uyumu']} uyum). "
                    "Personellerin hedeflerine ulasilamamis olabilir."
                )
            if kalite_skoru.get('saat_adaleti', 0) > 30:
                kalite_uyarilari.append(
                    f"Saat adaleti uyarisi: Saat dagilimi dengesiz (%{kalite_skoru['saat_adaleti']} sapma). "
                    "Bazi personeller daha fazla saat calisiyor."
                )

        cikti = {
            "basari": sonuc.basarili, "mesaj": sonuc.mesaj, "sureMs": sonuc.sure_ms,
            "asama": "FINAL",
            "durum": "FEASIBLE" if sonuc.basarili else str(
                (sonuc.istatistikler or {}).get("status") or "UNKNOWN"
            ).upper(),
            "karar_durumu": "FEASIBLE" if sonuc.basarili else str(
                (sonuc.istatistikler or {}).get("status") or "UNKNOWN"
            ).upper(),
            "cizelge": cizelge, "atamalar": sonuc.atamalar,
            "istatistikler": sonuc.istatistikler,
            "kaliteUyarilari": kalite_uyarilari,
            "teshis": teshis_bilgisi,
            "gorevler": [g.ad for g in gorevler], "hedefDebug": hedef_debug,
            "planKontrati": (
                son_plan_kontrati or (plan_kontrati.to_dict() if plan_kontrati else None)
            ),
            "planHash": guncel_plan_hash,
        }
        sure_ms = int((time.time() - t0) * 1000)
        log_session("nobet_coz", data, cikti, sure_ms,
                    frontend_loglar=data.get("frontendLoglar"))
        # Hazırlık Analizi ekle
        _hazirlik_analizi_ekle(
            cikti, plan_kontrati,
            gun_sayisi=gun_sayisi, gun_tipleri=gun_tipleri,
            personeller=personeller, gorevler=gorevler, kurallar=kurallar,
            gorev_havuzlari=gorev_havuzlari, manuel_atamalar=manuel_atamalar,
            ara_gun=kullanilan_ara_gun, kisitlama_istisnalari=kisitlama_istisnalari,
            aragun_istisnalari=aragun_istisnalari,
            kapasite_ayarlari=data.get('gorevKapasiteAyar'), saat_degerleri=saat_degerleri,
        )
        return _json_response(_istemci_kimliklerini_uygula(cikti, data))

    except Exception as e:
        sure_ms = int((time.time() - t0) * 1000)
        log_session("nobet_coz", data or {}, None, sure_ms, hata=e,
                    frontend_loglar=(data or {}).get("frontendLoglar"))
        return _error_response(e, "nobet_coz")


# ============================================
# ENDPOINT: debug_event_log
# ============================================

@https_fn.on_request(min_instances=0, max_instances=5, timeout_sec=10, memory=256)
def debug_event_log(req: https_fn.Request) -> https_fn.Response:
    if req.method == 'OPTIONS':
        return _cors_preflight()

    if not _authorized(req):
        return _json_response({"error": "Yetkilendirme gerekli (geçersiz veya eksik kimlik)."}, status=401)

    try:
        data = req.get_json(silent=True)
        if not data:
            return _json_response({"ok": False, "error": "Veri yok"}, status=400)
        try:
            _validate_request_shape(data)
        except ValueError as ve:
            return _json_response({"ok": False, "error": str(ve), "error_type": "GirdiFormati"}, status=400)

        from firebase_admin import firestore as fs
        db = fs.client()
        ts = datetime.now(timezone.utc)

        db.collection("debug_events").add({
            "timestamp": ts,
            "tip": str(data.get("tip", "bilinmiyor"))[:100],
            "personelId": None,
            "gun": data.get("gun"),
            "detay": _debug_detay_sinirla(data.get("detay")),
            "expireAt": ts + timedelta(days=DEBUG_RETENTION_DAYS),
        })

        return _json_response({"ok": True})

    except Exception as e:
        logger.warning("debug_event_log hatasi: %s", e)
        return _json_response({"ok": False, "error": str(e)[:200]}, status=500)


# ============================================
# MAZERET PORTALI (personel self-servis)
# ============================================
# Bu üç endpoint personelin Google hesabı olmadığı için _authorized() ile
# korunmaz; kendi kimlik/güvenlik katmanlarını kullanır. Ayrıntı:
# kadro_portal.py. Kadro yükleme ve yönetici mazeret işlemleri Firebase ID
# token ve yönetici UID listesiyle korunur.

def _admin_mi(req) -> str | None:
    """Firebase ID token'ı doğrular ve UID'yi admin allowlist'te arar."""
    header = req.headers.get("Authorization", "") or ""
    if not header.startswith("Bearer "):
        return None
    token = header[len("Bearer "):].strip()
    if not token:
        return None
    try:
        kimlik = fb_auth.verify_id_token(token)
    except Exception as exc:
        logger.warning("Yönetici kimliği doğrulanamadı (%s)", type(exc).__name__)
        return None
    uid = str(kimlik.get("uid") or "")
    return uid if uid in ADMIN_UIDLER else None


def _istemci_ip(req) -> str:
    """İlk X-Forwarded-For girişi (Cloud Functions arkasında gerçek istemci)."""
    xff = req.headers.get("X-Forwarded-For", "") or ""
    if xff:
        return xff.split(",")[0].strip()
    return req.remote_addr or ""


def _portal_yaniti(payload, status=200):
    yanit = _json_response(payload, status=status)
    yanit.headers["Cache-Control"] = "private, no-store"
    return yanit


def _portal_ayarlari_kontrol(req):
    """İstek yöntemini ve portal yapılandırmasını Firestore erişiminden önce doğrular."""
    if req.method != 'POST':
        response = _json_response({"error": "Yalnızca POST istekleri kabul edilir."}, status=405)
        response.headers['Allow'] = 'POST, OPTIONS'
        return response
    try:
        from kadro_portal import tuz
        tuz()
        return None
    except RuntimeError as exc:
        logger.error("Mazeret portalı yapılandırma hatası: %s", exc)
        return _json_response(
            {"error": "Mazeret portalı henüz yapılandırılmadı. Yöneticiye bildirin."},
            status=503,
        )


@https_fn.on_request(min_instances=0, max_instances=10, timeout_sec=30, memory=256,
                     secrets=["KADRO_TUZ", "PORTAL_SMTP"])
def kadro_dogrula(req: https_fn.Request) -> https_fn.Response:
    """Personel hesabı ve yetkili yönetici kod işlemleri."""
    if req.method == 'OPTIONS':
        return _cors_preflight()
    ayar_hatasi = _portal_ayarlari_kontrol(req)
    if ayar_hatasi:
        return ayar_hatasi

    import kadro_portal as kp
    import portal_hesap
    import secrets

    data = req.get_json(silent=True)
    if not isinstance(data, dict):
        return _portal_yaniti({"error": "İstek gövdesi JSON nesnesi olmalı."}, status=400)
    islem = data.get("islem")
    giris = islem in ("giris", "aktivasyon")
    cihaz_istegi = islem in ("hatirla", "cikis")
    if cihaz_istegi and (req.mimetype != "application/json" or req.headers.get("X-Portal-Istek") != "1"):
        return _portal_yaniti({"error": "Geçersiz portal isteği."}, status=403)
    if (cihaz_istegi or giris or islem == "ilkGiris") and req.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
        return _portal_yaniti({"error": "İşlemi personel portalından yapın."}, status=403)
    if giris and not isinstance(data.get("hatirla", False), bool):
        return _portal_yaniti({"error": "Geçersiz cihaz tercihi."}, status=400)
    # Firebase Hosting yalnızca __session çerezini işlevlere iletir.
    cerez = req.cookies.get("__session") if giris or cihaz_istegi else None
    yeni_cerez = secrets.token_hex(32) if giris and data.get("hatirla") else None
    ayarlar = dict(path="/", secure=True, httponly=True, samesite="Strict")
    uid = None
    if islem in ("hesaplar", "kodOlustur"):
        uid = _admin_mi(req)
        if not uid:
            return _portal_yaniti({"error": "Yönetici yetkisi gerekli."}, status=401)
    try:
        if islem == "takvim":
            if set(data) != {"islem", "token"}:
                return _portal_yaniti({"error": "Geçersiz takvim isteği."}, status=400)
            return _portal_yaniti(kp.takvimi_yenile(data["token"]))
        sonuc = portal_hesap.islem_yap(data, kp.ip_hash(_istemci_ip(req)), uid,
                                      cerez=cerez, yeni_cerez=yeni_cerez)
    except kp.BildirimEngeli as hata:
        yanit = _portal_yaniti({"ok": False, "error": str(hata)}, status=hata.durum)
        if islem == "hatirla" and hata.durum == 401:
            yanit.delete_cookie("__session", **ayarlar)
        return yanit
    except Exception as exc:
        logger.warning("Portal hesap işlemi tamamlanamadı (%s)", type(exc).__name__)
        return _portal_yaniti({"error": "İşlem tamamlanamadı. Lütfen tekrar deneyin."}, status=503)

    if islem == "cikis":
        yanit = _portal_yaniti(sonuc)
        yanit.delete_cookie("__session", **ayarlar)
        return yanit
    if giris or islem in ("ilkGiris", "hatirla"):
        from portal_posta import posta_hazir
        sonuc["postaHazir"] = posta_hazir()
    if not giris and islem != "hatirla":
        return _portal_yaniti(sonuc)
    bildirim_id = sonuc.pop("bildirimId")
    try:
        from portal_tercih import listele
        sonuc["tercihler"] = listele(bildirim_id)
    except Exception as exc:
        logger.warning("Mesai tercihleri okunamadı (%s)", type(exc).__name__)
        sonuc.update(tercihler=[], tercihlerEksik=True)
    takvim_eksik = False
    cizelgeler = {}
    try:
        aylar = kp.bildirim_donemleri(cizelgeler)
    except Exception as exc:
        logger.warning("Portal dönemleri okunamadı (%s)", type(exc).__name__)
        aylar = []
        takvim_eksik = True
    try:
        bildirimler = kp.takvim_bildirimleri(bildirim_id)
    except Exception as exc:
        # Takvim kesintisi girişi engellemesin. Belge yollarını günlüğe yazma.
        logger.warning("Portal takvimi okunamadı (%s)", type(exc).__name__)
        bildirimler = []
        takvim_eksik = True
    eklemeler = []
    if cizelgeler and not takvim_eksik:
        try:
            eklemeler = kp.yonetici_eklemeleri(sonuc["token"], bildirim_id, cizelgeler, bildirimler)
        except Exception as exc:
            logger.warning("Yönetici günleri okunamadı (%s)", type(exc).__name__)
            takvim_eksik = True
    yanit = _portal_yaniti({
        **sonuc,
        "sunucuZamani": int(kp._simdi().timestamp() * 1000),
        "aylar": aylar,
        "bildirimler": bildirimler,
        "yoneticiEklemeleri": eklemeler,
        "takvimEksik": takvim_eksik,
        "turlar": list(kp.GECERLI_TURLER),
    }, status=200)
    if yeni_cerez:
        yanit.set_cookie("__session", yeni_cerez, max_age=int(portal_hesap.CIHAZ_SURESI.total_seconds()), **ayarlar)
    elif giris and cerez:
        yanit.delete_cookie("__session", **ayarlar)
    return yanit


@https_fn.on_request(min_instances=0, max_instances=10, timeout_sec=30, memory=256, secrets=["KADRO_TUZ"])
def mazeret_bildir(req: https_fn.Request) -> https_fn.Response:
    """Personel bildirimlerini ve yetkili yöneticinin mazeret ve izin değişikliklerini kaydeder."""
    if req.method == 'OPTIONS':
        return _cors_preflight()
    ayar_hatasi = _portal_ayarlari_kontrol(req)
    if ayar_hatasi:
        return ayar_hatasi

    import kadro_portal as kp

    data = req.get_json(silent=True)
    if not isinstance(data, dict):
        return _json_response({"error": "İstek gövdesi JSON nesnesi olmalı."}, status=400)
    if "cizelge" in data:
        uid = _admin_mi(req)
        if not uid:
            return _portal_yaniti({"error": "Yönetici yetkisi gerekli."}, status=401)
        import portal_cizelge
        try:
            return _portal_yaniti(portal_cizelge.uygula(uid, data))
        except kp.BildirimEngeli as engel:
            return _portal_yaniti({"error": str(engel)}, status=engel.durum)
        except (ValueError, OverflowError):
            return _portal_yaniti({"error": "Çizelgedeki seçimleri ve portal kayıtlarını kontrol edin."}, status=400)
        except Exception as exc:
            logger.warning("Portal çizelge işlemi tamamlanamadı (%s)", type(exc).__name__)
            return _portal_yaniti({"error": "Kayıt doğrulanamadı. Dönemi yenileyin."}, status=503)
    yonetici = "yoneticiId" in data
    if yonetici:
        if not _admin_mi(req):
            return _portal_yaniti({"error": "Yönetici yetkisi gerekli."}, status=401)
        kadro_doc_id, ip_h = None, ""
    else:
        oturum = kp.token_dogrula(data.get("token"))
        if not oturum:
            return _portal_yaniti({"error": "Oturumun süresi doldu. Lütfen tekrar giriş yapın."}, status=401)
        kadro_doc_id, surum = oturum
        ip_h = kp.ip_hash(_istemci_ip(req))

    toplu = "bildirimler" in data
    duzeltme = None
    try:
        ham = data["bildirimler"] if toplu else [data]
        tekil = {"duzeltme", "yoneticiId", "sil", "tekGun"}
        if toplu and (tekil.intersection(data) or (isinstance(ham, list) and any(
                isinstance(b, dict) and tekil.intersection(b) for b in ham))):
            raise ValueError("Her düzeltme veya silme işlemini ayrı gönderin.")
        satirlar = kp.bildirimleri_dogrula(ham)
        sil = data.get("sil", False)
        if not isinstance(sil, bool):
            raise ValueError("Silme seçeneği doğru veya yanlış olmalıdır.")
        if "duzeltme" in data:
            satir = satirlar[0]
            duzeltme = kp.duzeltme_dogrula(data["duzeltme"], satir["yil"], satir["ay"])
            if "not" not in data or yonetici:
                satir.pop("not")
        if yonetici:
            kp.yonetici_id_dogrula(data["yoneticiId"])
    except ValueError as ve:
        return _portal_yaniti({"error": str(ve)}, status=400)

    try:
        sonuc = kp.bildirimleri_yaz(kadro_doc_id, satirlar, ip_h, duzeltme=duzeltme,
                                    yonetici_id=data.get("yoneticiId"), sil=sil,
                                    tek_gun=data.get("tekGun", False),
                                    oturum_surumu=None if yonetici else surum)
    except kp.BildirimEngeli as engel:
        hata = {"error": str(engel)}
        if engel.kod:
            hata["kod"] = engel.kod
        if engel.donem:
            hata["donem"] = engel.donem
        return _portal_yaniti(hata, status=engel.durum)

    if toplu:
        return _portal_yaniti({"ok": True, "bildirimler": sonuc}, status=200)
    return _portal_yaniti({"ok": True, **sonuc[0]}, status=200)


@https_fn.on_request(min_instances=0, max_instances=3, timeout_sec=120, memory=512, secrets=["KADRO_TUZ"])
def kadro_yukle(req: https_fn.Request) -> https_fn.Response:
    """
    Yönetici kadro listesini yükler (yalnız hash'ler — ham TC/telefon gelmez).
    İsteğe bağlı tamListe=true ile liste dışındaki aktif kayıtları pasifleştirir.
    """
    if req.method == 'OPTIONS':
        return _cors_preflight()
    ayar_hatasi = _portal_ayarlari_kontrol(req)
    if ayar_hatasi:
        return ayar_hatasi
    if not _admin_mi(req):
        return _json_response({
            "error": "Yetkilendirme gerekli (yönetici hesabı)."
        }, status=401)

    import kadro_portal as kp

    data = req.get_json(silent=True)
    if not isinstance(data, dict):
        return _json_response({"error": "İstek gövdesi JSON nesnesi olmalı."}, status=400)
    kayitlar = data.get("kayitlar")
    if not isinstance(kayitlar, list):
        return _json_response({"error": "kayitlar listesi gönderilmedi."}, status=400)
    tam_liste = data.get("tamListe", False)
    if not isinstance(tam_liste, bool):
        return _json_response({"error": "tamListe yalnızca true veya false olabilir."}, status=400)
    if tam_liste and "meta" in data:
        meta = data["meta"]
        if not isinstance(meta, dict):
            return _json_response({"error": "meta bir nesne olmalıdır."}, status=400)
        for alan, beklenen in (("atlanan_sayisi", 0), ("kayit_sayisi", len(kayitlar))):
            if alan in meta and (type(meta[alan]) is not int or meta[alan] != beklenen):
                return _json_response({
                    "error": "Dosyada atlanan satırlar var veya kayıt sayısı uyuşmuyor."
                }, status=400)
    if len(kayitlar) > MAX_PERSONEL:
        return _json_response({
            "error": f"Tek seferde en fazla {MAX_PERSONEL} kayıt yüklenebilir."
        }, status=400)

    try:
        sonuc = kp.kadro_yaz(kayitlar, tam_liste=tam_liste)
    except ValueError as exc:
        return _json_response({"error": str(exc)}, status=400)
    except Exception as exc:
        return _error_response(exc, "kadro_yukle")

    logger.info("Kadro yüklendi: %d kayıt, %d atlandı",
                sonuc["yazilan"], len(sonuc["atlanan"]))
    return _json_response({"ok": True, **sonuc}, status=200)


@https_fn.on_request(min_instances=0, max_instances=5, timeout_sec=60, memory=512)
def mazeret_excel(req: https_fn.Request) -> https_fn.Response:
    """Yönetici için kapanan ayın başvurularından temiz bir Excel dosyası üretir."""
    if req.method == "OPTIONS":
        return _cors_preflight()
    if req.method != "POST":
        return _portal_yaniti({"error": "Yalnızca POST istekleri kabul edilir."}, 405)
    uid = _admin_mi(req)
    if not uid:
        return _portal_yaniti({"error": "Yönetici yetkisi gerekli."}, 401)
    import kadro_portal as kp
    from portal_defter import kapanis_raporu, manuel_satirlari_dogrula
    from portal_excel import defter_excel
    from http_helpers import CORS_HEADERS

    veri = req.get_json(silent=True)
    alanlar = {"yil", "ay", "manuel", "kayitliCizelge", "cakismaOnceligi"}
    if (not isinstance(veri, dict) or not set(veri).issubset(alanlar)
            or not {"yil", "ay"}.issubset(veri)):
        return _portal_yaniti({"error": "Defter yılını ve ayını seçin."}, 400)
    # Eski sürümler yalnız elle girilen günleri gönderir. Bu listede
    # olmayan günleri çizelgeden silinmiş kabul edemeyiz.
    if "kayitliCizelge" in veri and (veri["kayitliCizelge"] is not True or "manuel" in veri):
        return _portal_yaniti({"error": "Çizelge kaynağı geçersiz."}, 400)
    cizelge_uid = uid if veri.get("kayitliCizelge") else None
    oncelik = veri.get("cakismaOnceligi")
    if "cakismaOnceligi" in veri and (("manuel" not in veri and not cizelge_uid)
                                     or oncelik not in ("cizelge", "portal")):
        return _portal_yaniti({"error": "Excel için çizelgeyi veya portalı seçin."}, 400)
    try:
        yil, ay = kp.yil_ay_dogrula(veri["yil"], veri["ay"])
        if not 2000 <= yil <= 2200:
            raise ValueError()
    except (ValueError, OverflowError):
        return _portal_yaniti({"error": "Geçerli bir defter ayı seçin."}, 400)
    try:
        manuel = manuel_satirlari_dogrula(veri["manuel"], yil, ay) if "manuel" in veri else None
        satirlar, notlar = kapanis_raporu(yil, ay, manuel, oncelik=oncelik, cizelge_uid=cizelge_uid)
        dosya = defter_excel(yil, ay, satirlar, notlar)
    except kp.BildirimEngeli as exc:
        return _portal_yaniti({"error": str(exc), "kod": exc.kod}, exc.durum)
    except ValueError:
        return _portal_yaniti({"error": "Defterde eksik veya çakışan kayıt var. Bildirimleri kontrol edin."}, 409)
    except Exception as exc:
        logger.error("Defter Excel dosyası hazırlanamadı (%s)", type(exc).__name__)
        return _portal_yaniti({"error": "Excel dosyası hazırlanamadı. Tekrar deneyin."}, 503)
    return https_fn.Response(dosya, headers={
        **CORS_HEADERS, "Cache-Control": "private, no-store",
        "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "Content-Disposition": f'attachment; filename="Mazeret_{yil}_{ay:02d}.xlsx"',
        "X-Content-Type-Options": "nosniff",
    })


@https_fn.on_request(min_instances=0, max_instances=10, timeout_sec=30, memory=256, secrets=["KADRO_TUZ"])
def mesai_tercihi(req: https_fn.Request) -> https_fn.Response:
    """Aktif personelin açık bir ay için tercihini kaydeder veya kaldırır."""
    if req.method == "OPTIONS":
        return _cors_preflight()
    hata = _portal_ayarlari_kontrol(req)
    if hata:
        return hata
    import kadro_portal as kp
    import portal_tercih

    veri = req.get_json(silent=True)
    if not isinstance(veri, dict) or set(veri) != {"token", "yil", "ay", "tercih"}:
        return _portal_yaniti({"error": "Tercih bilgileri geçersiz."}, 400)
    try:
        return _portal_yaniti(portal_tercih.kaydet(**veri))
    except kp.BildirimEngeli as exc:
        return _portal_yaniti({"error": str(exc), "kod": exc.kod, "donem": exc.donem}, exc.durum)
    except Exception as exc:
        logger.warning("Mesai tercihi kaydedilemedi (%s)", type(exc).__name__)
        return _portal_yaniti({"error": "Tercih kaydedilemedi. Tekrar deneyin."}, 503)

