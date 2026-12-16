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
import portal_hesap as ph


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
        for ad in ("kadro", "mazeret_hiz", "mazeret_bildirimleri", "mazeret_donemleri", "mazeret_hareketleri",
                   ph.HESAPLAR, ph.HAREKETLER, ph.CIHAZLAR):
            for belge in self.db.collection(ad).stream():
                belge.reference.delete()

    def test_sayac_son_hakki_tek_istege_verir(self):
        self.assertEqual(kp.hiz_artir("telefon", "saat"), 1)
        sonuclar = _iki_istek(lambda: kp.hiz_artir_esik_altinda("telefon", "saat", 2))
        self.assertCountEqual(sonuclar, [True, False])
        self.assertEqual(kp.hiz_sayac("telefon", "saat"), 2)

    def _paket(self):
        kadro = {"ad": "P1", "aktif": True}
        self.db.collection("kadro").document("test").set(kadro)
        self.db.collection(ph.HESAPLAR).document("test").set({
            "sifre": True, "surum": "f" * 32, "bag": kp.kadro_bagi(kadro), "bildirimId": "test",
        })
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

    def _yaz(self, *args, **kwargs):
        return kp.bildirimleri_yaz(*args, **kwargs, oturum_surumu="f" * 32)

    def test_ilk_giris_eszamanli_iki_sifre_isteginden_birini_kabul_eder(self):
        telefon = "5550000000"
        pid = kp.tel_hash(telefon)
        self.db.collection("kadro").document(pid).set({
            "ad": "Test", "tcSon6Hash": kp.tc_son6_hash(telefon, "001234"), "aktif": True,
        })
        ilk = ph.islem_yap({"islem": "ilkGiris", "telefon": telefon, "tcSon6": "001234"}, "ip")
        self.assertEqual(set(ilk), {"ok", "kurulumToken"})
        veri = {"islem": "aktivasyon", "kurulumToken": ilk["kurulumToken"], "yeniSifre": "Güçlü test şifresi"}

        def etkinlestir():
            try:
                ph.islem_yap(veri, "ip")
                return 200
            except kp.BildirimEngeli as hata:
                return hata.durum

        self.assertCountEqual(_iki_istek(etkinlestir), [200, 403])
        hesap = ph.islem_yap({"islem": "hesaplar"}, "", "admin")["hesaplar"][0]
        self.assertTrue(hesap["kuruldu"])
        self.assertIsNone(hesap["sonKodZamani"])
        self.assertEqual(len(list(self.db.collection(ph.HAREKETLER).stream())), 1)

    def test_eszamanli_bildirimler_ayni_referansi_alir(self):
        args = self._paket()
        ilk, ikinci = _iki_istek(lambda: self._yaz(*args))
        self.assertCountEqual([[satir["tekrar"] for satir in sonuc] for sonuc in (ilk, ikinci)],
                              [[False] * 3, [True] * 3])
        self.assertEqual([x["referans"] for x in ilk], [x["referans"] for x in ikinci])
        self.assertEqual([x["ay"] for x in ilk], [1, 12, 2])
        belgeler = list(self.db.collection("mazeret_bildirimleri").stream())
        self.assertEqual(len(belgeler), 3)
        self.assertCountEqual([b.get("referans") for b in belgeler], [x["referans"] for x in ilk])
        for belge in belgeler:
            self.assertEqual(belge.get("durum"), "onaylandi")
            self.assertTrue(belge.get("otomatik"))
        self.assertEqual(len(list(self.db.collection("mazeret_hareketleri").stream())), 3)
        self.assertEqual(kp.hiz_sayac("test", "20261215"), 1)
        self.assertEqual(kp.hiz_sayac("ip:ip", "2026121510"), 1)

    def test_hatirlanan_cihazlar_bagimsiz_cikis_ve_sifre_iptali(self):
        tel, tc, sifre = "5550000000", "001234", "Uzun test parolası"
        pid = kp.tel_hash(tel)
        self.db.collection("kadro").document(pid).set({
            "ad": "Test", "tcSon6Hash": kp.tc_son6_hash(tel, tc), "aktif": True,
        })
        yonetici = {"islem": "kodOlustur", "id": pid}
        ilk = ph.islem_yap({"islem": "ilkGiris", "telefon": tel, "tcSon6": tc}, "ip")
        a, b = "a" * 64, "b" * 64
        ph.islem_yap({"islem": "aktivasyon", "kurulumToken": ilk["kurulumToken"],
                      "yeniSifre": sifre, "hatirla": True}, "ip", yeni_cerez=a)
        ph.islem_yap({"islem": "giris", "telefon": tel, "sifre": sifre, "hatirla": True}, "ip", yeni_cerez=b)
        cihazlar = self.db.collection(ph.CIHAZLAR)
        self.assertEqual(len(list(cihazlar.stream())), 2)
        ph.islem_yap({"islem": "cikis"}, "ip", cerez=a)
        self.assertEqual(len(list(cihazlar.stream())), 1)
        with self.assertRaises(kp.BildirimEngeli) as hata:
            ph.islem_yap({"islem": "hatirla"}, "ip", cerez=a)
        self.assertEqual(hata.exception.durum, 401)
        self.assertTrue(ph.islem_yap({"islem": "hatirla"}, "ip", cerez=b)["hatirlandi"])
        kod = ph.islem_yap(yonetici, "", "admin")["kod"]
        ph.islem_yap({"islem": "sifirla", "telefon": tel, "kod": kod, "yeniSifre": sifre + "2"}, "ip")
        with self.assertRaises(kp.BildirimEngeli) as hata:
            ph.islem_yap({"islem": "hatirla"}, "ip", cerez=b)
        self.assertEqual(hata.exception.durum, 401)
        self.assertEqual(list(cihazlar.stream()), [])

    def test_paket_kotasi_doldugunda_tekrar_serbest_yeni_kayit_atomik(self):
        args = self._paket()
        onceki = self._yaz(*args)
        with patch.object(kp, "BILDIR_IP_LIMIT", 1):
            tekrar = self._yaz(*args)
            self.assertTrue(all(b["tekrar"] for b in tekrar))
            self.assertEqual([b["referans"] for b in tekrar], [b["referans"] for b in onceki])
            args[1][0]["gunler"] = [19]
            with self.assertRaises(kp.BildirimEngeli) as hatali:
                self._yaz(*args)
            self.assertEqual(hatali.exception.durum, 429)
        self.assertEqual(kp.hiz_sayac("test", "20261215"), 1)
        self.assertEqual(kp.hiz_sayac("ip:ip", "2026121510"), 1)
        self.assertEqual(len(list(self.db.collection("mazeret_bildirimleri").stream())), 3)

    def test_reddedilen_yenilenir_onaylanan_korunur(self):
        args = self._paket()
        onceki = self._yaz(*args)
        belgeler = {b.get("ay"): b.reference for b in self.db.collection("mazeret_bildirimleri").stream()}
        belgeler[12].update({"durum": "reddedildi", "islemYapan": "yonetici", "islemZamani": args[3]})
        belgeler[1].update({"durum": "onaylandi"})
        sonuc = self._yaz(*args)
        self.assertEqual([b["tekrar"] for b in sonuc], [True, False, True])
        self.assertEqual([b["durum"] for b in sonuc], ["onaylandi"] * 3)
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
        self._yaz(*args)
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
            self._yaz(*args)
        self.assertEqual(hata.exception.durum, 409)
        self.assertEqual(kp.hiz_sayac("test", "20261215"), 0)
        self.assertEqual(kp.takvim_bildirimleri("test"), [])

    def test_es_zamanli_duzeltme_tek_kayit_tasir_ve_kapanista_yazmaz(self):
        args = self._paket()
        self._yaz(*args)
        koleksiyon = self.db.collection("mazeret_bildirimleri")
        eski = next(doc for doc in koleksiyon.stream() if doc.get("ay") == 12)
        eski.reference.update({"durum": "onaylandi"})
        kaynak = kp.duzeltme_dogrula(eski.reference.get().to_dict(), 2026, 12)
        yeni = {"yil": 2026, "ay": 12, "gunler": [6], "tur": "yillik"}
        ilk, ikinci = _iki_istek(lambda: self._yaz("test", [yeni], "ip", args[3], kaynak)[0])
        self.assertCountEqual([ilk["tekrar"], ikinci["tekrar"]], [True, False])
        self.assertEqual(ilk["referans"], ikinci["referans"])
        self.assertFalse(eski.reference.get().exists)
        self.assertEqual(kp.hiz_sayac("test", "20261215"), 1)
        self.assertEqual(kp.hiz_sayac("duzeltme:test", "202612151000"), 1)
        self.assertEqual(len(list(koleksiyon.stream())), 3)
        izin = kp.takvim_bildirimleri("test")[0]
        self.assertEqual(izin, {
            **yeni, "durum": "onaylandi", "otomatik": True, "referans": ilk["referans"],
        })
        hareketler = [b.to_dict() for b in self.db.collection("mazeret_hareketleri").stream()
                      if b.get("eylem") == "duzelt"]
        self.assertEqual(len(hareketler), 1)
        self.assertEqual(hareketler[0]["onceki"], {**kaynak, "otomatik": True})
        self.assertEqual(hareketler[0]["sonraki"]["referans"], ilk["referans"])
        with self.assertRaises(kp.BildirimEngeli) as hata:
            self._yaz("test", [dict(yeni, gunler=[6, 7])], "ip", args[3])
        self.assertEqual(hata.exception.durum, 409)
        self.assertIn("06.12.2026", str(hata.exception))
        self.assertEqual(kp.hiz_sayac("test", "20261215"), 1)
        with self.assertRaises(kp.BildirimEngeli) as hata:
            self._yaz("test", [dict(yeni, gunler=[7])], "ip",
                                args[3] + timedelta(hours=1), kp.duzeltme_dogrula(izin, 2026, 12))
        self.assertEqual(hata.exception.durum, 409)
        self.assertEqual(kp.takvim_bildirimleri("test")[0], izin)
        # Eski mazeret günleri yeni bildirimler için tekrar açık.
        self.assertTrue(self._yaz("test", [dict(yeni, gunler=[3, 5])], "ip", args[3])[0]["otomatik"])

    def test_kapali_ayda_reddi_sil_ve_onceki_izni_kendi_kimligine_geri_koy(self):
        pid, satirlar, ip, simdi = self._paket()
        mazeret = satirlar[1]
        kayitlar = self.db.collection("mazeret_bildirimleri")
        bildirim = self._yaz(pid, [mazeret], ip, simdi)[0]
        eski = next(iter(kayitlar.stream()))
        izin = {"tur": "yillik", "gunler": [6], "referans": "QWE456", "otomatik": True}
        eski.reference.update({"durum": "reddedildi", "oncekiOnay": izin, "not": "reddedilen not"})
        kaynak = kp.duzeltme_dogrula(dict(bildirim, durum="reddedildi"), 2026, 12)
        kapanis = simdi + timedelta(hours=1)
        sonuc = self._yaz(pid, [mazeret], ip, kapanis, kaynak, sil=True)[0]
        self.assertTrue(sonuc["silindi"])
        self.assertEqual(sonuc["korunanOnay"], izin)
        self.assertFalse(eski.reference.get().exists)
        ref = kayitlar.document(kp.bildirim_imzasi(pid, 2026, 12, [6], "yillik"))
        geri = ref.get().to_dict()
        self.assertNotIn("not", geri)
        self.assertNotIn("oncekiOnay", geri)
        self.assertEqual(kp.takvim_bildirimleri(pid), [{**izin, "yil": 2026, "ay": 12, "durum": "onaylandi"}])
        hareketler = list(self.db.collection("mazeret_hareketleri").stream())
        self.assertEqual(len(hareketler), 2)
        hareket = next(doc for doc in hareketler if doc.get("eylem") == "retSil")
        self.assertEqual(hareket.get("onceki"), kaynak)
        self.assertEqual(hareket.get("sonraki"), dict(izin, durum="onaylandi"))

    def test_nobet_izni_takvim_gecmis_ve_tur_degistirme(self):
        pid, satirlar, ip, simdi = self._paket()
        ilk = self._yaz(pid, [satirlar[1]], ip, simdi)[0]
        izin = dict(satirlar[1], tur="nobetizni")
        onay = self._yaz(pid, [izin], ip, simdi, kp.duzeltme_dogrula(ilk, 2026, 12))[0]
        self.assertTrue(onay["otomatik"])
        takvim = kp.takvim_bildirimleri(pid)
        self.assertEqual(takvim, [{k: v for k, v in onay.items() if k != "tekrar"}])
        kaynak = kp.duzeltme_dogrula(onay, 2026, 12)
        for tur in ("yillik", "mazeret"):
            with self.assertRaises(kp.BildirimEngeli) as hata:
                self._yaz(pid, [dict(izin, tur=tur, gunler=[6])], ip, simdi, kaynak)
            self.assertEqual(hata.exception.durum, 409)
        with self.assertRaises(kp.BildirimEngeli) as hata:
            self._yaz(pid, [dict(izin, tur="yillik", gunler=[5])], ip, simdi)
        self.assertIn("05.12.2026", str(hata.exception))
        belge = next(iter(self.db.collection("mazeret_bildirimleri").stream()))
        self._yaz(None, [izin], "", simdi + timedelta(hours=1), kaynak, yonetici_id=belge.id, sil=True)
        self.assertEqual(kp.takvim_bildirimleri(pid), [])
        self.assertEqual(len(list(self.db.collection("mazeret_hareketleri").stream())), 3)

    def test_yillik_izin_yonetici_iptali_kapali_ayda_gecmisi_korur(self):
        pid, satirlar, ip, simdi = self._paket()
        izin = satirlar[2]
        ilk = self._yaz(pid, [izin], ip, simdi)[0]
        kaynak = kp.duzeltme_dogrula(ilk, 2027, 2)
        with self.assertRaises(kp.BildirimEngeli) as hata:
            self._yaz(pid, [izin], ip, simdi, kaynak, sil=True)
        self.assertEqual(hata.exception.durum, 400)
        with self.assertRaises(kp.BildirimEngeli) as hata:
            self._yaz(pid, [dict(izin, tur="mazeret")], ip, simdi, kaynak)
        self.assertEqual(hata.exception.durum, 409)
        self.assertIn("yıllık izin", str(hata.exception))
        belge = next(iter(self.db.collection("mazeret_bildirimleri").stream()))
        kapanis = simdi + timedelta(hours=1)
        sonuc = self._yaz(None, [izin], "", kapanis, kaynak, yonetici_id=belge.id, sil=True)[0]
        self.assertTrue(sonuc["silindi"])
        self.assertFalse(belge.reference.get().exists)
        self.assertEqual(kp.takvim_bildirimleri(pid), [])
        tarihce = list(self.db.collection("mazeret_hareketleri").stream())
        self.assertEqual(len(tarihce), 2)
        iptal = next(b for b in tarihce if b.get("eylem") == "sil")
        self.assertEqual(iptal.get("kaynak"), "yonetici")
        self.assertEqual(iptal.get("onceki"), {**kaynak, "otomatik": True})

    def test_es_zamanli_kismen_cakisan_gunlerden_yalniz_biri_yazilir(self):
        _, _, ip, simdi = self._paket()
        gunler = iter(([4, 5], [5, 6]))

        def kaydet():
            veri = {"yil": 2026, "ay": 12, "gunler": next(gunler), "tur": "mazeret"}
            try:
                self._yaz("test", [veri], ip, simdi)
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
        ilk = self._yaz(pid, [mazeret], ip, simdi)[0]
        self.assertTrue(ilk["otomatik"])
        sil = self._yaz(pid, [mazeret], ip, simdi,
                                 kp.duzeltme_dogrula(ilk, 2026, 12), sil=True)[0]
        self.assertEqual(sil["referans"], ilk["referans"])
        self.assertTrue(sil["silindi"])
        self.assertEqual(kp.takvim_bildirimleri(pid), [])
        ikinci = self._yaz(pid, [mazeret], ip, simdi)[0]
        eski = next(iter(kayitlar.stream()))
        veriler = [dict(mazeret, gunler=[19])]
        kapanis = simdi + timedelta(hours=1)
        yeni = self._yaz(None, veriler, "", kapanis,
                                  kp.duzeltme_dogrula(ikinci, 2026, 12), yonetici_id=eski.id)[0]
        self.assertFalse(eski.reference.get().exists)
        belge = next(iter(kayitlar.stream()))
        self.assertEqual(belge.get("gunler"), [19])
        self.assertTrue(belge.get("otomatik"))
        self._yaz(None, veriler, "", kapanis,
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
