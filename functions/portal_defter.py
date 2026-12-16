"""Kapanış raporunun tek kaynağı sunucudaki etkin portal bildirimleridir."""

from firebase_admin import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

import kadro_portal as kp


def _satirlar(belgeler, yil, ay):
    kisiler = {}
    for belge in belgeler:
        veri = belge.to_dict()
        if (veri.get("yil"), veri.get("ay")) != (yil, ay):
            raise ValueError("Dönem uyuşmuyor.")
        etkin = veri if veri.get("durum") == "onaylandi" else veri.get("oncekiOnay")
        if not etkin or etkin.get("tur") not in kp.GECERLI_TURLER:
            continue
        kisi = veri.get("kadroDocId")
        ad = (veri.get("ad") or "").strip()
        if not kisi or not ad:
            raise ValueError("Kadro bilgisi eksik.")
        if kisi not in kisiler:
            kisiler[kisi] = {"ad": ad, **{tur: set() for tur in kp.GECERLI_TURLER}}
        satir = kisiler[kisi]
        satir[etkin["tur"]].update(kp.gunleri_dogrula(etkin.get("gunler"), yil, ay))
    for satir in kisiler.values():
        for tur in kp.GECERLI_TURLER:
            satir[tur] = sorted(satir[tur])
    return sorted(kisiler.values(), key=lambda s: kp.normal_ad(s["ad"]))


def kapanis_satirlari(yil, ay):
    db = firestore.client()
    belge_id = f"{yil:04d}-{ay:02d}"
    donem = db.collection("mazeret_donemleri").document(belge_id)
    sorgu = (db.collection("mazeret_bildirimleri")
             .where(filter=FieldFilter("yil", "==", yil))
             .where(filter=FieldFilter("ay", "==", ay))
             .select(["kadroDocId", "ad", "yil", "ay", "tur", "gunler", "durum", "oncekiOnay"]))

    @firestore.transactional
    def oku(tx):
        # Yönetici erken kapattığında dönem belgesi silinir. Tarihi henüz
        # gelmemiş veya halen açık bir defter için kapanış raporu hazırlanmaz.
        ayar = donem.get(transaction=tx)
        if ayar.exists:
            d = ayar.to_dict()
            if not kp._donem_gecerli(belge_id, d) or d["bitis"] > kp._simdi():
                raise kp.BildirimEngeli(409, "Önce seçili ayın mazeret defterini kapatın.")
        return _satirlar(tx.get(sorgu), yil, ay)

    return oku(db.transaction(read_only=True))
