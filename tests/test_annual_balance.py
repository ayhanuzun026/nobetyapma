"""Annual history influences targets without creating mandatory assignments."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'functions'))
from hedef_hesaplayici import HedefHesaplayici
from parsers import parse_solver_personeller_hedef
from solver_models import SolverPersonel, SolverGorev


WEEK = ['hici'] * 3 + ['prs', 'cum', 'cmt', 'pzr']
DAYS = dict(enumerate(WEEK * 4, 1))
HOURS = dict(hici=8, prs=8, cum=16, cmt=24, pzr=16)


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
