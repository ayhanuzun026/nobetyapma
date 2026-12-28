"""Dördüncü ve beşinci nöbet sırası ile çok sütunlu görevlerin dengesi."""
from collections import Counter
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'functions'))
from hedef_hesaplayici import HedefHesaplayici
from ortools_solver import NobetSolver
from solver_models import SolverAtama, SolverGorev, SolverPersonel


class DutyDistributionTests(unittest.TestCase):
    def plan_and_solve(self, days, staff, roles, quotas=None, fixed=None, locked=None):
        slots = [SolverGorev(i + 1, role, i, role.split(' #')[0]) for i, role in enumerate(roles)]
        inputs = dict(gun_sayisi=days, gun_tipleri=dict.fromkeys(range(1, days + 1), 'hici'),
                      personeller=staff, gorevler=slots, ara_gun=0, manuel_atamalar=fixed)
        plan = HedefHesaplayici(**inputs, gorev_kota_overrides=quotas, kilitli_hedefler=locked).hesapla()
        self.assertTrue(plan.basarili, plan.mesaj)
        planned = {row['id']: Counter(row['adalet']['hedef_rol_gunleri'].values())
                   for row in plan.hedefler}
        # Serbest kişilerin önerilen görevlerini kilitlemeden, yalnız elle
        # girilen kotalar ve gün tipi hedefleriyle çizelgeyi yeniden çöz.
        targets = {row['id']: dict(hedef_toplam=row['hedef_toplam'], hedef_tipler=row['hedef_tipler'],
                                   gorev_kotalari=(quotas or {}).get(row['id'], {}))
                   for row in plan.hedefler}
        contract = dict(hedefler=targets, uygulama=dict(yetkili=True, gorev_kota_toleransi=0))
        result = NobetSolver(**inputs, plan_kontrati=contract, hedefler=targets, max_sure_saniye=5).coz()
        self.assertTrue(result.basarili, result.mesaj)
        if any(role.startswith('MAVİ KOD') or role == 'AMATEM' for role in roles):
            self.assertIn(result.istatistikler['gorev_dengesi_solver_status'], ('OPTIMAL', 'FEASIBLE'))
            self.assertNotIn('birlikte_bulunan', result.istatistikler)
        actual = {p.id: Counter() for p in staff}
        cells = {}
        for assignment in result.atamalar:
            pid = assignment['personel_id']
            cells[assignment['gun'], assignment['slot_idx']] = pid
            actual[pid][assignment['gorev_base']] += 1
        self.assertEqual(len(cells), days * len(roles))
        for cell in fixed or []:
            self.assertEqual(cells[cell.gun, cell.slot_idx], cell.personel_id)
        for pid, target in targets.items():
            self.assertEqual(planned[pid].total(), target['hedef_toplam'])
            self.assertEqual(actual[pid].total(), target['hedef_toplam'])
        return planned, actual

    def test_staged_fifths_for_nine_kvc_five_eylul_and_unrestricted_staff(self):
        # 19 kişiye dörder nöbetten sonra 2, 5, 8 veya 11 yer kalır.
        # Normal ekibin geçmişi daha hafif olsa da ekip payı değişmez.
        for days, expected in [
            (26, {1, 15}),
            (27, {1, 2, 3, 10, 15}),
            (28, {1, 2, 3, 4, 10, 11, 15, 16}),
            (29, {1, 2, 3, 4, 10, 11, 15, 16, 17, 18, 19}),
        ]:
            with self.subTest(days=days):
                staff = [SolverPersonel(
                    i, f'P{i}', kisitli_gorev='KVC' if i <= 9 else '2 EYLÜL' if i <= 14 else None,
                    tasma_gorevi='SALON' if i <= 9 else None,
                    besinci_nobet_yuku=20 + 3 * i if i <= 14 else i - 15,
                ) for i in range(1, 20)]
                for counts in self.plan_and_solve(days, staff, ['KVC', '2 EYLÜL', 'SALON']):
                    self.assertEqual({pid: row.total() for pid, row in counts.items()},
                                     {p.id: 5 if p.id in expected else 4 for p in staff})

    def test_kvc_history_rotates_fifths_across_months(self):
        # Kapalı KVC ekibinde 31 yerin 3'ü beşinci nöbet. Önceki ay çift
        # ağırlıklı. Üçüncü ayda sıra daha önce hiç 5 tutmamış kişiye de gelir.
        months = []
        for _ in range(3):
            weighted = months + months[-1:]
            staff = [SolverPersonel(
                i, f'P{i}', kisitli_gorev='KVC',
                besinci_nobet_yuku=(round(100 * sum(i in m for m in weighted) / len(weighted))
                                    if weighted else None),
            ) for i in range(1, 8)]
            _, actual = self.plan_and_solve(31, staff, ['KVC'])
            fifths = {pid for pid, row in actual.items() if row.total() == 5}
            self.assertEqual(len(fifths), 3)
            if months:
                self.assertTrue(fifths.isdisjoint(months[-1]))
            months.append(fifths)
        self.assertEqual(set.union(*months), set(range(1, 8)))

    def test_kvc_history_uses_frequency_then_recency_and_missing_is_neutral(self):
        # 6 kişiye 25 yer: tek beşinci nöbet. Aynı oranla daha uzun süre
        # bekleyen kişi önce gelmeli; geçmişi eksik olan sıfır sayılmamalı.
        for loads, gaps, expected in [
            ([50, 50, 75, None, 100, 100], [1, 4, 6, None, 1, 1], 2),
            ([50, 50, 75, None, 100, 100], [4, 1, 6, None, 1, 1], 1),
            ([50, 50, 49, None, 100, 100], [12, 8, 1, None, 1, 1], 3),
        ]:
            with self.subTest(loads=loads, gaps=gaps):
                staff = [SolverPersonel(
                    i, f'P{i}', kisitli_gorev='KVC', besinci_nobet_yuku=load,
                    son_besinci_nobet_ay_farki=gap,
                ) for i, (load, gap) in enumerate(zip(loads, gaps), 1)]
                for counts in self.plan_and_solve(25, staff, ['KVC']):
                    self.assertEqual({pid for pid, row in counts.items() if row.total() == 5}, {expected})

    def test_fixed_fifth_uses_kvc_share_and_unavailable_team_does_not_block(self):
        # 42 yerde ilk iki pay KVC ve normal. Kilitli hedef, elle yazılan
        # kota ve sabit günler KVC payını ikinci kez üretmemeli.
        for options in [dict(locked={3: {'hici': 5}}), dict(quotas={3: {'KVC': 5}}),
                        dict(fixed=[SolverAtama(3, d, 0) for d in range(1, 6)]), {}]:
            with self.subTest(options=options):
                staff = [SolverPersonel(
                    i, f'P{i}', kisitli_gorev='KVC' if i <= 3 else '2 EYLÜL' if i <= 6 else None,
                    max_nobet=4 if not options and i <= 3 else None,
                    besinci_nobet_yuku=100 if i == 3 else i,
                ) for i in range(1, 11)]
                for counts in self.plan_and_solve(14, staff, ['KVC', '2 EYLÜL', 'SALON'], **options):
                    fifths = {pid for pid, row in counts.items() if row.total() == 5}
                    self.assertEqual(fifths, {3, 7} if options else {4, 7})

    def test_blue_code_columns_count_together_with_manual_duties_and_hard_quota(self):
        roles = ['MAVİ KOD #1', 'MAVİ KOD #2', 'AMATEM', 'AMELİYATHANE']
        fixed = [SolverAtama(1, 1, 0), SolverAtama(1, 2, 1)]
        for quotas in (None, {1: {'MAVİ KOD': 4}}):
            with self.subTest(quotas=quotas):
                staff = [SolverPersonel(i, f'P{i}') for i in range(1, 7)]
                for counts in self.plan_and_solve(6, staff, roles, quotas, fixed):
                    self.assertTrue(all(row.total() == 4 for row in counts.values()))
                    if quotas:
                        self.assertEqual(counts[1], {'MAVİ KOD': 4})
                        self.assertEqual(sorted(counts[i]['MAVİ KOD'] for i in range(2, 7)), [1, 1, 2, 2, 2])
                        self.assertEqual(sorted(counts[i]['AMATEM'] for i in range(2, 7)), [1, 1, 1, 1, 2])
                    else:
                        for row in counts.values():
                            self.assertEqual(row, {'MAVİ KOD': 2, 'AMATEM': 1, 'AMELİYATHANE': 1})

    def test_operating_room_only_person_does_not_take_a_share_of_blue_code_or_amatem(self):
        staff = [SolverPersonel(1, 'P1', kisitli_gorev='AMELİYATHANE')]
        staff.extend(SolverPersonel(i, f'P{i}') for i in range(2, 9))
        roles = ['MAVİ KOD #1', 'MAVİ KOD #2', 'AMATEM', 'AMELİYATHANE']
        for counts in self.plan_and_solve(8, staff, roles):
            self.assertEqual(counts[1], {'AMELİYATHANE': 4})
            self.assertEqual(sorted(counts[i]['MAVİ KOD'] for i in range(2, 9)), [2] * 5 + [3] * 2)
            self.assertEqual(sorted(counts[i]['AMATEM'] for i in range(2, 9)), [1] * 6 + [2])

    def test_excluded_column_stays_in_schedule_but_out_of_balance(self):
        # İlk sütunda herkes birer nöbet alabilir. İkinci sütun aynı görevde
        # olup sabit atamalardan oluşur ve eşitlemeye katılmaz.
        staff = [SolverPersonel(i, f'P{i}') for i in range(1, 5)]
        slots = [SolverGorev(i + 1, f'Mavi Kod #{i + 1}', i, 'Mavi Kod',
                            adalet_hesabina_dahil=(i == 0)) for i in range(2)]
        slots.append(SolverGorev(3, 'Salon', 2, 'Salon'))
        fixed = [SolverAtama(pid, day, 1) for day, pid in enumerate((1, 1, 2, 2), 1)]
        inputs = dict(gun_sayisi=4, gun_tipleri=dict.fromkeys(range(1, 5), 'hici'),
                      personeller=staff, gorevler=slots, ara_gun=0, manuel_atamalar=fixed)
        plan = HedefHesaplayici(**inputs).hesapla()
        self.assertTrue(plan.basarili, plan.mesaj)
        self.assertEqual({h['id']: Counter(h['adalet']['hedef_rol_gunleri'].values())['Mavi Kod']
                          for h in plan.hedefler}, {1: 3, 2: 3, 3: 1, 4: 1})
        targets = {p.id: dict(hedef_toplam=3, hedef_tipler={'hici': 3}) for p in staff}
        result = NobetSolver(**inputs, hedefler=targets, max_sure_saniye=3).coz()
        self.assertTrue(result.basarili, result.mesaj)
        self.assertEqual(Counter(a['personel_id'] for a in result.atamalar if a['slot_idx'] == 0),
                         {1: 1, 2: 1, 3: 1, 4: 1})
        self.assertEqual(result.istatistikler['gorev_dengesi_puan'], 0)
