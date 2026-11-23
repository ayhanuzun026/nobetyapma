from __future__ import annotations

from typing import Dict, List, Set, Tuple, Optional
from dataclasses import dataclass

from utils import GUN_TIPLERI, canonicalize_role_name, normalize_id
from solver_models import SolverPersonel, SolverGorev, SolverKural, SolverAtama
from kapasite import _pencere_kisi_ust_kapasitesi


@dataclass
class PreflightOptions:
    ara_gun: int = 2
    max_preview: int = 30


def _role_slots_and_exclusive(gorevler: List[SolverGorev]):
    role_slots: Dict[str, List[int]] = {}
    exclusive_roles: Set[str] = set()
    for idx, g in enumerate(gorevler or []):
        base = g.base_name if getattr(g, 'base_name', None) else g.ad
        role_slots.setdefault(base, []).append(idx)
        if getattr(g, 'exclusive', False):
            exclusive_roles.add(base)
    return role_slots, exclusive_roles


def _manual_role_fill_counts(manuel_atamalar: List[SolverAtama], gorevler: List[SolverGorev]):
    role_slots, _ = _role_slots_and_exclusive(gorevler)
    slot_to_role = {}
    for idx, g in enumerate(gorevler or []):
        slot_to_role[idx] = g.base_name if getattr(g, 'base_name', None) else g.ad
    fill = {}
    for m in manuel_atamalar or []:
        role = slot_to_role.get(getattr(m, 'slot_idx', -1))
        gun = int(getattr(m, 'gun', 0) or 0)
        if not role or gun < 1:
            continue
        key = (gun, role)
        fill[key] = fill.get(key, 0) + 1
    def role_full_on_day(role: str, gun: int) -> bool:
        need = len(role_slots.get(role, []))
        return fill.get((gun, role), 0) >= max(1, need)
    return role_full_on_day, role_slots


def _build_kisitlama_istisna_map(kisitlama_istisnalari: List[Dict], personeller: List[SolverPersonel], gorevler: List[SolverGorev]):
    ids = {normalize_id(p.id) for p in personeller or []}
    roles = set()
    for g in gorevler or []:
        roles.add(canonicalize_role_name(g.base_name if getattr(g, 'base_name', None) else g.ad))
    m: Dict[Tuple[int, int], Set[str]] = {}
    for raw in kisitlama_istisnalari or []:
        try:
            pid = normalize_id(raw.get('personel_id'))
            gun = int(raw.get('gun', 0) or 0)
            ist = raw.get('istisna_gorev') or raw.get('gorevAdi')
            if ist:
                ist = canonicalize_role_name(ist)
            if pid in ids and gun >= 1 and ist in roles:
                m.setdefault((pid, gun), set()).add(ist)
        except Exception:
            continue
    return m


def _person_can_take_role_day(
    p: SolverPersonel,
    role: str,
    gun: int,
    exclusive_roles: Set[str],
    gorev_havuzlari: Dict[str, Set[int]],
    kisitlama_istisna_map: Dict[Tuple[int, int], Set[str]],
) -> bool:
    if p is None:
        return False
    if gun in getattr(p, 'mazeret_gunleri', set()):
        return False
    # Final solver'daki yetki filtresi hazırlık kapasitesinde de aynen
    # uygulanmalıdır. Aksi halde hazırlık, görevi yapamayacak kişileri aday
    # sayıp hedefi yüksek üretir ve eksik slot finalde ortaya çıkar.
    yetkili_roller = {
        canonicalize_role_name(raw)
        for raw in (getattr(p, 'yetkili_gorevler', set()) or set())
        if str(raw).strip()
    }
    if yetkili_roller and canonicalize_role_name(role) not in yetkili_roller:
        return False
    allowed_exception_roles = kisitlama_istisna_map.get((normalize_id(p.id), gun), set())
    # H7: kisitli_gorev / tasma_gorevi
    kisitli_gorev = canonicalize_role_name(getattr(p, 'kisitli_gorev', None))
    tasma_gorevi = canonicalize_role_name(getattr(p, 'tasma_gorevi', None))
    role_key = canonicalize_role_name(role)
    allowed_exception_roles = {
        canonicalize_role_name(raw) for raw in allowed_exception_roles
    }
    if kisitli_gorev and role_key != kisitli_gorev and role_key not in allowed_exception_roles:
        if not (tasma_gorevi and role_key == tasma_gorevi):
            return False
    # H8: exclusive + havuz
    exclusive_keys = {canonicalize_role_name(raw) for raw in exclusive_roles}
    if role_key in exclusive_keys and kisitli_gorev != role_key and tasma_gorevi != role_key:
        hav = gorev_havuzlari.get(role)
        if hav is None:
            hav = next(
                (ids for raw_role, ids in gorev_havuzlari.items()
                 if canonicalize_role_name(raw_role) == role_key),
                None,
            )
        if hav is None or normalize_id(p.id) not in hav:
            return False
    # H10: genel havuz
    allowed = gorev_havuzlari.get(role)
    if allowed is None:
        allowed = next(
            (ids for raw_role, ids in gorev_havuzlari.items()
             if canonicalize_role_name(raw_role) == role_key),
            None,
        )
    if allowed is not None and normalize_id(p.id) not in allowed:
        # Final solverdaki H10 otoriter havuz kuralı istisna ile aşılmaz.
        # İstisna yalnız H7 kısıtlı görevi açar. YEDEK havuz modu zaten
        # kısıtlı personeli parse aşamasında havuza ekler.
        return False
    return True


def _any_role_available_on_day(p: SolverPersonel, gun: int, roles: List[str], exclusive_roles: Set[str], gorev_havuzlari: Dict[str, Set[int]], kisitlama_istisna_map, role_full_on_day) -> bool:
    for role in roles:
        if role_full_on_day(role, gun):
            continue
        if _person_can_take_role_day(p, role, gun, exclusive_roles, gorev_havuzlari, kisitlama_istisna_map):
            return True
    return False


def _max_assignable_with_ara_gun(days: List[int], ara_gun: int) -> int:
    if not days:
        return 0
    sel = 0
    last = -10_000
    for g in sorted(days):
        if g - last > ara_gun:
            sel += 1
            last = g
    return sel


def _gun_gorev_eslesmesi(
    personeller: List[SolverPersonel],
    gorevler: List[SolverGorev],
    gun: int,
    exclusive_roles: Set[str],
    gorev_havuzlari: Dict[str, Set[int]],
    kisitlama_istisna_map: Dict[Tuple[int, int], Set[str]],
    manuel_atamalar: List[SolverAtama],
) -> Dict:
    """Tek gün için gerçek kişi-görev eşleşme kapasitesini hesaplar.

    Rol bazında aday sayılarını toplamak yeterli değildir. Aynı kişi iki farklı
    görev için aday olduğunda iki slotu birden dolduramaz. Bu küçük bipartite
    matching, hazırlıkta final modelin kişi-gün tek görev kuralına yaklaşan
    güvenli bir alt kapasite raporu üretir.
    """
    manual_slots = {
        int(m.slot_idx) for m in manuel_atamalar or []
        if int(getattr(m, 'gun', 0) or 0) == gun
    }
    manual_people = {
        normalize_id(m.personel_id) for m in manuel_atamalar or []
        if int(getattr(m, 'gun', 0) or 0) == gun
    }
    slot_roles = []
    for slot_idx, gorev in enumerate(gorevler or []):
        if slot_idx in manual_slots:
            continue
        slot_roles.append((slot_idx, gorev.base_name if getattr(gorev, 'base_name', None) else gorev.ad))

    pidler = [normalize_id(p.id) for p in personeller or [] if normalize_id(p.id) not in manual_people]
    adaylar = {}
    for slot_idx, role in slot_roles:
        adaylar[slot_idx] = [
            pid for pid in pidler
            if _person_can_take_role_day(
                next((p for p in personeller if normalize_id(p.id) == pid), None),
                role, gun, exclusive_roles, gorev_havuzlari, kisitlama_istisna_map,
            )
        ]

    # Kıt slotları önce eşleştirerek matching aramasını ve sonucu iyileştir.
    sirali_slotlar = sorted(slot_roles, key=lambda item: len(adaylar[item[0]]))
    eslesen_kisi = {}

    def eslestir(slot_idx: int, ziyaret: Set[int]) -> bool:
        for pid in adaylar[slot_idx]:
            if pid in ziyaret:
                continue
            ziyaret.add(pid)
            onceki_slot = eslesen_kisi.get(pid)
            if onceki_slot is None or eslestir(onceki_slot, ziyaret):
                eslesen_kisi[pid] = slot_idx
                return True
        return False

    eslesen = 0
    for slot_idx, _role in sirali_slotlar:
        if eslestir(slot_idx, set()):
            eslesen += 1

    eksik_slotlar = [
        {'slot_idx': slot_idx, 'rol': role, 'aday': len(adaylar[slot_idx])}
        for slot_idx, role in slot_roles
        if slot_idx not in set(eslesen_kisi.values())
    ]
    rol_aday = {}
    for slot_idx, role in slot_roles:
        rol_aday.setdefault(role, []).extend(adaylar[slot_idx])
    return {
        'gun': gun,
        'talep': len(slot_roles),
        'manuel_dolu': len(manual_slots),
        'eslesen': eslesen,
        'eksik': max(0, len(slot_roles) - eslesen),
        'rol_aday_sayilari': {
            role: len(set(pids)) for role, pids in rol_aday.items()
        },
        'eksik_slotlar': eksik_slotlar,
    }


def analyze_preflight(
    gun_sayisi: int,
    gun_tipleri: Dict[int, str],
    personeller: List[SolverPersonel],
    gorevler: List[SolverGorev],
    kurallar: List[SolverKural],
    gorev_havuzlari: Dict[str, Set[int]],
    manuel_atamalar: List[SolverAtama],
    ara_gun: int,
    plan_kontrati: Dict,
    kisitlama_istisnalari: Optional[List[Dict]] = None,
    aragun_istisnalari: Optional[List[Dict]] = None,
    max_preview: int = 30,
) -> Dict:
    try:
        role_full_on_day, role_slots = _manual_role_fill_counts(manuel_atamalar, gorevler)
        _, exclusive_roles = _role_slots_and_exclusive(gorevler)
        kisitlama_istisna_map = _build_kisitlama_istisna_map(kisitlama_istisnalari or [], personeller, gorevler)
        # Ara-gün istisnaları kapasite hesabında da kullanılan aynı DP'ye
        # aktarılır. Eski hazırlık hesabı istisnaları yok sayıp kapasiteyi
        # gereğinden düşük gösteriyordu.
        aragun_istisna_map: Dict[int, Set[Tuple[int, int]]] = {}
        personel_ids = {normalize_id(p.id) for p in personeller or []}
        for raw in aragun_istisnalari or []:
            try:
                pid = normalize_id(raw.get('personel_id'))
                gun1 = int(raw.get('gun1', 0) or 0)
                gun2 = int(raw.get('gun2', 0) or 0)
                if pid in personel_ids and gun1 > 0 and gun2 > 0 and gun1 != gun2:
                    aragun_istisna_map.setdefault(pid, set()).add((min(gun1, gun2), max(gun1, gun2)))
            except Exception:
                continue
        roles = list(role_slots.keys())

        # 1) İskelet günleri → solver aday uygunluğu
        skeleton = ((plan_kontrati or {}).get('gun_iskeleti') or {})
        pgun_map = skeleton.get('personel_gunleri') or {}
        gecersiz: List[Dict] = []
        gecersiz_count = 0
        pid_to_obj = {normalize_id(p.id): p for p in personeller}
        for raw_pid, days in pgun_map.items():
            try:
                pid = normalize_id(int(raw_pid)) if isinstance(raw_pid, str) and raw_pid.isdigit() else normalize_id(raw_pid)
            except Exception:
                pid = normalize_id(raw_pid)
            p = pid_to_obj.get(pid)
            if p is None:
                continue
            for g in days or []:
                g = int(g)
                if not _any_role_available_on_day(p, g, roles, exclusive_roles, gorev_havuzlari, kisitlama_istisna_map, role_full_on_day):
                    if len(gecersiz) < max_preview:
                        gecersiz.append({'personel_id': pid, 'personel_ad': getattr(p, 'ad', ''), 'gun': g})
                    gecersiz_count += 1
        iskelet_toplam = sum(len(v or []) for v in pgun_map.values()) or 1
        iskelet_uyum_orani = round(1 - (gecersiz_count / iskelet_toplam), 3)

        # 2) Rol kapasite önizleme (ara_gün dahil kişi-üst sınır)
        role_summaries: List[Dict] = []
        risk_preview: List[Dict] = []
        toplam_rol_talebi = 0
        toplam_rol_eksigi = 0
        # Hazırla: gün → aday id birliği (rol bazında)
        for role, slots in role_slots.items():
            demand = gun_sayisi * max(1, len(slots))
            toplam_rol_talebi += demand
            daily_union: Dict[int, Set[int]] = {g: set() for g in range(1, gun_sayisi + 1)}
            for g in range(1, gun_sayisi + 1):
                # Slot doluluğuna bakma — üst kapasite tahmininde aday birliğini istiyoruz
                for p in personeller:
                    if _person_can_take_role_day(p, role, g, exclusive_roles, gorev_havuzlari, kisitlama_istisna_map):
                        daily_union[g].add(normalize_id(p.id))
                if len(daily_union[g]) < len(slots) and len(risk_preview) < max_preview:
                    risk_preview.append({'rol': role, 'gun': g, 'gereken': len(slots), 'aday': len(daily_union[g])})
            # Üst kapasite (ara_gün)
            upper = 0
            for p in personeller:
                uygun = [g for g in range(1, gun_sayisi + 1) if normalize_id(p.id) in daily_union[g]]
                upper += _pencere_kisi_ust_kapasitesi(
                    pid=normalize_id(p.id),
                    uygun_gunler=set(uygun),
                    baslangic=1,
                    bitis=gun_sayisi,
                    ara_gun=ara_gun,
                    aragun_istisnalari=aragun_istisna_map.get(normalize_id(p.id), set()),
                )
            eksik = max(0, demand - upper)
            if eksik > 0:
                toplam_rol_eksigi += eksik
                role_summaries.append({'rol': role, 'talep': demand, 'ust_kapasite': upper, 'eksik': eksik})
        role_summaries.sort(key=lambda x: x['eksik'], reverse=True)

        # 2b) Aynı kişi bir günde yalnız bir görevi taşıyabilir. Rol bazında
        # adayları toplamak bu rekabeti göremez, bu nedenle her gün için
        # bipartite matching ile gerçek ortak günlük kapasiteyi ölç.
        gun_kapasite: List[Dict] = []
        toplam_gun_talebi = 0
        toplam_gun_eslesen = 0
        gun_kapasite_eksigi = 0
        for g in range(1, gun_sayisi + 1):
            gun_sonuc = _gun_gorev_eslesmesi(
                personeller=personeller,
                gorevler=gorevler,
                gun=g,
                exclusive_roles=exclusive_roles,
                gorev_havuzlari=gorev_havuzlari,
                kisitlama_istisna_map=kisitlama_istisna_map,
                manuel_atamalar=manuel_atamalar,
            )
            gun_kapasite.append(gun_sonuc)
            toplam_gun_talebi += gun_sonuc['talep']
            toplam_gun_eslesen += gun_sonuc['eslesen']
            gun_kapasite_eksigi += gun_sonuc['eksik']
        gun_kapasite_risklileri = [x for x in gun_kapasite if x['eksik'] > 0]

        # 3) Tip fallback ihtiyacı (kişi bazında)
        # Hedefler plan kontratından
        hedefler_map = (plan_kontrati or {}).get('hedefler') or {}
        # Kişi musait_tipler — mazeretlere göre
        musait_tipler: Dict[int, Dict[str, int]] = {}
        for p in personeller:
            pid = normalize_id(p.id)
            mt = {t: 0 for t in GUN_TIPLERI}
            for g in range(1, gun_sayisi + 1):
                if g not in getattr(p, 'mazeret_gunleri', set()):
                    tip = gun_tipleri.get(g)
                    if tip in mt:
                        mt[tip] += 1
            musait_tipler[pid] = mt
        fallback: List[Dict] = []
        fallback_kisi_sayisi = 0
        for pid, hedef in hedefler_map.items():
            try:
                npid = normalize_id(int(pid)) if isinstance(pid, str) and pid.isdigit() else normalize_id(pid)
            except Exception:
                npid = normalize_id(pid)
            mt = musait_tipler.get(npid, {t: 0 for t in GUN_TIPLERI})
            hedef_tipler = (hedef or {}).get('hedef_tipler', {})
            transferler: List[Dict] = []
            # cmt -> cum -> pzr
            cmt_fazla = max(0, int(hedef_tipler.get('cmt', 0)) - mt.get('cmt', 0))
            cum_bos = max(0, mt.get('cum', 0) - int(hedef_tipler.get('cum', 0)))
            pzr_bos = max(0, mt.get('pzr', 0) - int(hedef_tipler.get('pzr', 0)))
            mov = min(cmt_fazla, cum_bos)
            if mov > 0:
                transferler.append({'from': 'cmt', 'to': 'cum', 'adet': mov})
                cmt_fazla -= mov; cum_bos -= mov
            mov = min(cmt_fazla, pzr_bos)
            if mov > 0:
                transferler.append({'from': 'cmt', 'to': 'pzr', 'adet': mov})
                cmt_fazla -= mov; pzr_bos -= mov
            # cum -> pzr
            cum_fazla = max(0, int(hedef_tipler.get('cum', 0)) - mt.get('cum', 0))
            pzr_bos = max(0, mt.get('pzr', 0) - int(hedef_tipler.get('pzr', 0)))
            mov = min(cum_fazla, pzr_bos)
            if mov > 0:
                transferler.append({'from': 'cum', 'to': 'pzr', 'adet': mov})
            # hici <-> prs
            hici_fazla = max(0, int(hedef_tipler.get('hici', 0)) - mt.get('hici', 0))
            prs_bos = max(0, mt.get('prs', 0) - int(hedef_tipler.get('prs', 0)))
            mov1 = min(hici_fazla, prs_bos)
            if mov1 > 0:
                transferler.append({'from': 'hici', 'to': 'prs', 'adet': mov1})
            prs_fazla = max(0, int(hedef_tipler.get('prs', 0)) - mt.get('prs', 0))
            hici_bos = max(0, mt.get('hici', 0) - int(hedef_tipler.get('hici', 0)))
            mov2 = min(prs_fazla, hici_bos)
            if mov2 > 0:
                transferler.append({'from': 'prs', 'to': 'hici', 'adet': mov2})
            if transferler:
                fallback_kisi_sayisi += 1
                if len(fallback) < max_preview:
                    fallback.append({'personel_id': npid, 'transferler': transferler})

        # 4) Zero-candidate preview (slot/gün)
        zero_preview: List[Dict] = []
        zero_candidate_count = 0
        # Build candidate check quick: for each day and slot
        for g in range(1, gun_sayisi + 1):
            for s, gv in enumerate(gorevler or []):
                role = gv.base_name if getattr(gv, 'base_name', None) else gv.ad
                cands = 0
                for p in personeller:
                    if _person_can_take_role_day(p, role, g, exclusive_roles, gorev_havuzlari, kisitlama_istisna_map):
                        cands += 1
                        if cands > 0:
                            break
                if cands == 0:
                    zero_candidate_count += 1
                    if len(zero_preview) < max_preview:
                        zero_preview.append({'gun': g, 'slot_idx': s, 'rol': role})

        # 5) Parametre kontrolleri (hafif)
        slot_sayisi = len(gorevler or [])
        plan_slot_info = slot_sayisi  # basit; ayrıntılı kıyas opsiyonel

        # Skor, olumlu bir bonus eklemek yerine gerçek risk oranlarını 100'den düşer.
        # int() tabana yuvarladığı için küçük bir gerçek sorun dahi 100 olarak maskelenmez.
        toplam_slot_gun = gun_sayisi * slot_sayisi
        kapasite_riski = min(1.0, toplam_rol_eksigi / max(1, toplam_rol_talebi))
        zero_riski = min(1.0, zero_candidate_count / max(1, toplam_slot_gun))
        fallback_riski = min(1.0, fallback_kisi_sayisi / max(1, len(personeller)))
        iskelet_riski = min(1.0, max(0.0, 1.0 - iskelet_uyum_orani))
        gun_kapasite_riski = min(1.0, gun_kapasite_eksigi / max(1, toplam_gun_talebi))
        skor = int(100 - (
            70 * kapasite_riski
            + 30 * zero_riski
            + 15 * fallback_riski
            + 5 * iskelet_riski
            + 45 * gun_kapasite_riski
        ))
        skor = max(0, min(100, skor))

        sorunlar: List[Dict] = []
        if gecersiz_count > 0:
            sorunlar.append({
                'kod': 'ISKELET_HAVUZ', 'adet': gecersiz_count,
                'oneri': 'İskelet gün seçiminde rol/havuz filtresi ekleyin veya gun_iskeleti_toleransi=2 yapın.'
            })
        for r in role_summaries[:5]:
            sorunlar.append({
                'kod': 'ROL_KAPASITE', 'rol': r['rol'], 'eksik': r['eksik'],
                'oneri': 'Havuzu genişletin veya tasma_görevi kullanın.'
            })
        if fallback:
            sorunlar.append({
                'kod': 'TIP_FALLBACK', 'adet': fallback_kisi_sayisi,
                'oneri': 'Kişi bazlı tip fallback (cum→pzr, cmt→cum→pzr) uygulayın.'
            })
        if zero_candidate_count > 0:
            sorunlar.append({
                'kod': 'ZERO_CANDIDATE', 'adet': zero_candidate_count,
                'oneri': 'Aday olmayan slot/günler için havuz/mazeret/kısıtları gözden geçirin.'
            })
        if gun_kapasite_eksigi > 0:
            sorunlar.append({
                'kod': 'GUN_KAPASITE_CEKISMESI',
                'adet': gun_kapasite_eksigi,
                'oneri': 'Aynı kişi aynı gün birden fazla görevin adayı görünüyor. Görev havuzlarını veya görevler arası dağılımı genişletin.',
            })

        return {
            'skor': skor,
            'ozet': {
                'iskelet_gecersiz_gun': gecersiz_count,
                'rol_kapasite_eksik_rol_sayisi': len(role_summaries),
                'zero_candidate': zero_candidate_count,
                'gun_kapasite_eksigi': gun_kapasite_eksigi,
                'fallback_ihtiyaci_kisi': fallback_kisi_sayisi,
            },
            'sorunlar': sorunlar,
            'metrikler': {
                'iskelet': {
                    'uyum_orani': iskelet_uyum_orani,
                    'gecersiz_gunler': gecersiz,
                },
                'kapasite': {
                    'roller': role_summaries,
                    'riskli_gunler': risk_preview,
                    'toplam_talep': toplam_rol_talebi,
                    'toplam_eksik': toplam_rol_eksigi,
                },
                'gun_kapasitesi': {
                    'toplam_talep': toplam_gun_talebi,
                    'toplam_eslesen': toplam_gun_eslesen,
                    'toplam_eksik': gun_kapasite_eksigi,
                    'riskli_gun_sayisi': len(gun_kapasite_risklileri),
                    'riskli_gunler': gun_kapasite_risklileri[:max_preview],
                },
                'tip_fallback': {
                    'kisi': fallback,
                },
                'zero_candidate_preview': zero_preview,
                'skor_bilesenleri': {
                    'kapasite_riski': round(kapasite_riski, 3),
                    'zero_candidate_riski': round(zero_riski, 3),
                    'fallback_riski': round(fallback_riski, 3),
                    'iskelet_riski': round(iskelet_riski, 3),
                    'gun_kapasite_riski': round(gun_kapasite_riski, 3),
                },
                'parametre': {
                    'slot_sayisi': slot_sayisi,
                    'plan_slot_info': plan_slot_info,
                },
            },
        }
    except Exception as exc:
        return {
            'skor': 0,
            'ozet': {},
            'sorunlar': [{'kod': 'ANALIZ_HATASI', 'oneri': str(exc)[:200]}],
            'metrikler': {}
        }
