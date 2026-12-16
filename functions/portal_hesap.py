"""Personel hesapları. Kod ve oturum değişiklikleri tek Firestore işleminde yapılır."""

import hashlib
import hmac
import re
import secrets
import time
from datetime import timedelta

from firebase_admin import firestore

import kadro_portal as kp
import portal_posta


KOD_SURESI = timedelta(minutes=15)
KURULUM_SURESI = timedelta(minutes=5)
KURULUM_HATASI = "İlk giriş doğrulanamadı. Bilgilerinizi kontrol edin veya şifrenizle giriş yapın."
PBKDF2_TEKRAR = 600_000
HESAPLAR = "portal_hesaplari"
HAREKETLER = "portal_hesap_hareketleri"
CIHAZLAR = "portal_cihazlari"
CIHAZ_SURESI = timedelta(days=30)


def _ms(zaman):
    return int(zaman.timestamp() * 1000) if zaman else None


def _kurulum_token(pid, kadro, bitis):
    # Oturum imzasından bağımsızdır. TC parmak izi belirteçte yer almaz.
    metin = f"ilk.{pid}.{bitis}"
    imza = hmac.digest(kp.tuz(), f"{metin}|{kp.kadro_bagi(kadro)}".encode(), "sha256").hex()
    return f"{metin}.{imza}"


def _kurulum_gecerli(token, pid, kadro, simdi):
    bitis = int(token.split(".")[2])
    return (simdi.timestamp() < bitis <= (simdi + KURULUM_SURESI).timestamp()
            and hmac.compare_digest(token, _kurulum_token(pid, kadro, bitis)))


def _sifre_ozeti(sifre, tuz, tekrar):
    biberli = hmac.digest(kp.tuz(), b"sifre|" + sifre.encode(), "sha256")
    return hashlib.pbkdf2_hmac("sha256", biberli, bytes.fromhex(tuz), tekrar).hex()


def _sifre_kaydet(hesap, sifre):
    tuz = secrets.token_hex(16)
    hesap["sifre"] = {"tuz": tuz, "tekrar": PBKDF2_TEKRAR,
                      "ozet": _sifre_ozeti(sifre, tuz, PBKDF2_TEKRAR)}
    hesap["surum"] = secrets.token_hex(16)


def _sifre_dogru(hesap, sifre):
    # Kurulmamış hesaplar için de aynı maliyetle karşılaştır.
    kayit = hesap.get("sifre", {})
    ozet = _sifre_ozeti(sifre, kayit.get("tuz", "0" * 32), kayit.get("tekrar", PBKDF2_TEKRAR))
    return hmac.compare_digest(ozet, kayit.get("ozet", ""))


def _kod_ozeti(pid, amac, kod):
    return hmac.digest(kp.tuz(), f"kod|{pid}|{amac}|{kod}".encode(), "sha256").hex()


def _kod_uret(hesap, pid, amac, simdi):
    kod = f"{secrets.randbelow(100_000_000):08d}"
    hesap[amac] = {"ozet": _kod_ozeti(pid, amac, kod), "bitis": simdi + KOD_SURESI}
    return kod


def _kod_dogru(hesap, pid, amac, kod, simdi):
    belge = hesap.get(amac, {})
    return (hmac.compare_digest(belge.get("ozet", ""), _kod_ozeti(pid, amac, kod))
            and belge["bitis"] > simdi)


def _eposta_durumu(hesap):
    if hesap.get("bekleyenEposta"):
        return "bekliyor"
    return "dogrulandi" if hesap.get("eposta") else "yok"


def _hesaplar(db):
    hesaplar = {doc.id: doc.to_dict() for doc in db.collection(HESAPLAR).select([
        "bag", "surum", "eposta", "bekleyenEposta", "sonKodZamani", "sonSifirlamaZamani",
    ]).stream()}
    sonuc = []
    for doc in db.collection("kadro").stream():
        kadro = doc.to_dict()
        hesap = hesaplar.get(doc.id, {})
        if hesap.get("bag") != kp.kadro_bagi(kadro):
            hesap = {}
        sonuc.append({
            "id": doc.id, "ad": kadro.get("ad", ""), "sicil": kadro.get("sicil", ""),
            "aktif": kadro.get("aktif", True), "kuruldu": bool(hesap.get("surum")),
            "epostaDurumu": _eposta_durumu(hesap), "sonKodZamani": _ms(hesap.get("sonKodZamani")),
            "sonSifirlamaZamani": _ms(hesap.get("sonSifirlamaZamani")),
        })
    return {"ok": True, "hesaplar": sonuc, "postaHazir": portal_posta.posta_hazir()}


def _ilk_hesap(db, tx, pid, kadro, eski):
    # Telefon devrinde eski bildirimler yeni kişinin takvimine taşınmamalı.
    # İlk kurulumda, önceki sürümün bildirimlerini de ad ve sicille doğrula.
    bildirim_id = pid
    if eski:
        bildirim_id = secrets.token_hex(32)
    else:
        sorgu = kp._takvim_sorgusu(db, pid).select(["ad", "sicil"])
        for belge in tx.get(sorgu):
            onceki = belge.to_dict()
            if (not onceki.get("ad") or kp.normal_ad(onceki["ad"]) != kp.normal_ad(kadro.get("ad"))
                    or (onceki.get("sicil") or "") != (kadro.get("sicil") or "")):
                bildirim_id = secrets.token_hex(32)
                break
    return {"bag": kp.kadro_bagi(kadro), "bildirimId": bildirim_id}


def _girdi(data):
    islem = data.get("islem")
    surum = None
    telefon = None
    if islem in ("eposta", "epostaDogrula"):
        oturum = kp.token_dogrula(data.get("token"))
        if not oturum:
            raise kp.BildirimEngeli(401, "Lütfen tekrar giriş yapın.")
        pid, surum = oturum
    elif islem == "kodOlustur":
        pid = data.get("id")
        if not isinstance(pid, str) or not re.fullmatch(r"[a-f0-9]{64}", pid):
            raise ValueError("Geçersiz personel kaydı.")
    elif islem == "aktivasyon":
        token = data.get("kurulumToken")
        if not isinstance(token, str) or not re.fullmatch(r"ilk\.[0-9a-f]{64}\.[0-9]{10}\.[0-9a-f]{64}", token):
            raise kp.BildirimEngeli(403, KURULUM_HATASI)
        pid = token.split(".")[1]
    elif islem in ("giris", "ilkGiris", "sifirla", "unuttum"):
        telefon = kp.telefon_normalize(data.get("telefon"))
        pid = kp.tel_hash(telefon)
    else:
        raise ValueError("Geçersiz hesap işlemi.")
    if islem in ("giris", "eposta", "aktivasyon", "sifirla"):
        sifre = data.get("sifre" if islem in ("giris", "eposta") else "yeniSifre")
        if not isinstance(sifre, str) or not 8 <= len(sifre) <= 128 or not sifre.strip():
            raise ValueError("Şifre 8 ile 128 karakter arasında olmalıdır.")
        sifre.encode()
    if islem in ("sifirla", "epostaDogrula"):
        kod = data.get("kod")
        if not isinstance(kod, str) or not re.fullmatch("[0-9]{8}", kod):
            raise ValueError("8 haneli kodu girin.")
    tc = kp.tc_son6_hash(telefon, kp.tc_son6_dogrula(data.get("tcSon6"))) if islem == "ilkGiris" else None
    if islem == "eposta" or (islem == "aktivasyon" and data.get("eposta")):
        adres = data.get("eposta")
        if not isinstance(adres, str) or len(adres) > 254 or not re.fullmatch(
                r"[a-zA-Z0-9._%+'-]{1,64}@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,63}", adres):
            raise ValueError("Geçerli bir e-posta adresi girin.")
    return pid, surum, tc


def _sayaclar(db, pid, ip_h, islem, simdi):
    if islem == "kodOlustur":
        return []
    saat = simdi.strftime("%Y%m%d%H")
    anahtar = "hesap:" + islem + ":"
    gonderim = islem in ("unuttum", "eposta")
    sinir = 3 if gonderim else kp.DOGRULA_HATA_LIMIT
    sonuc = [(kp._hiz_ref(anahtar + pid, saat, db), sinir)]
    if ip_h:
        sonuc.append((kp._hiz_ref(anahtar + "ip:" + ip_h, saat, db), 120 if gonderim else kp.DOGRULA_IP_HATA_LIMIT))
    return sonuc


def _oturum(pid, kadro, hesap, simdi, hatirlandi):
    token = kp.token_uret(pid, hesap["surum"], simdi)
    return {
        "ok": True, "token": token, "oturumBitis": int(token.split(".")[2]) * 1000,
        "ad": kadro.get("ad", ""), "birim": kadro.get("birim", ""),
        "bildirimId": hesap["bildirimId"], "epostaDurumu": _eposta_durumu(hesap),
        "hatirlandi": hatirlandi,
    }


def _cihaz_ref(db, cerez):
    if not isinstance(cerez, str) or not re.fullmatch(r"[a-f0-9]{64}", cerez):
        return None
    anahtar = hmac.digest(kp.tuz(), b"cihaz|" + cerez.encode(), "sha256").hex()
    return db.collection(CIHAZLAR).document(anahtar)


def _cihaz_isle(db, cihaz, cikis):
    """Yenileme ilk girişte belirlenen süreyi uzatmaz. Geçersiz cihazları sil."""
    @firestore.transactional
    def oku(tx):
        belge = next(tx.get_all([cihaz]))
        if not belge.exists:
            return None
        veri = belge.to_dict()
        simdi = kp._simdi()
        if not cikis and veri["expireAt"] > simdi:
            pid = veri["hesapId"]
            kadro_ref = db.collection("kadro").document(pid)
            hesap_ref = db.collection(HESAPLAR).document(pid)
            kayitlar = {doc.reference.path: doc.to_dict() or {} for doc in tx.get_all([kadro_ref, hesap_ref])}
            kadro, hesap = kayitlar[kadro_ref.path], kayitlar[hesap_ref.path]
            if kp.oturum_gecerli(kadro, hesap, veri["surum"]):
                return _oturum(pid, kadro, hesap, simdi, True)
        tx.delete(cihaz)
        return None

    sonuc = kp.islemi_calistir(db, oku) if cihaz else None
    if cikis:
        return {"ok": True, "hatirlandi": False}
    if not sonuc:
        raise kp.BildirimEngeli(401, "Lütfen tekrar giriş yapın.")
    return sonuc


def islem_yap(data, ip_h, uid=None, *, cerez=None, yeni_cerez=None):
    """Kimlik doğrulama, kurtarma ve tek kullanımlık yönetici kodları."""
    islem = data.get("islem")
    if islem in ("hesaplar", "kodOlustur") and not uid:
        raise kp.BildirimEngeli(401, "Yönetici yetkisi gerekli.")
    db = kp._db()
    if islem == "hesaplar":
        return _hesaplar(db)
    cihaz = _cihaz_ref(db, cerez)
    if islem in ("hatirla", "cikis"):
        return _cihaz_isle(db, cihaz, islem == "cikis")
    try:
        pid, surum, tc = _girdi(data)
    except UnicodeError:
        raise kp.BildirimEngeli(400, "Geçersiz karakter.") from None
    except ValueError as exc:
        raise kp.BildirimEngeli(400, str(exc)) from None
    if islem in ("unuttum", "eposta") and not portal_posta.posta_hazir():
        raise kp.BildirimEngeli(503, "E-posta gönderimi kapalı. Şifrenizi yenilemek için yöneticinizden kod alın.")
    kadro_ref = db.collection("kadro").document(pid)
    ref = db.collection(HESAPLAR).document(pid)
    deneme = 0
    yeni_sifre = {}

    @firestore.transactional
    def kaydet(tx):
        nonlocal deneme
        # Eşzamanlı denemeler aynı belgeyi tekrar kilitlemesin. Her seferinde
        # güncel hesap, kod, süre ve sayaçlar yeniden doğrulanır.
        if deneme:
            time.sleep(secrets.randbelow(400 * deneme) / 1000)
        deneme += 1
        simdi = kp._simdi()
        sayaclar = _sayaclar(db, pid, ip_h, islem, simdi)
        # E-posta eklerken yanlış şifreler giriş limitine, başarılı gönderimler
        # bağımsız posta kotasına yazılır. Ortak ağdan doğru girişler engellenmez.
        giris = _sayaclar(db, pid, ip_h, "giris", simdi) if islem == "eposta" else []
        tumu = sayaclar + giris
        belgeler = {doc.reference.path: doc for doc in tx.get_all(
            [kadro_ref, ref, *(s[0] for s in tumu)]
        )}
        kadro = belgeler[kadro_ref.path].to_dict() or {}
        eski = belgeler[ref.path].to_dict() or {}
        hesap = eski if eski.get("bag") == kp.kadro_bagi(kadro) else {}
        aktif = bool(kadro and kadro.get("aktif", True))
        if surum and not kp.oturum_gecerli(kadro, hesap, surum):
            raise kp.BildirimEngeli(401, "Lütfen tekrar giriş yapın.")
        if any(kp._sayac_degeri(belgeler[r.path]) >= limit for r, limit in tumu):
            if islem == "unuttum":
                return {"ok": True}, None
            raise kp.BildirimEngeli(429, "Deneme sınırına ulaştınız. Bir saat sonra tekrar deneyin.")

        def say(kotalar):
            for r, _ in kotalar:
                sayac = kp._sayac_degeri(belgeler[r.path]) + 1
                tx.set(r, kp._sayac_belgesi(sayac, simdi.strftime("%Y%m%d%H"), simdi))

        def hata(mesaj):
            # Sayaçlar da işleme ait. Hata, kayıt tamamlandıktan sonra yükseltilir.
            say(giris or sayaclar)
            return kp.BildirimEngeli(403, mesaj), None

        def hareket(eylem, yonetici):
            tx.create(db.collection(HAREKETLER).document(), {
                "hesapId": pid, "zaman": simdi, "eylem": eylem, "yoneticiUid": yonetici,
            })

        posta = None
        sonuc = {"ok": True}
        kuruldu = bool(hesap.get("sifre") or hesap.get("surum"))
        if islem == "ilkGiris":
            eslesme = hmac.compare_digest(kadro.get("tcSon6Hash", ""), tc)
            if not aktif or kuruldu or not eslesme:
                return hata(KURULUM_HATASI)
            bitis = int((simdi + KURULUM_SURESI).timestamp())
            return {"ok": True, "kurulumToken": _kurulum_token(pid, kadro, bitis)}, None
        if islem == "kodOlustur":
            if not aktif:
                raise kp.BildirimEngeli(409, "Personel bulunamadı veya aktif değil.")
            if not kuruldu:
                raise kp.BildirimEngeli(409, "Şifre oluşturulmamış. Personel ilk giriş ekranını kullanabilir.")
            hesap.pop("postaKod", None)
            kod = _kod_uret(hesap, pid, "yoneticiKod", simdi)
            hesap.update(sonKodZamani=simdi, yoneticiUid=uid)
            hareket("sifirlaKodu", uid)
            sonuc.update(kod=kod, amac="sifirla", bitis=_ms(hesap["yoneticiKod"]["bitis"]))
        elif islem in ("giris", "eposta"):
            if not _sifre_dogru(hesap, data["sifre"]) or not aktif:
                return hata("Telefon numarası veya şifre hatalı.")
            if islem == "eposta":
                say(sayaclar)
        elif islem == "unuttum":
            say(sayaclar)
            # Dışarıya her zaman aynı yanıt. Yönetici kodu varken e-posta
            # sıfırlaması onu iptal edemez veya önüne geçemez.
            if (not aktif or not kuruldu or not hesap.get("eposta")
                    or hesap.get("yoneticiKod", {}).get("bitis", simdi) > simdi):
                return sonuc, None
            kod = _kod_uret(hesap, pid, "postaKod", simdi)
            posta = hesap["eposta"], kod, "sifirla"
        elif islem == "epostaDogrula":
            if not _kod_dogru(hesap, pid, "dogrulamaKod", data["kod"], simdi):
                return hata("Doğrulama kodu geçersiz veya süresi dolmuş.")
            hesap["eposta"] = hesap.pop("bekleyenEposta")
            hesap.pop("dogrulamaKod")
            hesap.pop("postaKod", None)
        else:
            if islem == "aktivasyon":
                if not aktif or kuruldu or not _kurulum_gecerli(data["kurulumToken"], pid, kadro, kp._simdi()):
                    return hata(KURULUM_HATASI)
                # Önceki sürümde yönetici kodu hazırlanmışsa yalnız bildirim
                # kimliğini koru. Kod ve diğer bekleyen alanları devralma.
                if hesap.get("bildirimId"):
                    hesap = {"bag": hesap["bag"], "bildirimId": hesap["bildirimId"]}
                else:
                    hesap = _ilk_hesap(db, tx, pid, kadro, eski)
                yonetici = False
            else:
                yonetici = _kod_dogru(hesap, pid, "yoneticiKod", data["kod"], simdi)
                if not aktif or not kuruldu or not (yonetici or _kod_dogru(hesap, pid, "postaKod", data["kod"], simdi)):
                    return hata("Bilgiler veya kod geçersiz ya da kodun süresi dolmuş.")
            if not yeni_sifre:
                _sifre_kaydet(yeni_sifre, data["yeniSifre"])
            hesap.update(yeni_sifre)
            hareket(islem, hesap.get("yoneticiUid") if yonetici else None)
            for alan in ("yoneticiKod", "postaKod", "dogrulamaKod", "bekleyenEposta"):
                hesap.pop(alan, None)
            if islem == "sifirla":
                hesap["sonSifirlamaZamani"] = simdi
                if yonetici:
                    hesap.pop("eposta", None)

        if islem in ("aktivasyon", "eposta") and data.get("eposta") and portal_posta.posta_hazir():
            hesap["bekleyenEposta"] = data["eposta"]
            kod = _kod_uret(hesap, pid, "dogrulamaKod", simdi)
            posta = data["eposta"], kod, "dogrula"
        if islem != "giris":
            tx.set(ref, hesap)
        if islem in ("eposta", "epostaDogrula"):
            sonuc.update(epostaDurumu=_eposta_durumu(hesap))
        if islem in ("aktivasyon", "giris"):
            if cihaz:
                tx.delete(cihaz)
            if yeni_cerez:
                tx.create(_cihaz_ref(db, yeni_cerez), {
                    "hesapId": pid, "surum": hesap["surum"], "expireAt": simdi + CIHAZ_SURESI,
                })
            sonuc = _oturum(pid, kadro, hesap, simdi, bool(yeni_cerez))
        return sonuc, posta

    sonuc, posta = kp.islemi_calistir(db, kaydet)
    if isinstance(sonuc, kp.BildirimEngeli):
        raise sonuc
    if posta:
        # SMTP yalnız başarılı işlem sonrasında, işlem tekrarlarının dışında çağrılır.
        try:
            gitti = portal_posta.kod_gonder(*posta)
        except Exception:
            gitti = False
        if islem != "unuttum":
            sonuc["epostaGonderildi"] = bool(gitti)
    return sonuc
