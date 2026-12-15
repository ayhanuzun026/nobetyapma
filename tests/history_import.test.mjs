import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const html = readFileSync('public/index.html', 'utf8');
const code = html.slice(html.indexOf('    function normalizeAd('), html.indexOf('    function excelYukle('));
function source(name) {
  const pos = html.indexOf('function ' + name + '(');
  assert.notEqual(pos, -1);
  return html.slice(pos, html.indexOf('\n    }', pos) + 6);
}

function fixture(rows, staff = [{ id: 1, ad: 'P1' }]) {
  const sheet = {
    name: 'ÇETELEME', rowCount: rows.length, columnCount: Math.max(...rows.map(row => row.length)),
    getRow: r => ({ getCell: c => ({ value: rows[r - 1]?.[c - 1] }) })
  };
  const prompts = [], alerts = [], confirms = [];
  const ctx = vm.createContext({
    GUN_TIPLERI: ['hici', 'prs', 'cum', 'cmt', 'pzr'],
    AY_ISIMLERI: ['', 'Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran', 'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık'],
    GECMIS_DONEM_POLITIKASI: 'yil_basi_onceki_ay',
    personelListesi: staff, ExcelJS: { Workbook: class {
      worksheets = [sheet];
      xlsx = { load: async () => {} };
    } },
    choice: '1', approve: true, updates: 0, prompts, alerts, confirms,
    prompt(message) { prompts.push(message); return ctx.choice; },
    alert(message) { alerts.push(message); },
    confirm(message) { confirms.push(message); return ctx.approve; },
    cozumGirdiImzasiOlustur: (people = ctx.personelListesi) => JSON.stringify(people),
    hedefleriBayatIsaretle() {}, ozetTablosuGuncelle() {}, kaydetDebounced() { ctx.updates++; },
    console: {error() {}}
  });
  vm.runInContext(code + '\n' + source('gecmisOzetOlustur'), ctx);
  ctx.load = async (tasks = false) => {
    const input = { files: [{ arrayBuffer: async () => [] }], value: 'sample.xlsx' };
    await (tasks ? ctx.gorevCetelemeYukle(input) : ctx.gecmisExcelYukle(input));
    assert.equal(input.value, '');
  };
  ctx.months = () => [...ctx.gecmisOzetOlustur(ctx.personelListesi[0], 2026, 12).gecmisDonem.aylar];
  return ctx;
}

const dayRows = (...data) => [[2026, '', 'EKİM'], ['', 'Ad Soyad'], ...data];
const taskRows = (...data) => [[], [], [2026, '', 'NİSAN', '', 'EKİM'], [], ['', 'Ad Soyad', 'A', 'B', 'A', 'B'], ...data];

test('day history recognizes Turkish uppercase months, formula zero, blank and explicit zero months', async () => {
  const headers = [2026, ''];
  const row = [1, 'P1'];
  for (const month of ['OCAK', 'NİSAN', 'HAZİRAN', 'AĞUSTOS', 'EYLÜL', 'EKİM', 'KASIM']) {
    headers.push(month, '', '', '', '', '');
    row.push(month === 'KASIM' ? null : { result: 0 }, '', '', null, undefined, 0);
  }
  const ctx = fixture([headers, ['', 'Ad Soyad'], row]);
  await ctx.load();
  assert.deepEqual(ctx.months(), [1, 4, 6, 8, 9, 10]);
  assert.equal(ctx.personelListesi[0].yillikGecmis[2026][10].hici, 0);
  assert.equal(ctx.updates, 1);
});

test('manual editing preserves missing cells, saves explicit zeros and allows clearing them', () => {
  const ctx = fixture([]);
  const rows = [], events = {};
  const field = { value: '', dataset: { personelId: '1', yil: '2026', ay: '3', tip: 'cmt' }, validity: { valid: true },
    addEventListener(name, fn) { events[name] = fn; } };
  const elements = {
    'gecmis-yil': { value: '2026' }, 'gecmis-personel': { value: '1' },
    'gecmis-thead': {}, 'gecmis-tfoot': {}, 'gecmis-tbody': { appendChild: tr => rows.push(tr), querySelectorAll: () => [field] }
  };
  ctx.document = { getElementById: name => elements[name], createElement: () => ({}) };
  ctx.escapeHtml = String;
  ctx.getOzelGorevler = () => [];
  ctx.gecmisTabloGuncelle();
  assert.match(rows[2].innerHTML, /value=""/);
  assert.equal(events.blur, undefined);
  events.change();
  assert.deepEqual(ctx.months(), []);
  field.value = '0';
  events.change();
  assert.deepEqual(ctx.months(), [3]);
  field.value = '';
  events.change();
  assert.deepEqual(ctx.months(), []);
  assert.equal(ctx.updates, 2);
});

test('consecutive year blocks have distinct values and do not clear omitted months by default', async () => {
  const rows = [[2025, '', 'OCAK'], ['', 'Ad Soyad'], [1, 'P1', 2], [2026, '', 'MART'], ['', 'Ad Soyad'], [1, 'P1', 5]];
  const old = { 2025: { 11: { cmt: 1 } }, 2026: { 2: { prs: 3 } } };
  const ctx = fixture(rows, [{ id: 1, ad: 'P1', yillikGecmis: old }]);
  await ctx.load();
  assert.equal(old[2025][1].hici, 2);
  assert.equal(old[2026][3].hici, 5);
  assert.equal(old[2025][11].cmt, 1);
  assert.equal(old[2026][2].prs, 3);
  assert.match(ctx.prompts[0], /2025-11, 2026-02/);
});

test('unknown adjacent month headings cannot trigger partial replacement in either template', async () => {
  for (const tasks of [false, true]) {
    const rows = tasks ? taskRows([1, 'P1', 4]) : dayRows([1, 'P1', 3]);
    rows[tasks ? 2 : 0][tasks ? 4 : 8] = 'invalid month';
    const old = { 2026: { 9: { prs: 2, gorevler: { A: 3 } } } };
    const ctx = fixture(rows, [{ id: 1, ad: 'P1', yillikGecmis: old }]);
    ctx.choice = '2';
    await ctx.load(tasks);
    assert.match(ctx.alerts[0], /tanınmadı/);
    assert.deepEqual(old, { 2026: { 9: { prs: 2, gorevler: { A: 3 } } } });
    assert.equal(ctx.confirms.length, 0);
  }
});

test('day merge updates explicit zeros while retaining blank fields, task and other months', async () => {
  const old = { 9: { hici: 1 }, 10: { hici: 3, cmt: 1, gorevler: { A: 2 } } };
  const ctx = fixture(dayRows([1, 'P1', '', '', '', 0]), [{ id: 1, ad: 'P1', yillikGecmis: { 2026: old } }]);
  await ctx.load();
  assert.equal(old[10].cmt, 0);
  assert.equal(old[10].hici, 3);
  assert.equal(old[10].gorevler.A, 2);
  assert.equal(old[9].hici, 1);
  assert.match(ctx.confirms[0], /1 değişiklik/);
});

test('replacement requires explicit preview confirmation and is scoped to matched person, year and type', async () => {
  const old = { 9: { cmt: 2, gorevler: { A: 2 } } };
  const people = [{ id: 1, ad: 'P1', yillikGecmis: { 2026: old, 2025: { 1: { hici: 3 } } } },
    { id: 2, ad: 'P2', yillikGecmis: { 2026: { 9: { cmt: 2 } } } }];
  const ctx = fixture(dayRows([1, 'P1', 4], [2, 'P2']), people);
  const initial = JSON.stringify(people);
  ctx.choice = null;
  await ctx.load();
  assert.equal(ctx.confirms.length, 0);
  ctx.choice = '2';
  ctx.approve = false;
  await ctx.load();
  assert.equal(JSON.stringify(people), initial);
  assert.equal(ctx.updates, 0);
  assert.match(ctx.confirms[0], /1 değer silinecek/);
  assert.match(ctx.confirms[0], /Silme yapılacak aylar 2026-09/);
  ctx.approve = true;
  await ctx.load();
  assert.deepEqual(old[9], { gorevler: { A: 2 } });
  assert.equal(old[10].hici, 4);
  assert.equal(people[0].yillikGecmis[2025][1].hici, 3);
  assert.equal(people[1].yillikGecmis[2026][9].cmt, 2);
});

test('duplicate roster names and unknown people are skipped and reported in both templates', async () => {
  for (const tasks of [false, true]) {
    const ctx = fixture((tasks ? taskRows : dayRows)([1, 'SİM', 2], [2, 'YOK', 4], [3, 'P3', 1]),
      [{ id: 1, ad: 'sim' }, { id: 2, ad: 'SİM' }, { id: 3, ad: 'P3' }]);
    await ctx.load(tasks);
    assert.ok(ctx.personelListesi.slice(0, 2).every(p => !p.yillikGecmis));
    assert.ok(ctx.personelListesi[2].yillikGecmis);
    assert.match(ctx.confirms[0], /aynı isimli kişiler/);
    assert.match(ctx.confirms[0], /eşleşmedi/);
  }
});

test('invalid, uncalculated or repeated rows do not partially change history', async () => {
  for (const [tasks, val] of [[false, '9x'], [true, 'x2.5'], [true, '-1'], [false, { formula: 'A1' }]]) {
    const ctx = fixture((tasks ? taskRows : dayRows)([1, 'P1', 4, val]));
    await ctx.load(tasks);
    assert.match(ctx.alerts[0], /tam sayı/);
    assert.equal(ctx.personelListesi[0].yillikGecmis, undefined);
    assert.equal(ctx.updates, 0);
  }
  const ctx = fixture(dayRows([1, 'P1', 3], [2, 'P1', 7]));
  await ctx.load();
  assert.match(ctx.alerts[0], /birden fazla/);
  assert.equal(ctx.personelListesi[0].yillikGecmis, undefined);
});

test('task loading handles uppercase months, X counts, explicit zeros and blank months', async () => {
  const old = { 4: { cmt: 2, gorevler: { A: 9, B: 3 } } };
  const ctx = fixture(taskRows([1, 'P1', 'X2', 'x0']), [{ id: 1, ad: 'P1', yillikGecmis: { 2026: old } }]);
  await ctx.load(true);
  assert.deepEqual(old[4], { cmt: 2, gorevler: { A: 2, B: 0 } });
  assert.equal(old[10], undefined);
});

test('the file is discarded if the roster changed during workbook loading', async () => {
  const ctx = fixture(dayRows([1, 'P1', 3]));
  const loading = ctx.load();
  ctx.personelListesi.push({ id: 2, ad: 'P2' });
  await loading;
  assert.equal(ctx.personelListesi[0].yillikGecmis, undefined);
  assert.match(ctx.alerts[0], /değişti/);
});

test('history confirmation preserves current targets without reviving an already stale plan', async () => {
  for (const stale of [false, true]) {
    const ctx = fixture([]);
    const current = ctx.cozumGirdiImzasiOlustur();
    Object.assign(ctx, {
      CANLI_TEST_MODU: false, gorevler: [{ ad: 'A' }], cozumGecerliMi: () => true,
      getGunTipi: () => 'cmt', getYilAy: () => ({ yil: 2026, ay: 10 }), getGunSayisi: () => 1,
      hedeflerImzasi: stale ? 'old' : current,
      hesaplananListe: { _girdiImzasi: current, atanan: { 1: { 0: 1 } } }, kaydetDonem: async () => true
    });
    vm.runInContext(source('cizelgeGecmisKayitlariniOlustur') + '\nasync ' + source('cizelgeyiGecmiseKaydet') +
      '\n' + source('hedeflerBayatMi'), ctx);
    await ctx.cizelgeyiGecmiseKaydet();
    assert.equal(ctx.hedeflerBayatMi(), stale);
    assert.equal(ctx.hesaplananListe._girdiImzasi, ctx.cozumGirdiImzasiOlustur());
  }
});
