"""Kapanış için etkin portal kayıtlarını aynı ayın elle girilen günleriyle birleştir."""

from collections import Counter, defaultdict
from firebase_admin import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

import kadro_portal as kp


def _satirlar(belgeler, yil, ay):
    satirlar, _ = _rapor_satirlari(belgeler, yil, ay)
    return satirlar


def _cizelge_satirlari(veri, yil, ay):
    """Ay belgesindeki elle girilen günleri ve sonradan boşaltılan hücreleri ayır."""
    ayarlar = veri.get("ayarlar")
    kisiler, izler = veri.get("personelListesi"), veri.get("portalIzleri", [])
    if (not isinstance(ayarlar, dict) or (str(ayarlar.get("yil")), str(ayarlar.get("ay"))) != (str(yil), str(ay))
            or not isinstance(kisiler, list) or not isinstance(izler, list)
            or not all(isinstance(p, dict) for p in kisiler)):
        raise ValueError("Çizelge dönemi veya personel bilgisi geçersiz.")
    satirlar = manuel_satirlari_dogrula({"yil": yil, "ay": ay, "satirlar": [
        {"ad": p.get("ad"), "sicil": str(p.get("sicil") or ""),
         **{tur: p.get(alan, []) for tur, alan in kp._GUN_ALANLARI.items()}}
        for p in kisiler
    ]}, yil, ay)
    aktarilan = defaultdict(lambda: defaultdict(set))
    for iz in izler:
        if not isinstance(iz, dict):
            raise ValueError("Portal izi geçersiz.")
        pid = kp.cizelge_kisi_anahtari(iz.get("pid"))
        tur, ref, gunler = iz.get("tur") or "mazeret", iz.get("ref"), iz.get("gunler")
        if (pid is None or tur not in kp.GECERLI_TURLER or not isinstance(ref, str)
                or not ref or not isinstance(gunler, list)):
            raise ValueError("Portal izi geçersiz.")
        if gunler:
            for gun in kp.gunleri_dogrula(gunler, yil, ay):
                aktarilan[pid][tur, gun].add(ref)

    kimlikler = [kp.cizelge_kisi_anahtari(p.get("id")) for p in kisiler]
    tekrarlar = Counter(kimlikler)
    for pid, satir in zip(kimlikler, satirlar):
        if pid not in aktarilan:
            continue
        if tekrarlar[pid] > 1:
            raise ValueError("Portal izine ait çizelge satırı belirsiz.")
        iz = aktarilan[pid]
        dolu = {g for tur in kp.GECERLI_TURLER for g in satir[tur]}
        satir["bosaltildi"] = {(tur, gun): refs for (tur, gun), refs in iz.items() if gun not in dolu}
        # Kaynağı portal olan hücreleri yalnız hâlâ geçerli bir onay doldurabilir.
        for tur in kp.GECERLI_TURLER:
            satir[tur] = [g for g in satir[tur] if (tur, g) not in iz]
    return satirlar


def _manuel_gunleri_ekle(hedef, ek, oncelik, referanslar):
    """Yalnız iki geçerli kaynağın farklı işaretlerini Excel için uzlaştır."""
    portal = {g: tur for tur in kp.GECERLI_TURLER for g in hedef[tur]}
    for (tur, gun), izler in ek.get("bosaltildi", {}).items():
        # Aynı gün için yeni bir onay geldiyse eski iz onu gizlememeli.
        if portal.get(gun) == tur and referanslar[gun].issubset(izler):
            hedef.setdefault("farklar", {})[gun] = (tur, None)
            if oncelik == "cizelge":
                hedef[tur].remove(gun)
    for tur in kp.GECERLI_TURLER:
        for gun in ek[tur]:
            eski = portal.get(gun)
            if eski and eski != tur:
                hedef.setdefault("farklar", {})[gun] = (eski, tur)
                if oncelik != "cizelge":
                    continue
                hedef[eski].remove(gun)
            hedef[tur].add(gun)


def _rapor_satirlari(belgeler, yil, ay, manuel=None, *, oncelik=None, cizelge=None):
    kisiler = {}
    siciller = {}
    referanslar = defaultdict(lambda: defaultdict(set))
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
                not_gunleri = [] if kp._not_sadece_mi(veri) else kp.gunleri_dogrula(veri.get("gunler"), yil, ay)
            except ValueError:
                not_gunleri = None
            if not_gunleri is not None:
                notlar.append({
                    "ad": ad, "yil": yil, "ay": ay, "tur": veri.get("tur"),
                    "gunler": not_gunleri, "durum": veri.get("durum"),
                    "referans": veri.get("referans") or "", "not": not_metni.strip(),
                })
        etkin = veri if veri.get("durum") == "onaylandi" else veri.get("oncekiOnay")
        if not etkin or etkin.get("tur") not in kp.GECERLI_TURLER:
            continue
        if kp._not_sadece_mi(veri):
            # Bağımsız notlar takvimde boş personel satırı açmaz.
            continue
        if not kisi or not ad:
            raise ValueError("Kadro bilgisi eksik.")
        if kisi not in kisiler:
            kisiler[kisi] = {"ad": ad, **{tur: set() for tur in kp.GECERLI_TURLER}}
        sicil = str(veri.get("sicil") or "").strip()
        if sicil:
            if siciller.get(kisi, sicil) != sicil:
                raise ValueError("Kayıtlardaki siciller uyuşmuyor.")
            siciller[kisi] = sicil
        satir = kisiler[kisi]
        etkin_gunler = kp.gunleri_dogrula(etkin.get("gunler"), yil, ay)
        if any(not satir[t].isdisjoint(etkin_gunler) for t in kp.GECERLI_TURLER if t != etkin["tur"]):
            raise ValueError("Portal bildirimleri kendi içinde çakışıyor.")
        satir[etkin["tur"]].update(etkin_gunler)
        if cizelge is not None:
            ref = etkin.get("referans")
            for gun in etkin_gunler:
                referanslar[kisi][gun].add(ref if isinstance(ref, str) else None)
    satirlar = list(kisiler.values())
    if cizelge is not None:
        manuel = _cizelge_satirlari(cizelge, yil, ay)
    if manuel:
        adlar = Counter(kp.normal_ad(s["ad"]) for s in manuel)
        numaralar = Counter(s["sicil"] for s in manuel if s["sicil"])
        eslesenler = set()
        for ek in manuel:
            dolu = any(ek[t] for t in kp.GECERLI_TURLER)
            if not dolu and cizelge is None:
                continue
            # Aynı adlı kişileri birleştirme. Sicil yalnızca eşleştirme için
            # kullanılır, Excel'e veya notlar sayfasına aktarılmaz.
            ad, sicil = kp.normal_ad(ek["ad"]), ek["sicil"]
            adaylar = [k for k, s in siciller.items() if s == sicil] if sicil else []
            if sicil and numaralar[sicil] != 1:
                raise ValueError("Çizelgede aynı sicil birden çok kez kullanılmış.")
            if not adaylar and ad and adlar[ad] == 1:
                adaylar = [k for k, s in kisiler.items() if kp.normal_ad(s["ad"]) == ad
                           and (not sicil or k not in siciller)]
            if len(adaylar) == 1:
                kisi = adaylar[0]
                if kisi in eslesenler:
                    raise ValueError("Bir portal kaydı birden fazla çizelge satırıyla eşleşti.")
                eslesenler.add(kisi)
                _manuel_gunleri_ekle(kisiler[kisi], ek, oncelik, referanslar[kisi])
            elif dolu:
                satirlar.append({"ad": ek["ad"], **{tur: set(ek[tur]) for tur in kp.GECERLI_TURLER}})
        if cizelge is not None:
            # Yalnız dolu bir kadro varsa eşleşmeyen portal başvurularını
            # ayrı göster. Çizelgesi henüz olmayan ayda tüm onaylar korunur.
            for kisi in kisiler.keys() - eslesenler:
                satir = kisiler[kisi]
                satir["eslesmedi"] = True
                satir["farklar"] = {g: (tur, None) for tur in kp.GECERLI_TURLER for g in satir[tur]}
                if oncelik == "cizelge":
                    for tur in kp.GECERLI_TURLER:
                        satir[tur].clear()
    farklar = [s["farklar"] for s in satirlar if "farklar" in s]
    if farklar and oncelik not in ("cizelge", "portal"):
        bos = sum(tur is None for s in satirlar if not s.get("eslesmedi")
                  for _, tur in s.get("farklar", {}).values())
        eksik = sum(len(s["farklar"]) for s in satirlar if s.get("eslesmedi"))
        detay = f"Çizelgede {bos} gün boş. " if bos else ""
        if eksik:
            detay += f"{eksik} gün için personel eşleşmedi. "
        raise kp.BildirimEngeli(
            409, f"{len(farklar)} kişide toplam {sum(map(len, farklar))} gün için portal ve çizelge farklı. "
                 f"{detay}Excel'de hangi kaynağı kullanmak istediğinizi seçin.",
            "DEFTER_TUR_FARKI",
        )
    for satir in satirlar:
        for tur in kp.GECERLI_TURLER:
            satir[tur] = sorted(satir[tur])
    notlar.sort(key=lambda n: (kp.normal_ad(n["ad"]), n["gunler"][0] if n["gunler"] else 0,
                               n["tur"], n["referans"]))
    return sorted(satirlar, key=lambda s: kp.normal_ad(s["ad"])), notlar


def kapanis_satirlari(yil, ay):
    return kapanis_raporu(yil, ay)[0]


def manuel_satirlari_dogrula(raw, yil, ay):
    """Yönetici panelindeki son takvim durumunu Excel satırlarına dönüştürür.

    Bu veri yalnızca yetkili `mazeret_excel` çağrısından gelir. Kimlik,
    iletişim ve portal anahtarları özellikle dışarıda bırakılır.
    """
    if (not isinstance(raw, dict) or set(raw) != {"yil", "ay", "satirlar"}
            or (raw["yil"], raw["ay"]) != (yil, ay)
            or not isinstance(raw["satirlar"], list) or len(raw["satirlar"]) > 1000):
        raise ValueError("Elle girilen personel listesi geçersiz.")
    sonuc = []
    for satir in raw["satirlar"]:
        if (not isinstance(satir, dict) or set(satir) - {"ad", "sicil", *kp.GECERLI_TURLER}
                or not isinstance(satir.get("ad"), str) or not isinstance(satir.get("sicil", ""), str)):
            raise ValueError("Elle girilen personel satırı geçersiz.")
        ad = str(satir.get("ad") or "").strip()
        if not ad or len(ad) > 200:
            raise ValueError("Elle girilen personel adları geçersiz.")
        temiz = {"ad": ad, "sicil": satir.get("sicil", "").strip()}
        gun_sahipleri = {}
        for tur in ("mazeret", "yillik", "nobetizni"):
            ham = satir.get(tur, [])
            if not isinstance(ham, list):
                raise ValueError("Elle girilen günler liste olmalı.")
            gunler = kp.gunleri_dogrula(ham, yil, ay) if ham else []
            for gun in gunler:
                eski = gun_sahipleri.get(gun)
                if eski and eski != tur:
                    raise ValueError("Elle girilen personel günlerinde çakışma var.")
                gun_sahipleri[gun] = tur
            temiz[tur] = gunler
        sonuc.append(temiz)
    return sonuc


def kapanis_raporu(yil, ay, manuel=None, *, oncelik=None, cizelge_uid=None):
    """Defter, yönetici çizelgesi ve onayları aynı okuma işleminde al."""
    db = firestore.client()
    belge_id = f"{yil:04d}-{ay:02d}"
    donem = db.collection("mazeret_donemleri").document(belge_id)
    sorgu = (db.collection("mazeret_bildirimleri")
             .where(filter=FieldFilter("yil", "==", yil))
             .where(filter=FieldFilter("ay", "==", ay))
             .select(["kadroDocId", "ad", "sicil", "yil", "ay", "tur", "gunler", "durum", "oncekiOnay",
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
        cizelge = None
        if cizelge_uid:
            ref = db.collection("users").document(cizelge_uid).collection("months").document(f"{yil}_{ay}")
            belge = ref.get(transaction=tx, field_paths=["ayarlar.yil", "ayarlar.ay", "personelListesi", "portalIzleri"])
            if belge.exists:
                cizelge = belge.to_dict()
        return _rapor_satirlari(tx.get(sorgu), yil, ay, manuel, oncelik=oncelik, cizelge=cizelge)

    return oku(db.transaction(read_only=True))
