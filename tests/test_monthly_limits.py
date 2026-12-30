"""Aylık onay yalnız zorunlu eksiltmeyi, seçili asıllar arasında paylaşır."""

from collections import Counter
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from flask import Flask, request
from ortools.sat.python import cp_model

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))
import main
from parsers import parse_solver_gorevler_nobet_coz, parse_solver_personeller_coz
from planlayici import plan_girdi_hash
from solver_models import aylik_alt_sinir_kisitlari


class MonthlyLimits(unittest.TestCase):
    def setUp(self):
        self.onay = dict(yil=2027, ay=2, gorevAdi='A', adet=1, personelIds=[1, 2, 3, 4, 5])
        self.data = dict(
            sozlesmeSurumu=2, yil=2027, ay=2, slotSayisi=1, araGun=2, adilDagitim=True,
            personeller=[dict(id=i, ad=f'P{i}') for i in range(1, 15)],
            gorevler=[dict(id=10, ad='A', baseName='A')],
            gorevKisitlamalari=[dict(personelId=i, gorevAdi='A', exclusive=False,
                                     nobetSayisi=dict(min=4, max=5)) for i in range(1, 6)],
            gorevHavuzlariModu='YEDEK', gorevHavuzlari={'A': list(range(6, 15))},
            gorevHavuzSinirlari={'A': dict(min=1, max=2)},
            aylikAltSinirOnaylari=[self.onay],
        )
        self.enterContext(patch.object(main, '_authorized', return_value=True))
        self.enterContext(patch.object(main, 'log_session'))
        bucket = self.enterContext(patch('firebase_admin.storage.bucket'))
        bucket.return_value.blob.return_value.generate_signed_url.return_value = 'test'
        self.app = Flask(__name__)

    def call(self, fn, code=200):
        with self.app.test_request_context('/', method='POST', json=self.data):
            result = fn.__wrapped__(request)
            self.assertEqual(result.status_code, code, str(result.get_json())[:500])
            return result.get_json()

    def test_only_february_and_only_one_reduction(self):
        self.data.pop('aylikAltSinirOnaylari')
        self.assertEqual(plan_girdi_hash(self.data), plan_girdi_hash(dict(self.data, aylikAltSinirOnaylari=[])))
        self.assertIn('en az 29 nöbet', self.call(main.nobet_hedef_hesapla)['mesaj'])
        original = plan_girdi_hash(self.data)
        self.data['aylikAltSinirOnaylari'] = [self.onay]
        self.onay['personelIds'] = ['1', 2, 3, 4]
        self.assertNotEqual(original, plan_girdi_hash(self.data))
        result = self.call(main.nobet_hedef_hesapla)
        self.assertTrue(result['basari'], result['mesaj'])
        totals = {row['id']: row['hedef_toplam'] for row in result['hedefler']}
        self.assertEqual(Counter(totals.values()), {3: 1, 4: 4, 1: 9})
        self.assertEqual(totals[5], 4)
        self.data.update(planKontrati=result['planKontrati'], planHash=result['planHash'])
        self.assertTrue(self.call(main.nobet_kapasite)['basari'])
        assigned = self.call(main.nobet_coz)['atamalar']
        self.assertEqual(Counter(a['personel_id'] for a in assigned), totals)
        self.onay['personelIds'] = [5]
        for fn in (main.nobet_kapasite, main.nobet_coz):
            self.assertEqual(self.call(fn, 409)['error_type'], 'PlanBayat')

    def test_no_netting_across_people(self):
        people = parse_solver_personeller_coz(self.data, parse_solver_gorevler_nobet_coz(self.data, 1))
        for totals, expected in [([3, 4, 4, 4, 4], cp_model.OPTIMAL),
                                 ([3, 3, 5, 4, 4], cp_model.INFEASIBLE),
                                 ([2, 5, 4, 4, 4], cp_model.INFEASIBLE)]:
            model = cp_model.CpModel()
            aylik_alt_sinir_kisitlari(model, people, dict(enumerate(totals, 1)))
            self.assertEqual(cp_model.CpSolver().Solve(model), expected)
        self.assertTrue(all(p.kisit_nobet_sayisi == (4, 5) for p in people[:5]))
        self.assertTrue(all(p.yedek_sinirlari['A'] == (1, 2) for p in people[5:]))

    def test_two_different_people_in_a_thirty_day_month(self):
        self.data['ay'] = self.onay['ay'] = 4
        self.data['gorevKisitlamalari'].append(dict(
            personelId=6, gorevAdi='A', exclusive=False, nobetSayisi=dict(min=4, max=5)))
        self.data['gorevHavuzlari']['A'].remove(6)
        self.onay.update(adet=2, personelIds=[1, 2, 3, 4, 5, 6])
        result = self.call(main.nobet_hedef_hesapla)
        self.assertTrue(result['basari'], result['mesaj'])
        totals = {row['id']: row['hedef_toplam'] for row in result['hedefler']}
        self.assertEqual(Counter(totals.values()), {3: 2, 4: 4, 1: 8})
        self.data.update(planKontrati=result['planKontrati'], planHash=result['planHash'])
        assigned = self.call(main.nobet_coz)['atamalar']
        self.assertEqual(Counter(a['personel_id'] for a in assigned), totals)

    def test_wrong_period_and_invalid_candidates(self):
        for change in (dict(yil=2028), dict(ay=3), dict(adet=2), dict(adet=True), dict(adet=0),
                       dict(gorevAdi='B'), dict(personelIds=[6]), dict(personelIds=[1, '1']),
                       dict(personelIds=[True]), dict(personelIds=[]), dict(extra=1)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                plan_girdi_hash(dict(self.data, aylikAltSinirOnaylari=[dict(self.onay, **change)]))
        for value in (None, {}, [self.onay, self.onay], [{}]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                plan_girdi_hash(dict(self.data, aylikAltSinirOnaylari=value))
        self.data['ay'] = self.onay['ay'] = 3
        for fn in (main.nobet_hedef_hesapla, main.nobet_kapasite, main.nobet_dagit, main.nobet_coz):
            self.assertIn('aylık alt sınır', self.call(fn, 400)['error'])
        self.data['ay'] = self.onay['ay'] = 2
        self.data['yil'] = self.onay['yil'] = 2028
        with self.assertRaises(ValueError):
            plan_girdi_hash(self.data)

    def test_pins_manual_limits_and_overflow_are_preserved(self):
        for change in (
            dict(kilitliHedefler={'1': {'hici': 4}}), dict(gorevKotaOverrides={'1': {'A': 4}}),
            dict(manuelAtamalar=[dict(personelId=1, gun=g, slotIdx=0) for g in (1, 5, 8, 12)]),
            dict(kisitlamaIstisnalari=[dict(personelId=1, gun=1, istisnaGorev='B')]),
            dict(gunSayisi=27),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                plan_girdi_hash(dict(self.data, **change))
        for change in (dict(nobetSayisi={'min': 4, 'max': 4}), dict(tasmaGorevi='B'), dict(nobetSayisi=None)):
            data = deepcopy(self.data)
            data['gorevKisitlamalari'][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                plan_girdi_hash(data)
        self.data['personeller'][0]['minNobet'] = 4
        with self.assertRaises(ValueError):
            plan_girdi_hash(self.data)

    def test_calendar_and_physical_columns_define_the_excess(self):
        self.data['gorevler'] = [dict(id=i, ad=f'A #{i}', baseName='A') for i in (1, 2)]
        self.data['slotSayisi'] = 2
        with self.assertRaises(ValueError):
            plan_girdi_hash(self.data)
        self.data['gorevHavuzSinirlari']['A'] = {'min': 4, 'max': 5}
        self.data['gorevKisitlamalari'][0]['nobetSayisi'] = {'min': 6, 'max': 7}
        self.onay['adet'] = 2
        self.assertTrue(plan_girdi_hash(self.data))
        self.onay['personelIds'] = [1]
        with self.assertRaises(ValueError):
            plan_girdi_hash(self.data)
