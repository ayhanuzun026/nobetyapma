"""Mazeret portalı testleri — Firebase/OR-Tools gerektirmez.

Çalıştır: python functions/_portal_test.py
Kapsam: normalizasyon, hash/tuz davranışı, token imzası, gönderim dönemleri,
gün doğrulama ve bildirim imzasının idempotentliği.
"""

import os
import sys
from datetime import datetime, timedelta

os.environ.setdefault("KADRO_TUZ", "test-tuzu-1234567890")

import kadro_portal as kp

BASARILI = 0
BASARISIZ = 0


def kontrol(ad, kosul, detay=""):
    global BASARILI, BASARISIZ
    if kosul:
        BASARILI += 1
    else:
        BASARISIZ += 1
        print(f"  BASARISIZ: {ad} {detay}")


def beklenen_hata(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return True
    return False


# ------------------------------------------------------------------
def test_telefon_normalize():
    print("telefon_normalize")
    kontrol("0555 bicimli", kp.telefon_normalize("0555 123 45 67") == "5551234567")
    kontrol("+90 bicimli", kp.telefon_normalize("+90 555 123 45 67") == "5551234567")
    kontrol("90555 bicimli", kp.telefon_normalize("905551234567") == "5551234567")
    kontrol("ham 10 hane", kp.telefon_normalize("5551234567") == "5551234567")
    kontrol("tireli", kp.telefon_normalize("555-123-45-67") == "5551234567")
    kontrol("5 ile baslamayan reddedilir", beklenen_hata(kp.telefon_normalize, "02121234567"))
    kontrol("eksik hane reddedilir", beklenen_hata(kp.telefon_normalize, "555123"))
    kontrol("bos reddedilir", beklenen_hata(kp.telefon_normalize, ""))


def test_tc_son6():
    print("tc_son6_dogrula")
    kontrol("6 hane kabul", kp.tc_son6_dogrula("123456") == "123456")
    kontrol("bosluklu kabul", kp.tc_son6_dogrula("12 34 56") == "123456")
    kontrol("5 hane reddedilir", beklenen_hata(kp.tc_son6_dogrula, "12345"))
    kontrol("7 hane reddedilir", beklenen_hata(kp.tc_son6_dogrula, "1234567"))
    kontrol("harf reddedilir", beklenen_hata(kp.tc_son6_dogrula, "abcdef"))


def test_hash_ve_tuz():
    print("hash / tuz")
    th1 = kp.tel_hash("5551234567")
    th2 = kp.tel_hash("5551234567")
    kontrol("hash deterministik", th1 == th2)
    kontrol("hash 64 hex", len(th1) == 64 and all(c in "0123456789abcdef" for c in th1))
    kontrol("farkli telefon farkli hash", th1 != kp.tel_hash("5559876543"))

    t1 = kp.tc_son6_hash("5551234567", "123456")
    kontrol("TC hash 64 hex", len(t1) == 64)
    kontrol("ayni TC farkli telefonda farkli hash",
            t1 != kp.tc_son6_hash("5559876543", "123456"))
    kontrol("farkli TC ayni telefonda farkli hash",
            t1 != kp.tc_son6_hash("5551234567", "654321"))

    # Tuz degisince hash degismeli (biber calisiyor mu)
    eski = os.environ["KADRO_TUZ"]
    try:
        os.environ["KADRO_TUZ"] = "baska-bir-tuz"
        kontrol("tuz degisince hash degisir", kp.tel_hash("5551234567") != th1)
    finally:
        os.environ["KADRO_TUZ"] = eski

    # Tuz yoksa fail-closed
    try:
        os.environ["KADRO_TUZ"] = ""
        try:
            kp.tel_hash("5551234567")
            kontrol("tuz yokken hata firlatir", False)
        except RuntimeError:
            kontrol("tuz yokken hata firlatir", True)
    finally:
        os.environ["KADRO_TUZ"] = eski

    ip = kp.ip_hash("88.99.11.22")
    kontrol("ip hash 64 hex", len(ip) == 64)
    kontrol("ip hash ham ip icermez", "88.99.11.22" not in ip)
    kontrol("bos ip bos hash", kp.ip_hash("") == "")


def test_token():
    print("token")
    doc_id = kp.tel_hash("5551234567")
    simdi = datetime(2026, 11, 11, 9, 0, tzinfo=kp.TR_TZ)
    surum = "f" * 32
    tok = kp.token_uret(doc_id, surum, simdi)
    kontrol("gecerli token dogrulanir", kp.token_dogrula(tok, simdi) == (doc_id, surum))
    kontrol("eski format reddedilir", kp.token_dogrula(tok.replace("." + surum, ""), simdi) is None)
    kontrol("30 dk icinde gecerli",
            kp.token_dogrula(tok, simdi + timedelta(minutes=29)) == (doc_id, surum))
    kontrol("30 dk sonra gecersiz",
            kp.token_dogrula(tok, simdi + timedelta(minutes=31)) is None)
    kontrol("bozuk imza reddedilir", kp.token_dogrula(tok[:-1] + ("0" if tok[-1] != "0" else "1"), simdi) is None)
    kontrol("farkli doc id reddedilir",
            kp.token_dogrula(tok.replace(doc_id, "a" * 64), simdi) is None)
    kontrol("gecersiz format reddedilir", kp.token_dogrula("abc", simdi) is None)
    kontrol("None reddedilir", kp.token_dogrula(None, simdi) is None)
    kontrol("bos string reddedilir", kp.token_dogrula("", simdi) is None)


def test_donem():
    print("donem_acik_mi / yil_ay_dogrula")
    bas = datetime(2026, 11, 11, tzinfo=kp.TR_TZ)
    bit = bas + timedelta(hours=2)
    donem = {"yil": 2027, "ay": 5, "baslangic": bas, "bitis": bit}
    kontrol("tanimsiz kapali", not kp.donem_acik_mi("2027-05", None, bas))
    kontrol("yanlis belge adi kapali", not kp.donem_acik_mi("2027-06", donem, bas))
    kontrol("saat dilimi gerekli", not kp.donem_acik_mi("2027-05", dict(donem, bitis=bit.replace(tzinfo=None)), bas))
    kontrol("gecersiz tarihler kapali", not kp.donem_acik_mi("2027-05", dict(donem, bitis=bas), bas))
    kontrol("oncesi kapali", not kp.donem_acik_mi("2027-05", donem, bas - timedelta(seconds=1)))
    kontrol("baslangic dahil", kp.donem_acik_mi("2027-05", donem, bas))
    kontrol("bitisten hemen once acik", kp.donem_acik_mi("2027-05", donem, bit - timedelta(microseconds=1)))
    kontrol("bitis haric", not kp.donem_acik_mi("2027-05", donem, bit))
    kontrol("yil donumu dogru", kp.yil_ay_dogrula(2027, 1) == (2027, 1))
    kontrol("gecersiz ay reddedilir", beklenen_hata(kp.yil_ay_dogrula, 2026, 13))
    kontrol("bool yil reddedilir", beklenen_hata(kp.yil_ay_dogrula, True, 11))


def test_gunler():
    print("gunleri_dogrula")
    kontrol("normal liste", kp.gunleri_dogrula([3, 1, 2], 2026, 11) == [1, 2, 3])
    kontrol("tekrarlar tekillestirilir", kp.gunleri_dogrula([5, 5, 6], 2026, 11) == [5, 6])
    kontrol("string gun kabul", kp.gunleri_dogrula(["7", "8"], 2026, 11) == [7, 8])
    kontrol("ay sonu 30 gun (kasim)", beklenen_hata(kp.gunleri_dogrula, [31], 2026, 11))
    kontrol("subat 28 gun (2026)", beklenen_hata(kp.gunleri_dogrula, [29], 2026, 2))
    kontrol("subat 29 gun (2028 artik yil)",
            kp.gunleri_dogrula([29], 2028, 2) == [29])
    kontrol("0. gun reddedilir", beklenen_hata(kp.gunleri_dogrula, [0], 2026, 11))
    kontrol("negatif gun reddedilir", beklenen_hata(kp.gunleri_dogrula, [-3], 2026, 11))
    kontrol("bos liste reddedilir", beklenen_hata(kp.gunleri_dogrula, [], 2026, 11))
    kontrol("liste olmayan reddedilir", beklenen_hata(kp.gunleri_dogrula, "3-7", 2026, 11))
    kontrol("bool reddedilir", beklenen_hata(kp.gunleri_dogrula, [True], 2026, 11))
    kontrol("32 eleman reddedilir",
            beklenen_hata(kp.gunleri_dogrula, list(range(1, 33)), 2026, 12))


def test_tur_ve_not():
    print("tur_dogrula / not_dogrula")
    kontrol("mazeret gecerli", kp.tur_dogrula("mazeret") == "mazeret")
    kontrol("buyuk harf kabul", kp.tur_dogrula("YILLIK") == "yillik")
    kontrol("nobet izni kabul", kp.tur_dogrula("nobetizni") == "nobetizni")
    kontrol("bosluklu kabul", kp.tur_dogrula("  mazeret ") == "mazeret")
    kontrol("rapor portaldan verilmez", beklenen_hata(kp.tur_dogrula, "  RAPOR "))
    kontrol("bilinmeyen tur reddedilir", beklenen_hata(kp.tur_dogrula, "izin"))
    kontrol("egitim portaldan verilmez", beklenen_hata(kp.tur_dogrula, "egitim"))

    kontrol("bos not", kp.not_dogrula(None) == "")
    kontrol("not kirpilir", kp.not_dogrula("  merhaba  ") == "merhaba")
    kontrol("500 karakter kabul", len(kp.not_dogrula("a" * 500)) == 500)
    kontrol("501 karakter reddedilir", beklenen_hata(kp.not_dogrula, "a" * 501))
    kontrol("sozluk not reddedilir", beklenen_hata(kp.not_dogrula, {"a": 1}))


def test_referans_ve_imza():
    print("referans_uret / bildirim_imzasi")
    kodlar = {kp.referans_uret() for _ in range(200)}
    kontrol("6 karakter", all(len(k) == 6 for k in kodlar))
    kontrol("karisik harfler yok", all(not set(k) & set("01OIl") for k in kodlar))
    kontrol("alfabe icinde", all(all(c in kp.REFERANS_ALFABE for c in k) for k in kodlar))
    kontrol("yeterli cesitlilik", len(kodlar) > 150, f"({len(kodlar)} farkli)")

    doc = kp.tel_hash("5551234567")
    i1 = kp.bildirim_imzasi(doc, 2026, 11, [3, 4, 5], "mazeret")
    i2 = kp.bildirim_imzasi(doc, 2026, 11, [3, 4, 5], "mazeret")
    kontrol("ayni bildirim ayni imza (idempotent)", i1 == i2)
    kontrol("gun sirasi onemsiz",
            kp.bildirim_imzasi(doc, 2026, 11, [5, 3, 4], "mazeret") == i1)
    kontrol("tur degisince imza degisir",
            kp.bildirim_imzasi(doc, 2026, 11, [3, 4, 5], "yillik") != i1)
    kontrol("ay degisince imza degisir",
            kp.bildirim_imzasi(doc, 2026, 12, [3, 4, 5], "mazeret") != i1)
    kontrol("gun degisince imza degisir",
            kp.bildirim_imzasi(doc, 2026, 11, [3, 4, 6], "mazeret") != i1)
    kontrol("doc id degisince imza degisir",
            kp.bildirim_imzasi(kp.tel_hash("5559876543"), 2026, 11, [3, 4, 5], "mazeret") != i1)
    kontrol("imza 32 karakter", len(i1) == 32)


def test_normal_ad():
    print("normal_ad")
    kontrol("kucuk harfe cevirir", kp.normal_ad("AYŞE YILMAZ") == "ayse yilmaz")
    kontrol("noktalama silinir", kp.normal_ad("Ayşe N. Yılmaz") == "ayse n yilmaz")
    kontrol("fazla bosluk tekilesir", kp.normal_ad("  ali   veli ") == "ali veli")
    kontrol("bos", kp.normal_ad("") == "")
    kontrol("Turkce i dogru", kp.normal_ad("İSMAİL") == "ismail")


def main():
    test_telefon_normalize()
    test_tc_son6()
    test_hash_ve_tuz()
    test_token()
    test_donem()
    test_gunler()
    test_tur_ve_not()
    test_referans_ve_imza()
    test_normal_ad()

    print(f"\n{BASARILI} basarili, {BASARISIZ} basarisiz")
    if BASARISIZ:
        sys.exit(1)


if __name__ == "__main__":
    main()
