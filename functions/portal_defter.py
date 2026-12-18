"""Kapanış raporunun tek kaynağı sunucudaki etkin portal bildirimleridir."""

from firebase_admin import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

import kadro_portal as kp


def _satirlar(belgeler, yil, ay):
    satirlar, _ = _rapor_satirlari(belgeler, yil, ay)
    return satirlar


def _rapor_satirlari(belgeler, yil, ay):
    kisiler = {}
    notlar = []
    for belge in belgeler:
        veri = belge.to_dict()
        if (veri.get("yil"), veri.get("ay")) != (yil, ay):
            raise ValueError("Dönem uyuşmuyor.")
        kisi = veri.get("kadroDocId")
        ad = (veri.get("ad") or "").strip()
        not_metni = veri.get("not")
        if (kisi and ad and veri.get("durum") in kp.BILDIRIM_DURUMLARI
                and veri.get("tur") in kp.GECERLI_TURLER and
                isinstance(not_metni, str) and not_metni.strip()):
            try:
                not_gunleri = kp.gunleri_dogrula(veri.get("gunler"), yil, ay)
            except ValueError:
                not_gunleri = None
            if not_gunleri:
                notlar.append({
                    "ad": ad, "yil": yil, "ay": ay, "tur": veri.get("tur"),
                    "gunler": not_gunleri, "durum": veri.get("durum"),
                    "referans": veri.get("referans") or "", "not": not_metni.strip(),
                })
        etkin = veri if veri.get("durum") == "onaylandi" else veri.get("oncekiOnay")
        if not etkin or etkin.get("tur") not in kp.GECERLI_TURLER:
            continue
        if not kisi or not ad:
            raise ValueError("Kadro bilgisi eksik.")
        if kisi not in kisiler:
            kisiler[kisi] = {"ad": ad, **{tur: set() for tur in kp.GECERLI_TURLER}}
        satir = kisiler[kisi]
        etkin_gunler = kp.gunleri_dogrula(etkin.get("gunler"), yil, ay)
        satir[etkin["tur"]].update(etkin_gunler)
    for satir in kisiler.values():
        for tur in kp.GECERLI_TURLER:
            satir[tur] = sorted(satir[tur])
    notlar.sort(key=lambda n: (kp.normal_ad(n["ad"]), n["gunler"][0], n["tur"], n["referans"]))
    return sorted(kisiler.values(), key=lambda s: kp.normal_ad(s["ad"])), notlar


def kapanis_satirlari(yil, ay):
    return kapanis_raporu(yil, ay)[0]


def kapanis_raporu(yil, ay):
    """Kapanan ayın takvim satırlarını ve personel notlarını birlikte okur."""
    db = firestore.client()
    belge_id = f"{yil:04d}-{ay:02d}"
    donem = db.collection("mazeret_donemleri").document(belge_id)
    sorgu = (db.collection("mazeret_bildirimleri")
             .where(filter=FieldFilter("yil", "==", yil))
             .where(filter=FieldFilter("ay", "==", ay))
             .select(["kadroDocId", "ad", "yil", "ay", "tur", "gunler", "durum", "oncekiOnay",
                      "not", "referans"]))

    @firestore.transactional
    def oku(tx):
        # Yönetici erken kapattığında dönem belgesi silinir. Tarihi henüz
        # gelmemiş veya halen açık bir defter için kapanış raporu hazırlanmaz.
        ayar = donem.get(transaction=tx)
        if ayar.exists:
            d = ayar.to_dict()
            if not kp._donem_gecerli(belge_id, d) or d["bitis"] > kp._simdi():
                raise kp.BildirimEngeli(409, "Önce seçili ayın mazeret defterini kapatın.")
        return _rapor_satirlari(tx.get(sorgu), yil, ay)

    return oku(db.transaction(read_only=True))
