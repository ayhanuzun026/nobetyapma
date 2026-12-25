"""
Mazeret Portalı — personelin kendi mazeret/izin bildirimini girmesi.

Personel girişini portal_hesap doğrular. TC son 6 yalnızca ilk hesap
kurulumunda telefon numarasıyla birlikte kullanılır.

    kadro/{telHash}  ->  { ad, sicil, birim, aktif, tcSon6Hash }

    telHash    = sha256(TUZ + normalize(telefon))
    tcSon6Hash = sha256(TUZ + normalize(telefon) + "|" + tcSon6)

TUZ (biber) yalnız sunucu ortamında (KADRO_TUZ) ve yerel hazırlama script'inde
bulunur. Biber olmadan TC son 6 hane 10^6 olasılık olduğu için saniyeler içinde
taranabilir; bu yüzden TUZ tanımlı değilse endpoint FAIL-CLOSED davranır.

Bu modül OR-Tools içe aktarmaz (soğuk başlatma maliyeti) ve Firestore'u yalnız
çağrı anında tembel yükler — böylece testler Firebase gerektirmez.
"""

import calendar
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

# Türkiye 2016'dan beri kalıcı UTC+3 (yaz saati uygulaması yok).
TR_TZ = timezone(timedelta(hours=3))

TOKEN_TTL_DK = 30
MAX_NOT_UZUNLUK = 500
MAX_GUN_SAYISI = 31
REFERANS_ALFABE = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
IZIN_TURLERI = {"yillik": "yıllık izin", "nobetizni": "nöbet izni"}
GECERLI_TURLER = ("mazeret", *IZIN_TURLERI)
BILDIRIM_DURUMLARI = ("bekliyor", "onaylandi", "reddedildi")
MAX_BILDIRIM_SAYISI = 93
BILDIRIM_TTL_GUN = 400       # Firestore TTL alanı

# firestore.rules içindeki isAdmin() listesiyle aynı tutulmalıdır.
ADMIN_UIDLER = frozenset({"TJg6pfV9NdU4exBfRrqeaYRWigC3"})
_DONEM_ALANLARI = ["yil", "ay", "baslangic", "bitis", "guncelleyen"]
_GUN_ALANLARI = {"mazeret": "mazeretler", "yillik": "yillikIzinler", "nobetizni": "nobetIzinleri"}

# Hız sınırları. Doğrulamada yalnız BAŞARISIZ denemeler sayılır (kendi şifresini
# yanlış hatırlayan kişi kilitlenmesin). Yeni bildirim içeren her paket bir hak tüketir.
DOGRULA_HATA_LIMIT = 6       # telefon başına / saat
DOGRULA_IP_HATA_LIMIT = 20   # IP başına / saat
BILDIR_TELEFON_LIMIT = 5     # kişi başına / Türkiye takvim günü
BILDIR_IP_LIMIT = 10         # IP başına / saat
DUZELTME_DAKIKA_LIMIT = 12   # düzeltmeler için kişi başına / dakika


# ------------------------------------------------------------------
# TUZ (biber) — ortam değişkeninden, fail-closed
# ------------------------------------------------------------------

def tuz() -> bytes:
    """Sunucu tarafı biber. Tanımlı değilse hata — sessizce tuzsuz çalışmaz."""
    deger = os.environ.get("KADRO_TUZ", "").strip()
    if not deger:
        raise RuntimeError(
            "KADRO_TUZ tanımlı değil. Mazeret portalı tuzsuz çalıştırılamaz: "
            "TC son 6 hane yalnız 10^6 olasılık olduğu için tuzsuz hash "
            "saniyeler içinde geri çevrilebilir."
        )
    return deger.encode("utf-8")


# ------------------------------------------------------------------
# Normalizasyon ve hash
# ------------------------------------------------------------------

def telefon_normalize(ham) -> str:
    """0555 123 45 67 / +90 555 123 45 67 / 5551234567 -> '5551234567'."""
    rakamlar = re.sub(r"\D", "", str(ham if ham is not None else ""))
    if len(rakamlar) == 12 and rakamlar.startswith("90"):
        rakamlar = rakamlar[2:]
    elif len(rakamlar) == 11 and rakamlar.startswith("0"):
        rakamlar = rakamlar[1:]
    if len(rakamlar) != 10 or not rakamlar.startswith("5"):
        raise ValueError(
            "Telefon numarası 10 haneli olmalı ve 5 ile başlamalı (ör. 05XX XXX XX XX)."
        )
    return rakamlar


def tc_son6_dogrula(ham) -> str:
    """TC kimlik numarasının son 6 hanesi — tam olarak 6 rakam."""
    rakamlar = re.sub(r"\D", "", str(ham if ham is not None else ""))
    if len(rakamlar) != 6:
        raise ValueError("TC kimlik numaranızın SON 6 hanesini girin.")
    return rakamlar


def tel_hash(telefon: str) -> str:
    return hashlib.sha256(tuz() + telefon.encode("utf-8")).hexdigest()


def tc_son6_hash(telefon: str, tc6: str) -> str:
    return hashlib.sha256(
        tuz() + telefon.encode("utf-8") + b"|" + tc6.encode("utf-8")
    ).hexdigest()


def ip_hash(ip: str) -> str:
    """IP'yi de tuzla hash'le — ham IP saklanmaz (KVKK: kötüye kullanım izi yeter)."""
    ip = (ip or "").strip()
    if not ip:
        return ""
    return hashlib.sha256(tuz() + ip.encode("utf-8")).hexdigest()


_TR_KATLAMA = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def normal_ad(ad: str) -> str:
    """Eşleştirme için ad normalizasyonu: küçük harf, tek boşluk, Türkçe işaretsiz.

    Türkçe işaretler katlanır (ş→s, ğ→g, ı→i …): aynı isim hem "Ayşe" hem "Ayse"
    olarak yazılabiliyor; katlama olmadan bunlar eşleşmez.
    """
    metin = (ad or "").strip()
    # Büyük harf dönüşümü lower()'DAN ÖNCE yapılmalı: "İ".lower() Python'da
    # "i" + birleşik nokta (U+0307) üretir, "i" değil.
    metin = metin.replace("İ", "I").replace("ı", "i")
    metin = metin.translate(_TR_KATLAMA)
    metin = metin.lower()
    metin = re.sub(r"[^\w\s]", " ", metin, flags=re.UNICODE)
    return re.sub(r"\s+", " ", metin).strip()


# ------------------------------------------------------------------
# Girdi doğrulama
# ------------------------------------------------------------------

def tur_dogrula(ham) -> str:
    tur = str(ham if ham is not None else "").strip().lower()
    if tur == "rapor":
        raise ValueError("Rapor kaydını yalnızca çizelge sorumlusu girebilir.")
    if tur not in GECERLI_TURLER:
        raise ValueError(
            "Geçersiz bildirim türü. Seçenekler: " + ", ".join(GECERLI_TURLER)
        )
    return tur


def not_dogrula(ham) -> str:
    if ham is None:
        return ""
    if not isinstance(ham, str):
        raise ValueError("Not metin olmalı.")
    # Kontrol karakterlerini at, satır sonlarını koru
    temiz = "".join(ch for ch in ham if ch == "\n" or ch == "\t" or ch.isprintable())
    temiz = temiz.strip()
    if len(temiz) > MAX_NOT_UZUNLUK:
        raise ValueError(f"Not en fazla {MAX_NOT_UZUNLUK} karakter olabilir.")
    return temiz


def gunleri_dogrula(gunler, yil: int, ay: int) -> list[int]:
    if not isinstance(gunler, (list, tuple, set)):
        raise ValueError("Günler liste halinde gönderilmeli.")
    if not gunler:
        raise ValueError("En az bir gün seçin.")
    if len(gunler) > MAX_GUN_SAYISI:
        raise ValueError(f"En fazla {MAX_GUN_SAYISI} gün seçilebilir.")
    ay_sonu = calendar.monthrange(yil, ay)[1]
    temiz = set()
    for ham in gunler:
        if isinstance(ham, bool) or isinstance(ham, float) and not ham.is_integer():
            raise ValueError("Geçersiz gün değeri.")
        try:
            gun = int(ham)
        except (TypeError, ValueError):
            raise ValueError("Geçersiz gün değeri.") from None
        if gun < 1 or gun > ay_sonu:
            raise ValueError(
                f"{yil}-{ay:02d} ayında {gun}. gün yok (1-{ay_sonu})."
            )
        temiz.add(gun)
    return sorted(temiz)


def _donem_id(yil, ay):
    return f"{yil:04d}-{ay:02d}"


def _donem_gecerli(belge_id: str, veri: dict) -> bool:
    if not isinstance(veri, dict):
        return False
    yil, ay = veri.get("yil"), veri.get("ay")
    bas, bit = veri.get("baslangic"), veri.get("bitis")
    return (
        type(yil) is int and 1 <= yil <= 9999
        and type(ay) is int and 1 <= ay <= 12
        and belge_id == _donem_id(yil, ay)
        and isinstance(bas, datetime) and bas.utcoffset() is not None
        and isinstance(bit, datetime) and bit.utcoffset() is not None
        and bas < bit
    )


def donem_acik_mi(belge_id: str, veri: dict, simdi: datetime) -> bool:
    return _donem_gecerli(belge_id, veri) and veri["baslangic"] <= simdi < veri["bitis"]


def bildirim_donemleri(cizelgeler=None) -> list[dict]:
    """Yönetici ve değişiklik kaydı bilgilerini döndürmeden tarihleri listele."""
    sorgu = _db().collection("mazeret_donemleri").select(_DONEM_ALANLARI)
    return _donem_ozetleri(sorgu.stream(retry=None, timeout=3.0), cizelgeler)


def _donem_ozetleri(belgeler, cizelgeler=None):
    sonuc = []
    for doc in belgeler:
        veri = doc.to_dict()
        if _donem_gecerli(doc.id, veri):
            if cizelgeler is not None and veri.get("guncelleyen") in ADMIN_UIDLER:
                cizelgeler[veri["yil"], veri["ay"]] = veri["guncelleyen"]
            sonuc.append({
                "yil": veri["yil"], "ay": veri["ay"],
                "baslangic": int(veri["baslangic"].timestamp() * 1000),
                "bitis": int(veri["bitis"].timestamp() * 1000),
            })
    return sorted(sonuc, key=lambda a: (a["yil"], a["ay"]))


def yil_ay_dogrula(ham_yil, ham_ay) -> tuple[int, int]:
    """Yalnız tarih biçimini denetle. Gönderim izni kayıt işleminde doğrulanır."""
    if any(isinstance(v, bool) or isinstance(v, float) and not v.is_integer()
           for v in (ham_yil, ham_ay)):
        raise ValueError("Geçersiz yıl/ay değeri.")
    try:
        yil, ay = int(ham_yil), int(ham_ay)
    except (TypeError, ValueError):
        raise ValueError("Geçersiz yıl/ay değeri.") from None
    if not (1 <= yil <= 9999 and 1 <= ay <= 12):
        raise ValueError("Geçersiz yıl/ay değeri.")
    return yil, ay


def yonetici_id_dogrula(belge_id):
    if not isinstance(belge_id, str) or not re.fullmatch(r"[a-f0-9]{32}", belge_id):
        raise ValueError("Geçersiz mazeret kaydı.")


def duzeltme_dogrula(ham, yil: int, ay: int) -> dict:
    if (not isinstance(ham, dict) or ham.get("durum") not in BILDIRIM_DURUMLARI
            or not isinstance(ham.get("referans"), str)
            or not re.fullmatch(r"[A-Z0-9]{6}", ham["referans"])):
        raise ValueError("Düzeltme için önceki bildirimin referansı ve durumu gerekli.")
    if ham.get("ay", ay) != ay or ham.get("yil", yil) != yil:
        raise ValueError("Düzeltmede bildirim ayı değiştirilemez.")
    tur = tur_dogrula(ham.get("tur"))
    gunler = [] if tur == "mazeret" and ham.get("gunler") == [] else gunleri_dogrula(ham.get("gunler"), yil, ay)
    return {
        "tur": tur, "gunler": gunler,
        "referans": ham["referans"], "durum": ham["durum"],
    }


def bildirimleri_dogrula(satirlar) -> list[dict]:
    """Tek ve toplu istekleri Firestore'a erişmeden önce aynı kurallarla doğrula."""
    if not isinstance(satirlar, list) or not 1 <= len(satirlar) <= MAX_BILDIRIM_SAYISI:
        raise ValueError(f"1 ile {MAX_BILDIRIM_SAYISI} arasında bildirim gönderin.")
    secilenler = set()
    sonuc = []
    for sira, satir in enumerate(satirlar, 1):
        try:
            if not isinstance(satir, dict):
                raise ValueError("Bildirim bir JSON nesnesi olmalı.")
            yil, ay = yil_ay_dogrula(satir.get("yil"), satir.get("ay"))
            not_metni = not_dogrula(satir.get("not"))
            tur = tur_dogrula(satir.get("tur"))
            if satir.get("gunler") == [] and (not_metni or (satir.get("sil") is True and satir.get("duzeltme"))):
                if tur != "mazeret":
                    raise ValueError("Gün seçmeden yalnızca mazeret notu gönderilebilir.")
                anahtar = (yil, ay, not_metni)
                if anahtar in secilenler:
                    raise ValueError("Aynı ay için aynı notu listeye yalnızca bir kez ekleyin.")
                secilenler.add(anahtar)
                gunler = []
            else:
                gunler = gunleri_dogrula(satir.get("gunler"), yil, ay)
            for gun in gunler:
                tarih = (yil, ay, gun)
                if tarih in secilenler:
                    raise ValueError(f"{gun:02d}.{ay:02d}.{yil} birden fazla bildirimde seçilmiş.")
                secilenler.add(tarih)
            sonuc.append({
                "yil": yil, "ay": ay, "gunler": gunler,
                "tur": tur, "not": not_metni,
            })
        except ValueError as exc:
            if len(satirlar) == 1:
                raise
            raise ValueError(f"{sira}. bildirim hatalı. {exc}") from exc
    return sonuc


# ------------------------------------------------------------------
# Referans kodu ve doğrulama token'ı
# ------------------------------------------------------------------

def referans_uret() -> str:
    """6 karakter, karışabilecek harfler (0/O, 1/I) çıkarılmış."""
    return "".join(secrets.choice(REFERANS_ALFABE) for _ in range(6))


def kadro_bagi(kadro):
    """Telefon başka bir personele geçerse önceki hesapla bağını kes."""
    sicil = str(kadro.get("sicil") or "").strip().casefold()
    anahtar = [kadro.get("tcSon6Hash"), sicil, "" if sicil else normal_ad(kadro.get("ad"))]
    return hmac.digest(tuz(), b"kadro|" + json.dumps(anahtar).encode(), "sha256").hex()


def oturum_gecerli(kadro, hesap, surum):
    return bool(kadro and kadro.get("aktif", True) and hesap.get("sifre") and surum
                and hesap.get("surum") == surum and hesap.get("bag") == kadro_bagi(kadro))


def token_uret(kadro_doc_id: str, surum: str, simdi: datetime | None = None) -> str:
    """Şifre değişiminde sürümü yenilenen kısa ömürlü HMAC oturumu."""
    son = int((simdi or _simdi()).timestamp()) + TOKEN_TTL_DK * 60
    metin = f"{kadro_doc_id}.{surum}.{son}"
    imza = hmac.digest(tuz(), b"oturum|" + metin.encode(), "sha256").hex()
    return f"{metin}.{imza}"


def token_dogrula(token, simdi: datetime | None = None) -> tuple[str, str] | None:
    """İmzayı doğrula. Sürüm, işlemle aynı Firestore okumasında denetlenir."""
    if not isinstance(token, str) or not re.fullmatch(
            r"[0-9a-f]{64}\.[0-9a-f]{32}\.[0-9]{10}\.[0-9a-f]{64}", token):
        return None
    doc_id, surum, son, imza = token.split(".")
    beklenen = hmac.digest(tuz(), b"oturum|" + token.rsplit(".", 1)[0].encode(), "sha256").hex()
    if not hmac.compare_digest(beklenen, imza) or int(son) <= (simdi or _simdi()).timestamp():
        return None
    return doc_id, surum


def bildirim_imzasi(kadro_doc_id: str, yil: int, ay: int, gunler, tur: str, not_metni: str = "") -> str:
    """Aynı bildirimin iki kez kaydedilmesini engelleyen deterministik doc id.

    Günler sıralanır: seçim sırası farklı olsa da aynı bildirim aynı imzayı üretir.
    """
    gun_metni = ",".join(str(g) for g in sorted(gunler))
    icerik = f"{kadro_doc_id}|{yil}|{ay}|{gun_metni}|{tur}"
    # Tarihli kayıtların kimliği değişmez. Bağımsız notları metne göre ayır.
    if not gunler and not_metni:
        icerik += "|" + not_dogrula(not_metni)
    return hashlib.sha256(icerik.encode("utf-8")).hexdigest()[:32]


# ------------------------------------------------------------------
# Firestore erişimi (tembel)
# ------------------------------------------------------------------

def _db():
    from firebase_admin import firestore as fs
    return fs.client()


def _simdi() -> datetime:
    return datetime.now(TR_TZ)


def kadro_getir(kadro_doc_id: str) -> dict | None:
    dokuman = _db().collection("kadro").document(kadro_doc_id).get()
    if not dokuman.exists:
        return None
    veri = dokuman.to_dict() or {}
    if not veri.get("aktif", True):
        return None
    return {
        "id": kadro_doc_id,
        "ad": str(veri.get("ad") or ""),
        "sicil": str(veri.get("sicil") or ""),
        "birim": str(veri.get("birim") or ""),
    }


def _tur_gun_referans(kayit, yil, ay):
    """Saklı kayıtların yalnız takvimde gösterilebilecek alanlarını seç."""
    if (not isinstance(kayit, dict) or kayit.get("tur") not in GECERLI_TURLER
            or not isinstance(kayit.get("referans"), str)
            or not re.fullmatch(r"[A-Z0-9]{6}", kayit["referans"])):
        return None
    gunler = kayit.get("gunler")
    if (not isinstance(gunler, list) or not 1 <= len(gunler) <= MAX_GUN_SAYISI
            or any(type(g) is not int for g in gunler)):
        return None
    try:
        gunler = gunleri_dogrula(gunler, yil, ay)
    except ValueError:
        return None
    sonuc = {"tur": kayit["tur"], "gunler": gunler, "referans": kayit["referans"]}
    if kayit.get("otomatik") is True:
        sonuc["otomatik"] = True
    return sonuc


def _not_sadece_mi(kayit) -> bool:
    """Gün seçmeden gönderilen ve yalnızca not taşıyan kayıt mı?"""
    return (
        isinstance(kayit, dict)
        and kayit.get("tur") == "mazeret"
        and isinstance(kayit.get("gunler"), list)
        and not kayit["gunler"]
        and isinstance(kayit.get("not"), str)
        and 0 < len(kayit["not"].strip()) <= MAX_NOT_UZUNLUK
        and not kayit.get("oncekiOnay")
    )


def _bildirim_ozeti(kayit, kadro_doc_id):
    if (not isinstance(kayit, dict) or kayit.get("kadroDocId") != kadro_doc_id
            or kayit.get("durum") not in BILDIRIM_DURUMLARI):
        return None
    yil, ay = kayit.get("yil"), kayit.get("ay")
    if type(yil) is not int or not 1 <= yil <= 9999 or type(ay) is not int or not 1 <= ay <= 12:
        return None
    if _not_sadece_mi(kayit):
        referans = kayit.get("referans")
        if not isinstance(referans, str) or not re.fullmatch(r"[A-Z0-9]{6}", referans):
            return None
        temel = {"tur": "mazeret", "gunler": [], "referans": referans}
    else:
        temel = _tur_gun_referans(kayit, yil, ay)
    if not temel:
        return None
    ozet = {**temel, "yil": yil, "ay": ay, "durum": kayit["durum"]}
    if isinstance(kayit.get("not"), str) and kayit["not"].strip():
        ozet["not"] = kayit["not"].strip()
    if ozet["durum"] != "onaylandi":
        ozet.pop("otomatik", None)
        onceki = _tur_gun_referans(kayit.get("oncekiOnay"), yil, ay)
        if onceki:
            ozet["oncekiOnay"] = onceki
    return ozet


def _takvim_sorgusu(db, kadro_doc_id):
    from google.cloud.firestore_v1.base_query import FieldFilter

    return (
        db.collection("mazeret_bildirimleri")
        .where(filter=FieldFilter("kadroDocId", "==", kadro_doc_id))
        .select(["kadroDocId", "yil", "ay", "gunler", "tur", "durum", "referans", "oncekiOnay", "otomatik", "not"])
    )


def takvim_bildirimleri(kadro_doc_id: str) -> list[dict]:
    """Dönemi kapanmış olsa bile kişinin saklanan bildirimlerini getir."""
    sorgu = _takvim_sorgusu(_db(), kadro_doc_id)
    return _takvim_ozetleri(sorgu.stream(retry=None, timeout=4.0), kadro_doc_id)


def _takvim_ozetleri(belgeler, kadro_doc_id):
    ozetler = []
    for doc in belgeler:
        ozet = _bildirim_ozeti(doc.to_dict(), kadro_doc_id)
        if ozet:
            ozetler.append(ozet)
    return sorted(ozetler, key=lambda b: (b["yil"], b["ay"], b["gunler"], b["referans"]))


def _takvim_oturumu(token):
    oturum = token_dogrula(token)
    if not oturum:
        raise BildirimEngeli(401, "Oturumunuz sona erdi. Lütfen tekrar giriş yapın.")
    return oturum


def _takvim_kimligi(db, tx, oturum):
    pid, surum = oturum
    kadro_ref = db.collection("kadro").document(pid)
    hesap_ref = db.collection("portal_hesaplari").document(pid)
    kimlik = {d.reference.path: d.to_dict() or {} for d in tx.get_all([kadro_ref, hesap_ref])}
    kadro, hesap = kimlik[kadro_ref.path], kimlik[hesap_ref.path]
    sahip = hesap.get("bildirimId")
    if not oturum_gecerli(kadro, hesap, surum) or not isinstance(sahip, str) or not sahip:
        raise BildirimEngeli(401, "Oturumunuz geçersiz. Lütfen tekrar giriş yapın.")
    return pid, kadro, sahip


def cizelge_kisi_anahtari(pid) -> str | None:
    """Eski çizelgelerdeki kesirli kişi kimliklerini yuvarlamadan karşılaştır."""
    if isinstance(pid, str):
        return pid if pid.strip() else None
    if type(pid) is int:
        return str(pid)
    if type(pid) is float and math.isfinite(pid):
        # Firestore'da 7.0 olan sayı tarayıcıdan JSON ile 7 olarak gelir.
        return str(int(pid)) if pid.is_integer() else str(pid)
    return None


def _yonetici_eslesmesi(kaynak, liste):
    """Sicil yoksa tekil tam adla eşleştir. Çelişen sicilleri adla birleştirme."""
    def ad(p):
        return normal_ad(p["ad"]) if isinstance(p.get("ad"), str) else ""

    def sicil(p):
        return str(p.get("sicil") or "").strip()

    hedef, no = ad(kaynak), sicil(kaynak)
    if not hedef:
        return None
    kisiler = [p for p in liste if isinstance(p, dict)]
    if no:
        ayni_sicil = [p for p in kisiler if sicil(p) == no]
        if ayni_sicil:
            return ayni_sicil[0] if len(ayni_sicil) == 1 and ad(ayni_sicil[0]) == hedef else None
    adaylar = [p for p in kisiler if ad(p) == hedef]
    if len(adaylar) != 1:
        return None
    aday = adaylar[0]
    diger_no = sicil(aday)
    if diger_no and (no or sum(sicil(p) == diger_no for p in kisiler) != 1):
        return None
    return aday


def _yonetici_gunleri(veri, kadro, yil, ay, dolu, *, kadro_kontrol=None):
    """Yalnız tekil kimlikli satırdaki manuel günleri çıkar, personel verisi döndürme."""
    ayarlar = veri.get("ayarlar")
    satirlar = veri.get("personelListesi")
    izler = veri.get("portalIzleri", [])
    if (not isinstance(ayarlar, dict) or not isinstance(satirlar, list)
            or not isinstance(izler, list)
            or (str(ayarlar.get("yil")), str(ayarlar.get("ay"))) != (str(yil), str(ay))):
        return []
    kisi = _yonetici_eslesmesi(kadro, satirlar)
    if kisi is None:
        return []
    pid = cizelge_kisi_anahtari(kisi.get("id"))
    if pid is None or sum(isinstance(p, dict) and cizelge_kisi_anahtari(p.get("id")) == pid for p in satirlar) != 1:
        return []
    son = calendar.monthrange(yil, ay)[1]

    def gunler(dizi):
        if not isinstance(dizi, list):
            return set()
        return {int(g) for g in dizi if type(g) in (int, str)
                and re.fullmatch(r"[0-9]{1,2}", str(g)) and 1 <= int(g) <= son}

    # Düzeltme/silmeden sonra eski ay kopyasında kalan portal izleri de hariçtir.
    aktarilan = {tur: set() for tur in _GUN_ALANLARI}
    for iz in izler:
        if not isinstance(iz, dict) or cizelge_kisi_anahtari(iz.get("pid")) != pid:
            continue
        tur = iz.get("tur") or "mazeret"
        if not isinstance(tur, str) or tur not in _GUN_ALANLARI or not isinstance(iz.get("gunler"), list):
            return []
        aktarilan[tur].update(gunler(iz["gunler"]))
    sonuc = []
    for tur, alan in _GUN_ALANLARI.items():
        secim = sorted(g for g in gunler(kisi.get(alan)) - aktarilan[tur] if (yil, ay, g) not in dolu)
        if secim:
            sonuc.append({"yil": yil, "ay": ay, "tur": tur, "gunler": secim})
    # Ek gün yoksa kadroyu okumaya gerek yok.
    if sonuc and kadro_kontrol is not None and not kadro_kontrol(kisi):
        return []
    return sonuc


def _yonetici_eklerini_oku(db, tx, pid, kadro, cizelgeler, dolu):
    """Çizelge satırı da aynı işlemde yalnız oturum sahibine geri eşleşmeli."""
    from google.cloud.firestore_v1.base_query import FieldFilter

    sicil = kadro.get("sicil")
    if not cizelgeler or (sicil is not None and not isinstance(sicil, str)):
        return []
    etkin = {}

    def kadro_kontrol(kisi):
        # İki tarafta da sicil varsa mevcut dar sorgu yeterli. Ad eşleşmesi
        # için eski kayıtlarda normalleştirilmiş ad alanı yok. Her ay için
        # yeniden okumadan, yalnız bu işlem boyunca gerekli alanları tut.
        sicille = bool((sicil or "").strip() and str(kisi.get("sicil") or "").strip())
        if sicille not in etkin:
            sorgu = db.collection("kadro")
            if sicille:
                sorgu = sorgu.where(filter=FieldFilter("sicil", "==", sicil))
            adaylar = []
            for belge in tx.get(sorgu.select(["ad", "sicil", "aktif"])):
                kayit = belge.to_dict() or {}
                if kayit.get("aktif", True):
                    adaylar.append({**kayit, "id": belge.id})
            etkin[sicille] = adaylar
        eslesen = _yonetici_eslesmesi(kisi, etkin[sicille])
        return eslesen is not None and eslesen["id"] == pid

    aylar = {}
    refler = []
    for (yil, ay), uid in cizelgeler.items():
        if uid not in ADMIN_UIDLER or not 2000 <= yil <= 2200:
            continue
        ref = db.collection("users").document(uid).collection("months").document(f"{yil}_{ay}")
        aylar[ref.path] = (yil, ay)
        refler.append(ref)
    if not refler:
        return []
    ekler = []
    for belge in db.get_all(refler, transaction=tx, timeout=5.0,
                            field_paths=["ayarlar.yil", "ayarlar.ay", "personelListesi", "portalIzleri"]):
        if belge.exists and belge.reference.path in aylar:
            yil, ay = aylar[belge.reference.path]
            ekler.extend(_yonetici_gunleri(belge.to_dict(), kadro, yil, ay, dolu, kadro_kontrol=kadro_kontrol))
    return sorted(ekler, key=lambda k: (k["yil"], k["ay"], k["gunler"]))


def yonetici_eklemeleri(token, bildirim_id, cizelgeler, bildirimler):
    from firebase_admin import firestore as fs

    oturum = _takvim_oturumu(token)
    db = _db()

    @fs.transactional
    def oku(tx):
        pid, kadro, sahip = _takvim_kimligi(db, tx, oturum)
        if sahip != bildirim_id:
            raise BildirimEngeli(401, "Oturumunuz değişti. Lütfen tekrar giriş yapın.")
        dolu = {t for b in bildirimler for t in _aktif_tarihler(b)}
        return _yonetici_eklerini_oku(db, tx, pid, kadro, cizelgeler, dolu)

    return oku(db.transaction(read_only=True))


def takvimi_yenile(token):
    """Aynı anlık görüntüde oturumu ve yalnız hesap sahibinin takvimini oku."""
    from firebase_admin import firestore as fs

    oturum = _takvim_oturumu(token)
    db = _db()

    @fs.transactional
    def oku(tx):
        pid, kadro, sahip = _takvim_kimligi(db, tx, oturum)
        donemler = db.collection("mazeret_donemleri").select(_DONEM_ALANLARI)
        cizelgeler = {}
        aylar = _donem_ozetleri(tx.get(donemler), cizelgeler)
        bildirimler = _takvim_ozetleri(tx.get(_takvim_sorgusu(db, sahip)), sahip)
        dolu = {t for b in bildirimler for t in _aktif_tarihler(b)}
        ekler = _yonetici_eklerini_oku(db, tx, pid, kadro, cizelgeler, dolu)
        return {"ok": True, "aylar": aylar, "bildirimler": bildirimler, "yoneticiEklemeleri": ekler,
                "sunucuZamani": int(_simdi().timestamp() * 1000)}

    return oku(db.transaction(read_only=True))


def _hiz_ref(anahtar: str, pencere: str, db=None):
    # TUZ dahil: sayaç doc ID'si de ham telefonu geri çevrilebilir şekilde saklamasın
    doc_id = hashlib.sha256(
        tuz() + f"{anahtar}|{pencere}".encode("utf-8")
    ).hexdigest()[:32]
    if db is None:
        db = _db()
    return db.collection("mazeret_hiz").document(doc_id)


def _sayac_degeri(dokuman) -> int:
    if not dokuman.exists:
        return 0
    try:
        return int((dokuman.to_dict() or {}).get("sayac", 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def hiz_sayac(anahtar: str, pencere: str) -> int:
    return _sayac_degeri(_hiz_ref(anahtar, pencere).get())


def _sayac_belgesi(sayac, pencere, simdi):
    return {
        "sayac": sayac, "pencere": pencere, "guncelleme": simdi,
        "expireAt": simdi + timedelta(days=8),
    }


def _sayac_artir(anahtar: str, pencere: str, limit: int | None = None) -> int:
    """Yalnız okunan sürüm hâlâ geçerliyse yaz. Limit dolmuşsa sıfır döndür."""
    from google.api_core.exceptions import Conflict, FailedPrecondition, NotFound

    db = _db()
    ref = _hiz_ref(anahtar, pencere, db)
    for deneme in range(6):
        snapshot = ref.get()
        mevcut = _sayac_degeri(snapshot)
        if limit is not None and mevcut >= limit:
            return 0
        veri = _sayac_belgesi(mevcut + 1, pencere, datetime.now(timezone.utc))
        try:
            if snapshot.exists:
                ref.update(veri, option=db.write_option(last_update_time=snapshot.update_time))
            else:
                ref.create(veri)
            return mevcut + 1
        except (Conflict, FailedPrecondition, NotFound):
            if deneme == 5:
                raise
            time.sleep(0.01 * (deneme + 1))


def hiz_artir(anahtar: str, pencere: str) -> int:
    return _sayac_artir(anahtar, pencere)


def hiz_artir_esik_altinda(anahtar: str, pencere: str, limit: int) -> bool:
    return _sayac_artir(anahtar, pencere, int(limit)) > 0


def hiz_sifirla(anahtar: str, pencere: str) -> None:
    try:
        _hiz_ref(anahtar, pencere).delete()
    except Exception as exc:  # sayaç silinemezse akış durmasın
        logger.warning("Hız sayacı sıfırlanamadı: %s", exc)


class BildirimEngeli(Exception):
    """Kimlik, süre, sürüm veya hız denetimi nedeniyle işlem yazılmadı."""

    def __init__(self, durum: int, mesaj: str, kod: str = "", donem: str = ""):
        super().__init__(mesaj)
        self.durum = durum
        self.kod = kod
        self.donem = donem


def _cakisma():
    return BildirimEngeli(
        409, "Bildirim değişmiş veya seçilen günler için başka bir kayıt var. "
             "Takvimi yenileyip tekrar deneyin.", "BILDIRIM_DEGISTI",
    )


def _duzeltme_imzasi(kadro_doc_id, satir, duzeltme):
    # Notun kendisini ve eski kişisel bilgileri işlem belirtecinde saklama.
    veri = json.dumps([kadro_doc_id, satir, duzeltme], sort_keys=True).encode("utf-8")
    return hmac.new(tuz(), veri, hashlib.sha256).hexdigest()


def _bildirim_sayaclari(db, kadro_doc_id, ip_h, simdi, duzeltme):
    if duzeltme:
        dakika = simdi.strftime("%Y%m%d%H%M")
        return [(_hiz_ref("duzeltme:" + kadro_doc_id, dakika, db), dakika, DUZELTME_DAKIKA_LIMIT,
                 "Çok sık düzeltme yaptınız. Bir dakika sonra tekrar deneyin.")]
    gun, saat = simdi.strftime("%Y%m%d"), simdi.strftime("%Y%m%d%H")
    sayaclar = [
        (_hiz_ref(kadro_doc_id, gun, db), gun, BILDIR_TELEFON_LIMIT,
         f"Günlük {BILDIR_TELEFON_LIMIT} yeni gönderim sınırına ulaştınız. Mevcut kayıtları düzeltebilir "
         "veya yarın tekrar deneyebilirsiniz.")
    ]
    if ip_h:
        sayaclar.append((_hiz_ref("ip:" + ip_h, saat, db), saat, BILDIR_IP_LIMIT,
                         f"Bu ağdan saatlik {BILDIR_IP_LIMIT} gönderim sınırına ulaşıldı. Lütfen daha sonra tekrar deneyin."))
    return sayaclar


def _kaydi_dogrula(kayit, kadro_doc_id, yil, ay, beklenen):
    ozet = _bildirim_ozeti(kayit, kadro_doc_id)
    if (not ozet or (ozet["yil"], ozet["ay"]) != (yil, ay)
            or any(ozet[k] != beklenen[k] for k in ("tur", "gunler"))):
        raise _cakisma()
    return ozet


def _aktif_tarihler(kayit):
    # Düzeltme reddedilse bile son onay geçerliliğini korur.
    gunler = set(kayit.get("oncekiOnay", {}).get("gunler", []))
    if kayit["durum"] != "reddedildi":
        gunler.update(kayit["gunler"])
    for gun in sorted(gunler):
        yield kayit["yil"], kayit["ay"], gun


def _korunan_onay(eski, mevcut):
    """Reddi silerken eksik veya bozuk bir onayı yok sayıp kaybetme."""
    if "oncekiOnay" not in eski:
        return None
    ham = eski["oncekiOnay"]
    onay = mevcut.get("oncekiOnay")
    if (not isinstance(ham, dict) or not isinstance(onay, dict)
            or not isinstance(ham.get("gunler"), list)
            or not isinstance(onay.get("gunler"), list)
            or not isinstance(ham.get("otomatik", False), bool)
            or ham.get("durum", "onaylandi") != "onaylandi"
            or any(ham.get(k, eski[k]) != eski[k] for k in ("kadroDocId", "yil", "ay"))
            or len(ham["gunler"]) != len(onay["gunler"])):
        raise BildirimEngeli(409, "Önceki onay doğrulanamadı. Kayıt korunuyor.")
    if "otomatik" in ham:
        onay["otomatik"] = ham["otomatik"]
    return onay


def _hareket(kadro, kadro_doc_id, belge_id, zaman, yonetici, onceki, sonraki, *, ret_sil=False):
    """Yalnız tarihçe için gereken alanları sakla. Not ve bağlantı bilgisi yazma."""
    def ozet(k):
        return {a: k[a] for a in ("tur", "gunler", "referans", "durum", "otomatik") if a in k} if k else None

    veri = sonraki or onceki
    hareket = {
        "bildirimId": belge_id, "kadroDocId": kadro_doc_id,
        "ad": kadro.get("ad") or "", "sicil": kadro.get("sicil") or "",
        "yil": veri["yil"], "ay": veri["ay"], "zaman": zaman,
        "eylem": "sil" if not sonraki else "duzelt" if onceki else "ekle",
        "kaynak": "yonetici" if yonetici else "personel",
        "onceki": ozet(onceki), "sonraki": ozet(sonraki),
        "expireAt": zaman + timedelta(days=BILDIRIM_TTL_GUN),
    }
    if ret_sil:
        hareket["eylem"] = "retSil"
    elif onceki and "oncekiOnay" in onceki:
        hareket["oncekiTalep"] = hareket["onceki"]
        hareket["onceki"] = {**onceki["oncekiOnay"], "durum": "onaylandi"}
    return hareket


def islemi_calistir(db, islem, *args):
    """Firestore okuma sırasında iptal ederse yeni bir işlemle tekrar dene."""
    from google.api_core.exceptions import Aborted

    for deneme in range(3):
        try:
            return islem(db.transaction(), *args)
        except Aborted as exc:
            # SDK yazma aşamasındaki çakışmaları kendi tekrarlar. Okumada
            # iptal edilen işlemi ise bütün kontrolleriyle yeniden başlat.
            if deneme < 2:
                time.sleep((100 + secrets.randbelow(350)) * (deneme + 1) / 1000)
                continue
            hata = exc
        except ValueError as exc:
            if not isinstance(exc.__cause__, Aborted):
                raise
            hata = exc
        raise BildirimEngeli(503, "İşlem yoğunluğu nedeniyle kayıt yapılamadı. Lütfen tekrar deneyin.") from hata


def bildirimleri_yaz(kadro_doc_id: str | None, bildirimler: list[dict], ip_h: str,
                     simdi: datetime | None = None, duzeltme: dict | None = None, *,
                     yonetici_id: str | None = None, sil: bool = False,
                     oturum_surumu: str | None = None, tek_gun: bool = False) -> list[dict]:
    """Kadro, dönem, önceki sürüm, kayıtlar ve sayaçlar aynı işlemde denetlenir."""
    from firebase_admin import firestore as fs

    yonetici = yonetici_id is not None
    if yonetici:
        yonetici_id_dogrula(yonetici_id)
    if sil or yonetici:
        if (not duzeltme or len(bildirimler) != 1 or duzeltme["tur"] not in GECERLI_TURLER
                or duzeltme["tur"] != bildirimler[0]["tur"]):
            raise BildirimEngeli(400, "Mevcut bildirimin türüyle eşleşen tek bir kayıt gerekli.")
        if sil and duzeltme["gunler"] != bildirimler[0]["gunler"]:
            raise BildirimEngeli(400, "Silinecek günler mevcut bildirimle eşleşmelidir.")
    if duzeltme is not None and len(bildirimler) != 1:
        raise ValueError("Her düzeltmeyi ayrı gönderin.")
    ilk = bildirimler[0]
    if duzeltme and bool(duzeltme["gunler"]) != bool(ilk["gunler"]):
        raise BildirimEngeli(400, "Tarihli bildirimlerle günsüz notlar birbirine dönüştürülemez.")
    if not isinstance(tek_gun, bool) or tek_gun and (
            not duzeltme or sil or yonetici or duzeltme["tur"] != "mazeret"
            or duzeltme["durum"] != "onaylandi" or ilk["tur"] not in IZIN_TURLERI
            or len(ilk["gunler"]) != 1 or len(duzeltme["gunler"]) < 2
            or ilk["gunler"][0] not in duzeltme["gunler"]):
        raise BildirimEngeli(400, "Onaylı mazeretin içinden izne çevrilecek tek bir gün seçin.")
    db = _db()
    koleksiyon = db.collection("mazeret_bildirimleri")
    # Kapalı dönemdeki istisna yalnızca aynı işlemde reddedildiği
    # doğrulanan mazeret kaydını kaldırmak için kullanılabilir.
    ret_sil = sil and duzeltme["durum"] == "reddedildi" and duzeltme["tur"] == "mazeret"
    donemler = {} if yonetici or ret_sil else {
        belge_id: db.collection("mazeret_donemleri").document(belge_id)
        for belge_id in dict.fromkeys(_donem_id(b["yil"], b["ay"]) for b in bildirimler)
    }

    def kayit_ref(kadro_doc_id, b, hedef):
        return koleksiyon.document(bildirim_imzasi(
            kadro_doc_id, b["yil"], b["ay"], hedef["gunler"], hedef["tur"], hedef.get("not", "")
        ))

    deneme = 0

    @fs.transactional
    def kaydet(tx, kadro_doc_id):
        nonlocal deneme
        if deneme:
            time.sleep(secrets.randbelow(150 * deneme) / 1000)
        deneme += 1
        # Üretimde her denemede saati sunucudan yeniden oku. Sabit saat
        # yalnız yerel testlerde verilir, HTTP isteğinden alınmaz.
        zaman = simdi or _simdi()
        if yonetici:
            # Personel kimliğini istekten değil, aynı işlemde okunan belgeden al.
            asil = next(tx.get_all([koleksiyon.document(yonetici_id)]))
            kadro = asil.to_dict() or {}
            kadro_doc_id = kadro.get("kadroDocId")
            if not isinstance(kadro_doc_id, str) or not kadro_doc_id:
                raise _cakisma()
        else:
            kadro_ref = db.collection("kadro").document(kadro_doc_id)
            hesap_ref = db.collection("portal_hesaplari").document(kadro_doc_id)
            kimlik = {doc.reference.path: doc.to_dict() or {} for doc in tx.get_all([kadro_ref, hesap_ref])}
            kadro, hesap = kimlik[kadro_ref.path], kimlik[hesap_ref.path]
            if not oturum_gecerli(kadro, hesap, oturum_surumu):
                raise BildirimEngeli(401, "Oturumunuz geçersiz. Lütfen tekrar giriş yapın.")
            kadro_pid = kadro_doc_id
            kadro_doc_id = hesap["bildirimId"]
        dolu = {}
        notlar = {}
        eski_notlar = []
        for doc in tx.get(_takvim_sorgusu(db, kadro_doc_id)):
            ozet = _bildirim_ozeti(doc.to_dict(), kadro_doc_id)
            if not ozet:
                continue
            for tarih in _aktif_tarihler(ozet):
                dolu.setdefault(tarih, set()).add(doc.reference.path)
            if not ozet["gunler"]:
                notlar[ozet["yil"], ozet["ay"], ozet["not"]] = doc.reference
                if (duzeltme and not duzeltme["gunler"] and ozet["referans"] == duzeltme["referans"]
                        and (ozet["yil"], ozet["ay"]) == (ilk["yil"], ilk["ay"])):
                    eski_notlar.append(doc.reference)
        # Önceki sürümde kaydedilmiş günsüz notları da kendi kimliğiyle bul.
        belgeler = [(notlar.get((b["yil"], b["ay"], b.get("not"))) if not b["gunler"] else None)
                    or kayit_ref(kadro_doc_id, b, b) for b in bildirimler]
        eski_ref = None
        if duzeltme:
            if duzeltme["gunler"]:
                eski_ref = kayit_ref(kadro_doc_id, ilk, duzeltme)
            else:
                if len(eski_notlar) > 1 or (not eski_notlar and sil):
                    raise _cakisma()
                eski_ref = eski_notlar[0] if eski_notlar else belgeler[0]
                if sil:
                    belgeler[0] = eski_ref
            if yonetici and eski_ref.id != yonetici_id:
                raise _cakisma()
            imza = _duzeltme_imzasi(kadro_doc_id, {**ilk, "tekGun": True} if tek_gun else ilk, duzeltme)
        sayaclar = [] if yonetici else _bildirim_sayaclari(db, kadro_doc_id, ip_h, zaman, duzeltme)
        refler = [*donemler.values(), *belgeler, *(s[0] for s in sayaclar)]
        if tek_gun:
            kalan = {"tur": "mazeret", "gunler": [g for g in duzeltme["gunler"] if g not in ilk["gunler"]]}
            kalan_ref = kayit_ref(kadro_doc_id, ilk, kalan)
            refler.append(kalan_ref)
        tasima = eski_ref is not None and eski_ref.path != belgeler[0].path
        if tasima and not yonetici:
            refler.append(eski_ref)
        okunan = {doc.reference.path: doc for doc in tx.get_all(refler)}
        if yonetici:
            okunan[asil.reference.path] = asil
        zaman = simdi or _simdi()
        cizelgeler = {}
        for belge_id, ref in donemler.items():
            donem = okunan[ref.path].to_dict()
            if not donem_acik_mi(belge_id, donem, zaman):
                raise BildirimEngeli(
                    409, f"{belge_id} dönemi için işlem süresi kapalı. Lütfen doğrudan yöneticinize başvurun.",
                    "DONEM_KAPALI", donem=belge_id,
                )
            if donem.get("guncelleyen") in ADMIN_UIDLER:
                cizelgeler[donem["yil"], donem["ay"]] = donem["guncelleyen"]

        # Ekran açıkken eklenen bir yönetici gününü eski bir taslakla ezme.
        if cizelgeler and not yonetici and not sil and any(b["gunler"] for b in bildirimler):
            ekler = _yonetici_eklerini_oku(db, tx, kadro_pid, kadro, cizelgeler, dolu)
            sabit = {(k["yil"], k["ay"], g) for k in ekler for g in k["gunler"]}
            for b in bildirimler:
                if any((b["yil"], b["ay"], g) in sabit for g in b["gunler"]):
                    raise BildirimEngeli(409, "Seçilen günlerden biri yönetici tarafından eklendi. "
                                         "Bildirimlerinizi yenileyip seçimi kontrol edin.", "YONETICI_GUNU")

        sonuc = []
        yazilacak = []
        hareketler = []
        eskiyi_sil = tasima or sil
        for ref, b in zip(belgeler, bildirimler):
            yil, ay = b["yil"], b["ay"]
            hedef = okunan[ref.path].to_dict()
            mevcut = None
            if hedef is not None:
                mevcut = _kaydi_dogrula(hedef, kadro_doc_id, yil, ay, b)
                # Aynı düzeltmenin yanıtı kaybolduysa önceki kaydı değiştirme.
                tekrar = (hedef.get("duzeltmeImzasi") == imza if duzeltme
                          else mevcut["durum"] in ("bekliyor", "onaylandi"))
                if tekrar and not sil:
                    yanit = {**mevcut, "tekrar": True}
                    if tek_gun:
                        diger = okunan[kalan_ref.path].to_dict()
                        if not diger or diger.get("duzeltmeImzasi") != imza or diger.get("durum") != "onaylandi":
                            raise _cakisma()
                        yanit["kalan"] = _kaydi_dogrula(diger, kadro_doc_id, yil, ay, kalan)
                    sonuc.append(yanit)
                    continue
                if tasima:
                    raise _cakisma()

            yeni = {
                **b, "kadroDocId": kadro_doc_id,
                "ad": kadro.get("ad") or "", "sicil": kadro.get("sicil") or "",
                "birim": kadro.get("birim") or "", "durum": "onaylandi", "otomatik": True,
                "referans": referans_uret(), "olusturma": zaman, "ipHash": ip_h,
                "expireAt": zaman + timedelta(days=BILDIRIM_TTL_GUN),
            }
            if duzeltme:
                eski = okunan[eski_ref.path].to_dict()
                mevcut = _kaydi_dogrula(eski, kadro_doc_id, yil, ay, duzeltme)
                if any(mevcut[k] != duzeltme[k] for k in ("durum", "referans")):
                    raise _cakisma()
                if yonetici and mevcut["durum"] != "onaylandi" and not ret_sil:
                    raise _cakisma()
                if (sil and not yonetici and duzeltme["tur"] in IZIN_TURLERI
                        and (mevcut["durum"] != "onaylandi" or mevcut.get("oncekiOnay") is not None)):
                    raise BildirimEngeli(
                        409, "Önceki onaylı veya bekleyen izin kaydı personel tarafından silinemez."
                    )
                if "not" not in b:
                    yeni["not"] = eski.get("not") or ""
                yeni["duzeltmeImzasi"] = imza
                if mevcut["durum"] == "onaylandi" and mevcut["gunler"]:
                    yeni["oncekiOnay"] = _tur_gun_referans(mevcut, yil, ay)
            # Eski akışta bekleyen veya reddedilen bir düzeltmenin geçerli
            # günlerini de çakışma kontrolüne dahil et.
            if mevcut and mevcut.get("oncekiOnay"):
                yeni["oncekiOnay"] = mevcut["oncekiOnay"]
            onceki_tur = (yeni.get("oncekiOnay") or {}).get("tur")
            if not yonetici and not ret_sil and onceki_tur in IZIN_TURLERI and b["tur"] != onceki_tur:
                raise BildirimEngeli(
                    409, f"Onaylı {IZIN_TURLERI[onceki_tur]} kaydının türünü değiştirmek veya "
                         "kaydı iptal etmek için yöneticinize başvurun."
                )
            # Hem yeni günler hem de onaydan sonra kaldırılacak eski günler
            # yalnız bu kayda ait olmalı. Eski çakışmaları da gözden kaçırma.
            kaynak = eski_ref.path if duzeltme else ref.path
            for tarih in _aktif_tarihler(mevcut if sil else yeni):
                if dolu.get(tarih, set()) - {kaynak}:
                    gun = tarih[2]
                    raise BildirimEngeli(
                        409, f"{gun:02d}.{ay:02d}.{yil} için başka bir bekleyen veya onaylı bildirim var. "
                             "Mevcut bildirimi düzeltin veya çizelge sorumlusuna başvurun.",
                        "BILDIRIM_DEGISTI",
                    )
            if sil:
                yanit = {"yil": yil, "ay": ay, "tur": b["tur"], "gunler": b["gunler"],
                         "referans": mevcut["referans"], "silindi": True}
                korunan = _korunan_onay(eski, mevcut) if ret_sil else None
                geri = None
                if korunan:
                    # Hedefte reddedilmiş başka bir talep olsa bile üzerine yazma.
                    hedef_ref = kayit_ref(kadro_doc_id, b, korunan)
                    eskiyi_sil = hedef_ref.path != eski_ref.path
                    if eskiyi_sil and next(tx.get_all([hedef_ref])).exists:
                        raise _cakisma()
                    geri = {k: eski[k] for k in ("kadroDocId", "ad", "sicil", "birim", "yil", "ay",
                                                 "olusturma", "expireAt") if k in eski}
                    geri.update(korunan, durum="onaylandi")
                    yazilacak.append((hedef_ref, geri))
                    yanit["korunanOnay"] = korunan
                hareketler.append(_hareket(eski if ret_sil else kadro, kadro_doc_id, ref.id,
                                           zaman, yonetici, mevcut, geri, ret_sil=ret_sil))
                sonuc.append(yanit)
                continue
            # Yeni bildirim takvimde hemen geçerli. Önceki sürüm hareketlerde kalır.
            yeni.pop("oncekiOnay", None)
            if mevcut and yeni["referans"] == mevcut["referans"]:
                eski_kod = mevcut["referans"]
                yeni["referans"] = eski_kod[:-1] + secrets.choice(REFERANS_ALFABE.replace(eski_kod[-1], ""))
            yanit = {**_bildirim_ozeti(yeni, kadro_doc_id), "tekrar": False}
            if tek_gun:
                if okunan[kalan_ref.path].exists or eski.get("oncekiOnay"):
                    raise _cakisma()
                # Mazeretin notunu kalan günlerde bir kez sakla. Her iki
                # kayıt ve eski günlerin hareketi tek işlemde tamamlanır.
                diger = {**yeni, **kalan, "referans": referans_uret(), "not": eski.get("not") or ""}
                yeni["not"] = ""
                yazilacak.append((kalan_ref, diger))
                hareketler.append(_hareket(kadro, kadro_doc_id, kalan_ref.id, zaman, False, None, diger))
                yanit["kalan"] = _bildirim_ozeti(diger, kadro_doc_id)
            yazilacak.append((ref, yeni))
            hareketler.append(_hareket(kadro, kadro_doc_id, ref.id, zaman, yonetici, mevcut, yeni))
            sonuc.append(yanit)

        if hareketler:
            for ref, pencere, limit, mesaj in sayaclar:
                sayac = _sayac_degeri(okunan[ref.path])
                if sayac >= limit:
                    raise BildirimEngeli(429, mesaj)
                yazilacak.append((ref, _sayac_belgesi(sayac + 1, pencere, zaman)))
            if eskiyi_sil:
                tx.delete(eski_ref)
            for ref, veri in yazilacak:
                tx.set(ref, veri)
            for hareket in hareketler:
                tx.create(db.collection("mazeret_hareketleri").document(), hareket)
        return sonuc

    sonuc = islemi_calistir(db, kaydet, kadro_doc_id)
    # Not metinleri yalnızca personelin kendi takvim sorgusunda ve yönetici
    # ekranındaki yetkili Firestore okumasında görünür. Gönderim yanıtına
    # taşınmaz, böylece ara ağ/log katmanlarında gereksiz kopya oluşmaz.
    for yanit in sonuc:
        yanit.pop("not", None)
        if "kalan" in yanit:
            yanit["kalan"].pop("not", None)
    return sonuc


def kadro_yaz(kayitlar: list[dict], *, tam_liste: bool = False) -> dict:
    """
    Yönetici tarafından yüklenen kadro kayıtlarını yazar.

    Beklenen kayıt: { ad, sicil, birim, telefonHash, tcSon6Hash, aktif }
    Hash'ler yerelde (scripts/kadro_hazirla.py) üretilir; ham TC ve telefon
    sunucuya hiç gönderilmez. Tam liste, dışarıda kalan aktif kayıtları
    pasifleştireceği için önce tüm satırlar doğrulanır.
    """
    if not isinstance(tam_liste, bool):
        raise ValueError("tamListe bir mantıksal değer olmalıdır.")
    if tam_liste and not kayitlar:
        raise ValueError("Tam liste boş olamaz.")

    belgeler = []
    atlanan = []
    telefonlar = set()
    siciller = set()
    for sira, ham in enumerate(kayitlar, start=1):
        if not isinstance(ham, dict):
            if tam_liste:
                raise ValueError(f"{sira}. kayıt nesne olmalıdır.")
            atlanan.append({"neden": "kayıt sözlük değil"})
            continue
        th = str(ham.get("telefonHash") or "").strip().lower()
        tch = str(ham.get("tcSon6Hash") or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", th):
            atlanan.append({"ad": ham.get("ad"), "neden": "telefonHash geçersiz"})
            continue
        if not re.fullmatch(r"[0-9a-f]{64}", tch):
            atlanan.append({"ad": ham.get("ad"), "neden": "tcSon6Hash geçersiz"})
            continue
        if tam_liste:
            if not isinstance(ham["telefonHash"], str) or not isinstance(ham["tcSon6Hash"], str):
                raise ValueError(f"{sira}. kayıtta hash değerleri metin olmalıdır.")
            for alan, sinir in (("ad", 120), ("sicil", 40), ("birim", 80)):
                deger = ham.get(alan, "")
                if not isinstance(deger, str) or len(deger) > sinir:
                    raise ValueError(f"{sira}. kayıtta {alan} en fazla {sinir} karakterlik metin olmalıdır.")
            if not ham.get("ad", "").strip():
                raise ValueError(f"{sira}. kayıtta ad boş olamaz.")
            if not isinstance(ham.get("aktif", True), bool):
                raise ValueError(f"{sira}. kayıtta aktif bir mantıksal değer olmalıdır.")
            sicil = ham.get("sicil", "").strip().casefold()
            if th in telefonlar or (sicil and sicil in siciller):
                raise ValueError(f"{sira}. kayıtta telefon veya sicil tekrarlanıyor.")
            telefonlar.add(th)
            if sicil:
                siciller.add(sicil)

        belge = {
            "ad": str(ham.get("ad") or "")[:120],
            "sicil": str(ham.get("sicil") or "")[:40],
            "birim": str(ham.get("birim") or "")[:80],
            "tcSon6Hash": tch,
            "aktif": ham.get("aktif", True) is not False,
            "guncelleme": datetime.now(timezone.utc),
        }
        belgeler.append((th, belge))

    if tam_liste and atlanan:
        raise ValueError(f"Tam listede {len(atlanan)} geçersiz kayıt var. {atlanan[0]['neden']}.")

    db = _db()
    kadro = db.collection("kadro")
    if tam_liste:
        from firebase_admin import firestore as fs

        @fs.transactional
        def _esitle(tx):
            # Eski belgelerde aktif alanı bulunmayabilir.
            pasifler = [
                belge.reference
                for belge in kadro.select(["aktif"]).stream(transaction=tx)
                if belge.id not in telefonlar and (belge.to_dict() or {}).get("aktif", True)
            ]
            for th, belge in belgeler:
                tx.set(kadro.document(th), belge, merge=True)
            simdi = datetime.now(timezone.utc)
            for ref in pasifler:
                tx.update(ref, {"aktif": False, "guncelleme": simdi})
            return len(pasifler)

        pasiflestirilen = _esitle(db.transaction())
        return {
            "yazilan": len(belgeler), "atlanan": [],
            "pasiflestirilen": pasiflestirilen, "tamListe": True,
        }

    for baslangic in range(0, len(belgeler), 400):
        batch = db.batch()
        for th, belge in belgeler[baslangic:baslangic + 400]:
            batch.set(kadro.document(th), belge, merge=True)
        batch.commit()
    return {"yazilan": len(belgeler), "atlanan": atlanan}
