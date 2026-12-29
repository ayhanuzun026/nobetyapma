"""Kapanış raporunun yetkisini, dönem sınırını ve Excel içeriğini doğrular."""

import os
import re
import socket
import sys
import unittest
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from flask import Flask, request
from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))

import kadro_portal as kp
import main
import portal_defter as defter


DONEM = {"yil": 2026, "ay": 10}
KAYITLI = {**DONEM, "kayitliCizelge": True}
SIMDI = datetime(2026, 9, 21, 17, tzinfo=kp.TR_TZ)
KAPALI = {**DONEM, "baslangic": SIMDI - timedelta(days=1), "bitis": SIMDI}
KAYIT = {**DONEM, "kadroDocId": "kadroGizli", "ad": "Ada Örnek", "tur": "mazeret",
         "gunler": [1, 2], "durum": "onaylandi", "not": "GizliNot", "sicil": "SCL007",
         "telefon": "5550000000", "referans": "MZT123", "birim": "GizliBirim"}


def _istek(veri=DONEM, *, token="yonetici", yontem="POST"):
    baslik = {"Authorization": f"Bearer {token}"} if token else {}
    with Flask(__name__).test_request_context("/", method=yontem, json=veri, headers=baslik):
        return main.mazeret_excel.__wrapped__(request)


def _belge(veri):
    return SimpleNamespace(exists=veri is not None, to_dict=lambda: veri)


class DefterApiTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(kp, "_simdi", return_value=SIMDI))
        self.dogrula = self.enterContext(patch.object(
            main.fb_auth, "verify_id_token", return_value={"uid": next(iter(main.ADMIN_UIDLER))}))
        self.client = self.enterContext(patch.object(defter.firestore, "client"))
        self.enterContext(patch.object(defter.firestore, "transactional", lambda fn: fn))
        self.db = self.client.return_value
        self.ayar = self.db.collection.return_value.document.return_value.get
        self.ayar.return_value = _belge(KAPALI)
        self.aylar = self.db.collection.return_value.document.return_value.collection.return_value
        self.cizelge = self.aylar.document.return_value.get
        self.sorgu = self.db.transaction.return_value.get
        self.sorgu.return_value = [_belge(KAYIT)]

    def test_yonetici_dogrulanmadan_veri_okunmaz(self):
        self.assertEqual(_istek(token=None, yontem="OPTIONS").status_code, 204)
        self.assertEqual(_istek(yontem="GET").status_code, 405)
        self.assertEqual(_istek(token=None).status_code, 401)
        self.dogrula.assert_not_called()
        self.dogrula.return_value = {"uid": "personel"}
        self.assertEqual(_istek(token="personel").status_code, 401)
        self.dogrula.assert_called_once_with("personel")
        self.dogrula.side_effect = ValueError("GizliToken")
        with self.assertLogs(main.logger, level="WARNING") as kayitlar:
            yanit = _istek(token="gecersiz")
        self.assertNotIn("GizliToken", "".join(kayitlar.output))
        self.assertEqual(yanit.status_code, 401)
        self.assertNotIn(b"GizliToken", yanit.data)
        self.client.assert_not_called()

    def test_istemci_kisi_veya_gun_listesi_gonderemez(self):
        for veri in ([], {}, dict(DONEM, ay=True), dict(DONEM, ay=13), dict(DONEM, yil=1999),
                     dict(DONEM, yil=2201), dict(DONEM, satirlar=[KAYIT]), dict(DONEM, gunler=[1])):
            with self.subTest(veri=veri):
                self.assertEqual(_istek(veri).status_code, 400)
        self.client.assert_not_called()

    def test_acik_planli_veya_hatali_donemde_bildirimler_okunmaz(self):
        gelecek = SIMDI + timedelta(days=1)
        for ayar in (dict(KAPALI, bitis=gelecek),
                     dict(KAPALI, baslangic=gelecek, bitis=gelecek + timedelta(days=1)),
                     dict(KAPALI, baslangic=SIMDI), dict(KAPALI, ay=11), DONEM):
            with self.subTest(ayar=ayar):
                self.ayar.return_value = _belge(ayar)
                yanit = _istek()
                self.assertEqual(yanit.status_code, 409)
                self.assertIn("no-store", yanit.headers["Cache-Control"])
                self.assertNotIn("Content-Disposition", yanit.headers)
        self.sorgu.assert_not_called()

    def test_kapanis_aninda_ve_erken_kapatmada_yalniz_etkin_gunler_indirilir(self):
        self.sorgu.return_value = [_belge(b) for b in (
            KAYIT,
            dict(KAYIT, gunler=[2, 4], oncekiOnay={"tur": "yillik", "gunler": [8]}),
            dict(KAYIT, durum="bekliyor", gunler=[10], oncekiOnay={"tur": "yillik", "gunler": [3]}),
            dict(KAYIT, durum="reddedildi", gunler=[11], oncekiOnay={"tur": "mazeret", "gunler": [5]}),
            dict(KAYIT, tur="nobetizni", gunler=[6, 7], otomatik=True),
            dict(KAYIT, durum="bekliyor", gunler=[12], oncekiOnay={"tur": "nobetizni", "gunler": [8]}),
            dict(KAYIT, durum="reddedildi", tur="nobetizni", gunler=[9]),
            dict(KAYIT, kadroDocId="diger", ad="Onaysiz", durum="bekliyor"),
            dict(KAYIT, kadroDocId="diger", ad="Reddedilen", durum="reddedildi"),
        )]
        for ayar in (KAPALI, None):
            with self.subTest(ayar=ayar):
                self.ayar.return_value = _belge(ayar)
                yanit = _istek()
                self.assertEqual(yanit.status_code, 200)
                self.assertEqual(yanit.mimetype, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                self.assertEqual(yanit.headers["Content-Disposition"], 'attachment; filename="Mazeret_2026_10.xlsx"')
                self.assertEqual(yanit.headers["Cache-Control"], "private, no-store")
                self.assertEqual(yanit.headers["X-Content-Type-Options"], "nosniff")
                wb = load_workbook(BytesIO(yanit.data))
                self.assertEqual([ws.title for ws in wb.worksheets], ["Mazeret defteri", "Personel notları"])
                ws = wb.active
                self.assertEqual([c.value for c in ws[6][:32]],
                                 ["Ada Örnek", "MZ", "MZ", "Yİ", "MZ", "MZ", "Nİ", "Nİ", "Nİ"] + [None] * 23)
                self.assertEqual(ws["A7"].value, "MZ toplamı")
                not_ws = wb["Personel notları"]
                self.assertEqual(not_ws["A5"].value, "Ada Örnek")
                self.assertEqual(not_ws["F5"].value, "GizliNot")
                with ZipFile(BytesIO(yanit.data)) as z:
                    icerik = b"".join(z.read(k) for k in z.namelist())
                for alan in ("kadroDocId", "sicil", "telefon", "birim"):
                    self.assertNotIn(KAYIT[alan].encode(), icerik)
                self.assertIn(KAYIT["not"].encode(), icerik)
                self.assertIn(KAYIT["referans"].encode(), icerik)
        self.db.transaction.assert_called_with(read_only=True)
        self.ayar.assert_called_with(transaction=self.db.transaction.return_value)

    def test_ayni_adli_farkli_kisiler_birlesmez(self):
        sonuc = defter._satirlar([_belge(KAYIT), _belge(dict(KAYIT, kadroDocId="ikinci", gunler=[3]))],
                                 **DONEM)
        self.assertCountEqual(sonuc, [
            {"ad": "Ada Örnek", "mazeret": [1, 2], "yillik": [], "nobetizni": []},
            {"ad": "Ada Örnek", "mazeret": [3], "yillik": [], "nobetizni": []},
        ])

    def test_hatali_kayitta_ve_kesintide_kismi_dosya_veya_ozel_veri_donmez(self):
        for veri in (dict(KAYIT, gunler=[32]), dict(KAYIT, ay=11), dict(KAYIT, ad=" "),
                     dict(KAYIT, kadroDocId=""), dict(KAYIT, tur="yillik"), dict(KAYIT, tur="nobetizni")):
            with self.subTest(veri=veri):
                self.sorgu.return_value = [_belge(KAYIT), _belge(veri)]
                yanit = _istek()
                self.assertEqual(yanit.status_code, 409)
                self.assertNotIn("Content-Disposition", yanit.headers)
                self.assertNotIn("Ada", yanit.get_json()["error"])
        self.sorgu.side_effect = RuntimeError("GizliNot")
        with self.assertLogs(main.logger, level="ERROR") as kayitlar:
            yanit = _istek()
        self.assertNotIn("GizliNot", "".join(kayitlar.output))
        self.assertEqual(yanit.status_code, 503)
        self.assertNotIn(b"GizliNot", yanit.data)

    def test_not_only_kayit_takvim_satirina_girmez_not_sayfasina_girer(self):
        not_only = {**KAYIT, "gunler": [], "not": "Yalnızca bilgi"}
        satirlar, notlar = defter._rapor_satirlari([_belge(not_only)], **DONEM)
        self.assertEqual(satirlar, [])
        self.assertEqual(notlar[0]["gunler"], [])
        self.assertEqual(notlar[0]["not"], "Yalnızca bilgi")
        self.sorgu.return_value = [_belge(not_only)]
        ws = load_workbook(BytesIO(_istek().data))["Personel notları"]
        self.assertEqual([ws["B5"].value, ws["C5"].value], ["Personel notu", "Gün seçilmedi"])
        for bozuk in (dict(not_only, gunler=None), dict(not_only, tur="nobetizni"),
                      dict(not_only, gunler=[32]), dict(not_only, **{"not": " "})):
            self.sorgu.return_value = [_belge(bozuk)]
            self.assertEqual(_istek().status_code, 409)

    def test_yonetici_panelindeki_manuel_satirlar_excelde_kullanilir(self):
        veri = {**DONEM, "manuel": {**DONEM, "satirlar": [
            {"ad": "Elle Girilen", "mazeret": [3], "yillik": [], "nobetizni": []},
            {"ad": "Ada Ornek", "yillik": [4], "nobetizni": [5]},
            {"ad": "Boş satır"},
        ]}}
        yanit = _istek(veri)
        self.assertEqual(yanit.status_code, 200)
        wb = load_workbook(BytesIO(yanit.data))
        ws = wb.active
        self.assertEqual([c.value for c in ws[6][:6]], ["Ada Örnek", "MZ", "MZ", None, "Yİ", "Nİ"])
        self.assertEqual(ws["A7"].value, "Elle Girilen")
        self.assertEqual(ws["D7"].value, "MZ")
        self.assertEqual(ws["A8"].value, "MZ toplamı")
        self.assertEqual(wb["Personel notları"]["F5"].value, "GizliNot")

    def test_manuel_bosken_ve_ayni_isimli_kisilerde_kayit_kaybolmaz(self):
        self.sorgu.return_value = [_belge(KAYIT), _belge(dict(KAYIT, kadroDocId="diger", sicil="SCL008", gunler=[7]))]
        for manuel in ([], [{"ad":"Ada Örnek", "sicil":"SCL008", "nobetizni":[5]}]):
            yanit = _istek({**DONEM, "manuel": {**DONEM, "satirlar": manuel}})
            self.assertEqual(yanit.status_code, 200)
            ws = load_workbook(BytesIO(yanit.data)).active
            self.assertEqual(ws["A6"].value, ws["A7"].value)
            self.assertEqual(ws["B6"].value, "MZ")
            self.assertIsNone(ws["F6"].value)
            self.assertEqual(ws["H7"].value, "MZ")
            self.assertEqual(ws["F7"].value, "Nİ" if manuel else None)
            with ZipFile(BytesIO(yanit.data)) as z:
                self.assertNotIn(b"SCL008", b"".join(z.read(k) for k in z.namelist()))

    def test_manuel_yanlis_donem_ve_cakisan_gun_dosyayi_durdurur(self):
        for manuel in (None, [], {**DONEM, "ay":9, "satirlar":[]},
                       {**DONEM, "satirlar":[{"ad":"Ada Örnek", "yillik":[2]}]},
                       {**DONEM, "satirlar":[{"ad":"Yeni", "yillik":[3], "mazeret":[3]}]},
                       {**DONEM, "satirlar":[{"ad":"Yeni", "nobetizni":[32]}]},
                       {**DONEM, "satirlar":[{"ad":"Yeni", "telefon":"gizli"}]}):
            with self.subTest(manuel=manuel):
                self.assertEqual(_istek({**DONEM, "manuel":manuel}).status_code, 409)

    def test_kayitli_cizelge_ile_manuel_veri_veya_kullanici_secilemez(self):
        for veri in (dict(KAYITLI, manuel={**DONEM, "satirlar": []}), dict(KAYITLI, uid="diger"),
                     dict(DONEM, kayitliCizelge=False), dict(DONEM, kayitliCizelge=1)):
            with self.subTest(veri=veri):
                self.assertEqual(_istek(veri).status_code, 400)
        self.client.assert_not_called()

    def test_kayitli_cizelge_yoksa_portal_kullanilir_yanlis_ay_reddedilir(self):
        for veri in (None, {"ayarlar": DONEM, "personelListesi": []}):
            self.cizelge.return_value = _belge(veri)
            yanit = _istek(KAYITLI)
            self.assertEqual(yanit.status_code, 200)
            ws = load_workbook(BytesIO(yanit.data)).active
            self.assertEqual([c.value for c in ws[6][:3]], ["Ada Örnek", "MZ", "MZ"])
        self.cizelge.return_value = _belge({"ayarlar": dict(DONEM, ay=9), "personelListesi": []})
        self.assertEqual(_istek(KAYITLI).status_code, 409)

    def test_kayitli_cizelgede_eski_iz_silineni_geri_getirmez_yeni_onayi_gizlemez(self):
        self.cizelge.return_value = _belge({
            "ayarlar": DONEM,
            "personelListesi": [{"id": 1, "ad": KAYIT["ad"], "mazeretler": [1, 3]}],
            "portalIzleri": [{"pid": 1, "ref": "ESK123", "gunler": [1, 2]}],
        })
        self.sorgu.return_value = [_belge(dict(KAYIT, gunler=[2, 4]))]
        yanit = _istek(KAYITLI)
        self.assertEqual(yanit.status_code, 200)
        ws = load_workbook(BytesIO(yanit.data)).active
        self.assertEqual([c.value for c in ws[6][:5]], ["Ada Örnek", None, "MZ", "MZ", "MZ"])
        self.db.collection.assert_any_call("users")
        self.db.collection.return_value.document.assert_any_call(self.dogrula.return_value["uid"])
        self.db.collection.return_value.document.return_value.collection.assert_called_once_with("months")
        self.aylar.document.assert_called_once_with("2026_10")
        self.db.transaction.assert_called_once_with(read_only=True)
        self.assertIs(self.cizelge.call_args.kwargs["transaction"], self.db.transaction.return_value)

    def test_kayitli_cizelgede_silinen_degistirilen_ve_eslesmeyen_gunler_icin_secim(self):
        self.cizelge.return_value = _belge({
            "ayarlar": DONEM,
            "personelListesi": [{"id": 1, "ad": KAYIT["ad"], "yillikIzinler": [2, 3]}],
            "portalIzleri": [{"pid": 1, "ref": KAYIT["referans"], "gunler": [1, 2]}],
        })
        diger = dict(KAYIT, kadroDocId="diger", ad="Bora Örnek", sicil="SCL008",
                     tur="nobetizni", gunler=[4], referans="NOB456")
        for kayit in (dict(KAYIT, gunler=[1]), dict(KAYIT, gunler=[2]), diger):
            with self.subTest(gun=kayit["gunler"]):
                self.sorgu.return_value = [_belge(kayit)]
                uyari = _istek(KAYITLI)
                self.assertEqual(uyari.status_code, 409)
                self.assertEqual(uyari.get_json()["kod"], "DEFTER_TUR_FARKI")
        self.sorgu.return_value = [_belge(KAYIT), _belge(diger)]
        for secim in ("cizelge", "portal"):
            with self.subTest(secim=secim):
                yanit = _istek(dict(KAYITLI, cakismaOnceligi=secim))
                self.assertEqual(yanit.status_code, 200)
                wb = load_workbook(BytesIO(yanit.data))
                portal = secim == "portal"
                gunler = ["MZ", "MZ"] if portal else [None, "Yİ"]
                self.assertEqual([c.value for c in wb.active[6][:4]], ["Ada Örnek", *gunler, "Yİ"])
                self.assertEqual(wb.active["A7"].value, "Bora Örnek" if portal else "MZ toplamı")
                if portal:
                    self.assertEqual(wb.active["E7"].value, "Nİ")
                self.assertCountEqual(wb["Çakışan günler"].iter_rows(min_row=5, values_only=True), [
                    ("Ada Örnek", "01.10.2026", "MZ", "Boş", "MZ" if portal else "Boş"),
                    ("Ada Örnek", "02.10.2026", "MZ", "Yİ", "MZ" if portal else "Yİ"),
                    ("Bora Örnek", "04.10.2026", "Nİ", "Eşleşmedi", "Nİ" if portal else "Alınmadı"),
                ])

    def test_kaynaklar_farkliysa_yonetici_secimi_yalniz_exceli_etkiler(self):
        # Aynı gün aynı işaret (1), farklı işaretler (2, 3, 4), yalnız
        # çizelgede (5) ve yalnız portalda (6) olan günler.
        self.sorgu.return_value = [_belge(b) for b in (
            KAYIT, dict(KAYIT, tur="nobetizni", gunler=[4, 6]),
            dict(KAYIT, durum="bekliyor", gunler=[7], oncekiOnay={"tur": "yillik", "gunler": [3]}),
        )]
        veri = {**DONEM, "manuel": {**DONEM, "satirlar": [
            {"ad": "Ada Ornek", "mazeret": [1, 4], "yillik": [2, 5], "nobetizni": [3]},
        ]}}
        uyari = _istek(veri)
        self.assertEqual(uyari.status_code, 409)
        self.assertEqual(uyari.get_json()["kod"], "DEFTER_TUR_FARKI")
        self.assertIn("3", uyari.get_json()["error"])
        self.assertNotIn("Content-Disposition", uyari.headers)
        for alan in ("ad", "sicil", "not", "kadroDocId"):
            self.assertNotIn(KAYIT[alan], str(uyari.get_json()))

        for secim, beklenen in (("cizelge", ["Yİ", "Nİ", "MZ"]), ("portal", ["MZ", "Yİ", "Nİ"])):
            with self.subTest(secim=secim):
                yanit = _istek({**veri, "cakismaOnceligi": secim})
                self.assertEqual(yanit.status_code, 200)
                wb = load_workbook(BytesIO(yanit.data))
                self.assertEqual(wb.sheetnames, ["Mazeret defteri", "Personel notları", "Çakışan günler"])
                self.assertEqual([c.value for c in wb.active[6][:8]],
                                 ["Ada Örnek", "MZ", *beklenen, "Yİ", "Nİ", None])
                self.assertEqual(wb["Personel notları"]["F5"].value, KAYIT["not"])
                fark = wb["Çakışan günler"]
                self.assertEqual(list(fark.iter_rows(min_row=5, values_only=True)), [
                    ("Ada Örnek", "02.10.2026", "MZ", "Yİ", beklenen[0]),
                    ("Ada Örnek", "03.10.2026", "Yİ", "Nİ", beklenen[1]),
                    ("Ada Örnek", "04.10.2026", "Nİ", "MZ", beklenen[2]),
                ])
                with ZipFile(BytesIO(yanit.data)) as z:
                    icerik = b"".join(z.read(k) for k in z.namelist())
                for alan in ("sicil", "telefon", "kadroDocId", "birim"):
                    self.assertNotIn(KAYIT[alan].encode(), icerik)
        self.db.transaction.assert_called_with(read_only=True)

    def test_kaynak_secimi_kendi_icinde_celisen_kaydi_veya_acik_defteri_atlamaz(self):
        satir = {"ad": "Ada Örnek", "nobetizni": [1]}
        veri = {**DONEM, "manuel": {**DONEM, "satirlar": [satir]}}
        for gecersiz in ("", "diger", None, True, []):
            self.assertEqual(_istek({**veri, "cakismaOnceligi": gecersiz}).status_code, 400)
        self.client.assert_not_called()
        for secim in ("portal", "cizelge"):
            for belgeler, ek, ayar in (
                    ([KAYIT, dict(KAYIT, tur="yillik")], satir, KAPALI),
                    ([KAYIT], dict(satir, yillik=[1]), KAPALI),
                    ([KAYIT], satir, dict(KAPALI, bitis=SIMDI + timedelta(hours=1)))):
                with self.subTest(secim=secim, ek=ek, ayar=ayar):
                    self.sorgu.return_value = list(map(_belge, belgeler))
                    self.ayar.return_value = _belge(ayar)
                    yanit = _istek({**DONEM, "manuel": {**DONEM, "satirlar": [ek]},
                                    "cakismaOnceligi": secim})
                    self.assertEqual(yanit.status_code, 409)
                    self.assertNotEqual(yanit.get_json().get("kod"), "DEFTER_TUR_FARKI")
                    self.assertNotIn("Content-Disposition", yanit.headers)


class DefterEmulatorTest(unittest.TestCase):
    def test_kapanis_sorgusu_yalniz_secilen_ayin_guncel_belgelerini_okur(self):
        host = re.fullmatch(r"(localhost|127\.0\.0\.1):([0-9]{1,5})",
                            os.environ.get("FIRESTORE_EMULATOR_HOST", ""))
        proje = "demo-nobetyap"
        if not host or not 1 <= int(host[2]) <= 65535 or any(
                os.environ.get(k, proje) != proje for k in ("GCLOUD_PROJECT", "GOOGLE_CLOUD_PROJECT")):
            self.skipTest("Yerel demo-nobetyap Firestore emülatörü gerekli.")
        try:
            with socket.create_connection((host[1], int(host[2])), timeout=2):
                pass
        except OSError:
            self.skipTest("Yerel Firestore emülatörü çalışmıyor.")
        from google.auth.credentials import AnonymousCredentials
        from google.cloud import firestore

        client = firestore.Client(project=proje, credentials=AnonymousCredentials())
        self.addCleanup(client.close)
        alan = client.collection("portal_tests").document(uuid4().hex)
        db = SimpleNamespace(collection=alan.collection, transaction=client.transaction)
        self.enterContext(patch.object(defter.firestore, "client", return_value=db))
        self.enterContext(patch.object(kp, "_simdi", return_value=SIMDI))
        self.enterContext(patch.object(main.fb_auth, "verify_id_token",
                                       return_value={"uid": next(iter(main.ADMIN_UIDLER))}))
        ayar = alan.collection("mazeret_donemleri").document("2026-10")
        self.addCleanup(ayar.delete)
        ayar.set(dict(KAPALI, bitis=SIMDI + timedelta(hours=1)))
        for ad, kayit in (
            ("aktif", KAYIT),
            ("nobet-izni", dict(KAYIT, tur="nobetizni", gunler=[5])),
            ("degisiklik", dict(KAYIT, durum="bekliyor", gunler=[7],
                                 oncekiOnay={"tur": "yillik", "gunler": [4]})),
            ("baska-ay", dict(KAYIT, ay=11, gunler=[8])),
            ("baska-yil", dict(KAYIT, yil=2025, gunler=[9])),
        ):
            ref = alan.collection("mazeret_bildirimleri").document(ad)
            self.addCleanup(ref.delete)
            ref.set(kayit)
        self.assertEqual(_istek().status_code, 409)
        ayar.set(KAPALI)
        self.assertEqual(defter.kapanis_satirlari(**DONEM),
                         [{"ad": "Ada Örnek", "mazeret": [1, 2], "yillik": [4], "nobetizni": [5]}])
        # İkinci indirme aynı ayın yeni kaydını okumalı. İzlenmeyen günler
        # ile bekleyen düzeltmenin önceki onayı da korunmalı.
        ay = alan.collection("users").document(next(iter(main.ADMIN_UIDLER))).collection("months").document("2026_10")
        self.addCleanup(ay.delete)
        ay.set({"ayarlar": DONEM, "personelListesi": [{"id": 7.25, "ad": "Ada Ornek", "mazeretler": [1, 2, 6]}],
                "portalIzleri": [{"pid": "7.25", "ref": KAYIT["referans"], "gunler": [1, 2]}]})
        self.assertEqual(load_workbook(BytesIO(_istek(KAYITLI).data)).active["G6"].value, "MZ")
        ay.update({"personelListesi": [{"id": 7.25, "ad": "Ada Ornek", "mazeretler": [2, 8]}]})
        self.assertEqual(_istek(KAYITLI).get_json()["kod"], "DEFTER_TUR_FARKI")
        yanit = _istek(dict(KAYITLI, cakismaOnceligi="cizelge"))
        ws = load_workbook(BytesIO(yanit.data)).active
        self.assertEqual([c.value for c in ws[6][:9]], ["Ada Örnek", None, "MZ", None, "Yİ", "Nİ", None, None, "MZ"])
        ayar.delete()
        alan.collection("mazeret_bildirimleri").document("aktif").delete()
        yanit = _istek()
        self.assertEqual(yanit.status_code, 200)
        ws = load_workbook(BytesIO(yanit.data)).active
        self.assertEqual([c.value for c in ws[6][:32]], ["Ada Örnek", None, None, None, "Yİ", "Nİ"] + [None] * 26)


if __name__ == "__main__":
    unittest.main()
