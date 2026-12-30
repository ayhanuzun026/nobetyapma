import {test} from 'node:test';
import assert from 'node:assert/strict';
import {existsSync} from 'node:fs';
import {chromium} from 'playwright-core';

const executablePath = [
  process.env.CHROME_PATH, 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  '/usr/bin/google-chrome', '/usr/bin/chromium', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  chromium.executablePath()
].find(path => path && existsSync(path));

test('Şablon aktarımı isim sırasını, formülleri, makro parçasını ve işlenmeyen satırları korur',
  {skip: executablePath ? false : 'Chrome veya CHROME_PATH gerekli'}, async t => {
    const browser = await chromium.launch({executablePath, headless:true});
    t.after(() => browser.close());
    const page = await browser.newPage();
    await page.addScriptTag({path:'public/vendor/jszip.min.js'});
    await page.addScriptTag({path:'public/calisma-sablon.js'});
    const sonuc = await page.evaluate(async () => {
      // Yalnız bellekte üretilen örnek paket. Makro yerine karşılaştırılacak baytlar kullanılır.
      const zip = new JSZip();
      const ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main';
      const r = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
      const xml = (ad,icerik) => `<?xml version="1.0" encoding="UTF-8"?><${ad} xmlns="${ns}" xmlns:r="${r}">${icerik}</${ad}>`;
      zip.file('xl/workbook.xml',xml('workbook',`<sheets>
        <sheet name="Özet" sheetId="1" r:id="rId1"/>
        <sheet name="Çalışma Listesi" sheetId="2" r:id="rId2"/>
        </sheets><calcPr calcId="123"/>`));
      zip.file('xl/_rels/workbook.xml.rels',`<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
        <Relationship Id="rId1" Type="${r}/worksheet" Target="worksheets/sheet1.xml"/>
        <Relationship Id="rId2" Type="${r}/worksheet" Target="/xl/worksheets/sheet2.xml"/>
        </Relationships>`);
      zip.file('xl/vbaProject.bin',Uint8Array.of(255,1,0,66));
      zip.file('xl/worksheets/sheet1.xml',xml('worksheet','<sheetData/>'));
      zip.file('xl/sharedStrings.xml',xml('sst','<si><r><t>Test </t></r><r><t>B</t></r></si>'));
      const font = '<color theme="3" tint="0.2"/><name val="Tahoma"/>';
      const xf = id => `<xf fontId="${id}" fillId="0" borderId="0"><alignment horizontal="center"/></xf>`;
      zip.file('xl/styles.xml',xml('styleSheet',`<fonts count="2"><font>${font}</font><font><b/>${font}</font></fonts>
        <fills count="1"><fill><patternFill patternType="none"/></fill></fills>
        <cellXfs count="2">${xf(0)}${xf(1)}</cellXfs>`));
      const metin = (adres,s) => `<c r="${adres}" t="inlineStr"><is><t>${s}</t></is></c>`;
      const gunler = [...'CDEFGHIJKLMNOPQRSTUVWXYZ', ...[...'ABCDEFG'].map(h=>'A'+h)]
        .map((harf,i) => `<c r="${harf}5"><v>${i+1}</v></c>`).join('');
      const yol = 'xl/worksheets/sheet2.xml';
      zip.file(yol,xml('worksheet',`<sheetData>
        <row r="4">${metin('Q4','2026 YILI ARALIK AYI')}</row>
        <row r="5">${metin('A5','Sicil No')}${metin('B5','Personel')}${gunler}<c r="AL5"><v>184</v></c></row>
        <row r="6">${metin('A6','001')}<c r="B6" t="s"><v>0</v></c>
          <c r="C6"><f>$AL$5-8</f><v>176</v></c>${metin('D6','Birleşik')}${metin('F6','Sabit')}
          <c r="L6" s="1"/><c r="N6" s="1"/>
          ${metin('AE6','29')}${metin('AF6','30')}<c r="AG6"><f>1+1</f></c></row>
        <row r="7">${metin('B7','Test A')}${metin('C7','Sabit mesai')}</row>
        <row r="66">${metin('B66','TOPLAM SAYI')}<c r="C66"><f>COUNTA(C6:C65)</f></c></row>
        <row r="67">${metin('B67','SORUMLU')}</row>
        <row r="68">${metin('B68','Test C')}</row>
        <row r="83">${metin('B83','GENEL TOPLAM')}</row>
        </sheetData><mergeCells count="1"><mergeCell ref="D6:E6"/></mergeCells>`));
      const oku = veri => CalismaSablon.oku(new File([veri],'ornek.xlsm'));
      const s = await oku(await zip.generateAsync({type:'uint8array'}));
      const izin = {metin:'Nöbet İzni',renk:'B7DEE8',kalin:true};
      const nobet = {metin:'08:00-08:00',renk:'FFFFFF',kalin:true,yaziRengi:'000000'};
      const satir = {no:6,gunler:[nobet,nobet,nobet,null,izin,
        {metin:'07:45-16:15',renk:'FFC000',kalin:false},{metin:'=1+1 & <3'},
        nobet,{...nobet,renk:'FFFF00',metin:'Nİ'},
        {metin:'Yİ',renk:'123456',kalin:false,yaziRengi:'FFFFFF'},
        {...nobet,yaziRengi:undefined},{...nobet,kalin:undefined},
        {metin:'İ',renk:'FFFF00',kalin:true},{metin:'R',renk:'FF0000',kalin:true}]};
      const secim = {ay:2,yil:2027,gunSayisi:28,saat:160,satirlar:[satir]};
      const yaz = opts => CalismaSablon.yaz(s,{...secim,...opts});
      const hatalar = [];
      for (const opts of [{gunSayisi:32},{satirlar:[satir,satir]},{satirlar:[{...satir,no:66}]}]) {
        try { await yaz(opts); } catch (e) { hatalar.push(e.message); }
      }
      const renkHatalari = [];
      for (const degisiklik of [{renk:'XX0000'},{yaziRengi:'FFF'},{yaziRengi:'AABBCC'}]) {
        try { await yaz({satirlar:[{no:6,gunler:[null,null,null,{...nobet,...degisiklik}]}]}); }
        catch (e) { renkHatalari.push(e.message); }
      }
      const veri = await yaz({});
      zip.file('docProps/core.xml','<coreProperties><subject>Nöbet Robotu · Çalışma Listesi</subject></coreProperties>');
      let ciktiHatasi = '';
      try { await oku(await zip.generateAsync({type:'uint8array'})); } catch (e) { ciktiHatasi = e.message; }
      const yeni = await oku(veri);
      const dosya = await JSZip.loadAsync(veri);
      const belge = async ad => new DOMParser().parseFromString(await dosya.file(ad).async('string'),'application/xml');
      const sayfa = await belge(yol), stiller = await belge('xl/styles.xml');
      function bicim(ref) {
        const id = sayfa.querySelector(`c[r="${ref}"]`)?.getAttribute('s') || 0;
        const xf = stiller.querySelector('cellXfs').children[id];
        const font = stiller.querySelector('fonts').children[xf.getAttribute('fontId')];
        const dolgu = stiller.querySelector('fills').children[xf.getAttribute('fillId')];
        return {
          zemin:dolgu.querySelector('fgColor')?.getAttribute('rgb') || null,
          kalin:!!font.querySelector('b'),
          yazi:[...font.querySelectorAll('color')].map(el => Object.fromEntries([...el.attributes].map(a=>[a.name,a.value]))),
          ad:font.querySelector('name').getAttribute('val'), hizalama:xf.querySelector('alignment').getAttribute('horizontal')
        };
      }
      const ilk = yeni.satirlar[0];
      return {
        hatalar, ciktiHatasi, toplam:s.toplam, sicil:s.satirlar[0].sicil, grup:yeni.satirlar[2].grup,
        isimler:yeni.satirlar.map(k=>k.ad), donem:yeni.donem, saat:yeni.saat,
        formuller:[...sayfa.querySelectorAll('f')].map(f=>f.textContent),
        korunan:ilk.formuller, gunler:ilk.gunler.slice(1,7), son:ilk.gunler.slice(28,30),
        diger:yeni.satirlar[1].gunler[0], renkler:ilk.renkler.slice(4,6), tatil:ilk.gunler.slice(12,14),
        renkHatalari, bicimler:['C6','D6','F6','G6','J6','K6','L6','M6','N6'].map(bicim),
        makro:[...await dosya.file('xl/vbaProject.bin').async('uint8array')],
        ozet:await dosya.file('xl/worksheets/sheet1.xml').async('string') === await zip.file('xl/worksheets/sheet1.xml').async('string'),
        hesap:(await belge('xl/workbook.xml')).querySelector('calcPr').getAttribute('fullCalcOnLoad')
      };
    });
    assert.equal(sonuc.hatalar.length,3);
    assert.match(sonuc.ciktiHatasi,/tarih ve toplamlar/);
    assert.equal(sonuc.toplam,66);
    assert.equal(sonuc.sicil,'001');
    assert.equal(sonuc.grup,'SORUMLU');
    assert.deepEqual(sonuc.isimler,['Test B','Test A','Test C']);
    assert.equal(sonuc.donem,'2027 YILI ŞUBAT AYI');
    assert.equal(sonuc.saat,160);
    assert.deepEqual(sonuc.formuller,['$AL$5-8','1+1','COUNTA(C6:C65)']);
    assert.deepEqual(sonuc.korunan,[1,2,3,31]);
    assert.deepEqual(sonuc.gunler,['Birleşik','','Sabit','Nöbet İzni','07:45-16:15','=1+1 & <3']);
    assert.deepEqual(sonuc.son,['','']);
    assert.deepEqual(sonuc.tatil,['İ','R']);
    assert.equal(sonuc.diger,'Sabit mesai');
    assert.deepEqual(sonuc.renkler,['B7DEE8','FFC000']);
    assert.equal(sonuc.renkHatalari.length,3);
    for (const hata of sonuc.renkHatalari) assert.match(hata,/Geçersiz .*rengi/);
    const asil = {zemin:null,kalin:false,yazi:[{theme:'3',tint:'0.2'}],ad:'Tahoma',hizalama:'center'};
    const beyaz = {...asil,zemin:'FFFFFFFF',kalin:true,yazi:[{rgb:'FF000000'}]};
    assert.deepEqual(sonuc.bicimler,[
      asil,asil,asil,{...asil,zemin:'FFB7DEE8',kalin:true},
      beyaz,{...beyaz,zemin:'FFFFFF00'},
      {...asil,zemin:'FF123456',kalin:false,yazi:[{rgb:'FFFFFFFF'}]},
      {...asil,zemin:'FFFFFFFF',kalin:true},beyaz
    ]);
    assert.deepEqual(sonuc.makro,[255,1,0,66]);
    assert.ok(sonuc.ozet);
    assert.equal(sonuc.hesap,'1');
  });
