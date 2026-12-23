"""Yöneticinin açıkça seçtiği günleri çağıranın çizelgesi ve portala birlikte işle."""

from collections import defaultdict
from datetime import timedelta

from firebase_admin import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

import kadro_portal as kp


ALANLAR = {
    "mazeret": "mazeretler", "nobetizni": "nobetIzinleri", "yillik": "yillikIzinler",
    "egitim": "egitimler", "rapor": "raporlar", "sabit": "sabitler", "temizle": None, "tumunuTemizle": None,
}


def _girdi(veri):
    if set(veri) != {"yil", "ay", "revizyon", "tur", "cizelge", "kayitlar"}:
        raise ValueError("Çizelge işlemi eksik veya geçersiz.")
    yil, ay = kp.yil_ay_dogrula(veri["yil"], veri["ay"])
    if (not 2000 <= yil <= 2200 or type(veri["revizyon"]) is not int or veri["revizyon"] < 1
            or not isinstance(veri["tur"], str) or veri["tur"] not in ALANLAR
            or not isinstance(veri["cizelge"], list) or not 1 <= len(veri["cizelge"]) <= 1000
            or not isinstance(veri["kayitlar"], list) or not veri["kayitlar"]):
        raise ValueError("Çizelge günlerini ve kayıtları kontrol edin.")
    secili, beklenen = {}, {}
    for satir in veri["cizelge"]:
        if not isinstance(satir, dict) or set(satir) != {"pid", "gunler"}:
            raise ValueError("Geçersiz personel seçimi.")
        pid = kp.cizelge_kisi_anahtari(satir["pid"])
        if pid is None or pid in secili:
            raise ValueError("Geçersiz personel seçimi.")
        secili[pid] = set(kp.gunleri_dogrula(satir["gunler"], yil, ay))
    for b in veri["kayitlar"]:
        if not isinstance(b, dict) or set(b) != {"pid", "id", "tur", "referans", "gunler", "durum"}:
            raise ValueError("Geçersiz portal kaydı.")
        kp.yonetici_id_dogrula(b["id"])
        onceki = kp.duzeltme_dogrula(b, yil, ay)
        pid = kp.cizelge_kisi_anahtari(b["pid"])
        if (b["id"] in beklenen or onceki["durum"] != "onaylandi" or onceki["tur"] == veri["tur"]
                or pid not in secili or secili[pid].isdisjoint(onceki["gunler"])):
            raise ValueError("Yalnız seçilen günlerin onaylı kayıtları güncellenebilir.")
        beklenen[b["id"]] = (pid, onceki)
    return yil, ay, veri["tur"], secili, beklenen


def _sicil(kisi):
    return str(kisi.get("sicil") or "").strip()


def _eslesme(b, siciller, adlar):
    # Çizelgeyle aynı öncelik. Çelişen sicilleri ada bakarak birleştirme.
    sicil = _sicil(b)
    aday = siciller.get(sicil)
    if not aday:
        aday = adlar.get(kp.normal_ad(b.get("ad")), [])
        if sicil and len(aday) == 1 and _sicil(aday[0]):
            return None
    return aday[0] if len(aday) == 1 else None


def _iz_uyar(iz, pid, eski):
    return (kp.cizelge_kisi_anahtari(iz.get("pid")) == pid and iz.get("ref") == eski["referans"]
            and (iz.get("tur") or "mazeret") == eski["tur"])


def _degistir(p, gunler, tur):
    for alan in ALANLAR.values():
        if not alan or (tur == "tumunuTemizle" and alan == "sabitler"):
            continue
        onceki = p.get(alan) or []
        p[alan] = [g for g in onceki if int(g) not in gunler]
        if alan == ALANLAR[tur]:
            p[alan] = sorted([*p[alan], *gunler], key=int)


def uygula(uid, veri):
    """Tüm etkilenen talepleri ve ay revizyonunu aynı Firestore işleminde denetle."""
    if not uid:
        raise kp.BildirimEngeli(401, "Yönetici yetkisi gerekli.")
    yil, ay, tur, secili, beklenen = _girdi(veri)
    db = kp._db()
    donem_ref = db.collection("users").document(uid).collection("months").document(f"{yil}_{ay}")
    bildirimler = db.collection("mazeret_bildirimleri")
    sorgu = (bildirimler.where(filter=FieldFilter("yil", "==", yil))
              .where(filter=FieldFilter("ay", "==", ay)))

    @firestore.transactional
    def kaydet(tx):
        donem = donem_ref.get(transaction=tx).to_dict() or {}
        ayarlar = donem.get("ayarlar") or {}
        if (donem.get("_meta", {}).get("revision") != veri["revizyon"]
                or (str(ayarlar.get("yil")), str(ayarlar.get("ay"))) != (str(yil), str(ay))):
            raise kp.BildirimEngeli(409, "Çizelge değişti. Dönemi yenileyip tekrar deneyin.")
        personel = donem.get("personelListesi") or []
        kisiler = {kp.cizelge_kisi_anahtari(p.get("id")): p for p in personel}
        if None in kisiler or len(kisiler) != len(personel) or not secili.keys() <= kisiler.keys():
            raise kp._cakisma()
        siciller, adlar = defaultdict(list), defaultdict(list)
        for p in personel:
            if sicil := _sicil(p):
                siciller[sicil].append(p)
            if ad := kp.normal_ad(p.get("ad")):
                adlar[ad].append(p)
        izler = list(donem.get("portalIzleri") or [])
        belgeler = {d.id: d.to_dict() for d in tx.get(sorgu)}
        etkilenen, dolu = {}, {}
        for belge_id, eski in belgeler.items():
            sahip = eski.get("kadroDocId")
            ozet = kp._bildirim_ozeti(eski, sahip)
            if not ozet or not ozet["gunler"]:
                continue
            p = _eslesme(eski, siciller, adlar)
            pid = kp.cizelge_kisi_anahtari(p["id"]) if p else None
            for _, _, gun in kp._aktif_tarihler(ozet):
                dolu.setdefault((sahip, gun), set()).add(belge_id)
                if pid not in secili or gun not in secili[pid]:
                    continue
                if ozet["durum"] != "onaylandi":
                    raise kp.BildirimEngeli(409, "Bekleyen veya reddedilen değişikliği önce portalda inceleyin.")
                if ozet["tur"] == tur:
                    continue
                if (not sahip or belge_id not in beklenen or beklenen[belge_id][0] != pid
                        or any(ozet[k] != v for k, v in beklenen[belge_id][1].items())
                        or belge_id != kp.bildirim_imzasi(sahip, yil, ay, ozet["gunler"], ozet["tur"])):
                    raise kp._cakisma()
                etkilenen[belge_id] = (pid, eski, ozet)
        if etkilenen.keys() != beklenen.keys():
            raise kp._cakisma()

        zaman = kp._simdi()
        eklenecek, hareketler, yeni_izler = {}, [], []
        for belge_id, (pid, eski, ozet) in etkilenen.items():
            p = kisiler[pid]
            sahip = eski["kadroDocId"]
            gunler = set(ozet["gunler"])
            secim = gunler & secili[pid]
            if any(dolu[sahip, g] != {belge_id} for g in gunler):
                raise kp._cakisma()
            eslesen_izler = [i for i in izler if _iz_uyar(i, pid, ozet)]
            if len(eslesen_izler) > 1:
                raise kp._cakisma()
            iz = eslesen_izler[0] if eslesen_izler else None
            if iz and (not isinstance(iz.get("gunler"), list) or not gunler.issuperset(iz["gunler"])):
                raise kp._cakisma()
            # Yalnız ada dayanan bir eşleşme portalı değiştirmeye yetmez.
            if not (_sicil(p) and _sicil(p) == _sicil(eski)) and not (
                    iz and secim.issubset(iz["gunler"])):
                raise kp.BildirimEngeli(409, "Kayıt eşleştirilemedi. Talebi portal arşivinden düzenleyin.")
            if iz:
                izler.remove(iz)
            parcalar = []
            if gunler - secim:
                parcalar.append((ozet["tur"], sorted(gunler - secim)))
            if tur in kp.GECERLI_TURLER:
                parcalar.append((tur, sorted(secim)))
            if not parcalar:
                hareketler.append(kp._hareket(eski, sahip, belge_id, zaman, True, ozet, None))
            for i, (yeni_tur, yeni_gunler) in enumerate(parcalar):
                hedef = kp.bildirim_imzasi(sahip, yil, ay, yeni_gunler, yeni_tur)
                if hedef in belgeler or hedef in eklenecek:
                    raise kp._cakisma()
                yeni = {k: eski[k] for k in ("kadroDocId", "ad", "sicil", "birim", "yil", "ay") if k in eski}
                yeni.update(tur=yeni_tur, gunler=yeni_gunler, durum="onaylandi", otomatik=True,
                            referans=kp.referans_uret(), olusturma=zaman,
                            expireAt=zaman + timedelta(days=kp.BILDIRIM_TTL_GUN))
                if not i and eski.get("not"):
                    yeni["not"] = eski["not"]
                eklenecek[hedef] = yeni
                hareketler.append(kp._hareket(eski, sahip, hedef, zaman, True, ozet if not i else None, yeni))
                aktarilan = yeni_gunler if yeni_tur == tur else [g for g in yeni_gunler if iz and g in iz["gunler"]]
                if aktarilan:
                    yeni_izler.append({"pid": p["id"], "ref": yeni["referans"], "gunler": aktarilan,
                                       **({"tur": yeni_tur} if yeni_tur != "mazeret" else {})})
        if len(etkilenen) + len(eklenecek) + len(hareketler) + 1 > 500:
            raise kp.BildirimEngeli(400, "Çok fazla kayıt seçildi. İşlemi daha küçük gruplara ayırın.")
        for pid, gunler in secili.items():
            _degistir(kisiler[pid], gunler, tur)
        for belge_id in etkilenen:
            tx.delete(bildirimler.document(belge_id))
        for belge_id, kayit in eklenecek.items():
            tx.create(bildirimler.document(belge_id), kayit)
        for hareket in hareketler:
            tx.create(db.collection("mazeret_hareketleri").document(), hareket)
        revizyon = veri["revizyon"] + 1
        tx.update(donem_ref, {"personelListesi": personel, "portalIzleri": izler + yeni_izler,
                               "sonucSnapshot": None, "devirListesi": [],
                               "_meta": {"revision": revizyon, "version": 2, "updatedAt": firestore.SERVER_TIMESTAMP}})
        return {"ok": True, "revizyon": revizyon, "izler": izler + yeni_izler, "adet": len(etkilenen)}

    return kp.islemi_calistir(db, kaydet)
