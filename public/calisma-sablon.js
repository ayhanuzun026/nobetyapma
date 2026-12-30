// Şablon tarayıcıdan çıkmaz. Excel'i yeniden üretmek yerine paketin yalnızca
// ilgili sayfasını, hücre biçimlerini ve yeniden hesaplama ayarını güncelle.
(() => {
  'use strict';
  const kaynaklar = new WeakMap();
  const aylar = ['OCAK','ŞUBAT','MART','NİSAN','MAYIS','HAZİRAN','TEMMUZ','AĞUSTOS','EYLÜL','EKİM','KASIM','ARALIK'];
  const metin = s => String(s || '').toLocaleUpperCase('tr-TR').replace(/[İI]/g,'I')
    .replace(/Ş/g,'S').replace(/Ç/g,'C').replace(/Ğ/g,'G').replace(/Ö/g,'O').replace(/Ü/g,'U')
    .replace(/[^A-Z0-9]+/g,' ').trim();
  const elemanlar = (node, tur) => [...node.getElementsByTagNameNS(node.documentElement?.namespaceURI || node.namespaceURI, tur)];
  const cocuk = (node, tur) => node && [...node.children].find(n => n.localName === tur);
  const olustur = (node, ad) => node.ownerDocument.createElementNS(node.namespaceURI, ad);
  const etiket = (node, ad, deger) => node.setAttribute(ad, String(deger));
  const xmlMetni = doc => '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n' + new XMLSerializer().serializeToString(doc.documentElement);

  async function xml(zip, yol) {
    const parca = zip.file(yol);
    if (!parca) throw new Error('Şablonda gerekli Excel bileşeni bulunamadı. ' + yol);
    const ham = await parca.async('string');
    if (/<!DOCTYPE/i.test(ham)) throw new Error('Excel bileşeninde desteklenmeyen XML tanımı var.');
    const doc = new DOMParser().parseFromString(ham, 'application/xml');
    if (doc.getElementsByTagName('parsererror').length) throw new Error('Excel bileşeni okunamadı. ' + yol);
    return doc;
  }

  function sutun(no) {
    let ad = '';
    while (no > 0) {
      ad = String.fromCharCode(65 + (no - 1) % 26) + ad;
      no = Math.floor((no - 1) / 26);
    }
    return ad;
  }

  function konum(ref) {
    const m = /^([A-Z]+)(\d+)$/.exec(ref);
    if (!m) throw new Error('Desteklenmeyen hücre adresi. ' + ref);
    let col = 0;
    for (const ch of m[1]) col = col * 26 + ch.charCodeAt(0) - 64;
    return {col, row:Number(m[2])};
  }

  // Biçimlendirilmiş metindeki parçaları birleştir, fonetik açıklamaları atla.
  function yazi(node) {
    if (!node) return '';
    return [...node.children].map(n => n.localName === 't' ? n.textContent :
      n.localName === 'r' ? cocuk(n,'t')?.textContent : '').join('');
  }

  function deger(c, sozluk) {
    if (!c) return '';
    const tip = c.getAttribute('t');
    if (tip === 'inlineStr') return yazi(cocuk(c,'is'));
    const v = cocuk(c,'v')?.textContent || '';
    return tip === 's' ? (sozluk[v] || '') : v;
  }

  function tablo(doc) {
    const satirlar = new Map();
    for (const row of cocuk(doc.documentElement, 'sheetData')?.children || []) {
      if (row.localName !== 'row') continue;
      const no = Number(row.getAttribute('r'));
      const hucreler = new Map();
      for (const c of row.children) {
        if (c.localName !== 'c') continue;
        const k = konum(c.getAttribute('r'));
        if (k.row !== no || hucreler.has(k.col)) throw new Error('Şablonda yinelenen veya geçersiz hücre var.');
        hucreler.set(k.col,c);
      }
      if (satirlar.has(no)) throw new Error('Şablonda yinelenen satır numarası var.');
      satirlar.set(no, {row, hucreler});
    }
    return satirlar;
  }

  function baslikBul(satirlar, sozluk) {
    for (const [no, {hucreler}] of satirlar) {
      const v = col => deger(hucreler.get(col), sozluk).trim();
      const kolonlar = [...hucreler.keys()];
      const isim = kolonlar.find(k => /^(PERSONEL( ADI( SOYADI)?)?|ADI? SOYADI?|ISIM SOYISIM|ISIM)$/.test(metin(v(k))));
      if (!isim) continue;
      const ilkGun = kolonlar.find(k => k > isim && Number(v(k)) === 1 && Number(v(k+1)) === 2);
      if (!ilkGun) continue;
      let gunSayisi = 0;
      while (gunSayisi < 31 && Number(v(ilkGun + gunSayisi)) === gunSayisi + 1) gunSayisi++;
      if (gunSayisi >= 28) {
        const sicil = kolonlar.find(k => /^SICIL( NO| NUMARASI)?$/.test(metin(v(k))));
        const sira = kolonlar.find(k => /^(SIRA( NO)?|NO)$/.test(metin(v(k))));
        return {baslik:no, isim, ilkGun, gunSayisi, sicil, sira};
      }
    }
  }

  // Birleştirilmiş hücreler ve dizi formüllerinin yalnızca sol üst hücresi
  // içerik taşıyabilir. Alanın geri kalanı da yazmaya kapalıdır.
  function kilitliAlanlar(doc) {
    const alanlar = [...elemanlar(doc,'mergeCell'), ...elemanlar(doc,'f').filter(f =>
      ['array','dataTable','shared'].includes(f.getAttribute('t')) && f.hasAttribute('ref'))];
    return alanlar.map(el => {
      const [a,b] = el.getAttribute('ref').replaceAll('$','').split(':');
      return [konum(a),konum(b || a)];
    });
  }

  function renkOku(stiller) {
    const dolgular = [...cocuk(stiller.documentElement, 'fills').children].map(f => {
      const dolgu = cocuk(f, 'patternFill');
      const rgb = cocuk(dolgu,'fgColor')?.getAttribute('rgb');
      return dolgu?.getAttribute('patternType') === 'solid' && /^(?:[0-9a-f]{2})?[0-9a-f]{6}$/i.test(rgb)
        ? rgb.slice(-6).toUpperCase() : null;
    });
    const renkler = [...cocuk(stiller.documentElement, 'cellXfs').children].map(x => dolgular[Number(x.getAttribute('fillId'))]);
    return hucre => renkler[Number(hucre?.getAttribute('s') || 0)] || null;
  }

  function okuSatirlar(doc, tabloVerisi, baslik, sozluk, renk) {
    const {isim, ilkGun, gunSayisi, sira, sicil} = baslik;
    const satirlar = [], alanlar = kilitliAlanlar(doc);
    let toplam = null, grup = 'Ana ekip';
    for (const [no,{hucreler}] of tabloVerisi) {
      if (no <= baslik.baslik) continue;
      const v = col => deger(hucreler.get(col),sozluk).trim();
      const ad = v(isim), anahtar = metin(ad);
      if (!anahtar) continue;
      if (/^GENEL TOPLAM\b/.test(anahtar)) break;
      if (/^(ARA )?TOPLAM\b/.test(anahtar)) {
        toplam ??= no;
        grup = 'Diğer';
        continue;
      }
      if (/^(SORUMLU(LAR)?|DEPO|UYANDIRMA|UCRETSIZ IZIN\b.*)$/.test(anahtar)) {
        grup = ad;
        continue;
      }
      if (/^(PERSONEL|ADI? SOYADI?|IMZA|HAZIRLAYAN|ONAY|SIRA|GUN|MESAI SAATI)\b/.test(anahtar) ||
          !/[A-Z]/.test(anahtar) || (sira && !/^\d+[.)]?$/.test(v(sira)))) continue;
      const gunler = [], formuller = [], renkler = [];
      for (let d = 1; d <= gunSayisi; d++) {
        const k = ilkGun + d - 1;
        if (cocuk(hucreler.get(k),'f') || alanlar.some(([a,b]) =>
          a.row <= no && no <= b.row && a.col <= k && k <= b.col)) formuller.push(d);
        gunler.push(v(k));
        renkler.push(renk(hucreler.get(k)));
      }
      satirlar.push({no, ad, sicil:v(sicil), grup, gunler, formuller, renkler});
    }
    if (!satirlar.length) throw new Error('Şablonda isimleri dolu personel satırı bulunamadı.');
    return {satirlar, toplam};
  }

  async function ac(file) {
    if (!window.JSZip) throw new Error('Excel şablon bileşeni yüklenemedi. Sayfayı yenileyin.');
    if (!/\.(xlsx|xlsm)$/i.test(file.name)) throw new Error('Bir .xlsx veya .xlsm dosyası seçin.');
    const zip = await window.JSZip.loadAsync(file);
    if (zip.file(/^_xmlsignatures\//i).length) throw new Error('İmzalı çalışma kitabı düzenlenemez. İmzasız bir kopya seçin.');
    if (zip.file('xl/vbaProject.bin') && !/\.xlsm$/i.test(file.name)) throw new Error('Makrolu şablon için .xlsm dosyası seçin.');
    return zip;
  }

  async function oku(file) {
    const zip = await ac(file);
    if (zip.file('docProps/core.xml')) {
      const meta = await xml(zip,'docProps/core.xml');
      const konu = meta.getElementsByTagNameNS('*','subject')[0]?.textContent;
      if (konu === 'Nöbet Robotu · Çalışma Listesi') {
        throw new Error('Bu çıktıdaki tarih ve toplamlar sabittir. Kurum şablonunu seçin veya şablonsuz yeni bir plan indirin.');
      }
    }
    const wb = await xml(zip,'xl/workbook.xml');
    const rel = await xml(zip,'xl/_rels/workbook.xml.rels');
    const yollar = new Map();
    for (const r of rel.documentElement.children) {
      if (r.getAttribute('TargetMode') === 'External' || !r.getAttribute('Type')?.endsWith('/worksheet')) continue;
      const url = new URL(r.getAttribute('Target'), 'https://excel.invalid/xl/workbook.xml');
      if (url.origin === 'https://excel.invalid') yollar.set(r.getAttribute('Id'),decodeURIComponent(url.pathname.slice(1)));
    }
    const sayfalar = elemanlar(wb, 'sheet').map(s => ({
      sayfaAdi:s.getAttribute('name'), yol:yollar.get([...s.attributes].find(a => a.localName === 'id')?.value),
      gizli:['hidden','veryHidden'].includes(s.getAttribute('state'))
    })).filter(s => s.yol && !s.gizli);
    const sozluk = zip.file('xl/sharedStrings.xml')
      ? elemanlar(await xml(zip,'xl/sharedStrings.xml'),'si').map(yazi) : [];
    const adli = sayfalar.find(s => metin(s.sayfaAdi) === 'CALISMA LISTESI');
    let secim;
    for (const sayfa of adli ? [adli] : sayfalar) {
      const doc = await xml(zip,sayfa.yol);
      const tabloVerisi = tablo(doc), baslik = baslikBul(tabloVerisi,sozluk);
      if (!baslik) continue;
      if (secim) throw new Error('Birden fazla uygun sayfa bulundu. Hedef sayfaya “Çalışma Listesi” adını verin.');
      if (cocuk(doc.documentElement,'sheetProtection')) throw new Error('Çalışma listesi korumalı. Düzenlenebilir bir şablon seçin.');
      const stiller = await xml(zip,'xl/styles.xml');
      const satirBilgisi = okuSatirlar(doc,tabloVerisi,baslik,sozluk,renkOku(stiller));
      const hucre = (no,k) => tabloVerisi.get(no)?.hucreler.get(k);
      const donem = deger(hucre(4,17),sozluk);
      const donemVar = /^\d{4} YILI [A-Z]+ AYI$/.test(metin(donem)) && !cocuk(hucre(4,17),'f');
      const saat = Number(deger(hucre(5,38),sozluk));
      const saatVar = baslik.baslik === 5 && baslik.ilkGun === 3 && saat > 0 && saat <= 744 &&
        !cocuk(hucre(5,38),'f') && elemanlar(doc,'f').some(f => /\$AL\$5\b/.test(f.textContent));
      const sonuc = {...satirBilgisi, dosyaAdi:file.name, sayfaAdi:sayfa.sayfaAdi,
        baslik:baslik.baslik, gunSayisi:baslik.gunSayisi, donem:donemVar ? donem : '', saat:saatVar ? saat : null};
      const koruma = new Map(sonuc.satirlar.map(s => [s.no, new Set(s.formuller)]));
      kaynaklar.set(sonuc, {file, yol:sayfa.yol, ilkGun:baslik.ilkGun, kapasite:baslik.gunSayisi,
        koruma, donemVar, saatVar});
      secim = sonuc;
    }
    if (!secim) throw new Error('Personel veya Ad Soyad başlığını ve 1’den başlayan en az 28 gün sütununu kontrol edin.');
    return secim;
  }


  // Var olan biçimlere dokunma. Aynı biçimi ikinci kez eklememek için
  // font, dolgu ve hücre biçimlerini içeriklerine göre eşleştir.
  function bicimler(stiller) {
    const serializer = new XMLSerializer();
    const anahtar = el => serializer.serializeToString(el);
    function liste(ad) {
      const grup = cocuk(stiller.documentElement,ad);
      const kayitlar = new Map([...grup.children].map((el,i) => [anahtar(el),i]));
      return {
        kopya(i) {
          const mevcut = grup.children[Number(i)];
          if (!mevcut) throw new Error('Şablonda geçersiz hücre biçimi var.');
          return mevcut.cloneNode(true);
        },
        ekle(el) {
          const xml = anahtar(el);
          if (kayitlar.has(xml)) return kayitlar.get(xml);
          const i = grup.children.length;
          grup.appendChild(el);
          etiket(grup,'count',i+1);
          kayitlar.set(xml,i);
          return i;
        }
      };
    }
    const fontlar = liste('fonts'), dolgular = liste('fills'), xfs = liste('cellXfs');
    const cache = new Map();
    function dolgu(renk) {
      if (!renk) return 0;
      const fill = olustur(stiller.documentElement,'fill');
      const pattern = fill.appendChild(olustur(fill,'patternFill'));
      etiket(pattern,'patternType','solid');
      etiket(pattern.appendChild(olustur(pattern,'fgColor')),'rgb','FF'+renk);
      etiket(pattern.appendChild(olustur(pattern,'bgColor')),'indexed',64);
      return dolgular.ekle(fill);
    }
    return (hucre, {renk, kalin, yaziRengi, haftaSonu}) => {
      const id = hucre.getAttribute('s') || 0;
      if (renk != null && renk !== '' && (typeof renk !== 'string' || !/^#?[0-9a-f]{6}$/i.test(renk))) {
        throw new Error('Geçersiz hücre rengi.');
      }
      if (yaziRengi != null && (typeof yaziRengi !== 'string' || !/^(?:000000|FFFFFF)$/i.test(yaziRengi))) {
        throw new Error('Geçersiz yazı rengi.');
      }
      const rgb = (renk || (haftaSonu ? 'BFBFBF' : '')).toUpperCase().replace(/^#/,'');
      const yaziRgb = yaziRengi?.toUpperCase();
      const key = [id,rgb,kalin,yaziRgb].join(':');
      if (!cache.has(key)) {
        const xf = xfs.kopya(id);
        etiket(xf,'fillId',dolgu(rgb));
        etiket(xf,'applyFill',1);
        if (typeof kalin === 'boolean' || yaziRgb) {
          const font = fontlar.kopya(xf.getAttribute('fontId'));
          if (typeof kalin === 'boolean') {
            cocuk(font,'b')?.remove();
            if (kalin) font.insertBefore(olustur(font,'b'),font.firstChild);
          }
          if (yaziRgb) {
            // RGB rengiyle aynı anda şablondaki tema veya ton uygulanmasın.
            cocuk(font,'color')?.remove();
            etiket(font.appendChild(olustur(font,'color')),'rgb','FF'+yaziRgb);
          }
          etiket(xf,'fontId',fontlar.ekle(font));
          etiket(xf,'applyFont',1);
        }
        cache.set(key,xfs.ekle(xf));
      }
      etiket(hucre,'s',cache.get(key));
    };
  }

  function hucreGetir({row,hucreler}, k) {
    if (hucreler.has(k)) return hucreler.get(k);
    const c = olustur(row,'c');
    etiket(c,'r',sutun(k) + row.getAttribute('r'));
    const sonraki = [...row.children].find(n => n.localName === 'extLst' ||
      (n.localName === 'c' && konum(n.getAttribute('r')).col > k));
    row.insertBefore(c,sonraki || null);
    hucreler.set(k,c);
    return c;
  }

  function yazDeger(c, deger) {
    if (!c || cocuk(c,'f')) return;
    cocuk(c,'is')?.remove();
    cocuk(c,'v')?.remove();
    c.removeAttribute('t');
    if (deger == null || deger === '') return;
    const son = cocuk(c,'extLst') || null;
    if (typeof deger === 'number') {
      c.insertBefore(olustur(c,'v'),son).textContent = String(deger);
      return;
    }
    // Kullanıcının metni "=" ile başlasa dahi formül olarak yorumlanmaz.
    etiket(c,'t','inlineStr');
    const is = c.insertBefore(olustur(c,'is'),son);
    const t = is.appendChild(olustur(is,'t'));
    t.setAttributeNS('http://www.w3.org/XML/1998/namespace','xml:space','preserve');
    t.textContent = String(deger).replace(/[\x00-\x08\x0B\x0C\x0E-\x1F]/g,'');
  }

  async function yaz(sablon, {yil, ay, gunSayisi, satirlar, saat, fazlalariTemizle = true}) {
    const kaynak = kaynaklar.get(sablon);
    if (!kaynak) throw new Error('Önce Excel şablonunu seçin.');
    const {file, yol, ilkGun, kapasite, koruma, donemVar, saatVar} = kaynak;
    if (!Number.isInteger(yil) || !Number.isInteger(ay) || !aylar[ay-1] ||
        !Number.isInteger(gunSayisi) || gunSayisi < 1 || gunSayisi > kapasite) {
      throw new Error('Şablondaki gün sayısı seçilen dönem için yeterli değil.');
    }
    const zip = await ac(file);
    const doc = await xml(zip,yol), tabloVerisi = tablo(doc);
    const stiller = await xml(zip,'xl/styles.xml'), bicim = bicimler(stiller);
    const yazilan = new Set();
    for (const {no,gunler} of satirlar) {
      if (!koruma.has(no) || yazilan.has(no)) throw new Error('Geçersiz veya yinelenen personel satırı. ' + no);
      yazilan.add(no);
      const satir = tabloVerisi.get(no);
      for (let i = 0; i < kapasite; i++) {
        if (koruma.get(no).has(i+1)) continue;
        const veri = i < gunSayisi ? gunler[i] : fazlalariTemizle ? {metin:'',kalin:false} : null;
        if (veri == null) continue;
        const c = hucreGetir(satir,ilkGun+i);
        yazDeger(c,String(veri.metin ?? ''));
        bicim(c,veri);
      }
    }
    if (donemVar) yazDeger(tabloVerisi.get(4).hucreler.get(17),yil+' YILI '+aylar[ay-1]+' AYI');
    if (saatVar && saat != null) {
      if (!Number.isFinite(saat) || saat < 0 || saat > 744) throw new Error('Aylık saat geçersiz.');
      yazDeger(tabloVerisi.get(5).hucreler.get(38),saat);
    }
    const wb = await xml(zip,'xl/workbook.xml'), root = wb.documentElement;
    let hesap = cocuk(root,'calcPr');
    if (!hesap) {
      const sonra = ['oleSize','customWorkbookViews','pivotCaches','smartTagPr','smartTagTypes',
        'webPublishing','fileRecoveryPr','webPublishObjects','extLst'];
      const sonraki = [...root.children].find(n => sonra.includes(n.localName));
      hesap = root.insertBefore(olustur(root,'calcPr'),sonraki || null);
    }
    etiket(hesap,'fullCalcOnLoad',1);
    etiket(hesap,'forceFullCalc',1);
    zip.file(yol,xmlMetni(doc),{createFolders:false});
    zip.file('xl/styles.xml',xmlMetni(stiller),{createFolders:false});
    zip.file('xl/workbook.xml',xmlMetni(wb),{createFolders:false});
    return zip.generateAsync({type:'uint8array',compression:'DEFLATE'});
  }

  window.CalismaSablon = Object.freeze({oku,yaz});
})();
