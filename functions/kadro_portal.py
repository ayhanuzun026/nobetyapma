"""
Mazeret Portalı — personelin kendi mazeret/izin bildirimini girmesi.

Portal KİMLİK DOĞRULAMASIZ çalışır (personelin Google hesabı yoktur). Bunun
yerine "telefon + TC son 6 hane" çifti kadro kaydıyla eşleştirilir:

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
import logging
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
GECERLI_TURLER = ("mazeret", "yillik", "rapor")
ILERI_AY_SAYISI = 2          # bu ay + önümüzdeki 2 ay
BILDIRIM_TTL_GUN = 400       # Firestore TTL alanı

# Hız sınırları. Doğrulamada yalnız BAŞARISIZ denemeler sayılır (kendi şifresini
# yanlış hatırlayan kişi kilitlenmesin); gönderimde her istek sayılır.
DOGRULA_HATA_LIMIT = 6       # telefon başına / saat
DOGRULA_IP_HATA_LIMIT = 20   # IP başına / saat
BILDIR_TELEFON_LIMIT = 3     # telefon başına / gün
BILDIR_IP_LIMIT = 10         # IP başına / saat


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
        if isinstance(ham, bool):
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


def ay_penceresi(simdi: datetime | None = None) -> list[tuple[int, int]]:
    """Bu ay + önümüzdeki ILERI_AY_SAYISI ay."""
    simdi = simdi or datetime.now(TR_TZ)
    sonuc = []
    for i in range(ILERI_AY_SAYISI + 1):
        indeks = simdi.year * 12 + (simdi.month - 1) + i
        sonuc.append((indeks // 12, indeks % 12 + 1))
    return sonuc


def ay_gecerli_mi(yil: int, ay: int, simdi: datetime | None = None) -> bool:
    return (yil, ay) in set(ay_penceresi(simdi))


def yil_ay_dogrula(ham_yil, ham_ay, simdi: datetime | None = None) -> tuple[int, int]:
    if isinstance(ham_yil, bool) or isinstance(ham_ay, bool):
        raise ValueError("Geçersiz yıl/ay değeri.")
    try:
        yil = int(ham_yil)
        ay = int(ham_ay)
    except (TypeError, ValueError):
        raise ValueError("Geçersiz yıl/ay değeri.") from None
    if not (1 <= ay <= 12):
        raise ValueError(f"Geçersiz ay değeri: {ay}")
    if not ay_gecerli_mi(yil, ay, simdi):
        izinli = ", ".join(f"{y}-{a:02d}" for y, a in ay_penceresi(simdi))
        raise ValueError(
            f"{yil}-{ay:02d} için bildirim alınmıyor. Şu an alınan aylar: {izinli}."
        )
    return yil, ay


# ------------------------------------------------------------------
# Referans kodu ve doğrulama token'ı
# ------------------------------------------------------------------

def referans_uret() -> str:
    """6 karakter, karışabilecek harfler (0/O, 1/I) çıkarılmış."""
    return "".join(secrets.choice(REFERANS_ALFABE) for _ in range(6))


def token_uret(kadro_doc_id: str, simdi: datetime | None = None) -> str:
    """TC son 6'yı form boyunca taşımamak için kısa ömürlü HMAC token."""
    simdi = simdi or datetime.now(TR_TZ)
    son = int(simdi.timestamp()) + TOKEN_TTL_DK * 60
    imza = hmac.new(
        tuz(), f"{kadro_doc_id}|{son}".encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return f"{kadro_doc_id}.{son}.{imza}"


def token_dogrula(token, simdi: datetime | None = None) -> str | None:
    """Geçerliyse kadro doc id'sini döndürür, değilse None."""
    if not isinstance(token, str):
        return None
    parcalar = token.split(".")
    if len(parcalar) != 3:
        return None
    doc_id, son_ham, imza = parcalar
    if not re.fullmatch(r"[0-9a-f]{64}", doc_id) or not re.fullmatch(r"[0-9a-f]{64}", imza):
        return None
    try:
        son = int(son_ham)
    except ValueError:
        return None
    simdi = simdi or datetime.now(TR_TZ)
    if son < int(simdi.timestamp()):
        return None
    beklenen = hmac.new(
        tuz(), f"{doc_id}|{son}".encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(beklenen, imza):
        return None
    return doc_id


def bildirim_imzasi(kadro_doc_id: str, yil: int, ay: int, gunler, tur: str) -> str:
    """Aynı bildirimin iki kez kaydedilmesini engelleyen deterministik doc id.

    Günler sıralanır: seçim sırası farklı olsa da aynı bildirim aynı imzayı üretir.
    """
    gun_metni = ",".join(str(g) for g in sorted(gunler))
    icerik = f"{kadro_doc_id}|{yil}|{ay}|{gun_metni}|{tur}"
    return hashlib.sha256(icerik.encode("utf-8")).hexdigest()[:32]


# ------------------------------------------------------------------
# Firestore erişimi (tembel)
# ------------------------------------------------------------------

def _db():
    from firebase_admin import firestore as fs
    return fs.client()


def _simdi() -> datetime:
    return datetime.now(TR_TZ)


def kadro_bul(telefon: str, tc6: str) -> dict | None:
    """Telefon + TC son 6 eşleşiyorsa kadro kaydını döndürür, aksi halde None."""
    th = tel_hash(telefon)
    dokuman = _db().collection("kadro").document(th).get()
    if not dokuman.exists:
        return None
    veri = dokuman.to_dict() or {}
    if not veri.get("aktif", True):
        return None
    beklenen = str(veri.get("tcSon6Hash") or "")
    # compare_digest: eşleşme süresinden bilgi sızdırmaz
    if not hmac.compare_digest(beklenen, tc_son6_hash(telefon, tc6)):
        return None
    return {
        "id": th,
        "ad": str(veri.get("ad") or ""),
        "sicil": str(veri.get("sicil") or ""),
        "birim": str(veri.get("birim") or ""),
    }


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


def _hiz_ref(anahtar: str, pencere: str):
    # TUZ dahil: sayaç doc ID'si de ham telefonu geri çevrilebilir şekilde saklamasın
    doc_id = hashlib.sha256(
        tuz() + f"{anahtar}|{pencere}".encode("utf-8")
    ).hexdigest()[:32]
    return _db().collection("mazeret_hiz").document(doc_id)


def _sayac_degeri(dokuman) -> int:
    if not dokuman.exists:
        return 0
    try:
        return int((dokuman.to_dict() or {}).get("sayac", 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def hiz_sayac(anahtar: str, pencere: str) -> int:
    return _sayac_degeri(_hiz_ref(anahtar, pencere).get())


def _sayac_artir(anahtar: str, pencere: str, limit: int | None = None) -> int:
    """Yalnız okunan sürüm hâlâ geçerliyse yaz. Limit dolmuşsa sıfır döndür."""
    from google.api_core.exceptions import Conflict, FailedPrecondition, NotFound

    db = _db()
    ref = _hiz_ref(anahtar, pencere)
    for deneme in range(6):
        snapshot = ref.get()
        mevcut = _sayac_degeri(snapshot)
        if limit is not None and mevcut >= limit:
            return 0
        simdi = datetime.now(timezone.utc)
        veri = {
            "sayac": mevcut + 1,
            "pencere": pencere,
            "guncelleme": simdi,
            "expireAt": simdi + timedelta(days=8),
        }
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


def bildirim_yaz(kadro: dict, yil: int, ay: int, gunler: list[int],
                 tur: str, notu: str, ip_h: str) -> dict:
    """
    Bildirimi kaydeder. Aynı içerik tekrar gönderilirse yeni kayıt açmaz,
    mevcut referansı döndürür (idempotent).
    """
    db = _db()
    doc_id = bildirim_imzasi(kadro["id"], yil, ay, gunler, tur)
    ref = db.collection("mazeret_bildirimleri").document(doc_id)
    from google.api_core.exceptions import Conflict, FailedPrecondition, NotFound
    from firebase_admin import firestore as fs

    # Aynı belgeyi ilk kez oluşturan istek kazanır. Yarışı kaybeden istek
    # o belgenin referansını okur. Reddedilen başvuruda sürümü de doğrula.
    for deneme in range(4):
        mevcut = ref.get()
        if mevcut.exists:
            veri = mevcut.to_dict() or {}
            if veri.get("durum") in ("bekliyor", "onaylandi"):
                return {
                    "referans": str(veri.get("referans") or "—"),
                    "durum": str(veri.get("durum") or "bekliyor"),
                    "tekrar": True,
                }

        referans = referans_uret()
        simdi = datetime.now(timezone.utc)
        yeni = {
            "kadroDocId": kadro["id"],
            "ad": kadro.get("ad") or "",
            "sicil": kadro.get("sicil") or "",
            "birim": kadro.get("birim") or "",
            "yil": yil,
            "ay": ay,
            "gunler": gunler,
            "tur": tur,
            "not": notu,
            "durum": "bekliyor",
            "referans": referans,
            "olusturma": simdi,
            "ipHash": ip_h,
            "expireAt": simdi + timedelta(days=BILDIRIM_TTL_GUN),
        }
        try:
            if mevcut.exists:
                ref.update(
                    {**yeni, "islemZamani": fs.DELETE_FIELD, "islemYapan": fs.DELETE_FIELD},
                    option=db.write_option(last_update_time=mevcut.update_time),
                )
            else:
                ref.create(yeni)
        except (Conflict, FailedPrecondition, NotFound):
            if deneme == 3:
                raise
            continue
        return {"referans": referans, "durum": "bekliyor", "tekrar": False}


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
            # Eski belgelerde aktif alanı yoksa kadro_bul da bunları aktif sayar.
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
