"""Günlük ekip sınırlarını ve destek tercihlerini hedef ve çizelgede ortak uygula."""

from utils import canonicalize_role_name, normalize_id


KVC_GUNLUK_SINIR = 2


def kvc_uyeleri(personeller, gorev_kisitlamalari=None):
    """Üyelik ana göreve bağlıdır; taşma, istisna ve destek ayarı bunu değiştirmez."""
    roller = {
        normalize_id(pid): k.get("gorevAdi") if isinstance(k, dict) else k
        for pid, k in (gorev_kisitlamalari or {}).items()
    }
    return {
        p.id for p in personeller
        if canonicalize_role_name(p.kisitli_gorev or roller.get(normalize_id(p.id))) == "KVC"
    }


def kvc_gunluk_sinirlari(uyeler, gunler, kisi_gun):
    """Hedef, kapasite ve çizelge modellerinde kişi-gün tüm sütunları kapsar."""
    if len(uyeler) <= KVC_GUNLUK_SINIR:
        return
    sirali = sorted(uyeler, key=str)
    for gun in gunler:
        yield sum(kisi_gun[pid, gun] for pid in sirali) <= KVC_GUNLUK_SINIR


def kvc_sabit_atama_hatasi(gun, sayi):
    return (f"{gun}. gün KVC ekibinden {sayi} kişi sabitlenmiş. "
            f"Tüm görevlerde aynı gün en fazla {KVC_GUNLUK_SINIR} KVC çalışanı olabilir. "
            "Manuel atamaları veya hücre kilitlerini kontrol edin.")


def ekip_gruplari(personeller):
    gruplar = {}
    for p in personeller:
        if p.ekip_destegi is not None and p.kisitli_gorev:
            grup = gruplar.setdefault(p.kisitli_gorev, (set(), p.ekip_destegi))
            grup[0].add(p.id)
    return gruplar


def ekip_destek_puani(model, gruplar, gunler, kisi_gun, rol_atamalari):
    """Önce ana görev, sonra iki farklı ekip üyesi olan günler, sonra görev tercihi.

    Her kişi günde en fazla bir görev tutar. Bir günlük destek için aynı
    ekipten hem ana sütunda biri hem de en az bir başka nöbetçi gerekir.
    Hiçbir görev yetkisi veya zorunlu ekip alt sınırı eklenmez.
    """
    if not gruplar:
        return None

    def var_mi(degiskenler, ad):
        if not degiskenler:
            return 0
        var = model.NewBoolVar(ad)
        model.AddMaxEquality(var, degiskenler)
        return var

    # Bir üst öncelikteki tek günü alt önceliklerin tümüyle bile takas etme.
    taban = len(gruplar) * len(gunler) + 1
    puanlar = []
    for ana, (uyeler, tercihler) in gruplar.items():
        gunluk_puanlar = []
        for gun in gunler:
            etiket = f'ekip_{ana}_{gun}'
            secimler = [a for pid in uyeler for a in rol_atamalari(pid, gun)]
            ana_var = var_mi([x for rol, x in secimler if rol == ana], etiket + '_ana')
            toplam = sum(kisi_gun[pid, gun] for pid in uyeler)
            iki = model.NewBoolVar(etiket + '_iki')
            model.Add(toplam >= 2).OnlyEnforceIf(iki)
            model.Add(toplam <= 1).OnlyEnforceIf(iki.Not())
            destek = model.NewBoolVar(etiket + '_destek')
            model.AddMinEquality(destek, [ana_var, iki])
            model.Add(ana_var + destek <= toplam)
            gunluk_puanlar.append(ana_var + destek)
            puanlar.append(ana_var * taban ** 3 + destek * taban ** 2)
            eslesmeler = []
            for i, rol in enumerate(tercihler):
                eslesmeler.extend(x for r, x in secimler if r == rol)
                uygun = var_mi(eslesmeler, f'{etiket}_tercih_{i}')
                tercih = model.NewBoolVar(f'{etiket}_karsilandi_{i}')
                model.AddMinEquality(tercih, [destek, uygun])
                puanlar.append(tercih * (taban if i == 0 else 1))
        # Aylık sayıya göre ulaşılabilir destek günlerini aramadan da sınırla.
        model.Add(sum(gunluk_puanlar) <= sum(kisi_gun[pid, g] for pid in uyeler for g in gunler))
    return sum(puanlar)


def ekip_destek_raporu(personeller, atamalar, gun_sayisi):
    """Optimizasyon aşamasından bağımsız olarak gerçek hücreleri say."""
    sonuc = []
    for ana, (uyeler, tercihler) in ekip_gruplari(personeller).items():
        gunler = {g: [] for g in range(1, gun_sayisi + 1)}
        for a in atamalar:
            if a['personel_id'] in uyeler:
                gunler[a['gun']].append(a)
        rapor = dict(gorev=ana, destekli_gunler=[], tek_kisi_gunleri=[], ana_eksik_gunler=[],
                     tercih_sayilari=[0] * len(tercihler))
        for g, atananlar in gunler.items():
            if not any(a['gorev_base'] == ana for a in atananlar):
                rapor['ana_eksik_gunler'].append(g)
            elif len({a['personel_id'] for a in atananlar}) < 2:
                rapor['tek_kisi_gunleri'].append(g)
            else:
                rapor['destekli_gunler'].append(g)
                for i, rol in enumerate(tercihler):
                    if any(a['gorev_base'] == rol for a in atananlar):
                        rapor['tercih_sayilari'][i] += 1
                        break
        sonuc.append(rapor)
    return sonuc
