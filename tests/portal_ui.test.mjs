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
  ok: true, token: 'test-oturumu', ad: 'Deniz Örnek', turlar: ['mazeret', 'yillik', 'rapor'],
  aylar: [{yil: 2027, ay: 12}, {yil: 2028, ay: 1}, {yil: 2028, ay: 2}]
};
const origin = 'https://portal.test';
const files = ['/index.html', '/mazeret.html', '/mazeret.css', '/mazeret.js', '/mazeret-takvim.svg'];
const csp = JSON.parse(readFileSync('firebase.json')).hosting.headers[0].headers.find(h => h.key === 'Content-Security-Policy').value;

async function sayfa(t, url = '/mazeret.html', yanitlar = []) {
  tarayici ??= await chromium.launch({executablePath, headless: true});
  const p = await tarayici.newPage({viewport: {width: 390, height: 844}, locale: 'tr-TR'});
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
    if (u.pathname === '/kadro_dogrula') return route.fulfill({json: oturum});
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
  await p.check('[value="rapor"]');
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
