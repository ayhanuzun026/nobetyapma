"""Hazırlık, tam çözüm ve sabit hücreler için bağımsız, sentetik örnekler."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask, request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))

import main
from gun_iskelet_planlayici import GunIskeletPlanlayici
from kapasite import kapasite_hesapla
from ortools_solver import NobetSolver
from planlayici import ortak_plan_uret, plan_girdi_hash, plan_sabit_atamalari
from preflight_analyzer import analyze_preflight
from solver_models import SolverAtama, SolverGorev, SolverKural, SolverPersonel


class PreparationForecast(unittest.TestCase):
    def setUp(self):
        self.data = dict(
            gun_sayisi=1, gun_tipleri={1: "hici"},
            personeller=[SolverPersonel(1, "P1")],
            gorevler=[SolverGorev(0, "A", 0)],
            kurallar=[], gorev_havuzlari={}, manuel_atamalar=[], ara_gun=2,
        )

    def test_sabit_gorev_ve_onayli_mazeret(self):
        self.data["manuel_atamalar"] = [SolverAtama(1, 1, 0, mazeret_onayli=True)]
        plan = {"gun_iskeleti": {"personel_gunleri": {"1": [1]}}}
        for izin in [set(), {1}]:
            self.data["personeller"][0].mazeret_gunleri = izin
            analiz = analyze_preflight(**self.data, plan_kontrati=plan)
            self.assertEqual(analiz["skor"], 100, analiz)
            self.assertEqual(analiz["sorunlar"], [])
            kapasite = kapasite_hesapla(**self.data, slot_sayisi=1)
            self.assertTrue(kapasite["tam_doluluk_mumkun"])
            self.assertEqual(kapasite["kapasiteler"][0]["musait_gunler"], 1)

    def test_onaysiz_sabit_atamayi_yedek_aday_gizlemez(self):
        self.data["personeller"][0].mazeret_gunleri = {1}
        self.data["personeller"].append(SolverPersonel(2, "P2"))
        self.data["manuel_atamalar"] = [SolverAtama(1, 1, 0)]
        analiz = analyze_preflight(**self.data, plan_kontrati={})
        self.assertEqual(analiz["skor"], 0)
        self.assertEqual(analiz["ozet"]["manuel_cakisma"], 1)
        self.assertIn("MANUEL_ATAMA_CAKISMASI", [s["kod"] for s in analiz["sorunlar"]])

    def test_manuel_gun_diger_gorev_icin_aday_sayilmaz(self):
        self.data["manuel_atamalar"] = [SolverAtama(1, 1, 0)]
        self.data["gorevler"].append(SolverGorev(1, "B", 1))
        analiz = analyze_preflight(**self.data, plan_kontrati={})
        self.assertEqual(analiz["ozet"]["zero_candidate"], 1)
        self.assertEqual(analiz["metrikler"]["zero_candidate_preview"][0]["rol"], "B")

    def test_aday_sifir_tavan_ve_kotalar(self):
        for p, plan in [
            (SolverPersonel(1, "P1", max_nobet=0), {}),
            (SolverPersonel(1, "P1", gorev_gun_tipi_dagilimlari={"A": {"hici": 0}}), {}),
            (SolverPersonel(1, "P1"), {"hedefler": {"1": {"gorev_kotalari": {"A": 0}}}}),
        ]:
            self.data["personeller"] = [p]
            analiz = analyze_preflight(**self.data, plan_kontrati=plan)
            self.assertEqual(analiz["ozet"]["zero_candidate"], 1, analiz)
            self.assertLess(analiz["skor"], 100)

    def test_ayri_tutma_bina_bazinda(self):
        self.data["personeller"].append(SolverPersonel(2, "P2"))
        self.data["gorevler"].append(SolverGorev(1, "B", 1))
        self.data["kurallar"] = [SolverKural("ayri", [1, 2], "hard")]
        for bina, durum in [("ANA_BINA", "INFEASIBLE"), ("B", "FEASIBLE")]:
            self.data["gorevler"][1].bina_id = bina
            kapasite = kapasite_hesapla(**self.data, slot_sayisi=2)
            self.assertEqual(kapasite["teshis"]["gun_bazli_on_analiz"]["durum"], durum)
            self.assertEqual(kapasite["durum"], durum)
            analiz = analyze_preflight(**self.data, plan_kontrati={})
            self.assertEqual(analiz["ozet"]["ayri_cakisma"], int(durum == "INFEASIBLE"))
        self.data["gorevler"][1].exclusive = True
        kapasite = kapasite_hesapla(**self.data, slot_sayisi=2)
        self.assertEqual(kapasite["durum"], "INFEASIBLE")
        self.assertNotEqual(kapasite["neden"]["kod"], "AYRI_KURALI_CAKISMASI")

    def test_ayri_kurali_mavi_kod_ile_ameliyathane_ve_kvc_arasinda_engel_degil(self):
        self.data["personeller"].append(SolverPersonel(2, "P2"))
        self.data["kurallar"] = [SolverKural("ayri", [1, 2], "hard")]
        sabitler = [SolverAtama(1, 1, 0), SolverAtama(2, 1, 1)]
        for ilk, ikinci, izinli in [
            ("Ameliyathane #1", "Mavi Kod #2", True),
            ("MAVİ KOD", "KVC", True),
            ("AMELİYATHANE", "KVC", False),
            ("Ameliyathane #1", "Ameliyathane #3", False),
            ("Mavi Kod #1", "Mavi Kod #2", False),
            ("Mavi Kod", "Acil", False),
        ]:
            with self.subTest(ilk=ilk, ikinci=ikinci):
                self.data["gorevler"] = [SolverGorev(0, ilk, 0), SolverGorev(1, ikinci, 1)]
                sabit = dict(self.data, manuel_atamalar=sabitler)
                ozet = analyze_preflight(**sabit, plan_kontrati={})["ozet"]
                self.assertEqual(ozet["manuel_cakisma"], int(not izinli))
                self.assertEqual(ozet["ayri_cakisma"], int(not izinli))

                # İki sütunu doldurabilmek için iki kişi de aynı gün çalışmalı.
                kapasite = kapasite_hesapla(**self.data, slot_sayisi=2)
                durum = "FEASIBLE" if izinli else "INFEASIBLE"
                self.assertEqual(kapasite["durum"], durum)
                self.assertEqual(kapasite["teshis"]["gun_bazli_on_analiz"]["durum"], durum)
                plan = ortak_plan_uret(**self.data)
                self.assertEqual(plan["basarili"], izinli, plan["mesaj"])
                hedefler = {pid: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}} for pid in (1, 2)}
                sonuc = NobetSolver(**self.data, hedefler=hedefler, max_sure_saniye=2).coz()
                self.assertEqual(len(sonuc.atamalar), 2 if izinli else 1)

    def test_ameliyathane_sabitken_iskelet_ve_bos_gorev_onerisi_mavi_kodu_acik_tutar(self):
        self.data.update(
            personeller=[SolverPersonel(1, "P1"), SolverPersonel(2, "P2")],
            gorevler=[SolverGorev(i, ad, i) for i, ad in enumerate(("Ameliyathane", "KVC", "Mavi Kod"))],
            kurallar=[SolverKural("ayri", [1, 2], "hard")],
            manuel_atamalar=[SolverAtama(1, 1, 0)],
        )
        hedefler = {pid: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}} for pid in (1, 2)}
        iskelet = GunIskeletPlanlayici(**self.data, hedefler_map=hedefler).planla()
        self.assertEqual(iskelet["personel_rol_gunleri"]["2"], {"1": "Mavi Kod"})

        solver = NobetSolver(**self.data, hedefler=hedefler)
        sabit = [{"gun": 1, "slot_idx": 0, "personel_id": 1}]
        sebepler = {a["gorev"]: a["sebep_sayilari"] for a in solver._bos_slot_aciklamalari(sabit)}
        self.assertEqual(sebepler["KVC"]["ayri"], 1)
        self.assertNotIn("ayri", sebepler["Mavi Kod"])
        oneriler = solver._bos_slot_takas_onerileri(sabit)
        self.assertEqual([(o["gorev"], o["personel_id"]) for o in oneriler], [("Mavi Kod", 2)])

    def test_iskelet_ayni_rolun_baska_binadaki_dolu_sutununu_aday_saymaz(self):
        self.data.update(
            personeller=[SolverPersonel(1, "P1", yetkili_gorevler={"KVC"}),
                         SolverPersonel(2, "P2", yetkili_gorevler={"Ameliyathane"}), SolverPersonel(3, "P3")],
            gorevler=[SolverGorev(0, "Ameliyathane", 0), SolverGorev(1, "KVC", 1),
                      SolverGorev(2, "KVC", 2, bina_id="EK")],
            kurallar=[SolverKural("ayri", [1, 2], "hard")],
        )
        hedefler = {pid: {"hedef_toplam": 1, "hedef_tipler": {"hici": 1}} for pid in (1, 2, 3)}
        for sabit in ([], [SolverAtama(2, 1, 0)]):
            for dolu in (1, 2):
                with self.subTest(ameliyathane_sabit=bool(sabit), dolu=dolu):
                    self.data["manuel_atamalar"] = [*sabit, SolverAtama(3, 1, dolu)]
                    iskelet = GunIskeletPlanlayici(**self.data, hedefler_map=hedefler).planla()
                    self.assertEqual(iskelet["kullanilabilir"], dolu == 1)

    def test_tek_pazar_iki_kez_sayilmaz_ve_saatler_korunur(self):
        self.data["gun_tipleri"] = {1: "pzr"}
        plan = {"hedefler": {"1": {"hedef_tipler": {"cum": 1, "cmt": 1}}}}
        for saatler, adet in [({}, 1), ({"cmt": 16}, 1), ({"pzr": 12}, 0)]:
            analiz = analyze_preflight(**self.data, plan_kontrati=plan, saat_degerleri=saatler)
            detay = analiz["metrikler"]["tip_fallback"]["kisi"][0]
            self.assertEqual(len(detay["transferler"]), adet)
            self.assertFalse(detay["otomatik_uygulanabilir"])
        plan["uygulama"] = {"gun_tipi_toleransi": 0}
        analiz = analyze_preflight(**self.data, plan_kontrati=plan)
        self.assertEqual(analiz["metrikler"]["tip_fallback"]["kisi"][0]["transferler"], [])

    def test_ozel_saatler_pazar_icin_ters_yonde_de_kullanilir(self):
        plan = {"hedefler": {1: {"hedef_tipler": {"pzr": 1}}}}
        analiz = analyze_preflight(**self.data, plan_kontrati=plan, saat_degerleri={"pzr": 8})
        self.assertEqual(analiz["metrikler"]["tip_fallback"]["kisi"][0]["transferler"],
                         [{"from": "pzr", "to": "hici", "adet": 1}])

    def test_kismi_ve_uygulanamaz_sonuc_tam_puan_almaz(self):
        for veri in [{"status": "INFEASIBLE"}, {"status": "FEASIBLE", "bos_slot_sayisi": 1}]:
            analiz = analyze_preflight(**self.data, plan_kontrati={}, cozum_istatistikleri=veri)
            self.assertLess(analiz["skor"], 100)
            self.assertTrue(analiz["sorunlar"])


class PreparationEndpoints(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.enterContext(patch.object(main, "_authorized", return_value=True))
        self.enterContext(patch.object(main, "log_session"))
        self.data = dict(
            sozlesmeSurumu=2, yil=2026, ay=2, slotSayisi=1, araGun=2, adilDagitim=True,
            personeller=[dict(id=i, ad=f"P{i}") for i in range(1, 5)],
            gorevler=[dict(id=10, ad="A", baseName="A")],
            kilitler=[dict(tur="hucre", gun=1, slotIdx=0)],
            oncekiAtamalar=[dict(gun=d, slotIdx=0, personelId=1) for d in [1, 2]],
        )

    def call(self, endpoint, code=200):
        with self.app.test_request_context("/", method="POST", json=self.data):
            response = endpoint.__wrapped__(request)
            self.assertEqual(response.status_code, code, response.get_json())
            return response.get_json()

    def test_hedef_kapasite_ve_sonuc_ayni_hucreyi_kilitler(self):
        hedef = self.call(main.nobet_hedef_hesapla)
        self.assertTrue(hedef["basari"])
        self.data.update(planKontrati=hedef["planKontrati"], planHash=hedef["planHash"])
        self.assertTrue(self.call(main.nobet_kapasite)["basari"])
        sonuc = self.call(main.nobet_coz)
        self.assertTrue(sonuc["basari"])
        self.assertEqual(sonuc["atamalar"][0]["personel_id"], 1)
        self.assertEqual(sonuc["hazirlikAnalizi"]["ozet"]["iskelet_gecersiz_gun"], 0)
        self.data["oncekiAtamalar"][1]["personelId"] = 2
        self.assertEqual(plan_girdi_hash(self.data), hedef["planHash"])
        self.data["oncekiAtamalar"][0]["personelId"] = 3
        self.assertNotEqual(plan_girdi_hash(self.data), hedef["planHash"])
        for endpoint in [main.nobet_kapasite, main.nobet_coz]:
            self.assertEqual(self.call(endpoint, 409)["error_type"], "PlanBayat")

    def test_aragun_cakismasi_tum_asamalarda_kesin_ret(self):
        self.data["kilitler"] = [dict(tur="hafta", gunBaslangic=1, gunBitis=2)]
        for endpoint, code in [(main.nobet_hedef_hesapla, 200), (main.nobet_kapasite, 200),
                               (main.nobet_coz, 400), (main.nobet_dagit, 400)]:
            result = self.call(endpoint, code)
            self.assertEqual(result["durum"], "INFEASIBLE")
            self.assertEqual(result["karar_durumu"], "INFEASIBLE")

    def test_slot_sayisi_yokken_gercek_gorev_sayisi_kullanilir(self):
        del self.data["slotSayisi"]
        hedef = self.call(main.nobet_hedef_hesapla)
        self.assertEqual(hedef["planHash"], plan_girdi_hash(dict(self.data, slotSayisi=1)))
        self.data.update(planKontrati=hedef["planKontrati"], planHash=hedef["planHash"])
        self.assertEqual(self.call(main.nobet_kapasite)["toplam_slot"], 28)
        sonuc = self.call(main.nobet_coz)
        self.assertEqual(len(sonuc["atamalar"]), 28)
        self.assertEqual(sonuc["istatistikler"]["bos_slot_sayisi"], 0)

    def test_kilit_ve_manuel_atama_cakismasi(self):
        self.data["manuelAtamalar"] = [dict(gun=1, slotIdx=0, personelId=1, mazeretOnayli=True)]
        atamalar = plan_sabit_atamalari(self.data, [SolverPersonel(1, "P1")], [SolverGorev(10, "A", 0)], 28)
        self.assertEqual(len(atamalar), 1)
        self.assertTrue(atamalar[0].mazeret_onayli)
        self.data["manuelAtamalar"][0]["personelId"] = 2
        for endpoint in [main.nobet_hedef_hesapla, main.nobet_kapasite, main.nobet_coz, main.nobet_dagit]:
            self.assertEqual(self.call(endpoint, 400)["error_type"], "GirdiFormati")

    def test_hatali_gecmis_dort_fonksiyonda_da_400(self):
        self.data["personeller"][0]["gecmisDonem"] = {"aylar": [1, 1]}
        for endpoint in [main.nobet_hedef_hesapla, main.nobet_kapasite, main.nobet_coz, main.nobet_dagit]:
            self.assertEqual(self.call(endpoint, 400)["error_type"], "GirdiFormati")


if __name__ == "__main__":
    unittest.main()
