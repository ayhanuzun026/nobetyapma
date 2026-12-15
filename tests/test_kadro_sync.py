"""Kadro hazırlama, kısmi güncelleme ve tam liste kontrolleri."""

import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import ANY, Mock, patch

from firebase_admin import firestore
from flask import Flask, request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "functions"))
sys.path.insert(0, str(ROOT / "scripts"))

import kadro_hazirla
import kadro_portal as kp
import main


class KadroSyncTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"KADRO_TUZ": "test-tuzu"}))
        self.enterContext(patch.object(main, "_admin_mi", return_value=True))
        self.enterContext(patch.object(firestore, "transactional", lambda fn: fn))
        self.client = self.enterContext(patch.object(kp, "_db"))
        self.db = self.client.return_value
        self.kadro = self.db.collection.return_value
        self.app = Flask(__name__)
        self.kisi = {"ad": "Test", "telefonHash": "a" * 64, "tcSon6Hash": "b" * 64, "sicil": "T1"}

    def yukle(self, kayitlar, **ayarlar):
        veri = {"kayitlar": kayitlar, **ayarlar}
        with self.app.test_request_context("/", method="POST", json=veri):
            return main.kadro_yukle.__wrapped__(request)

    def test_kismi_yukleme_gecersiz_satiri_atlar_ve_disaridakilere_dokunmaz(self):
        yanit = self.yukle([self.kisi, {"ad": "Geçersiz"}])
        self.assertEqual(yanit.status_code, 200)
        self.assertEqual(yanit.get_json()["yazilan"], 1)
        self.assertEqual(len(yanit.get_json()["atlanan"]), 1)
        self.db.transaction.assert_not_called()
        self.kadro.select.assert_not_called()
        self.kadro.document.assert_called_once_with(self.kisi["telefonHash"])
        batch = self.db.batch.return_value
        batch.set.assert_called_once_with(self.kadro.document.return_value, ANY, merge=True)
        batch.commit.assert_called_once()

    def test_tam_liste_yalniz_disarida_kalan_aktifleri_pasiflestirir(self):
        def belge(kod, **alanlar):
            return Mock(id=kod * 64, **{"to_dict.return_value": alanlar})

        kalan = belge("a", aktif=True)
        eski = belge("c")
        pasif = belge("d", aktif=False)
        cikan = belge("e", aktif=True)
        sorgu = self.kadro.select.return_value
        sorgu.stream.return_value = [kalan, eski, pasif, cikan]
        yanit = self.yukle([self.kisi], tamListe=True, meta={"kayit_sayisi": 1, "atlanan_sayisi": 0})
        self.assertEqual(yanit.status_code, 200)
        self.assertEqual(yanit.get_json()["pasiflestirilen"], 2)
        self.assertTrue(yanit.get_json()["tamListe"])
        self.db.batch.assert_not_called()
        tx = self.db.transaction.return_value
        sorgu.stream.assert_called_once_with(transaction=tx)
        tx.set.assert_called_once_with(self.kadro.document.return_value, ANY, merge=True)
        self.assertEqual(tx.update.call_count, 2)
        for kayit in (eski, cikan):
            tx.update.assert_any_call(kayit.reference, {"aktif": False, "guncelleme": ANY})
        tx.delete.assert_not_called()

    def test_tam_liste_gecersizse_hicbir_kayit_yazilmaz(self):
        ikinci = dict(self.kisi, sicil="T2", telefonHash="c" * 64)
        for hatali in (
            None, dict(ikinci, telefonHash="x"), dict(ikinci, tcSon6Hash="x"),
            dict(ikinci, ad="  "), dict(ikinci, aktif="true"), dict(ikinci, birim="a" * 81),
            dict(ikinci, telefonHash="A" * 64), dict(ikinci, sicil=" t1 "),
        ):
            with self.subTest(hatali=hatali):
                self.assertEqual(self.yukle([self.kisi, hatali], tamListe=True).status_code, 400)
        self.assertEqual(self.yukle([], tamListe=True).status_code, 400)
        self.assertEqual(self.yukle([self.kisi], tamListe="true").status_code, 400)
        for meta in ([], {"kayit_sayisi": 2}, {"atlanan_sayisi": 1}, {"atlanan_sayisi": False}):
            self.assertEqual(self.yukle([self.kisi], tamListe=True, meta=meta).status_code, 400)
        self.client.assert_not_called()

    def test_ikinci_sayfada_basliklari_atlar_ve_giris_alanlarini_ozetler(self):
        from openpyxl import Workbook
        with TemporaryDirectory() as klasor:
            kaynak = Path(klasor) / "ornek.xlsx"
            cikti = Path(klasor) / "kadro.json"
            wb = Workbook()
            wb.active.append(["Başka sayfa"])
            ws = wb.create_sheet()
            for baslik in ("Liste", "Personel", "İletişim"):
                ws.append([baslik])
            ws.append([1, "Örnek Kişi", 12345001234, None, None, None, 5550000001])
            wb.save(kaynak)
            wb.close()
            argv = ["kadro_hazirla", str(kaynak), "--sayfa", "2", "--atla", "3", "--basliksiz",
                    "--ad", "2", "--telefon", "7", "--tc", "3", "--cikti", str(cikti)]
            with patch.object(sys, "argv", argv), patch("builtins.print"):
                kadro_hazirla.main()
            veri = json.loads(cikti.read_text(encoding="utf-8"))
            self.assertEqual(veri["meta"]["atlanan_sayisi"], 0)
            self.assertEqual(veri["kayitlar"], [{
                "ad": "Örnek Kişi", "sicil": "", "birim": "",
                "telefonHash": kp.tel_hash(kp.telefon_normalize("05550000001")),
                "tcSon6Hash": kp.tc_son6_hash("5550000001", "001234"),
            }])
            with self.assertRaises(SystemExit):
                kadro_hazirla._satirlari_oku(str(kaynak), True, 3, 0)

    def test_hazirlamada_atlanan_satir_tam_listeyi_engeller(self):
        satirlar = [["Test", "5000000000", "123456"], ["Hatalı", "", "123456"]]
        with TemporaryDirectory() as klasor:
            cikti = Path(klasor) / "kadro.json"
            argv = ["kadro_hazirla", __file__, "--ad", "1", "--telefon", "2", "--tc", "3", "--cikti", str(cikti)]
            with patch.object(sys, "argv", argv), patch("builtins.print"), patch.object(
                kadro_hazirla, "_satirlari_oku", return_value=([], satirlar)
            ):
                kadro_hazirla.main()
            veri = json.loads(cikti.read_text(encoding="utf-8"))
        self.assertEqual(veri["meta"]["kayit_sayisi"], 1)
        self.assertEqual(veri["meta"]["atlanan_sayisi"], 1)
        self.assertEqual(self.yukle(**veri, tamListe=True).status_code, 400)
        self.client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
