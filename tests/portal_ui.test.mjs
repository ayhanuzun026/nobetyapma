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

const oturum = {
  ok: true, token: 'test-oturumu', ad: 'Deniz Örnek', turlar: ['mazeret', 'yillik'],
  aylar: [{yil: 2027, ay: 12}, {yil: 2028, ay: 1}, {yil: 2028, ay: 2}]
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
      return yanit === 'kesinti' ? route.abort() : route.fulfill(yanit || {json: {ok: true, referans: 'P4RT8L'}});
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
  await p.click('#takvim-kayitlar summary');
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
  await p.click('#takvim-kayitlar summary');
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
  await p.click('#takvim-kayitlar summary');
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
    ...k, referans: 'KAYIT' + i, tekrar: i === 1, durum: i === 1 ? 'onaylandi' : 'bekliyor'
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
  await gorunum(p, 'toplu-kontrol', 390);
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-basari');
  assert.deepEqual(istekler.slice(1), [['/mazeret_bildir', {token: oturum.token, bildirimler}]]);
  assert.match(await p.textContent('#basari-metni'), /2 yeni bildirim · 1 önceden kayıtlı/);
  assert.deepEqual(await p.locator('#toplu-referans article div').allTextContents(), yanit.map(y => y.referans));
  await gorunum(p, 'toplu-kodlar', 390);
  await p.click('#btn-yeni');
  assert.ok(await p.isDisabled('#btn-incele'));
  assert.equal(await p.locator('#bildirim-listesi article').count(), 0);
  assert.ok(await p.isEnabled('[data-gun="7"]'));
  assert.equal(await p.getAttribute('[data-gun="7"]', 'data-durum'), 'bekliyor');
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
  assert.ok(await p.isVisible('#donem-uyari'));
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
  const {p} = await sayfa(t, '/mazeret.html', [{json: {ok: true, tekrar: true, referans: 'AYNI55'}}]);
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
