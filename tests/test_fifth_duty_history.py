import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'functions'))
from parsers import parse_kapasite_personeller, parse_solver_personeller_hedef, parse_solver_personeller_coz
from planlayici import plan_girdi_hash


class FifthDutyHistoryTests(unittest.TestCase):
    def test_all_requests_preserve_zero_and_distinguish_missing_history(self):
        values = [0, 67, 100, None, -1, 101, 0.5, True, '5']
        data = dict(yil=2027, ay=1, personeller=[
            dict(id=i, ad=f'P{i}', besinciNobetYuku=v) for i, v in enumerate(values, 1)
        ])
        for people in (parse_kapasite_personeller(data), parse_solver_personeller_hedef(data),
                       parse_solver_personeller_coz(data, [])):
            self.assertEqual([p.besinci_nobet_yuku for p in people], [0, 67, 100] + [None] * 6)

    def test_history_affects_plan_signature_but_calculated_targets_do_not(self):
        person = dict(id=1, ad='P1')
        data = dict(yil=2027, ay=1, personeller=[person])
        previous = plan_girdi_hash(data)
        person['besinciNobetYuku'] = None
        self.assertEqual(plan_girdi_hash(data), previous)
        person['besinciNobetYuku'] = 0
        signature = plan_girdi_hash(data)
        self.assertNotEqual(signature, previous)
        person.update(cmt=1, gorevKotalari={'Acil': 1})
        self.assertEqual(plan_girdi_hash(data), signature)
        person['besinciNobetYuku'] = 100
        self.assertNotEqual(plan_girdi_hash(data), signature)

    def test_recency_only_accepts_months_within_the_history_window(self):
        values = [1, 12, 0, 13, True, 2.5, '4', None]
        data = dict(yil=2027, ay=1, personeller=[
            dict(id=i, ad=f'P{i}', besinciNobetYuku=50, sonBesinciNobetAyFarki=v)
            for i, v in enumerate(values, 1)
        ])
        for people in (parse_kapasite_personeller(data), parse_solver_personeller_hedef(data),
                       parse_solver_personeller_coz(data, [])):
            self.assertEqual([p.son_besinci_nobet_ay_farki for p in people], [1, 12] + [None] * 6)
        person = data['personeller'][0]
        signature = plan_girdi_hash(data)
        person['sonBesinciNobetAyFarki'] = 2
        self.assertNotEqual(plan_girdi_hash(data), signature)
        for load in (None, 0):
            person.update(besinciNobetYuku=load, sonBesinciNobetAyFarki=1)
            signature = plan_girdi_hash(data)
            del person['sonBesinciNobetAyFarki']
            self.assertEqual(plan_girdi_hash(data), signature)
