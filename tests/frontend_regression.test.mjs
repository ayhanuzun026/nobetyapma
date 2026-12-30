import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';
import '../public/calisma-plan.js';

const html = readFileSync('public/index.html', 'utf8');

function functionSource(name) {
  const start = html.indexOf(`function ${name}(`);
  assert.ok(start >= 0, `${name} function not found`);
  const braceStart = html.indexOf('{', start);
  let depth = 0;
  let quote = null;
  let escaped = false;
  for (let i = braceStart; i < html.length; i++) {
    const ch = html[i];
    if (quote) {
      if (escaped) escaped = false;
      else if (ch === '\\') escaped = true;
      else if (ch === quote) quote = null;
      continue;
    }
    if (ch === '/' && html[i + 1] === '/') {
      i = html.indexOf('\n', i);
      continue;
    }
    if (ch === '/' && html[i + 1] === '*') {
      i = html.indexOf('*/', i + 2) + 1;
      continue;
    }
    if (ch === "'" || ch === '"' || ch === '`') {
      quote = ch;
      continue;
    }
    if (ch === '{') depth++;
    if (ch === '}' && --depth === 0) return html.slice(start, i + 1);
  }
  throw new Error(`${name} function is not balanced`);
}

function evaluateFunctions(names, expression) {
  const source = names.map(functionSource).join('\n');
  return vm.runInNewContext(`(() => { ${source}; return (${expression}); })()`);
}

test('doctype is the first token and inline scripts parse', () => {
  assert.match(html, /^<!DOCTYPE html>/i);
  const scripts = [...html.matchAll(/<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/gi)];
  assert.ok(scripts.length > 0);
  scripts.forEach((match, index) => new vm.Script(match[1], { filename: `inline-${index}.js` }));
});

test('external scripts are version pinned and protected with SRI', () => {
  assert.doesNotMatch(html, /read-excel-file@5\.x/);
  const externalScripts = [...html.matchAll(/<script\s+[^>]*src="https:[^"]+"[^>]*><\/script>/gi)];
  assert.ok(externalScripts.length >= 5);
  for (const [tag] of externalScripts) {
    assert.match(tag, /integrity="sha384-[^"]+"/);
    assert.match(tag, /crossorigin="anonymous"/);
  }
});

test('ExcelJS avoids its CSP-blocked dynamic evaluation fallback', () => {
  const runtimeBinding = html.indexOf('<script>var regeneratorRuntime;</script>');
  const excelJs = html.indexOf('exceljs/4.3.0/exceljs.min.js');
  assert.ok(runtimeBinding >= 0, 'regeneratorRuntime binding missing');
  assert.ok(excelJs > runtimeBinding, 'regeneratorRuntime must be declared before ExcelJS');
});

test('task count invalidation stays inside the scope that computes it', () => {
  const updateStart = html.indexOf('function gorevleriGuncelle()');
  const changeStart = html.indexOf('function gorevDegisti()', updateStart);
  const nextStart = html.indexOf('function getOzelGorevler()', changeStart);
  assert.ok(updateStart >= 0 && changeStart > updateStart && nextStart > changeStart);

  const updateBody = html.slice(updateStart, changeStart);
  const changeBody = html.slice(changeStart, nextStart);
  assert.match(updateBody, /const gorevSayisiDegisti\s*=/);
  assert.match(updateBody, /if \(gorevSayisiDegisti\) hedefleriBayatIsaretle/);
  assert.doesNotMatch(changeBody, /gorevSayisiDegisti/);
});

test('period changes load the selected period instead of copying global state', () => {
  assert.match(html, /function donemDegisti\(\)/);
  assert.match(html, /addEventListener\('change', donemDegisti\)/);
  assert.match(html, /donemVerisiEslesiyor/);
  assert.match(html, /await kaydetDonem\(oncekiDonem\.yil, oncekiDonem\.ay, true\)/);
});

test('sign-in failures surface the auth code and fall back to redirect', () => {
  // Jenerik "tekrar deneyin" yerine kod + aciklama.
  assert.match(html, /function girisHatasiMetni\(kod\)/);
  assert.match(html, /'auth\/unauthorized-domain':/);
  assert.match(html, /Hata kodu: \$\{kod \|\| 'bilinmiyor'\}/);
  // Popup engellenirse yonlendirmeli girise dusulur.
  assert.match(html, /kod === 'auth\/popup-blocked'/);
  assert.match(html, /await auth\.signInWithRedirect\(saglayici\)/);
  assert.match(html, /auth\.getRedirectResult\(\)\.catch/);
  // Kullanici kendi kapattiysa sessiz kalinir.
  assert.match(html, /kod === 'auth\/popup-closed-by-user'/);
});

test('guest mode warns that data never reaches the cloud', () => {
  // Bulut senkronu !isAnonymous sartina bagli — misafir verisi yalniz yerelde.
  assert.match(html, /auth\.currentUser && !auth\.currentUser\.isAnonymous/);
  // Giris oncesi acik onay.
  assert.match(html, /Misafir olarak devam edilsin mi\?/);
  assert.match(html, /if \(!onay\) return;/);
  // Oturum boyunca kalici bant.
  assert.match(html, /function misafirUyarisiGuncelle\(misafirMi\)/);
  assert.match(html, /misafirUyarisiGuncelle\(user\.isAnonymous\)/);
  assert.match(html, /bant\.textContent = 'Misafir modundasınız/);
});

test('unmet 112 duty minimums require explicit user confirmation before solving', () => {
  assert.match(html, /function minNobetAcigiOnayiAl\(\)/);
  // Acik yoksa hic sorulmaz (genel profil etkilenmez).
  assert.match(html, /if \(!Array\.isArray\(aciklar\) \|\| aciklar\.length === 0\) return true/);
  assert.match(html, /if \(toplamAcik <= 0\) return true/);
  // Kim/ne kadar eksik gosterilir ve onay alinir.
  assert.match(html, /nöbet gerekiyordu, /);
  assert.match(html, /Yine de listeyi oluşturayım mı\?/);
  assert.match(html, /return confirm\(satirlar\.join\('\\n'\)\)/);
  // Onaylanmazsa cozum baslatilmaz.
  assert.match(html, /if \(!minNobetAcigiOnayiAl\(\)\) \{/);
  const cagri = html.indexOf('if (!minNobetAcigiOnayiAl())');
  const onKontrol = html.indexOf('const onKontrol = ortoolsOnKontrolYap', cagri);
  assert.ok(cagri > 0 && onKontrol > cagri, 'onay cozum baslamadan once sorulmali');
});

test('target-calculation failures show a human diagnosis, not raw solver debug', () => {
  // Backend insan dili tani uretir; frontend onu jenerik metinle degistirmemeli.
  assert.match(html, /function hedefHatasiniGoster\(error\)/);
  assert.match(html, /const tani = result\.hedefTanisi \|\| result\.istatistikler\?\.hedef_tanisi/);
  assert.match(html, /hata\.hedefTanisi = tani;/);
  assert.match(html, /let sonHedefHatasi = null/);
  // Hazirlik paneli yapılandırılmış hedef tanısını ve öneriyi kaybetmez.
  assert.match(html, /hazirlikHedefModeliHatasiniKaydet\(result, tani\)/);
  const renderer = functionSource('hazirlikKapasiteSonucuGoster');
  assert.match(renderer, /escapeHtml\(fizibilite\.oneri\)/);
  // Gercek hata jenerik mesajla ezilmiyor.
  assert.match(html, /throw sonHedefHatasi\s*\n?\s*\|\|/);
  // Oneriler listelenir, ham debug yalniz konsola gider.
  assert.match(html, /satirlar\.push\('', 'Ne yapabilirsiniz:'\)/);
  assert.match(html, /console\.warn\('\[HEDEF\]\[debug\]', tani\.debug\)/);
});

test('target UNKNOWN is never relabeled as proven infeasibility', () => {
  const normalize = evaluateFunctions(
    ['hazirlikHedefDurumuNormalizeEt'],
    'hazirlikHedefDurumuNormalizeEt'
  );
  assert.equal(normalize({ karar_durumu: 'INFEASIBLE' }), 'INFEASIBLE');
  assert.equal(normalize({ status: 'UNKNOWN' }), 'UNKNOWN');
  assert.equal(normalize({ status: 'MODEL_INVALID' }), 'UNKNOWN');
  assert.equal(normalize({}), 'UNKNOWN');

  const renderer = functionSource('hazirlikKapasiteSonucuGoster');
  assert.match(renderer, /hedefModeliHatasi[\s\S]*Hedef\/plan modeli için kesin hüküm verilemedi/);
  assert.match(renderer, /bu hata fiziksel kapasite kanıtı sayılmaz/);
});

test('PlanBos keeps its structured diagnosis and opens the preparation report', () => {
  const solve = functionSource('listeOlusturOrtools');
  assert.match(solve, /result\.error_type === 'PlanBos'/);
  assert.match(solve, /hata\.hedefTanisi = result\.hedefTanisi/);
  assert.match(solve, /hata\.hedefModeliHatasi = true/);
  assert.match(solve, /hazirlikHedefModeliHatasiniKaydet\(result, hata\.hedefTanisi\)/);
  const outerStart = html.indexOf('async function listeOlustur()');
  const outerEnd = html.indexOf('async function listeOlusturOrtools(', outerStart);
  assert.ok(outerStart >= 0 && outerEnd > outerStart, 'listeOlustur source not found');
  const outer = html.slice(outerStart, outerEnd);
  assert.match(outer, /if \(error\?\.hedefModeliHatasi\) \{[\s\S]*hedefHatasiniGoster\(error\);[\s\S]*return;/);
});

test('direct target-model failures stay on the structured diagnosis path', () => {
  const target = functionSource('hedefHesaplaOrtools');
  assert.match(
    target,
    /hata\.hedefTanisi = tani;\s*hata\.hedefModeliHatasi = true;\s*throw hata;/
  );
});

test('stale solver results cannot be previewed or downloaded', () => {
  assert.match(html, /function cozumGirdiImzasiOlustur\(personeller = personelListesi\)/);
  assert.match(html, /function cozumGecerliMi\(\)/);
  assert.match(html, /function cozumuGecersizKil\(/);
  assert.match(html, /Çizelge güncel değil\. Listeyi yeniden oluşturun!/);
  assert.match(html, /kurumProfili: getKurumProfili\(\)/);
  assert.match(html, /maxAraGun: parseInt\(document\.getElementById\('inp-max-aragun'\)\?\.value\) \|\| 0/);
  assert.match(html, /hazirlikKismiCozumOnayi = null/);
});

test('OR-Tools result conversion returns the schedule instead of overwriting it with undefined', () => {
  const start = html.indexOf('function isleOrtoolsSonucu');
  const end = html.indexOf('function onizlemeGuncelle', start);
  assert.ok(start >= 0 && end > start);
  const body = html.slice(start, end);
  assert.match(body, /return\s*{[\s\S]*atanan,[\s\S]*kisiAtama,[\s\S]*siraliGorevler/);
  assert.doesNotMatch(body, /hesaplananListe\s*=/);
  assert.match(html, /hesaplananListe\s*=\s*isleOrtoolsSonucu\(result, gunSayisi\)/);
});

test('targeted inline-handler XSS patterns and raw debug persistence are absent', () => {
  assert.doesNotMatch(html, /onclick="gorevHavuzuSil\('/);
  assert.doesNotMatch(html, /onblur="gorevKapasiteDegistir\('/);
  assert.doesNotMatch(html, /onblur="gorevKotasiDegistir\(/);
  assert.doesNotMatch(html, /collection\('debug_frontend_logs'\)/);
  assert.match(html, /escapeHtml\(x\.gorev\)/);
  const renderer = functionSource('hazirlikKapasiteSonucuGoster');
  assert.match(renderer, /hazirlikKismiCizelgeTablosu\(kismiCozum\)/);
  assert.match(renderer, /escapeHtml\(hazirlikWhatIfMetni\(x\)\)/);
  assert.match(renderer, /escapeHtml\(hazirlikBosSlotMetni\(detay\)\)|escapeHtml\(x\)/);
  assert.doesNotMatch(renderer, /onclick=/);
  assert.match(renderer, /addEventListener\('click'/);
});

test('same-name staff remain distinct by ID and ambiguous legacy responses are rejected', () => {
  const context = vm.createContext({
    gorevler: [{ ad: 'Acil' }, { ad: 'Servis' }],
    personelListesi: [{ id: 1, ad: 'Ali', hedef: {} }, { id: 2, ad: 'Ali', hedef: {} }],
    getOzelGorevler: () => [], getYilAy: () => ({ yil: 2026, ay: 9 }),
    getGunTipi: () => 'hici', console: { log() {}, warn() {} }
  });
  vm.runInContext(functionSource('isleOrtoolsSonucu'), context);
  const result = context.isleOrtoolsSonucu({ atamalar: [
    { personel_id: 2, gun: 1, slot_idx: 0 }, { personel_id: 1, gun: 1, slot_idx: 1 }
  ], cizelge: { 1: ['Ali', 'Ali'] } }, 1);
  assert.equal(result.atanan[1][0], 2);
  assert.equal(result.atanan[1][1], 1);
  assert.throws(() => context.isleOrtoolsSonucu({ cizelge: { 1: ['Ali'] } }, 1), /benzersiz/);
  assert.throws(() => context.isleOrtoolsSonucu({ atamalar: [
    { personel_id: 99, gun: 1, slot_idx: 0 }
  ], cizelge: { 1: ['Ali'] } }, 1), /doğrulanamadı/);
});

test('history confirmation replaces one month idempotently and rejects partial or stale schedules', async () => {
  const types = ['hici', 'prs', 'cum', 'cmt', 'pzr'];
  const context = vm.createContext({
    CANLI_TEST_MODU: false, GUN_TIPLERI: types, gorevler: [{ ad: 'Acil #1', baseName: 'Acil' }],
    personelListesi: [{ id: 1, yillikGecmis: { 2026: { 1: { cmt: 7 }, 2: { hici: 40 } } } }],
    hesaplananListe: { atanan: { 1: { 0: 1 }, 2: { 0: 1 } } },
    getYilAy: () => ({ yil: 2026, ay: 2 }), getGunSayisi: () => 2,
    getGunTipi: () => 'hici', cozumGecerliMi: () => true,
    cozumGirdiImzasiOlustur: () => 'current', confirm: () => true,
    alert() {}, ozetTablosuGuncelle() {}, saves: []
  });
  vm.runInContext(functionSource('cizelgeGecmisKayitlariniOlustur'), context);
  vm.runInContext('async ' + functionSource('cizelgeyiGecmiseKaydet'), context);
  context.kaydetDonem = async (year, month, immediate, pending) => {
    context.saves.push(JSON.stringify(pending.personeller));
    return true;
  };
  await context.cizelgeyiGecmiseKaydet();
  await context.cizelgeyiGecmiseKaydet();
  assert.equal(context.saves.length, 2);
  assert.equal(context.saves[0], context.saves[1]);
  assert.equal(context.personelListesi[0].yillikGecmis[2026][2].hici, 2);
  assert.equal(context.personelListesi[0].yillikGecmis[2026][2].gorevler.Acil, 2);
  assert.equal(context.personelListesi[0].yillikGecmis[2026][1].cmt, 7);
  context.hesaplananListe._kismiCozum = true;
  await context.cizelgeyiGecmiseKaydet();
  assert.equal(context.saves.length, 2);
  context.hesaplananListe._kismiCozum = false;
  context.cozumGecerliMi = () => false;
  await context.cizelgeyiGecmiseKaydet();
  assert.equal(context.saves.length, 2);
});

test('historical summary includes only earlier months of the selected year', () => {
  const context = vm.createContext({
    GUN_TIPLERI: ['hici', 'prs', 'cum', 'cmt', 'pzr'], GECMIS_DONEM_POLITIKASI: 'secili_yil'
  });
  vm.runInContext(functionSource('gecmisOzetOlustur'), context);
  const summary = context.gecmisOzetOlustur({ yillikGecmis: {
    2025: { 1: { cmt: 100 } },
    2026: { 1: { cmt: 3, gorevler: { Acil: 2 } }, 2: { cmt: 1 }, 3: { cmt: 99 } }
  } }, 2026, 3);
  assert.equal(summary.yillikGerceklesen.cmt, 4);
  assert.equal(summary.gecmisGorevler.Acil, 2);
  assert.equal(summary.gecmisVeriDurumu, 'tam');
  const person = { yillikGecmis: {
    2025: { 1: { cmt: 100 } },
    2026: { 1: { cmt: '2' }, 2: { gorevler: { Acil: 3 } }, 3: { cmt: 50 } }
  } };
  assert.equal(context.gecmisOzetOlustur(person, 2026, 3).gecmisVeriDurumu, 'kismi');
  const declared = context.gecmisOzetOlustur({ ...person, gecmisVeriDurumu: 'yeni' }, 2026, 4);
  assert.equal(declared.gecmisVeriDurumu, 'yeni');
  assert.deepEqual([...declared.gecmisDonem.aylar], [1, 3]);
  assert.deepEqual([...context.gecmisOzetOlustur(person, 2026, 1).gecmisDonem.aylar], []);
  assert.equal(context.gecmisOzetOlustur({ yillikGecmis: { 2026: { 1: { gorevler: { Acil: 5 } } } } }, 2026, 2).gecmisVeriDurumu, 'bilinmiyor');
  context.getYilAy = () => ({ yil: 2026, ay: 3 });
  context.getSaatDeger = () => 13;
  vm.runInContext(functionSource('yillikToplamHesapla'), context);
  const displayed = context.yillikToplamHesapla(person);
  assert.equal(displayed.saat, 26);
  assert.equal(displayed.toplam, 2);
  assert.equal(displayed.gorevler.Acil, 3);
  assert.equal(displayed.aySayisi, 1);
});

function excelFixture() {
  const roles = [{ad: 'Mavi Kod #1'}, {ad: 'Mavi Kod #2'}, {ad: 'KVC'}];
  const staff = [
    {id: 1, ad: 'Örnek', yillikGecmis: {
      2026: {12: {cum: 20, gorevler: {KVC: 20}}},
      2027: {1: {prs: 3, gorevler: {'MAVİ KOD #1': 2, AMATEM: 1}}, 2: {pzr: 1},
        3: {cmt: 40, gorevler: {KVC: 40}}, 4: {cum: 30}}
    }},
    {id: 2, ad: 'Örnek', yillikGecmis: {2027: {2: {gorevler: {KVC: 2}}}}},
    {id: 3, ad: 'Başka'}, {id: 4, ad: 'Boş'}
  ];
  const context = vm.createContext({
    GUN_TIPLERI: ['hici', 'prs', 'cum', 'cmt', 'pzr'], GECMIS_DONEM_POLITIKASI: 'secili_yil',
    getSaatDeger: tip => tip === 'pzr' ? 10 : 8, getGunSayisi: () => 2,
    resmiTatiller: [{gun: 1, tip: 'pzr'}], personelListesi: staff, gorevler: roles,
    hesaplananListe: {siraliGorevler: roles, atanan: {1: {0: 1, 1: 2, 2: 3}, 2: {0: 2, 1: '1'}},
      _kismiCozum: true, kisiAtama: {1: {tipSayilari: {cmt: 999}}}}
  });
  for (const fn of ['getGunTipi', 'normalizeAd', 'normalizeGorevAdi', 'gorevRolAnahtari',
    'cizelgeGecmisKayitlariniOlustur', 'gecmisOzetOlustur', 'cizelgePersonelAdlari', 'nobetExcelOzeti']) {
    vm.runInContext(functionSource(fn), context);
  }
  return context;
}

test('Nöbet Excel’inde cumartesi, pazar ve cuma sayılan resmî tatilde görev satırları gridir', () => {
  const ctx = excelFixture();
  const satirlar = [];
  const ws = {columns:[],getRow:() => ({}),addRow:() => {
    const satir = {};
    satirlar.push(satir);
    return satir;
  }};
  ctx.ExcelJS = {Workbook:class { addWorksheet() { return ws; } }};
  ctx.nobetExcelOzetSayfasi = () => {};
  ctx.resmiTatiller = [{gun:'1',tip:'cum'}];
  ctx.getGunSayisi = () => 4;
  for (const fn of ['nobetTatilMi','nobetExcelOlustur']) vm.runInContext(functionSource(fn),ctx);
  ctx.nobetExcelOlustur(ctx.hesaplananListe,2027,1);
  assert.deepEqual(satirlar.slice(1).map(s=>s.fill?.fgColor.argb),['FFBFBFBF','FFBFBFBF','FFBFBFBF',undefined]);
});

test('Çalışma listesi adaşları ayırır, aynı gündeki nöbet ve mazereti korur, eksik listeyi reddeder', () => {
  const ctx = excelFixture();
  const kaynak = html.slice(html.indexOf('const CALISMA_TURLERI ='), html.indexOf('function calismaExcelOlustur('));
  vm.runInContext(kaynak, ctx);
  const liste = ctx.hesaplananListe;
  const model = () => ctx.calismaListesiModeli(liste, 2027, 3);
  assert.throws(model, /tam bir nöbet listesi/);
  liste._kismiCozum = false;
  assert.throws(model, /eksiksiz/);
  liste.atanan[2][2] = 1;
  assert.throws(model, /eksiksiz/);
  liste.atanan[2][2] = 3;
  ctx.personelListesi[0].mazeretler = [1,'1',31];
  ctx.personelListesi[3].yillikIzinler = ['2'];
  const {satirlar, birlesen, sayilar, tatiller} = JSON.parse(JSON.stringify(model()));
  assert.deepEqual(tatiller, [1]);
  assert.deepEqual(satirlar[0], {ad:'Örnek (1)', gunler:[['nobet','mazeretler'],['nobet']]});
  assert.deepEqual(satirlar[1], {ad:'Örnek (2)', gunler:[['nobet'],['nobet']]});
  assert.deepEqual(satirlar[3], {ad:'Boş', gunler:[[],['yillikIzinler']]});
  assert.deepEqual([birlesen, sayilar.nobet, sayilar.mazeretler, sayilar.yillikIzinler], [1,6,1,1]);
});

test('Çalışma listesi Excel çıktısında tatil, nöbet, mazeret ve tarihli izin renkleri korunur', () => {
  const hucreler = {};
  const ws = {
    headerFooter:{}, mergeCells() {}, getColumn:() => ({}), getRow:() => ({}),
    getCell:(r, c) => hucreler[r + ',' + c] ??= {}
  };
  const ctx = vm.createContext({
    ExcelJS:{Workbook:class { addWorksheet() { return ws; } }}, AY_ISIMLERI:{1:'Ocak'},
    CalismaPlan:globalThis.CalismaPlan
  });
  vm.runInContext(html.slice(html.indexOf('const CALISMA_RAPORU ='), html.indexOf('function calismaListesiAc(')), ctx);
  const gunler = [['nobet','mazeretler'], ['mazeretler'], [], ['yillikIzinler'], ['mazeretler','yillikIzinler'],
    ['nobet'], ['raporlar'], ['nobet'], ['nobet'], ['nobetIzinleri'], [], ['nobetIzinleri'], ['mazeretler','nobetIzinleri'],
    ['raporlar'], ['yillikIzinler'], ['yillikIzinler'], ['raporlar']];
  const model = {yil:2027, ay:1, gunSayisi:31, tatiller:[4,7,8,11], satirlar:[{ad:'Örnek',gunler}],
    sayilar:{nobet:4, mazeretler:4, yillikIzinler:4, raporlar:3, nobetIzinleri:3}};
  const yaz = mazeretler => ctx.calismaExcelOlustur(model, {nobet:'08:00-08:00', mazeretler, yillikIzinler:'Yİ',
    raporlar:'Rp', nobetIzinleri:'Nİ'});
  yaz('');
  const hucre = c => ws.getCell(6, c);
  assert.deepEqual([3,4,5,6,7].map(c => hucre(c).value), ['08:00-08:00',null,null,'İ','Yİ']);
  for (const c of [3,4,7]) {
    assert.equal(hucre(c).fill.pattern, 'solid');
    assert.equal(hucre(c).fill.fgColor.argb, 'FFFFC000');
  }
  const stil = c => [c.fill.fgColor.argb, c.font.bold, c.font.color.argb];
  assert.deepEqual(stil(hucre(6)), ['FFFFFF00',true,'FF000000']);
  assert.deepEqual(stil(hucre(8)), ['FFFFFFFF',true,'FF000000']);
  assert.deepEqual(stil(hucre(9)), ['FFFF0000',true,'FF000000']);
  assert.equal(hucre(3).font.bold, true);
  const gun = d => hucre(d + 2);
  assert.deepEqual([4,7,14,15,16,17].map(d=>gun(d).value), ['İ','R','Rp','Yİ','İ','R']);
  assert.deepEqual(stil(gun(16)), stil(gun(15)));
  assert.deepEqual(stil(gun(17)), stil(gun(14)));
  for (const d of [3,11]) {
    assert.equal(gun(d).value, null);
    assert.equal(gun(d).fill.fgColor.argb, 'FFBFBFBF');
  }
  for (const d of [8,9]) {
    assert.equal(gun(d).value, '08:00-08:00');
    assert.deepEqual(stil(gun(d)), ['FFBFBFBF',true,'FF000000']);
  }
  for (const d of [10,12,13]) {
    assert.equal(gun(d).value, 'Nİ');
    assert.deepEqual(stil(gun(d)), ['FF00B0F0',true,'FF000000']);
  }
  assert.deepEqual(stil(ws.getCell(3,7)), stil(gun(12)));
  model.bicimler = {nobet:{renk:'113355',kalin:false}, mazeretler:{renk:'EECC22',kalin:true},
    tatil:{renk:'222222'}};
  yaz('MZ');
  assert.equal(hucre(3).value, '08:00-08:00\nMZ');
  assert.equal(hucre(4).value, 'MZ');
  assert.deepEqual(stil(hucre(3)), ['FFEECC22',true,'FF000000']);
  assert.deepEqual(stil(hucre(8)), ['FF113355',false,'FFFFFFFF']);
  for (const d of [8,9]) assert.deepEqual(stil(gun(d)), ['FF222222',false,'FFFFFFFF']);
  assert.equal(gun(13).value, 'MZ\nNİ');
  assert.equal(gun(13).fill.fgColor.argb, 'FF00B0F0');
  assert.deepEqual(stil(ws.getCell(3,1)), stil(hucre(8)));
  assert.deepEqual(stil(ws.getCell(3,5)), stil(hucre(6)));
});

test('Son liste: Excel panosunda tarihler, sıra, hücre sayısı ve aynı isimli kişiler doğrulanır', () => {
  const ctx = excelFixture();
  ctx.AY_ISIMLERI = {3: 'Mart'};
  vm.runInContext(functionSource('sonListeExcelOku'), ctx);
  const al = metin => ctx.sonListeExcelOku(metin, 2027, 3, ctx.gorevler);
  const adlar = ctx.nobetExcelOzeti(ctx.hesaplananListe, 2027, 3).adlar;
  const satirlar = [[1,2,3],[3,1,4]].map(ids => ids.map(id => adlar.get(String(id))).join('\t'));
  const baslik = ctx.gorevler.map(g => g.ad).join('\t');
  const metin = ['Tarih\tGün\t' + baslik, '01.03.2027\tPzt\t' + satirlar[0],
    '02.03.2027\tSalı\t' + satirlar[1]].join('\r\n') + '\r\n';
  const beklenen = {1:{0:1,1:2,2:3},2:{0:3,1:1,2:4}};
  for (const s of [metin, satirlar.join('\n'), [baslik, ...satirlar].join('\n'),
    '1.3.2027\t' + satirlar[0] + '\n2027-03-02\t' + satirlar[1].replace('Başka','  BASKA  ')]) {
    assert.deepEqual(JSON.parse(JSON.stringify(al(s))), beklenen);
  }
  assert.throws(() => al(metin.replace('01.03.2027', '01.02.2027')), /tarih/);
  assert.throws(() => al(metin.replace('02.03.2027', '01.03.2027')), /2. gün/);
  assert.throws(() => al(metin.replace('Pzt', 'Paz')), /Pazartesi/);
  assert.throws(() => al(metin.replace('#1', '#2')), /Başlık/);
  assert.throws(() => al(satirlar[0]), /tam liste/);
  assert.throws(() => al(metin.replace('Örnek (1)', 'Örnek')), /birden fazla/);
  assert.throws(() => al(metin.replace('Örnek (1)', 'Örnek (8)')), /bulunamadı/);
  assert.throws(() => al(metin.replace('Başka', '-')), /boş görev/);
  assert.throws(() => al(metin.replace('Boş', '')), /boş görev/);
  assert.throws(() => al(metin.replace('Boş', 'Boş\t')), /sütun/);
  assert.throws(() => al(metin.replace('Başka', 'Yeni')), /1. gün.*KVC.*Yeni/);
  assert.equal(ctx.hesaplananListe.atanan[2][2], undefined);
});

test('Son liste: YEDH görevleri uygulamanın sırasına taşınır ve iki tarafın tarih ve günleri doğrulanır', () => {
  const ctx = excelFixture();
  ctx.AY_ISIMLERI = {1:'Ocak'};
  ctx.personelListesi = Array.from({length:8}, (_, i) => ({id:i+1, ad:'Kişi ' + (i+1)}));
  for (const fn of ['sonListeYedhSutunlari', 'sonListeExcelOku']) vm.runInContext(functionSource(fn), ctx);
  const gorevler = ['KVC','Mavi Kod #2','Mavi Kod #1','Ameliyathane #1','Ameliyathane #2',
    'Ameliyathane #3','İki Eylül-Hiperbarik','AMATEM'].map(ad => ({ad}));
  const oku = metin => ctx.sonListeExcelOku(metin, 2027, 1, gorevler);
  const baslik = 'TARİH \tGÜNLER\t1.\t2.\t3.\tKVC\tTARİH \tGÜNLER\tYEDH D BLOK\tYEDH F BLOK\tAMATEM MAVİ KOD\tİKİ EYLÜL-HİPERBARİK';
  const alt = '\t'.repeat(8) + 'B - C - D BLOKLAR\tA - E - F  BLOKLAR\t\tMAVİ KOD';
  const veri = '01.01.2027\tCUMA\tKişi 1\tKişi 2\tKişi 3\tKişi 4\t2027-01-01\tCum\tKişi 5\tKişi 6\tKişi 7\tKişi 8\n' +
    '02.01.2027\tCMT\tKişi 8\tKişi 7\tKişi 6\tKişi 5\t02.01.2027\tCUMARTESİ\tKişi 4\tKişi 3\tKişi 2\tKişi 1';
  const tablo = [baslik, alt, veri].join('\n');
  for (const metin of [tablo, baslik.replace('1.\t2.\t3.', '1\t2\t3') + '\n' + veri, veri]) {
    const atanan = oku(metin);
    assert.deepEqual(Object.values(atanan[1]), [4,6,5,1,2,3,8,7]);
    assert.deepEqual(Object.values(atanan[2]), [5,3,4,8,7,6,1,2]);
  }
  assert.throws(() => oku(tablo.replace('YEDH D BLOK','YEDH F BLOK')), /Başlık.*9\. sütun/);
  assert.throws(() => oku(tablo.replace('B - C - D','A - E - F')), /ikinci başlık/);
  assert.throws(() => oku(tablo.replace('2027-01-01','2027-01-02')), /1\. gün.*sağ.*tarih/);
  assert.throws(() => oku(tablo.replace('CUMARTESİ','PAZAR')), /2\. gün.*sağ.*Cumartesi/);
  assert.throws(() => oku(tablo.replace('\tKişi 5\tKişi 6','\tKişi 6')), /1\. gün.*sütun/);
  assert.throws(() => oku(tablo.replace('Kişi 7','')), /1\. gün.*AMATEM.*boş görev/);
  assert.throws(() => oku(tablo.replace('Kişi 8','Bilinmeyen')), /1\. gün.*Eylül.*bulunamadı/);
  gorevler[1] = gorevler[2];
  assert.throws(() => oku(tablo), /YEDH.*görevleri/);
});

test('Excel özetinde sütunlar görev bazında birleşir, gün tipleri ve saatler gerçek atamalardan alınır', () => {
  const ctx = excelFixture();
  const rapor = ctx.nobetExcelOzeti(ctx.hesaplananListe, 2027, 3);
  assert.equal(rapor.bos, 1);
  assert.deepEqual([...rapor.aylik.basliklar].slice(8), ['Mavi Kod', 'KVC', 'Görev toplamı']);
  assert.deepEqual([...rapor.aylik.satirlar[0]], ['Örnek (1)', 1, 0, 0, 0, 1, 2, 18, 2, 0, 2]);
  assert.deepEqual([...rapor.aylik.satirlar[3]], ['Boş', 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]);
  assert.deepEqual([...rapor.aylik.toplam], ['Genel toplam', 2, 0, 0, 0, 3, 5, 46, 4, 1, 5]);
  assert.throws(() => ctx.cizelgeGecmisKayitlariniOlustur(ctx.hesaplananListe, 2027, 3), /eksiksiz/);
  ctx.hesaplananListe.atanan[2][2] = 1;
  assert.throws(() => ctx.nobetExcelOzeti(ctx.hesaplananListe, 2027, 3), /mükerrer/);
});

test('Excel yıllık özetinde önceki kayıtlar ve seçili çizelge bir kez sayılır, eksik geçmiş ayrılır', () => {
  const ctx = excelFixture();
  const once = JSON.stringify(ctx.personelListesi);
  const {yillik} = ctx.nobetExcelOzeti(ctx.hesaplananListe, 2027, 3);
  assert.deepEqual([...yillik.basliklar].slice(8), ['Mavi Kod', 'KVC', 'AMATEM', 'Görev toplamı',
    'Gün kaydı (ay)', 'Görev kaydı (ay)']);
  assert.deepEqual([...yillik.satirlar[0]], ['Örnek (1)', 1, 3, 0, 0, 2, 6, 52, 4, 0, 1, 5, 3, 2]);
  assert.deepEqual([...yillik.satirlar[1]], ['Örnek (2)', 1, 0, 0, 0, 1, 2, 18, 2, 2, 0, 4, 1, 2]);
  assert.deepEqual([...yillik.toplam], ['Genel toplam', 2, 3, 0, 0, 4, 9, 80, 6, 3, 1, 10, null, null]);
  const ocak = ctx.nobetExcelOzeti(ctx.hesaplananListe, 2027, 1);
  assert.deepEqual(ocak.yillik.toplam.slice(0, -2), ocak.aylik.toplam);
  assert.equal(JSON.stringify(ctx.personelListesi), once);
});

test('Excel indirme başında ve dosya hazırlanırken değişen çizelgeyi indirmez', async () => {
  let gecerli = false;
  const uyarilar = [];
  const ctx = vm.createContext({
    hesaplananListe: {}, cozumGecerliMi: () => gecerli, cozumuGecersizKil() {},
    alert: message => uyarilar.push(message), getYilAy: () => ({yil: 2027, ay: 1}),
    nobetExcelOlustur: () => ({xlsx: {writeBuffer: async () => { gecerli = false; }}})
  });
  vm.runInContext('async ' + functionSource('listeyiIndir'), ctx);
  await ctx.listeyiIndir();
  assert.match(uyarilar[0], /güncel değil/);
  gecerli = true;
  await ctx.listeyiIndir();
  assert.match(uyarilar[1], /değişti/);
});

test('Beşinci nöbet yükü yıl sınırını geçer, eksik ayları ve seçili ayı saymaz', () => {
  const context = vm.createContext({
    GUN_TIPLERI: ['hici', 'prs', 'cum', 'cmt', 'pzr'], GECMIS_DONEM_POLITIKASI: 'yil_basi_onceki_ay'
  });
  vm.runInContext(functionSource('gecmisOzetOlustur'), context);
  const person = { yillikGecmis: {
    2025: { 12: { hici: 5 } },
    2026: { 1: { hici: 4 }, 2: { gorevler: { Acil: 5 } }, 3: { cmt: null }, 12: { hici: '3', cmt: 2 } },
    2027: { 1: { hici: 6 }, 2: { hici: 0 } }
  } };
  const january = context.gecmisOzetOlustur(person, 2027, 1);
  assert.equal(january.besinciNobetYuku, 67); // Aralık iki kat, önceki Ocak bir kat.
  assert.equal(january.sonBesinciNobetAyFarki, 1);
  assert.equal(january.gecmisVeriOzeti.aySayisi, 0);
  assert.equal(january.yillikGerceklesen.hici, 0);
  assert.equal(context.gecmisOzetOlustur(person, 2027, 2).besinciNobetYuku, 100);
  assert.equal(context.gecmisOzetOlustur(person, 2027, 3).besinciNobetYuku, 50);
  assert.equal(context.gecmisOzetOlustur(person, 2027, 3).sonBesinciNobetAyFarki, 2);
  assert.equal(context.gecmisOzetOlustur(person, 2028, 1).sonBesinciNobetAyFarki, 12);
  assert.equal(context.gecmisOzetOlustur(person, 2028, 2).besinciNobetYuku, 0);
  assert.equal(context.gecmisOzetOlustur(person, 2028, 2).sonBesinciNobetAyFarki, null);
  assert.equal(context.gecmisOzetOlustur(person, 2028, 3).besinciNobetYuku, null);
});

test('joint duties require the entire group and respect exceptions and explicit families', () => {
  const context = vm.createContext({
    escapeHtml: String,
    BIRLIKTE_ESDEGER_AILE_ADI: 'AMELIYATHANE_MAVI_KOD_KVC',
    BIRLIKTE_ESDEGER_GOREVLER: new Set(['AMELIYATHANE', 'MAVI KOD', 'KVC']),
    getYilAy: () => ({ yil: 2026, ay: 10 }), getGunSayisi: () => 5,
    kurallar: [{ tur: 'birlikte', kisiler: [1, 2] }, { tur: 'birlikte', kisiler: [1, 2, 3] }],
    personelListesi: [1, 2, 3].map(id => ({ id, ad: 'P' + id })),
    birlikteIstisnalari: [{ personelId: '1', gun: 3 }],
    window: { ortoolsIstatistikler: { birlikte_gruplar: [
      { personel_ids: [3, 1, 2], hedef_gun_sayisi: 2, ust_sinir: 1,
        ortak_musait_gun_sayisi: 3, aile_uygun_gun_sayisi: 1, sinir_nedeni: 'Görev aileleri' },
      { personel_ids: [2, 1], hedef_gun_sayisi: 4 }
    ] } }
  });
  for (const name of ['normalizeGorevAdi', 'turkceyiAsciiYap', 'canonicalizeBirlikteGorevAdi',
    'birlikteAileAnahtari', 'birlikteGrupAnahtari', 'birlikteKuralUyeIds', 'grupGunBirlikteDetayi',
    'hesaplaGercekBirlikteGunMap', 'kuralPolitikaAlanlari', 'birlikteHedefiHesapla', 'birlikteOzetHtml']) {
    vm.runInContext(functionSource(name), context);
  }
  const slots = [{ ad: 'Ameliyathane #1' }, { ad: 'Mavi Kod' }, { ad: 'KVC' },
    { ad: 'Servis', gorevAilesi: 'Ortak' }, { ad: 'Acil', gorevAilesi: 'Ortak' },
    { ad: 'KVC', gorevAilesi: 'Özel' }];
  const result = context.hesaplaGercekBirlikteGunMap({
    1: { 0: 1, 1: 2, 2: 3 },
    2: { 0: 1, 1: 2 },
    3: { 0: 1, 1: 2, 2: 3 },
    4: { 0: 1, 1: 2, 5: 3 },
    5: { 3: 1, 4: 2 }
  }, slots);
  assert.deepEqual([...result['1|2|3'].gunler], [1]);
  assert.deepEqual([...result['1|2'].gunler], [1, 2, 4, 5]);
  const report = context.birlikteOzetHtml(result);
  assert.match(report, /5\/6 gün/);
  assert.match(report, /Ortak müsait gün 3 .*Aynı görev ailesine uygun gün 1 .*Üst sınır 1 gün .*Görev aileleri/);
  context.kurallar[0].hedefGunSayisi = 2;
  context.kurallar[1].hedefGunSayisi = 'hepsi';
  const manual = context.birlikteOzetHtml(result);
  assert.match(manual, /3\/4 gün .*2 ek gün/);
  assert.match(manual, /Hepsi .*1\/2/);
});

test('group preferences survive reload and invalidate targets only on a real edit', () => {
  const list = { appendChild(li) { this.row = li.innerHTML; } };
  let saves = 0, invalidations = 0;
  const context = vm.createContext({
    document: { getElementById: () => list, createElement: () => ({ style: {} }) },
    kurallar: [{ tur: 'birlikte', kisiler: [1, 2] }],
    personelListesi: [{ id: 1, ad: 'A&B' }, { id: 2, ad: 'B' }],
    escapeHtml: text => text.replaceAll('&', '&amp;'),
    hedefleriBayatIsaretle() { invalidations++; }, kaydetDebounced() { saves++; }
  });
  for (const name of ['normalizeLoadedKural', 'kuralPolitikaAlanlari',
    'birlikteKuralUyeIds', 'birlikteHedefDegistir', 'kuralListesiGuncelle']) {
    vm.runInContext(functionSource(name), context);
  }
  const fields = () => context.kuralPolitikaAlanlari(context.kurallar[0]);
  assert.equal(fields().hedefGunSayisi, undefined);
  for (const value of ['0', '-1', '2.5', '32', 'foo']) context.birlikteHedefDegistir(0, value);
  assert.equal(saves, 0);
  context.birlikteHedefDegistir(0, '2');
  context.birlikteHedefDegistir(0, '2');
  assert.equal(fields().hedefGunSayisi, 2);
  context.kurallar[0] = context.normalizeLoadedKural(JSON.parse(JSON.stringify(context.kurallar[0])));
  context.kuralListesiGuncelle();
  assert.match(list.row, /value="2" selected/);
  assert.match(list.row, /A&amp;B/);
  context.birlikteHedefDegistir(0, 'hepsi');
  assert.equal(fields().hedefGunSayisi, 'hepsi');
  context.birlikteHedefDegistir(0, '');
  assert.equal(Object.hasOwn(context.kurallar[0], 'hedefGunSayisi'), false);
  context.kurallar[0].politika = 'hard';
  context.birlikteHedefDegistir(0, '3');
  context.kuralListesiGuncelle();
  assert.doesNotMatch(list.row, /<select/);
  assert.equal(fields().hedefGunSayisi, undefined);
  assert.equal(saves, 3);
  assert.equal(invalidations, 3);
});

test('hour report uses custom hours including zero and counts Friday with weekends', () => {
  const context = vm.createContext({
    GUN_TIPLERI: ['hici', 'prs', 'cum', 'cmt', 'pzr'],
    WD_TIPLERI: ['hici', 'prs'], WE_TIPLERI: ['cum', 'cmt', 'pzr'],
    SAAT_DEGER: { hici: 8, prs: 8, cum: 16, cmt: 24, pzr: 16 },
    document: { getElementById: id => ({ value: { 'saat-hici': '12', 'saat-prs': '0', 'saat-cum': '4' }[id] }) }
  });
  vm.runInContext(functionSource('getSaatDeger') + functionSource('dagilimOzetHtml'), context);
  const rendered = context.dagilimOzetHtml({
    1: { tipSayilari: { hici: 1, prs: 1, cum: 0, cmt: 0, pzr: 0 } },
    2: { tipSayilari: { hici: 0, prs: 0, cum: 1, cmt: 0, pzr: 0 } }
  });
  assert.match(rendered, /Ay geneli[\s\S]*?<td>16<\/td><td>4–12<\/td>\s*<td>8<\/td><td>%50<\/td>/);
  assert.match(rendered, /Hafta sonu [^<]+<\/th><td>0–1<\/td>\s*<td>4<\/td>/);
});

test('backend requests have abortable timeouts', () => {
  assert.match(html, /const controller = new AbortController\(\)/);
  assert.match(html, /timeoutMs: 330000/);
  assert.match(html, /timeoutMs: 310000/);
});

test('preparation capacity awaits an explicit decision before target calculation', () => {
  assert.match(html, /async function hazirlikKapasiteKontrolEt\(requestData\)/);
  assert.match(html, /authFetch\(BACKEND_URL_KAPASITE/);
  const finalStart = html.indexOf('async function listeOlusturOrtools(');
  const finalEnd = html.indexOf('async function listeOlusturEskiBackend(', finalStart);
  const finalBody = html.slice(finalStart, finalEnd);
  const capacityCheck = finalBody.indexOf('await hazirlikKapasiteKontrolEt(requestData)');
  const finalRequest = finalBody.indexOf('authFetch(BACKEND_URL_ORTOOLS');
  assert.ok(capacityCheck >= 0 && finalRequest > capacityCheck);
  assert.match(html, /const eylem = await kararPromise/);
  assert.match(html, /hazirlikKullaniciKarariBekle\(girdiImzasi\)/);
  assert.match(html, /if \(eylem === 'retry'\) continue/);
  assert.match(html, /if \(eylem === 'partial_adopted'\) return/);
  assert.match(html, /Açık kullanıcı kararı olmadan hedef veya yeni çizelge üretimine geçilmez/);
});

test('task pools are sent as backup pools to every solver endpoint', () => {
  const modes = [...html.matchAll(/gorevHavuzlariModu:\s*['"]YEDEK['"]/g)];
  assert.ok(modes.length >= 3, 'hedef, kapasite ve çözüm istekleri YEDEK havuz modunu taşımalı');
});

test('capacity response normalization accepts nested and top-level partial contracts', () => {
  const normalize = evaluateFunctions(
    ['hazirlikKapasiteYanitiNormalizeEt'],
    'hazirlikKapasiteYanitiNormalizeEt'
  );
  const nestedPartial = { solver_status: 'OPTIMAL', bos_slot: 2 };
  const nestedDiagnosis = { pencereler: [{ baslangic: 1, bitis: 3 }] };
  const nested = normalize({
    fizibilite: { durum: 'infeasible', kismi_cozum: nestedPartial, teshis: nestedDiagnosis }
  });
  assert.equal(nested.durum, 'INFEASIBLE');
  assert.equal(nested.kismiCozum.bos_slot, 2);
  assert.equal(nested.teshis.pencereler.length, 1);

  const top = normalize({
    durum: 'INFEASIBLE',
    kismi_cozum: { solver_status: 'FEASIBLE', bos_slot: 4 },
    teshis: { rol_sorunlari: [{ gorev: 'Ambulans' }] },
    fizibilite: { durum: 'INFEASIBLE' }
  });
  assert.equal(top.kismiCozum.bos_slot, 4);
  assert.equal(top.teshis.rol_sorunlari[0].gorev, 'Ambulans');
});

test('preparation normalization preserves the shared demand contract', () => {
  const normalize = evaluateFunctions(
    ['hazirlikKapasiteYanitiNormalizeEt'],
    'hazirlikKapasiteYanitiNormalizeEt'
  );
  const report = {
    toplam_talep: 240,
    ayar_toplam: 220,
    hedef_modeli_talebi: 240,
    ayar_farki: -20,
    hedef_modeli_fark: 0,
    eksik_gunler: [],
    kritik_uyari: null
  };
  const topLevel = normalize({ talepRaporu: report });
  assert.equal(topLevel.talepRaporu.toplam_talep, 240);
  assert.equal(topLevel.talepRaporu.ayar_toplam, 220);
  const nested = normalize({
    fizibilite: { talep_raporu: { ...report, eksik_gunler: [29, 30], kritik_uyari: 'Gün tipi haritası eksik.' } }
  });
  assert.deepEqual(nested.talepRaporu.eksik_gunler, [29, 30]);
  assert.match(nested.talepRaporu.kritik_uyari, /eksik/);
});

test('preparation renderer exposes physical, configured and target demand totals', () => {
  const renderer = functionSource('hazirlikKapasiteSonucuGoster');
  assert.match(renderer, /talepRaporu/);
  assert.match(renderer, /toplam_talep/);
  assert.match(renderer, /gorev_sayisi_gunluk/);
  assert.match(renderer, /gun_sayisi/);
  assert.match(renderer, /Günlük görev × gün sayısı/);
  assert.match(renderer, /kaynak_gorev_sayisi/);
  assert.match(renderer, /sentetik_gorev_sayisi/);
  assert.match(renderer, /gorev_tanim_uyarisi/);
  assert.match(renderer, /Kaynak \+ sentetik görev/);
  assert.match(renderer, /ayar_toplam/);
  assert.match(renderer, /ayar_tamamlanmis_toplam/);
  assert.match(renderer, /ayar_eksik_roller/);
  assert.match(renderer, /hedef_modeli_talebi/);
  assert.match(renderer, /kritik_uyari/);
  assert.match(renderer, /eksik_gunler/);
  assert.match(renderer, /Görev talep sözleşmesi/);
});

test('special-task capacity counts repeated base-name slots', () => {
  const count = evaluateFunctions(
    ['normalizeGorevAdi', 'gorevSutunSayisi'],
    'gorevSutunSayisi'
  );
  const result = vm.runInNewContext(`(${count.toString()})('Ameliyathane')`, {
    gorevler: [
      { ad: 'Ameliyathane #1', baseName: 'Ameliyathane' },
      { ad: 'Ameliyathane #2', baseName: 'Ameliyathane' },
      { ad: 'Mavi Kod #1', baseName: 'Mavi Kod' }
    ],
    normalizeGorevAdi: value => String(value || '').replace(/ #\\d+$/, '').trim()
  });
  assert.equal(result, 2);
});

test('partial proof labels require both OPTIMAL status and explicit proof flag', () => {
  const proof = evaluateFunctions(
    ['hazirlikKismiOptimumKanitlandi'],
    'hazirlikKismiOptimumKanitlandi'
  );
  assert.equal(proof({ solver_status: 'OPTIMAL', optimum_kanitlandi: true }), true);
  assert.equal(proof({ solver_status: 'OPTIMAL', optimum_kanitlandi: false }), false);
  assert.equal(proof({ solver_status: 'FEASIBLE', optimum_kanitlandi: true }), false);
  assert.equal(proof({ solver_status: 'UNKNOWN', optimum_kanitlandi: false }), false);
});

test('pending preparation decision is a real promise and invalidation resolves it', async () => {
  const source = [
    'let bekleyenHazirlikKarari = null;',
    functionSource('hazirlikBekleyenKarariBitir'),
    functionSource('hazirlikKullaniciKarariBekle'),
    'return ({ wait: hazirlikKullaniciKarariBekle, finish: hazirlikBekleyenKarariBitir });'
  ].join('\n');
  const api = vm.runInNewContext(`(() => { ${source}; })()`);
  const pending = api.wait('signature-1');
  assert.equal(api.finish('stale'), true);
  assert.equal(await pending, 'stale');
  assert.equal(api.finish('retry'), false);
});

test('a stale in-flight capacity response is rejected before it restores panel state', () => {
  const body = functionSource('hazirlikKapasiteKontrolEt');
  const staleCheck = body.indexOf("girdiImzasi !== cozumGirdiImzasiOlustur()");
  const stateWrite = body.indexOf('hazirlikKapasiteSonucu = {');
  assert.ok(staleCheck >= 0 && stateWrite > staleCheck);
  const invalidation = functionSource('hedefleriBayatIsaretle');
  assert.match(invalidation, /hazirlikBekleyenKarariBitir\('stale'\)/);
  assert.match(invalidation, /hazirlikKismiCozumOnayi = null/);
});

test('conscious partial adoption uses full-model assignments and skips target API', () => {
  const adoption = functionSource('hazirlikKismiCozumuKabulEt');
  assert.match(adoption, /hazirlikKismiAtamalariniDogrula\(kismiCozum, gunSayisi\)/);
  assert.match(functionSource('hazirlikKismiAtamalariniDogrula'), /hazirlikKismiAtamalariNormalizeEt\(kismiCozum\)/);
  assert.match(adoption, /isleOrtoolsSonucu\(\{ atamalar, cizelge \}, gunSayisi\)/);
  assert.match(adoption, /donusenAtamaSayisi !== atamalar\.length/);
  assert.match(adoption, /hesaplananListe\._girdiImzasi = girdiImzasi/);
  assert.match(adoption, /hesaplananListe\._kismiCozum = true/);
  assert.match(adoption, /Kalite\/adalet optimizasyonu çalıştırılmadı/);
  assert.doesNotMatch(adoption, /authFetch/);

  const finalStart = html.indexOf('async function listeOlusturOrtools(');
  const finalEnd = html.indexOf('async function listeOlusturEskiBackend(', finalStart);
  const finalBody = html.slice(finalStart, finalEnd);
  const adoptedCheck = finalBody.indexOf("kapasiteKarari?.action === 'partial_adopted'");
  const finalRequest = finalBody.indexOf('authFetch(BACKEND_URL_ORTOOLS');
  assert.ok(adoptedCheck >= 0 && finalRequest > adoptedCheck);
  assert.match(finalBody.slice(adoptedCheck, finalRequest), /return\s*;/);
});

test('partial assignment contract rejects unknown, duplicate, and count-mismatched records', () => {
  const source = [
    'const personelListesi = [{ id: 1, ad: "A" }, { id: 2, ad: "B" }];',
    'const gorevler = [{ id: 1, ad: "G1" }, { id: 2, ad: "G2" }];',
    functionSource('hazirlikDizi'),
    functionSource('hazirlikAtamalari'),
    functionSource('hazirlikIlkSayi'),
    functionSource('hazirlikKismiAtamalariNormalizeEt'),
    functionSource('hazirlikKismiAtamalariniDogrula'),
    'return hazirlikKismiAtamalariniDogrula;'
  ].join('\n');
  const validate = vm.runInNewContext(`(() => { ${source} })()`);
  const base = {
    solver_status: 'OPTIMAL', doldurulan_slot: 2, toplam_slot: 3, bos_slot: 1,
    atamalar: [
      { personel_id: 1, gun: 1, slot_idx: 0 },
      { personel_id: 2, gun: 1, slot_idx: 1 }
    ]
  };
  assert.equal(validate(base, 31).gecerli, true);
  assert.equal(validate({ ...base, atamalar: [base.atamalar[0], { personel_id: 2, gun: 1, slot_idx: 0 }] }, 31).gecerli, false);
  assert.equal(validate({ ...base, atamalar: [base.atamalar[0], { personel_id: 1, gun: 1, slot_idx: 1 }] }, 31).gecerli, false);
  assert.equal(validate({ ...base, atamalar: [base.atamalar[0], { personel_id: 99, gun: 1, slot_idx: 1 }] }, 31).gecerli, false);
  assert.equal(validate({ ...base, atamalar: [base.atamalar[0], { personel_id: 99, personel_ad: 'B', gun: 1, slot_idx: 1 }] }, 31).gecerli, false);
  assert.equal(validate({ ...base, doldurulan_slot: 3 }, 31).gecerli, false);
  assert.equal(validate({ ...base, atamalar: [base.atamalar[0], { personel_id: 2, gun: 32, slot_idx: 1 }] }, 31).gecerli, false);
});

test('partial preview is read-only and separate from conscious adoption', () => {
  const action = functionSource('hazirlikKapasiteEylemiUygula');
  const previewBranch = action.slice(action.indexOf("eylem === 'preview'"), action.indexOf("eylem === 'partial'"));
  assert.match(previewBranch, /alan\.style\.display/);
  assert.doesNotMatch(previewBranch, /hesaplananListe|isleOrtoolsSonucu|hazirlikKismiCozumOnayi/);
  assert.match(html, /Kısmi çizelgeyi salt-okunur önizle/);
  assert.match(html, /Bilinçli olarak kısmi çizelge oluştur/);
  const table = functionSource('hazirlikKismiCizelgeTablosu');
  assert.match(table, /Array\.from\(\{ length: gunSayisi \}/);
  assert.match(table, /gorevler\.map/);
  assert.match(table, /escapeHtml\(personelAdi \|\| '—'\)/);
  assert.doesNotMatch(table, /hesaplananListe\s*=|atananlar\s*=|hazirlikKismiCozumOnayi\s*=/);
});

test('what-if cards show occupancy delta and distinguish proof from a found effect', () => {
  const format = evaluateFunctions(
    ['hazirlikKayitMetni', 'hazirlikWhatIfMetni'],
    'hazirlikWhatIfMetni'
  );
  const text = format({
    aciklama: 'Ara günü azalt', onceki_bos_slot: 12, bos_slot: 6,
    doldurulan_slot: 87, toplam_slot: 93, delta_bos_slot: 6
  });
  assert.match(text, /81\/93 → 87\/93/);
  assert.match(text, /6 boşluk kapandı/);
  const full = format({
    aciklama: 'Havuza kişi ekle', onceki_bos_slot: 1, bos_slot: 0,
    doldurulan_slot: 93, toplam_slot: 93, delta_bos_slot: 1,
    tam_doluluk_saglandi: true
  });
  assert.match(full, /tam dolu çizelge tanığı bulundu/);
  assert.match(html, /deltaKanitli \? 'Kanıtlı etki'/);
  assert.match(html, /karsilastirmaVar \? 'Bulunan iyileşme' : 'Geçerli çözüm tanığı'/);
  assert.match(html, /'Tam dolu çizelge tanığı'/);
});

test('preparation cancel and stale errors stay silent in target UI', () => {
  const body = functionSource('hedefleriHesapla');
  const catchStart = body.indexOf('} catch (error)');
  const catchBody = body.slice(catchStart);
  assert.match(catchBody, /if \(!error\?\.hazirlikKullaniciIptali\) hedefHatasiniGoster\(error\)/);
});

test('UNKNOWN partial can be previewed but cannot be adopted', () => {
  const flow = functionSource('hazirlikKapasiteKontrolEt');
  const clearIndex = flow.indexOf('cozumuGecersizKil(`Hazırlık kapasite durumu ${durum}`)');
  const waitIndex = flow.indexOf('hazirlikKullaniciKarariBekle(girdiImzasi)');
  assert.ok(clearIndex >= 0 && waitIndex > clearIndex);
  const renderer = functionSource('hazirlikKapasiteSonucuGoster');
  assert.match(renderer, /kismiOnizlemeVar = Boolean\(kismiCozum && atamalar\.length\)/);
  assert.match(renderer, /kismiBenimsemeVar = Boolean\(durum === 'INFEASIBLE' && kismiOnizlemeVar\)/);
  assert.match(renderer, /kismiOnizlemeVar \? '<button[^']+data-hazirlik-action="preview"/);
  assert.match(renderer, /kismiBenimsemeVar[\s\S]*data-hazirlik-action="partial"/);
  const action = functionSource('hazirlikKapasiteEylemiUygula');
  assert.match(action, /if \(normalize\.durum !== 'INFEASIBLE'\)/);
});

test('capacity-affecting edits invalidate the previous preparation result', () => {
  const reasons = [
    'Resmi tatil eklendi.',
    'Görev havuzu değişti.',
    'Personel kuralı eklendi.',
    'Görev kısıtlaması eklendi.',
    'Mazeret veya izin değişti.',
    'Tüm mazeret ve izinler temizlendi.',
    'Ara gün değeri değişti.',
    'Kurum profili değişti.',
    'Geçmiş Excel verisi yüklendi.',
    'Geçmiş gün tipi verisi değişti.',
    'Saat değeri değişti.'
  ];
  for (const reason of reasons) {
    assert.ok(html.includes(`hedefleriBayatIsaretle('${reason}')`), `missing invalidation: ${reason}`);
  }
  assert.match(html, /hazirlikPaneli\.innerHTML = ''/);
  assert.match(html, /Tam doluluğun imkânsız olduğu kanıtlandı/);
  assert.match(html, /Maksimum ara gün değeri değişti\./);
  const invalidation = functionSource('hedefleriBayatIsaretle');
  assert.match(invalidation, /if \(hesaplananListe \|\| window\.sonExcelUrl\)/);
  assert.match(invalidation, /cozumuGecersizKil/);
});

test('task capacity and quota edits invalidate the right plan state', () => {
  assert.match(functionSource('gorevKapasiteDegistir'), /hedefleriBayatIsaretle\('Görev kapasite hedefi değişti\.'\)/);
  assert.match(functionSource('ozelGorevKotalariniYenidenDagit'), /await hedefleriHesapla\(\{ kotalariSifirla: true \}\)/);
  assert.match(functionSource('hedefleriHesaplaOrtoolsAsync'), /hedefleriBayatIsaretle\('Görev kotaları yeniden dağıtıldı\.'\)/);
  assert.match(functionSource('gorevKotasiDegistir'), /hedefleriBayatIsaretle\('Kişi görev kotası değişti\.'\)/);
  const planInvalidation = functionSource('hedefleriBayatIsaretle');
  assert.match(planInvalidation, /aktifPlanKontrati = null/);
  assert.match(planInvalidation, /aktifPlanHash = null/);
  assert.match(planInvalidation, /hazirlikKapasiteSonucu = null/);
  assert.match(planInvalidation, /cozumuGecersizKil/);
});

test('strict contract sends authority fields without global manual bypass', () => {
  assert.match(html, /function normalizeYetkiliGorevler\(value\)/);
  assert.match(html, /yetkiliGorevler:\s*normalizeYetkiliGorevler\(p\.yetkiliGorevler\)/);
  assert.doesNotMatch(html, /ignoreManualConflicts/);
  assert.doesNotMatch(html, /listeOlusturOrtools\([^\n]*,\s*true\)/);
  assert.doesNotMatch(html, /çakışmalar kullanıcı onayıyla yok sayılıyor/i);
});

test('stale plan (409/PlanBayat) invalidates targets instead of adopting an unseen plan', () => {
  // İstemci solve isteğinde tuttuğu planHash'i gönderir.
  assert.match(html, /planHash:\s*aktifPlanHash/);
  // 409 + PlanBayat özel olarak yakalanmalı (genel hataya karışmadan).
  assert.match(html, /response\.status === 409 && result\.error_type === 'PlanBayat'/);
  assert.doesNotMatch(html, /aktifPlanHash = result\.guncelPlanHash/);
  assert.match(functionSource('listeOlusturOrtools'), /hedefleriBayatIsaretle\('Plan girdileri değişti\.'/);
});

test('empty-slot swap suggestions are surfaced as non-mutating candidates', () => {
  // Backend'in ürettiği eyleme dönük öneriler rapora alınmalı ve render edilmeli.
  assert.match(html, /takasOnerileri:\s*ist\.takas_onerileri \|\| \[\]/);
  assert.match(html, /Boş Slot İçin Düzeltme Adayları/);
  assert.match(html, /o\.tur === 'dogrudan_atama'/);
  assert.match(html, /tam modelde yeniden çözülmeden kesin çözüm sayılmaz/i);
});

test('12/12 half-shift is clearly unverified and never auto-applied', () => {
  assert.match(html, /12\/12 — model dışı taslak/);
  assert.match(html, /Doğrulanmamıştır; açık alt-slot modeli gerekir ve otomatik uygulanmaz/);
  assert.doesNotMatch(html, /manuelAtamalar\.push\([\s\S]{0,500}yari_vardiya/);
});

test('max ara gun (112) is configurable and sent to the solve endpoint', () => {
  assert.match(html, /id="inp-max-aragun"/);
  assert.match(html, /maxAraGun:\s*parseInt\(document\.getElementById\('inp-max-aragun'\)\?\.value\) \|\| 0/);
  assert.ok([...html.matchAll(/maxAraGun:\s*parseInt\(document\.getElementById\('inp-max-aragun'\)\?\.value\) \|\| 0/g)].length >= 3);
});

test('min nobet shortfall (112) is warned with completion suggestion', () => {
  // Backend istatistikleri min_nobet_aciklari uretir; frontend uyari panelinde gosterir.
  assert.match(html, /window\.ortoolsIstatistikler\?\.min_nobet_aciklari \|\| \[\]/);
  assert.match(html, /kişi min nöbetine ulaşamadı/);
  // Kim/ne kadar eksik + somut oneri (escape'li — XSS guvenli).
  assert.match(html, /escapeHtml\(a\.personel_ad\)/);
  assert.match(html, /escapeHtml\(a\.oneri\)/);
  assert.match(html, /a\.acik/);
});

test('leave types egitim/rapor are first-class and consistently gate availability', () => {
  // Ayrı Eğitim + Rapor giriş butonları.
  assert.match(html, /mazeretUygula\('egitim'\)/);
  assert.match(html, /mazeretUygula\('rapor'\)/);
  // Tek kaynak müsaitlik yardımcısı beş türü de kapsamalı.
  assert.match(html, /function personelIzinliMi\(p, gun\)/);
  assert.match(html, /p\?\.egitimler\?\.includes\(gun\)/);
  assert.match(html, /p\?\.raporlar\?\.includes\(gun\)/);
  // Grid görünürlüğü + CSS.
  assert.match(html, /cell\.classList\.add\('cal-egitim'\)/);
  assert.match(html, /cell\.classList\.add\('cal-rapor'\)/);
  assert.match(html, /\.cal-egitim\s*{/);
  assert.match(html, /\.cal-rapor\s*{/);
  // Her iki endpoint payload'ında egitimler+raporlar (hedef + coz = 2'şar).
  assert.ok([...html.matchAll(/egitimler:\s*p\.egitimler \|\| \[\]/g)].length >= 2);
  assert.ok([...html.matchAll(/raporlar:\s*p\.raporlar \|\| \[\]/g)].length >= 2);
});

test('kurum profili (112) selection persists and is sent to both endpoints', () => {
  // Adım 1'de profil seçimi UI'si (Genel / 112).
  assert.match(html, /id="inp-kurum-profili"/);
  assert.match(html, /112 \/ Ambulans/);
  // Saf yardımcı: yalnız "112" -> "112", geri kalan her şey "genel" (geriye uyumlu default).
  assert.match(html, /function getKurumProfili\(\)/);
  assert.match(html, /deger === '112' \? '112' : 'genel'/);
  // Kalıcı saklama: localStorage anahtarı + değişimde kaydet + açılışta geri yükle.
  assert.match(html, /const KURUM_PROFILI_KEY = 'nobet_kurum_profili'/);
  assert.match(html, /localStorage\.setItem\(KURUM_PROFILI_KEY, getKurumProfili\(\)\)/);
  assert.match(html, /kurumProfiliniGeriYukle\(\)/);
  // Her iki endpoint payload'ında da gönderilmeli.
  const coz = [...html.matchAll(/kurumProfili:\s*getKurumProfili\(\)/g)];
  assert.ok(coz.length >= 2, 'kurumProfili hem hedef hem coz payloadinda olmali');
});

test('infeasibility details render the human-readable sentence, not raw IDs', () => {
  // Saf yardimci: backend'in urettigi neden.detay.aciklama cumlesini cikarir.
  const metin = evaluateFunctions(
    ['hazirlikNedenAciklamasi'],
    'hazirlikNedenAciklamasi'
  );
  assert.equal(
    metin({ detay: { aciklama: 'Ayhan için 17. gün manuel atama var.' } }),
    'Ayhan için 17. gün manuel atama var.'
  );
  // Aciklama yoksa isimli alanlardan cumle kurar; ham ID'ye dusmez.
  assert.match(
    metin({ detay: { personel_ad: 'Veli', gun: 3 } }),
    /Veli/
  );
  assert.match(
    metin({ detay: { mazeretli_adlar: ['Ayhan', 'Veli'], gun: 5 } }),
    /Ayhan, Veli/
  );
  assert.match(
    metin({ detay: { grup_adlari: ['Ayhan', 'Can'] } }),
    /Ayhan, Can/
  );
  // Hicbir insan-dili alani yoksa bos doner (jenerik mesaj devrede kalir).
  assert.equal(metin({ detay: { slot_idx: 2 } }), '');
  assert.equal(metin({}), '');
  assert.equal(metin(null), '');

  // Panel bu cumleyi neden nesnesinden turetip escape ederek basar.
  const renderer = functionSource('hazirlikKapasiteSonucuGoster');
  assert.match(renderer, /const nedenAciklamasi = hazirlikNedenAciklamasi\(neden\)/);
  assert.match(renderer, /\$\{escapeHtml\(nedenAciklamasi\)\}/);
});

test('cross-task contention diagnosis reaches the rendered UI (no dead field)', () => {
  // Backend yeni alanlar üretir: teshis.aday_kesisimi_aciklari ve
  // teshis.ortak_butce_kapasitesi. Bunlar ekrana da basılmalı; aksi halde
  // INFEASIBLE raporunda kullanıcı yine boş "rol_sorunlari: []" görür.
  const renderer = functionSource('hazirlikKapasiteSonucuGoster');
  assert.match(renderer, /const kesisimAciklari = hazirlikDizi\(teshis\?\.aday_kesisimi_aciklari\)/);
  assert.match(renderer, /ortakButce = teshis\?\.ortak_butce_kapasitesi/);
  // Her iki kaynak da "sorun kartları" listesine girmeli.
  assert.match(renderer, /\.\.\.\(ortakButce\?\.aciklama \? \[String\(ortakButce\.aciklama\)\] : \[\]\)/);
  assert.match(renderer, /\.\.\.kesisimAciklari\.map\(x => hazirlikKayitMetni\(x\)\)/);
  // Engel kategorisi de görünmeli, yoksa metin ekrana hiç dökülmez.
  const kategoriler = functionSource('hazirlikEngelKategorileri');
  assert.match(kategoriler, /normalize\.teshis\?\.aday_kesisimi_aciklari/);
  assert.match(kategoriler, /ortak_butce_kapasitesi\?\.eksik/);
  assert.match(kategoriler, /çekişme: 'Görevler arası çekişme'/);
});

test('person-level zero-candidate profiles render as non-proof diagnosis clues', () => {
  const renderer = functionSource('hazirlikKapasiteSonucuGoster');
  assert.match(renderer, /adayProfilleri = hazirlikDizi\(/);
  assert.match(renderer, /teshis\?\.feasibility_debug\?\.aday_profilleri/);
  assert.match(renderer, /hazirlikAdayProfilMetni\(profil\)/);
  assert.match(renderer, /INFEASIBLE/);
  assert.match(renderer, /Tek ba.*kan.*değildir/);

  const metin = evaluateFunctions(['hazirlikAdayProfilMetni'], 'hazirlikAdayProfilMetni');
  assert.match(
    metin({
      personel_ad: 'Ayşe',
      musait_gun_sayisi: 27,
      aday_gun_sayisi: 0,
      neden_sayilari: { 'kısıtlı görev': 2 },
      rol_ornekleri: { AMATEM: ['görev havuzu'] }
    }),
    /Ayşe.*27 müsait gün.*0 aday gün.*görev havuzu/
  );
});
