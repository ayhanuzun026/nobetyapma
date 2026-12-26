"""Monthly day-class balance and the influence of annual history on targets."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'functions'))
from hedef_hesaplayici import HedefHesaplayici
from parsers import parse_solver_personeller_hedef
from solver_models import SolverAtama, SolverPersonel, SolverGorev


WEEK = ['hici'] * 3 + ['prs', 'cum', 'cmt', 'pzr']
DAYS = dict(enumerate(WEEK * 4, 1))
HOURS = dict(hici=8, prs=8, cum=16, cmt=24, pzr=16)


class WeekdayWeekendBalanceTests(unittest.TestCase):
    # A 16-day period starting on Friday has eight WE and eight WD slots.
    days = dict(enumerate((WEEK * 3)[4:20], 1))

    def plan(self, people, gap, **rules):
        result = HedefHesaplayici(
            gun_sayisi=len(self.days), gun_tipleri=self.days, personeller=people,
            gorevler=[SolverGorev(id=1, ad='A', slot_idx=0, base_name='A')],
            ara_gun=gap, **rules,
        ).hesapla()
        self.assertTrue(result.basarili, result.mesaj)
        targets = {row['id']: row for row in result.hedefler}
        covered = []
        for person in people:
            row = targets[person.id]
            days = sorted(row['adalet']['hedef_gunler'])
            self.assertTrue(person.mazeret_gunleri.isdisjoint(days))
            self.assertTrue(all(b - a > gap for a, b in zip(days, days[1:])))
            self.assertEqual(row['hedef_toplam'], len(days))
            self.assertEqual(row['hedef_we'], sum(self.days[d] in ('cum', 'cmt', 'pzr') for d in days))
            self.assertEqual(row['hedef_wd'], len(days) - row['hedef_we'])
            covered.extend(days)
        self.assertEqual(sorted(covered), sorted(self.days))
        return targets

    def test_infeasible_hour_band_still_allows_two_weekdays_and_two_weekends_each(self):
        blocked = {1: {5, 7, 11, 14}, 2: {2, 4, 5, 11}, 3: {2, 16}, 4: {2, 11, 14}}
        targets = self.plan([
            SolverPersonel(id=i, ad=f'P{i}', mazeret_gunleri=days)
            for i, days in blocked.items()
        ], gap=2)
        for row in targets.values():
            self.assertEqual((row['hedef_we'], row['hedef_wd']), (2, 2))

    def test_shorter_availability_balances_the_persons_own_workload(self):
        # Day 2 can be paired with 7 or 8. Only 7 gives one of each class.
        targets = self.plan([
            SolverPersonel(id=1, ad='P1', mazeret_gunleri=set(self.days) - {2, 7, 8}),
            SolverPersonel(id=2, ad='P2', min_nobet=7),
            SolverPersonel(id=3, ad='P3', min_nobet=7),
        ], gap=1)
        self.assertEqual((targets[1]['hedef_we'], targets[1]['hedef_wd']), (1, 1))
        self.assertEqual([targets[i]['hedef_toplam'] for i in (2, 3)], [7, 7])

    def test_unavailable_weekends_and_locked_targets_leave_other_people_balanced(self):
        weekends = {d for d, t in self.days.items() if t in ('cum', 'cmt', 'pzr')}
        locked = dict(hici=0, prs=0, cum=2, cmt=1, pzr=1)
        people = [SolverPersonel(id=i, ad=f'P{i}') for i in range(1, 5)]
        people[0].mazeret_gunleri = weekends
        targets = self.plan(
            people, gap=1, kilitli_hedefler={2: locked},
            manuel_atamalar=[SolverAtama(personel_id=3, gun=2, slot_idx=0, gorev_adi='A')],
        )
        self.assertEqual((targets[1]['hedef_we'], targets[1]['hedef_wd']), (0, 4))
        self.assertEqual(targets[2]['hedef_tipler'], locked)
        self.assertIn(2, targets[3]['adalet']['hedef_gunler'])
        for i in (3, 4):
            self.assertEqual((targets[i]['hedef_we'], targets[i]['hedef_wd']), (2, 2))


class AnnualBalanceTests(unittest.TestCase):
    def plan(self, missing, blocked, hours=HOURS, weights=None):
        people = []
        for pid in range(1, 8):
            totals = {t: 2 for t in HOURS}
            if pid == 1:
                for t in missing:
                    totals[t] = 0
            people.append(SolverPersonel(
                id=pid, ad=f'P{pid}', gecmis_veri_durumu='kismi',
                gecmis_donem={'aylar': [1, 3]}, yillik_gerceklesen=totals,
                is_yuku_katsayisi=(weights or {}).get(pid, 1),
                mazeret_gunleri={d for d, t in DAYS.items() if pid == 1 and t in blocked},
            ))
        result = HedefHesaplayici(
            gun_sayisi=28, gun_tipleri=DAYS, personeller=people,
            gorevler=[SolverGorev(id=1, ad='A', slot_idx=0, base_name='A')],
            ara_gun=2, saat_degerleri=hours,
        ).hesapla()
        self.assertTrue(result.basarili, result.mesaj)
        self.assertEqual(sum(r['hedef_toplam'] for r in result.hedefler), 28)
        person = result.hedefler[0]
        self.assertFalse(any(DAYS[d] in blocked for d in person['adalet']['hedef_gunler']))
        return person

    def test_all_day_types_preserve_original_gap_and_report_same_class_option(self):
        for source in HOURS:
            with self.subTest(source=source):
                r = self.plan([source], [source])
                a = r['adalet']
                self.assertEqual(a['kayitli_aylar'], [1, 3])
                self.assertEqual(r['hedef_tipler'][source], 0)
                self.assertEqual(a['tip_adaylari'][source], 0)
                self.assertLess(a['devir_once'][source], 0)
                self.assertLess(a['devir_sonra'][source], 0)
                alternative = a['telafi_tercihleri'][source]
                dest = alternative['tip']
                self.assertNotEqual(source, dest)
                self.assertEqual(dest in ('hici','prs'), source in ('hici','prs'))
                self.assertEqual(alternative['saat_farki'], HOURS[dest] - HOURS[source])
                self.assertEqual(alternative['hedefte'], r['hedef_tipler'][dest] > 0)

    def test_custom_hours_and_no_double_claim(self):
        r = self.plan(['cmt'], ['cmt'], {**HOURS, 'pzr': 22})
        self.assertEqual(r['adalet']['telafi_tercihleri']['cmt']['tip'], 'pzr')
        r = self.plan(['cmt','cum'], ['cmt','cum'])
        self.assertEqual([x['tip'] for x in r['adalet']['telafi_tercihleri'].values()], ['pzr'])

    def test_no_forced_swap_when_whole_class_unavailable_or_history_balanced(self):
        for missing, blocked in [(['prs'],['hici','prs']), (['cum'],['cum','cmt','pzr']), ([],['cmt'])]:
            self.assertEqual(self.plan(missing,blocked)['adalet']['telafi_tercihleri'], {})

    def test_current_future_duplicate_and_malformed_months_rejected(self):
        for values in ([3], [4], [1,1], ['x'], [1.5], [True], [0], [13], None):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.parse({'aylar':values})
        with self.assertRaises(ValueError):
            self.parse({'aylar':[1], 'baslangicYil':2025})
        self.assertEqual(self.parse({'aylar':['02',1]}).gecmis_donem['aylar'], [1,2])
        self.assertEqual(self.parse({'aylar':[]}).gecmis_donem['aylar'], [])

    def parse(self, period):
        return parse_solver_personeller_hedef(dict(
            yil=2026, ay=3, personeller=[dict(id=1, ad='P1', gecmisDonem=period)]
        ))[0]
