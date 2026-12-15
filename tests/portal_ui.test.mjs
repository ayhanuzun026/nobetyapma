import {test, after} from 'node:test';
import assert from 'node:assert/strict';
import {existsSync, readFileSync} from 'node:fs';
import {chromium} from 'playwright-core';

const executablePath = [
  process.env.CHROME_PATH, 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  '/usr/bin/google-chrome', '/usr/bin/chromium', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  chromium.executablePath()
].find(path => path && existsSync(path));
const portalTest = (name, fn) => test(name, {skip: executablePath ? false : 'Chrome veya CHROME_PATH gerekli'}, fn);
let tarayici;
after(async () => { await tarayici?.close(); });

const simdi = Date.parse('2027-12-10T12:00:00+03:00');
const sure = {baslangic: simdi - 3600000, bitis: simdi + 7200000};
const oturum = {
  ok: true, token: 'test-oturumu', ad: 'Deniz Örnek', turlar: ['mazeret', 'yillik'],
  sunucuZamani: simdi,
  aylar: [{yil: 2027, ay: 12}, {yil: 2028, ay: 1}, {yil: 2028, ay: 2}].map(a => ({...a, ...sure}))
};
const origin = 'https://portal.test';
const files = ['/index.html', '/mazeret.html', '/mazeret.css', '/mazeret.js', '/mazeret-takvim.svg'];
const csp = JSON.parse(readFileSync('firebase.json')).hosting.headers[0].headers.find(h => h.key === 'Content-Security-Policy').value;

async function sayfa(t, url = '/mazeret.html', yanitlar = [], kimlik = oturum) {
  tarayici ??= await chromium.launch({executablePath, headless: true});
  const p = await tarayici.newPage({viewport: {width: 390, height: 844}, locale: 'tr-TR', hasTouch: true});
  p.setDefaultTimeout(5000);
  const hatalar = [], istekler = [];
  p.on('pageerror', err => hatalar.push(err.message));
  t.after(async () => {
    await p.close();
    assert.deepEqual(hatalar, []);
  });
  // Gerçek kullanıcı hesabı, Firebase bağlantısı veya canlı yazma olmadan çalışır.
  await p.route('**/*', route => {
    const req = route.request();
    const u = new URL(req.url());
    if (u.origin !== origin) return route.abort();
    if (files.includes(u.pathname)) {
      return route.fulfill({path: 'public' + u.pathname, headers: {'Content-Security-Policy': csp}});
    }
    if (req.method() !== 'POST') return route.abort();
    istekler.push([u.pathname, req.postDataJSON()]);
    if (u.pathname === '/kadro_dogrula') return route.fulfill({json: kimlik});
    if (u.pathname === '/mazeret_bildir') {
      const yanit = yanitlar.shift();
      if (yanit) return yanit === 'kesinti' ? route.abort() : route.fulfill(yanit);
      const {yil, ay, gunler, tur} = req.postDataJSON();
      const durum = tur === 'mazeret' ? {durum: 'onaylandi', otomatik: true} : {durum: 'bekliyor'};
      return route.fulfill({json: {ok: true, yil, ay, gunler, tur, ...durum, tekrar: false, referans: 'P4RT8L'}});
    }
    return route.abort();
  });
  await p.goto(origin + url);
  return {p, istekler};
}

async function giris(p, tel = '+90 (555) 000 00 01') {
  await p.fill('#inp-telefon', tel);
  await p.fill('#inp-tc', '001234');
  await p.press('#inp-tc', 'Enter');
  await p.waitForSelector('#kart-gun');
}

async function gorunum(p, isim, genislik, secici = 'main') {
  await p.setViewportSize({width: genislik, height: 850});
  const tasma = await p.locator(secici).evaluate(e =>
    Math.max(e.scrollWidth - e.clientWidth, e.getBoundingClientRect().right - innerWidth));
  assert.ok(tasma < 1, `${isim} görünümünde ${tasma}px taşma`);
  if (process.env.PORTAL_PREVIEW) {
    await p.screenshot({path: `${process.env.PORTAL_PREVIEW}/${isim}-${genislik}.png`, fullPage: secici === 'main'});
  }
}

portalTest('Telefon ekranında takvimden seçilen gün tek dokunuşla listeye eklenir', async t => {
  const {p, istekler} = await sayfa(t, '/mazeret.html?donem=2028-01');
  await p.setViewportSize({width: 360, height: 720});
  const versions = await p.evaluate(() => Array.from(
    document.querySelectorAll('script[src], link[rel="stylesheet"]'),
    tag => new URL(tag.src || tag.href).searchParams.get('v')
  ));
  assert.equal(versions.length, 2);
  assert.ok(versions[0] && versions[0] === versions[1]);
  await giris(p);
  const ekle = p.locator('#btn-listeye-ekle');
  assert.ok(await ekle.isDisabled());
  for (const gun of [4, 17]) {
    await p.tap('[data-gun="' + gun + '"]');
    assert.ok(await ekle.isEnabled());
    assert.match(await ekle.textContent(), /1 gün/);
    await ekle.tap();
    assert.ok(await ekle.isDisabled());
    assert.ok(await p.isVisible('#liste-sonuc'));
    assert.match(await p.textContent('#liste-sonuc'), new RegExp(gun + ' Ocak 2028 listeye eklendi'));
    assert.ok(await p.isDisabled('[data-gun="' + gun + '"]'));
  }
  assert.equal(await p.locator('#bildirim-listesi article').count(), 2);
  await p.tap('#btn-incele');
  assert.equal(await p.locator('#toplu-ozet article').count(), 2);
  assert.equal(istekler.length, 1);
});

portalTest('Üç telefon biçimi aynı numarayı gönderir ve şifrenin başındaki sıfırları korur', async t => {
  const {p, istekler} = await sayfa(t);
  const bicimler = ['0555 000 00 01', '5550000001', '+90 555 000 00 01'];
  for (const tel of bicimler) {
    await giris(p, tel);
    assert.equal(await p.inputValue('#inp-tc'), '');
    await p.click('#btn-cikis');
    await p.waitForSelector('#kart-kimlik');
  }
  assert.deepEqual(istekler, bicimler.map(() =>
    ['/kadro_dogrula', {telefon: '5550000001', tcSon6: '001234'}]));
});

portalTest('Personel formu dönem bağlantısını açar, farklı ayların taslaklarını ayırır ve sadece onaylanan günleri gönderir', async t => {
  const {p, istekler} = await sayfa(t, '/mazeret.html?donem=2028-02');
  for (const w of [1280, 320, 390]) await gorunum(p, 'giris', w);
  await p.click('#btn-yardim');
  await p.keyboard.press('Escape');
  await p.click('#btn-giris');
  assert.equal(istekler.length, 0);
  await giris(p);
  assert.deepEqual(istekler, [['/kadro_dogrula', {telefon: '5550000001', tcSon6: '001234'}]]);
  assert.equal(await p.inputValue('#inp-tc'), '');
  assert.equal(await p.textContent('#ay-adi'), 'Şubat 2028');
  assert.deepEqual(await p.locator('#tur-secici input').evaluateAll(inputs => inputs.map(i => i.value)),
    ['mazeret', 'yillik']);
  assert.equal(await p.locator('.gun').count(), 29);
  await p.click('[data-gun="29"]');
  await p.click('#btn-aralik');
  await p.selectOption('#inp-bas', '7');
  await p.selectOption('#inp-bit', '10');
  await p.click('#btn-ekle');
  await p.click('[data-gun="8"]');
  await p.check('[value="yillik"]');
  await p.fill('#inp-not', 'İzin tarihleri kesinleşti.');
  await p.click('#ay-secici button:has-text("Şubat")');
  assert.equal(await p.textContent('#secim-gunler'), '7, 9–10, 29');
  for (const w of [320, 390, 1280]) await gorunum(p, 'takvim', w);
  await p.click('#ay-secici button:has-text("Ocak")');
  assert.equal(await p.inputValue('#inp-not'), '');
  assert.ok(await p.isDisabled('#btn-incele'));
  await p.click('[data-gun="31"]');
  await p.fill('#inp-not', 'Ocak notu');
  await p.click('#ay-secici button:has-text("Şubat")');
  await p.click('#btn-incele');
  assert.equal(await p.textContent('#ozet-tur'), 'Yıllık izin');
  assert.match(await p.textContent('#kontrol-aciklama'), /yönetici onayı gerekir/);
  assert.equal(await p.textContent('#ozet-gun'), '7, 9–10, 29');
  await gorunum(p, 'kontrol', 390);
  await p.click('#btn-duzenle');
  await p.click('#btn-incele');
  assert.equal(istekler.length, 1);
  await p.evaluate(() => { const btn = document.getElementById('btn-gonder'); btn.click(); btn.click(); });
  await p.waitForSelector('#kart-basari');
  assert.equal(istekler.length, 2);
  assert.deepEqual(istekler[1], ['/mazeret_bildir', {
    token: 'test-oturumu', yil: 2028, ay: 2, gunler: [7, 9, 10, 29], tur: 'yillik', not: 'İzin tarihleri kesinleşti.'
  }]);
  assert.equal(await p.textContent('#referans-kod'), 'P4RT8L');
  assert.match(await p.textContent('#onay-bilgisi'), /Yönetici onayı bekliyor/);
  await gorunum(p, 'makbuz', 390);
  await p.click('#btn-yeni');
  assert.equal(await p.inputValue('#inp-not'), 'Ocak notu');
  assert.equal(await p.textContent('#secim-gunler'), '31');
  await p.click('#btn-temizle');
  assert.ok(await p.isDisabled('#btn-incele'));
});

portalTest('Takvim seçili, listelenen ve önceden gönderilen kayıtları kendi döneminde gösterir', async t => {
  const kimlik = {...oturum, bildirimler: [
    {yil: 2027, ay: 12, gunler: [2,3], durum: 'bekliyor', tur: 'mazeret', referans: 'ABC123'},
    {yil: 2027, ay: 12, gunler: [7,8,9], durum: 'onaylandi', tur: 'yillik', referans: 'DEF456'},
    {yil: 2027, ay: 12, gunler: [12], durum: 'reddedildi', tur: 'mazeret', referans: 'GHT789'},
    {yil: 2028, ay: 1, gunler: [7], durum: 'bekliyor', tur: 'mazeret', referans: 'ZAR789'}
  ]};
  const {p} = await sayfa(t, '/mazeret.html', [], kimlik);
  await giris(p);
  const gun = n => p.locator('[data-gun="' + n + '"]');
  assert.equal(await gun(2).getAttribute('data-durum'), 'bekliyor');
  assert.match(await gun(8).getAttribute('aria-label'), /Yıllık izin, Onaylandı/);
  assert.equal(await gun(12).getAttribute('data-durum'), 'reddedildi');
  assert.ok(await p.isVisible('#takvim-satirlari'));
  assert.equal(await p.locator('#takvim-satirlari>div').count(), 3);
  assert.doesNotMatch(await p.textContent('#takvim-satirlari'), /ZAR789/);
  await gun(15).click();
  await p.click('#btn-listeye-ekle');
  assert.equal(await gun(15).getAttribute('data-durum'), 'listede');
  await gun(21).click();
  assert.equal(await gun(21).textContent(), '21MZ');
  await p.check('[value="yillik"]');
  assert.equal(await gun(21).textContent(), '21Yİ');
  assert.equal(await gun(21).getAttribute('data-durum'), 'secili');
  for (const w of [1280, 320, 390]) await gorunum(p, 'bildirim-takvimi', w);
  await gun(8).click();
  assert.ok(await p.isVisible('#takvim-cakisma'));
  await gun(8).click();
  assert.equal(await gun(8).textContent(), '8Yİ');
  await p.click('#ay-secici button:has-text("Ocak")');
  assert.equal(await gun(7).textContent(), '7MZ');
  assert.equal(await gun(2).textContent(), '2');
  await p.click('#ay-secici button:has-text("Aralık")');
  assert.equal(await gun(21).textContent(), '21Yİ');
  await gorunum(p, 'bildirim-detay', 390);
  p.once('dialog', d => d.accept());
  await p.click('#btn-cikis');
  assert.doesNotMatch(await p.textContent('body'), /ABC123|DEF456|GHT789/);
  kimlik.bildirimler = [];
  kimlik.takvimEksik = true;
  await giris(p, '05550000002');
  assert.ok(await p.isVisible('#takvim-uyari'));
  assert.ok(await p.isHidden('#takvim-kayitlar'));
  assert.equal(await gun(8).textContent(), '8');
});

portalTest('Listeye farklı ay ve türler eklenir, düzenlenir ve bir defada gönderilir', async t => {
  const bildirimler = [
    {yil: 2027, ay: 12, gunler: [7, 8], tur: 'mazeret', not: 'Şehir dışında olacağım.'},
    {yil: 2027, ay: 12, gunler: [12], tur: 'yillik', not: 'İzin talebi'},
    {yil: 2028, ay: 1, gunler: [7], tur: 'mazeret', not: ''}
  ];
  const yanit = bildirimler.map(({not, ...k}, i) => ({
    ...k, referans: 'KAYIT' + i, tekrar: i === 1, durum: 'onaylandi', otomatik: k.tur === 'mazeret'
  }));
  const {p, istekler} = await sayfa(t, '/mazeret.html', [{json: {ok: true, bildirimler: yanit}}]);
  await giris(p);
  await p.click('[data-gun="7"]');
  await p.fill('#inp-not', 'İlk not');
  await p.click('#btn-listeye-ekle');
  await p.click('#btn-takvime-don');
  assert.equal(await p.evaluate(() => document.activeElement.textContent), 'Aralık 2027');
  assert.ok(await p.isDisabled('[data-gun="7"]'));
  await p.click('#btn-aralik');
  await p.selectOption('#inp-bas', '6');
  await p.selectOption('#inp-bit', '8');
  await p.click('#btn-ekle');
  assert.match(await p.textContent('#uyari'), /zaten listede/);
  assert.ok(await p.isDisabled('#btn-listeye-ekle'));
  await p.click('#btn-aralik');
  await p.click('[data-gun="12"]');
  await p.check('[value="yillik"]');
  await p.fill('#inp-not', 'İzin talebi');
  await p.click('#btn-listeye-ekle');
  await p.click('#ay-secici button:has-text("Ocak")');
  await p.click('[data-gun="7"]');
  await p.check('[value="mazeret"]');
  await p.click('#btn-listeye-ekle');
  const duzenle = p.locator('#bildirim-listesi article button:first-child').first();
  await duzenle.click();
  await p.fill('#inp-not', 'Vazgeçilen not');
  await p.click('#btn-vazgec');
  await duzenle.click();
  assert.equal(await p.inputValue('#inp-not'), 'İlk not');
  assert.ok(await p.isDisabled('[data-gun="12"]'));
  await p.click('[data-gun="8"]');
  await p.fill('#inp-not', bildirimler[0].not);
  await p.click('#btn-listeye-ekle');
  assert.match(await p.textContent('#liste-sayisi'), /3 kayıt · 4 gün/);
  for (const w of [1280, 320, 390]) await gorunum(p, 'toplu-liste', w);
  await p.click('#btn-incele');
  assert.equal(istekler.length, 1);
  assert.equal(await p.locator('#toplu-ozet article').count(), 3);
  assert.match(await p.textContent('#kontrol-aciklama'), /otomatik kabul edilir.*yönetici onayı gerekir/);
  await gorunum(p, 'toplu-kontrol', 390);
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-basari');
  assert.deepEqual(istekler.slice(1), [['/mazeret_bildir', {token: oturum.token, bildirimler}]]);
  assert.match(await p.textContent('#basari-metni'), /2 yeni bildirim · 1 önceden kayıtlı/);
  assert.deepEqual(await p.locator('#toplu-referans article div').allTextContents(), yanit.map(y => y.referans));
  assert.match(await p.textContent('#toplu-referans'), /Otomatik kabul edildi.*Önceden kayıtlı · Onaylandı/);
  await gorunum(p, 'toplu-kodlar', 390);
  await p.click('#btn-yeni');
  assert.ok(await p.isDisabled('#btn-incele'));
  assert.equal(await p.locator('#bildirim-listesi article').count(), 0);
  assert.ok(await p.isEnabled('[data-gun="7"]'));
  assert.equal(await p.getAttribute('[data-gun="7"]', 'data-durum'), 'onaylandi');
  await p.click('#ay-secici button:has-text("Aralık")');
  assert.equal(await p.getAttribute('[data-gun="12"]', 'data-durum'), 'onaylandi');
  assert.equal(await p.textContent('[data-gun="12"]'), '12Yİ');
  assert.match(await p.textContent('#takvim-satirlari'), /KAYIT1/);
});

portalTest('Kaldırılan gün tekrar seçilebilir, son seçim dahil edilir ve kesintide liste korunur', async t => {
  const {p, istekler} = await sayfa(t, '/mazeret.html', [
    'kesinti', {json: {ok: true, bildirimler: []}}, {status: 401, json: {error: 'Oturum süresi doldu.'}}
  ]);
  await giris(p);
  await p.click('[data-gun="9"]');
  await p.click('#btn-listeye-ekle');
  await p.click('#bildirim-listesi button:has-text("Kaldır")');
  assert.ok(await p.isEnabled('[data-gun="9"]'));
  await p.click('[data-gun="9"]');
  await p.fill('#inp-not', 'Not A');
  await p.click('#btn-listeye-ekle');
  await p.click('[data-gun="10"]');
  await p.fill('#inp-not', 'Not B');
  await p.click('#btn-incele');
  assert.deepEqual(await p.locator('#toplu-ozet p').allTextContents(), ['Not A', 'Not B']);
  await p.click('#btn-gonder');
  await p.waitForSelector('#uyari');
  await p.click('#btn-duzenle');
  assert.equal(await p.inputValue('#inp-not'), 'Not B');
  assert.equal(await p.locator('#bildirim-listesi article').count(), 1);
  await p.click('#btn-incele');
  await p.click('#btn-gonder');
  await p.waitForSelector('#uyari');
  assert.match(await p.textContent('#uyari'), /referans kodları doğrulanamadı/);
  assert.deepEqual(istekler[1], istekler[2]);
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-kimlik');
  assert.doesNotMatch(await p.textContent('body'), /Not A|Not B/);
});

portalTest('Eksik veya fazla kimlik bilgisi gönderilmez ve hız sınırında seçimler düzenlenebilir', async t => {
  const {p, istekler} = await sayfa(t, '/mazeret.html', [
    {status: 429, json: {error: 'Bildirim sınırına ulaştınız.'}}
  ]);
  await p.fill('#inp-telefon', '5550000001');
  await p.fill('#inp-tc', '00123');
  await p.click('#btn-giris');
  assert.equal(istekler.length, 0);
  await p.locator('#inp-tc').evaluate(input => {
    const clipboardData = new DataTransfer();
    clipboardData.setData('text/plain', '00000000000');
    input.dispatchEvent(new ClipboardEvent('paste', {clipboardData, cancelable: true}));
  });
  assert.equal(await p.inputValue('#inp-tc'), '');
  await giris(p);
  await p.click('[data-gun="15"]');
  await p.click('#btn-incele');
  await p.click('#btn-gonder');
  await p.waitForSelector('#uyari');
  assert.match(await p.textContent('#uyari'), /sınırına/);
  await p.click('#btn-duzenle');
  assert.equal(await p.textContent('#secim-gunler'), '15');
  assert.equal(istekler.length, 2);
});

portalTest('Eski dönem, kesinti ve 401 sonrasında başka personele not, kimlik veya seçim taşınmaz', async t => {
  const {p} = await sayfa(t, '/mazeret.html?donem=2027-01', [
    'kesinti', {status: 401, json: {error: 'Lütfen tekrar giriş yapın.'}}
  ]);
  await giris(p, '05550000001');
  assert.equal(await p.textContent('#ay-adi'), 'Ocak 2027');
  assert.match(await p.textContent('#defter'), /kapalı/);
  assert.ok(await p.isDisabled('[data-gun="5"]'));
  await p.click('#ay-secici button:has-text("Aralık")');
  assert.equal(await p.textContent('#ay-adi'), 'Aralık 2027');
  await p.click('[data-gun="5"]');
  await p.check('[value="yillik"]');
  await p.fill('#inp-not', 'Notum');
  await p.click('#btn-incele');
  await p.click('#btn-gonder');
  await p.waitForSelector('#uyari');
  assert.equal(await p.textContent('#ozet-not'), 'Notum');
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-kimlik');
  for (const id of ['inp-tc', 'inp-telefon', 'inp-not']) assert.equal(await p.inputValue('#' + id), '');
  assert.equal(await p.textContent('#ozet-not'), '');
  await giris(p, '5550000002');
  assert.ok(await p.isChecked('[value="mazeret"]'));
  assert.ok(await p.isDisabled('#btn-incele'));
  await p.click('#btn-cikis');
  assert.ok(await p.isVisible('#kart-kimlik'));
});

portalTest('Tekrarda aynı referansı ve notun değişmediğini gösterir', async t => {
  const {p} = await sayfa(t, '/mazeret.html', [{json: {ok: true, tekrar: true, referans: 'AYNI55',
    yil: 2027, ay: 12, tur: 'mazeret', gunler: [14], durum: 'onaylandi'}}]);
  await p.emulateMedia({colorScheme: 'dark'});
  await giris(p);
  await p.click('[data-gun="14"]');
  await p.click('#btn-incele');
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-basari');
  assert.match(await p.textContent('#onay-bilgisi'), /değişmedi/);
  assert.equal(await p.textContent('#referans-kod'), 'AYNI55');
  await p.click('#btn-yeni');
  assert.ok(await p.isDisabled('#btn-incele'));
  await gorunum(p, 'gece', 360);
});

portalTest('Tarih tanımlanmamışken defter kapalı, önceki aylar ve onaylar salt okunur', async t => {
  const kimlik = {...oturum, aylar: [], bildirimler: []};
  const {p, istekler} = await sayfa(t, '/mazeret.html', [], kimlik);
  await giris(p);
  assert.match(await p.textContent('#defter'), /Aralık 2027 · Defter kapalı/);
  assert.match(await p.textContent('#defter-tarihler'), /tarihi belirlenmedi/);
  assert.ok(await p.isVisible('#gecmis-bos'));
  assert.equal(await p.locator('.gun:enabled').count(), 0);
  assert.ok(await p.isDisabled('#btn-incele'));
  await p.click('#btn-cikis');
  kimlik.bildirimler = [
    {yil: 2027, ay: 5, gunler: [5], tur: 'mazeret', referans: 'ESKI55', durum: 'onaylandi'},
    {yil: 2027, ay: 11, gunler: [8], tur: 'yillik', referans: 'ESKI88', durum: 'reddedildi'},
    {yil: 2027, ay: 6, gunler: [1], tur: 'rapor', referans: 'KAPALI', durum: 'onaylandi'}
  ];
  await giris(p);
  assert.equal(await p.locator('#gecmis-ay option').count(), 2);
  assert.equal(await p.textContent('#ay-adi'), 'Kasım 2027');
  assert.match(await p.textContent('#takvim-satirlari'), /ESKI88/);
  await p.selectOption('#gecmis-ay', '2027-05');
  assert.equal(await p.getAttribute('[data-gun="5"]', 'data-durum'), 'onaylandi');
  assert.match(await p.textContent('#takvim-satirlari'), /ESKI55/);
  assert.doesNotMatch(await p.textContent('body'), /KAPALI|ESKI88/);
  assert.equal(await p.locator('#takvim-satirlari button').count(), 0);
  assert.ok(await p.isHidden('#btn-aralik'));
  assert.ok(await p.isDisabled('#inp-not'));
  assert.ok(await p.isDisabled('#btn-listeye-ekle'));
  assert.equal(istekler.length, 2);
  for (const w of [320, 390, 1280]) await gorunum(p, 'gecmis', w);
});

portalTest('Başvuru açılınca uzak nöbet ayı düzenlenebilir, süre dolunca kontrol ekranında da kilitlenir', async t => {
  const kimlik = {...oturum, aylar: [
    {yil: 2028, ay: 6, baslangic: simdi + 60000, bitis: simdi + 120000},
    {yil: 2027, ay: 12, baslangic: simdi - 60000, bitis: simdi},
    {yil: 2027, ay: 11, baslangic: simdi - 60000}
  ]};
  const {p, istekler} = await sayfa(t, '/mazeret.html', [], kimlik);
  await p.clock.install({time: new Date('2031-09-10T00:00:00Z')});
  await giris(p);
  assert.equal(await p.textContent('#ay-adi'), 'Haziran 2028');
  assert.match(await p.textContent('#defter'), /Henüz açılmadı/);
  assert.match(await p.textContent('#defter-tarihler'), /10 Aralık 2027 12:01.*12:02.*Türkiye saati/);
  assert.equal(await p.locator('.gun:enabled').count(), 0);
  await p.selectOption('#gecmis-ay', '2027-11');
  assert.match(await p.textContent('#defter'), /kapalı/);
  await p.selectOption('#gecmis-ay', '2027-12');
  assert.match(await p.textContent('#defter'), /sona erdi/);
  assert.ok(await p.isVisible('#defter-yonlendirme'));
  assert.equal(await p.textContent('#defter-yonlendirme'), 'Lütfen doğrudan yöneticinize başvurun.');
  await p.selectOption('#gecmis-ay', '2028-06');
  assert.ok(await p.isHidden('#defter-yonlendirme'));
  await p.clock.fastForward(61000);
  assert.match(await p.textContent('#defter'), /düzeltme açık/);
  await p.click('[data-gun="2"]');
  await p.click('#btn-incele');
  assert.ok(await p.isEnabled('#btn-gonder'));
  assert.match(await p.textContent('#kontrol-sure'), /12:02/);
  await p.clock.fastForward(61000);
  assert.ok(await p.isDisabled('#btn-gonder'));
  assert.match(await p.textContent('#kontrol-sure'), /kapalı. Lütfen doğrudan yöneticinize başvurun\./);
  await p.click('#btn-duzenle');
  assert.ok(await p.isDisabled('#btn-incele'));
  assert.equal(await p.locator('.gun:enabled').count(), 0);
  assert.equal(istekler.length, 1);
});

portalTest('Onaylı bildirim tek başına düzeltilir, önceki onay, not ve gönderilmemiş taslaklar korunur', async t => {
  const oncekiOnay = {tur: 'mazeret', gunler: [5, 6], referans: 'ESKI56'};
  const eski = {...oncekiOnay, durum: 'onaylandi'};
  const kimlik = {...oturum, bildirimler: [{...eski, yil: 2027, ay: 12}]};
  const duzeltme = {ok: true, yil: 2027, ay: 12, tur: 'yillik', gunler: [6], durum: 'bekliyor', oncekiOnay};
  const {p, istekler} = await sayfa(t, '/mazeret.html', [
    {json: {...duzeltme, referans: 'YENI66'}},
    {json: {...duzeltme, referans: 'YENI77'}}
  ], kimlik);
  await giris(p);
  await p.click('[data-gun="10"]');
  await p.click('#btn-listeye-ekle');
  await p.click('[data-gun="15"]');
  await p.fill('#inp-not', 'Taslak');
  await p.click('#takvim-satirlari button:has-text("Düzelt")');
  assert.ok(await p.isDisabled('#gecmis-ay'));
  assert.ok(await p.isHidden('#liste-alani'));
  assert.equal(await p.textContent('#secim-gunler'), '5–6');
  assert.equal(await p.inputValue('#inp-not'), '');
  await p.click('#btn-listeye-ekle');
  assert.match(await p.textContent('#uyari'), /değiştirin/);
  await p.fill('#inp-not', 'Vazgeçtim');
  await p.click('#btn-vazgec');
  assert.equal(await p.inputValue('#inp-not'), 'Taslak');
  await p.click('#takvim-satirlari button:has-text("Düzelt")');
  await p.click('[data-gun="5"]');
  await p.check('[value="yillik"]');
  await gorunum(p, 'duzeltme', 390);
  await p.click('#btn-listeye-ekle');
  assert.match(await p.textContent('#ozet-not'), /korunacak/);
  await p.click('#btn-duzenle');
  await p.click('#btn-listeye-ekle');
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-basari');
  const beklenen = {token: oturum.token, yil: 2027, ay: 12, tur: 'yillik', gunler: [6]};
  assert.deepEqual(istekler[1], ['/mazeret_bildir', {...beklenen, duzeltme: eski}]);
  assert.match(await p.textContent('#onay-bilgisi'), /önceki onay/);
  await p.click('#btn-yeni');
  assert.equal(await p.textContent('#secim-gunler'), '15');
  assert.equal(await p.inputValue('#inp-not'), 'Taslak');
  assert.equal(await p.locator('#bildirim-listesi article').count(), 1);
  assert.equal(await p.locator('#takvim-satirlari>div').count(), 1);
  assert.match(await p.textContent('#takvim-satirlari'), /YENI66.*Geçerli onay/);
  assert.equal(await p.getAttribute('[data-gun="5"]', 'data-durum'), 'onaylandi');
  await p.click('#takvim-satirlari button:has-text("Düzelt")');
  await p.check('#not-sil');
  await p.click('#btn-listeye-ekle');
  assert.match(await p.textContent('#ozet-not'), /silinecek/);
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-basari');
  assert.deepEqual(istekler[2][1], {...beklenen, not: '', duzeltme: {
    tur: 'yillik', gunler: [6], referans: 'YENI66', durum: 'bekliyor'
  }});
  await p.click('#btn-yeni');
  assert.ok(await p.isEnabled('#inp-not'));
});

portalTest('Düzeltme yaparken süre biterse eski bildirim değişmeden görünür, gönderim kapanır', async t => {
  const ay = {yil: 2028, ay: 1};
  const kimlik = {...oturum, aylar: [{...ay, baslangic: simdi, bitis: simdi + 60000}],
    bildirimler: [{...ay, gunler: [7], tur: 'mazeret', referans: 'MEVCUT', durum: 'bekliyor'}]};
  const {p, istekler} = await sayfa(t, '/mazeret.html', [], kimlik);
  await p.clock.install();
  await giris(p);
  await p.click('#takvim-satirlari button:has-text("Düzelt")');
  await p.click('[data-gun="8"]');
  await p.fill('#inp-not', 'Gönderilmedi');
  await p.clock.fastForward(61000);
  assert.ok(await p.isDisabled('#btn-listeye-ekle'));
  assert.equal(await p.getAttribute('[data-gun="7"]', 'data-durum'), 'bekliyor');
  assert.equal(await p.getAttribute('[data-gun="8"]', 'data-durum'), '');
  assert.ok(await p.isVisible('#takvim-satirlari'));
  assert.equal(await p.locator('#takvim-satirlari button').count(), 0);
  await p.click('#btn-vazgec');
  assert.ok(await p.isEnabled('#gecmis-ay'));
  assert.equal(await p.inputValue('#inp-not'), '');
  assert.equal(istekler.length, 1);
});

portalTest('Sunucu saati doğrulanamadığında form açılmaz ve geçmiş görüntülenebilir', async t => {
  const kimlik = {...oturum, sunucuZamani: null, bildirimler: [
    {yil: 2027, ay: 12, gunler: [9], tur: 'mazeret', referans: 'KAYIT9', durum: 'bekliyor'}
  ]};
  const {p} = await sayfa(t, '/mazeret.html?donem=2027-12', [], kimlik);
  await giris(p);
  assert.match(await p.textContent('#defter'), /kapalı/);
  assert.ok(await p.isVisible('#takvim-uyari'));
  assert.ok(await p.isVisible('#takvim-satirlari'));
  assert.ok(await p.isDisabled('#inp-not'));
  assert.equal(await p.locator('.gun:enabled').count(), 0);
  assert.equal(await p.locator('#takvim-satirlari button').count(), 0);
});

portalTest('Yönetici bir ayı erkenden kapatırsa paket korunur ve yalnız açık ay yeniden gönderilebilir', async t => {
  const {p, istekler} = await sayfa(t, '/mazeret.html', [
    {status: 409, json: {kod: 'DONEM_KAPALI', donem: '2027-12', error: 'Dönem kapandı.'}}
  ]);
  await giris(p);
  await p.click('[data-gun="1"]');
  await p.click('#btn-listeye-ekle');
  await p.click('#ay-secici button:has-text("Ocak")');
  await p.click('[data-gun="2"]');
  await p.click('#btn-incele');
  await p.click('#btn-gonder');
  await p.waitForSelector('#uyari');
  assert.ok(await p.isDisabled('#btn-gonder'));
  assert.match(await p.textContent('#uyari'), /Lütfen doğrudan yöneticinize başvurun\./);
  await p.click('#btn-duzenle');
  assert.ok(await p.isDisabled('#btn-incele'));
  assert.ok(await p.isDisabled('#bildirim-listesi button:has-text("Düzenle")'));
  await p.click('#bildirim-listesi button:has-text("Kaldır")');
  await p.click('#btn-incele');
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-basari');
  assert.equal(istekler[2][1].ay, 1);
  assert.deepEqual(istekler[2][1].gunler, [2]);
});

portalTest('Mazeret ve mazeret düzeltmesi otomatik onayla takvime yansır', async t => {
  const {p, istekler} = await sayfa(t, '/mazeret.html', [
    {json: {ok: true, yil: 2027, ay: 12, gunler: [7], tur: 'mazeret',
      durum: 'onaylandi', otomatik: true, referans: 'OTOM01'}}
  ]);
  await giris(p);
  assert.match(await p.textContent('#tur-bilgisi'), /otomatik kabul edilir/);
  await p.click('[data-gun="7"]');
  await p.click('#btn-incele');
  assert.match(await p.textContent('#kontrol-aciklama'), /otomatik kabul edilir/);
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-basari');
  assert.equal(await p.textContent('#onay-bilgisi'), 'Otomatik kabul edildi.');
  await p.click('#btn-yeni');
  assert.equal(await p.getAttribute('[data-gun="7"]', 'data-durum'), 'onaylandi');
  await p.click('#takvim-satirlari button:has-text("Düzelt")');
  assert.equal(await p.locator('#takvim-satirlari button').count(), 0);
  await p.click('[data-gun="7"]');
  await p.click('[data-gun="8"]');
  await p.click('#btn-listeye-ekle');
  assert.match(await p.textContent('#kontrol-aciklama'), /düzeltmeniz otomatik kabul edilir/);
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-basari');
  assert.deepEqual(istekler[2][1].duzeltme, {tur: 'mazeret', gunler: [7], durum: 'onaylandi', referans: 'OTOM01'});
  assert.equal(await p.textContent('#onay-bilgisi'), 'Otomatik kabul edildi.');
  await p.click('#btn-yeni');
  assert.equal(await p.getAttribute('[data-gun="7"]', 'data-durum'), '');
  assert.equal(await p.getAttribute('[data-gun="8"]', 'data-durum'), 'onaylandi');
  assert.equal(await p.locator('.mazeret-sil').count(), 1);
});

portalTest('Onaylı yıllık izni mazerete çevirmek onay gerektirir, iki kayıt da silinemez', async t => {
  const oncekiOnay = {tur: 'yillik', gunler: [3], referans: 'IZIN03'};
  const ay = {yil: 2027, ay: 12};
  const kimlik = {...oturum, bildirimler: [{...ay, ...oncekiOnay, durum: 'onaylandi'}]};
  const {p} = await sayfa(t, '/mazeret.html', [
    {json: {ok: true, ...ay, tur: 'mazeret', gunler: [4], referans: 'DEG004', durum: 'bekliyor', oncekiOnay}}
  ], kimlik);
  await giris(p);
  assert.equal(await p.locator('.mazeret-sil').count(), 0);
  await p.click('#takvim-satirlari button:has-text("Düzelt")');
  await p.check('[value="mazeret"]');
  const metin = /Onaylı yıllık izni mazerete çevirmek için yönetici onayı gerekir/;
  assert.match(await p.textContent('#tur-bilgisi'), metin);
  await p.click('[data-gun="3"]');
  await p.click('[data-gun="4"]');
  await p.click('#btn-listeye-ekle');
  assert.match(await p.textContent('#kontrol-aciklama'), metin);
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-basari');
  assert.match(await p.textContent('#onay-bilgisi'), /Yönetici onayı bekliyor.*önceki onay/);
  await p.click('#btn-yeni');
  assert.equal(await p.locator('.mazeret-sil').count(), 0);
  assert.equal(await p.getAttribute('[data-gun="3"]', 'data-durum'), 'onaylandi');
  assert.equal(await p.getAttribute('[data-gun="4"]', 'data-durum'), 'bekliyor');
  await p.click('#takvim-satirlari button:has-text("Düzelt")');
  assert.match(await p.textContent('#tur-bilgisi'), metin);
});

portalTest('Eksik, karışmış veya silmeye ait yanıtla tek bildirim kaydedilmiş sayılmaz', async t => {
  const kayit = {ok: true, yil: 2027, ay: 12, gunler: [5], tur: 'mazeret', referans: 'KAY005', durum: 'onaylandi'};
  const {p} = await sayfa(t, '/mazeret.html', [
    {json: {ok: true, referans: 'KAY005'}},
    {json: {...kayit, ay: 11}},
    {json: {...kayit, silindi: true}}
  ]);
  await giris(p);
  await p.click('[data-gun="5"]');
  await p.fill('#inp-not', 'Taslağım');
  await p.click('#btn-incele');
  for (let i = 0; i < 3; i++) {
    await p.click('#btn-gonder');
    await p.waitForSelector('#uyari');
    assert.match(await p.textContent('#uyari'), /doğrulanamadı/);
    assert.equal(await p.textContent('#ozet-not'), 'Taslağım');
    assert.ok(await p.isHidden('#kart-basari'));
  }
  await p.click('#btn-duzenle');
  assert.equal(await p.textContent('#secim-gunler'), '5');
  assert.ok(await p.isHidden('#takvim-kayitlar'));
});

portalTest('Eksik, yetki dışı ve süresi bitmiş kayıtlar için silme sunulmaz', async t => {
  const kayit = {yil: 2027, ay: 12, gunler: [5], tur: 'mazeret', referans: 'KAY005', durum: 'onaylandi'};
  const kimlik = {...oturum, turlar: ['yillik'], bildirimler: [
    kayit, {...kayit, referans: 'YANLIS', gunler: [32]}
  ]};
  const {p, istekler} = await sayfa(t, '/mazeret.html', [], kimlik);
  await giris(p);
  assert.ok(await p.isVisible('#takvim-uyari'));
  assert.match(await p.textContent('#takvim-satirlari'), /KAY005/);
  assert.doesNotMatch(await p.textContent('#takvim-satirlari'), /YANLIS/);
  assert.equal(await p.locator('#takvim-satirlari button').count(), 0);
  await p.click('#btn-cikis');
  kimlik.turlar = ['mazeret'];
  kimlik.aylar = [{yil: 2027, ay: 12, baslangic: simdi - 3600000, bitis: simdi}];
  await giris(p);
  assert.ok(await p.isVisible('#defter-yonlendirme'));
  assert.equal(await p.locator('#takvim-satirlari button').count(), 0);
  assert.equal(istekler.length, 2);
});

portalTest('Silme için kişi onayı gerekir, yalnız seçilen mazeret kalkar ve listeyle taslaklar korunur', async t => {
  const ay = {yil: 2027, ay: 12};
  const duzeltme = {tur: 'mazeret', gunler: [4,5], referans: 'KAY045', durum: 'onaylandi'};
  const kimlik = {...oturum, bildirimler: [
    {...ay, ...duzeltme},
    {...ay, tur: 'yillik', gunler: [6], referans: 'IZIN06', durum: 'bekliyor'}
  ]};
  const {p, istekler} = await sayfa(t, '/mazeret.html', [
    {json: {ok: true, silindi: true, ...ay, tur: 'mazeret', gunler: [4,5], referans: 'KAY045'}}
  ], kimlik);
  await giris(p);
  await p.click('#ay-secici button:has-text("Ocak")');
  await p.click('[data-gun="17"]');
  await p.fill('#inp-not', 'Ocak taslağı');
  await p.click('#ay-secici button:has-text("Aralık")');
  await p.click('[data-gun="9"]');
  await p.click('#btn-listeye-ekle');
  await p.click('[data-gun="10"]');
  await p.fill('#inp-not', 'Aralık taslağı');
  assert.equal(await p.locator('.mazeret-sil').count(), 1);
  await gorunum(p, 'mazeret-sil', 320);
  let soru;
  p.once('dialog', d => { soru = d.message(); return d.dismiss(); });
  await p.tap('.mazeret-sil');
  assert.match(soru, /4–5 Aralık 2027.*KAY045\s+.*tüm günler/);
  assert.equal(istekler.length, 1);
  assert.equal(await p.getAttribute('[data-gun="4"]', 'data-durum'), 'onaylandi');
  p.once('dialog', d => d.accept());
  await p.tap('.mazeret-sil');
  await p.waitForSelector('#silme-sonucu');
  assert.deepEqual(istekler.slice(1), [['/mazeret_bildir', {
    token: oturum.token, ...ay, tur: 'mazeret', gunler: [4,5], duzeltme, sil: true
  }]]);
  assert.equal(await p.locator('.mazeret-sil').count(), 0);
  assert.match(await p.textContent('#silme-sonucu'), /4–5 Aralık 2027 silindi/);
  assert.doesNotMatch(await p.textContent('#takvim-satirlari'), /KAY045/);
  assert.match(await p.textContent('#takvim-satirlari'), /IZIN06/);
  assert.match(await p.textContent('#gecmis-ay option:checked'), /1 kayıt/);
  for (const gun of [4, 5]) assert.equal(await p.getAttribute('[data-gun="' + gun + '"]', 'data-durum'), '');
  assert.equal(await p.getAttribute('[data-gun="9"]', 'data-durum'), 'listede');
  assert.equal(await p.textContent('#secim-gunler'), '10');
  assert.equal(await p.inputValue('#inp-not'), 'Aralık taslağı');
  await p.click('#ay-secici button:has-text("Ocak")');
  assert.equal(await p.inputValue('#inp-not'), 'Ocak taslağı');
  assert.equal(await p.textContent('#secim-gunler'), '17');
  assert.ok(await p.isHidden('#silme-sonucu'));
});

portalTest('Silme kesilirse, farklı kayıt dönerse veya defter kapanırsa kayıt korunur', async t => {
  const kayit = {yil: 2027, ay: 12, gunler: [5], tur: 'mazeret', referans: 'KAY005', durum: 'bekliyor'};
  const {p, istekler} = await sayfa(t, '/mazeret.html', [
    'kesinti',
    {json: {ok: true, ...kayit, silindi: true, referans: 'BASKA5'}},
    {json: {ok: true, ...kayit, silindi: true, gunler: [6]}},
    {json: {ok: true, ...kayit}},
    {status: 409, json: {kod: 'DONEM_KAPALI', donem: '2027-12'}}
  ], {...oturum, bildirimler: [kayit]});
  await giris(p);
  for (let i = 1; i <= 5; i++) {
    p.once('dialog', d => d.accept());
    await p.click('.mazeret-sil');
    await p.waitForSelector('#uyari');
    assert.ok(await p.isHidden('#silme-sonucu'));
    assert.equal(await p.getAttribute('[data-gun="5"]', 'data-durum'), 'bekliyor');
    assert.equal(istekler.length, i + 1);
    if (i < 5) assert.match(await p.textContent('#uyari'), /Silme doğrulanamadı/);
  }
  assert.match(await p.textContent('#uyari'), /Lütfen doğrudan yöneticinize başvurun\./);
  assert.ok(await p.isVisible('#defter-yonlendirme'));
  assert.equal(await p.locator('#takvim-satirlari button').count(), 0);
  assert.equal(await p.locator('.gun:enabled').count(), 0);
});

portalTest('Yönetici bildirimleri süzer, eşleşmeyen kişiyi seçer ve mevcut izin değişikliğini görür', async t => {
  const {p} = await sayfa(t, '/index.html');
  await p.evaluate(() => {
    const now = new Date(Date.now() + 3 * 3600000);
    const donem = {yil: now.getUTCFullYear(), ay: now.getUTCMonth() + 1};
    veriYuklendi = true;
    window.testKayitSayisi = 0;
    kaydet = () => { window.testKayitSayisi++; };
    personelListesi = [{id: 1, ad: 'Deniz Örnek', sicil: '001', egitimler: [7]}];
    _portalBildirimler = [
      {...donem, ad: 'Deniz Örnek', sicil: '001', birim: 'Birim 1', referans: 'P4RT8L', tur: 'yillik', gunler: [7,8,9], not: 'Yıllık izin talebi'},
      {...donem, ad: 'Ekin Örnek', referans: 'AB784C', tur: 'mazeret', gunler: [7], not: 'Şehir dışında olacağım.'}
    ];
    portalModalCiz(donem.yil, donem.ay);
  });
  for (const w of [1280, 320, 390]) await gorunum(p, 'yonetici', w, '#portal-modal');
  assert.match(await p.getAttribute('#portal-ac', 'href'), /mazeret\.html\?donem=/);
  await p.fill('#portal-ara', 'deniz ornek');
  assert.equal(await p.locator('.portal-kart:visible').count(), 1);
  await p.selectOption('#portal-tur', 'mazeret');
  assert.equal(await p.locator('.portal-kart:visible').count(), 0);
  await p.click('#portal-temizle');
  assert.equal(await p.locator('.portal-kart:visible').count(), 2);
  assert.ok(await p.locator('.portal-uygula').last().isDisabled());
  await p.selectOption('.portal-personel-sec', '1');
  assert.ok(await p.locator('.portal-uygula').last().isEnabled());
  assert.match(await p.locator('.portal-fark').last().textContent(), /Eğitim/);
  assert.equal(await p.evaluate(() => window.testKayitSayisi), 0);
  await p.keyboard.press('Escape');
  assert.equal(await p.locator('#portal-modal').count(), 0);
});

portalTest('Mazeret defteri seçilen ayın Türkiye saatlerini kaydeder, yeniden okur ve onayla kapatır', async t => {
  const {p, istekler} = await sayfa(t, '/index.html');
  // Tarayıcı farklı saat diliminde de Türkiye'deki tarih ve saati korumalı.
  const cdp = await p.context().newCDPSession(p);
  await cdp.send('Emulation.setTimezoneOverride', {timezoneId: 'America/New_York'});
  await p.clock.setFixedTime(new Date('2027-12-15T10:00:00Z'));
  await p.evaluate(() => {
    const fromMillis = ms => ({toMillis: () => ms});
    window.firebase = {firestore: {
      Timestamp: {fromMillis}, FieldValue: {serverTimestamp: () => fromMillis(Date.now())}
    }};
    auth = {currentUser: {uid: 'test-yonetici', isAnonymous: false}};
    const belgeler = new Map();
    const oku = id => ({exists: belgeler.has(id), data: () => belgeler.get(id)});
    window.defterTest = {belgeler, okumalar: [], yazmalar: []};
    db = {
      collection(ad) {
        if (ad !== 'mazeret_donemleri') throw Error('Beklenmeyen koleksiyon');
        return {doc: id => ({id, get: async opts => {
          defterTest.okumalar.push([id, opts.source]);
          return oku(id);
        }})};
      },
      runTransaction: fn => fn({
        get: async ref => oku(ref.id),
        set(ref, data) {
          defterTest.yazmalar.push(['set', ref.id]);
          belgeler.set(ref.id, data);
        },
        delete(ref) {
          defterTest.yazmalar.push(['delete', ref.id]);
          belgeler.delete(ref.id);
        }
      })
    };
    portalModalCiz(2027, 12);
  });
  const ay = p.locator('#portal-donem'), durum = p.locator('#portal-durum');
  const acilis = p.locator('#portal-baslangic'), kapanis = p.locator('#portal-bitis');
  const kaydet = p.locator('#portal-donem-kaydet'), kapat = p.locator('#portal-donem-kapat');
  assert.equal(await ay.inputValue(), '2027-12');
  assert.equal(await durum.textContent(), 'Kapalı');
  assert.ok(await kaydet.isDisabled() && await kapat.isDisabled());
  await ay.fill('2028-01');
  assert.equal(await p.getAttribute('#portal-ac', 'href'), origin + '/mazeret.html?donem=2028-01');
  assert.match(await p.textContent('#portal-baglanti-ayi'), /Ocak 2028/);
  assert.match(await p.textContent('#portal-modal .modal-header'), /Aralık 2027/);
  await acilis.fill('2027-12-15T00:05');
  await kapanis.fill('2027-12-15T00:05');
  await kaydet.click();
  assert.match(await p.textContent('#portal-donem-mesaj'), /sonra olmalı/);
  assert.equal(await p.evaluate(() => defterTest.yazmalar.length), 0);
  await kapanis.fill('2027-12-25T18:30');
  await kaydet.click();
  assert.equal(await durum.textContent(), 'Açık');
  assert.ok(await kaydet.isDisabled() && await kapat.isEnabled());
  assert.deepEqual(await p.evaluate(() => {
    const veri = defterTest.belgeler.get('2028-01');
    return [veri.yil, veri.ay, veri.baslangic.toMillis(), veri.bitis.toMillis(),
      veri.guncelleme.toMillis(), veri.guncelleyen];
  }), [2028, 1, Date.parse('2027-12-14T21:05:00Z'), Date.parse('2027-12-25T15:30:00Z'),
    Date.parse('2027-12-15T10:00:00Z'), 'test-yonetici']);
  await ay.fill('2027-12');
  assert.equal(await acilis.inputValue(), '');
  assert.equal(await durum.textContent(), 'Kapalı');
  await ay.fill('2028-01');
  assert.equal(await acilis.inputValue(), '2027-12-15T00:05');
  assert.equal(await kapanis.inputValue(), '2027-12-25T18:30');
  p.once('dialog', d => d.dismiss());
  await kapat.click();
  assert.equal(await durum.textContent(), 'Açık');
  p.once('dialog', d => d.accept());
  await kapat.click();
  assert.equal(await durum.textContent(), 'Kapalı');
  assert.ok(await kapat.isDisabled());
  assert.equal(await kapanis.inputValue(), '');
  assert.deepEqual(await p.evaluate(() => defterTest.yazmalar), [['set', '2028-01'], ['delete', '2028-01']]);
  assert.deepEqual(await p.evaluate(() => defterTest.okumalar.at(-1)), ['2028-01', 'server']);
  assert.deepEqual(istekler, []);
});

portalTest('Yönetici kapalı defterde kayıtları görür, düzeltir ve onay vererek siler', async t => {
  const {p} = await sayfa(t, '/index.html');
  await p.clock.setFixedTime(new Date('2027-12-01T10:00:00Z'));
  await p.evaluate(() => {
    const yil = 2027, ay = 12, uid = 'ornek-yonetici';
    const an = Date.parse('2027-11-15T12:00:00Z');
    const baslangic = {toMillis: () => an}, bitis = {toMillis: () => an + 3600000};
    auth = {currentUser: {uid, isAnonymous:false}};
    db = {collection: () => ({doc: () => ({get:async () => ({exists:true,
      data:() => ({yil,ay,baslangic,bitis})})})})};
    document.getElementById('inp-yil').value = String(yil);
    document.getElementById('inp-ay').value = String(ay);
    getYilAy = () => ({yil,ay});
    {
      veriYuklendi = true;
      aktifDonem = {yil,ay};
      personelListesi = [{id:1,ad:'Ada Örnek',mazeretler:[5],sicil:'007',yillikIzinler:[]}];
      const kayit = {ad:'Ada Örnek',yil,ay,tur:'mazeret',gunler:[5],durum:'onaylandi',
        referans:'TEST55', otomatik:true, id:'a'.repeat(32), not:'<b>Örnek</b>'};
      const hareket = {ad:kayit.ad,yil,ay,kaynak:'personel',eylem:'ekle',sonraki:kayit,zaman:baslangic};
      portalIzleme = {yil,ay,uid,kayitlar:[kayit],hareketler:[hareket],kapandi:true,gecmis:[]};
      portalIzleri = [{pid:1,ref:kayit.referans,gunler:[5]}];
      _donemBulutRevizyonlari.set(getStorageKey(uid,yil,ay), 1);
      kaydet = () => {};
      window.islemler = [];
      authFetch = async (url, opts) => {
        const veri = JSON.parse(opts.body);
        window.islemler.push([url,veri]);
        const yeni = veri.sil ? null : {...kayit,gunler:veri.gunler,referans:'TEST66',id:'b'.repeat(32)};
        portalIzleme.hareketler.push({...hareket,eylem:veri.sil ? 'sil' : 'duzelt',kaynak:'yonetici',
          onceki:portalIzleme.kayitlar[0],sonraki:yeni});
        portalIzleme.kayitlar = yeni ? [yeni] : [];
        return {ok:true,json:async()=>({ok:true,silindi:veri.sil,durum:'onaylandi'})};
      };
      portalModalCiz(yil,ay);
    }
  });
  assert.equal(await p.textContent('#portal-durum'), 'Kapalı');
  assert.match(await p.textContent('#portal-risk'), /Defter kapandı/);
  await p.click('#portal-aktif-baslik');
  assert.match(await p.textContent('#portal-aktif'), /Ada Örnek/);
  assert.equal(await p.locator('#portal-aktif b').count(), 0);
  await p.fill('#portal-arsiv-ara','kayıtsız');
  assert.equal(await p.locator('#portal-aktif button').count(), 0);
  await p.fill('#portal-arsiv-ara','ada ornek');
  await p.click('#portal-aktif [data-duzenle]');
  assert.equal(await p.inputValue('#portal-duzelt-gunler'), '5');
  await p.fill('#portal-duzelt-gunler', '32');
  p.once('dialog', d => d.accept());
  await p.click('#portal-duzelt-kaydet');
  assert.equal(await p.evaluate(() => islemler.length), 0);
  await p.fill('#portal-duzelt-gunler', '8,6,8');
  p.once('dialog', d => d.accept());
  await p.click('#portal-duzelt-kaydet');
  assert.deepEqual(await p.evaluate(() => personelListesi[0].mazeretler), [6,8]);
  assert.match(await p.textContent('#portal-gecmis-liste'), /Yönetici/);
  await gorunum(p,'yonetici-arsiv',390,'#portal-modal');
  p.once('dialog', d => d.dismiss());
  await p.click('#portal-aktif [data-sil]');
  assert.equal(await p.evaluate(() => islemler.length), 1);
  p.once('dialog', d => d.accept());
  await p.click('#portal-aktif [data-sil]');
  const islemler = await p.evaluate(() => window.islemler);
  assert.match(islemler[0][0], /mazeret_bildir$/);
  assert.deepEqual(islemler[0][1], {yil:2027,ay:12,gunler:[6,8],tur:'mazeret',yoneticiId:'a'.repeat(32),
    sil:false,duzeltme:{tur:'mazeret',gunler:[5],referans:'TEST55',durum:'onaylandi'}});
  assert.equal(islemler[1][1].duzeltme.referans, 'TEST66');
  assert.ok(islemler[1][1].sil);
  assert.deepEqual(await p.evaluate(() => personelListesi[0].mazeretler), []);
  assert.equal(await p.locator('#portal-aktif button').count(), 0);
});

portalTest('Mazeret defteri doğrulanamayan tarihlerde yazmayı kapatır ve yenilemeyle planlanan takvimi gösterir', async t => {
  const {p} = await sayfa(t, '/index.html');
  await p.clock.setFixedTime(new Date('2027-12-15T10:00:00Z'));
  await p.evaluate(() => {
    auth = {currentUser: {uid: 'test-yonetici', isAnonymous: false}};
    const veri = {
      yil: 2028, ay: 2,
      baslangic: {toMillis: () => Date.parse('2028-01-03T07:00:00Z')},
      bitis: {toMillis: () => Date.parse('2028-01-21T17:00:00Z')}
    };
    let deneme = 0;
    db = {collection: () => ({doc: () => ({get: async () => {
      deneme++;
      if (deneme === 1) throw Object.assign(new Error(), {code: 'permission-denied'});
      return {exists: true, data: () => veri, metadata: {fromCache: deneme === 2}};
    }})})};
    portalModalCiz(2028, 2);
  });
  assert.match(await p.textContent('#portal-donem-mesaj'), /Yönetici yetkisi/);
  assert.ok(await p.isDisabled('#portal-baslangic'));
  await p.click('#portal-donem-yenile');
  assert.match(await p.textContent('#portal-donem-mesaj'), /doğrulanamadı/);
  assert.ok(await p.isDisabled('#portal-donem-kaydet'));
  assert.ok(await p.isDisabled('#portal-donem-kapat'));
  await p.click('#portal-donem-yenile');
  assert.equal(await p.textContent('#portal-durum'), 'Planlandı');
  assert.equal(await p.inputValue('#portal-baslangic'), '2028-01-03T10:00');
  assert.ok(await p.isEnabled('#portal-bitis'));
});
