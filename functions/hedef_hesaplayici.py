"""
Hedef Hesaplayıcı — OR-Tools CP-SAT ile nöbet hedeflerini dengeli dağıtır.
Üçlü dengeleme: Sayı dengesi, Saat dengesi, WE/WD dengesi.
"""

import math
from typing import List, Dict

from utils import (
    GUN_TIPLERI, normalize_saat_degerleri,
    find_matching_id,
    gorev_aile_anahtari,
    ayri_kural_gruplari,
    BIRLIKTE_ESDEGER_GOREV_AILE_ADI,
)
from solver_models import (
    SolverPersonel, SolverGorev, SolverKural, SolverAtama,
    kapali_roller, kisitli_goreve_uygun, exclusive_goreve_uygun,
    HedefSonuc, WEIGHT_MESAI_MIN, kisit_nobet_araligi, aylik_alt_sinir_kisitlari,
)
from hedef_teshis import build_hedef_infeasible_debug, hedef_infeasible_insan_dili
from ekip_destegi import (
    KVC_GUNLUK_SINIR, ekip_destek_puani, ekip_gruplari, kvc_gunluk_sinirlari,
    kvc_sabit_atama_hatasi, kvc_uyeleri,
)
from nobet_dengesi import besinci_nobet_tercihi, gorev_yuku_cezasi, saat_yuku_cezalari, tercih_puani
from yerlesim_tercihleri import yerlesim_cezalari

# Lazy import for ortools (Firebase deploy timeout fix) — thread-safe
import threading

_cp_model_lock = threading.Lock()
_cp_model_module = None

ADALET_KATSAYI_OLCEGI = 100
ADALET_KATSAYI_UST_SINIR = 10.0
ADALET_GECMIS_SAYI_UST_SINIR = 10_000

ADALET_AYLIK_AGIRLIKLARI = {
    'toplam': 80,
    'saat': 2,
    'we': 40,
    'wd': 40,
    'hici': 35,
    'prs': 35,
    'cum': 35,
    'cmt': 35,
    'pzr': 35,
}

# Geçmiş kıyaslamalarında kesirli aylık yükleri koru.
ADALET_HASSASIYET = 100


def _get_cp_model():
    global _cp_model_module
    if _cp_model_module is None:
        with _cp_model_lock:
            if _cp_model_module is None:
                from ortools.sat.python import cp_model as _cm
                _cp_model_module = _cm
    return _cp_model_module


class HedefHesaplayici:
    def __init__(self, gun_sayisi: int, gun_tipleri: Dict[int, str],
                 personeller: List[SolverPersonel], gorevler: List[SolverGorev],
                 birlikte_kurallar: List[SolverKural] = None,
                 gorev_kisitlamalari: Dict[int, str] = None,
                 manuel_atamalar: List[SolverAtama] = None,
                 ara_gun: int = 2, saat_degerleri: Dict[str, int] = None,
                 kilitli_hedefler: Dict[int, Dict[str, int]] = None,
                 gorev_havuzlari: Dict[str, set] = None,
                 kurum_profili: str = "genel",
                 resmi_tatil_gunleri: set = None,
                 kisitlama_istisnalari: List[dict] = None,
                 birlikte_istisnalari: List[dict] = None,
                 aragun_istisnalari: List[dict] = None,
                 kurallar: List[SolverKural] = None,
                 gorev_kota_overrides: Dict = None):
        self.gun_sayisi = gun_sayisi
        # Kurum profili: "112" ise 112'ye ozel domain kurallari aktiflesir;
        # "genel" (default) mevcut davranis.
        self.kurum_profili = kurum_profili if kurum_profili in ("genel", "112") else "genel"
        # Resmi tatil gunleri (mesai-bazli min nobet hesabinda is gunu haric).
        self.resmi_tatil_gunleri = set(resmi_tatil_gunleri or [])
        self.gun_tipleri = gun_tipleri
        self.personeller = {p.id: p for p in personeller}
        self.personel_listesi = personeller
        self.ekipler = ekip_gruplari(personeller)
        self.gorevler = gorevler
        self.birlikte_kurallar = birlikte_kurallar or []
        self.kurallar = list(kurallar or self.birlikte_kurallar)
        self.gorev_kisitlamalari = gorev_kisitlamalari or {}
        self.kvc_uyeleri = kvc_uyeleri(personeller, self.gorev_kisitlamalari)
        self.nobet_sayilari = {
            p.id: p.kisit_nobet_sayisi for p in personeller if p.kisit_nobet_sayisi
        }
        for ham_id, kisit in self.gorev_kisitlamalari.items():
            if aralik := kisit_nobet_araligi(kisit):
                pid = find_matching_id(ham_id, self.personeller.keys())
                if pid is not None:
                    self.nobet_sayilari[pid] = aralik
        self.manuel_atamalar = manuel_atamalar or []
        self.sabit_kvc = {}
        for atama in self.manuel_atamalar:
            pid = find_matching_id(atama.personel_id, self.kvc_uyeleri)
            if pid is not None:
                self.sabit_kvc.setdefault(atama.gun, set()).add(pid)
        self.ara_gun = ara_gun
        self.saat = normalize_saat_degerleri(saat_degerleri)
        self.gorev_kota_overrides = gorev_kota_overrides or {}
        self.slot_sayisi = len(gorevler) if gorevler else 6
        self.kilitli_hedefler = kilitli_hedefler or {}
        self.gorev_havuzlari = {
            str(rol): set(ids)
            for rol, ids in (gorev_havuzlari or {}).items()
        }
        self.birlikte_istisna_set = set()
        for raw in birlikte_istisnalari or []:
            try:
                pid = find_matching_id(raw.get('personel_id', raw.get('personelId')), self.personeller.keys())
                gun = int(raw.get('gun', 0))
                if pid is not None and gun > 0:
                    self.birlikte_istisna_set.add((pid, gun))
            except (AttributeError, TypeError, ValueError):
                pass
        self.aragun_istisna_set = set()
        for raw in aragun_istisnalari or []:
            try:
                pid = find_matching_id(raw.get('personel_id', raw.get('personelId')), self.personeller.keys())
                g1, g2 = int(raw.get('gun1', 0)), int(raw.get('gun2', 0))
                if pid is not None and g1 > 0 and g2 > 0:
                    self.aragun_istisna_set.add((pid, min(g1, g2), max(g1, g2)))
            except (AttributeError, TypeError, ValueError):
                pass
        self.kisitlama_istisnalari = list(kisitlama_istisnalari or [])

        # Rol yapıları (kişi-gün-görev birleşik kapasite katmanı için).
        # Rol = slot'un base_name'i (yoksa adı); final solver ile aynı tanım.
        self.rol_slot_sayilari: Dict[str, int] = {}
        self.exclusive_roller: set = set()
        for g in self.gorevler:
            rol = self._rol_adi(g)
            self.rol_slot_sayilari[rol] = self.rol_slot_sayilari.get(rol, 0) + 1
            if g.exclusive or bool(getattr(g, 'kritik', False)):
                self.exclusive_roller.add(rol)
        # Kişi bazlı görev kısıtlamasındaki ``exclusive`` işareti hedef
        # modelinde de role erişimini daraltmalı. Final solver bunu slot
        # parser'ında yapıyor, hedef aşamasında atlarsa fazla aday kapasitesi
        # hesaplanıp son modelde tekrar boş slot oluşabilir.
        self.kapali_roller = kapali_roller(self.personel_listesi)
        for kisit_bilgi in self.gorev_kisitlamalari.values():
            if not isinstance(kisit_bilgi, dict) or not kisit_bilgi.get('exclusive'):
                continue
            raw_role = str(kisit_bilgi.get('gorevAdi') or '').strip()
            if not raw_role:
                continue
            matched_role = next(
                (self._rol_adi(g) for g in self.gorevler
                 if raw_role in (g.ad, g.base_name)),
                raw_role,
            )
            self.kapali_roller.add(matched_role)
        self.exclusive_roller.update(self.kapali_roller)

        self.tip_sayilari = {t: 0 for t in GUN_TIPLERI}
        for g, tip in gun_tipleri.items():
            if tip in self.tip_sayilari:
                self.tip_sayilari[tip] += 1
        self.tip_slotlari = {t: self.tip_sayilari[t] * self.slot_sayisi for t in GUN_TIPLERI}
        self.toplam_slot = sum(self.tip_slotlari.values())
        self._hesapla_kapasiteler()

    @staticmethod
    def _rol_adi(gorev: SolverGorev) -> str:
        """Slot'un rol adı = base_name (yoksa ad). Final solver ile aynı tanım."""
        return gorev.base_name if gorev.base_name else gorev.ad

    def _mesai_min_nobet(self, p) -> int:
        """112 profili: aylık mesai saatinden türetilen min nöbet (soft alt sınır).

        İş günü = hafta içi (hici/prs); Cuma, WE politikasına göre hafta sonu grubundadır. Cumartesi/Pazar ve resmi tatil
        günleri sayılmaz. Kişinin izin/eğitim/rapor günlerinden İŞ GÜNÜNE denk
        gelenler "yapılmış mesai" sayılıp borçtan düşer (nöbet izni ve normal
        mazeret DÜŞMEZ). min = ceil((net_iş_günü × 8) / 24) = ceil(net_iş_günü/3).
        Genel profilde 0 döner (mevcut min_nobet mekanizması geçerli kalır).
        """
        if self.kurum_profili != "112":
            return 0
        is_gunleri = {
            g for g, tip in self.gun_tipleri.items()
            if tip in ("hici", "prs") and g not in self.resmi_tatil_gunleri
        }
        toplam = len(is_gunleri)
        izin_turleri = getattr(p, "izin_turleri", None) or {}
        izinli_is = sum(
            1 for g, tur in izin_turleri.items()
            if tur in ("izin", "egitim", "rapor") and g in is_gunleri
        )
        net = max(0, toplam - izinli_is)
        saat = net * 8
        return -(-saat // 24)  # ceil(saat / 24)

    def _min_acik_neden_oneri(self, s: dict):
        """Min nöbet açığının bağlayıcı nedenini teşhis edip somut öneri döner.

        Kapasite üst sınırı (``kapasite``) mesai hedefinin altında kaldığında,
        hangi kısıtın bağladığına göre kullanıcıya "nasıl tamamlanır" önerisi
        üretir. Kesin atıf her zaman mümkün değildir; en olası neden seçilir.
        """
        kapasite = s.get('kapasite', s.get('uygulanan_ust_sinir', 0))
        max_nobet = s.get('max_nobet')
        ara_kap = s.get('ara_gun_kapasitesi')
        ust_sinir = s.get('uygulanan_ust_sinir', kapasite)
        mesai_min = s.get('mesai_min', 0)
        # Kişinin kendi kapasitesi hedefi karşılıyorsa darboğaz kişide değil
        # arzda: aylık nöbet yeri toplamı herkesin mesai borcunu kapatmıyor.
        if mesai_min and ust_sinir >= mesai_min:
            return ('toplam_arz',
                    "Aylık nöbet yeri sayısı tüm personelin mesai borcunu karşılamıyor; "
                    "ekip/slot sayısını artırın ya da bu açığı kabul edin.")
        if max_nobet is not None and max_nobet < kapasite:
            return ('max_nobet',
                    f"Maksimum nöbet sınırı ({max_nobet}) mesai hedefinin altında; sınırı yükseltin.")
        if ara_kap is not None and ara_kap == kapasite:
            return ('ara_gun',
                    f"Ara gün kuralı ({self.ara_gun}) uygun günü sınırlıyor; "
                    f"mazeret kaldırın ya da ara günü düşürün.")
        return ('musaitlik',
                "Uygun gün az (mazeret/izin yoğun); bazı mazeret/izinleri kaldırarak kapasite açın.")

    def _havuz_coz(self) -> Dict[str, set]:
        """``gorev_havuzlari``yı gerçek (normalize) personel id kümelerine çözer.

        Yalnız tanımlı rollere (mevcut slotlara karşılık gelen) ait havuzlar
        döner; id normalizasyonuna dayanıklıdır (``find_matching_id``).
        Dönen: ``{rol: {normalize_id, ...}}``. Havuz yoksa boş sözlük.
        """
        tum_roller = set(self.rol_slot_sayilari.keys())
        havuz: Dict[str, set] = {}
        for rol, uyeler in self.gorev_havuzlari.items():
            if rol not in tum_roller:
                continue
            cozulmus = {
                find_matching_id(pid, self.personeller.keys()) for pid in uyeler
            }
            havuz[rol] = {mid for mid in cozulmus if mid is not None}
        return havuz

    def _havuz_arz_kapasiteleri(self) -> Dict[str, tuple]:
        """Kişi-gün-görev birleşik kapasite katmanı.

        Yalnız TEK role çalışabilen (confined) kişilerin GÜN TİPİ bazındaki
        toplam hedefi, o rolün ilgili gün tipindeki fiziksel slot arzını
        (slot_sayısı × o tipteki gün sayısı) aşamaz. Aksi halde hedef modeli,
        çizelge modelinin dolduramayacağı görev hedefleri üretir → boş slot.
        Gün tipi sınırları toplam sınırı da kapsar (örn. "4 uygun cuma var ama
        sadece 2'sinde AMATEM boş" durumunu kökten çözer).

        Yetki kaynağı otoriter ``gorev_havuzlari``dır: bir rol havuzda listeliyse
        yalnız üyeleri o rolü yapabilir; havuzda olmayan (açık) rol herkese açıktır.
        Açık rol varsa hiç kimse confined olmaz → kısıt üretilmez. Üretilen sınır
        güvenli bir üst sınırdır: geçerli hiçbir çözümü elemez (yalnız fiziksel
        olarak imkânsız hedef dağılımlarını keser).

        Dönen: ``{rol: (confined_personel_id_kümesi, {gün_tipi: arz_ust_siniri})}``.
        ``gorev_havuzlari`` verilmemişse boş sözlük (davranış değişmez).
        """
        if not self.gorev_havuzlari:
            return {}

        tum_roller = set(self.rol_slot_sayilari.keys())
        havuz = self._havuz_coz()

        def _calisabilir_roller(pid) -> set:
            # Havuzda olmayan rol herkese açık; havuzdaki rol yalnız üyelerine.
            return {
                rol for rol in tum_roller
                if rol not in havuz or pid in havuz[rol]
            }

        sonuc: Dict[str, tuple] = {}
        for rol in havuz:
            confined = {
                pid for pid in self.personeller
                if _calisabilir_roller(pid) == {rol}
            }
            if not confined:
                continue
            slot_sayisi = self.rol_slot_sayilari.get(rol, 0)
            arz_tipleri = {
                tip: slot_sayisi * self.tip_sayilari.get(tip, 0)
                for tip in GUN_TIPLERI
            }
            sonuc[rol] = (confined, arz_tipleri)
        return sonuc

    def _rol_transport_kisitlari_ekle(self, model, h, kisi_gun, penalties) -> Dict:
        """Rolü, aileyi ve binayı aynı gün seç. Eş slotlar tek kapasiteyi paylaşır.

        Ay toplamları tek başına aynı güne yığılan talepleri yakalayamaz.
        Birlikte tercihleri, bina ayrılığı ve taşma kotaları bu atamaların
        üzerinden hesaplanır. Son çizelgeye yalnız başlangıç önerisi aktarılır.
        """
        havuz = self._havuz_coz()
        pids = [p.id for p in self.personel_listesi]

        # Person-level role restrictions must be reflected in the target
        # transport as well as in the final day/slot model. Otherwise a target
        # can be assigned to a role that the same person can never perform.
        def _normalize_role(value):
            raw = str(value or '').strip()
            if not raw:
                return ''
            for gorev in self.gorevler:
                if raw in (gorev.ad, gorev.base_name, self._rol_adi(gorev)):
                    return self._rol_adi(gorev)
            return raw

        kisitli_map = {}
        for raw_pid, raw_kisit in (self.gorev_kisitlamalari or {}).items():
            pid = find_matching_id(raw_pid, self.personeller.keys())
            if pid is None:
                continue
            if isinstance(raw_kisit, dict):
                main_role = raw_kisit.get('gorevAdi')
                overflow_role = raw_kisit.get('tasmaGorevi')
                raw_distribution = raw_kisit.get('gunTipiDagilimi')
            else:
                main_role = raw_kisit
                overflow_role = None
                raw_distribution = None
            distribution = None
            if isinstance(raw_distribution, dict):
                distribution = {
                    tip: max(0, self._guvenli_int(raw_distribution.get(tip), 0))
                    for tip in GUN_TIPLERI
                }
            kisitli_map[pid] = {
                'main': _normalize_role(main_role),
                'overflow': _normalize_role(overflow_role),
                'ikinci': _normalize_role(self.personeller[pid].ikinci_tasma_gorevi
                                           or (raw_kisit.get('ikinciTasmaGorevi') if isinstance(raw_kisit, dict) else None)),
                'gun_tipleri': distribution,
            }

        exception_roles = {}
        for raw in self.kisitlama_istisnalari:
            if not isinstance(raw, dict):
                continue
            pid = find_matching_id(
                raw.get('personel_id', raw.get('personelId')),
                self.personeller.keys(),
            )
            if pid is None:
                continue
            try:
                gun = int(raw.get('gun', 0) or 0)
            except (TypeError, ValueError):
                continue
            role = _normalize_role(
                raw.get('istisna_gorev')
                or raw.get('istisnaGorev')
                or raw.get('gorevAdi')
            )
            if 1 <= gun <= self.gun_sayisi and role:
                exception_roles.setdefault((pid, gun), set()).add(role)

        def _role_allowed(pid, role, gun):
            p = self.personeller[pid]
            role = _normalize_role(role)
            yetkili = {
                _normalize_role(value)
                for value in (getattr(p, 'yetkili_gorevler', set()) or set())
                if _normalize_role(value)
            }
            if yetkili and role not in yetkili:
                return False

            if role in havuz and pid not in havuz[role]:
                return False

            restriction = kisitli_map.get(pid, {})
            main_role = _normalize_role(getattr(p, 'kisitli_gorev', '') or restriction.get('main'))
            overflow_role = _normalize_role(getattr(p, 'tasma_gorevi', '') or restriction.get('overflow'))
            exceptions = exception_roles.get((pid, gun), set())
            ikinci = restriction.get('ikinci') or p.ikinci_tasma_gorevi
            if not kisitli_goreve_uygun(role, main_role, overflow_role, exceptions, ikinci):
                return False
            return exclusive_goreve_uygun(
                role, main_role, overflow_role, self.kapali_roller, self.exclusive_roller,
                yetkili, pid in havuz.get(role, ()), ikinci,
            )

        # Aynı görevde yalnız belirli sütunlar adalet hesabına katılabilir.
        bolmeler = {}
        slot_bolme = {}
        for g in self.gorevler:
            key = (self._rol_adi(g), gorev_aile_anahtari(g), str(g.bina_id or 'ANA_BINA'),
                   g.adalet_hesabina_dahil)
            bolmeler[key] = bolmeler.get(key, 0) + 1
            slot_bolme[g.slot_idx] = key
        self.rol_tip_tavanlari = {
            pid: k['gun_tipleri'] for pid, k in kisitli_map.items()
            if k['gun_tipleri'] is not None and not k['overflow']
            and not any(kisi == pid for kisi, _ in exception_roles)
        }
        self.gun_rolleri = {}
        self.elle_kotalar = {}
        self.gun_aileleri = {}
        self.gorev_yukleri = []
        self.destek_puani = None
        if not bolmeler:
            return {}
        manuel = {}
        for atama in self.manuel_atamalar:
            pid = find_matching_id(atama.personel_id, self.personeller.keys())
            if pid is not None and atama.slot_idx in slot_bolme:
                manuel[pid, atama.gun] = slot_bolme[atama.slot_idx]

        tasan_roller = {k['main'] for k in kisitli_map.values() if k['main'] and k['overflow']}
        kota_gruplari = {
            pid: k['main'] for pid, k in kisitli_map.items()
            if k['main'] in tasan_roller or pid in self.nobet_sayilari
        }
        kota_degiskenleri = {pid: {} for pid in pids}
        adalet_degiskenleri = {pid: {} for pid in pids}
        ayri_gruplar = []
        for k in self.kurallar:
            if k.tur != 'ayri' or (k.politika == 'soft' and not k.asla_gevsetme):
                continue
            grup = {find_matching_id(raw, pids) for raw in k.kisiler} - {None}
            if len(grup) >= 2:
                ayri_gruplar.append(grup)
        # Aynı rolün üç sütunu tek karar değişkeni kullanabilir. Bu değişkeni
        # ayrı çalışma sınırında da grup başına yalnız bir kez say.
        ayri_bolmeler = [
            {slot_bolme[self.gorevler[s].slot_idx] for s in slots}
            for _, slots in ayri_kural_gruplari(self.gorevler)
        ] if ayri_gruplar else []
        tip_atamalari = {}
        for gun, tip in self.gun_tipleri.items():
            kapasite = {key: [] for key in bolmeler}
            bolme_atamalari = {}
            for pid in pids:
                secenekler = []
                sabit = manuel.get((pid, gun))
                if gun in self.personeller[pid].musait_gunler:
                    for key in bolmeler:
                        rol = key[0]
                        if sabit and key != sabit:
                            continue
                        if not _role_allowed(pid, rol, gun):
                            continue
                        secenekler.append(key)
                roller = []
                for key in secenekler:
                    rol, aile, bina, adalete_dahil = key
                    x = (kisi_gun[pid, gun] if len(secenekler) == 1
                         else model.NewBoolVar(f'rol_{pid}_{gun}_{rol}_{bina}'))
                    roller.append((rol, x))
                    self.gun_aileleri.setdefault((pid, gun, aile), []).append(x)
                    bolme_atamalari[pid, key] = x
                    kapasite[key].append(x)
                    kota_degiskenleri[pid].setdefault(rol, []).append(x)
                    if adalete_dahil:
                        adalet_degiskenleri[pid].setdefault(rol, []).append(x)
                    tip_atamalari.setdefault((pid, tip, rol), []).append(x)
                self.gun_rolleri[pid, gun] = roller
                if len(secenekler) != 1:
                    model.Add(sum(x for _, x in roller) == kisi_gun[pid, gun])
            for key, adet in bolmeler.items():
                model.Add(sum(kapasite[key]) == adet)
            for grup in ayri_gruplar:
                for bolme in ayri_bolmeler:
                    model.Add(sum(bolme_atamalari.get((pid, key), 0) for pid in grup for key in bolme) <= 1)

        self.destek_puani = ekip_destek_puani(
            model, self.ekipler, self.gun_tipleri, kisi_gun,
            lambda pid, gun: self.gun_rolleri[pid, gun],
        )
        for pid, kisit in kisitli_map.items():
            if kisit['gun_tipleri'] is not None:
                for tip, adet in kisit['gun_tipleri'].items():
                    model.Add(sum(tip_atamalari.get((pid, tip, kisit['main']), ())) <= adet)
        for raw_pid, kotalar in self.gorev_kota_overrides.items():
            pid = find_matching_id(raw_pid, pids)
            if pid is None:
                continue
            for rol, adet in kotalar.items():
                # Tanıda da modelle aynı kişi ve rolü kullan. Eş sütunlara
                # yazılan aynı kota, kişinin toplamına yalnızca bir kez girer.
                rol = _normalize_role(rol)
                self.elle_kotalar.setdefault(pid, {})[rol] = adet
                model.Add(sum(kota_degiskenleri[pid].get(rol, ())) == adet)
        for pid, ana in kota_gruplari.items():
            # Aynı hedefleri karşılayan seçeneklerde taşmayı birkaç kişide
            # toplamak yerine her ek taşmanın maliyetini artır.
            tasma_rolleri = {kisitli_map[pid]['overflow'], kisitli_map[pid]['ikinci']} - {ana, ''}
            tasma_atamalari = [x for rol in tasma_rolleri for x in kota_degiskenleri[pid].get(rol, ())]
            if tasma_atamalari:
                adet = model.NewIntVar(0, self.gun_sayisi, f'tasma_adet_{pid}')
                model.Add(adet == sum(tasma_atamalari))
                kare = model.NewIntVar(0, self.gun_sayisi ** 2, f'tasma_kare_{pid}')
                model.AddMultiplicationEquality(kare, [adet, adet])
                penalties.append(kare)
        # Kişinin toplamı serbest kalır. Birden çok yedek havuzunun her biri
        # kendi rol değişkenlerini sayar, manuel günler de bu toplamın içindedir.
        for p in self.personel_listesi:
            if self.kurum_profili == 'genel' and not p.esitlemeden_muaf:
                roller = {rol: sum(xs) for rol, xs in adalet_degiskenleri[p.id].items()}
                self.gorev_yukleri.extend(gorev_yuku_cezasi(model, p.id, roller, self.gun_sayisi))
            if p.yedek_sinirlari or p.ekip_destegi is not None or p.ikinci_tasma_gorevi:
                kota_gruplari.setdefault(p.id, p.kisitli_gorev)
            for rol, (alt, ust) in p.yedek_sinirlari.items():
                model.AddLinearConstraint(sum(kota_degiskenleri[p.id].get(rol, ())), alt, ust)
        if self.gorev_yukleri:
            penalties.append(sum(self.gorev_yukleri) * 2500)
        return {pid: (ana, kota_degiskenleri[pid]) for pid, ana in kota_gruplari.items()}

    @staticmethod
    def _gorev_kota_tanisi(p, rol_gunleri, kotalar, alt, ust):
        """Serbest bir rol varsa eksik nöbetler oradan tamamlanabilir."""
        kesin = {rol: kota for rol, kota in kotalar.items() if rol in rol_gunleri}
        toplam = sum(kesin.values())
        eksik = toplam < alt and len(kesin) == len(rol_gunleri)
        if not kesin or (not eksik and toplam <= ust):
            return None

        hedef = alt if eksik else ust
        aralik = str(alt) if alt == ust else f"{alt}–{ust}"
        tani = {
            "neden": "GOREV_KOTA_CAKISMASI", "personel_id": p.id,
            "baslik": "Görev kotası aylık nöbet sayısıyla çakışıyor",
            "alt": alt, "ust": ust, "kotalar": kesin,
        }
        if len(rol_gunleri) == 1:
            rol, kota = next(iter(kesin.items()))
            tani.update(gorev=rol, kota=kota, onerilen_kota=hedef)
            detay = (f"{p.ad} bu ay yalnızca {rol} görevini alabilir. "
                     f"Aylık nöbet sayısı {aralik}, elle girilen {rol} kotası {kota}.")
            oneri = (f"5. aşamada {p.ad} satırındaki {rol} hücresine {hedef} yazın "
                     "veya otomatik hesaplama için hücreyi boşaltın.")
        else:
            liste = ", ".join(f"{rol} {kota}" for rol, kota in kesin.items())
            detay = (f"{p.ad} için aylık nöbet sayısı {aralik}. "
                     f"Elle girilen kotaların toplamı {toplam} ({liste}).")
            islem = "artırın" if eksik else "azaltın"
            oneri = (f"5. aşamada bu kotaların toplamını en az {abs(hedef - toplam)} nöbet "
                     f"{islem} veya otomatik hesaplama için ilgili hücreleri boşaltın.")
        tani.update(detay=detay, oneriler=[oneri])
        return tani

    def _uygun_gunu_olmayan_kota_tanisi(self, p, rol, kota):
        """Yalnızca modelde hiç atama seçeneği olmayan pozitif kota için çağrılır."""
        tani = {
            "neden": "GOREV_KOTA_UYGUN_GUN_YOK", "personel_id": p.id,
            "gorev": rol, "kota": kota, "kotalar": {rol: kota},
            "baslik": "Elle girilen görev kotası karşılanamıyor",
        }
        detay = f"{p.ad} için elle {kota} {rol} nöbeti girildi. "
        if rol not in self.rol_slot_sayilari:
            detay += "Bu görev ayın görev listesinde bulunmuyor."
            oneri = "Görev listesini ve görev adını kontrol edin."
        elif rol in self.kapali_roller and rol not in (
                p.kisitli_gorev, p.tasma_gorevi, p.ikinci_tasma_gorevi):
            tani["neden"] = "GOREV_KOTA_KAPALI_EKIP"
            detay += (f"{rol} için “Sadece kendi aralarında dönsün” seçili. "
                      "Bu seçim açıkken yedek havuzuna eklemek tek başına görev yetkisi vermez.")
            oneri = (f"Yedekler de {rol} nöbeti tutacaksa Kısıtlar bölümünde bu seçimi "
                     f"kaldırın ve {rol} yedek havuzunu kontrol edin.")
        else:
            detay += f"Bu ay {rol} görevine atanabileceği gün yok."
            oneri = "Görev yetkisini, havuz üyeliğini, izinleri, mazeretleri ve sabit atamaları kontrol edin."
        tani.update(detay=detay, oneriler=[
            oneri, f"Kotayı kaldırmak için 5. aşamada {p.ad} satırındaki {rol} hücresini boşaltın.",
        ])
        return tani

    def _kota_gun_tanisi(self):
        """Kişi olmadan dolmayan ayrık günleri veya gün çiftlerini göster."""
        if not self.elle_kotalar:
            return None
        adaylar = {rol: {g: set() for g in sorted(self.gun_tipleri)} for rol in self.rol_slot_sayilari}
        for (kisi, gun), roller in self.gun_rolleri.items():
            for rol, _ in roller:
                adaylar[rol][gun].add(kisi)
        for pid, kotalar in self.elle_kotalar.items():
            for rol, kota in kotalar.items():
                if not kota or rol not in self.rol_slot_sayilari:
                    continue
                slot = self.rol_slot_sayilari[rol]
                aday = adaylar[rol]
                # En erken biten aralıktan başla. Her aralık farklı bir
                # nöbet gerektirmeli. Örtüşen çiftleri iki kez sayma.
                zorunlu = []
                son = 0
                for gun, bugun in aday.items():
                    if pid in bugun and len(bugun) == slot:
                        zorunlu.append(str(gun))
                        son = gun
                        continue
                    if pid not in bugun or len(bugun) > 2 * slot:
                        continue
                    for once in range(gun - 1, max(son, gun - self.ara_gun - 1), -1):
                        onceki = aday.get(once, set())
                        if len(onceki) < slot or len(bugun) < slot or pid not in onceki:
                            continue
                        # Ara gün istisnası olan diğer adaylar iki günü de tutabilir.
                        diger = (onceki | bugun) - {pid}
                        kapasite = len(diger) + sum(
                            (i, once, gun) in self.aragun_istisna_set for i in diger & onceki & bugun)
                        if kapasite == 2 * slot - 1:
                            zorunlu.append(f"{once}–{gun}")
                            son = gun
                            break
                if len(zorunlu) <= kota:
                    continue
                ad = self.personeller[pid].ad
                oneri = (f"{rol} için kayıtlı yedekleri kullanacaksanız “Sadece kendi aralarında dönsün” "
                         "seçimini bu görevin tüm kartlarında kaldırın." if rol in self.kapali_roller
                         else f"{rol} için bu tarihlerde görev alabilecek diğer kişileri kontrol edin.")
                return {
                    "neden": "GOREV_KOTA_GUN_EKSIK", "personel_id": pid, "gorev": rol,
                    "kota": kota, "gunler": zorunlu, "alt": len(zorunlu),
                    "baslik": f"{rol} kotası uygun günleri karşılamıyor",
                    "detay": (f"{ad} için elle girilen {rol} kotası {kota}. Mevcut ekip ve dinlenme "
                              f"kurallarıyla {', '.join(zorunlu)} günlerini karşılamak için bu kişiye "
                              f"en az {len(zorunlu)} nöbet düşüyor."),
                    "oneriler": [oneri, f"5. aşamada {ad} için {rol} kotasını ve diğer görev kotalarını birlikte kontrol edin."],
                }
        return None

    def _nobet_sayisi_kapasite_hatasi(self, sinirlar, kilitli_ids):
        """Olası rollerden güvenli alt/üst sınırlar çıkar. Taşma ve istisnaları da say."""
        if not self.nobet_sayilari and not self.elle_kotalar and not any(
                p.yedek_sinirlari for p in self.personel_listesi):
            return None
        slot_rol = {g.slot_idx: self._rol_adi(g) for g in self.gorevler}
        sabitler = {}
        for a in self.manuel_atamalar:
            sabitler.setdefault(a.personel_id, {})[a.gun] = slot_rol.get(a.slot_idx)
        adetler = {rol: [0, 0] for rol in self.rol_slot_sayilari}
        adaylar = {}
        for p in self.personel_listesi:
            alt = sinirlar[p.id]['uygulanan_alt_sinir']
            ust = sinirlar[p.id]['uygulanan_ust_sinir']
            if p.id in kilitli_ids:
                alt = ust = sum(p.hedef_tipler.values())
            rol_gunleri = {}
            for gun in self.gun_tipleri:
                for rol, _ in self.gun_rolleri.get((p.id, gun), ()):
                    rol_gunleri.setdefault(rol, set()).add(gun)
                    adaylar.setdefault((rol, gun), set()).add(p.id)
            sabit = sabitler.get(p.id, {})
            kotalar = self.elle_kotalar.get(p.id, {})
            for rol, kota in kotalar.items():
                if kota > 0 and rol not in rol_gunleri:
                    return self._uygun_gunu_olmayan_kota_tanisi(p, rol, kota)
            gerekli = len(sabit)
            for rol, (en_az, en_fazla) in p.yedek_sinirlari.items():
                sabit_adet = sum(r == rol for r in sabit.values())
                if sabit_adet > en_fazla:
                    return (f"{p.ad} için {rol} görevinde {sabit_adet} sabit nöbet var. "
                            f"Yedek üst sınırı {en_fazla}. Sabit nöbetleri veya sınırı kontrol edin.")
                gerekli += max(0, en_az - sabit_adet)
                if en_az and rol not in rol_gunleri:
                    return (f"{p.ad} için {rol} görevinde en az {en_az} yedek nöbet istendi. "
                            "Uygun gün yok. Görev yetkisini, izinleri ve “Sadece kendi aralarında dönsün” seçimini kontrol edin.")
                if rol in kotalar and not en_az <= kotalar[rol] <= en_fazla:
                    return (f"{p.ad} için {rol} görevinde elle girilen {kotalar[rol]} nöbet, "
                            f"yedek sınırının ({en_az}–{en_fazla}) dışında.")
            if kotalar:
                tani = self._gorev_kota_tanisi(p, rol_gunleri, kotalar, alt, ust)
                if tani:
                    return tani
            if p.yedek_sinirlari and gerekli > ust:
                return (f"{p.ad} için yedek alt sınırları ve sabit görevler en az {gerekli} nöbet gerektiriyor. "
                        f"Bu ay en fazla {ust} nöbet mümkün. Yedek sınırlarını, izinleri ve toplam hedefi kontrol edin.")
            for rol, gunler in rol_gunleri.items():
                en_az, en_fazla = p.yedek_sinirlari.get(rol, (0, ust))
                kapasite = min(ust, len(gunler), en_fazla)
                if rol in p.yedek_sinirlari:
                    # Diğer görevlerde sabitlenmiş tarihleri dinlenme hesabında
                    # tut, fakat bu görevin kullanılabilir günlerinden düş.
                    diger = sum(r != rol for r in sabit.values())
                    kapasite = min(kapasite, self._max_assignable_with_ara_gun(
                        gunler | set(sabit), sabit, p.id) - diger)
                    if en_az > kapasite or (len(rol_gunleri) == 1 and alt > kapasite):
                        return (f"{p.ad} için {rol} görevinde en az {max(en_az, alt if len(rol_gunleri) == 1 else 0)} "
                                f"nöbet gerekli. Yedek sınırı ve uygun günlerle en fazla {kapasite} nöbet mümkün.")
                adetler[rol][1] += kapasite
                adetler[rol][0] += max(en_az, alt if len(rol_gunleri) == 1 else 0)
        for rol, slot in self.rol_slot_sayilari.items():
            gereken = slot * self.gun_sayisi
            alt, ust = adetler[rol]
            if gereken < alt:
                return (f"{rol} için {gereken} nöbet var. Bu göreve en az {alt} nöbet girilmiş. "
                        f"Alt sınırları toplam {alt - gereken} nöbet azaltın veya taşma görevi seçin.")
            if gereken > ust:
                return (f"{rol} için {gereken} nöbet gerekiyor. Mevcut sınırlarla en fazla {ust} nöbet "
                        f"karşılanabilir. En az {gereken - ust} nöbet için üst sınırı artırın veya gruba kişi ekleyin.")
            eksik = [g for g in self.gun_tipleri if len(adaylar.get((rol, g), ())) < slot]
            if eksik:
                return (f"{rol} için şu günlerde yeterli uygun personel yok: {', '.join(map(str, eksik))}. "
                        "İzinleri, mazeretleri ve görev grubunu kontrol edin.")
        return None

    # Detay adalet geçişi taban/tavan süre bütçesi (saniye).
    DETAY_SURE_TABAN = 7
    DETAY_SURE_TAVAN = 30

    def _detay_cozum_sure_saniye(self) -> int:
        """Detay adalet geçişi için örnek boyutuna göre ADAPTİF süre bütçesi (sn).

        Küçük örnekler tavandan çok önce OPTIMAL'e ulaşıp erken durar → tavan
        onları etkilemez (mevcut çıktılar/testler değişmez). Büyük örnekler
        (ör. 50×31×6) sabit 7 sn'de FEASIBLE'da takılıp adaleti optimuma
        taşıyamıyordu; kişi×gün ölçeğiyle büyüyen tavan onlara daha fazla süre
        tanır. Fonksiyon timeout'ları (nobet_hedef_hesapla=300s, nobet_coz=540s)
        bol headroom sağlar; üst sınır (``DETAY_SURE_TAVAN``) latency'i korur.

        Güvenli: tavanı yükseltmek yalnız ÜST sınırı büyütür — CP-SAT OPTIMAL'i
        kanıtlayınca erken durduğundan hızlı çözülen örneklerin sonucu aynı kalır.
        """
        yuk = len(self.personel_listesi) * max(1, self.gun_sayisi)
        # Taban 7 sn; ~150 kişi-gün başına +1 sn; DETAY_SURE_TAVAN ile sınırlı.
        return int(min(self.DETAY_SURE_TAVAN, max(self.DETAY_SURE_TABAN, yuk // 150)))

    def _hesapla_kapasiteler(self):
        manuel_mazeret_onayli_gunler = {}
        for atama in self.manuel_atamalar:
            if not getattr(atama, 'mazeret_onayli', False):
                continue
            matched_id = find_matching_id(atama.personel_id, self.personeller.keys())
            if matched_id is not None:
                manuel_mazeret_onayli_gunler.setdefault(matched_id, set()).add(atama.gun)

        for p in self.personel_listesi:
            p.musait_tipler = {t: 0 for t in GUN_TIPLERI}
            p.musait_gunler = set()
            onayli_gunler = manuel_mazeret_onayli_gunler.get(p.id, set())
            for g, tip in self.gun_tipleri.items():
                if p.gun_musait(g, self.ara_gun, g in onayli_gunler):
                    p.musait_tipler[tip] += 1
                    p.musait_gunler.add(g)

    def _birlikte_ortak_musait_gunler_detay(self, grup_ids: List) -> List[tuple]:
        """Grubun aynı ailede gerçekten eşleşebildiği günleri ve tipleri döndür.

        Sadece takvim kesişimini saymak, görev yetkisi veya tek ailedeki fiziksel
        slot sayısı yetersiz olduğu halde birlikte kapasite varmış gibi görünür.
        Her gün için grup üyelerini aynı görev ailesindeki farklı slotlara
        eşleyen küçük bir bipartite matching uygulanır.
        """
        valid_ids = [pid for pid in grup_ids if pid in self.personeller]
        if len(valid_ids) < 2:
            return []
        ortak_gunler = []

        havuz = self._havuz_coz()
        exclusive_roller = set(self.exclusive_roller)
        manual_override_slots = set()
        for atama in self.manuel_atamalar:
            if not getattr(atama, 'mazeret_onayli', False):
                continue
            pid = find_matching_id(atama.personel_id, self.personeller.keys())
            if pid is not None:
                manual_override_slots.add((pid, int(atama.gun), int(atama.slot_idx)))

        def normalize_role(value):
            raw = str(value or '').strip()
            if not raw:
                return ''
            for gorev in self.gorevler:
                if raw in (gorev.ad, gorev.base_name, self._rol_adi(gorev)):
                    return self._rol_adi(gorev)
            return raw

        kisitli_map = {}
        for raw_pid, raw_kisit in (self.gorev_kisitlamalari or {}).items():
            pid = find_matching_id(raw_pid, self.personeller.keys())
            if pid is None:
                continue
            if isinstance(raw_kisit, dict):
                ana = raw_kisit.get('gorevAdi')
                tasma = raw_kisit.get('tasmaGorevi')
            else:
                ana, tasma = raw_kisit, None
            kisitli_map[pid] = (normalize_role(ana), normalize_role(tasma))

        exception_roles = {}
        for raw in self.kisitlama_istisnalari:
            if not isinstance(raw, dict):
                continue
            pid = find_matching_id(
                raw.get('personel_id', raw.get('personelId')),
                self.personeller.keys(),
            )
            try:
                gun = int(raw.get('gun', 0) or 0)
            except (TypeError, ValueError):
                continue
            role = normalize_role(
                raw.get('istisna_gorev')
                or raw.get('istisnaGorev')
                or raw.get('gorevAdi')
            )
            if pid is not None and role and gun > 0:
                exception_roles.setdefault((pid, gun), set()).add(role)

        def role_allowed(pid, role, gun):
            p = self.personeller[pid]
            role = normalize_role(role)
            yetkili = {
                normalize_role(value)
                for value in (getattr(p, 'yetkili_gorevler', set()) or set())
                if normalize_role(value)
            }
            if yetkili and role not in yetkili:
                return False
            allowed_ids = havuz.get(role)
            if allowed_ids is not None and pid not in allowed_ids:
                return False

            ana, tasma = kisitli_map.get(pid, ('', ''))
            ana = normalize_role(getattr(p, 'kisitli_gorev', '') or ana)
            tasma = normalize_role(getattr(p, 'tasma_gorevi', '') or tasma)
            if not kisitli_goreve_uygun(role, ana, tasma, exception_roles.get((pid, gun), ()), p.ikinci_tasma_gorevi):
                return False
            return exclusive_goreve_uygun(
                role, ana, tasma, self.kapali_roller, exclusive_roller,
                yetkili, pid in havuz.get(role, ()), p.ikinci_tasma_gorevi,
            )

        aile_slotlari = {}
        for slot_idx, gorev in enumerate(self.gorevler):
            aile_slotlari.setdefault(gorev_aile_anahtari(gorev), []).append(slot_idx)

        for gun, tip in self.gun_tipleri.items():
            if (
                tip not in GUN_TIPLERI
                or len(self.kvc_uyeleri.intersection(valid_ids) | self.sabit_kvc.get(gun, set())) > KVC_GUNLUK_SINIR
                or any(gun not in self.personeller[pid].musait_gunler for pid in valid_ids)
                or any((pid, gun) in self.birlikte_istisna_set for pid in valid_ids)
            ):
                continue

            for slot_list in aile_slotlari.values():
                if len(slot_list) < len(valid_ids):
                    continue
                adaylar = {
                    pid: [
                        slot_idx for slot_idx in slot_list
                        if (
                            self.personeller[pid].gun_musait(
                                gun, self.ara_gun, (pid, gun, slot_idx) in manual_override_slots
                            )
                            and role_allowed(pid, self._rol_adi(self.gorevler[slot_idx]), gun)
                        )
                    ]
                    for pid in valid_ids
                }
                if any(not slots for slots in adaylar.values()):
                    continue

                eslesme = {}

                def eslestir(pid, ziyaret_edilen):
                    for slot_idx in adaylar[pid]:
                        if slot_idx in ziyaret_edilen:
                            continue
                        ziyaret_edilen.add(slot_idx)
                        onceki_pid = eslesme.get(slot_idx)
                        if onceki_pid is None or eslestir(onceki_pid, ziyaret_edilen):
                            eslesme[slot_idx] = pid
                            return True
                    return False

                if all(eslestir(pid, set()) for pid in valid_ids):
                    ortak_gunler.append((gun, tip))
                    break
        return ortak_gunler

    def _birlikte_ortak_musait_tipler(self, grup_ids: List) -> Dict[str, int]:
        """Grubun aynı ailede gerçekten eşleşebildiği ortak gün tiplerini hesapla."""
        ortak = {t: 0 for t in GUN_TIPLERI}
        for _gun, tip in self._birlikte_ortak_musait_gunler_detay(grup_ids):
            if tip in ortak:
                ortak[tip] += 1
        return ortak

    @staticmethod
    def _guvenli_int(value, default: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError, OverflowError):
            return default

    @staticmethod
    def _gecmis_kullanilabilir_mi(personel: SolverPersonel) -> bool:
        durum = str(getattr(personel, 'gecmis_veri_durumu', 'bilinmiyor') or 'bilinmiyor').strip().lower()
        if durum not in {'tam', 'kismi'}:
            return False
        if bool(getattr(personel, 'esitlemeden_muaf', False)):
            return False
        donem = getattr(personel, 'gecmis_donem', None)
        if isinstance(donem, dict) and 'aylar' in donem and not donem['aylar']:
            return False
        return bool(getattr(personel, 'yillik_gerceklesen', None))

    def _adalet_katsayisi(self, personel: SolverPersonel, uyarilar: List[str]) -> tuple:
        raw = getattr(personel, 'is_yuku_katsayisi', 1.0)
        try:
            katsayi = float(raw)
        except (TypeError, ValueError, OverflowError):
            katsayi = 1.0
            uyarilar.append(f"{personel.ad}: geçersiz iş yükü katsayısı 1.0 kabul edildi")

        if not math.isfinite(katsayi):
            katsayi = 1.0
            uyarilar.append(f"{personel.ad}: sonlu olmayan iş yükü katsayısı 1.0 kabul edildi")
        katsayi = max(0.0, katsayi)
        if katsayi > ADALET_KATSAYI_UST_SINIR:
            uyarilar.append(
                f"{personel.ad}: iş yükü katsayısı {katsayi:g} → {ADALET_KATSAYI_UST_SINIR:g} sınırlandı"
            )
            katsayi = ADALET_KATSAYI_UST_SINIR

        agirlik = int(round(katsayi * ADALET_KATSAYI_OLCEGI))
        if katsayi > 0 and agirlik == 0:
            agirlik = 1
        return katsayi, agirlik

    def _gecmis_metrikleri(self, personel: SolverPersonel, uyarilar: List[str]) -> Dict[str, int]:
        raw = getattr(personel, 'yillik_gerceklesen', {}) or {}
        tipler = {}
        for tip in GUN_TIPLERI:
            deger = max(0, self._guvenli_int(raw.get(tip, 0), 0))
            if deger > ADALET_GECMIS_SAYI_UST_SINIR:
                uyarilar.append(
                    f"{personel.ad}: geçmiş {tip} değeri {deger} → {ADALET_GECMIS_SAYI_UST_SINIR} sınırlandı"
                )
                deger = ADALET_GECMIS_SAYI_UST_SINIR
            tipler[tip] = deger

        toplam = sum(tipler.values())
        we = sum(tipler.get(tip, 0) for tip in ['cum', 'cmt', 'pzr'])
        wd = sum(tipler.get(tip, 0) for tip in ['hici', 'prs'])
        saat = sum(tipler[tip] * self.saat[tip] for tip in GUN_TIPLERI)
        return {
            **tipler,
            'toplam': toplam,
            'saat': saat,
            'we': we,
            'wd': wd,
        }

    @staticmethod
    def _gecmis_ay_sayisi(personel: SolverPersonel) -> int:
        """Geçmiş yükünün kaç kayıtlı aya ait olduğunu döndürür.

        Arayüz, eksik ayları ``gecmis_donem.aylar`` ile açıkça taşır. Eski
        kayıtlar bu alanı içermiyorsa tek dönem varsayımı geriye dönük davranışı
        korur. Bu sayı geçmiş yükünün mevcut ay adaletini bastırmaması için
        tarihsel objective'te kullanılır.
        """
        donem = getattr(personel, 'gecmis_donem', None)
        aylar = donem.get('aylar') if isinstance(donem, dict) else None
        if isinstance(aylar, (list, tuple, set)):
            try:
                sayi = len({int(ay) for ay in aylar if 1 <= int(ay) <= 12})
            except (TypeError, ValueError, OverflowError):
                sayi = 0
            if sayi > 0:
                return sayi
        return 1

    def _max_assignable_with_ara_gun(self, gunler, zorunlu_gunler=None, personel_id=None) -> int:
        uygun_gunler = sorted({int(gun) for gun in gunler})
        zorunlu = sorted({int(gun) for gun in (zorunlu_gunler or [])})
        if any(gun not in uygun_gunler for gun in zorunlu):
            return -1
        if self.ara_gun <= 0:
            return len(uygun_gunler)

        for idx, gun1 in enumerate(zorunlu):
            for gun2 in zorunlu[idx + 1:]:
                if gun2 - gun1 > self.ara_gun:
                    break
                if (personel_id, gun1, gun2) not in self.aragun_istisna_set:
                    return -1

        adaylar = [
            gun for gun in uygun_gunler
            if gun not in zorunlu
            and all(
                abs(gun - sabit_gun) > self.ara_gun
                or (personel_id, min(gun, sabit_gun), max(gun, sabit_gun)) in self.aragun_istisna_set
                for sabit_gun in zorunlu
            )
        ]
        if any(pid == personel_id for pid, _, _ in self.aragun_istisna_set):
            durumlar = {(): 0}
            zorunlu_set = set(zorunlu)
            def cakisir(a, b):
                return abs(a - b) <= self.ara_gun and (
                    personel_id, min(a, b), max(a, b)
                ) not in self.aragun_istisna_set
            for gun in uygun_gunler:
                yeni = {}
                for yakin, toplam in durumlar.items():
                    etkin = tuple(g for g in yakin if gun - g <= self.ara_gun)
                    if gun not in zorunlu_set:
                        yeni[etkin] = max(yeni.get(etkin, -1), toplam)
                    if all(not cakisir(gun, g) for g in etkin):
                        secili = etkin + (gun,)
                        yeni[secili] = max(yeni.get(secili, -1), toplam + 1)
                durumlar = yeni
                if len(durumlar) > 50000:
                    return len(zorunlu) + len(adaylar)
            return max(durumlar.values(), default=0)
        secilen = list(zorunlu)
        for gun in adaylar:
            if all(
                abs(gun - mevcut) > self.ara_gun
                or (personel_id, min(gun, mevcut), max(gun, mevcut)) in self.aragun_istisna_set
                for mevcut in secilen
            ):
                secilen.append(gun)
        return len(secilen)

    def _gun_tipi_dengesi(self, pid, sapmalar, sabit_gunler, ust_sinir, kilitli):
        """Tarihsel açığı görünür tut. Aynı sınıftaki uygun günlere yalnız
        esnek tercih ver. Gerçek gün tipini ve toplam nöbet sayısını değiştirme.
        """
        adaylar = {tip: 0 for tip in GUN_TIPLERI}
        sabit = {tip: 0 for tip in GUN_TIPLERI}
        for gun, tip in self.gun_tipleri.items():
            if not self.gun_rolleri.get((pid, gun)):
                continue
            if any(0 < abs(gun - d) <= self.ara_gun and
                   (pid, min(d, gun), max(d, gun)) not in self.aragun_istisna_set
                   for d in sabit_gunler):
                continue
            adaylar[tip] += 1
            if gun in sabit_gunler:
                sabit[tip] += 1
        for tip, cap in self.rol_tip_tavanlari.get(pid, {}).items():
            adaylar[tip] = min(adaylar[tip], cap)
        # Bir ayın eksiği sınırsız sayıda ek göreve dönüşmesin. Kaynak
        # başına en fazla bir nöbetin kesirli payını benzer türe yönlendir.
        tercihler = {}
        if not kilitli and ust_sinir > len(sabit_gunler):
            for sinif in (('hici', 'prs'), ('cum', 'cmt', 'pzr')):
                for kaynak in sorted(sinif, key=lambda t: sapmalar.get((pid, t), 0)):
                    fark = sapmalar.get((pid, kaynak), 0)
                    if fark >= 0 or adaylar[kaynak] or not self.tip_slotlari[kaynak]:
                        continue
                    secenekler = [
                        tip for tip in sinif if adaylar[tip] > sabit[tip]
                        and sapmalar.get((pid, tip), 0) <= 0
                        and tip not in tercihler.values()
                    ]
                    if secenekler:
                        tercihler[kaynak] = min(secenekler, key=lambda tip: (
                            abs(self.saat[kaynak] - self.saat[tip]), sapmalar.get((pid, tip), 0),
                            -adaylar[tip],
                        ))
        return adaylar, tercihler

    def _sirala_birlikte_gruplari(self):
        """Birlikte gruplarını toplam mazeret sayısına göre sırala (en mazeretli grup önce)"""
        if not self.birlikte_kurallar:
            return

        def grup_mazeret_skoru(kural):
            toplam = 0
            for pid in kural.kisiler:
                p = self.personeller.get(pid)
                if p:
                    toplam += len(p.mazeret_gunleri)
            return toplam

        self.birlikte_kurallar.sort(key=grup_mazeret_skoru, reverse=True)

    def hesapla(self) -> HedefSonuc:
        """
        ÜÇLÜ DENGELEME SİSTEMİ
        1. Sayı Dengesi (Kelepçe) - Makas açılmasın
        2. Saat Dengesi - Yorgunluk eşitlensin
        3. WE/WD Dengesi - Hafta sonu adil dağılsın
        """
        n = len(self.personel_listesi)
        if n == 0:
            return HedefSonuc(False, [], [], {}, {}, "Personel yok")

        self._sirala_birlikte_gruplari()

        # --- 1. HEDEF VE ORTALAMA ANALİZİ ---

        # A) SAYI ORTALAMASI
        avg_count_float = self.toplam_slot / n
        avg_count_floor = int(avg_count_float)
        HARD_CAP = self.gun_sayisi

        # B) SAAT ORTALAMASI
        total_hours_needed = sum(self.tip_slotlari[tip] * self.saat[tip] for tip in GUN_TIPLERI)
        avg_hours = int(total_hours_needed / n)

        # C) HAFTA SONU ORANI
        we_tipleri = ['cum', 'cmt', 'pzr']
        wd_tipleri = ['hici', 'prs']
        total_we_slots = sum(self.tip_slotlari[tip] for tip in we_tipleri)
        total_wd_slots = sum(self.tip_slotlari[tip] for tip in wd_tipleri)

        # Görev kısıtlamalı kişilerin kapasite sınırları (taşma görevi dahil)
        kisitli_kapasite = {}
        for pid, kisit_bilgi in self.gorev_kisitlamalari.items():
            # Yeni format: dict, eski format: str (geriye uyumluluk)
            if isinstance(kisit_bilgi, dict):
                ana_gorev = kisit_bilgi.get("gorevAdi", "")
                tasma = kisit_bilgi.get("tasmaGorevi")
            else:
                ana_gorev = kisit_bilgi
                tasma = None
            slot_sayisi = sum(1 for g in self.gorevler if g.base_name == ana_gorev or g.ad == ana_gorev)
            if tasma:
                slot_sayisi += sum(1 for g in self.gorevler if g.base_name == tasma or g.ad == tasma)
            if isinstance(kisit_bilgi, dict) and kisit_bilgi.get("ikinciTasmaGorevi"):
                slot_sayisi += self.rol_slot_sayilari.get(kisit_bilgi["ikinciTasmaGorevi"], 0)
            if slot_sayisi > 0:
                kisitli_kapasite[pid] = slot_sayisi * self.gun_sayisi

        # Manuel atama sayacı
        manuel_sayac = {p.id: {tip: 0 for tip in GUN_TIPLERI} for p in self.personel_listesi}
        manuel_gunler = {p.id: [] for p in self.personel_listesi}
        manuel_atama_map = {p.id: [] for p in self.personel_listesi}
        for m in self.manuel_atamalar:
            if m.personel_id is None:
                continue
            tip = self.gun_tipleri.get(m.gun, 'hici')
            matched_id = find_matching_id(m.personel_id, manuel_sayac.keys())
            if matched_id is not None:
                manuel_sayac[matched_id][tip] += 1
                manuel_gunler[matched_id].append(m.gun)
                manuel_atama_map[matched_id].append(m)

        adalet_uyarilari = []
        katsayi_map = {}
        agirlik_map = {}
        gecmis_metrikleri = {}
        gecmis_karsilastirma_metrikleri = {}
        for p in self.personel_listesi:
            katsayi, agirlik = self._adalet_katsayisi(p, adalet_uyarilari)
            katsayi_map[p.id] = katsayi
            agirlik_map[p.id] = agirlik
            gecmis_metrikleri[p.id] = self._gecmis_metrikleri(p, adalet_uyarilari)
            # Kayıtlı ay sayıları farklıysa mutlak yıllık toplamları doğrudan
            # karşılaştırmak eksik geçmişi olan kişiyi yapay biçimde avantajlı
            # veya dezavantajlı yapar. Tarihsel objective ay başına ortalama
            # üzerinden çalışır. Ham toplamlar raporlama için korunur.
            ay_sayisi = max(1, self._gecmis_ay_sayisi(p))
            gecmis_karsilastirma_metrikleri[p.id] = {
                boyut: deger / ay_sayisi
                for boyut, deger in gecmis_metrikleri[p.id].items()
            }

        # Başlangıç hedefleri + kilitli hedef uygulaması
        kilitli_ids = set()
        kilitli_toplam_slot = 0  # Kilitli kişilerin kapladığı toplam slot
        for p in self.personel_listesi:
            pid = p.id
            matched_kilitli = find_matching_id(pid, self.kilitli_hedefler.keys())
            if matched_kilitli is not None:
                # Kilitli kişi: hedefi frontend'den gelen sabit değere ayarla
                kilitli = self.kilitli_hedefler[matched_kilitli]
                p.hedef_tipler = {
                    tip: self._guvenli_int(kilitli.get(tip, 0), 0)
                    for tip in GUN_TIPLERI
                }
                kilitli_ids.add(pid)
                kilitli_toplam_slot += sum(p.hedef_tipler.values())
            else:
                p.hedef_tipler = {tip: manuel_sayac[pid][tip] for tip in GUN_TIPLERI}

        # Kilitli kişiler çıkarıldıktan sonra kalan slotlar üzerinden ortalamayı yeniden hesapla
        kilitsiz_personel = [p for p in self.personel_listesi if p.id not in kilitli_ids]
        kalan_slot = self.toplam_slot - kilitli_toplam_slot
        n_kilitsiz = len(kilitsiz_personel)
        if n_kilitsiz > 0:
            avg_count_float = kalan_slot / n_kilitsiz
            avg_count_floor = int(avg_count_float)

        # --- 2. OR-TOOLS MODELİ ---
        cp = _get_cp_model()
        model = cp.CpModel()

        h = {}  # h[pid, tip]: Kişinin o tipteki nöbet sayısı
        t = {}  # t[pid]: Kişinin toplam nöbet sayısı
        total_h_hours = {}  # Kişinin toplam saati
        total_h_we = {}     # Kişinin toplam WE sayısı
        total_h_wd = {}     # Kişinin toplam WD sayısı

        penalties = []
        oncelikli_penalties = []
        birlikte_debug = []
        personel_sinirlar = {}
        def engel(mesaj, tani=None):
            # Girdiyle kanıtlanan çelişki, süre aşımıyla karıştırılmamalı.
            return HedefSonuc(False, [], [], {}, {
                'status': 'INFEASIBLE', 'karar_durumu': 'INFEASIBLE',
                **({'hedef_tanisi': tani} if tani else {}),
                'adalet': {'sinirlar': personel_sinirlar, 'uyarilar': adalet_uyarilari},
            }, mesaj)

        for gun, sabit in sorted(self.sabit_kvc.items()):
            if len(sabit) > KVC_GUNLUK_SINIR:
                return engel(kvc_sabit_atama_hatasi(gun, len(sabit)))

        # 112 mesai borcu hedefleri: {pid: min_nobet}. Alt sınır olarak
        # dayatılmaz; 4b bloğunda ceza değişkenine bağlanır (soft).
        mesai_min_hedefleri = {}

        for p in self.personel_listesi:
            pid = p.id
            is_kilitli = pid in kilitli_ids

            # Kişinin kapasitesi
            max_kapasite = sum(p.musait_tipler.get(tip, 0) for tip in GUN_TIPLERI)
            tekil_manuel_gunler = set(manuel_gunler[pid])
            if len(tekil_manuel_gunler) != len(manuel_gunler[pid]):
                return engel(f"Aynı kişiye aynı gün birden fazla manuel görev atanmış: {p.ad}")
            for atama in manuel_atama_map[pid]:
                if p.ay_basi_dinlenmede(atama.gun, self.ara_gun):
                    return engel(f"{p.ad} için {atama.gun}. gün önceki ayın son nöbetiyle çakışıyor.")
                if atama.gun not in p.mazeret_gunleri:
                    continue
                if not getattr(atama, 'mazeret_onayli', False):
                    return engel(f"Manuel atama mazeretli günde ve onaysız: {p.ad} / gün={atama.gun}")

            ara_gun_kapasitesi = self._max_assignable_with_ara_gun(
                p.musait_gunler,
                tekil_manuel_gunler,
                personel_id=pid,
            )
            if ara_gun_kapasitesi < 0:
                return engel(f"Manuel atamalar ara gün kuralıyla çakışıyor: {p.ad} / ara_gün={self.ara_gun}")
            max_kapasite = min(max_kapasite, ara_gun_kapasitesi)

            # Görev kısıtlaması varsa kapasiteyi sınırla
            matched_kisitli = find_matching_id(pid, kisitli_kapasite.keys())
            if matched_kisitli is not None:
                max_kapasite = min(max_kapasite, kisitli_kapasite[matched_kisitli])

            manuel_total = sum(manuel_sayac[pid].values())
            max_nobet_raw = getattr(p, 'max_nobet', None)
            max_nobet = None if max_nobet_raw is None else max(0, self._guvenli_int(max_nobet_raw, 0))

            if self.kurum_profili == "112":
                # 112: min nöbet mesai saatinden türetilir (soft alt sınır).
                min_nobet = self._mesai_min_nobet(p)
            else:
                # Genel: frontend'den gelen sabit min (hard alt sınır — mevcut davranış).
                min_nobet = max(0, self._guvenli_int(getattr(p, 'min_nobet', 0), 0))
                if max_nobet is not None and max_nobet < min_nobet:
                    return engel(f"Min/max nöbet sınırı geçersiz: {p.ad} / min={min_nobet} max={max_nobet}")

            ust_sinir = max_kapasite
            if max_nobet is not None:
                ust_sinir = min(ust_sinir, max_nobet)

            # 112'de min GERÇEKTEN soft: alt sınıra hiç girmez. Kişi bazında
            # kırpmak yetmiyordu — mesai taleplerinin TOPLAMI slot arzını
            # aştığında (personel > slot/min olan her 112 kadrosunda aşar)
            # alt sınırlar sum(t)==toplam_slot ile çakışıp modeli kırıyordu.
            # Bunun yerine 4b bloğunda ceza değişkenine bağlanır; açık çözüm
            # sonrası gerçekleşen değerden hesaplanır.
            if self.kurum_profili == "112":
                mesai_min_hedefleri[pid] = min_nobet
                alt_sinir = manuel_total
            else:
                alt_sinir = max(manuel_total, min_nobet)

            # Aylık sayıyı gün tiplerine bölmeden modele ver. 112'de de bu,
            # mesai borcundan farklı olarak kullanıcının kesin sınırıdır.
            aralik = p.etkin_nobet_araligi() if p.aylik_alt_sinir_payi else self.nobet_sayilari.get(pid)
            if aralik:
                alt_sinir = max(alt_sinir, aralik[0])
                ust_sinir = min(ust_sinir, aralik[1])
                if alt_sinir > ust_sinir:
                    if manuel_total > aralik[1]:
                        return engel(f"{p.ad} için {manuel_total} sabit nöbet var. "
                                     f"Nöbet sayısı en fazla {aralik[1]} seçildi.")
                    if aralik[0] > max_kapasite:
                        return engel(f"{p.ad} için en az {aralik[0]} nöbet istendi. "
                                     f"İzin, mazeret ve ara gün kurallarıyla en fazla {max_kapasite} nöbet mümkün.")
                    return engel(f"{p.ad} için görevdeki nöbet sayısı personel kartındaki sınırlarla çakışıyor.")

            personel_sinirlar[pid] = {
                'manuel_alt_sinir': manuel_total,
                'min_nobet': min_nobet,
                'mesai_min': min_nobet if self.kurum_profili == "112" else 0,
                'min_nobet_acigi': 0,   # çözümden sonra doldurulur
                'max_nobet': max_nobet,
                'kapasite': max_kapasite,
                'ara_gun_kapasitesi': ara_gun_kapasitesi,
                'uygulanan_alt_sinir': alt_sinir,
                'uygulanan_ust_sinir': ust_sinir,
            }

            if alt_sinir > ust_sinir:
                return engel(f"Personel hedef kapasitesi yetersiz: {p.ad} / alt={alt_sinir} üst={ust_sinir}")

            if is_kilitli:
                # KİLİTLİ KİŞİ: Sabit değer (Hard Constraint)
                kilitli_val = p.hedef_tipler
                kilitli_total = 0
                for tip in GUN_TIPLERI:
                    val = self._guvenli_int(kilitli_val.get(tip, 0), 0)
                    if val < manuel_sayac[pid][tip]:
                        return engel(f"Kilitli hedef manuel atamanın altında: {p.ad} / {tip}")
                    if val > p.musait_tipler.get(tip, 0):
                        return engel(f"Kilitli hedef gün tipi kapasitesini aşıyor: {p.ad} / {tip}")
                    h[pid, tip] = model.NewIntVar(val, val, f'h_{pid}_{tip}_LOCKED')
                    kilitli_total += val
                if kilitli_total < alt_sinir or kilitli_total > ust_sinir:
                    if aralik and not aralik[0] <= kilitli_total <= aralik[1]:
                        return engel(f"{p.ad} için kilitli hedef {kilitli_total} nöbet. "
                                     "Kilitli hedefi veya görev kısıtlamasındaki nöbet sayısını değiştirin.")
                    return engel(f"Kilitli hedef min/max veya kapasite sınırı dışında: {p.ad} / hedef={kilitli_total}")
                t[pid] = model.NewIntVar(kilitli_total, kilitli_total, f't_{pid}_LOCKED')
                model.Add(sum(h[pid, tip] for tip in GUN_TIPLERI) == t[pid])
                total_h_hours[pid] = sum(h[pid, tip] * self.saat[tip] for tip in GUN_TIPLERI)
                total_h_we[pid] = sum(h[pid, tip] for tip in we_tipleri)
                total_h_wd[pid] = sum(h[pid, tip] for tip in wd_tipleri)
                continue

            # Gün tipi değişkenleri
            for tip in GUN_TIPLERI:
                manuel_count = manuel_sayac[pid][tip]
                musait_sayisi = p.musait_tipler.get(tip, 0)

                if manuel_count > musait_sayisi:
                    return engel(f"Manuel atama kapasiteyi aşıyor: {p.ad} / {tip}")

                h[pid, tip] = model.NewIntVar(manuel_count, musait_sayisi, f'h_{pid}_{tip}')

            # Manuel atamalar kullanıcının bilinçli tercihi olabilir; bu yüzden
            # adalet cap'i, zaten yapılmış manuel nöbetlerin altına inmemeli.
            if manuel_total > max_kapasite:
                return engel(f"Manuel atama toplam kapasiteyi aşıyor: {p.ad} / manuel={manuel_total} kapasite={max_kapasite}")

            t[pid] = model.NewIntVar(alt_sinir, ust_sinir, f't_{pid}')

            # Toplam nöbet sayısı eşitliği
            model.Add(sum(h[pid, tip] for tip in GUN_TIPLERI) == t[pid])

            # Saat ve WE toplamları
            total_h_hours[pid] = sum(h[pid, tip] * self.saat[tip] for tip in GUN_TIPLERI)
            total_h_we[pid] = sum(h[pid, tip] for tip in we_tipleri)
            total_h_wd[pid] = sum(h[pid, tip] for tip in wd_tipleri)

        # --- 4. ZORUNLU KISITLAR ---
        aylik_alt_sinir_kisitlari(model, self.personel_listesi, t)
        pids = [p.id for p in self.personel_listesi]
        gunler = sorted(self.gun_tipleri.keys())
        kisi_gun = {}

        kvc_min = sum(
            sum(self.personeller[pid].hedef_tipler.values()) if pid in kilitli_ids
            else personel_sinirlar[pid]['uygulanan_alt_sinir']
            for pid in self.kvc_uyeleri
        )
        kvc_kapasite = KVC_GUNLUK_SINIR * len(gunler)
        if kvc_min > kvc_kapasite:
            return engel(f"KVC ekibine en az {kvc_min} nöbet gerekiyor. Günlük en fazla "
                         f"{KVC_GUNLUK_SINIR} kişiyle bu ay en fazla {kvc_kapasite} nöbet mümkün. "
                         "Alt sınırları ve kilitli hedefleri kontrol edin.")

        for p in self.personel_listesi:
            pid = p.id
            manuel_gun_set = set(manuel_gunler[pid])
            for gun in gunler:
                var = model.NewBoolVar(f'kisi_gun_{pid}_{gun}')
                kisi_gun[pid, gun] = var
                if gun not in p.musait_gunler:
                    model.Add(var == 0)
                if gun in manuel_gun_set:
                    model.Add(var == 1)

            model.Add(t[pid] == sum(kisi_gun[pid, gun] for gun in gunler))
            for tip in GUN_TIPLERI:
                tip_gunleri = [gun for gun in gunler if self.gun_tipleri.get(gun) == tip]
                model.Add(h[pid, tip] == sum(kisi_gun[pid, gun] for gun in tip_gunleri))

            if self.ara_gun > 0:
                for idx, gun1 in enumerate(gunler):
                    for gun2 in gunler[idx + 1:]:
                        if gun2 - gun1 > self.ara_gun:
                            break
                        if (pid, gun1, gun2) not in self.aragun_istisna_set:
                            model.Add(kisi_gun[pid, gun1] + kisi_gun[pid, gun2] <= 1)

        # Her gün tanımlı tüm görev slotları kadar farklı personel seçilmeli.
        for gun in gunler:
            model.Add(sum(kisi_gun[pid, gun] for pid in pids) == self.slot_sayisi)
        for sinir in kvc_gunluk_sinirlari(self.kvc_uyeleri, gunler, kisi_gun):
            model.Add(sinir)

        # Toplam slot tutmalı
        model.Add(sum(t[pid] for pid in pids) == self.toplam_slot)

        # Gün tipi toplamları tutmalı
        for tip in GUN_TIPLERI:
            model.Add(sum(h[pid, tip] for pid in pids) == self.tip_slotlari[tip])

        # Kişi-gün-görev birleşik kapasite: role hapsedilmiş kişilerin gün tipi
        # bazındaki hedefi, rolün o tipteki fiziksel slot arzını aşamaz
        # (güvenli üst sınır kesidi; gün tipi sınırları toplamı da kapsar).
        for rol, (uyeler, arz_tipleri) in self._havuz_arz_kapasiteleri().items():
            uygun_uyeler = [pid for pid in uyeler if pid in t]
            if not uygun_uyeler:
                continue
            for tip, arz_tip in arz_tipleri.items():
                model.Add(sum(h[pid, tip] for pid in uygun_uyeler) <= arz_tip)

        kota_degiskenleri = self._rol_transport_kisitlari_ekle(model, h, kisi_gun, penalties)
        sayi_hatasi = self._nobet_sayisi_kapasite_hatasi(personel_sinirlar, kilitli_ids)
        if isinstance(sayi_hatasi, dict):
            mesaj = " ".join([sayi_hatasi["detay"], *sayi_hatasi["oneriler"]])
            return engel(mesaj, sayi_hatasi)
        if sayi_hatasi:
            return engel(sayi_hatasi)

        # --- 4b. 112 MESAİ MİN NÖBETİ (SOFT) ---
        # Alt sınır olarak dayatılmaz: mesai borçlarının toplamı slot arzını
        # aşabilir ve aştığında model kırılırdı. Eksik kalan her nöbet
        # cezalandırılır — çizelge üretilir, açık kullanıcıya raporlanır.
        for pid, mesai_min in mesai_min_hedefleri.items():
            if mesai_min <= 0 or pid not in t:
                continue
            eksik = model.NewIntVar(0, mesai_min, f'mesai_min_eksik_{pid}')
            model.Add(eksik >= mesai_min - t[pid])
            oncelikli_penalties.append(eksik * WEIGHT_MESAI_MIN)

        # --- 5. AYLIK KATSAYI VE TARİHSEL BORÇ ADALETİ ---
        current_dimensions = {
            'toplam': {pid: t[pid] for pid in pids},
            'saat': {pid: total_h_hours[pid] for pid in pids},
            'we': {pid: total_h_we[pid] for pid in pids},
            'wd': {pid: total_h_wd[pid] for pid in pids},
        }
        for tip in GUN_TIPLERI:
            current_dimensions[tip] = {pid: h[pid, tip] for pid in pids}

        max_saat_degeri = max(self.saat.values()) if self.saat else 0
        person_dimension_bounds = {}
        person_dimension_lower = {}
        for p in self.personel_listesi:
            pid = p.id
            kisi_ust = personel_sinirlar[pid]['uygulanan_ust_sinir']
            manuel_tipler = manuel_sayac[pid]
            if pid in kilitli_ids:
                kilitli_tipler = {
                    tip: int(p.hedef_tipler.get(tip, 0))
                    for tip in GUN_TIPLERI
                }
                kilitli_toplam = sum(kilitli_tipler.values())
                kilitli_saat = sum(kilitli_tipler[tip] * self.saat[tip] for tip in GUN_TIPLERI)
                kilitli_we = sum(kilitli_tipler[tip] for tip in we_tipleri)
                kilitli_wd = sum(kilitli_tipler[tip] for tip in wd_tipleri)
                person_dimension_lower[pid] = {
                    **kilitli_tipler,
                    'toplam': kilitli_toplam,
                    'saat': kilitli_saat,
                    'we': kilitli_we,
                    'wd': kilitli_wd,
                }
                person_dimension_bounds[pid] = dict(person_dimension_lower[pid])
                continue

            person_dimension_lower[pid] = {
                **manuel_tipler,
                'toplam': personel_sinirlar[pid]['uygulanan_alt_sinir'],
                'saat': sum(manuel_tipler[tip] * self.saat[tip] for tip in GUN_TIPLERI),
                'we': sum(manuel_tipler[tip] for tip in we_tipleri),
                'wd': sum(manuel_tipler[tip] for tip in wd_tipleri),
            }
            person_dimension_bounds[pid] = {
                'toplam': kisi_ust,
                'saat': kisi_ust * max_saat_degeri,
                'we': min(kisi_ust, sum(p.musait_tipler.get(tip, 0) for tip in we_tipleri)),
                'wd': min(kisi_ust, sum(p.musait_tipler.get(tip, 0) for tip in wd_tipleri)),
                **{
                    tip: min(kisi_ust, p.musait_tipler.get(tip, 0))
                    for tip in GUN_TIPLERI
                },
            }

        def add_abs_penalty(name, expression, upper_bound, multiplier):
            if upper_bound <= 0 or multiplier <= 0:
                return None
            fark = model.NewIntVar(0, int(upper_bound), name)
            model.Add(fark >= expression)
            model.Add(fark >= -expression)
            ceza = fark * multiplier
            penalties.append(ceza)
            return ceza

        tarihsel_gruplar = {}
        for p in self.personel_listesi:
            if (
                self._gecmis_kullanilabilir_mi(p)
                and agirlik_map[p.id] > 0
                and person_dimension_bounds[p.id]['toplam'] > 0
            ):
                grup = str(getattr(p, 'adalet_grubu', 'normal') or 'normal')
                tarihsel_gruplar.setdefault(grup, []).append(p.id)
                if str(getattr(p, 'gecmis_veri_durumu', '')).strip().lower() == 'kismi':
                    adalet_uyarilari.append(
                        f"{p.ad}: yalnız kayıtlı aylar tarihsel kıyaslamaya dahil edildi"
                    )

        tarihsel_karsilastirilan_ids = set()
        for grup, grup_ids in sorted(tarihsel_gruplar.items()):
            if len(grup_ids) < 2:
                adalet_uyarilari.append(
                    f"{grup}: tarihsel kıyaslama için en az iki karşılaştırılabilir personel gerekli"
                )
                continue
            tarihsel_karsilastirilan_ids.update(grup_ids)

        aylik_aktif_ids = [
            p.id for p in self.personel_listesi
            if (
                not bool(getattr(p, 'esitlemeden_muaf', False))
                and agirlik_map[p.id] > 0
                and person_dimension_bounds[p.id]['toplam'] > 0
            )
        ]
        aylik_aktif_toplam_agirlik = sum(agirlik_map[pid] for pid in aylik_aktif_ids)

        # Aylık pay sabit toplamdan hesaplanır. Manuel nöbetlerin hem sayısı
        # hem saati bu paya dahildir. Kilitli paylar kalan arzdan düşülür.
        aylik_ids = list(aylik_aktif_ids)
        aylik_esnek_ids = [
            pid for pid in aylik_ids
            if person_dimension_bounds[pid]['toplam'] > person_dimension_lower[pid]['toplam']
        ]
        aylik_esnek_agirlik = sum(agirlik_map[pid] for pid in aylik_esnek_ids)
        aylik_arz = dict(self.tip_slotlari, toplam=self.toplam_slot,
                        saat=total_hours_needed, we=total_we_slots, wd=total_wd_slots)
        saat_adimi = math.gcd(*(self.saat[tip] for tip in GUN_TIPLERI if self.tip_slotlari[tip])) or 1
        bantlar = {}
        # Yüksek geçmiş yükü için tek ayda tüm farkı kapatmak yerine,
        # aylık ortalamadan sapmayı bir kayıtlı ay ölçeğinde dengele.
        gecmis_sapma = {}
        for grup_ids in tarihsel_gruplar.values():
            if len(grup_ids) < 2:
                continue
            for boyut in current_dimensions:
                # Bu ayın mazereti geçmişteki gün tipi kıyas grubunu değiştirmez.
                uygun = grup_ids if boyut in GUN_TIPLERI else [
                    pid for pid in grup_ids if person_dimension_bounds[pid][boyut] > 0
                ]
                if len(uygun) < 2:
                    continue
                toplam = sum(gecmis_karsilastirma_metrikleri[pid][boyut] for pid in uygun)
                agirlik = sum(agirlik_map[pid] for pid in uygun)
                for pid in uygun:
                    gecmis_sapma[pid, boyut] = (
                        gecmis_karsilastirma_metrikleri[pid][boyut]
                        - toplam * agirlik_map[pid] / agirlik
                    )

        tip_adaylari = {}
        telafi_tercihleri = {}
        for pid in pids:
            tip_adaylari[pid], telafi_tercihleri[pid] = self._gun_tipi_dengesi(
                pid, gecmis_sapma, set(manuel_gunler[pid]),
                person_dimension_bounds[pid]['toplam'], pid in kilitli_ids,
            )
            for kaynak, alternatif in telafi_tercihleri[pid].items():
                # Aynı sınıftan boşluğu dolduran ilk otomatik nöbete kadar
                # geçerli bir tercih. Fazla nöbeti teşvik etmez.
                eksik = min(1.0, -gecmis_sapma[pid, kaynak])
                tercih = round(eksik * ADALET_HASSASIYET * ADALET_AYLIK_AGIRLIKLARI[alternatif])
                if tercih:
                    yok = model.NewBoolVar(f'alternatif_yok_{pid}_{kaynak}')
                    model.Add(h[pid, alternatif] >= manuel_sayac[pid][alternatif] + 1).OnlyEnforceIf(yok.Not())
                    penalties.append(yok * tercih)

        for boyut, ifadeler in current_dimensions.items():
            katilan = [pid for pid in aylik_ids if pid not in kilitli_ids
                       and person_dimension_bounds[pid][boyut] > 0]
            agirlik = sum(agirlik_map[pid] for pid in katilan)
            kalan = aylik_arz[boyut] - sum(
                person_dimension_lower[pid][boyut] for pid in pids if pid not in katilan
            )
            if boyut == 'toplam' and agirlik:
                # Tek rolün tavanıyla sınırlı kalan payı diğerlerine aktar.
                sinirli = {pid: sum(self.rol_tip_tavanlari[pid].values()) for pid in katilan
                           if pid in self.rol_tip_tavanlari and
                           sum(self.rol_tip_tavanlari[pid].values()) * agirlik < kalan * agirlik_map[pid]}
                if len(sinirli) < len(katilan):
                    kalan -= sum(sinirli.values())
                    agirlik -= sum(agirlik_map[pid] for pid in sinirli)
            adim = saat_adimi if boyut == 'saat' else 1
            for pid in katilan:
                pay = max(0, kalan) * agirlik_map[pid] / agirlik
                alt, ust = math.floor(pay / adim) * adim, math.ceil(pay / adim) * adim
                # Bir kişinin tek yetkili rolündeki açık gün tipi tavanı,
                # arzu edilen aylık paya erişmesini imkânsız kılabilir.
                if pid in self.rol_tip_tavanlari:
                    tipler = self.rol_tip_tavanlari[pid]
                    if boyut == 'toplam':
                        alt = min(alt, sum(tipler.values()))
                        ust = min(ust, sum(tipler.values()))
                    elif sum(tipler.values()) <= bantlar.get((pid, 'toplam'), (0,))[0]:
                        continue
                # Ortalama bir nöbeti aşmayan kısa dönemlerde aynı gün tipinin
                # geçmiş borcunu kapatmak için komşu tam sayılara da izin ver.
                kisa = (self.toplam_slot <= len(aylik_ids)
                        and pid in tarihsel_karsilastirilan_ids)
                if not kisa:
                    bantlar[pid, boyut] = (alt, ust)
                devir = gecmis_sapma.get((pid, boyut), 0)
                hedef = round((pay - devir) * ADALET_HASSASIYET)
                add_abs_penalty(
                    f'adalet_{boyut}_{pid}', ifadeler[pid] * ADALET_HASSASIYET - hedef,
                    person_dimension_bounds[pid][boyut] * ADALET_HASSASIYET + abs(hedef),
                    ADALET_AYLIK_AGIRLIKLARI[boyut],
                )
                if boyut == 'toplam' and not kisa:
                    disinda = model.NewIntVar(0, max(alt, HARD_CAP), f'aylik_asim_{pid}')
                    model.Add(disinda >= alt - t[pid])
                    model.Add(disinda >= t[pid] - ust)
                    oncelikli_penalties.append(disinda)

        # Eşitlemeden muaf veya katsayısı sıfır kişiler, ancak kapasite zorunlu
        # kılıyorsa alt sınırlarının üzerine çıkar.
        for p in self.personel_listesi:
            pid = p.id
            if bool(getattr(p, 'esitlemeden_muaf', False)) or agirlik_map[pid] == 0:
                alt_sinir = personel_sinirlar[pid]['uygulanan_alt_sinir']
                ust_sinir = personel_sinirlar[pid]['uygulanan_ust_sinir']
                if ust_sinir > alt_sinir:
                    muaf_fazla = model.NewIntVar(0, ust_sinir - alt_sinir, f'adalet_muaf_fazla_{pid}')
                    model.Add(muaf_fazla == t[pid] - alt_sinir)
                    ceza = muaf_fazla * 200_000
                    penalties.append(ceza)
                    oncelikli_penalties.append(ceza)

        # Kişi iki veya daha fazla nöbet alıyorsa ve her iki gün sınıfında
        # da uygun gün bulunuyorsa WE/WD'nin tamamen tek tarafa yığılmasını
        # engelle. Bu kural soft'tur. Mazeret, görev havuzu, manuel atama veya
        # kilitli hedef nedeniyle fiziksel olarak mümkün değilse model yine
        # çözüm üretir ve istatistikteki diğer adalet cezaları belirleyici
        # olur. Kilitli hedefler kullanıcı kararı olduğu için bu dengeden
        # etkilenmez.
        tek_sinif_cezalari = []
        for p in self.personel_listesi:
            pid = p.id
            if pid in kilitli_ids or bool(getattr(p, 'esitlemeden_muaf', False)):
                continue
            if personel_sinirlar[pid]['uygulanan_ust_sinir'] < 2:
                continue
            we_kapasite = sum(p.musait_tipler.get(tip, 0) for tip in we_tipleri)
            wd_kapasite = sum(p.musait_tipler.get(tip, 0) for tip in wd_tipleri)
            if we_kapasite <= 0 or wd_kapasite <= 0:
                continue

            iki_ve_uzeri = model.NewBoolVar(f'adalet_iki_ve_uzeri_{pid}')
            model.Add(t[pid] >= 2).OnlyEnforceIf(iki_ve_uzeri)
            model.Add(t[pid] <= 1).OnlyEnforceIf(iki_ve_uzeri.Not())

            we_var = model.NewBoolVar(f'adalet_we_var_{pid}')
            wd_var = model.NewBoolVar(f'adalet_wd_var_{pid}')
            model.Add(total_h_we[pid] >= 1).OnlyEnforceIf(we_var)
            model.Add(total_h_we[pid] == 0).OnlyEnforceIf(we_var.Not())
            model.Add(total_h_wd[pid] >= 1).OnlyEnforceIf(wd_var)
            model.Add(total_h_wd[pid] == 0).OnlyEnforceIf(wd_var.Not())

            we_eksik = model.NewBoolVar(f'adalet_we_eksik_{pid}')
            wd_eksik = model.NewBoolVar(f'adalet_wd_eksik_{pid}')
            model.AddBoolAnd([iki_ve_uzeri, we_var.Not()]).OnlyEnforceIf(we_eksik)
            model.AddBoolOr([iki_ve_uzeri.Not(), we_var]).OnlyEnforceIf(we_eksik.Not())
            model.AddBoolAnd([iki_ve_uzeri, wd_var.Not()]).OnlyEnforceIf(wd_eksik)
            model.AddBoolOr([iki_ve_uzeri.Not(), wd_var]).OnlyEnforceIf(wd_eksik.Not())
            penalties.append(we_eksik * 1500)
            penalties.append(wd_eksik * 1500)
            tek_sinif_cezalari.extend([we_eksik, wd_eksik])

        birlikte_gunler = []
        oncelikli_gruplar, otomatik_gruplar = [], []
        grup_sayilari = []
        aileler = sorted({gorev_aile_anahtari(g) for g in self.gorevler})
        aile_kapasite = {a: sum(gorev_aile_anahtari(g) == a for g in self.gorevler)
                         for a in aileler}

        # --- 5. BİRLİKTE KURALLARI ---
        for kural in self.birlikte_kurallar:
            if kural.tur != 'birlikte':
                continue

            grup = []
            grup_adlar = []
            for pid in kural.kisiler:
                matched_id = find_matching_id(pid, self.personeller.keys())
                if matched_id is not None:
                    grup.append(matched_id)
                    grup_adlar.append(self.personeller[matched_id].ad)

            if len(grup) < 2:
                birlikte_debug.append(f"Grup yetersiz: {grup_adlar}")
                continue

            politika = str(getattr(kural, 'politika', 'kullanici_onayli') or 'kullanici_onayli').strip().lower()
            birlikte_debug.append(f"Grup: {grup_adlar} / politika={politika}")

            grup = list(dict.fromkeys(grup))
            if len(grup) < 2:
                continue
            zorunlu = politika != 'soft' or kural.asla_gevsetme
            grup_gunleri = []
            grup_tipler = {}
            gun_eslesmeleri = {}
            for gun in gunler:
                aktif = [pid for pid in grup if not (
                    (pid, gun) in self.birlikte_istisna_set
                    and politika in ('kullanici_onayli', 'soft') and not kural.asla_gevsetme
                )]
                if len(aktif) < 2 or (not zorunlu and len(aktif) != len(grup)):
                    continue
                for aile in aileler:
                    roller = [self.gun_aileleri.get((pid, gun, aile), ()) for pid in aktif]
                    if zorunlu:
                        for diger in roller[1:]:
                            model.Add(sum(roller[0]) == sum(diger))
                    elif aile_kapasite[aile] >= len(grup) and all(roller):
                        # Tek bir puan için her üye aynı gün aynı ailede olmalı.
                        eslesme = model.NewBoolVar(f'ortak_{grup[0]}_{gun}_{aile}')
                        for secenekler in roller:
                            model.Add(eslesme <= sum(secenekler))
                        model.Add(eslesme >= sum(sum(r) for r in roller) - len(grup) + 1)
                        grup_gunleri.append(eslesme)
                        gun_eslesmeleri.setdefault(gun, []).append(eslesme)
                        grup_tipler.setdefault(self.gun_tipleri[gun], []).append(eslesme)
            if grup_gunleri:
                sayi = model.NewIntVar(0, self.gun_sayisi, f'grup_toplam_{grup[0]}')
                model.Add(sayi == sum(grup_gunleri))
                for pid in grup:
                    model.Add(sayi <= t[pid])
                    tam = model.NewBoolVar(f'tam_{pid}_{grup[0]}')
                    model.Add(sayi == t[pid]).OnlyEnforceIf(tam)
                    model.Add(sayi < t[pid]).OnlyEnforceIf(tam.Not())
                    for gun in gunler:
                        model.Add(kisi_gun[pid, gun] <= sum(gun_eslesmeleri.get(gun, ()))).OnlyEnforceIf(tam)
                    model.AddHint(tam, 1)
                    for tip, eslesmeler in grup_tipler.items():
                        model.Add(sum(eslesmeler) <= h[pid, tip])
                grup_sayilari.append((grup, sayi))
                birlikte_gunler.append(sayi)
                if kural.hedef_gun_sayisi is not None:
                    oncelikli_gruplar.append(kural.birlikte_puani(model, sayi, len(grup_sayilari)))
                else:
                    otomatik_gruplar.append(sayi)

        # Son çözüm gün türlerini sabit tutabilir. İzin isteklerini ve
        # haftalık yığılmaları gün türleri belirlenirken de değerlendir.
        tarih_cezalari = []
        if self.kurum_profili == 'genel':
            for p in self.personel_listesi:
                tarih_cezalari.extend(yerlesim_cezalari(model, p, kisi_gun, self.gun_tipleri))
            penalties.append(2_000 * sum(tarih_cezalari))

        # --- 6. ÇÖZÜM ---
        # Toplam ve hafta dengesi sağlandıktan sonra, seçilen grup
        # hedefleri, beşinci nöbet sırası ve otomatik gruplar değerlendirilir.
        besinci = (besinci_nobet_tercihi(model, self.personel_listesi, t, bantlar, kilitli_ids)
                   if self.kurum_profili == 'genel' else None)
        tercih_var = bool(birlikte_gunler or besinci or self.gorev_yukleri)
        tercih_amaci = tercih_puani(oncelikli_gruplar, otomatik_gruplar, self.gun_sayisi,
                                     self.gorev_yukleri, self.slot_sayisi, besinci)
        # Önce en yakın tam sayılarda fizibiliteyi dene. Bantlar kullanıcı
        # kısıtı değildir. Her başarısız denemede temel model korunur.
        sure = self._detay_cozum_sure_saniye()
        basarili = (cp.OPTIMAL, cp.FEASIBLE)

        def coz(aday, saniye):
            motor = cp.CpSolver()
            motor.parameters.max_time_in_seconds = saniye
            motor.parameters.num_search_workers = 4
            durum = motor.Solve(aday)
            return motor, durum

        def ipucu_aktar(aday, onceki):
            aday.ClearHints()
            ipucu = aday.Proto().solution_hint
            degerler = onceki.ResponseProto().solution
            ipucu.vars.extend(range(len(degerler)))
            ipucu.values.extend(degerler)

        oncelikli_objective = sum(oncelikli_penalties)
        adalet_objective = sum(penalties)
        validation_err = model.Validate()
        if validation_err:
            return HedefSonuc(False, [], [], {}, {},
                              f"MODEL_INVALID validate: {validation_err}")

        projection = model.Clone()
        for (pid, boyut), (alt, ust) in bantlar.items():
            projection.AddLinearConstraint(current_dimensions[boyut][pid], alt, ust)
        if oncelikli_penalties:
            projection.Add(oncelikli_objective == 0)
        if tercih_var:
            projection.Maximize(tercih_amaci)
            for grup, sayi in grup_sayilari:
                tahmin = min(bantlar.get((pid, 'toplam'), (0, HARD_CAP))[1] for pid in grup)
                projection.AddHint(sayi, tahmin)
        else:
            projection.Minimize(adalet_objective)
        solver, status = coz(projection, sure * 0.65 if tercih_var else sure)
        bant_durumu = 'tum_boyutlar'
        ilk_bant_suresi = 0.0
        if status not in basarili:
            # Örneğin kilitli cumartesi sayısı gün tipi aralığına sığmasa
            # bile sayıyı, saati ve hafta sonu dengesini korumayı dene.
            ilk_bant_suresi = solver.WallTime()
            projection = model.Clone()
            for (pid, boyut), (alt, ust) in bantlar.items():
                if boyut not in GUN_TIPLERI:
                    projection.AddLinearConstraint(current_dimensions[boyut][pid], alt, ust)
            projection.Add(oncelikli_objective == 0)
            if tercih_var:
                projection.Maximize(tercih_amaci)
            else:
                projection.Minimize(adalet_objective)
            solver, status = coz(projection, sure * 0.5)
            bant_durumu = 'toplam_saat_we_wd' if status in basarili else 'esnek'
        projection_siniri_kullanildi = status in basarili
        projection_status_name = solver.StatusName(status)
        projection_objective_degeri = solver.ObjectiveValue() if status in basarili else None
        projection_wall_time = round(ilk_bant_suresi + solver.WallTime(), 3)
        ilk_status_name = 'SKIPPED'
        ilk_objective_degeri = None
        ilk_wall_time = 0.0
        feasibility_fallback_kullanildi = False
        adalet_optimal = status == cp.OPTIMAL
        hafta_dengesi_durumu = 'SKIPPED'
        birlikte_durumu = 'SKIPPED'
        if projection_siniri_kullanildi:
            aday = projection
            if birlikte_gunler:
                birlikte_durumu = projection_status_name
        else:
            aday = model
            aday.Minimize(oncelikli_objective)
            solver, status = coz(aday, sure)
            ilk_status_name = solver.StatusName(status)
            ilk_wall_time = round(solver.WallTime(), 3)
            if status in basarili:
                ilk_objective_degeri = round(solver.ObjectiveValue())
                aday.Add(oncelikli_objective <= ilk_objective_degeri)
                # Saat veya gün tipi bantları birlikte tutmadığında da kişinin
                # kendi nöbet sayısını ayın hafta içi / sonu oranında böl.
                # En yakın tam sayıya yuvarlamadan doğan yarım nöbet serbest.
                # Sabit günler yüzünden herkes için tutmuyorsa toplam sapmayı
                # küçült ve kazanımı sonraki geçişlerde koru.
                hafta_sapmalari = []
                if total_we_slots and total_wd_slots:
                    for pid in aylik_ids:
                        ust = person_dimension_bounds[pid]['toplam']
                        if pid in kilitli_ids or ust < 2:
                            continue
                        fark = self.toplam_slot * total_h_we[pid] - total_we_slots * t[pid]
                        sapma = aday.NewIntVar(0, 2 * self.toplam_slot * ust, f'hafta_sapma_{pid}')
                        aday.Add(sapma >= 2 * fark - self.toplam_slot)
                        aday.Add(sapma >= -2 * fark - self.toplam_slot)
                        hafta_sapmalari.append(sapma)
                saat_sapmalari = saat_yuku_cezalari(
                    aday, h, self.saat, self.tip_slotlari, bantlar, person_dimension_bounds,
                    person_dimension_lower, agirlik_map, saat_adimi,
                ) if self.kurum_profili == 'genel' else []
                if hafta_sapmalari or saat_sapmalari:
                    ipucu_aktar(aday, solver)
                    # Oransal fark bir nöbet için toplam slot sayısı ölçeğinde.
                    # Saat ve hafta sonu maliyetini aynı geçişte iyileştir.
                    denge = 8 * sum(hafta_sapmalari)
                    if saat_sapmalari:
                        denge += self.toplam_slot * (
                            4 * sum(saat_sapmalari) + 48 * sum(tek_sinif_cezalari)
                            + sum(tarih_cezalari)
                            - 24 * sum(oncelikli_gruplar) - 2 * sum(otomatik_gruplar)
                        )
                    aday.Minimize(denge)
                    hafta_solver, hafta_status = coz(aday, max(2, sure * (0.65 if saat_sapmalari else 0.35)))
                    hafta_dengesi_durumu = hafta_solver.StatusName(hafta_status)
                    if hafta_status in basarili:
                        solver, status = hafta_solver, hafta_status
                        aday.Add(denge <= solver.Value(denge))
                if tercih_var:
                    ipucu_aktar(aday, solver)
                    aday.Maximize(tercih_amaci)
                    grup_solver, grup_status = coz(aday, sure * 0.5)
                    if birlikte_gunler:
                        birlikte_durumu = grup_solver.StatusName(grup_status)
                    if grup_status in basarili:
                        solver, status = grup_solver, grup_status

        if status in basarili and (tercih_var or not projection_siniri_kullanildi):
            if tercih_var:
                aday.Add(tercih_amaci >= solver.Value(tercih_amaci))
            ipucu_aktar(aday, solver)
            aday.Minimize(adalet_objective)
            detay, detay_status = coz(aday, max(2, sure * 0.35))
            if detay_status in basarili:
                solver, status = detay, detay_status
            else:
                feasibility_fallback_kullanildi = True
            adalet_optimal = adalet_optimal and detay_status == cp.OPTIMAL
        destek_durumu = 'SKIPPED'
        if self.destek_puani is not None and status in basarili:
            # Destek için kimsenin aylık iş yükünü artırma. Mevcut adalet
            # bantlarını ve birlikte gün kazanımını koruyarak günleri değiştir.
            for pid in pids:
                aday.Add(t[pid] == solver.Value(t[pid]))
            ipucu_aktar(aday, solver)
            aday.Maximize(self.destek_puani)
            destek, destek_status = coz(aday, max(2, sure * 0.4))
            destek_durumu = destek.StatusName(destek_status)
            adalet_optimal = adalet_optimal and destek_status == cp.OPTIMAL
            if destek_status in basarili and destek.Value(self.destek_puani) > solver.Value(self.destek_puani):
                solver, status = destek, destek_status
                aday.Add(self.destek_puani >= solver.Value(self.destek_puani))
                ipucu_aktar(aday, solver)
                aday.Minimize(adalet_objective)
                detay, detay_status = coz(aday, max(2, sure * 0.3))
                if detay_status in basarili and detay.Value(adalet_objective) <= solver.Value(adalet_objective):
                    solver, status = detay, detay_status
                adalet_optimal = adalet_optimal and detay_status == cp.OPTIMAL
        optimizasyon_status_name = solver.StatusName(status)
        optimizasyon_wall_time = round(solver.WallTime(), 3)
        optimizasyon_objective_degeri = solver.Value(adalet_objective) if status in basarili else None
        solver_status_name = 'FEASIBLE' if status in basarili and not adalet_optimal else solver.StatusName(status)

        if status not in [cp.OPTIMAL, cp.FEASIBLE]:
            if status == cp.INFEASIBLE and (tani := self._kota_gun_tanisi()):
                return engel(" ".join([tani["detay"], *tani["oneriler"]]), tani)
            debug_msg = build_hedef_infeasible_debug(
                cp=cp,
                hesaplayici=self,
                status=status,
                n=n,
                kilitli_ids=kilitli_ids,
                kalan_slot=kalan_slot,
                n_kilitsiz=n_kilitsiz,
                avg_count_float=avg_count_float,
                avg_count_floor=avg_count_floor,
                avg_hours=avg_hours,
                hard_cap=HARD_CAP,
                kisitli_kapasite=kisitli_kapasite,
                manuel_sayac=manuel_sayac,
                total_we_slots=total_we_slots,
                we_tipleri=we_tipleri,
            )
            # Ham çözücü çıktısı kullanıcıya gitmez: kök nedeni insan diline
            # çevir, somut aksiyon öner. Debug detayı istatistiklerde kalır.
            tani = hedef_infeasible_insan_dili(
                hesaplayici=self,
                personel_sinirlar=personel_sinirlar,
                kilitli_ids=kilitli_ids,
                debug_msg=debug_msg,
            )
            mesaj = tani['baslik'] + ". " + tani['detay']
            if tani['oneriler']:
                mesaj += " Öneriler: " + " ".join(tani['oneriler'])
            return HedefSonuc(
                False, [], [], {},
                {'status': solver_status_name,
                 'solver_status': solver_status_name,
                 'karar_durumu': 'INFEASIBLE' if status == cp.INFEASIBLE else 'UNKNOWN',
                 'optimum_kanitlandi': False,
                 'hedef_tanisi': tani,
                 'adalet': {'sinirlar': personel_sinirlar, 'uyarilar': adalet_uyarilari}},
                mesaj,
            )

        # --- 7. SONUÇLARI PERSONELLERE YAZ ---
        # 112 mesai açığı: hedef soft olduğu için gerçekleşen değerden ölçülür
        # (ön-hesaplanan kapasite farkından değil).
        for pid, mesai_min in mesai_min_hedefleri.items():
            if pid not in personel_sinirlar or pid not in t:
                continue
            gerceklesen = int(solver.Value(t[pid]))
            personel_sinirlar[pid]['min_nobet_acigi'] = max(0, mesai_min - gerceklesen)

        for p in self.personel_listesi:
            pid = p.id
            for tip in GUN_TIPLERI:
                p.hedef_tipler[tip] = int(solver.Value(h[pid, tip]))

        # Kısıtlı kişiler için taşma kota dağıtımı
        # (hedef_tipler OR-Tools'tan geldikten sonra çalışmalı)
        self._hesapla_kisitli_kisi_gorev_kotalari(solver, kota_degiskenleri)

        aylik_metrikler = {}
        for p in self.personel_listesi:
            tipler = {tip: int(p.hedef_tipler.get(tip, 0)) for tip in GUN_TIPLERI}
            aylik_metrikler[p.id] = {
                **tipler,
                'toplam': sum(tipler.values()),
                'saat': sum(tipler[tip] * self.saat[tip] for tip in GUN_TIPLERI),
                'we': sum(tipler[tip] for tip in we_tipleri),
                'wd': sum(tipler[tip] for tip in wd_tipleri),
            }

        adalet_boyutlari = ['toplam', 'saat', 'we', 'wd', *GUN_TIPLERI]
        aylik_beklenen = {pid: {} for pid in pids}
        aylik_sapma = {pid: {} for pid in pids}
        if aylik_aktif_ids and aylik_aktif_toplam_agirlik > 0:
            for boyut in adalet_boyutlari:
                aktif_toplam = sum(aylik_metrikler[pid][boyut] for pid in aylik_aktif_ids)
                for pid in aylik_aktif_ids:
                    beklenen = aktif_toplam * agirlik_map[pid] / aylik_aktif_toplam_agirlik
                    aylik_beklenen[pid][boyut] = round(beklenen, 3)
                    aylik_sapma[pid][boyut] = round(aylik_metrikler[pid][boyut] - beklenen, 3)

        aylik_kalan_gerceklesen = {pid: {} for pid in pids}
        aylik_kalan_beklenen = {pid: {} for pid in pids}
        aylik_kalan_sapma = {pid: {} for pid in pids}
        if aylik_esnek_ids and aylik_esnek_agirlik > 0:
            toplam_kalan = sum(
                aylik_metrikler[pid]['toplam'] - person_dimension_lower[pid]['toplam']
                for pid in aylik_esnek_ids
            )
            for pid in aylik_esnek_ids:
                gerceklesen = (
                    aylik_metrikler[pid]['toplam']
                    - person_dimension_lower[pid]['toplam']
                )
                beklenen = toplam_kalan * agirlik_map[pid] / aylik_esnek_agirlik
                aylik_kalan_gerceklesen[pid]['toplam'] = gerceklesen
                aylik_kalan_beklenen[pid]['toplam'] = round(beklenen, 3)
                aylik_kalan_sapma[pid]['toplam'] = round(gerceklesen - beklenen, 3)

        for boyut in (boyut for boyut in adalet_boyutlari if boyut != 'toplam'):
            esnek_boyut_ids = [
                pid for pid in aylik_ids
                if person_dimension_bounds[pid][boyut] > person_dimension_lower[pid][boyut]
            ]
            if not esnek_boyut_ids:
                continue
            esnek_boyut_agirlik = sum(agirlik_map[pid] for pid in esnek_boyut_ids)
            if esnek_boyut_agirlik <= 0:
                continue
            toplam_kalan = sum(
                aylik_metrikler[pid][boyut] - person_dimension_lower[pid][boyut]
                for pid in esnek_boyut_ids
            )
            for pid in esnek_boyut_ids:
                gerceklesen = (
                    aylik_metrikler[pid][boyut]
                    - person_dimension_lower[pid][boyut]
                )
                beklenen = toplam_kalan * agirlik_map[pid] / esnek_boyut_agirlik
                aylik_kalan_gerceklesen[pid][boyut] = gerceklesen
                aylik_kalan_beklenen[pid][boyut] = round(beklenen, 3)
                aylik_kalan_sapma[pid][boyut] = round(gerceklesen - beklenen, 3)

        devir_once = {pid: {} for pid in pids}
        devir_sonra = {pid: {} for pid in pids}
        tarihsel_beklenen_once = {pid: {} for pid in pids}
        tarihsel_beklenen_sonra = {pid: {} for pid in pids}
        for grup, grup_ids in tarihsel_gruplar.items():
            if len(grup_ids) < 2:
                continue
            for boyut in adalet_boyutlari:
                boyut_ids = grup_ids if boyut in GUN_TIPLERI else [
                    pid for pid in grup_ids
                    if person_dimension_bounds[pid][boyut] > 0
                ]
                if len(boyut_ids) < 2:
                    continue
                grup_agirlik = sum(agirlik_map[pid] for pid in boyut_ids)
                # Sonraki ortalamada bu ay her kişi için bir yeni kayıttır.
                gecmis_toplam = sum(
                    gecmis_karsilastirma_metrikleri[pid][boyut]
                    for pid in boyut_ids
                )
                birlesik = {
                    pid: (gecmis_metrikleri[pid][boyut] + aylik_metrikler[pid][boyut])
                    / (self._gecmis_ay_sayisi(self.personeller[pid]) + 1)
                    for pid in boyut_ids
                }
                birlesik_toplam = sum(birlesik.values())
                for pid in boyut_ids:
                    once_beklenen = gecmis_toplam * agirlik_map[pid] / grup_agirlik
                    sonra_beklenen = birlesik_toplam * agirlik_map[pid] / grup_agirlik
                    tarihsel_beklenen_once[pid][boyut] = round(once_beklenen, 3)
                    tarihsel_beklenen_sonra[pid][boyut] = round(sonra_beklenen, 3)
                    devir_once[pid][boyut] = round(
                        gecmis_karsilastirma_metrikleri[pid][boyut] - once_beklenen, 3
                    )
                    devir_sonra[pid][boyut] = round(
                        birlesik[pid] - sonra_beklenen,
                        3,
                    )

        adalet_detaylari = {}
        for p in self.personel_listesi:
            pid = p.id
            durum = str(getattr(p, 'gecmis_veri_durumu', 'bilinmiyor') or 'bilinmiyor').strip().lower()
            muaf = bool(getattr(p, 'esitlemeden_muaf', False))
            gecmis_kullanildi = pid in tarihsel_karsilastirilan_ids
            if muaf:
                aciklama = "Eşitlemeden muaf; yalnız manuel/min/max ve kapasite sınırları uygulandı."
            elif agirlik_map[pid] == 0:
                aciklama = "İş yükü katsayısı 0; otomatik hedef yalnız kapasite zorunluysa alt sınırı aşabilir."
            elif durum in {'bilinmiyor', 'yeni'}:
                aciklama = "Yıllık denge için geçmiş kıyaslanmadı; aylık iş yükü katsayısı uygulandı."
            elif not gecmis_kullanildi:
                aciklama = "Geçmiş mevcut ancak aynı adalet grubunda karşılaştırılabilir ikinci kişi yok."
            else:
                aciklama = "Pozitif devir fazla yükü, negatif devir nöbet alacağını gösterir."

            adalet_detaylari[pid] = {
                'model_versiyonu': 3,
                'is_yuku_katsayisi': katsayi_map[pid],
                'katsayi_agirligi': agirlik_map[pid],
                'adalet_grubu': str(getattr(p, 'adalet_grubu', 'normal') or 'normal'),
                'esitlemeden_muaf': muaf,
                'gecmis_veri_durumu': durum,
                'gecmis_kullanildi': gecmis_kullanildi,
                'kayitli_aylar': list((p.gecmis_donem or {}).get('aylar') or []),
                'tip_adaylari': tip_adaylari[pid],
                'kilitli': pid in kilitli_ids,
                'telafi_tercihleri': {
                    kaynak: {
                        'tip': tip,
                        'saat_farki': self.saat[tip] - self.saat[kaynak],
                        'hedefte': p.hedef_tipler[tip] > manuel_sayac[pid][tip],
                    }
                    for kaynak, tip in telafi_tercihleri[pid].items()
                },
                'gecmis': (
                    gecmis_metrikleri[pid]
                    if bool(getattr(p, 'yillik_gerceklesen', None))
                    else {}
                ),
                'gecmis_aylik_ortalama': (
                    gecmis_karsilastirma_metrikleri[pid]
                    if bool(getattr(p, 'yillik_gerceklesen', None))
                    else {}
                ),
                'devir_olcegi': 'aylik_ortalama',
                'aylik_gerceklesen_hedef': aylik_metrikler[pid],
                'aylik_beklenen': aylik_beklenen[pid],
                'aylik_sapma': aylik_sapma[pid],
                'aylik_kalan_gerceklesen': aylik_kalan_gerceklesen[pid],
                'aylik_kalan_beklenen': aylik_kalan_beklenen[pid],
                'aylik_kalan_sapma': aylik_kalan_sapma[pid],
                'hedef_rol_gunleri': {
                    str(gun): rol for gun in gunler
                    for rol, x in self.gun_rolleri.get((pid, gun), ())
                    if solver.Value(x)
                },
                'hedef_gunler': [
                    gun for gun in gunler
                    if int(solver.Value(kisi_gun[pid, gun])) == 1
                ],
                'tarihsel_beklenen_once': tarihsel_beklenen_once[pid],
                'tarihsel_beklenen_sonra': tarihsel_beklenen_sonra[pid],
                'devir_once': devir_once[pid],
                'devir_sonra': devir_sonra[pid],
                'sinirlar': personel_sinirlar[pid],
                'aciklama': aciklama,
            }
            if self.kurum_profili == 'genel' and bantlar.get((pid, 'toplam')) == (4, 5):
                # Ocakta yıllık çetele boş olsa da rotasyon önceki yılı kapsar.
                adalet_detaylari[pid]['besinci_nobet_yuku'] = p.besinci_nobet_yuku
                adalet_detaylari[pid]['son_besinci_nobet_ay_farki'] = p.son_besinci_nobet_ay_farki

        devir_ozeti = {}
        for boyut in adalet_boyutlari:
            once_mutlak = sum(
                abs(devir_once[pid].get(boyut, 0))
                for pid in tarihsel_karsilastirilan_ids
            )
            sonra_mutlak = sum(
                abs(devir_sonra[pid].get(boyut, 0))
                for pid in tarihsel_karsilastirilan_ids
            )
            devir_ozeti[boyut] = {
                'once_mutlak_toplam': round(once_mutlak, 3),
                'sonra_mutlak_toplam': round(sonra_mutlak, 3),
                'iyilesme': round(once_mutlak - sonra_mutlak, 3),
            }

        hedefler = []
        birlikte_bilgi = []  # Birlikte grupları hakkında bilgi

        we_tipleri = ['cum', 'cmt', 'pzr']
        wd_tipleri = ['hici', 'prs']

        for p in self.personel_listesi:
            toplam = sum(p.hedef_tipler.values())
            saat = sum(p.hedef_tipler[tip] * self.saat[tip] for tip in GUN_TIPLERI)
            we_val = sum(p.hedef_tipler.get(tip, 0) for tip in we_tipleri)
            wd_val = sum(p.hedef_tipler.get(tip, 0) for tip in wd_tipleri)
            hedefler.append({
                'id': p.id, 'ad': p.ad,
                'hedef_hici': p.hedef_tipler.get('hici', 0),
                'hedef_prs': p.hedef_tipler.get('prs', 0),
                'hedef_cum': p.hedef_tipler.get('cum', 0),
                'hedef_cmt': p.hedef_tipler.get('cmt', 0),
                'hedef_pzr': p.hedef_tipler.get('pzr', 0),
                'hedef_toplam': toplam, 'saat': saat,
                'hedef_we': we_val, 'hedef_wd': wd_val,
                'gorev_kotalari': p.gorev_kotalari.copy() if p.gorev_kotalari else {},
                'hedef_tipler': p.hedef_tipler.copy(),
                'adalet': adalet_detaylari[p.id],
            })

        # Birlikte grupları bilgisi
        for kural in self.birlikte_kurallar:
            if kural.tur == 'birlikte':
                grup_adlar = []
                gecerli_pids = []
                for pid in kural.kisiler:
                    matched_id = find_matching_id(pid, self.personeller.keys())
                    if matched_id is not None:
                        p = self.personeller[matched_id]
                        grup_adlar.append(p.ad)
                        gecerli_pids.append(p.id)
                if len(grup_adlar) >= 2:
                    ortak_gun_detaylari = self._birlikte_ortak_musait_gunler_detay(gecerli_pids)
                    ortak = {tip: 0 for tip in GUN_TIPLERI}
                    for _gun, tip in ortak_gun_detaylari:
                        if tip in ortak:
                            ortak[tip] += 1
                    ortak_toplam = sum(ortak.values())
                    # Ortak tip kapasitesi, ara-gün kuralı uygulandığında
                    # gerçek gün üst sınırından daha yüksek görünebilir.
                    # Gün bazlı DP ile bu üst sınırı raporda ayrıca göster.
                    ortak_gunler = [gun for gun, _tip in ortak_gun_detaylari]
                    ortak_ara_gun_ust_siniri = min(
                        (
                            self._max_assignable_with_ara_gun(
                                ortak_gunler, personel_id=pid
                            )
                            for pid in gecerli_pids
                        ),
                        default=0,
                    )
                    esdeger_aile_toplamlari = {}
                    for pid in gecerli_pids:
                        p = self.personeller.get(pid)
                        if not p:
                            continue
                        esdeger_aile_toplamlari[p.ad] = sum(
                            kota for gorev, kota in (p.gorev_kotalari or {}).items()
                            if gorev_aile_anahtari(gorev) == BIRLIKTE_ESDEGER_GOREV_AILE_ADI
                        )
                    uye_minimumu = min(
                        sum(int(self.personeller[pid].hedef_tipler.get(tip, 0) or 0)
                            for tip in GUN_TIPLERI)
                        for pid in gecerli_pids
                    )
                    grup_hedefi = kural.birlikte_hedefi(uye_minimumu)
                    birlikte_bilgi.append({
                        'kisiler': grup_adlar,
                        'personel_ids': gecerli_pids,
                        'ortak_kapasite': ortak,
                        'ortak_kapasite_toplam': ortak_toplam,
                        'ortak_ara_gun_ust_siniri': ortak_ara_gun_ust_siniri,
                        'hedef_minimumu': uye_minimumu,
                        'hedef_gun_sayisi': grup_hedefi,
                        'hedef_secimi': kural.hedef_gun_sayisi,
                        'hedef_kapasiteyle_sinirlandi': False,
                        'hedef_kapasiteyi_asiyor': (
                            grup_hedefi > min(uye_minimumu, ortak_ara_gun_ust_siniri)
                        ),
                        'esdeger_gorevler': ['AMELİYATHANE', 'MAVİ KOD', 'KVC'],
                        'esdeger_aile_toplamlari': esdeger_aile_toplamlari,
                    })

        gorev_kotalari = self._hesapla_gorev_kotalari()

        # Görev kısıtlama bilgilerini hazırla
        kisitlama_bilgi = []
        for pid, kisit_bilgi in self.gorev_kisitlamalari.items():
            if isinstance(kisit_bilgi, dict):
                ana_gorev = kisit_bilgi.get("gorevAdi", "")
                tasma = kisit_bilgi.get("tasmaGorevi")
                dagilim = kisit_bilgi.get("gunTipiDagilimi")
                exclusive = bool(kisit_bilgi.get("exclusive", False))
            else:
                ana_gorev = kisit_bilgi
                tasma = None
                dagilim = None
                exclusive = False
            matched_id = find_matching_id(pid, self.personeller.keys())
            if matched_id is not None:
                p = self.personeller[matched_id]
                kisitlama_bilgi.append({
                    'personel_id': pid,
                    'personel_ad': p.ad,
                    'gorev_adi': ana_gorev,
                    'tasma_gorevi': tasma,
                    'ikinci_tasma_gorevi': p.ikinci_tasma_gorevi,
                    'gun_tipi_dagilimi': dagilim,
                    'nobet_sayisi': self.nobet_sayilari.get(matched_id),
                    'exclusive': exclusive,
                })

        # Min nöbet açığı özeti (112 profili): mesai hedefine ulaşamayan kişiler.
        # Çizelge kırılmaz; kullanıcıya kim/ne kadar eksik + nasıl tamamlanır sunulur.
        min_nobet_aciklari = []
        if self.kurum_profili == "112":
            for pid, s in personel_sinirlar.items():
                acik = s.get('min_nobet_acigi', 0)
                if acik > 0:
                    p = self.personeller.get(pid)
                    hedef_min = s.get('mesai_min', 0)
                    ulasilan = hedef_min - acik
                    neden, oneri = self._min_acik_neden_oneri(s)
                    min_nobet_aciklari.append({
                        'personel_id': pid,
                        'personel_ad': p.ad if p else str(pid),
                        'hedef_min_nobet': hedef_min,
                        'ulasilabilen': ulasilan,
                        'acik': acik,
                        'neden': neden,
                        'oneri': oneri,
                    })
            min_nobet_aciklari.sort(key=lambda x: x['acik'], reverse=True)

        istatistikler = {
            'toplam_slot': self.toplam_slot,
            'toplam_hedef': sum(h['hedef_toplam'] for h in hedefler),
            'tip_slotlari': self.tip_slotlari,
            'personel_sayisi': n,
            'min_nobet_aciklari': min_nobet_aciklari,
            'birlikte_gruplar': birlikte_bilgi,
            'birlikte_debug': birlikte_debug,
            'birlikte_kural_sayisi': len(self.birlikte_kurallar),
            'gorev_kisitlamalari': kisitlama_bilgi,
            'kisitli_kapasite': {str(k): v for k, v in kisitli_kapasite.items()},
            'adalet': {
                'model_versiyonu': 3,
                'katsayi_olcegi': ADALET_KATSAYI_OLCEGI,
                'cozucu_durumu': solver_status_name,
                'oncelikli_gecis_durumu': projection_status_name,
                'oncelikli_gecis_objective_degeri': projection_objective_degeri,
                'oncelikli_gecis_suresi_saniye': projection_wall_time,
                'projeksiyon_siniri_kullanildi': projection_siniri_kullanildi,
                'adalet_bantlari': bant_durumu,
                'hafta_dengesi_durumu': hafta_dengesi_durumu,
                'birlikte_durumu': birlikte_durumu,
                'ekip_destek_durumu': destek_durumu,
                'birlikte_tam_gun': solver.Value(sum(birlikte_gunler)),
                'exact_fallback_gecis_durumu': ilk_status_name,
                'exact_fallback_objective_degeri': ilk_objective_degeri,
                'exact_fallback_suresi_saniye': ilk_wall_time,
                'optimizasyon_durumu': optimizasyon_status_name,
                'adalet_optimal': adalet_optimal,
                'uygulanabilirlik_yedegi_kullanildi': feasibility_fallback_kullanildi,
                'optimizasyon_objective_degeri': optimizasyon_objective_degeri,
                'optimizasyon_suresi_saniye': optimizasyon_wall_time,
                'kisi_gun_degisken_sayisi': len(kisi_gun),
                'aylik_aktif_personel_sayisi': len(aylik_aktif_ids),
                'aylik_esnek_personel_sayisi': len(aylik_esnek_ids),
                'aylik_detay_personel_sayisi': len(aylik_ids),
                'aylik_katsayi_personel_sayisi': len(aylik_aktif_ids),
                'tarihsel_karsilastirma_personel_sayisi': len(tarihsel_karsilastirilan_ids),
                'tarihsel_gruplar': {
                    grup: len(grup_ids) for grup, grup_ids in tarihsel_gruplar.items()
                },
                'bilinmeyen_ve_yeni_personel_sayisi': sum(
                    1 for p in self.personel_listesi
                    if str(getattr(p, 'gecmis_veri_durumu', 'bilinmiyor')).strip().lower()
                    in {'bilinmiyor', 'yeni'}
                ),
                'esitlemeden_muaf_personel_sayisi': sum(
                    1 for p in self.personel_listesi
                    if bool(getattr(p, 'esitlemeden_muaf', False))
                ),
                'devir_ozeti': devir_ozeti,
                'uyarilar': adalet_uyarilari,
                'devir_aciklamasi': (
                    "Pozitif değer beklenenden fazla geçmiş+aylık yükü, negatif değer nöbet alacağını gösterir."
                ),
            },
        }
        return HedefSonuc(True, hedefler, [], gorev_kotalari, istatistikler, "Hedefler hesaplandi")

    def _hesapla_gorev_kotalari(self) -> Dict:
        kotalari = {}
        for g in self.gorevler:
            gorev_adi = g.base_name if g.base_name else g.ad
            if gorev_adi not in kotalari:
                # Bir görev ailesi birden fazla gerçek slot/sütun içerebilir
                # (ör. AMELİYATHANE #1/#2/#3). Kapasite, yalnız gün sayısı
                # değil gerçek gün × slot talebidir; aksi halde hedef özeti
                # 90 yerine 30 gibi eksik kapasite gösterir.
                aile_slot_sayisi = sum(
                    1 for slot in self.gorevler
                    if (slot.base_name if slot.base_name else slot.ad) == gorev_adi
                )
                kotalari[gorev_adi] = {
                    'toplam': self.gun_sayisi * aile_slot_sayisi,
                    'tip_dagilimi': {
                        t: self.tip_sayilari[t] * aile_slot_sayisi
                        for t in GUN_TIPLERI
                    }
                }
        return kotalari

    def _hesapla_kisitli_kisi_gorev_kotalari(self, solver, kota_degiskenleri) -> None:
        """Taşma gerektiğinde kişi kotalarını aynı çözümün rol sayılarından al."""
        talepler = {}
        for pid, (ana, _) in kota_degiskenleri.items():
            talepler[ana] = talepler.get(ana, 0) + sum(self.personeller[pid].hedef_tipler.values())

        for pid, (ana, roller) in kota_degiskenleri.items():
            kapasite = self.rol_slot_sayilari.get(ana, 0) * self.gun_sayisi
            personel = self.personeller[pid]
            kesin_kota = (personel.yedek_sinirlari or pid in self.nobet_sayilari
                          or personel.ekip_destegi is not None or personel.ikinci_tasma_gorevi)
            if not kesin_kota and (talepler[ana] <= kapasite or not any(personel.hedef_tipler.values())):
                continue
            # Arayüz ana görev kotası sıfır olan satırı da tamamlanmış saymalı.
            kotalar = {rol: 0 for rol in personel.yedek_sinirlari}
            if ana:
                kotalar[ana] = 0
            for rol, degiskenler in roller.items():
                adet = sum(solver.Value(x) for x in degiskenler)
                if adet:
                    kotalar[rol] = adet
            personel.gorev_kotalari = kotalar
