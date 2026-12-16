"""Aylık mesai tercihi. Tarihli izin veya atama oluşturmaz."""

from datetime import timedelta

from firebase_admin import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

import kadro_portal as kp


TERCIHLER = ("izin", "mesai")


def listele(bildirim_id):
    sorgu = (kp._db().collection("mesai_tercihleri")
             .where(filter=FieldFilter("bildirimId", "==", bildirim_id))
             .select(["bildirimId", "yil", "ay", "tercih"]))
    sonuc = []
    for belge in sorgu.stream():
        veri = belge.to_dict()
        if veri.get("bildirimId") != bildirim_id or veri.get("tercih") not in TERCIHLER:
            continue
        yil, ay = kp.yil_ay_dogrula(veri.get("yil"), veri.get("ay"))
        sonuc.append({"yil": yil, "ay": ay, "tercih": veri["tercih"]})
    return sorted(sonuc, key=lambda satir: (satir["yil"], satir["ay"]))


def kaydet(token, yil, ay, tercih):
    if (type(yil) is not int or type(ay) is not int or not 2000 <= yil <= 2200
            or not 1 <= ay <= 12 or tercih not in (*TERCIHLER, "")):
        raise kp.BildirimEngeli(400, "Geçerli bir dönem ve tercih seçin.")
    oturum = kp.token_dogrula(token)
    if not oturum:
        raise kp.BildirimEngeli(401, "Oturumunuz sona erdi. Lütfen tekrar giriş yapın.")
    pid, surum = oturum
    db = kp._db()
    donem = f"{yil:04d}-{ay:02d}"
    kadro_ref = db.collection("kadro").document(pid)
    hesap_ref = db.collection("portal_hesaplari").document(pid)
    ay_ref = db.collection("mazeret_donemleri").document(donem)

    @firestore.transactional
    def yaz(tx):
        kayitlar = {belge.reference.path: belge.to_dict() or {}
                    for belge in tx.get_all([kadro_ref, hesap_ref, ay_ref])}
        kadro, hesap = kayitlar[kadro_ref.path], kayitlar[hesap_ref.path]
        if not kp.oturum_gecerli(kadro, hesap, surum):
            raise kp.BildirimEngeli(401, "Oturumunuz sona erdi. Lütfen tekrar giriş yapın.")
        kimlik = hesap["bildirimId"]
        ref = db.collection("mesai_tercihleri").document(f"{kimlik}_{donem}")
        eski = ref.get(transaction=tx).to_dict() or {}
        simdi = kp._simdi()
        if not kp.donem_acik_mi(donem, kayitlar[ay_ref.path], simdi):
            raise kp.BildirimEngeli(409, "Bu ayın defteri kapalı. Lütfen yöneticinize başvurun.",
                                     "DONEM_KAPALI", donem)
        if eski.get("tercih", "") != tercih:
            if tercih:
                tx.set(ref, {
                    "bildirimId": kimlik, "yil": yil, "ay": ay, "tercih": tercih,
                    "ad": kadro["ad"], "sicil": kadro.get("sicil", ""),
                    "zaman": simdi, "expireAt": simdi + timedelta(days=kp.BILDIRIM_TTL_GUN),
                })
            else:
                tx.delete(ref)
        return {"ok": True, "yil": yil, "ay": ay, "tercih": tercih}

    return kp.islemi_calistir(db, yaz)
