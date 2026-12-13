"""Mazeret portalı için yerel Firestore işlem testleri."""

import os
import re
import socket
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))

import kadro_portal as kp


PROJECT = "demo-nobetyap"


def _iki_istek(islem):
    basla = Barrier(2, timeout=10)

    def calistir():
        basla.wait()
        return islem()

    with ThreadPoolExecutor(max_workers=2) as pool:
        istekler = [pool.submit(calistir) for _ in range(2)]
        return [istek.result() for istek in istekler]


class PortalEmulatorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        host = os.environ.get("FIRESTORE_EMULATOR_HOST", "")
        adres = re.fullmatch(r"(localhost|127\.0\.0\.1):([0-9]{1,5})", host)
        if not adres or not 1 <= int(adres[2]) <= 65535:
            raise unittest.SkipTest("Yerel Firestore emülatörü tanımlı değil.")
        for key in ("GCLOUD_PROJECT", "GOOGLE_CLOUD_PROJECT"):
            if os.environ.get(key, PROJECT) != PROJECT:
                raise unittest.SkipTest(f"Bu test yalnızca {PROJECT} projesinde çalışır.")
        try:
            with socket.create_connection((adres[1], int(adres[2])), timeout=2):
                pass
        except OSError as exc:
            raise unittest.SkipTest("Yerel Firestore emülatörü çalışmıyor.") from exc

        from google.auth.credentials import AnonymousCredentials
        from google.cloud import firestore

        cls.client = firestore.Client(project=PROJECT, credentials=AnonymousCredentials())
        cls.addClassCleanup(cls.client.close)

    def setUp(self):
        # Tam liste taraması yalnız bu testin belgelerini görsün.
        alan = self.client.collection("portal_tests").document(uuid4().hex)
        db = SimpleNamespace(
            collection=alan.collection,
            transaction=self.client.transaction,
            write_option=self.client.write_option,
            batch=self.client.batch,
        )
        self.enterContext(patch.object(kp, "_db", return_value=db))
        self.enterContext(patch.dict(os.environ, {"KADRO_TUZ": "portal-emulator-test"}))
        self.db = db
        self.addCleanup(self._temizle)

    def _temizle(self):
        for ad in ("kadro", "mazeret_hiz", "mazeret_bildirimleri"):
            for belge in self.db.collection(ad).stream():
                belge.reference.delete()

    def test_sayac_son_hakki_tek_istege_verir(self):
        self.assertEqual(kp.hiz_artir("telefon", "saat"), 1)
        sonuclar = _iki_istek(lambda: kp.hiz_artir_esik_altinda("telefon", "saat", 2))
        self.assertCountEqual(sonuclar, [True, False])
        self.assertEqual(kp.hiz_sayac("telefon", "saat"), 2)

    def test_eszamanli_bildirimler_ayni_referansi_alir(self):
        args = ({"id": "test"}, 2026, 12, [3, 5], "mazeret", "not", "")
        ilk, ikinci = _iki_istek(lambda: kp.bildirim_yaz(*args))
        self.assertCountEqual([ilk["tekrar"], ikinci["tekrar"]], [True, False])
        self.assertEqual(ilk["referans"], ikinci["referans"])
        belgeler = list(self.db.collection("mazeret_bildirimleri").stream())
        self.assertEqual(len(belgeler), 1)
        self.assertEqual(belgeler[0].get("referans"), ilk["referans"])

    def test_tam_listeden_cikan_aktif_kayit_pasiflesir(self):
        kalan, cikan, pasif = [
            {"ad": ad, "telefonHash": kod * 64, "tcSon6Hash": "d" * 64, "aktif": aktif}
            for ad, kod, aktif in (("Kalan", "a", True), ("Çıkan", "b", True), ("Pasif", "c", False))
        ]
        kp.kadro_yaz([kalan, cikan, pasif])
        sonuc = kp.kadro_yaz([kalan], tam_liste=True)
        self.assertEqual(sonuc["pasiflestirilen"], 1)
        self.assertEqual(kp.kadro_getir(kalan["telefonHash"])["ad"], "Kalan")
        for kayit in (cikan, pasif):
            belge = self.db.collection("kadro").document(kayit["telefonHash"]).get()
            self.assertIs(belge.get("aktif"), False)
            self.assertIsNone(kp.kadro_getir(kayit["telefonHash"]))
        self.assertEqual(kp.kadro_yaz([kalan], tam_liste=True)["pasiflestirilen"], 0)


if __name__ == "__main__":
    unittest.main()
