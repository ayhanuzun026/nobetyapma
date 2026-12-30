import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const html = readFileSync('public/index.html', 'utf8').replaceAll('\r', '');
const types = ['hici', 'prs', 'cum', 'cmt', 'pzr'];
const planned = { hici: 2, prs: 1, cum: 0, cmt: 1, pzr: 0 };
const required = { hici: 36, prs: 15, cum: 15, cmt: 15, pzr: 12, toplam: 93 };

function preparation() {
  const panel = { value: '2', style: {} };
  const ctx = {
    window: {}, document: { getElementById: () => panel },
    getYilAy: () => ({ yil: 2026, ay: 10 }), resmiTatiller: [],
    GUN_TIPLERI: types, GUN_TIPI_LABEL: Object.fromEntries(types.map(t => [t, t])),
    isWEGun: t => types.indexOf(t) >= 2, isWDGun: t => types.indexOf(t) < 2,
    gorevler: ['A', 'B', 'C'].map((ad, id) => ({ id, ad })),
    personelListesi: Array.from({ length: 20 }, (_, i) =>
      ({ id: i + 1, ad: 'P' + i, hedef: { ...planned } })),
    manuelAtamalar: [], kurallar: [], araGunIstisnalari: [], birlikteIstisnalari: [],
    aySonuCakismalari: () => [], aySonuPlanlamayaHazir: async () => true,
    aylikAltSinirIstekAlanlari: () => ({}),
    gorevKisitlamalari: [], kisitlamaIstisnalari: [], kilitliHedefler: {},
    gorevKotaOverrides: {}, gorevHavuzlari: {}, getOzelGorevler: () => [],
    normalizeGorevAdi: s => s, hedeflerBayatMi: () => false,
    cozumGirdiImzasiOlustur: () => 'current', cozumGecerliMi: () => false,
    hazirlikKapasiteSonucu: null, mazeretKiyas: null, bekleyenHazirlikKarari: null, hedefTablosuGuncelle() {},
    kaydetDebounced() {}, ozelGorevSectionGuncelle() {},
    render(total = required) {
      ctx.hazirlikAnaliziGoster(required, total, 31);
      return panel.innerHTML;
    }
  };
  const names = ['getGunTipi', 'getGunSayisi', 'personelIzinliMi', 'personelIzinGunSet', 'personelIzinGunSayisi',
    'mazeretKiyasOlustur', 'hazirlikTakvimi', 'mazeretRiskHtml', 'portalHazirlikGuncelle',
    'araGunIhlaliVar', 'kisiMusaitlikHesapla', 'escapeHtml', 'manuelAtamaSlotIdxBul',
    'tasmaGorevleri', 'tasmaGoreviMi', 'gorevRolAnahtari', 'gorevRolleriAyni', 'normalizeGorevAdi',
    'turkceyiAsciiYap', 'canonicalizeBirlikteGorevAdi', 'ayriGorevlerCakisiyor', 'ayriKuralinaTakilir',
    'ortoolsOnKontrolYap', 'hazirlikAnaliziGoster', 'hedefDuzenle', 'aylikAltSinirKontrolu', 'hedefleriHesaplaOrtoolsAsync',
    'yillikDengeGoster', 'hedefKapasitesiniDogrula'];
  const source = names.map(name => {
    const start = html.indexOf('function ' + name + '(');
    assert.ok(start >= 0, name);
    const end = html.indexOf('\n    }\n', start);
    assert.ok(end > start, name);
    return html.slice(html.lastIndexOf('\n', start), end + 6);
  });
  vm.runInNewContext(source.join('\n'), ctx);
  return ctx;
}

test('capacity action uses the current plan and stops before the final solve', async () => {
  const ui = preparation();
  const btn = { disabled: false, textContent: 'Kontrol' };
  const requests = [];
  Object.assign(ui, { bekleyenHazirlikKarari: null, hedefHesaplamaAktif: false,
    currentStep: 5, aktifPlanKontrati: {}, getGunSayisi: () => 31, alert() {},
    listeOlusturOrtools: async (...args) => requests.push(args) });
  ui.document.querySelector = () => null;
  ui.document.getElementById = id => ({ value: id === 'inp-gunluk' ? '3' : '0' });
  await ui.hedefKapasitesiniDogrula(btn);
  assert.deepEqual(requests, [[2026, 10, 31, 0, 3, 'kapasite']]);
  assert.equal(btn.disabled, false);
  ui.aySonuPlanlamayaHazir = async (liste, kapasite) => {
    assert.equal(liste, false);
    assert.equal(kapasite, true);
    return false;
  };
  await ui.hedefKapasitesiniDogrula(btn);
  assert.equal(requests.length, 1);
  assert.equal(btn.disabled, false);
  ui.hedeflerBayatMi = () => true;
  await ui.hedefKapasitesiniDogrula(btn);
  assert.equal(requests.length, 1);
  const source = html.slice(html.indexOf('async function listeOlusturOrtools('));
  assert.match(source, /await hazirlikKapasiteKontrolEt\(requestData\)[\s\S]*?if \(asama === 'kapasite'\) return;[\s\S]*?authFetch\(BACKEND_URL_ORTOOLS/);
});

test('annual panel distinguishes unavailable days, alternative hours and stale plans', () => {
  const ui = preparation();
  const detail = {};
  const select = { selectedIndex: 0 };
  const panel = {
    querySelector: s => s === 'select' ? select : s === 'details' ? null : detail,
    replaceChildren() { this.innerHTML = ''; },
  };
  ui.document.getElementById = () => panel;
  ui.aktifPlanKontrati = {};
  ui.AY_ISIMLERI = ['', 'Ocak'];
  ui.window.ortoolsIstatistikler = {
    gun_tipi_dengesi: [{ id: '1', a: {
      adalet_grubu: '<A>', is_yuku_katsayisi: 1, gecmis_kullanildi: true,
      kayitli_aylar: [1], devir_once: { cum: -1 }, tip_adaylari: { cum: 0 },
      telafi_tercihleri: { cum: { tip: 'pzr', saat_farki: -4, hedefte: false } },
    } }],
  };
  ui.yillikDengeGoster();
  assert.equal(panel.hidden, false);
  assert.match(detail.innerHTML, /Pazar · -4 sa · hedefe girmedi/);
  assert.match(detail.innerHTML, /Ocak/);
  assert.match(detail.innerHTML, /&lt;A&gt;/);
  assert.doesNotMatch(detail.innerHTML, /5\. nöbet rotasyonu/);
  const row = ui.window.ortoolsIstatistikler.gun_tipi_dengesi[0].a;
  row.besinci_nobet_yuku = null;
  select.onchange();
  assert.match(detail.innerHTML, /ekip ortalamasında/);
  row.besinci_nobet_yuku = 0;
  select.onchange();
  assert.match(detail.innerHTML, /5\. nöbet rotasyonu:.*%0/);
  Object.assign(row, {besinci_nobet_yuku: 50, son_besinci_nobet_ay_farki: 3});
  select.onchange();
  assert.match(detail.innerHTML, /5\. nöbet rotasyonu:.*%50.*3 ay önce/);
  ui.hedeflerBayatMi = () => true;
  ui.yillikDengeGoster();
  assert.equal(panel.hidden, true);
  assert.equal(panel.innerHTML, '');
});

test('calendar upper bound respects gaps, personal caps, fixed assignments and approved leave', () => {
  const ui = preparation();
  const p = ui.personelListesi[0];
  const max = () => ui.kisiMusaitlikHesapla(p, 31, 2026, 10, 2).maxNobet;
  assert.equal(max(), 11);
  p.mazeretler = Array.from({ length: 31 }, (_, i) => i + 1).filter(d => ![1, 3, 5].includes(d));
  assert.equal(max(), 2);
  p.maxNobet = 1;
  assert.equal(max(), 1);
  p.maxNobet = null;
  ui.manuelAtamalar.push({ personelId: 1, gun: 3, gorevId: 0 });
  assert.equal(max(), 1);
  ui.araGunIstisnalari.push({ personelId: 1, gun1: 1, gun2: 3 });
  assert.equal(max(), 2);
  p.mazeretler.push(3);
  assert.equal(max(), 0);
  ui.manuelAtamalar[0].mazeretOnayli = true;
  assert.equal(max(), 2);
});

test('two fixed staff cannot cover the remaining third slot', () => {
  const ui = preparation();
  ui.personelListesi.slice(2).forEach(p => { p.mazeretler = [1]; });
  ui.manuelAtamalar = [1, 2].map(personelId => ({ personelId, gun: 1, gorevId: personelId }));
  const text = ui.render();
  assert.match(text, /Kritik sorun var/);
  assert.match(text, /1\. gün \(0 kişi, 1 görev\)/);
  assert.doesNotMatch(text, /Tahmini Bos Slot|Hazir|Kapasite doğrulandı/);
});

test('calendar counts overlapping leave once and compares available staff with open slots only', () => {
  const ui = preparation();
  ui.personelListesi.length = 5;
  const [a, b, c, d, e] = ui.personelListesi;
  a.mazeretler = [1, 1];
  a.yillikIzinler = [1, 2];
  b.egitimler = [1];
  c.raporlar = [1];
  d.nobetIzinleri = [1];
  ui.manuelAtamalar = [{ personelId: e.id, gun: 1, gorevId: 0 }];
  const { gunler } = ui.portalHazirlikGuncelle([], false);
  assert.equal(gunler[0].mazeretli, 4);
  assert.equal(gunler[0].musaitSayisi, 0);
  assert.equal(gunler[0].kalanSlot, 2);
  assert.equal(gunler[0].risk, 'kritik');
  assert.equal(gunler[1].musaitSayisi, 3);
  assert.equal(gunler[1].risk, 'uyari');
  assert.equal(gunler[3].risk, 'iyi');
  assert.match(ui.render(), /heat-cell heat-4/);
});

test('all Saturdays and Sundays trigger a warning regardless of Friday or holiday duty type', () => {
  const ui = preparation();
  const weekends = [3, 4, 10, 11, 17, 18, 24, 25, 31];
  ui.resmiTatiller = [{ gun: 3, tip: 'prs' }, { gun: 29, tip: 'cmt' }];
  Object.assign(ui.personelListesi[0], { ad: '<A>', mazeretler: weekends });
  ui.personelListesi[1].mazeretler = [...weekends.slice(1), 2, 9, 16, 23, 30, 29];
  const result = ui.portalHazirlikGuncelle([], false);
  assert.deepEqual(Array.from(result.kapali), ['<A>']);
  const text = ui.mazeretRiskHtml(result);
  assert.match(text, /&lt;A&gt;/);
  assert.doesNotMatch(text, /<A>/);
  assert.match(text, /karşılaştırma yapılmadı/);
});

test('increase uses the previous three months with recorded MZ data and unambiguous identity', () => {
  const ui = preparation();
  const days = count => Array.from({ length: count }, (_, i) => i + 1);
  ui.personelListesi = [
    { id: 100, sicil: 'X', ad: 'A', mazeretler: [...days(6), 6, 32] },
    { id: 2.25, ad: 'B', mazeretler: days(10) },
    { id: 3, sicil: 'Z', ad: 'C', mazeretler: days(10) },
    { id: 4, ad: 'D', mazeretler: days(4), raporlar: [5, 6, 7] },
  ];
  const month = (ay, n) => ({ yil: 2026, ay, personelListesi: [
    { id: 1, sicil: 'X', mazeretler: [...days(n), 1, 0, 33] },
    { id: '2.25', mazeretler: days(7) },
    { id: 3, sicil: 'Y', mazeretler: days(2) },
    { id: 4, mazeretler: days(2) }
  ] });
  const empty = { yil: 2026, ay: 8, personelListesi: [{ id: 100, sicil: 'X', mazeretler: [] }] };
  const history = [month(6, 20), month(7, 4), empty, month(9, 2), month(9, 20), month(10, 20), month(11, 20)];
  const { karsilastirilan, artis } = ui.portalHazirlikGuncelle(history, false);
  assert.equal(karsilastirilan, 3);
  assert.deepEqual(JSON.parse(JSON.stringify(artis)), [{ ad: 'A', adet: 6, aySayisi: 2, ortalama: 3 }]);
  ui.personelListesi[1].mazeretler.push(11);
  assert.match(ui.render(), /B · 2 ay ortalaması 7 gün → bu ay 11 gün/);
  ui.personelListesi = ui.personelListesi.map(p => ({ ...p }));
  assert.match(ui.render(), /karşılaştırma yapılmadı/);
  assert.equal(ui.portalHazirlikGuncelle([empty], false).karsilastirilan, 0);
});

test('comparison crosses the new year and ignores duplicate employee numbers on either side', () => {
  const ui = preparation();
  ui.getYilAy = () => ({ yil: 2027, ay: 1 });
  ui.personelListesi = [{ id: '1', sicil: 'X', mazeretler: [1, 2, 3, 4], ad: 'A' }];
  const history = [{ yil: 2026, ay: 12, personelListesi: [{ id: '2', sicil: 'X', mazeretler: [2] }] }];
  const compare = () => ui.portalHazirlikGuncelle(history, false);
  assert.equal(compare().artis.length, 1);
  ui.personelListesi.push({ id: '3', sicil: 'X', mazeretler: [], ad: 'B' });
  assert.equal(compare().karsilastirilan, 0);
  ui.personelListesi.pop();
  history[0].personelListesi.push({ id: '1', sicil: 'X', mazeretler: [1, 2] });
  assert.equal(compare().karsilastirilan, 0);
});

test('ledger closure refreshes local panels without saving, invalidating a plan or changing targets', () => {
  const ui = preparation();
  const panels = Object.fromEntries(['portal-analiz', 'portal-risk', 'hazirlik-analizi', 'inp-aragun']
    .map(id => [id, { style: {}, innerHTML: '', value: '2' }]));
  panels['portal-risk'].querySelector = () => ({ open: true });
  ui.document.getElementById = id => panels[id];
  ui.kaydetDebounced = ui.hedefleriBayatIsaretle = () => assert.fail('Unexpected write');
  delete ui.personelListesi[0].hedef;
  const before = JSON.stringify(ui.personelListesi);
  ui.portalHazirlikGuncelle([], false);
  assert.equal(panels['hazirlik-analizi'].innerHTML, '');
  ui.portalHazirlikGuncelle([], true);
  assert.match(panels['portal-risk'].innerHTML, /<details open>/);
  assert.match(panels['portal-analiz'].innerHTML, /Defter kapandı/);
  assert.match(panels['hazirlik-analizi'].innerHTML, /Günlük mazeret yoğunluğu/);
  assert.equal(JSON.stringify(ui.personelListesi), before);
  ui.bekleyenHazirlikKarari = {};
  panels['hazirlik-analizi'].innerHTML = 'pending';
  ui.portalHazirlikGuncelle([], true);
  assert.equal(panels['hazirlik-analizi'].innerHTML, 'pending');
  ui.personelListesi = [];
  ui.portalHazirlikGuncelle([], false);
  assert.equal(panels['portal-risk'].hidden, true);
  assert.equal(panels['portal-analiz'].innerHTML, '');
});

test('current capacity, stale capacity, locks and surplus have distinct messages', () => {
  const ui = preparation();
  ui.hazirlikKapasiteSonucu = { durum: 'FEASIBLE', _girdiImzasi: 'old' };
  assert.match(ui.render(), /Kapasite kontrolü bekleniyor/);
  ui.hazirlikKapasiteSonucu._girdiImzasi = 'current';
  assert.match(ui.render(), /Kapasite doğrulandı/);
  assert.match(ui.render({ ...required, prs: 16, toplam: 94 }), /1 nöbet fazla/);
  ui.hedeflerBayatMi = () => true;
  assert.match(ui.render(), /Hedef hesabı bekleniyor/);
  ui.kilitliHedefler[1] = { ...planned, prs: 16 };
  assert.match(ui.render(), /kilitli hedefler/);
});

test('quota below full demand is reported even above 90 percent', () => {
  const ui = preparation();
  ui.getOzelGorevler = () => ['A'];
  ui.gorevRolleriAyni = (g, role) => g.ad === role;
  ui.gorevKotaOku = p => p.id <= 8 ? 2 : 1;
  assert.match(ui.render(), /Kota 28 \/ 31 · Eksik/);
});

test('overlapping exceptions do not cover the outer pair and soft separation stays soft', () => {
  const ui = preparation();
  ui.manuelAtamalar = [1, 2, 3].map(gun => ({ personelId: 1, gun, gorevId: 0 }));
  ui.araGunIstisnalari = [1, 2].map(gun1 => ({ personelId: 1, gun1, gun2: gun1 + 1 }));
  assert.match(ui.ortoolsOnKontrolYap(31, 2).kritik.join(), /1-3/);
  ui.manuelAtamalar.splice(1, 2, { personelId: 2, gun: 1, gorevId: 1 });
  ui.kurallar = [{ p1: 1, p2: 2, tur: 'ayri', politika: 'soft' }];
  assert.equal(ui.ortoolsOnKontrolYap(31, 2).kritik.length, 0);
  assert.match(ui.ortoolsOnKontrolYap(31, 2).uyari.join(), /ayrı çalışma tercihi/);
  ui.kurallar[0].aslaGevsetme = true;
  assert.equal(ui.ortoolsOnKontrolYap(31, 2).kritik.length, 1);
});

test('Ayrı çalışma 21. gün Ameliyathane ve KVC arasında geçerli, Mavi Kod ile eşleşme serbest', () => {
  const ui = preparation();
  ui.gorevler = ['AMELİYATHANE #1', 'Ameliyathane #2', 'Ameliyathane #3', 'KVC',
    'MAVİ KOD #1', 'Mavi Kod #2', 'Acil'].map((ad, id) => ({ad, id, binaId:'ANA_BINA'}));
  ui.kurallar = [{tur:'ayri', p1:'1', p2:2}];
  for (const [a, b, yasak] of [[1, 5, false], [4, 3, false], [0, 2, true], [3, 1, true], [4, 5, true], [6, 5, true]]) {
    const atamalar = [a, b].map((gorevId, i) => ({gun:21, personelId:i+1, gorevId}));
    assert.equal(ui.ayriKuralinaTakilir(1, ui.gorevler[a], {[b]:2}, ui.gorevler), yasak);
    for (const politika of ['hard', 'soft']) {
      ui.kurallar[0].politika = politika;
      const {kritik, tercihler} = ui.ortoolsOnKontrolYap(31, 2, atamalar);
      assert.equal(kritik.length, Number(yasak && politika === 'hard'));
      assert.equal(tercihler.length, Number(yasak && politika === 'soft'));
    }
  }
  ui.gorevler[3].binaId = 'EK';
  assert.equal(ui.ayriGorevlerCakisiyor(ui.gorevler[0], ui.gorevler[3]), false);
});

test('only final editing can request a rest-gap override, never for consecutive days', () => {
  const ui = preparation();
  ui.manuelAtamalar = [2, 4, 6, 7].map(gun => ({ personelId: 1, gun, gorevId: 0 }));
  ui.araGunIstisnalari = [{ personelId: 1, gun1: 4, gun2: 6 }];
  const draft = ui.ortoolsOnKontrolYap(31, 2, [...ui.manuelAtamalar], { sonListe: true });
  assert.equal(draft.araGunUyarilari.length, 1);
  assert.match(draft.araGunUyarilari[0], /2-4/);
  assert.equal(draft.kritik.length, 1);
  assert.match(draft.kritik[0], /6-7/);
  const plan = ui.ortoolsOnKontrolYap(31, 2);
  assert.match(plan.kritik.join(), /2-4.*6-7/);
  assert.equal(plan.araGunUyarilari.length, 0);
});

test('only a real nonnegative integer change locks a row, once', () => {
  const ui = preparation();
  let saves = 0;
  ui.hedefleriBayatIsaretle = () => { saves++; };
  ui.alert = () => {};
  const cell = { querySelector: () => null, appendChild() {} };
  const handlers = {};
  const input = { style: {}, focus() {}, select() {}, addEventListener(type, cb) { handlers[type] = cb; } };
  ui.document.createElement = () => input;
  for (const [value, key] of [['2'], [''], ['-1'], ['1.5'], ['3', 'Escape'], ['3', 'Enter']]) {
    ui.hedefDuzenle(0, 'hici', cell);
    input.value = value;
    if (key) handlers.keydown({ key, preventDefault() {} });
    handlers.blur();
    assert.equal(saves, key === 'Enter' ? 1 : 0);
  }
  assert.equal(ui.kilitliHedefler[1].hici, 3);
});

test('targets are applied atomically by original ID and visible state is current on render', async () => {
  const ui = preparation();
  ui.personelListesi.length = 2;
  ui.personelListesi[1].id = 2.25;
  const row = { id: 1, hedef_hici: 1, hedef_prs: 0, hedef_cum: 0, hedef_cmt: 1, hedef_pzr: 0, hedef_toplam: 2 };
  const response = { basari: true, hedefler: [row] };
  ui.hedefHesaplaOrtools = async () => response;
  for (const other of [null, row, { ...row, id: 3 }, { ...row, id: 2.25, hedef_cmt: -1 }]) {
    response.hedefler = other ? [row, other] : [row];
    await assert.rejects(ui.hedefleriHesaplaOrtoolsAsync(), /eksik veya tutarsız/);
    assert.equal(ui.personelListesi[0].hedef.hici, 2);
    assert.equal(ui.hedeflerImzasi, undefined);
  }
  ui.mazeretDegisti = true;
  ui.hedefTablosuGuncelle = () => {
    assert.equal(ui.mazeretDegisti, false);
    assert.equal(ui.hedeflerImzasi, 'current');
  };
  response.hedefler = [{ ...row, id: 2.25 }, row];
  assert.equal(await ui.hedefleriHesaplaOrtoolsAsync(), true);
  assert.equal(ui.personelListesi[0].hedef.hici, 1);
});
