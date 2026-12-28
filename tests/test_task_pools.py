"""Yedek havuzu sınırları ve günlük destek tercihi için sentetik aylık planlar."""

from collections import Counter
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from flask import Flask, request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))

import main
from gun_iskelet_planlayici import GunIskeletPlanlayici
from hedef_hesaplayici import HedefHesaplayici
from kapasite import gun_bazli_fizibilite_kontrolu
from ortools_solver import NobetSolver
from parsers import parse_solver_gorevler_nobet_coz, parse_solver_personeller_coz
from planlayici import plan_girdi_hash
from solver_models import SolverAtama, SolverKural


class PlanTesti(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.enterContext(patch.object(main, "_authorized", return_value=True))
        self.enterContext(patch.object(main, "log_session"))
        bucket = self.enterContext(patch("firebase_admin.storage.bucket"))
        bucket.return_value.blob.return_value.generate_signed_url.return_value = "test"

    def cagir(self, endpoint, kod=200):
        with self.app.test_request_context("/", method="POST", json=self.data):
            yanit = endpoint.__wrapped__(request)
            self.assertEqual(yanit.status_code, kod, str(yanit.get_json())[:500])
            return yanit.get_json()

    def hedef_al(self):
        sonuc = self.cagir(main.nobet_hedef_hesapla)
        self.assertTrue(sonuc["basari"], sonuc["mesaj"])
        self.data.update(planKontrati=sonuc["planKontrati"], planHash=sonuc["planHash"])
        return {h["id"]: h for h in sonuc["hedefler"]}


class YedekHavuzu(PlanTesti):
    def setUp(self):
        super().setUp()
        self.data = dict(
            sozlesmeSurumu=2, yil=2027, ay=1, slotSayisi=2, araGun=2, adilDagitim=True,
            personeller=[dict(id=i, ad=f"P{i}", minNobet=3, maxNobet=5) for i in range(1, 17)],
            gorevler=[dict(id=10, ad="2 Eylül"), dict(id=11, ad="Ameliyathane")],
            gorevKisitlamalari=[
                dict(personelId=str(i), gorevAdi="2 Eylül", exclusive=False, nobetSayisi=dict(min=4, max=4))
                for i in range(1, 5)
            ],
            gorevHavuzlariModu="YEDEK",
            gorevHavuzlari={"2 Eylül": [str(i) for i in range(5, 14)]},
            gorevHavuzSinirlari={"2 Eylül": dict(min=1, max=2)},
        )

    def test_dort_asil_dokuz_yedek_diger_gorevler_ve_sabitler(self):
        self.data["gorevHavuzlari"]["2 Eylül"].extend([1, 5])  # eski kayıtta asıl ve yinelenen üye
        self.data["manuelAtamalar"] = [dict(gun=d, slotIdx=s, personelId=5)
                                       for d, s in [(1, 0), (5, 0), (10, 1)]]
        self.data["personeller"][4].update(mazeretler=[14, 20], yillikIzinler=[27], maxNobet=4, minNobet=4)
        hedefler = self.hedef_al()
        self.assertEqual(hedefler[5]["gorev_kotalari"], {"2 Eylül": 2, "Ameliyathane": 2})
        self.assertTrue(self.cagir(main.nobet_kapasite)["basari"])
        sonuc = self.cagir(main.nobet_coz)
        self.assertTrue(sonuc["basari"], sonuc["mesaj"])
        atamalar = sonuc["atamalar"]
        self.assertEqual(len(atamalar), 62)
        eylul = Counter(a["personel_id"] for a in atamalar if a["slot_idx"] == 0)
        self.assertEqual([eylul[i] for i in range(1, 5)], [4] * 4)
        self.assertEqual(Counter(eylul[i] for i in range(5, 14)), {1: 3, 2: 6})
        self.assertEqual(set(eylul), set(range(1, 14)))
        for i in range(5, 14):
            self.assertEqual(hedefler[i]["gorev_kotalari"]["2 Eylül"], eylul[i])
            gunler = sorted(a["gun"] for a in atamalar if a["personel_id"] == i)
            self.assertIn(len(gunler), [3, 4, 5])
            self.assertTrue(all(b - a > 2 for a, b in zip(gunler, gunler[1:])))
            if i == 5:
                self.assertTrue(set(gunler).isdisjoint({14, 20, 27}))
                self.assertTrue({1, 5, 10}.issubset(gunler))
        self.data["gorevHavuzSinirlari"]["2 Eylül"]["max"] = 3
        for endpoint in [main.nobet_kapasite, main.nobet_coz]:
            self.assertEqual(self.cagir(endpoint, 409)["error_type"], "PlanBayat")

    def test_sinirlar_eksik_fazla_kapali_ve_elle_girilmis(self):
        temel = deepcopy(self.data)
        for ek, metin in [
            (dict(gorevHavuzSinirlari={"2 Eylül": {"max": 1}}), "en fazla 25"),
            (dict(gorevHavuzSinirlari={"2 Eylül": {"min": 2}}), "en az 34"),
            (dict(manuelAtamalar=[dict(gun=d, slotIdx=0, personelId=5) for d in (1, 4, 7)]), "3 sabit"),
            (dict(gorevKotaOverrides={"5": {"2 Eylül": 3}}), "elle girilen"),
            (dict(gorevKisitlamalari=[dict(k, exclusive=True) for k in temel["gorevKisitlamalari"]]), "kendi aralarında"),
        ]:
            with self.subTest(metin=metin):
                self.data = {**temel, **ek}
                sonuc = self.cagir(main.nobet_hedef_hesapla)
                self.assertFalse(sonuc["basari"])
                self.assertIn(metin, sonuc["mesaj"])
                self.assertIn("2 Eylül", sonuc["mesaj"])

    def test_eski_havuz_ve_hatali_veri(self):
        self.data.pop("gorevHavuzSinirlari")
        imza = plan_girdi_hash(self.data)
        self.data["gorevHavuzSinirlari"] = {}
        self.assertEqual(imza, plan_girdi_hash(self.data))
        for sinir in [{}, {"min": -1}, {"max": 32}, {"max": True}, {"min": 1.5}, {"min": 2, "max": 1},
                      {"min": "1"}, {"alt": 1}, None]:
            self.data["gorevHavuzSinirlari"] = {"2 Eylül": sinir}
            self.assertEqual(self.cagir(main.nobet_hedef_hesapla, 400)["error_type"], "GirdiFormati")
        self.data["gorevHavuzSinirlari"] = {"2 Eylül": {"max": 0}}
        self.assertNotEqual(imza, plan_girdi_hash(self.data))
        self.data["gorevHavuzlariModu"] = "TAM"
        for endpoint in (main.nobet_hedef_hesapla, main.nobet_kapasite, main.nobet_coz, main.nobet_dagit):
            self.assertEqual(self.cagir(endpoint, 400)["error_type"], "GirdiFormati")

    def test_birden_cok_havuz_ve_es_sutunlar_plansiz_ve_kismi_cozum(self):
        veri = dict(personeller=[dict(id=i, ad=f"P{i}") for i in (1, 2, 3)],
                    gorevler=[dict(ad="A #1"), dict(ad="A #2"), dict(ad="B")],
                    gorevHavuzlariModu="YEDEK", gorevHavuzlari={"A": [1], "B": ["1"]},
                    gorevHavuzSinirlari={"A": {"max": 1}, "B": {"min": 2, "max": 2}})
        gorevler = parse_solver_gorevler_nobet_coz(veri, 3)
        kisiler = parse_solver_personeller_coz(veri, gorevler)
        self.assertEqual(kisiler[0].yedek_sinirlari, {"A": (0, 1), "B": (2, 2)})
        for eylem in ["minimum_bosluk_coz", "coz"]:
            solver = NobetSolver(gun_sayisi=4, gun_tipleri={d: "hici" for d in range(1, 5)},
                                 personeller=kisiler, gorevler=gorevler, ara_gun=0,
                                 hedefler={p.id: {"hedef_toplam": 4, "hedef_tipler": {"hici": 4}} for p in kisiler},
                                 max_sure_saniye=2)
            sonuc = getattr(solver, eylem)()
            self.assertTrue(sonuc.basarili, sonuc.mesaj)
            sayilar = Counter(a["slot_idx"] for a in sonuc.atamalar if a["personel_id"] == 1)
            self.assertEqual(sayilar[0] + sayilar[1], 1)
            self.assertEqual(sayilar[2], 2)


class KvcGunlukSinir(PlanTesti):
    def setUp(self):
        super().setUp()
        self.data = dict(
            sozlesmeSurumu=2, yil=2027, ay=1, slotSayisi=3, araGun=2, adilDagitim=True,
            personeller=[dict(id=i, ad=f"P{i}") for i in range(1, 22)],
            gorevler=[dict(ad=ad) for ad in ("KVC", "Mavi Kod #1", "Mavi Kod #2")],
            gorevKisitlamalari=[dict(personelId=str(i), gorevAdi="KVC", tasmaGorevi="Mavi Kod")
                                for i in range(1, 4)],
        )
        self.gorevler = parse_solver_gorevler_nobet_coz(self.data, 3)
        self.kisiler = parse_solver_personeller_coz(self.data, self.gorevler)
        self.temel = dict(gun_sayisi=1, gun_tipleri={1: "hici"}, ara_gun=0, gorevler=self.gorevler)
        self.hedefler = {i: dict(hedef_toplam=1, hedef_tipler=dict(hici=1)) for i in range(1, 7)}

    def test_kvc_ve_iki_mavi_kod_destek_kapaliyken_de_uc_kvc_olamaz(self):
        sabit = [SolverAtama(1, 1, 0), SolverAtama(2, 1, 1)]
        # Sadece KVC yetkisi olması P4'ü ekibe dahil etmez.
        self.kisiler[3].yetkili_gorevler = {"KVC", "Mavi Kod"}
        for n in (3, 4):
            with self.subTest(kisi_sayisi=n):
                kisiler = self.kisiler[:n]
                kapasite = gun_bazli_fizibilite_kontrolu(1, kisiler, 3, manuel_atamalar=sabit)
                self.assertEqual(kapasite["durum"], "INFEASIBLE" if n == 3 else "FEASIBLE")
                hedef = HedefHesaplayici(**self.temel, personeller=kisiler, manuel_atamalar=sabit).hesapla()
                self.assertEqual(hedef.basarili, n == 4, hedef.mesaj)
                for eylem in ("minimum_bosluk_coz", "coz"):
                    solver = NobetSolver(**self.temel, personeller=kisiler, manuel_atamalar=sabit,
                                         hedefler=self.hedefler, max_sure_saniye=2)
                    sonuc = getattr(solver, eylem)()
                    self.assertTrue(sonuc.basarili, sonuc.mesaj)
                    self.assertEqual({a["slot_idx"]: a["personel_id"] for a in sonuc.atamalar},
                                     {0: 1, 1: 2} if n == 3 else {0: 1, 1: 2, 2: 4})
                    if n == 3:
                        self.assertEqual(sonuc.istatistikler["takas_onerileri"], [])
                        self.assertIn("KVC", sonuc.istatistikler["bos_slot_aciklamalari"][0]["aciklama"])

    def test_uc_kvc_birlikte_tercihi_hedef_iskelet_ve_cozumde_siniri_asamaz(self):
        kurallar = [SolverKural("birlikte", [1, 2, 3], politika="soft", hedef_gun_sayisi="hepsi")]
        veri = dict(self.temel, gun_sayisi=2, gun_tipleri={1: "hici", 2: "hici"}, personeller=self.kisiler[:6])
        for p in veri["personeller"]:
            p.min_nobet = p.max_nobet = 1
        hedef = HedefHesaplayici(**veri, birlikte_kurallar=kurallar).hesapla()
        self.assertTrue(hedef.basarili, hedef.mesaj)
        gunler = Counter(g for h in hedef.hedefler if h["id"] <= 3 for g in h["adalet"]["hedef_gunler"])
        self.assertEqual(sorted(gunler.values()), [1, 2])
        iskelet = GunIskeletPlanlayici(**veri, kurallar=kurallar, hedefler_map=self.hedefler).planla()
        gunler = Counter(g for i in ("1", "2", "3") for g in iskelet["personel_gunleri"][i])
        self.assertEqual(sorted(gunler.values()), [1, 2])
        sonuc = NobetSolver(**veri, kurallar=kurallar, hedefler=self.hedefler, max_sure_saniye=2).coz()
        self.assertTrue(sonuc.basarili, sonuc.mesaj)
        self.assertEqual(len(sonuc.atamalar), 6)
        gunler = Counter(a["gun"] for a in sonuc.atamalar if a["personel_id"] <= 3)
        self.assertEqual(sorted(gunler.values()), [1, 2])

    def test_manuel_ve_kilitli_uc_kvc_icin_gun_bildirilir(self):
        self.data.update(
            manuelAtamalar=[dict(gun=7, slotIdx=0, personelId=1), dict(gun=7, slotIdx=1, personelId=2)],
            oncekiAtamalar=[dict(gun=7, slotIdx=2, personelId=3)],
            kilitler=[dict(tur="hucre", gun=7, slotIdx=2)],
        )
        hedef = self.cagir(main.nobet_hedef_hesapla)
        self.assertEqual(hedef["durum"], "INFEASIBLE")
        self.assertRegex(hedef["mesaj"], r"7\. gün KVC.*3 kişi.*en fazla 2")
        sabit = [SolverAtama(i, 1, i-1) for i in (1, 2, 3)]
        solver = NobetSolver(**self.temel, personeller=self.kisiler[:4], manuel_atamalar=sabit,
                             hedefler=self.hedefler)
        sonuc = solver.coz()
        self.assertFalse(sonuc.basarili)
        self.assertEqual(sonuc.istatistikler["manual_conflicts"][0]["code"], "KVC_GUNLUK_SINIR")


class EkipDestegi(PlanTesti):
    def setUp(self):
        super().setUp()
        self.data = dict(
            sozlesmeSurumu=2, yil=2027, ay=1, slotSayisi=3, araGun=2, adilDagitim=True, maxSure=10,
            personeller=[dict(id=i, ad=f"P{i}", minNobet=4, maxNobet=4 if i <= 9 else 5)
                         for i in range(1, 22)],
            gorevler=[dict(id=10, ad="KVC"), dict(id=11, ad="Mavi Kod"), dict(id=12, ad="Ameliyathane")],
            gorevKisitlamalari=[
                dict(personelId=str(i), gorevAdi="KVC", exclusive=True,
                     **(dict(tasmaGorevi="Ameliyathane") if i == 1 else
                        dict(tasmaGorevi="Mavi Kod") if i == 2 else
                        dict(tasmaGorevi="Mavi Kod", ikinciTasmaGorevi="Ameliyathane")))
                for i in range(1, 10)
            ],
            ekipDestekleri={"KVC": [dict(gorevAdi="Mavi Kod"), dict(gorevAdi="Ameliyathane")]}
        )

    def test_dokuz_kisi_kisitlar_ve_mazeret_ile_bes_destek(self):
        self.data["manuelAtamalar"] = [dict(gun=1, slotIdx=2, personelId=1)]
        self.data["personeller"][2].update(yetkiliGorevler=["KVC", "Ameliyathane"], mazeretler=[1, 7, 17])
        hedefler = self.hedef_al()
        for pid in range(1, 10):
            self.assertEqual(sum(hedefler[pid]["gorev_kotalari"].values()), 4)
        self.assertTrue(self.cagir(main.nobet_kapasite)["basari"])
        sonuc = self.cagir(main.nobet_coz)
        self.assertTrue(sonuc["basari"], sonuc["mesaj"])
        self.assertEqual(len(sonuc["atamalar"]), 93)
        rapor, = sonuc["istatistikler"]["ekip_destekleri"]
        self.assertEqual(len(rapor["destekli_gunler"]), 5, rapor)
        self.assertEqual(len(rapor["tek_kisi_gunleri"]), 26)
        self.assertEqual(rapor["ana_eksik_gunler"], [])
        self.assertEqual(rapor["tercih_sayilari"], [4, 1])
        for pid in range(1, 10):
            atamalar = [a for a in sonuc["atamalar"] if a["personel_id"] == pid]
            self.assertEqual(len(atamalar), 4)
            self.assertEqual(len({a["gun"] for a in atamalar}), 4)
            if pid in (1, 3):
                self.assertNotIn(1, [a["slot_idx"] for a in atamalar])
            if pid == 3:
                self.assertFalse({1, 7, 17} & {a["gun"] for a in atamalar})
            if pid == 2:
                self.assertNotIn(2, [a["slot_idx"] for a in atamalar])
        self.data["ekipDestekleri"]["KVC"].reverse()
        self.assertEqual(self.cagir(main.nobet_coz, 409)["error_type"], "PlanBayat")

    def test_iki_mavi_kod_ve_iki_ameliyathane_sutunu_ayni_tercihte_sayilir(self):
        self.data["slotSayisi"] = 5
        self.data["gorevler"] = [dict(ad=ad) for ad in
                                ("KVC", "Mavi Kod #1", "Mavi Kod #2", "Ameliyathane #1", "Ameliyathane #2")]
        self.data["gorevKisitlamalari"] = self.data["gorevKisitlamalari"][:3]
        self.data["gorevKisitlamalari"][1]["tasmaGorevi"] = "Ameliyathane"
        self.data["personeller"] = [dict(id=i, ad=f"P{i}") for i in range(1, 8)]
        self.data["personeller"][1]["mazeretler"] = [1, 2, 5]
        self.data["personeller"][2]["mazeretler"] = [3, 4, 5]
        self.data["personeller"][6]["mazeretler"] = [1, 2, 3, 4]
        # Eski kayıttaki sütun seçimi hangi sütunun tercih sayıldığını değiştirmemeli.
        imza = plan_girdi_hash(self.data)
        self.data["ekipDestekleri"]["KVC"][0]["slotIdx"] = 1
        self.data["ekipDestekleri"]["KVC"][1]["slotIdx"] = 3
        self.assertEqual(plan_girdi_hash(self.data), imza)
        gorevler = parse_solver_gorevler_nobet_coz(self.data, 5)
        kisiler = parse_solver_personeller_coz(self.data, gorevler)
        # P4 her gün iki eşdeğer sütundan birini kapatır. KVC ekibindeki P1 ve P2 Mavi Kod tutamaz.
        sabit = [SolverAtama(4, gun, slot) for gun, slot in enumerate([2, 1, 4, 3], 1)]
        solver = NobetSolver(
            gun_sayisi=5, gun_tipleri={d: "hici" for d in range(1, 6)}, personeller=kisiler, gorevler=gorevler,
            ara_gun=0, manuel_atamalar=sabit,
            hedefler={pid: {"hedef_toplam": n, "hedef_tipler": {"hici": n}}
                      for pid, n in enumerate([5, 2, 2, 5, 5, 5, 1], 1)},
            max_sure_saniye=3)
        sonuc = solver.coz()
        self.assertTrue(sonuc.basarili, sonuc.mesaj)
        self.assertEqual(len(sonuc.atamalar), 25)
        ekip = [a for a in sonuc.atamalar if a["personel_id"] <= 3]
        self.assertEqual({a["gun"]: a["slot_idx"] for a in ekip if a["gorev_base"] != "KVC"},
                         {1: 1, 2: 2, 3: 3, 4: 4})
        self.assertTrue(all(a["personel_id"] == 3 for a in ekip if a["gorev_base"] == "Mavi Kod"))
        rapor, = sonuc.istatistikler["ekip_destekleri"]
        self.assertEqual(rapor["destekli_gunler"], [1, 2, 3, 4])
        self.assertEqual(rapor["tek_kisi_gunleri"], [5])
        self.assertEqual(rapor["tercih_sayilari"], [2, 2])

    def test_gecersiz_tercihler_ve_eski_imza(self):
        temel = deepcopy(self.data)
        for tercihler in [[], {"KVC": [dict(gorevAdi="KVC")]}, {"KVC": [dict(gorevAdi="Mavi Kod", slotIdx=2)]},
                          {"Ameliyathane": []}, {"KVC": [dict(gorevAdi="Mavi Kod")] * 2}]:
            self.data["ekipDestekleri"] = tercihler
            self.assertEqual(self.cagir(main.nobet_hedef_hesapla, 400)["error_type"], "GirdiFormati")
        self.data = temel
        self.data.pop("ekipDestekleri")
        imza = plan_girdi_hash(self.data)
        self.data["ekipDestekleri"] = {}
        self.assertEqual(imza, plan_girdi_hash(self.data))
        self.data["ekipDestekleri"] = {"KVC": []}
        self.assertNotEqual(imza, plan_girdi_hash(self.data))
        for ikinci in ["KVC", "Mavi Kod", "Yok"]:
            self.data["gorevKisitlamalari"][1]["ikinciTasmaGorevi"] = ikinci
            self.assertEqual(self.cagir(main.nobet_hedef_hesapla, 400)["error_type"], "GirdiFormati")

    def test_ayni_ayda_iki_eylul_yedekleri_ve_on_iki_kvc(self):
        self.data["gorevKisitlamalari"][1]["tasmaGorevi"] = "Ameliyathane"
        self.data.update(
            slotSayisi=4, maxSure=16,
            personeller=[dict(id=i, ad=f"P{i}", minNobet=5 if i <= 12 else 4, maxNobet=5 if i <= 12 else 4)
                         for i in range(1, 29)],
            gorevHavuzlariModu="YEDEK", gorevHavuzlari={"2 Eylül": list(range(17, 26))},
            gorevHavuzSinirlari={"2 Eylül": dict(min=1, max=2)},
        )
        self.data["gorevler"].append(dict(id=13, ad="2 Eylül"))
        self.data["gorevKisitlamalari"].extend(
            dict(personelId=i, gorevAdi="KVC", exclusive=True, tasmaGorevi="Mavi Kod",
                 ikinciTasmaGorevi="Ameliyathane", nobetSayisi=dict(min=4, max=5)) for i in range(10, 13))
        self.data["gorevKisitlamalari"].extend(
            dict(personelId=i, gorevAdi="2 Eylül", exclusive=False, nobetSayisi=dict(min=4, max=4))
            for i in range(13, 17))
        hedefler = self.hedef_al()
        sonuc = self.cagir(main.nobet_coz)
        self.assertTrue(sonuc["basari"], sonuc["mesaj"])
        self.assertEqual(len(sonuc["atamalar"]), 124)
        kvc = Counter(a["gun"] for a in sonuc["atamalar"] if a["personel_id"] <= 12)
        self.assertEqual(Counter(kvc.values()), {2: 29, 1: 2})
        rapor, = sonuc["istatistikler"]["ekip_destekleri"]
        self.assertEqual(len(rapor["destekli_gunler"]), 29, rapor)
        self.assertEqual(len(rapor["tek_kisi_gunleri"]), 2)
        self.assertEqual(rapor["ana_eksik_gunler"], [])
        eylul = Counter(a["personel_id"] for a in sonuc["atamalar"] if a["slot_idx"] == 3)
        self.assertEqual(Counter(eylul[i] for i in range(17, 26)), {1: 3, 2: 6})
        for i in range(1, 29):
            gunler = sorted(a["gun"] for a in sonuc["atamalar"] if a["personel_id"] == i)
            self.assertEqual(len(gunler), 5 if i <= 12 else 4)
            self.assertTrue(all(b - a > 2 for a, b in zip(gunler, gunler[1:])))
            if i in (1, 2):
                self.assertEqual(hedefler[i]["gorev_kotalari"].get("Mavi Kod", 0), 0)
                self.assertTrue(all(a["gorev_base"] in {"KVC", "Ameliyathane"}
                                    for a in sonuc["atamalar"] if a["personel_id"] == i))
            if 13 <= i <= 16:
                self.assertEqual(eylul[i], 4)
            if 17 <= i <= 25:
                self.assertEqual(hedefler[i]["gorev_kotalari"]["2 Eylül"], eylul[i])


if __name__ == "__main__":
    unittest.main()
