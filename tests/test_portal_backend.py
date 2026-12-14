"""Mazeret portalı ve tanı kaydı. Gerçek Firestore erişimi gerektirmez."""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from firebase_admin import firestore
from flask import Flask, request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))

import firestore_logger
import kadro_portal as kp
import main


class PortalTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"KADRO_TUZ": "test-tuzu"}))
        self.db = self.enterContext(patch.object(firestore, "client")).return_value
        self.ref = self.db.collection.return_value.document.return_value
        self.snapshot = self.ref.get.return_value

    def test_sayac_surumu_korur_ve_limiti_asmaz(self):
        self.snapshot.exists = False
        self.assertEqual(kp.hiz_artir("kimlik", "saat"), 1)
        self.assertEqual(self.ref.create.call_args.args[0]["sayac"], 1)
        self.snapshot.exists = True
        self.snapshot.to_dict.return_value = {"sayac": 1}
        self.assertTrue(kp.hiz_artir_esik_altinda("kimlik", "saat", 2))
        self.db.write_option.assert_called_once_with(last_update_time=self.snapshot.update_time)
        self.assertEqual(self.ref.update.call_args.kwargs["option"], self.db.write_option.return_value)
        self.assertEqual(self.ref.update.call_args.args[0]["sayac"], 2)
        self.snapshot.to_dict.return_value = {"sayac": 2}
        self.assertFalse(kp.hiz_artir_esik_altinda("kimlik", "saat", 2))
        self.ref.update.assert_called_once()

    def test_sayac_belirsiz_yazma_hatasinda_tekrarlamaz(self):
        self.snapshot.exists = False
        self.ref.create.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            kp.hiz_artir("kimlik", "saat")
        self.ref.create.assert_called_once()

    def test_tekrar_bildirim_ilk_referansi_korur(self):
        args = ({"id": "kisi"}, 2026, 12, [3, 5], "mazeret", "not", "")
        self.snapshot.exists = False
        ilk = kp.bildirim_yaz(*args)
        self.assertFalse(ilk["tekrar"])
        self.ref.get.assert_called_once_with()
        self.snapshot.exists = True
        kayit = self.ref.create.call_args.args[0]
        self.assertEqual(kayit["referans"], ilk["referans"])
        for durum in ("bekliyor", "onaylandi"):
            self.snapshot.to_dict.return_value = dict(kayit, durum=durum)
            tekrar = kp.bildirim_yaz(*args)
            self.assertTrue(tekrar["tekrar"])
            self.assertEqual(tekrar["referans"], ilk["referans"])
            self.assertEqual(tekrar["durum"], durum)
        self.ref.create.assert_called_once()
        self.ref.update.assert_not_called()
        self.snapshot.to_dict.return_value = dict(kayit, durum="reddedildi")
        self.assertFalse(kp.bildirim_yaz(*args)["tekrar"])
        self.ref.update.assert_called_once()
        self.db.write_option.assert_called_once_with(last_update_time=self.snapshot.update_time)
        self.assertEqual(self.ref.update.call_args.kwargs["option"], self.db.write_option.return_value)

    def test_portal_metod_ve_json_kontrolu(self):
        app = Flask(__name__)
        self.enterContext(patch.object(main, "_admin_mi", return_value=True))
        for endpoint in (main.kadro_dogrula, main.mazeret_bildir, main.kadro_yukle):
            with app.test_request_context("/", method="OPTIONS"):
                self.assertEqual(endpoint.__wrapped__(request).status_code, 204)
            with app.test_request_context("/", method="GET"):
                response = endpoint.__wrapped__(request)
                self.assertEqual(response.status_code, 405)
                self.assertIn("POST", response.headers["Allow"])
            for body in ('[1]', '[]', '"metin"', '1', 'null', '{'):
                with app.test_request_context(
                    "/", method="POST", data=body, content_type="application/json"
                ):
                    self.assertEqual(endpoint.__wrapped__(request).status_code, 400)
        self.db.collection.assert_not_called()

    def test_gecersiz_oturum_imzasi_401_dondurur(self):
        token = kp.token_uret("b" * 64)
        with Flask(__name__).test_request_context(
            "/", method="POST", json={"token": token[:-1] + "ş"}
        ):
            self.assertEqual(main.mazeret_bildir.__wrapped__(request).status_code, 401)
        self.db.collection.assert_not_called()

    def test_canli_test_tani_belgesi_veya_alt_koleksiyon_yazmaz(self):
        data = {"canliTest": True, "tanilama": {"istekId": "sentetik"}, "not": "x" * 400000}
        for endpoint in ("nobet_hedef_hesapla", "nobet_kapasite", "nobet_coz", "nobet_dagit"):
            result = {"basari": True, "tanilama": {"kayitId": "old"}}
            firestore_logger.log_session(endpoint, data, result, 15)
            self.assertEqual(result["tanilama"]["istekId"], "sentetik")
            self.assertEqual(result["tanilama"]["serverSureMs"], 15)
            self.assertNotIn("kayitId", result["tanilama"])
            firestore_logger.log_session(endpoint, data, None, 17, hata=ValueError("test"))
        firestore.client.assert_not_called()
        self.db.collection.assert_not_called()
        firestore_logger.log_session("nobet_coz", {"canliTest": False}, {"basari": True}, 1)
        self.ref.set.assert_called_once()

    def test_teshis_ve_hata_ozetleri_maskelenir(self):
        ad = "Deneme Personeli"
        girdi = {"personeller": [{"ad": ad}]}
        cikti = {"teshis": {"personel_ad": ad, "mesaj": ad + " mazeretli"}}
        for hata in (None, ValueError(ad + " mazeretli")):
            firestore_logger.log_session("nobet_coz", girdi, cikti, 7, hata=hata)
            belge = self.ref.set.call_args.args[0]
            self.assertIn("P001", belge["cikti_ozet"]["teshis_bilgisi"])
            self.assertNotIn(ad, str(belge))
        self.assertEqual(cikti["teshis"]["personel_ad"], ad)


if __name__ == "__main__":
    unittest.main()
