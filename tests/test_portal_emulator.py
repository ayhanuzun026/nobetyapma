"""Mazeret portalı için yerel Firestore işlem testleri."""

import os
import re
import socket
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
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
        for ad in ("kadro", "mazeret_hiz", "mazeret_bildirimleri", "mazeret_donemleri", "mazeret_hareketleri"):
            for belge in self.db.collection(ad).stream():
                belge.reference.delete()

    def test_sayac_son_hakki_tek_istege_verir(self):
        self.assertEqual(kp.hiz_artir("telefon", "saat"), 1)
        sonuclar = _iki_istek(lambda: kp.hiz_artir_esik_altinda("telefon", "saat", 2))
        self.assertCountEqual(sonuclar, [True, False])
        self.assertEqual(kp.hiz_sayac("telefon", "saat"), 2)

    def _paket(self):
        self.db.collection("kadro").document("test").set({"ad": "P1", "aktif": True})
        simdi = datetime(2026, 12, 15, 10, tzinfo=kp.TR_TZ)
        satirlar = [
            {"yil": 2027, "ay": 1, "gunler": [3], "tur": "mazeret"},
            {"yil": 2026, "ay": 12, "gunler": [3, 5], "tur": "mazeret", "not": "not"},
            {"yil": 2027, "ay": 2, "gunler": [11], "tur": "yillik"},
        ]
        for b in satirlar:
            belge_id = f"{b['yil']}-{b['ay']:02d}"
            self.db.collection("mazeret_donemleri").document(belge_id).set({
                "yil": b["yil"], "ay": b["ay"], "baslangic": simdi,
                "bitis": simdi + timedelta(hours=1),
            })
        return ("test", kp.bildirimleri_dogrula(satirlar), "ip", simdi)

    def test_eszamanli_bildirimler_ayni_referansi_alir(self):
        args = self._paket()
        ilk, ikinci = _iki_istek(lambda: kp.bildirimleri_yaz(*args))
        self.assertCountEqual([[satir["tekrar"] for satir in sonuc] for sonuc in (ilk, ikinci)],
                              [[False] * 3, [True] * 3])
        self.assertEqual([x["referans"] for x in ilk], [x["referans"] for x in ikinci])
        self.assertEqual([x["ay"] for x in ilk], [1, 12, 2])
        belgeler = list(self.db.collection("mazeret_bildirimleri").stream())
        self.assertEqual(len(belgeler), 3)
        self.assertCountEqual([b.get("referans") for b in belgeler], [x["referans"] for x in ilk])
        for belge in belgeler:
            mazeret = belge.get("tur") == "mazeret"
            self.assertEqual(belge.get("durum"), "onaylandi" if mazeret else "bekliyor")
            self.assertEqual(belge.to_dict().get("otomatik"), True if mazeret else None)
        self.assertEqual(len(list(self.db.collection("mazeret_hareketleri").stream())), 3)
        self.assertEqual(kp.hiz_sayac("test", "20261215"), 1)
        self.assertEqual(kp.hiz_sayac("ip:ip", "2026121510"), 1)

    def test_paket_kotasi_doldugunda_tekrar_serbest_yeni_kayit_atomik(self):
        args = self._paket()
        onceki = kp.bildirimleri_yaz(*args)
        with patch.object(kp, "BILDIR_IP_LIMIT", 1):
            tekrar = kp.bildirimleri_yaz(*args)
            self.assertTrue(all(b["tekrar"] for b in tekrar))
            self.assertEqual([b["referans"] for b in tekrar], [b["referans"] for b in onceki])
            args[1][0]["gunler"] = [19]
            with self.assertRaises(kp.BildirimEngeli) as hatali:
                kp.bildirimleri_yaz(*args)
            self.assertEqual(hatali.exception.durum, 429)
        self.assertEqual(kp.hiz_sayac("test", "20261215"), 1)
        self.assertEqual(kp.hiz_sayac("ip:ip", "2026121510"), 1)
        self.assertEqual(len(list(self.db.collection("mazeret_bildirimleri").stream())), 3)

    def test_reddedilen_yenilenir_onaylanan_korunur(self):
        args = self._paket()
        onceki = kp.bildirimleri_yaz(*args)
        belgeler = {b.get("ay"): b.reference for b in self.db.collection("mazeret_bildirimleri").stream()}
        belgeler[12].update({"durum": "reddedildi", "islemYapan": "yonetici", "islemZamani": args[3]})
        belgeler[1].update({"durum": "onaylandi"})
        sonuc = kp.bildirimleri_yaz(*args)
        self.assertEqual([b["tekrar"] for b in sonuc], [True, False, True])
        self.assertEqual([b["durum"] for b in sonuc], ["onaylandi", "onaylandi", "bekliyor"])
        self.assertEqual(sonuc[0]["referans"], onceki[0]["referans"])
        self.assertEqual(belgeler[1].get().get("durum"), "onaylandi")
        kayit = belgeler[12].get().to_dict()
        self.assertEqual(kayit["durum"], "onaylandi")
        self.assertNotIn("islemYapan", kayit)
        self.assertNotIn("islemZamani", kayit)
        self.assertEqual(kp.hiz_sayac("test", "20261215"), 2)
        self.assertEqual(kp.hiz_sayac("ip:ip", "2026121510"), 2)

    def test_kadro_takviminde_kendi_gecmisi_de_gorunur(self):
        args = self._paket()
        kp.bildirimleri_yaz(*args)
        bildirimler = self.db.collection("mazeret_bildirimleri")
        for belge in bildirimler.stream():
            if belge.get("ay") == 12:
                belge.reference.update({"durum": "onaylandi"})
            if belge.get("ay") == 2:
                belge.reference.update({"durum": "reddedildi"})
        for fark in [{"kadroDocId": "baskasi"}, {"yil": 2025}, {"tur": "rapor"}, {"gunler": [32]}]:
            bildirimler.document().set({
                **args[1][0], "kadroDocId": "test", "durum": "bekliyor", "referans": "ABC234", **fark,
            })
        sonuc = kp.takvim_bildirimleri("test")
        self.assertEqual([(x["ay"], x["durum"]) for x in sonuc],
                         [(1, "bekliyor"), (12, "onaylandi"), (1, "onaylandi"), (2, "reddedildi")])
        for kayit in sonuc:
            alanlar = {"yil", "ay", "gunler", "tur", "durum", "referans"}
            if kayit["durum"] == "onaylandi":
                alanlar.add("otomatik")
                self.assertTrue(kayit["otomatik"])
            self.assertEqual(set(kayit), alanlar)

    def test_donemler_ve_kapali_satir_paketi_durdurur(self):
        args = self._paket()
        donemler = kp.bildirim_donemleri()
        self.assertEqual([x["ay"] for x in donemler], [12, 1, 2])
        self.assertEqual(donemler[0]["baslangic"], int(args[3].timestamp() * 1000))
        self.db.collection("mazeret_donemleri").document("2027-02").delete()
        with self.assertRaises(kp.BildirimEngeli) as hata:
            kp.bildirimleri_yaz(*args)
        self.assertEqual(hata.exception.durum, 409)
        self.assertEqual(kp.hiz_sayac("test", "20261215"), 0)
        self.assertEqual(kp.takvim_bildirimleri("test"), [])

    def test_es_zamanli_duzeltme_tek_kayit_tasir_ve_kapanista_yazmaz(self):
        args = self._paket()
        kp.bildirimleri_yaz(*args)
        koleksiyon = self.db.collection("mazeret_bildirimleri")
        eski = next(doc for doc in koleksiyon.stream() if doc.get("ay") == 12)
        eski.reference.update({"durum": "onaylandi"})
        kaynak = kp.duzeltme_dogrula(eski.reference.get().to_dict(), 2026, 12)
        yeni = {"yil": 2026, "ay": 12, "gunler": [6], "tur": "yillik"}
        ilk, ikinci = _iki_istek(lambda: kp.bildirimleri_yaz("test", [yeni], "ip", args[3], kaynak)[0])
        self.assertCountEqual([ilk["tekrar"], ikinci["tekrar"]], [True, False])
        self.assertEqual(ilk["referans"], ikinci["referans"])
        self.assertFalse(eski.reference.get().exists)
        self.assertEqual(kp.hiz_sayac("test", "20261215"), 1)
        self.assertEqual(kp.hiz_sayac("duzeltme:test", "202612151000"), 1)
        self.assertEqual(len(list(koleksiyon.stream())), 3)
        bekleyen = kp.takvim_bildirimleri("test")[0]
        self.assertEqual(bekleyen["durum"], "bekliyor")
        self.assertEqual(bekleyen["oncekiOnay"], {
            "tur": "mazeret", "gunler": [3, 5], "referans": kaynak["referans"], "otomatik": True,
        })
        self.assertNotIn("not", bekleyen)
        for gun in (5, 6):
            with self.assertRaises(kp.BildirimEngeli) as hata:
                kp.bildirimleri_yaz("test", [dict(yeni, gunler=[gun, 7])], "ip", args[3])
            self.assertEqual(hata.exception.durum, 409)
            self.assertIn(f"{gun:02d}.12.2026", str(hata.exception))
        self.assertEqual(kp.hiz_sayac("test", "20261215"), 1)
        with self.assertRaises(kp.BildirimEngeli) as hata:
            kp.bildirimleri_yaz("test", [dict(yeni, gunler=[7])], "ip",
                                args[3] + timedelta(hours=1), kp.duzeltme_dogrula(bekleyen, 2026, 12))
        self.assertEqual(hata.exception.durum, 409)
        self.assertEqual(kp.takvim_bildirimleri("test")[0], bekleyen)

    def test_es_zamanli_kismen_cakisan_gunlerden_yalniz_biri_yazilir(self):
        _, _, ip, simdi = self._paket()
        gunler = iter(([4, 5], [5, 6]))

        def kaydet():
            veri = {"yil": 2026, "ay": 12, "gunler": next(gunler), "tur": "mazeret"}
            try:
                kp.bildirimleri_yaz("test", [veri], ip, simdi)
                return 200
            except kp.BildirimEngeli as hata:
                return hata.durum

        self.assertCountEqual(_iki_istek(kaydet), [200, 409])
        self.assertEqual(len(kp.takvim_bildirimleri("test")), 1)
        self.assertEqual(kp.hiz_sayac("test", "20261215"), 1)

    def test_mazeret_silme_tekrar_gonderme_ve_kapali_ayda_yonetici(self):
        pid, satirlar, ip, simdi = self._paket()
        mazeret = satirlar[1]
        kayitlar = self.db.collection("mazeret_bildirimleri")
        hareketler = self.db.collection("mazeret_hareketleri")
        ilk = kp.bildirimleri_yaz(pid, [mazeret], ip, simdi)[0]
        self.assertTrue(ilk["otomatik"])
        sil = kp.bildirimleri_yaz(pid, [mazeret], ip, simdi,
                                 kp.duzeltme_dogrula(ilk, 2026, 12), sil=True)[0]
        self.assertEqual(sil["referans"], ilk["referans"])
        self.assertTrue(sil["silindi"])
        self.assertEqual(kp.takvim_bildirimleri(pid), [])
        ikinci = kp.bildirimleri_yaz(pid, [mazeret], ip, simdi)[0]
        eski = next(iter(kayitlar.stream()))
        veriler = [dict(mazeret, gunler=[19])]
        kapanis = simdi + timedelta(hours=1)
        yeni = kp.bildirimleri_yaz(None, veriler, "", kapanis,
                                  kp.duzeltme_dogrula(ikinci, 2026, 12), yonetici_id=eski.id)[0]
        self.assertFalse(eski.reference.get().exists)
        belge = next(iter(kayitlar.stream()))
        self.assertEqual(belge.get("gunler"), [19])
        self.assertTrue(belge.get("otomatik"))
        kp.bildirimleri_yaz(None, veriler, "", kapanis,
                           kp.duzeltme_dogrula(yeni, 2026, 12), yonetici_id=belge.id, sil=True)
        self.assertEqual(kp.takvim_bildirimleri(pid), [])
        tarihce = list(hareketler.stream())
        self.assertCountEqual([(b.get("eylem"), b.get("kaynak")) for b in tarihce],
                              [("ekle", "personel"), ("sil", "personel"), ("ekle", "personel"),
                               ("duzelt", "yonetici"), ("sil", "yonetici")])
        self.assertEqual(kp.hiz_sayac(pid, "20261215"), 2)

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
