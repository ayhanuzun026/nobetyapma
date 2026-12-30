// Çalışma listesi için tarayıcıda çalışan, giriş çizelgesini değiştirmeyen planlayıcı.
(() => {
  'use strict';
  const varsayilan = {
    nobet:'08:00-08:00', mazeretler:'', yillikIzinler:'İzin- Rapor', nobetIzinleri:'Nöbet İzni',
    egitimler:'Eğitim', raporlar:'Rapor', ertesi:'__'
  };
  // Tam izin ve rapor metinleri Excel şablonunda 8 saat sayılır.
  const tatilKodlari = Object.freeze({yillikIzinler:'İ', raporlar:'R'});
  function gunMetni(tatil, tur, metinler) {
    return tatil && tatilKodlari[tur] ? tatilKodlari[tur] : metinler[tur];
  }
  const temelBicimler = {
    nobet:         {renk:'FFFFFF', kalin:true},
    mazeretler:    {renk:'FFC000', kalin:false},
    yillikIzinler: {renk:'FFFF00', kalin:true},
    nobetIzinleri: {renk:'00B0F0', kalin:true},
    otomatikNobetIzinleri: {renk:'B7DEE8', kalin:true},
    egitimler:     {renk:'E0F2FE', kalin:true},
    raporlar:      {renk:'FF0000', kalin:true},
    tatil:         {renk:'BFBFBF'}
  };
  // Tarayıcıda saklanan tercihlerden yalnızca geçerli renkleri ve kalınlıkları al.
  function bicimler(tercih) {
    return Object.fromEntries(Object.entries(temelBicimler).map(([tur, temel]) => {
      const secim = tercih?.[tur];
      const renk = typeof secim?.renk === 'string' ? secim.renk.replace(/^#/,'').toUpperCase() : '';
      const stil = {renk:/^[0-9A-F]{6}$/.test(renk) ? renk : temel.renk};
      if ('kalin' in temel) stil.kalin = typeof secim?.kalin === 'boolean' ? secim.kalin : temel.kalin;
      return [tur, stil];
    }));
  }

  function tatilMi(hafta, gun, tatiller = []) {
    return hafta === 0 || hafta === 6 || tatiller.includes(gun);
  }

  // Nöbet ve nöbet ertesi dahil, izin veya başka özel kaydı olmayan günlerin zemini.
  function gunRengi(tatil, tur, stiller) {
    if (tatil && (!tur || tur === 'nobet')) return stiller.tatil.renk;
    return stiller[tur]?.renk || null;
  }

  // Zeminin bağıl parlaklığına göre daha yüksek kontrast veren yazıyı seç.
  function yaziRengi(renk) {
    const [r,g,b] = [0,2,4].map(i => {
      const v = parseInt(renk.slice(i,i+2),16)/255;
      return v <= .04045 ? v/12.92 : ((v+.055)/1.055)**2.4;
    });
    return .2126*r + .7152*g + .0722*b > .179 ? '000000' : 'FFFFFF';
  }
  const izinSaati = 8;
  const sayi = n => Math.round(n * 100) / 100;

  function vardiya(metin) {
    const m = /^(\d{1,2})[:.](\d{2})\s*[-–—]\s*(\d{1,2})[:.](\d{2})$/.exec(String(metin).trim());
    if (!m || +m[1] > 23 || +m[2] > 59 || +m[3] > 23 || +m[4] > 59) return null;
    const bas = +m[1]*60 + +m[2], bit = +m[3]*60 + +m[4];
    return {bas, dakika:bit - bas + (bit <= bas ? 1440 : 0)};
  }

  function sabahMi(metin) {
    const v = vardiya(metin);
    return !!v && v.bas < 12*60;
  }

  // Şablondaki mesai katsayılarına göre tahmin. Farklı bir kurumda kişi bazında
  // bakiye verilebilir. Excel'in formüllerine ve toplamlarına yazılmaz.
  const saatler = new Map([
    ['07:45-16:15',8], ['07:45-13:00',5], ['07:45-12:15',8], ['09:15-16:15',8],
    ['07:45-20:15',12], ['12:00-16:15',8], ['İzin-Rapor',8], ['Rapor',8], ['Eğitim',8],
    ['İdari İzin',8], ['Geçici Görevlendirme',8], ['Sendika İzni',8], ['Refakat izni',8]
  ]);
  function sabitMetni(metin) {
    return String(metin).trim().replace(/\s*[-–—]\s*/g, '-');
  }
  function saatHesapla(metin) {
    const s = sabitMetni(metin).replaceAll('.', ':');
    const vardiyaKodu = /^\d:/.test(s) ? '0' + s : s;
    return saatler.get(vardiyaKodu) ?? sayi((vardiya(s)?.dakika || 0) / 60);
  }

  // İzin eklediğimiz günün iki tarafındaki kesintisiz boşluğu ölç.
  // İlerideki hafta sonu, tatil ve önceden verilen izinler de hesaba girer.
  function boslukUygun(s, i) {
    let uzunluk = 1;
    for (const yon of [-1, 1]) {
      let j = i + yon;
      while (j >= 0 && j < s.calisma.length && !s.calisma[j]) {
        if (++uzunluk > 4) return false;
        j += yon;
      }
      if (j < 0) uzunluk += Number(s.kisi.oncekiBos || 0);
      if (j >= s.calisma.length) uzunluk += Number(s.kisi.sonrakiBos || 0);
    }
    return uzunluk <= 4;
  }

  function hesapla({yil, ay, gunSayisi, tatiller = [], hedefler = [], metinler = {},
    saat, kisiler, elleMesai = [], bicimler:tercih}) {
    if (!Number.isInteger(yil) || !Number.isInteger(ay) || ay < 1 || ay > 12 ||
        !Number.isInteger(gunSayisi) || gunSayisi < 1 || gunSayisi > new Date(yil,ay,0).getDate()) {
      throw new Error('Çalışma listesi dönemi geçersiz.');
    }
    if (!kisiler?.length || kisiler.some(k => k.id == null) ||
        new Set(kisiler.map(k => String(k.id))).size !== kisiler.length) {
      throw new Error('Personel kimliklerini kontrol edin.');
    }
    const m = {...varsayilan,...metinler};
    const izinMetinleri = new Set([m.yillikIzinler,m.raporlar,varsayilan.yillikIzinler,varsayilan.raporlar,'Yİ','Rp'].map(sabitMetni));
    const tatilIzinleri = new Set([...izinMetinleri,...Object.values(tatilKodlari)]);
    const stiller = bicimler(tercih);
    const resmi = tatiller.map(Number);
    const kilitler = new Set(elleMesai);
    const uyarilar = [];
    const gunler = Array.from({length:gunSayisi}, (_, i) => {
      const gun = i+1, hafta = new Date(yil,ay-1,gun).getDay();
      const tatil = tatilMi(hafta, gun, resmi);
      const hedef = tatil ? 0 : Number(hedefler[i]);
      if (!Number.isSafeInteger(hedef) || hedef < 0) throw new Error(gun + '. gün için minimum personel sayısı girin.');
      return {gun,tatil,hedef,ilk:0,sabah:0,izin:0,ozel:0,eksik:0};
    });
    const yuk = saat == null || saat === '' ? gunler.filter(g=>!g.tatil).length*8 : Number(saat);
    if (!Number.isFinite(yuk) || yuk < 0) throw new Error('Aylık çalışma saatini kontrol edin.');

    const ekip = kisiler.map((kisi,sira) => {
      const {ad, id, ana} = kisi;
      const mesai = String(kisi.mesai || '07:45-16:15').trim();
      const calisma = [], aday = [], mazeret = [];
      let toplam = 0, ertesi = !!kisi.oncekiNobet, donus = !!kisi.oncekiIzin;
      const hucreler = gunler.map(({gun,tatil}, i) => {
        const isaretler = new Set(kisi.gunler?.[i] || []);
        const nobet = isaretler.has('nobet');
        const mz = isaretler.has('mazeretler');
        const sabit = kisi.sabit?.[i];
        // Tarihli nöbet izni sabit kayıttır. Saat ve mevcut sınırları yalnızca dağıtımda uygulanır.
        const diger = [...isaretler].filter(t => t !== 'mazeretler' && t !== 'nobet');
        const sabitIzin = !nobet && !diger.length && !ertesi && sabit &&
          (tatil ? tatilIzinleri : izinMetinleri).has(sabitMetni(sabit));
        const izin = isaretler.has('yillikIzinler') || isaretler.has('raporlar') || sabitIzin;
        const ilkIsGunu = donus && !tatil && !izin;
        const uyar = mesaj => uyarilar.push(ad + ' · ' + gun + '. gün · ' + mesaj);
        const normal = !nobet && !diger.length && !ertesi && !tatil;
        let metin = '', kalin = false, saatDegeri = 0;
        let renk = gunRengi(tatil, diger[0] || (nobet ? 'nobet' : null), stiller);
        if (nobet || diger.length) {
          const turler = nobet ? ['nobet',...diger] : diger;
          metin = turler.map(t => gunMetni(tatil,t,m)).filter(Boolean).join('\n');
          kalin = turler.some(t => stiller[t].kalin);
          if (nobet) saatDegeri = saatHesapla(m.nobet);
          else if (!isaretler.has('nobetIzinleri') && !(tatil && izin)) saatDegeri = 8;
          if (turler.length > 1) uyar('Aynı gündeki sabit kayıtları kontrol edin.');
          if (ertesi && nobet) uyar('Nöbet ertesi tekrar nöbet var.');
        } else if (ertesi) {
          metin = m.ertesi;
        } else {
          metin = sabit == null ? (tatil ? '' : mesai) : String(sabit);
          saatDegeri = sabitIzin ? (tatil ? 0 : 8) : saatHesapla(metin);
        }
        if (sabit != null && metin !== String(sabit) && String(sabit).trim()) {
          uyar('Şablondaki vardiya ile çizelge farklı. Çizelgedeki kayıt kullanıldı.');
        }
        const vardiyaMetni = nobet ? m.nobet : diger.length || ertesi ? '' : metin;
        const sabah = sabahMi(vardiyaMetni);
        calisma.push(nobet || !!vardiya(vardiyaMetni) || isaretler.has('egitimler'));
        if (ilkIsGunu && (!normal || !sabah)) uyar('İzin veya rapor dönüşünde normal mesai gerekiyor. Sabit kaydı kontrol edin.');
        if (mz && !diger.length) {
          renk = stiller.mazeretler.renk;
          if (!nobet || m.mazeretler) kalin ||= stiller.mazeretler.kalin;
          if (m.mazeretler) metin = [metin,m.mazeretler].filter(Boolean).join('\n');
        }
        if (ana && sabah) gunler[i].ilk++;
        toplam += saatDegeri;
        aday.push(ana && kisi.izin === true && normal && sabah && !ilkIsGunu && sabit == null &&
          !kilitler.has(id + ':' + gun));
        mazeret.push(mz);
        donus = izin || (donus && tatil);
        ertesi = nobet || (!kisi.saltOku && sabit != null && !diger.length && !ertesi &&
          [m.nobet,'08:00-08:00','16:00-08:00'].includes(metin));
        return {metin,renk,kalin,yaziRengi:renk ? yaziRengi(renk) : undefined,
          haftaSonu:tatil,otomatik:false,ozel:false,sabah};
      });
      const baslangic = kisi.bakiye == null || kisi.bakiye === '' ? sayi(toplam-yuk) : Number(kisi.bakiye);
      if (!Number.isFinite(baslangic)) throw new Error(ad + ' için fazla mesai saatini kontrol edin.');
      const satir = {id,ad,gunler:hucreler,baslangic,kalan:baslangic};
      return {kisi,satir,sira,aday,mazeret,calisma,verilen:0,son:-1};
    });

    function izinVer(s,i,ozel) {
      const gun = gunler[i];
      s.satir.kalan = sayi(s.satir.kalan - izinSaati);
      s.calisma[i] = false;
      s.verilen++;
      s.son = i;
      gun.izin++;
      if (ozel) gun.ozel++;
      Object.assign(s.satir.gunler[i], {
        metin:m.nobetIzinleri, ...stiller.otomatikNobetIzinleri, yaziRengi:yaziRengi(stiller.otomatikNobetIzinleri.renk),
        otomatik:true, ozel, sabah:false
      });
    }

    // Aylık tercihi olanların mazeret günlerini önce ayır. Günlük alt sınır
    // sadece bu izinlerde esner. Diğer günlerdeki dağıtım bu saatleri tüketemez.
    gunler.forEach((gun,i) => {
      for (const s of ekip) {
        if (!s.aday[i] || !s.mazeret[i]) continue;
        if (s.satir.kalan >= izinSaati && boslukUygun(s,i)) izinVer(s,i,true);
        else uyarilar.push(s.kisi.ad + ' · ' + gun.gun + '. gün · Mazerette izin verilemedi. ' +
          (s.satir.kalan < izinSaati ? 'Fazla mesai 8 saatin altında.' : 'Boşluk 4 günü aşar.'));
      }
    });
    gunler.forEach((gun,i) => {
      const adaylar = ekip.filter(s => s.aday[i] && !s.mazeret[i] && s.satir.kalan >= izinSaati);
      adaylar.sort((a,b) => a.verilen-b.verilen || a.son-b.son || a.sira-b.sira);
      for (const s of adaylar) {
        if (gun.ilk-gun.izin <= gun.hedef) break;
        if (boslukUygun(s,i)) izinVer(s,i,false);
      }
      gun.sabah = gun.ilk - gun.izin;
      gun.eksik = Math.max(0,gun.hedef-gun.sabah);
      if (gun.eksik) uyarilar.push(gun.gun + '. gün · ' + gun.eksik + ' kişi eksik. Sabah ' +
        gun.sabah + ' kişi, alt sınır ' + gun.hedef + '.' +
        (gun.ozel ? ' Mazeretli personele ' + gun.ozel + ' öncelikli izin verildi.' : ''));
    });
    return {satirlar:ekip.map(s => s.satir),gunler,uyarilar};
  }

  globalThis.CalismaPlan = Object.freeze({hesapla, sabahMi, saatHesapla, vardiya, bicimler, yaziRengi, tatilMi, gunRengi,
    tatilKodlari, gunMetni, varsayilan:Object.freeze(varsayilan)});
})();
