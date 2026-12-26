"""Görev yetkileri farklı kişilerin aylık yükünü birlikte dengeleme."""

from collections import Counter
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from flask import Flask, request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))

import main


SALON = "Ameliyathane"
MAVI = "Mavi Kod"


class KotaDengesi(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.enterContext(patch.object(main, "_authorized", return_value=True))
        self.enterContext(patch.object(main, "log_session"))
        bucket = self.enterContext(patch("firebase_admin.storage.bucket"))
        bucket.return_value.blob.return_value.generate_signed_url.return_value = "test"
        self.data = dict(
            sozlesmeSurumu=2, yil=2027, ay=1, slotSayisi=2, araGun=2, adilDagitim=True,
            personeller=[dict(id=i, ad=f"P{i}") for i in range(1, 16)],
            gorevler=[dict(id=10, ad=SALON), dict(id=11, ad=MAVI)],
            gorevKisitlamalari=[
                dict(personelId=i, gorevAdi=SALON if i <= 7 else MAVI, exclusive=False)
                for i in range(1, 15) if i != 8
            ],
            manuelAtamalar=[dict(gun=1, slotIdx=0, personelId=1)],
            gorevKotaOverrides={"15": {SALON: 1, MAVI: 3}, "2": {SALON: 4}},
        )
        # P1 ve P8'in eski otomatik kotaları tahsis sınırı değildir.
        self.data["personeller"][0].update(gorevKotalari={SALON: 3}, mazeretler=[8, 9, 10])
        self.data["personeller"][7].update(
            yetkiliGorevler=[SALON, MAVI], gorevKotalari={SALON: 4, MAVI: 1})
        self.data["personeller"][14].update(yetkiliGorevler=[SALON, MAVI])

    def cagir(self, endpoint):
        with self.app.test_request_context("/", method="POST", json=self.data):
            yanit = endpoint.__wrapped__(request)
            sonuc = yanit.get_json()
            self.assertEqual(yanit.status_code, 200, str(sonuc)[:500])
            self.assertTrue(sonuc["basari"], sonuc.get("mesaj"))
            return sonuc

    def dagilimi_dogrula(self, atamalar):
        roller = [g["ad"] for g in self.data["gorevler"]]
        self.assertEqual(Counter((gun, rol) for _, gun, rol in atamalar),
                         Counter((gun, rol) for gun in range(1, 32) for rol in roller))
        kotalar = {p["id"]: Counter(rol for pid, _, rol in atamalar if pid == p["id"])
                   for p in self.data["personeller"]}
        self.assertTrue(all(sum(k.values()) in (4, 5) for k in kotalar.values()), kotalar)
        self.assertIn((1, 1, SALON), atamalar)
        self.assertFalse(any(pid == 1 and gun in (8, 9, 10) for pid, gun, _ in atamalar))
        for k in self.data["gorevKisitlamalari"]:
            self.assertEqual(set(kotalar[k["personelId"]]), {k["gorevAdi"]})
        for pid, elle in self.data["gorevKotaOverrides"].items():
            self.assertEqual(kotalar[int(pid)], elle)
        # Tek görevli yedi kişiye en az 28, P15'e tam bir salon nöbeti
        # verildiğinde P8'in salonda en fazla iki nöbeti kalabilir.
        self.assertGreaterEqual(kotalar[1][SALON], 4)
        self.assertLessEqual(kotalar[8][SALON], 2)
        self.assertGreaterEqual(kotalar[8][MAVI], 2)
        self.assertEqual({pid for pid, k in kotalar.items() if k["KVC"]},
                         set(range(16, len(kotalar) + 1)))

    def hedef_ve_listeyi_dogrula(self):
        hedef = self.cagir(main.nobet_hedef_hesapla)
        self.dagilimi_dogrula([
            (h["id"], int(gun), rol) for h in hedef["hedefler"]
            for gun, rol in h["adalet"]["hedef_rol_gunleri"].items()
        ])
        self.data.update(planKontrati=hedef["planKontrati"], planHash=hedef["planHash"])
        sonuc = self.cagir(main.nobet_coz)
        self.dagilimi_dogrula([
            (a["personel_id"], a["gun"], self.data["gorevler"][a["slot_idx"]]["ad"])
            for a in sonuc["atamalar"]
        ])

    def test_iki_gorevli_personel_mavi_koda_kaydirilir(self):
        self.hedef_ve_listeyi_dogrula()

    def test_kapali_kvc_ekibi_diger_gorevlerin_dengesini_bozmaz(self):
        self.data["slotSayisi"] = 3
        self.data["gorevler"].append(dict(id=12, ad="KVC"))
        for i in range(16, 23):
            self.data["personeller"].append(dict(id=i, ad=f"P{i}"))
            self.data["gorevKisitlamalari"].append(dict(personelId=i, gorevAdi="KVC", exclusive=True))
        self.data["personeller"][7]["yetkiliGorevler"].append("KVC")
        self.data.update(gorevHavuzlariModu="YEDEK", gorevHavuzlari={"KVC": [8]})
        self.hedef_ve_listeyi_dogrula()
