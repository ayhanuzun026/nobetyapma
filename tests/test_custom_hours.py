"""Saat ayarlarının plan, ön kontrol ve çizelgeye tutarlı yansıması."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))

from gun_iskelet_planlayici import GunIskeletPlanlayici
from ortools_solver import NobetSolver
from planlayici import ortak_plan_uret, plan_girdi_hash
from solver_models import SolverGorev, SolverKural, SolverPersonel
from utils import SAAT_DEGERLERI, esdeger_tip_gruplari, normalize_saat_degerleri


class CustomHoursTest(unittest.TestCase):
    def setUp(self):
        self.args = dict(
            gun_sayisi=2, gun_tipleri={1: "cum", 2: "pzr"}, ara_gun=0,
            personeller=[SolverPersonel(id=1, ad="A", mazeret_gunleri={1})],
            gorevler=[SolverGorev(id=1, ad="Acil", slot_idx=0, base_name="Acil")],
        )
        self.targets = {1: {"hedef_toplam": 1, "hedef_tipler": {"cum": 1}}}

    def test_hash_uses_effective_hours(self):
        raw = {"hici": "0", "prs": 12, "cum": -1, "cmt": 7.5, "pzr": None, "x": 1}
        expected = {**SAAT_DEGERLERI, "hici": 0, "prs": 12}
        self.assertEqual(normalize_saat_degerleri(raw), expected)
        self.assertEqual(normalize_saat_degerleri({"hici": True, "prs": "NaN"}), SAAT_DEGERLERI)
        data = {"yil": 2026, "ay": 10, "slotSayisi": 1}
        self.assertEqual(plan_girdi_hash(data), plan_girdi_hash(dict(data, saatDegerleri=[])))
        self.assertNotEqual(plan_girdi_hash(data), plan_girdi_hash(dict(data, saatDegerleri=raw)))
        self.assertEqual(plan_girdi_hash(dict(data, saatDegerleri=raw)),
                         plan_girdi_hash(dict(data, saatDegerleri=expected)))

    def test_precheck_mentions_matching_hours_only(self):
        for sun_hours in [12, 14]:
            result = ortak_plan_uret(**self.args, saat_degerleri={"cum": 12, "pzr": sun_hours})
            self.assertFalse(result["basarili"])
            note = result["hedef_sonuc"].istatistikler["hedef_tanisi"].get("esdeger_gun_notu")
            if sun_hours == 12:
                self.assertIn("12 saat", note["mesaj"])
                self.assertFalse(note["otomatik_uygulanabilir"])
            else:
                self.assertIsNone(note)

    def test_unequal_hours_are_not_equivalent(self):
        self.assertEqual(esdeger_tip_gruplari(SAAT_DEGERLERI)["cmt"], [])
        hours = {"cum": 10, "pzr": 12, "cmt": 10}
        skeleton = GunIskeletPlanlayici(**self.args, hedefler_map=self.targets, saat_degerleri=hours)
        solver = NobetSolver(**self.args, hedefler=self.targets, saat_degerleri=hours)
        self.assertEqual(solver.esdeger_tipler["cum"], ["cmt"])
        self.assertEqual(solver.esdeger_tipler, skeleton.esdeger_tipler)
        self.assertIs(skeleton._birlikte_kaynak_tip_bul(1, "pzr", allow_equivalent=True), False)
        self.assertEqual(skeleton.planla()["esdeger_gecisler"], [])

    def test_zero_hour_value_survives_target_and_solver(self):
        self.args["personeller"].append(SolverPersonel(id=2, ad="B", mazeret_gunleri={2}))
        hours = {"cum": 0, "pzr": 12}
        plan = ortak_plan_uret(**self.args, saat_degerleri=hours)
        self.assertTrue(plan["basarili"], plan["mesaj"])
        targets = plan["hedef_sonuc"].hedefler
        self.assertEqual({row["id"]: row["saat"] for row in targets}, {1: 12, 2: 0})
        result = NobetSolver(
            **self.args, saat_degerleri=hours, hedefler=plan["hedefler_map"],
            plan_kontrati=plan["plan_kontrati"].to_dict(), max_sure_saniye=2,
        ).coz()
        self.assertTrue(result.basarili, result.mesaj)
        self.assertEqual(len(result.atamalar), 2)
        self.assertEqual(result.istatistikler["kalite_skoru"]["saat_adaleti"], 100)

    def test_group_and_individual_transfers_report_configured_hours(self):
        self.args["gun_tipleri"][2] = "cmt"
        hours = {"cum": 12, "cmt": 12}
        for grouped in [False, True]:
            if grouped:
                self.args["personeller"].append(SolverPersonel(id=2, ad="B"))
                self.args["gorevler"].append(SolverGorev(id=2, ad="Acil #2", slot_idx=1, base_name="Acil"))
                self.args["kurallar"] = [SolverKural(tur="birlikte", kisiler=[1, 2], politika="soft")]
                self.targets[2] = {"hedef_toplam": 1, "hedef_tipler": {"cmt": 1}}
            skeleton = GunIskeletPlanlayici(**self.args, hedefler_map=self.targets, saat_degerleri=hours)
            changes = skeleton.planla()["esdeger_gecisler"]
            self.assertEqual(len(changes), 1)
            self.assertEqual(changes[0]["kaynak_saat"], 12)
            self.assertEqual(changes[0]["hedef_saat"], 12)
            self.assertEqual(changes[0]["gun"], 2)


if __name__ == "__main__":
    unittest.main()
