import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const html = readFileSync('public/index.html', 'utf8');
const script = [...html.matchAll(/<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/gi)]
  .map(match => match[1]).join('\n');
const clone = value => value === undefined ? undefined : JSON.parse(JSON.stringify(value));
const UID = 'same-user';
const MONTH = `users/${UID}/months/2026_9`;
const WORKSPACE = `users/${UID}/settings/workspace`;

function monthData(revision = 4) {
  return { ayarlar: { yil: '2026', ay: '9', gunluk: '2', aragun: '2', kurumProfili: '112', maxAraGun: '6' },
    personelListesi: [{ id: 'person-1', ad: 'Test personel' }], gorevler: [], step: 4,
    _meta: { revision, updatedAt: 100 } };
}

function cloud(initial = {}) {
  const store = { docs: new Map(Object.entries(initial).map(([key, value]) => [key, clone(value)])), reads: [], writes: [], failReads: new Set(), failWrites: false, writeBarrier: null };
  const snapshot = path => ({ exists: store.docs.has(path), id: path.split('/').at(-1), data: () => clone(store.docs.get(path)) });
  function reference(path) {
    return { path, collection(name) { return reference(`${path}/${name}`); }, doc(id) { return reference(`${path}/${id}`); },
      orderBy(field, direction) { assert.equal(field, '_meta.updatedAt'); assert.equal(direction, 'desc'); return this; },
      limit(count) { assert.equal(count, 1); return this; },
      async get(options) {
        store.reads.push({ path, options: clone(options) });
        if (store.failReads.has(path)) throw new Error('Simulated network read failure');
        if (path.endsWith('/months')) {
          const docs = [...store.docs.entries()].filter(([key]) => key.startsWith(`${path}/`))
            .sort((a, b) => Number(b[1]._meta?.updatedAt || 0) - Number(a[1]._meta?.updatedAt || 0)).slice(0, 1).map(([key]) => snapshot(key));
          return { docs, empty: docs.length === 0 };
        }
        return snapshot(path);
      },
      async set(value) { store.docs.set(path, clone(value)); store.writes.push({ path, value: clone(value) }); }
    };
  }
  store.db = { collection: reference, async runTransaction(callback) {
    if (store.failWrites) throw new Error('Simulated network write failure');
    if (store.writeBarrier) await store.writeBarrier;
    const pending = [];
    const result = await callback({
      get: async ref => {
        assert.equal(pending.length, 0, 'Firestore transactions must read before writing');
        return snapshot(ref.path);
      },
      set: (ref, value) => pending.push({ path: ref.path, value: clone(value) }),
      update: (ref, value) => {
        assert.ok(store.docs.has(ref.path));
        pending.push({ path: ref.path, value: { ...store.docs.get(ref.path), ...clone(value) } });
      }
    });
    for (const write of pending) { store.docs.set(write.path, write.value); store.writes.push(write); } return result;
  } };
  return store;
}

function browser(store, local = {}, search = '') {
  const values = new Map(Object.entries(local)); const elements = new Map(); const timers = new Map(); const alerts = []; const statuses = [];
  const defaults = { 'inp-yil': '2025', 'inp-ay': '12', 'inp-gunluk': '8', 'inp-aragun': '2', 'inp-max-aragun': '5', 'inp-kurum-profili': 'genel' };
  function element(id) { if (!elements.has(id)) elements.set(id, { value: defaults[id] ?? '', style: {}, textContent: '', innerHTML: '', checked: false, classList: { add() {}, remove() {} }, addEventListener() {}, remove() {}, querySelector: selector => element(`${id} ${selector}`), querySelectorAll: () => [], appendChild() {}, insertBefore() {}, setAttribute() {}, click() {} }); return elements.get(id); }
  const auth = { currentUser: { uid: UID, isAnonymous: false }, getRedirectResult: async () => null, onAuthStateChanged() {}, signOut: async () => {} };
  const firestore = Object.assign(() => store.db, { FieldValue: { serverTimestamp: () => 200 } });
  const context = vm.createContext({ AbortController, firebase: { auth: () => auth, firestore }, document: { getElementById: element, querySelector: element, querySelectorAll: () => [], addEventListener() {}, createElement: element },
    localStorage: { getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, String(value)), removeItem: key => values.delete(key) }, window: { location: { search }, addEventListener() {} }, URLSearchParams, location: { reload() {} }, console: { log() {}, warn() {}, error() {} }, alert: text => alerts.push(text), confirm: () => true,
    setTimeout(callback) { const id = timers.size + 1; timers.set(id, callback); return id; }, clearTimeout: id => timers.delete(id), URL, Blob, Date, _testStatuses: statuses });
  vm.runInContext(script, context, { filename: 'public/index.html' });
  const renderers = ['tatilListesiGuncelle', 'kuralListesiGuncelle', 'gorevKisitlamaListesiGuncelle', 'havuzMevcutListeGuncelle', 'manuelAtamaListesiGuncelle', 'gorevleriGuncelle', 'personelTablosuGuncelle', 'ozetTablosuGuncelle', 'selectleriGuncelle', 'mazeretGridOlustur', 'hedefTablosuGuncelle', 'ozelGorevSectionGuncelle', 'onizlemeGuncelle', 'solverTeshisGuncelle'];
  vm.runInContext(`${renderers.map(name => `${name} = () => {};`).join('\n')} updateSyncStatus = (status, detail) => _testStatuses.push({status, detail});`, context);
  return { run: expression => vm.runInContext(expression, context), element, local: values, timers, alerts, statuses, auth };
}

test('live verification suppresses debug payloads only for test runs and keeps calculation inputs', async () => {
  for (const testMode of [true, false]) {
    const app = browser(cloud(), {}, testMode ? '?canliTest=1' : '');
    app.auth.currentUser.getIdToken = async () => 'synthetic';
    app.run(`globalThis.fetch = async (url, opts) => ({ body: JSON.parse(opts.body), auth: opts.headers.Authorization });
             console.log('[HEDEF] synthetic');
             globalThis.opts = { method: 'POST', body: JSON.stringify({
               frontendLoglar: ['private'], saatDegerleri: { cum: 0 }, tanilama: { istekId: 'test' }
             }) }`);
    assert.equal(app.run('_debugLogBuffer.length'), testMode ? 0 : 1);
    for (const endpoint of ['BACKEND_URL_HEDEF', 'BACKEND_URL_KAPASITE', 'BACKEND_URL_ORTOOLS', 'BACKEND_URL']) {
      const { body, auth } = await app.run(`authFetch(${endpoint}, opts)`);
      assert.equal(auth, 'Bearer synthetic');
      assert.equal(body.canliTest, testMode ? true : undefined);
      assert.equal(body.frontendLoglar?.[0], testMode ? undefined : 'private');
      assert.equal(body.saatDegerleri.cum, 0);
      assert.equal(body.tanilama.istekId, 'test');
    }
    if (testMode) {
      await assert.rejects(app.run('authFetch(BACKEND_URL_DEBUG_EVENT, opts)'), /Canlı test modunda/);
      await assert.rejects(app.run('authFetch(BACKEND_URL_KADRO_YUKLE, opts)'), /Canlı test modunda/);
    }
    assert.equal(app.timers.size, 0);
  }
});

test('October summary counts holiday hours and exempts a day only for groups allowing exceptions', () => {
  const app = browser(cloud(), {}, '?canliTest=1');
  app.element('inp-yil').value = '2026';
  app.element('inp-ay').value = '10';
  for (const [tip, hours] of Object.entries({ hici: 6, prs: 0, cum: 10, cmt: 14, pzr: 20 })) {
    app.element('saat-' + tip).value = String(hours);
  }
  app.run(`
    personelListesi = [12.5, 2, 3, 4, 5, 6, 7, 8, 9].map(id => ({ id, ad: 'P' + id }));
    gorevler = [{ ad: 'Ameliyathane #1', baseName: 'Ameliyathane' }, { ad: 'Mavi Kod' }, { ad: 'KVC' }];
    kurallar = [{ tur: 'birlikte', kisiler: ['12.5', 2, 3] }, { tur: 'birlikte', kisiler: [2, 12.5] }];
    birlikteIstisnalari = [{ personelId: '3', gun: 1 }];
    resmiTatiller = [{ gun: '5', tip: 'pzr' }];
    const atamalar = Array.from({ length: 93 }, (_, i) => ({
      gun: 1 + Math.floor(i / 3), slot_idx: i % 3, personel_id: personelListesi[i % 9].id
    }));
    const result = isleOrtoolsSonucu({ atamalar }, 31);
    const counts = () => Object.values(hesaplaGercekBirlikteGunMap(result.atanan, gorevler)).map(g => g.gunler.length);
  `);
  assert.deepEqual(clone(app.run('counts()')), [10, 11]);
  assert.deepEqual(clone(app.run("kurallar[0].politika = 'kullanici_onayli'; counts()")), [10, 11]);
  assert.deepEqual(clone(app.run("kurallar[0].politika = 'hard'; counts()")), [11, 11]);
  assert.deepEqual(clone(app.run("kurallar[0].politika = 'soft'; kurallar[0].aslaGevsetme = true; counts()")), [11, 11]);
  const html = app.run('dagilimOzetHtml(result.kisiAtama)');
  assert.match(html, /Ay geneli<\/th><td>10–11<\/td>\s*<td>858<\/td>/);
  assert.match(html, /<td>92–102<\/td>\s*<td>95,33<\/td><td>%4,9<\/td>/);
  assert.match(html, /Hafta içi [^<]+<\/th><td>[^<]+<\/td>\s*<td>198<\/td>/);
  assert.match(html, /Hafta sonu [^<]+<\/th><td>[^<]+<\/td>\s*<td>660<\/td>/);
  const input = { hici: '0', prs: 12, cum: -1, cmt: 7.5, pzr: null };
  for (const [tip, hours] of Object.entries(input)) app.element('saat-' + tip).value = hours;
  assert.deepEqual(clone(app.run('GUN_TIPLERI.map(getSaatDeger)')), [0, 12, 16, 24, 16]);
});

test('Şubat önizlemesi kayar haftayı ve izin tercihlerini güncel atamalardan sayar', () => {
  const app = browser(cloud());
  app.element('inp-yil').value = '2027';
  app.element('inp-ay').value = '2';
  app.element('inp-aragun').value = '2';
  const html = app.run(`
    personelListesi = [
      {id:1, ad:'<P1>', nobetIzinleri:[1, 11, 15, 19], mazeretler:[14]},
      {id:2, ad:'P2', yillikIzinler:[8, 9, 10], nobetIzinleri:[9, 3]},
    ];
    aySonu = {anahtar:aySonuAnahtari(2027, 2), secim:{gunler:{'2027-01-31':[aySonuKimligi(personelListesi[1])]}}};
    resmiTatiller = [{gun:4, tip:'cmt'}];
    yerlesimOzetHtml({1:{gunler:[10,7,7,4,24]},2:{gunler:[5,12]}},2027,2,cizelgePersonelAdlari());
  `);
  assert.match(html, /7 günde 3 veya daha fazla nöbet alan 1 kişi/);
  assert.match(html, /Nöbet izni öncesi 1\/2 talep karşılandı/);
  assert.match(html, /&lt;P1&gt; \(4, 7, 10\)/);
  assert.doesNotMatch(html, /<P1>/);
  assert.match(html, /ardından pazar<\/th><td>1<\/td><td>.*\(4–7\)/);
  assert.match(html, /P2 \(5 Cuma, izin başlangıcı 8\)/);
  assert.match(html, /18\. gün nöbet, 19\. gün izin/);
  assert.match(html, /değerlendirme dışı kalan talepler<\/th><td>3<\/td>/);
  assert.match(html, /3\. gün, ay başı dinlenmesi/);
  assert.match(html, /daha kısa aralık<\/th><td>2<\/td>/);
  assert.match(html, /daha uzun aralık<\/th><td>1<\/td><td>.*\(10–24\)/);
});

function aylikUyarlamaOrnegi() {
  const app = browser(cloud());
  app.element('inp-yil').value = '2027';
  app.element('inp-ay').value = '2';
  app.element('inp-gunluk').value = '1';
  app.run(`
    gorevler = [{id:1,ad:'Salon',ozel:true}];
    personelListesi = Array.from({length:14}, (_,i) => ({id:i+1,ad:'<P'+(i+1)+'>'}));
    gorevKisitlamalari = personelListesi.slice(0,5).map(p =>
      ({personelId:p.id,gorevAdi:'Salon',exclusive:false,nobetSayisi:{min:4,max:5}}));
    gorevHavuzlari = {Salon:personelListesi.slice(5).map(p => String(p.id))};
    gorevHavuzSinirlari = {Salon:{min:1,max:2}};
    const onayla = () => {
      const {rol,imza,onay} = aylikAltSinirDurumlari()[0];
      aylikAltSinirSecimleri = [{rol,imza,personelIds:onay.personelIds}];
    };
  `);
  return app;
}

test('Aylık onay hedef, önizleme ve elle düzenlenen listede aynı sayıda eksiltmeye izin verir', async () => {
  const app = aylikUyarlamaOrnegi();
  app.run(`
    const dagit = (...asil) => {
      const sayilar = [...asil,...Array(9).fill(1)];
      let gun = 0;
      return sayilar.map(sayi => Array.from({length:sayi}, () => ++gun));
    };
    const plan = dagit(3,4,4,4,4);
    const sorunlar = gunler => sonListeKisitSorunlari(gunler.flatMap((liste,i) =>
      liste.map(gun => ({gun,personelId:String(i+1),gorevAdi:'Salon'}))));
    let dagilim = plan;
    hedefHesaplaOrtools = async () => ({
      basari:true,planHash:'aylik',planKontrati:{},
      hedefler:dagilim.map((liste,i) => {
        const h = {id:i+1,hedef_toplam:liste.length,hedef_hici:0,hedef_prs:0,hedef_cum:0,hedef_cmt:0,hedef_pzr:0,
          adalet:{hedef_rol_gunleri:Object.fromEntries(liste.map(g => [g,'Salon']))}};
        for (const g of liste) h['hedef_'+getGunTipi(2027,2,g)]++;
        return h;
      })
    });
    kaydet = () => {};
  `);
  assert.match(app.run('sorunlar(plan).join()'),/Kişi kartındaki sınır/);
  await assert.rejects(app.run('hedefleriHesaplaOrtoolsAsync()'), /eksik veya tutarsız/);
  app.run('onayla()');
  assert.equal(await app.run('hedefleriHesaplaOrtoolsAsync()'),true);
  assert.equal(app.run('personelListesi[0].gorevKotalari.Salon'),3);
  assert.deepEqual(clone(app.run('sorunlar(plan)')),[]);
  const html = app.run(`yerlesimOzetHtml(Object.fromEntries(plan.map((gunler,i) =>
    [i+1,{gunler}])),2027,2,cizelgePersonelAdlari())`);
  assert.match(html,/Bu ay bir eksik nöbet verilenler<\/th><td>1<\/td><td>&lt;P1&gt; \(Salon, 4 → 3\)/);
  assert.match(app.run('sorunlar(dagit(3,3,5,4,4)).join()'),/en fazla 1 kişi/);
  assert.match(app.run('sorunlar(dagit(2,5,4,4,4)).join()'),/Kişi kartındaki sınır/);
  assert.match(app.run('sorunlar(dagit(6,4,4,4,4)).join()'),/Kişi kartındaki sınır/);
  app.run('dagilim = dagit(3,3,5,4,4)');
  await assert.rejects(app.run('hedefleriHesaplaOrtoolsAsync()'), /eksik veya tutarsız/);
  assert.equal(app.run('personelListesi[1].gorevKotalari.Salon'),4);
});

test('Aylık onay aynı aya kaydedilir, yeni aday eklemez ve diğer aylara kopyalanmaz', async () => {
  const app = aylikUyarlamaOrnegi();
  app.run('gorevKotaOverrides = {1:{Salon:4}}; onayla(); gorevKotaOverrides = {}');
  const beklenen = {aylikAltSinirOnaylari:[{yil:2027,ay:2,gorevAdi:'Salon',adet:1,personelIds:[2,3,4,5]}]};
  assert.deepEqual(clone(app.run('aylikAltSinirIstekAlanlari()')),beklenen);
  const subat = clone(app.run('veriPaketiOlustur(2027,2)'));
  const diger = browser(cloud({[`users/${UID}/months/2027_2`]:subat,
    [`users/${UID}/months/2027_3`]:{...monthData(),ayarlar:{yil:'2027',ay:'3',gunluk:'1'}}}));
  await diger.run('yukle({yil:2027,ay:2})');
  assert.deepEqual(clone(diger.run('aylikAltSinirIstekAlanlari()')),beklenen);
  await diger.run('yukle({yil:2027,ay:3})');
  await diger.run('oncekiAydanCek()');
  assert.equal(diger.run('gorevKisitlamalari.length'),5);
  assert.deepEqual(clone(diger.run('aylikAltSinirSecimleri')),[]);
  assert.deepEqual(clone(app.run('kilitliHedefler[2] = {hici:4}; aylikAltSinirIstekAlanlari()')),{});
  app.run('kilitliHedefler = {}; gorevKisitlamalari[0].nobetSayisi.max = 6');
  assert.deepEqual(clone(app.run('aylikAltSinirIstekAlanlari()')),{});
  for (const [yil,ay] of [[2028,2],[2027,4],[2027,3]]) {
    app.element('inp-yil').value = String(yil);
    app.element('inp-ay').value = String(ay);
    assert.equal(app.run('aylikAltSinirDurumlari().length'),0);
  }
  app.run(`gorevler = [1,2].map(i => ({ad:'Salon #'+i, baseName:'Salon', ozel:true}));
    gorevHavuzSinirlari.Salon = {min:5,max:6};`);
  assert.deepEqual(clone(app.run('aylikAltSinirDurumlari().map(d => [d.kapasite,d.alt,d.onay.adet,d.etkin])')),[[62,65,3,false]]);
});

test('Hedefler eksiksiz rol günlerini kişi bazında gösterir, kapasiteye ve elle girilen kotalara dokunmaz', async () => {
  const app = browser(cloud());
  app.element('inp-yil').value = '2027';
  app.element('inp-ay').value = '1';
  app.element('inp-gunluk').value = '3';
  app.run(`
    gorevler = ['KVC','Salon #1','Salon #2'].map((ad,i) => normalizeLoadedGorev({ad,ozel:true},i));
    gorevKapasiteAyar = {KVC:{toplam:30}, Salon:{toplam:60}};
    personelListesi = Array.from({length:12}, (_, i) => ({id:i+0.5,ad:'P'+i}));
    manuelAtamalar = [{personelId:0.5,gun:1,gorevAdi:'KVC'}];
    gorevKotaOverrides = {'4.5':{KVC:0}};
    const hedefler = personelListesi.map(({id},i) => {
      const h = {id:String(id),hedef_toplam:0,hedef_hici:0,hedef_prs:0,hedef_cum:0,hedef_cmt:0,hedef_pzr:0,
        adalet:{hedef_rol_gunleri:{}},gorev_kotalari:{}};
      for(let d=i%4+1; d<=31; d+=4) {
        h.adalet.hedef_rol_gunleri[d] = i<4 ? 'KVC' : 'Salon';
        h['hedef_'+getGunTipi(2027,1,d)]++;
        h.hedef_toplam++;
      }
      return h;
    });
    hedefler[0].gorev_kotalari = {KVC:8};
    kilitliHedefler = {'0.5':Object.fromEntries(GUN_TIPLERI.map(t=>[t,hedefler[0]['hedef_'+t]]))};
    const ayarlar = () => JSON.stringify([gorevKapasiteAyar,manuelAtamalar,gorevKotaOverrides,kilitliHedefler]);
    const onceki = ayarlar();
    let yerel = 0;
    ozelGorevKotalariniDagit = () => { yerel++; };
    kaydet = () => {};
    hedefHesaplaOrtools = async () => ({basari:true,hedefler:[...hedefler].reverse(),planHash:'plan'});
  `);
  assert.equal(await app.run('hedefleriHesaplaOrtoolsAsync()'),true);
  assert.deepEqual(clone(app.run('personelListesi.map(p=>p.gorevKotalari)')), Array.from({length:12}, (_,i) => {
    const toplam = i%4===3 ? 7 : 8;
    return {KVC:i<4 ? toplam : 0, Salon:i<4 ? 0 : toplam};
  }));
  assert.deepEqual(clone(app.run('[yerel, ayarlar()===onceki, aktifPlanHash, hedeflerBayatMi()]')), [0,true,'plan',false]);

  // Yarım yanıt, yanlış gün, eksik sütun ya da sabit atama/kota çelişkisi
  // halinde önceki yerel dağıtım çalışır. Kısmi sayımlar tabloya sızmaz.
  app.run('const yedek = JSON.stringify(hedefler)');
  for (const degisiklik of [
    'delete hedefler[11].adalet',
    'delete hedefler[11].adalet.hedef_rol_gunleri[4]',
    'hedefler[11].adalet.hedef_rol_gunleri[4]="KVC"',
    'hedefler[11].hedef_hici--; hedefler[11].hedef_cum++',
    'hedefler[11].gorev_kotalari={Salon:6}',
    'manuelAtamalar[0].gorevAdi="Salon"',
    'gorevKotaOverrides["4.5"].KVC=1'
  ]) {
    app.run(`yerel=0; hedefler.splice(0,hedefler.length,...JSON.parse(yedek));
             manuelAtamalar[0].gorevAdi="KVC"; ${degisiklik}`);
    await app.run('hedefleriHesaplaOrtoolsAsync()');
    assert.equal(app.run('yerel'),1,degisiklik);
    assert.deepEqual(clone(app.run('personelListesi[1].gorevKotalari')),{},degisiklik);
  }
  assert.deepEqual(clone(app.run('personelListesi[4].gorevKotalari')), {KVC:1});
});

test('live verification reads the server month and never saves edits, history or workspace', async () => {
  const next = `users/${UID}/months/2026_10`;
  const server = cloud({
    [MONTH]: monthData(), [WORKSPACE]: { lastPeriod: { yil: 2026, ay: 9 } },
    [next]: { ...monthData(), ayarlar: { ...monthData().ayarlar, ay: '10' } }
  });
  const key = `nobet_v2_${UID}_2026_9`;
  const local = {
    [key]: JSON.stringify({ ...monthData(), personelListesi: [] }),
    [`${key}_sync`]: JSON.stringify({ pending: true, revision: 4 })
  };
  const browserTest = browser(server, local, '?canliTest=1');
  await browserTest.run('yukle()');
  assert.equal(browserTest.run('personelListesi[0].id'), 'person-1');
  browserTest.run("personelListesi[0].ad = 'Preview'; kaydetDebounced()");
  assert.equal(await browserTest.run('kaydetDonem(2026, 9, true)'), false);
  assert.equal(await browserTest.run(`firestoreKaydet({}, '${UID}', 2026, 9)`), false);
  assert.equal(await browserTest.run(`aktifDonemiBuluttaIsaretle('${UID}', 2026, 9)`), false);
  browserTest.run(`donemiYereleYaz({}, '${UID}', 2026, 9); firestoreKaydetDebounced({}, '${UID}', 2026, 9)`);
  browserTest.run("authFetch = () => { throw new Error('Unexpected request'); }; _logFrontendEvent('test', {}); kadroDosyaYukle({})");
  assert.match(browserTest.alerts.pop(), /test modunda kadro yüklenemez/);
  await browserTest.run('kaydetVeBildir()');
  assert.match(browserTest.alerts.pop(), /test modunda kayıt kapalıdır/);
  for (const action of ['portalBildirimUygula(0)', 'portalBildirimReddet(0)']) {
    await browserTest.run(action);
    assert.match(browserTest.alerts.pop(), /test modunda portal kaydı kapalıdır/);
  }
  await assert.rejects(browserTest.run('portalKarariniYaz()'), /test modunda portal kaydı kapalıdır/);
  await browserTest.run('cizelgeyiGecmiseKaydet()');
  assert.match(browserTest.alerts.pop(), /test modunda geçmişe kayıt kapalıdır/);
  await browserTest.run('buluttanYenidenYukle()');
  assert.equal(browserTest.run('personelListesi[0].ad'), 'Test personel');
  browserTest.element('inp-ay').value = '10';
  await browserTest.run('donemDegisti()');
  assert.deepEqual(clone(browserTest.run('aktifDonem')), { yil: 2026, ay: 10 });
  assert.ok(server.reads.some(read => read.path === next && read.options?.source === 'server'));
  let signedOut = false;
  browserTest.auth.signOut = async () => { signedOut = true; };
  await browserTest.run('cikisYap()');
  assert.equal(signedOut, true);
  assert.deepEqual(Object.fromEntries(browserTest.local), local);
  assert.equal(browserTest.timers.size, 0);
  assert.equal(server.writes.length, 0);
});

test('live verification never substitutes a stale local copy after a server read failure', async () => {
  const server = cloud({ [MONTH]: monthData() });
  server.failReads.add(MONTH);
  const local = { [`nobet_v2_${UID}_2026_9`]: JSON.stringify(monthData()) };
  const pc = browser(server, local, '?canliTest=1');
  await pc.run('yukle({yil:2026, ay:9})');
  assert.equal(pc.run('personelListesi.length'), 0);
  assert.match(pc.alerts[0], /sunucu kaydı/);
  assert.equal(server.writes.length, 0);
  assert.deepEqual(Object.fromEntries(pc.local), local);
});

test('two computers resume the same cloud period despite different local periods', async () => {
  const server = cloud({ [MONTH]: monthData(), [WORKSPACE]: { lastPeriod: { yil: 2026, ay: 9 } } });
  const pcA = browser(server, { [`nobet_last_yil_${UID}`]: '2025', [`nobet_last_ay_${UID}`]: '12' }); const pcB = browser(server, { [`nobet_last_yil_${UID}`]: '2026', [`nobet_last_ay_${UID}`]: '1' });
  await pcA.run('yukle()'); await pcB.run('yukle()');
  for (const pc of [pcA, pcB]) { assert.deepEqual(clone(pc.run('aktifDonem')), { yil: 2026, ay: 9 }); assert.equal(pc.run('personelListesi[0].id'), 'person-1'); assert.equal(pc.run('currentStep'), 4); assert.equal(pc.element('inp-kurum-profili').value, '112'); assert.equal(pc.element('inp-max-aragun').value, '6'); assert.equal(pc.timers.size, 0); }
  assert.equal(server.writes.length, 0);
  assert.ok(server.reads.some(read => read.path === WORKSPACE && read.options?.source === 'server'));
});

test('legacy account resumes its most recently saved cloud month', async () => {
  const server = cloud({ [MONTH]: monthData() }); const pc = browser(server); assert.equal(pc.run(`getFirestoreWorkspaceRef('${UID}').path`), WORKSPACE); assert.deepEqual(clone(await pc.run(`bulutSonDonemOku('${UID}')`)), { yil: 2026, ay: 9 }); assert.ok(server.reads.some(read => read.path === `users/${UID}/months`));
});

test('failed period read preserves local fallback without uploading stale or empty data', async () => {
  const server = cloud({ [MONTH]: monthData(), [WORKSPACE]: { lastPeriod: { yil: 2026, ay: 9 } } }); server.failReads.add(MONTH); const localData = monthData(1); localData.personelListesi[0].ad = 'Local unsynced work';
  const pc = browser(server, { [`nobet_v2_${UID}_2026_9`]: JSON.stringify(localData) }); await pc.run('yukle()'); assert.equal(pc.run('personelListesi[0].ad'), 'Local unsynced work'); assert.equal(server.writes.length, 0); assert.equal(pc.timers.size, 0); assert.equal(await pc.run('kaydetDonem(2026, 9, true)'), false); assert.equal(server.docs.get(MONTH).personelListesi[0].ad, 'Test personel'); assert.equal(server.writes.length, 0); assert.ok(pc.statuses.some(status => status.status === 'error'));
});

test('revision guard rejects a second computer overwriting a newer cloud revision', async () => {
  const server = cloud({ [MONTH]: monthData(), [WORKSPACE]: { lastPeriod: { yil: 2026, ay: 9 } } }); const pcA = browser(server); const pcB = browser(server); await pcA.run('yukle()'); await pcB.run('yukle()'); pcA.run("personelListesi[0].ad = 'Newer computer A work'"); assert.equal(await pcA.run('kaydetDonem(2026, 9, true)'), true); assert.equal(server.docs.get(MONTH)._meta.revision, 5); pcB.run("personelListesi[0].ad = 'Stale computer B work'"); assert.equal(await pcB.run('kaydetDonem(2026, 9, true)'), false); assert.equal(server.docs.get(MONTH).personelListesi[0].ad, 'Newer computer A work'); assert.equal(server.docs.get(MONTH)._meta.revision, 5); assert.equal(pcB.run('personelListesi[0].ad'), 'Stale computer B work'); assert.ok(pcB.statuses.some(status => status.status === 'conflict'));
});

test('unknown revision and changed user refuse a cloud write', async () => {
  const server = cloud({ [MONTH]: monthData() }); const pc = browser(server); assert.equal(await pc.run(`firestoreKaydet({}, '${UID}', 2026, 9)`), false); await pc.run('yukle({yil: 2026, ay: 9})'); pc.auth.currentUser.uid = 'another-user'; assert.equal(await pc.run(`firestoreKaydet({}, '${UID}', 2026, 9)`), false); assert.equal(server.writes.length, 0);
});

test('manual save waits for the server before confirming success', async () => {
  const server = cloud({ [MONTH]: monthData(), [WORKSPACE]: { lastPeriod: { yil: 2026, ay: 9 } } }); const pc = browser(server); await pc.run('yukle()'); let release; server.writeBarrier = new Promise(resolve => { release = resolve; }); const saved = pc.run('kaydetVeBildir()'); await Promise.resolve(); await Promise.resolve(); assert.equal(pc.alerts.length, 0); assert.equal(server.writes.length, 0); release(); await saved; assert.equal(server.docs.get(MONTH)._meta.revision, 5); assert.equal(pc.alerts.length, 1); assert.match(pc.alerts[0], /bulut/i);
});

test('pending local draft survives reload when the server revision is unchanged', async () => {
  const server = cloud({ [MONTH]: monthData(), [WORKSPACE]: { lastPeriod: { yil: 2026, ay: 9 } } });
  const pcA = browser(server);
  await pcA.run('yukle()');
  pcA.run("personelListesi[0].ad = 'Offline draft'");
  server.failWrites = true;
  assert.equal(await pcA.run('kaydetDonem(2026, 9, true)'), false);
  const key = `nobet_v2_${UID}_2026_9`;
  const syncMeta = JSON.parse(pcA.local.get(`${key}_sync`));
  assert.equal(syncMeta.pending, true);
  assert.equal(syncMeta.revision, 4);

  server.failWrites = false;
  const pcB = browser(server, Object.fromEntries(pcA.local));
  await pcB.run('yukle()');
  assert.equal(pcB.run('personelListesi[0].ad'), 'Offline draft');
  assert.equal(server.docs.get(MONTH).personelListesi[0].ad, 'Test personel');
  assert.equal(server.writes.length, 0);
});

test('pending draft with a newer server revision stays local but is blocked from upload', async () => {
  const server = cloud({ [MONTH]: monthData(), [WORKSPACE]: { lastPeriod: { yil: 2026, ay: 9 } } });
  const pcA = browser(server);
  await pcA.run('yukle()');
  pcA.run("personelListesi[0].ad = 'Stale local draft'");
  await pcA.run('kaydetDonem(2026, 9, false)');
  server.docs.set(MONTH, { ...monthData(5), personelListesi: [{ id: 'person-1', ad: 'Remote newer work' }] });

  const pcB = browser(server, Object.fromEntries(pcA.local));
  await pcB.run('yukle()');
  assert.equal(pcB.run('personelListesi[0].ad'), 'Stale local draft');
  assert.equal(await pcB.run('kaydetDonem(2026, 9, true)'), false);
  assert.equal(server.docs.get(MONTH).personelListesi[0].ad, 'Remote newer work');
  assert.equal(server.writes.length, 0);
  assert.ok(pcB.statuses.some(status => status.status === 'conflict'));
  // A rejected save must retain the original base revision in local metadata;
  // otherwise a reload could make the stale draft look current and permit an
  // eventual overwrite of the remote revision.
  const pcC = browser(server, Object.fromEntries(pcB.local));
  await pcC.run('yukle({yil: 2026, ay: 9})');
  assert.equal(pcC.run('personelListesi[0].ad'), 'Stale local draft');
  assert.equal(await pcC.run('kaydetDonem(2026, 9, true)'), false);
  assert.equal(server.docs.get(MONTH).personelListesi[0].ad, 'Remote newer work');
});

test('failed month read removes a previously trusted revision before fallback', async () => {
  const server = cloud({ [MONTH]: monthData(), [WORKSPACE]: { lastPeriod: { yil: 2026, ay: 9 } } });
  const pc = browser(server);
  await pc.run('yukle()');
  assert.equal(pc.run(`_donemBulutRevizyonlari.get('${`nobet_v2_${UID}_2026_9`}')`), 4);
  server.failReads.add(MONTH);
  await pc.run('yukle({yil: 2026, ay: 9})');
  assert.equal(pc.run(`_donemBulutRevizyonlari.has('${`nobet_v2_${UID}_2026_9`}')`), false);
  assert.equal(await pc.run('kaydetDonem(2026, 9, true)'), false);
  assert.equal(server.writes.length, 0);
});

test('period switch aborts when saving the previous period is rejected', async () => {
  const server = cloud({
    [MONTH]: monthData(),
    [WORKSPACE]: { lastPeriod: { yil: 2026, ay: 9 } },
    [`users/${UID}/months/2026_10`]: { ...monthData(1), ayarlar: { ...monthData(1).ayarlar, ay: '10' } }
  });
  const pc = browser(server);
  await pc.run('yukle()');
  // Make the current month's trusted revision stale before changing period.
  server.docs.set(MONTH, { ...monthData(5), personelListesi: [{ id: 'person-1', ad: 'Remote newer work' }] });
  pc.element('inp-yil').value = '2026';
  pc.element('inp-ay').value = '10';
  await pc.run('donemDegisti()');
  assert.deepEqual(clone(pc.run('aktifDonem')), { yil: 2026, ay: 9 });
  assert.equal(pc.element('inp-ay').value, '9');
  assert.equal(server.docs.get(`users/${UID}/months/2026_10`).ayarlar.ay, '10');
});

test('guest immediate save reports local success and never touches Firestore', async () => {
  const server = cloud({ [MONTH]: monthData() });
  const pc = browser(server);
  pc.auth.currentUser.isAnonymous = true;
  await pc.run('yukle({yil: 2026, ay: 9})');
  assert.equal(await pc.run('kaydetDonem(2026, 9, true)'), true);
  assert.equal(server.writes.length, 0);
});

test('immediate save cancels an older pending timer and writes only the latest draft', async () => {
  const server = cloud({ [MONTH]: monthData(), [WORKSPACE]: { lastPeriod: { yil: 2026, ay: 9 } } });
  const pc = browser(server);
  await pc.run('yukle()');
  pc.run("personelListesi[0].ad = 'Old scheduled draft'");
  await pc.run('kaydetDonem(2026, 9, false)');
  const oldCallbacks = [...pc.timers.values()];
  pc.run("personelListesi[0].ad = 'Latest immediate draft'");
  assert.equal(await pc.run('kaydetDonem(2026, 9, true)'), true);
  for (const callback of oldCallbacks) callback();
  await Promise.resolve();
  assert.equal(server.writes.length, 2); // month + workspace transaction
  assert.equal(server.docs.get(MONTH).personelListesi[0].ad, 'Latest immediate draft');
});

test('period switch preserves the previous snapshot and advances the shared period pointer', async () => {
  const nextMonth = `users/${UID}/months/2026_10`;
  const server = cloud({
    [MONTH]: monthData(),
    [WORKSPACE]: { lastPeriod: { yil: 2026, ay: 9 } },
    [nextMonth]: { ...monthData(0), ayarlar: { ...monthData(0).ayarlar, ay: '10' }, personelListesi: [{ id: 'person-1', ad: 'October data' }] }
  });
  const pc = browser(server);
  await pc.run('yukle()');
  pc.run("personelListesi[0].ad = 'September snapshot'");
  pc.element('inp-yil').value = '2026';
  pc.element('inp-ay').value = '10';
  await pc.run('donemDegisti()');
  assert.deepEqual(clone(pc.run('aktifDonem')), { yil: 2026, ay: 10 });
  assert.equal(pc.run('personelListesi[0].ad'), 'October data');
  assert.equal(server.docs.get(MONTH).personelListesi[0].ad, 'September snapshot');
  assert.deepEqual(server.docs.get(WORKSPACE).lastPeriod, { yil: 2026, ay: 10 });
});

test('kısıt görünüm sırası ve aylık nöbet sayısı ayla saklanır, başka cihaz ve önceki aydan kopyada korunur', async () => {
  const data = monthData();
  data.personelListesi = [1,2,3].map(id => ({id,ad:'Kişi ' + id}));
  data.gorevler = [{ad:'KVC',ozel:true}, {ad:'Ameliyathane',ozel:true}, {ad:'Mavi Kod',ozel:true}];
  data.gorevHavuzlari = {KVC:['2']};
  data.gorevHavuzSinirlari = {KVC:{min:1,max:2}};
  data.gorevKisitlamalari = ['KVC','Ameliyathane','KVC'].map((gorevAdi,i) =>
    ({personelId:i+1,gorevAdi,exclusive:false,...(i === 0 ? {nobetSayisi:{min:4,max:5}} : {})}));
  Object.assign(data.gorevKisitlamalari[0], {tasmaGorevi:'Mavi Kod',ikinciTasmaGorevi:'Ameliyathane'});
  data.ekipDestekleri = {KVC:[{gorevAdi:'Mavi Kod'},{gorevAdi:'Ameliyathane'}]};
  const sonraki = `users/${UID}/months/2026_10`;
  const server = cloud({
    [MONTH]: data, [WORKSPACE]: {lastPeriod:{yil:2026,ay:9}},
    [sonraki]: {...monthData(),ayarlar:{...data.ayarlar,ay:'10'}}
  });
  const pc = browser(server);
  const sira = app => clone(app.run('siraliKisitlamalar().map(kart => kart.id)'));
  await pc.run('yukle()');
  assert.deepEqual(sira(pc),['1','2','3']);
  pc.run('kisitlamalariGrupla()');
  assert.deepEqual(sira(pc),['1','3','2']);
  assert.equal(await pc.run('kaydetDonem(2026,9,true)'),true);
  const ay = server.docs.get(MONTH);
  assert.deepEqual(ay.kisitlamaSirasi,['1','3','2']);
  assert.deepEqual(ay.gorevKisitlamalari.map(k=>k.personelId),[1,2,3]);
  const yerel = JSON.parse(pc.local.get(`nobet_v2_${UID}_2026_9`));
  assert.deepEqual(yerel.kisitlamaSirasi,ay.kisitlamaSirasi);
  assert.deepEqual(yerel.gorevHavuzSinirlari,data.gorevHavuzSinirlari);
  assert.deepEqual(yerel.ekipDestekleri,data.ekipDestekleri);
  const diger = browser(server);
  await diger.run('yukle({yil:2026,ay:9})');
  assert.deepEqual(sira(diger),['1','3','2']);
  assert.deepEqual(clone(diger.run('gorevHavuzSinirlari')),data.gorevHavuzSinirlari);
  assert.deepEqual(clone(diger.run('ekipDestekleri')),data.ekipDestekleri);
  await diger.run('yukle({yil:2026,ay:10})');
  assert.deepEqual(sira(diger),[]);
  assert.deepEqual(clone(diger.run('gorevHavuzSinirlari')),{});
  assert.deepEqual(clone(diger.run('ekipDestekleri')),{});
  await diger.run('oncekiAydanCek()');
  assert.deepEqual(clone(diger.run('gorevHavuzSinirlari')),data.gorevHavuzSinirlari);
  assert.deepEqual(clone(diger.run('ekipDestekleri')),data.ekipDestekleri);
  assert.equal(diger.run('gorevKisitlamalari[0].ikinciTasmaGorevi'),'Ameliyathane');
  assert.deepEqual(sira(diger),['1','3','2']);
  assert.deepEqual(clone(diger.run('gorevKisitlamalari[0].nobetSayisi')),{min:4,max:5});
  diger.run('kisitlamaIstisnalari = [{personelId:1}]; personelSil("1")');
  assert.deepEqual(sira(diger),['3','2']);
  assert.deepEqual(clone(diger.run('kisitlamaSirasi')),['3','2']);
  assert.equal(diger.run('kisitlamaIstisnalari.length'),0);
  assert.deepEqual(clone(diger.run('gecerliKisitlamaSirasi([4,2,"2","3",1])')),['2','3']);
});

test('eski ekip sütunları görev tercihine dönüşürken kayıtlı çizelge ve manuel sütunlar korunur', async () => {
  const data = monthData();
  data.ayarlar.gunluk = '5';
  data.gorevler = ['KVC','Mavi Kod #1','Mavi Kod #2','Ameliyathane #1','Ameliyathane #2']
    .map((ad, id) => ({id, ad, ozel:true}));
  data.personelListesi = [1,2].map(id => ({id,ad:'Kişi ' + id}));
  data.gorevKisitlamalari = [1,2].map(personelId => ({
    personelId, gorevAdi:'KVC', exclusive:true, tasmaGorevi:'Ameliyathane',
    ...(personelId === 1 ? {ikinciTasmaGorevi:'Mavi Kod'} : {})
  }));
  data.manuelAtamalar = [{personelId:2,gun:1,gorevIdx:4,gorevAdi:'Ameliyathane #2'}];
  const tercihler = {KVC:[{gorevAdi:'Mavi Kod'},{gorevAdi:'Ameliyathane'}]};
  const server = cloud({[MONTH]: data});
  const eski = browser(server);
  await eski.run('yukle({yil:2026,ay:9})');
  server.docs.set(MONTH, clone(eski.run(`
    ekipDestekleri = {KVC:[{gorevAdi:'Mavi Kod',slotIdx:1},{gorevAdi:'Ameliyathane',slotIdx:3}]};
    hesaplananListe = {atanan:{1:{0:1,4:2},2:{0:2,2:1}},siraliGorevler:gorevler,_girdiImzasi:cozumGirdiImzasiOlustur()};
    veriPaketiOlustur(2026,9)
  `)));
  const pc = browser(server);
  await pc.run('yukle({yil:2026,ay:9})');
  assert.deepEqual(clone(pc.run('ekipDestekleri')),tercihler);
  assert.deepEqual(clone(pc.run('manuelAtamalar')),data.manuelAtamalar);
  assert.equal(pc.run('cozumGecerliMi()'),true);
  assert.deepEqual(clone(pc.run('hesaplananListe.atanan[1]')),{0:1,4:2});
  assert.match(pc.run('ekipOzetHtml(hesaplananListe.atanan,gorevler,2)'), /Mavi Kod · 1 gün.*Ameliyathane · 1 gün/);
  assert.equal(server.writes.length,0);
  const imza = server.docs.get(MONTH).sonucSnapshot.girdiImzasi;
  const esdeger = () => pc.run(`cozumImzasiEsdegerMi(${JSON.stringify(imza)},cozumGirdiImzasiOlustur())`);
  assert.equal(esdeger(),true);
  pc.run('manuelAtamalar[0].gorevIdx = 3');
  assert.equal(esdeger(),false);
  pc.run('manuelAtamalar[0].gorevIdx = 4; ekipDestekleri.KVC.reverse()');
  assert.equal(esdeger(),false);
  const yeni = browser(server);
  await yeni.run('yukle({yil:2026,ay:10})');
  await yeni.run('oncekiAydanCek()');
  assert.deepEqual(clone(yeni.run('ekipDestekleri')),tercihler);
  assert.equal(yeni.run('gorevKisitlamalari[1].ikinciTasmaGorevi'),undefined);
  assert.equal(server.docs.get(MONTH).sonucSnapshot.girdiImzasi,imza);
});

test('previous-month copy prefers a newer cloud record over stale local data', async () => {
  const nextMonth = `users/${UID}/months/2026_10`;
  const stale = { ...monthData(1), personelListesi: [{ id: 'person-1', ad: 'Stale local previous month' }] };
  const server = cloud({
    [MONTH]: { ...monthData(4), personelListesi: [{ id: 'person-1', ad: 'Fresh cloud previous month' }] },
    [WORKSPACE]: { lastPeriod: { yil: 2026, ay: 10 } },
    [nextMonth]: { ...monthData(1), ayarlar: { ...monthData(1).ayarlar, ay: '10' }, personelListesi: [{ id: 'person-1', ad: 'Current month' }] }
  });
  const pc = browser(server, { [`nobet_v2_${UID}_2026_9`]: JSON.stringify(stale) });
  await pc.run('yukle()');
  await pc.run('oncekiAydanCek()');
  assert.equal(pc.run('personelListesi[0].ad'), 'Fresh cloud previous month');
  assert.ok(pc.alerts.length > 0);
});

test('deleted remote previous month does not resurrect a pending local copy', async () => {
  const nextMonth = `users/${UID}/months/2026_10`;
  const pending = { ...monthData(4), personelListesi: [{ id: 'person-1', ad: 'Deleted remote local draft' }] };
  const server = cloud({
    [WORKSPACE]: { lastPeriod: { yil: 2026, ay: 10 } },
    [nextMonth]: { ...monthData(1), ayarlar: { ...monthData(1).ayarlar, ay: '10' }, personelListesi: [{ id: 'person-1', ad: 'Current month' }] }
  });
  const key = `nobet_v2_${UID}_2026_9`;
  const pc = browser(server, {
    [key]: JSON.stringify(pending),
    [`${key}_sync`]: JSON.stringify({ pending: true, revision: 4 })
  });
  await pc.run('yukle()');
  await pc.run('oncekiAydanCek()');
  assert.equal(pc.run('personelListesi[0].ad'), 'Current month');
  assert.ok(pc.alerts.some(message => /veri.*bulunamad/i.test(message)));
  assert.equal(server.writes.length, 0);
});

const requestPath = 'mazeret_bildirimleri/example';
const draftKey = `nobet_v2_${UID}_2026_9`;
const request = { id: 'example', ad: 'Test personel', yil: 2026, ay: 9, gunler: [7, 8],
  tur: 'rapor', durum: 'bekliyor', referans: 'R-1' };

async function portalBrowser() {
  const data = monthData();
  data.personelListesi[0].egitimler = [7, 9];
  const server = cloud({ [MONTH]: data, [requestPath]: request });
  const pc = browser(server);
  await pc.run('yukle({yil: 2026, ay: 9})');
  pc.run(`_portalBildirimler = [${JSON.stringify(request)}];
    portalModalCiz = () => {}; _logFrontendEvent = () => {};`);
  return { server, pc };
}

test('otomatik mazeretler mevcut çizelge işaretlerini korur ve yalnız portal günlerini taşır', async () => {
  const {pc,server} = await portalBrowser();
  pc.run(`
    const kisi = personelListesi[0];
    kisi.mazeretler = [1]; kisi.yillikIzinler = [4]; kisi.sabitler = [6];
    manuelAtamalar = [{personelId:kisi.id,gun:3}];
    const kayit = {ad:kisi.ad, yil:2026, ay:9, gunler:[1,2,3,4,6,7], tur:'mazeret',
      referans:'ILK123', durum:'onaylandi', otomatik:true, not:'Gizli', kadroDocId:'ozel'};
    const iz = portalIzleme = {yil:2026,ay:9,uid:'same-user',gecmis:[],hareketler:[],durdur:[],kayitlar:[
      kayit, {...kayit,ad:'Bilinmeyen',referans:'BOS123'}, {...kayit,tur:'yillik',durum:'bekliyor',gunler:[11]}
    ]};
    portalEsitle()
  `);
  assert.deepEqual(clone(pc.run('kisi.mazeretler')), [1,2]);
  assert.deepEqual(clone(pc.run('kisi.yillikIzinler')), [4]);
  assert.deepEqual(clone(pc.run('kisi.sabitler')), [6]);
  assert.deepEqual(clone(pc.run('kisi.egitimler')), [7,9]);
  assert.match(pc.run('iz.uyari'), /Eğitim/);
  assert.match(pc.run('iz.uyari'), /Manuel atama/);
  assert.match(pc.run('iz.uyari'), /Bilinmeyen/);
  await pc.run('bekleyenBulutKaydiniGonder()');
  const once = server.docs.get(MONTH);
  assert.deepEqual(once.portalIzleri, [{pid:'person-1',ref:'ILK123',gunler:[2]}]);
  assert.doesNotMatch(JSON.stringify(once), /Gizli|ozel"/);
  pc.run('portalEsitle()');
  assert.ok(!pc.run('_bekleyenBulutKaydi'));
  pc.run(`
    const yeni = {...kayit, gunler:[8],referans:'YEN123'};
    iz.kayitlar = [yeni];
    iz.hareketler = [{...kayit,eylem:'duzelt',onceki:kayit,sonraki:yeni}];
    portalEsitle()
  `);
  assert.deepEqual(clone(pc.run('kisi.mazeretler')), [1,8]);
  pc.run('iz.kayitlar = []; portalEsitle()');
  assert.deepEqual(clone(pc.run('kisi.mazeretler')), [1,8], 'belgenin eksik olması silmeye yetmez');
  pc.run("iz.hareketler.push({...yeni,eylem:'sil',onceki:yeni}); portalEsitle()");
  assert.deepEqual(clone(pc.run('kisi.mazeretler')), [1]);
  await pc.run('bekleyenBulutKaydiniGonder()');
  assert.deepEqual(server.docs.get(MONTH).portalIzleri, []);
});

test('çizelgede onaylı gün değişirken bekleyen kayıt önce yazılır ve geç gelen dinleyici fazladan kayıt açmaz', async () => {
  const {pc,server} = await portalBrowser();
  await pc.run(`
    const kisi = personelListesi[0];
    const eski = {id:'a'.repeat(32),ad:kisi.ad,yil:2026,ay:9,gunler:[14,15,16],tur:'mazeret',
      durum:'onaylandi',otomatik:true,referans:'MZ1416',not:'Kişisel metin'};
    const takip = portalIzleme = {yil:2026,ay:9,uid:'same-user',gecmis:[],hareketler:[],kayitlar:[eski]};
    kisi.mazeretler = [14,15,16,21];
    portalIzleri = [{pid:kisi.id,ref:eski.referans,gunler:eski.gunler}];
    selectedCells = [{pid:kisi.id,gun:15}];
    kaydet();
    let gonderilen;
    authFetch = async (url,opts) => {
      gonderilen = JSON.parse(opts.body);
      return {ok:true,json:async()=>({ok:true,adet:1,revizyon:gonderilen.revizyon+1,izler:[
        {tur:'nobetizni',gunler:[15],ref:'NI0015',pid:kisi.id},{gunler:[14,16],pid:kisi.id,ref:'KAL016'}
      ]})};
    };
    mazeretUygula('nobetizni')
  `);
  assert.equal(pc.alerts.length,0);
  const ilk = server.docs.get(MONTH);
  assert.equal(ilk._meta.revision,5);
  assert.deepEqual(ilk.personelListesi[0].mazeretler,[14,15,16,21]);
  assert.equal(pc.run('gonderilen.revizyon'),5);
  assert.equal(pc.run('takip.kayitlar.length'),0);
  assert.deepEqual(JSON.parse(pc.local.get(draftKey + '_sync')), {pending:false,revision:6});
  assert.doesNotMatch(pc.local.get(draftKey),/Kişisel metin/);
  assert.equal(pc.run('_bekleyenBulutKaydi'),null);
  pc.run(`
    takip.hareketler = [{ad:kisi.ad,eylem:'duzelt',onceki:eski,sonraki:{...eski,referans:'KAL016',gunler:[14,16]}}];
    portalEsitle();
    takip.kayitlar = [{...eski,referans:'KAL016',gunler:[14,16]},
      {...eski,tur:'nobetizni',referans:'NI0015',gunler:[15]}];
    portalEsitle()
  `);
  assert.deepEqual(clone(pc.run('kisi.mazeretler')),[14,16,21]);
  assert.deepEqual(clone(pc.run('kisi.nobetIzinleri')),[15]);
  assert.equal(pc.run('_bekleyenBulutKaydi'),null);
  assert.equal(pc.run('takip.uyari'),'');
});

test('otomatik yıllık izin düzeltme ve iptalinde yalnız portal günleri değişir, izler ayla birlikte saklanır', async () => {
  const {pc, server} = await portalBrowser();
  pc.run(`
    const kisi = personelListesi[0];
    kisi.mazeretler = [1]; kisi.yillikIzinler = [3]; kisi.sabitler = [4];
    manuelAtamalar = [{personelId:kisi.id,gun:5}];
    const izin = {yil:2026,ay:9,ad:kisi.ad,tur:'yillik',gunler:[1,2,3,4,5,7,8],
      durum:'onaylandi',referans:'YI1000',otomatik:true,kadroDocId:'ozel-anahtar',not:'ozel-not'};
    const iz = portalIzleme = {yil:2026,ay:9,uid:'same-user',gecmis:[],hareketler:[],kayitlar:[izin]};
    portalEsitle()
  `);
  assert.deepEqual(clone(pc.run('kisi.yillikIzinler')), [2,3,8]);
  assert.match(pc.run('iz.uyari'), /Manuel atama/);
  assert.match(pc.run('iz.uyari'), /Mazeret/);
  assert.match(pc.run('iz.uyari'), /Eğitim/);
  assert.deepEqual(clone(pc.run('portalIzleri')), [{pid:'person-1',ref:'YI1000',tur:'yillik',gunler:[2,8]}]);
  pc.run(`
    const yeni = {...izin,gunler:[3,8,11],referans:'YI2000'};
    iz.kayitlar = [yeni];
    portalEsitle();
    iz.hareketler.push({...izin,eylem:'duzelt',onceki:izin,sonraki:yeni});
    portalEsitle()
  `);
  assert.deepEqual(clone(pc.run('kisi.yillikIzinler')), [3,8,11]);
  await pc.run('bekleyenBulutKaydiniGonder()');
  const data = server.docs.get(MONTH);
  assert.deepEqual(data.portalIzleri, [{pid:'person-1',ref:'YI2000',tur:'yillik',gunler:[8,11]}]);
  assert.doesNotMatch(JSON.stringify(data), /ozel-anahtar|ozel-not/);
  const tekrar = browser(server);
  await tekrar.run('yukle({yil:2026,ay:9})');
  tekrar.run(`
    const iz = portalIzleme = {yil:2026,ay:9,uid:'same-user',gecmis:[],hareketler:[],kayitlar:[]};
    portalEsitle()
  `);
  assert.deepEqual(clone(tekrar.run('personelListesi[0].yillikIzinler')), [3,8,11]);
  tekrar.run(`
    iz.hareketler.push({ad:'Test personel',eylem:'sil',kaynak:'yonetici',
      onceki:{tur:'yillik',referans:'YI2000',durum:'onaylandi'}});
    portalEsitle()
  `);
  await tekrar.run('bekleyenBulutKaydiniGonder()');
  const son = server.docs.get(MONTH);
  assert.deepEqual(son.portalIzleri, []);
  assert.deepEqual(son.personelListesi[0].yillikIzinler, [3]);
  assert.deepEqual(son.personelListesi[0].mazeretler, [1]);
  assert.deepEqual(son.personelListesi[0].sabitler, [4]);
  assert.deepEqual(son.personelListesi[0].egitimler, [7,9]);
});

test('nöbet izni yalnız uygun günlere işlenir, düzeltme ve iptal elle eklenen günlere dokunmaz', async () => {
  const {pc, server} = await portalBrowser();
  pc.run(`
    const kisi = personelListesi[0];
    kisi.mazeretler = [1]; kisi.yillikIzinler = [2]; kisi.nobetIzinleri = [3]; kisi.sabitler = [4];
    manuelAtamalar = [{personelId:kisi.id,gun:5}];
    const izin = {ad:kisi.ad,yil:2026,ay:9,tur:'nobetizni',gunler:[1,2,3,4,5,6,7,8],
      durum:'onaylandi',referans:'NI1000',otomatik:true};
    const iz = portalIzleme = {yil:2026,ay:9,uid:'same-user',gecmis:[],hareketler:[],kayitlar:[izin]};
    portalEsitle()
  `);
  assert.deepEqual(clone(pc.run('kisi.nobetIzinleri')), [3,6,8]);
  assert.deepEqual(clone(pc.run('portalIzleri')), [{pid:'person-1',ref:'NI1000',tur:'nobetizni',gunler:[6,8]}]);
  for (const isaret of ['Mazeret', 'Yıllık izin', 'Sabit nöbet', 'Manuel atama', 'Eğitim']) {
    assert.ok(pc.run('iz.uyari').includes(isaret));
  }
  pc.run(`
    const yeni = {...izin,gunler:[3,8,11],referans:'NI2000'};
    iz.kayitlar = [yeni];
    iz.hareketler.push({ad:kisi.ad,eylem:'duzelt',onceki:izin,sonraki:yeni});
    portalEsitle()
  `);
  await pc.run('bekleyenBulutKaydiniGonder()');
  const data = server.docs.get(MONTH);
  assert.deepEqual(data.personelListesi[0].nobetIzinleri, [3,8,11]);
  assert.deepEqual(data.portalIzleri, [{pid:'person-1',ref:'NI2000',tur:'nobetizni',gunler:[8,11]}]);
  const tekrar = browser(server);
  await tekrar.run('yukle({yil:2026, ay:9})');
  tekrar.run(`
    portalIzleme = {yil:2026,ay:9,uid:'same-user',gecmis:[],kayitlar:[],hareketler:[
      {ad:personelListesi[0].ad,eylem:'sil',onceki:{tur:'nobetizni',referans:'NI2000',durum:'onaylandi'}}
    ]};
    portalEsitle()
  `);
  await tekrar.run('bekleyenBulutKaydiniGonder()');
  const son = server.docs.get(MONTH);
  assert.deepEqual(son.portalIzleri, []);
  const kisi = son.personelListesi[0];
  assert.deepEqual(kisi.nobetIzinleri, [3]);
  assert.deepEqual(kisi.mazeretler, [1]);
  assert.deepEqual(kisi.yillikIzinler, [2]);
  assert.deepEqual(kisi.sabitler, [4]);
  assert.deepEqual(kisi.egitimler, [7,9]);
});

test('otomatik mazeret yıllık izne dönüşürken aynı gün çakışma oluşturmaz, elle girilenler korunur', async () => {
  const {pc} = await portalBrowser();
  pc.run(`
    const kisi = personelListesi[0];
    kisi.mazeretler = [1,2];
    portalIzleri = [{pid:kisi.id,ref:'MZ1000',gunler:[2]}];
    const eski = {ad:kisi.ad,yil:2026,ay:9,tur:'mazeret',gunler:[1,2],durum:'onaylandi',otomatik:true,referans:'MZ1000'};
    const izin = {...eski,tur:'yillik',referans:'YI2000'};
    const iz = portalIzleme = {yil:2026,ay:9,uid:'same-user',gecmis:[],kayitlar:[eski],
      hareketler:[{ad:kisi.ad,eylem:'duzelt',onceki:eski,sonraki:izin}]};
    portalEsitle()
  `);
  assert.deepEqual(clone(pc.run('kisi.mazeretler')), [1,2]);
  pc.run('iz.kayitlar=[izin]; portalEsitle()');
  assert.deepEqual(clone(pc.run('kisi.mazeretler')), [1]);
  assert.deepEqual(clone(pc.run('kisi.yillikIzinler')), [2]);
  assert.deepEqual(clone(pc.run('portalIzleri')), [{pid:'person-1',ref:'YI2000',tur:'yillik',gunler:[2]}]);
  assert.match(pc.run('iz.uyari'), /1\. gün/);
  assert.doesNotMatch(pc.run('iz.uyari'), /2\. gün/);
});

test('izin kararı beklerken önceki otomatik mazeret geçerli, reddedilince korunur, kabulde kaldırılır', async () => {
  const {pc} = await portalBrowser();
  pc.run(`
    const kisi = personelListesi[0];
    const talep = {ad:kisi.ad, yil:2026, ay:9, gunler:[12], tur:'yillik', durum:'bekliyor', referans:'IZN123',
      oncekiOnay:{tur:'mazeret', gunler:[3], referans:'MZT123', otomatik:true}};
    const iz = portalIzleme = {uid:'same-user', yil:2026, ay:9, kayitlar:[talep], hareketler:[], gecmis:[]};
    portalEsitle()
  `);
  assert.deepEqual(clone(pc.run('kisi.mazeretler')), [3]);
  pc.run("talep.durum = 'reddedildi'; portalEsitle()");
  assert.deepEqual(clone(pc.run('kisi.mazeretler')), [3]);
  pc.run("talep.durum = 'onaylandi'; kisi.yillikIzinler = [12]; portalEsitle()");
  assert.deepEqual(clone(pc.run('kisi.mazeretler')), []);
  assert.deepEqual(clone(pc.run('kisi.yillikIzinler')), [12]);
});

test('portal izleyicisi önbellekteki, eski oturumdaki ve önceki aydaki veriyi çizelgeye işlemez', async () => {
  const {pc} = await portalBrowser();
  pc.run(`
    const olaylar = {}, durdurulan = [], metadata = {fromCache:false, hasPendingWrites:false};
    const ilkKoleksiyon = db.collection;
    db.collection = ad => {
      if (ad === 'users') return ilkKoleksiyon(ad);
      return {doc(){return this},where(){return this},onSnapshot(opts,fn) {
        olaylar[ad] = fn; return () => durdurulan.push(ad);
      }};
    };
    const kayit = {ad:'Test personel',yil:2026,ay:9,tur:'mazeret',durum:'onaylandi',otomatik:true,
      gunler:[15],referans:'ABC123'};
    portalIzlemeyiBaslat();
    olaylar.mazeret_donemleri({metadata,data:()=>({bitis:{toMillis:()=>Date.now()-1}})});
    olaylar.mazeret_hareketleri({metadata,docs:[]});
    const aktar = (m,g) => olaylar.mazeret_bildirimleri({metadata:m, docs:[{id:'one',data:()=>({...kayit,gunler:[g]})}]});
    aktar({...metadata,fromCache:true},14);
    aktar({...metadata,hasPendingWrites:true},14);
  `);
  assert.equal(pc.run('personelListesi[0].mazeretler'), undefined);
  pc.run('aktar(metadata,15)');
  assert.deepEqual(clone(pc.run('personelListesi[0].mazeretler')), [15]);
  assert.match(pc.element('portal-analiz').innerHTML, /Defter kapandı/);
  pc.run("aktifDonem.ay=10; aktar(metadata,16); aktifDonem.ay=9");
  assert.deepEqual(clone(pc.run('personelListesi[0].mazeretler')), [15]);
  pc.auth.currentUser.uid = 'other';
  pc.run('aktar(metadata,17); portalIzlemeyiDurdur(); aktar(metadata,18)');
  assert.deepEqual(clone(pc.run('personelListesi[0].mazeretler')), [15]);
  assert.equal(pc.run('durdurulan.length'), 3);
});

test('a portal link can target any month without changing the open roster', async () => {
  const { pc } = await portalBrowser();
  pc.run("window.location.origin = 'https://test.example'");
  const url = (year, month) => pc.run(`portalBaglantisi(${year}, ${month}).adres`);
  const base = 'https://test.example/mazeret.html';
  assert.equal(url(2026, 12), base + '?donem=2026-12');
  assert.equal(url(2027, 2), base + '?donem=2027-02');
  assert.equal(url(2029, 3), base + '?donem=2029-03');
  assert.equal(url(2025, 11), base + '?donem=2025-11');
  assert.equal(url(2027, 13), base);
  assert.deepEqual(clone(pc.run('getYilAy()')), { yil: 2026, ay: 9 });
});

test('ledger uses Turkey time and an exclusive closing minute', () => {
  const pc = browser(cloud());
  const ms = pc.run("portalTarihOku('2028-02-29T01:15')");
  assert.equal(ms, Date.parse('2028-02-28T22:15:00Z'));
  assert.equal(pc.run(`portalTarihMetni(${ms})`), '2028-02-29T01:15');
  assert.ok(Number.isNaN(pc.run("portalTarihOku('2027-02-29T12:30')")));
  const durum = t => pc.run(`portalDefterDurumu({baslangic:{toMillis:()=>10}, bitis:{toMillis:()=>20}}, ${t})`);
  assert.equal(durum(9), 'Planlandı');
  assert.equal(durum(10), 'Açık');
  assert.equal(durum(20), 'Kapalı');
  assert.equal(pc.run('portalDefterDurumu(null)'), 'Kapalı');
});

async function ledger(testMode = false) {
  const server = cloud();
  const pc = browser(server, {}, testMode ? '?canliTest=1' : '');
  const records = new Map(), writes = [];
  const snap = id => ({ exists:records.has(id), data:() => records.get(id) });
  server.db.collection = name => {
    assert.equal(name, 'mazeret_donemleri');
    return { doc:id => ({ id, get:async opts => {
      assert.equal(opts.source, 'server');
      return snap(id);
    } }) };
  };
  server.db.runTransaction = async callback => callback({
    get:async ref => snap(ref.id),
    set(ref, row) { records.set(ref.id, row); writes.push(ref.id); },
    delete(ref) { records.delete(ref.id); writes.push(ref.id); }
  });
  await pc.run(`
    window.location.origin = 'https://test.example';
    firebase.firestore.Timestamp = {fromMillis: ms => ({toMillis: () => ms})};
    globalThis.setInterval = () => 1;
    globalThis.clearInterval = () => {};
    window.removeEventListener = () => {};
    const fields = {};
    _portalPencere = {querySelector:id => fields[id] ??= {dataset:{}, value:''}};
    portalDefterKur(_portalPencere, 2027, 2)
  `);
  const field = name => pc.run(`fields['#portal-${name}']`);
  const setDates = () => {
    field('baslangic').value = '2027-01-01T10:15';
    field('bitis').value = '2027-02-01T16:00';
    field('bitis').oninput();
  };
  return { pc, field, records, writes, setDates };
}

test('kapanış özeti yalnız bu ayın geçerli günlerini sayar, bekleyen değişiklikte önceki onayı esas alır', async () => {
  const {pc} = await ledger();
  const metin = pc.run(`
    const bildirim = {yil:2027,ay:2,kadroDocId:'gizli-sicil',ad:'İsim',not:'Hassas not',tur:'yillik',
      gunler:[8,9],durum:'onaylandi'};
    portalKapanisMetni(2027,2,[
      bildirim, {...bildirim,gunler:[9,10]},
      {...bildirim,tur:'nobetizni',gunler:[4,7]}, {...bildirim,tur:'nobetizni',gunler:[4]},
      {...bildirim,tur:'nobetizni',gunler:[3],durum:'bekliyor'},
      {...bildirim,ay:3,gunler:[2]}, {...bildirim,durum:'reddedildi',gunler:[3]},
      {...bildirim,durum:'bekliyor',gunler:[5],oncekiOnay:{tur:'mazeret',gunler:[1,6]}}
    ])
  `);
  assert.match(metin, /Geçerli kaydı olan personel · 1\b/);
  assert.match(metin, /Mazeret · 2 kişi-gün/);
  assert.match(metin, /Yıllık izin · 3 kişi-gün/);
  assert.match(metin, /Nöbet izni · 2 kişi-gün/);
  assert.doesNotMatch(metin, /İsim|gizli-sicil|Hassas/);
});

test('başka oturumda yeniden açılan defterin WhatsApp önizlemesi engellenir', async () => {
  const {pc, field, records} = await ledger();
  const simdi = Date.now();
  records.set('2027-02', {yil:2027,ay:2,baslangic:{toMillis:()=>simdi-100000},bitis:{toMillis:()=>simdi+100000}});
  pc.run(`
    const oncekiKoleksiyon = db.collection;
    db.collection = ad => ad === 'mazeret_bildirimleri' ?
      {where(){return this},get:async()=>({docs:[]})} : oncekiKoleksiyon(ad);
  `);
  await field('ozet-hazirla').onclick();
  assert.match(field('ozet-mesaj').textContent, /doğrulanamadı/);
  assert.ok(field('ozet-onizleme').hidden);
  assert.ok(!field('whatsapp').href);
  assert.equal(field('ozet-metin').textContent, '');
});

test('manager can save and close a ledger, cancel discarded drafts and never change the roster period', async () => {
  const { pc, field, records, writes, setDates } = await ledger();
  assert.equal(field('durum').textContent, 'Kapalı');
  assert.ok(field('donem-kapat').disabled);
  setDates();
  pc.run('confirm = () => false');
  assert.equal(pc.run('_portalPencere.defterdenCikilabilir()'), false);
  field('donem').value = '2027-03';
  await field('donem').onchange();
  assert.equal(field('donem').value, '2027-02');
  field('bitis').value = field('baslangic').value;
  await field('donem-kaydet').onclick();
  assert.equal(writes.length, 0);
  assert.match(field('donem-mesaj').textContent, /Kapanış/);
  setDates();
  await Promise.all([field('donem-kaydet').onclick(), field('donem-kaydet').onclick()]);
  assert.deepEqual(writes, ['2027-02']);
  const row = records.get('2027-02');
  assert.equal(row.guncelleyen, UID);
  assert.equal(row.yil, 2027);
  assert.equal(row.ay, 2);
  assert.equal(row.baslangic.toMillis(), Date.parse('2027-01-01T07:15Z'));
  assert.equal(row.bitis.toMillis(), Date.parse('2027-02-01T13:00Z'));
  await field('donem-kapat').onclick();
  assert.equal(writes.length, 1);
  pc.run('confirm = () => true');
  await field('donem-kapat').onclick();
  assert.equal(records.size, 0);
  assert.equal(field('durum').textContent, 'Kapalı');
  field('donem').value = '2027-03';
  await field('donem').onchange();
  assert.equal(field('ac').href, 'https://test.example/mazeret.html?donem=2027-03');
  assert.deepEqual(clone(pc.run('getYilAy()')), {yil:2025,ay:12});
});

test('ledger rejects stale edits, account changes, and writes from live verification mode', async () => {
  for (const reason of ['stale','account','test']) {
    const { pc, field, records, writes, setDates } = await ledger(reason === 'test');
    setDates();
    if (reason === 'stale') records.set('2027-02', {yil:2027, ay:2, guncelleyen:'elsewhere'});
    if (reason === 'account') pc.auth.currentUser.uid = 'another';
    await field('donem-kaydet').onclick();
    assert.equal(writes.length, 0, reason);
    if (reason === 'stale') assert.match(field('donem-mesaj').textContent, /başka bir oturum/);
  }
});

test('portal card search handles Turkish letters, reference, employee number and type safely', async () => {
  const { pc } = await portalBrowser();
  pc.run(`const example = { ..._portalBildirimler[0], ad: 'ŞİMŞEK <test>', sicil: '0078',
    referans: 'R-XYZ', birim: '<b>', not: '<script>123</script>' }`);
  for (const q of ['simsek', '0078', 'r-xyz']) {
    assert.equal(pc.run(`portalFiltreyeUyar(example, '${q}', 'rapor')`), true);
  }
  assert.equal(pc.run("portalFiltreyeUyar(example, 'simsek', 'mazeret')"), false);
  assert.equal(pc.run("portalFiltreyeUyar(example, '123', '')"), false);
  const card = pc.run('portalKartHtml(example, 0)');
  assert.doesNotMatch(card, /<test>|<script>|<b>/);
  assert.match(card, /&lt;script&gt;/);
  assert.match(card, /7, 8 Eylül/);
  assert.match(card, /portal-personel-sec/);
  const invalid = pc.run("portalKartHtml({...example, gunler: ['<b>']}, 0)");
  assert.match(invalid, /Geçersiz tarih/);
  assert.doesNotMatch(invalid, /<b>/);
});

test('overwriting any existing day type is previewed and cancellation leaves both records untouched', async () => {
  const { pc, server } = await portalBrowser();
  pc.run(`personelListesi[0].sabitler = [8];
    globalThis.confirm = text => { globalThis.question = text; return false; };`);
  const card = pc.run('portalKartHtml(_portalBildirimler[0], 0)');
  assert.match(card, /7 Eylül · Eğitim → Rapor/);
  assert.match(card, /8 Eylül · Sabit nöbet → Rapor/);
  await pc.run('portalBildirimUygula(0, {})');
  assert.match(pc.run('question'), /Eğitim → Rapor/);
  assert.equal(server.writes.length, 0);
  assert.deepEqual(clone(pc.run('personelListesi[0].egitimler')), [7, 9]);
  assert.equal(pc.run('_portalBildirimler.length'), 1);
});

test('portal decisions are single-flight and a second click cannot apply the next notification', async () => {
  const { pc, server } = await portalBrowser();
  let release;
  server.writeBarrier = new Promise(resolve => { release = resolve; });
  const first = pc.run('portalBildirimUygula(0, {})');
  assert.equal(pc.run('_portalKararSuruyor'), true);
  await pc.run('portalBildirimUygula(0, {})');
  await pc.run('portalBildirimReddet(0, {})');
  release();
  await first;
  assert.equal(server.writes.filter(w => w.path === requestPath).length, 1);
  assert.equal(server.docs.get(requestPath).durum, 'onaylandi');
  assert.equal(pc.run('_portalKararSuruyor'), false);
});

test('portal blocks approvals and rejections after a period or payload change', async () => {
  for (const method of ['portalBildirimUygula', 'portalBildirimReddet']) {
    const { pc, server } = await portalBrowser();
    pc.element('inp-ay').value = '10';
    await pc.run(method + '(0, {})');
    assert.equal(server.writes.length, 0);
    assert.equal(pc.element('inp-ay').value, '10');
    pc.element('inp-ay').value = '9';
    server.docs.set(requestPath, { ...request, gunler: [15] });
    await pc.run(method + '(0, {})');
    assert.equal(server.writes.length, 0);
    assert.equal(pc.run('_portalKararSuruyor'), false);
    assert.equal(pc.run('_portalBildirimler.length'), 1);
  }
});

async function correctionBrowser() {
  const {pc, server} = await portalBrowser();
  const correction = {...request, tur:'yillik', gunler:[8, 10],
    oncekiOnay:{tur:'mazeret', gunler:[6, 7, 8], referans:'OLD-1'}};
  server.docs.set(requestPath, correction);
  pc.run(`_portalBildirimler = [${JSON.stringify(correction)}];
    personelListesi[0].mazeretler = [6, 8, 12];`);
  return {pc, server};
}

test('a correction previews and removes only old matching marks in the atomic approval', async () => {
  const {pc, server} = await correctionBrowser();
  pc.run("portalIzleri = [{pid:'person-1',ref:'OLD-1',gunler:[6,8]}]");
  pc.run('confirm = text => { globalThis.question = text; return true; }');
  const card = pc.run('portalKartHtml(_portalBildirimler[0], 0)');
  assert.match(card, /Önceki onay \(OLD-1\)/);
  assert.match(card, /Yeni talep · Yıllık İzin · 8, 10 Eylül/);
  assert.match(card, /Kaldırılacak · Mazeret · 6, 8 Eylül/);
  assert.match(card, /Farklı işaretler korunacak · 7 Eylül/);
  await pc.run('portalBildirimUygula(0, {})');
  assert.match(pc.run('question'), /Kaldırılacak · Mazeret · 6, 8 Eylül/);
  const p = server.docs.get(MONTH).personelListesi[0];
  assert.deepEqual(p.mazeretler, [12]);
  assert.deepEqual(p.egitimler, [7, 9]);
  assert.deepEqual(p.yillikIzinler, [8, 10]);
  assert.deepEqual(server.docs.get(MONTH).portalIzleri, [{pid:'person-1',ref:'R-1',tur:'yillik',gunler:[8,10]}]);
  assert.equal(server.docs.get(requestPath).durum, 'onaylandi');
});

test('eski bir yıllık izin talebi onaylanırken elle girilmiş mazeret korunur', async () => {
  const {pc, server} = await correctionBrowser();
  pc.run("portalIzleri = [{pid:'person-1',ref:'OLD-1',gunler:[8]}]");
  await pc.run('portalBildirimUygula(0, {})');
  const p = server.docs.get(MONTH).personelListesi[0];
  assert.deepEqual(p.mazeretler, [6,12]);
  assert.deepEqual(p.yillikIzinler, [8,10]);
});

test('yıllık izinden mazerete geçişin kaynağı aynı işlemde saklanır ve sonradan silinebilir', async () => {
  const {pc,server} = await portalBrowser();
  const change = {...request,tur:'mazeret',gunler:[8,10],oncekiOnay:{tur:'yillik',gunler:[4],referans:'ESK123'}};
  server.docs.set(requestPath, change);
  pc.run(`_portalBildirimler = [${JSON.stringify(change)}]; personelListesi[0].yillikIzinler=[4];`);
  await pc.run('portalBildirimUygula(0, {})');
  const data = server.docs.get(MONTH);
  assert.deepEqual(data.personelListesi[0].yillikIzinler, []);
  assert.deepEqual(data.portalIzleri, [{pid:'person-1', ref:'R-1', gunler:[8,10]}]);
  const tekrar = browser(server);
  await tekrar.run('yukle({yil:2026,ay:9})');
  const plan = tekrar.run(`portalAktarimPlani([], [{ad:'Test personel',eylem:'sil',
    onceki:{tur:'mazeret',referans:'R-1',durum:'onaylandi'}}], portalIzleri)`);
  assert.deepEqual(clone(plan.degisen[0].gunler), []);
});

test('correction cancellation, collision, stale metadata and rejection leave the schedule unchanged', async () => {
  for (const reason of ['cancel', 'collision', 'stale', 'reject']) {
    const {pc, server} = await correctionBrowser();
    if (reason === 'cancel') pc.run('confirm = () => false');
    if (reason === 'collision') pc.run('personelListesi[0].raporlar = [10]');
    if (reason === 'stale') server.docs.get(requestPath).oncekiOnay.gunler = [12];
    const before = clone(pc.run('personelListesi'));
    await pc.run(reason === 'reject' ? 'portalBildirimReddet(0, {})' : 'portalBildirimUygula(0, {})');
    assert.deepEqual(clone(pc.run('personelListesi')), before, reason);
    assert.equal(server.writes.length, reason === 'reject' ? 1 : 0, reason);
    assert.equal(server.docs.get(requestPath).durum, reason === 'reject' ? 'reddedildi' : 'bekliyor');
    assert.equal(server.docs.get(MONTH)._meta.revision, 4);
  }
});

test('portal approval writes the period, decision and workspace together, after any pending save', async () => {
  const { pc, server } = await portalBrowser();
  pc.run("personelListesi[0].minNobet = 3; kaydet()");
  await pc.run('portalBildirimUygula(0, {})');
  assert.deepEqual(pc.alerts, []);
  assert.equal(server.docs.get(requestPath).durum, 'onaylandi');
  assert.equal(server.docs.get(requestPath).islemYapan, UID);
  assert.equal(server.docs.get(MONTH)._meta.revision, 6);
  assert.equal(server.docs.get(MONTH).sonucSnapshot, null);
  assert.equal(server.docs.get(MONTH).personelListesi[0].minNobet, 3);
  assert.deepEqual(server.docs.get(MONTH).personelListesi[0].egitimler, [9]);
  assert.deepEqual(server.docs.get(MONTH).personelListesi[0].raporlar, [7, 8]);
  assert.deepEqual(JSON.parse(pc.local.get(draftKey)).personelListesi, clone(pc.run('personelListesi')));
  assert.equal(JSON.parse(pc.local.get(draftKey + '_sync')).pending, false);
  assert.equal(pc.timers.size, 0);
});

test('failed or stale portal decisions leave the period and the pending draft untouched', async () => {
  for (const reason of ['network', 'revision', 'rejected', 'replaced']) {
    const { pc, server } = await portalBrowser();
    const before = pc.local.get(draftKey);
    if (reason === 'network') server.failWrites = true;
    if (reason === 'revision') server.docs.set(MONTH, monthData(5));
    if (reason === 'rejected') server.docs.set(requestPath, { ...request, durum: 'reddedildi' });
    if (reason === 'replaced') server.docs.set(requestPath, { ...request, referans: 'R-2' });
    await pc.run('portalBildirimUygula(0, {})');
    assert.equal(server.writes.length, 0, reason);
    assert.deepEqual(clone(pc.run('personelListesi[0].egitimler')), [7, 9]);
    assert.equal(pc.run('personelListesi[0].raporlar'), undefined);
    assert.equal(pc.local.get(draftKey), before);
    assert.equal(pc.run('_portalBildirimler.length'), 1);
    assert.match(pc.alerts[0], /uygulanamadı/);
  }
});

test('portal rejects a stale rejection and does not infer a person from a conflicting employee ID', async () => {
  const { pc, server } = await portalBrowser();
  pc.run("personelListesi[0].sicil = 'A'");
  assert.equal(pc.run("portalPersonelBul({sicil:'B', ad:'Test personel'}).personel"), null);
  server.docs.set(requestPath, { ...request, durum: 'onaylandi' });
  await pc.run('portalBildirimReddet(0, {})');
  assert.equal(server.docs.get(requestPath).durum, 'onaylandi');
  assert.equal(server.writes.length, 0);
});

test('history writes cannot survive in the browser after the cloud refuses the change', async () => {
  const { pc, server } = await portalBrowser();
  pc.run(`gorevler = [{ad:'A', id: 1}];
    hesaplananListe = { atanan: Object.fromEntries(Array.from({length: 30}, (_, i) => [i+1, {0:'person-1'}])),
      siraliGorevler: gorevler, _girdiImzasi: cozumGirdiImzasiOlustur() };`);
  const before = pc.local.get(draftKey);
  server.failWrites = true;
  await pc.run('cizelgeyiGecmiseKaydet()');
  assert.match(pc.alerts.at(-1), /Geçmiş kaydedilemedi/);
  assert.equal(pc.run('gecmisNobetListesi'),null);
  assert.equal(pc.run('personelListesi[0].yillikGecmis'), undefined);
  assert.equal(pc.local.get(draftKey), before);
  assert.ok(pc.run('cozumGecerliMi()'));
  server.failWrites = false;
  await pc.run('cizelgeyiGecmiseKaydet()');
  assert.equal(server.docs.get(MONTH).personelListesi[0].yillikGecmis[2026][9].gorevler.A, 30);
  assert.equal(server.docs.get(MONTH).sonucSnapshot.girdiImzasi, pc.run('cozumGirdiImzasiOlustur()'));
  assert.ok(pc.run('cozumGecerliMi()'));
  const arsiv = server.docs.get(MONTH).gecmisNobetListesi;
  assert.equal(arsiv.atanan[1][0],'person-1');
  pc.run('personelListesi[0].mazeretler=[3]; hedefleriBayatIsaretle();');
  assert.ok(await pc.run('kaydetDonem(2026,9,true)'));
  assert.equal(server.docs.get(MONTH).sonucSnapshot,null);
  assert.deepEqual(server.docs.get(MONTH).gecmisNobetListesi,arsiv);
  const pc2 = browser(server);
  await pc2.run('yukle({yil:2026,ay:9})');
  assert.equal(pc2.run('gecmisNobetListesi.atanan[1][0]'),'person-1');
  assert.equal(pc2.run('hesaplananListe'),null);
  await pc2.run('yukle({yil:2026,ay:10})');
  assert.equal(pc2.run('gecmisNobetListesi'),null);
});

test('Ay sonu, önceki ayın kesin listesini doğru kadroyla eşler ve değişiklikleri yeni ayla sınırlar', async () => {
  const onceki = `users/${UID}/months/2027_1`;
  const yeni = `users/${UID}/months/2027_2`;
  const arsiv = {yil:2027, ay:1, siraliGorevler:[{id:2},{id:1}],
    kimlikler:[{id:'M',ad:'Eski soyadı',sicil:'092'}, {id:2,ad:'İSMAİL'}, {id:3,ad:'Can'}, {id:4,ad:'Nil'}],
    atanan:{29:{0:'M',1:2}, 30:{0:2,1:'M'}, 31:{0:4,1:3}}};
  const oncekiVeri = {ayarlar:{yil:'2027',ay:'1'},gecmisNobetListesi:arsiv,
    personelListesi:arsiv.kimlikler,sonucSnapshot:{...arsiv,atanan:{30:{0:4,1:3},31:{0:2,1:'M'}}}};
  const kadro = [{id:4,ad:'Başka biri'}, {id:'X',ad:'Yeni soyadı',sicil:'092'},
    {id:'7',ad:'Nil'}, {id:2.5,ad:'İsmail'}, {id:6,ad:'Can'}];
  const server = cloud({[onceki]:oncekiVeri,[yeni]:{...monthData(),ayarlar:{yil:'2027',ay:'2',gunluk:2,aragun:2},
    personelListesi:kadro,gorevler:[{id:1,ad:'A'},{id:2,ad:'B'}]}});
  const app = browser(server);
  await app.run('yukle({yil:2027,ay:2})');
  await app.run('aySonuOku()');
  const secim = {'2027-01-30':[2.5,'X'],'2027-01-31':[6,'7']};
  assert.deepEqual(clone(app.run('JSON.parse(cozumGirdiImzasiOlustur()).oncekiAyNobetleri')), secim);
  assert.ok(server.reads.some(r=>r.path===onceki && r.options?.source==='server'));
  assert.match(app.element('ay-sonu-4').innerHTML, /30 Ocak 2027.*31 Ocak 2027/);
  assert.match(app.element('ay-sonu-4').innerHTML,/Yeni soyadı/);
  app.run('confirm = () => {throw Error("Ek onay istenmemeli")};');
  assert.equal(await app.run('aySonuPlanlamayaHazir(true)'),true);
  for (const [araGun, pid, gun, engel] of [[2,2.5,1,true],[2,2.5,2,false],[2,6,1,true],
      [2,6,2,true],[2,6,3,false],[1,6,1,true],[1,6,2,false],[0,6,1,false],[2,4,1,false]]) {
    assert.equal(app.run(`ortoolsOnKontrolYap(28,${araGun},[{personelId:${pid},gun:${gun},gorevIdx:0}],{sonListe:true}).kritik.length`), Number(engel));
  }
  app.run("manuelAtamalar = [{gun:2,personelId:6,gorevIdx:0}]");
  assert.equal(await app.run('aySonuPlanlamayaHazir(false)'),false);
  assert.match(app.alerts.at(-1),/Can.*31 Ocak 2027.*2 Şubat/);
  app.run(`manuelAtamalar = [];
    aktifPlanHash = 'eski';
    aySonuSeciminiUygula({elle:true,adet:2,gunler:{'2027-01-31':[{id:4,ad:'Başka biri'}]}},true)`);
  assert.equal(app.run('aktifPlanHash'),null);
  assert.equal(await app.run('kaydetDonem(2027,2,true)'),true);
  assert.deepEqual(server.docs.get(onceki),oncekiVeri);
  assert.equal(server.writes.some(w=>w.path===onceki),false);
  const pc = browser(server);
  await pc.run('yukle({yil:2027,ay:2})');
  await pc.run('aySonuOku()');
  assert.deepEqual(clone(pc.run('aySonuIstekAlanlari().oncekiAyNobetleri')),{'2027-01-31':[4]});
  pc.run('confirm = () => false');
  assert.equal(await pc.run('aySonuPlanlamayaHazir(true)'),false);
  assert.equal(pc.element('ay-sonu-4').open,true);
  pc.auth.currentUser.uid='other';
  assert.deepEqual(clone(pc.run('aySonuIstekAlanlari()')),{});
});

test('Ay sonu yıl ve artık yıl geçişlerini, çakışan sicilleri, eksik ve çevrimdışı kayıtları denetler', async () => {
  const path = `users/${UID}/months/2026_12`;
  const liste = {ayarlar:{yil:'2026',ay:'12'}, personelListesi:[{id:'1',ad:'Deniz',sicil:'110'},{id:2,ad:'Mert'}],
    sonucSnapshot:{siraliGorevler:[{id:12}],atanan:{30:{0:'1'},31:{0:2}}}};
  const server = cloud({[path]:liste});
  const app = browser(server,{[`nobet_v2_${UID}_2026_12`]:JSON.stringify(liste)});
  app.run(`document.getElementById('inp-yil').value='2027'; document.getElementById('inp-ay').value='1';
    currentStep = 6; personelListesi = [{id:1,ad:'Deniz',sicil:'111'}, {id:4,ad:'Mert'}, {id:5,ad:'Mert'}];
    confirm = () => false;`);
  assert.deepEqual(clone(app.run('aySonuTarihleri({yil:2028,ay:3})')),['2028-02-28','2028-02-29']);
  assert.deepEqual(clone(app.run('aySonuTarihleri({yil:2027,ay:3})')),['2027-02-27','2027-02-28']);
  assert.equal(await app.run('aySonuPlanlamayaHazir(true)'),false);
  assert.deepEqual(clone(app.run('aySonuIstekAlanlari()')),{});
  assert.match(app.element('ay-sonu-6').innerHTML,/Eşleşmeyen kişiler.*Deniz, Mert/);
  app.run(`personelListesi.pop(); personelListesi[0].sicil='110'`);
  assert.equal(await app.run('aySonuPlanlamayaHazir(true)'),false);
  assert.match(app.element('ay-sonu-6').innerHTML,/onaylanmamış önizlemeden/);
  app.run('confirm = () => true');
  assert.equal(await app.run('aySonuPlanlamayaHazir(true)'),true);
  assert.deepEqual(clone(app.run('aySonuIstekAlanlari().oncekiAyNobetleri')),{'2026-12-30':[1],'2026-12-31':[4]});
  app.run('aySonu=null; confirm = () => false');
  server.docs.get(path).sonucSnapshot.kismiCozum=true;
  assert.equal(await app.run('aySonuPlanlamayaHazir(true)'),false);
  assert.deepEqual(clone(app.run('aySonuIstekAlanlari()')),{});
  server.failReads.add(path);
  assert.equal(await app.run('aySonuPlanlamayaHazir(true)'),false);
  assert.match(app.element('ay-sonu-6').innerHTML,/Buluta ulaşılamadı/);
  app.run(`document.getElementById('inp-ay').value='2'`);
  assert.deepEqual(clone(app.run('aySonuIstekAlanlari()')),{});
  assert.equal(await app.run('aySonuPlanlamayaHazir(true)'),false);
  app.run('confirm = () => true');
  assert.equal(await app.run('aySonuPlanlamayaHazir(true)'),true);
  assert.equal(server.writes.length,0);
});

test('Ay sonu yeniden açılışta mevcut sonucu korur ve hesaplamadan önce başka cihazdaki değişikliği alır', async () => {
  const donem = `users/${UID}/months/2027_2`, kaynak = `users/${UID}/months/2027_1`;
  const personelListesi = [1,2,3].map(id => ({id,ad:'Kişi '+id}));
  const gorevler=[{id:'A',ad:'Gece'}];
  const onceki={ayarlar:{yil:'2027',ay:'1'},gecmisNobetListesi:{yil:2027,ay:1,
    kimlikler:personelListesi,siraliGorevler:gorevler,atanan:{30:{0:1},31:{0:2}}}};
  const server = cloud({[kaynak]:onceki,[donem]:{...monthData(),ayarlar:{yil:'2027',ay:'2',gunluk:1,aragun:2},
    personelListesi,gorevler}});
  const pc1 = browser(server);
  await pc1.run('yukle({yil:2027,ay:2})');
  await pc1.run('aySonuOku()');
  await pc1.run(`hesaplananListe = {siraliGorevler:gorevler, _girdiImzasi:cozumGirdiImzasiOlustur(),
    atanan:Object.fromEntries(Array.from({length:28},(_,i)=>[i+1,{0:1+((i+2)%3)}]))};
    kaydetDonem(2027,2,true)`);
  assert.ok(server.docs.get(donem).sonucSnapshot);
  server.docs.get(kaynak).gecmisNobetListesi.atanan[31][0]=3;
  const pc2=browser(server);
  await pc2.run('yukle({yil:2027,ay:2})');
  await pc2.run('aySonuOku()');
  assert.equal(pc2.run('cozumGecerliMi()'),true);
  assert.match(pc2.element('ay-sonu-4').innerHTML,/kaydı farklı/);
  assert.match(pc2.run('aySonuAtamaUyarisi([{gun:2,personelId:3}])'),/31 Ocak 2027/);
  assert.equal(pc2.run('aySonuAtamaUyarisi([{gun:2,personelId:2}])'),'');
  assert.deepEqual(clone(pc2.run('aySonuIstekAlanlari().oncekiAyNobetleri')),{'2027-01-30':[1],'2027-01-31':[2]});
  server.docs.get(kaynak).gecmisNobetListesi.atanan[30][0]=2;
  assert.equal(await pc2.run('aySonuPlanlamayaHazir(false, true)'),false);
  assert.equal(pc2.run('cozumGecerliMi()'),true);
  assert.equal(await pc2.run('aySonuPlanlamayaHazir(true)'),true);
  assert.deepEqual(clone(pc2.run('aySonuIstekAlanlari().oncekiAyNobetleri')),{'2027-01-30':[2],'2027-01-31':[3]});
  assert.equal(pc2.run('cozumGecerliMi()'),false);
  assert.equal(server.writes.some(w=>w.path===kaynak),false);
});

test('monthly leave, fixed days and quota overrides reset while fairness settings persist', async () => {
  const source = monthData();
  source.ayarlar.adilDagitim = false;
  source.gorevKotaOverrides = { 'person-1': { A: 2 } };
  Object.assign(source.personelListesi[0], { egitimler: [3], raporlar: [4], sabitler: [8], gorevKotalari: { A: 2 } });
  const server = cloud({ [MONTH]: source });
  const pc = browser(server);
  await pc.run('yukle({yil: 2026, ay: 9})');
  assert.equal(pc.run('veriPaketiOlustur(2026,9).ayarlar.adilDagitim'), false);
  await pc.run('yukle({yil: 2026, ay: 10})');
  assert.equal(pc.element('inp-adil-dagitim').checked, true);
  assert.deepEqual(clone(pc.run('gorevKotaOverrides')), {});
  await pc.run('oncekiAydanCek()');
  assert.equal(pc.element('inp-adil-dagitim').checked, false);
  assert.equal(pc.element('inp-kurum-profili').value, '112');
  assert.deepEqual(clone(pc.run('gorevKotaOverrides')), {});
  assert.deepEqual(clone(pc.run('personelListesi[0].gorevKotalari')), {});
  for (const name of ['egitimler', 'raporlar', 'sabitler']) {
    assert.deepEqual(clone(pc.run('personelListesi[0].' + name)), []);
  }
});
