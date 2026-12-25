"""Mazeret portalı ve tanı kaydı. Gerçek Firestore erişimi gerektirmez."""

import hmac
import os
import sys
import unittest
from datetime import datetime, timedelta
from http.cookies import SimpleCookie
from pathlib import Path
from unittest.mock import Mock, patch

from firebase_admin import firestore
from flask import Flask, request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))

import firestore_logger
import kadro_portal as kp
import main
import portal_cizelge as pc
import portal_hesap as ph


class PortalTest(unittest.TestCase):
    simdi = datetime(2026, 12, 15, 10, tzinfo=kp.TR_TZ)
    aylar = [(2026, 12), (2027, 1), (2028, 2)]

    def setUp(self):
        self.enterContext(patch.object(kp, "_simdi", return_value=self.simdi))
        self.tercihler = self.enterContext(patch("portal_tercih.listele", return_value=[]))
        self.enterContext(patch.dict(os.environ, {"KADRO_TUZ": "test-tuzu"}))
        self.db = self.enterContext(patch.object(firestore, "client")).return_value
        self.ref = self.db.collection.return_value.document.return_value
        self.snapshot = self.ref.get.return_value

    def test_iptal_edilen_okuma_yeni_islemde_tekrarlanir(self):
        from google.api_core.exceptions import Aborted
        self.db.transaction.side_effect = ["ilk", "ikinci"]
        sorgu = Mock(side_effect=[Aborted("kilit"), "tamam"])
        with patch.object(kp.time, "sleep"):
            self.assertEqual(kp.islemi_calistir(self.db, sorgu), "tamam")
        self.assertEqual([x.args for x in sorgu.call_args_list], [("ilk",), ("ikinci",)])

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

    def _gonder(self, veri, status=200, *, bearer=None):
        govde = {"token": kp.token_uret("b" * 64, "f" * 32), **veri} if bearer is None else veri
        with Flask(__name__).test_request_context(
                "/", method="POST", json=govde,
                headers={"Authorization": f"Bearer {bearer}"} if bearer else {},
                environ_base={"REMOTE_ADDR": "127.0.0.1"}):
            yanit = main.mazeret_bildir.__wrapped__(request)
            self.assertEqual(yanit.status_code, status, yanit.get_json())
            if status == 200:
                self.assertIn("no-store", yanit.headers["Cache-Control"])
            return yanit.get_json()

    def _giris(self, kadro):
        with patch.object(ph, "islem_yap") as hesap, Flask(__name__).test_request_context(
                "/", method="POST", json={"islem": "giris", "telefon": "5550000000", "sifre": "örnek şifre"}):
            if kadro:
                hesap.return_value = {"ok": True, "token": kp.token_uret(kadro["id"], "f" * 32),
                                      "bildirimId": kadro["id"], "ad": kadro["ad"], "birim": kadro["birim"]}
            else:
                hesap.side_effect = kp.BildirimEngeli(403, "Hatalı giriş.")
            return main.kadro_dogrula.__wrapped__(request)

    def test_takvim_yalniz_dogrulanan_kadronun_tum_aylarini_ozetler(self):
        pid = "a" * 64
        aylar = [{"yil": 2026, "ay": 12, "baslangic": 1000, "bitis": 2000}]
        satir = {"kadroDocId": pid, "ad": "gizli", "sicil": "gizli", "not": "Kendi notum",
                 "yil": 2027, "ay": 1, "gunler": [5, 2], "tur": "mazeret",
                 "durum": "onaylandi", "referans": "ABC234"}
        veriler = [satir, dict(satir, yil=2026, ay=12, tur="yillik", durum="bekliyor"),
                   dict(satir, ay=2, durum="reddedildi"), dict(satir, tur="rapor"),
                   dict(satir, kadroDocId="b" * 64), dict(satir, durum="silindi"),
                   dict(satir, ay=13), dict(satir, gunler=[True]), dict(satir, gunler=[33]),
                   dict(satir, referans={"ad": "gizli"}), dict(satir, gunler=[])]
        sorgu = self.db.collection.return_value
        sorgu.where.return_value = sorgu
        sorgu.select.return_value = sorgu
        sorgu.stream.return_value = [Mock(to_dict=lambda v=v: v) for v in veriler]
        with patch.object(kp, "bildirim_donemleri", return_value=aylar):
            yanit = self._giris({"id": pid, "ad": "P1", "birim": ""})
        self.assertIn("no-store", yanit.headers["Cache-Control"])
        sonuc = yanit.get_json()
        self.assertEqual(kp.token_dogrula(sonuc["token"]), (pid, "f" * 32))
        self.assertFalse(sonuc["takvimEksik"])
        self.assertEqual(sonuc["aylar"], aylar)
        self.assertIsInstance(sonuc["sunucuZamani"], int)
        self.assertNotIn("gizli", str(sonuc))
        self.assertEqual(sonuc["turlar"], ["mazeret", "yillik", "nobetizni"])
        self.assertEqual([x["durum"] for x in sonuc["bildirimler"]],
                         ["bekliyor", "onaylandi", "onaylandi", "reddedildi"])
        self.assertEqual([x["gunler"] for x in sonuc["bildirimler"]], [[2, 5], [], [2, 5], [2, 5]])
        alanlar = {"yil", "ay", "gunler", "durum", "tur", "referans", "not"}
        for satir in sonuc["bildirimler"]:
            self.assertEqual(set(satir), alanlar)
            self.assertEqual(satir["not"], "Kendi notum")
        self.assertEqual(set(sorgu.select.call_args.args[0]), alanlar | {"kadroDocId", "oncekiOnay", "otomatik"})
        filtreler = [c.kwargs["filter"] for c in sorgu.where.call_args_list]
        self.assertEqual([(f.field_path, f.op_string, f.value) for f in filtreler],
                         [("kadroDocId", "==", pid)])

    def test_yonetici_gunlerinde_personel_kayitlari_ve_gecersiz_tarihler_ayrilir(self):
        kadro = {"sicil": "007", "ad": "Ayşe Örnek"}
        kisi = {"ad": "AYSE  ORNEK", "sicil": "007", "id": "7", "mazeretler": [1, 2, 3, 4, 5, "6"],
                "yillikIzinler": [7, 8, 8, 9], "nobetIzinleri": [29, True, -1, 0, 30, "2x"],
                "egitimler": [21], "raporlar": [22], "sabitler": [23]}
        ay = {"ayarlar": {"yil": 2028, "ay": 2}, "personelListesi": [kisi],
              "portalIzleri": [{"pid": 7, "gunler": [1]}, {"pid": 7, "tur": "yillik", "gunler": [7]}]}
        kayitlar = [
            {"durum": "onaylandi", "gunler": [2, 3]}, {"durum": "bekliyor", "gunler": [4]},
            {"durum": "reddedildi", "gunler": [5], "oncekiOnay": {"gunler": [6]}},
        ]
        dolu = {t for k in kayitlar for t in kp._aktif_tarihler({**k, "yil": 2028, "ay": 2})}
        self.assertEqual(kp._yonetici_gunleri(ay, kadro, 2028, 2, dolu), [
            {"tur": "mazeret", "yil": 2028, "ay": 2, "gunler": [5]},
            {"tur": "yillik", "yil": 2028, "ay": 2, "gunler": [8, 9]},
            {"tur": "nobetizni", "yil": 2028, "ay": 2, "gunler": [29]},
        ])
        for degisim in [{"ayarlar": {"yil": 2027, "ay": 2}}, {"portalIzleri": None},
                        {"personelListesi": [dict(kisi, id=None)]},
                        {"portalIzleri": [{"pid": 7, "tur": "diger", "gunler": [4]}]}]:
            self.assertEqual(kp._yonetici_gunleri({**ay, **degisim}, kadro, 2028, 2, dolu), [])

    def test_yonetici_gunleri_kesirli_kimlikte_izleri_ayirir_ve_cakismada_gostermez(self):
        pid = 1700000000000.0002
        kadro = {"sicil": "007", "ad": "Örnek"}
        kisi = {**kadro, "id": pid, "mazeretler": [14, 15]}
        ay = {"ayarlar": {"yil": "2027", "ay": "1"}, "personelListesi": [kisi],
              "portalIzleri": [{"pid": pid, "gunler": [14]}]}
        self.assertEqual(kp._yonetici_gunleri(ay, kadro, 2027, 1, set()), [
            {"tur": "mazeret", "yil": 2027, "ay": 1, "gunler": [15]}])
        ay["personelListesi"].append({"id": str(pid), "ad": "Başka Kişi", "sicil": "008"})
        self.assertEqual(kp._yonetici_gunleri(ay, kadro, 2027, 1, set()), [])

    def test_yonetici_gunleri_sicilsiz_tekil_tam_adla_eslesir(self):
        pid = 1700000000000.0002
        kadro = {"ad": "  Işıl   Çiğdem  Öztürk ", "sicil": " "}
        kisi = {"ad": "ISIL CIGDEM OZTURK", "id": pid, "mazeretler": [1, 2, 3],
                "nobetIzinleri": [4], "yillikIzinler": [5, 6]}
        diger = {"id": 1700000000000.0005, "ad": "Işıl Öztürk", "mazeretler": [11]}
        ay = {"ayarlar": {"yil": 2027, "ay": 1}, "personelListesi": [diger, kisi],
              "portalIzleri": [{"pid": str(pid), "gunler": [1]}, {"pid": diger["id"], "gunler": [2]}]}
        beklenen = [{"yil": 2027, "ay": 1, "tur": tur, "gunler": gunler} for tur, gunler in
                    [("mazeret", [2]), ("yillik", [5, 6]), ("nobetizni", [4])]]
        for kadro_no, satir_no in [(" ", ""), ("007", ""), (None, "007")]:
            veri = dict(ay, personelListesi=[diger, dict(kisi, sicil=satir_no)])
            self.assertEqual(kp._yonetici_gunleri(veri, dict(kadro, sicil=kadro_no), 2027, 1, {(2027, 1, 3)}),
                             beklenen)
        for ad in ("", "  ", "!!!", None, 1, "Işıl Çiğdem", "Işıl Çiğdem Öztürkler"):
            self.assertEqual(kp._yonetici_gunleri(ay, {"ad": ad}, 2027, 1, set()), [])
        for baska in (dict(diger, ad=kadro["ad"], sicil="009"), dict(diger, id=str(pid))):
            veri = dict(ay, personelListesi=[kisi, baska])
            self.assertEqual(kp._yonetici_gunleri(veri, kadro, 2027, 1, set()), [])

    def test_yonetici_eslesmesi_celisen_sicilde_ada_donmez(self):
        kadro = {"ad": "Ayşe Işık", "sicil": "007"}
        kisi = {"ad": "AYSE ISIK", "sicil": "007"}
        diger = {"ad": "Başka Kişi", "sicil": "007"}
        self.assertIs(kp._yonetici_eslesmesi(kadro, [kisi, dict(kisi, sicil="008")]), kisi)
        for liste in ([dict(kisi, sicil="7")], [kisi, diger], [dict(kisi, sicil=""), diger],
                      [dict(kisi, ad=None)], [dict(kisi, ad="Diğer")], [None, 1]):
            self.assertIsNone(kp._yonetici_eslesmesi(kadro, liste))
        self.assertIsNone(kp._yonetici_eslesmesi({"ad": kadro["ad"]}, [kisi, diger]))

    def test_yonetici_gunleri_giriste_ayri_doner_ve_kesintide_uyari_verilir(self):
        pid = "a" * 64
        kadro = {"id": pid, "ad": "P1", "birim": ""}
        uid = next(iter(kp.ADMIN_UIDLER))
        ekler = [{"yil": 2026, "ay": 12, "gunler": [15], "tur": "nobetizni"}]
        def donemler(cizelgeler):
            cizelgeler[(2026, 12)] = uid
            return [{"yil": 2026, "ay": 12, "baslangic": 1000, "bitis": 2000}]
        with patch.object(kp, "bildirim_donemleri", side_effect=donemler), \
                patch.object(kp, "takvim_bildirimleri", return_value=[]), \
                patch.object(kp, "yonetici_eklemeleri", return_value=ekler) as oku:
            yanit = self._giris(kadro).get_json()
            self.assertFalse(yanit["takvimEksik"])
            self.assertEqual(yanit["yoneticiEklemeleri"], ekler)
            self.assertEqual(yanit["bildirimler"], [])
            self.assertNotIn(uid, str(yanit))
            oku.assert_called_once_with(yanit["token"], pid, {(2026, 12): uid}, [])
            oku.side_effect = TimeoutError("gizli")
            with self.assertLogs(main.logger, level="WARNING") as log:
                yanit = self._giris(kadro).get_json()
            self.assertTrue(yanit["takvimEksik"])
            self.assertEqual(yanit["yoneticiEklemeleri"], [])
            self.assertNotIn("gizli", str(log.output))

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
        kadro = {"aktif": True, "ad": "P1"}
        hesap = {"bag": kp.kadro_bagi(kadro), "sifre": True, "surum": "f" * 32, "bildirimId": "b" * 64}
        belgeler = {"kadro/" + "b" * 64: kadro, ph.HESAPLAR + "/" + "b" * 64: hesap}
        for yil, ay in self.aylar:
            belgeler[f"mazeret_donemleri/{yil}-{ay:02d}"] = {
                "yil": yil, "ay": ay, "baslangic": self.simdi, "bitis": self.simdi + timedelta(hours=1),
            }

        def oku(refler):
            for ref in reversed(refler):
                doc = Mock(reference=ref, exists=ref.path in belgeler)
                doc.to_dict.return_value = belgeler.get(ref.path)
                yield doc

        tx.get_all.side_effect = oku
        tx.get.side_effect = lambda sorgu: oku([
            client.document(yol) for yol in belgeler if yol.startswith("mazeret_bildirimleri/")
        ])
        tx.set.side_effect = lambda ref, veri: belgeler.update({ref.path: veri})
        tx.create.side_effect = tx.set.side_effect
        tx.delete.side_effect = lambda ref: belgeler.pop(ref.path)
        self.enterContext(patch.object(firestore, "transactional", lambda fn: fn))
        return belgeler, tx

    def _hesap_hazirla(self):
        belgeler, _ = self._islem()
        self.tel = "5550000000"
        self.pid = kp.tel_hash(self.tel)
        self.tc6 = "001245"
        self.sifre = "Deneme şifresi"
        self.eposta = "deneme@example.org"
        self.kadro = {"ad": "Örnek", "birim": "Test", "sicil": "T01", "aktif": True,
                      "tcSon6Hash": kp.tc_son6_hash(self.tel, self.tc6)}
        belgeler["kadro/" + self.pid] = self.kadro
        self.belgeler = belgeler
        self.hesap_yolu = ph.HESAPLAR + "/" + self.pid
        self.mail = self.enterContext(patch.object(ph.portal_posta, "kod_gonder", return_value=True))
        self.hazir = self.enterContext(patch.object(ph.portal_posta, "posta_hazir", return_value=True))
        self.enterContext(patch.object(kp, "takvim_bildirimleri", return_value=[]))
        self.enterContext(patch.object(kp, "bildirim_donemleri", return_value=[]))
        self.uid = next(iter(main.ADMIN_UIDLER))
        self.enterContext(patch.object(main.fb_auth, "verify_id_token", side_effect=lambda token: {"uid": token}))

    def _hesap(self, islem, status=200, *, yonetici=None, **data):
        govde = {"islem": islem, **data}
        if islem in ("giris", "ilkGiris", "sifirla", "unuttum"):
            govde.setdefault("telefon", self.tel)
        baslik = {"Authorization": f"Bearer {yonetici}"} if yonetici else {}
        with Flask(__name__).test_request_context("/", method="POST", json=govde, headers=baslik,
                                                 environ_base={"REMOTE_ADDR": "127.0.0.1"}):
            yanit = main.kadro_dogrula.__wrapped__(request)
            self.assertEqual(yanit.status_code, status, yanit.get_json())
            self.assertIn("no-store", yanit.headers["Cache-Control"])
            return yanit.get_json()

    def _kod_olustur(self, amac="sifirla"):
        yanit = self._hesap("kodOlustur", id=self.pid, yonetici=self.uid)
        self.assertRegex(yanit["kod"], "^[0-9]{8}$")
        self.assertEqual(yanit["amac"], amac)
        self.assertEqual(yanit["bitis"], int((self.simdi + timedelta(minutes=15)).timestamp() * 1000))
        return yanit["kod"]

    def _ilk_giris(self):
        yanit = self._hesap("ilkGiris", tcSon6=self.tc6)
        self.assertEqual(set(yanit), {"ok", "kurulumToken", "postaHazir"})
        self.assertEqual(yanit["postaHazir"], self.hazir.return_value)
        self.assertTrue(yanit["ok"])
        self.assertIsNone(kp.token_dogrula(yanit["kurulumToken"]))
        return yanit["kurulumToken"]

    def _kur(self, eposta=None):
        return self._hesap("aktivasyon", kurulumToken=self._ilk_giris(), yeniSifre=self.sifre, eposta=eposta)

    def _cihaz(self, islem, cerez=None, status=200, *, baslik=None, **data):
        headers = {"X-Portal-Istek": "1", "Sec-Fetch-Site": "same-origin"} if baslik is None else baslik
        if cerez:
            headers["Cookie"] = "__session=" + cerez
        with Flask(__name__).test_request_context("/", method="POST", json={"islem": islem, **data},
                                                 headers=headers, base_url="https://portal.example.org"):
            yanit = main.kadro_dogrula.__wrapped__(request)
            self.assertEqual(yanit.status_code, status, yanit.get_json())
            self.assertIn("no-store", yanit.headers["Cache-Control"])
            return yanit

    def _cihaz_kaydet(self, cerez=None):
        yanit = self._cihaz("giris", cerez, telefon=self.tel, sifre=self.sifre, hatirla=True)
        self.assertTrue(yanit.get_json()["hatirlandi"])
        return SimpleCookie(yanit.headers["Set-Cookie"])["__session"].value

    def test_hatirla_aktivasyonda_guvenli_cerez_ve_sabit_otuz_gun(self):
        self._hesap_hazirla()
        yanit = self._cihaz("aktivasyon", kurulumToken=self._ilk_giris(), yeniSifre=self.sifre, hatirla=True)
        self.assertTrue(yanit.get_json()["hatirlandi"])
        cerez = SimpleCookie(yanit.headers["Set-Cookie"])["__session"]
        self.assertTrue(cerez["httponly"] and cerez["secure"])
        self.assertEqual(cerez["samesite"], "Strict")
        self.assertEqual(cerez["path"], "/")
        self.assertEqual(cerez["max-age"], "2592000")
        self.assertRegex(cerez.value, "^[0-9a-f]{64}$")
        self.assertNotIn(cerez.value, str(self.belgeler))
        self.assertNotIn(cerez.value, yanit.get_data(as_text=True))
        with patch.object(kp, "_simdi", return_value=self.simdi + timedelta(days=29)):
            self.tercihler.return_value = [{"ay": 1, "yil": 2027, "tercih": "ornek"}]
            hatirla = self._cihaz("hatirla", cerez.value)
            self.assertNotIn("Set-Cookie", hatirla.headers)
            veri = hatirla.get_json()
            self.assertTrue(veri["hatirlandi"])
            self.assertIn("bildirimler", veri)
            self.assertEqual(veri["tercihler"], self.tercihler.return_value)
            self.assertEqual(veri["oturumBitis"] - veri["sunucuZamani"], 1800_000)
            self.assertEqual(kp.token_dogrula(veri["token"])[0], self.pid)
        with patch.object(kp, "_simdi", return_value=self.simdi + timedelta(days=30)):
            yanit = self._cihaz("hatirla", cerez.value, 401)
            self.assertIn("Max-Age=0", yanit.headers["Set-Cookie"])
        self.assertFalse(any(k.startswith(ph.CIHAZLAR + "/") for k in self.belgeler))

    def test_hatirla_cikis_ve_tercih_degistirme_yalniz_bu_cihazi_etkiler(self):
        self._hesap_hazirla()
        self.assertFalse(self._kur()["hatirlandi"])
        a = self._cihaz_kaydet()
        b = self._cihaz_kaydet()
        for islem in ("hatirla", "cikis"):
            for baslik in ({}, {"X-Portal-Istek": "1", "Sec-Fetch-Site": "cross-site"}):
                self._cihaz(islem, a, 403, baslik=baslik)
        cikis = self._cihaz("cikis", a)
        self.assertIn("Max-Age=0", cikis.headers["Set-Cookie"])
        self._cihaz("cikis", a)
        self._cihaz("hatirla", a, 401)
        self._cihaz("hatirla", b)
        yeni = self._cihaz_kaydet(b)
        self.assertNotEqual(b, yeni)
        self._cihaz("hatirla", b, 401)
        self._cihaz("giris", yeni, 403, telefon=self.tel, sifre=self.sifre + "?", hatirla=False)
        self._cihaz("hatirla", yeni)
        unut = self._cihaz("giris", yeni, telefon=self.tel, sifre=self.sifre)
        self.assertFalse(unut.get_json()["hatirlandi"])
        self.assertIn("Max-Age=0", unut.headers["Set-Cookie"])
        self._cihaz("hatirla", yeni, 401)
        self._cihaz("hatirla", None, 401)
        self._cihaz("hatirla", "gecersiz", 401)

    def test_hatirla_pasif_kadro_kisi_degistirme_ve_sifre_sifirlama_ile_iptal(self):
        self._hesap_hazirla()
        self._kur()
        ilk, ikinci, ucuncu = [self._cihaz_kaydet() for _ in range(3)]
        self.kadro["aktif"] = False
        self._cihaz("hatirla", ilk, 401)
        self.kadro.update(aktif=True, sicil="T02")
        self._cihaz("hatirla", ikinci, 401)
        self.kadro.update(sicil="T01")
        self._hesap("sifirla", kod=self._kod_olustur("sifirla"), yeniSifre=self.sifre + "2")
        self._cihaz("hatirla", ucuncu, 401)
        self.assertFalse(any(k.startswith(ph.CIHAZLAR + "/") for k in self.belgeler))

    def test_hesap_kod_ve_liste_yalniz_yoneticiye_acik(self):
        self._hesap_hazirla()
        for islem in ("hesaplar", "kodOlustur"):
            for uid in (None, "diger"):
                self._hesap(islem, 401, yonetici=uid, id=self.pid)
        self._hesap("kodOlustur", 400, yonetici=self.uid, id="../kadro/")
        self._hesap("kodOlustur", 409, yonetici=self.uid, id=self.pid)
        self._hesap(None, 400, tcSon6=self.tc6)
        self._hesap("giris", 400, tcSon6=self.tc6)
        self._hesap("giris", 403, sifre=self.sifre)
        self._kur(self.eposta)
        self._kod_olustur()
        with patch.object(self.db, "collection") as koleksiyon:
            kadro = Mock(id=self.pid, **{"to_dict.return_value": self.kadro})
            hesap = Mock(id=self.pid, **{"to_dict.return_value": self.belgeler[self.hesap_yolu]})
            koleksiyon.return_value.stream.return_value = [kadro]
            koleksiyon.return_value.select.return_value.stream.return_value = [hesap]
            yanit = self._hesap("hesaplar", yonetici=self.uid)
        self.assertTrue(yanit["postaHazir"])
        self.assertEqual(yanit["hesaplar"], [{
            "id": self.pid, "ad": "Örnek", "sicil": "T01", "aktif": True, "kuruldu": True,
            "epostaDurumu": "bekliyor", "sonKodZamani": int(self.simdi.timestamp() * 1000),
            "sonSifirlamaZamani": None,
        }])
        hareketler = [v for k, v in self.belgeler.items() if k.startswith(ph.HAREKETLER + "/")]
        self.assertEqual([h["eylem"] for h in hareketler], ["aktivasyon", "sifirlaKodu"])
        self.assertEqual([h["yoneticiUid"] for h in hareketler], [None, self.uid])
        self.assertTrue(all(h["zaman"] == self.simdi for h in hareketler))

    def test_sekiz_karakterli_sifre_kurulum_giris_ve_sifirlama(self):
        self._hesap_hazirla()
        token = self._ilk_giris()
        kisa, ilk, yeni = "Ornek12", "Ornek123", "Farkli12"
        hata = self._hesap("aktivasyon", 400, kurulumToken=token, yeniSifre=kisa)
        self.assertIn("8 ile 128", hata["error"])
        self._hesap("aktivasyon", kurulumToken=token, yeniSifre=ilk)
        self._hesap("giris", 400, sifre=kisa)
        self._hesap("giris", sifre=ilk)
        kod = self._kod_olustur()
        self._hesap("sifirla", 400, kod=kod, yeniSifre=kisa)
        self._hesap("giris", sifre=ilk)
        self._hesap("sifirla", kod=kod, yeniSifre=yeni)
        self._hesap("giris", 403, sifre=ilk)
        self._hesap("giris", sifre=yeni)

    def test_kurtarma_kodunu_yenileme_ve_sure(self):
        self._hesap_hazirla()
        self._kur()
        eski = self._kod_olustur()
        kod = self._kod_olustur()
        self.assertNotEqual(eski, kod)
        belge = self.belgeler[self.hesap_yolu]
        self.assertEqual(set(belge["yoneticiKod"]), {"bitis", "ozet"})
        self.assertNotEqual(belge["yoneticiKod"]["ozet"], kod)
        self._hesap("sifirla", 403, kod=eski, yeniSifre=self.sifre)
        with patch.object(kp, "_simdi", return_value=self.simdi + timedelta(minutes=15)):
            self._hesap("sifirla", 403, kod=kod, yeniSifre=self.sifre)

    def test_ilk_giris_hatasi_genel_ve_oran_sinirli(self):
        self._hesap_hazirla()
        self.kadro["aktif"] = False
        hata = self._hesap("ilkGiris", 403, tcSon6=self.tc6)
        self.kadro["aktif"] = True
        self.assertEqual(hata, self._hesap("ilkGiris", 403, telefon="5550000001", tcSon6=self.tc6))
        self.assertEqual(hata, self._hesap("ilkGiris", 403, tcSon6="999999"))
        with patch.object(kp, "DOGRULA_HATA_LIMIT", 2):
            self._hesap("ilkGiris", 429, tcSon6=self.tc6)
        with patch.object(kp, "DOGRULA_IP_HATA_LIMIT", 3):
            self._hesap("ilkGiris", 429, telefon="5550000002", tcSon6=self.tc6)
        self.assertNotIn(self.hesap_yolu, self.belgeler)
        self.tercihler.assert_not_called()
        kp.takvim_bildirimleri.assert_not_called()

    def test_ilk_giris_tek_kullanim_sure_parola_ve_kadro_bagi(self):
        self._hesap_hazirla()
        token = self._ilk_giris()
        self.assertNotIn(self.hesap_yolu, self.belgeler)
        self._gonder({"token": token, "yil": 2026, "ay": 12, "gunler": [1], "tur": "mazeret"}, 401)
        self._hesap("aktivasyon", 403, telefon=self.tel, tcSon6=self.tc6, kod="00000000", yeniSifre=self.sifre)
        for sifre in ("1" * 7, "1" * 129, " " * 8, True):
            self._hesap("aktivasyon", 400, kurulumToken=token, yeniSifre=sifre)
        istek = {"kurulumToken": token, "yeniSifre": self.sifre}
        bozuk = token[:-1] + ("a" if token[-1] != "a" else "0")
        self._hesap("aktivasyon", 403, **dict(istek, kurulumToken=bozuk))
        for degisiklik in ({"tcSon6Hash": "b" * 64}, {"aktif": False}, {"sicil": "T02"}):
            with patch.dict(self.kadro, degisiklik):
                self._hesap("aktivasyon", 403, **istek)
        with patch.object(kp, "_simdi", return_value=self.simdi + timedelta(minutes=5)):
            self._hesap("aktivasyon", 403, **istek)
        yanit = self._hesap("aktivasyon", **istek)
        belge = self.belgeler[self.hesap_yolu]
        self.assertEqual(yanit["epostaDurumu"], "yok")
        self.assertNotIn("epostaGonderildi", yanit)
        self.assertEqual(yanit["oturumBitis"] - yanit["sunucuZamani"], 1800_000)
        self.assertNotIn("bildirimId", yanit)
        self.assertNotIn("yoneticiKod", belge)
        self.assertGreaterEqual(belge["sifre"]["tekrar"], 600_000)
        self.assertNotIn(self.sifre, str(self.belgeler))
        self._hesap("aktivasyon", 403, **dict(istek, yeniSifre=self.sifre + "."))
        hata = self._hesap("ilkGiris", 403, tcSon6=self.tc6)
        self.assertEqual(hata, self._hesap("ilkGiris", 403, tcSon6="990011"))
        self._hesap("giris", 403, sifre=self.sifre + ".")
        self.assertEqual(self._hesap("giris", sifre=self.sifre)["ad"], "Örnek")

    def test_eskiden_uretilen_aktivasyon_kodu_kaldirilir_bildirimler_korunur(self):
        self._hesap_hazirla()
        eski = {"bag": kp.kadro_bagi(self.kadro), "bildirimId": "c" * 64, "yoneticiUid": self.uid}
        kod = ph._kod_uret(eski, self.pid, "yoneticiKod", self.simdi)
        self.belgeler[self.hesap_yolu] = eski
        self._hesap("kodOlustur", 409, yonetici=self.uid, id=self.pid)
        self._kur()
        hesap = self.belgeler[self.hesap_yolu]
        self.assertEqual(hesap["bildirimId"], "c" * 64)
        self.assertNotIn("yoneticiKod", hesap)
        self.assertNotIn("yoneticiUid", hesap)
        self._hesap("sifirla", 403, kod=kod, yeniSifre=self.sifre)

    def test_eposta_dogrulama_yenileme_ve_kurtarmada_oturum_iptali(self):
        self._hesap_hazirla()
        sonuc = self._kur(self.eposta)
        self.assertTrue(sonuc["epostaGonderildi"])
        self.assertEqual(sonuc["epostaDurumu"], "bekliyor")
        tekrar = self._hesap("giris", sifre=self.sifre)
        self.assertEqual(tekrar["epostaDurumu"], "bekliyor")
        self.assertNotIn("epostaGonderildi", tekrar)
        token = sonuc["token"]
        self.assertEqual(self._hesap("unuttum"), {"ok": True})
        self.assertEqual(self.mail.call_count, 1)
        eski = self.mail.call_args.args[1]
        self._hesap("eposta", 403, token=token, sifre=self.sifre + "?", eposta=self.eposta)
        self._hesap("eposta", 400, token=token, sifre=self.sifre, eposta=self.eposta + "\r\nCc: x@example.org")
        self._hesap("eposta", token=token, sifre=self.sifre, eposta=self.eposta)
        yeni = self.mail.call_args.args[1]
        self.assertEqual(self.mail.call_args.args, (self.eposta, yeni, "dogrula"))
        self._hesap("epostaDogrula", 403, kod=eski, token=token)
        dogrulama = self._hesap("epostaDogrula", kod=yeni, token=token)
        self.assertEqual(dogrulama["epostaDurumu"], "dogrulandi")
        self._hesap("epostaDogrula", 403, kod=yeni, token=token)
        self.assertEqual(self._hesap("unuttum", telefon="5550000001"), {"ok": True})
        self.assertEqual(self.mail.call_count, 2)
        self.assertEqual(self._hesap("unuttum"), {"ok": True})
        reset = self.mail.call_args.args[1]
        self.assertEqual(self.mail.call_args.args, (self.eposta, reset, "sifirla"))
        yeni_sifre = self.sifre + "2"
        self._hesap("sifirla", 403, kod=yeni, yeniSifre=yeni_sifre)
        self.assertEqual(self._hesap("sifirla", kod=reset, yeniSifre=yeni_sifre), {"ok": True})
        self._hesap("sifirla", 403, kod=reset, yeniSifre=yeni_sifre)
        self._hesap("eposta", 401, token=token, sifre=yeni_sifre, eposta=self.eposta)
        self._gonder({"token": token, "yil": 2026, "ay": 12, "gunler": [1], "tur": "mazeret"}, 401)
        self._hesap("giris", 403, sifre=self.sifre)
        self.assertEqual(self._hesap("giris", sifre=yeni_sifre)["epostaDurumu"], "dogrulandi")

    def test_yonetici_sifirlamasi_eski_eposta_bagini_keser(self):
        self._hesap_hazirla()
        token = self._kur(self.eposta)["token"]
        self._hesap("epostaDogrula", token=token, kod=self.mail.call_args.args[1])
        self._hesap("unuttum")
        posta_kodu = self.mail.call_args.args[1]
        admin = self._kod_olustur("sifirla")
        self._hesap("unuttum")
        self.assertEqual(self.mail.call_count, 2)
        self._hesap("sifirla", 403, kod=posta_kodu, yeniSifre=self.sifre)
        self._hesap("sifirla", kod=admin, yeniSifre=self.sifre)
        self._hesap("epostaDogrula", 401, token=token, kod=posta_kodu)
        self.assertEqual(self._hesap("giris", sifre=self.sifre)["epostaDurumu"], "yok")
        self.assertEqual(self.belgeler[self.hesap_yolu]["sonSifirlamaZamani"], self.simdi)
        self.assertNotIn(self.eposta, str(self.belgeler))
        self._hesap("unuttum")
        self.assertEqual(self.mail.call_count, 2)

    def test_telefon_devri_hesabi_kodlari_ve_bildirimleri_ayirir(self):
        self._hesap_hazirla()
        token = self._kur()["token"]
        veri = {"token": token, "yil": 2026, "ay": 12, "gunler": [7], "tur": "mazeret"}
        self.assertFalse(self._gonder(veri)["tekrar"])
        eski = self._kod_olustur("sifirla")
        self.kadro["aktif"] = False
        self._hesap("giris", 403, sifre=self.sifre)
        self._hesap("kodOlustur", 409, id=self.pid, yonetici=self.uid)
        self._gonder(veri, 401)
        self.tc6 = "002345"
        self.kadro.update(aktif=True, ad="Farklı", sicil="T02", tcSon6Hash=kp.tc_son6_hash(self.tel, self.tc6))
        self._hesap("giris", 403, sifre=self.sifre)
        self._hesap("sifirla", 403, kod=eski, yeniSifre=self.sifre)
        yeni = self._kur()
        self.assertEqual(yeni["ad"], "Farklı")
        self.assertNotEqual(self.belgeler[self.hesap_yolu]["bildirimId"], self.pid)
        self._gonder(veri, 401)
        self.assertFalse(self._gonder(dict(veri, token=yeni["token"]))["tekrar"])

    def test_eski_imzali_token_ve_farkli_hesap_surumu_ile_islem_yapilamaz(self):
        self._hesap_hazirla()
        token = self._kur()["token"]
        bitis = int(self.simdi.timestamp()) + 600
        eski_imza = hmac.digest(kp.tuz(), f"{self.pid}|{bitis}".encode(), "sha256").hex()
        eski_token = f"{self.pid}.{bitis}.{eski_imza}"
        veri = {"yil": 2026, "ay": 12, "gunler": [1], "tur": "mazeret"}
        for gecersiz in (eski_token, kp.token_uret(self.pid, "f" * 32)):
            self._gonder(dict(veri, token=gecersiz), 401)
            self._hesap("eposta", 401, token=gecersiz, sifre=self.sifre, eposta=self.eposta)
        with patch.object(kp, "_simdi", return_value=self.simdi + timedelta(minutes=30)):
            self._gonder(dict(veri, token=token), 401)
        with patch.dict(os.environ, {"KADRO_TUZ": "yeni-test-tuzu"}):
            self._gonder(dict(veri, token=token), 401)
            self._hesap("giris", 403, sifre=self.sifre)
        self.mail.assert_not_called()
        self.assertFalse(self._gonder(dict(veri, token=token))["tekrar"])

    def test_posta_kotasi_giris_hata_sayacindan_ayri(self):
        self._hesap_hazirla()
        token = self._kur()["token"]
        with patch.object(kp, "DOGRULA_IP_HATA_LIMIT", 1):
            self._hesap("eposta", token=token, sifre=self.sifre, eposta=self.eposta)
            self._hesap("giris", sifre=self.sifre)
            self._hesap("eposta", 403, token=token, sifre=self.sifre + "?", eposta=self.eposta)
            self._hesap("giris", 429, sifre=self.sifre)
            self._hesap("giris", 429, sifre=self.sifre, telefon="5550000001")

    def test_posta_kapaliyken_kurulum_devam_eder_kod_uretilmez(self):
        self._hesap_hazirla()
        self.hazir.return_value = False
        sonuc = self._kur(self.eposta)
        self.assertFalse(sonuc["postaHazir"])
        self.assertEqual(sonuc["epostaDurumu"], "yok")
        self.assertNotIn("epostaGonderildi", sonuc)
        self._hesap("eposta", 503, token=sonuc["token"], sifre=self.sifre, eposta=self.eposta)
        self._hesap("unuttum", 503)
        self.mail.assert_not_called()
        self.assertNotIn("bekleyenEposta", self.belgeler[self.hesap_yolu])
        self.assertNotIn("dogrulamaKod", self.belgeler[self.hesap_yolu])
        self.hazir.return_value = True
        self.assertTrue(self._hesap("giris", sifre=self.sifre)["postaHazir"])
        self.assertTrue(self._hesap("eposta", token=sonuc["token"], sifre=self.sifre,
                                   eposta=self.eposta)["epostaGonderildi"])

    def test_hiz_siniri_bilinmeyen_hesap_ve_posta_hatasi(self):
        self._hesap_hazirla()
        self.mail.side_effect = TimeoutError("gizli posta hatası")
        self.assertFalse(self._kur(self.eposta)["epostaGonderildi"])
        self.hazir.return_value = False
        for telefon in (self.tel, "5550000001"):
            self.assertNotIn("gizli", str(self._hesap("unuttum", 503, telefon=telefon)))
        with patch.object(kp, "DOGRULA_HATA_LIMIT", 2):
            hata = self._hesap("giris", 403, sifre=self.sifre + "x")
            self.assertEqual(hata, self._hesap("giris", 403, sifre=self.sifre, telefon="5550000001"))
            self._hesap("giris", 403, sifre=self.sifre + "y")
            self._hesap("giris", 429, sifre=self.sifre)

    def test_tanimsiz_ve_kapali_donem_paket_ve_duzeltmede_409(self):
        belgeler, tx = self._islem()
        veri = {"yil": 2028, "ay": 2, "gunler": [29], "tur": "yillik"}
        kapali = dict(veri, yil=2029, ay=3)
        hata = self._gonder({"bildirimler": [veri, kapali]}, 409)
        self.assertEqual(hata["kod"], "DONEM_KAPALI")
        self.assertIn("Lütfen doğrudan yöneticinize başvurun.", hata["error"])
        self.assertEqual(hata["donem"], "2029-03")
        tx.set.assert_not_called()
        ilk = self._gonder(veri)
        tx.set.reset_mock()
        sure = belgeler["mazeret_donemleri/2028-02"]
        for an in [sure["baslangic"] - timedelta(microseconds=1), sure["bitis"]]:
            with patch.object(kp, "_simdi", return_value=an):
                for istek in [veri, dict(veri, duzeltme=ilk, gunler=[1])]:
                    hata = self._gonder({**istek, "sunucuZamani": 0}, 409)
                    self.assertEqual(hata["donem"], "2028-02")
                    self.assertEqual(hata["kod"], "DONEM_KAPALI")
        tx.set.assert_not_called()
        tx.delete.assert_not_called()

    def test_sadece_not_farkli_metin_tekrar_duzeltme_silme_ve_tarih_korumasi(self):
        belgeler, _ = self._islem()
        veri = {"yil": 2026, "ay": 12, "gunler": [], "tur": "mazeret", "not": "Birinci not"}
        ilk = self._gonder(veri)
        self.assertNotIn("not", ilk)
        diger = self._gonder(dict(veri, **{"not": "İkinci not"}))
        self.assertNotEqual(ilk["referans"], diger["referans"])
        self.assertEqual(self._gonder(veri), dict(ilk, tekrar=True))
        self._gonder({"bildirimler": [veri, dict(veri, **{"not": "  Birinci not "})]}, 400)
        belge = lambda: [v for k, v in belgeler.items() if k.startswith("mazeret_bildirimleri/")]
        self.assertCountEqual([b["not"] for b in belge()], ["Birinci not", "İkinci not"])
        self._gonder(dict(veri, duzeltme=diger), 409)
        self._gonder(dict(veri, gunler=[1], duzeltme=ilk), 400)
        self._gonder(dict(veri, duzeltme=dict(ilk, gunler=[1])), 400)
        istek = {**veri, "duzeltme": ilk, "not": "Yeni not"}
        yeni = self._gonder(istek)
        self.assertEqual(self._gonder(istek), dict(yeni, tekrar=True))
        self.assertCountEqual([b["not"] for b in belge()], ["Yeni not", "İkinci not"])
        sil = {**veri, "duzeltme": yeni, "sil": True}
        del sil["not"]
        self.assertTrue(self._gonder(sil)["silindi"])
        self._gonder(sil, 409)
        self.assertEqual([b["not"] for b in belge()], ["İkinci not"])
        self.assertNotIn("not", str([v for k, v in belgeler.items() if k.startswith("mazeret_hareketleri/")]))

    def test_cizelge_sadece_yetkili_yoneticinin_ayina_islenir(self):
        uid = next(iter(main.ADMIN_UIDLER))
        veri = {"cizelge": [{"pid": 1, "gunler": [2]}]}
        with patch.object(main.fb_auth, "verify_id_token", side_effect=lambda token: {"uid": token}), \
                patch("portal_cizelge.uygula", return_value={"ok": True, "adet": 1}) as uygula:
            self._gonder(veri, 401)
            self._gonder(veri, 401, bearer="personel")
            uygula.assert_not_called()
            self.assertEqual(self._gonder(veri, bearer=uid), {"ok": True, "adet": 1})
            uygula.assert_called_once_with(uid, veri)
        with patch.object(main.fb_auth, "verify_id_token", return_value={"uid": uid}):
            self._gonder(veri, 400, bearer=uid)

    def test_cizelge_kimlikleri_kesir_kaybetmez_ve_gecersiz_degerleri_reddeder(self):
        def secim(pid, kayit_pid):
            return {"yil": 2027, "ay": 1, "revizyon": 3, "tur": "temizle",
                    "cizelge": [{"pid": pid, "gunler": [14]}],
                    "kayitlar": [{"pid": kayit_pid, "id": "a" * 32, "tur": "nobetizni",
                                  "referans": "ABC234", "gunler": [14], "durum": "onaylandi"}]}

        for pid, kayit_pid in [(1700000000000.0002, 1700000000000.0002), (7, 7.0), ("007", "007")]:
            with self.subTest(pid=pid):
                *_, secili, kayitlar = pc._girdi(secim(pid, kayit_pid))
                self.assertEqual(secili, {str(pid): {14}})
                self.assertEqual(kayitlar["a" * 32][0], str(pid))
        for pid in (True, False, None, "", " ", [], {}, float("nan"), float("inf"), -float("inf")):
            with self.subTest(pid=pid):
                with self.assertRaises(ValueError):
                    pc._girdi(secim(pid, pid))
                with self.assertRaises(ValueError):
                    pc._girdi(secim(str(pid), pid))
        for degerler in [(1700000000000.0002, 1700000000000.0005), ("007", 7)]:
            with self.assertRaises(ValueError):
                pc._girdi(secim(*degerler))
        cift = secim(7, 7)
        cift["cizelge"].append({"pid": 7.0, "gunler": [15]})
        with self.assertRaises(ValueError):
            pc._girdi(cift)

    def test_takvim_yenilemesi_hesap_kimligi_veya_yeni_token_kabul_etmez(self):
        self._hesap("takvim", 401, token="gecersiz")
        self.db.transaction.assert_not_called()
        self._hesap("takvim", 400, token="gecersiz", bildirimId="diger")
        ozet = {"ok": True, "aylar": [], "sunucuZamani": 123, "bildirimler": []}
        with patch.object(kp, "takvimi_yenile", return_value=ozet) as oku:
            self.assertEqual(self._hesap("takvim", token="oturum"), ozet)
            oku.assert_called_once_with("oturum")

    def test_tek_gun_izne_cevrilir_diger_gunler_ve_not_korunur(self):
        belgeler, _ = self._islem()
        veri = {"yil": 2026, "ay": 12, "gunler": [14, 15, 16], "tur": "mazeret", "not": "Özel"}
        ilk = self._gonder(veri)
        istek = {"yil": 2026, "ay": 12, "gunler": [15], "tur": "nobetizni", "duzeltme": ilk, "tekGun": True}
        for fark in ({"gunler": [13]}, {"gunler": [14, 15]}, {"tur": "mazeret"}, {"sil": True}, {"tekGun": "evet"}):
            self._gonder({**istek, **fark}, 400)
        self._gonder({"bildirimler": [dict(veri, tekGun=True)]}, 400)
        self._gonder(dict(istek, duzeltme=dict(ilk, referans="ABC123")), 409)
        yeni = self._gonder(istek)
        self.assertNotIn("Özel", str(yeni))
        self.assertEqual(yeni["kalan"]["gunler"], [14, 16])
        self.assertEqual(yeni["kalan"]["tur"], "mazeret")
        self.assertEqual(self._gonder(istek), dict(yeni, tekrar=True))
        kayitlar = [b for k, b in belgeler.items() if k.startswith("mazeret_bildirimleri/")]
        self.assertCountEqual([(b["tur"], b["gunler"], b["not"]) for b in kayitlar],
                              [("mazeret", [14, 16], "Özel"), ("nobetizni", [15], "")])
        self.assertEqual(len([k for k in belgeler if k.startswith("mazeret_hareketleri/")]), 3)
        self.assertNotIn("Özel", str([v for k, v in belgeler.items() if k.startswith("mazeret_hareketleri/")]))

    def test_yillik_izin_not_duzeltmesi_gunluk_kotadan_bagimsiz_ve_tekrarlanabilir(self):
        belgeler, tx = self._islem()
        veri = {"yil": 2026, "ay": 12, "gunler": [5], "tur": "yillik", "not": "ilk"}
        ilk = self._gonder(veri)
        for v in belgeler.values():
            if "sayac" in v:
                v["sayac"] = 100
        path = next(k for k in belgeler if k.startswith("mazeret_bildirimleri/"))
        istek = {**veri, "duzeltme": ilk, "not": "yeni"}
        with patch.object(kp, "referans_uret", return_value=ilk["referans"]):
            yeni = self._gonder(istek)
        self.assertNotEqual(ilk["referans"], yeni["referans"])
        self.assertEqual(yeni["durum"], "onaylandi")
        self.assertTrue(yeni["otomatik"])
        self.assertFalse(yeni["tekrar"])
        self.assertNotIn("not", yeni)
        self.assertEqual(belgeler[path]["not"], "yeni")
        tx.set.reset_mock()
        self.assertEqual(self._gonder(istek), {**yeni, "tekrar": True})
        self.assertEqual(self._gonder({**istek, "not": "başka"}, 409)["kod"], "BILDIRIM_DEGISTI")
        self.assertEqual(sorted(v["sayac"] for v in belgeler.values() if "sayac" in v), [1, 100, 100])
        tx.set.assert_not_called()
        tx.delete.assert_not_called()

    def test_duzeltme_dakika_siniri_ayni_istegin_tekrarini_engellemez(self):
        _, tx = self._islem()
        veri = {"yil": 2026, "ay": 12, "gunler": [5], "tur": "mazeret"}
        son = self._gonder(veri)
        for i in range(kp.DUZELTME_DAKIKA_LIMIT):
            istek = {**veri, "duzeltme": son, "not": str(i)}
            son = self._gonder(istek)
            self.assertFalse(son["tekrar"])
        tx.set.reset_mock()
        self.assertEqual(self._gonder(istek), dict(son, tekrar=True))
        tasima = {**veri, "duzeltme": son, "gunler": [6]}
        self._gonder(tasima, 429)
        tx.set.assert_not_called()
        tx.delete.assert_not_called()
        with patch.object(kp, "_simdi", return_value=self.simdi + timedelta(minutes=1)):
            self.assertFalse(self._gonder(tasima)["tekrar"])
        tx.delete.assert_called_once()

    def test_mazeretten_izne_gecis_ve_izin_tarihi_duzeltmesi_otomatik_tersi_yasak(self):
        belgeler, tx = self._islem()
        veri = {"yil": 2026, "ay": 12, "gunler": [4], "tur": "mazeret"}
        ilk = self._gonder({**veri, "not": "özel not"})
        path = next(k for k in belgeler if k.startswith("mazeret_bildirimleri/"))
        belgeler[path].update(durum="onaylandi", islemYapan="a")
        istek = {**veri, "gunler": [10, 8], "tur": "yillik", "duzeltme": dict(ilk, durum="onaylandi")}
        yeni = self._gonder(istek)
        self.assertNotIn(path, belgeler)
        tasinan = next(v for k, v in belgeler.items() if k.startswith("mazeret_bildirimleri/"))
        self.assertNotIn("islemYapan", tasinan)
        self.assertEqual(tasinan["not"], "özel not")
        self.assertEqual(tasinan["gunler"], [8, 10])
        onay = {"tur": "mazeret", "gunler": [4], "referans": ilk["referans"], "otomatik": True}
        self.assertEqual(yeni["durum"], "onaylandi")
        self.assertTrue(yeni["otomatik"])
        self.assertNotIn("oncekiOnay", yeni)
        self.assertNotIn("oncekiOnay", tasinan)
        izin_hareketi = tx.create.call_args.args[1]
        self.assertEqual(izin_hareketi["onceki"], dict(onay, durum="onaylandi"))
        self.assertEqual(izin_hareketi["sonraki"], {
            "tur": "yillik", "gunler": [8, 10], "referans": yeni["referans"],
            "durum": "onaylandi", "otomatik": True,
        })
        self.assertEqual(self._gonder(istek), dict(yeni, tekrar=True))
        for gunler in ([8, 10], [4]):
            hata = self._gonder(dict(veri, gunler=gunler, duzeltme=yeni), 409)
            self.assertIn("yıllık izin", hata["error"])
        self.assertEqual(tx.create.call_count, 2)
        tekrar = self._gonder(dict(veri, tur="yillik", duzeltme=yeni))
        self.assertNotIn("oncekiOnay", tekrar)
        hareket = tx.create.call_args.args[1]
        self.assertEqual(hareket["onceki"], izin_hareketi["sonraki"])
        self.assertNotIn("oncekiTalep", hareket)
        self.assertEqual(hareket["sonraki"]["tur"], "yillik")
        self.assertEqual(hareket["sonraki"]["gunler"], [4])
        self.assertIs(hareket["sonraki"]["otomatik"], True)
        guncel = next(v for k, v in belgeler.items() if k.startswith("mazeret_bildirimleri/"))
        self.assertEqual(guncel["not"], "özel not")
        self.assertEqual(tekrar["durum"], "onaylandi")
        self.assertEqual(tx.delete.call_count, 2)
        self.assertNotIn("oncekiOnay", self._gonder(dict(veri, tur="yillik")))

    def test_baska_kaydin_bekleyen_ve_onceki_onayli_gunleri_korunur(self):
        belgeler, tx = self._islem()
        veri = {"yil": 2026, "ay": 12, "gunler": [5], "tur": "mazeret"}
        ilk = self._gonder(veri)
        path = next(k for k in belgeler if k.startswith("mazeret_bildirimleri/"))
        belgeler[path]["durum"] = "onaylandi"
        yeni = self._gonder(dict(veri, tur="yillik", gunler=[6], duzeltme=dict(ilk, durum="onaylandi")))
        tasinan = next(v for k, v in belgeler.items() if k.startswith("mazeret_bildirimleri/"))
        # Önceki sürümde beklemeye alınmış bir düzeltme, mevcut onayı korur.
        tasinan.pop("otomatik")
        tasinan.update(durum="bekliyor", oncekiOnay={
            "tur": "mazeret", "gunler": [5], "referans": ilk["referans"], "otomatik": True,
        })
        diger = self._gonder(dict(veri, gunler=[8]))
        tx.set.reset_mock()
        tx.delete.reset_mock()
        eski = self._gonder(dict(veri, tur="yillik", gunler=[6]))
        self.assertTrue(eski["tekrar"])
        self.assertEqual(eski["durum"], "bekliyor")
        self.assertNotIn("otomatik", eski)
        for gun in (5, 6):
            cakisan = dict(veri, tur="yillik", gunler=[gun, 7])
            for istek in (cakisan, dict(cakisan, duzeltme=diger),
                          {"bildirimler": [dict(veri, gunler=[9]), cakisan]}):
                hata = self._gonder(istek, 409)
                self.assertEqual(hata["kod"], "BILDIRIM_DEGISTI")
                self.assertIn(f"{gun:02d}.12.2026", hata["error"])
        tasinan["durum"] = "reddedildi"
        self._gonder(veri, 409)
        tx.set.assert_not_called()
        tx.delete.assert_not_called()
        self._gonder(dict(veri, gunler=[6, 7]))
        donus = self._gonder(dict(veri, duzeltme=dict(yeni, durum="reddedildi")))
        self.assertEqual(donus["gunler"], [5])
        self.assertNotIn("oncekiOnay", donus)
        self.assertTrue(donus["otomatik"])
        hareket = tx.create.call_args.args[1]
        self.assertEqual(hareket["onceki"], dict(tasinan["oncekiOnay"], durum="onaylandi"))
        self.assertEqual(hareket["oncekiTalep"]["durum"], "reddedildi")
        self.assertEqual(hareket["oncekiTalep"]["referans"], yeni["referans"])

    def test_eskiden_cakisan_onaylar_tasinamaz_diger_ay_ve_kisi_engellemez(self):
        belgeler, tx = self._islem()
        veri = {"yil": 2026, "ay": 12, "gunler": [5], "tur": "mazeret"}
        ilk = self._gonder(veri)
        kayit = next(v for k, v in belgeler.items() if k.startswith("mazeret_bildirimleri/"))
        kayit["durum"] = "onaylandi"
        eski = "mazeret_bildirimleri/eski"
        belgeler[eski] = dict(kayit, gunler=[4, 5], referans="ABC234")
        tasima = dict(veri, duzeltme=dict(ilk, durum="onaylandi"), gunler=[6])
        tx.set.reset_mock()
        self.assertTrue(self._gonder(veri)["tekrar"])
        self.assertIn("05.12.2026", self._gonder(tasima, 409)["error"])
        tx.set.assert_not_called()
        tx.delete.assert_not_called()
        belgeler[eski]["ay"] = 11
        belgeler[eski + "2"] = dict(kayit, kadroDocId="baskasi", gunler=[5, 6])
        self.assertEqual(self._gonder(tasima)["gunler"], [6])

    def test_otomatik_mazeret_silme_tekrar_gonderme_ve_hareket_gizliligi(self):
        belgeler, tx = self._islem()
        veri = {"yil": 2026, "ay": 12, "gunler": [5], "tur": "mazeret", "not": "özel not"}
        ilk = self._gonder(veri)
        self.assertEqual(ilk["durum"], "onaylandi")
        self.assertTrue(ilk["otomatik"])
        self.assertTrue(self._gonder(veri)["tekrar"])
        sil = dict(veri, duzeltme=ilk, sil=True)
        self._gonder(dict(sil, gunler=[6]), 400)
        self._gonder(dict(sil, sil="true"), 400)
        self._gonder(dict(veri, sil=True), 400)
        self._gonder({"bildirimler": [sil]}, 400)
        self._gonder({"bildirimler": [veri], "sil": True}, 400)
        self._gonder(dict(sil, duzeltme=dict(ilk, durum="bekliyor")), 409)
        self.assertEqual(tx.create.call_count, 1)
        self.assertEqual(self._gonder(sil), {"ok": True, "silindi": True, "referans": ilk["referans"],
                                           "yil": 2026, "ay": 12, "gunler": [5], "tur": "mazeret"})
        self.assertFalse(any(k.startswith("mazeret_bildirimleri/") for k in belgeler))
        self._gonder(sil, 409)
        ikinci = self._gonder(veri)
        self.assertFalse(ikinci["tekrar"])
        self._gonder(sil, 409)
        self.assertTrue(self._gonder(veri)["tekrar"])
        hareketler = [v for k, v in belgeler.items() if k.startswith("mazeret_hareketleri/")]
        self.assertEqual([x["eylem"] for x in hareketler], ["ekle", "sil", "ekle"])
        self.assertEqual(hareketler[0]["sonraki"], hareketler[1]["onceki"])
        self.assertIsNone(hareketler[0]["onceki"])
        self.assertIsNone(hareketler[1]["sonraki"])
        for hareket in hareketler:
            self.assertEqual(hareket["kaynak"], "personel")
            self.assertEqual(set(hareket), {"yil", "ay", "kadroDocId", "bildirimId", "ad", "sicil",
                                            "zaman", "expireAt", "kaynak", "eylem", "onceki", "sonraki"})
            self.assertIn("mazeret_bildirimleri/" + hareket["bildirimId"], belgeler)
            self.assertGreater(hareket["expireAt"], hareket["zaman"])
            self.assertEqual(set(hareket["sonraki"] or hareket["onceki"]),
                             {"tur", "gunler", "referans", "durum", "otomatik"})
            self.assertNotIn("özel not", str(hareket))

    def test_nobet_izni_gun_not_duzeltmesi_izin_turu_ve_cakisma_korumasi(self):
        belgeler, tx = self._islem()
        satir = {"yil": 2026, "ay": 12, "gunler": [3], "tur": "mazeret"}
        ilk = self._gonder(satir)
        izin = dict(satir, tur="nobetizni", gunler=[4, 5])
        yeni = self._gonder(dict(izin, duzeltme=ilk))
        self.assertEqual(yeni["tur"], "nobetizni")
        self.assertEqual(yeni["durum"], "onaylandi")
        self.assertTrue(yeni["otomatik"])
        self.assertEqual(tx.create.call_args.args[1]["onceki"]["tur"], "mazeret")
        duzeltme = {**izin, "gunler": [5, 6], "not": "düzeltme", "duzeltme": yeni}
        guncel = self._gonder(duzeltme)
        self.assertEqual(self._gonder(duzeltme), dict(guncel, tekrar=True))
        kayit = next(v for k, v in belgeler.items() if k.startswith("mazeret_bildirimleri/"))
        self.assertEqual(kayit["not"], "düzeltme")
        self.assertNotIn("not", guncel)
        self.assertEqual(kayit["gunler"], [5, 6])
        yillik = self._gonder(dict(satir, tur="yillik", gunler=[8]))
        tx.set.reset_mock()
        tx.delete.reset_mock()
        for kaynak, tur in ((guncel, "mazeret"), (guncel, "yillik"), (yillik, "nobetizni")):
            hata = self._gonder(dict(satir, gunler=[9], tur=tur, duzeltme=kaynak), 409)
            self.assertIn("yöneticinize", hata["error"])
        for tur in ("mazeret", "yillik", "nobetizni"):
            self.assertIn("05.12.2026", self._gonder(dict(satir, gunler=[5, 7], tur=tur), 409)["error"])
        self.assertIn("08.12.2026", self._gonder(dict(izin, gunler=[8], duzeltme=guncel), 409)["error"])
        tx.set.assert_not_called()
        tx.delete.assert_not_called()

    def test_nobet_izni_yonetici_kapali_donemde_gun_degistirme_ve_silme(self):
        belgeler, tx = self._islem()
        izin = {"yil": 2026, "ay": 12, "gunler": [2], "tur": "nobetizni", "not": "ilk not"}
        ilk = self._gonder(izin)
        del belgeler["mazeret_donemleri/2026-12"]
        path = next(k for k in belgeler if k.startswith("mazeret_bildirimleri/"))
        tasima = dict(izin, duzeltme=ilk, gunler=[3])
        self.assertEqual(self._gonder(tasima, 409)["kod"], "DONEM_KAPALI")
        tasima.update(yoneticiId=path.split("/")[1])
        self._gonder(tasima, 401)
        with patch.object(main, "_admin_mi", return_value=True):
            self._gonder(dict(tasima, tur="yillik"), 400, bearer="admin")
            yeni = self._gonder(tasima, bearer="admin")
            self.assertTrue(yeni["otomatik"])
            self.assertNotIn(path, belgeler)
            hedef = next(k for k in belgeler if k.startswith("mazeret_bildirimleri/"))
            self.assertEqual(belgeler[hedef]["not"], "ilk not")
            sil = dict(tasima, duzeltme=yeni, yoneticiId=hedef.split("/")[1], sil=True)
            self.assertTrue(self._gonder(sil, bearer="admin")["silindi"])
            self.assertNotIn(hedef, belgeler)
        hareket = tx.create.call_args.args[1]
        self.assertEqual(hareket["kaynak"], "yonetici")
        self.assertEqual(hareket["onceki"]["tur"], "nobetizni")
        self.assertIsNone(hareket["sonraki"])

    def test_yillik_izin_personel_acik_donemde_iptal_edebilir(self):
        belgeler, tx = self._islem()
        veri = {"yil": 2026, "ay": 12, "gunler": [2], "tur": "yillik", "not": "özel not"}
        ilk = self._gonder(veri)
        sil = dict(veri, sil=True, duzeltme=ilk)
        sonuc = self._gonder(sil)
        self.assertEqual(sonuc, {"ok": True, "silindi": True, "referans": ilk["referans"],
                                 "yil": 2026, "ay": 12, "gunler": [2], "tur": "yillik"})
        self.assertFalse(any(k.startswith("mazeret_bildirimleri/") for k in belgeler))
        hareketler = [v for k, v in belgeler.items() if k.startswith("mazeret_hareketleri/")]
        self.assertEqual([(h["eylem"], h["kaynak"]) for h in hareketler],
                         [("ekle", "personel"), ("sil", "personel")])
        self.assertEqual(hareketler[1]["onceki"]["tur"], "yillik")
        self.assertIsNone(hareketler[1]["sonraki"])
        tx.delete.assert_called_once()

    def test_nobet_izni_personel_acik_donemde_iptal_edebilir(self):
        belgeler, tx = self._islem()
        veri = {"yil": 2026, "ay": 12, "gunler": [2], "tur": "nobetizni", "not": "özel not"}
        ilk = self._gonder(veri)
        sonuc = self._gonder(dict(veri, sil=True, duzeltme=ilk))
        self.assertEqual(sonuc, {"ok": True, "silindi": True, "referans": ilk["referans"],
                                 "yil": 2026, "ay": 12, "gunler": [2], "tur": "nobetizni"})
        self.assertFalse(any(k.startswith("mazeret_bildirimleri/") for k in belgeler))
        hareketler = [v for k, v in belgeler.items() if k.startswith("mazeret_hareketleri/")]
        self.assertEqual([(h["eylem"], h["kaynak"]) for h in hareketler],
                         [("ekle", "personel"), ("sil", "personel")])
        self.assertEqual(hareketler[1]["onceki"]["tur"], "nobetizni")
        self.assertIsNone(hareketler[1]["sonraki"])
        tx.delete.assert_called_once()

    def test_yillik_izin_otomatik_yalniz_yonetici_kapali_ayda_duzeltebilir_ve_iptal_edebilir(self):
        belgeler, tx = self._islem()
        veri = {"yil": 2026, "ay": 12, "gunler": [2], "tur": "yillik", "not": "özel not"}
        ilk = self._gonder(dict(veri, otomatik=False, durum="bekliyor"))
        self.assertEqual(ilk["durum"], "onaylandi")
        self.assertTrue(ilk["otomatik"])
        path = next(k for k in belgeler if k.startswith("mazeret_bildirimleri/"))
        del belgeler["mazeret_donemleri/2026-12"]
        tasima = dict(veri, duzeltme=ilk, gunler=[3, 5])
        self.assertEqual(self._gonder(tasima, 409)["kod"], "DONEM_KAPALI")
        tasima["yoneticiId"] = path.split("/")[1]
        self._gonder(tasima, 401)
        with patch.object(main, "_admin_mi", return_value=True):
            self._gonder(dict(tasima, sil=True), 400, bearer="admin")
            yeni = self._gonder(tasima, bearer="admin")
            self.assertEqual(yeni["durum"], "onaylandi")
            self.assertTrue(yeni["otomatik"])
            self.assertNotIn(path, belgeler)
            yeni_path = next(k for k in belgeler if k.startswith("mazeret_bildirimleri/"))
            sil = dict(tasima, yoneticiId=yeni_path.split("/")[1], duzeltme=yeni, sil=True)
            self._gonder(dict(sil, duzeltme=dict(yeni, referans=ilk["referans"])), 409, bearer="admin")
            self.assertTrue(self._gonder(sil, bearer="admin")["silindi"])
            self._gonder(sil, 409, bearer="admin")
            self.assertNotIn(yeni_path, belgeler)
        hareketler = [v for k, v in belgeler.items() if k.startswith("mazeret_hareketleri/")]
        self.assertEqual([(h["eylem"], h["kaynak"]) for h in hareketler],
                         [("ekle", "personel"), ("duzelt", "yonetici"), ("sil", "yonetici")])
        self.assertEqual(hareketler[0]["sonraki"], hareketler[1]["onceki"])
        self.assertEqual(hareketler[1]["sonraki"], hareketler[2]["onceki"])
        self.assertEqual(hareketler[2]["onceki"]["tur"], "yillik")
        self.assertNotIn("özel not", str(hareketler))

    def _reddedilen_mazeret(self, gun=3):
        belge = {"yil": 2026, "ay": 12, "gunler": [gun], "tur": "mazeret", "durum": "reddedildi",
                 "referans": "RED123", "kadroDocId": "b" * 64, "ad": "P1", "sicil": "T01", "birim": "Test",
                 "not": "reddedilen özel not", "islemYapan": "yönetici", "olusturma": self.simdi,
                 "expireAt": self.simdi + timedelta(days=30)}
        path = "mazeret_bildirimleri/" + kp.bildirim_imzasi("b" * 64, 2026, 12, [gun], "mazeret")
        sil = {"yil": 2026, "ay": 12, "gunler": [gun], "tur": "mazeret", "sil": True,
               "duzeltme": kp.duzeltme_dogrula(belge, 2026, 12)}
        return path, belge, sil

    def test_ret_sil_acik_ve_kapali_ayda_sahip_ve_yonetici(self):
        belgeler, tx = self._islem()
        for kapali in (False, True):
            if kapali:
                del belgeler["mazeret_donemleri/2026-12"]
            for yonetici in (False, True):
                path, belge, sil = self._reddedilen_mazeret()
                belgeler[path] = belge
                if yonetici:
                    sil["yoneticiId"] = path.split("/")[1]
                with patch.object(main, "_admin_mi", return_value=yonetici):
                    yanit = self._gonder(sil)
                    self._gonder(sil, 409)
                self.assertNotIn(path, belgeler)
                self.assertEqual(yanit, {"ok": True, "silindi": True, "yil": 2026, "ay": 12,
                                         "gunler": [3], "tur": "mazeret", "referans": "RED123"})
                hareket = tx.create.call_args.args[1]
                self.assertEqual(hareket["eylem"], "retSil")
                self.assertEqual(hareket["kaynak"], "yonetici" if yonetici else "personel")
                self.assertEqual(hareket["onceki"], sil["duzeltme"])
                self.assertIsNone(hareket["sonraki"])
                self.assertNotIn("not", hareket["onceki"])

    def test_ret_sil_onceki_onayi_ayni_veya_farkli_belgeye_geri_koyar(self):
        belgeler, tx = self._islem()
        del belgeler["mazeret_donemleri/2026-12"]
        for tur, gunler, ek in [("mazeret", [3], {"otomatik": True}), ("mazeret", [4], {}),
                               ("yillik", [7, 8], {"otomatik": False}), ("nobetizni", [10], {"otomatik": True})]:
            with self.subTest(tur=tur, gunler=gunler):
                path, belge, sil = self._reddedilen_mazeret()
                onay = {"tur": tur, "gunler": gunler, "referans": "ABC234", **ek}
                belge["oncekiOnay"] = dict(onay, notu="içerik")
                belgeler[path] = belge
                hedef = "mazeret_bildirimleri/" + kp.bildirim_imzasi("b" * 64, 2026, 12, gunler, tur)
                if tur == "nobetizni":
                    sil["yoneticiId"] = path.split("/")[1]
                with patch.object(main, "_admin_mi", return_value=True):
                    yanit = self._gonder(sil)
                self.assertEqual(yanit["korunanOnay"], onay)
                self.assertNotIn("not", str(yanit))
                if path != hedef:
                    self.assertNotIn(path, belgeler)
                geri = belgeler.pop(hedef)
                self.assertEqual(geri["durum"], "onaylandi")
                self.assertEqual(geri["kadroDocId"], "b" * 64)
                self.assertEqual(geri["sicil"], "T01")
                self.assertEqual(geri["expireAt"], belge["expireAt"])
                for k, v in onay.items():
                    self.assertEqual(geri[k], v)
                for alan in ("not", "oncekiOnay", "islemYapan", "duzeltmeImzasi"):
                    self.assertNotIn(alan, geri)
                hareket = tx.create.call_args.args[1]
                self.assertEqual(hareket["eylem"], "retSil")
                self.assertEqual(hareket["onceki"], sil["duzeltme"])
                self.assertEqual(hareket["sonraki"], dict(onay, durum="onaylandi"))
                self.assertNotIn("oncekiTalep", hareket)

    def test_ret_sil_bozuk_onceki_onay_ve_dolu_hedefte_islem_yapmaz(self):
        belgeler, tx = self._islem()
        path, belge, sil = self._reddedilen_mazeret()
        belgeler[path] = belge
        onay = {"tur": "yillik", "gunler": [4], "referans": "ABC234"}
        for eksik in (None, {}, dict(onay, tur="rapor"), dict(onay, gunler=[32]), dict(onay, gunler=[4, 4]),
                      dict(onay, otomatik="evet"), dict(onay, ay=11), dict(onay, kadroDocId="c" * 64)):
            belge["oncekiOnay"] = eksik
            self._gonder(sil, 409)
        belge["oncekiOnay"] = onay
        hedef = "mazeret_bildirimleri/" + kp.bildirim_imzasi("b" * 64, 2026, 12, [4], "yillik")
        belgeler[hedef] = dict(belge, tur="yillik", gunler=[4], oncekiOnay=None)
        self._gonder(sil, 409)
        del belgeler[hedef]
        belgeler["mazeret_bildirimleri/diger"] = dict(belge, durum="onaylandi", gunler=[4, 6])
        self._gonder(sil, 409)
        tx.delete.assert_not_called()
        tx.create.assert_not_called()
        tx.set.assert_not_called()

    def test_ret_sil_oturum_sahiplik_durum_ve_referans_dogrulamasi(self):
        belgeler, tx = self._islem()
        del belgeler["mazeret_donemleri/2026-12"]
        path, belge, sil = self._reddedilen_mazeret()
        belgeler[path] = belge
        self._gonder(dict(sil, token=kp.token_uret("b" * 64, "0" * 32)), 401)
        self._gonder(dict(sil, yoneticiId=path.split("/")[1]), 401)
        self._gonder(dict(sil, duzeltme=dict(sil["duzeltme"], referans="ABC777")), 409)
        self._gonder(dict(sil, gunler=[4]), 400)
        self._gonder(dict(sil, sil=False), 409)
        for fark in ({"kadroDocId": "c" * 64}, {"gunler": [1]}, {"durum": "onaylandi"}, {"durum": "bekliyor"}):
            with patch.dict(belge, fark):
                self._gonder(sil, 409)
        for tur in ("yillik", "nobetizni"):
            diger = dict(sil, tur=tur, duzeltme=dict(sil["duzeltme"], tur=tur))
            # İzin türlerinin personel tarafından silinmesi yalnız açık
            # dönemdeki onaylı kayıtlar için geçerlidir. Dönem kapalıysa
            # işlem, kayıt türü geçerli olsa da dönem engeliyle reddedilir.
            self._gonder(diger, 409)
        tx.create.assert_not_called()
        tx.delete.assert_not_called()
        tx.set.assert_not_called()

    def test_eski_izin_onayini_iceren_talebin_turu_degistirilemez_ve_silinemez(self):
        belgeler, tx = self._islem()
        veri = {"yil": 2026, "ay": 12, "gunler": [3], "tur": "mazeret"}
        ilk = self._gonder(veri)
        path = next(k for k in belgeler if k.startswith("mazeret_bildirimleri/"))
        belgeler[path].pop("otomatik")
        belgeler[path].update(durum="bekliyor", oncekiOnay={
            "tur": "yillik", "gunler": [2], "referans": "QWE456",
        })
        sil = dict(veri, duzeltme=dict(ilk, durum="bekliyor"), sil=True)
        self.assertIn("yıllık", self._gonder(sil, 409)["error"])
        with patch.object(main, "_admin_mi", return_value=True):
            self._gonder(dict(sil, yoneticiId=path.split("/")[1]), 409, bearer="admin")
        for durum in ("bekliyor", "reddedildi"):
            belgeler[path]["durum"] = durum
            kaynak = dict(ilk, durum=durum)
            for onceki, hedef in (("nobetizni", "yillik"), ("yillik", "nobetizni")):
                belgeler[path]["oncekiOnay"]["tur"] = onceki
                self._gonder(dict(veri, tur=hedef, duzeltme=kaynak), 409)
                if durum == "bekliyor":
                    self._gonder(dict(veri, duzeltme=kaynak, sil=True), 409)
            for gunler in ([2], [3], [4]):
                hata = self._gonder(dict(veri, gunler=gunler, duzeltme=kaynak), 409)
                self.assertIn("yıllık izin", hata["error"])
        # Reddedilmiş eski talebi yeni bir başvuru gibi göndermek de izni kaldırmamalı.
        self.assertIn("yıllık izin", self._gonder(veri, 409)["error"])
        tx.delete.assert_not_called()
        self.assertEqual(tx.create.call_count, 1)
        yeni = self._gonder(dict(veri, tur="yillik", gunler=[6], duzeltme=kaynak))
        self.assertTrue(yeni["otomatik"])
        self.assertEqual(tx.create.call_args.args[1]["onceki"]["referans"], "QWE456")

    def test_yonetici_kapali_ay_mazereti_icin_firebase_yetkisi_sart(self):
        belgeler, tx = self._islem()
        veri = {"yil": 2026, "ay": 12, "gunler": [4], "tur": "mazeret", "not": "ilk not"}
        ilk = self._gonder(veri)
        del belgeler["mazeret_donemleri/2026-12"]
        path = next(k for k in belgeler if k.startswith("mazeret_bildirimleri/"))
        yonetici_id = path.split("/")[1]
        tasima = dict(veri, duzeltme=ilk, gunler=[8], yoneticiId=yonetici_id, kadroDocId="baskasi", **{"not": "değişmesin"})
        self.assertEqual(self._gonder(dict(veri, duzeltme=ilk, sil=True), 409)["kod"], "DONEM_KAPALI")
        self._gonder(tasima, 401)
        with patch.object(main.fb_auth, "verify_id_token", return_value={"uid": "diger"}) as dogrula:
            self._gonder(tasima, 401, bearer="kullanici")
            dogrula.assert_called_once_with("kullanici")
            dogrula.return_value = {"uid": next(iter(main.ADMIN_UIDLER))}
            for id_ in (None, "/gecersiz/yol", 3):
                self._gonder(dict(tasima, yoneticiId=id_), 400, bearer="yonetici")
            self._gonder(dict(tasima, yoneticiId="c" * 32), 409, bearer="yonetici")
            self._gonder(dict(tasima, tur="yillik"), 400, bearer="yonetici")
            self._gonder(dict(tasima, duzeltme=dict(ilk, tur="yillik")), 400, bearer="yonetici")
            self._gonder(dict(veri, yoneticiId=yonetici_id), 400, bearer="yonetici")
            self._gonder(dict(tasima, duzeltme=dict(ilk, durum="reddedildi")), 409, bearer="yonetici")
            self.assertEqual(tx.create.call_count, 1)
            tasinan = self._gonder(tasima, bearer="yonetici")
            self.assertEqual(tasinan["durum"], "onaylandi")
            self.assertTrue(tasinan["otomatik"])
            self.assertNotIn(path, belgeler)
            yeni_path = next(k for k in belgeler if k.startswith("mazeret_bildirimleri/"))
            self.assertEqual(belgeler[yeni_path]["not"], "ilk not")
            self.assertEqual(belgeler[yeni_path]["kadroDocId"], "b" * 64)
            sil = dict(tasima, duzeltme=tasinan, sil=True, yoneticiId=yeni_path.split("/")[1])
            self.assertTrue(self._gonder(sil, bearer="yonetici")["silindi"])
            self.assertNotIn(yeni_path, belgeler)
            self._gonder(sil, 409, bearer="yonetici")
        hareketler = [v for k, v in belgeler.items() if k.startswith("mazeret_hareketleri/")]
        self.assertEqual([(h["eylem"], h["kaynak"]) for h in hareketler],
                         [("ekle", "personel"), ("duzelt", "yonetici"), ("sil", "yonetici")])
        self.assertEqual(hareketler[1]["onceki"]["gunler"], [4])
        self.assertEqual(hareketler[1]["sonraki"]["gunler"], [8])
        self.assertEqual(hareketler[1]["bildirimId"], hareketler[2]["bildirimId"])
        self.assertEqual(sum(v.get("sayac", 0) for v in belgeler.values()), 2)

    def test_duzeltme_cakisma_ve_kimlik_korumasiyla_tekil(self):
        belgeler, tx = self._islem()
        veri = {"yil": 2026, "ay": 12, "gunler": [7], "tur": "mazeret"}
        ilk = self._gonder(veri)
        self._gonder({**veri, "gunler": [8]})
        tx.set.reset_mock()
        for kaynak, gunler in [(ilk, [8]), (dict(ilk, referans="ABC236"), [9]),
                               (dict(ilk, durum="reddedildi"), [9]), (dict(ilk, gunler=[25]), [9])]:
            self._gonder({**veri, "duzeltme": kaynak, "gunler": gunler}, 409)
        self._gonder({"bildirimler": [dict(veri, duzeltme=ilk)]}, 400)
        self._gonder({"bildirimler": [veri], "duzeltme": ilk}, 400)
        self._gonder({**veri, "duzeltme": dict(ilk, ay=11)}, 400)
        self._gonder({**veri, "duzeltme": dict(ilk, tur="rapor")}, 400)
        path = next(k for k in belgeler if k.startswith("mazeret_bildirimleri/"))
        belgeler[path]["kadroDocId"] = "baskasi"
        self._gonder({**veri, "duzeltme": ilk, "gunler": [9]}, 409)
        self._gonder(veri, 409)
        tx.set.assert_not_called()
        tx.delete.assert_not_called()

    def test_donem_tarihlerini_ve_gecmis_onayini_sadece_izinli_alanlarla_dondurur(self):
        bas, bit = self.simdi, self.simdi + timedelta(hours=2)
        takvim = {"yil": 2027, "ay": 1, "baslangic": bas, "bitis": bit, "admin": "gizli"}
        sorgu = self.db.collection.return_value
        sorgu.where.return_value = sorgu
        sorgu.select.return_value = sorgu
        eski = {"tur": "yillik", "gunler": [2], "referans": "QWE456"}
        satir = {"kadroDocId": "a" * 64, "yil": 2021, "ay": 12, "gunler": [7], "tur": "mazeret",
                 "durum": "reddedildi", "referans": "ABC234", "oncekiOnay": dict(eski, notu="gizli")}
        sorgu.stream.side_effect = [
            [Mock(id="2027-01", to_dict=lambda: takvim), Mock(id="2027-02", to_dict=lambda: takvim)],
            [Mock(to_dict=lambda: satir)],
        ]
        sonuc = self._giris({"id": "a" * 64, "ad": "P1", "birim": ""}).get_json()
        self.assertEqual(sonuc["aylar"], [{"yil": 2027, "ay": 1, "baslangic": int(bas.timestamp() * 1000),
                                           "bitis": int(bit.timestamp() * 1000)}])
        self.assertEqual(sonuc["bildirimler"][0]["oncekiOnay"], eski)
        self.assertNotIn("gizli", str(sonuc))

    def test_tekil_ve_toplu_ayni_bildirimi_ve_kotayi_paylasir(self):
        belgeler, tx = self._islem()
        aylar = self.aylar
        satirlar = [
            {"yil": yil, "ay": ay, "gunler": [5, 3], "tur": tur, "not": "ilk not"}
            for (yil, ay), tur in zip(reversed(aylar), ("mazeret", "yillik", "nobetizni"))
        ]
        ilk = self._gonder({"bildirimler": satirlar})
        self.assertEqual(tx.set.call_count, 5)
        self.assertEqual(self.db.transaction.call_count, 1)
        self.assertTrue(ilk["ok"])
        self.assertEqual([x["ay"] for x in ilk["bildirimler"]], [x["ay"] for x in satirlar])
        self.assertTrue(all(x["gunler"] == [3, 5] and not x["tekrar"] for x in ilk["bildirimler"]))
        self.assertEqual([x["durum"] for x in ilk["bildirimler"]], ["onaylandi"] * 3)
        self.assertEqual([x.get("otomatik") for x in ilk["bildirimler"]], [True] * 3)
        self.assertNotIn("not", ilk["bildirimler"][0])
        self.assertEqual([v["sayac"] for v in belgeler.values() if "sayac" in v], [1, 1])
        tx.set.reset_mock()
        tekil = self._gonder({**satirlar[0], "not": "farklı not"})
        self.assertEqual(tekil, {**ilk["bildirimler"][0], "ok": True, "tekrar": True})
        for v in belgeler.values():
            if "referans" in v:
                self.assertEqual(v["not"], "ilk not")
                self.assertEqual(v["durum"], "onaylandi")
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
        yil, ay = self.aylar[0]
        ilk = {"yil": yil, "ay": ay, "gunler": [1, 2], "tur": "yillik"}
        for paket in [None, {}, [], [ilk] * 94, [ilk, None],
                      [ilk, {**ilk, "gunler": [2, 3], "tur": "mazeret"}],
                      [ilk, {**ilk, "gunler": [2, 3], "tur": "nobetizni"}],
                      [ilk, {**ilk, "yil": -1, "gunler": [5]}],
                      [ilk, {**ilk, "gunler": [3], "tur": "yanlis"}],
                      [ilk, {**ilk, "gunler": [4], "not": "a" * 501}],
                      [ilk, {**ilk, "gunler": [5.1]}]]:
            with self.subTest(paket=paket):
                self._gonder({"bildirimler": paket}, 400)
        self.db.collection.assert_not_called()
        self.db.transaction.assert_not_called()

    def test_personel_tekil_ve_toplu_rapor_gonderemez(self):
        yil, ay = self.aylar[0]
        rapor = {"yil": yil, "ay": ay, "gunler": [2], "tur": "rapor"}
        izin = {**rapor, "gunler": [1], "tur": "yillik"}
        for veri in [rapor, {"bildirimler": [izin, rapor]}]:
            self.assertIn("çizelge sorumlusu", self._gonder(veri, 400)["error"])
        self.db.transaction.assert_not_called()
        self.db.collection.assert_not_called()

    def test_pasif_kadro_yazilmaz(self):
        belgeler, tx = self._islem()
        belgeler["kadro/" + "b" * 64]["aktif"] = False
        yil, ay = self.aylar[0]
        self._gonder({"yil": yil, "ay": ay, "gunler": [1], "tur": "mazeret"}, 401)
        tx.set.assert_not_called()

    def test_reddedilen_tekil_yenilenir(self):
        belgeler, tx = self._islem()
        yil, ay = self.aylar[0]
        satir = {"yil": yil, "ay": ay, "gunler": [2], "tur": "mazeret"}
        self.assertFalse(self._gonder(satir)["tekrar"])
        path = next(k for k in belgeler if k.startswith("mazeret_bildirimleri/"))
        belgeler[path].update(durum="reddedildi", islemYapan="test")
        ikinci = self._gonder({"bildirimler": [satir]})
        self.assertFalse(ikinci["bildirimler"][0]["tekrar"])
        self.assertEqual(ikinci["bildirimler"][0]["durum"], "onaylandi")
        self.assertEqual(belgeler[path]["durum"], "onaylandi")
        self.assertTrue(belgeler[path]["otomatik"])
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
        token = kp.token_uret("b" * 64, "f" * 32)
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

    def test_not_only_bildirim_gun_suz_kabul_edilir(self):
        kayit = kp.bildirimleri_dogrula([{
            "yil": 2027, "ay": 1, "tur": "mazeret", "gunler": [],
            "not": "Sadece bilgi"
        }])[0]
        self.assertEqual(kayit["gunler"], [])
        self.assertTrue(kp._not_sadece_mi(kayit))
        with self.assertRaises(ValueError):
            kp.bildirimleri_dogrula([{"yil": 2027, "ay": 1, "tur": "yillik", "gunler": [],
                                      "not": "İzin hakkında bilgi"}])
        with self.assertRaises(ValueError):
            kp.bildirimleri_dogrula([{"yil": 2027, "ay": 1, "tur": "mazeret", "gunler": []}])


if __name__ == "__main__":
    unittest.main()
