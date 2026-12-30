"""
OR-Tools CP-SAT Nobet Cozucu v4.2
Gorev kotalari + Gun tipi kotalari dahil
"""

from dataclasses import dataclass
from itertools import combinations
from typing import Any, List, Dict, Set, Tuple
from ekip_destegi import (
    KVC_GUNLUK_SINIR, ekip_destek_puani, ekip_destek_raporu, ekip_gruplari,
    kvc_gunluk_sinirlari, kvc_sabit_atama_hatasi, kvc_uyeleri,
)
from nobet_dengesi import gorev_yuku_cezasi, tercih_puani
import time
import math

from utils import (
    GUN_TIPLERI, normalize_saat_degerleri, esdeger_tip_gruplari,
    find_matching_id,
    birlikte_aile_anahtari,
    gorev_aile_anahtari,
    ayri_kural_gruplari, ayri_slot_cakismalari,
    BIRLIKTE_ESDEGER_GOREV_AILE_ADI,
)
from solver_models import (
    SolverPersonel, SolverGorev, SolverKural, SolverAtama,
    gorev_rol_adi, yetkili_roller, kapali_roller, kisitli_goreve_uygun, exclusive_goreve_uygun,
    SolverSonuc,
    WEIGHT_GOREV_KOTA, WEIGHT_GUN_TIPI, WEIGHT_YILLIK,
    WEIGHT_HOMOJEN, WEIGHT_MAX_ARA, WEIGHT_IZIN_YERLESIM,
    WEIGHT_PANIK, WEIGHT_TOPLAM,
)

# Lazy import for ortools (Firebase deploy timeout fix) — thread-safe
import threading

_cp_model_lock = threading.Lock()
_cp_model_module = None

_plan_defaults_module = None


def _plan_defaults():
    """planlayici.DEFAULT_PLAN_UYGULAMA — tembel (döngüsel import'tan kaçınır).

    Solver'daki plan-okuma yedekleri bu sözlükle hizalıdır; iki ayrı yerde
    aynı sayı yazılmaz. Yeni bir plan alanı eklendiğinde yedeği buradan gelir.
    """
    global _plan_defaults_module
    if _plan_defaults_module is None:
        from planlayici import DEFAULT_PLAN_UYGULAMA as _defaults
        _plan_defaults_module = dict(_defaults)
    return _plan_defaults_module


def _get_cp_model():
    global _cp_model_module
    if _cp_model_module is None:
        with _cp_model_lock:
            if _cp_model_module is None:
                from ortools.sat.python import cp_model as _cm
                _cp_model_module = _cm
    return _cp_model_module


@dataclass
class _SolveContext:
    cp: Any
    model: Any
    x: Dict
    kisi_gun_atama: Dict
    bos_slotlar: List
    penalties: List
    birlikte_gunleri: List
    eliminated_vars: int
    tercih_puani: Any = None
    destek_puani: Any = None
    unsat_registry: Any = None


@dataclass
class _AssumptionInfo:
    group: str
    action: str
    label: str
    detail: Dict


class _UnsatCoreRegistry:
    """CP-SAT assumption literal'lerini insan okunur kural gruplarina baglar."""

    def __init__(self, model: Any):
        self.model = model
        self._literals = {}
        self._infos = {}
        self._order = []

    @staticmethod
    def _safe_name(value: str) -> str:
        return ''.join(ch if ch.isalnum() else '_' for ch in value)[:80]

    def guard(self, group: str, action: str, label: str, detail: Dict = None):
        if group not in self._literals:
            lit = self.model.NewBoolVar(f"assume_{len(self._order)}_{self._safe_name(group)}")
            self.model.AddAssumption(lit)
            self._literals[group] = lit
            self._infos[group] = _AssumptionInfo(
                group=group,
                action=action,
                label=label,
                detail=detail or {},
            )
            self._order.append(group)
        return self._literals[group]

    def enforce(self, constraint: Any, group: str, action: str, label: str, detail: Dict = None):
        constraint.OnlyEnforceIf(self.guard(group, action, label, detail))
        return constraint

    def describe_core(self, core_indexes: List[int]) -> Dict:
        core_set = set(core_indexes or [])
        core_items = []
        for group in self._order:
            lit = self._literals[group]
            if lit.Index() not in core_set:
                continue
            info = self._infos[group]
            core_items.append({
                'group': info.group,
                'action': info.action,
                'label': info.label,
                'detail': info.detail,
                'literal_index': lit.Index(),
            })

        actions = []
        for item in core_items:
            action = item['action']
            if action and action not in actions:
                actions.append(action)

        return {
            'core_size': len(core_items),
            'core_groups': core_items,
            'suggested_actions': actions,
            'raw_core_indexes': list(core_indexes or []),
            'tracked_assumption_count': len(self._order),
        }

class NobetSolver:
    def __init__(self, gun_sayisi: int, gun_tipleri: Dict[int, str],
                 personeller: List[SolverPersonel], gorevler: List[SolverGorev],
                 kurallar: List[SolverKural] = None,
                 gorev_havuzlari: Dict[str, Set[int]] = None,
                 kisitlama_istisnalari: List[Dict] = None,
                 birlikte_istisnalari: List[Dict] = None,
                 aragun_istisnalari: List[Dict] = None,
                 manuel_atamalar: List[SolverAtama] = None,
                 hedefler: Dict[int, Dict] = None,
                 plan_kontrati: Dict = None,
                 ara_gun: int = 2, max_sure_saniye: int = 300,
                 ignore_manual_conflicts: bool = False,
                 leksikografik: bool = True,
                 kurum_profili: str = "genel",
                 max_ara_gun: int = 0,
                 saat_degerleri: Dict[str, int] = None):
        self.gun_sayisi = gun_sayisi
        # Kurum profili: "112" ise 112'ye ozel kurallar aktiflesir; "genel"
        # (default) mevcut davranis.
        self.kurum_profili = kurum_profili if kurum_profili in ("genel", "112") else "genel"
        # Max ara gun (112): iki nobet arasi izin verilen ust sinir. 0 = kapali.
        # SOFT ceza olarak uygulanir (H4 min-gap ile makas/dongu cakismasi olmaz).
        self.max_ara_gun = max(0, int(max_ara_gun or 0))
        self.gun_tipleri = gun_tipleri
        # Kullanıcı saatleri kalite raporu ve hedeflerle aynı kaynaktan
        # okunur. Eksik/geçersiz değerlerde varsayılanlar korunur.
        self.saat = normalize_saat_degerleri(saat_degerleri)
        self.esdeger_tipler = esdeger_tip_gruplari(self.saat)
        self.personeller = {p.id: p for p in personeller}
        self.personel_listesi = personeller
        self.kvc_uyeleri = kvc_uyeleri(personeller)
        self.gorevler = gorevler
        self.kurallar = kurallar or []
        self.gorev_havuzlari = gorev_havuzlari if isinstance(gorev_havuzlari, dict) else {}
        self.kisitlama_istisnalari = kisitlama_istisnalari or []
        self.manuel_atamalar = manuel_atamalar or []
        self.hedefler = hedefler or {}
        self.plan_kontrati = plan_kontrati or {}
        self.plan_uygulama = self.plan_kontrati.get("uygulama", {}) if isinstance(self.plan_kontrati, dict) else {}
        self.ara_gun = ara_gun
        self.max_sure = max_sure_saniye
        self.leksikografik = leksikografik
        self._leksikografik_kullanildi = False
        # Doluluk, birlikte günler ve kalite için kanıt düzeyleri ayrılır.
        self._tier1_bosluk_istatistikleri = None
        self._kalite_solver_status = None
        self.slot_sayisi = len(gorevler)
        self.manual_mazeret_override_days = set()
        self.manual_mazeret_override_slots = set()
        self.ignore_manual_conflicts = False
        
        self.gunler_by_tip = {t: [] for t in GUN_TIPLERI}
        for g, tip in gun_tipleri.items():
            if tip in self.gunler_by_tip:
                self.gunler_by_tip[tip].append(g)
        
        self.role_slots = {}
        for s, gorev in enumerate(gorevler):
            base = self._normalize_role_name(gorev.base_name if gorev.base_name else gorev.ad)
            if base not in self.role_slots:
                self.role_slots[base] = []
            self.role_slots[base].append(s)

        self.kapali_roller = kapali_roller(self.personel_listesi)

        self.birlikte_family_slots = {}
        for s, gorev in enumerate(gorevler):
            role_name = gorev.base_name if gorev.base_name else gorev.ad
            family_key = gorev_aile_anahtari(gorev)
            if family_key not in self.birlikte_family_slots:
                self.birlikte_family_slots[family_key] = []
            self.birlikte_family_slots[family_key].append(s)

        self.ayri_gruplari = ayri_kural_gruplari(gorevler)
        self.ayri_cakisan_slotlar = ayri_slot_cakismalari(self.ayri_gruplari)

        # Role bazli havuz ID'lerini mevcut personel ID'lerine normalize et
        normalized_havuzlar = {}
        for role, raw_ids in self.gorev_havuzlari.items():
            role = self._normalize_role_name(role)
            matched_ids = set()
            for pid in raw_ids or []:
                matched_id = find_matching_id(pid, self.personeller.keys())
                if matched_id is not None:
                    matched_ids.add(matched_id)
            normalized_havuzlar[role] = matched_ids
        self.gorev_havuzlari = normalized_havuzlar

        # Kisitlama istisnalari: (personel_id, gun) -> {gorev_adi1, gorev_adi2}
        self.kisitlama_istisna_map = {}
        self.kisitlama_istisna_debug = {"ham_sayi": len(self.kisitlama_istisnalari), "gecerli_sayi": 0}
        for raw in self.kisitlama_istisnalari:
            raw_pid = raw.get("personel_id")
            gun = int(raw.get("gun", 0) or 0)
            istisna_gorev = raw.get("istisna_gorev")
            matched_id = find_matching_id(raw_pid, self.personeller.keys())
            if matched_id is None or gun < 1 or gun > self.gun_sayisi or not istisna_gorev:
                continue
            key = (matched_id, gun)
            if key not in self.kisitlama_istisna_map:
                self.kisitlama_istisna_map[key] = set()
            self.kisitlama_istisna_map[key].add(self._normalize_role_name(istisna_gorev))
        self.kisitlama_istisna_debug["gecerli_sayi"] = sum(
            len(v) for v in self.kisitlama_istisna_map.values()
        )

        # Birlikte istisnalari: (personel_id, gun) set
        self.birlikte_istisna_set = set()
        for raw in (birlikte_istisnalari or []):
            raw_pid = raw.get("personel_id")
            gun = int(raw.get("gun", 0) or 0)
            matched_id = find_matching_id(raw_pid, self.personeller.keys())
            if matched_id is not None and 1 <= gun <= self.gun_sayisi:
                self.birlikte_istisna_set.add((matched_id, gun))

        # Ara gun istisnalari: (personel_id, gun1, gun2) set
        self.aragun_istisna_set = set()
        for raw in (aragun_istisnalari or []):
            raw_pid = raw.get("personel_id")
            gun1 = int(raw.get("gun1", 0) or 0)
            gun2 = int(raw.get("gun2", 0) or 0)
            matched_id = find_matching_id(raw_pid, self.personeller.keys())
            if matched_id is not None and gun1 >= 1 and gun2 >= 1:
                g1, g2 = min(gun1, gun2), max(gun1, gun2)
                self.aragun_istisna_set.add((matched_id, g1, g2))

        for m in self.manuel_atamalar:
            if not getattr(m, "mazeret_onayli", False):
                continue
            matched_id = find_matching_id(m.personel_id, self.personeller.keys())
            if matched_id is None:
                continue
            if 1 <= m.gun <= self.gun_sayisi and 0 <= m.slot_idx < self.slot_sayisi:
                self.manual_mazeret_override_days.add((matched_id, m.gun))
                self.manual_mazeret_override_slots.add((matched_id, m.gun, m.slot_idx))
        
        # Slot kıtlık ağırlığı: Az slotlu görevler daha önemli
        # max_slot / slot_sayisi formülü ile hesapla
        max_slot = max(len(slots) for slots in self.role_slots.values()) if self.role_slots else 1
        self.slot_agirliklari = {}
        for base_name, slots in self.role_slots.items():
            # Örn: max=3, KVC=1 slot → ağırlık=3, AMELİYATHANE=3 slot → ağırlık=1
            self.slot_agirliklari[base_name] = max(1, max_slot // len(slots))
        
        for p in personeller:
            p.musait_tipler = {t: 0 for t in GUN_TIPLERI}
            p.musait_gunler = set()
            for g, tip in gun_tipleri.items():
                # Onayli manuel mazeret atamasi, hedef ve birlikte ortak
                # kapasite hesabinda o kisi-gunu kullanilabilir yapar.
                if (
                    g not in p.mazeret_gunleri
                    or (p.id, g) in self.manual_mazeret_override_days
                ):
                    p.musait_tipler[tip] += 1
                    p.musait_gunler.add(g)

    def _plan_aktif_mi(self) -> bool:
        if not isinstance(self.plan_kontrati, dict) or not self.plan_kontrati:
            return False
        return bool(self.plan_uygulama.get("yetkili", _plan_defaults()["yetkili"]))

    def _plan_penalty_multiplier(self) -> int:
        if not self._plan_aktif_mi():
            return 1
        try:
            return max(1, int(self.plan_uygulama.get(
                "plan_sadakat_agirlik_carpani",
                _plan_defaults()["plan_sadakat_agirlik_carpani"],
            )))
        except (TypeError, ValueError):
            return 1

    def _plan_toplam_hard_mi(self) -> bool:
        return self._plan_aktif_mi() and bool(self.plan_uygulama.get(
            "toplam_hard", _plan_defaults()["toplam_hard"],
        ))

    def _plan_gun_tipi_toleransi(self) -> int:
        if not self._plan_aktif_mi():
            return 0
        try:
            return max(0, int(self.plan_uygulama.get(
                "gun_tipi_toleransi", _plan_defaults()["gun_tipi_toleransi"],
            )))
        except (TypeError, ValueError):
            return 0

    def _plan_gorev_kota_toleransi(self) -> int:
        if not self._plan_aktif_mi():
            return 0
        try:
            return max(0, int(self.plan_uygulama.get(
                "gorev_kota_toleransi", _plan_defaults()["gorev_kota_toleransi"],
            )))
        except (TypeError, ValueError):
            return 0

    def _gun_iskeleti_aktif_mi(self) -> bool:
        if not self._plan_aktif_mi():
            return False
        gun_iskeleti = self.plan_kontrati.get("gun_iskeleti", {}) if isinstance(self.plan_kontrati, dict) else {}
        return bool(self.plan_uygulama.get(
            "gun_iskeleti_kullan", _plan_defaults()["gun_iskeleti_kullan"],
        ) and gun_iskeleti.get("aktif"))

    def _gun_iskeleti_toleransi(self) -> int:
        if not self._gun_iskeleti_aktif_mi():
            return 999999
        try:
            return max(0, int(self.plan_uygulama.get(
                "gun_iskeleti_toleransi", _plan_defaults()["gun_iskeleti_toleransi"],
            )))
        except (TypeError, ValueError):
            return 0

    def _gun_iskeleti_hard_mi(self) -> bool:
        return self._gun_iskeleti_aktif_mi() and bool(self.plan_uygulama.get(
            "gun_iskeleti_hard", _plan_defaults()["gun_iskeleti_hard"],
        ))

    def _gun_iskeleti_agirligi(self) -> int:
        if not self._gun_iskeleti_aktif_mi():
            return 0
        try:
            return max(1, int(self.plan_uygulama.get(
                "gun_iskeleti_sadakat_agirligi",
                _plan_defaults()["gun_iskeleti_sadakat_agirligi"],
            )))
        except (TypeError, ValueError):
            return 2500

    def _planlanan_gunler_map(self) -> Dict[int, Set[int]]:
        gun_iskeleti = self.plan_kontrati.get("gun_iskeleti", {}) if isinstance(self.plan_kontrati, dict) else {}
        raw = gun_iskeleti.get("personel_gunleri", {})
        normalized = {}
        for raw_pid, gunler in (raw or {}).items():
            pid = find_matching_id(raw_pid, self.personeller.keys())
            if pid is None:
                continue
            normalized[pid] = {
                int(gun) for gun in (gunler or [])
                if isinstance(gun, int) or str(gun).isdigit()
            }
        return normalized

    def _birlikte_gecerli_ids(self, kural: SolverKural) -> List[int]:
        valid_ids = []
        for raw_pid in getattr(kural, "kisiler", []) or []:
            matched_id = find_matching_id(raw_pid, self.personeller.keys())
            if matched_id is not None and matched_id not in valid_ids:
                valid_ids.append(matched_id)
        return valid_ids

    def _birlikte_uygun_gunleri(self, valid_ids: List[int], istisna_izinli=True) -> Set[int]:
        """Tüm grup üyelerinin aynı ailede atanabildiği gerçek günleri döndürür.

        Sadece ortak müsaitlik günlerini saymak, görev yetkisi, havuz, exclusive
        rol ve aynı ailedeki fiziksel slot sayısı kısıtlarını gözden kaçırır.
        Gün hedefi ve birlikte raporu için her üyeyi ayrı bir fiziksel slota
        eşleyen küçük bir bipartite matching kullanılır.
        """
        if len(valid_ids) < 2:
            return set()

        exclusive_roles = self._exclusive_roles_without_pool()
        birlikte_uye_ids = set(valid_ids)
        uygun_gunler: Set[int] = set()
        sabit_slot = {}
        sabit_kvc = {}
        sabit_gunler = {pid: {} for pid in valid_ids}
        for atama in self.manuel_atamalar:
            pid = find_matching_id(atama.personel_id, self.personeller.keys())
            if pid is not None and 0 <= atama.slot_idx < self.slot_sayisi:
                sabit_slot[atama.gun, atama.slot_idx] = pid
                if pid in self.kvc_uyeleri:
                    sabit_kvc.setdefault(atama.gun, set()).add(pid)
                if pid in sabit_gunler:
                    sabit_gunler[pid][atama.gun] = atama.slot_idx

        ayri_ciftler = [
            cift for k in self.kurallar
            if k.tur == 'ayri' and (str(k.politika).strip().lower() != 'soft' or k.asla_gevsetme)
            for cift in combinations(birlikte_uye_ids.intersection(self._birlikte_gecerli_ids(k)), 2)
        ]

        for gun in range(1, self.gun_sayisi + 1):
            if len(self.kvc_uyeleri.intersection(valid_ids) | sabit_kvc.get(gun, set())) > KVC_GUNLUK_SINIR:
                continue
            if istisna_izinli and any((pid, gun) in self.birlikte_istisna_set for pid in valid_ids):
                continue
            if any(self._ara_gun_cakismasi_var_mi(pid, gun, sabit)
                   for pid in valid_ids for sabit in sabit_gunler[pid]):
                continue

            for slot_list in self.birlikte_family_slots.values():
                if len(slot_list) < len(valid_ids):
                    continue
                aday_slotlar = {
                    pid: [
                        slot_idx for slot_idx in slot_list
                        if sabit_slot.get((gun, slot_idx), pid) == pid
                        and sabit_gunler[pid].get(gun, slot_idx) == slot_idx
                        and self._person_can_take_slot_on_day(
                            pid, slot_idx, gun, exclusive_roles, birlikte_uye_ids
                        )
                    ]
                    for pid in valid_ids
                }
                if any(not slots for slots in aday_slotlar.values()):
                    continue
                # Aynı ailede Mavi Kod bulunsa da iki üye de o sütuna yetkisiz olabilir.
                if any(all(b in self.ayri_cakisan_slotlar[a]
                           for a in aday_slotlar[p1] for b in aday_slotlar[p2])
                       for p1, p2 in ayri_ciftler):
                    continue

                eslesme = {}

                def eslestir(pid, ziyaret_edilen):
                    for slot_idx in aday_slotlar[pid]:
                        if slot_idx in ziyaret_edilen:
                            continue
                        ziyaret_edilen.add(slot_idx)
                        onceki_pid = eslesme.get(slot_idx)
                        if onceki_pid is None or eslestir(onceki_pid, ziyaret_edilen):
                            eslesme[slot_idx] = pid
                            return True
                    return False

                if all(eslestir(pid, set()) for pid in valid_ids):
                    uygun_gunler.add(gun)
                    break

        return uygun_gunler

    def _birlikte_tercih_hedefi(self, valid_ids: List[int]) -> int:
        """Kapasite tanısına ait üst sınır. Başarı oranının paydası üye hedefidir."""
        if len(valid_ids) < 2:
            return 0

        hedef_toplamlar = self._birlikte_hedef_toplamlari(valid_ids)
        # Grup hedefi tüm üyelerin aynı gün çalışmasını gerektirir. Herhangi
        # bir üyenin hedefi sıfırsa grup için pozitif birlikte hedefi fiziksel
        # olarak gerçekleştirilemez. Sıfırları filtrelemek, diğer üyelerin
        # hedefinden yapay bir birlikte hedefi üretirdi.
        if not hedef_toplamlar or any(val <= 0 for val in hedef_toplamlar):
            return 0

        min_hedef = min(hedef_toplamlar)
        ortak_gunler = self._birlikte_uygun_gunleri(valid_ids)
        if not ortak_gunler:
            return 0
        ortak_kapasite = self._birlikte_maksimum_kapasite(valid_ids, ortak_gunler)
        if ortak_kapasite <= 0:
            return 0

        return min(min_hedef, ortak_kapasite)

    def _birlikte_hedef_toplamlari(self, valid_ids: List[int]) -> List[int]:
        """Birlikte grubunun tüm üyeleri için mevcut ay hedeflerini döndürür."""
        return [
            int(self.hedefler.get(pid, {}).get('hedef_toplam', 0) or 0)
            for pid in valid_ids
        ]

    def _birlikte_maksimum_kapasite(self, valid_ids: List[int], ortak_gunler: Set[int] = None) -> int:
        """Ortak gün kesişiminde ara-gün kuralına uyan grup üst sınırı."""
        if len(valid_ids) < 2:
            return 0
        ortak_gunler = (
            set(ortak_gunler)
            if ortak_gunler is not None
            else self._birlikte_uygun_gunleri(valid_ids)
        )
        if not ortak_gunler:
            return 0
        # Yakın iki tarih, ancak tüm üyelerin o çifte istisnası varsa
        # birlikte kullanılabilir. Kişisel maksimumların minimumu yanıltır.
        return self._max_assignable_with_ara_gun(sorted(ortak_gunler), grup=valid_ids)

    def _planlanan_rol_gunleri_map(self) -> Dict[int, Dict[int, str]]:
        """Plan kontratından kişi-gün-rol mapping'ini al."""
        if not isinstance(self.plan_kontrati, dict):
            return {}
        personeller_raw = self.plan_kontrati.get("personeller", [])
        if not personeller_raw:
            return {}
        result: Dict[int, Dict[int, str]] = {}
        for pp in personeller_raw:
            if isinstance(pp, dict):
                raw_pid = pp.get("personel_id")
                rol_gunleri = pp.get("onerilen_rol_gunleri", {})
            else:
                raw_pid = getattr(pp, "personel_id", None)
                rol_gunleri = getattr(pp, "onerilen_rol_gunleri", {})
            if not rol_gunleri:
                continue
            pid = find_matching_id(raw_pid, self.personeller.keys())
            if pid is None:
                continue
            gun_rol_map: Dict[int, str] = {}
            for gun_key, rol in (rol_gunleri or {}).items():
                try:
                    gun_rol_map[int(gun_key)] = str(rol)
                except (ValueError, TypeError):
                    continue
            if gun_rol_map:
                result[pid] = gun_rol_map
        return result

    def _gun_iskeleti_uygulanabilir_ids(self) -> Set[int]:
        if not self._gun_iskeleti_aktif_mi():
            return set()
        gun_iskeleti = self.plan_kontrati.get("gun_iskeleti", {})
        ids = set()
        for raw_pid in gun_iskeleti.get("uygulanabilir_personeller", []) or []:
            pid = find_matching_id(raw_pid, self.personeller.keys())
            if pid is not None:
                ids.add(pid)
        return ids

    def _hesapla_plan_sapmalari(self, kisi_sayac: Dict[int, Dict], atamalar: List[Dict]) -> Dict:
        if not self._plan_aktif_mi():
            return {}

        detay = []
        tam_uyumlu = 0
        toplam_sapma = 0
        tip_sapma_toplami = 0
        gorev_sapma_toplami = 0
        gun_sapma_toplami = 0
        planlanan_gunler_map = self._planlanan_gunler_map()
        actual_days_map: Dict[int, Set[int]] = {p.id: set() for p in self.personel_listesi}
        for atama in atamalar or []:
            pid = atama.get('personel_id')
            gun = atama.get('gun')
            if pid in actual_days_map and gun is not None:
                actual_days_map[pid].add(int(gun))
        for p in self.personel_listesi:
            hedef = self.hedefler.get(p.id, {})
            if not hedef:
                continue
            gercek = kisi_sayac.get(p.id, {'toplam': 0, 'tipler': {}, 'gorevler': {}})
            hedef_tipler = hedef.get('hedef_tipler', {}) or {}
            hedef_gorevler = hedef.get('gorev_kotalari', {}) or {}

            tip_sapmalari = {}
            for tip in GUN_TIPLERI:
                fark = gercek['tipler'].get(tip, 0) - hedef_tipler.get(tip, 0)
                if fark != 0:
                    tip_sapmalari[tip] = fark
                    tip_sapma_toplami += abs(fark)

            gorev_sapmalari = {}
            for gorev_adi in set(hedef_gorevler.keys()):
                fark = gercek['gorevler'].get(gorev_adi, 0) - hedef_gorevler.get(gorev_adi, 0)
                if fark != 0:
                    gorev_sapmalari[gorev_adi] = fark
                    gorev_sapma_toplami += abs(fark)

            toplam_fark = gercek['toplam'] - hedef.get('hedef_toplam', 0)
            toplam_sapma += abs(toplam_fark)
            planlanan_gunler = set(planlanan_gunler_map.get(p.id, set()))
            gercek_gunler = set(actual_days_map.get(p.id, set()))
            eksik_gunler = sorted(planlanan_gunler - gercek_gunler)
            ekstra_gunler = sorted(gercek_gunler - planlanan_gunler)
            gun_sapma_toplami += len(eksik_gunler) + len(ekstra_gunler)

            if toplam_fark == 0 and not tip_sapmalari and not gorev_sapmalari and not eksik_gunler and not ekstra_gunler:
                tam_uyumlu += 1

            detay.append({
                'personel_id': p.id,
                'personel_ad': p.ad,
                'hedef_toplam': hedef.get('hedef_toplam', 0),
                'gercek_toplam': gercek['toplam'],
                'toplam_fark': toplam_fark,
                'tip_sapmalari': tip_sapmalari,
                'gorev_sapmalari': gorev_sapmalari,
                'planlanan_gunler': sorted(planlanan_gunler),
                'gercek_gunler': sorted(gercek_gunler),
                'eksik_gunler': eksik_gunler,
                'ekstra_gunler': ekstra_gunler,
            })

        return {
            'plan_hash': self.plan_kontrati.get('plan_hash'),
            'kaynak': self.plan_kontrati.get('kaynak'),
            'tam_uyumlu_personel': tam_uyumlu,
            'personel_sayisi': len(detay),
            'toplam_sapma': toplam_sapma,
            'tip_sapma_toplami': tip_sapma_toplami,
            'gorev_sapma_toplami': gorev_sapma_toplami,
            'gun_sapma_toplami': gun_sapma_toplami,
            'detay': detay,
        }

    def _role_name_by_slot(self, slot_idx: int) -> str:
        if slot_idx < 0 or slot_idx >= len(self.gorevler):
            return ""
        gorev = self.gorevler[slot_idx]
        return self._normalize_role_name(gorev.base_name if gorev.base_name else gorev.ad)

    _normalize_role_name = staticmethod(gorev_rol_adi)

    def _gorev_gun_tipi_kotasi(self, personel: SolverPersonel, role: str, tip: str):
        """Return the optional per-person role/day-type cap.

        The frontend stores a day-type distribution on a restricted task. It
        must survive into the final solver, where each physical slot of that
        task family consumes one unit of the corresponding cap.
        """
        dagilimlar = getattr(personel, 'gorev_gun_tipi_dagilimlari', None) or {}
        hedef = self._normalize_role_name(role)
        for raw_role, dagilim in dagilimlar.items():
            if self._normalize_role_name(raw_role) == hedef:
                if isinstance(dagilim, dict) and tip in dagilim:
                    try:
                        return max(0, int(dagilim.get(tip, 0)))
                    except (TypeError, ValueError):
                        return 0
        return None

    def _bina_id_by_slot(self, slot_idx: int) -> str:
        if slot_idx < 0 or slot_idx >= len(self.gorevler):
            return ""
        return str(getattr(self.gorevler[slot_idx], 'bina_id', '') or 'ANA_BINA')

    _yetkili_roller = staticmethod(yetkili_roller)

    def _kisitli_goreve_uygun(self, p, role, gun):
        return kisitli_goreve_uygun(
            role, gorev_rol_adi(p.kisitli_gorev), gorev_rol_adi(p.tasma_gorevi),
            self.kisitlama_istisna_map.get((p.id, gun), ()),
            gorev_rol_adi(p.ikinci_tasma_gorevi),
        )

    def _exclusive_goreve_uygun(self, p, role, exclusive_roles, yetkili_roller):
        return exclusive_goreve_uygun(
            role, gorev_rol_adi(p.kisitli_gorev), gorev_rol_adi(p.tasma_gorevi),
            self.kapali_roller, exclusive_roles, yetkili_roller,
            p.id in self.gorev_havuzlari.get(role, ()),
            gorev_rol_adi(p.ikinci_tasma_gorevi),
        )

    def _hesapla_birlikte_grup_istatistikleri(self, atamalar: List[Dict]) -> List[Dict]:
        daily_assignments = {}
        for atama in atamalar:
            gun = atama.get('gun')
            pid = atama.get('personel_id')
            role = atama.get('gorev_base') or atama.get('gorev_ad') or ''
            slot_idx = atama.get('slot_idx')
            gorev = (
                self.gorevler[int(slot_idx)]
                if slot_idx is not None and str(slot_idx).lstrip('-').isdigit()
                and 0 <= int(slot_idx) < len(self.gorevler)
                else None
            )
            if gun is None or pid is None:
                continue
            daily_assignments.setdefault(gun, {})[pid] = {
                'role': role,
                'family': gorev_aile_anahtari(gorev or role),
            }

        birlikte_gruplar = []
        for kural in self.kurallar:
            if kural.tur != 'birlikte':
                continue

            valid_ids = self._birlikte_gecerli_ids(kural)

            if len(valid_ids) < 2:
                continue

            uyumlu_gunler = []
            gun_detaylari = []
            istisna_izinli = (
                str(kural.politika).strip().lower() in ('soft', 'kullanici_onayli')
                and not kural.asla_gevsetme
            )
            ortak_musait = set()
            for g in range(1, self.gun_sayisi + 1):
                if istisna_izinli and any((pid, g) in self.birlikte_istisna_set for pid in valid_ids):
                    continue
                if all(g in self.personeller[pid].musait_gunler for pid in valid_ids):
                    ortak_musait.add(g)
                gun_atamalari = daily_assignments.get(g, {})
                entries = []
                for pid in valid_ids:
                    info = gun_atamalari.get(pid)
                    if info:
                        entries.append({
                            'personel_id': pid,
                            'personel_ad': self.personeller[pid].ad,
                            'role': info['role'],
                            'family': info['family'],
                        })

                if len(entries) < 2:
                    continue

                family_groups = {}
                for entry in entries:
                    family_groups.setdefault(entry['family'], []).append(entry)

                matched_family = next(
                    (family for family, members in family_groups.items()
                     if len(members) == len(valid_ids)),
                    None,
                )
                if matched_family is None:
                    continue

                uyumlu_gunler.append(g)
                gun_detaylari.append({
                    'gun': g,
                    'aile': matched_family,
                    'atamalar': [
                        {
                            'personel_id': entry['personel_id'],
                            'personel_ad': entry['personel_ad'],
                            'gorev': entry['role'],
                        }
                        for entry in family_groups[matched_family]
                    ]
                })

            ortak_uygun_gunler = self._birlikte_uygun_gunleri(valid_ids, istisna_izinli)
            maksimum_ortak_gun_sayisi = self._birlikte_maksimum_kapasite(
                valid_ids, ortak_uygun_gunler
            )
            hedef_toplamlari = self._birlikte_hedef_toplamlari(valid_ids)
            hedef_minimumu = min(hedef_toplamlari) if hedef_toplamlari else 0
            grup_hedefi = kural.birlikte_hedefi(hedef_minimumu)
            # Hedef, takvim veya iskelet tarafından kırpılmaz. Ortak
            # günlere ait her zorunlu sınır ayrı bir gerekli koşuldur.
            ortak = {
                tip: len(ortak_uygun_gunler.intersection(self.gunler_by_tip[tip]))
                for tip in GUN_TIPLERI
            }
            tip_sinirlari = ortak.copy()
            for pid in valid_ids:
                hedef = self.hedefler.get(pid, {})
                if hedef.get('kapasite_kilitli_hedef'):
                    tipler, tolerans = hedef.get('kilitli_hedef_tipler', {}), 0
                elif self._plan_aktif_mi():
                    tipler, tolerans = hedef.get('hedef_tipler', {}), self._plan_gun_tipi_toleransi()
                else:
                    continue
                for tip in GUN_TIPLERI:
                    tip_sinirlari[tip] = min(tip_sinirlari[tip], tipler.get(tip, 0) + tolerans)

            sinirlar = [
                (hedef_minimumu, 'En düşük kişi hedefi ortak nöbet sayısını sınırlıyor.'
                 if grup_hedefi > hedef_minimumu else ''),
                (len(ortak_musait), 'Ortak müsait günler yetersiz.'),
                (len(ortak_uygun_gunler), 'Görev ailesi, yetki, manuel atama veya ayrı tutma kuralı ortak günleri sınırlıyor.'),
                (maksimum_ortak_gun_sayisi, 'Ara gün kuralı ortak nöbet sayısını sınırlıyor.'),
                (sum(tip_sinirlari.values()), 'Üyelerin gün tipi kotaları ortak nöbet sayısını sınırlıyor.'),
            ]
            # Örneğin tek KVC sütununda iki kişi aynı gün nöbet tuttuğunda
            # en az biri başka bir görevde olmalı. Planın zorunlu rol alt
            # sınırları her üyeye kaç böyle gün kaldığını da sınırlar.
            if self._plan_aktif_mi():
                tolerans = self._plan_gorev_kota_toleransi()
                for rol, slotlar in self.role_slots.items():
                    diger_ihtiyac = len(valid_ids) - len(slotlar)
                    if diger_ihtiyac <= 0:
                        continue
                    kalan = 0
                    for pid, toplam in zip(valid_ids, hedef_toplamlari):
                        kota = self.hedefler.get(pid, {}).get('gorev_kotalari', {}).get(rol, 0)
                        kalan += max(0, toplam - max(0, kota - tolerans))
                    sinirlar.append((
                        kalan // diger_ihtiyac,
                        f'{rol} için {len(slotlar)} sütun var. Her ortak günde en az '
                        f'{diger_ihtiyac} kişi başka görevde olmalı. Kotalara göre diğer '
                        f'görevlerde en fazla {kalan} atama yapılabilir.',
                    ))
            ust_sinir, neden = min(sinirlar, key=lambda satir: satir[0])
            if len(uyumlu_gunler) < min(grup_hedefi, ust_sinir) and not neden:
                neden = 'Diğer atamalarla birlikte bu üst sınıra ulaşılabileceği kanıtlanmadı.'
            birlikte_gruplar.append({
                'kisiler': [self.personeller[pid].ad for pid in valid_ids],
                'personel_ids': valid_ids,
                'hedef_gun_sayisi': grup_hedefi,
                'hedef_secimi': kural.hedef_gun_sayisi,
                'hedef_minimumu': hedef_minimumu,
                'ortak_kapasite': ortak,
                'ortak_musait_gun_sayisi': len(ortak_musait),
                'aile_uygun_gun_sayisi': len(ortak_uygun_gunler),
                'ust_sinir': ust_sinir,
                'sinir_nedeni': neden,
                'maksimum_kanitlandi': len(uyumlu_gunler) == ust_sinir,
                'ortak_uygun_gun_sayisi': len(ortak_uygun_gunler),
                'maksimum_ortak_gun_sayisi': ust_sinir,
                'hedef_kapasiteyle_sinirlandi': False,
                'hedef_kapasiteyi_asiyor': ust_sinir < grup_hedefi,
                'hedef_fiziksel_olarak_uygulanabilir': (
                    True if len(uyumlu_gunler) >= grup_hedefi
                    else False if ust_sinir < grup_hedefi else None
                ),
                'gunler': uyumlu_gunler,
                'uyumlu_gun_sayisi': len(uyumlu_gunler),
                'gun_detaylari': gun_detaylari,
                'esdeger_aile': BIRLIKTE_ESDEGER_GOREV_AILE_ADI,
            })

        return birlikte_gruplar

    def _manual_hard_conflict_diagnostics(self) -> List[Dict]:
        """Model kurulmadan önce hard çakışmaları yakala."""
        conflicts = []

        ayri_pairs = []
        for kural in self.kurallar:
            if (
                kural.tur != 'ayri'
                or (
                    str(getattr(kural, 'politika', 'kullanici_onayli')).strip().lower() == 'soft'
                    and not bool(getattr(kural, 'asla_gevsetme', False))
                )
            ):
                continue
            valid_ids = []
            for pid in kural.kisiler:
                matched = find_matching_id(pid, self.personeller.keys())
                if matched is not None:
                    valid_ids.append(matched)
            if len(valid_ids) >= 2:
                for i, p1 in enumerate(valid_ids):
                    for p2 in valid_ids[i + 1:]:
                        ayri_pairs.append((p1, p2))

        exclusive_gorevler = self._exclusive_roles_without_pool()

        per_person_day = {}
        per_slot_day = {}
        manual_days = {}
        manual_slots = {}

        for m in self.manuel_atamalar:
            pid = find_matching_id(m.personel_id, self.personeller.keys())
            if pid is None:
                conflicts.append({
                    "code": "MANUEL_KISI_YOK",
                    "mesaj": f"Manuel atama personeli bulunamadi: {m.personel_id}",
                    "personel_id": m.personel_id,
                    "gun": m.gun,
                    "slot_idx": m.slot_idx
                })
                continue

            if not (1 <= m.gun <= self.gun_sayisi):
                conflicts.append({
                    "code": "MANUEL_GUN_HATALI",
                    "mesaj": f"Manuel atama gun aralik disi: {m.gun}",
                    "personel_id": pid,
                    "gun": m.gun,
                    "slot_idx": m.slot_idx
                })
                continue

            if not (0 <= m.slot_idx < self.slot_sayisi):
                conflicts.append({
                    "code": "MANUEL_SLOT_HATALI",
                    "mesaj": f"Manuel atama slot aralik disi: {m.slot_idx}",
                    "personel_id": pid,
                    "gun": m.gun,
                    "slot_idx": m.slot_idx
                })
                continue

            p = self.personeller[pid]
            role = self._role_name_by_slot(m.slot_idx)
            yetkili_roller = self._yetkili_roller(p)

            per_person_day[(pid, m.gun)] = per_person_day.get((pid, m.gun), 0) + 1
            per_slot_day[(m.gun, m.slot_idx)] = per_slot_day.get((m.gun, m.slot_idx), 0) + 1
            manual_days.setdefault(pid, []).append(m.gun)
            manual_slots.setdefault((pid, m.gun), set()).add(m.slot_idx)

            if m.gun in p.mazeret_gunleri and not getattr(m, "mazeret_onayli", False):
                conflicts.append({
                    "code": "MAZERET_GUNU",
                    "mesaj": f"{p.ad} mazeretli oldugu gun manuel atama almis",
                    "personel_id": pid,
                    "personel_ad": p.ad,
                    "gun": m.gun,
                    "gorev": role
                })

            if yetkili_roller and role not in yetkili_roller:
                conflicts.append({
                    "code": "YETKI_IHLALI",
                    "mesaj": f"{p.ad} yetkili gorevleri disinda manuel atama almis",
                    "personel_id": pid,
                    "personel_ad": p.ad,
                    "gun": m.gun,
                    "yetkili_gorevler": sorted(yetkili_roller),
                    "gorev": role,
                })
            if not self._kisitli_goreve_uygun(p, role, m.gun):
                conflicts.append({
                    "code": "KISITLAMA_IHLALI",
                    "mesaj": f"{p.ad} kisitli gorevi disinda manuel atama almis",
                    "personel_id": pid,
                    "personel_ad": p.ad,
                    "gun": m.gun,
                    "kisitli_gorev": p.kisitli_gorev,
                    "gorev": role
                })

            if not self._exclusive_goreve_uygun(p, role, exclusive_gorevler, yetkili_roller):
                conflicts.append({
                    "code": "EXCLUSIVE_IHLALI",
                    "mesaj": f"{p.ad} exclusive goreve manuel atanmis",
                    "personel_id": pid,
                    "personel_ad": p.ad,
                    "gun": m.gun,
                    "gorev": role
                })

            if role in self.gorev_havuzlari and pid not in self.gorev_havuzlari[role]:
                conflicts.append({
                    "code": "HAVUZ_IHLALI",
                    "mesaj": f"{p.ad} gorev havuzu disinda manuel atanmis",
                    "personel_id": pid,
                    "personel_ad": p.ad,
                    "gun": m.gun,
                    "gorev": role
                })

        for (pid, gun), cnt in per_person_day.items():
            if cnt > 1:
                p = self.personeller.get(pid)
                conflicts.append({
                    "code": "AYNI_GUN_CIFT_ATAMA",
                    "mesaj": f"{p.ad if p else pid} ayni gun birden fazla manuel atama almis",
                    "personel_id": pid,
                    "personel_ad": p.ad if p else "",
                    "gun": gun,
                    "adet": cnt
                })

        for (gun, slot_idx), cnt in per_slot_day.items():
            if cnt > 1:
                conflicts.append({
                    "code": "AYNI_SLOT_CIFT_ATAMA",
                    "mesaj": f"{gun}. gun {slot_idx}. slot birden fazla manuel atama iceriyor",
                    "gun": gun,
                    "slot_idx": slot_idx,
                    "adet": cnt
                })

        for pid, gunler in manual_days.items():
            gunler = sorted(gunler)
            for i, g1 in enumerate(gunler):
                for g2 in gunler[i + 1:]:
                    if g2 - g1 > self.ara_gun:
                        break
                    if (pid, g1, g2) not in self.aragun_istisna_set:
                        p = self.personeller.get(pid)
                        conflicts.append({
                            "code": "ARA_GUN_IHLALI",
                            "mesaj": (
                                f"{p.ad if p else pid} manuel atamalari ara gun "
                                f"kuralini ihlal ediyor ({g1}-{g2})"
                            ),
                            "personel_id": pid,
                            "personel_ad": p.ad if p else "",
                            "gun1": g1,
                            "gun2": g2,
                            "ara_gun": self.ara_gun,
                        })

        # Ekip sınırı ve ayrı kuralı için günün tüm sabit kişilerini say.
        daily_manual_people = {}
        for (pid, gun), cnt in per_person_day.items():
            if cnt > 0:
                if gun not in daily_manual_people:
                    daily_manual_people[gun] = set()
                daily_manual_people[gun].add(pid)

        for gun, pid_set in daily_manual_people.items():
            kvc_sayisi = len(pid_set & self.kvc_uyeleri)
            if kvc_sayisi > KVC_GUNLUK_SINIR:
                conflicts.append({
                    "code": "KVC_GUNLUK_SINIR",
                    "mesaj": kvc_sabit_atama_hatasi(gun, kvc_sayisi),
                    "gun": gun,
                })
            for p1, p2 in ayri_pairs:
                if p1 in pid_set and p2 in pid_set:
                    cakisan = [(a, b) for a in sorted(manual_slots[p1, gun])
                               for b in sorted(manual_slots[p2, gun]) if b in self.ayri_cakisan_slotlar[a]]
                    if not cakisan:
                        continue
                    ortak_binalar = {self._bina_id_by_slot(a) for a, b in cakisan}
                    a, b = cakisan[0]
                    n1 = self.personeller[p1].ad if p1 in self.personeller else str(p1)
                    n2 = self.personeller[p2].ad if p2 in self.personeller else str(p2)
                    conflicts.append({
                        "code": "AYRI_KURALI_IHLALI",
                        "mesaj": (
                            f"{gun}. gün {n1} ({self.gorevler[a].ad}) ve {n2} ({self.gorevler[b].ad}) "
                            "ayrı çalışma kuralına göre bu görevleri aynı gün tutamaz."
                        ),
                        "gun": gun,
                        "personel1_id": p1,
                        "personel2_id": p2,
                        "bina_ids": sorted(ortak_binalar),
                    })

        return conflicts

    def _exclusive_roles_without_pool(self) -> Set[str]:
        roles = set(self.kapali_roller)
        for gorev in self.gorevler:
            if gorev.exclusive or bool(getattr(gorev, 'kritik', False)):
                base = self._normalize_role_name(gorev.base_name if gorev.base_name else gorev.ad)
                roles.add(base)
        return roles

    def _birlikte_uye_ids(self) -> Set[int]:
        ids = set()
        for kural in self.kurallar:
            if kural.tur != 'birlikte':
                continue
            for raw_pid in kural.kisiler:
                matched_pid = find_matching_id(raw_pid, self.personeller.keys())
                if matched_pid is not None:
                    ids.add(matched_pid)
        return ids

    @staticmethod
    def _yillik_izin_bloklari(p) -> 'List[List[int]]':
        """Kişinin ardışık YILLIK İZİN (tur=='izin') günlerini bloklara ayırır.

        Yalnız yıllık izin; rapor/eğitim/nöbet-izni/mazeret hariç (Madde 5
        kuralları yalnız yıllık izne uygulanır). Dönen: artan sıralı bloklar.
        """
        izin_gunler = sorted(
            g for g, tur in (getattr(p, "izin_turleri", None) or {}).items()
            if tur == "izin"
        )
        bloklar: List[List[int]] = []
        for g in izin_gunler:
            if bloklar and g == bloklar[-1][-1] + 1:
                bloklar[-1].append(g)
            else:
                bloklar.append([g])
        return bloklar

    def _ilk_is_gunu_sonrasi(self, gun: int):
        """``gun``dan SONRA gelen ilk iş günü (hici/prs/cum), ay içinde. Yoksa None.

        Hafta sonu (cmt/pzr) atlanır; böylece "izin bitişi hafta sonuna denk
        gelirse ilk iş gününe, hafta içine denk gelirse hemen ertesi güne" kuralı
        tek mantıkla karşılanır.
        """
        for g in range(gun + 1, self.gun_sayisi + 1):
            if self.gun_tipleri.get(g) in ("hici", "prs", "cum"):
                return g
        return None

    def _person_can_take_slot_on_day(self, pid: int, slot_idx: int, gun: int,
                                     exclusive_roles: Set[str],
                                     birlikte_uye_ids: Set[int]) -> bool:
        p = self.personeller.get(pid)
        if p is None:
            return False
        if gun in p.mazeret_gunleri and (pid, gun, slot_idx) not in self.manual_mazeret_override_slots:
            return False
        if slot_idx < 0 or slot_idx >= self.slot_sayisi:
            return False

        role = self._role_name_by_slot(slot_idx)
        tip = self.gun_tipleri.get(gun)
        role_tip_cap = self._gorev_gun_tipi_kotasi(p, role, tip)
        if role_tip_cap is not None:
            # The aggregate cap is enforced in _build_model. This early check
            # removes roles whose configured cap is zero for the current type.
            if role_tip_cap <= 0:
                return False
        yetkili_roller = self._yetkili_roller(p)
        if yetkili_roller and role not in yetkili_roller:
            return False
        if not self._kisitli_goreve_uygun(p, role, gun):
            return False
        if not self._exclusive_goreve_uygun(p, role, exclusive_roles, yetkili_roller):
            return False

        # H10: Görev havuzu
        allowed_ids = self.gorev_havuzlari.get(role)
        if allowed_ids is not None and pid not in allowed_ids:
            return False

        # H9: Ayrı bina + birlikte üyesi → eliminasyon KALDIRILDI
        # Birlikte üyeleri artık ayrı bina slotları için aday olabilir.
        # Limit kontrolü H9 hard constraint'inde yapılır:
        # ayri_bina_max = hedef - ceil(hedef/2)

        return True

    def _ara_gun_cakismasi_var_mi(self, personel_id: int, gun1: int, gun2: int) -> bool:
        """İki farklı günün H4'e göre gerçekten çatışıp çatışmadığını döndürür."""
        if gun1 == gun2 or self.ara_gun <= 0:
            return False
        g1, g2 = sorted((int(gun1), int(gun2)))
        return (
            g2 - g1 <= self.ara_gun
            and (personel_id, g1, g2) not in self.aragun_istisna_set
        )

    def _max_assignable_with_ara_gun(self, gunler: List[int],
                                      personel_id: int = None, grup=None) -> int:
        """Verilen günlerde H4'e uygun en yüksek kişi kapasitesini döndürür.

        İstisna yokken sıralı açgözlü seçim aralık grafiği için tamdır. Kişiye
        özel ara-gün istisnası varsa son ``ara_gun`` içindeki seçimleri taşıyan
        küçük bir DP kullanılır. Olağan dışı biçimde durum sayısı büyürse
        ``len(gunler)`` güvenli (gevşek) üst sınır olarak döner; böylece danışman
        katmanı hiçbir zaman sahte kapasite açığı üretmez.
        """
        if not gunler:
            return 0
        gunler = sorted(set(int(gun) for gun in gunler))

        ids = grup or [personel_id]
        personel_istisnasi_var = any(pid in ids for pid, _, _ in self.aragun_istisna_set)
        if personel_istisnasi_var:
            durumlar = {(): 0}
            max_durum = 50_000
            for gun in gunler:
                yeni_durumlar = {}
                for yakin_gunler, toplam in durumlar.items():
                    etkin = tuple(
                        onceki for onceki in yakin_gunler
                        if gun - onceki <= self.ara_gun
                    )
                    yeni_durumlar[etkin] = max(
                        toplam, yeni_durumlar.get(etkin, -1)
                    )
                    if all(
                        not self._ara_gun_cakismasi_var_mi(pid, onceki, gun)
                        for onceki in etkin for pid in ids
                    ):
                        secili = etkin + (gun,)
                        yeni_durumlar[secili] = max(
                            toplam + 1, yeni_durumlar.get(secili, -1)
                        )
                durumlar = yeni_durumlar
                if len(durumlar) > max_durum:
                    return len(gunler)
            return max(durumlar.values(), default=0)

        secilen = 0
        son_gun = -10_000
        for g in gunler:
            # H4, farki ara_gun veya daha az olan iki atamayi yasaklar.
            if g - son_gun > self.ara_gun:
                secilen += 1
                son_gun = g
        return secilen

    def _build_feasibility_diagnostics(self, limit_preview: int = 60) -> Dict:
        """Hard kısıtlara göre hızlı feasibility ipuçları üret. Sonucu cache'ler."""
        cache_key = f"_feasibility_cache_{limit_preview}"
        if hasattr(self, cache_key):
            return getattr(self, cache_key)

        exclusive_roles = self._exclusive_roles_without_pool()
        birlikte_uye_ids = self._birlikte_uye_ids()

        zero_slot_days = []
        role_summaries = []

        # slot/day bazlı adaylar
        slot_day_candidates = {}
        for s in range(self.slot_sayisi):
            for g in range(1, self.gun_sayisi + 1):
                cands = [
                    p.id for p in self.personel_listesi
                    if self._person_can_take_slot_on_day(p.id, s, g, exclusive_roles, birlikte_uye_ids)
                ]
                slot_day_candidates[(s, g)] = cands
                if len(cands) == 0 and len(zero_slot_days) < limit_preview:
                    zero_slot_days.append({
                        "gun": g,
                        "slot_idx": s,
                        "gorev": self._role_name_by_slot(s)
                    })

        # role bazlı özet
        for role, slot_list in self.role_slots.items():
            demand = self.gun_sayisi * len(slot_list)
            role_daily_union = {}
            role_daily_short = []

            for g in range(1, self.gun_sayisi + 1):
                union_ids = set()
                for s in slot_list:
                    union_ids.update(slot_day_candidates.get((s, g), []))
                role_daily_union[g] = union_ids
                if len(union_ids) < len(slot_list) and len(role_daily_short) < limit_preview:
                    role_daily_short.append({
                        "gun": g,
                        "gerekli_kisi": len(slot_list),
                        "aday_kisi": len(union_ids)
                    })

            # Ara-gün etkili üst kapasite (kişi bazlı üst sınır toplamı)
            ara_gun_upper_capacity = 0
            for p in self.personel_listesi:
                uygun_gunler = [g for g in range(1, self.gun_sayisi + 1) if p.id in role_daily_union[g]]
                ara_gun_upper_capacity += self._max_assignable_with_ara_gun(
                    uygun_gunler, personel_id=p.id
                )

            if demand > ara_gun_upper_capacity:
                role_summaries.append({
                    "gorev": role,
                    "slot_sayisi": len(slot_list),
                    "talep": demand,
                    "ara_gun_ust_kapasite": ara_gun_upper_capacity,
                    "eksik": demand - ara_gun_upper_capacity,
                    "gunluk_aday_yetersiz_preview": role_daily_short[:10]
                })

        aday_kesisimi_aciklari = self._aday_kesisimi_aciklari(slot_day_candidates, limit_preview)
        ortak_butce = self._ortak_butce_kapasitesi(slot_day_candidates)
        # Sıfır kapasite sayısı tek başına yeterli değildir: müsait kişi de
        # yetki/kısıtlama/havuz kesişiminde bütün görevlerden elenebilir.
        aday_profilleri = self._aday_profilleri(slot_day_candidates, limit_preview)

        result = {
            "slot_day_zero_candidate_count": sum(
                1 for (_, _), cands in slot_day_candidates.items() if len(cands) == 0
            ),
            "slot_day_zero_candidate_preview": zero_slot_days,
            "role_ara_gun_capacity_issues": role_summaries[:limit_preview],
            # Görev başına bağımsız üst sınır, aynı kişiyi her görev için
            # tam kapasiteyle sayar. Yukarıdaki role_summaries bu yüzden
            # yetersiz havuzlu görevleri bulamayabilir. Bu iki blok kişi başına
            # TEK bir ortak bütçe üzerinden sayar ve görevler arası çekişmeyi
            # ölçer. Mevcut kanallara dokunmaz.
            "aday_kesisimi_aciklari": aday_kesisimi_aciklari,
            "ortak_butce_kapasitesi": ortak_butce,
            "aday_profilleri": aday_profilleri,
        }
        setattr(self, f"_feasibility_cache_{limit_preview}", result)
        return result

    def _aday_profilleri(
        self,
        slot_day_candidates: Dict[Tuple[int, int], List[int]],
        limit_preview: int,
    ) -> List[Dict]:
        """Kişi aday havuzunun neden boş kaldığını insan dilinde açıklar.

        ``aday_gun_sayisi == 0`` mazeret yok anlamına gelmez: kişi takvimde
        müsait olsa dahi bütün görev rolleri yetki/kısıtlama/havuz filtresinden
        elenmiş olabilir.  Her kişi ve rol için aynı aday haritasına bakılır;
        bu nedenle bu blok yalnızca açıklamadır ve model kısıtlarını değiştirmez.
        """
        roller = list(self.role_slots.keys())
        exclusive_roller = self._exclusive_roles_without_pool()
        aday_ids = {
            pid for ids in slot_day_candidates.values() for pid in ids
        }
        profiles = []
        for p in self.personel_listesi:
            if p.id in aday_ids:
                continue

            musait_gun_sayisi = sum(
                1 for gun in range(1, self.gun_sayisi + 1)
                if gun not in p.mazeret_gunleri
            )
            neden_sayilari: Dict[str, int] = {}
            rol_ornekleri: Dict[str, List[str]] = {}
            yetkiler = self._yetkili_roller(p)
            for role in roller:
                nedenler = set()
                slotlar = self.role_slots.get(role, [])
                for gun in range(1, self.gun_sayisi + 1):
                    if gun in p.mazeret_gunleri and not any(
                        (p.id, gun, s) in self.manual_mazeret_override_slots for s in slotlar
                    ):
                        nedenler.add('mazeret/izin')
                        continue
                    if yetkiler and role not in yetkiler:
                        nedenler.add('yetki listesi')
                    if not self._kisitli_goreve_uygun(p, role, gun):
                        nedenler.add('kısıtlı görev')
                    if not self._exclusive_goreve_uygun(p, role, exclusive_roller, yetkiler):
                        nedenler.add('exclusive/havuz')
                    havuz = self.gorev_havuzlari.get(role)
                    if havuz is not None and p.id not in havuz:
                        nedenler.add('görev havuzu')
                for neden in nedenler:
                    neden_sayilari[neden] = neden_sayilari.get(neden, 0) + 1
                if nedenler and len(rol_ornekleri) < 8:
                    rol_ornekleri[role] = sorted(nedenler)

            profiles.append({
                'personel_id': p.id,
                'personel_ad': p.ad,
                'musait_gun_sayisi': musait_gun_sayisi,
                'aday_gun_sayisi': 0,
                'kisitli_gorev': p.kisitli_gorev,
                'tasma_gorevi': p.tasma_gorevi,
                'yetkili_gorevler': sorted(yetkiler),
                'neden_sayilari': neden_sayilari,
                'rol_ornekleri': rol_ornekleri,
                'aciklama': (
                    f'{p.ad}, ayın bütün günlerinde mazeretli/izinli; hiçbir görev için aday değil.'
                    if musait_gun_sayisi == 0 else
                    f'{p.ad} takvimde {musait_gun_sayisi} gün müsait, ancak görev '
                    'kurallarının kesişimi nedeniyle hiçbir slota aday olamıyor. '
                    + '; '.join(
                        f'{role}: {", ".join(nedenler)}'
                        for role, nedenler in rol_ornekleri.items()
                    ) + '.'
                ),
            })
            if len(profiles) >= max(1, int(limit_preview)):
                break
        return profiles

    def _ortak_butce_kapasitesi(self, slot_day_candidates: Dict[Tuple[int, int], List[int]]) -> Dict:
        """Görevler arası rekabeti aylık ortak bütçeyle ölçer.

        ``role_ara_gun_capacity_issues`` her görev için her personelin
        kapasitesini AYRI AYRI toplar. Bir kişi üç göreve de yetkiliyse bu
        sayım üç kat fazla üretir. Oysa kişi bir güne yalnız bir slot alır.

        Bu fonksiyon her personelin kapasitesini **bir kez**, ayda kaç slot
        adayı olabildiğine göre toplar ve toplam taleple karşılaştırır. Bu
        güvenli bir üst sınırdır: gerçek kapasite bundan büyük olamaz.
        ``eksik > 0`` tam doluluğun imkânsız olduğunu gösterir; ``eksik == 0``
        ise uygulanabilir bir çizelge bulunduğu veya kapasitenin yeterli olduğu
        anlamına gelmez. Birlikte/ayrı kuralları ve günler arası rol paylaşımı
        bu üst sınırı daha da düşürebilir.
        Amaç, mevcut görev-bağımsız sayımın kaçırdığı çapraz çekişmeyi
        görünür kılmaktır.
        """
        toplam_slot = self.gun_sayisi * self.slot_sayisi
        talep_boyunca_aday_gunler: Dict[int, Set[int]] = {p.id: set() for p in self.personel_listesi}
        for (s, gun), pids in slot_day_candidates.items():
            for pid in pids:
                gunler = talep_boyunca_aday_gunler.get(pid)
                if gunler is not None:
                    gunler.add(gun)

        toplam_kapasite = 0
        kisi_kapasiteleri = []
        for p in self.personel_listesi:
            uygun_gunler = sorted(talep_boyunca_aday_gunler.get(p.id, set()))
            kapasite = self._max_assignable_with_ara_gun(uygun_gunler, personel_id=p.id)
            toplam_kapasite += kapasite
            kisi_kapasiteleri.append({
                "personel_id": p.id,
                "personel_ad": p.ad,
                "aday_gun_sayisi": len(uygun_gunler),
                "kapasite": kapasite,
            })

        # En kısıtlı kişiler, bütçe gerçekten kıtken hangi havuzun üzerinde
        # olduğunu anlamak için en az kapasiteye sahip kişilerdir.
        kisi_kapasiteleri.sort(key=lambda k: (k["kapasite"], k["aday_gun_sayisi"], str(k["personel_ad"])))
        eksik = max(0, int(toplam_slot) - int(toplam_kapasite))
        return {
            "toplam_slot": toplam_slot,
            "toplam_kapasite": toplam_kapasite,
            "kapasite_turu": "GEVSEK_UST_SINIR",
            "tam_doluluk_kaniti": False,
            "eksik": eksik,
            "aciklama": (
                f'Ay boyunca {toplam_slot} görev slotu doldurulmalı, ama '
                f'{len(self.personel_listesi)} personelin tümü birleştirildiğinde '
                f'ara gün kuralıyla en fazla {toplam_kapasite} slot tutulabiliyor '
                f'({eksik} slot açıkta kalıyor). Görev başına ayrı ayrı bakıldığında '
                f'her görev yetkili görünüyor; bu çekişme aynı kişilerin birden çok '
                f'görev için aynı anda kullanılamamasından geliyor.'
                if eksik > 0 else
                f'Ay boyunca {toplam_slot} slot için kişi başına ortalama '
                f'{(round(toplam_slot / len(self.personel_listesi), 2) if self.personel_listesi else 0)} '
                f'görev düşüyor; kişilerin bağımsız kapasitelerinin toplam üst sınırı '
                f'{toplam_kapasite}. Bu sayının talebi aşması tam doluluğu kanıtlamaz; '
                f'görev havuzları, birlikte/ayrı kuralları ve günler arası '
                f'paylaşım yine çakışabilir.'
            ),
            "kisi_basina_ortalama_gerekli": (
                round(toplam_slot / len(self.personel_listesi), 2)
                if self.personel_listesi else None
            ),
            "en_kisitli_kisiler": kisi_kapasiteleri[:10],
        }

    def _aday_kesisimi_aciklari(
        self,
        slot_day_candidates: Dict[Tuple[int, int], List[int]],
        limit_preview: int,
    ) -> List[Dict]:
        """Görevler arası çekişmeyi ölçen Hall-tipi günlük aday kesişimi.

        Her gün için slotların aday kümesi bir eşleme problemidir: bir kişi
        günde yalnız bir slot alabilir. Hall teoremine göre o gün ancak her
        slot alt kümesi için aday birleşimi en az alt küme boyutu kadarsa tam
        doluluk mümkündür.

        Görev başına bağımsız üst sınır (``role_ara_gun_capacity_issues``)
        bu paylaşımı göremez: bir kişi iki göreve de yetkiliyse her biri için
        tam kapasiteyle sayılır, oysa gerçekte günde yalnız birine girebilir.

        Alt küme sayısı ``2 ** slot_sayisi`` ile sınırlıdır. Slot sayısı küçükken
        (``_HALL_TAM_KONTROL_SINIRI`` altı) **tam** Hall denetimi yapılır:
        raporlanan her çelişki gerçek bir ihlaldir. Daha büyük slot sayılarında
        ``combinations`` patlaması önlenir ve boyutça küçük alt kümeler
        (adayan aday sayısı dar olanlar) ile sınırlı bir **yine de sesli**
        (false positive üretmeyen, yalnızca bazı ihlalleri kaçırabilen)
        denetime geçilir. Seslilik burada kritiktir: raporlanan her açık
        gerçek; eksik kalanlar yalnız raporlanmaz, yanlış raporlanmaz.
        """
        aciklar: List[Dict] = []
        slot_listesi = list(range(self.slot_sayisi))
        tam_kontrol = self.slot_sayisi <= self._HALL_TAM_KONTROL_SINIRI
        for gun in range(1, self.gun_sayisi + 1):
            aday_haritasi = {
                s: set(slot_day_candidates.get((s, gun), []))
                for s in slot_listesi
            }

            ihlaller = self._hall_ihlalleri(aday_haritasi, tam_kontrol)
            for eksik, k, alt_kume, birlesim in ihlaller:
                gorevler_metni = ', '.join(
                    self._role_name_by_slot(s) for s in alt_kume
                )
                aciklar.append({
                    "gun": gun,
                    "kisitli_slot_sayisi": k,
                    "toplam_slot": self.slot_sayisi,
                    "aday_birlesimi": len(birlesim),
                    "eksik": eksik,
                    "tam_kontrol": tam_kontrol,
                    "aciklama": (
                        f'{gun}. gün {gorevler_metni} görevleri için '
                        f'{len(birlesim)} müsait aday var ama {k} kişi '
                        f'gerekli ({eksik} kişi eksik). Bu görevler '
                        f'birbirinin havuzunu paylaşıyor: aynı kişi bir '
                        f'güne yalnız bir görev alabildiği için bu slotlar '
                        f'aynı anda doldurulamaz.'
                    ),
                    "slotlar": [
                        {
                            "slot_idx": s,
                            "gorev": self._role_name_by_slot(s),
                            "aday_sayisi": len(aday_haritasi[s]),
                        }
                        for s in alt_kume
                    ],
                })
                if len(aciklar) >= limit_preview:
                    break
            if len(aciklar) >= limit_preview:
                break
        return aciklar

    def _hall_ihlalleri(
        self,
        aday_haritasi: Dict[int, Set[int]],
        tam_kontrol: bool,
    ) -> List[Tuple[int, int, tuple, Set[int]]]:
        """Bir gün için Hall ihlallerini döndürür: ``(eksik, k, alt_kume, birlesim)``.

        ``tam_kontrol`` iken tüm alt kümeler gezilir. Slot sayısı
        ``_HALL_TAM_KONTROL_SINIRI``'ı aşıyorsa ``combinations`` sayısal olarak
        patlar (50 slot için 2**50); bu yüzden yalnız en dar ``slot_sayisi``
        aday kümesine sahip ``slot_sayisi`` adet aday alt kümesi denenir. Bu
        yine seslidir: bulunan ihlal gerçektir, sadece daha büyük bir alt
        kümedeki ihlal kaçırılabilir.
        """
        slot_listesi = list(aday_haritasi.keys())
        if not slot_listesi:
            return []

        if tam_kontrol:
            ihlaller = []
            for k in range(1, len(slot_listesi) + 1):
                for alt_kume in combinations(slot_listesi, k):
                    birlesim: Set[int] = set()
                    for s in alt_kume:
                        birlesim |= aday_haritasi[s]
                    eksik = k - len(birlesim)
                    if eksik > 0:
                        ihlaller.append((eksik, alt_kume, birlesim))
                if ihlaller:
                    ihlaller.sort(key=lambda item: (-item[0], item[1]))
                    eksik, alt_kume, birlesim = ihlaller[0]
                    return [(eksik, len(alt_kume), alt_kume, birlesim)]
            return []

        # Yaklaşık yol: en dar slot aday kümelerinden başlayarak kümülatif
        # birleştir. İlk eksiklik en anlamlı darboğazı verir.
        sirali = sorted(slot_listesi, key=lambda s: (len(aday_haritasi[s]), s))
        birlesim: Set[int] = set()
        for k, s in enumerate(sirali, start=1):
            birlesim |= aday_haritasi[s]
            if len(birlesim) < k:
                alt_kume = tuple(sirali[:k])
                return [(k - len(birlesim), k, alt_kume, set(birlesim))]
        return []

    # Hall denetimi tam (tüm alt kümeler) ancak ``combinations`` sayısı
    # ``2**slot_sayisi`` ile büyüdüğü için yalnız küçük slot sayılarında
    # uygulanır. Bu sınırın üstünde yaklaşık (ama yine sesli) yol kullanılır.
    # ``main.py`` MAX_SLOT_SAYISI=50 iken 2**50 alt küme sonsuza dek sürerdi.
    _HALL_TAM_KONTROL_SINIRI = 10

    # Gün tipi -> insan diline uygun etiket
    _GUN_TIPI_ETIKET = {
        'hici': 'hafta içi',
        'prs': 'Perşembe',
        'cum': 'Cuma',
        'cmt': 'Cumartesi',
        'pzr': 'Pazar',
    }

    def _ayri_cift_haritasi(self) -> Dict[int, Set[int]]:
        """Ayrı kurallarından pid -> {aynı anda çizelgelenemeyeceği pid'ler} haritası."""
        harita: Dict[int, Set[int]] = {}
        for kural in self.kurallar:
            if getattr(kural, 'tur', None) != 'ayri':
                continue
            valid = []
            for raw_pid in kural.kisiler:
                matched = find_matching_id(raw_pid, self.personeller.keys())
                if matched is not None:
                    valid.append(matched)
            for i, a in enumerate(valid):
                for b in valid[i + 1:]:
                    harita.setdefault(a, set()).add(b)
                    harita.setdefault(b, set()).add(a)
        return harita

    def _kvc_siniri_asiliyor(self, atananlar, *adaylar):
        return len(self.kvc_uyeleri.intersection(atananlar.union(adaylar))) > KVC_GUNLUK_SINIR

    def _ayri_engeli(self, pid, gun, slot, atananlar, kisi_gun_slot, ayri_map):
        return next((diger for diger in ayri_map.get(pid, ())
                     if diger in atananlar and kisi_gun_slot[diger, gun] in self.ayri_cakisan_slotlar[slot]), None)

    def _bos_slot_aciklamalari(
        self,
        atamalar: List[Dict],
        limit: int = 40,
        ozet: Dict | None = None,
    ) -> List[Dict]:
        """Her boş (gün, slot) için 'neden boş kaldı'yı insan diline çevirir.

        Bir slotu dolduramayan her aday için TEK birincil engel sınıflandırılır:
          - mazeret            : kişi o gün müsait değil (izin/mazeret)
          - gorev_uygun_degil  : görev kısıtı/havuz/exclusive nedeniyle uygun değil
          - zaten_atandi       : kişi o gün başka nöbette
          - kvc_gunluk_sinir   : o gün KVC ekibinden iki kişi zaten nöbette
          - hedef_dolu         : kişi nöbet kotasını (hedef_toplam, KN3) doldurdu
          - ara_gun            : yakın günde nöbeti var, ara gün kuralına takılı
          - ayri               : 'ayrı' kuralındaki biri o gün çakışan bir görevde
          - serbest            : uygun+boştu ama denge/kota nedeniyle atanmadı

        Döndürülen her kayıt: gün, gün_tipi, slot_idx, gorev, aday_sayisi,
        sebepler (kod -> [açıklama]) ve hazır 'aciklama' cümlesi.
        """
        exclusive_roles = self._exclusive_roles_without_pool()
        birlikte_uye_ids = self._birlikte_uye_ids()
        ayri_map = self._ayri_cift_haritasi()
        kisi_ad = {p.id: (p.ad or f"#{p.id}") for p in self.personel_listesi}

        # Çözümden türetilen yardımcı haritalar
        dolu = set()                       # (gun, slot_idx)
        kisi_gun_slot = {}
        gun_atananlar: Dict[int, Set[int]] = {}   # gun -> {pid}
        kisi_gunler: Dict[int, List[int]] = {}     # pid -> [atandığı günler]
        kisi_atama_sayisi: Dict[int, int] = {}     # pid -> toplam atama
        for a in atamalar:
            g = a.get('gun')
            s = a.get('slot_idx')
            pid = a.get('personel_id')
            if g is None or s is None or pid is None:
                continue
            dolu.add((g, s))
            kisi_gun_slot[pid, g] = s
            gun_atananlar.setdefault(g, set()).add(pid)
            kisi_gunler.setdefault(pid, []).append(g)
            kisi_atama_sayisi[pid] = kisi_atama_sayisi.get(pid, 0) + 1

        def _kisi_engeli(pid: int, g: int, s: int) -> tuple:
            """(kod, aciklama) döndürür; aday değilse ('mazeret'/'gorev_uygun_degil')."""
            p = self.personeller.get(pid)
            if p is None:
                return ('gorev_uygun_degil', kisi_ad.get(pid, f"#{pid}"))
            ad = kisi_ad.get(pid, f"#{pid}")

            # Yapısal uygunluk (mazeret + görev/havuz/exclusive kısıtları)
            if not self._person_can_take_slot_on_day(pid, s, g, exclusive_roles, birlikte_uye_ids):
                if g in p.mazeret_gunleri:
                    return ('mazeret', f"{ad} (o gün izinli/mazeretli)")
                return ('gorev_uygun_degil', f"{ad} (bu göreve uygun değil)")

            atananlar = gun_atananlar.get(g, set())
            # 1) O gün zaten başka nöbette
            if pid in atananlar:
                return ('zaten_atandi', f"{ad} (o gün başka nöbette)")
            if self._kvc_siniri_asiliyor(atananlar, pid):
                return ('kvc_gunluk_sinir', f"{ad} (KVC günlük {KVC_GUNLUK_SINIR} kişi sınırı dolu)")
            # 2) Kota (hedef_toplam) dolu — KN3 sert üst sınırı
            hedef_toplam = int((self.hedefler.get(pid, {}) or {}).get('hedef_toplam', 0) or 0)
            if kisi_atama_sayisi.get(pid, 0) >= hedef_toplam:
                if hedef_toplam <= 0:
                    return ('hedef_dolu', f"{ad} (nöbet kotası 0)")
                return ('hedef_dolu', f"{ad} (kotası dolu: {hedef_toplam})")
            # 3) Ara gün: H4, farkı ara_gun veya daha az olan çifti yasaklar.
            for gg in kisi_gunler.get(pid, []):
                if self._ara_gun_cakismasi_var_mi(pid, gg, g):
                    return ('ara_gun', f"{ad} ({gg}. günde nöbeti var, ara gün={self.ara_gun})")
            # 4) Ayrı kuralı yalnız çakışan görevleri engeller.
            cakisan = self._ayri_engeli(pid, g, s, atananlar, kisi_gun_slot, ayri_map)
            if cakisan is not None:
                karsi = kisi_ad.get(cakisan)
                return ('ayri', f"{ad} ({karsi} ile 'ayrı' kuralında, {karsi} bugün nöbette)")
            # 5) Uygun ve boştu ama solver atamadı (denge/soft birlikte)
            return ('serbest', f"{ad} (uygun ve boştu; denge/kota nedeniyle atanmadı)")

        # ``limit`` is only a payload/display limit.  When ``ozet`` is passed,
        # every empty slot contributes to the aggregate so a result such as
        # 220/240 can explain all 20 empty slots instead of only the first 40.
        if ozet is not None:
            ozet.clear()
            ozet.update({
                'bos_slot_sayisi': 0,
                'neden_sayilari': {},
                'rol_bazli': {},
                'gun_tipi_bazli': {},
                'rol_gun_tipi_bazli': {},
                'aday_sayisi_dagilimi': {},
            })

        aciklamalar: List[Dict] = []
        for g in range(1, self.gun_sayisi + 1):
            gun_tipi = self.gun_tipleri.get(g, 'hici')
            tip_etiket = self._GUN_TIPI_ETIKET.get(gun_tipi, gun_tipi)
            for s in range(self.slot_sayisi):
                if (g, s) in dolu:
                    continue
                gorev = self._role_name_by_slot(s) or f"Slot {s}"

                # Cümle için tam metinleri topla (yalnızca yerel kullanım),
                # payload'a yalnızca kod->sayı özeti koy (isim listeleri şişirmesin).
                sebep_metinleri: Dict[str, List[str]] = {}
                sebep_sayilari: Dict[str, int] = {}
                aday_sayisi = 0
                for p in self.personel_listesi:
                    kod, metin = _kisi_engeli(p.id, g, s)
                    # 'aday' = yapısal olarak uygun olanlar
                    if kod not in ('mazeret', 'gorev_uygun_degil'):
                        aday_sayisi += 1
                    sebep_metinleri.setdefault(kod, []).append(metin)
                    sebep_sayilari[kod] = sebep_sayilari.get(kod, 0) + 1

                aciklama = self._bos_slot_cumle(
                    g, tip_etiket, gorev, aday_sayisi, sebep_metinleri
                )
                detay = {
                    'gun': g,
                    'gun_tipi': gun_tipi,
                    'slot_idx': s,
                    'gorev': gorev,
                    'aday_sayisi': aday_sayisi,
                    'sebep_sayilari': sebep_sayilari,
                    'aciklama': aciklama,
                }
                if ozet is not None:
                    baskin = self._bos_slot_baskin_nedeni(
                        aday_sayisi, sebep_sayilari
                    )
                    ozet['bos_slot_sayisi'] += 1
                    nedenler = ozet['neden_sayilari']
                    nedenler[baskin] = nedenler.get(baskin, 0) + 1
                    rol = ozet['rol_bazli'].setdefault(gorev, {
                        'bos_slot': 0,
                        'neden_sayilari': {},
                        'aday_toplam': 0,
                        'aday_min': None,
                        'aday_max': None,
                    })
                    rol['bos_slot'] += 1
                    rol['aday_toplam'] += aday_sayisi
                    rol['aday_min'] = aday_sayisi if rol['aday_min'] is None else min(rol['aday_min'], aday_sayisi)
                    rol['aday_max'] = aday_sayisi if rol['aday_max'] is None else max(rol['aday_max'], aday_sayisi)
                    rol_nedenler = rol['neden_sayilari']
                    rol_nedenler[baskin] = rol_nedenler.get(baskin, 0) + 1

                    tip = ozet['gun_tipi_bazli'].setdefault(gun_tipi, {
                        'bos_slot': 0,
                        'neden_sayilari': {},
                    })
                    tip['bos_slot'] += 1
                    tip_nedenler = tip['neden_sayilari']
                    tip_nedenler[baskin] = tip_nedenler.get(baskin, 0) + 1

                    rol_tip_key = f'{gorev}|{gun_tipi}'
                    rol_tip = ozet['rol_gun_tipi_bazli'].setdefault(rol_tip_key, {
                        'gorev': gorev,
                        'gun_tipi': gun_tipi,
                        'bos_slot': 0,
                        'neden_sayilari': {},
                    })
                    rol_tip['bos_slot'] += 1
                    rol_tip_nedenler = rol_tip['neden_sayilari']
                    rol_tip_nedenler[baskin] = rol_tip_nedenler.get(baskin, 0) + 1

                    aday_key = str(aday_sayisi)
                    dagilim = ozet['aday_sayisi_dagilimi']
                    dagilim[aday_key] = dagilim.get(aday_key, 0) + 1

                if limit is None or len(aciklamalar) < limit:
                    aciklamalar.append(detay)
                if (
                    limit is not None
                    and len(aciklamalar) >= limit
                    and ozet is None
                ):
                    return aciklamalar
        return aciklamalar

    @staticmethod
    def _bos_slot_baskin_nedeni(aday_sayisi: int, sebep_sayilari: Dict[str, int]) -> str:
        """Her boş slot için tek, sayılabilir kök neden seç.

        ``sebep_sayilari`` kişi bazlıdır ve birden fazla nedeni aynı anda
        içerebilir.  Bu yardımcı slot başına tek etiket üreterek 220/240 gibi
        toplamların neden dağılımını hesaplanabilir hale getirir.
        """
        if aday_sayisi <= 0:
            if sebep_sayilari.get('mazeret', 0):
                return 'mazeret'
            if sebep_sayilari.get('gorev_uygun_degil', 0):
                return 'gorev_uygun_degil'
            return 'aday_yok'

        # Aynı öncelik sırası _kisi_engeli ve _bos_slot_cumle ile uyumludur.
        for kod in ('kvc_gunluk_sinir', 'zaten_atandi', 'hedef_dolu', 'ara_gun', 'ayri', 'serbest'):
            if sebep_sayilari.get(kod, 0):
                return kod
        return 'bilinmeyen'

    @staticmethod
    def _bos_slot_cumle(gun: int, tip_etiket: str, gorev: str,
                        aday_sayisi: int, sebepler: Dict[str, List[str]]) -> str:
        """Bir boş slot için tek satırlık insan-dili açıklama üretir."""
        baslik = f"{gun}. gün ({tip_etiket}) '{gorev}' boş"

        if aday_sayisi == 0:
            mazeretliler = sebepler.get('mazeret', [])
            if mazeretliler:
                isimler = ", ".join(m.split(' (')[0] for m in mazeretliler[:4])
                ek = "" if len(mazeretliler) <= 4 else f" (+{len(mazeretliler) - 4})"
                return (f"{baslik} — o gün uygun personel yoktu; "
                        f"müsait olmayanlar: {isimler}{ek}.")
            return f"{baslik} — bu göreve atanabilecek uygun personel tanımlı değil."

        # Aday vardı ama hepsi bir engele takıldı — engelli adayları say/isimle
        engelli = []
        for kod in ('kvc_gunluk_sinir', 'zaten_atandi', 'hedef_dolu', 'ara_gun', 'ayri', 'serbest'):
            engelli.extend(sebepler.get(kod, []))
        if not engelli:
            return f"{baslik} — {aday_sayisi} uygun aday vardı."
        gosterilecek = "; ".join(engelli[:4])
        ek = "" if len(engelli) <= 4 else f"; +{len(engelli) - 4} kişi daha"
        return f"{baslik} — {aday_sayisi} uygun aday vardı ama: {gosterilecek}{ek}."

    def _bos_slot_takas_onerileri(self, atamalar: List[Dict],
                                  limit: int = 20) -> List[Dict]:
        """Boş slotlar için eyleme dönük 1-taşıma ve 2-kişilik takas önerileri.

        "Atanamama durumunda sor" akışı: çözüm bir slotu dolduramadığında
        kullanıcıya SOMUT alternatifler (çoklu çözüm kartı) sunulur. Bu analiz
        SALT-OKUNUR'dur; çözümü değiştirmez. ``dogrudan_atama`` ve
        ``ikili_takas`` mevcut slot modeli üzerinde yalnız yerel aday taramasıdır;
        hard birlikte/görev ailesi/plan gibi bütün kısıtları yeniden çözmediği
        için uygulanabilirlik garantisi vermez. Tam-model yeniden çözümü gerekir.
        ``yari_vardiya`` ise açık alt-slot/saat modeli bulunmadığı için yalnız
        model-dışı inceleme taslağıdır; geçerli çizelge veya çözüm garantisi
        değildir:

          * ``dogrudan_atama`` (1-taşıma): boş slota uygun, müsait, o gün boşta,
            kotası dolmamış, ara_gün/ayrı çakışması olmayan biri doğrudan atanır.
            (CP-SAT OPTIMAL çözdüyse nadir; FEASIBLE/timeout'ta değerli.)
          * ``ikili_takas`` (2-kişi): boş slota YALNIZ ara_gün nedeniyle
            giremeyen P, yakın gündeki nöbetini boş slota taşır; P'nin boşalan
            yerini uygun bir Q doldurur. CP-SAT'ın sert ara_gün yüzünden
            yapamadığı yerel iyileştirmeyi öneri olarak açar.

        Yönlülük: öneriler tek yönlüdür (boş slotu doldurmaya doğru); asla dolu
        bir slotu boşaltacak yönde üretilmez.
        """
        exclusive_roles = self._exclusive_roles_without_pool()
        birlikte_uye_ids = self._birlikte_uye_ids()
        ayri_map = self._ayri_cift_haritasi()
        kisi_ad = {p.id: (p.ad or f"#{p.id}") for p in self.personel_listesi}

        dolu = set()
        gun_atananlar: Dict[int, Set[int]] = {}
        kisi_gunler: Dict[int, Set[int]] = {}
        kisi_atama_sayisi: Dict[int, int] = {}
        kisi_gun_slot: Dict[tuple, int] = {}   # (pid, gun) -> slot_idx
        for a in atamalar:
            g = a.get('gun'); s = a.get('slot_idx'); pid = a.get('personel_id')
            if g is None or s is None or pid is None:
                continue
            dolu.add((g, s))
            gun_atananlar.setdefault(g, set()).add(pid)
            kisi_gunler.setdefault(pid, set()).add(g)
            kisi_atama_sayisi[pid] = kisi_atama_sayisi.get(pid, 0) + 1
            kisi_gun_slot[(pid, g)] = s

        def _hedef_toplam(pid: int) -> int:
            return int((self.hedefler.get(pid, {}) or {}).get('hedef_toplam', 0) or 0)

        def _ara_gun_uygun(pid: int, hedef_gun: int, haric_gun: int = None) -> bool:
            if self.ara_gun <= 0:
                return True
            for gg in kisi_gunler.get(pid, set()):
                if gg == hedef_gun or gg == haric_gun:
                    continue
                if self._ara_gun_cakismasi_var_mi(pid, gg, hedef_gun):
                    return False
            return True

        def _yerlestirilebilir(pid: int, g: int, s: int, gunku_atananlar: Set[int],
                               haric_gun: int = None) -> bool:
            # Yapısal uygunluk (mazeret/havuz/exclusive/kısıtlı görev)
            if not self._person_can_take_slot_on_day(pid, s, g, exclusive_roles, birlikte_uye_ids):
                return False
            if pid in gunku_atananlar or self._kvc_siniri_asiliyor(gunku_atananlar, pid):
                return False
            if kisi_atama_sayisi.get(pid, 0) >= _hedef_toplam(pid):
                return False
            if not _ara_gun_uygun(pid, g, haric_gun=haric_gun):
                return False
            if self._ayri_engeli(pid, g, s, gunku_atananlar, kisi_gun_slot, ayri_map) is not None:
                return False
            return True

        def _atanmis(pid: int, gun: int) -> bool:
            return pid in gun_atananlar.get(gun, set())

        def _yari_vardiya_onerisi(g: int, s: int, gorev: str, gun_tipi: str):
            """112 için model-dışı 12/12 inceleme taslağı üret.

            Gündüz (08-20) adayı: o gün müsait, boşta ve önceki gün nöbette
            değil (sabah dinlenmiş). Gece (20-08) adayı: aynılara ek olarak
            ertesi gün de nöbette değil (gece çıkışı sonraki nöbete çakışmasın).
            İki YARI farklı kişilere gider; ``ara_gün`` bilinçli gevşetilir.
            Alt-slot, saat hedefi ve bütün dinlenme kuralları modellenmediğinden
            sonuç doğrulanmış sayılmaz ve otomatik uygulanamaz.
            """
            atananlar_g = gun_atananlar.get(g, set())
            gunduz, gece = [], []
            for p in self.personel_listesi:
                pid = p.id
                if pid in atananlar_g:
                    continue
                if not self._person_can_take_slot_on_day(pid, s, g, exclusive_roles, birlikte_uye_ids):
                    continue
                if self._ayri_engeli(pid, g, s, atananlar_g, kisi_gun_slot, ayri_map) is not None:
                    continue
                if _atanmis(pid, g - 1):
                    continue  # önceki gün nöbette → sabah çıkmış, dinlenmeli
                gunduz.append(pid)
                if not _atanmis(pid, g + 1):
                    gece.append(pid)  # gece çıkışı ertesi nöbete çakışmasın
            for d in gunduz:
                for n in gece:
                    if d == n or n in ayri_map.get(d, set()) or self._kvc_siniri_asiliyor(atananlar_g, d, n):
                        continue
                    return {
                        'tur': 'yari_vardiya',
                        'model_disi_taslak': True,
                        'dogrulanmis': False,
                        'otomatik_uygulanabilir': False,
                        'cozum_garantisi': False,
                        'kanit_durumu': 'MODELLENMEDI',
                        'gun': g, 'gun_tipi': gun_tipi, 'slot_idx': s, 'gorev': gorev,
                        'gunduz_personel_id': d, 'gece_personel_id': n,
                        'aciklama': (
                            f"{g}. gün '{gorev}' boş → model-dışı 12/12 inceleme taslağı: "
                            f"gündüz (08-20) {kisi_ad.get(d)}, gece (20-08) {kisi_ad.get(n)}. "
                            "Alt-slot ve saat/dinlenme modeli bulunmadığı için tam çözüm "
                            "olduğu doğrulanmadı; otomatik uygulanamaz."),
                    }
            return None

        oneriler: List[Dict] = []
        for g in range(1, self.gun_sayisi + 1):
            if len(oneriler) >= limit:
                break
            gun_tipi = self.gun_tipleri.get(g, 'hici')
            atananlar_g = gun_atananlar.get(g, set())
            for s in range(self.slot_sayisi):
                if (g, s) in dolu:
                    continue
                gorev = self._role_name_by_slot(s) or f"Slot {s}"

                # 1) Doğrudan atama (1-taşıma)
                dogrudan = None
                for p in self.personel_listesi:
                    if _yerlestirilebilir(p.id, g, s, atananlar_g):
                        dogrudan = p.id
                        break
                if dogrudan is not None:
                    oneriler.append({
                        'tur': 'dogrudan_atama',
                        'dogrulanmis': False,
                        'cozum_garantisi': False,
                        'tam_model_yeniden_cozum_gerekli': True,
                        'otomatik_uygulanabilir': False,
                        'gun': g, 'gun_tipi': gun_tipi, 'slot_idx': s, 'gorev': gorev,
                        'personel_id': dogrudan,
                        'aciklama': (f"{g}. gün '{gorev}' boş → {kisi_ad.get(dogrudan)} "
                                     "yerel kontrole göre doğrudan atama adayıdır; "
                                     "tam modelde yeniden çözülmeden uygulanamaz."),
                    })
                    if len(oneriler) >= limit:
                        break
                    continue

                # 2) İkili takas: yalnız ara_gün nedeniyle giremeyen P'yi taşı
                takas = None
                for p in self.personel_listesi:
                    pid = p.id
                    if not self._person_can_take_slot_on_day(pid, s, g, exclusive_roles, birlikte_uye_ids):
                        continue
                    if pid in atananlar_g or self._kvc_siniri_asiliyor(atananlar_g, pid):
                        continue
                    if self._ayri_engeli(pid, g, s, atananlar_g, kisi_gun_slot, ayri_map) is not None:
                        continue
                    # P yalnız ara_gün'e mi takılı? Yakın günde nöbeti olmalı.
                    yakin_gunler = [
                        gg for gg in kisi_gunler.get(pid, set())
                        if self._ara_gun_cakismasi_var_mi(pid, gg, g)
                    ]
                    if self.ara_gun <= 0 or not yakin_gunler:
                        continue
                    # P'yi g'ye taşımak için diğer günleri ara_gün'e uygun olmalı
                    if not all(_ara_gun_uygun(pid, g, haric_gun=gg) for gg in yakin_gunler):
                        continue
                    # Tek bir yakın gün taşınabilir (birden fazlaysa muhafazakâr atla)
                    if len(yakin_gunler) != 1:
                        continue
                    gg = yakin_gunler[0]
                    sP = kisi_gun_slot.get((pid, gg))
                    if sP is None:
                        continue
                    # P gg'den ayrılınca boşalan (gg, sP)'yi dolduracak Q bul
                    gg_atananlar_haric = gun_atananlar.get(gg, set()) - {pid}
                    for q in self.personel_listesi:
                        if q.id == pid:
                            continue
                        if _yerlestirilebilir(q.id, gg, sP, gg_atananlar_haric, haric_gun=None):
                            takas = (pid, gg, sP, q.id)
                            break
                    if takas is not None:
                        break
                if takas is not None:
                    pid, gg, sP, qid = takas
                    gg_gorev = self._role_name_by_slot(sP) or f"Slot {sP}"
                    oneriler.append({
                        'tur': 'ikili_takas',
                        'dogrulanmis': False,
                        'cozum_garantisi': False,
                        'tam_model_yeniden_cozum_gerekli': True,
                        'otomatik_uygulanabilir': False,
                        'gun': g, 'gun_tipi': gun_tipi, 'slot_idx': s, 'gorev': gorev,
                        'tasinan_personel_id': pid,
                        'tasinan_kaynak_gun': gg, 'tasinan_kaynak_slot': sP,
                        'yerine_personel_id': qid,
                        'aciklama': (
                            f"{g}. gün '{gorev}' boş → {kisi_ad.get(pid)} {gg}. gündeki "
                            f"'{gg_gorev}' nöbetini buraya taşısın; {gg}. günkü yerini "
                            f"{kisi_ad.get(qid)} doldursun: yerel takas adayıdır; "
                            "tam modelde yeniden çözülmeden uygulanamaz."),
                    })
                    if len(oneriler) >= limit:
                        break
                    continue

                # 3) Son çare (yalnız 112): 12/12 bölme ile doldurma önerisi.
                if self.kurum_profili == "112":
                    yari = _yari_vardiya_onerisi(g, s, gorev, gun_tipi)
                    if yari is not None:
                        oneriler.append(yari)
                        if len(oneriler) >= limit:
                            break
        return oneriler

    def _diagnose_infeasible(self, diagnostics: Dict) -> 'List[Dict]':
        """INFEASIBLE nedenini analiz et, akıllı gevşetme aksiyonları öner.

        Mevcut diagnostics verisine bakarak kök nedeni tespit eder ve
        en etkili gevşetme sırasını döndürür.

        Returns: Sıralı aksiyon listesi, ör:
        [
            {'aksiyon': 'ara_gun_azalt', 'oncelik': 1, 'neden': '...', 'puan': 90},
            {'aksiyon': 'exclusive_gevset', 'oncelik': 2, 'neden': '...', 'puan': 70},
        ]
        """
        aksiyonlar = []
        zero_count = diagnostics.get('slot_day_zero_candidate_count', 0)
        zero_preview = diagnostics.get('slot_day_zero_candidate_preview', [])
        capacity_issues = diagnostics.get('role_ara_gun_capacity_issues', [])
        toplam_slot_gun = self.gun_sayisi * self.slot_sayisi

        # --- KURAL 1: Ara gün kapasite sorunu ---
        # role_ara_gun_capacity_issues varsa, ara gün azaltmak en etkili çözüm
        if capacity_issues:
            toplam_eksik = sum(r.get('eksik', 0) for r in capacity_issues)
            etkilenen_gorevler = [r['gorev'] for r in capacity_issues]
            aksiyonlar.append({
                'aksiyon': 'ara_gun_azalt',
                'puan': 95,  # Çok yüksek öncelik
                'neden': (
                    f"Ara gun kapasite sorunu: {len(capacity_issues)} gorevde "
                    f"toplam {toplam_eksik} atama eksik. "
                    f"Etkilenen gorevler: {', '.join(etkilenen_gorevler[:5])}"
                ),
                'detay': {
                    'etkilenen_gorevler': etkilenen_gorevler,
                    'toplam_eksik': toplam_eksik
                }
            })

        # --- KURAL 2: Exclusive darboğaz ---
        # zero_candidate slotların çoğu exclusive görevlerdeyse
        exclusive_roles = self._exclusive_roles_without_pool()
        if zero_preview and exclusive_roles:
            exclusive_zero = sum(
                1 for z in zero_preview
                if z.get('gorev', '') in exclusive_roles
            )
            exclusive_orani = exclusive_zero / max(len(zero_preview), 1)

            if exclusive_orani > 0.3 or exclusive_zero > 5:
                # Exclusive görevler için kapasite analizi
                exclusive_kapasite = {}
                for role in exclusive_roles:
                    kisitli_kisiler = [
                        p for p in self.personel_listesi
                        if role in (p.kisitli_gorev, p.tasma_gorevi, p.ikinci_tasma_gorevi)
                    ]
                    role_slot_count = len(self.role_slots.get(role, []))
                    talep = self.gun_sayisi * role_slot_count
                    musait_gunler = sum(
                        len(p.musait_gunler) for p in kisitli_kisiler
                    )
                    exclusive_kapasite[role] = {
                        'kisitli_kisi': len(kisitli_kisiler),
                        'slot_sayisi': role_slot_count,
                        'talep': talep,
                        'toplam_musait_gun': musait_gunler
                    }

                aksiyonlar.append({
                    'aksiyon': 'exclusive_gevset',
                    'puan': 85 if exclusive_orani > 0.5 else 70,
                    'neden': (
                        f"Exclusive darbogaz: {exclusive_zero}/{len(zero_preview)} "
                        f"bos slot exclusive gorevlerde. "
                        f"Exclusive roller: {', '.join(list(exclusive_roles)[:5])}"
                    ),
                    'detay': {
                        'exclusive_zero': exclusive_zero,
                        'toplam_zero': len(zero_preview),
                        'oran': round(exclusive_orani, 2),
                        'kapasite': exclusive_kapasite
                    }
                })

        # --- KURAL 3: Ayrı tutma kuralları çakışması ---
        # Çok sayıda ayrı kuralı + yüksek mazeret → kullanılabilir gün azalır
        ayri_kurallari = [k for k in self.kurallar if k.tur == 'ayri']
        if ayri_kurallari:
            # Ayrı kurallarının etki alanını hesapla
            ayri_kisi_ids = set()
            for k in ayri_kurallari:
                for pid in k.kisiler:
                    matched = find_matching_id(pid, self.personeller.keys())
                    if matched is not None:
                        ayri_kisi_ids.add(matched)

            # Etkilenen kişilerin ortalama müsait gün sayısı
            if ayri_kisi_ids:
                ort_musait = sum(
                    len(self.personeller[pid].musait_gunler)
                    for pid in ayri_kisi_ids
                    if pid in self.personeller
                ) / max(len(ayri_kisi_ids), 1)

                # Çok fazla kişi ayrı tutuluyorsa ve müsait gün azsa
                etki_skoru = len(ayri_kisi_ids) * (self.gun_sayisi - ort_musait)
                if etki_skoru > self.gun_sayisi * 2 or len(ayri_kurallari) > 3:
                    bina_ids = sorted({bina for bina, _ in self.ayri_gruplari})
                    aksiyonlar.append({
                        'aksiyon': 'ayri_gevset',
                        'puan': 65,
                        'neden': (
                            f"{len(ayri_kurallari)} ayrı çalışma kuralı {len(ayri_kisi_ids)} kişiyi etkiliyor. "
                            f"Bu kişiler {self.gun_sayisi} günün ortalama {ort_musait:.0f} gününde müsait."
                        ),
                        'detay': {
                            'kural_sayisi': len(ayri_kurallari),
                            'etkilenen_kisi': len(ayri_kisi_ids),
                            'ort_musait_gun': round(ort_musait, 1),
                            'bina_ids': bina_ids,
                        }
                    })

        # --- KURAL 4: Birlikte kuralları (genellikle sorun değil ama bazen) ---
        birlikte_kurallari = [k for k in self.kurallar if k.tur == 'birlikte']
        if birlikte_kurallari:
            dusuk_ortaklik = []
            for kural in birlikte_kurallari:
                valid_ids = self._birlikte_gecerli_ids(kural)
                if len(valid_ids) < 2:
                    continue
                ortak_gunler = self._birlikte_uygun_gunleri(valid_ids)
                en_az = min(self._birlikte_hedef_toplamlari(valid_ids))
                hedef = kural.birlikte_hedefi(en_az)
                if min(en_az, self._birlikte_maksimum_kapasite(valid_ids, ortak_gunler)) < hedef:
                    dusuk_ortaklik.append({
                        'kisi_sayisi': len(valid_ids),
                        'ortak_gun': len(ortak_gunler),
                        'hedef': hedef,
                    })

            if dusuk_ortaklik or len(birlikte_kurallari) > 4:
                puan = 55 if dusuk_ortaklik else 35
                neden = (
                    f"{len(birlikte_kurallari)} birlikte kurali var, "
                    "ortak musaitlik bazi gruplarda hedefin altinda"
                    if dusuk_ortaklik else
                    f"{len(birlikte_kurallari)} birlikte kurali var, "
                    "son care olarak kademeli gevsetme gerekebilir"
                )
                aksiyonlar.append({
                    'aksiyon': 'birlikte_kaldir',
                    'puan': puan,
                    'neden': neden,
                    'detay': {
                        'kural_sayisi': len(birlikte_kurallari),
                        'dusuk_ortaklik_sayisi': len(dusuk_ortaklik),
                        'ornekler': dusuk_ortaklik[:5],
                    }
                })

        # --- KURAL 5: Genel kapasite krizi ---
        # Çok fazla zero-candidate varsa durumu çok kötü
        if zero_count > toplam_slot_gun * 0.3:
            aksiyonlar.append({
                'aksiyon': 'tum_soft_kaldir',
                'puan': 40,
                'neden': (
                    f"Genel kapasite krizi: {zero_count}/{toplam_slot_gun} "
                    f"slot/gun ciftinde hic aday yok (%{round(100*zero_count/max(toplam_slot_gun,1))})"
                ),
                'detay': {'zero_count': zero_count, 'toplam': toplam_slot_gun}
            })

        # Ara gün azalt yoksa ekle (her zaman denenebilir)
        if not any(a['aksiyon'] == 'ara_gun_azalt' for a in aksiyonlar):
            aksiyonlar.insert(0, {
                'aksiyon': 'ara_gun_azalt',
                'puan': 60,
                'neden': 'Ara gun azaltma her zaman denenebilir',
                'detay': {}
            })

        # tum_soft_kaldir yoksa ekle
        if not any(a['aksiyon'] == 'tum_soft_kaldir' for a in aksiyonlar):
            aksiyonlar.append({
                'aksiyon': 'tum_soft_kaldir',
                'puan': 30,
                'neden': 'Tum soft kisitlari kaldirarak dene',
                'detay': {}
            })

        # Puana göre sırala (yüksek puan = önce dene)
        aksiyonlar.sort(key=lambda a: a['puan'], reverse=True)

        # Öncelik numarası ekle
        for i, a in enumerate(aksiyonlar):
            a['oncelik'] = i + 1

        return aksiyonlar

    def _hesapla_kalite_skoru(self, kisi_sayac: Dict, atamalar: List[Dict],
                              toplam_atama: int, toplam_slot: int) -> Dict:
        """Çözüm kalitesi metrikleri hesapla"""
        nobet_sayilari = [k['toplam'] for k in kisi_sayac.values()]
        ortalama = sum(nobet_sayilari) / len(nobet_sayilari) if nobet_sayilari else 0
        max_nobet = max(nobet_sayilari) if nobet_sayilari else 0
        min_nobet = min(nobet_sayilari) if nobet_sayilari else 0

        # 1. Denge puanı: max-min farkının ortalamaya oranı (düşük = iyi)
        denge_puani = round(
            (max_nobet - min_nobet) / ortalama * 100, 1
        ) if ortalama > 0 else 0

        # 2. Saat adaleti: saat dağılımının standart sapması
        saat_listesi = []
        for pid, sayac in kisi_sayac.items():
            toplam_saat = sum(
                sayac['tipler'].get(tip, 0) * self.saat[tip]
                for tip in GUN_TIPLERI
            )
            saat_listesi.append(toplam_saat)
        ortalama_saat = sum(saat_listesi) / len(saat_listesi) if saat_listesi else 0
        saat_varyans = sum((s - ortalama_saat) ** 2 for s in saat_listesi) / len(saat_listesi) if saat_listesi else 0
        saat_std = math.sqrt(saat_varyans)
        saat_adaleti = round(
            saat_std / ortalama_saat * 100, 1
        ) if ortalama_saat > 0 else 0

        # 3. Homojenlik: nöbet aralıklarının standart sapması
        aralik_listesi = []
        for pid, sayac in kisi_sayac.items():
            kisi_gunleri = sorted(
                a['gun'] for a in atamalar if a['personel_id'] == pid
            )
            if len(kisi_gunleri) >= 2:
                araliklar = [kisi_gunleri[i+1] - kisi_gunleri[i]
                             for i in range(len(kisi_gunleri) - 1)]
                aralik_listesi.extend(araliklar)
        if aralik_listesi:
            aralik_ort = sum(aralik_listesi) / len(aralik_listesi)
            aralik_var = sum((a - aralik_ort) ** 2 for a in aralik_listesi) / len(aralik_listesi)
            homojenlik = round(math.sqrt(aralik_var), 2)
        else:
            homojenlik = 0

        # 4. Doluluk yüzdesi
        doluluk = round(100 * toplam_atama / toplam_slot, 1) if toplam_slot > 0 else 0

        # 5. Hedef uyumu: hedeften sapma yüzdesi
        hedef_sapmalar = []
        for p in self.personel_listesi:
            hedef = self.hedefler.get(p.id, {})
            hedef_toplam = hedef.get('hedef_toplam', 0)
            gerceklesen = kisi_sayac.get(p.id, {}).get('toplam', 0)
            if hedef_toplam > 0:
                sapma = abs(gerceklesen - hedef_toplam) / hedef_toplam
                hedef_sapmalar.append(sapma)
        kural_uyumu = round(
            (1 - sum(hedef_sapmalar) / len(hedef_sapmalar)) * 100, 1
        ) if hedef_sapmalar else 100

        return {
            'denge_puani': denge_puani,
            'saat_adaleti': saat_adaleti,
            'homojenlik': homojenlik,
            'doluluk': doluluk,
            'kural_uyumu': kural_uyumu
        }

    def _manual_conflict_result(self, baslangic: float, manual_conflicts: List[Dict]) -> SolverSonuc:
        sure_ms = int((time.time() - baslangic) * 1000)
        preview = manual_conflicts[:50]
        return SolverSonuc(
            basarili=False,
            atamalar=[],
            istatistikler={
                'status': 'MANUAL_CONFLICT',
                'manual_conflict_count': len(manual_conflicts),
                'manual_conflicts': preview,
                'ara_gun': self.ara_gun,
                'ara_gun_1_dene': False,
                'kisitlama_istisna_debug': self.kisitlama_istisna_debug,
                'feasibility_debug': self._build_feasibility_diagnostics(limit_preview=40)
            },
            sure_ms=sure_ms,
            mesaj=f"Manuel atamalarda hard kisit cakismasi var ({len(manual_conflicts)} adet)"
        )


    def _hedef_ipuclarini_ekle(self, model, x):
        """Önizlemenin gün/rol çözümünü CP-SAT başlangıç önerisine çevir."""
        if not self._plan_aktif_mi():
            return
        iskelet = self.plan_kontrati.get('gun_iskeleti') or {}
        ipuclari = iskelet.get('hedef_ipuclari')
        if not isinstance(ipuclari, dict) or not ipuclari:
            return

        # Aynı rolün birden fazla sütunu olabilir. Önce manuel hücreleri
        # ayır, kalan üyeleri farklı sütunlara yönlendir.
        sabit = {
            (find_matching_id(a.personel_id, self.personeller.keys()), a.gun): a.slot_idx
            for a in self.manuel_atamalar
        }
        dolu = {(gun, slot) for (_, gun), slot in sabit.items()}
        sifir = model.NewConstant(0).Index()
        for pid in self.personeller:
            gunler = ipuclari.get(str(pid))
            if not isinstance(gunler, dict) or len(gunler) != self.hedefler.get(pid, {}).get('hedef_toplam'):
                continue
            for gun in range(1, self.gun_sayisi + 1):
                slot = sabit.get((pid, gun))
                if slot is None and str(gun) in gunler:
                    rol = gorev_rol_adi(gunler[str(gun)])
                    adaylar = self.role_slots.get(rol, [])
                    slot = next((s for s in adaylar if (gun, s) not in dolu
                                 and x[pid, gun, s].Index() != sifir), None)
                    if slot is None:
                        continue  # Rol bilinmiyorsa bu günün seçimini çözücüye bırak.
                    dolu.add((gun, slot))
                for s in range(self.slot_sayisi):
                    degisken = x[pid, gun, s]
                    # Elenen tüm değişkenler aynı sabit 0'ı paylaşır.
                    # Aynı değişkene ikinci kez AddHint, MODEL_INVALID üretir.
                    if degisken.Index() != sifir:
                        model.AddHint(degisken, int(s == slot))

    def _build_model(self, cp: Any, collect_unsat_core: bool = False) -> _SolveContext:
        model = cp.CpModel()
        unsat_registry = _UnsatCoreRegistry(model) if collect_unsat_core else None

        def hard_add(constraint, group: str, action: str, label: str, detail: Dict = None):
            if unsat_registry is not None:
                return unsat_registry.enforce(constraint, group, action, label, detail)
            return constraint

        # Pre-compute impossible slot assignments for each person
        exclusive_roles = self._exclusive_roles_without_pool()
        birlikte_uye_ids = self._birlikte_uye_ids()

        # Pre-compute: hedef toplam 0 olan kişiler hiçbir yere atanamaz
        sifir_hedef_ids = set()
        for p in self.personel_listesi:
            hedef = self.hedefler.get(p.id, {})
            if hedef.get('hedef_toplam', 0) == 0:
                sifir_hedef_ids.add(p.id)

        x = {}
        eliminated_vars = 0
        for p in self.personel_listesi:
            for g in range(1, self.gun_sayisi + 1):
                for s in range(self.slot_sayisi):
                    has_manual_mazeret_override = (p.id, g, s) in self.manual_mazeret_override_slots

                    if p.id in sifir_hedef_ids:
                        x[p.id, g, s] = model.NewConstant(0)
                        eliminated_vars += 1
                        continue

                    if g in p.mazeret_gunleri and not has_manual_mazeret_override:
                        x[p.id, g, s] = model.NewConstant(0)
                        eliminated_vars += 1
                        continue

                    # Role-based elimination: impossible by role constraints
                    if not self._person_can_take_slot_on_day(p.id, s, g, exclusive_roles, birlikte_uye_ids):
                        x[p.id, g, s] = model.NewConstant(0)
                        eliminated_vars += 1
                    else:
                        x[p.id, g, s] = model.NewBoolVar(f'x_{p.id}_{g}_{s}')

        if not collect_unsat_core:
            self._hedef_ipuclarini_ekle(model, x)

        # H1. Her slot EN FAZLA 1 kişi olsun, boş kalırsa ceza (SOFT)
        bos_slotlar = []
        for g in range(1, self.gun_sayisi + 1):
            for s in range(self.slot_sayisi):
                atama_toplami = sum(x[p.id, g, s] for p in self.personel_listesi)
                model.Add(atama_toplami <= 1)  # 1'den fazla olamaz
                
                # Boş kalırsa ceza
                bos_mu = model.NewBoolVar(f'bos_{g}_{s}')
                model.Add(atama_toplami == 0).OnlyEnforceIf(bos_mu)
                model.Add(atama_toplami == 1).OnlyEnforceIf(bos_mu.Not())
                bos_slotlar.append(bos_mu)
        
        # H2. Mazeret — eliminasyonda zaten 0'a sabitlendi, ek constraint gereksiz
        # (Değişken eliminasyonu aşamasında mazeret günleri NewConstant(0) yapıldı)
        
        # H3. Ayni gun tek slot
        kisi_gun_atama = {}
        for p in self.personel_listesi:
            for g in range(1, self.gun_sayisi + 1):
                kisi_gun_atama[p.id, g] = sum(x[p.id, g, s] for s in range(self.slot_sayisi))
                model.Add(kisi_gun_atama[p.id, g] <= 1)
        for sinir in kvc_gunluk_sinirlari(self.kvc_uyeleri, range(1, self.gun_sayisi + 1), kisi_gun_atama):
            hard_add(model.Add(sinir), 'H3_KVC_GUNLUK_SINIR', 'kvc_atamalarini_incele',
                     f'Aynı gün KVC ekibinden en fazla {KVC_GUNLUK_SINIR} kişi')

        # Kişi-görev-gün tipi dağılımı. Hedef hesaplama aşamasında kullanılan
        # sınırın final çizelge modelinde de hard olarak uygulanması gerekir.
        # Aksi halde kişi hedefi doğru görünürken görev fiziksel olarak yanlış
        # WE/WD günlerine kayabilir.
        for p in self.personel_listesi:
            dagilimlar = getattr(p, 'gorev_gun_tipi_dagilimlari', None) or {}
            for raw_role, dagilim in dagilimlar.items():
                role = self._normalize_role_name(raw_role)
                if not isinstance(dagilim, dict):
                    continue
                role_slots = [
                    s for s in range(self.slot_sayisi)
                    if self._normalize_role_name(self._role_name_by_slot(s)) == role
                ]
                if not role_slots:
                    continue
                for tip, raw_limit in dagilim.items():
                    if tip not in GUN_TIPLERI:
                        continue
                    try:
                        limit = max(0, int(raw_limit or 0))
                    except (TypeError, ValueError):
                        limit = 0
                    role_tip_assignments = [
                        x[p.id, g, s]
                        for g in range(1, self.gun_sayisi + 1)
                        if self.gun_tipleri.get(g) == tip
                        for s in role_slots
                    ]
                    hard_add(
                        model.Add(sum(role_tip_assignments) <= limit),
                        'H7_GOREV_GUN_TIPI_DAGILIMI',
                        'gorev_gun_tipi_dagilimini_incele',
                        'Kişi görev gün tipi kotası',
                        {'personel_id': p.id, 'gorev': role, 'gun_tipi': tip, 'limit': limit},
                    )
        
        # H4. Ara gun - Herkes icin minimum ara gun (HARD)
        # Temel kural: En az 1 gun ara (ayni gun veya ardisik gun olmaz)
        for p in self.personel_listesi:
            if p.id in sifir_hedef_ids:
                continue  # Hedefi 0 olan kisiler zaten eliminate edildi
            for g1 in range(1, self.gun_sayisi + 1):
                if g1 in p.mazeret_gunleri and (p.id, g1) not in self.manual_mazeret_override_days:
                    continue  # Mazeret gunu zaten 0, constraint gereksiz
                for g2 in range(g1 + 1, min(g1 + self.ara_gun + 1, self.gun_sayisi + 1)):
                    if g2 in p.mazeret_gunleri and (p.id, g2) not in self.manual_mazeret_override_days:
                        continue  # Mazeret gunu zaten 0, constraint gereksiz
                    if (p.id, g1, g2) not in self.aragun_istisna_set:
                        hard_add(
                            model.Add(
                                sum(x[p.id, g1, s] for s in range(self.slot_sayisi)) +
                                sum(x[p.id, g2, s] for s in range(self.slot_sayisi)) <= 1
                            ),
                            'H4_ARA_GUN',
                            'ara_gun_azalt',
                            'Minimum ara gun kisiti',
                        )

        # H5. Ayri tutma
        soft_ayri_cakismalari = []
        for kural in self.kurallar:
            if kural.tur == 'ayri':
                politika = str(
                    getattr(kural, 'politika', 'kullanici_onayli')
                ).strip().lower()
                soft_politika = (
                    politika == 'soft'
                    and not bool(getattr(kural, 'asla_gevsetme', False))
                )
                # Normalize edilmiş ID eşleştirme
                valid_ids = []
                for pid in kural.kisiler:
                    matched_id = find_matching_id(pid, self.personeller.keys())
                    if matched_id is not None:
                        valid_ids.append(matched_id)
                
                if len(valid_ids) >= 2:
                    for g in range(1, self.gun_sayisi + 1):
                        for i, p1_id in enumerate(valid_ids):
                            for p2_id in valid_ids[i+1:]:
                                toplamlar = []
                                for bina_id, slot_list in self.ayri_gruplari:
                                    toplam = sum(x[p1_id, g, s] + x[p2_id, g, s] for s in slot_list)
                                    if soft_politika:
                                        toplamlar.append(toplam)
                                    else:
                                        hard_add(
                                            model.Add(toplam <= 1),
                                            'H5_AYRI_TUTMA',
                                            'ayri_kuralini_incele',
                                            'Aynı görev grubunda ayrı tutulacak personeller',
                                            {'bina_id': bina_id},
                                        )
                                if toplamlar:
                                    soft_ayri_cakismalari.append(toplamlar)
        
        # H6. Manuel atamalar
        for m in self.manuel_atamalar:
            matched_pid = find_matching_id(m.personel_id, self.personeller.keys())
            if matched_pid is not None and 0 <= m.slot_idx < self.slot_sayisi:
                if 1 <= m.gun <= self.gun_sayisi:
                    hard_add(
                        model.Add(x[matched_pid, m.gun, m.slot_idx] == 1),
                        'H6_MANUEL_ATAMA',
                        'manuel_kontrol',
                        'Manuel atamalar',
                    )
        
        # H7 ve H8 için tanı ve aday eleme ile aynı kuralları uygula.
        for p in self.personel_listesi:
            yetkili_roller = self._yetkili_roller(p)
            for role, slotlar in self.role_slots.items():
                exclusive_uygun = self._exclusive_goreve_uygun(
                    p, role, exclusive_roles, yetkili_roller
                )
                if not p.kisitli_gorev and exclusive_uygun:
                    continue
                for g in range(1, self.gun_sayisi + 1):
                    kisitli_uygun = self._kisitli_goreve_uygun(p, role, g)
                    if kisitli_uygun and exclusive_uygun:
                        continue
                    for s in slotlar:
                        hard_add(
                            model.Add(x[p.id, g, s] == 0),
                            'H7_KISITLI_GOREV' if not kisitli_uygun else 'H8_EXCLUSIVE_GOREV',
                            'gorev_kisitlamasi_kontrol' if not kisitli_uygun else 'exclusive_gevset',
                            'Kısıtlı görev' if not kisitli_uygun else 'Kapalı görev',
                        )

        # H9. Birlikte kurali: soft olmayan gruplar ayni gun ve ayni gorev
        # ailesinde calisir. Yalniz kullanici_onayli kurallar acik istisna kabul eder.
        for kural_idx, kural in enumerate(self.kurallar):
            politika = str(getattr(kural, 'politika', 'kullanici_onayli')).strip().lower()
            asla_gevsetme = bool(getattr(kural, 'asla_gevsetme', False))
            if kural.tur != 'birlikte' or (politika == 'soft' and not asla_gevsetme):
                continue
            istisna_izinli = (
                politika == 'kullanici_onayli'
                and not asla_gevsetme
            )
            valid_ids = self._birlikte_gecerli_ids(kural)
            for i, p1_id in enumerate(valid_ids):
                for p2_id in valid_ids[i + 1:]:
                    for g in range(1, self.gun_sayisi + 1):
                        if istisna_izinli and (
                            (p1_id, g) in self.birlikte_istisna_set
                            or (p2_id, g) in self.birlikte_istisna_set
                        ):
                            continue
                        hard_add(
                            model.Add(kisi_gun_atama[p1_id, g] == kisi_gun_atama[p2_id, g]),
                            f'H9_BIRLIKTE_GUN_{kural_idx}',
                            'birlikte_istisnasi_oner',
                            'Birlikte grubu ayni gun calismali',
                            {'personel_ids': [p1_id, p2_id], 'gun': g},
                        )
                        for family_key, slot_list in self.birlikte_family_slots.items():
                            hard_add(
                                model.Add(
                                    sum(x[p1_id, g, s] for s in slot_list)
                                    == sum(x[p2_id, g, s] for s in slot_list)
                                ),
                                f'H9_BIRLIKTE_AILE_{kural_idx}',
                                'birlikte_istisnasi_oner',
                                'Birlikte grubu ayni gorev ailesinde calismali',
                                {
                                    'personel_ids': [p1_id, p2_id],
                                    'gun': g,
                                    'gorev_ailesi': family_key,
                                },
                            )

        # H10. Non-exclusive görev havuzu varsa sadece o havuzdan seçim yap
        for role, allowed_ids in self.gorev_havuzlari.items():
            role_slotlari = self.role_slots.get(role, [])
            if not role_slotlari:
                continue
            for p in self.personel_listesi:
                if p.id in allowed_ids:
                    continue
                for g in range(1, self.gun_sayisi + 1):
                    for s in role_slotlari:
                        hard_add(
                            model.Add(x[p.id, g, s] == 0),
                            'H10_GOREV_HAVUZU',
                            'exclusive_gevset',
                            'Gorev havuzu disindaki personel atanamaz',
                        )

        # H10b. Kişi-gün iskeleti — ön planlı günlere sadakat
        if self._gun_iskeleti_hard_mi():
            planlanan_gunler_map = self._planlanan_gunler_map()
            uygulanabilir_ids = self._gun_iskeleti_uygulanabilir_ids()
            gun_tol = self._gun_iskeleti_toleransi()
            for p in self.personel_listesi:
                if p.id not in uygulanabilir_ids:
                    continue
                planlanan_gunler = sorted(planlanan_gunler_map.get(p.id, set()))
                if not planlanan_gunler:
                    continue
                hedef = self.hedefler.get(p.id, {})
                hedef_toplam = int(hedef.get('hedef_toplam', len(planlanan_gunler)) or 0)
                planlanan_hesap = sum(kisi_gun_atama[p.id, g] for g in planlanan_gunler)
                alt_sinir = max(0, min(len(planlanan_gunler), hedef_toplam) - gun_tol)
                hard_add(
                    model.Add(planlanan_hesap >= alt_sinir),
                    'PLAN_GUN_ISKELETI',
                    'plan_gevset',
                    'Gun iskeleti hard alt siniri',
                )
        
        # SOFT CONSTRAINTS
        penalties = []

        WEIGHT_AYRI_SOFT = 2000
        for idx, toplamlar in enumerate(soft_ayri_cakismalari):
            # İki grupta da bulunan bir görev aynı çift için iki ceza üretmesin.
            cakisiyor = model.NewBoolVar(f'ayri_soft_cakisma_{idx}')
            model.AddMaxEquality(cakisiyor, [0] + [toplam - 1 for toplam in toplamlar])
            penalties.append(cakisiyor * WEIGHT_AYRI_SOFT)

        # S0. Boş slot cezası (çok büyük - boş bırakmamaya çalışsın)
        WEIGHT_BOS_SLOT = 100000
        for bos_mu in bos_slotlar:
            penalties.append(bos_mu * WEIGHT_BOS_SLOT)

        # S0b. Gün iskeleti sadakati
        if self._gun_iskeleti_aktif_mi():
            planlanan_gunler_map = self._planlanan_gunler_map()
            uygulanabilir_ids = self._gun_iskeleti_uygulanabilir_ids()
            gun_tol = self._gun_iskeleti_toleransi()
            gun_iskeleti_agirligi = self._gun_iskeleti_agirligi()
            for p in self.personel_listesi:
                if p.id not in uygulanabilir_ids:
                    continue
                planlanan_gunler = sorted(planlanan_gunler_map.get(p.id, set()))
                if not planlanan_gunler:
                    continue
                hedef = self.hedefler.get(p.id, {})
                hedef_toplam = int(hedef.get('hedef_toplam', len(planlanan_gunler)) or 0)
                planlanan_hesap = sum(kisi_gun_atama[p.id, g] for g in planlanan_gunler)
                planlanan_hedef = min(len(planlanan_gunler), hedef_toplam)
                eksik_plan = model.NewIntVar(0, planlanan_hedef, f'gun_iskeleti_eksik_{p.id}')
                model.Add(eksik_plan >= planlanan_hedef - planlanan_hesap)
                penalties.append(eksik_plan * gun_iskeleti_agirligi)

        # S0c. Rol iskeleti sadakati — planlanan role uygun slot'a atama tercih edilir
        WEIGHT_ROL_ISKELET = WEIGHT_GUN_TIPI // 3  # ~165, düşük soft ceza
        if self._gun_iskeleti_aktif_mi():
            rol_gunleri_map = self._planlanan_rol_gunleri_map()
            uygulanabilir_ids = self._gun_iskeleti_uygulanabilir_ids()
            for p in self.personel_listesi:
                if p.id not in uygulanabilir_ids:
                    continue
                kisi_rol_gunleri = rol_gunleri_map.get(p.id, {})
                if not kisi_rol_gunleri:
                    continue
                for gun, planlanan_rol in kisi_rol_gunleri.items():
                    if gun < 1 or gun > self.gun_sayisi:
                        continue
                    planlanan_slotlar = self.role_slots.get(planlanan_rol, [])
                    if not planlanan_slotlar:
                        continue
                    # Planlanan role uygun slot'lara atanmışsa 0 ceza,
                    # farklı slot'a atanmışsa düşük ceza
                    farkli_slot_atama = sum(
                        x[p.id, gun, s]
                        for s in range(self.slot_sayisi)
                        if s not in planlanan_slotlar
                    )
                    if isinstance(farkli_slot_atama, int) and farkli_slot_atama == 0:
                        continue
                    sapma = model.NewIntVar(0, self.slot_sayisi, f'rol_iskelet_sapma_{p.id}_{gun}')
                    model.Add(sapma >= farkli_slot_atama)
                    penalties.append(sapma * WEIGHT_ROL_ISKELET)

        plan_penalty_multiplier = self._plan_penalty_multiplier()
        plan_gun_tipi_tol = self._plan_gun_tipi_toleransi()
        plan_gorev_tol = self._plan_gorev_kota_toleransi()
        
        # S1. Görev kotaları ve kişiye göre aylık görev dengesi
        gorev_yukleri = []
        for p in self.personel_listesi:
            hedef = self.hedefler.get(p.id, {})
            gorev_kotalari = hedef.get('gorev_kotalari', {})
            rol_sayilari = {}
            for role, slot_list in self.role_slots.items():
                role_atama = sum(x[p.id, g, s] for g in range(1, self.gun_sayisi + 1) for s in slot_list)
                adil_slotlar = [s for s in slot_list if self.gorevler[s].adalet_hesabina_dahil]
                if adil_slotlar:
                    rol_sayilari[role] = role_atama if len(adil_slotlar) == len(slot_list) else sum(
                        x[p.id, g, s] for g in range(1, self.gun_sayisi + 1) for s in adil_slotlar
                    )
                # Kapasite, kısmi çözüm ve plan toleransları dahil tüm yollarda
                # aynı görevin bütün sütunlarını ve manuel atamalarını say.
                if role in p.yedek_sinirlari:
                    alt, ust = p.yedek_sinirlari[role]
                    hard_add(
                        model.AddLinearConstraint(role_atama, alt, ust),
                        f'YEDEK_NOBET_SAYISI:{p.id}:{role}', 'yedek_sinirlarini_incele',
                        f'{p.ad} için {role} yedek nöbet sınırı',
                        {'personel_id': p.id, 'personel_ad': p.ad, 'gorev': role, 'alt': alt, 'ust': ust},
                    )
                if role not in gorev_kotalari:
                    continue

                kota = gorev_kotalari.get(role, 0)
                if self._plan_aktif_mi():
                    ust_sinir = kota if kota <= 0 else kota + plan_gorev_tol
                    hard_add(
                        model.Add(role_atama <= ust_sinir),
                        'S1_GOREV_KOTA_PLAN',
                        'plan_gevset',
                        'Plan gorev kotasi ust siniri',
                    )
                    if kota > 0:
                        hard_add(
                            model.Add(role_atama >= max(0, kota - plan_gorev_tol)),
                            'S1_GOREV_KOTA_PLAN',
                            'plan_gevset',
                            'Plan gorev kotasi alt siniri',
                        )
                elif kota > 0:
                    hard_add(
                        model.Add(role_atama <= kota),
                        'S1_GOREV_KOTA',
                        'gorev_kota_kontrol',
                        'Gorev kotasi ust siniri',
                    )

                eksik = model.NewIntVar(0, self.gun_sayisi * len(slot_list), f'role_eksik_{p.id}_{role}')
                model.Add(eksik >= kota - role_atama)
                slot_agirlik = self.slot_agirliklari.get(role, 1)
                penalties.append(eksik * WEIGHT_GOREV_KOTA * slot_agirlik * plan_penalty_multiplier)
            if self.kurum_profili == 'genel' and not p.esitlemeden_muaf:
                gorev_yukleri.extend(gorev_yuku_cezasi(model, p.id, rol_sayilari, self.gun_sayisi))
        if gorev_yukleri:
            penalties.append(sum(gorev_yukleri) * WEIGHT_GOREV_KOTA)
        
        # S2. Gun tipi kotalari
        for p in self.personel_listesi:
            hedef = self.hedefler.get(p.id, {})
            hedef_tipler = hedef.get('hedef_tipler', {})
            kapasite_kilitli = bool(hedef.get('kapasite_kilitli_hedef', False))
            kilitli_tipler = hedef.get('kilitli_hedef_tipler', {}) or {}
            for tip in GUN_TIPLERI:
                tip_hedef = hedef_tipler.get(tip, 0)
                tip_gunleri = self.gunler_by_tip.get(tip, [])
                tip_atama = sum(
                    x[p.id, g, s]
                    for g in tip_gunleri
                    for s in range(self.slot_sayisi)
                )
                if kapasite_kilitli:
                    kilitli_deger = int(kilitli_tipler.get(tip, 0) or 0)
                    hard_add(
                        model.Add(tip_atama == kilitli_deger),
                        f'KAPASITE_KILITLI_HEDEF_TIP:{p.id}:{tip}',
                        'kilitli_hedefi_incele',
                        'Kullanici kilitli gun-tipi hedefi',
                        {
                            'personel_id': p.id,
                            'personel_ad': p.ad,
                            'gun_tipi': tip,
                            'kilitli_hedef': kilitli_deger,
                        },
                    )
                if tip_gunleri:
                    if self._plan_aktif_mi():
                        hard_add(
                            model.Add(tip_atama <= tip_hedef + plan_gun_tipi_tol),
                            'S2_GUN_TIPI_PLAN',
                            'plan_gevset',
                            'Plan gun tipi kotasi ust siniri',
                        )
                        hard_add(
                            model.Add(tip_atama >= max(0, tip_hedef - plan_gun_tipi_tol)),
                            'S2_GUN_TIPI_PLAN',
                            'plan_gevset',
                            'Plan gun tipi kotasi alt siniri',
                        )
                    fazla = model.NewIntVar(0, len(tip_gunleri) * self.slot_sayisi, f'tip_fazla_{p.id}_{tip}')
                    eksik = model.NewIntVar(0, len(tip_gunleri) * self.slot_sayisi, f'tip_eksik_{p.id}_{tip}')
                    model.Add(tip_atama - tip_hedef == fazla - eksik)
                    penalties.append(fazla * WEIGHT_GUN_TIPI * plan_penalty_multiplier)
                    penalties.append(eksik * WEIGHT_GUN_TIPI * plan_penalty_multiplier)

        # S2b. Esdeger gun tipi gecisi — asil tip doluysa esdeger tipe kayabilir
        # Esdeger grup toplami (asil + esdeger) hedef toplamini karsilasin.
        # Ceza: asil tipte kalmak 0 ceza, esdeger tipe gecmek dusuk ceza.
        WEIGHT_ESDEGER_GECIS = WEIGHT_GUN_TIPI // 4  # Esdeger gecis cezasi dusuk
        esdeger_isle = set()
        for p in self.personel_listesi:
            hedef = self.hedefler.get(p.id, {})
            hedef_tipler = hedef.get('hedef_tipler', {})
            for tip in GUN_TIPLERI:
                tip_hedef = hedef_tipler.get(tip, 0)
                if tip_hedef <= 0:
                    continue
                esdegerler = self.esdeger_tipler[tip]
                if not esdegerler:
                    continue
                # Tekrar islemeyi onle (hici<->prs gibi ciftler)
                pair_key = (p.id, tuple(sorted([tip] + esdegerler)))
                if pair_key in esdeger_isle:
                    continue
                esdeger_isle.add(pair_key)

                # Asil tip + esdeger tiplerin toplam atamasi
                tum_gunler = list(self.gunler_by_tip.get(tip, []))
                for es_tip in esdegerler:
                    tum_gunler.extend(self.gunler_by_tip.get(es_tip, []))
                if not tum_gunler:
                    continue

                # Grup toplam hedefi
                grup_hedef = tip_hedef
                for es_tip in esdegerler:
                    grup_hedef += hedef_tipler.get(es_tip, 0)

                grup_atama = sum(x[p.id, g, s] for g in tum_gunler for s in range(self.slot_sayisi))
                grup_eksik = model.NewIntVar(0, self.gun_sayisi, f'esdeger_eksik_{p.id}_{tip}')
                model.Add(grup_eksik >= grup_hedef - grup_atama)
                # Esdeger grup toplami hedefi karsilamiyorsa ceza
                penalties.append(grup_eksik * WEIGHT_ESDEGER_GECIS * plan_penalty_multiplier)

                # Asil tipten esdeger tipe kayan miktar icin dusuk ek ceza
                asil_gunler = self.gunler_by_tip.get(tip, [])
                if asil_gunler:
                    asil_atama = sum(x[p.id, g, s] for g in asil_gunler for s in range(self.slot_sayisi))
                    kayma = model.NewIntVar(0, self.gun_sayisi, f'esdeger_kayma_{p.id}_{tip}')
                    model.Add(kayma >= tip_hedef - asil_atama)
                    # Kayma olursa cok dusuk ceza — tercih asil tipte kalmak
                    penalties.append(kayma * (WEIGHT_ESDEGER_GECIS // 2))
        
        # S3. Toplam hedef ? yetkili planda hard esitlik + SOFT eksik cezasi
        for p in self.personel_listesi:
            hedef = self.hedefler.get(p.id, {})
            # Varsayilan 0 (eleme asamasi 1066 ile ayni). Onceden burada 3 vardi;
            # hedefi eksik kisi elenip 0'a sabitlenirken S3 onu 3 sayiyor,
            # plan-hard modda model.Add(0 == 3) => dogrudan INFEASIBLE uretiyordu.
            hedef_toplam = hedef.get('hedef_toplam', 0)
            toplam_atama = sum(x[p.id, g, s] for g in range(1, self.gun_sayisi + 1) for s in range(self.slot_sayisi))
            # Ön kontrol, kısmi çözüm ve toleranslı denemelerde de kullanıcının
            # aylık sınırını koru. Tipler ve tarihler serbestçe seçilebilir.
            if p.kisit_nobet_sayisi:
                alt, ust = p.kisit_nobet_sayisi
                hard_add(
                    model.AddLinearConstraint(toplam_atama, alt, ust),
                    f'KISIT_NOBET_SAYISI:{p.id}', 'kisit_nobet_sayisini_incele',
                    'Kişi görev kısıtlamasındaki aylık nöbet sayısı',
                    {'personel_id': p.id, 'personel_ad': p.ad, 'alt': alt, 'ust': ust},
                )
            if hedef.get('kapasite_kilitli_hedef', False):
                kilitli_toplam = int(hedef.get('kilitli_hedef_toplam', 0) or 0)
                hard_add(
                    model.Add(toplam_atama == kilitli_toplam),
                    f'KAPASITE_KILITLI_HEDEF_TOPLAM:{p.id}',
                    'kilitli_hedefi_incele',
                    'Kullanici kilitli toplam hedefi',
                    {
                        'personel_id': p.id,
                        'personel_ad': p.ad,
                        'kilitli_hedef_toplam': kilitli_toplam,
                    },
                )
                # ``hedef_toplam`` kapasite/max_nobet üst sınırıdır. Kilit bu
                # sınırı aşıyorsa modelin bunu açıkça çelişki sayması gerekir.
                hard_add(
                    model.Add(toplam_atama <= hedef_toplam),
                    'S3_TOPLAM_HEDEF',
                    'hedef_kontrol',
                    'Toplam hedef ust siniri',
                )
            elif self._plan_toplam_hard_mi():
                hard_add(
                    model.Add(toplam_atama == hedef_toplam),
                    'S3_TOPLAM_HEDEF_PLAN',
                    'plan_gevset',
                    'Plan toplam hedef hard esitligi',
                )
            else:
                hard_add(
                    model.Add(toplam_atama <= hedef_toplam),
                    'S3_TOPLAM_HEDEF',
                    'hedef_kontrol',
                    'Toplam hedef ust siniri',
                )
            eksik = model.NewIntVar(0, self.gun_sayisi, f'toplam_eksik_{p.id}')
            model.Add(eksik >= hedef_toplam - toplam_atama)
            penalties.append(eksik * WEIGHT_TOPLAM * plan_penalty_multiplier)

        # S4. Bir grup ve gün için yalnız tüm üyelerin aynı ailedeki
        # farklı slotlara atanması başarıdır. H1 ve H3 nedeniyle bir günde
        # aynı grup için en fazla bir aile eşleşebilir. Kısmi çiftler puan almaz.
        birlikte_gunleri = []
        oncelikli_gruplar, otomatik_gruplar = [], []
        for idx, kural in enumerate(self.kurallar):
            if (kural.tur != 'birlikte' or str(kural.politika).strip().lower() != 'soft'
                    or kural.asla_gevsetme):
                continue
            grup = self._birlikte_gecerli_ids(kural)
            if len(grup) < 2:
                continue
            hedef = min(self._birlikte_hedef_toplamlari(grup))
            if hedef <= 0:
                continue
            eslesmeler = []
            for gun in range(1, self.gun_sayisi + 1):
                if any((pid, gun) in self.birlikte_istisna_set for pid in grup):
                    continue
                for aile, slotlar in enumerate(self.birlikte_family_slots.values()):
                    if len(slotlar) < len(grup):
                        continue
                    eslesme = model.NewBoolVar(f'birlikte_grup_aile_{idx}_{gun}_{aile}')
                    uyeler = [sum(x[pid, gun, s] for s in slotlar) for pid in grup]
                    for uye in uyeler:
                        model.Add(eslesme <= uye)
                    model.Add(eslesme >= sum(uyeler) - len(grup) + 1)
                    eslesmeler.append(eslesme)
            if eslesmeler:
                birlikte_gunleri.extend(eslesmeler)
                # S3'ten gelen geçerli üst sınır aramada da görünür olsun.
                if not collect_unsat_core:
                    model.Add(sum(eslesmeler) <= hedef)
                # Tek geçişli modda da aynı grup başarısı değerlendirilir.
                puan = kural.birlikte_puani(model, sum(eslesmeler), idx)
                if kural.hedef_gun_sayisi is not None:
                    oncelikli_gruplar.append(puan)
                else:
                    otomatik_gruplar.append(puan)
                penalties.append((min(hedef, kural.birlikte_hedefi(hedef)) - puan) * 6000)
        
        # S5. Homojen dağılım - Nöbetleri ay geneline yay (haftada ~1 nöbet hedefi)
        # Mazeretler izin veriyorsa yay, vermiyorsa sıkışık tutulabilir
        for p in self.personel_listesi:
            hedef = self.hedefler.get(p.id, {})
            hedef_toplam = hedef.get('hedef_toplam', 0)

            if hedef_toplam >= 2:
                # İdeal aralık hesapla: ay_gunu / hedef_nobet
                # Örn: 31 gün, 4 nöbet → ideal 7-8 gün arayla
                ideal_aralik = self.gun_sayisi // hedef_toplam

                # Ayı haftalara böl ve her haftada max 1 nöbet tercih et
                hafta_sayisi = (self.gun_sayisi + 6) // 7  # Yukarı yuvarla

                for hafta in range(hafta_sayisi):
                    hafta_baslangic = hafta * 7 + 1
                    hafta_bitis = min((hafta + 1) * 7, self.gun_sayisi)

                    if hafta_bitis >= hafta_baslangic:
                        hafta_gunleri = list(range(hafta_baslangic, hafta_bitis + 1))
                        # Bu haftadaki toplam nöbet sayısı
                        hafta_nobet = sum(
                            x[p.id, g, s]
                            for g in hafta_gunleri if g <= self.gun_sayisi
                            for s in range(self.slot_sayisi)
                        )
                        # Haftada 1'den fazla nöbet varsa ceza
                        fazla = model.NewIntVar(0, 7, f'hafta_fazla_{p.id}_{hafta}')
                        model.Add(fazla >= hafta_nobet - 1)
                        model.Add(fazla >= 0)
                        penalties.append(fazla * WEIGHT_HOMOJEN)

                # Max aralık penceresi (SOFT): nöbetler arasında çok uzun boşluk olmasın
                # max_aralik = ideal_aralik + tolerans
                tolerans = max(2, ideal_aralik // 2)
                max_aralik = ideal_aralik + tolerans
                # Sert üst sınır: ideal_aralik * 2'den büyük boşluklar için 5x ceza
                sert_ust_sinir = ideal_aralik * 2
                if max_aralik < self.gun_sayisi:
                    for baslangic in range(1, self.gun_sayisi - max_aralik + 1):
                        pencere_gunleri = list(range(baslangic, baslangic + max_aralik + 1))
                        pencere_nobet = sum(
                            x[p.id, g, s]
                            for g in pencere_gunleri if 1 <= g <= self.gun_sayisi
                            for s in range(self.slot_sayisi)
                        )
                        # Pencere içinde en az 1 nöbet olsun (SOFT)
                        bos_pencere = model.NewBoolVar(f'bos_pencere_{p.id}_{baslangic}')
                        model.Add(pencere_nobet == 0).OnlyEnforceIf(bos_pencere)
                        model.Add(pencere_nobet >= 1).OnlyEnforceIf(bos_pencere.Not())
                        penalties.append(bos_pencere * WEIGHT_HOMOJEN)

                # Kademeli ceza: sert_ust_sinir penceresi (büyük boşluklar için 5x)
                if sert_ust_sinir < self.gun_sayisi:
                    for baslangic in range(1, self.gun_sayisi - sert_ust_sinir + 1):
                        pencere_gunleri = list(range(baslangic, baslangic + sert_ust_sinir + 1))
                        pencere_nobet = sum(
                            x[p.id, g, s]
                            for g in pencere_gunleri if 1 <= g <= self.gun_sayisi
                            for s in range(self.slot_sayisi)
                        )
                        buyuk_bosluk = model.NewBoolVar(f'buyuk_bosluk_{p.id}_{baslangic}')
                        model.Add(pencere_nobet == 0).OnlyEnforceIf(buyuk_bosluk)
                        model.Add(pencere_nobet >= 1).OnlyEnforceIf(buyuk_bosluk.Not())
                        penalties.append(buyuk_bosluk * WEIGHT_HOMOJEN * 5)

        # S5b. Max ara gün (112 profili) — SABİT üst sınır, SOFT ceza.
        # ⚠️ KÖR-HARD DEĞİL: H4 (min ara gün, hard) ile makas kurup gevşetme
        # döngüsünü (yalnız ara_gun_azalt kolu) şaşırtmamak için her max_ara_gun
        # günlük pencerede >=1 nöbet TERCİH edilir. Soft olduğundan sağlanamasa
        # bile INFEASIBLE üretmez; yalnız yerleşimi ≤ max_ara_gun aralığa iter.
        if self.kurum_profili == "112" and self.max_ara_gun > 0 and self.max_ara_gun < self.gun_sayisi:
            W = self.max_ara_gun
            for p in self.personel_listesi:
                if self.hedefler.get(p.id, {}).get('hedef_toplam', 0) < 2:
                    continue  # tek/sıfır nöbetli kişide "iki nöbet arası" tanımsız
                for baslangic in range(1, self.gun_sayisi - W + 2):
                    pencere_nobet = sum(
                        x[p.id, g, s]
                        for g in range(baslangic, baslangic + W)
                        for s in range(self.slot_sayisi)
                    )
                    bos = model.NewBoolVar(f'max_ara_bos_{p.id}_{baslangic}')
                    model.Add(pencere_nobet == 0).OnlyEnforceIf(bos)
                    model.Add(pencere_nobet >= 1).OnlyEnforceIf(bos.Not())
                    penalties.append(bos * WEIGHT_MAX_ARA)

        # S5c. Yıllık izin öncesi/sonrası yerleşim (112 profili) — SOFT tercih.
        # Öncesi: izin başlangıcından 2 gün önce nöbet YAZMAMA tercihi (dinlenerek
        # izne girme). Sonrası: izin bitiminden sonraki ilk iş gününe nöbet YAZMA
        # tercihi (hafta sonu araya girse ilk iş günü, hafta içiyse hemen ertesi).
        # İkisi de soft; zorlamaz (o gün dolu/uygunsuzsa çizelge kırılmaz).
        if self.kurum_profili == "112":
            for p in self.personel_listesi:
                for blok in self._yillik_izin_bloklari(p):
                    izin_bas, izin_bit = blok[0], blok[-1]
                    # Öncesi 2 gün: o günlerde nöbet varsa ceza (boşluk tercihi).
                    for oncesi in (izin_bas - 1, izin_bas - 2):
                        if 1 <= oncesi <= self.gun_sayisi:
                            penalties.append(
                                sum(x[p.id, oncesi, s] for s in range(self.slot_sayisi))
                                * WEIGHT_IZIN_YERLESIM
                            )
                    # Sonrası ilk iş günü: nöbet YOKSA ceza (yazma tercihi).
                    sonraki = self._ilk_is_gunu_sonrasi(izin_bit)
                    if sonraki is not None:
                        atandi = sum(x[p.id, sonraki, s] for s in range(self.slot_sayisi))
                        yok = model.NewBoolVar(f'izin_sonrasi_yok_{p.id}_{sonraki}')
                        model.Add(atandi == 0).OnlyEnforceIf(yok)
                        model.Add(atandi >= 1).OnlyEnforceIf(yok.Not())
                        penalties.append(yok * WEIGHT_IZIN_YERLESIM)

        if not self._plan_aktif_mi():
            # S6. Yıllık dengeleme - Geçmiş ay eksiklerini bu ay tamamla
            # yillik_gerceklesen: {'hici': 10, 'cmt': 5, ...} şeklinde geçmiş ayların toplamı
            for p in self.personel_listesi:
                if hasattr(p, 'yillik_gerceklesen') and p.yillik_gerceklesen:
                    # Yıllık ortalamayı hesapla
                    yillik_toplam = sum(p.yillik_gerceklesen.values())
                    
                    # Tüm personelin yıllık ortalaması
                    tum_yillik = [sum(pp.yillik_gerceklesen.values()) 
                                  for pp in self.personel_listesi 
                                  if hasattr(pp, 'yillik_gerceklesen') and pp.yillik_gerceklesen]
                    
                    if tum_yillik:
                        ortalama = sum(tum_yillik) / len(tum_yillik)
                        fark = yillik_toplam - ortalama
                        
                        # Ortalamanın altındaysa daha fazla nöbet alsın
                        # Ortalamanın üstündeyse daha az nöbet alsın
                        if fark < -1:  # Ortalamadan 1+ eksik
                            # Bu kişiye daha fazla nöbet ver (eksik sayısı kadar bonus)
                            eksik_bonus = int(abs(fark))
                            toplam_atama = sum(x[p.id, g, s] for g in range(1, self.gun_sayisi + 1) for s in range(self.slot_sayisi))
                            hedef = self.hedefler.get(p.id, {})
                            hedef_toplam = hedef.get('hedef_toplam', 0)
                            # Hedefin altında kalırsa ceza (eksik olanı doldur)
                            eksik = model.NewIntVar(0, self.gun_sayisi, f'yillik_eksik_{p.id}')
                            model.Add(eksik >= hedef_toplam - toplam_atama)
                            penalties.append(eksik * WEIGHT_YILLIK * min(eksik_bonus, 3))
                        elif fark > 1:  # Ortalamadan 1+ fazla
                            # Bu kişiye daha az nöbet ver
                            fazla_ceza = int(fark)
                            toplam_atama = sum(x[p.id, g, s] for g in range(1, self.gun_sayisi + 1) for s in range(self.slot_sayisi))
                            hedef = self.hedefler.get(p.id, {})
                            hedef_toplam = hedef.get('hedef_toplam', 0)
                            # Hedefin üstüne çıkarsa ceza (fazla tutanı azalt)
                            fazla = model.NewIntVar(0, self.gun_sayisi, f'yillik_fazla_{p.id}')
                            model.Add(toplam_atama - hedef_toplam <= fazla)
                            penalties.append(fazla * WEIGHT_YILLIK * min(fazla_ceza, 3))

            # S6b. Özel görev yıllık dengeleme - Geçmiş görev dağılımını eşitle
            gecmis_gorev_olan = [p for p in self.personel_listesi
                                if hasattr(p, 'gecmis_gorevler') and p.gecmis_gorevler]
            if len(gecmis_gorev_olan) >= 2:
                # Tüm özel görev isimlerini topla
                tum_gorev_isimleri = set()
                for p in gecmis_gorev_olan:
                    tum_gorev_isimleri.update(p.gecmis_gorevler.keys())

                for gorev_adi in tum_gorev_isimleri:
                    # Bu görev için geçmişi olan personelleri bul
                    gecmis_list = [(p, p.gecmis_gorevler.get(gorev_adi, 0))
                                   for p in gecmis_gorev_olan
                                   if p.gecmis_gorevler.get(gorev_adi, 0) > 0 or
                                   p.gorev_kotalari.get(gorev_adi, 0) > 0]
                    if len(gecmis_list) < 2:
                        continue

                    ort = sum(g for _, g in gecmis_list) / len(gecmis_list)

                    # Görev slotlarını bul
                    gorev_slotlari = [s for s, g in enumerate(self.gorevler)
                                      if g.base_name == gorev_adi or g.ad == gorev_adi]
                    if not gorev_slotlari:
                        continue

                    for p, gecmis in gecmis_list:
                        fark = gecmis - ort
                        if abs(fark) <= 1:
                            continue

                        # Bu kişinin bu görevdeki atama sayısı
                        gorev_atama = sum(x[p.id, g, s]
                                          for g in range(1, self.gun_sayisi + 1)
                                          for s in gorev_slotlari)

                        if fark < -1:  # Ortalamadan eksik - daha fazla ata
                            eksik_bonus = min(int(abs(fark)), 3)
                            kota = p.gorev_kotalari.get(gorev_adi, 1)
                            eksik_var = model.NewIntVar(0, self.gun_sayisi, f'gorev_yillik_eksik_{p.id}_{gorev_adi}')
                            model.Add(kota - gorev_atama <= eksik_var)
                            penalties.append(eksik_var * WEIGHT_YILLIK * eksik_bonus)
                        elif fark > 1:  # Ortalamadan fazla - daha az ata
                            fazla_ceza = min(int(fark), 3)
                            kota = p.gorev_kotalari.get(gorev_adi, 1)
                            fazla_var = model.NewIntVar(0, self.gun_sayisi, f'gorev_yillik_fazla_{p.id}_{gorev_adi}')
                            model.Add(gorev_atama - kota <= fazla_var)
                            penalties.append(fazla_var * WEIGHT_YILLIK * fazla_ceza)

        # S7. Panik faktörü - Sıkışık kişilere öncelik
        # Mazereti çok olan ve hedefi yüksek olan kişilere öncelik ver
        for p in self.personel_listesi:
            mazeret_sayisi = len(p.mazeret_gunleri)
            musait_gun = self.gun_sayisi - mazeret_sayisi
            hedef = self.hedefler.get(p.id, {})
            hedef_toplam = hedef.get('hedef_toplam', 0)
            
            if musait_gun > 0 and hedef_toplam > 0:
                # Panik oranı = hedef / müsait gün
                # Oran yüksekse (sıkışıksa) hedefin altına düşmemeli
                panik_orani = hedef_toplam / musait_gun
                
                if panik_orani > 0.3:  # %30'dan fazla sıkışıksa
                    toplam_atama = sum(x[p.id, g, s] for g in range(1, self.gun_sayisi + 1) for s in range(self.slot_sayisi))
                    # Hedefin altına düşerse ağır ceza
                    eksik = model.NewIntVar(0, self.gun_sayisi, f'panik_eksik_{p.id}')
                    model.Add(eksik >= hedef_toplam - toplam_atama)
                    # Panik oranına göre ceza çarpanı
                    carpan = min(int(panik_orani * 10), 5)
                    penalties.append(eksik * WEIGHT_PANIK * carpan)
        
        destek_puani = ekip_destek_puani(
            model, ekip_gruplari(self.personel_listesi), range(1, self.gun_sayisi + 1), kisi_gun_atama,
            lambda pid, gun: ((rol, x[pid, gun, s]) for rol, slotlar in self.role_slots.items() for s in slotlar),
        )
        if penalties:
            model.Minimize(sum(penalties))
        
        context = _SolveContext(
            cp=cp, model=model, x=x, kisi_gun_atama=kisi_gun_atama,
            bos_slotlar=bos_slotlar, penalties=penalties,
            birlikte_gunleri=birlikte_gunleri,
            tercih_puani=(tercih_puani(oncelikli_gruplar, otomatik_gruplar, self.gun_sayisi,
                                      gorev_yukleri, self.slot_sayisi)
                          if oncelikli_gruplar or gorev_yukleri else None),
            destek_puani=destek_puani,
            eliminated_vars=eliminated_vars,
            unsat_registry=unsat_registry,
        )
        # Bütün çözüm yolları (normal üretim, tam-doluluk, minimum-boşluk ve
        # unsat-core) aynı hard modeli görmelidir. Genel profil min_nobet alt
        # sınırını burada tek kez eklemek, hazırlık analizinin üretimden daha
        # katı olmasını engeller. 112 profili yardımcı içinde bilinçli olarak
        # soft bırakılır.
        self._add_genel_min_nobet_hard_constraints(context)
        return context

    def _add_genel_min_nobet_hard_constraints(self, context: _SolveContext) -> int:
        """Genel profildeki kişi asgari nöbetlerini ortak hard modele ekler.

        Hazırlık fizibilitesi ile minimum-boşluk çözümünün aynı hard modeli
        görmesi gerekir. 112 profilinde ``min_nobet`` mesai borcu soft olarak
        ele alındığından burada bilinçli olarak hard yapılmaz.
        """
        if self.kurum_profili == "112":
            return 0

        eklenen = 0
        registry = context.unsat_registry
        for personel in self.personel_listesi:
            min_nobet = max(0, int(getattr(personel, "min_nobet", 0) or 0))
            if min_nobet <= 0:
                continue
            constraint = context.model.Add(
                sum(
                    context.kisi_gun_atama[personel.id, gun]
                    for gun in range(1, self.gun_sayisi + 1)
                ) >= min_nobet
            )
            if registry is not None:
                registry.enforce(
                    constraint,
                    f'GENEL_MIN_NOBET:{personel.id}',
                    'min_nobet_azalt',
                    f'{personel.ad} için asgari nöbet alt sınırı',
                    {
                        'personel_id': personel.id,
                        'personel_ad': personel.ad,
                        'min_nobet': min_nobet,
                    },
                )
            eklenen += 1
        return eklenen

    @staticmethod
    def _safe_integer_lower_bound(raw_bound: Any, upper_limit: int = None):
        """Tamsayılı minimizasyon bound'unu güvenli tamsayı alt sınıra çevirir."""
        try:
            value = float(raw_bound)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(value):
            return None

        # Boş-slot amacı negatif olamaz. Sayısal gürültünün (örn.
        # 12.0000000001) alt sınırı yanlışlıkla 13'e yükseltmesini engelle.
        value = max(0.0, value)
        if upper_limit is not None:
            value = min(value, float(max(0, upper_limit)))
        nearest = round(value)
        if abs(value - nearest) <= 1e-6:
            return int(nearest)
        return int(math.ceil(value))

    def _minimum_bosluk_istatistikleri(self, context: _SolveContext,
                                       solver: Any, status: int,
                                       bulunan_bosluk: int = None) -> Dict:
        """Minimum-boşluk geçişinin incumbent/bound/kanıt sözleşmesi."""
        cp = context.cp
        status_name = solver.StatusName(status)
        objective_bound = None
        alt_sinir = None
        if status in (cp.OPTIMAL, cp.FEASIBLE, cp.UNKNOWN):
            try:
                raw_bound = float(solver.BestObjectiveBound())
                if math.isfinite(raw_bound):
                    rounded = round(raw_bound, 6)
                    objective_bound = int(rounded) if float(rounded).is_integer() else rounded
                    alt_sinir = self._safe_integer_lower_bound(
                        raw_bound,
                        bulunan_bosluk if bulunan_bosluk is not None else len(context.bos_slotlar),
                    )
            except (AttributeError, TypeError, ValueError, OverflowError):
                pass

        return {
            'minimum_bosluk_status': status_name,
            'bulunan_bosluk': bulunan_bosluk,
            'minimum_bosluk_alt_siniri': alt_sinir,
            'objective_bound': objective_bound,
            # Yalnız CP-SAT OPTIMAL statüsü optimum kanıtıdır. FEASIBLE,
            # incumbent ile bound eşit görünse dahi kesin diye sunulmaz.
            'optimum_kanitlandi': status == cp.OPTIMAL,
            'minimum_bosluk_solver_wall_time_s': round(solver.WallTime(), 3),
        }

    def _solve(self, context: _SolveContext, deadline=None):
        """Sırayla doluluğu, ortak günlerle görev dengesini ve diğer tercihleri iyileştir.

        Geçişler tek bir zaman bütçesini paylaşır. Her aşamada son geçerli
        çözüm korunur. Hiçbir gruba ayrı bir zorunlu alt sınır eklenmez.
        """
        cp, model = context.cp, context.model
        if deadline is None:
            deadline = time.monotonic() + self.max_sure
        self._leksikografik_kullanildi = False
        self._tier1_bosluk_istatistikleri = None
        self._kalite_solver_status = None

        def solve(share=1.0, previous=None):
            if previous is not None:
                # Geçişler yalnızca amacı ve önceki çözümün sağladığı sınırları
                # değiştirir. Tam çözüm ipucu bütün değişkenleri bir kez içerir.
                model.ClearHints()
                hint = model.Proto().solution_hint
                values = previous.ResponseProto().solution
                hint.vars.extend(range(len(values)))
                hint.values.extend(values)
            solver = cp.CpSolver()
            solver.parameters.num_search_workers = 4
            solver.parameters.max_time_in_seconds = max(0.0, deadline - time.monotonic()) * share
            return solver, solver.Solve(model)

        if not (self.leksikografik and context.penalties and context.bos_slotlar):
            return solve()

        # Bir boşluğu bile grup puanıyla takas etme. Tam doluluk bulunduğunda
        # sıfır doğal alt sınırdır ve CP-SAT bu geçişi hemen tamamlayabilir.
        self._leksikografik_kullanildi = True
        bosluk = sum(context.bos_slotlar)
        model.Minimize(bosluk)
        best, status = solve()
        valid = (cp.OPTIMAL, cp.FEASIBLE)
        count = int(best.Value(bosluk)) if status in valid else None
        stats = self._minimum_bosluk_istatistikleri(context, best, status, count)
        stats['cozum_asamasi'] = 'doluluk'
        self._tier1_bosluk_istatistikleri = stats
        self._kalite_solver_status = 'SKIPPED'
        # Birlikte grubu olmayan listelerde de aynı görev dengesini ara.
        asama = 'birlikte' if context.birlikte_gunleri else 'gorev_dengesi'
        agirlikli = context.tercih_puani is not None
        tercih_var = bool(context.birlikte_gunleri) or agirlikli
        if tercih_var:
            stats[f'{asama}_solver_status'] = 'SKIPPED'
        if context.destek_puani is not None:
            stats['ekip_destek_durumu'] = 'SKIPPED'
        if status not in valid or (count and status != cp.OPTIMAL):
            return best, status
        model.Add(bosluk == count)

        if tercih_var and time.monotonic() < deadline:
            tercih = context.tercih_puani if agirlikli else sum(context.birlikte_gunleri)
            model.Maximize(tercih)
            candidate, code = solve(share=0.5, previous=best)
            stats.update({
                f'{asama}_solver_status': candidate.StatusName(code),
                f'{asama}_solver_wall_time_s': round(candidate.WallTime(), 3),
                (f'{asama}_puan_ust_sinir' if agirlikli else 'birlikte_ust_sinir'): (
                    math.floor(candidate.BestObjectiveBound() + 1e-6) if code in valid else None
                ),
            })
            if code in valid and candidate.Value(tercih) >= best.Value(tercih):
                best, status = candidate, code
                stats['cozum_asamasi'] = asama
            model.Add(tercih >= best.Value(tercih))

        # Yalnız aynı dolulukta ve tercih puanını azaltmadan iyileştir.
        # Bir destekçi çıkmayan gün hiçbir aşamada çizelgeyi geçersiz kılmaz.
        if context.destek_puani is not None and time.monotonic() < deadline:
            puan = context.destek_puani
            model.Maximize(puan)
            candidate, code = solve(share=0.4, previous=best)
            stats['ekip_destek_durumu'] = candidate.StatusName(code)
            if code in valid and candidate.Value(puan) >= best.Value(puan):
                best, status = candidate, code
                stats['cozum_asamasi'] = 'ekip_destegi'
            model.Add(puan >= best.Value(puan))

        if time.monotonic() < deadline:
            model.Minimize(sum(context.penalties))
            candidate, code = solve(previous=best)
            self._kalite_solver_status = candidate.StatusName(code)
            stats['kalite_solver_wall_time_s'] = round(candidate.WallTime(), 3)
            if code in valid:
                stats['cozum_asamasi'] = 'kalite'
                return candidate, code
        return best, status

    def diagnose_with_unsat_core(self, max_sure_saniye: int = 10) -> Dict:
        """INFEASIBLE durumda CP-SAT assumptions ile cakisabilecek kural gruplarini raporlar.

        Bu metod normal cozum davranisini degistirmez; sadece hata yolunda ikinci,
        kisa ve tek worker'li bir model kurup sufficient assumptions core'u okur.
        """
        cp = _get_cp_model()
        try:
            context = self._build_model(cp, collect_unsat_core=True)
            solver = cp.CpSolver()
            solver.parameters.max_time_in_seconds = max(1, int(max_sure_saniye or 1))
            solver.parameters.num_search_workers = 1
            status = solver.Solve(context.model)
            status_name = solver.StatusName(status)

            result = {
                'enabled': True,
                'status': 'INFEASIBLE' if status == cp.INFEASIBLE else status_name,
                'solver_status_name': status_name,
                'solver_wall_time_s': round(solver.WallTime(), 3),
            }
            registry = context.unsat_registry
            if status != cp.INFEASIBLE or registry is None:
                result.update({
                    'core_size': 0,
                    'core_groups': [],
                    'suggested_actions': [],
                    'note': 'Assumption modeli INFEASIBLE donmedi; core raporu yok.',
                })
                return result

            core_fn = getattr(solver, 'sufficient_assumptions_for_infeasibility', None)
            if core_fn is None:
                core_fn = getattr(solver, 'SufficientAssumptionsForInfeasibility', None)
            if core_fn is None:
                result.update({
                    'core_size': 0,
                    'core_groups': [],
                    'suggested_actions': [],
                    'note': 'OR-Tools assumption core API bulunamadi.',
                })
                return result

            result.update(registry.describe_core(core_fn()))
            if result.get('core_size', 0) == 0:
                result['note'] = (
                    'Model infeasible ama core bos. Neden, guard edilmeyen temel '
                    'kisitlar veya degisken eliminasyonu olabilir.'
                )
            return result
        except Exception as exc:
            return {
                'enabled': True,
                'status': 'ERROR',
                'error': str(exc)[:300],
                'core_size': 0,
                'core_groups': [],
                'suggested_actions': [],
            }

    def diagnose_tam_doluluk_with_unsat_core(self, max_sure_saniye: int = 10) -> Dict:
        """Tam doluluk varsayımlarının yeterli (minimum olmayan) core'unu döndürür.

        Her ``(gün, görev-slotu) dolu olmalı`` koşulu ayrı bir assumption
        literalidir. Kural assumption'larıyla birlikte dönen core, çatışmayı
        açıklamaya *yeterli* bir alt kümedir; en küçük düzeltme kümesi değildir.
        """
        manual_conflicts = self._manual_hard_conflict_diagnostics()
        if manual_conflicts:
            return {
                'enabled': True,
                'status': 'MANUAL_CONFLICT',
                'solver_status_name': 'MANUAL_CONFLICT',
                'tam_doluluk_mumkun': False,
                'solver_wall_time_s': 0.0,
                'core_size': 0,
                'core_groups': [],
                'slot_core_groups': [],
                'kural_core_groups': [],
                'suggested_actions': ['manuel_atamalari_duzelt'],
                'manual_conflict_count': len(manual_conflicts),
                'manual_conflicts': manual_conflicts[:50],
                'core_turu': 'MANUAL_CONFLICT_DIAGNOSTIC',
                'minimum_duzeltme_kanitlandi': False,
                'note': 'Manuel hard çakışmalar çözülmeden tam doluluk modeli kurulamaz.',
            }

        cp = _get_cp_model()
        try:
            context = self._build_model(cp, collect_unsat_core=True)
            registry = context.unsat_registry
            tam_doluluk_assumption_count = 0

            for index, bos_mu in enumerate(context.bos_slotlar):
                gun = (index // self.slot_sayisi) + 1 if self.slot_sayisi else 0
                slot_idx = index % self.slot_sayisi if self.slot_sayisi else index
                gorev = self.gorevler[slot_idx] if slot_idx < len(self.gorevler) else None
                gorev_ad = gorev.ad if gorev else f'Slot {slot_idx}'
                gorev_base = (
                    gorev.base_name if gorev and gorev.base_name else gorev_ad
                )
                registry.enforce(
                    context.model.Add(bos_mu == 0),
                    f'TAM_DOLULUK_SLOT:{gun}:{slot_idx}',
                    'slot_kisitlarini_incele',
                    f"{gun}. gün '{gorev_ad}' görevi dolu olmalı",
                    {
                        'gun': gun,
                        'gun_tipi': self.gun_tipleri.get(gun, 'hici'),
                        'slot_idx': slot_idx,
                        'gorev': gorev_ad,
                        'gorev_base': gorev_base,
                    },
                )
                tam_doluluk_assumption_count += 1

            context.model.ClearObjective()
            solver = cp.CpSolver()
            solver.parameters.max_time_in_seconds = max(1, int(max_sure_saniye or 1))
            # Assumption core üretimi tek worker ile daha öngörülebilir.
            solver.parameters.num_search_workers = 1
            status = solver.Solve(context.model)
            status_name = solver.StatusName(status)

            result = {
                'enabled': True,
                'status': 'INFEASIBLE' if status == cp.INFEASIBLE else status_name,
                'solver_status_name': status_name,
                'tam_doluluk_mumkun': (
                    True if status in (cp.OPTIMAL, cp.FEASIBLE)
                    else False if status == cp.INFEASIBLE
                    else None
                ),
                'solver_wall_time_s': round(solver.WallTime(), 3),
                'tam_doluluk_assumption_count': tam_doluluk_assumption_count,
                'core_turu': 'SUFFICIENT_NOT_MINIMUM',
                'minimum_duzeltme_kanitlandi': False,
            }

            if status != cp.INFEASIBLE or registry is None:
                result.update({
                    'core_size': 0,
                    'core_groups': [],
                    'slot_core_groups': [],
                    'kural_core_groups': [],
                    'suggested_actions': [],
                    'tracked_assumption_count': (
                        len(registry._order) if registry is not None else 0
                    ),
                    'note': (
                        'Tam dolu gerçek çizelge bulundu; core yok.'
                        if status in (cp.OPTIMAL, cp.FEASIBLE)
                        else 'Solver kesin INFEASIBLE hükmüne ulaşmadı; core raporu yok.'
                    ),
                })
                return result

            core_fn = getattr(solver, 'sufficient_assumptions_for_infeasibility', None)
            if core_fn is None:
                core_fn = getattr(solver, 'SufficientAssumptionsForInfeasibility', None)
            if core_fn is None:
                result.update({
                    'core_size': 0,
                    'core_groups': [],
                    'slot_core_groups': [],
                    'kural_core_groups': [],
                    'suggested_actions': [],
                    'note': 'OR-Tools assumption core API bulunamadı.',
                })
                return result

            result.update(registry.describe_core(core_fn()))
            core_groups = result.get('core_groups', [])
            result['slot_core_groups'] = [
                item for item in core_groups
                if str(item.get('group', '')).startswith('TAM_DOLULUK_SLOT:')
            ]
            result['kural_core_groups'] = [
                item for item in core_groups
                if not str(item.get('group', '')).startswith('TAM_DOLULUK_SLOT:')
            ]
            result['note'] = (
                'Bu, çatışmayı açıklamaya yeterli bir assumption core’udur; '
                'minimum düzeltme veya minimum sayıda sorun iddiası taşımaz.'
            )
            if result.get('core_size', 0) == 0:
                result['note'] += (
                    ' Core boş olduğu için guard edilmeyen temel kısıtlar veya '
                    'değişken eliminasyonu ayrıca incelenmelidir.'
                )
            return result
        except Exception as exc:
            return {
                'enabled': True,
                'status': 'ERROR',
                'tam_doluluk_mumkun': None,
                'error': str(exc)[:300],
                'core_size': 0,
                'core_groups': [],
                'slot_core_groups': [],
                'kural_core_groups': [],
                'suggested_actions': [],
                'core_turu': 'SUFFICIENT_NOT_MINIMUM',
                'minimum_duzeltme_kanitlandi': False,
            }

    def _extract_solution(self, context: _SolveContext, solver: Any, status: int, sure_ms: int) -> SolverSonuc:
        cp = context.cp
        final_solver_status = solver.StatusName(status)
        kalite_solver_status = self._kalite_solver_status or final_solver_status
        minimum_bosluk_status = (
            (self._tier1_bosluk_istatistikleri or {}).get('minimum_bosluk_status')
        )
        # Tüm geçişlerin ayrı ayrı optimum kanıtına sahip olması gerekir.
        if self._tier1_bosluk_istatistikleri is None:
            # Tam-doluluk, minimum_bosluk_coz ve leksikografik olmayan normal
            # geçişlerde ikinci bir kanıt katmanı yoktur: CP-SAT statüsü aynen
            # korunur.
            overall_status = 'OPTIMAL' if status == cp.OPTIMAL else 'FEASIBLE'
        else:
            overall_status = (
                'OPTIMAL'
                if (
                    status == cp.OPTIMAL
                    and minimum_bosluk_status == 'OPTIMAL'
                    and self._tier1_bosluk_istatistikleri.get('birlikte_solver_status', 'OPTIMAL') == 'OPTIMAL'
                    and self._tier1_bosluk_istatistikleri.get('gorev_dengesi_solver_status', 'OPTIMAL') == 'OPTIMAL'
                    and self._tier1_bosluk_istatistikleri.get('ekip_destek_durumu', 'OPTIMAL') == 'OPTIMAL'
                    and kalite_solver_status == 'OPTIMAL'
                )
                else 'FEASIBLE'
            )
        atamalar = []
        kisi_sayac = {p.id: {'toplam': 0, 'tipler': {t: 0 for t in GUN_TIPLERI}, 'gorevler': {}} for p in self.personel_listesi}
        bos_slot_sayisi = sum(1 for bos_mu in context.bos_slotlar if solver.Value(bos_mu) == 1)
            
        for g in range(1, self.gun_sayisi + 1):
            gun_tipi = self.gun_tipleri.get(g, 'hici')
            for s in range(self.slot_sayisi):
                for p in self.personel_listesi:
                    if solver.Value(context.x[p.id, g, s]) == 1:
                        gorev = self.gorevler[s] if s < len(self.gorevler) else None
                        gorev_ad = gorev.ad if gorev else f'Slot {s}'
                        base_name = gorev.base_name if gorev and gorev.base_name else gorev_ad
                        atamalar.append({
                            'gun': g, 'slot_idx': s, 'gorev_ad': gorev_ad,
                            'gorev_base': base_name, 'personel_id': p.id,
                            'personel_ad': p.ad, 'gun_tipi': gun_tipi
                        })
                        kisi_sayac[p.id]['toplam'] += 1
                        kisi_sayac[p.id]['tipler'][gun_tipi] += 1
                        kisi_sayac[p.id]['gorevler'][base_name] = kisi_sayac[p.id]['gorevler'].get(base_name, 0) + 1
            
        toplam_atama = len(atamalar)
        toplam_slot = self.gun_sayisi * self.slot_sayisi
        min_nobet = min(k['toplam'] for k in kisi_sayac.values()) if kisi_sayac else 0
        max_nobet = max(k['toplam'] for k in kisi_sayac.values()) if kisi_sayac else 0
        birlikte_grup_istatistikleri = self._hesapla_birlikte_grup_istatistikleri(atamalar)
        plan_sapmalari = self._hesapla_plan_sapmalari(kisi_sayac, atamalar)
            
        # DEBUG: Kısıtlamalı personel bilgileri
        kisitli_debug = []
        for p in self.personel_listesi:
            if p.kisitli_gorev:
                izinli = list(self.role_slots.get(p.kisitli_gorev, []))
                for tasma in (p.tasma_gorevi, p.ikinci_tasma_gorevi):
                    if tasma:
                        izinli = sorted(set(izinli).union(self.role_slots.get(tasma, [])))
                kisitli_debug.append({
                    'personel_id': p.id,
                    'personel_ad': p.ad,
                    'kisitli_gorev': p.kisitli_gorev,
                    'tasma_gorevi': p.tasma_gorevi,
                    'ikinci_tasma_gorevi': p.ikinci_tasma_gorevi,
                    'izinli_slotlar': izinli,
                    'gerceklesen_gorevler': kisi_sayac[p.id]['gorevler']
                })
            
        bos_slot_neden_ozeti = {}
        bos_slot_aciklamalari = (
            self._bos_slot_aciklamalari(
                atamalar,
                ozet=bos_slot_neden_ozeti,
            )
            if bos_slot_sayisi > 0 else []
        )

        istatistikler = {
            'status': overall_status,
            'ekip_destekleri': ekip_destek_raporu(self.personel_listesi, atamalar, self.gun_sayisi),
            'objective': solver.ObjectiveValue() if context.penalties else 0,
            'leksikografik_kullanildi': self._leksikografik_kullanildi,
            'toplam_atama': toplam_atama, 'toplam_slot': toplam_slot,
            'bos_slot_sayisi': bos_slot_sayisi,
            'ara_gun': self.ara_gun,
            'max_ara_gun': self.max_ara_gun,
            'solver_status_name': final_solver_status,
            'doluluk_yuzde': round(100 * toplam_atama / toplam_slot, 1) if toplam_slot > 0 else 0,
            'min_nobet': min_nobet, 'max_nobet': max_nobet,
            'denge_farki': max_nobet - min_nobet,
            'solver_num_conflicts': solver.NumConflicts(),
            'solver_num_branches': solver.NumBranches(),
            'solver_wall_time_s': round(solver.WallTime(), 3),
            'eliminated_vars': context.eliminated_vars,
            'kalite_skoru': self._hesapla_kalite_skoru(kisi_sayac, atamalar, toplam_atama, toplam_slot),
            'plan': {
                'aktif': self._plan_aktif_mi(),
                'plan_hash': self.plan_kontrati.get('plan_hash'),
                'kaynak': self.plan_kontrati.get('kaynak'),
                'olusturulan_ara_gun': self.plan_kontrati.get('olusturulan_ara_gun'),
                'uygulama': self.plan_uygulama,
                'gun_iskeleti_aktif': self._gun_iskeleti_aktif_mi(),
                'gun_iskeleti_uygulanabilir_ids': sorted(self._gun_iskeleti_uygulanabilir_ids()),
            } if self.plan_kontrati else {},
            'plan_sapmalari': plan_sapmalari,
            'birlikte_gruplar': birlikte_grup_istatistikleri,
            'birlikte_esdeger_aile': BIRLIKTE_ESDEGER_GOREV_AILE_ADI,
            'kisi_detay': [
                {'personel_id': str(p.id), 'personel_ad': p.ad, 'toplam': kisi_sayac[p.id]['toplam'],
                 'tipler': kisi_sayac[p.id]['tipler'], 'gorevler': kisi_sayac[p.id]['gorevler']}
                for p in self.personel_listesi
            ],
            'role_slots': {k: v for k, v in self.role_slots.items()},
            'kisitli_debug': kisitli_debug,
            'kisitlama_istisna_debug': self.kisitlama_istisna_debug,
            'feasibility_debug': self._build_feasibility_diagnostics(limit_preview=30) if bos_slot_sayisi > 0 else {},
            'bos_slot_aciklamalari': bos_slot_aciklamalari,
            'bos_slot_neden_ozeti': bos_slot_neden_ozeti,
            'takas_onerileri': self._bos_slot_takas_onerileri(atamalar) if bos_slot_sayisi > 0 else [],
            'gorev_listesi': [{'idx': i, 'ad': g.ad, 'base_name': g.base_name} for i, g in enumerate(self.gorevler)]
        }
        if self._tier1_bosluk_istatistikleri is not None:
            if context.birlikte_gunleri:
                istatistikler['birlikte_bulunan'] = int(solver.Value(sum(context.birlikte_gunleri)))
            if context.tercih_puani is not None:
                asama = 'birlikte' if context.birlikte_gunleri else 'gorev_dengesi'
                istatistikler[f'{asama}_puan'] = int(solver.Value(context.tercih_puani))
            istatistikler['kalite_solver_status'] = kalite_solver_status
            istatistikler.update(self._tier1_bosluk_istatistikleri)
        return SolverSonuc(basarili=True, atamalar=atamalar, istatistikler=istatistikler,
                          sure_ms=sure_ms, mesaj=overall_status)

    def _build_failure_result(self, context: _SolveContext, solver: Any, status: int, sure_ms: int) -> SolverSonuc:
        cp = context.cp
        # Çözüm bulunamadı - gerçek solver status bilgisini dön
        status_name = solver.StatusName(status)
        if status == cp.INFEASIBLE:
            normalized_status = 'INFEASIBLE'
        elif status == cp.MODEL_INVALID:
            normalized_status = 'MODEL_INVALID'
        elif status == cp.UNKNOWN:
            normalized_status = 'UNKNOWN'
        else:
            normalized_status = f'STATUS_{status}'

        ara_gun_1_dene = (normalized_status == 'INFEASIBLE' and self.ara_gun > 1)
        timeout_olasi = (
            normalized_status == 'UNKNOWN' and
            sure_ms >= max(int(self.max_sure * 1000) - 500, 0)
        )
        reason_hint = (
            "Muhtemel timeout veya model cok zor."
            if timeout_olasi else
            "Model cozulmedi, ayrintiları kontrol edin."
        )
        feasibility_debug = self._build_feasibility_diagnostics(limit_preview=40)
        return SolverSonuc(basarili=False, atamalar=[],
                          istatistikler={
                              **(self._tier1_bosluk_istatistikleri or {}),
                              **({'kalite_solver_status': self._kalite_solver_status}
                                 if self._tier1_bosluk_istatistikleri else {}),
                              'status': normalized_status,
                              'solver_status_name': status_name,
                              'ara_gun': self.ara_gun,
                              'plan': {
                                  'aktif': self._plan_aktif_mi(),
                                  'plan_hash': self.plan_kontrati.get('plan_hash'),
                                  'kaynak': self.plan_kontrati.get('kaynak'),
                                  'olusturulan_ara_gun': self.plan_kontrati.get('olusturulan_ara_gun'),
                                  'uygulama': self.plan_uygulama,
                                  'gun_iskeleti_aktif': self._gun_iskeleti_aktif_mi(),
                                  'gun_iskeleti_uygulanabilir_ids': sorted(self._gun_iskeleti_uygulanabilir_ids()),
                              } if self.plan_kontrati else {},
                              'ara_gun_1_dene': ara_gun_1_dene,
                              'solver_num_conflicts': solver.NumConflicts(),
                              'solver_num_branches': solver.NumBranches(),
                              'solver_wall_time_s': round(solver.WallTime(), 3),
                              'max_sure_saniye': self.max_sure,
                              'timeout_olasi': timeout_olasi,
                              'reason_hint': reason_hint,
                              'kisitlama_istisna_debug': self.kisitlama_istisna_debug,
                              'feasibility_debug': feasibility_debug
                          },
                          sure_ms=sure_ms,
                          mesaj=f"Cozum bulunamadi: {normalized_status} (ara_gun={self.ara_gun})")

    def tam_doluluk_fizibilitesi(self, max_sure_saniye: int = 10) -> SolverSonuc:
        """Tüm slotların hard kısıtlarla doldurulabildiğini kesin olarak denetler."""
        baslangic = time.time()
        self._tier1_bosluk_istatistikleri = None
        self._kalite_solver_status = None
        manual_conflicts = self._manual_hard_conflict_diagnostics()
        if manual_conflicts:
            return self._manual_conflict_result(baslangic, manual_conflicts)

        cp = _get_cp_model()
        context = self._build_model(cp)
        for bos_mu in context.bos_slotlar:
            context.model.Add(bos_mu == 0)
        context.model.ClearObjective()

        solver = cp.CpSolver()
        solver.parameters.max_time_in_seconds = max(1, int(max_sure_saniye or 1))
        solver.parameters.num_search_workers = 4
        status = solver.Solve(context.model)
        sure_ms = int((time.time() - baslangic) * 1000)

        if status in [cp.OPTIMAL, cp.FEASIBLE]:
            return self._extract_solution(context, solver, status, sure_ms)
        return self._build_failure_result(context, solver, status, sure_ms)

    def minimum_bosluk_coz(self, max_sure_saniye: int = 10) -> SolverSonuc:
        """Aynı tam görev-slotu modelinde yalnız boş slot sayısını minimize eder.

        Kalite/adalet amaçları bu hazırlık geçişinde çalıştırılmaz. Sonuç,
        bulunan incumbent ile CP-SAT'in matematiksel alt sınırını ve optimumun
        kanıtlanıp kanıtlanmadığını birbirinden ayrı alanlarda taşır.
        """
        baslangic = time.time()
        self._tier1_bosluk_istatistikleri = None
        self._kalite_solver_status = None
        manual_conflicts = self._manual_hard_conflict_diagnostics()
        if manual_conflicts:
            result = self._manual_conflict_result(baslangic, manual_conflicts)
            result.istatistikler.update({
                'minimum_bosluk_status': 'MANUAL_CONFLICT',
                'bulunan_bosluk': None,
                'bos_slot_sayisi': None,
                'minimum_bosluk_alt_siniri': None,
                'objective_bound': None,
                'optimum_kanitlandi': False,
                'minimum_bosluk_solver_wall_time_s': 0.0,
            })
            return result

        cp = _get_cp_model()
        context = self._build_model(cp)
        context.model.ClearObjective()
        context.model.Minimize(sum(context.bos_slotlar))

        solver = cp.CpSolver()
        solver.parameters.max_time_in_seconds = max(1, int(max_sure_saniye or 1))
        solver.parameters.num_search_workers = 4
        status = solver.Solve(context.model)
        sure_ms = int((time.time() - baslangic) * 1000)

        if status in (cp.OPTIMAL, cp.FEASIBLE):
            result = self._extract_solution(context, solver, status, sure_ms)
            bulunan_bosluk = int(result.istatistikler.get('bos_slot_sayisi', 0) or 0)
            result.istatistikler.update(
                self._minimum_bosluk_istatistikleri(
                    context, solver, status, bulunan_bosluk
                )
            )
            result.istatistikler['objective'] = bulunan_bosluk
            result.mesaj = (
                f"Minimum boşluk kanıtlandı: {bulunan_bosluk}"
                if status == cp.OPTIMAL else
                f"Bulunan en iyi kısmi çizelge: {bulunan_bosluk} boşluk; optimum kanıtlanmadı"
            )
            return result

        result = self._build_failure_result(context, solver, status, sure_ms)
        result.istatistikler.update(
            self._minimum_bosluk_istatistikleri(context, solver, status, None)
        )
        result.istatistikler['bos_slot_sayisi'] = None
        etkin_sure = max(1, int(max_sure_saniye or 1))
        result.istatistikler['max_sure_saniye'] = etkin_sure
        if status == cp.UNKNOWN:
            result.istatistikler['timeout_olasi'] = (
                sure_ms >= max(etkin_sure * 1000 - 500, 0)
            )
            if result.istatistikler['timeout_olasi']:
                result.istatistikler['reason_hint'] = (
                    'Minimum boşluk aramasında süre doldu; kesin hüküm yok.'
                )
        return result

    def coz(self) -> SolverSonuc:
        baslangic = time.time()
        deadline = time.monotonic() + self.max_sure
        manual_conflicts = self._manual_hard_conflict_diagnostics()
        if manual_conflicts:
            return self._manual_conflict_result(baslangic, manual_conflicts)

        cp = _get_cp_model()
        context = self._build_model(cp)
        solver, status = self._solve(context, deadline=deadline)
        sure_ms = int((time.time() - baslangic) * 1000)

        if status in [cp.OPTIMAL, cp.FEASIBLE]:
            return self._extract_solution(context, solver, status, sure_ms)
        return self._build_failure_result(context, solver, status, sure_ms)
