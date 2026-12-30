"""Synthetic browser payloads for the independent monthly schedule check."""

import json
import subprocess
import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from scripts.verify_schedule import verify_schedule


TYPES = ("hici", "prs", "cum", "cmt", "pzr")
# October 2026 starts on Thursday. The 5th has a Sunday holiday override.
DAYS = ["prs", "cum", "cmt", "pzr", "hici", "hici", "hici"] * 4 + ["prs", "cum", "cmt"]
DAYS[4] = "pzr"


def fixture():
    ids = [12.5, 2, 3, 4, 5, 6, 7, 8, 9]
    people = [{"id": pid, "ad": f"SYNTHETIC_{i}"} for i, pid in enumerate(ids)]
    jobs = [{"ad": "Ameliyathane #1", "baseName": "Ameliyathane", "id": 101},
            {"ad": "Mavi Kod", "id": 102}, {"ad": "KVC", "id": 103, "binaId": "B"}]
    assignments, grid, targets = [], {}, {}
    for day, kind in enumerate(DAYS, 1):
        row = []
        for slot, job in enumerate(jobs):
            person = people[3 * ((day - 1) % 3) + slot]
            row.append(person["ad"])
            assignments.append({"gun": day, "slot_idx": slot, "gun_tipi": kind,
                                "personel_id": person["id"], "personel_ad": person["ad"],
                                "gorev_ad": job["ad"], "gorev_base": job.get("baseName", job["ad"])})
        grid[str(day)] = row
    for person in people:
        rows = [a for a in assignments if a["personel_id"] == person["id"]]
        counts = Counter(a["gun_tipi"] for a in rows)
        person.update({t: counts[t] for t in TYPES})
        # Snapshot keys are normalized backend IDs, assignments retain UI IDs.
        key = "236292730393139" if person["id"] == 12.5 else str(person["id"])
        targets[key] = {"hedef_toplam": len(rows), "hedef_tipler": dict(counts),
                        "gorev_kotalari": dict(Counter(a["gorev_base"] for a in rows))}
    request = {
        "yil": 2026, "ay": 10, "slotSayisi": 3, "araGun": 2, "adilDagitim": True,
        "saatDegerleri": dict(zip(TYPES, [6, 0, 10, 14, 20])),
        "resmiTatiller": [{"gun": 5, "tip": "pzr"}],
        "personeller": people, "gorevler": jobs, "planKontrati": {"hedefler": targets},
        "kurallar": [{"tur": "birlikte", "p1": "12.5", "p2": 2, "p3": 3},
                     {"tur": "birlikte", "p1": 2, "p2": 12.5},
                     {"tur": "ayri", "p1": 2, "p2": 3}],
        "birlikteIstisnalari": [{"personelId": "3", "gun": 1}],
    }
    result = {"basari": True, "atamalar": assignments, "cizelge": grid, "sureMs": 789,
              "istatistikler": {"birlikte_gruplar": [
                  {"personel_ids": ["12.5", 2], "hedef_gun_sayisi": 11, "uyumlu_gun_sayisi": 11},
                  {"personel_ids": [2, 3, 12.5], "hedef_gun_sayisi": 11, "uyumlu_gun_sayisi": 10},
              ]}}
    return request, result


class VerifyScheduleTests(unittest.TestCase):
    def setUp(self):
        self.req, self.result = fixture()

    def check(self, *failures):
        report = verify_schedule(self.req, self.result)
        self.assertEqual(report["gecerli"], not failures, report["ihlaller"])
        for name in failures:
            self.assertGreater(report["ihlaller"][name], 0, report["ihlaller"])
        return report

    def test_exact_groups_decimal_ids_and_approved_exceptions(self):
        report = self.check()
        self.assertEqual(report["atama"], 93)
        self.assertEqual(report["rapor_farklari"], {})
        self.assertEqual(report["hedef_sapmalari"], {"toplam": 0, "gun_tipi": 0, "gorev": 0})
        groups = report["birlikte"]
        self.assertEqual(groups["hedef"], 22)
        self.assertEqual(groups["gerceklesen"], 21)
        self.assertEqual(groups["basari_yuzde"], 95.45)
        self.assertEqual([g["gerceklesen"] for g in groups["gruplar"]], [10, 11])
        self.assertEqual(groups["gruplar"][0]["ust_sinir"], 10)
        self.assertNotIn("SYNTHETIC", json.dumps(report))

    def test_kvc_limit_counts_people_not_slots_or_secondary_roles(self):
        self.req["gorevKisitlamalari"] = [
            dict(personelId="12.5", gorevAdi="KVC", tasmaGorevi="Ameliyathane"),
            dict(personelId=2, gorevAdi="Mavi Kod", tasmaGorevi="KVC"),
            dict(personelId=3, gorevAdi="KVC"),
        ]
        self.check()
        self.req["gorevKisitlamalari"][1].update(gorevAdi="KVC", tasmaGorevi="Mavi Kod")
        report = self.check("kvc_gunluk_sinir")
        self.assertEqual(report["ihlaller"]["kvc_gunluk_sinir"], 11)
        self.assertEqual(report["birlikte"]["gruplar"][0]["ust_sinir"], 0)

    def test_same_family_requires_all_three_and_does_not_lower_target(self):
        self.req["gorevler"][2]["gorevAilesi"] = "Special"
        report = self.check()
        trio, pair = report["birlikte"]["gruplar"]
        self.assertEqual((trio["gerceklesen"], trio["ust_sinir"], trio["hedef"]), (0, 0, 11))
        self.assertEqual(pair["gerceklesen"], 11)
        self.assertEqual(report["rapor_farklari"]["birlikte"], 1)
        self.req["kurallar"][0]["politika"] = "hard"
        self.check("zorunlu_birlikte")

    def test_yedek_siniri_yalniz_yedekleri_sayar(self):
        self.req.update(gorevHavuzlariModu="YEDEK", gorevHavuzlari={"KVC": [3, 6, 9]},
                        gorevKisitlamalari=[dict(personelId=3, gorevAdi="KVC", exclusive=False,
                                                 nobetSayisi={"min": 11, "max": 11})],
                        gorevHavuzSinirlari={"KVC": {"min": 10, "max": 10}})
        self.check()
        self.req["gorevHavuzSinirlari"]["KVC"] = {"max": 9}
        self.assertEqual(self.check("kota")["ihlaller"]["kota"], 2)
        self.req["gorevKisitlamalari"][0]["nobetSayisi"] = {"min": 12, "max": 12}
        self.check("min_max", "kota")

    def test_hard_group_ignores_exceptions_belonging_to_other_groups(self):
        self.req["kurallar"][0]["politika"] = "hard"
        self.assertEqual(self.check()["birlikte"]["gruplar"][0]["gerceklesen"], 11)
        self.req["kurallar"][0].update(politika="kullanici_onayli")
        self.req["gorevler"][2]["gorevAilesi"] = "Special"
        self.req["birlikteIstisnalari"] = [{"personelId": 3, "gun": g} for g in range(1, 32, 3)]
        self.check()
        self.req["kurallar"][0]["aslaGevsetme"] = True
        self.check("zorunlu_birlikte")

    def test_custom_hours_holiday_and_friday_weekend(self):
        self.result["istatistikler"]["kalite_skoru"] = {"saat_adaleti": 99}
        report = self.check()
        self.assertEqual(report["aylik"]["saat"]["toplam"], 858)
        self.assertEqual(report["aylik"]["hafta_ici_saat"]["toplam"], 198)
        self.assertEqual(report["aylik"]["hafta_sonu_saat"]["toplam"], 660)
        self.assertEqual(report["aylik"]["hafta_sonu"]["toplam"], 45)
        self.assertEqual([report["gun_tipleri"][t]["toplam"] for t in TYPES], [33, 15, 15, 15, 15])
        self.assertEqual(report["rapor_farklari"]["saat_adaleti"], 1)
        self.req["gunTipleri"] = {str(i): DAYS[i-1] for i in range(31, 0, -1)}
        self.assertEqual(self.check()["aylik"], report["aylik"])
        self.req["saatDegerleri"] = {"hici": "0", "prs": 12, "cum": -1, "cmt": 7.5, "pzr": None}
        self.assertEqual(self.check()["saat_degerleri"], dict(zip(TYPES, [0, 12, 16, 24, 16])))

    def test_missing_history_and_workload_are_not_zero_months(self):
        people = self.req["personeller"]
        for p in people:
            p.update(gecmisDonem={"aylar": []}, gecmisVeriDurumu="tam",
                     yillikGerceklesen={"hici": 4})
        people[0].update(gecmisDonem={"aylar": [2, 5]}, gecmisVeriDurumu="kismi", isYukuKatsayisi=0.5)
        people[1].update(gecmisDonem={"aylar": [2]}, esitlemedenMuaf=True)
        history = self.check()["gecmis"]
        self.assertEqual(history["kisi"], 1)
        before_after = history["ay_ve_katsayi_basina"]
        self.assertEqual(before_after["nobet"]["once"]["ortalama"], 4)
        self.assertEqual(before_after["nobet"]["sonra"]["ortalama"], 10)
        self.assertEqual(before_after["saat"]["once"]["ortalama"], 24)

    def test_duplicate_slot_person_day_invalid_day_and_display(self):
        self.result["atamalar"].append(dict(self.result["atamalar"][0]))
        self.check("tekrar_slot", "cift_gorev")
        self.result["atamalar"].pop()
        self.result["atamalar"][0]["gun"] = 32
        self.check("hatali_atama", "cizelge")
        self.result["atamalar"][0].update(gun=1, personel_ad="MISMATCH")
        self.check("hatali_atama")

    def test_every_leave_type_needs_an_approved_manual_cell(self):
        p = self.req["personeller"][0]
        for key in ("mazeretler", "nobetIzinleri", "yillikIzinler", "egitimler", "raporlar"):
            p[key] = [1]
            self.check("mazeret")
            del p[key]
        p["mazeretler"] = [1]
        manual = {"personelId": "12.5", "gun": 1, "slotIdx": 1, "gorevId": 101, "mazeretOnayli": True}
        self.req["manuelAtamalar"] = [manual]
        self.check()
        manual["gorevId"] = 102
        self.check("manuel", "mazeret")
        del manual["gorevId"]
        manual.update(gorevBaseAdi="Ameliyathane", gorevIdx=0)
        self.check()
        manual.update(gorevBaseAdi="Unknown", gorevIdx=40)
        self.check("manuel", "mazeret")

    def test_gap_requires_pair_specific_exception(self):
        self.req["araGun"] = 3
        count = self.check("ara_gun")["ihlaller"]["ara_gun"]
        self.req["araGunIstisnalari"] = [{"personelId": "12.5", "gun1": 4, "gun2": 1}]
        self.assertEqual(self.check("ara_gun")["ihlaller"]["ara_gun"], count - 1)

    def test_role_permissions_and_backup_pool(self):
        self.req.update(gorevHavuzlari={"Ameliyathane": [4, 7]}, gorevHavuzlariModu="YEDEK",
                        gorevKisitlamalari=[{"personelId": "12.5", "gorevAdi": "Ameliyathane"}])
        self.check()
        self.req["gorevHavuzlariModu"] = "STRICT"
        self.check("yetki")
        self.req["gorevHavuzlariModu"] = "YEDEK"
        self.req["gorevKisitlamalari"][0]["exclusive"] = True
        self.assertEqual(self.check("yetki")["ihlaller"]["yetki"], 20)
        self.req["gorevKisitlamalari"][0]["exclusive"] = False
        self.req["personeller"][0]["yetkiliGorevler"] = ["KVC"]
        self.check("yetki")

    def test_overflow_permission_and_role_exception(self):
        self.req["gorevKisitlamalari"] = [{"personelId": 12.5, "gorevAdi": "KVC", "tasmaGorevi": "Ameliyathane"}]
        self.check()
        self.req["personeller"][0]["yetkiliGorevler"] = ["KVC"]
        self.check("yetki")
        self.req["personeller"][0]["yetkiliGorevler"].append("Ameliyathane")
        del self.req["gorevKisitlamalari"][0]["tasmaGorevi"]
        self.req["kisitlamaIstisnalari"] = [{"personelId": 12.5, "gun": 1, "istisnaGorev": "Ameliyathane"}]
        self.assertEqual(self.check("yetki")["ihlaller"]["yetki"], 10)

    def test_same_building_separation_policy(self):
        self.req["kurallar"][2]["p1"] = 12.5  # Ameliyathane and KVC
        self.check()
        self.req["gorevler"][2]["binaId"] = "ANA_BINA"
        self.assertEqual(self.check("ayri")["ihlaller"]["ayri"], 11)
        self.req["kurallar"][2]["politika"] = "soft"
        self.assertEqual(self.check()["esnek_ayri_cakisma"], 11)
        self.req["kurallar"][2]["aslaGevsetme"] = True
        self.check("ayri")

    def test_mavi_kod_can_share_a_building_with_ameliyathane_and_kvc(self):
        self.req["gorevler"][2]["binaId"] = "ANA_BINA"
        for person, role in zip(self.req["personeller"], ("Ameliyathane", "Mavi Kod", "KVC")):
            person["yetkiliGorevler"] = [role]
        for other in (12.5, 3):
            for policy in ("hard", "soft"):
                with self.subTest(other=other, policy=policy):
                    self.req["kurallar"][2].update(p2=other, politika=policy)
                    report = self.check()
                    self.assertEqual(report["esnek_ayri_cakisma"], 0)
                    self.assertEqual(report["birlikte"]["gruplar"][0]["ust_sinir"], 10)

    def test_day_limits_locked_targets_and_quota_overrides(self):
        self.req.update(kilitliHedefler={"12.5": {"cum": 11}},
                        gorevKotaOverrides={"2": {"Mavi Kod": 0}},
                        gorevKisitlamalari=[{"personelId": 3, "gorevAdi": "KVC",
                                             "gunTipiDagilimi": {"hici": 11}}])
        self.assertGreater(self.check("kilitli_hedef", "kota")["ihlaller"]["kota"], 1)

    def test_plan_specific_tolerances_and_zero_role_quota(self):
        target = self.req["planKontrati"]["hedefler"]["2"]
        target["gorev_kotalari"]["Mavi Kod"] -= 1
        self.req["tamirPolitikasi"] = {"mod": "strict", "otomatikGevsetme": True}
        self.check("plan")
        self.req["adilDagitim"] = False
        self.check()
        target["hedef_toplam"] -= 1
        self.check("plan")
        target["hedef_toplam"] += 1
        self.req["planKontrati"]["uygulama"] = {"gorev_kota_toleransi": 12}
        target["gorev_kotalari"]["Mavi Kod"] = 0
        self.check("plan")

    def test_day_type_tolerance_and_hard_skeleton(self):
        plan = self.req["planKontrati"]
        counts = plan["hedefler"]["2"]["hedef_tipler"]
        counts["cum"] -= 1
        counts["prs"] += 1
        self.check("plan")
        self.req["adilDagitim"] = False
        plan["uygulama"] = {"gun_iskeleti_hard": False, "gun_iskeleti_toleransi": 0}
        plan["gun_iskeleti"] = {"aktif": True, "personel_gunleri": {"2": [1, 2]},
                                "uygulanabilir_personeller": [2]}
        self.check()
        plan["uygulama"]["gun_iskeleti_hard"] = True
        self.check("plan")
        plan["uygulama"]["gun_iskeleti_toleransi"] = 1
        self.check()

    def test_critical_roles_require_individual_permissions_or_pool(self):
        self.req["gorevler"][2]["kritik"] = True
        self.assertEqual(self.check("yetki")["ihlaller"]["yetki"], 31)
        self.req["gorevHavuzlari"] = {"KVC": [3, 6, 9]}
        self.check()
        self.req["gorevHavuzlari"]["KVC"] = []
        self.check("yetki")

    def test_overshooting_one_group_does_not_make_up_another_groups_deficit(self):
        pair, trio = self.result["istatistikler"]["birlikte_gruplar"]
        pair["hedef_gun_sayisi"] = 10
        trio["hedef_gun_sayisi"] = 11
        summary = self.check()["birlikte"]
        self.assertEqual(summary["gerceklesen"], 21)
        self.assertEqual(summary["hedef"], 21)
        self.assertEqual(summary["hedefte_karsilanan"], 20)
        self.assertEqual(summary["basari_yuzde"], 95.24)

    def test_minimum_and_maximum_and_previous_cell_locks(self):
        self.req["personeller"][0]["minNobet"] = 12
        self.check("min_max")
        self.req["kurumProfili"] = "112"
        self.check()
        self.req["personeller"][2]["maxNobet"] = 0
        self.check("min_max")
        self.req["personeller"][2]["maxNobet"] = None
        self.req["oncekiAtamalar"] = [{"gun": 1, "slotIdx": 0, "personelId": 4}]
        self.req["kilitler"] = [{"tur": "hucre", "gun": 1, "slotIdx": 0}]
        self.check("manuel")

    def test_cli_exit_codes_and_privacy(self):
        def run(data, status):
            proc = subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "verify_schedule.py")],
                                  input=json.dumps(data).encode(), capture_output=True, check=False)
            self.assertEqual(proc.returncode, status, proc.stderr)
            self.assertNotIn(b"SYNTHETIC", proc.stdout + proc.stderr)
            return json.loads(proc.stdout if status != 2 else proc.stderr)

        payload = {"request": self.req, "result": self.result}
        self.assertTrue(run(payload, 0)["gecerli"])
        self.result["atamalar"].pop()
        self.assertEqual(run(payload, 1)["bos_slot"], 1)
        self.assertIn("hata", run({"request": self.req}, 2))
        self.result["atamalar"][0]["slot_idx"] = 0.25
        self.assertIn("hata", run(payload, 2))


if __name__ == "__main__":
    unittest.main()
