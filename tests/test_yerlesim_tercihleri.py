"""Ocak/Şubat sınırı, haftalık dağılım ve takvim tercihleri."""

import sys
import unittest
from pathlib import Path

from ortools.sat.python import cp_model as cp

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'functions'))
from ortools_solver import NobetSolver
from parsers import build_gun_tipleri
from solver_models import SolverAtama, SolverGorev, SolverPersonel
from yerlesim_tercihleri import yerlesim_cezalari


def maliyet(gunler, *, hedef=True, izinler=None, ilk=0, onceki=()):
    """Yalnızca bu tercihlerin aynı tarihlerdeki kaçınılmaz cezasını ölç."""
    model = cp.CpModel()
    p = SolverPersonel(1, 'P', izin_turleri=izinler or {}, mazeret_gunleri=set(izinler or {}),
                       onceki_ay_nobetleri=set(onceki), ayin_ilk_hafta_gunu=ilk)
    # Bilerek tek saat tipi kullan. Tercihler takvim gününü izlemeli.
    tipler = {g: 'hici' for g in range(1, 29)}
    atama = {(1, g): model.NewConstant(int(g in gunler)) for g in tipler}
    model.Minimize(sum(yerlesim_cezalari(
        model, p, atama, tipler, hedef_toplam=None if hedef else len(gunler),
    )))
    solver = cp.CpSolver()
    solver.parameters.num_search_workers = 1
    assert solver.Solve(model) == cp.OPTIMAL
    return solver.ObjectiveValue()


def cizelge(personeller, hedefler, tipler, sabitler=()):
    solver = NobetSolver(
        len(tipler), tipler, personeller,
        [SolverGorev(id=1, ad='R', slot_idx=0, base_name='R')],
        ara_gun=2, max_sure_saniye=5, hedefler=hedefler, manuel_atamalar=sabitler,
        plan_kontrati={'uygulama': {'yetkili': True, 'toplam_hard': True,
                                     'gun_tipi_toleransi': 0, 'gorev_kota_toleransi': 0}},
    )
    sonuc = solver.coz()
    assert sonuc.basarili, sonuc.mesaj
    assert len(sonuc.atamalar) == len(tipler)
    return {p.id: sorted(a['gun'] for a in sonuc.atamalar if a['personel_id'] == p.id)
            for p in personeller}


class YerlesimTercihleriTest(unittest.TestCase):
    def test_hafta_sinirinda_yigilma_ve_uzun_bosluk(self):
        self.assertGreater(maliyet([7, 10, 13]), maliyet([7, 10, 14]))
        self.assertGreater(maliyet([7, 10, 13], hedef=False), maliyet([7, 10, 14], hedef=False))
        self.assertGreater(maliyet([1, 4, 17, 24], hedef=False),
                           maliyet([1, 8, 15, 22], hedef=False))
        # Kısa aralık sayısı ve uzunluğu aynı. İkinci dizide 13 günlük boşluk var.
        self.assertLess(maliyet([2, 6, 15, 24], hedef=False),
                        maliyet([2, 6, 19, 26], hedef=False))

    def test_ayin_basinda_da_ortasinda_da_ayni_kisa_aralik_maliyeti(self):
        self.assertEqual(maliyet([1, 4, 17, 24], hedef=False),
                         maliyet([3, 10, 13, 26], hedef=False))

    def test_haftalik_fark_esitse_en_kisa_araligi_uzatir(self):
        for hedef in (True, False):
            self.assertLess(maliyet([1, 6, 11], hedef=hedef),
                            maliyet([1, 4, 11], hedef=hedef))

    def test_onceki_ay_nobetleri_hafta_ve_persembe_pazar_hesabinda(self):
        self.assertGreater(maliyet([3, 6], onceki=[0]), maliyet([3, 6]))
        # Cuma başlayan ayda önceki son gün perşembedir, yeni ayın 3'ü pazar.
        self.assertGreater(maliyet([3], ilk=4, onceki=[0]), maliyet([3], ilk=4))
        self.assertGreater(maliyet([3], ilk=4, onceki=[0], hedef=False),
                           maliyet([3], ilk=0, onceki=[0], hedef=False))
        # Cumartesi başlayan ayda önceki sondan bir önceki gün perşembe.
        self.assertGreater(maliyet([2], ilk=5, onceki=[-1], hedef=False),
                           maliyet([2], ilk=0, onceki=[-1], hedef=False))
        self.assertGreater(maliyet([3], onceki=[0], hedef=False),
                           maliyet([7], onceki=[0], hedef=False))
        self.assertEqual(maliyet([14], onceki=[-1, 0], hedef=False), 0)
        self.assertGreater(maliyet([4, 7]), maliyet([3, 6]))
        self.assertEqual(maliyet([4, 14]), 0)

    def test_eksik_gun_tipi_veya_atama_sozlugu(self):
        model = cp.CpModel()
        p = SolverPersonel(1, 'P', izin_turleri={4: 'nobet_izni'})
        gunler = {(1, 1): model.NewConstant(1), (1, 4): model.NewConstant(1)}
        cezalar = yerlesim_cezalari(model, p, gunler, {1: 'hici', 4: 'prs'})
        cezalar += yerlesim_cezalari(model, p, gunler, {1: 'hici'}, hedef_toplam=2, gun_sayisi=7)
        model.Minimize(sum(cezalar))
        self.assertEqual(cp.CpSolver().Solve(model), cp.OPTIMAL)

    def test_izin_tercihleri_takvime_ve_izin_turune_bagli(self):
        for hedef in (True, False):
            for bas in (6, 7, 8):
                self.assertGreater(maliyet([5], izinler={bas: 'izin'}, hedef=hedef), 0)
            for tur in ('rapor', 'egitim', 'mazeret'):
                self.assertEqual(maliyet([5], izinler={8: tur}, hedef=hedef), 0)
            self.assertEqual(maliyet([5], izinler={1: 'nobet_izni'}, hedef=hedef), 0)
            self.assertGreater(maliyet([5], izinler={8: 'nobet_izni'}, hedef=hedef), 0)
            self.assertEqual(maliyet([5], izinler={7: 'mazeret', 8: 'nobet_izni'}, hedef=hedef), 0)

    def test_subat_haftalik_yerlesim_dolulugu_ve_adetleri_korur(self):
        kadro = [SolverPersonel(i, str(i)) for i in range(1, 8)]
        hedef = {p.id: {'hedef_toplam': 4, 'hedef_tipler': {'hici': 4}} for p in kadro}
        atamalar = cizelge(kadro, hedef, {i: 'hici' for i in range(1, 29)})
        for tarihler in atamalar.values():
            self.assertEqual(len(tarihler), 4)
            self.assertEqual([b - a for a, b in zip(tarihler, tarihler[1:])], [7, 7, 7])

    def test_izin_tercihi_sabit_ve_mazereti_delmez(self):
        kadro = [SolverPersonel(i, str(i), ayin_ilk_hafta_gunu=0) for i in range(1, 15)]
        tipler = build_gun_tipleri(2027, 2, 14, [])
        hedef = {i: {'hedef_toplam': 1, 'hedef_tipler': {tip: 1}} for i, tip in tipler.items()}
        kadro[4].izin_turleri = {8: 'izin'}
        kadro[4].mazeret_gunleri = {8}
        kadro[1].izin_turleri = {10: 'nobet_izni'}
        kadro[1].mazeret_gunleri = {10}
        sonuc = cizelge(kadro, hedef, tipler)
        self.assertEqual(sonuc[5], [12])
        self.assertEqual(sonuc[2], [9])
        kadro[1].mazeret_gunleri.add(9)
        sonuc = cizelge(kadro, hedef, tipler, [SolverAtama(5, 5, 0)])
        self.assertEqual(sonuc[5], [5])
        self.assertFalse({9, 10}.intersection(sonuc[2]))

    def test_yedi_gunde_uc_sabit_zorunluysa_cozum_yine_olur(self):
        kadro = [SolverPersonel(i, str(i)) for i in range(1, 4)]
        hedef = {i: {'hedef_toplam': n, 'hedef_tipler': {'hici': n}}
                 for i, n in [(1, 3), (2, 2), (3, 2)]}
        sonuc = cizelge(kadro, hedef, {i: 'hici' for i in range(1, 8)},
                        [SolverAtama(1, g, 0) for g in (1, 4, 7)])
        self.assertEqual(sonuc[1], [1, 4, 7])


if __name__ == '__main__':
    unittest.main()
