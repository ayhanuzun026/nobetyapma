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

test('the portal link only carries a supported period in Istanbul, including year rollover', async () => {
  const { pc } = await portalBrowser();
  pc.run("window.location.origin = 'https://test.example'");
  const url = (year, month, now = '2026-12-15T12:00Z') =>
    pc.run(`portalBaglantisi(${year}, ${month}, new Date('${now}')).adres`);
  const base = 'https://test.example/mazeret.html';
  assert.equal(url(2026, 12), base + '?donem=2026-12');
  assert.equal(url(2027, 2), base + '?donem=2027-02');
  assert.equal(url(2027, 3), base);
  assert.equal(url(2026, 11), base);
  assert.equal(url(2026, 12, '2026-12-31T21:00Z'), base);
  assert.equal(url(2027, 3, '2026-12-31T21:00Z'), base + '?donem=2027-03');
  assert.deepEqual(clone(pc.run('getYilAy()')), { yil: 2026, ay: 9 });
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
  assert.equal(pc.run('personelListesi[0].yillikGecmis'), undefined);
  assert.equal(pc.local.get(draftKey), before);
  assert.ok(pc.run('cozumGecerliMi()'));
  server.failWrites = false;
  await pc.run('cizelgeyiGecmiseKaydet()');
  assert.equal(server.docs.get(MONTH).personelListesi[0].yillikGecmis[2026][9].gorevler.A, 30);
  assert.equal(server.docs.get(MONTH).sonucSnapshot.girdiImzasi, pc.run('cozumGirdiImzasiOlustur()'));
  assert.ok(pc.run('cozumGecerliMi()'));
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
