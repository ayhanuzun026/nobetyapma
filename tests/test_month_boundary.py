"""Ay sonundaki nöbetin hedef, kapasite, kilitler ve çözümdeki etkisi."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask, request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'functions'))
import main
from kapasite import gun_bazli_fizibilite_kontrolu
from parsers import (
    parse_kapasite_personeller, parse_solver_personeller_coz,
    parse_solver_personeller_hedef,
)
from planlayici import plan_girdi_hash


class MonthBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.data = dict(
            sozlesmeSurumu=2, yil=2027, ay=2, araGun=2, slotSayisi=1, adilDagitim=True,
            gorevler=[dict(id=10, ad='A', baseName='A')],
            personeller=[dict(id=i, ad=f'P{i}') for i in range(1, 5)],
            oncekiAyNobetleri={'2027-01-30': [1], '2027-01-31': [2]},
        )

    def test_calendar_does_not_change_leave_counts_or_previous_totals(self):
        self.data['personeller'][1]['mazeretler'] = [4]
        for people in (parse_kapasite_personeller(self.data), parse_solver_personeller_hedef(self.data),
                       parse_solver_personeller_coz(self.data, [])):
            early, late = people[:2]
            self.assertEqual(early.ayin_ilk_hafta_gunu, 0)
            self.assertEqual(early.onceki_ay_nobetleri, {-1})
            self.assertEqual(late.onceki_ay_nobetleri, {0})
            self.assertEqual(early.mazeret_gunleri, set())
            self.assertEqual(late.mazeret_gunleri, {4})
            self.assertEqual(late.izin_turleri, {4: 'mazeret'})
            self.assertFalse(any(late.yillik_gerceklesen.values()))
            for ara in range(4):
                for gun in range(1, 4):
                    self.assertEqual(early.gun_musait(gun, ara), gun + 1 > ara)
                    self.assertEqual(late.gun_musait(gun, ara, True), gun > ara)

    def test_daily_shortage_separates_rest_and_absence(self):
        self.data['personeller'][2]['mazeretler'] = [1]
        people = parse_kapasite_personeller(self.data)
        report = gun_bazli_fizibilite_kontrolu(28, people, 2, ara_gun=2)
        detail = report['neden']['detay']
        self.assertEqual(detail['gun'], 1)
        self.assertEqual(detail['mazeretli_adlar'], ['P3'])
        self.assertCountEqual(detail['ay_basi_dinlenen_adlar'], ['P1', 'P2'])
        self.assertEqual(detail['musait_adlar'], ['P4'])

    def test_new_year_leap_day_ids_and_legacy_signature(self):
        for year, month, days in [(2027, 1, ['2026-12-30', '2026-12-31']),
                                  (2028, 3, ['2028-02-28', '2028-02-29'])]:
            data = dict(self.data, yil=year, ay=month, oncekiAyNobetleri={})
            data['personeller'] = [dict(id='person-8', ad='A'), dict(id=1.125, ad='B')]
            empty = plan_girdi_hash(data)
            data.pop('oncekiAyNobetleri')
            self.assertEqual(plan_girdi_hash(data), empty)
            data['oncekiAyNobetleri'] = {days[0]: ['person-8'], days[1]: [1.125]}
            self.assertNotEqual(plan_girdi_hash(data), empty)
            a, b = parse_solver_personeller_coz(data, [])
            self.assertTrue(a.gun_musait(2, 2))
            self.assertFalse(b.gun_musait(2, 2))

    def test_reject_wrong_period_stale_person_and_invalid_values(self):
        for raw in ([], {'2027-01-29': [1]}, {'2027-02-01': [1]}, {'2027-01-31': 1},
                    {'2027-01-31': [1, '1']}, {'2027-01-31': [False]}, {'2027-01-31': [9]}):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                parse_solver_personeller_coz(dict(self.data, oncekiAyNobetleri=raw), [])

    def call(self, fn, code=200):
        with patch.object(main, '_authorized', return_value=True), patch.object(main, 'log_session'), \
                Flask(__name__).test_request_context('/', method='POST', json=self.data):
            response = fn.__wrapped__(request)
            self.assertEqual(response.status_code, code, response.get_json())
            return response.get_json()

    def test_leave_override_and_cell_locks_cannot_override_rest(self):
        for assignment in (
            dict(manuelAtamalar=[dict(personelId=2, gun=2, slotIdx=0, mazeretOnayli=True)]),
            dict(oncekiAtamalar=[dict(personelId=1, gun=1, slotIdx=0)],
                 kilitler=[dict(tur='hucre', gun=1, slotIdx=0)]),
        ):
            self.data.pop('manuelAtamalar', None)
            self.data.update(assignment)
            for fn in (main.nobet_hedef_hesapla, main.nobet_kapasite, main.nobet_coz, main.nobet_dagit):
                self.assertIn('önceki ay', self.call(fn, 400)['error'])

    def test_full_month_preview_capacity_solve_and_invalidation(self):
        # İki boş gün şartı 1–2 Şubat'ta da uygulanır. Ocak nöbetleri
        # Şubat ayının nöbet veya mazeret sayısına eklenmez.
        hedef = self.call(main.nobet_hedef_hesapla)
        self.assertTrue(hedef['basari'], hedef['mesaj'])
        self.data.update(planKontrati=hedef['planKontrati'], planHash=hedef['planHash'])
        kapasite = self.call(main.nobet_kapasite)
        self.assertTrue(kapasite['basari'])
        self.assertEqual([p['musait_gunler'] for p in kapasite['kapasiteler']], [27, 26, 28, 28])
        self.assertTrue(all(p['mazeret_sayisi'] == 0 for p in kapasite['kapasiteler']))
        atamalar = self.call(main.nobet_coz)['atamalar']
        self.assertEqual(len(atamalar), 28)
        for m in atamalar:
            self.assertGreater(m['gun'], {1: 1, 2: 2}.get(m['personel_id'], 0))
        self.data['oncekiAyNobetleri']['2027-01-31'] = [4]
        for fn in (main.nobet_kapasite, main.nobet_coz):
            self.assertEqual(self.call(fn, 409)['error_type'], 'PlanBayat')
