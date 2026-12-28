"""Grup başına birlikte nöbet hedefinin plan ve çizelgede korunması."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))

from gun_iskelet_planlayici import GunIskeletPlanlayici
from hedef_hesaplayici import HedefHesaplayici
from ortools_solver import NobetSolver
from parsers import parse_kurallar
from planlayici import plan_girdi_hash
from solver_models import SolverAtama, SolverGorev, SolverPersonel


class BirlikteHedefleri(unittest.TestCase):
    def setUp(self):
        self.veri = {
            "personeller": [dict(id=i, ad=f"K{i}") for i in range(1, 5)],
            "gorevler": [dict(id=i, ad=f"Acil #{i}") for i in (1, 2)],
            "kurallar": [dict(tur="birlikte", kisiler=[1, 3]),
                         dict(tur="birlikte", kisiler=[2, 4]),
                         dict(tur="birlikte", kisiler=[1, 2])],
        }
        self.secili = self.veri["kurallar"][-1]
        self.temel = dict(
            gun_sayisi=4, gun_tipleri={g: "hici" for g in range(1, 5)}, ara_gun=0,
            personeller=[SolverPersonel(**k) for k in self.veri["personeller"]],
            gorevler=[SolverGorev(i, f"Acil #{i+1}", i, "Acil") for i in range(2)],
        )
        self.hedefler = {i: dict(hedef_toplam=2, hedef_tipler=dict(hici=2)) for i in range(1, 5)}

    def kurallar(self):
        return parse_kurallar(self.veri, self.temel["personeller"])

    def coz(self, **ayarlar):
        sonuc = NobetSolver(**self.temel, kurallar=self.kurallar(), hedefler=self.hedefler,
                            max_sure_saniye=3, **ayarlar).coz()
        self.assertTrue(sonuc.basarili, sonuc.mesaj)
        self.assertEqual(sonuc.istatistikler["bos_slot_sayisi"], 0)
        return sonuc.istatistikler

    def test_imza_ve_kural_dogrulama(self):
        eski = plan_girdi_hash(self.veri)
        for deger in (None, "", False, True, 0, -1, 32, "abc", 1.5, []):
            self.secili["hedefGunSayisi"] = deger
            self.assertIsNone(self.kurallar()[-1].hedef_gun_sayisi)
            self.assertEqual(plan_girdi_hash(self.veri), eski)
        for deger in (1, 31, "hepsi"):
            self.secili["hedefGunSayisi"] = deger
            self.assertEqual(self.kurallar()[-1].hedef_gun_sayisi, deger)
            self.assertNotEqual(plan_girdi_hash(self.veri), eski)
        for ayar in (dict(politika="hard"), dict(aslaGevsetme=True), dict(tur="ayri"),
                     dict(politika="kullanici_onayli")):
            self.veri["kurallar"][-1] = dict(self.secili, **ayar)
            self.assertIsNone(self.kurallar()[-1].hedef_gun_sayisi)

    def test_secili_hedef_otomatik_gruplardan_once_gelir(self):
        # 1 ve 2 birlikte olunca diğer iki grup birer ortak gün kaybeder.
        for secim, istek, beklenen in ((None, 2, 0), (1, 1, 1), ("hepsi", 2, 2), (3, 3, 2)):
            with self.subTest(secim=secim):
                self.secili["hedefGunSayisi"] = secim
                sonuc = HedefHesaplayici(**self.temel, birlikte_kurallar=self.kurallar()).hesapla()
                self.assertTrue(sonuc.basarili, sonuc.mesaj)
                gunler = {h["id"]: set(h["adalet"]["hedef_gunler"]) for h in sonuc.hedefler}
                self.assertEqual(len(gunler[1] & gunler[2]), beklenen)
                onizleme = sonuc.istatistikler["birlikte_gruplar"][-1]
                self.assertEqual(onizleme["personel_ids"], [1, 2])
                self.assertEqual(onizleme["hedef_gun_sayisi"], istek)
                self.assertEqual(onizleme["hedef_kapasiteyi_asiyor"], istek > 2)
                ist = self.coz()
                grup = ist["birlikte_gruplar"][-1]
                self.assertEqual(grup["hedef_gun_sayisi"], istek)
                self.assertEqual(grup["uyumlu_gun_sayisi"], beklenen)
                self.assertEqual(grup["ust_sinir"], 2)
                self.assertEqual(grup["hedef_kapasiteyi_asiyor"], istek > 2)
                self.assertEqual(ist["birlikte_bulunan"], 4 - beklenen)
                if secim:
                    self.assertEqual(ist["birlikte_puan"], ist["birlikte_puan_ust_sinir"])

    def test_hedeften_fazla_ortak_gun_engellenmez(self):
        self.secili["hedefGunSayisi"] = 1
        sabit = [SolverAtama(pid, gun, pid - 1) for gun in (1, 3) for pid in (1, 2)]
        grup = self.coz(manuel_atamalar=sabit)["birlikte_gruplar"][-1]
        self.assertEqual(grup["gunler"], [1, 3])
        self.assertTrue(grup["hedef_fiziksel_olarak_uygulanabilir"])
        iskelet = GunIskeletPlanlayici(**self.temel, kurallar=self.kurallar(),
                                      hedefler_map=self.hedefler, manuel_atamalar=sabit).planla()
        ilk = iskelet["birlikte_raporu"][0]
        self.assertEqual(ilk["kisiler"], [1, 2])
        self.assertEqual(ilk["yerlesen"], [1, 3])
        self.assertIsNone(ilk["uyari"])

    def test_istisna_hepsi_seciminde_de_korunur(self):
        self.secili["hedefGunSayisi"] = "hepsi"
        istisna = [dict(personel_id=1, gun=g) for g in (1, 2, 3)]
        grup = self.coz(birlikte_istisnalari=istisna)["birlikte_gruplar"][-1]
        self.assertEqual(grup["hedef_gun_sayisi"], 2)
        self.assertEqual(grup["gunler"], [4])
        self.assertFalse(grup["hedef_fiziksel_olarak_uygulanabilir"])

    def test_tek_kvc_sutunu_ve_aylik_kotalar_ust_siniri_aciklar(self):
        self.secili["hedefGunSayisi"] = "hepsi"
        self.temel["gorevler"] = [SolverGorev(i, ad, i, ad)
                                 for i, ad in enumerate(("KVC", "Mavi Kod"))]
        for pid, kota in enumerate((2, 1, 1, 0), 1):
            self.hedefler[pid]["gorev_kotalari"] = {"KVC": kota, "Mavi Kod": 2 - kota}
        plan = {"uygulama": {"yetkili": True, "toplam_hard": True, "gorev_kota_toleransi": 0}}
        grup = self.coz(plan_kontrati=plan)["birlikte_gruplar"][-1]
        self.assertEqual(grup["hedef_gun_sayisi"], 2)
        self.assertEqual(grup["ust_sinir"], 1)
        self.assertEqual(grup["uyumlu_gun_sayisi"], 1)
        self.assertIn("KVC", grup["sinir_nedeni"])
        plan["uygulama"]["gorev_kota_toleransi"] = 1
        grup = self.coz(plan_kontrati=plan)["birlikte_gruplar"][-1]
        self.assertEqual(grup["ust_sinir"], 2)
        self.assertEqual(grup["uyumlu_gun_sayisi"], 2)


if __name__ == "__main__":
    unittest.main()
