"""Aylık izin ve mesai tercihinin portal oturumu, dönem ve kullanıcı sınırları."""

import os
import re
import socket
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from firebase_admin import firestore
from flask import Flask, request
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore import Client, DocumentReference

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))

import kadro_portal as kp
import main
import portal_tercih


PROJE = "demo-nobetyap"
SIMDI = datetime(2026, 12, 16, 10, tzinfo=kp.TR_TZ)
AY = {"yil": 2027, "ay": 1}
ACIK = {**AY, "baslangic": SIMDI, "bitis": SIMDI + timedelta(hours=1)}
PID, SURUM, BILDIRIM = "a" * 64, "b" * 32, "c" * 64
KADRO = {"aktif": True, "ad": "Ada Örnek", "sicil": "T01", "tcSon6Hash": "d" * 64}
KAYIT = f"mesai_tercihleri/{BILDIRIM}_2027-01"


def _hesap(kadro, bildirim_id):
    return {"bag": kp.kadro_bagi(kadro), "sifre": True, "surum": SURUM, "bildirimId": bildirim_id}


def _istek(veri, yontem="POST"):
    with Flask(__name__).test_request_context("/", json=veri, method=yontem):
        return main.mesai_tercihi.__wrapped__(request)


class TercihApiTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"KADRO_TUZ": "tercih-test"}))
        self.enterContext(patch.object(kp, "_simdi", return_value=SIMDI))
        self.veri = {**AY, "token": kp.token_uret(PID, SURUM), "tercih": "izin"}
        self.belgeler = {
            f"kadro/{PID}": dict(KADRO),
            f"portal_hesaplari/{PID}": _hesap(KADRO, BILDIRIM),
            "mazeret_donemleri/2027-01": dict(ACIK),
        }
        # Gerçek belge yolları kullanılır, tüm işlem çağrıları bellekte kalır.
        client = Client(project=PROJE, credentials=AnonymousCredentials())
        self.addCleanup(client.close)
        self.tx = Mock()
        db = SimpleNamespace(collection=client.collection, transaction=lambda: self.tx)
        self.enterContext(patch.object(kp, "_db", return_value=db))
        self.enterContext(patch.object(firestore, "transactional", lambda fn: fn))

        def oku(refler):
            for ref in reversed(refler):
                belge = Mock(reference=ref, exists=ref.path in self.belgeler)
                belge.to_dict.return_value = self.belgeler.get(ref.path)
                yield belge

        self.tx.get_all.side_effect = oku
        self.enterContext(patch.object(DocumentReference, "get", lambda ref, transaction: next(oku([ref]))))
        self.tx.set.side_effect = lambda ref, veri: self.belgeler.update({ref.path: veri})
        self.tx.delete.side_effect = lambda ref: self.belgeler.pop(ref.path, None)

    def test_kaydet_degistir_ve_kaldir_ayni_ay_belgesini_kullanir(self):
        for tercih in ("izin", "izin", "mesai", "", ""):
            with self.subTest(tercih=tercih):
                yanit = _istek(dict(self.veri, tercih=tercih))
                self.assertEqual(yanit.status_code, 200, yanit.get_json())
                self.assertIn("no-store", yanit.headers["Cache-Control"])
                self.assertEqual(yanit.get_json(), {"ok": True, **AY, "tercih": tercih})
                if tercih:
                    kayit = self.belgeler[KAYIT]
                    self.assertEqual(kayit["tercih"], tercih)
                    self.assertEqual(kayit["bildirimId"], BILDIRIM)
                    self.assertEqual(kayit["expireAt"], SIMDI + timedelta(days=kp.BILDIRIM_TTL_GUN))
                    self.assertEqual(kayit["ad"], KADRO["ad"])
                    self.assertEqual(kayit["sicil"], KADRO["sicil"])
                    self.assertFalse({"token", "sifre", "tcSon6Hash", "telefon", "bag"} & kayit.keys())
                else:
                    self.assertNotIn(KAYIT, self.belgeler)
        self.assertEqual(len(self.belgeler), 3)
        self.assertEqual(self.tx.set.call_count, 2)
        self.tx.delete.assert_called_once()

    def test_yontem_govde_tercih_ve_istemciden_kimlik_alanlari(self):
        self.assertEqual(_istek({}, "OPTIONS").status_code, 204)
        self.assertEqual(_istek({}, "GET").status_code, 405)
        for veri in ([], {}, dict(self.veri, ay=True), dict(self.veri, ay=13), dict(self.veri, yil=0),
                     dict(self.veri, tercih="yillik"), dict(self.veri, tercih=None),
                     dict(self.veri, tercih=[]), dict(self.veri, tercih=True),
                     {k: v for k, v in self.veri.items() if k != "tercih"},
                     *(dict(self.veri, **{k: "başkası"}) for k in ("ad", "sicil", "kadroDocId", "bildirimId"))):
            with self.subTest(alanlar=list(veri)):
                self.assertEqual(_istek(veri).status_code, 400)
        self.tx.set.assert_not_called()
        self.tx.delete.assert_not_called()

    def test_gecersiz_suresi_dolmus_ve_degismis_oturum_yazamaz(self):
        eski = kp.token_uret(PID, SURUM, SIMDI - timedelta(minutes=kp.TOKEN_TTL_DK))
        for token in ("bozuk", eski, kp.token_uret(PID, "e" * 32)):
            self.assertEqual(_istek(dict(self.veri, token=token)).status_code, 401)
        for degisiklik in ({"aktif": False}, {"sicil": "T02"}):
            self.belgeler[f"kadro/{PID}"] = dict(KADRO, **degisiklik)
            self.assertEqual(_istek(self.veri).status_code, 401)
        self.belgeler[f"kadro/{PID}"] = KADRO
        del self.belgeler[f"portal_hesaplari/{PID}"]
        self.assertEqual(_istek(self.veri).status_code, 401)
        self.tx.set.assert_not_called()
        self.tx.delete.assert_not_called()

    def test_islem_kesilirse_basari_donmez_ve_ozel_bilgiler_yazilmaz(self):
        self.tx.get_all.side_effect = RuntimeError(f"{KADRO['ad']} {self.veri['token']}")
        with self.assertLogs(main.logger, level="WARNING") as kayitlar:
            yanit = _istek(self.veri)
        self.assertEqual(yanit.status_code, 503)
        self.assertIn("no-store", yanit.headers["Cache-Control"])
        for ozel in (KADRO["ad"], self.veri["token"]):
            self.assertNotIn(ozel, yanit.get_data(as_text=True))
            self.assertNotIn(ozel, "".join(kayitlar.output))
        self.tx.set.assert_not_called()

    def test_kapali_ve_planli_ayda_tercih_degistirilemez_ve_silinemez(self):
        self.assertEqual(_istek(self.veri).status_code, 200)
        for donem in (dict(ACIK, baslangic=SIMDI - timedelta(hours=1), bitis=SIMDI),
                      dict(ACIK, baslangic=SIMDI + timedelta(minutes=1)), None):
            yol = "mazeret_donemleri/2027-01"
            if donem:
                self.belgeler[yol] = donem
            else:
                del self.belgeler[yol]
            for tercih in ("mesai", ""):
                with self.subTest(donem=donem, tercih=tercih):
                    yanit = _istek(dict(self.veri, tercih=tercih))
                    self.assertEqual(yanit.status_code, 409)
                    self.assertEqual(yanit.get_json()["kod"], "DONEM_KAPALI")
                    self.assertEqual(self.belgeler[KAYIT]["tercih"], "izin")


class TercihEmulatorTest(unittest.TestCase):
    def test_ay_ve_kisi_ayrimi_ile_kapanis_ve_oturum_degisiminde_koruma(self):
        host = re.fullmatch(r"(localhost|127\.0\.0\.1):([0-9]{1,5})",
                            os.environ.get("FIRESTORE_EMULATOR_HOST", ""))
        if not host or not 1 <= int(host[2]) <= 65535 or any(
                os.environ.get(k, PROJE) != PROJE for k in ("GCLOUD_PROJECT", "GOOGLE_CLOUD_PROJECT")):
            self.skipTest("Yerel demo-nobetyap Firestore emülatörü gerekli.")
        try:
            with socket.create_connection((host[1], int(host[2])), timeout=2):
                pass
        except OSError:
            self.skipTest("Yerel Firestore emülatörü çalışmıyor.")
        client = Client(project=PROJE, credentials=AnonymousCredentials())
        self.addCleanup(client.close)
        alan = client.collection("portal_tests").document(uuid4().hex)
        db = SimpleNamespace(collection=alan.collection, transaction=client.transaction)
        self.enterContext(patch.object(kp, "_db", return_value=db))
        self.enterContext(patch.object(kp, "_simdi", return_value=SIMDI))
        self.enterContext(patch.dict(os.environ, {"KADRO_TUZ": "tercih-test"}))

        def temizle():
            for ad in ("kadro", "portal_hesaplari", "mazeret_donemleri", "mesai_tercihleri"):
                for belge in db.collection(ad).stream():
                    belge.reference.delete()

        self.addCleanup(temizle)
        diger_pid, diger_id = "e" * 64, "f" * 64
        for pid, bid, kisi in ((PID, BILDIRIM, KADRO),
                               (diger_pid, diger_id, dict(KADRO, ad="Can Örnek", sicil="T02"))):
            db.collection("kadro").document(pid).set(kisi)
            db.collection("portal_hesaplari").document(pid).set(_hesap(kisi, bid))
        donemler = db.collection("mazeret_donemleri")
        for ay in (1, 2):
            donemler.document(f"2027-{ay:02d}").set(dict(ACIK, ay=ay))
        veri = {**AY, "token": kp.token_uret(PID, SURUM), "tercih": "izin"}
        for girdi in (veri, dict(veri, ay=2, tercih="mesai"), dict(veri, token=kp.token_uret(diger_pid, SURUM))):
            self.assertEqual(_istek(girdi).status_code, 200)
        ocak = dict(AY, tercih="izin")
        subat = dict(AY, ay=2, tercih="mesai")
        self.assertEqual(portal_tercih.listele(BILDIRIM), [ocak, subat])
        self.assertEqual(portal_tercih.listele(diger_id), [ocak])
        self.assertEqual(portal_tercih.listele(PID), [])
        self.assertEqual(_istek(dict(veri, tercih="")).status_code, 200)
        self.assertFalse(alan.collection("mesai_tercihleri").document(f"{BILDIRIM}_2027-01").get().exists)
        self.assertEqual(portal_tercih.listele(BILDIRIM), [subat])
        self.assertEqual(portal_tercih.listele(diger_id), [ocak])
        donemler.document("2027-02").delete()
        self.assertEqual(_istek(dict(veri, ay=2)).status_code, 409)
        db.collection("portal_hesaplari").document(PID).update({"surum": "1" * 32})
        self.assertEqual(_istek(veri).status_code, 401)
        self.assertEqual(portal_tercih.listele(BILDIRIM), [subat])


if __name__ == "__main__":
    unittest.main()
