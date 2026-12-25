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
import portal_cizelge as pc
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
            get_all=self.client.get_all,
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
            if kayit["ay"] == 12:
                alanlar.add("not")
                self.assertEqual(kayit["not"], "not")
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
            **yeni, "durum": "onaylandi", "otomatik": True, "referans": ilk["referans"], "not": "not",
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
        self.assertNotIn("not", onay)
        self.assertEqual(takvim, [{**{k: v for k, v in onay.items() if k != "tekrar"}, "not": "not"}])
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
            self._yaz(pid, [izin], ip, simdi + timedelta(hours=1), kaynak, sil=True)
        self.assertEqual(hata.exception.durum, 409)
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

    def test_acik_donemde_dogrudan_izin_silinebilir(self):
        pid, satirlar, ip, simdi = self._paket()
        for tur in kp.IZIN_TURLERI:
            izin = dict(satirlar[2], tur=tur)
            ilk = self._yaz(pid, [izin], ip, simdi)[0]
            kaynak = kp.duzeltme_dogrula(ilk, 2027, 2)
            self.assertTrue(self._yaz(pid, [izin], ip, simdi, kaynak, sil=True)[0]["silindi"])
            self.assertEqual(kp.takvim_bildirimleri(pid), [])

    def test_gunluk_bes_paket_ayri_notlar_ve_eszamanli_tek_gun_duzeltmesi(self):
        pid, satirlar, ip, simdi = self._paket()
        ilk = self._yaz(pid, [satirlar[1]], ip, simdi)[0]
        metinler = ("Bir", "İki", "Üç", "Dört")
        for metin in metinler:
            notu = {**satirlar[1], "gunler": [], "not": metin}
            ikinci = self._yaz(pid, [notu], ip, simdi)[0]
            self.assertFalse(ikinci["tekrar"])
            self.assertNotIn("not", ikinci)
            self.assertTrue(self._yaz(pid, [notu], ip, simdi)[0]["tekrar"])
        with self.assertRaises(kp.BildirimEngeli) as hata:
            self._yaz(pid, [satirlar[0]], ip, simdi)
        self.assertEqual(hata.exception.durum, 429)
        self.assertIn("Günlük 5 yeni gönderim", str(hata.exception))
        self.assertEqual(kp.hiz_sayac(pid, "20261215"), 5)
        yeni = {"tur": "nobetizni", "gunler": [3], "yil": 2026, "ay": 12}
        kaynak = kp.duzeltme_dogrula(ilk, 2026, 12)
        yanitlar = _iki_istek(lambda: self._yaz(pid, [yeni], ip, simdi, kaynak, tek_gun=True)[0])
        self.assertCountEqual([y["tekrar"] for y in yanitlar], [True, False])
        self.assertEqual(yanitlar[0]["kalan"], yanitlar[1]["kalan"])
        self.assertNotIn("not", yanitlar[0]["kalan"])
        self.assertEqual(kp.hiz_sayac("duzeltme:test", "202612151000"), 1)
        self.assertEqual(kp.hiz_sayac(pid, "20261215"), 5)
        self.assertCountEqual([(k["gunler"], k.get("not")) for k in kp.takvim_bildirimleri(pid)],
                              [([], metin) for metin in metinler] + [([5], "not"), ([3], None)])
        self.db.collection("mazeret_donemleri").document("2027-01").update({"bitis": simdi + timedelta(days=1)})
        gece = (simdi + timedelta(days=1)).replace(hour=0)
        self.assertFalse(self._yaz(pid, [satirlar[0]], ip, gece)[0]["tekrar"])
        self.assertEqual(kp.hiz_sayac(pid, "20261216"), 1)

    def test_takvim_yenileme_yalniz_gecerli_hesaba_ait_bildirimleri_dondurur(self):
        pid, satirlar, ip, simdi = self._paket()
        self._yaz(pid, satirlar, ip, simdi)
        kimlik = "a" * 64
        kadro = {"aktif": True, "ad": "P1"}
        self.db.collection("kadro").document(kimlik).set(kadro)
        hesap = self.db.collection(ph.HESAPLAR).document(kimlik)
        hesap.set({"sifre": True, "surum": "f" * 32, "bag": kp.kadro_bagi(kadro), "bildirimId": pid})
        self.db.collection("mazeret_bildirimleri").document().set({
            **satirlar[1], "kadroDocId": kimlik, "durum": "onaylandi", "referans": "ABC234", "not": "Başka kişi"})
        token = kp.token_uret(kimlik, "f" * 32)
        takvim = kp.takvimi_yenile(token)
        self.assertEqual(set(takvim), {"ok", "aylar", "bildirimler", "yoneticiEklemeleri", "sunucuZamani"})
        self.assertEqual(takvim["yoneticiEklemeleri"], [])
        self.assertEqual(takvim["bildirimler"], kp.takvim_bildirimleri(pid))
        self.assertEqual(len(takvim["aylar"]), 3)
        self.assertNotIn("Başka kişi", str(takvim))
        hesap.update({"surum": "b" * 32})
        with self.assertRaises(kp.BildirimEngeli) as hata:
            kp.takvimi_yenile(token)
        self.assertEqual(hata.exception.durum, 401)

    def test_yonetici_gunleri_yalniz_dogru_kisiye_gorunur_ve_eski_taslakla_ezilemez(self):
        pid, satirlar, ip, simdi = self._paket()
        self._yaz(pid, [satirlar[1]], ip, simdi)
        kimlik = "a" * 64
        kadro = {"ad": "P1", "sicil": "007", "aktif": True}
        self.db.collection("kadro").document(kimlik).set(kadro)
        self.db.collection(ph.HESAPLAR).document(kimlik).set({
            "sifre": True, "surum": "f" * 32, "bag": kp.kadro_bagi(kadro), "bildirimId": pid,
        })
        token = kp.token_uret(kimlik, "f" * 32)
        uid = next(iter(kp.ADMIN_UIDLER))
        donem = self.db.collection("mazeret_donemleri").document("2026-12")
        donem.update({"guncelleyen": uid})
        ay = self.db.collection("users").document(uid).collection("months").document("2026_12")
        self.addCleanup(ay.delete)
        kisi = {"id": 1, "ad": "P1", "sicil": "007", "mazeretler": [3, 5, 7, 9],
                "nobetIzinleri": [8], "yillikIzinler": [10], "sabitler": [18]}
        diger = {"id": 2, "ad": "P1", "sicil": "008", "mazeretler": [19]}
        ay.set({"ayarlar": {"yil": "2026", "ay": "12"}, "personelListesi": [kisi, diger],
                "portalIzleri": [{"pid": "1", "ref": "ESKI99", "gunler": [9]}]})
        ekler = [{"yil": 2026, "ay": 12, "gunler": [gun], "tur": tur}
                 for gun, tur in [(7, "mazeret"), (8, "nobetizni"), (10, "yillik")]]
        cizelgeler = {}
        donemler = kp.bildirim_donemleri(cizelgeler)
        self.assertEqual(cizelgeler, {(2026, 12): uid})
        self.assertNotIn(uid, str(donemler))
        kayitlar = kp.takvim_bildirimleri(pid)
        self.assertEqual(kp.yonetici_eklemeleri(token, pid, cizelgeler, kayitlar), ekler)
        takvim = kp.takvimi_yenile(token)
        self.assertEqual(takvim["yoneticiEklemeleri"], ekler)
        self.assertEqual(takvim["bildirimler"], kayitlar)
        with self.assertRaises(kp.BildirimEngeli) as hata:
            self._yaz(kimlik, [dict(satirlar[1], gunler=[6, 8])], ip, simdi)
        self.assertEqual((hata.exception.durum, hata.exception.kod), (409, "YONETICI_GUNU"))
        self.assertEqual(kp.takvim_bildirimleri(pid), kayitlar)
        self._yaz(kimlik, [dict(satirlar[1], gunler=[], **{"not": "8 için açıklama"})], ip, simdi)
        self.assertEqual(len(kp.takvimi_yenile(token)["bildirimler"]), 2)

        # Defter kapalıyken de değişiklikler ay kaydından tekrar okunur.
        donem.update({"baslangic": simdi - timedelta(hours=2), "bitis": simdi - timedelta(hours=1)})
        ay.update({"personelListesi": [dict(kisi, mazeretler=[], nobetIzinleri=[], yillikIzinler=[7])]})
        def guncel():
            return kp.takvimi_yenile(token)["yoneticiEklemeleri"]
        self.assertEqual(guncel(), [dict(ekler[0], tur="yillik")])
        cakisan = self.db.collection("kadro").document("b" * 64)
        cakisan.set(kadro)
        self.assertEqual(guncel(), [])
        cakisan.update({"aktif": False})
        self.assertEqual(guncel(), [dict(ekler[0], tur="yillik")])
        for liste in ([dict(kisi, ad="Başka Kişi")], [dict(kisi, sicil="")],
                      [kisi, dict(diger, sicil="007")], [kisi, dict(diger, id="1")], []):
            ay.update({"personelListesi": liste})
            self.assertEqual(guncel(), [])
        ay.update({"personelListesi": [kisi]})
        donem.update({"guncelleyen": "tanimsiz"})
        self.assertEqual(guncel(), [])

    def test_sicilsiz_yonetici_gunleri_iki_listede_tekil_olmali_ve_hesabi_degistirmemeli(self):
        sahip, satirlar, ip, simdi = self._paket()
        self._yaz(sahip, [satirlar[1]], ip, simdi)
        pid, surum = "a" * 64, "f" * 32
        kadro = {"ad": "Gül   Işık", "sicil": "", "aktif": True}
        hesap = {"sifre": True, "surum": surum, "bag": kp.kadro_bagi(kadro), "bildirimId": sahip}
        kadro_ref = self.db.collection("kadro").document(pid)
        hesap_ref = self.db.collection(ph.HESAPLAR).document(pid)
        kadro_ref.set(kadro)
        hesap_ref.set(hesap)
        token = kp.token_uret(pid, surum)
        uid = next(iter(kp.ADMIN_UIDLER))
        donemler = {(2026, 12): uid, (2027, 1): uid}
        aylik = self.db.collection("users").document(uid).collection("months")
        kisi = {"id": 1700000000000.0002, "ad": " GUL ISIK ", "mazeretler": [3, 5, 7, 9],
                "nobetIzinleri": [8], "yillikIzinler": [10]}
        diger = {"id": 1700000000000.0005, "ad": "Gül Işıklar", "mazeretler": [19]}
        aralik, ocak = aylik.document("2026_12"), aylik.document("2027_1")
        for (yil, ay), belge in zip(donemler, (aralik, ocak)):
            self.addCleanup(belge.delete)
            self.db.collection("mazeret_donemleri").document(f"{yil}-{ay:02d}").update({"guncelleyen": uid})
            belge.set({"ayarlar": {"yil": yil, "ay": ay}, "personelListesi": [diger, kisi],
                       "portalIzleri": [{"pid": str(kisi["id"]), "ref": "ESKI99", "gunler": [9]}]})

        def guncel():
            return kp.takvimi_yenile(token)["yoneticiEklemeleri"]

        def surumler():
            return [ref.get().update_time for ref in (kadro_ref, hesap_ref, aralik, ocak)]

        once = surumler()
        kayitlar = kp.takvim_bildirimleri(sahip)
        beklenen = [{"yil": yil, "ay": ay, "tur": tur, "gunler": gunler} for yil, ay in donemler
                    for tur, gunler in [("mazeret", [7] if ay == 12 else [3, 5, 7]),
                                        ("nobetizni", [8]), ("yillik", [10])]]
        self.assertEqual(kp.yonetici_eklemeleri(token, sahip, donemler, kayitlar), beklenen)
        self.assertEqual(guncel(), beklenen)
        with self.assertRaises(kp.BildirimEngeli) as hata:
            self._yaz(pid, [dict(satirlar[1], gunler=[6, 8])], ip, simdi)
        self.assertEqual((hata.exception.durum, hata.exception.kod), (409, "YONETICI_GUNU"))
        self.assertEqual(kp.takvim_bildirimleri(sahip), kayitlar)
        self.assertEqual(surumler(), once)

        # Aynı adı taşıyan eski bir kayıt aktif kabul edilir. Pasifleşince
        # günler yeniden görünür. Aynı isimli satırlar sadece ilgili ayı etkiler.
        baska = self.db.collection("kadro").document("b" * 64)
        baska.set({"ad": "GUL ISIK", "sicil": "42"})
        self.assertEqual(guncel(), [])
        baska.update({"aktif": False})
        self.assertEqual(guncel(), beklenen)
        ocak.update({"personelListesi": [kisi, dict(diger, ad="GÜL IŞIK")]})
        self.assertEqual(guncel(), beklenen[:3])
        ocak.update({"personelListesi": [dict(kisi, sicil="42")]})
        self.assertEqual(guncel(), beklenen)
        baska.update({"ad": "Başka Kişi", "aktif": True})
        self.assertEqual(guncel(), beklenen[:3])
        self.assertEqual(kadro_ref.get().to_dict(), kadro)
        self.assertEqual(hesap_ref.get().to_dict(), hesap)

    def _yonetici_secimi(self):
        pid, satirlar, ip, simdi = self._paket()
        ilk = self._yaz(pid, [satirlar[1]], ip, simdi)[0]
        belge = next(iter(self.db.collection("mazeret_bildirimleri").stream()))
        aylik = self.db.collection("users").document("admin").collection("months").document("2026_12")
        self.addCleanup(aylik.delete)
        aylik.set({"ayarlar": {"yil": "2026", "ay": "12"}, "_meta": {"revision": 2},
                   "personelListesi": [{"id": 1, "ad": "P1", "mazeretler": [3, 5, 7], "sabitler": [1]},
                                       {"id": 2, "ad": "P2", "mazeretler": [13]}],
                   "portalIzleri": [{"pid": 1, "ref": ilk["referans"], "gunler": [3, 5]}],
                   "sonucSnapshot": {"eski": True}, "devirListesi": [1], "diger": True})
        secim = {"yil": 2026, "ay": 12, "revizyon": 2, "tur": "nobetizni",
                 "cizelge": [{"pid": 1, "gunler": [3]}],
                 "kayitlar": [{"pid": 1, "id": belge.id, **kp.duzeltme_dogrula(ilk, 2026, 12)}]}
        return pid, secim, aylik

    def test_cizelgeden_tur_degistir_ve_sil_personel_takvimiyle_ay_birlikte_guncellenir(self):
        pid, secim, aylik = self._yonetici_secimi()
        sonuc = pc.uygula("admin", secim)
        self.assertEqual(sonuc["revizyon"], 3)
        self.assertNotIn("not", str(sonuc))
        self.assertEqual(len(sonuc["izler"]), 2)
        takvim = kp.takvim_bildirimleri(pid)
        self.assertEqual([(k["gunler"], k["tur"], k.get("not")) for k in takvim],
                         [([3], "nobetizni", None), ([5], "mazeret", "not")])
        ay = aylik.get().to_dict()
        self.assertEqual(ay["portalIzleri"], sonuc["izler"])
        self.assertEqual(ay["_meta"]["revision"], 3)
        self.assertEqual(ay["personelListesi"][0]["mazeretler"], [5, 7])
        self.assertEqual(ay["personelListesi"][0]["nobetIzinleri"], [3])
        self.assertEqual(ay["personelListesi"][1]["mazeretler"], [13])
        self.assertTrue(ay["diger"])
        self.assertIsNone(ay["sonucSnapshot"])
        self.assertEqual(ay["devirListesi"], [])
        self.assertNotIn("not", str(ay))
        self.assertNotIn("kadroDocId", str(ay))
        kayit = {"id": kp.bildirim_imzasi(pid, 2026, 12, [3], "nobetizni"), "pid": 1,
                 **kp.duzeltme_dogrula(takvim[0], 2026, 12)}
        iptal = pc.uygula("admin", dict(secim, tur="temizle", revizyon=3, kayitlar=[kayit]))
        self.assertEqual(iptal["revizyon"], 4)
        self.assertEqual(kp.takvim_bildirimleri(pid), [takvim[1]])
        self.assertEqual(aylik.get().get("personelListesi")[0]["nobetIzinleri"], [])
        hareketler = [h.to_dict() for h in self.db.collection("mazeret_hareketleri").stream()]
        self.assertEqual(len([h for h in hareketler if h["kaynak"] == "yonetici"]), 3)
        self.assertNotIn("not", str(hareketler))

    def test_eski_cizelge_kesirli_kimlikle_yalniz_secilen_nobet_iznini_siler(self):
        sahip, _, ip, simdi = self._paket()
        gunler = {"nobetizni": [14], "mazeret": [15, 16, 17, 23, 24], "yillik": [18, 19, 20, 21, 22]}
        paket = kp.bildirimleri_dogrula([
            {"yil": 2027, "ay": 1, "tur": tur, "gunler": gun} for tur, gun in gunler.items()
        ])
        bildirimler = self._yaz(sahip, paket, ip, simdi)
        self.db.collection("mazeret_donemleri").document("2027-01").delete()
        pid, komsu = 1700000000000.0002, 1700000000000.0005
        kisi = {"id": pid, "ad": "P1", "sicil": "",
                **{pc.ALANLAR[t]: g for t, g in gunler.items()}}
        diger = {"id": komsu, "ad": "P2", "nobetIzinleri": [14]}
        izler = [{"pid": pid, "ref": b["referans"], "gunler": b["gunler"], "tur": b["tur"]}
                 for b in bildirimler]
        aylik = self.db.collection("users").document("admin").collection("months").document("2027_1")
        self.addCleanup(aylik.delete)
        aylik.set({"ayarlar": {"yil": "2027", "ay": "1"}, "_meta": {"revision": 2},
                   "personelListesi": [kisi, diger], "portalIzleri": izler})
        kayit = {"pid": pid, "id": kp.bildirim_imzasi(sahip, 2027, 1, [14], "nobetizni"),
                 **kp.duzeltme_dogrula(bildirimler[0], 2027, 1)}
        secim = {"yil": 2027, "ay": 1, "revizyon": 2, "tur": "temizle",
                 "cizelge": [{"pid": pid, "gunler": [14]}], "kayitlar": [kayit]}
        with self.assertRaises(kp.BildirimEngeli) as hata:
            pc.uygula("admin", dict(secim, cizelge=[{"pid": komsu, "gunler": [14]}],
                                     kayitlar=[dict(kayit, pid=komsu)]))
        self.assertEqual(hata.exception.durum, 409)
        self.assertEqual(aylik.get().get("personelListesi"), [kisi, diger])
        once = kp.takvim_bildirimleri(sahip)
        self.assertEqual(len(once), 3)
        sonuc = pc.uygula("admin", secim)
        self.assertEqual((sonuc["adet"], sonuc["revizyon"], sonuc["izler"]), (1, 3, izler[1:]))
        self.assertEqual(kp.takvim_bildirimleri(sahip), [b for b in once if b["tur"] != "nobetizni"])
        guncel, komsu_satir = aylik.get().get("personelListesi")
        self.assertEqual(komsu_satir, diger)
        self.assertEqual((guncel["id"], guncel["nobetIzinleri"]), (pid, []))
        self.assertEqual(guncel["mazeretler"], gunler["mazeret"])
        self.assertEqual(guncel["yillikIzinler"], gunler["yillik"])

    def test_cizelge_eski_revizyon_yanlis_kisi_ve_referansta_kismi_yazmaz(self):
        pid, secim, aylik = self._yonetici_secimi()
        eski = kp.takvim_bildirimleri(pid)
        kayit = secim["kayitlar"][0]
        for hatali in (dict(secim, revizyon=1), dict(secim, kayitlar=[dict(kayit, referans="ABC444")]),
                       dict(secim, kayitlar=[dict(kayit, pid=2)], cizelge=[{"pid":2, "gunler":[3]}]),
                       dict(secim, kayitlar=[dict(kayit, id="1" * 32)])):
            with self.assertRaises(kp.BildirimEngeli) as hata:
                pc.uygula("admin", hatali)
            self.assertEqual(hata.exception.durum, 409)
        aylik.update({"portalIzleri": []})
        with self.assertRaises(kp.BildirimEngeli):
            pc.uygula("admin", secim)
        self.assertEqual(kp.takvim_bildirimleri(pid), eski)
        self.assertEqual(aylik.get().get("_meta.revision"), 2)
        self.assertEqual(len(list(self.db.collection("mazeret_hareketleri").stream())), 1)

    def test_cizelgeden_bir_gun_silindiginde_kalan_gun_not_ve_elle_girilenler_korunur(self):
        pid, secim, aylik = self._yonetici_secimi()
        sonuc = pc.uygula("admin", dict(secim, tur="temizle"))
        kalan, = kp.takvim_bildirimleri(pid)
        self.assertEqual((kalan["gunler"], kalan["not"], kalan["tur"]), ([5], "not", "mazeret"))
        self.assertEqual(sonuc["izler"], [{"pid": 1, "ref": kalan["referans"], "gunler": [5]}])
        kisi, diger = aylik.get().get("personelListesi")
        self.assertEqual(kisi["mazeretler"], [5, 7])
        self.assertEqual(kisi["sabitler"], [1])
        self.assertEqual(diger["mazeretler"], [13])

    def test_toplu_temizleme_yanlis_iz_ve_eksik_kayitta_iki_personeli_de_korur(self):
        pid, secim, aylik = self._yonetici_secimi()
        koleksiyon = self.db.collection("mazeret_bildirimleri")
        ikinci = {"ad": "P2", "kadroDocId": "diger", "yil": 2026, "ay": 12, "tur": "mazeret",
                  "gunler": [13], "referans": "PNR013", "durum": "onaylandi"}
        ref = koleksiyon.document(kp.bildirim_imzasi("diger", 2026, 12, [13], "mazeret"))
        ref.set(ikinci)
        iz = aylik.get().get("portalIzleri")[0]
        diger_iz = {"pid": 2, "ref": ikinci["referans"], "gunler": [13]}
        secim.update(tur="tumunuTemizle", cizelge=[{"pid": 1, "gunler": [3, 5, 7]}, {"pid": 2, "gunler": [13]}])
        aylik.update({"portalIzleri": [iz, diger_iz]})
        with self.assertRaises(kp.BildirimEngeli):
            pc.uygula("admin", secim)
        secim["kayitlar"].append({"pid": 2, "id": ref.id, **kp.duzeltme_dogrula(ikinci, 2026, 12)})
        for yanlis in (dict(diger_iz, pid=1), dict(diger_iz, gunler=[13, 20]), dict(diger_iz, tur="yillik")):
            aylik.update({"portalIzleri": [iz, yanlis]})
            with self.assertRaises(kp.BildirimEngeli):
                pc.uygula("admin", secim)
            self.assertEqual(aylik.get().get("_meta.revision"), 2)
            self.assertEqual(kp.takvim_bildirimleri(pid)[0]["gunler"], [3, 5])
            self.assertEqual(kp.takvim_bildirimleri("diger")[0]["gunler"], [13])
        aylik.update({"portalIzleri": [iz, diger_iz]})
        sonuc = pc.uygula("admin", secim)
        self.assertEqual((sonuc["adet"], sonuc["revizyon"], sonuc["izler"]), (2, 3, []))
        self.assertEqual(list(koleksiyon.stream()), [])
        kisi, diger = aylik.get().get("personelListesi")
        self.assertEqual((kisi["mazeretler"], diger["mazeretler"], kisi["sabitler"]), ([], [], [1]))

    def test_bekleyen_ve_reddedilen_duzeltmenin_onceki_onayini_cizelgeden_silmez(self):
        pid, secim, aylik = self._yonetici_secimi()
        kayit = secim["kayitlar"][0]
        ref = self.db.collection("mazeret_bildirimleri").document(kayit["id"])
        onay = {"tur": "yillik", "gunler": [7], "referans": "YIL007"}
        secim.update(tur="temizle", cizelge=[{"pid": 1, "gunler": [3, 7]}])
        for durum in ("bekliyor", "reddedildi"):
            ref.update({"durum": durum, "oncekiOnay": onay})
            with self.assertRaises(kp.BildirimEngeli) as hata:
                pc.uygula("admin", secim)
            self.assertEqual(hata.exception.durum, 409)
            self.assertEqual(kp.takvim_bildirimleri(pid)[0]["oncekiOnay"], onay)
            self.assertEqual(aylik.get().get("_meta.revision"), 2)
            self.assertEqual(aylik.get().get("personelListesi")[0]["mazeretler"], [3, 5, 7])

    def test_ayni_hucre_iki_yoneticide_acikken_tek_islem_kaydedilir(self):
        pid, secim, aylik = self._yonetici_secimi()
        def kaydet():
            try:
                return pc.uygula("admin", secim)["revizyon"]
            except kp.BildirimEngeli as exc:
                return exc.durum
        self.assertCountEqual(_iki_istek(kaydet), [3, 409])
        self.assertEqual(aylik.get().get("_meta.revision"), 3)
        self.assertEqual(len(kp.takvim_bildirimleri(pid)), 2)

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
