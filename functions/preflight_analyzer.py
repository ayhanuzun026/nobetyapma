from __future__ import annotations

from collections import defaultdict
from copy import copy
from typing import Dict, List, Set, Optional
from dataclasses import dataclass

from utils import GUN_TIPLERI, normalize_id
from solver_models import SolverPersonel, SolverGorev, SolverKural, SolverAtama
from kapasite import _pencere_kisi_ust_kapasitesi


@dataclass
class PreflightOptions:
    ara_gun: int = 2
    max_preview: int = 30


def _gun_gorev_eslesmesi(gun, roller, adaylar, manual_slots):
    """Sabit hücreler ayrıldıktan sonra açık görevleri farklı kişilere eşleştir."""
    slot_roles = [(i, role) for i, role in enumerate(roller) if i not in manual_slots]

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
    saat_degerleri: Optional[Dict] = None,
    cozum_istatistikleri: Optional[Dict] = None,
) -> Dict:
    """Hızlı aday ve kapasite kontrolleri. Kesin karar tam modelden gelir."""
    from ortools_solver import NobetSolver

    try:
        # Aynı yetki, havuz, onaylı istisna ve görev kotası filtrelerini kullan.
        # Solver, kullanılabilir gün alanlarını güncellediği için kopyalarla çalış.
        plan = plan_kontrati or {}
        hedefler = {normalize_id(pid): h for pid, h in (plan.get('hedefler') or {}).items()}
        kontrol = NobetSolver(
            gun_sayisi=gun_sayisi, gun_tipleri=gun_tipleri,
            personeller=[copy(p) for p in personeller], gorevler=gorevler,
            kurallar=kurallar, gorev_havuzlari=gorev_havuzlari,
            manuel_atamalar=manuel_atamalar, ara_gun=ara_gun,
            kisitlama_istisnalari=kisitlama_istisnalari, aragun_istisnalari=aragun_istisnalari,
            saat_degerleri=saat_degerleri, plan_kontrati=plan, hedefler=hedefler,
        )
        manuel_hatalar = kontrol._manual_hard_conflict_diagnostics()
        roller = [kontrol._role_name_by_slot(i) for i in range(len(gorevler))]
        exclusive = kontrol._exclusive_roles_without_pool()
        birlikte = kontrol._birlikte_uye_ids()
        aragun_istisna_map = defaultdict(set)
        for pid, g1, g2 in kontrol.aragun_istisna_set:
            aragun_istisna_map[pid].add((g1, g2))
        sabit = defaultdict(dict)
        manuel_gunler = defaultdict(set)
        for m in manuel_atamalar or []:
            pid = normalize_id(m.personel_id)
            sabit[m.gun][m.slot_idx] = pid
            manuel_gunler[pid].add(m.gun)

        tavanlar = {}
        for p in personeller:
            hedef = hedefler.get(p.id) or {}
            tavanlar[p.id] = min(
                p.max_nobet if p.max_nobet is not None else gun_sayisi,
                int(hedef.get('hedef_toplam', gun_sayisi)),
            )
            if len(manuel_gunler[p.id]) > tavanlar[p.id]:
                manuel_hatalar.append({'code': 'MANUEL_HEDEF_ASIMI', 'personel_id': p.id})

        # Adayları bir kez üret. Sabit görev yalnız kendi hücresine sayılır.
        gunler = range(1, gun_sayisi + 1)
        uygun_gunler = defaultdict(set)
        rol_gunleri = defaultdict(set)
        risk_preview = []
        zero_preview = []
        zero_candidate_count = 0
        gun_kapasite = []
        ayri_gruplar = [
            {normalize_id(pid) for pid in k.kisiler}
            for k in kurallar or [] if k.tur == 'ayri'
            and (k.politika != 'soft' or k.asla_gevsetme)
        ]
        ayri_aciklari = []
        for g in gunler:
            uygun = [
                p.id for p in personeller
                if len(manuel_gunler[p.id]) < tavanlar[p.id]
                and g not in manuel_gunler[p.id]
                and not any(kontrol._ara_gun_cakismasi_var_mi(p.id, g, d) for d in manuel_gunler[p.id])
            ]
            adaylar = {}
            for s, role in enumerate(roller):
                havuz = [sabit[g][s]] if s in sabit[g] else uygun
                adaylar[s] = [
                    pid for pid in havuz
                    if kontrol._person_can_take_slot_on_day(pid, s, g, exclusive, birlikte)
                    and (hedefler.get(pid, {}).get('gorev_kotalari') or {}).get(role) != 0
                ]
                if not adaylar[s]:
                    zero_candidate_count += 1
                    if len(zero_preview) < max_preview:
                        zero_preview.append({'gun': g, 'slot_idx': s, 'rol': role})
                for pid in adaylar[s]:
                    uygun_gunler[pid].add(g)
                    rol_gunleri[pid, role].add(g)
            for role, slots in kontrol.role_slots.items():
                aday = set().union(*(adaylar[s] for s in slots))
                if len(aday) < len(slots) and len(risk_preview) < max_preview:
                    risk_preview.append({'rol': role, 'gun': g, 'gereken': len(slots), 'aday': len(aday)})
            for bina, slots in kontrol.ayri_gruplari:
                aday = set().union(*(adaylar[s] for s in slots))
                for grup in ayri_gruplar:
                    # Yalnız grup üyelerinden birden fazlası zorunluysa bildir.
                    if len(aday) >= len(slots) and len(aday - grup) + 1 < len(slots):
                        ayri_aciklari.append({'gun': g, 'bina': bina})
                        break
            gun_kapasite.append(_gun_gorev_eslesmesi(g, roller, adaylar, sabit[g]))

        skeleton = plan.get('gun_iskeleti') or {}
        pgun_map = skeleton.get('personel_gunleri') or {}
        gecersiz = []
        gecersiz_count = 0
        for raw_pid, days in pgun_map.items():
            pid = normalize_id(raw_pid)
            for g in days or []:
                if int(g) not in uygun_gunler[pid]:
                    if len(gecersiz) < max_preview:
                        p = kontrol.personeller.get(pid)
                        gecersiz.append({'personel_id': pid, 'personel_ad': getattr(p, 'ad', ''), 'gun': g})
                    gecersiz_count += 1
        iskelet_toplam = sum(len(v or []) for v in pgun_map.values()) or 1
        iskelet_uyum_orani = 1 - gecersiz_count / iskelet_toplam

        role_summaries = []
        toplam_rol_talebi = gun_sayisi * len(gorevler)
        toplam_rol_eksigi = 0
        for role, slots in kontrol.role_slots.items():
            demand = gun_sayisi * len(slots)
            upper = 0
            for p in personeller:
                uygun = rol_gunleri[p.id, role]
                if not uygun:
                    continue
                ust = _pencere_kisi_ust_kapasitesi(
                    p.id, uygun, 1, gun_sayisi, ara_gun, aragun_istisna_map[p.id]
                )
                diger_sabit = len(manuel_gunler[p.id] - uygun)
                upper += min(ust, max(0, tavanlar[p.id] - diger_sabit))
            eksik = max(0, demand - upper)
            if eksik > 0:
                toplam_rol_eksigi += eksik
                role_summaries.append({'rol': role, 'talep': demand, 'ust_kapasite': upper, 'eksik': eksik})
        role_summaries.sort(key=lambda x: x['eksik'], reverse=True)
        toplam_gun_talebi = sum(x['talep'] for x in gun_kapasite)
        toplam_gun_eslesen = sum(x['eslesen'] for x in gun_kapasite)
        gun_kapasite_eksigi = toplam_gun_talebi - toplam_gun_eslesen
        gun_kapasite_risklileri = [x for x in gun_kapasite if x['eksik'] > 0]

        # Her aday gün tek kez sayılır. Kilitli veya toleransı sıfır olan
        # planda aktarım önerme. Diğerlerinde yalnız eşit saatleri göster.
        fallback = []
        fallback_kisi_sayisi = 0
        kilitli = {normalize_id(p['personel_id']) for p in plan.get('personeller', []) if p.get('kilitli')}
        tolerans = kontrol._plan_gun_tipi_toleransi()
        for pid, hedef in hedefler.items():
            hedef_tipler = hedef.get('hedef_tipler') or {}
            fark = {
                tip: len(uygun_gunler[pid].intersection(kontrol.gunler_by_tip[tip]))
                - int(hedef_tipler.get(tip, 0))
                for tip in GUN_TIPLERI
            }
            acik = {tip: -v for tip, v in fark.items() if v < 0}
            if not acik:
                continue
            transferler = []
            if pid not in kilitli and tolerans > 0:
                bos = {tip: min(tolerans, max(0, v)) for tip, v in fark.items()}
                for tip, eksik in acik.items():
                    kalan = min(eksik, tolerans)
                    for aday in kontrol.esdeger_tipler[tip]:
                        adet = min(kalan, bos[aday])
                        if adet:
                            transferler.append({'from': tip, 'to': aday, 'adet': adet})
                            bos[aday] -= adet
                            kalan -= adet
            fallback_kisi_sayisi += 1
            if len(fallback) < max_preview:
                fallback.append({'personel_id': pid, 'acik': acik, 'transferler': transferler,
                                 'otomatik_uygulanabilir': False})

        slot_sayisi = len(gorevler or [])
        plan_slot_info = slot_sayisi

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
        cozum = cozum_istatistikleri or {}
        if manuel_hatalar:
            skor = 0
            sorunlar.append({
                'kod': 'MANUEL_ATAMA_CAKISMASI', 'adet': len(manuel_hatalar),
                'oneri': 'Sabit atamalardaki çakışmaları ve mazeret onaylarını kontrol edin.'
            })
        if ayri_aciklari:
            skor = 0
            sorunlar.append({
                'kod': 'AYRI_KURALI_CAKISMASI', 'adet': len(ayri_aciklari),
                'oneri': 'Ayrı çalışma kuralının geçerli olduğu görevler için alternatif adayları inceleyin.'
            })
        if cozum.get('status') in ('INFEASIBLE', 'MANUAL_CONFLICT'):
            skor = 0
            if not manuel_hatalar and not ayri_aciklari:
                sorunlar.append({'kod': 'COZUM_CAKISMASI', 'oneri': 'Çözümdeki zorunlu kural çakışmasını inceleyin.'})
        elif cozum.get('bos_slot_sayisi'):
            bos = cozum['bos_slot_sayisi']
            skor = min(skor, max(0, int(100 * (1 - bos / max(1, toplam_slot_gun)))))
            sorunlar.append({'kod': 'BOS_GOREV', 'adet': bos, 'oneri': 'Çizelgede açık kalan görevleri inceleyin.'})
        if gecersiz_count > 0:
            sorunlar.append({
                'kod': 'ISKELET_HAVUZ', 'adet': gecersiz_count,
                'oneri': 'Önerilen günleri görev yetkileri, havuzlar ve sabit atamalarla karşılaştırın.'
            })
        for r in role_summaries[:5]:
            sorunlar.append({
                'kod': 'ROL_KAPASITE', 'rol': r['rol'], 'eksik': r['eksik'],
                'oneri': 'Havuzu genişletin veya tasma_görevi kullanın.'
            })
        if fallback_kisi_sayisi:
            sorunlar.append({
                'kod': 'TIP_FALLBACK', 'adet': fallback_kisi_sayisi,
                'oneri': 'Gün tipi hedeflerini inceleyin. Olası eşit süreli değişimler için tüm kurallar yeniden doğrulanmalı.'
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
                'oneri': 'Açık görevler için aynı gün yeterli sayıda farklı aday bulunamadı. Görev havuzlarını inceleyin.',
            })

        return {
            'skor': skor,
            'ozet': {
                'manuel_cakisma': len(manuel_hatalar),
                'ayri_cakisma': len(ayri_aciklari),
                'iskelet_gecersiz_gun': gecersiz_count,
                'rol_kapasite_eksik_rol_sayisi': len(role_summaries),
                'zero_candidate': zero_candidate_count,
                'gun_kapasite_eksigi': gun_kapasite_eksigi,
                'fallback_ihtiyaci_kisi': fallback_kisi_sayisi,
            },
            'sorunlar': sorunlar,
            'metrikler': {
                'manuel_cakismalar': manuel_hatalar[:max_preview],
                'ayri_cakismalar': ayri_aciklari[:max_preview],
                'iskelet': {
                    'uyum_orani': round(iskelet_uyum_orani, 3),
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
