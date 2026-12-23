"""Kişi-görev kısıtlamasında yalnız aylık sayı seçilen planlar."""

from collections import Counter
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from flask import Flask, request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))

import main
from parsers import parse_solver_gorevler_nobet_coz, parse_solver_personeller_coz
from planlayici import plan_girdi_hash


class KisitNobetSayisi(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.enterContext(patch.object(main, "_authorized", return_value=True))
        self.enterContext(patch.object(main, "log_session"))
        bucket = self.enterContext(patch("firebase_admin.storage.bucket"))
        bucket.return_value.blob.return_value.generate_signed_url.return_value = "test"
        self.data = dict(
            sozlesmeSurumu=2, yil=2027, ay=1, slotSayisi=1, araGun=2, adilDagitim=True,
            personeller=[dict(id=i, ad=f"P{i}") for i in range(1, 8)],
            gorevler=[dict(id=10, ad="KVC", baseName="KVC")],
            gorevKisitlamalari=[
                dict(personelId=str(i), gorevAdi="KVC", exclusive=True, nobetSayisi=dict(min=4, max=5))
                for i in range(1, 8)
            ],
        )
        self.kisitlar = self.data["gorevKisitlamalari"]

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

    def test_ocak_31_gun_aralik_izin_sabit_ve_dinlenme(self):
        self.data["personeller"][0].update(mazeretler=[2, 9], yillikIzinler=[16, 23], nobetIzinleri=[30])
        self.data["manuelAtamalar"] = [dict(gun=1, slotIdx=0, personelId=1)]
        self.data["saatDegerleri"] = dict(hici=10, prs=12, cum=14, cmt=20, pzr=18)
        self.kisitlar[0]["nobetSayisi"]["max"] = 4
        hedefler = self.hedef_al()
        self.assertEqual(hedefler[1]["hedef_cmt"], 0)
        self.assertEqual(hedefler[1]["gorev_kotalari"], {"KVC": 4})
        for h in hedefler.values():
            self.assertEqual(h["saat"], sum(h["hedef_" + t] * saat for t, saat in self.data["saatDegerleri"].items()))
        self.assertTrue(self.cagir(main.nobet_kapasite)["basari"])
        sonuc = self.cagir(main.nobet_coz)
        self.assertTrue(sonuc["basari"], sonuc["mesaj"])
        gunler = {pid: sorted(a["gun"] for a in sonuc["atamalar"] if a["personel_id"] == pid)
                  for pid in hedefler}
        self.assertEqual(sorted(d for tarihler in gunler.values() for d in tarihler), list(range(1, 32)))
        self.assertEqual(Counter(map(len, gunler.values())), {4: 4, 5: 3})
        self.assertEqual(len(gunler[1]), 4)
        self.assertIn(1, gunler[1])
        self.assertTrue(set(gunler[1]).isdisjoint({2, 9, 16, 23, 30}))
        for tarihler in gunler.values():
            self.assertTrue(all(b - a > 2 for a, b in zip(tarihler, tarihler[1:])))
        self.kisitlar[0]["nobetSayisi"]["max"] = 5
        for endpoint in [main.nobet_kapasite, main.nobet_coz]:
            self.assertEqual(self.cagir(endpoint, 409)["error_type"], "PlanBayat")

    def test_112_mesaisi_acik_kalsa_da_sayi_kesin(self):
        self.data["kurumProfili"] = "112"
        self.kisitlar[0]["nobetSayisi"] = dict(min=1, max=1)
        self.data["personeller"][0]["minNobet"] = 7
        self.assertEqual(self.hedef_al()[1]["hedef_toplam"], 1)
        sonuc = self.cagir(main.nobet_dagit)
        self.assertTrue(sonuc["basari"], sonuc["mesaj"])
        self.assertEqual(sum(gun[0] == "P1" for gun in sonuc["cizelge"].values()), 1)

    def test_tasma_gorevi_ve_sabit_atama_toplam_sayiya_dahil(self):
        self.data.update(slotSayisi=2, manuelAtamalar=[dict(gun=1, slotIdx=1, personelId=1)])
        self.data["gorevler"].append(dict(id=11, ad="Yedek", baseName="Yedek"))
        self.data["personeller"].extend(dict(id=i, ad=f"P{i}") for i in range(8, 15))
        self.kisitlar[0].update(tasmaGorevi="Yedek", nobetSayisi=dict(min=4, max=4))
        hedef = self.hedef_al()[1]
        self.assertEqual(sum(hedef["gorev_kotalari"].values()), 4)
        self.assertGreaterEqual(hedef["gorev_kotalari"]["Yedek"], 1)
        sonuc = self.cagir(main.nobet_coz)
        self.assertTrue(sonuc["basari"], sonuc["mesaj"])
        self.assertEqual(len(sonuc["atamalar"]), 62)
        self.assertEqual(sum(a["personel_id"] == 1 for a in sonuc["atamalar"]), 4)
        self.assertTrue(all(a["personel_id"] <= 7 for a in sonuc["atamalar"] if a["slot_idx"] == 0))

    def test_kapali_grupta_eksik_ve_fazla_aciklanir(self):
        self.data["personeller"].append(dict(id=8, ad="Grup dışı"))
        for adet, metin in [(4, "en fazla 28"), (5, "en az 35")]:
            for k in self.kisitlar:
                k["nobetSayisi"] = dict(min=adet, max=adet)
            sonuc = self.cagir(main.nobet_hedef_hesapla)
            self.assertEqual(sonuc["durum"], "INFEASIBLE")
            self.assertIn("KVC", sonuc["mesaj"])
            self.assertIn(metin, sonuc["mesaj"])
        for k in self.kisitlar:
            k.update(exclusive=False, nobetSayisi=dict(min=4, max=4))
        self.assertEqual(self.hedef_al()[8]["hedef_toplam"], 3)

    def test_manuel_izin_kilit_ve_kisi_siniri_ihlal_edilmez(self):
        temel = deepcopy(self.data)
        for ek, kisi, mesaj in [
            ({"manuelAtamalar": [dict(gun=d, slotIdx=0, personelId=1) for d in [1,4,7,10,13,16]]}, {}, "sabit"),
            ({"kilitliHedefler": {"1": {"hici": 3}}}, {}, "kilitli hedef"),
            ({}, {"mazeretler": list(range(7,32))}, "en fazla"),
            ({}, {"maxNobet": 3}, "personel kartında"),
            ({}, {"minNobet": 6}, "personel kartında"),
        ]:
            with self.subTest(mesaj=mesaj):
                self.data = deepcopy(temel)
                self.data.update(ek)
                self.data["personeller"][0].update(kisi)
                sonuc = self.cagir(main.nobet_hedef_hesapla)
                self.assertFalse(sonuc["basari"])
                self.assertIn("P1", sonuc["mesaj"])
                self.assertIn(mesaj, sonuc["mesaj"])

    def test_bos_gun_tipi_yerine_sayi_ve_eski_kayitlar(self):
        self.kisitlar[0].pop("nobetSayisi")
        self.kisitlar[1].pop("nobetSayisi")
        self.kisitlar[1].update(gunTipiDagilimi=dict(hici=3, prs=1, cum=1, cmt=0, pzr=0))
        imza = plan_girdi_hash(self.data)
        self.kisitlar[0].update(nobetSayisi=None)
        self.assertEqual(imza, plan_girdi_hash(self.data))
        self.kisitlar[0].update(nobetSayisi=dict(min=4,max=5))
        self.assertNotEqual(imza, plan_girdi_hash(self.data))
        self.assertEqual(self.hedef_al()[2]["hedef_cmt"], 0)

    def test_gecersiz_sayi_ve_karisik_mod_reddedilir(self):
        for deger in [4, {}, {"min": 4}, {"min": 0, "max": 5}, {"min": 5, "max": 4},
                      {"min": 1, "max": 32}, {"min": 4.5, "max": 5}, {"min": True, "max": 5}]:
            self.kisitlar[0]["nobetSayisi"] = deger
            self.assertEqual(self.cagir(main.nobet_hedef_hesapla, 400)["error_type"], "GirdiFormati")
        self.kisitlar[0].update(nobetSayisi=dict(min=4,max=5), gunTipiDagilimi=dict(cmt=1))
        for endpoint in [main.nobet_hedef_hesapla, main.nobet_kapasite, main.nobet_dagit, main.nobet_coz]:
            self.assertEqual(self.cagir(endpoint, 400)["error_type"], "GirdiFormati")
        self.kisitlar[0].pop("gunTipiDagilimi")
        roller = parse_solver_gorevler_nobet_coz(self.data, 1)
        for gecersiz in [dict(personelId="yok"), dict(gorevAdi="yok"), dict(personelId="2")]:
            with self.assertRaises(ValueError):
                parse_solver_personeller_coz({**self.data, "gorevKisitlamalari": [
                    {**self.kisitlar[0], **gecersiz}, *self.kisitlar[1:]]}, roller)


if __name__ == "__main__":
    unittest.main()
