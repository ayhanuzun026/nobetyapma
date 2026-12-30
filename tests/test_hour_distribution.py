"""Saat hedefi tutmayınca da ağır nöbetleri dağıt ve sabitleri koru."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'functions'))
from hedef_hesaplayici import HedefHesaplayici
from solver_models import SolverAtama, SolverGorev, SolverPersonel


class HourDistributionTests(unittest.TestCase):
    def plan(self, extra=False, **options):
        # İş yükü katsayıları eşit. İlk kişinin hafta sonu uygunluğu çok az,
        # ikinci kişinin geçmişinde diğerlerine göre daha az cumartesi var.
        # Dört görevin tamamı için aynı saat bandı bu yüzden sağlanamıyor.
        week = ['hici'] * 3 + ['prs', 'cum', 'cmt', 'pzr']
        types = dict(enumerate(week * 2 + ['cum', 'cmt'], 1))
        people = [SolverPersonel(
            id=i, ad=f'P{i}', gecmis_veri_durumu='tam', gecmis_donem={'aylar': [1]},
            yillik_gerceklesen={'hici': 10, 'cmt': 0 if i == 2 else 6},
        ) for i in range(1, 5)]
        people[0].mazeret_gunleri = {g for g, tip in types.items() if tip in ('cum', 'cmt', 'pzr')}
        if extra:
            types[17] = 'hici'
            people[0].mazeret_gunleri.remove(5)
        result = HedefHesaplayici(
            gun_sayisi=len(types), gun_tipleri=types, personeller=people,
            gorevler=[SolverGorev(1, 'A', 0, 'A')], ara_gun=0, **options,
        ).hesapla()
        self.assertTrue(result.basarili, result.mesaj)
        self.assertEqual(result.istatistikler['adalet']['adalet_bantlari'], 'esnek')
        covered = []
        for p, row in zip(people, result.hedefler):
            days = row['adalet']['hedef_gunler']
            self.assertTrue(p.mazeret_gunleri.isdisjoint(days))
            covered.extend(days)
        self.assertEqual(sorted(covered), sorted(types))
        return result.hedefler

    def test_history_cannot_concentrate_the_heaviest_days(self):
        for hours, heaviest in [({}, 'cmt'), ({'cum': 24, 'cmt': 16}, 'cum')]:
            with self.subTest(hours=hours):
                rows = self.plan(saat_degerleri=hours)
                self.assertEqual([r['hedef_toplam'] for r in rows], [4] * 4)
                self.assertEqual([r['hedef_tipler'][heaviest] for r in rows], [0, 1, 1, 1])
                self.assertEqual(sorted(r['saat'] for r in rows), [32, 56, 64, 64])

    def test_extra_duty_can_close_an_hour_gap(self):
        # P1'in yalnız bir cuması var. Dört görevle en fazla 40 saat alır.
        rows = self.plan(extra=True)
        self.assertEqual([r['hedef_toplam'] for r in rows], [5, 4, 4, 4])
        self.assertEqual(sorted(r['saat'] for r in rows), [48, 56, 56, 64])

    def test_two_fixed_saturdays_override_the_preference(self):
        fixed = [SolverAtama(personel_id=2, gun=g, slot_idx=0) for g in (6, 13)]
        rows = self.plan(manuel_atamalar=fixed)
        self.assertTrue({6, 13}.issubset(rows[1]['adalet']['hedef_gunler']))
        self.assertEqual(rows[1]['hedef_cmt'], 2)
        self.assertEqual(max(r['saat'] for r in rows), 64)

    def test_request_is_considered_before_day_types_are_locked(self):
        # P1 sadece cuma günü nöbet tutarsa ertesi günkü nöbet izni ile eşleşir.
        people = [SolverPersonel(1, 'P1', mazeret_gunleri={2}, izin_turleri={2: 'nobet_izni'}),
                  SolverPersonel(2, 'P2'), SolverPersonel(3, 'P3')]
        result = HedefHesaplayici(
            gun_sayisi=3, gun_tipleri={1: 'cum', 2: 'cmt', 3: 'pzr'},
            personeller=people, gorevler=[SolverGorev(1, 'A', 0, 'A')], ara_gun=0,
        ).hesapla()
        self.assertTrue(result.basarili, result.mesaj)
        self.assertEqual(result.hedefler[0]['adalet']['hedef_gunler'], [1])


if __name__ == '__main__':
    unittest.main()
