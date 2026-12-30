"""Hedef planı ve son çizelgenin ortak, yumuşak tarih tercihleri."""

# Birim, idealden bir gün daha kısa veya uzun aralığın maliyetidir.
NOBET_IZNI_ONCESI = 13
YEDI_GUNDE_UCUNCU = 12
YILLIK_IZIN_ONCESI_CUMA = 8
PERSEMBE_PAZAR = 5


def yerlesim_cezalari(model, p, kisi_gun, gun_tipleri, hedef_toplam=None, gun_sayisi=None):
    """Kişi-gün ifadeleri üzerinde maliyet üretir, nöbeti zorunlu kılmaz.

    Hedef aşamasında istekleri, çok yakın nöbetleri ve üçlü yığılmaları
    değerlendir. Sayı belli olunca haftalık dağılımı ve uzun boşlukları da ölç.
    """
    son = gun_sayisi if gun_sayisi is not None else max(gun_tipleri, default=0)
    if not son or hedef_toplam == 0:
        return []
    onceki = p.onceki_ay_nobetleri
    ilk = min(onceki, default=1)
    # Kısmi kapasite modellerinde gün tipi veya atama değişkeni eksik olabilir.
    nobet = {g: kisi_gun.get((p.id, g), 0) for g in range(1, son + 1)}
    # Önceki ayın bilinen son iki günü yalnızca aralık hesabına katılır.
    nobet.update({g: int(g in onceki) for g in range(ilk, 1)})
    cezalar = []

    def hafta_gunu(gun, sira, tip):
        # Resmî tatil sebebiyle gündeki saat tipi değişse de takvim değişmez.
        if p.ayin_ilk_hafta_gunu is not None:
            return (p.ayin_ilk_hafta_gunu + gun - 1) % 7 == sira
        return gun_tipleri.get(gun) == tip

    izinler = p.izin_turleri or {}
    for gun, tur in izinler.items():
        if not 1 < gun <= son:
            continue
        if tur == 'nobet_izni' and gun - 1 not in p.mazeret_gunleri:
            cezalar.append(NOBET_IZNI_ONCESI * (1 - nobet[gun - 1]))
        if tur == 'izin' and izinler.get(gun - 1) != 'izin':
            # Cumartesi, pazar veya pazartesi başlayan yıllık izin.
            for cuma in range(max(1, gun - 3), gun):
                if hafta_gunu(cuma, 4, 'cum'):
                    cezalar.append(YILLIK_IZIN_ONCESI_CUMA * nobet[cuma])

    if hedef_toplam == 1 and not onceki:
        return cezalar

    for pazar in range(max(1, ilk + 3), son + 1):
        persembe = pazar - 3
        if not hafta_gunu(pazar, 6, 'pzr') or not hafta_gunu(persembe, 3, 'prs'):
            continue
        ikisi = model.NewBoolVar(f'persembe_pazar_{p.id}_{pazar}')
        model.Add(ikisi >= nobet[persembe] + nobet[pazar] - 1)
        cezalar.append(PERSEMBE_PAZAR * ikisi)

    # Yalnız haftalık maliyet, 3 ve 7 gün arayla yazılan iki aralığa
    # 5 ve 5 günle aynı puanı verir. Beş günlük pencerelerle ikinciyi seç.
    for bas in range(ilk - 3, son):
        alt, ust = max(bas, ilk), min(bas + 4, son)
        if ust < 1:
            continue
        eski_fazla = int(alt == -1 and len(onceki) == 2)
        yakin = model.NewIntVar(0, 4, f'bes_gunde_yakin_{p.id}_{bas}')
        model.Add(yakin >= sum(nobet[g] for g in range(alt, ust + 1)) - 1 - eski_fazla)
        cezalar.append(yakin if hedef_toplam is None else 2 * yakin)

    # Sabit 1–7, 8–14 bloklarında gözden kaçan 7, 10, 13 gibi dizileri
    # her başlangıçtan say. Yedi günlük bu ölçü hedef aşamasında üçüncü
    # nöbetten başlar. Hiçbir toplam üst sınırı bu tercihten türetilmez.
    if hedef_toplam is None:
        for bas in range(ilk, son - 5):
            fazla = model.NewIntVar(0, 5, f'yedi_gun_fazla_{p.id}_{bas}')
            model.Add(fazla >= sum(nobet[g] for g in range(bas, bas + 7)) - 2)
            cezalar.append(YEDI_GUNDE_UCUNCU * fazla)
        return cezalar

    # Kenarlarda da aynı mesafeye aynı maliyet için kısa pencereleri
    # takvim sınırında kırp. d gün aralıklı ardışık iki nöbet, 7-d adet
    # pencerede fazlalık üretir. Üçüncü nöbet tam pencerede ek ceza alır.
    for bas in range(ilk - 5, son):
        alt, ust = max(bas, ilk), min(bas + 6, son)
        if ust < 1:
            continue
        sayi = sum(nobet[g] for g in range(alt, ust + 1))
        # Bir istisna ile önceki iki günde de çalışmışsa, yalnız eski
        # atamalardan gelen kısa aralığı yeniden puanlama.
        eski_fazla = int(alt == -1 and len(onceki) == 2)
        maliyet = model.NewIntVar(0, 6 + YEDI_GUNDE_UCUNCU * 5, f'yedi_gun_yuk_{p.id}_{bas}')
        model.Add(maliyet >= sayi - 1 - eski_fazla)
        if ust - alt == 6:
            model.Add(maliyet >= sayi - 1 - eski_fazla + YEDI_GUNDE_UCUNCU * (sayi - 2))
        cezalar.append(maliyet)

    # İdeal aralığın yaklaşık 1,5 katını aşan boşluk her ek gün için bir
    # puan alır. Ay başı ve sonuna da yay, ay dışındaki boş günleri sayma.
    if hedef_toplam >= 2:
        pencere = max(5, round(1.5 * son / hedef_toplam))
        for bas in range(1, son - pencere + 2):
            bos = model.NewBoolVar(f'uzun_bosluk_{p.id}_{bas}')
            model.Add(bos + sum(nobet[g] for g in range(bas, bas + pencere)) >= 1)
            cezalar.append(bos)
    return cezalar
