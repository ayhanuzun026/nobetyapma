"""Aylık saat yükü, ek nöbet sırası ve aynı kişiye yığılan görevlerin maliyeti."""

from utils import canonicalize_role_name


def saat_yuku_cezalari(model, h, saatler, arz, bantlar, sinirlar, alt_sinirlar, agirlik, adim):
    """Dar saat bandı herkes için tutmadığında da uç yükleri azalt.

    Birim, kullanılan saatlerin ortak bölenidir. Varsayılan saatlerde
    ilk 8 saatlik sapmadan sonraki her 8 saat dört kat maliyetlidir.
    En ağır günün birden çok türü varsa (ör. özel gün ve cumartesi)
    aynı havuzdan sayılır. Elle girilmiş ve kilitli günler yerinde kalır.
    """
    kullanilan = {tip: saat for tip, saat in saatler.items() if arz[tip]}
    if len(set(kullanilan.values())) < 2:
        return []
    en_agir = max(kullanilan.values())
    agir_tipler = [tip for tip, saat in kullanilan.items() if saat == en_agir]
    adaylar = [pid for pid in sinirlar if (pid, 'saat') in bantlar]
    uygun = {pid for pid in adaylar if any(sinirlar[pid][tip] for tip in agir_tipler)}
    payda = sum(agirlik[pid] for pid in uygun)
    agir_arz = sum(arz[tip] for tip in agir_tipler) - sum(
        alt_sinirlar[pid][tip] for pid in sinirlar if pid not in uygun for tip in agir_tipler
    )
    cezalar = []
    for pid in adaylar:
        alt, ust = (s // adim for s in bantlar[pid, 'saat'])
        yuk = sum((saat // adim) * h[pid, tip] for tip, saat in kullanilan.items())
        tavan = max(alt, sinirlar[pid]['saat'] // adim)
        fark = model.NewIntVar(0, tavan, f'saat_sapma_{pid}')
        model.Add(fark >= yuk - ust)
        model.Add(fark >= alt - yuk)
        uc = model.NewIntVar(0, tavan, f'saat_uc_{pid}')
        model.Add(uc >= fark - 1)
        cezalar.extend([fark, 3 * uc])
        if pid in uygun and payda:
            # Kişinin ağırlığına düşen pay yukarı yuvarlanır. Sınırı
            # aşmak gerektiğinde görev boş kalmaz, yalnızca puan düşer.
            hak = (agir_arz * agirlik[pid] + payda - 1) // payda
            fazla = model.NewIntVar(0, sinirlar[pid]['toplam'], f'agir_gun_fazla_{pid}')
            model.Add(fazla >= sum(h[pid, tip] for tip in agir_tipler) - hak)
            cezalar.append(2 * fazla)
    return cezalar


def tercih_puani(oncelikli, otomatik, gun_sayisi, yukler, slot_sayisi, besinci=None):
    """Seçilen hedefleri korurken otomatik eşleşmeleri görev yüküyle tart."""
    # Bir otomatik ortak gün ikinci nöbetten değerli, üçüncüden daha ucuz.
    # Her görev en çok 2+5+10 ve iki rolün toplamında bir puan daha tutar.
    katsayi = 4 if yukler else 1
    aralik = katsayi * len(otomatik) * gun_sayisi + 1
    if yukler:
        aralik += 18 * slot_sayisi * gun_sayisi
    once = sum(oncelikli)
    if besinci:
        puan, tavan = besinci
        once = once * (tavan + 1) + puan
    return once * aralik + katsayi * sum(otomatik) - sum(yukler)


def _besinci_sirasi(kvc, eylul, normal):
    """Öncelikli turlar. İki ekip de payını alınca kalan sıra normal personelde."""
    kalan = {
        'KVC': max(1, kvc // 2) if kvc else 0,
        '2 EYLUL': max(1, round(eylul * 2 / 5)) if eylul else 0,
        'normal': normal,
    }
    tur = ('KVC', 'normal', 'KVC', '2 EYLUL', 'KVC')
    sira = []
    while kalan['KVC'] or kalan['2 EYLUL']:
        for ekip in tur:
            if kalan[ekip]:
                sira.append(ekip)
                kalan[ekip] -= 1
        tur = ('normal', 'KVC', '2 EYLUL')
    return sira


def _ekip_pay_puani(model, sira, besler):
    """Her beşinci nöbet en fazla bir sırayı doldurur. Sıralar zorunlu değildir."""
    haklar = {'KVC': [], '2 EYLUL': [], 'normal': []}
    puan, tavan = 0, 0
    for i, ekip in enumerate(sira):
        dolu = model.NewBoolVar(f'besinci_sira_{i}')
        haklar[ekip].append(dolu)
        # Azalan puanlar ilk sıraları önce doldurur. Uygun kişi yoksa
        # bir sonraki sıra öne geçer, ekibin payını aşmak da mümkündür.
        agirlik = len(sira) + 1 - i
        puan += agirlik * dolu
        tavan += agirlik
    for ekip, siralar in haklar.items():
        if siralar:
            model.Add(sum(siralar) <= sum(besler[ekip]))
    # Öncelikli turlarda sayılmamış her normal personele bir puan.
    normal = besler.get('normal', [])
    return puan + sum(normal) - sum(haklar['normal']), tavan + len(normal) - len(haklar['normal'])


def _rotasyon_farklari(uyeler):
    """Kişiyi yalnız kendi ekibiyle kıyasla. Eksik geçmiş ortalamada kalır."""
    yukler = {}
    for p in uyeler:
        if p.besinci_nobet_yuku is None:
            continue
        # 0–11 arası yakınlık farkı yalnız yüzdeler eşitse sırayı belirler.
        yakinlik = 12 - p.son_besinci_nobet_ay_farki if p.son_besinci_nobet_ay_farki else 0
        yukler[p.id] = 12 * p.besinci_nobet_yuku + yakinlik
    if not yukler:
        return {}
    ortalama = round(sum(yukler.values()) / len(yukler))
    return {pid: ortalama - yuk for pid, yuk in yukler.items()}


def besinci_nobet_tercihi(model, kisiler, toplamlar, bantlar, kilitli_ids):
    """Önce ekiplerin payını, sonra her ekibin kendi içindeki rotasyonu gözet."""
    ekipler = {}
    for p in kisiler:
        # Kilitli hedefler aylık bantlara girmez ama ekibin payını tüketir.
        kilitli = p.id in kilitli_ids and sum(p.hedef_tipler.values()) in (4, 5)
        if not kilitli and bantlar.get((p.id, 'toplam')) != (4, 5):
            continue
        ekip = canonicalize_role_name(p.kisitli_gorev) or 'normal'
        if ekip == 'IKI EYLUL':
            ekip = '2 EYLUL'
        ekipler.setdefault(ekip, []).append(p)

    sira = _besinci_sirasi(len(ekipler.get('KVC', ())), len(ekipler.get('2 EYLUL', ())),
                           len(ekipler.get('normal', ())))
    besler = {}
    rotasyon, rotasyon_tavani = 0, 0
    for ekip, uyeler in ekipler.items():
        farklar = _rotasyon_farklari(uyeler)
        sirada = ekip in sira
        besler[ekip] = []
        for p in uyeler:
            fark = farklar.get(p.id, 0)
            if not sirada and not fark:
                continue
            bes = model.NewBoolVar(f'besinci_{p.id}')
            model.Add(toplamlar[p.id] >= 5).OnlyEnforceIf(bes)
            model.Add(toplamlar[p.id] <= 4).OnlyEnforceIf(bes.Not())
            besler[ekip].append(bes)
            rotasyon += fark * bes if fark > 0 else -fark * bes.Not()
            rotasyon_tavani += abs(fark)

    if not sira:
        return (rotasyon, rotasyon_tavani) if rotasyon_tavani else None
    pay, pay_tavani = _ekip_pay_puani(model, sira, besler)
    # Geçmiş farkı bir ekibin payını başka ekibe aktaramaz.
    carpan = rotasyon_tavani + 1
    return pay * carpan + rotasyon, pay_tavani * carpan + rotasyon_tavani


def gorev_yuku_cezasi(model, pid, roller, gun_sayisi):
    """Mavi Kod ve AMATEM'i ayrı say, üçüncü ve sonraki nöbetleri daha pahalı tut."""
    sayilar = {}
    for rol, adet in roller.items():
        ad = canonicalize_role_name(rol)
        if ad in ('MAVI KOD', 'AMATEM'):
            sayilar[ad] = sayilar.get(ad, 0) + adet
    cezalar = []
    for rol, sayi in sayilar.items():
        # Aynı rolün tüm sütunları ve elle sabitlenen nöbetler sayıya dahil.
        for esik, agirlik in ((1, 2), (2, 5), (3, 10)):
            fazla = model.NewIntVar(0, gun_sayisi, f'yuk_{pid}_{rol}_{esik}')
            model.Add(fazla >= sayi - esik)
            cezalar.append(fazla * agirlik)
    if len(sayilar) == 2:
        ortak = model.NewIntVar(0, gun_sayisi, f'yuk_toplam_{pid}')
        model.Add(ortak >= sum(sayilar.values()) - 2)
        cezalar.append(ortak)
    return cezalar
