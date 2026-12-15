"""Mazeret portalı ve tanı kaydı. Gerçek Firestore erişimi gerektirmez."""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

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

    def _gonder(self, veri, status=200):
        token = kp.token_uret("b" * 64)
        with Flask(__name__).test_request_context(
                "/", method="POST", json={"token": token, **veri},
                environ_base={"REMOTE_ADDR": "127.0.0.1"}):
            yanit = main.mazeret_bildir.__wrapped__(request)
            self.assertEqual(yanit.status_code, status, yanit.get_json())
            if status == 200:
                self.assertIn("no-store", yanit.headers["Cache-Control"])
            return yanit.get_json()

    def _giris(self, kadro):
        with patch.object(kp, "hiz_sayac", return_value=0), \
                patch.object(kp, "hiz_artir_esik_altinda"), \
                patch.object(kp, "kadro_bul", return_value=kadro), \
                Flask(__name__).test_request_context("/", method="POST", json={
                    "telefon": "5550000000", "tcSon6": "000000", "kadroDocId": "b" * 64
                }):
            return main.kadro_dogrula.__wrapped__(request)

    def test_takvim_yalniz_dogrulanan_kadroya_ait_acik_aylari_ozetler(self):
        pid = "a" * 64
        aylar = [(2026, 12), (2027, 1), (2027, 2)]
        satir = {"kadroDocId": pid, "ad": "gizli", "sicil": "gizli", "not": "gizli",
                 "yil": 2027, "ay": 1, "gunler": [5, 2], "tur": "mazeret",
                 "durum": "onaylandi", "referans": "ABC234"}
        veriler = [satir, dict(satir, yil=2026, ay=12, tur="yillik", durum="bekliyor"),
                   dict(satir, ay=2, durum="reddedildi"), dict(satir, tur="rapor"),
                   dict(satir, kadroDocId="b" * 64), dict(satir, durum="silindi"),
                   dict(satir, ay=3), dict(satir, gunler=[True]), dict(satir, gunler=[33]),
                   dict(satir, referans={"ad": "gizli"}), dict(satir, gunler=[])]
        sorgu = self.db.collection.return_value
        sorgu.where.return_value = sorgu
        sorgu.select.return_value = sorgu
        sorgu.stream.return_value = [Mock(to_dict=lambda v=v: v) for v in veriler]
        with patch.object(kp, "ay_penceresi", return_value=aylar):
            yanit = self._giris({"id": pid, "ad": "P1", "birim": ""})
        self.assertIn("no-store", yanit.headers["Cache-Control"])
        sonuc = yanit.get_json()
        self.assertEqual(kp.token_dogrula(sonuc["token"]), pid)
        self.assertFalse(sonuc["takvimEksik"])
        self.assertNotIn("gizli", str(sonuc))
        self.assertEqual(sonuc["turlar"], ["mazeret", "yillik"])
        self.assertEqual([x["durum"] for x in sonuc["bildirimler"]],
                         ["bekliyor", "onaylandi", "reddedildi"])
        alanlar = {"yil", "ay", "gunler", "durum", "tur", "referans"}
        for satir in sonuc["bildirimler"]:
            self.assertEqual(set(satir), alanlar)
            self.assertEqual(satir["gunler"], [2, 5])
        self.assertEqual(set(sorgu.select.call_args.args[0]), alanlar | {"kadroDocId"})
        filtreler = [c.kwargs["filter"] for c in sorgu.where.call_args_list]
        self.assertEqual([(f.field_path, f.op_string, f.value) for f in filtreler],
                         [("kadroDocId", "==", pid)] +
                         [f for y, a in aylar for f in (("yil", "==", y), ("ay", "==", a))])

    def test_takvim_hatasi_girisi_engellemez_ve_hatali_kimlige_sorgu_yapilmaz(self):
        with patch.object(kp, "takvim_bildirimleri", side_effect=TimeoutError("gizli")) as sorgu:
            self.assertEqual(self._giris(None).status_code, 403)
            sorgu.assert_not_called()
            with self.assertLogs(main.logger, level="WARNING") as log:
                sonuc = self._giris({"id": "a" * 64, "ad": "P1", "birim": ""}).get_json()
        self.assertNotIn("gizli", str(log.output))
        self.assertTrue(sonuc["ok"])
        self.assertTrue(sonuc["takvimEksik"])
        self.assertEqual(sonuc["bildirimler"], [])

    def _islem(self):
        # Google istemcisinin belge yollarını kullan, işlem çağrılarını bellekte tut.
        from google.auth.credentials import AnonymousCredentials
        from google.cloud.firestore import Client

        client = Client(project="demo-nobetyap", credentials=AnonymousCredentials())
        self.addCleanup(client.close)
        self.db.collection.side_effect = client.collection
        tx = self.db.transaction.return_value
        belgeler = {"kadro/" + "b" * 64: {"aktif": True, "ad": "P1"}}

        def oku(refler):
            for ref in reversed(refler):
                doc = Mock(reference=ref, exists=ref.path in belgeler)
                doc.to_dict.return_value = belgeler.get(ref.path)
                yield doc

        tx.get_all.side_effect = oku
        tx.set.side_effect = lambda ref, veri: belgeler.update({ref.path: veri})
        self.enterContext(patch.object(firestore, "transactional", lambda fn: fn))
        return belgeler, tx

    def test_tekil_ve_toplu_ayni_bildirimi_ve_kotayi_paylasir(self):
        belgeler, tx = self._islem()
        aylar = kp.ay_penceresi()
        satirlar = [
            {"yil": yil, "ay": ay, "gunler": [5, 3], "tur": tur, "not": "ilk not"}
            for (yil, ay), tur in zip(reversed(aylar), ("mazeret", "yillik", "mazeret"))
        ]
        ilk = self._gonder({"bildirimler": satirlar})
        self.assertEqual(tx.set.call_count, 5)
        self.assertEqual(self.db.transaction.call_count, 1)
        self.assertTrue(ilk["ok"])
        self.assertEqual([x["ay"] for x in ilk["bildirimler"]], [x["ay"] for x in satirlar])
        self.assertTrue(all(x["gunler"] == [3, 5] and not x["tekrar"] for x in ilk["bildirimler"]))
        self.assertTrue(all(x["durum"] == "bekliyor" for x in ilk["bildirimler"]))
        self.assertNotIn("not", ilk["bildirimler"][0])
        self.assertEqual([v["sayac"] for v in belgeler.values() if "sayac" in v], [1, 1])
        tx.set.reset_mock()
        tekil = self._gonder({**satirlar[0], "not": "farklı not"})
        self.assertEqual(tekil, {**ilk["bildirimler"][0], "ok": True, "tekrar": True})
        for v in belgeler.values():
            if "referans" in v:
                self.assertEqual(v["not"], "ilk not")
                self.assertEqual(v["durum"], "bekliyor")
                v["durum"] = "onaylandi"
            elif "sayac" in v:
                v["sayac"] = 20
        tekrar = self._gonder({"bildirimler": satirlar})
        self.assertTrue(all(x["tekrar"] for x in tekrar["bildirimler"]))
        self.assertTrue(all(x["durum"] == "onaylandi" for x in tekrar["bildirimler"]))
        self.assertEqual([x["referans"] for x in ilk["bildirimler"]],
                         [x["referans"] for x in tekrar["bildirimler"]])
        self._gonder({**satirlar[0], "gunler": [9]}, 429)
        tx.set.assert_not_called()

    def test_bildirimde_gecersiz_satir_tum_paketi_durdurur(self):
        yil, ay = kp.ay_penceresi()[0]
        ilk = {"yil": yil, "ay": ay, "gunler": [1, 2], "tur": "yillik"}
        for paket in [None, {}, [], [ilk] * 94, [ilk, None],
                      [ilk, {**ilk, "gunler": [2, 3], "tur": "mazeret"}],
                      [ilk, {**ilk, "yil": yil - 1, "gunler": [5]}],
                      [ilk, {**ilk, "gunler": [3], "tur": "yanlis"}],
                      [ilk, {**ilk, "gunler": [4], "not": "a" * 501}],
                      [ilk, {**ilk, "gunler": [5.1]}]]:
            with self.subTest(paket=paket):
                self._gonder({"bildirimler": paket}, 400)
        self.db.collection.assert_not_called()
        self.db.transaction.assert_not_called()

    def test_personel_tekil_ve_toplu_rapor_gonderemez(self):
        yil, ay = kp.ay_penceresi()[0]
        rapor = {"yil": yil, "ay": ay, "gunler": [2], "tur": "rapor"}
        izin = {**rapor, "gunler": [1], "tur": "yillik"}
        for veri in [rapor, {"bildirimler": [izin, rapor]}]:
            self.assertIn("çizelge sorumlusu", self._gonder(veri, 400)["error"])
        self.db.transaction.assert_not_called()
        self.db.collection.assert_not_called()

    def test_pasif_kadro_yazilmaz(self):
        belgeler, tx = self._islem()
        belgeler["kadro/" + "b" * 64]["aktif"] = False
        yil, ay = kp.ay_penceresi()[0]
        self._gonder({"yil": yil, "ay": ay, "gunler": [1], "tur": "mazeret"}, 403)
        tx.set.assert_not_called()

    def test_reddedilen_tekil_yenilenir(self):
        belgeler, tx = self._islem()
        yil, ay = kp.ay_penceresi()[0]
        satir = {"yil": yil, "ay": ay, "gunler": [2], "tur": "mazeret"}
        self.assertFalse(self._gonder(satir)["tekrar"])
        path = next(k for k in belgeler if k.startswith("mazeret_bildirimleri/"))
        belgeler[path].update(durum="reddedildi", islemYapan="test")
        ikinci = self._gonder({"bildirimler": [satir]})
        self.assertFalse(ikinci["bildirimler"][0]["tekrar"])
        self.assertEqual(ikinci["bildirimler"][0]["durum"], "bekliyor")
        self.assertEqual(belgeler[path]["durum"], "bekliyor")
        self.assertNotIn("islemYapan", belgeler[path])
        self.assertEqual(tx.set.call_count, 6)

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
