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
const sifre = '001234!ö';
const girisVerisi = {islem: 'giris', telefon: '5550000001', sifre};
const oturum = {
  ok: true, token: 'test-oturumu', ad: 'Deniz Örnek', turlar: ['mazeret', 'yillik', 'nobetizni'],
  sunucuZamani: simdi, oturumBitis: simdi + 1800000, epostaDurumu: 'yok', hatirlandi: false, tercihler: [],
  aylar: [{yil: 2027, ay: 12}, {yil: 2028, ay: 1}, {yil: 2028, ay: 2}].map(a => ({...a, ...sure}))
};
const origin = 'https://portal.test';
const files = ['/index.html', '/mazeret.html', '/mazeret.css', '/mazeret.js', '/mazeret-takvim.svg',
  '/calisma-arayuz.js', '/calisma-plan.js', '/calisma-sablon.js', '/vendor/jszip.min.js', '/calisma.css'];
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
    if (u.pathname === '/kadro_dogrula') {
      if (Array.isArray(kimlik)) return route.fulfill(kimlik.shift() || {status:500});
      if (req.postDataJSON().islem === 'cikis') return route.fulfill({json: {ok:true,hatirlandi:false}});
      return route.fulfill({json: kimlik});
    }
    if (u.pathname === '/mesai_tercihi') {
      const {yil, ay, tercih} = req.postDataJSON();
      return route.fulfill(yanitlar.shift() || {json:{ok:true,yil,ay,tercih}});
    }
    if (u.pathname === '/mazeret_bildir') {
      const yanit = yanitlar.shift();
      if (yanit) return yanit === 'kesinti' ? route.abort() : route.fulfill(yanit);
      const {yil, ay, gunler, tur} = req.postDataJSON();
      return route.fulfill({json: {ok: true, yil, ay, gunler, tur, durum: 'onaylandi',
        otomatik: true, tekrar: false, referans: 'P4RT8L'}});
    }
    return route.abort();
  });
  await p.goto(origin + url);
  return {p, istekler};
}

async function giris(p, tel = '+90 (555) 000 00 01') {
  // Çıkış isteği tamamlanana kadar giriş formu görünür ama etkileşime kapalıdır.
  await p.waitForSelector('#kart-kimlik:not([inert])');
  await p.fill('#inp-telefon', tel);
  await p.fill('#inp-sifre', sifre);
  await p.press('#inp-sifre', 'Enter');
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

portalTest('Defterde önce takvim ve bildirim, sonra mesai tercihi ve kurtarma e-postası yer alır', async t => {
  const {p, istekler} = await sayfa(t);
  assert.equal(await p.locator('#kart-kimlik #inp-eposta:not([required])').count(), 1);
  await giris(p);
  const sira = ['tur-secici', 'gun-izgara', 'liste-alani', 'btn-incele', 'mesai-form', 'eposta-panel'];
  assert.deepEqual(await p.locator('#kart-gun').evaluate((kart, ids) =>
    [...kart.querySelectorAll(ids.map(id => '#' + id).join(','))].map(e => e.id), sira), sira);
  assert.ok(await p.isVisible('#liste-alani #btn-incele'));
  assert.ok(await p.isVisible('#mesai-form [name=tercih][value=mesai]'));
  assert.ok(await p.isVisible('details#eposta-panel:not([open]) summary'));
  await p.click('#gun-izgara [data-gun="12"]');
  await p.click('#btn-listeye-ekle');
  await p.click('#eposta-panel summary');
  assert.ok(await p.isVisible('#eposta-panel #hesap-eposta'));
  await p.click('#eposta-form button');
  assert.ok(await p.isVisible('#eposta-panel #uyari'));
  assert.equal(await p.getAttribute('#hesap-eposta','aria-describedby'), 'uyari');
  await p.fill('#hesap-eposta', 'ornek@example.org');
  assert.ok(await p.isHidden('#uyari'));
  for (const w of [320, 390, 1280]) {
    await gorunum(p, 'defter-sirasi', w);
    const konum = await p.evaluate(ids => ids.map(id => {
      const e = document.getElementById(id);
      const {x,right,top,bottom} = e.getBoundingClientRect();
      return {id,x,right,top,bottom,tasma:e.scrollWidth-e.clientWidth};
    }), sira);
    for (const alan of konum) {
      assert.ok(alan.x >= 0 && alan.right <= w + 1 && alan.tasma <= 1, w + ' px · ' + alan.id);
    }
    const [tur,takvim,liste,incele,mesai,eposta] = konum;
    if (w < 720) assert.ok(tur.bottom <= takvim.top);
    assert.ok(Math.max(takvim.bottom, tur.bottom) <= liste.top);
    assert.ok(incele.bottom <= mesai.top && mesai.bottom <= eposta.top);
  }
  await p.click('#btn-incele');
  assert.ok(await p.isVisible('#kart-kontrol'));
  assert.equal(await p.textContent('#ozet-gun'), '12');
  assert.equal(istekler.length, 1);
});

portalTest('MZ, Yİ ve Nİ takvimde, tür seçiminde ve açıklamada ayrı renklerle gösterilir', async t => {
  const turler = [
    {tur:'mazeret', kod:'MZ', ad:'Mazeret'},
    {tur:'yillik', kod:'Yİ', ad:'Yıllık izin'},
    {tur:'nobetizni', kod:'Nİ', ad:'Nöbet izni'}
  ];
  const bildirimler = turler.map(({tur},i) => ({
    yil:2027, ay:12, tur, gunler:[6+i], referans:'RENK0'+i, durum:'onaylandi', otomatik:true
  }));
  const {p,istekler} = await sayfa(t, '/mazeret.html', [], {...oturum,bildirimler});
  await giris(p);
  const gun = n => p.locator('#gun-izgara .gun[data-gun="' + n + '"]');
  const renk = e => {
    const s = getComputedStyle(e);
    return [s.backgroundColor, s.color, s.borderColor, s.boxShadow, s.accentColor].join('|');
  };
  for (const [i,{tur,kod,ad}] of turler.entries()) {
    assert.equal(await gun(6+i).getAttribute('data-tur'), tur);
    assert.equal(await gun(6+i).locator('small').innerText(), kod);
    const secenek = p.locator('#tur-secici label[data-tur="' + tur + '"]');
    const aciklama = p.locator('#takvim-anahtar span[data-tur="' + tur + '"]');
    assert.equal(await secenek.locator('input').getAttribute('value'), tur);
    assert.ok((await secenek.innerText()).includes(ad));
    assert.ok((await aciklama.innerText()).includes(kod));
    assert.ok((await aciklama.innerText()).includes(ad));
  }
  for (const colorScheme of ['light', 'dark']) {
    await p.emulateMedia({colorScheme});
    for (const secici of ['#gun-izgara .gun[data-durum=onaylandi]', '#tur-secici label[data-tur]', '#takvim-anahtar span[data-tur]']) {
      const renkler = await Promise.all((await p.locator(secici).all()).map(e => e.evaluate(renk)));
      assert.equal(new Set(renkler).size, 3, colorScheme + ' · ' + secici);
    }
  }
  const secili = gun(12), renkler = new Set();
  await secili.click();
  for (const {tur,kod,ad} of turler) {
    await p.check('#tur-secici [value="' + tur + '"]');
    assert.equal(await secili.getAttribute('data-tur'), tur);
    assert.equal(await secili.locator('small').innerText(), kod);
    assert.ok((await secili.getAttribute('aria-label')).includes(ad));
    renkler.add(await secili.evaluate(renk));
  }
  assert.equal(renkler.size, 3);
  await p.click('#btn-listeye-ekle');
  assert.equal(await secili.getAttribute('data-tur'), 'nobetizni');
  assert.equal(await secili.getAttribute('data-durum'), 'listede');
  await p.click('#bildirim-listesi button:has-text("Kaldır")');
  assert.ok(!(await secili.getAttribute('data-tur')));
  assert.equal(istekler.length, 1);
});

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
    assert.equal(await p.inputValue('#inp-sifre'), '');
    await p.click('#btn-cikis');
    await p.waitForSelector('#kart-kimlik:not([inert])');
  }
  assert.deepEqual(istekler, bicimler.flatMap(() =>
    [['/kadro_dogrula', girisVerisi], ['/kadro_dogrula', {islem:'cikis'}]]));
});

const ilkYanit = {json:{ok:true,kurulumToken:'ornek-kurulum'}};
async function ilkGiris(p) {
  await p.fill('#inp-telefon',girisVerisi.telefon);
  await p.fill('#inp-sifre','000123');
  await p.click('#btn-giris');
  await p.waitForSelector('#inp-sifre-tekrar');
}

async function yeniSifreGir(p, kod = '00123456') {
  if (await p.isVisible('#inp-kod')) await p.fill('#inp-kod', kod);
  await p.fill('#inp-sifre', sifre);
  await p.fill('#inp-sifre-tekrar', sifre);
}

portalTest('İlk girişte telefon ve T.C. son altı yeterlidir, şifre zorunlu ve e-posta isteğe bağlıdır', async t => {
  const {p, istekler} = await sayfa(t,'/mazeret.html',[],[ilkYanit,{json:oturum}]);
  await p.fill('#inp-telefon', girisVerisi.telefon);
  assert.match(await p.textContent('#sifre-etiket'),/ilk girişte T.C. son 6 hane/);
  for (const deger of ['00123', '1234567', 'x'.repeat(129)]) {
    await p.fill('#inp-sifre', deger);
    await p.click('#btn-giris');
    assert.match(await p.textContent('#uyari'), /8 ile 128/);
  }
  await p.click('#btn-goster');
  await ilkGiris(p);
  assert.ok(await p.isHidden('#inp-telefon'));
  assert.ok(await p.isHidden('#inp-kod'));
  assert.ok(await p.isHidden('#kart-gun'));
  assert.equal(await p.inputValue('#inp-sifre'), '');
  assert.equal(await p.getAttribute('#inp-sifre','type'), 'password');
  for (const w of [320,390,1280]) await gorunum(p,'aktivasyon',w);
  for (const deger of ['123456', '1234567']) {
    await p.fill('#inp-sifre', deger);
    await p.click('#btn-giris');
    assert.match(await p.textContent('#uyari'), /8 ile 128/);
  }
  await p.fill('#inp-sifre',sifre);
  await p.fill('#inp-sifre-tekrar', 'uyuşmayan şifre');
  await p.click('#btn-giris');
  assert.match(await p.textContent('#uyari'), /eşleşmiyor/);
  assert.equal(istekler.length,1);
  await p.fill('#inp-sifre-tekrar',sifre);
  await p.click('#btn-giris');
  await p.waitForSelector('#kart-gun');
  assert.deepEqual(istekler,[
    ['/kadro_dogrula', {islem:'ilkGiris',telefon:girisVerisi.telefon,tcSon6:'000123'}],
    ['/kadro_dogrula', {islem:'aktivasyon',kurulumToken:'ornek-kurulum',yeniSifre:sifre}]
  ]);
  assert.ok(await p.locator('#kart-kimlik input').evaluateAll(inputs => inputs.every(i => i.type === 'checkbox' ? !i.checked : !i.value)));
  assert.equal(await p.textContent('#eposta-durum'), 'Ekle');
});

portalTest('Gönderici kapalıyken ilk kurulum adres istemez, bekleyen kod yerine yöneticiye yönlendirir', async t => {
  const {p,istekler} = await sayfa(t,'/mazeret.html',[],[
    {json:{...ilkYanit.json,postaHazir:false}},
    {json:{...oturum,postaHazir:false,epostaDurumu:'bekliyor'}}
  ]);
  await ilkGiris(p);
  assert.ok(await p.isHidden('#inp-eposta'));
  await p.evaluate(()=>{ document.getElementById('inp-eposta').value='deniz@example.org'; });
  await yeniSifreGir(p);
  await p.click('#btn-giris');
  await p.waitForSelector('#kart-gun');
  assert.ok(!Object.hasOwn(istekler[1][1],'eposta'));
  assert.ok(await p.isEnabled('[data-gun="12"]'));
  assert.equal(await p.textContent('#eposta-durum'),'Kapalı');
  assert.match(await p.textContent('#eposta-ipucu'),/yöneticinizden/);
  await p.click('#eposta-panel summary');
  assert.match(await p.textContent('#eposta-sonuc'),/doğrulama kodu gönderilemiyor/);
  assert.equal(await p.locator('#eposta-panel input:visible, #eposta-panel button:visible').count(),0);
  await gorunum(p,'eposta-kapali',320);
  await p.evaluate(()=>document.getElementById('eposta-form').requestSubmit());
  assert.equal(istekler.length,2);
});

portalTest('İlk giriş doğrulaması beş dakika sonra sona erer ve yarım kalan kurulum temizlenir', async t => {
  const {p,istekler} = await sayfa(t,'/mazeret.html',[],[ilkYanit]);
  await p.clock.install();
  await ilkGiris(p);
  await yeniSifreGir(p);
  await p.fill('#inp-eposta','deniz@example.org');
  await p.clock.fastForward(300001);
  assert.ok(await p.isVisible('#inp-telefon'));
  assert.match(await p.textContent('#kimlik-sonuc'),/doğrulaması sona erdi/);
  assert.ok(await p.isHidden('#inp-sifre-tekrar'));
  assert.equal(await p.inputValue('#inp-sifre'),'');
  assert.equal(await p.inputValue('#inp-eposta'),'');
  assert.equal(await p.evaluate(()=>localStorage.length + sessionStorage.length),0);
  assert.equal(istekler.length,1);
});

portalTest('İlk girişte e-posta doğrulaması başarısız olsa da takvim açıktır, kod yeniden istenebilir', async t => {
  const {p, istekler} = await sayfa(t, '/mazeret.html', [], [
    ilkYanit,
    {json: {...oturum, epostaDurumu:'bekliyor',epostaGonderildi:false}},
    {json: {ok:true, epostaDurumu:'bekliyor',epostaGonderildi:true}},
    {status:403, json: {error:'Kod geçersiz.'}},
    {json: {ok:true, epostaDurumu:'dogrulandi'}}
  ]);
  const eposta = 'deniz@example.org';
  await ilkGiris(p);
  await yeniSifreGir(p);
  await p.fill('#inp-eposta','eksik');
  await p.click('#btn-giris');
  assert.equal(istekler.length,1);
  await p.fill('#inp-eposta',eposta);
  await p.click('#btn-giris');
  await p.waitForSelector('#kart-gun');
  assert.equal(istekler[1][1].eposta,eposta);
  assert.match(await p.textContent('#eposta-sonuc'), /gönderilemedi/);
  assert.ok(await p.isHidden('#eposta-kod'));
  await p.fill('#hesap-eposta', eposta);
  await p.fill('#hesap-sifre', sifre);
  await p.click('#eposta-form button');
  await p.waitForSelector('#eposta-kod');
  assert.deepEqual(istekler[2][1],{islem:'eposta',token:oturum.token,sifre,eposta});
  await p.click('#btn-eposta-tekrar');
  assert.ok(await p.isVisible('#hesap-eposta'));
  await p.click('#btn-eposta-koda-don');
  assert.equal(await p.inputValue('#hesap-sifre'),'');
  await p.fill('#eposta-kod','12345678');
  await p.click('#eposta-dogrula [type=submit]');
  await p.waitForSelector('#uyari');
  assert.match(await p.textContent('#uyari'),/geçersiz/);
  assert.equal(await p.inputValue('#eposta-kod'),'');
  await p.fill('#eposta-kod','01234567');
  await p.click('#eposta-dogrula [type=submit]');
  await p.waitForSelector('#eposta-panel[data-durum=dogrulandi]');
  assert.deepEqual(istekler[4][1],{islem:'epostaDogrula',token:oturum.token,kod:'01234567'});
  assert.ok(await p.isHidden('#eposta-kod'));
  assert.ok(await p.locator('#eposta-panel input').evaluateAll(inputs => inputs.every(i => !i.value)));
});

portalTest('E-posta giriş sonrasında eklenir ve oturum bittiğinde takvimle birlikte temizlenir', async t => {
  const {p} = await sayfa(t, '/mazeret.html', [], [
    {json:{...oturum, oturumBitis:simdi+60000}},
    {json:{ok:true, epostaDurumu:'bekliyor',epostaGonderildi:true}}
  ]);
  await p.clock.install();
  await giris(p);
  await p.click('#eposta-panel summary');
  await p.fill('#hesap-eposta', 'deniz@example.org');
  await p.fill('#hesap-sifre',sifre);
  await gorunum(p,'eposta',320);
  await p.click('#eposta-form button');
  await p.fill('#eposta-kod','12345678');
  await p.fill('#inp-not','Özel notum');
  await p.clock.fastForward(61000);
  assert.ok(await p.isVisible('#kart-kimlik'));
  assert.match(await p.textContent('#uyari'),/Oturumunuz sona erdi/);
  assert.doesNotMatch(await p.textContent('body'), /Deniz Örnek|Özel notum|deniz@example/);
  assert.equal(await p.inputValue('#eposta-kod'),'');
  assert.equal(await p.inputValue('#inp-not'),'');
  assert.equal(await p.locator('.gun').count(),0);
});

portalTest('Şifremi unuttum tek tip yanıt gösterir, sıfırlama yeni giriş gerektirir', async t => {
  const {p, istekler} = await sayfa(t, '/mazeret.html', [], [{json:{ok:true}},{json:{ok:true}},{json:oturum}]);
  await p.fill('#inp-telefon',girisVerisi.telefon);
  await p.click('#btn-unuttum');
  await p.click('#btn-giris');
  await p.waitForSelector('#inp-kod');
  assert.deepEqual(istekler[0][1],{islem:'unuttum',telefon:girisVerisi.telefon});
  assert.match(await p.textContent('#kimlik-sonuc'), /e-postanız varsa/);
  await yeniSifreGir(p);
  await p.click('#btn-giris');
  await p.waitForSelector('#btn-unuttum');
  assert.deepEqual(istekler[1][1],{islem:'sifirla',telefon:girisVerisi.telefon,kod:'00123456',yeniSifre:sifre});
  assert.ok(await p.isHidden('#kart-gun'));
  assert.ok(await p.locator('#kart-kimlik input').evaluateAll(inputs => inputs.every(i => i.type === 'checkbox' ? !i.checked : !i.value)));
  assert.match(await p.textContent('#kimlik-sonuc'), /yenilendi/);
  await giris(p);
  assert.deepEqual(istekler[2][1],girisVerisi);
});

portalTest('E-posta bağlantısı doğrudan kod ekranını açar, posta servisi kapalıyken yönetici kodu kullanılabilir', async t => {
  const {p,istekler} = await sayfa(t,'/mazeret.html?hesap=sifirla',[],[
    {status:503,json:{error:'E-posta hizmeti yapılandırılmamış. Yönetici kodu kullanın.'}},
    {json:{ok:true}}
  ]);
  assert.ok(await p.isVisible('#inp-kod'));
  await gorunum(p,'sifre-yenile',320);
  await p.fill('#inp-telefon',girisVerisi.telefon);
  await p.click('#btn-kod-iste');
  await p.click('#btn-giris');
  await p.waitForSelector('#uyari');
  assert.match(await p.textContent('#uyari'),/Yönetici kodu/);
  await p.click('#btn-kodum-var');
  assert.match(await p.locator('#kart-kimlik .bilgi:visible').textContent(),/e-posta bağlantınız kaldırılır/);
  await yeniSifreGir(p);
  await p.click('#btn-giris');
  await p.waitForSelector('#btn-unuttum');
  assert.deepEqual(istekler[1][1],{islem:'sifirla',telefon:girisVerisi.telefon,kod:'00123456',yeniSifre:sifre});
});

portalTest('Cihaz hatırlama isteğe bağlıdır, Bitir hatırlamayı korur, Çıkış yap cihazı unutur', async t => {
  const hatirlanan = {...oturum, hatirlandi:true, tercihler:[{yil:2028,ay:1,tercih:'izin'}]};
  const {p,istekler} = await sayfa(t,'/mazeret.html',[],[
    {json:hatirlanan,headers:{'Set-Cookie':'__session=ornek; Secure; HttpOnly; Path=/; SameSite=Strict'}},
    {json:hatirlanan},
    {json:{ok:true,hatirlandi:false},headers:{'Set-Cookie':'__session=; Secure; HttpOnly; Path=/; Max-Age=0'}}
  ]);
  const basliklar = [];
  p.on('request', req => {
    if (req.method() === 'POST' && ['cikis','hatirla'].includes(req.postDataJSON().islem)) {
      basliklar.push(req.headers()['x-portal-istek']);
    }
  });
  assert.ok(!(await p.isChecked('#inp-hatirla')));
  await p.check('#inp-hatirla');
  await giris(p);
  assert.deepEqual(istekler[0][1],{...girisVerisi,hatirla:true});
  assert.deepEqual(await p.evaluate(() => [Object.values(localStorage),sessionStorage.length,document.cookie]),[['1'],0,'']);
  await p.click('[data-gun="5"]');
  await p.click('#btn-incele');
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-basari');
  assert.ok(await p.isVisible('#btn-cikis'));
  assert.ok(await p.isVisible('#bitir-ipucu'));
  await p.click('#btn-bitir');
  assert.ok(await p.isVisible('#btn-hatirla'));
  assert.ok(await p.isVisible('#btn-cikis'));
  await p.goto(origin + '/mazeret.html?hesap=sifirla');
  assert.ok(await p.isVisible('#inp-kod'));
  assert.equal(istekler.length,2);
  await p.goto(origin + '/mazeret.html?donem=2028-01');
  await p.waitForSelector('#kart-gun');
  assert.equal(await p.textContent('#ay-adi'),'Ocak 2028');
  assert.ok(await p.isChecked('[name=tercih][value=izin]'));
  assert.deepEqual(istekler[2][1],{islem:'hatirla'});
  await p.click('#btn-cikis');
  await p.waitForSelector('#kart-kimlik:not([inert])');
  assert.deepEqual(istekler[3][1],{islem:'cikis'});
  assert.deepEqual(basliklar,['1','1']);
  assert.equal(await p.evaluate(()=>localStorage.length),0);
  await p.reload();
  assert.ok(await p.isVisible('#btn-giris'));
  assert.equal(istekler.length,4);
});

portalTest('Etkinleştirmede hatırlama seçilir, kısa oturum bitince korunur ve geçersiz cihazda kaldırılır', async t => {
  const {p,istekler} = await sayfa(t,'/mazeret.html',[],[
    ilkYanit,
    {json:{...oturum,hatirlandi:true,oturumBitis:simdi+60000}},
    {status:401,json:{error:'Yeniden giriş yapın.'}}
  ]);
  await p.clock.install();
  await p.check('#inp-hatirla');
  await ilkGiris(p);
  assert.ok(await p.isChecked('#inp-hatirla'));
  await yeniSifreGir(p);
  await p.click('#btn-giris');
  await p.waitForSelector('#kart-gun');
  assert.equal(istekler[1][1].hatirla,true);
  await p.clock.fastForward(61000);
  assert.ok(await p.isVisible('#btn-hatirla'));
  assert.deepEqual(await p.evaluate(()=>Object.values(localStorage)),['1']);
  await p.click('#btn-hatirla');
  await p.waitForSelector('#kimlik-sonuc');
  assert.match(await p.textContent('#kimlik-sonuc'),/otomatik giriş sona erdi/);
  assert.equal(await p.evaluate(()=>localStorage.length),0);
  assert.ok(await p.isHidden('#btn-hatirla'));
});

portalTest('Mesai tercihi gün gerektirmez, her ayda ayrı kaydedilir ve tercihim yok ile kaldırılır', async t => {
  const {p,istekler} = await sayfa(t,'/mazeret.html',[],{...oturum,tercihler:[
    {yil:2028,ay:1,tercih:'mesai'},{yil:2027,ay:11,tercih:'izin'}
  ]});
  const secim = p.locator('#mesai-tercih input:checked');
  await giris(p);
  assert.equal(await secim.inputValue(),'');
  assert.ok(await p.isDisabled('#btn-mesai'));
  await p.check('[name=tercih][value=izin]');
  assert.ok(await p.isDisabled('#btn-incele'));
  for (const w of [320,390,1280]) await gorunum(p,'mesai',w);
  await p.click('#btn-mesai');
  await p.waitForSelector('#kart-gun:not([inert])');
  assert.match(await p.textContent('#mesai-sonuc'), /kaydedildi/);
  await p.click('[data-gun="12"]');
  await p.fill('#inp-not','Taslak notum');
  await p.click('#ay-secici button:has-text("Ocak")');
  assert.equal(await secim.inputValue(),'mesai');
  await p.check('[name=tercih][value=""]');
  await p.click('#btn-mesai');
  await p.waitForSelector('#kart-gun:not([inert])');
  assert.match(await p.textContent('#mesai-sonuc'), /kaldırıldı/);
  await p.click('#ay-secici button:has-text("Aralık")');
  assert.equal(await secim.inputValue(),'izin');
  await p.check('[name=tercih][value=mesai]');
  assert.equal(await secim.count(),1);
  await p.click('#btn-mesai');
  await p.waitForSelector('#kart-gun:not([inert])');
  assert.equal(await p.inputValue('#inp-not'),'Taslak notum');
  assert.equal(await p.textContent('#secim-gunler'),'12');
  await p.selectOption('#gecmis-ay','2027-11');
  assert.equal(await secim.inputValue(),'izin');
  assert.equal(await p.locator('#mesai-tercih input:enabled').count(),0);
  assert.ok(await p.isHidden('#btn-mesai'));
  assert.deepEqual(istekler.slice(1),[
    ['/mesai_tercihi',{token:oturum.token,yil:2027,ay:12,tercih:'izin'}],
    ['/mesai_tercihi',{token:oturum.token,yil:2028,ay:1,tercih:''}],
    ['/mesai_tercihi',{token:oturum.token,yil:2027,ay:12,tercih:'mesai'}]
  ]);
});

portalTest('Eksik mesai verisi, farklı yanıt ve kapanan defter önceki tercihi korur', async t => {
  const {p,istekler} = await sayfa(t,'/mazeret.html',[
    {json:{ok:true,yil:2028,ay:1,tercih:'mesai'}},
    {status:409,json:{kod:'DONEM_KAPALI',donem:'2027-12'}}
  ],[{json:{...oturum,tercihlerEksik:true}},{json:{ok:true}},{json:{...oturum,tercihler:[{yil:2027,ay:12,tercih:'izin'}]}}]);
  await giris(p);
  assert.equal(await p.locator('#mesai-tercih input:enabled').count(),0);
  assert.match(await p.textContent('#mesai-sonuc'),/yüklenemedi/);
  assert.ok(await p.isEnabled('[data-gun="1"]'));
  await p.click('#btn-cikis');
  await giris(p);
  await p.check('[name=tercih][value=mesai]');
  await p.click('#btn-mesai');
  await p.waitForSelector('#uyari');
  assert.match(await p.textContent('#uyari'),/doğrulanamadı/);
  assert.ok(await p.isVisible('#mesai-form #uyari'));
  assert.ok(await p.isEnabled('#btn-mesai'));
  await p.click('#btn-mesai');
  await p.waitForSelector('#defter-yonlendirme');
  assert.equal(await p.locator('#mesai-tercih input:enabled').count(),0);
  assert.ok(await p.isChecked('[name=tercih][value=izin]'));
  assert.equal(istekler.length,5);
});

portalTest('Personel formu dönem bağlantısını açar, farklı ayların taslaklarını ayırır ve sadece onaylanan günleri gönderir', async t => {
  const {p, istekler} = await sayfa(t, '/mazeret.html?donem=2028-02');
  for (const w of [1280, 320, 390]) await gorunum(p, 'giris', w);
  await p.click('#btn-yardim');
  await p.keyboard.press('Escape');
  await p.click('#btn-giris');
  assert.equal(istekler.length, 0);
  await giris(p);
  assert.deepEqual(istekler, [['/kadro_dogrula', girisVerisi]]);
  assert.equal(await p.inputValue('#inp-sifre'), '');
  assert.equal(await p.textContent('#ay-adi'), 'Şubat 2028');
  assert.deepEqual(await p.locator('#tur-secici input').evaluateAll(inputs => inputs.map(i => i.value)),
    ['mazeret', 'yillik', 'nobetizni']);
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
  assert.ok(await p.evaluate(() => document.querySelector('#btn-incele').disabled));
  await p.click('[data-gun="31"]');
  await p.fill('#inp-not', 'Ocak notu');
  await p.click('#ay-secici button:has-text("Şubat")');
  await p.click('#btn-incele');
  assert.equal(await p.textContent('#ozet-tur'), 'Yıllık izin');
  assert.match(await p.textContent('#kontrol-aciklama'), /nöbet planı için otomatik kabul edilir.*resmî izin/);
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
  assert.match(await p.textContent('#onay-bilgisi'), /Nöbet planı için otomatik kabul edildi.*resmî izin/);
  await gorunum(p, 'makbuz', 390);
  await p.click('#btn-yeni');
  assert.equal(await p.inputValue('#inp-not'), 'Ocak notu');
  assert.equal(await p.textContent('#secim-gunler'), '31');
  await p.click('#btn-temizle');
  await p.fill('#inp-not', '');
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
  assert.match(await gun(8).getAttribute('aria-label'), /Yıllık izin, Kabul edildi/);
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
    ...k, referans: 'KAYIT' + i, tekrar: i === 1, durum: 'onaylandi', otomatik: true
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
  assert.match(await p.textContent('#kontrol-aciklama'), /otomatik kabul edilir.*Yıllık izin bildiriminiz nöbet planı için otomatik kabul edilir/);
  await gorunum(p, 'toplu-kontrol', 390);
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-basari');
  assert.deepEqual(istekler.slice(1), [['/mazeret_bildir', {token: oturum.token, bildirimler}]]);
  assert.match(await p.textContent('#basari-metni'), /2 yeni bildirim · 1 önceden kayıtlı/);
  assert.deepEqual(await p.locator('#toplu-referans article div').allTextContents(), yanit.map(y => y.referans));
  assert.match(await p.textContent('#toplu-referans'), /Otomatik kabul edildi.*Önceden kayıtlı · Nöbet planı için otomatik kabul edildi/);
  assert.match(await p.textContent('#onay-bilgisi'), /resmî izin/);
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

portalTest('Eksik kimlik bilgisi gönderilmez ve hız sınırında seçimler düzenlenebilir', async t => {
  const {p, istekler} = await sayfa(t, '/mazeret.html', [
    {status: 429, json: {error: 'Bildirim sınırına ulaştınız.'}}
  ]);
  await p.fill('#inp-telefon', '5550000001');
  await p.fill('#inp-sifre', '00123');
  await p.click('#btn-giris');
  assert.equal(istekler.length, 0);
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
  for (const id of ['inp-sifre', 'inp-telefon', 'inp-not']) assert.equal(await p.inputValue('#' + id), '');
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
  assert.equal(istekler.length, 3);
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

portalTest('Eski bekleyen izin yanıtı önceki onayı korur, sonraki düzeltme otomatik kabul edilir', async t => {
  const oncekiOnay = {tur: 'mazeret', gunler: [5, 6], referans: 'ESKI56'};
  const eski = {...oncekiOnay, durum: 'onaylandi'};
  const kimlik = {...oturum, bildirimler: [{...eski, yil: 2027, ay: 12}]};
  const duzeltme = {ok: true, yil: 2027, ay: 12, tur: 'yillik', gunler: [6], durum: 'bekliyor', oncekiOnay};
  const {p, istekler} = await sayfa(t, '/mazeret.html', [
    {json: {...duzeltme, referans: 'YENI66'}},
    {json: {ok: true, yil: 2027, ay: 12, tur: 'yillik', gunler: [6], durum: 'onaylandi',
      otomatik: true, referans: 'YENI77'}}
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
  assert.equal(await p.getAttribute('[data-gun="5"]', 'data-durum'), '');
  assert.equal(await p.getAttribute('[data-gun="6"]', 'data-durum'), 'onaylandi');
  assert.match(await p.textContent('#takvim-satirlari'), /YENI77/);
  assert.doesNotMatch(await p.textContent('#takvim-satirlari'), /Geçerli onay/);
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

portalTest('Tarihli nöbet izni Nİ olarak kaydedilir ve aylık mesai tercihinden bağımsızdır', async t => {
  const ay = {yil:2027, ay:12};
  const {p,istekler} = await sayfa(t, '/mazeret.html', [], {
    ...oturum, tercihler:[{...ay,tercih:'mesai'}]
  });
  await giris(p);
  await p.check('[name=tur][value=nobetizni]');
  assert.match(await p.textContent('#tur-bilgisi'), /Aylık mesai tercihiniz değişmez/);
  await p.click('[data-gun="17"]');
  assert.equal(await p.textContent('[data-gun="17"]'), '17Nİ');
  assert.match(await p.textContent('#takvim-anahtar'), /Nİ Nöbet izni/);
  for (const w of [320,390,1280]) await gorunum(p,'nobet-izni',w);
  await p.click('#btn-listeye-ekle');
  await p.click('#btn-incele');
  assert.equal(await p.textContent('#ozet-tur'), 'Nöbet izni');
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-basari');
  assert.match(await p.textContent('#onay-bilgisi'), /Nöbet planı için otomatik kabul edildi/);
  await p.click('#btn-yeni');
  assert.match(await p.getAttribute('[data-gun="17"]','aria-label'), /Nöbet izni, Kabul edildi/);
  assert.ok(await p.isChecked('[name=tercih][value=mesai]'));
  assert.equal(await p.locator('.mazeret-sil').count(),1);
  assert.deepEqual(istekler.slice(1), [['/mazeret_bildir', {...ay,token:oturum.token,tur:'nobetizni',gunler:[17],not:''}]]);
});

portalTest('Geçmişteki MZ kaydı seçilen günde onayla Nİ olarak düzeltilir', async t => {
  const {p, istekler} = await sayfa(t, '/mazeret.html', [], {
    ...oturum,
    bildirimler: [{yil:2027, ay:12, gunler:[15], durum:'onaylandi', tur:'mazeret', referans:'MZ15AA'}]
  });
  await giris(p);
  await p.check('#tur-secici [value="nobetizni"]');
  let diyalogMesaji = '';
  p.on('dialog', async d => { diyalogMesaji = d.message(); await d.accept(); });
  await p.tap('[data-gun="15"]');
  assert.match(diyalogMesaji, /Mazeret.*izni/);
  await p.waitForSelector('[data-gun="15"][data-tur=nobetizni][data-durum=onaylandi]');
  assert.equal(istekler.length,2);
  assert.deepEqual(istekler.at(-1), ['/mazeret_bildir', {
    token:'test-oturumu', yil:2027, ay:12, gunler:[15], tur:'nobetizni',
    duzeltme:{tur:'mazeret', gunler:[15], referans:'MZ15AA', durum:'onaylandi'}
  }]);
});

portalTest('Çok günlük MZ içinde tek günü onayla değiştirirken not, taslak ve diğer günler korunur', async t => {
  const eski = {yil:2027,ay:12,gunler:[14,15,16],tur:'mazeret',durum:'onaylandi',referans:'MZ15AA',not:'Eski not'};
  const {p,istekler} = await sayfa(t, '/mazeret.html', [{json:{
    ok:true,yil:2027,ay:12,gunler:[15],tur:'yillik',durum:'onaylandi',referans:'YI15AB',otomatik:true,
    kalan:{yil:2027,ay:12,gunler:[14,16],tur:'mazeret',durum:'onaylandi',referans:'MZ14AA',otomatik:true}
  }}], {...oturum,bildirimler:[eski]});
  await giris(p);
  await p.check('#tur-secici [value="yillik"]');
  await p.click('[data-gun="7"]');
  await p.fill('#inp-not','Taslağım');
  p.once('dialog',d=>d.dismiss());
  await p.click('[data-gun="15"]');
  assert.equal(istekler.length,1);
  assert.equal(await p.getAttribute('[data-gun="15"]','data-tur'),'mazeret');
  p.once('dialog',d=>d.accept());
  await p.press('[data-gun="15"]','Enter');
  await p.waitForSelector('[data-gun="15"][data-tur=yillik][data-durum=onaylandi]');
  assert.equal(istekler[1][1].tekGun,true);
  assert.equal(await p.locator('[data-tur=mazeret][data-durum=onaylandi].gun').count(),2);
  assert.equal(await p.getAttribute('[data-gun="7"]','aria-pressed'),'true');
  assert.equal(await p.inputValue('#inp-not'),'Taslağım');
  assert.equal(await p.locator('#takvim-satirlari .portal-not').count(),1);
  assert.match(await p.innerText('#takvim-satirlari'), /Eski not/);
});

portalTest('Gün seçmeden yalnızca not gönderilebilir ve geçmişte görünür', async t => {
  const {p, istekler} = await sayfa(t, '/mazeret.html');
  await giris(p);
  await p.check('#tur-secici [value="nobetizni"]');
  await p.fill('#inp-not', 'Sadece bilgi vermek istiyorum.');
  await p.click('#btn-incele');
  assert.match(await p.textContent('#kontrol-aciklama'), /Notunuz/);
  assert.match(await p.innerText('#kontrol-ipucu'), /Günde 5 yeni gönderim/);
  assert.match(await p.textContent('#yardim-penceresi'), /Günde 5 yeni gönderim/);
  assert.equal(await p.textContent('#ozet-tur'),'Personel notu');
  assert.ok(await p.isHidden('#ozet-tarih'));
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-basari');
  assert.deepEqual(istekler.at(-1), ['/mazeret_bildir', {
    token:'test-oturumu', yil:2027, ay:12, tur:'mazeret', gunler:[], not:'Sadece bilgi vermek istiyorum.'
  }]);
  await p.click('#btn-yeni');
  assert.match(await p.textContent('#takvim-satirlari'), /Personel notu/);
  assert.match(await p.textContent('#takvim-satirlari'), /Not: Sadece bilgi vermek istiyorum\./);
});

portalTest('Tarihli kayıt ve bağımsız not aynı listede gönderilir, tekrarda eski not korunur', async t => {
  const ilk = {yil:2027,ay:12,gunler:[8],tur:'mazeret',durum:'onaylandi',referans:'MZT008'};
  const not = {...ilk,gunler:[],referans:'NOT888'};
  const {p,istekler} = await sayfa(t,'/mazeret.html',[
    {json:{ok:true,bildirimler:[not,{...ilk,tekrar:true}]}}
  ],{...oturum,bildirimler:[{...ilk,not:'İlk notum'}]});
  await giris(p);
  await p.fill('#inp-not','Yeni bilgi');
  await p.click('#btn-listeye-ekle');
  await p.fill('#inp-not',' Yeni bilgi ');
  await p.click('#btn-listeye-ekle');
  assert.match(await p.textContent('#uyari'),/zaten listede/);
  assert.equal(await p.locator('#bildirim-listesi article').count(),1);
  await p.click('[data-gun="8"]');
  await p.fill('#inp-not','İkinci metin');
  await p.click('#btn-incele');
  assert.equal(await p.locator('#toplu-ozet article').count(),2);
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-basari');
  assert.deepEqual(istekler.at(-1)[1].bildirimler.map(b=>[b.gunler,b.not]),[[[],'Yeni bilgi'],[[8],'İkinci metin']]);
  assert.match(await p.textContent('#basari-metni'),/1 yeni bildirim · 1 önceden kayıtlı/);
  await p.click('#btn-yeni');
  assert.deepEqual(await p.locator('#takvim-satirlari .portal-not').allTextContents(),['Not: Yeni bilgi','Not: İlk notum']);
});

portalTest('Bağımsız not düzenlenip silinebilir, ikinci not değişmez', async t => {
  const ilk = {yil:2027,ay:12,gunler:[],tur:'mazeret',durum:'onaylandi',referans:'NOT111',not:'Birinci'};
  const ikinci = {...ilk,referans:'NOT222',not:'İkinci'};
  const {p,istekler} = await sayfa(t,'/mazeret.html',[
    {json:{...ilk,not:undefined,ok:true,referans:'NOT333'}},
    {json:{...ilk,not:undefined,ok:true,referans:'NOT333',silindi:true}}
  ],{...oturum,bildirimler:[ilk,ikinci]});
  await giris(p);
  const kart = p.locator('#takvim-satirlari > div').first();
  await kart.getByText('Düzelt',{exact:true}).click();
  assert.equal(await p.inputValue('#inp-not'),'Birinci');
  assert.ok(await p.isDisabled('[data-gun="8"]'));
  await p.fill('#inp-not','Güncel');
  await p.click('#btn-listeye-ekle');
  await p.click('#btn-gonder');
  await p.click('#btn-yeni');
  assert.match(await kart.innerText(),/Güncel/);
  p.once('dialog',d=>d.accept());
  await kart.getByText('Sil',{exact:true}).click();
  await p.waitForSelector('#silme-sonucu');
  assert.equal(istekler.at(-1)[1].duzeltme.referans,'NOT333');
  assert.equal(istekler.at(-1)[1].not,undefined);
  assert.match(await kart.innerText(),/İkinci/);
  assert.doesNotMatch(await p.textContent('#takvim-satirlari'),/Güncel/);
});

portalTest('Bildirim yenileme yönetici değişikliğini ve silmeyi getirir, taslağı korur', async t => {
  const eski = {yil:2027,ay:12,gunler:[15],tur:'mazeret',durum:'onaylandi',referans:'MZ15AA',not:'Önceki not'};
  const yeni = {...eski,tur:'nobetizni',referans:'NI15AB'};
  const {p,istekler} = await sayfa(t,'/mazeret.html',[],[
    {json:{...oturum,bildirimler:[eski]}}, {json:{...oturum,bildirimler:[yeni]}},
    {status:503,json:{error:'Kesinti'}}, {json:{...oturum,bildirimler:[]}}, {status:401,json:{}}
  ]);
  await giris(p);
  await p.click('[data-gun="7"]');
  await p.fill('#inp-not','Taslak');
  await p.click('#takvim-kayitlar summary');
  await p.click('#btn-takvim-yenile');
  await p.waitForSelector('[data-gun="15"][data-tur=nobetizni]');
  assert.ok(await p.isHidden('#takvim-satirlari'));
  await p.click('#takvim-kayitlar summary');
  assert.deepEqual(istekler[1],['/kadro_dogrula',{islem:'takvim',token:oturum.token}]);
  await p.click('#btn-takvim-yenile');
  await p.waitForFunction(()=>document.querySelector('#takvim-sonuc').textContent.includes('yenilenemedi'));
  assert.match(await p.innerText('#takvim-satirlari'), /Önceki not/);
  await p.click('#btn-takvim-yenile');
  await p.waitForSelector('[data-gun="15"]:not([data-tur])');
  assert.equal(await p.inputValue('#inp-not'),'Taslak');
  assert.equal(await p.getAttribute('[data-gun="7"]','aria-pressed'),'true');
  assert.equal(await p.textContent('#takvim-satirlari'),'');
  await p.click('#btn-takvim-yenile');
  await p.waitForSelector('#kart-kimlik');
  assert.equal(await p.inputValue('#inp-not'),'');
});

portalTest('Yönetici günleri takvimde ayrı ve salt okunur, değişiklikler ve silmeler yenilenir', async t => {
  const ilk = {yil:2027,ay:12,gunler:[15],tur:'mazeret'};
  const izinler = [{...ilk,tur:'nobetizni'}, {...ilk,tur:'yillik',gunler:[16,17]}];
  const gecmis = {...ilk,ay:11,gunler:[21]};
  const bildirimler = [{...ilk,gunler:[3],durum:'onaylandi',referans:'MZ03AA',not:'İlk notum'}];
  const {p,istekler} = await sayfa(t,'/mazeret.html',[],[
    {json:{...oturum,bildirimler,yoneticiEklemeleri:[ilk,gecmis]}},
    {json:{...oturum,bildirimler,yoneticiEklemeleri:izinler}},
    {json:{...oturum,bildirimler,yoneticiEklemeleri:[]}}
  ]);
  await giris(p);
  assert.equal(await p.innerText('#yonetici-baslik'),'Yönetici tarafından eklendi');
  assert.match(await p.innerText('#yonetici-satirlari'),/Mazeret · 15 Aralık/);
  assert.equal(await p.locator('#yonetici-gunleri button').count(),0);
  assert.match(await p.getAttribute('[data-gun="15"]','aria-label'),/Yönetici tarafından eklendi/);
  assert.ok(await p.isDisabled('[data-gun="15"][data-durum=yonetici][data-tur=mazeret]'));
  assert.match(await p.innerText('#takvim-satirlari'),/İlk notum/);
  assert.equal(await p.locator('#takvim-satirlari > div').count(),1);
  await p.selectOption('#gecmis-ay','2027-11');
  assert.ok(await p.isVisible('[data-gun="21"][data-durum=yonetici]'));
  assert.ok(await p.isHidden('#gecmis-bos'));
  assert.ok(await p.isHidden('#takvim-kayitlar'));
  await p.selectOption('#gecmis-ay','2027-12');
  await p.click('#btn-aralik');
  await p.selectOption('#inp-bas','14');
  await p.selectOption('#inp-bit','16');
  await p.click('#btn-ekle');
  assert.match(await p.textContent('#uyari'),/yönetici tarafından eklendi/);
  await p.click('#btn-aralik');
  await p.fill('#inp-not','15 için ek bilgi');
  await p.click('#btn-listeye-ekle');
  assert.match(await p.innerText('#bildirim-listesi'),/15 için ek bilgi/);
  await p.click('#btn-takvim-yenile');
  await p.waitForSelector('[data-gun="15"][data-tur=nobetizni]');
  assert.match(await p.textContent('#yonetici-satirlari'),/Nöbet izni · 15/);
  assert.match(await p.textContent('#yonetici-satirlari'),/Yıllık izin · 16/);
  assert.equal(await p.getAttribute('[data-gun="16"]','data-durum'),'yonetici');
  for (const width of [320,390,1280]) await gorunum(p,'yonetici-gunleri',width);
  await p.click('#btn-takvim-yenile');
  await p.waitForSelector('#yonetici-gunleri',{state:'hidden'});
  assert.ok(await p.isEnabled('[data-gun="15"]'));
  assert.equal(await p.textContent('#yonetici-satirlari'),'');
  assert.match(await p.innerText('#bildirim-listesi'),/15 için ek bilgi/);
  assert.equal(istekler.filter(x=>x[0]==='/mazeret_bildir').length,0);
});

portalTest('Ekran açıkken eklenen yönetici günü eski seçim ve listedeki taslakla gönderilemez', async t => {
  const ek = {yil:2027,ay:12,gunler:[15,16],tur:'mazeret'};
  const {p,istekler} = await sayfa(t,'/mazeret.html',[],[
    {json:{...oturum,bildirimler:[],yoneticiEklemeleri:[]}},
    {json:{...oturum,bildirimler:[],yoneticiEklemeleri:[ek]}}
  ]);
  await giris(p);
  await p.click('[data-gun="15"]');
  await p.click('#btn-listeye-ekle');
  await p.click('[data-gun="16"]');
  await p.click('#btn-takvim-yenile');
  await p.waitForSelector('[data-gun="15"][data-durum=yonetici]');
  assert.equal(await p.locator('#bildirim-listesi article').count(),1);
  assert.match(await p.innerText('#takvim-cakisma'),/yönetici tarafından eklendi/);
  await p.click('#btn-listeye-ekle');
  assert.match(await p.textContent('#uyari'),/yönetici tarafından eklendi/);
  await p.click('[data-gun="16"]');
  assert.ok(await p.isDisabled('[data-gun="16"]'));
  await p.click('#btn-incele');
  assert.match(await p.textContent('#uyari'),/yönetici tarafından eklendi/);
  assert.ok(await p.isHidden('#btn-gonder'));
  await p.click('#bildirim-listesi button:has-text("Kaldır")');
  assert.ok(await p.isHidden('#takvim-cakisma'));
  assert.equal(istekler.filter(x=>x[0]==='/mazeret_bildir').length,0);
});

portalTest('Yönetici günü gönderim anında eklenirse takvim kendiliğinden yenilenir ve açıklama kalır', async t => {
  const ek = {yil:2027,ay:12,gunler:[15],tur:'yillik'};
  const {p,istekler} = await sayfa(t,'/mazeret.html',[
    {status:409,json:{kod:'YONETICI_GUNU',error:'Gün çakışması'}}
  ],[
    {json:{...oturum,bildirimler:[]}},
    {json:{...oturum,bildirimler:[],yoneticiEklemeleri:[ek]}},
    {json:{ok:true,hatirlandi:false}}
  ]);
  await giris(p);
  await p.click('[data-gun="15"]');
  await p.fill('#inp-not','İznim için açıklama');
  await p.click('#btn-incele');
  await p.click('#btn-gonder');
  await p.waitForSelector('[data-gun="15"][data-durum=yonetici]');
  assert.match(await p.innerText('#uyari'),/Gönderim yapılmadı/);
  assert.equal(await p.inputValue('#inp-not'),'İznim için açıklama');
  assert.equal(istekler.filter(x=>x[0]==='/mazeret_bildir').length,1);
  await p.click('[data-gun="15"]');
  assert.ok(await p.isDisabled('[data-gun="15"]'));
  let soru;
  p.once('dialog',d=>{ soru=d.message(); return d.dismiss(); });
  await p.click('#btn-cikis');
  assert.match(soru,/Gönderilmemiş seçimleriniz silinecek/);
  assert.equal(await p.inputValue('#inp-not'),'İznim için açıklama');
  assert.ok(await p.isVisible('#yonetici-gunleri'));
  await p.click('#btn-incele');
  assert.equal(await p.textContent('#ozet-tur'),'Personel notu');
  await p.click('#btn-gonder');
  await p.waitForSelector('#kart-basari');
  assert.deepEqual(istekler.filter(x=>x[0]==='/mazeret_bildir').map(([,v])=>[v.gunler,v.not]),[
    [[15],'İznim için açıklama'], [[], 'İznim için açıklama']
  ]);
  await p.click('#btn-yeni');
  assert.match(await p.innerText('#takvim-satirlari'),/İznim için açıklama/);
  assert.ok(await p.isDisabled('[data-gun="15"][data-durum=yonetici][data-tur=yillik]'));
  await p.fill('#inp-not','Gönderilmeden silinecek taslak');
  p.once('dialog',d=>d.accept());
  await p.click('#btn-cikis');
  await p.waitForSelector('#kart-kimlik');
  assert.equal(await p.inputValue('#inp-not'),'');
  assert.equal(await p.textContent('#yonetici-satirlari'),'');
  assert.ok(await p.isHidden('#yonetici-gunleri'));
});

const izinTurleri = [
  {tur:'yillik', ad:'Yıllık İzin', kod:'Yİ', alan:'yillikIzinler'},
  {tur:'nobetizni', ad:'Nöbet İzni', kod:'Nİ', alan:'nobetIzinleri'}
];

for (const {tur,ad,kod} of izinTurleri) {
  portalTest(`${ad} silme ve tür değiştirme kuralları uygulanır, gün ve not düzeltmesi otomatik kabul edilir`, async t => {
    const ay = {yil: 2027, ay: 12};
    const izin = {...ay, tur, gunler: [3], referans: 'IZIN03', durum: 'onaylandi', otomatik: true};
    const kimlik = {...oturum, bildirimler: [izin]};
    const {p, istekler} = await sayfa(t, '/mazeret.html', [
      {json: {ok: true, ...izin, gunler: [4], referans: 'IZIN04'}}
    ], kimlik);
    await giris(p);
    assert.ok(await p.isHidden('#takvim-uyari'));
    assert.equal(await p.locator('.mazeret-sil').count(), ['yillik', 'nobetizni'].includes(tur) ? 1 : 0);
    await p.click('#takvim-satirlari button:has-text("Düzelt")');
    assert.ok(await p.isDisabled('[value="mazeret"]'));
    assert.deepEqual(await p.locator('#tur-secici input:enabled').evaluateAll(inputs => inputs.map(r => r.value)), [tur]);
    assert.match(await p.textContent('#tur-bilgisi'), /nöbet planı için otomatik kabul edilir.*resmî izin/);
    assert.match(await p.textContent('#tur-bilgisi'), /yöneticinize başvurun/);
    await p.click('[data-gun="3"]');
    await p.click('[data-gun="4"]');
    await p.fill('#inp-not','Tarih düzeltmesi');
    await p.click('#btn-listeye-ekle');
    await p.click('#btn-gonder');
    await p.waitForSelector('#kart-basari');
    assert.match(await p.textContent('#onay-bilgisi'), /Nöbet planı için otomatik kabul edildi/);
    await p.click('#btn-yeni');
    assert.equal(await p.getAttribute('[data-gun="3"]', 'data-durum'), '');
    assert.equal(await p.getAttribute('[data-gun="4"]', 'data-durum'), 'onaylandi');
    assert.equal(await p.textContent('[data-gun="4"]'), '4' + kod);
    assert.equal(await p.locator('.mazeret-sil').count(), ['yillik', 'nobetizni'].includes(tur) ? 1 : 0);
    assert.ok(await p.isEnabled('[value="mazeret"]'));
    assert.equal(istekler[1][1].duzeltme.referans, 'IZIN03');
    assert.equal(istekler[1][1].tur, tur);
    assert.equal(istekler[1][1].not, 'Tarih düzeltmesi');
  });

  portalTest(`Mazeret → ${ad} otomatik kabul edilir, ardından iptal kuralları uygulanır`, async t => {
    const eski = {tur: 'mazeret', gunler: [4], referans: 'DEG004', durum: 'onaylandi'};
    const kimlik = {...oturum, bildirimler: [{...eski, yil: 2027, ay: 12, otomatik: true}]};
    const {p, istekler} = await sayfa(t, '/mazeret.html', [], kimlik);
    await giris(p);
    await p.click('#takvim-satirlari button:has-text("Düzelt")');
    await p.check('[value="' + tur + '"]');
    await p.click('#btn-listeye-ekle');
    assert.match(await p.textContent('#kontrol-aciklama'), /nöbet planı için otomatik kabul edilir/);
    await p.click('#btn-gonder');
    await p.waitForSelector('#kart-basari');
    await p.click('#btn-yeni');
    assert.deepEqual(istekler[1][1].duzeltme, eski);
    assert.equal(await p.getAttribute('[data-gun="4"]', 'data-durum'), 'onaylandi');
    assert.equal(await p.textContent('[data-gun="4"]'), '4' + kod);
    assert.equal(await p.locator('.mazeret-sil').count(), ['yillik', 'nobetizni'].includes(tur) ? 1 : 0);
    await p.click('#takvim-satirlari button:has-text("Düzelt")');
    assert.ok(await p.isDisabled('[value="mazeret"]'));
    assert.deepEqual(await p.locator('#tur-secici input:enabled').evaluateAll(inputs => inputs.map(r => r.value)), [tur]);
  });

  portalTest(`${ad} bekleyen veya reddedilen eski bir değişiklik üzerinden kaldırılamaz`, async t => {
    const bildirimler = ['bekliyor','reddedildi'].map((durum, i) => ({
      yil: 2027, ay: 12, tur: 'mazeret', gunler: [3+i], referans: 'ESKI0'+i, durum,
      oncekiOnay: {tur, gunler: [6+i], referans: 'IZIN0'+i}
    }));
    const {p, istekler} = await sayfa(t, '/mazeret.html', [], {...oturum, bildirimler});
    await giris(p);
    assert.equal(await p.locator('.mazeret-sil').count(), 0);
    for (const i of [0,1]) {
      await p.locator('#takvim-satirlari button:has-text("Düzelt")').nth(i).click();
      assert.ok(await p.isDisabled('[value="mazeret"]'));
      assert.deepEqual(await p.locator('#tur-secici input:enabled').evaluateAll(inputs => inputs.map(r => r.value)), [tur]);
      assert.ok(await p.isChecked('[value="' + tur + '"]'));
      assert.equal(await p.textContent('#secim-gunler'), String(6+i));
      await p.click('#btn-vazgec');
      assert.ok(await p.isEnabled('[value="mazeret"]'));
    }
    await p.click('[data-gun="4"]');
    await p.click('#btn-incele');
    assert.match(await p.textContent('#uyari'), /yöneticinize başvurun/);
    assert.equal(istekler.length, 1);
  });
}

portalTest('Personel açık dönemde kendi yıllık izin kaydını silebilir', async t => {
  const ay = {yil: 2027, ay: 12};
  const izin = {...ay, tur: 'yillik', gunler: [3, 4], referans: 'YIL034', durum: 'onaylandi', otomatik: true};
  const {p, istekler} = await sayfa(t, '/mazeret.html', [
    {json: {ok: true, silindi: true, ...izin}}
  ], {...oturum, bildirimler: [izin]});
  await giris(p);
  assert.equal(await p.locator('.mazeret-sil').count(), 1);
  let soru = '';
  p.once('dialog', d => { soru = d.message(); return d.accept(); });
  await p.click('.mazeret-sil');
  await p.waitForSelector('#silme-sonucu');
  assert.match(soru, /3–4 Aralık 2027.*YIL034/);
  assert.deepEqual(istekler[1], ['/mazeret_bildir', {
    token: oturum.token, ...ay, tur: 'yillik', gunler: [3, 4], sil: true,
    duzeltme: {tur: 'yillik', gunler: [3, 4], referans: 'YIL034', durum: 'onaylandi'}
  }]);
  assert.match(await p.textContent('#silme-sonucu'), /3–4 Aralık 2027 silindi/);
  assert.equal(await p.locator('.mazeret-sil').count(), 0);
  assert.equal(await p.getAttribute('[data-gun="3"]', 'data-durum'), '');
  assert.equal(await p.getAttribute('[data-gun="4"]', 'data-durum'), '');
});

portalTest('Personel açık dönemde kendi nöbet izni kaydını silebilir', async t => {
  const ay = {yil: 2027, ay: 12};
  const izin = {...ay, tur: 'nobetizni', gunler: [3, 4], referans: 'NOB034', durum: 'onaylandi', otomatik: true};
  const {p, istekler} = await sayfa(t, '/mazeret.html', [
    {json: {ok: true, silindi: true, ...izin}}
  ], {...oturum, bildirimler: [izin]});
  await giris(p);
  assert.equal(await p.locator('.mazeret-sil').count(), 1);
  p.once('dialog', d => d.accept());
  await p.click('.mazeret-sil');
  await p.waitForSelector('#silme-sonucu');
  assert.deepEqual(istekler[1], ['/mazeret_bildir', {
    token: oturum.token, ...ay, tur: 'nobetizni', gunler: [3, 4], sil: true,
    duzeltme: {tur: 'nobetizni', gunler: [3, 4], referans: 'NOB034', durum: 'onaylandi'}
  }]);
  assert.match(await p.textContent('#silme-sonucu'), /3–4 Aralık 2027 silindi/);
  assert.equal(await p.locator('.mazeret-sil').count(), 0);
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

portalTest('Otomatik işareti ile çelişen yıllık izinler kabul edilmiş gibi gösterilmez', async t => {
  const yillik = {yil: 2027, ay: 12, tur: 'yillik', otomatik: true};
  const {p} = await sayfa(t, '/mazeret.html', [], {...oturum, bildirimler: [
    {...yillik, gunler: [1], referans: 'HATA01', durum: 'bekliyor'},
    {...yillik, gunler: [2], referans: 'HATA02', durum: 'reddedildi'},
    {...yillik, gunler: [3], referans: 'ESKI03', durum: 'bekliyor', otomatik: false}
  ]});
  await giris(p);
  assert.ok(await p.isVisible('#takvim-uyari'));
  assert.doesNotMatch(await p.textContent('#takvim-satirlari'), /HATA/);
  assert.match(await p.textContent('#takvim-satirlari'), /ESKI03/);
  assert.equal(await p.getAttribute('[data-gun="3"]', 'data-durum'), 'bekliyor');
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
  assert.equal(istekler.length, 3);
});

portalTest('Kapalı defterde sadece reddedilen mazeret, sahibi onaylayınca silinir', async t => {
  const ay = {yil:2027,ay:12};
  const ret = {tur:'mazeret', gunler:[12], referans:'RET012', durum:'reddedildi'};
  const kimlik = {...oturum, aylar:[], bildirimler:[
    {...ay,...ret},
    {...ay,...ret,tur:'yillik',gunler:[13],referans:'YIL013'},
    {...ay,...ret,tur:'nobetizni',gunler:[14],referans:'NOB014'},
    {...ay,...ret,durum:'onaylandi',gunler:[15],referans:'KAY015'},
    {...ay,...ret,durum:'bekliyor',gunler:[16],referans:'KAY016'}
  ]};
  const {p,istekler} = await sayfa(t,'/mazeret.html',[
    {json:{ok:true,silindi:true,...ay,tur:'mazeret',gunler:[12],referans:ret.referans}}
  ],kimlik);
  await giris(p);
  await gorunum(p,'kapali-ret-sil',320);
  assert.equal(await p.locator('#takvim-satirlari button').count(),1);
  assert.equal(await p.locator('.mazeret-sil').count(),0);
  let soru;
  p.once('dialog', d => { soru=d.message(); return d.dismiss(); });
  await p.click('.ret-sil');
  assert.match(soru,/12 Aralık 2027.*RET012\s+.*reddedilen mazeret/);
  assert.equal(istekler.length,1);
  assert.equal(await p.getAttribute('[data-gun="12"]','data-durum'),'reddedildi');
  p.once('dialog',d=>d.accept());
  await p.click('.ret-sil');
  await p.waitForSelector('#silme-sonucu');
  assert.deepEqual(istekler[1],['/mazeret_bildir',{token:oturum.token,...ay,tur:ret.tur,gunler:ret.gunler,sil:true,duzeltme:ret}]);
  assert.equal(await p.getAttribute('[data-gun="12"]','data-durum'),'');
  assert.equal(await p.locator('#takvim-satirlari button').count(),0);
  assert.equal(await p.locator('#takvim-satirlari>div').count(),4);
  assert.equal(await p.locator('.gun:enabled').count(),0);
});

for (const [tur,durum] of [['mazeret','acik'],['yillik','kapali'],['nobetizni','acik']]) {
  portalTest('Ret kaydı silindiğinde önceki onay korunur · ' + tur, async t => {
    const ay = {yil:2027,ay:12};
    const oncekiOnay = {tur,gunler:[3,4],referans:'ESKI34',...(tur==='yillik'?{}:{otomatik:true})};
    const ret = {...ay,tur:'mazeret',gunler:[4,6],referans:'RET046',durum:'reddedildi'};
    const {p} = await sayfa(t,'/mazeret.html',[
      {json:{ok:true,silindi:true,...ret,korunanOnay:{otomatik:false,...oncekiOnay}}}
    ],{...oturum,aylar:durum==='acik'?oturum.aylar:[],bildirimler:[{...ret,oncekiOnay}]});
    await giris(p);
    await gorunum(p, 'ret-koruma-'+tur, 320);
    assert.equal(await p.locator('.mazeret-sil').count(),0);
    let soru;
    p.once('dialog',d=>{ soru=d.message(); return d.accept(); });
    await p.click('.ret-sil');
    await p.waitForSelector('#silme-sonucu');
    assert.match(soru,/Önceki onayınız korunacak.*3–4 Aralık 2027.*ESKI34/);
    assert.match(await p.textContent('#silme-sonucu'),/korundu/);
    assert.doesNotMatch(await p.textContent('#takvim-satirlari'), /RET046/);
    assert.match(await p.textContent('#takvim-satirlari'), /ESKI34/);
    assert.deepEqual(await p.evaluate(()=>JSON.parse(JSON.stringify(oturum.gonderilen))),[
      {...ay,...oncekiOnay,durum:'onaylandi'}
    ]);
    assert.equal(await p.locator('.ret-sil').count(),0);
    assert.equal(await p.locator('.mazeret-sil').count(), durum === 'acik' ? 1 : 0);
    assert.equal(await p.getAttribute('[data-gun="6"]','data-durum'),'');
    assert.equal(await p.getAttribute('[data-gun="4"]','data-tur'),tur);
    assert.equal(await p.getAttribute('[data-gun="3"]','data-durum'),'onaylandi');
  });
}

portalTest('Ret silme yanıtında asıl onay eksik veya farklıysa takvim değişmez', async t => {
  const oncekiOnay = {tur:'yillik',gunler:[18],referans:'YIL018',otomatik:true};
  const ret = {yil:2027,ay:12,tur:'mazeret',gunler:[19],referans:'RET019',durum:'reddedildi'};
  const yanitlar = [{},{tur:'nobetizni'},{gunler:[17]},{referans:'YIL017'},{otomatik:false}]
    .map((degisiklik,i)=>({json:{ok:true,...ret,silindi:true,...(i?{korunanOnay:{...oncekiOnay,...degisiklik}}:{})}}));
  const {p} = await sayfa(t,'/mazeret.html',yanitlar,{...oturum,bildirimler:[{...ret,oncekiOnay}]});
  await giris(p);
  for (let kalan=yanitlar.length; kalan>0; kalan--) {
    p.once('dialog',d=>d.accept());
    await p.click('.ret-sil');
    await p.waitForSelector('#kart-gun:not([inert])');
    assert.match(await p.textContent('#uyari'),/Silme doğrulanamadı/);
    assert.ok(await p.isHidden('#silme-sonucu'));
    assert.equal(await p.getAttribute('[data-gun="19"]','data-durum'),'reddedildi');
    assert.equal(await p.getAttribute('[data-gun="18"]','data-durum'),'onaylandi');
  }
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

// 2027 Şubat: dört tam hafta. Her gün bir KVC, iki Mavi Kod sütunu.
// 1 Şubat Pazartesi, fakat tatil nedeniyle Pazar sayılıyor.
async function sonListeEkrani(t, cozum = true) {
  const {p} = await sayfa(t, '/index.html');
  await p.setViewportSize({width: 1100, height: 820});
  await p.evaluate(async cozum => {
    window.uyarilar = [];
    window.alert = s => uyarilar.push(s);
    window.confirm = () => true;
    await yukle({yil:2027, ay:2});
    document.getElementById('inp-gunluk').value = 3;
    personelListesi = Array.from({length:21}, (_, i) => normalizeLoadedPersonel({
      id:i+1, ad:'Kişi ' + (i+1), yillikGecmis:{2027:{1:{hici:2, gorevler:{KVC:2}}, 2:{cmt:19}}},
      ...(cozum ? {hedef:{hici:3,prs:0,cum:0,cmt:0,pzr:1}, gorevKotalari:{KVC:4}} : {})
    }));
    gorevler = ['KVC','Mavi Kod #1','Mavi Kod #2'].map((ad, id) => normalizeLoadedGorev({id, ad, ozel:true}, id));
    // Yeni kartlarda geri yükleme sırasında eklenen eski kayıt işareti yoktur.
    gorevKisitlamalari = [1,2,11].map(personelId =>
      ({personelId, gorevAdi:'KVC', gunTipiDagilimi:null, tasmaGorevi:'Mavi Kod', exclusive:false}));
    resmiTatiller = [{gun:1, tip:'pzr'}];
    if (cozum) {
      const atamalar = Array.from({length:84}, (_, i) => ({
        gun:1+Math.floor(i/3), slot_idx:i%3, personel_id:1+i%21
      }));
      hedeflerImzasi = cozumGirdiImzasiOlustur();
      hesaplananListe = {...isleOrtoolsSonucu({atamalar},28), _girdiImzasi:hedeflerImzasi};
      window.ortoolsIstatistikler = {eski:true};
    }
    goStep(6);
    window.kayitOku = () => JSON.parse(localStorage.getItem(getStorageKey('LOCAL',2027,2)));
  }, cozum);
  return p;
}

portalTest('Ay sonu nöbetçileri cihazdan okunur, elle tamamlanır, hedef ile kapasiteye taşınır', async t => {
  const p = await sonListeEkrani(t,false);
  const onceki = await p.evaluate(async () => {
    const onceki = JSON.stringify({ayarlar:{yil:'2027',ay:'1'},gecmisNobetListesi:{
      yil:2027,ay:1,kimlikler:personelListesi.map(aySonuKimligi),siraliGorevler:gorevler,
      atanan:{30:{0:4,1:5,2:6},31:{0:1,1:2}}}});
    localStorage.setItem(getStorageKey('LOCAL',2027,1),onceki);
    await aySonuOku(true);
    return onceki;
  });
  const panel = p.locator('#ay-sonu-6');
  assert.match(await panel.locator('summary').textContent(),/31 Ocak 2027 · 2\/3/);
  await panel.locator('summary').click();
  const son = panel.locator('select[data-gun="1"]');
  await son.selectOption({label:'Kişi 3'});
  assert.equal(await panel.locator('.nobetci').count(),6);
  assert.equal(await panel.locator('.uyari').count(),0);
  assert.equal(await p.evaluate(()=>kayitOku().aySonuSecimi.elle),true);
  const beklenen={'2027-01-30':[4,5,6],'2027-01-31':[1,2,3]};
  assert.deepEqual(await p.evaluate(()=>aySonuIstekAlanlari().oncekiAyNobetleri),beklenen);
  await panel.locator('button[aria-label="Kişi 2 seçimini kaldır"]').click();
  assert.match(await panel.locator('summary').textContent(),/Kontrol edin/);
  await son.selectOption({label:'Kişi 2'});
  assert.deepEqual(await p.evaluate(async () => {
    await yukle({yil:2027,ay:2});
    await aySonuOku();
    const istekler = [];
    authFetch = async (_url,opts) => {
      istekler.push(JSON.parse(opts.body).oncekiAyNobetleri);
      return {ok:true,json:async()=>({basari:true,hedefler:[]})};
    };
    await hedefHesaplaOrtools();
    hazirlikKapasiteKontrolEt = async istek=>{istekler.push(istek.oncekiAyNobetleri)};
    await listeOlusturOrtools(2027,2,28,2,3,'kapasite');
    return istekler;
  }),[beklenen,beklenen]);
  assert.equal(await p.evaluate(()=>localStorage.getItem(getStorageKey('LOCAL',2027,1))),onceki);
  await p.setViewportSize({width:390,height:840});
  await gorunum(p,'ay-sonu',390,'#ay-sonu-6');
});

const sonHucre = (gun,slot) => `#son-izgara button[data-gun="${gun}"][data-slot="${slot}"]`;
const sonAc = '#son-liste-ac button:first-of-type';
const sonExcel = '#son-liste-ac button:last-of-type';

async function calismaEkrani(t, cozum = true) {
  const p = await sonListeEkrani(t, cozum);
  // CDN kapalı. ExcelJS'e giden veriyi gerçek indirme üzerinden kontrol et.
  await p.evaluate(() => {
    window.ExcelJS = {};
    calismaExcelOlustur = (model, metinler) => ({xlsx:{writeBuffer:async () =>
      new TextEncoder().encode(JSON.stringify({model, metinler}))}});
  });
  return p;
}

async function calismaIndir(p) {
  const bekle = p.waitForEvent('download');
  await p.click('#calisma-indir');
  const dosya = await bekle;
  assert.match(dosya.suggestedFilename(), /\.xlsx$/);
  return JSON.parse(readFileSync(await dosya.path(), 'utf8'));
}

portalTest('Son liste: çalışma listesi yapıştırılan ve değiştirilen taslağı izinlerle birlikte kaydetmeden indirir', async t => {
  const p = await calismaEkrani(t, false);
  const ilk = await p.evaluate(() => {
    Object.assign(personelListesi[0], {mazeretler:[2], yillikIzinler:[3], nobetIzinleri:[5], egitimler:[6], raporlar:[7]});
    kaydet();
    return kayitOku();
  });
  const dosyalar = [];
  p.on('download', d => dosyalar.push(d.suggestedFilename()));
  await p.click(sonExcel);
  await p.fill('#son-metin', Array.from({length:28}, (_, i) =>
    [1,2,3].map(s => 'Kişi ' + (i%7*3+s)).join('\t')).join('\n'));
  await p.click('#son-oku');
  await p.click(sonHucre(1,2));
  await p.click(sonHucre(4,1));
  assert.match(await p.innerText('#son-sorun'), /KVC.*en fazla 2/);
  assert.ok(await p.isDisabled('#son-uygula'));
  assert.ok(await p.isEnabled('#son-calisma'));
  await p.evaluate(() => {
    window.onaylar = [];
    window.confirm = mesaj => { onaylar.push(mesaj); return false; };
  });
  await p.click('#son-calisma');
  assert.match(await p.evaluate(() => onaylar[0]), /çakışma|KVC/i);
  assert.ok(await p.isHidden('#calisma-liste'));
  assert.deepEqual(await p.evaluate(() => [hesaplananListe, kayitOku()]), [null, ilk]);
  await p.evaluate(() => { window.confirm = () => true; });
  await p.click('#son-calisma');
  assert.ok(await p.isVisible('#calisma-liste'));
  await p.click('#calisma-iptal');
  assert.ok(await p.isDisabled('#son-uygula'));
  assert.deepEqual(dosyalar, []);
  await p.click('#son-geri');
  await p.click('#son-calisma');
  await p.click('#calisma-iptal');
  assert.ok(await p.isHidden('#calisma-liste'));
  assert.deepEqual(dosyalar, []);
  await p.click(sonHucre(1,0));
  await p.click(sonHucre(4,1));
  await p.click('#son-calisma');
  await gorunum(p, 'calisma-listesi', 390, '#calisma-liste');
  await p.fill('#calisma-nobet', '   ');
  await p.click('#calisma-indir');
  assert.match(await p.innerText('#calisma-hata'), /Nöbet/);
  assert.deepEqual(dosyalar, []);
  await p.fill('#calisma-nobet', '16:00-08:00');
  await p.fill('#calisma-mazeretler', 'MZ');
  await p.fill('#calisma-yillikIzinler', 'Yıllık izin');
  await p.click('#calisma-plan-ac');
  assert.equal(await p.inputValue('#cp-yillikIzinler'), 'Yıllık izin');
  assert.equal(await p.inputValue('#cp-mazeretler'), 'MZ');
  await p.click('#cp-geri');
  const {model, metinler} = await calismaIndir(p);
  assert.equal(dosyalar.length, 1);
  assert.deepEqual([model.yil, model.ay, model.satirlar.length, model.sayilar.nobet], [2027,2,21,84]);
  assert.deepEqual(model.satirlar.find(s => s.ad === 'Kişi 1').gunler.slice(0,8),
    [[],['mazeretler'],['yillikIzinler'],['nobet'],['nobetIzinleri'],['egitimler'],['raporlar'],['nobet']]);
  assert.deepEqual([metinler.nobet, metinler.mazeretler, metinler.yillikIzinler], ['16:00-08:00','MZ','Yıllık izin']);
  assert.deepEqual(await p.evaluate(() => [hesaplananListe, kayitOku()]), [null, ilk]);
});

portalTest('Son liste: çözümsüz ayda çalışma listesi düğmesi yapıştırılan nöbetleri güncel mazeretlerle plana ve Excel’e aktarır', async t => {
  const p = await calismaEkrani(t, false);
  const ilk = await p.evaluate(() => {
    Object.assign(personelListesi[0], {mazeretler:[1,3], yillikIzinler:[4], nobetIzinleri:[5]});
    kaydet();
    return kayitOku();
  });
  await p.click('#calisma-ac');
  await p.waitForSelector('#son-yapistir:visible');
  await p.fill('#son-metin', Array.from({length:28}, (_, i) =>
    [1,2,3].map(s => 'Kişi ' + (i%7*3+s)).join('\t')).join('\n'));
  await p.click('#son-oku');
  assert.match(await p.innerText('#son-sorun'), /Kişi 1.*mazeretli/);
  assert.ok(await p.isDisabled('#son-uygula'));
  assert.ok(await p.isEnabled('#son-calisma'));
  await p.click('#son-calisma');
  await p.click('#calisma-plan-ac');
  await p.waitForSelector('#calisma-plan[open]');
  await p.click('#cp-hesapla');
  const gunler = p.locator('#cp-sonuc tbody tr:not(.cp-toplam)').first().locator('td');
  assert.equal(await gunler.nth(0).innerText(), '08:00-08:00');
  assert.equal(await gunler.nth(2).innerText(), '07:45-16:15');
  for (const i of [0,2]) {
    assert.equal(await gunler.nth(i).evaluate(e => getComputedStyle(e).backgroundColor), 'rgb(255, 192, 0)');
  }
  await p.click('#cp-geri');
  const {model} = await calismaIndir(p);
  assert.equal(model.sayilar.nobet, 84);
  assert.deepEqual(model.satirlar[0].gunler.slice(0,5),
    [['nobet','mazeretler'],[],['mazeretler'],['yillikIzinler'],['nobetIzinleri']]);
  assert.deepEqual(await p.evaluate(() => [hesaplananListe, kayitOku()]), [null, ilk]);
});

portalTest('Son liste: ilk çalışma listesi penceresinde, planda ve doğrudan indirmede tam Excel metinleri kullanılır', async t => {
  const p = await calismaEkrani(t);
  await p.evaluate(() => {
    personelListesi[0].mazeretler = [2];
    hesaplananListe._girdiImzasi = cozumGirdiImzasiOlustur();
  });
  await p.click(sonAc);
  assert.ok(await p.isDisabled('#son-uygula'));
  assert.ok(await p.isEnabled('#son-calisma'));
  await p.click('#son-iptal');
  await p.click('#calisma-ac');
  assert.deepEqual(await p.locator('#calisma-mazeretler').evaluate(e =>
    [e.value, e.required, e.placeholder, getComputedStyle(e.previousElementSibling).backgroundColor]),
    ['', false, 'Yalnızca renk', 'rgb(255, 192, 0)']);
  const beklenen = {nobet:'08:00-08:00', mazeretler:'', yillikIzinler:'İzin- Rapor',
    nobetIzinleri:'Nöbet İzni', egitimler:'Eğitim', raporlar:'Rapor'};
  for (const [tur,metin] of Object.entries(beklenen)) {
    assert.equal(await p.inputValue('#calisma-' + tur), metin);
  }
  await p.click('#calisma-plan-ac');
  for (const [tur,metin] of Object.entries(beklenen)) {
    assert.equal(await p.inputValue('#cp-' + tur), metin);
  }
  await p.click('#cp-geri');
  const {model, metinler} = await calismaIndir(p);
  assert.deepEqual(metinler, beklenen);
  assert.deepEqual(model.satirlar.find(s => s.ad === 'Kişi 1').gunler.slice(0,4), [['nobet'],['mazeretler'],[],[]]);
});

portalTest('Çalışma listesi: varsayılan tam metinler geri yüklenince yıllık izin, nöbet izni, eğitim ve rapor ayrılır', async t => {
  const p = await sonListeEkrani(t);
  const sonuc = await p.evaluate(async () => {
    const veriler = [['Sıra','Personel',1,2,3,4,5,6,7], [1,'Kişi 1','İzin- Rapor','Nöbet İzni','Eğitim','Rapor','','İ','R']];
    const satir = no => ({getCell: k => ({value:veriler[no-1][k-1],
      fill:k===8 ? {fgColor:{argb:'FFFFFF00'}} : undefined})});
    const sayfa = {name:'Çalışma Listesi',rowCount:2,columnCount:9,getRow:satir,
      eachRow: fn => veriler.forEach((_,i) => fn(satir(i+1),i+1))};
    const oku = async subject => {
      window.ExcelJS = {Workbook:class {
        worksheets = [sayfa];
        xlsx = {load:async () => { this.subject = subject; }};
      }};
      await new Promise(resolve => {
        window.alert = resolve;
        mazeretExcelYukle({files:[new File([''], 'Liste.xlsx')]});
      });
      const k = personelListesi[0];
      return [k.yillikIzinler,k.nobetIzinleri,k.egitimler,k.raporlar,k.mazeretler];
    };
    return [await oku(CALISMA_RAPORU), await oku('Dış şablon')];
  });
  assert.deepEqual(sonuc[0], [[1,6],[2],[3],[4,7],[]]);
  assert.deepEqual(sonuc[1], [[1,4,6],[2],[],[7],[]]);
});

portalTest('Çalışma listesi: renk ve kalınlık planda, indirmede ve sayfa yenilenince korunur, varsayılana döner', async t => {
  const p = await calismaEkrani(t);
  await p.evaluate(() => {
    Object.assign(personelListesi[0], {yillikIzinler:[3], raporlar:[4], egitimler:[5]});
    Object.assign(personelListesi[1], {yillikIzinler:[6], raporlar:[7]});
    personelListesi[4].yillikIzinler = [1];
    personelListesi[5].raporlar = [1];
    hesaplananListe._girdiImzasi = cozumGirdiImzasiOlustur();
    kaydet();
  });
  const bicim = async (tur, panel = 'calisma') =>
    [await p.inputValue(`#${panel}-renk-${tur}`), await p.isChecked(`#${panel}-kalin-${tur}`)];
  await p.click('#calisma-ac');
  assert.deepEqual(await bicim('nobet'), ['#ffffff',true]);
  assert.deepEqual(await bicim('yillikIzinler'), ['#ffff00',true]);
  assert.deepEqual(await bicim('nobetIzinleri'), ['#00b0f0',true]);
  assert.deepEqual(await bicim('egitimler'), ['#e0f2fe',true]);
  assert.equal(await p.inputValue('#calisma-renk-tatil'), '#bfbfbf');
  assert.ok(await p.isChecked('#calisma-kalin-raporlar'));
  await p.fill('#calisma-renk-nobet', '#abcdef');
  await p.uncheck('#calisma-kalin-nobet');
  await p.click('#calisma-plan-ac');
  assert.deepEqual(await bicim('nobet','cp'), ['#abcdef',false]);
  assert.deepEqual(await bicim('otomatikNobetIzinleri','cp'), ['#b7dee8',true]);
  await p.fill('#cp-renk-nobet', '#86cafe');
  await p.click('#cp-hesapla');
  const satirlar = p.locator('#cp-sonuc tbody tr:not(.cp-toplam)');
  const hucre = (kisi, gun) => satirlar.nth(kisi-1).locator('td').nth(gun-1);
  const gorunen = (kisi, gun) => hucre(kisi, gun).evaluate(e => {
    const stil = getComputedStyle(e);
    return [stil.backgroundColor, Number(stil.fontWeight) >= 700];
  });
  const gri = 'rgb(191, 191, 191)', secilen = 'rgb(134, 202, 254)';
  // 1 Şubat resmî tatil, 6–7 Şubat hafta sonu. Kişi 1'in diğer nöbeti 8 Şubat'ta.
  for (const gun of [1,8]) assert.equal(await hucre(1,gun).innerText(), '08:00-08:00');
  assert.deepEqual(await gorunen(1,1), [gri,false]);
  assert.deepEqual(await gorunen(1,8), [secilen,false]);
  for (const [kisi, gun] of [[4,1],[1,6],[1,7]]) {
    assert.equal(await hucre(kisi,gun).innerText(), '');
    assert.equal((await gorunen(kisi,gun))[0], gri);
  }
  assert.deepEqual(await gorunen(1,3), ['rgb(255, 255, 0)',true]);
  assert.deepEqual(await gorunen(1,4), ['rgb(255, 0, 0)',true]);
  assert.deepEqual(await gorunen(1,5), ['rgb(224, 242, 254)',true]);
  assert.equal(await hucre(1,3).innerText(), 'İzin- Rapor');
  assert.equal(await hucre(1,4).innerText(), 'Rapor');
  for (const [kisi,gun,kod] of [[5,1,'İ'],[6,1,'R'],[2,6,'İ'],[2,7,'R']]) {
    assert.equal(await hucre(kisi,gun).innerText(), kod);
    assert.deepEqual(await gorunen(kisi,gun), await gorunen(1,kod==='İ' ? 3 : 4));
  }
  for (const [kisi,gun] of [[16,6],[19,7]]) {
    assert.equal(await hucre(kisi,gun).innerText(), '08:00-08:00');
    assert.deepEqual(await gorunen(kisi,gun), [gri,false]);
  }
  await p.check('#cp-kalin-nobet');
  await p.click('#cp-hesapla');
  assert.deepEqual(await gorunen(1,1), [gri,true]);
  assert.deepEqual(await gorunen(1,8), [secilen,true]);
  await p.fill('#cp-renk-tatil', '#234567');
  await p.click('#cp-hesapla');
  assert.deepEqual(await gorunen(1,1), ['rgb(35, 69, 103)',true]);
  assert.deepEqual(await gorunen(1,6), ['rgb(35, 69, 103)',false]);
  await p.click('#cp-geri');
  assert.equal(await p.inputValue('#calisma-renk-tatil'), '#234567');
  assert.deepEqual(await bicim('nobet'), ['#86cafe',true]);
  await p.uncheck('#calisma-kalin-raporlar');
  await p.uncheck('#calisma-kalin-egitimler');
  const {model} = await calismaIndir(p);
  assert.deepEqual(model.tatiller, [1]);
  assert.deepEqual(model.bicimler.tatil, {renk:'234567'});
  assert.deepEqual(model.bicimler.nobet, {renk:'86CAFE',kalin:true});
  assert.deepEqual(model.bicimler.yillikIzinler, {renk:'FFFF00',kalin:true});
  assert.equal(model.bicimler.raporlar.kalin, false);
  await p.reload();
  await p.click('#calisma-ac');
  assert.deepEqual(await bicim('nobet'), ['#86cafe',true]);
  assert.equal(await p.isChecked('#calisma-kalin-raporlar'), false);
  assert.equal(await p.isChecked('#calisma-kalin-egitimler'), false);
  assert.equal(await p.inputValue('#calisma-renk-tatil'), '#234567');
  await p.evaluate(() => { window.confirm = () => true; });
  await p.click('#calisma-varsayilan');
  assert.deepEqual(await bicim('nobet'), ['#ffffff',true]);
  assert.equal(await p.inputValue('#calisma-renk-tatil'), '#bfbfbf');
  assert.ok(await p.isChecked('#calisma-kalin-raporlar'));
  assert.ok(await p.isChecked('#calisma-kalin-egitimler'));
});

portalTest('Çalışma listesi: eski ortak izin biçimi otomatik izinde kalır, tarihli izin ayrı kaydedilir', async t => {
  const p = await calismaEkrani(t);
  const eskiAyar = renk => p.evaluate(renk => {
    const key = 'calisma_bicimleri_' + (auth?.currentUser?.uid || 'LOCAL');
    localStorage.setItem(key, JSON.stringify({nobetIzinleri:{renk,kalin:false},egitimler:{renk:'E0F2FE',kalin:false}}));
  },renk);
  await eskiAyar('B7DEE8');
  await p.click('#calisma-ac');
  assert.ok(await p.isChecked('#calisma-kalin-egitimler'));
  assert.equal(await p.inputValue('#calisma-renk-nobetIzinleri'), '#00b0f0');
  await p.click('#calisma-iptal');
  // Kişi eski ortak rengi zaten mavi seçtiyse de iki izin ayırt edilebilmeli.
  await eskiAyar('#00b0f0');
  await p.click('#calisma-ac');
  assert.equal(await p.inputValue('#calisma-renk-nobetIzinleri'), '#00b0f0');
  await p.fill('#calisma-renk-nobetIzinleri', '#0065fe');
  await p.click('#calisma-plan-ac');
  assert.equal(await p.inputValue('#cp-renk-otomatikNobetIzinleri'), '#b7dee8');
  assert.equal(await p.isChecked('#cp-kalin-otomatikNobetIzinleri'), false);
  await p.fill('#cp-renk-otomatikNobetIzinleri', '#abcdff');
  await p.click('#cp-geri');
  await p.click('#calisma-iptal');
  await p.click('#calisma-ac');
  await p.click('#calisma-plan-ac');
  assert.equal(await p.inputValue('#cp-renk-nobetIzinleri'), '#0065fe');
  assert.equal(await p.inputValue('#cp-renk-otomatikNobetIzinleri'), '#abcdff');
});

portalTest('Son liste: çalışma listesi hazırlanırken mazeret değişirse eski dosya indirilmez', async t => {
  const p = await calismaEkrani(t);
  const dosyalar = [];
  p.on('download', d => dosyalar.push(d.suggestedFilename()));
  await p.evaluate(() => {
    calismaExcelOlustur = () => ({xlsx:{writeBuffer:() => new Promise(resolve => {window.yazimiBitir = resolve;})}});
  });
  await p.click(sonAc);
  await p.click('#son-calisma');
  await p.click('#calisma-indir');
  await p.waitForFunction(() => !!window.yazimiBitir);
  await p.evaluate(() => {personelListesi[0].mazeretler = [2]; yazimiBitir(new Uint8Array([1]));});
  await p.waitForFunction(() => document.querySelector('#calisma-hata')?.textContent.trim() || uyarilar.length);
  assert.deepEqual(dosyalar, []);
});

portalTest('Çalışma planı: sınırın altında tarihli ve otomatik izinler ayrı renklerle gösterilir, eksik kişi uyarılır', async t => {
  const p = await calismaEkrani(t);
  const ilk = await p.evaluate(() => {
    // Kişi 1 ilk gün nöbetçi, ikinci gün nöbet ertesi. Üçüncü gün iş günü.
    personelListesi[0].mazeretler = [3];
    personelListesi[1].nobetIzinleri = [3];
    hesaplananListe._girdiImzasi = cozumGirdiImzasiOlustur();
    return kayitOku();
  });
  await p.click(sonAc);
  await p.click('#son-calisma');
  await p.click('#calisma-plan-ac');
  await p.waitForSelector('#calisma-plan[open]');
  const kisi = p.locator('#cp-kadro [data-kisi="0"]');
  await kisi.locator('.cp-izin').check();
  await kisi.locator('.cp-bakiye').fill('8');
  await p.fill('[data-kisi="1"] .cp-bakiye', '0');
  await p.click('#cp-hesapla');
  const hucre = p.locator('#cp-sonuc [data-cevir="0:3"]');
  const tarihli = p.locator('#cp-sonuc tbody tr:not(.cp-toplam)').nth(1).locator('td').nth(2);
  assert.equal(await tarihli.innerText(), 'Nöbet İzni');
  assert.equal(await tarihli.evaluate(e => getComputedStyle(e).backgroundColor), 'rgb(0, 176, 240)');
  assert.equal(await hucre.evaluate(e => getComputedStyle(e.closest('td')).backgroundColor), 'rgb(183, 222, 232)');
  assert.match(await hucre.innerText(), /Nöbet İzni/);
  assert.match(await p.textContent('#cp-uyari'), /kişi eksik/);
  assert.ok(await p.isEnabled('#cp-indir'));
  await hucre.click();
  assert.match(await hucre.innerText(), /07:45-16:15/);
  assert.equal(await tarihli.innerText(), 'Nöbet İzni');
  await hucre.click();
  assert.match(await hucre.innerText(), /Nöbet İzni/);
  await gorunum(p, 'calisma-plani', 390, '#calisma-plan');
  const bekle = p.waitForEvent('download');
  await p.click('#cp-indir');
  const {model} = JSON.parse(readFileSync(await (await bekle).path(), 'utf8'));
  assert.deepEqual([model.sayilar.nobetIzinleri,model.sayilar.otomatikNobetIzinleri],[1,1]);
  assert.deepEqual(model.satirlar.slice(0,2).map(s => s.gunler[2].renk), ['B7DEE8','00B0F0']);
  assert.deepEqual(await p.evaluate(() => [personelListesi[0].mazeretler, personelListesi[1].nobetIzinleri, kayitOku()]), [[3],[3],ilk]);
});

portalTest('Çalışma planı: yalnız seçili ayın doğrulanmış izin tercihleri kullanılır ve yenileme hatası eski izinleri temizler', async t => {
  const p = await sonListeEkrani(t);
  await p.evaluate(() => {
    auth = {currentUser:{uid:'yonetici',isAnonymous:false}};
    window.sorgu = {};
    db = {collection(ad) {
      if (ad !== 'mesai_tercihleri') throw Error('Beklenmeyen koleksiyon');
      return {
        where(k, op, v) { if (op === '==') sorgu[k]=v; return this; },
        async get({source}) {
          if (source !== 'server' || window.kesildi) throw Error('Bağlantı yok');
          const tercihler = [
            {ad:'KİŞİ 1',tercih:'izin'}, {ad:'Kişi 2',tercih:'mesai'},
            {ad:'Kişi 3',tercih:'izin',ay:1}, {ad:'Kişi 4',tercih:'izin'}, {ad:'Kişi 4',tercih:'mesai'}
          ];
          return {docs:tercihler.map(t=>({data:()=>({yil:2027,ay:2,...t})}))};
        }
      };
    }};
  });
  await p.click('#calisma-ac');
  await p.click('#calisma-plan-ac');
  await p.waitForSelector('#cp-tercih:has-text("1 kişi izin istiyor")');
  assert.deepEqual(await p.evaluate(()=>sorgu),{yil:2027,ay:2});
  assert.equal(await p.locator('.cp-izin:checked').count(),1);
  assert.ok(await p.isChecked('[data-kisi="0"] .cp-izin'));
  assert.equal(await p.inputValue('[data-kisi="0"] .cp-once'),'2');
  await p.click('#cp-hesapla');
  assert.ok(await p.isEnabled('#cp-indir'));
  await p.evaluate(()=>{ window.kesildi=true; });
  await p.click('#cp-yenile');
  await p.waitForSelector('#cp-tercih:has-text("doğrulanamadı")');
  assert.equal(await p.locator('.cp-izin:checked').count(),0);
  assert.ok(await p.isDisabled('#cp-indir'));
});

portalTest('Çalışma planı: bozuk şablon seçilirse eski önizleme indirilemez', async t => {
  const p = await sonListeEkrani(t);
  const dosyalar = [];
  p.on('download', d => dosyalar.push(d.suggestedFilename()));
  await p.click('#calisma-ac');
  await p.click('#calisma-plan-ac');
  await p.click('#cp-hesapla');
  assert.ok(await p.isEnabled('#cp-indir'));
  await p.setInputFiles('#cp-dosya', {
    name:'bozuk.xlsm', mimeType:'application/vnd.ms-excel.sheet.macroEnabled.12', buffer:Buffer.from('bozuk')
  });
  await p.waitForSelector('#cp-hata:has-text("Şablon okunamadı")');
  assert.ok(await p.isDisabled('#cp-indir'));
  assert.deepEqual(dosyalar, []);
});

portalTest('Son liste: önizleme ve düzenleyicide hafta sonları ve farklı gün tipi seçilmiş resmî tatiller gri', async t => {
  const p = await sonListeEkrani(t);
  await p.evaluate(() => {
    resmiTatiller = [{gun:1,tip:'cum'}, {gun:6,tip:'prs'}];
    hesaplananListe._girdiImzasi = cozumGirdiImzasiOlustur();
    onizlemeGuncelle();
  });
  await p.click(sonAc);
  for (const tablo of ['#preview-tbody', '#son-izgara tbody']) {
    const renk = gun => p.locator(tablo + ' tr').nth(gun-1).locator('td').last()
      .evaluate(e => getComputedStyle(e).backgroundColor);
    for (const gun of [1,6,7]) assert.equal(await renk(gun), 'rgb(191, 191, 191)');
    assert.notEqual(await renk(5), 'rgb(191, 191, 191)');
  }
});

portalTest('Son liste: sürükle, geri al, dokunarak takas, iptal ve KVC sınırı', async t => {
  const p = await sonListeEkrani(t);
  const ilk = await p.evaluate(() => kayitOku());
  await p.click(sonAc);
  await p.dragAndDrop(sonHucre(1,0),sonHucre(4,1));
  await gorunum(p,'son-liste',1100,'#son-liste');
  assert.equal(await p.innerText(sonHucre(1,0)), 'Kişi 11');
  assert.equal(await p.innerText(sonHucre(4,1)), 'Kişi 1');
  assert.match(await p.innerText('#son-secim'), /Kişi 11 → 1. gün \(Pzr\), KVC.*Kişi 1 → 4. gün \(Prş\), Mavi Kod #1/);
  assert.equal(await p.locator('#son-izgara .degisti').count(), 2);
  assert.equal(await p.innerText('#son-sorun'), '');
  await p.click('#son-ozet');
  const ozet = await p.locator('#son-kisiler tbody tr').first().locator('td').allTextContents();
  assert.deepEqual(ozet.slice(1,8), ['3/3','1/0','0/0','0/0','0/1','4','32s']);
  assert.match(ozet[8], /Mavi Kod: 1 · KVC: 3/);
  await p.click('#son-geri');
  assert.equal(await p.innerText(sonHucre(1,0)), 'Kişi 1');
  assert.equal(await p.isDisabled('#son-uygula'), true);
  await p.tap(sonHucre(1,2));
  await p.tap(sonHucre(4,1));
  assert.match(await p.innerText('#son-sorun'), /1\. gün.*KVC.*en fazla 2/);
  assert.equal(await p.isDisabled('#son-uygula'), true);
  await p.click('#son-geri');
  await p.tap(sonHucre(1,0));
  await p.tap(sonHucre(1,2));
  assert.equal(await p.innerText(sonHucre(1,0)), 'Kişi 3');
  assert.equal(await p.isEnabled('#son-uygula'), true);
  await p.click('#son-iptal');
  await p.waitForSelector('#son-liste', {state:'detached'});
  assert.deepEqual(await p.evaluate(() => kayitOku()), ilk);
  assert.equal(await p.evaluate(() => hesaplananListe.atanan[1][0]), 1);
  await p.click(sonAc);
  await p.click(sonHucre(1,0));
  await p.click(sonHucre(4,1));
  await p.click('#son-uygula');
  assert.deepEqual(await p.evaluate(() => [cozumGecerliMi(),hedeflerBayatMi(),window.ortoolsIstatistikler,
    hesaplananListe.kisiAtama[1].gunler,hesaplananListe.kisiAtama[1].gorevSayilari,atananlar[1][0]]),
    [true,false,null,[4,8,15,22],{'Mavi Kod':1,KVC:3},11]);
  assert.deepEqual(await p.evaluate(() => kayitOku().personelListesi), ilk.personelListesi);
  assert.equal(await p.evaluate(() => kayitOku().sonucSnapshot.elleDuzenlendi), true);
  assert.equal(await p.isHidden('#onizleme-otomatik'), true);
  assert.equal(await p.locator('#preview-tbody tr:first-child td').nth(2).textContent(), 'Kişi 11');
  await p.evaluate(() => { window.confirm = () => false; });
  await p.click('#step-6 .btn-primary');
  assert.equal(await p.evaluate(() => hesaplananListe.atanan[1][0]), 11);
});

portalTest('Son liste: iki başlıklı YEDH tablosundaki 248 atama doğru sütunlarda kaydetmeden önizlenir', async t => {
  const {p} = await sayfa(t, '/index.html');
  await p.evaluate(async () => {
    await yukle({yil:2027, ay:1});
    document.getElementById('inp-gunluk').value = 8;
    gorevler = ['AMELİYATHANE','AMELİYATHANE','AMELİYATHANE','KVC','MAVİ KOD','MAVİ KOD','AMATEM','2 EYLÜL']
      .map((ad, i) => normalizeLoadedGorev({ad, ozel:true}, i));
    personelListesi = Array.from({length:56}, (_, i) => normalizeLoadedPersonel({id:i+1, ad:'Kişi ' + (i+1)}));
    // 21 Ocak'ta ikinci Ameliyathane ve F Blok Mavi Kod görevleri.
    kurallar = [{tur:'ayri', p1:50, p2:54}];
    goStep(6);
    window.kayitOku = () => localStorage.getItem(getStorageKey('LOCAL',2027,1));
  });
  const ilk = await p.evaluate(() => kayitOku());
  const gunler = ['CUMA','CUMARTESİ','PAZAR','PAZARTESİ','SALI','ÇARŞAMBA','PERŞEMBE'];
  const atamalar = Array.from({length:31}, (_, i) =>
    Array.from({length:8}, (_, j) => 'Kişi ' + ((i*8+j)%56+1)));
  const tablo = [
    'TARİH \tGÜNLER\t1.\t2.\t3.\tKVC\tTARİH \tGÜNLER\tYEDH D BLOK\tYEDH F BLOK\tAMATEM MAVİ KOD\tİKİ EYLÜL-HİPERBARİK',
    '\t'.repeat(8) + 'B - C - D BLOKLAR\tA - E - F  BLOKLAR\t\tMAVİ KOD',
    ...atamalar.map((adlar, i) => {
      const tarih = [String(i+1).padStart(2,'0')+'.01.2027', gunler[i%7]];
      return [...tarih, ...adlar.slice(0,4), ...tarih, ...adlar.slice(4)].join('\t');
    })
  ].join('\r\n');
  await p.click(sonExcel);
  await p.fill('#son-metin', tablo);
  await p.click('#son-oku');
  assert.equal(await p.textContent('#son-excel-hata'), '');
  assert.ok(await p.isVisible('#son-incele'));
  assert.deepEqual(await p.locator('#son-izgara button').allTextContents(), atamalar.flat());
  assert.ok(await p.isEnabled('#son-uygula'));
  await p.click(sonHucre(21,5));
  await p.click(sonHucre(21,3));
  assert.match(await p.innerText('#son-sorun'), /21\. gün.*Kişi 50.*AMELİYATHANE.*Kişi 54.*KVC.*ayrı çalışma/);
  assert.ok(await p.isDisabled('#son-uygula'));
  await p.click('#son-geri');
  assert.ok(await p.isEnabled('#son-uygula'));
  assert.doesNotMatch(await p.innerText('#son-sorun'), /ayrı çalışma/);
  assert.deepEqual(await p.evaluate(() => [hesaplananListe, kayitOku()]), [null, ilk]);
});

portalTest('Son liste: çözümsüz aya Excel yapıştırma, gerçek gün ve görevlerle arşiv, tekrar kayıt ve yükleme', async t => {
  const p = await sonListeEkrani(t, false);
  const satirlar = Array.from({length:28}, (_, i) => [
    String(i+1).padStart(2,'0')+'.02.2027', ['Pzt','Sal','Çar','Per','Cum','Cmt','Paz'][i%7],
    ...[1,2,3].map(s => 'Kişi ' + (i%7*3+s))
  ]);
  [satirlar[0][2],satirlar[3][3]] = [satirlar[3][3],satirlar[0][2]];
  const tablo = 'Tarih\tGün\tKVC\tMavi Kod #1\tMavi Kod #2\n' + satirlar.map(s => s.join('\t')).join('\n');
  await p.click(sonExcel);
  await gorunum(p,'son-liste-yapistir',390,'#son-liste');
  await p.fill('#son-metin',tablo.replace('Kişi 2\t','<img src=x>\t'));
  await p.click('#son-oku');
  assert.match(await p.innerText('#son-excel-hata'), /1. gün.*<img src=x>.*bulunamadı/);
  assert.equal(await p.locator('#son-excel-hata img').count(),0);
  await p.fill('#son-metin',tablo.replace('Kişi 2\t','Kişi 3\t'));
  await p.click('#son-oku');
  assert.match(await p.innerText('#son-sorun'), /Kişi 3: 1. günde 2 atama/);
  assert.equal(await p.isDisabled('#son-uygula'),true);
  assert.ok(await p.isDisabled('#son-calisma'));
  await p.click('#son-aktar');
  await p.fill('#son-metin',tablo);
  await p.click('#son-oku');
  await gorunum(p,'son-liste',390,'#son-liste');
  assert.equal(await p.isEnabled('#son-uygula'),true);
  assert.deepEqual(await p.evaluate(() => [hesaplananListe, kayitOku().sonucSnapshot]), [null,null]);
  await p.click('#son-uygula');
  assert.deepEqual(await p.evaluate(() => nobetExcelOzeti(hesaplananListe,2027,2).aylik.satirlar[0]),
    ['Kişi 1',3,1,0,0,0,4,32,3,1,4]);
  assert.deepEqual(await p.evaluate(() => kayitOku().personelListesi[0].yillikGecmis[2027][2]), {cmt:19});
  const ara = '#step-6 [onclick="cizelgeyiGecmiseKaydet()"]';
  await p.click(ara);
  await p.click(ara);
  const ay = {hici:3,prs:1,cum:0,cmt:0,pzr:0,gorevler:{KVC:3,'Mavi Kod':1}};
  assert.deepEqual(await p.evaluate(() => kayitOku().personelListesi[0].yillikGecmis[2027]),
    {1:{hici:2,gorevler:{KVC:2}},2:ay});
  await p.reload();
  assert.ok(await p.evaluate(() => cozumGecerliMi()),'Son liste yenilemede korunmalı.');
  assert.deepEqual(await p.evaluate(() => [cozumGecerliMi(),hesaplananListe._elleDuzenlendi,
    hesaplananListe.kisiAtama[11].tipSayilari,personelListesi[0].yillikGecmis[2027][2],
    nobetExcelOzeti(hesaplananListe,2027,2).yillik.satirlar[0].slice(1,11)]),
    [true,true,{hici:0,prs:3,cum:0,cmt:0,pzr:1},ay,[5,1,0,0,0,6,48,5,1,6]]);
});

portalTest('Son liste: Excel’de 2 ve 4. gün nöbetleri uyarı ve onayla yalnız bu listeye uygulanır', async t => {
  const p = await sonListeEkrani(t);
  const tablo = await p.evaluate(() => {
    const satirlar = Object.values(atananlar).map(s => Object.values(s).map(id => 'Kişi ' + id));
    satirlar[3][0] = 'Kişi 4';
    window.onaylar = [];
    window.confirm = mesaj => { onaylar.push(mesaj); return false; };
    return satirlar.map(s => s.join('\t')).join('\n');
  });
  await p.click(sonExcel);
  await p.fill('#son-metin', tablo);
  await p.click('#son-oku');
  const uyari = await p.innerText('#son-sorun');
  assert.match(uyari, /Ara gün uyarısı/);
  assert.match(uyari, /Kişi 4.*2-4\. günler arasında 1 boş gün.*2/);
  assert.doesNotMatch(uyari, /çakışma/);
  assert.ok(await p.isEnabled('#son-uygula'));
  await p.click('#son-uygula');
  assert.match(await p.evaluate(() => onaylar[0]), /Kişi 4.*2-4/);
  assert.ok(await p.isVisible('#son-liste'));
  assert.deepEqual(await p.evaluate(() => [hesaplananListe.atanan[4][0], kayitOku().sonucSnapshot.atanan[4][0]]), [10,'10']);
  await p.evaluate(() => { window.confirm = () => true; });
  await p.click('#son-uygula');
  await p.waitForSelector('#son-liste', {state:'detached'});
  await p.click('#step-6 [onclick="cizelgeyiGecmiseKaydet()"]');
  await p.reload();
  assert.deepEqual(await p.evaluate(() => [
    hesaplananListe.kisiAtama[4].gunler, nobetExcelOzeti(hesaplananListe,2027,2).aylik.satirlar[3][6],
    personelListesi[3].yillikGecmis[2027][2].gorevler.KVC, document.getElementById('inp-aragun').value,
    araGunIstisnalari, manuelAtamalar
  ]), [[2,4,9,16,23],5,5,'2',[],[]]);
});

portalTest('Son liste: sabitler, görev yetkisi, izin ve ardışık gün yasağı korunur, eski taslak uygulanamaz', async t => {
  const p = await sonListeEkrani(t);
  await p.evaluate(() => {
    manuelAtamalar = [{gun:1, personelId:1, gorevId:0, mazeretOnayli:true}];
    personelListesi[0].raporlar = [1];
    personelListesi[1].mazeretler = [2];
    personelListesi[3].yetkiliGorevler = ['KVC'];
    kurallar = [{tur:'birlikte',kisiler:[1,2],politika:'hard'}];
    hesaplananListe._girdiImzasi = cozumGirdiImzasiOlustur();
    kaydet();
  });
  await p.click(sonAc);
  assert.equal(await p.isDisabled(sonHucre(1,0)),true);
  assert.equal(await p.innerText('#son-sorun'),'');
  await p.click(sonHucre(1,2));
  await p.click(sonHucre(6,2));
  assert.match(await p.innerText('#son-sorun'), /Kişi 3.*6-8\. günler arasında 1 boş gün/);
  assert.ok(await p.isEnabled('#son-uygula'));
  await p.click(sonHucre(1,1));
  await p.click(sonHucre(2,0));
  const hata = await p.innerText('#son-sorun');
  assert.match(hata,/2. gün.*Kişi 2.*mazeretli/);
  assert.match(hata,/Kişi 4.*yetkili değil/);
  assert.match(hata,/Kişi 1 \+ Kişi 2.*birlikte/);
  assert.ok(await p.isDisabled('#son-uygula'));
  await p.click('#son-geri');
  assert.ok(await p.isEnabled('#son-uygula'));
  await p.click('#son-geri');
  assert.equal(await p.innerText('#son-sorun'),'');
  await p.click(sonHucre(1,2));
  await p.click(sonHucre(7,2));
  assert.match(await p.innerText('#son-sorun'), /7-8. günler arasında 2 boş gün/);
  assert.ok(await p.isDisabled('#son-uygula'));
  await p.click('#son-geri');
  await p.click(sonHucre(2,1));
  await p.click(sonHucre(2,2));
  assert.equal(await p.isEnabled('#son-uygula'),true);
  await p.evaluate(() => {personelListesi[1].mazeretler.push(7);});
  await p.click('#son-uygula');
  assert.match(await p.evaluate(() => uyarilar.at(-1)), /Dönem veya liste değişti/);
  assert.equal(await p.evaluate(() => kayitOku().sonucSnapshot.atanan[2][1]),'5');
  await p.keyboard.press('Escape');
  await p.evaluate(() => {
    hesaplananListe._kismiCozum = true;
    hesaplananListe._girdiImzasi = cozumGirdiImzasiOlustur();
  });
  await p.click(sonAc);
  assert.match(await p.evaluate(() => uyarilar.at(-1)), /tam bir liste/);
  assert.equal(await p.isVisible('#son-liste'),false);
});

portalTest('Son liste: yalnız isimleri içeren yapıştırma sabit nöbeti ve açıkça girilen sınırları geçemez', async t => {
  const p = await sonListeEkrani(t);
  const tablo = await p.evaluate(() => {
    manuelAtamalar = [{gun:1, personelId:1, gorevId:0}];
    personelListesi[1].sabitler = [1];
    gorevKisitlamalari[0].gunTipiDagilimi = {hici:3, pzr:1, prs:0};
    gorevKisitlamalari[1].nobetSayisi = {min:4,max:5};
    gorevHavuzlari = {'Mavi Kod':personelListesi.map(p => p.id)};
    gorevHavuzSinirlari = {'Mavi Kod':{max:4}};
    hesaplananListe._girdiImzasi = cozumGirdiImzasiOlustur();
    kaydet();
    return Object.values(atananlar).map(slots => Object.values(slots).map(id => 'Kişi '+id));
  });
  await p.click(sonExcel);
  const atamalar = structuredClone(tablo);
  [atamalar[0][0],atamalar[3][0]] = [atamalar[3][0],atamalar[0][0]];
  atamalar[0][1] = 'Kişi 11';
  await p.fill('#son-metin',atamalar.map(s => s.join('\t')).join('\n'));
  await p.click('#son-oku');
  const hata = await p.innerText('#son-sorun');
  assert.match(hata,/1. gün.*Kişi 1 için sabit atama/);
  assert.match(hata,/Kişi 2: 1. gün sabit nöbeti eksik/);
  assert.match(hata,/Kişi 2: 3 atama var. Kişi kartındaki sınır: 4–5/);
  assert.match(hata,/Kişi 1 \/ KVC: Prş sınırı 0/);
  assert.match(hata,/Kişi 11 \/ Mavi Kod: 5 atama var. Yedek sınırı: en fazla 4/);
  assert.equal(await p.isDisabled('#son-uygula'),true);
  await p.click('#son-geri');
  assert.equal(await p.innerText('#son-sorun'),'');
  assert.equal(await p.evaluate(() => kayitOku().sonucSnapshot.atanan[1][0]), '1');
});

portalTest('Son liste: kısmi önizleme ancak tam Excel ve açık onayla değiştirilir', async t => {
  const p = await sonListeEkrani(t);
  const tablo = await p.evaluate(() => {
    const metin = Object.values(atananlar).map(s => Object.values(s).map(id => 'Kişi '+id).join('\t')).join('\n');
    delete hesaplananListe.atanan[1][1];
    hesaplananListe._kismiCozum = true;
    hesaplananListe._optimumKanitlandi = true;
    hazirlikKismiCozumOnayi = {analizId:'eski'};
    onizlemeGuncelle();
    kaydet();
    window.confirm = () => false;
    return metin;
  });
  await p.click(sonExcel);
  await p.fill('#son-metin',tablo);
  await p.click('#son-oku');
  await p.click('#son-uygula');
  assert.ok(await p.isVisible('#son-liste'));
  assert.equal(await p.evaluate(() => kayitOku().sonucSnapshot.kismiCozum),true);
  await p.evaluate(() => {window.confirm = () => true;});
  await p.click('#son-uygula');
  assert.deepEqual(await p.evaluate(() => [hazirlikKismiCozumOnayi, hesaplananListe._kismiCozum,
    hesaplananListe._optimumKanitlandi, kayitOku().sonucSnapshot.atanan[1][1]]), [null,false,false,'2']);
  assert.equal(await p.locator('#kismi-cozum-onizleme-uyari').count(),0);
});

async function kisitEkrani(t) {
  const {p} = await sayfa(t, '/index.html');
  await p.setViewportSize({width: 1180, height: 960});
  await p.evaluate(() => {
    document.getElementById('login-screen').style.display = 'none';
    document.getElementById('main-app').style.display = 'block';
    document.getElementById('step-1').classList.remove('active');
    document.getElementById('step-4').classList.add('active');
    getYilAy = () => ({yil: 2027, ay: 1});
    document.getElementById('inp-aragun').value = '2';
    personelListesi = Array.from({length:7}, (_, i) => ({id:i+1, ad:'Test ' + (i+1)}));
    gorevler = [{ad:'KVC',ozel:true}, {ad:'Ameliyathane',ozel:true}];
    window.kayitlar = 0;
    kaydet = () => { window.kayitlar++; };
    selectleriGuncelle();
  });
  return p;
}

portalTest('Kısıt kartı fareyle ikinci sıradan sona taşınır, gruplama ve oklar planı değiştirmez', async t => {
  const p = await kisitEkrani(t);
  const imza = await p.evaluate(() => {
    gorevKisitlamalari = ['Ameliyathane','KVC','Ameliyathane','KVC'].map((gorevAdi,i) => ({
      personelId:i+1, gorevAdi, exclusive:false, ...(i === 1 ? {nobetSayisi:{min:4,max:5}} : {})
    }));
    hedeflerImzasi = cozumGirdiImzasiOlustur();
    aktifPlanHash = 'test-plani';
    gorevKisitlamaListesiGuncelle();
    document.querySelector('#gorev-kisitlama-liste').scrollIntoView({block:'center'});
    return hedeflerImzasi;
  });
  const isimler = () => p.locator('.kisit-ad').allTextContents();
  const tasima = async (bas, son, iptal = false) => {
    const kaynak = await p.locator('.kisit-ad').nth(bas).boundingBox();
    const hedef = await p.locator('.kisit-kart').nth(son).boundingBox();
    await p.mouse.move(kaynak.x + 4, kaynak.y + 5);
    await p.mouse.down();
    await p.mouse.move(hedef.x + 100, hedef.y + hedef.height * (son > bas ? .85 : .15), {steps:8});
    assert.equal(await p.locator('.kisit-surukleme').count(), 1);
    if (iptal) await p.keyboard.press('Escape');
    await p.mouse.up();
    assert.equal(await p.locator('.kisit-surukleme, [data-birak], .tasiniyor').count(), 0);
  };
  await tasima(1,3,true);
  assert.equal(await p.evaluate(() => kayitlar),0);
  await tasima(1,3);
  assert.deepEqual(await isimler(), ['Test 1','Test 3','Test 4','Test 2']);
  assert.deepEqual(await p.evaluate(() => veriPaketiOlustur(2027,1).kisitlamaSirasi), ['1','3','4','2']);
  await tasima(3,0);
  await p.click('#kisitlama-araclar button');
  assert.deepEqual(await isimler(), ['Test 2','Test 4','Test 1','Test 3']);
  await p.getByRole('button', {name:'Test 2 aşağı taşı'}).press('Enter');
  assert.deepEqual(await isimler(), ['Test 4','Test 2','Test 1','Test 3']);
  assert.deepEqual(await p.evaluate(() => [kayitlar,cozumGirdiImzasiOlustur(),hedeflerBayatMi(),aktifPlanHash]),[4,imza,false,'test-plani']);
  await p.locator('.kisit-kart input').first().check();
  assert.equal(await p.evaluate(() => gorevKisitlamalari[3].exclusive),true);
  await p.locator('.kisit-sil').nth(2).click();
  assert.deepEqual(await isimler(), ['Test 4','Test 2','Test 3']);
  assert.deepEqual(await p.evaluate(() => gorevKisitlamalari.map(k => k.personelId)),[2,3,4]);
  await p.locator('.kisit-kart').nth(1).getByText('Düzenle').click();
  assert.equal(await p.inputValue('#kisitlama-personel'),'2');
  assert.equal(await p.inputValue('#kisitlama-max'),'5');
  await p.fill('#kisitlama-max','');
  await p.click('#kisitlama-kaydet');
  assert.deepEqual(await p.evaluate(() => gorevKisitlamalari[0].nobetSayisi),{min:4,max:4});
  assert.deepEqual(await isimler(), ['Test 4','Test 2','Test 3']);
});

portalTest('Hedefler ana görevleri iki tabloda aynı sıraya dizer ve düzenlemeyi doğru kişiye uygular', async t => {
  const p = await kisitEkrani(t);
  const imza = await p.evaluate(() => {
    document.getElementById('step-4').classList.remove('active');
    document.getElementById('step-5').classList.add('active');
    for (const kisi of personelListesi) kisi.hedef = {hici:2,prs:0,cum:1,cmt:1,pzr:0};
    personelListesi[2].hedef = {hici:2,prs:1,cum:1,cmt:0,pzr:0};
    gorevKisitlamalari = [
      {personelId:1, gorevAdi:'Ameliyathane'},
      {personelId:'3', gorevAdi:'KVC #1', tasmaGorevi:'Ameliyathane'},
      {personelId:4, gorevAdi:'Ameliyathane'},
      {personelId:6, gorevAdi:'KVC #2'}
    ];
    kisitlamaSirasi = ['6','1','3','4'];
    gorevHavuzlari = {KVC:[2]};
    ozelGorevSectionGuncelle();
    hedeflerImzasi = cozumGirdiImzasiOlustur();
    aktifPlanHash = 'plan';
    hedefTablosuGuncelle();
    ozelGorevSectionGuncelle();
    return hedeflerImzasi;
  });
  const sira = () => p.evaluate(() =>
    ['hedef-tbody','ozel-gorev-tbody'].map(id => Array.from(document.getElementById(id).rows, tr =>
      tr.querySelector('th')?.textContent || tr.cells[0].textContent.match(/Test \d+/)?.[0])));
  const beklenen = ['KVC · 2 kişi','Test 6','Test 3','Ameliyathane · 2 kişi','Test 1','Test 4',
    'Diğer personel · 3 kişi','Test 2','Test 5','Test 7'];
  assert.deepEqual(await sira(), [beklenen, beklenen]);
  assert.match(await p.locator('#hedef-ozet details').textContent(), /en az 2 nöbet farkı olan 1 kişi\s*Test 3/);
  assert.match(await p.locator('#hedef-tbody tr[data-personel-idx="2"]').textContent(), /Hafta içi 3 · Hafta sonu 1/);
  assert.match(await p.locator('#hedef-tbody tr[data-personel-idx="5"]').textContent(), /Hafta içi 2 · Hafta sonu 2/);
  assert.deepEqual(await p.evaluate(() => [kayitlar,cozumGirdiImzasiOlustur(),aktifPlanHash]), [0,imza,'plan']);
  await p.locator('#hedef-tbody .editable-cell').first().click();
  await p.fill('#hedef-tbody input', '3');
  await p.press('#hedef-tbody input', 'Enter');
  assert.equal(await p.locator('#hedef-ozet details').count(), 0);
  assert.deepEqual(await p.evaluate(() => [personelListesi.map(k => k.hedef.hici), Object.keys(kilitliHedefler)]),
    [[2,2,2,2,2,3,2],['6']]);
  await p.locator('#hedef-tbody .kilit-btn').first().click();
  assert.deepEqual(await p.evaluate(() => kilitliHedefler), {});
  const ilk = p.locator('#ozel-gorev-tbody input[data-gorev="KVC"]').first();
  await ilk.fill('5');
  await ilk.blur();
  assert.deepEqual(await p.evaluate(() => gorevKotaOverrides), {'6':{KVC:5}});
  assert.deepEqual(await p.locator('#ozel-gorev-tbody .badge').allTextContents(), ['5/5',...Array(6).fill('0/4')]);
  assert.deepEqual(await sira(), [beklenen, beklenen]);
  p.once('dialog', d => d.accept());
  const baska = p.locator('#ozel-gorev-tbody input[data-gorev="Ameliyathane"]').first();
  await baska.fill('1');
  await baska.blur();
  const yeni = ['Ameliyathane · 2 kişi','Test 1','Test 4','KVC · 1 kişi','Test 3',
    'Diğer personel · 4 kişi','Test 2','Test 5','Test 6','Test 7'];
  assert.deepEqual(await sira(), [yeni, yeni]);
  await p.evaluate(() => { gorevKisitlamalari = []; hedefTablosuGuncelle(); ozelGorevSectionGuncelle(); });
  const duz = Array.from({length:7}, (_, i) => 'Test ' + (i+1));
  assert.deepEqual(await sira(), [duz, duz]);
});

async function kotaEkrani(t) {
  const p = await kisitEkrani(t);
  await p.evaluate(() => {
    document.getElementById('step-4').classList.remove('active');
    document.getElementById('step-5').classList.add('active');
    currentStep = 5;
    document.getElementById('inp-gunluk').value = '2';
    // Her iki görevde de üçer kişi sırayla Ocak ayının 31 gününü dolduruyor.
    personelListesi = personelListesi.slice(0,6);
    const hedefler = personelListesi.map((kisi, i) => {
      const rol = i < 3 ? 'KVC' : 'Ameliyathane';
      const gunler = {};
      kisi.hedef = {hici:0,prs:0,cum:0,cmt:0,pzr:0};
      for (let gun = i % 3 + 1; gun <= 31; gun += 3) {
        gunler[gun] = rol;
        kisi.hedef[getGunTipi(2027,1,gun)]++;
      }
      const toplam = Object.keys(gunler).length;
      kisi.gorevKotalari = {[rol]:toplam};
      return {
        id:kisi.id, hedef_toplam:toplam, adalet:{hedef_rol_gunleri:gunler},
        ...Object.fromEntries(Object.entries(kisi.hedef).map(([tip,n]) => ['hedef_' + tip,n]))
      };
    });
    window.yanit = {basari:true, planHash:'yeni', hedefler};
    ozelGorevSectionGuncelle();
    hedeflerImzasi = cozumGirdiImzasiOlustur();
    aktifPlanHash = 'eski';
    hedefTablosuGuncelle();
  });
  return p;
}

portalTest('Otomatik kotadan değeri değiştirmeden çıkınca sıfır dahil hiçbir kota kilitlenmez', async t => {
  const p = await kotaEkrani(t);
  const imza = await p.evaluate(() => hedeflerImzasi);
  for (const [rol,deger] of [['KVC','11'],['Ameliyathane','0']]) {
    const hucre = p.locator(`#ozel-gorev-tbody input[data-personel-idx="0"][data-gorev="${rol}"]`);
    assert.equal(await hucre.inputValue(), deger);
    await hucre.focus();
    await hucre.blur();
    await hucre.fill(deger);
    await hucre.blur();
    assert.deepEqual(await p.evaluate(eskiImza =>
      [gorevKotaOverrides,kayitlar,aktifPlanHash,hedeflerBayatMi(),cozumGirdiImzasiOlustur() === eskiImza], imza),
      [{},0,'eski',false,true]);
  }
});

portalTest('Kotaları Yeniden Dağıt hedef çözücüyü çağırır ve elle girilen kotayı yalnız onaylı işlem başarılıysa siler', async t => {
  const p = await kotaEkrani(t);
  await p.evaluate(() => {
    window.istekler = [];
    window.onaylar = window.yerel = 0;
    window.onay = window.hata = false;
    window.confirm = () => { window.onaylar++; return window.onay; };
    ozelGorevKotalariniDagit = () => { window.yerel++; };
    authFetch = async (adres,ayar) => {
      window.istekler.push([adres.split('/').pop(),JSON.parse(ayar.body).gorevKotaOverrides]);
      return {ok:true,status:200,json:async () => window.hata
        ? {basari:false,durum:'INFEASIBLE',mesaj:'Çözüm bulunamadı'} : window.yanit};
    };
  });
  const hucre = p.locator('#ozel-gorev-tbody input[data-personel-idx="0"][data-gorev="KVC"]');
  const dagit = async () => {
    await p.getByRole('button',{name:'Kotaları Yeniden Dağıt'}).click();
    await p.waitForFunction(() => !kotaDagitimAktif && !hedefHesaplamaAktif);
    return p.evaluate(() => [window.onaylar,window.istekler,window.yerel,gorevKotaOverrides]);
  };
  const istek = ['nobet_hedef_hesapla',{}];
  assert.deepEqual(await dagit(), [0,[istek],0,{}]);
  assert.equal(await p.evaluate(() => aktifPlanHash), 'yeni');
  await hucre.fill('10');
  await hucre.blur();
  const elle = {'1':{KVC:10}};
  assert.deepEqual(await p.evaluate(() => gorevKotaOverrides), elle);
  assert.deepEqual(await dagit(), [1,[istek],0,elle]);
  assert.equal(await hucre.inputValue(), '10');
  await p.evaluate(() => { window.onay = window.hata = true; });
  assert.deepEqual(await dagit(), [2,[istek,istek],0,elle]);
  assert.equal(await hucre.inputValue(), '10');
  await p.evaluate(() => {
    window.hata = false;
    delete window.yanit.hedefler[0].adalet.hedef_rol_gunleri[1];
  });
  assert.deepEqual(await dagit(), [3,[istek,istek,istek],0,elle]);
  assert.equal(await hucre.inputValue(), '10');
  await p.evaluate(() => { window.yanit.hedefler[0].adalet.hedef_rol_gunleri[1] = 'KVC'; });
  assert.deepEqual(await dagit(), [4,[istek,istek,istek,istek],0,{}]);
  assert.equal(await hucre.inputValue(), '11');
  assert.deepEqual(await p.evaluate(() => [aktifPlanHash,hedeflerBayatMi()]), ['yeni',false]);
});

portalTest('Hedef yanıtı beklenirken açık hücreye yazılan kota eski yanıtla silinmez', async t => {
  const p = await kotaEkrani(t);
  await p.evaluate(() => {
    authFetch = () => new Promise(resolve => {
      window.tamamla = () => resolve({ok:true,status:200,json:async () => window.yanit});
    });
  });
  await p.getByRole('button',{name:'Kotaları Yeniden Dağıt'}).click();
  await p.waitForFunction(() => window.tamamla && hedefHesaplamaAktif);
  const hucre = p.locator('#ozel-gorev-tbody input[data-personel-idx="0"][data-gorev="KVC"]');
  await hucre.fill('9');
  await p.evaluate(() => window.tamamla());
  await p.waitForFunction(() => !kotaDagitimAktif && !hedefHesaplamaAktif);
  assert.equal(await hucre.inputValue(), '9');
  assert.deepEqual(await p.evaluate(() => [gorevKotaOverrides, aktifPlanHash, hedeflerBayatMi()]),
    [{'1':{KVC:9}},null,true]);
});

portalTest('Çakışan tek kotayı düzeltmek önceki engeli kaldırır ve diğer elle girilen değerleri korur', async t => {
  const p = await kotaEkrani(t);
  await p.evaluate(() => {
    gorevKisitlamalari = [
      {personelId:'2', gorevAdi:'KVC', nobetSayisi:{min:6,max:7}},
      {personelId:3, gorevAdi:'KVC', nobetSayisi:{min:6,max:7}, tasmaGorevi:'Ameliyathane'},
      {personelId:1, gorevAdi:'KVC', nobetSayisi:{min:6,max:7}}
    ];
    kisitlamaIstisnalari = [{personelId:1, gun:1, istisnaGorev:'Ameliyathane'}];
    gorevKotaOverrides = {'1':{KVC:5}, '2':{KVC:5, Ameliyathane:0}, '3':{KVC:5}};
    for (const kisi of personelListesi.slice(0,3)) kisi.gorevKotalari.KVC = 5;
    hazirlikKapasiteSonucu = {durum:'INFEASIBLE',_hedefModeliHatasi:true};
    ozelGorevSectionGuncelle();
  });
  const uyarilar = p.locator('#kota-cakismalari');
  assert.equal(await uyarilar.locator('button').count(),1);
  assert.match(await uyarilar.textContent(), /Test 2.*KVC.*5.*6–7/);
  await uyarilar.getByRole('button',{name:'KVC kotasını 6 yap'}).click();
  const elle = {'1':{KVC:5}, '2':{KVC:6, Ameliyathane:0}, '3':{KVC:5}};
  assert.deepEqual(await p.evaluate(() => [gorevKotaOverrides, hazirlikKapasiteSonucu, aktifPlanHash]),[elle,null,null]);
  assert.equal(await uyarilar.textContent(),'');
  const hucre = p.locator('#ozel-gorev-tbody input[data-personel-idx="1"][data-gorev="KVC"]');
  assert.equal(await hucre.inputValue(),'6');
  assert.equal(await p.locator('.elle-kota').count(),4);
  for (const deger of ['-1','2.5']) {
    await hucre.fill(deger);
    await hucre.blur();
    assert.equal(await hucre.inputValue(),'6');
    assert.deepEqual(await p.evaluate(() => gorevKotaOverrides),elle);
  }
  for (const rol of ['KVC','Ameliyathane']) {
    const giris = p.locator(`#ozel-gorev-tbody input[data-personel-idx="1"][data-gorev="${rol}"]`);
    await giris.fill('');
    await giris.blur();
    delete elle[2][rol];
    if (!Object.keys(elle[2]).length) delete elle[2];
    assert.deepEqual(await p.evaluate(() => gorevKotaOverrides),elle);
  }
  assert.equal(await p.locator('.elle-kota').count(),2);
});

portalTest('Takvime uyarla eski ay kapasitesini düzeltir ve elle girilen kotaları korur', async t => {
  const p = await kotaEkrani(t);
  await p.evaluate(() => {
    gorevKotaOverrides = {'1':{Ameliyathane:0}};
    gorevKapasiteAyar.KVC.cum--;
    gorevKapasiteAyar.KVC.toplam--;
    ozelGorevSectionGuncelle();
  });
  const panel = p.locator('#gorev-kapasite-uyari');
  assert.match(await panel.textContent(), /61.*62/);
  assert.equal(await p.locator('#ozel-gorev-table tfoot [data-gorev="KVC"]').textContent(),'31/31');
  await p.evaluate(() => ozelGorevFooterGuncelle());
  assert.equal(await p.locator('#ozel-gorev-thead .badge').first().textContent(),'31/31');
  await panel.getByRole('button',{name:'Takvime uyarla'}).click();
  assert.equal(await panel.textContent(),'');
  assert.deepEqual(await p.evaluate(() => [gorevKapasiteAyar.KVC,gorevKotaOverrides]),[
    {toplam:31,hici:12,prs:4,cum:5,cmt:5,pzr:5},{'1':{Ameliyathane:0}}
  ]);
});

portalTest('Aylık alt sınır uyarlaması şubatta onay ister, kartları korur ve marta taşınmaz', async t => {
  const p = await kisitEkrani(t);
  const imza = await p.evaluate(() => {
    currentStep = 4;
    getYilAy = () => ({yil:2027,ay:2});
    document.getElementById('inp-gunluk').value = '1';
    const gorevAdi = '2 EYLÜL';
    gorevler = [{ad:gorevAdi,ozel:true}];
    personelListesi = Array.from({length:14}, (_,i) => ({
      id:i+1, ad:'Test '+(i+1), hedef:{hici:0,prs:0,cum:0,cmt:0,pzr:0}
    }));
    gorevKisitlamalari = personelListesi.slice(0,5).map(({id}) => ({
      personelId:id, gorevAdi, exclusive:false, nobetSayisi:{min:4,max:5}
    }));
    gorevHavuzlari = {[gorevAdi]:personelListesi.slice(5).map(p => String(p.id))};
    gorevHavuzSinirlari = {[gorevAdi]:{min:1,max:2}};
    gorevKisitlamaListesiGuncelle();
    ozelGorevSectionGuncelle();
    aktifPlanHash = 'eski';
    return cozumGirdiImzasiOlustur();
  });
  const kart = p.locator('#kisitlama-grup-ozet .aylik-sinir');
  const kota = p.locator('#kota-cakismalari .aylik-sinir');
  const uyarla = satir => satir.getByRole('button',{name:'Yalnız bu ay için uyarla'});
  const onaylar = () => p.evaluate(() => (aylikAltSinirIstekAlanlari().aylikAltSinirOnaylari || [])
    .map(o => ({...o, personelIds:o.personelIds.map(Number).sort((a,b) => a-b)})));
  const beklenen = {yil:2027,ay:2,gorevAdi:'2 EYLÜL',adet:1,personelIds:[1,2,3,4,5]};
  const kartlariDogrula = async () => assert.deepEqual(await p.evaluate(() => [
    gorevKisitlamalari.map(k => k.nobetSayisi), gorevHavuzSinirlari
  ]), [Array(5).fill({min:4,max:5}),{'2 EYLÜL':{min:1,max:2}}]);
  assert.match(await kart.innerText(),/2 EYLÜL.*Şubat 2027.*28.*29/);
  let soru;
  p.once('dialog', d => { soru = [d.type(),d.message()]; return d.dismiss(); });
  await uyarla(kart).click();
  assert.equal(soru[0],'confirm');
  assert.match(soru[1],/Şubat 2027.*2 EYLÜL/);
  assert.deepEqual(await p.evaluate(() => [cozumGirdiImzasiOlustur(),aktifPlanHash]),[imza,'eski']);
  assert.deepEqual(await onaylar(),[]);
  p.once('dialog', d => d.accept());
  await uyarla(kart).click();
  assert.deepEqual(await onaylar(),[beklenen]);
  assert.notEqual(await p.evaluate(() => cozumGirdiImzasiOlustur()),imza);
  assert.equal(await p.evaluate(() => aktifPlanHash),null);
  await kartlariDogrula();

  await p.evaluate(() => {
    document.getElementById('step-4').classList.remove('active');
    document.getElementById('step-5').classList.add('active');
    currentStep = 5;
    ozelGorevSectionGuncelle();
  });
  p.once('dialog', d => d.accept());
  await kota.getByRole('button',{name:'Uyarlamayı kaldır'}).click();
  assert.deepEqual(await onaylar(),[]);
  await kartlariDogrula();
  await p.evaluate(() => {
    kilitliHedefler = {'1':{hici:2,prs:0,cum:0,cmt:1,pzr:1}};
    gorevKotaOverrides = {'2':{'2 EYLÜL':4}};
    ozelGorevSectionGuncelle();
  });
  p.once('dialog', d => d.accept());
  await uyarla(kota).click();
  assert.deepEqual(await onaylar(),[{...beklenen,personelIds:[3,4,5]}]);
  await kartlariDogrula();
  await p.evaluate(() => {
    getYilAy = () => ({yil:2027,ay:3});
    gorevKisitlamaListesiGuncelle();
    ozelGorevSectionGuncelle();
  });
  assert.deepEqual(await onaylar(),[]);
  assert.equal(await kart.count(),0);
  assert.equal(await kota.count(),0);
});

portalTest('Kapalı ekipte yedek kotası yalnız o görev için onayla açılır, diğer kurallar korunur', async t => {
  const p = await kotaEkrani(t);
  await p.evaluate(() => {
    gorevKisitlamalari = [
      {personelId:1, gorevAdi:'KVC', exclusive:true, tasmaGorevi:'Ameliyathane'},
      {personelId:2, gorevAdi:'KVC', exclusive:true},
      {personelId:4, gorevAdi:'Ameliyathane', exclusive:true}
    ];
    gorevHavuzlari = {KVC:['1','2','3',5]};
    gorevKotaOverrides = {'3':{KVC:1},'4':{Ameliyathane:5},'6':{KVC:0}};
    window.confirm = mesaj => { window.uyari = mesaj; return false; };
    ozelGorevSectionGuncelle();
  });
  const panel = p.locator('#kota-cakismalari');
  const ac = panel.getByRole('button',{name:'KVC yedeklerini kullan'});
  assert.match(await panel.textContent(),/Test 3 için 1 nöbet/);
  await panel.getByRole('checkbox').check();
  await ac.click();
  assert.match(await p.evaluate(() => window.uyari),/Test 3, Test 5\nKişi başına tam 1/);
  assert.deepEqual(await p.evaluate(() => [gorevKisitlamalari.map(k => k.exclusive),
    gorevHavuzSinirlari, aktifPlanHash]), [[true,true,true],{},'eski']);
  await p.evaluate(() => { window.confirm = () => true; });
  await ac.click();
  assert.deepEqual(await p.evaluate(() => [gorevKisitlamalari.map(k => k.exclusive),
    gorevKisitlamalari[0].tasmaGorevi,gorevHavuzlari,gorevHavuzSinirlari,gorevKotaOverrides,aktifPlanHash]),
    [[false,false,true],'Ameliyathane',{KVC:['1','2','3',5]},{KVC:{min:1,max:1}},
      {'3':{KVC:1},'4':{Ameliyathane:5},'6':{KVC:0}},null]);
  assert.equal(await panel.textContent(),'');
  await p.evaluate(() => { kisitlamaExclusive = true; ozelGorevSectionGuncelle(); });
  assert.equal(await ac.count(),0);
  assert.match(await panel.textContent(),/tüm liste/);
});

portalTest('Aynı görevde açık ve kapalı kartlar bir aradaysa uygun yedek onayla kullanılabilir', async t => {
  const p = await kotaEkrani(t);
  await p.evaluate(() => {
    gorevKisitlamalari = [
      {personelId:1, gorevAdi:'KVC', exclusive:true},
      {personelId:2, gorevAdi:'KVC', exclusive:false, tasmaGorevi:'Ameliyathane'}
    ];
    gorevHavuzlari = {KVC:[1,2,3]};
    gorevKotaOverrides = {'2':{KVC:1, Ameliyathane:3}};
    window.confirm = () => true;
    ozelGorevSectionGuncelle();
  });
  const panel = p.locator('#kota-cakismalari');
  assert.match(await panel.textContent(),/KVC için 2 karttan 1.*yedeklerini engelliyor/);
  for (const ayar of ['kapalı', 'yetkisiz', 'sıfır', 'genel']) {
    await p.evaluate(ayar => {
      gorevKisitlamalari[1].exclusive = ayar === 'kapalı';
      personelListesi[2].yetkiliGorevler = ayar === 'yetkisiz' ? ['Ameliyathane'] : [];
      if (ayar === 'sıfır') gorevKotaOverrides['3'] = {KVC:0};
      else delete gorevKotaOverrides['3'];
      kisitlamaExclusive = ayar === 'genel';
      ozelGorevSectionGuncelle();
    }, ayar);
    assert.equal(await panel.textContent(), '', ayar);
  }
  await p.evaluate(() => { kisitlamaExclusive = false; ozelGorevSectionGuncelle(); });
  await panel.getByRole('checkbox',{name:'Yedeğe tam 1 KVC nöbeti ver'}).check();
  await panel.getByRole('button',{name:'KVC yedeklerini kullan'}).click();
  assert.equal(await panel.textContent(),'');
  assert.deepEqual(await p.evaluate(() => [gorevKisitlamalari.map(k => k.exclusive),
    gorevKisitlamalari[1].tasmaGorevi,gorevHavuzSinirlari,gorevKotaOverrides]),
    [[false,false],'Ameliyathane',{KVC:{min:1,max:1}},{'2':{KVC:1,Ameliyathane:3}}]);
});

portalTest('Tek görevde elle girilen 3 kotası için 4 önerilir, özel sınırlar ve kilitler değişmez', async t => {
  const p = await kotaEkrani(t);
  await p.evaluate(() => {
    while (personelListesi.length < 15) personelListesi.push({
      id:personelListesi.length+1,ad:'Ek kişi',hedef:{hici:2,prs:0,cum:1,cmt:1,pzr:0}
    });
    gorevKisitlamalari = [4,5,6].map(personelId => ({personelId,gorevAdi:'Ameliyathane',exclusive:false}));
    gorevKisitlamalari[1].nobetSayisi = {min:2,max:3};
    kilitliHedefler = {'6':{hici:1,prs:0,cum:0,cmt:1,pzr:1}};
    gorevKotaOverrides = {};
    for (const kisi of personelListesi.slice(3,6)) {
      gorevKotaOverrides[kisi.id] = {Ameliyathane:3};
      kisi.gorevKotalari = {Ameliyathane:3};
    }
    ozelGorevSectionGuncelle();
  });
  const panel = p.locator('#kota-cakismalari');
  assert.equal(await panel.locator('button').count(),1);
  assert.match(await panel.textContent(),/Test 4.*kota 3.*pay 4/);
  await p.evaluate(() => hedefKilitToggle(3));
  assert.equal(await panel.locator('button').count(),0);
  await p.evaluate(() => hedefKilitToggle(3));
  assert.deepEqual(await p.evaluate(() => Object.values(gorevKotaOverrides).map(k => k.Ameliyathane)),[3,3,3]);
  await panel.getByRole('button',{name:'Ameliyathane kotasını 4 yap'}).click();
  assert.deepEqual(await p.evaluate(() => Object.values(gorevKotaOverrides).map(k => k.Ameliyathane)),[4,3,3]);
  assert.equal(await panel.textContent(),'');
});

portalTest('Kısıt kartı uzun listede ekran kenarından kaydırarak taşınır, telefonda tutamaç çalışır', async t => {
  const p = await kisitEkrani(t);
  await p.setViewportSize({width:1180,height:700});
  const baslangic = await p.evaluate(() => {
    personelListesi = Array.from({length:19}, (_,i) => ({id:i+1, ad:'Test '+(i+1)}));
    gorevKisitlamalari = personelListesi.map(({id}) => ({
      personelId:id, gorevAdi:id === 2 || id > 16 ? 'KVC' : 'Ameliyathane', exclusive:false
    }));
    gorevKisitlamaListesiGuncelle();
    document.querySelector('#gorev-kisitlama-liste').scrollIntoView({block:'start'});
    return window.scrollY;
  });
  const kaynak = await p.locator('.kisit-ad').nth(1).boundingBox();
  await p.mouse.move(kaynak.x+5,kaynak.y+5);
  await p.mouse.down();
  await p.mouse.move(kaynak.x+5,693,{steps:5});
  await p.waitForSelector('.kisit-kart:last-child[data-birak="sonra"]');
  await p.waitForFunction(() => document.querySelector('.kisit-kart:last-child').getBoundingClientRect().bottom <= 694);
  assert.ok(await p.evaluate(() => window.scrollY) > baslangic + 700);
  await p.mouse.up();
  assert.deepEqual((await p.locator('.kisit-ad').allTextContents()).slice(-4),['Test 17','Test 18','Test 19','Test 2']);
  await p.setViewportSize({width:390,height:844});
  await p.locator('.kisit-kart').last().evaluate(e=>e.scrollIntoView({block:'end'}));
  const tut = await p.locator('.kisit-tut').last().boundingBox();
  const hedef = await p.locator('.kisit-kart').nth(17).boundingBox();
  const cdp = await p.context().newCDPSession(p);
  const dokun = (type,y) => cdp.send('Input.dispatchTouchEvent',{
    type,touchPoints:type === 'touchEnd' ? [] : [{x:tut.x+tut.width/2,y}]
  });
  await dokun('touchStart',tut.y+tut.height/2);
  await dokun('touchMove',hedef.y+12);
  await dokun('touchEnd');
  assert.deepEqual((await p.locator('.kisit-ad').allTextContents()).slice(-2),['Test 2','Test 19']);
  assert.equal(await p.evaluate(() => kayitlar),2);
});

portalTest('Yedek havuzu yalnız seçilen görev için sayı alır, önizleme, düzeltme ve silme çalışır', async t => {
  const p = await kisitEkrani(t);
  await p.evaluate(() => {
    personelListesi = Array.from({length:13}, (_, i) => ({id:i+1, ad:'Test ' + (i+1)}));
    gorevler = [{ad:'2 Eylül', ozel:true},{ad:'Ameliyathane', ozel:true}];
    gorevKisitlamalari = personelListesi.slice(0,4).map(({id}) => ({
      personelId:id, gorevAdi:'2 Eylül', exclusive:false, nobetSayisi:{min:4,max:4}
    }));
    selectleriGuncelle();
    aktifPlanHash = 'onceki';
  });
  await p.selectOption('#havuz-gorev-select','2 Eylül');
  assert.equal(await p.locator('#havuz-personel-select option:disabled').count(),4);
  await p.selectOption('#havuz-personel-select',Array.from({length:9},(_,i)=>String(i+5)));
  await p.fill('#havuz-min','2');
  await p.fill('#havuz-max','1');
  await p.click('#havuz-kaydet');
  assert.match(await p.innerText('#havuz-ozet'),/küçük olamaz/);
  assert.equal(await p.evaluate(()=>aktifPlanHash),'onceki');
  await p.fill('#havuz-min','1');
  await p.fill('#havuz-max','2');
  assert.match(await p.innerText('#havuz-ozet'), /15 nöbet kalır.*6 kişiye 2, 3 kişiye 1/);
  await p.click('#havuz-kaydet');
  assert.equal(await p.evaluate(()=>aktifPlanHash),null);
  assert.match(await p.innerText('#havuz-mevcut-liste'),/9 yedek · Kişi başına 1–2 nöbet/);
  assert.deepEqual(await p.evaluate(()=>gorevHavuzSinirlari),{'2 Eylül':{min:1,max:2}});
  assert.match(await p.innerText('#gorev-kisitlama-liste'),/Bu görevde kişi başına 1–2 nöbet/);
  await p.selectOption('#havuz-gorev-select','Ameliyathane');
  assert.equal(await p.inputValue('#havuz-min'),'');
  assert.equal(await p.inputValue('#havuz-max'),'');
  await p.click('.gorev-havuzu-duzenle');
  assert.equal(await p.inputValue('#havuz-max'),'2');
  assert.equal(await p.locator('#havuz-personel-select option:checked').count(),9);
  await p.check('#kisitlama-exclusive');
  await p.click('#havuz-kaydet');
  assert.match(await p.innerText('#havuz-ozet'),/kendi aralarında/);
  await p.uncheck('#kisitlama-exclusive');
  await p.fill('#havuz-min','');
  await p.click('#havuz-kaydet');
  assert.deepEqual(await p.evaluate(()=>gorevHavuzSinirlari),{'2 Eylül':{max:2}});
  await p.fill('#havuz-max','');
  await p.click('#havuz-kaydet');
  assert.deepEqual(await p.evaluate(()=>gorevHavuzSinirlari),{});
  assert.equal(await p.evaluate(()=>gorevHavuzlari['2 Eylül'].length),9);
  await p.fill('#havuz-min','1');
  await p.fill('#havuz-max','2');
  await p.click('#havuz-kaydet');
  await gorunum(p,'yedek-havuzu',390,'#yedek-havuz');
  await gorunum(p,'yedek-havuzu',1120,'#yedek-havuz');
  await p.click('.gorev-havuzu-sil');
  assert.deepEqual(await p.evaluate(()=>[gorevHavuzlari,gorevHavuzSinirlari]),[{},{}]);
});

portalTest('KVC günlük sınırı destek kapalıyken manuel, Excel ve eski çizelgede de kontrol edilir', async t => {
  const p = await kisitEkrani(t);
  await p.evaluate(() => {
    gorevler = ['KVC', 'Mavi Kod #1', 'Mavi Kod #2']
      .map((ad, i) => ({id:i+1, ad, ozel:true, baseName:ad.split(' #')[0]}));
    document.getElementById('inp-gunluk').value = '3';
    gorevKisitlamalari = ['1',2,'3'].map(personelId => ({
      personelId, gorevAdi:'KVC', tasmaGorevi:'Mavi Kod'
    }));
    ekipDestekleri = {};
    window.uyarilar = [];
    window.alert = metin => uyarilar.push(metin);
    selectleriGuncelle();
  });
  const ata = async (id, slot) => {
    await p.selectOption('#manuel-personel',String(id));
    await p.fill('#manuel-gun','10');
    await p.selectOption('#manuel-gorev',String(slot));
    await p.click('[onclick="manuelAtamaEkle()"]');
  };
  await ata(1,0);
  await ata(2,1);
  await ata(3,2);
  assert.match(await p.evaluate(() => uyarilar[0]), /KVC.*en fazla 2.*günler: 10/);
  assert.deepEqual(await p.evaluate(() => manuelAtamalar.map(a => a.personelId)), [1,2]);
  await ata(4,2);
  assert.deepEqual(await p.evaluate(() => manuelAtamalar.map(a => a.personelId)), [1,2,4]);
  assert.equal(await p.evaluate(() => ekipOzetHtml({10:{0:1,1:2,2:4}},gorevler,31)), '');
  assert.match(await p.evaluate(() => ekipOzetHtml({10:{0:1,1:'2',2:3}},gorevler,31)), /KVC sınırı.*Günler: 10/);

  await p.evaluate(() => nobetAtamaSor(personelListesi.slice(0,3).map(personel =>
    ({gun:15, personel, deger:'N'})), 0));
  await p.selectOption('#nobet-gorev-1','1');
  await p.selectOption('#nobet-gorev-2','2');
  await p.click('#nobet-kaydet-btn');
  assert.match(await p.evaluate(() => uyarilar.at(-1)), /KVC.*en fazla 2.*günler: 15/);
  assert.equal(await p.evaluate(() => manuelAtamalar.length), 3);
  assert.equal(await p.isVisible('#nobet-kaydet-btn'),true);
  await p.selectOption('#nobet-gorev-2',{label:'Bu kaydı atla'});
  await p.click('#nobet-kaydet-btn');
  assert.deepEqual(await p.evaluate(() => manuelAtamalar.filter(a => a.gun === 15).map(a => a.personelId)), [1,2]);
});

portalTest('Günlük destek her görevi bir kez sunar, tüm sütunlarını sayar ve kişi yetkisini korur', async t => {
  const p = await kisitEkrani(t);
  await p.evaluate(() => {
    gorevler = ['KVC','Mavi Kod #1','Mavi Kod #2','Ameliyathane #1','Ameliyathane #2']
      .map((ad,id) => ({id, ad, ozel:true, baseName:ad.split(' #')[0]}));
    document.getElementById('inp-gunluk').value = '5';
    personelListesi = Array.from({length:12},(_, i)=>({id:i+1, ad:'Test ' + (i+1)}));
    gorevKisitlamalari = personelListesi.slice(1).map(({id}) => ({
      personelId:id, gorevAdi:'KVC', tasmaGorevi:'Ameliyathane', exclusive:true, nobetSayisi:{min:4,max:5},
      ...(id > 3 ? {ikinciTasmaGorevi:'Mavi Kod'} : {})
    }));
    selectleriGuncelle();
  });
  await p.selectOption('#kisitlama-personel','1');
  await p.selectOption('#kisitlama-gorev','KVC');
  await p.selectOption('#kisitlama-tasma','Mavi Kod');
  await p.selectOption('#kisitlama-tasma-ikinci','Ameliyathane');
  await p.check('input[name=kisit-mod][value=sayi]');
  await p.fill('#kisitlama-min','4');
  await p.fill('#kisitlama-max','5');
  await p.click('#kisitlama-kaydet');
  assert.match(await p.innerText('.kisit-kart:last-child'), /Mavi Kod veya Ameliyathane/);
  await p.selectOption('#kisitlama-personel','1');
  assert.equal(await p.inputValue('#kisitlama-tasma-ikinci'),'Ameliyathane');
  await p.click('#kisitlama-vazgec');
  await p.evaluate(() => { aktifPlanHash='eski'; window.imza = cozumGirdiImzasiOlustur(); });
  await p.selectOption('#ekip-ana','KVC');
  assert.deepEqual(await p.locator('#ekip-ilk option').allTextContents(), ['Görev fark etmez','Mavi Kod','Ameliyathane']);
  assert.equal(await p.isDisabled('#ekip-ikinci'), true);
  await p.selectOption('#ekip-ilk',{label:'Mavi Kod'});
  assert.deepEqual(await p.locator('#ekip-ikinci option').allTextContents(), ['Yok','Mavi Kod','Ameliyathane']);
  await p.selectOption('#ekip-ikinci',{label:'Mavi Kod'});
  assert.equal(await p.isDisabled('#ekip-kaydet'),true);
  await p.selectOption('#ekip-ikinci',{label:'Ameliyathane'});
  assert.match(await p.innerText('#ekip-ozet'),/62 nöbet gerekir.*60 nöbet.*29 gün.*Mavi Kod için 10 kişi.*Ameliyathane için 12 kişi/);
  await p.evaluate(()=>{ for (const kisi of personelListesi) kisi.yetkiliGorevler = ['KVC','Ameliyathane']; ekipOzetGuncelle(); });
  assert.equal(await p.isDisabled('#ekip-kaydet'),true);
  await p.evaluate(()=>{ for (const kisi of personelListesi) delete kisi.yetkiliGorevler; ekipOzetGuncelle(); });
  await p.click('#ekip-kaydet');
  assert.equal(await p.evaluate(()=>aktifPlanHash),null);
  assert.ok(await p.evaluate(()=>imza !== cozumGirdiImzasiOlustur()));
  const tercihler = [{gorevAdi:'Mavi Kod'},{gorevAdi:'Ameliyathane'}];
  assert.deepEqual(await p.evaluate(()=>ekipDestekleri),{KVC:tercihler});
  assert.match(await p.innerText('#ekip-liste'),/Mavi Kod → Ameliyathane/);
  await p.selectOption('#ekip-ana','');
  await p.click('.ekip-duzenle');
  assert.equal(await p.inputValue('#ekip-ilk'),'Mavi Kod');
  assert.equal(await p.inputValue('#ekip-ikinci'),'Ameliyathane');
  await p.locator('#ekip-destek').evaluate(e=>e.scrollIntoView({block:'center'}));
  await gorunum(p,'ekip-destek',390,'#ekip-destek');
  await gorunum(p,'ekip-destek',1120,'#ekip-destek');
  await p.selectOption('#manuel-personel','1');
  await p.fill('#manuel-gun','10');
  await p.selectOption('#manuel-gorev','4');
  await p.click('[onclick="manuelAtamaEkle()"]');
  assert.deepEqual(await p.evaluate(()=>[manuelAtamalar.length,kisitlamaIstisnalari.length]),[1,0]);
  assert.equal(await p.evaluate(()=>ortoolsOnKontrolYap(31,2).kritik.some(k=>k.includes('görev kısıtı dışında'))),false);
  const rapor = await p.evaluate(()=> ekipOzetHtml({
    1:{0:1,4:2},2:{0:3,1:1},3:{0:4},4:{0:5,3:7},5:{1:1},6:{0:3,2:4},7:{0:1,2:4,3:2}
  },gorevler,7));
  assert.match(rapor,/KVC sınırı.*Günler: 7/);
  assert.match(rapor,/4\/7 gün/);
  assert.match(rapor,/Mavi Kod · 2 gün.*Ameliyathane · 2 gün/);
  assert.doesNotMatch(rapor,/sütun|Diğer görevler/);
  assert.match(rapor,/Tek kişi kalan günler \(1\) · 3/);
  assert.match(rapor,/Ana görevde ekip üyesi olmayan günler \(1\) · 5/);
  await p.evaluate(()=>{ gorevler.pop(); ekipKayitlariniGuncelle(); });
  assert.deepEqual(await p.evaluate(()=>ekipDestekleri),{KVC:tercihler});
  await p.evaluate(()=>{ gorevler.pop(); ekipKayitlariniGuncelle(); });
  assert.deepEqual(await p.evaluate(()=>ekipDestekleri),{KVC:[tercihler[0]]});
  await p.click('.ekip-sil');
  assert.deepEqual(await p.evaluate(()=>ekipDestekleri),{});
  assert.equal(await p.evaluate(()=>gorevKisitlamalari.length),12);
});

portalTest('Birlikte gün hedefi kaydolur, planı geçersiz kılar ve yenilemeden sonra tüm isteklere gider', async t => {
  const {p, istekler} = await sayfa(t, '/index.html');
  await p.setViewportSize({width: 1180, height: 960});
  const ekranAc = () => p.evaluate(async () => {
    document.getElementById('login-screen').style.display = 'none';
    document.getElementById('main-app').style.display = 'block';
    await yukle({yil:2027, ay:1});
  });
  await ekranAc();
  await p.evaluate(() => {
    document.getElementById('inp-gunluk').value = '3';
    personelListesi = Array.from({length:7}, (_, i) => normalizeLoadedPersonel({id:i+1, ad:`Test ${i+1}`}));
    gorevler = ['KVC', 'Mavi Kod', 'Ameliyathane'].map(ad => ({ad, ozel:true}));
    kurallar = [{tur:'birlikte', kisiler:['6','7'], politika:'hard'}];
    kuralListesiGuncelle();
    goStep(4);
  });
  const ekle = async (a,b,c = '') => {
    await p.selectOption('#birlikte-p1',a);
    await p.selectOption('#birlikte-p2',b);
    await p.selectOption('#birlikte-p3',c);
    await p.click('button[onclick="kuralEkle(\'birlikte\')"]');
  };
  await ekle('1','2');
  await ekle('3','4','5');
  const ikili = p.getByRole('combobox', {name:'Test 1 + Test 2 birlikte nöbet hedefi'});
  const uclu = p.getByRole('combobox', {name:'Test 3 + Test 4 + Test 5 birlikte nöbet hedefi'});
  assert.equal(await p.locator('#birlikte-liste select').count(), 2);
  assert.match(await p.locator('#birlikte-liste li').first().innerText(), /Zorunlu kural/);
  assert.equal(await ikili.inputValue(), '');
  assert.equal(await ikili.locator('option').count(), 33);
  await p.evaluate(() => {
    hedeflerImzasi = cozumGirdiImzasiOlustur();
    aktifPlanHash = 'eski';
    aktifPlanKontrati = {plan_hash:'eski'};
  });
  assert.equal(await p.evaluate(() => hedeflerBayatMi()), false);
  await ikili.selectOption('hepsi');
  assert.deepEqual(await p.evaluate(() => [hedeflerBayatMi(), aktifPlanHash, aktifPlanKontrati]), [true,null,null]);
  await uclu.selectOption('3');
  const kayit = () => p.evaluate(() => JSON.parse(localStorage.getItem(getStorageKey('LOCAL',2027,1))).kurallar);
  assert.deepEqual((await kayit()).map(k => k.hedefGunSayisi), [undefined,'hepsi',3]);
  await p.reload();
  await ekranAc();
  assert.equal(await ikili.inputValue(), 'hepsi');
  assert.equal(await uclu.inputValue(), '3');
  const giden = await p.evaluate(async () => {
    const sonuc = {};
    const dur = new Error('Test çözüm isteğini yakaladı');
    authFetch = async (adres, ayar) => {
      sonuc[adres.split('/').pop()] = JSON.parse(ayar.body).kurallar;
      if (adres === BACKEND_URL_ORTOOLS) throw dur;
      return {ok:true,status:200,json:async()=>({basari:true,durum:'FEASIBLE'})};
    };
    await hedefHesaplaOrtools();
    try { await listeOlusturOrtools(2027,1,31,2,3); } catch (e) { if (e !== dur) throw e; }
    sonuc.nobet_dagit = (await listeOlusturEskiBackend(2027,1,31,2,3)).kurallar;
    return sonuc;
  });
  for (const ad of ['nobet_hedef_hesapla','nobet_kapasite','nobet_coz','nobet_dagit']) {
    assert.deepEqual(giden[ad].map(k => k.hedefGunSayisi), [undefined,'hepsi',3], ad);
    assert.equal(giden[ad][0].politika, 'hard');
    const grup = giden[ad][2];
    const uyeler = ad === 'nobet_dagit' ? ['Test 3','Test 4','Test 5'] : ['3','4','5'];
    assert.deepEqual(grup.kisiler ?? [grup.p1,grup.p2,grup.p3], uyeler, ad);
  }
  await ikili.selectOption('');
  const son = await kayit();
  assert.equal(Object.hasOwn(son[1], 'hedefGunSayisi'), false);
  assert.equal(son[2].hedefGunSayisi, 3);
  assert.deepEqual(istekler, []);
});

portalTest('Kısıt sayısı hedef, kapasite ve çözüm isteklerine aynı gider, görsel sıra ayrı kalır', async t => {
  const p = await kisitEkrani(t);
  await p.selectOption('#kisitlama-personel','1');
  await p.selectOption('#kisitlama-gorev','KVC');
  await p.check('input[name=kisit-mod][value=sayi]');
  await p.fill('#kisitlama-min','4');
  await p.fill('#kisitlama-max','5');
  await p.click('#kisitlama-kaydet');
  const istekler = await p.evaluate(async () => {
    gorevler.push({ad:'Mavi Kod',ozel:true});
    Object.assign(gorevKisitlamalari[0], {tasmaGorevi:'Mavi Kod', ikinciTasmaGorevi:'Ameliyathane'});
    gorevKisitlamalari.push({personelId:2, gorevAdi:'KVC', exclusive:false});
    ekipDestekleri = {KVC:[{gorevAdi:'Mavi Kod'},{gorevAdi:'Ameliyathane'}]};
    gorevHavuzlari = {KVC:['3','4']};
    gorevHavuzSinirlari = {KVC:{min:1,max:2}};
    kisitlamaSirasi = ['2','1'];
    document.getElementById('inp-gunluk').value = '3';
    const giden = {};
    const dur = new Error('Çözüm isteği yakalandı');
    authFetch = async (adres, ayar) => {
      giden[adres.split('/').pop()] = JSON.parse(ayar.body);
      if (adres === BACKEND_URL_ORTOOLS) throw dur;
      return {ok:true,status:200,json:async()=>({basari:true,durum:'FEASIBLE'})};
    };
    await hedefHesaplaOrtools();
    try { await listeOlusturOrtools(2027,1,31,3,2); } catch (e) { if (e !== dur) throw e; }
    giden.nobet_dagit = await listeOlusturEskiBackend(2027,1,31,3,2);
    return giden;
  });
  assert.deepEqual(Object.keys(istekler), ['nobet_hedef_hesapla','nobet_kapasite','nobet_coz','nobet_dagit']);
  for (const istek of Object.values(istekler)) {
    assert.equal(istek.kisitlamaSirasi, undefined);
    assert.deepEqual(istek.gorevHavuzSinirlari,{KVC:{min:1,max:2}});
    assert.deepEqual(istek.ekipDestekleri,{KVC:[{gorevAdi:'Mavi Kod'},{gorevAdi:'Ameliyathane'}]});
    assert.equal(istek.gorevKisitlamalari[0].ikinciTasmaGorevi,'Ameliyathane');
    assert.deepEqual(istek.gorevKisitlamalari.map(k => k.personelId), [1,2]);
    assert.deepEqual(istek.gorevKisitlamalari[0].nobetSayisi, {min:4, max:5});
    assert.equal(istek.gorevKisitlamalari[0].gunTipiDagilimi, null);
    assert.equal(istek.gorevKisitlamalari[1].nobetSayisi, undefined);
  }
});

portalTest('Kısıt sayısı yalnız seçiliyken kaydolur, geçersiz aralık ve müsaitlik aşımı engellenir', async t => {
  const p = await kisitEkrani(t);
  await p.evaluate(() => {personelListesi[0].mazeretler = [2,9,16,23,30];});
  await p.selectOption('#kisitlama-personel','1');
  await p.selectOption('#kisitlama-gorev','KVC');
  await p.check('input[name=kisit-mod][value=tip]');
  await p.fill('#kisitlama-gt-cmt','2');
  await p.check('input[name=kisit-mod][value=sayi]');
  assert.ok(await p.isHidden('#kisitlama-tip'));
  assert.ok(await p.isHidden('#kisitlama-otomatik'));
  for (const [min,max] of [['',''],['0',''],['4.5',''],['4','3'],['4','3.5'],['20','']]) {
    await p.fill('#kisitlama-min',min);
    await p.fill('#kisitlama-max',max);
    await p.click('#kisitlama-kaydet');
    assert.equal(await p.locator('.kisit-kart').count(),0);
  }
  assert.match(await p.textContent('#kisitlama-sayi-ozet'),/en fazla/);
  await p.fill('#kisitlama-min','4');
  await p.fill('#kisitlama-max','5');
  await p.click('#kisitlama-kaydet');
  assert.deepEqual(await p.evaluate(() => gorevKisitlamalari[0]),{
    personelId:1,gorevAdi:'KVC',exclusive:false,gunTipiDagilimi:null,tasmaGorevi:null,nobetSayisi:{min:4,max:5}
  });
  await p.evaluate(() => {
    gorevKisitlamalari = personelListesi.map(({id}) => ({...gorevKisitlamalari[0],personelId:id}));
    gorevKisitlamaListesiGuncelle();
  });
  await p.check('#kisitlama-exclusive');
  assert.match(await p.textContent('.kisit-ozet'), /31 nöbet.*28–35 nöbet.*3 kişiye 5, 4 kişiye 4 nöbet/);
  await p.selectOption('#kisitlama-personel','2');
  await p.check('input[name=kisit-mod][value=tip]');
  await p.fill('#kisitlama-gt-cmt','1');
  await p.click('#kisitlama-kaydet');
  assert.equal(await p.evaluate(() => gorevKisitlamalari[1].nobetSayisi),undefined);
  assert.equal(await p.evaluate(() => gorevKisitlamalari[1].gunTipiDagilimi.cmt),1);
  await p.selectOption('#kisitlama-personel','2');
  await p.check('input[name=kisit-mod][value=otomatik]');
  await p.click('#kisitlama-kaydet');
  assert.equal(await p.evaluate(() => gorevKisitlamalari[1].gunTipiDagilimi),null);
  await p.selectOption('#kisitlama-personel','1');
  await p.locator('#kisitlama-gun-tipi-panel').evaluate(el => el.scrollIntoView({block:'center'}));
  for (const w of [1180,390,320]) {
    await p.setViewportSize({width:w,height:850});
    await p.locator('#kisitlama-gun-tipi-panel').evaluate(el => el.scrollIntoView({block:'start'}));
    await gorunum(p, 'kisit-sayisi', w, '#kisitlama-gun-tipi-panel');
    await p.locator('#gorev-kisitlama-liste').evaluate(el => el.scrollIntoView({block:'start'}));
    await gorunum(p, 'kisit-kartlar', w, '#gorev-kisitlama-liste');
  }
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

portalTest('Elle eklenen günlerde tekil ad yeterli, belirsiz ad ve tekrarlı sicil uyarılır', async t => {
  const {p} = await sayfa(t,'/index.html');
  await p.evaluate(() => {
    personelListesi = [
      {id:1,ad:'Tekil İsim',nobetIzinleri:[4]},
      {id:2,ad:'Çift Sicil',sicil:'03',yillikIzinler:[7]},
      {id:3,ad:'Diğer',sicil:'03'},
      {id:4,ad:'Personel Bildirimi',sicil:'03',mazeretler:[5]},
      {id:5,ad:'Tekil Sicil',sicil:'05',mazeretler:[6]},
      {id:6,ad:'Ayşe Işık',sicil:' ',mazeretler:[8]},
      {id:7,ad:' AYSE   ISIK ',sicil:'07'},
      {id:8,ad:'Aynı Kimlik',mazeretler:[9]},
      {id:'8',ad:'Farklı Kişi'},
      {id:9,ad:'',yillikIzinler:[10]}
    ];
    portalIzleri = [{pid:4,ref:'MZ5ABC',gunler:[5]}];
    portalModalCiz(2027,1);
  });
  const uyari = await p.innerText('#portal-elle-uyari');
  assert.match(uyari,/4 kişinin.*Çift Sicil, Ayşe Işık, Aynı Kimlik, Adsız satır/);
  assert.doesNotMatch(uyari,/Tekil İsim|Personel Bildirimi|Tekil Sicil/);
  assert.match(await p.innerText('#portal-modal'), /Sicil eksikse ad soyad/);
  await p.evaluate(() => {
    personelListesi[1].sicil = '02';
    personelListesi[6].ad = 'Ayşe Işıklar';
    personelListesi[8].id = 10;
    personelListesi[9].ad = 'Adı Tamamlandı';
    portalModalCiz(2027,1);
  });
  assert.ok(await p.isHidden('#portal-elle-uyari'));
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

portalTest('Yönetici çizelgeden eski talebi değiştirirken onay bekler, hata durumunda günü korur', async t => {
  const {p} = await sayfa(t, '/index.html');
  await p.evaluate(() => {
    const yil=2027, ay=12, uid='admin';
    getYilAy = () => ({yil,ay});
    aktifDonem = {yil,ay};
    veriYuklendi = true;
    auth = {currentUser:{uid,isAnonymous:false}};
    db = {};
    const kisi = {id:1,ad:'Ada Örnek',sicil:'007',mazeretler:[14,15,16],nobetIzinleri:[]};
    const kayit = {yil,ay,ad:kisi.ad,sicil:kisi.sicil,id:'a'.repeat(32),gunler:[14,15,16],
      tur:'mazeret',referans:'ABC123',durum:'onaylandi',otomatik:true,not:'Gizli not'};
    personelListesi = [kisi];
    portalIzleri = [{pid:1,gunler:kayit.gunler,ref:kayit.referans}];
    portalIzleme = {yil,ay,uid,hareketler:[],kayitlar:[kayit],gecmis:[]};
    selectedCells = [{pid:1,gun:15}];
    _donemBulutRevizyonlari.set(getStorageKey(uid,yil,ay),5);
    kaydetDonem = async () => true;
    mazeretGridOlustur = () => {};
    _logFrontendEvent = () => {};
    window.gonderimler = [];
    authFetch = async (url,opts) => {
      gonderimler.push([url,JSON.parse(opts.body)]);
      if (gonderimler.length === 1) throw Error('Bağlantı yok');
      return {ok:true,json:async()=>({ok:true,revizyon:6,adet:1,izler:[
        {pid:1,gunler:[14,16],ref:'MZ1416'},{pid:1,gunler:[15],tur:'nobetizni',ref:'NI1515'}
      ]})};
    };
  });
  let mesaj;
  p.once('dialog',d=>{mesaj=d.message();return d.dismiss();});
  await p.evaluate(()=>mazeretUygula('nobetizni'));
  assert.match(mesaj,/personel portalında.*Nöbet İzni/);
  assert.match(mesaj,/Ada Örnek · 15 Aralık/);
  assert.equal(await p.evaluate(()=>gonderimler.length),0);
  p.on('dialog',d=>d.accept());
  await p.evaluate(()=>mazeretUygula('nobetizni'));
  assert.deepEqual(await p.evaluate(()=>personelListesi[0].mazeretler),[14,15,16]);
  assert.equal(await p.evaluate(()=>selectedCells.length),1);
  await p.evaluate(()=>mazeretUygula('nobetizni'));
  const gonderimler = await p.evaluate(()=>window.gonderimler);
  assert.equal(gonderimler.length,2);
  assert.deepEqual(gonderimler[1][1],{yil:2027,ay:12,tur:'nobetizni',revizyon:5,
    cizelge:[{pid:1,gunler:[15]}],kayitlar:[{pid:1,id:'a'.repeat(32),tur:'mazeret',gunler:[14,15,16],
      durum:'onaylandi',referans:'ABC123'}]});
  assert.deepEqual(await p.evaluate(()=>personelListesi[0].mazeretler),[14,16]);
  assert.deepEqual(await p.evaluate(()=>personelListesi[0].nobetIzinleri),[15]);
  assert.equal(await p.evaluate(()=>selectedCells.length),0);
  assert.equal(await p.evaluate(()=>_portalKararSuruyor || donemOnayiSuruyor),false);
  assert.doesNotMatch(await p.evaluate(()=>JSON.stringify(localStorage)), /Gizli not/);
});

portalTest('Temizle eski çizelgede kesirli personel kimliğini koruyarak tek günü siler', async t => {
  const p = await kisitEkrani(t);
  const pid = 1700000000000.0002;
  await p.evaluate(id => {
    const yil = 2027, ay = 1, uid = 'admin';
    aktifDonem = {yil, ay};
    veriYuklendi = true;
    auth = {currentUser:{uid, isAnonymous:false}};
    db = {};
    personelListesi = [
      {id, ad:'Ada Örnek', nobetIzinleri:[14], mazeretler:[15], yillikIzinler:[18]},
      {id:1700000000000.0005, ad:'Deniz Örnek', nobetIzinleri:[14]}
    ];
    const kayit = {yil, ay, ad:'Ada Örnek', id:'a'.repeat(32), gunler:[14], tur:'nobetizni',
      referans:'ABC234', durum:'onaylandi', otomatik:true};
    portalIzleri = [{pid:id, gunler:[14], ref:kayit.referans, tur:kayit.tur}];
    portalIzleme = {yil, ay, uid, hareketler:[], kayitlar:[kayit], gecmis:[], kapandi:true};
    _donemBulutRevizyonlari.set(getStorageKey(uid,yil,ay), 2);
    kaydetDonem = async () => true;
    _logFrontendEvent = () => {};
    authFetch = async (url, opts) => {
      window.silme = JSON.parse(opts.body);
      return {ok:true, json:async () => ({ok:true, revizyon:3, adet:1, izler:[]})};
    };
    mazeretGridOlustur();
  }, pid);
  const gun = d => p.locator('#mazeret-grid [data-gun="' + d + '"]');
  await gun(14).first().click();
  const mesajlar = [];
  p.on('dialog', d => { mesajlar.push(d.message()); return d.accept(); });
  await p.locator('button[onclick="mazeretUygula(\'temizle\')"]').click();
  await p.waitForFunction(() => window.silme && !donemOnayiSuruyor);
  assert.equal(mesajlar.length, 1);
  assert.match(mesajlar[0], /Ada Örnek · 14 Ocak · Nöbet İzni/);
  const istek = await p.evaluate(() => window.silme);
  assert.equal(istek.tur, 'temizle');
  assert.deepEqual(istek.cizelge, [{pid, gunler:[14]}]);
  assert.deepEqual(istek.kayitlar.map(k => [k.pid, k.referans]), [[pid, 'ABC234']]);
  assert.deepEqual(await gun(14).allTextContents(), ['', 'Nİ']);
  assert.equal(await gun(15).first().textContent(), 'MZ');
  assert.equal(await gun(18).first().textContent(), 'Yİ');
});

portalTest('Yönetici açık defterde Yenile ile notları ve hareketleri alır, günsüz notu takvime eklemez', async t => {
  const {p} = await sayfa(t,'/index.html');
  await p.evaluate(async () => {
    const yil=2027, ay=12, uid='admin';
    getYilAy = () => ({yil,ay});
    aktifDonem = {yil,ay};
    veriYuklendi = true;
    auth = {currentUser:{uid,isAnonymous:false}};
    personelListesi = [{id:1,ad:'Ada Örnek',sicil:'007',mazeretler:[7]}];
    const temel = {yil,ay,ad:'Ada Örnek',sicil:'007',tur:'mazeret',durum:'onaylandi',otomatik:true};
    const not = {...temel,referans:'NOT012',gunler:[],not:'Yalnızca bilgi'};
    const tarihli = {...temel,referans:'GUN015',gunler:[15],not:'Tarihli not'};
    const zaman = {toMillis:()=>Date.now()-10000};
    window.kaynak = {mazeret_bildirimleri:[not,tarihli],
      mazeret_hareketleri:[{...temel,eylem:'ekle',kaynak:'personel',sonraki:not,zaman}]};
    window.okumalar = [];
    db = {collection(ad) {
      if (ad==='mazeret_donemleri') return {doc:()=>({get:async()=>({exists:true,data:()=>({
        yil,ay,baslangic:zaman,bitis:{toMillis:()=>Date.now()+3600000}})})})};
      return {where(){return this;},async get(opts) {
        okumalar.push([ad,opts.source]);
        return {docs:kaynak[ad].map((b,i)=>({id:String(i).repeat(32),data:()=>b}))};
      }};
    }};
    portalIzleme = {yil,ay,uid,kayitlar:[],hareketler:[],gecmis:[],kapandi:false};
    _donemBulutRevizyonlari.set(getStorageKey(uid,yil,ay),1);
    kaydet = () => {};
    await mazeretPortalAc();
  });
  assert.equal(await p.textContent('#portal-durum'),'Açık');
  await p.click('#portal-not-baslik');
  assert.equal(await p.locator('#portal-not-liste .portal-not').count(),2);
  assert.match(await p.innerText('#portal-not-liste'),/Gün seçilmedi/);
  assert.match(await p.textContent('#portal-gecmis-liste'),/Personel notu/);
  assert.equal(await p.locator('#portal-aktif [data-sil]').count(),1);
  await p.fill('#portal-arsiv-ara','NOT012');
  assert.equal(await p.innerText('#portal-not-liste .portal-not'),'Yalnızca bilgi');
  await p.evaluate(()=>{kaynak.mazeret_bildirimleri[0].not='Güncel bilgi';});
  await p.click('#portal-yenile');
  await p.waitForFunction(()=>document.querySelector('#portal-not-liste').textContent.includes('Güncel bilgi'));
  assert.deepEqual(await p.evaluate(()=>okumalar),Array(2).fill([
    ['mazeret_bildirimleri','server'], ['mazeret_hareketleri','server']
  ]).flat());
  assert.deepEqual(await p.evaluate(()=>personelListesi[0].mazeretler),[7,15]);
  assert.deepEqual(await p.evaluate(()=>portalIzleri),[{pid:1,ref:'GUN015',gunler:[15]}]);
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
  assert.equal(await p.locator('#portal-not-liste .portal-not').count(), 0);
  await p.fill('#portal-arsiv-ara','ada ornek');
  assert.equal(await p.textContent('#portal-not-liste .portal-not'), '<b>Örnek</b>');
  assert.equal(await p.locator('#portal-not-liste b').count(), 0);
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

portalTest('Yönetici kapalı defterde reddedilen mazereti bulur ve önceki izni koruyarak siler', async t => {
  const {p} = await sayfa(t, '/index.html');
  await p.clock.setFixedTime(new Date('2027-12-01T10:00:00Z'));
  await p.evaluate(() => {
    const yil = 2027, ay = 12, uid = 'ornek-yonetici';
    const baslangic = {toMillis:()=>Date.parse('2027-11-15T12:00:00Z')};
    const bitis = {toMillis:()=>baslangic.toMillis()+3600000};
    auth = {currentUser:{uid,isAnonymous:false}};
    db = {collection:()=>({doc:()=>({get:async()=>({exists:true,data:()=>({yil,ay,baslangic,bitis})})})})};
    getYilAy = () => ({yil,ay});
    veriYuklendi = true;
    aktifDonem = {yil,ay};
    const kisi = {ad:'Ada Örnek',sicil:'007'};
    personelListesi = [{...kisi,id:1,mazeretler:[7],yillikIzinler:[5,6]}];
    const oncekiOnay = {tur:'yillik',gunler:[5,6],referans:'IZIN56'};
    const ret = {...kisi,yil,ay,tur:'mazeret',gunler:[7],durum:'reddedildi',
      referans:'RET007',id:'a'.repeat(32),oncekiOnay};
    portalIzleme = {yil,ay,uid,kayitlar:[ret,{...kisi,yil,ay,tur:'yillik',gunler:[8],
      durum:'reddedildi',referans:'YIL008',id:'b'.repeat(32)}],hareketler:[],kapandi:true,gecmis:[]};
    portalIzleri = [{pid:1,tur:'yillik',ref:oncekiOnay.referans,gunler:[5,6]}];
    _donemBulutRevizyonlari.set(getStorageKey(uid,yil,ay),1);
    kaydet = () => {};
    window.islemler = [];
    authFetch = async (url, opts) => {
      window.islemler.push([url,JSON.parse(opts.body)]);
      const onay = {...kisi,yil,ay,...oncekiOnay,durum:'onaylandi',id:'c'.repeat(32)};
      portalIzleme.kayitlar[0] = onay;
      portalIzleme.hareketler.push({...kisi,yil,ay,kaynak:'yonetici',eylem:'retSil',
        onceki:ret,sonraki:onay,zaman:bitis});
      return {ok:true,json:async()=>({ok:true,silindi:true,yil,ay,tur:ret.tur,gunler:ret.gunler,
        referans:ret.referans,korunanOnay:{...oncekiOnay,otomatik:false}})};
    };
    portalModalCiz(yil,ay);
  });
  assert.equal(await p.textContent('#portal-durum'),'Kapalı');
  await p.click('#portal-ret-baslik');
  assert.equal(await p.locator('[data-ret-sil]').count(),1);
  assert.match(await p.textContent('#portal-aktif'),/IZIN56/);
  assert.match(await p.textContent('#portal-ret-liste'),/RET007/);
  await p.fill('#portal-arsiv-ara','YIL008');
  assert.equal(await p.locator('[data-ret-sil]').count(),0);
  await p.fill('#portal-arsiv-ara','ada ornek');
  await gorunum(p,'yonetici-ret',320,'#portal-modal');
  let soru;
  p.once('dialog',d=>{ soru=d.message(); return d.dismiss(); });
  await p.click('[data-ret-sil]');
  assert.match(soru,/RET007.*korunacak/);
  assert.equal(await p.evaluate(()=>islemler.length),0);
  p.once('dialog',d=>d.accept());
  await p.click('[data-ret-sil]');
  const istekler = await p.evaluate(()=>window.islemler);
  assert.equal(istekler.length,1);
  assert.match(istekler[0][0],/mazeret_bildir$/);
  assert.deepEqual(istekler[0][1],{yil:2027,ay:12,gunler:[7],tur:'mazeret',yoneticiId:'a'.repeat(32),
    sil:true,duzeltme:{tur:'mazeret',gunler:[7],referans:'RET007',durum:'reddedildi'}});
  assert.equal(await p.locator('[data-ret-sil]').count(),0);
  assert.match(await p.textContent('#portal-arsiv-mesaj'),/Ret kaydı silindi/);
  assert.match(await p.textContent('#portal-gecmis-liste'),/Ret kaydı silindi/);
  assert.match(await p.textContent('#portal-aktif'),/IZIN56/);
  assert.deepEqual(await p.evaluate(()=>personelListesi[0].yillikIzinler),[5,6]);
  assert.deepEqual(await p.evaluate(()=>personelListesi[0].mazeretler),[7]);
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

for (const {tur,ad,alan} of izinTurleri) {
  portalTest(`${ad} çizelgeye otomatik gelir ve yönetici yalnız onay verirse iptal edilir`, async t => {
    const {p} = await sayfa(t, '/index.html');
    await p.clock.setFixedTime(new Date('2027-12-01T10:00:00Z'));
    await p.evaluate(({tur,alan}) => {
      const yil = 2027, ay = 12, uid = 'ornek-yonetici';
      const baslangic = {toMillis: () => Date.now() - 7200000};
      const bitis = {toMillis: () => Date.now() - 3600000};
      auth = {currentUser: {uid, isAnonymous: false}};
      db = {collection: () => ({doc: () => ({get: async () => ({exists: true,
        data: () => ({yil, ay, baslangic, bitis})})})})};
      getYilAy = () => ({yil, ay});
      veriYuklendi = true;
      aktifDonem = {yil, ay};
      personelListesi = [{id: 1, ad: 'Ada Örnek', sicil: '007', mazeretler: [2], [alan]: [3]}];
      const kayit = {ad: 'Ada Örnek', sicil: '007', yil, ay, tur, gunler: [5, 6],
        durum: 'onaylandi', otomatik: true, id: 'a'.repeat(32), kadroDocId: 'b'.repeat(64), referans: 'IZIN56'};
      portalIzleme = {yil, ay, uid, kayitlar: [kayit], hareketler: [], kapandi: true, gecmis: []};
      _donemBulutRevizyonlari.set(getStorageKey(uid, yil, ay), 1);
      kaydet = () => {};
      window.islemler = [];
      authFetch = async (url, opts) => {
        const veri = JSON.parse(opts.body);
        window.islemler.push([url, veri]);
        portalIzleme.hareketler.push({ad: kayit.ad, sicil: kayit.sicil, yil, ay, eylem: 'sil',
          kaynak: 'yonetici', onceki: kayit, sonraki: null, zaman: {toMillis: () => Date.now()}});
        portalIzleme.kayitlar = [];
        return {ok: true, json: async () => ({ok: true, silindi: true, yil, ay, tur: kayit.tur,
          gunler: kayit.gunler, referans: kayit.referans})};
      };
      portalEsitle();
      portalModalCiz(yil, ay);
    }, {tur,alan});
    assert.deepEqual(await p.evaluate(alan => personelListesi[0][alan], alan), [3, 5, 6]);
    assert.equal(await p.textContent('#portal-durum'), 'Kapalı');
    await p.click('#portal-aktif-baslik');
    const aktif = p.locator('#portal-aktif'), iptal = aktif.locator('[data-sil]');
    assert.ok((await aktif.textContent()).includes(ad));
    assert.equal(await aktif.locator('[data-duzenle]').innerText(), 'Düzenle');
    assert.equal(await iptal.innerText(), 'İptal et');
    p.once('dialog', d => d.dismiss());
    await iptal.click();
    assert.deepEqual(await p.evaluate(() => window.islemler), []);
    assert.deepEqual(await p.evaluate(alan => personelListesi[0][alan], alan), [3, 5, 6]);
    p.once('dialog', d => d.accept());
    await iptal.click();
    const islemler = await p.evaluate(() => window.islemler);
    assert.equal(islemler.length, 1);
    assert.match(islemler[0][0], /mazeret_bildir$/);
    assert.deepEqual(islemler[0][1], {yil: 2027, ay: 12, tur, gunler: [5, 6],
      yoneticiId: 'a'.repeat(32), sil: true,
      duzeltme: {tur, gunler: [5, 6], referans: 'IZIN56', durum: 'onaylandi'}});
    assert.deepEqual(await p.evaluate(alan => personelListesi[0][alan], alan), [3]);
    assert.deepEqual(await p.evaluate(() => personelListesi[0].mazeretler), [2]);
    assert.equal(await aktif.locator('button').count(), 0);
  });
}

portalTest('WhatsApp özeti yalnız kapalı defterin ayını ve anonim toplamları içerir, mesaj göndermez', async t => {
  const {p, istekler} = await sayfa(t, '/index.html');
  await p.clock.setFixedTime(new Date('2027-12-15T10:00:00Z'));
  const disIstekler = [];
  p.context().on('request', req => {
    const url = new URL(req.url());
    if (url.origin !== origin && (req.isNavigationRequest() || req.method() === 'POST'
        || /(^|\.)(wa\.me|whatsapp\.com)$/.test(url.hostname))) disIstekler.push(req.url());
  });
  await p.context().route('**/*', route => route.abort());
  await p.evaluate(() => {
    auth = {currentUser: {uid: 'test-yonetici', isAnonymous: false}};
    aktifDonem = {yil: 2027, ay: 12};
    getYilAy = () => aktifDonem;
    veriYuklendi = true;
    window.ozetTest = {ayarlar: [], sorgular: [], pano: [], acilan: []};
    window.open = (...args) => { ozetTest.acilan.push(args); };
    Object.defineProperty(navigator, 'clipboard', {value: {
      writeText: async metin => { ozetTest.pano.push(metin); }
    }});
    const kisi = {yil: 2028, ay: 1, ad: 'Deniz Örnek', sicil: 'SCL007', telefon: '5551234567',
      kadroDocId: 'a'.repeat(64), not: 'Mahrem açıklama', birim: 'Gizli birim', tur: 'mazeret',
      gunler: [2, 3], durum: 'onaylandi', otomatik: true, referans: 'MZT023'};
    const kayitlar = [
      kisi,
      {...kisi, tur: 'yillik', gunler: [4, 5], referans: 'YIL045'},
      {...kisi, ad: 'Ekin Örnek', sicil: 'SCL008', kadroDocId: 'b'.repeat(64), referans: 'MZT234'},
      {...kisi, ad: 'Oya Örnek', sicil: 'SCL009', kadroDocId: 'c'.repeat(64), durum: 'reddedildi',
        gunler: [10], referans: 'RED010', otomatik: false}
    ];
    const metadata = {fromCache: false, hasPendingWrites: false};
    db = {collection(ad) {
      if (ad === 'mazeret_donemleri') return {doc: id => ({get: async opts => {
        ozetTest.ayarlar.push([id, opts?.source]);
        const [yil, ay] = id.split('-').map(Number);
        const baslangic = {toMillis: () => Date.now() - 7200000};
        const bitis = {toMillis: () => Date.now() + (id === '2028-01' ? -3600000 : 3600000)};
        return {exists: true, data: () => ({yil, ay, baslangic, bitis}), metadata};
      }})};
      if (ad !== 'mazeret_bildirimleri') throw Error('Beklenmeyen koleksiyon');
      const kosullar = [];
      return {
        where(...kosul) { kosullar.push(kosul); return this; },
        async get(opts) {
          ozetTest.sorgular.push([kosullar, opts?.source]);
          const docs = kayitlar.map((k, i) => ({id: String(i).repeat(32), data: () => k}));
          return {docs, metadata, size: docs.length, empty: false, forEach: fn => docs.forEach(fn)};
        }
      };
    }};
    portalModalCiz(2027, 12);
  });
  const hazirla = p.locator('#portal-ozet-hazirla'), whatsapp = p.locator('#portal-whatsapp');
  const onizleme = p.locator('pre#portal-ozet-metin'), kopyala = p.locator('#portal-ozet-kopyala');
  async function paylasimKapali() {
    assert.equal(await p.textContent('#portal-durum'), 'Açık');
    assert.ok(await hazirla.isHidden() || await hazirla.isDisabled());
    assert.ok(await whatsapp.isHidden());
    assert.ok(await kopyala.isHidden() || await kopyala.isDisabled());
    assert.ok(await onizleme.isHidden());
    assert.ok(!await whatsapp.getAttribute('href'));
  }
  await paylasimKapali();
  assert.deepEqual(await p.evaluate(() => ozetTest.sorgular), []);
  await p.fill('#portal-donem', '2028-01');
  assert.equal(await p.textContent('#portal-durum'), 'Kapalı');
  assert.match(await p.textContent('#portal-modal .modal-header'), /Aralık 2027/);
  assert.deepEqual(await p.evaluate(() => ozetTest.ayarlar.at(-1)), ['2028-01', 'server']);
  await p.evaluate(() => { ozetTest.ayarlar = []; });
  await hazirla.click();
  await onizleme.waitFor();
  const metin = await onizleme.textContent();
  assert.match(metin, /Ocak 2028/);
  assert.match(metin, /Geçerli kaydı olan personel · 2\b/);
  assert.match(metin, /Mazeret · 4 kişi-gün/);
  assert.match(metin, /Yıllık izin · 2 kişi-gün/);
  assert.doesNotMatch(metin, /Aralık|Deniz|Ekin|Oya|Örnek|SCL00|5551234567|Mahrem|Gizli|MZT023|MZT234|YIL045|RED010|[a-c0-9]{32}/);
  assert.deepEqual(metin.match(/https?:\/\/\S+/g), [origin + '/mazeret.html?donem=2028-01']);
  const adres = new URL(await whatsapp.getAttribute('href'));
  assert.equal(adres.origin + adres.pathname, 'https://wa.me/');
  assert.deepEqual([...adres.searchParams], [['text', metin]]);
  assert.equal(await whatsapp.getAttribute('target'), '_blank');
  assert.deepEqual((await whatsapp.getAttribute('rel')).split(/\s+/).sort(), ['noopener', 'noreferrer']);
  assert.ok(await whatsapp.isVisible());
  for (const w of [320, 390, 1280]) {
    await p.locator('#portal-ozet').scrollIntoViewIfNeeded();
    await gorunum(p, 'whatsapp-ozeti', w, '#portal-modal');
  }
  await kopyala.click();
  assert.deepEqual(await p.evaluate(() => ozetTest.pano), [metin]);
  const ayarlar = await p.evaluate(() => ozetTest.ayarlar);
  assert.ok(ayarlar.length > 0);
  for (const okuma of ayarlar) assert.deepEqual(okuma, ['2028-01', 'server']);
  await p.fill('#portal-donem', '2028-02');
  await paylasimKapali();
  assert.deepEqual(await p.evaluate(() => ozetTest.sorgular), [[[['yil', '==', 2028], ['ay', '==', 1]], 'server']]);
  assert.deepEqual(await p.evaluate(() => ozetTest.acilan), []);
  assert.deepEqual(disIstekler, []);
  assert.deepEqual(istekler, []);
  assert.equal(p.context().pages().length, 1);
});

portalTest('Yönetici yalnız şifresi olan personele kurtarma kodu verir, kapatınca kod silinir', async t => {
  const {p} = await sayfa(t, '/index.html');
  await p.evaluate(() => {
    auth = {currentUser:{uid:'test-yonetici', isAnonymous:false}};
    db = {collection:()=>({doc:()=>({get:async()=>({exists:false})})})};
    window.hesapIstekleri = [];
    authFetch = async (url, opts) => {
      const veri = JSON.parse(opts.body);
      hesapIstekleri.push([url,veri]);
      const hesaplar = [
        {id:'a'.repeat(64),ad:'Örnek Ada',sicil:'007',aktif:true,kuruldu:false,epostaDurumu:'yok'},
        {id:'b'.repeat(64),ad:'<b>Örnek Efe</b>',sicil:'008',aktif:true,kuruldu:true,epostaDurumu:'dogrulandi'},
        {id:'c'.repeat(64),ad:'Eski Personel',aktif:false,kuruldu:true,epostaDurumu:'bekliyor'}
      ];
      return {ok:true,json:async()=>veri.islem === 'hesaplar' ? {ok:true,hesaplar,postaHazir:false} :
        {ok:true,kod:'00123456',amac:'sifirla',bitis:Date.now()+900000}};
    };
    portalModalCiz(2026,10);
  });
  const liste = p.locator('#portal-hesap-liste');
  await p.click('#portal-hesaplar summary');
  await liste.getByText(/İlk giriş bekleniyor/).waitFor();
  assert.equal(await liste.locator('b').count(),0);
  assert.ok(await liste.getByText('Pasif').isDisabled());
  assert.match(await p.textContent('#portal-hesap-posta'), /yapılandırılmamış/);
  await p.fill('#portal-hesap-ara','ornek ada');
  assert.equal(await liste.locator('button').count(),0);
  assert.match(await liste.innerText(), /İlk giriş bekleniyor/);
  await p.fill('#portal-hesap-ara','008');
  p.once('dialog',d=>d.dismiss());
  await liste.getByText('Şifreyi sıfırla').click();
  assert.equal(await p.evaluate(()=>hesapIstekleri.length),1);
  p.once('dialog',d=>d.accept());
  await liste.getByText('Şifreyi sıfırla').click();
  assert.equal(await p.textContent('#portal-hesap-deger'),'00123456');
  await gorunum(p,'yonetici-hesap',390,'#portal-modal');
  assert.match(await p.textContent('#portal-hesap-bilgi'), /Şifre yenileme/);
  await p.click('#portal-hesaplar summary');
  await p.waitForFunction(()=>document.querySelector('#portal-hesap-deger').textContent === '');
  const istekler = await p.evaluate(()=>hesapIstekleri);
  assert.ok(istekler.every(([url]) => url.endsWith('/kadro_dogrula')));
  assert.deepEqual(istekler.map(([,v])=>v),[{islem:'hesaplar'},
    {islem:'kodOlustur',id:'b'.repeat(64)}]);
  assert.doesNotMatch(await p.evaluate(()=>JSON.stringify(localStorage)), /00123456/);
});

portalTest('Kapalı ayın Excel dosyası yalnız açık seçimle indirilir ve ayrıca paylaşılır', async t => {
  const {p} = await sayfa(t, '/index.html');
  await p.evaluate(() => {
    auth = {currentUser:{uid:'yonetici',isAnonymous:false}};
    getYilAy = () => ({yil:2026,ay:9});
    aktifDonem = getYilAy();
    veriYuklendi = true;
    personelListesi = [{id:1,ad:'Ada Örnek', mazeretler:[3,6], yillikIzinler:[4], nobetIzinleri:[5]}];
    portalIzleri = [{pid:1,ref:'MZ0006',gunler:[6]}];
    db = {collection:ad=>{
      if (ad !== 'mazeret_donemleri') throw Error('Çizelgeyi sunucu okuyacak.');
      return {doc:()=>({get:async()=>({exists:false})})};
    }};
    window.excelIstekleri = [];
    window.paylasilan = [];
    Object.defineProperty(navigator,'canShare',{value:()=>true});
    Object.defineProperty(navigator,'share',{value:async veri=>{
      paylasilan.push([Object.keys(veri),veri.files[0].name]);
    }});
    authFetch = async (url,opts)=>{
      excelIstekleri.push([url,JSON.parse(opts.body)]);
      return new Response('PK-test',{headers:{'Content-Type':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}});
    };
    portalModalCiz(2026,9);
  });
  await p.fill('#portal-donem','2026-10');
  const paylas = p.locator('#portal-dosya-paylas');
  assert.ok(await paylas.isHidden());
  const bekle = p.waitForEvent('download');
  await p.click('#portal-dosya-indir');
  assert.equal((await bekle).suggestedFilename(),'Mazeret_2026_10.xlsx');
  const kayit = await p.evaluate(()=>excelIstekleri);
  assert.equal(kayit.length,1);
  assert.match(kayit[0][0],/\/mazeret_excel$/);
  assert.deepEqual(kayit[0][1],{yil:2026,ay:10,kayitliCizelge:true});
  assert.deepEqual(await p.evaluate(()=>paylasilan),[]);
  await paylas.click();
  assert.deepEqual(await p.evaluate(()=>paylasilan),[[['files'],'Mazeret_2026_10.xlsx']]);
  await p.fill('#portal-donem','2026-11');
  assert.ok(await paylas.isHidden());
  const bos = p.waitForEvent('download');
  await p.click('#portal-dosya-indir');
  assert.equal((await bos).suggestedFilename(),'Mazeret_2026_11.xlsx');
  assert.deepEqual(await p.evaluate(()=>excelIstekleri[1][1]),{yil:2026,ay:11,kayitliCizelge:true});
  await p.fill('#portal-donem','2026-09');
  const aktif = p.waitForEvent('download');
  await p.click('#portal-dosya-indir');
  assert.equal((await aktif).suggestedFilename(),'Mazeret_2026_09.xlsx');
  assert.deepEqual(await p.evaluate(()=>excelIstekleri[2][1]),{yil:2026,ay:9,kayitliCizelge:true});
});

portalTest('Defter Excel kaydedilen ayı bekler, yerel çakışma veya kayıt hatasında eski dosya üretmez', async t => {
  const {p} = await sayfa(t,'/index.html');
  await p.evaluate(() => {
    const uid = 'yonetici';
    auth = {currentUser:{uid,isAnonymous:false}};
    getYilAy = () => ({yil:2027,ay:1});
    aktifDonem = getYilAy();
    veriYuklendi = true;
    personelListesi = [{id:1,ad:'Ada Örnek',mazeretler:[3]}];
    window.anahtar = getStorageKey(uid,2027,1);
    _donemBulutRevizyonlari.set(anahtar,1);
    window.firebase = {firestore:{FieldValue:{serverTimestamp:()=>100}}};
    window.sira = [];
    const ref = id => ({id,doc:ref,collection:ref,get:async()=>({exists:false})});
    db = {collection:ref, runTransaction:async fn=>{
      sira.push('başladı');
      await new Promise(resolve=>{window.bitir=resolve;});
      window.bitir = null;
      if (window.kesinti) throw Error('Bağlantı kesildi');
      await fn({
        get:async()=>({data:()=>({_meta:{revision:_donemBulutRevizyonlari.get(anahtar)}})}),
        set:(belge,veri)=>{if(belge.id==='2027_1') sira.push(veri.personelListesi[0].mazeretler);}
      });
    }};
    authFetch = async (_,opts)=>{
      sira.push(JSON.parse(opts.body));
      return new Response('PK-test',{headers:{'Content-Type':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}});
    };
    portalModalCiz(2027,1);
  });
  const indir = p.locator('#portal-dosya-indir'), mesaj = p.locator('#portal-dosya-mesaj');
  await p.evaluate(async()=>{
    await kaydetDonem(2027,1);
    clearTimeout(_firestoreDebounceTimer);
  });
  await indir.click();
  await p.waitForFunction(()=>!!window.bitir);
  assert.ok(await indir.isDisabled());
  assert.deepEqual(await p.evaluate(()=>sira),['başladı']);
  const dosya = p.waitForEvent('download');
  await p.evaluate(()=>bitir());
  await dosya;
  const ilk = ['başladı',[3],{yil:2027,ay:1,kayitliCizelge:true}];
  assert.deepEqual(await p.evaluate(()=>sira),ilk);

  // İndirme, başlamış kaydı yeniden göndermesin ve başarısızsa durdursun.
  await p.evaluate(()=>{
    window.kesinti = true;
    personelListesi[0].mazeretler = [4];
    void kaydetDonem(2027,1,true);
  });
  await p.waitForFunction(()=>!!window.bitir);
  await indir.click();
  assert.ok(await indir.isDisabled());
  await p.evaluate(()=>bitir());
  await p.waitForSelector('#portal-dosya-indir:enabled');
  assert.match(await mesaj.textContent(),/bulut kaydı doğrulanamadı/);
  await p.evaluate(()=>_donemKayitHatalari.set(anahtar,'conflict'));
  await indir.click();
  assert.match(await mesaj.textContent(),/çakışıyor/);
  await p.evaluate(()=>_donemKayitHatalari.delete(anahtar));
  await indir.click();
  assert.match(await mesaj.textContent(),/kaydedilmemiş değişiklikler/);
  await p.evaluate(async()=>{
    localStorage.removeItem(anahtar + '_sync');
    window.kesinti = false;
    window.yerelYaz = donemiYereleYaz;
    await kaydetDonem(2027,1);
    clearTimeout(_firestoreDebounceTimer);
    personelListesi[0].mazeretler = [5];
    donemiYereleYaz = () => {throw Error('Tarayıcıda yer kalmadı');};
    await kaydetDonem(2027,1);
  });
  await indir.click();
  await p.waitForFunction(()=>!!window.bitir);
  await p.evaluate(()=>bitir());
  await p.waitForSelector('#portal-dosya-indir:enabled');
  assert.match(await mesaj.textContent(),/tarayıcıya kaydedilemedi/);
  assert.deepEqual(await p.evaluate(()=>sira),[...ilk,'başladı','başladı',[4]]);

  // Ocak ayındaki yerel taslak Şubat indirmesini engellemez.
  await p.fill('#portal-donem','2027-02');
  const subat = p.waitForEvent('download');
  await indir.click();
  assert.equal((await subat).suggestedFilename(),'Mazeret_2027_02.xlsx');
  assert.deepEqual(await p.evaluate(()=>sira.at(-1)),{yil:2027,ay:2,kayitliCizelge:true});
  await p.fill('#portal-donem','2027-01');
  await p.evaluate(async()=>{
    donemiYereleYaz = window.yerelYaz;
    await kaydetDonem(2027,1);
  });
  const ocak = p.waitForEvent('download');
  await indir.click();
  await p.waitForFunction(()=>!!window.bitir);
  await p.evaluate(()=>bitir());
  await ocak;
  assert.deepEqual(await p.evaluate(()=>sira.slice(-2)),[[5],{yil:2027,ay:1,kayitliCizelge:true}]);
});

portalTest('Defter Excel hazırlanırken ay, yerel kayıt veya oturum değişirse eski yanıt indirilmez', async t => {
  const {p} = await sayfa(t,'/index.html');
  const indirilen = [];
  p.on('download', d => indirilen.push(d.suggestedFilename()));
  await p.evaluate(()=>{
    auth = {currentUser:{uid:'yonetici',isAnonymous:false}};
    db = {collection:()=>({doc:()=>({get:async()=>({exists:false})})})};
    authFetch = async ()=>{
      await new Promise(resolve=>{window.yanitiVer=resolve;});
      return new Response('PK-test',{headers:{'Content-Type':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}});
    };
    portalModalCiz(2027,1);
  });
  const indir = p.locator('#portal-dosya-indir');
  await indir.click();
  await p.fill('#portal-donem','2027-02');
  await p.evaluate(()=>yanitiVer());
  await indir.click();
  await p.evaluate(()=>{
    _donemBulutRevizyonlari.set(getStorageKey('yonetici',2027,2),2);
    yanitiVer();
  });
  await p.waitForSelector('#portal-dosya-indir:enabled');
  assert.match(await p.textContent('#portal-dosya-mesaj'),/çizelge değişti/);
  await indir.click();
  await p.evaluate(()=>{
    auth.currentUser.uid = 'diger';
    yanitiVer();
  });
  await p.waitForFunction(()=>!document.getElementById('portal-dosya-indir').disabled);
  assert.ok(await p.isHidden('#portal-dosya-paylas'));
  assert.deepEqual(indirilen,[]);
});

portalTest('Defter Excel farkları yalnızca o indirme için seçim sunar, ay değişince veya başka hatada sıfırlanır', async t => {
  const {p} = await sayfa(t, '/index.html');
  const indirilen = [];
  p.on('download', d => indirilen.push(d.suggestedFilename()));
  await p.evaluate(() => {
    auth = {currentUser:{uid:'yonetici',isAnonymous:false}};
    getYilAy = () => ({yil:2027,ay:1});
    aktifDonem = getYilAy();
    veriYuklendi = true;
    personelListesi = [{id:1,ad:'Ada Örnek',mazeretler:[1],yillikIzinler:[2]}];
    portalIzleri = [{pid:1,ref:'MZ0001',gunler:[1]}];
    db = {collection:()=>({doc:()=>({get:async()=>({exists:false})})})};
    window.istekler = [];
    authFetch = async (_, opts) => {
      const veri = JSON.parse(opts.body);
      istekler.push(veri);
      if (!veri.cakismaOnceligi) {
        const hata = window.kapaliDegil ? {error:'Önce defteri kapatın.'}
          : {kod:'DEFTER_TUR_FARKI',error:'1 kişide toplam 1 gün farklı.'};
        return Response.json(hata, {status:409});
      }
      return new Response('PK-test',{headers:{'Content-Type':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}});
    };
    portalModalCiz(2027,1);
  });
  const fark = p.locator('#portal-dosya-fark');
  for (const secim of ['cizelge','portal']) {
    await p.click('#portal-dosya-indir');
    await fark.waitFor({state:'visible'});
    assert.match(await p.textContent('#portal-dosya-mesaj'), /1 gün/);
    assert.match(await fark.textContent(),/boş bırakılan günler boş kalır/);
    assert.match(await fark.textContent(),/eşleşmeyen kişileri yalnız “Çakışan günler”/);
    assert.ok(await p.isHidden('#portal-dosya-paylas'));
    const dosya = p.waitForEvent('download');
    await p.click('#portal-dosya-' + secim);
    await dosya;
    assert.ok(await fark.isHidden());
  }
  const istek = {yil:2027,ay:1,kayitliCizelge:true};
  assert.deepEqual(await p.evaluate(()=>istekler),[istek,{...istek,cakismaOnceligi:'cizelge'},istek,{...istek,cakismaOnceligi:'portal'}]);
  await p.click('#portal-dosya-indir');
  await p.click('#portal-dosya-vazgec');
  assert.ok(await fark.isHidden());
  await p.click('#portal-dosya-indir');
  await fark.waitFor({state:'visible'});
  await p.fill('#portal-donem','2027-02');
  assert.ok(await fark.isHidden());
  await p.fill('#portal-donem','2027-01');
  await p.evaluate(()=>{window.kapaliDegil=true;});
  await p.click('#portal-dosya-indir');
  await p.waitForSelector('#portal-dosya-indir:enabled');
  assert.ok(await fark.isHidden());
  assert.match(await p.textContent('#portal-dosya-mesaj'), /Önce defteri kapatın/);
  assert.deepEqual(indirilen,['Mazeret_2027_01.xlsx','Mazeret_2027_01.xlsx']);
});

portalTest('Yönetici seçili defter ayındaki mesai tercihlerini görür, önceki ayın dinleyicisi kapanır', async t => {
  const {p} = await sayfa(t, '/index.html');
  await p.evaluate(() => {
    auth = {currentUser:{uid:'yonetici',isAnonymous:false}};
    window.dinlenen = [];
    window.duran = [];
    db = {collection(ad) {
      if (ad === 'mazeret_donemleri') return {doc:()=>({get:async()=>({exists:false})})};
      if (ad !== 'mesai_tercihleri') throw Error('Beklenmeyen koleksiyon');
      const kosul = {};
      return {
        where(k, op, v) { if (op === '==') kosul[k]=v; return this; },
        onSnapshot(opts, fn) {
          const ay = kosul.ay;
          dinlenen.push(kosul);
          const satirlar = ay === 10 ? [
            {ad:'Örnek Ada',sicil:'007',tercih:'izin'},
            {ad:'<b>Örnek Efe</b>',sicil:'008',tercih:'mesai'}
          ] : [];
          const bildir = () => fn({metadata:{fromCache:false,hasPendingWrites:false},
            docs:satirlar.map(k => ({data:()=>({...kosul,...k})}))});
          bildir();
          if (ay === 10) window.eskiMesai = bildir;
          return () => duran.push(ay);
        }
      };
    }};
    portalModalCiz(2026,10);
  });
  await p.click('#portal-tercih-baslik');
  await p.waitForSelector('#portal-tercih-liste li');
  assert.match(await p.textContent('#portal-tercih-baslik'),/Ekim 2026/);
  assert.match(await p.textContent('#portal-tercih-durum'),/2 kişi/);
  const gruplar = p.locator('#portal-tercih-liste section');
  assert.match(await gruplar.first().innerText(),/Nöbet izni.*\(1\)[\s\S]*Örnek Ada/);
  assert.match(await gruplar.last().innerText(),/Fazla mesai.*\(1\)[\s\S]*Örnek Efe/);
  assert.equal(await p.locator('#portal-tercih-liste b').count(),0);
  await gorunum(p,'yonetici-tercihler',390,'#portal-modal');
  await p.fill('#portal-donem','2026-11');
  await p.evaluate(()=>eskiMesai());
  assert.equal(await gruplar.count(),0);
  assert.match(await p.textContent('#portal-tercih-durum'),/henüz tercih yok/);
  assert.deepEqual(await p.evaluate(()=>dinlenen),[{yil:2026,ay:10},{yil:2026,ay:11}]);
  await p.click('#portal-kapat');
  assert.deepEqual(await p.evaluate(()=>duran),[10,11]);
});

portalTest('Son liste: mazeret değişse de geçmişin günleri saklanır ve güncel işaretlerle ayrı taslakta açılır', async t => {
  const p = await sonListeEkrani(t);
  await p.click('#step-6 [onclick="cizelgeyiGecmiseKaydet()"]');
  const once = await p.evaluate(() => {
    const kayit = kayitOku();
    personelListesi[0].mazeretler = [1,3];
    kaydet();
    return kayit.gecmisNobetListesi;
  });
  assert.equal(once.atanan[1][0],'1');
  assert.equal(once.girdiImzasi,undefined);
  assert.deepEqual(await p.evaluate(()=>[kayitOku().sonucSnapshot,kayitOku().gecmisNobetListesi]),[null,once]);
  await p.reload();
  await p.click('#calisma-ac');
  assert.equal(await p.innerText('#son-arsiv'),'Geçmişteki nöbetleri önizle');
  await p.click('#son-arsiv');
  assert.match(await p.innerText('#son-sorun'),/mazeretli/);
  assert.ok(await p.isDisabled('#son-uygula'));
  assert.ok(await p.isEnabled('#son-calisma'));
  await p.evaluate(()=>{window.confirm=()=>true;});
  await p.click('#son-calisma');
  assert.equal(await p.textContent('label[for="calisma-mazeretler"] span'),'2');
  assert.equal(await p.evaluate(()=>hesaplananListe),null);
  assert.deepEqual(await p.evaluate(()=>JSON.parse(localStorage.getItem(getStorageKey('LOCAL',2027,2))).gecmisNobetListesi),once);
  await p.click('#calisma-iptal');
  await p.click('#son-iptal');
  await p.evaluate(()=>{personelListesi[0].ad='Yeni Kişi';});
  await p.click(sonExcel);
  assert.ok(await p.isHidden('#son-arsiv'));
});

portalTest('Son liste: eski cihaz yedeği yalnız aynı ay ve kadro için isteğe bağlı taslaktır', async t => {
  const p = await sonListeEkrani(t);
  await p.evaluate(()=>{
    const k = getStorageKey('LOCAL',2027,2);
    localStorage.setItem(k + '_recovery',localStorage.getItem(k));
    personelListesi[0].mazeretler=[3];
    kaydet();
  });
  await p.reload();
  await p.click('#calisma-ac');
  assert.match(await p.innerText('#son-arsiv'),/Önceki taslağı/);
  await p.click('#son-arsiv');
  assert.equal(await p.innerText(sonHucre(1,0)),'Kişi 1');
  assert.equal(await p.evaluate(()=>hesaplananListe),null);
  assert.equal(await p.evaluate(()=>JSON.parse(localStorage.getItem(getStorageKey('LOCAL',2027,2))).gecmisNobetListesi),undefined);
  await p.click('#son-iptal');
  await p.evaluate(()=>{
    const k = getStorageKey('LOCAL',2027,2) + '_recovery';
    const b = JSON.parse(localStorage.getItem(k));
    b.ayarlar.ay='3';
    localStorage.setItem(k,JSON.stringify(b));
  });
  await p.reload();
  await p.click('#calisma-ac');
  assert.ok(await p.isHidden('#son-arsiv'));
});

portalTest('Son liste: Excel dosyası ile pano aynı dönem kontrollerinden geçer ve eski dosya sonucu kullanılmaz', async t => {
  const p = await sonListeEkrani(t,false);
  await p.evaluate(()=>{
    // CDN olmadan çalışma kitabı okuma arayüzünü taklit et.
    window.ExcelJS = {Workbook:class {
      constructor() {
        this.xlsx = {load:async bytes=>{
          const ay = new Uint8Array(bytes)[0];
          const rows = [['Tarih','Gün','KVC','Mavi Kod #1','Mavi Kod #2'],
            ...Array.from({length:28},(_,i)=>[new Date(Date.UTC(2027,ay-1,i+1)),
              ['Pzt','Sal','Çar','Per','Cum','Cmt','Paz'][i%7],...[1,2,3].map(s=>'Kişi '+(i%7*3+s))])];
          this.worksheets = [{name:'Özet'},{name:'Nöbet Listesi',eachRow:fn=>rows.forEach((r,i)=>
            fn({cellCount:r.length+2,eachCell:cb=>[...r,'',ay===3?'Ek veri':' '].forEach((v,j)=>cb({value:v,text:String(v)},j+1))},i+1))}];
        }};
      }
    }};
  });
  const dosya = ay => p.setInputFiles('#son-dosya',{name:'nobet.xlsx',mimeType:'application/octet-stream',buffer:Buffer.from([ay])});
  await p.click('#calisma-ac');
  await dosya(1);
  await p.waitForSelector('#son-excel-hata:has-text("tarih")');
  assert.ok(await p.isHidden('#son-calisma'));
  await dosya(3);
  await p.waitForSelector('#son-excel-hata:has-text("Fazladan")');
  assert.ok(await p.isHidden('#son-calisma'));
  await dosya(2);
  await p.waitForSelector('#son-calisma:enabled');
  assert.equal(await p.innerText(sonHucre(1,0)),'Kişi 1');
  assert.equal(await p.evaluate(()=>hesaplananListe),null);
  await p.click('#son-aktar');
  await p.evaluate(()=>{
    sonListeDosyaOku = () => new Promise(resolve => { window.dosyaBitir = resolve; });
  });
  await dosya(2);
  await p.waitForFunction(()=>!!window.dosyaBitir);
  await p.evaluate(()=>{personelListesi[0].mazeretler=[8]; dosyaBitir('');});
  await p.waitForSelector('#son-excel-hata:has-text("Dönem veya liste değişti")');
  assert.ok(await p.isHidden('#son-calisma'));
});
