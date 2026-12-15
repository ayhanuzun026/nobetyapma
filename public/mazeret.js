'use strict';

const el = id => document.getElementById(id);
const AY_ADLARI = ['Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran',
  'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık'];
const GUN_ADLARI = ['Pazartesi', 'Salı', 'Çarşamba', 'Perşembe', 'Cuma', 'Cumartesi', 'Pazar'];
const TUR_ADLARI = { mazeret: 'Mazeret', yillik: 'Yıllık izin', rapor: 'Rapor' };
const ADIMLAR = ['kimlik', 'gun', 'kontrol', 'basari'];
const API = ['localhost', '127.0.0.1'].includes(location.hostname)
  ? 'http://127.0.0.1:5001/nobetyap-29acf/us-central1/' : '/';

const telefon = el('inp-telefon');
const tc = el('inp-tc');
const notAlani = el('inp-not');
const turler = Array.from(document.querySelectorAll('input[name="tur"]'));
let oturum = null;
let aktif = null;
let istek = null;

function telefonRakamlar(deger) {
  const sayilar = deger.replace(/\D/g, '');
  return sayilar.replace(/^(?:90|0)(?=5\d{9}$)/, '');
}

function telefonBicimle(deger) {
  let sayilar = deger.replace(/\D/g, '');
  if (/^905\d{9}$/.test(sayilar)) sayilar = '0' + sayilar.slice(2);
  return sayilar.replace(/^(0?5\d{2})(\d{0,3})(\d{0,2})(\d{0,2})$/, '$1 $2 $3 $4').trim();
}

function ayAdi({yil, ay}) {
  return `${AY_ADLARI[ay - 1]} ${yil}`;
}

function gunOzeti(gunler) {
  const araliklar = [];
  for (let i = 0; i < gunler.length; i++) {
    const bas = gunler[i];
    while (gunler[i + 1] === gunler[i] + 1) i++;
    araliklar.push(bas === gunler[i] ? String(bas) : `${bas}–${gunler[i]}`);
  }
  return araliklar.join(', ');
}

function siraliGunler() {
  return [...aktif.gunler].sort((a, b) => a - b);
}

function uyari(mesaj = '', alan) {
  el('uyari').textContent = mesaj;
  el('uyari').hidden = !mesaj;
  if (alan) {
    alan.setAttribute('aria-invalid', 'true');
    alan.setAttribute('aria-describedby', alan === telefon ? 'telefon-ipucu uyari' : 'uyari');
    alan.focus();
  }
  if (mesaj) el('uyari').scrollIntoView({block: 'nearest'});
}

function kartGoster(adim) {
  uyari();
  el('panel').dataset.adim = adim;
  el('btn-cikis').hidden = adim === 'kimlik' || adim === 'basari';
  el('adimlar').hidden = adim === 'basari';
  ADIMLAR.forEach(id => { el('kart-' + id).hidden = id !== adim; });
  Array.from(el('adimlar').children).forEach((li, i) => {
    const tamam = i < ADIMLAR.indexOf(adim);
    li.classList.toggle('tamam', tamam);
    li.firstElementChild.textContent = tamam ? '✓' : i + 1;
    if (ADIMLAR[i] === adim) li.setAttribute('aria-current', 'step');
    else li.removeAttribute('aria-current');
  });
  el('kart-' + adim).querySelector('h2').focus({preventScroll: true});
  window.scrollTo(0, 0);
}

function tcGoster(acik) {
  tc.type = acik ? 'text' : 'password';
  el('btn-goster').setAttribute('aria-pressed', String(acik));
  el('btn-goster').setAttribute('aria-label', acik ? 'Rakamları gizle' : 'Rakamları göster');
}

function alanHatasiniTemizle(alan) {
  alan.removeAttribute('aria-invalid');
  if (alan === telefon) alan.setAttribute('aria-describedby', 'telefon-ipucu');
  else alan.removeAttribute('aria-describedby');
}

function kimligiTemizle() {
  telefon.value = tc.value = '';
  tcGoster(false);
  [tc, telefon].forEach(alanHatasiniTemizle);
}

function taslakVar(a) {
  return a.gunler.size > 0 || a.not.trim() !== '';
}

function oturumuKapat() {
  istek?.abort();
  istek = null;
  oturum = aktif = null;
  kimligiTemizle();
  notAlani.value = '';
  turler.forEach(radio => { radio.checked = radio.defaultChecked; });
  for (const id of ['selam-metni', 'ozet-kisi', 'ozet-ay', 'ozet-tur', 'ozet-sayi', 'ozet-gun',
    'ozet-not', 'basari-metni', 'referans-kod', 'kopya-durum', 'secim-gunler', 'secim-sayisi',
    'ay-secici', 'gun-izgara', 'diger-taslaklar']) el(id).textContent = '';
  kartGoster('kimlik');
}

function cikis() {
  if (!oturum?.aylar.some(taslakVar) || confirm('Gönderilmemiş seçimleriniz silinecek. Çıkış yapılsın mı?')) {
    oturumuKapat();
  }
}

async function gonder(hedef, veri, buton, bekleme, basarili) {
  if (istek) return;
  uyari();
  const denetleyici = new AbortController();
  istek = denetleyici;
  const zamanlayici = setTimeout(() => denetleyici.abort(), 40000);
  const metin = buton.querySelector('span');
  const eski = metin.textContent;
  metin.textContent = bekleme;
  buton.setAttribute('aria-busy', 'true');
  const kilit = [buton, telefon, tc, el('btn-goster'), el('btn-duzenle'), el('btn-cikis')];
  kilit.forEach(b => { b.disabled = true; });
  let yanit, sonuc;
  try {
    yanit = await fetch(API + hedef, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(veri), signal: denetleyici.signal
    });
    sonuc = await yanit.json().catch(() => null);
  } catch {
    if (istek === denetleyici) uyari(hedef === 'mazeret_bildir'
      ? 'Gönderim doğrulanamadı. Bağlantınızı kontrol edin. Aynı gün ve türle tekrar denerseniz ikinci bir kayıt açılmaz.'
      : 'Bağlantı kurulamadı. İnternet bağlantınızı kontrol edip tekrar deneyin.');
    return;
  } finally {
    clearTimeout(zamanlayici);
    if (istek === denetleyici) istek = null;
    kilit.forEach(b => { b.disabled = false; });
    buton.removeAttribute('aria-busy');
    metin.textContent = eski;
  }
  if (denetleyici.signal.aborted) return;
  if (yanit.status === 401 || (hedef === 'mazeret_bildir' && yanit.status === 403)) {
    oturumuKapat();
    return uyari(sonuc?.error || 'Oturumunuz sona erdi. Tekrar giriş yapın.');
  }
  if (!yanit.ok || !sonuc?.ok) return uyari(sonuc?.error || 'İşlem doğrulanamadı. Lütfen tekrar deneyin.');
  basarili(sonuc);
}

function girisYap(event) {
  event.preventDefault();
  if (istek || oturum) return;
  const numara = telefonRakamlar(telefon.value);
  if (!/^5\d{9}$/.test(numara)) return uyari('Geçerli bir cep telefonu numarası girin.', telefon);
  if (!/^\d{6}$/.test(tc.value)) return uyari('T.C. kimlik numaranızın son 6 rakamını girin.', tc);
  tcGoster(false);
  return gonder('kadro_dogrula', {telefon: numara, tcSon6: tc.value}, el('btn-giris'), 'Doğrulanıyor…', oturumuAc);
}

function oturumuAc(veri) {
  kimligiTemizle();
  const izinli = turler.map(r => r.value).filter(t => !veri.turlar || veri.turlar.includes(t));
  if (!veri.token || !izinli.length || !Array.isArray(veri.aylar) || !veri.aylar.length ||
      veri.aylar.some(a => !Number.isInteger(a?.yil) || !Number.isInteger(a.ay) || a.ay < 1 || a.ay > 12)) {
    return uyari('Bildirim dönemi alınamadı. Lütfen çizelge sorumlusuna başvurun.');
  }
  turler.forEach(r => { r.parentElement.hidden = !izinli.includes(r.value); });
  oturum = {
    token: veri.token, ad: veri.ad || 'Personel', varsayilan: izinli[0],
    aylar: veri.aylar.map(({yil, ay}) => ({
      yil, ay, gunler: new Set(), tur: izinli[0], not: ''
    }))
  };
  const donem = new URLSearchParams(location.search).get('donem');
  const istenen = oturum.aylar.find(a => `${a.yil}-${String(a.ay).padStart(2, '0')}` === donem);
  el('donem-uyari').hidden = !donem || !!istenen;
  el('donem-uyari').textContent = 'Bağlantıdaki dönem için bildirim alınmıyor. Lütfen açık aylardan birini seçin.';
  el('selam-metni').textContent = `${oturum.ad}, nöbet tutamayacağınız günlere dokunun veya bir tarih aralığı seçin.`;
  const aylar = el('ay-secici');
  aylar.replaceChildren();
  oturum.aylar.forEach(a => {
    const b = document.createElement('button');
    b.textContent = ayAdi(a);
    b.onclick = () => {
      if (aktif !== a) aySec(a);
      el('donem-uyari').hidden = true;
    };
    aylar.append(b);
  });
  aySec(istenen || oturum.aylar[0]);
  kartGoster('gun');
}

function aySec(a) {
  aktif = a;
  const {yil, ay} = a;
  el('ay-adi').textContent = ayAdi(a);
  notAlani.value = a.not;
  notSayaci();
  turler.forEach(r => { r.checked = r.value === a.tur; });
  aralikGoster(false);
  const kap = el('gun-izgara');
  kap.replaceChildren();
  el('inp-bas').replaceChildren();
  el('inp-bit').replaceChildren();
  for (const kisaltma of ['Pzt', 'Sal', 'Çar', 'Per', 'Cum', 'Cmt', 'Paz']) {
    const h = document.createElement('span');
    h.className = 'gun-baslik';
    h.textContent = kisaltma;
    kap.append(h);
  }
  const ilk = (new Date(yil, ay - 1, 1).getDay() + 6) % 7;
  const aySonu = new Date(yil, ay, 0).getDate();
  const bugun = new Date().toLocaleDateString('tr-TR', {timeZone: 'Europe/Istanbul'});
  for (let gun = 1; gun <= aySonu; gun++) {
    const hg = (ilk + gun - 1) % 7;
    const b = document.createElement('button');
    b.className = 'gun' + (hg >= 5 ? ' son' : '');
    if (gun === 1) b.style.gridColumnStart = ilk + 1;
    b.dataset.gun = gun;
    b.textContent = gun;
    b.setAttribute('aria-label', `${gun} ${ayAdi(a)} ${GUN_ADLARI[hg]}`);
    if (new Date(yil, ay - 1, gun).toLocaleDateString('tr-TR') === bugun) b.setAttribute('aria-current', 'date');
    b.onclick = () => {
      if (a.gunler.has(gun)) a.gunler.delete(gun);
      else a.gunler.add(gun);
      secimiGuncelle();
    };
    kap.append(b);
    el('inp-bas').add(new Option(gun, gun));
    el('inp-bit').add(new Option(gun, gun));
  }
  secimiGuncelle();
}

function secimiGuncelle() {
  const gunler = siraliGunler();
  el('gun-izgara').querySelectorAll('button').forEach(b =>
    b.setAttribute('aria-pressed', String(aktif.gunler.has(Number(b.dataset.gun)))));
  oturum.aylar.forEach((a, i) => {
    const b = el('ay-secici').children[i];
    const taslak = a !== aktif && taslakVar(a);
    b.setAttribute('aria-pressed', String(a === aktif));
    b.setAttribute('aria-label', ayAdi(a) + (taslak ? ', taslak var' : ''));
    b.classList.toggle('taslak', taslak);
  });
  el('secim-sayisi').textContent = gunler.length ? `${gunler.length} gün seçildi` : 'Henüz gün seçilmedi';
  el('secim-gunler').textContent = gunOzeti(gunler);
  el('btn-incele').disabled = el('btn-temizle').disabled = !gunler.length;
  const diger = oturum.aylar.filter(a => a !== aktif && taslakVar(a));
  el('diger-taslaklar').hidden = !diger.length;
  el('diger-taslaklar').textContent = `Diğer taslaklarınız (${diger.map(ayAdi).join(', ')}) ayrı gönderilir.`;
}

function aralikGoster(acik) {
  el('aralik').hidden = !acik;
  el('btn-aralik').setAttribute('aria-expanded', String(acik));
}

function aralikSec() {
  const bas = Number(el('inp-bas').value);
  const bit = Number(el('inp-bit').value);
  for (let g = Math.min(bas, bit); g <= Math.max(bas, bit); g++) aktif.gunler.add(g);
  aralikGoster(false);
  secimiGuncelle();
  el('btn-aralik').focus();
}

function notSayaci() {
  el('sayac').textContent = `${notAlani.value.length}/500`;
}

function incele() {
  if (!aktif?.gunler.size) return;
  el('ozet-kisi').textContent = oturum.ad;
  el('ozet-ay').textContent = ayAdi(aktif);
  el('ozet-tur').textContent = TUR_ADLARI[aktif.tur];
  el('ozet-sayi').textContent = `${aktif.gunler.size} gün`;
  el('ozet-gun').textContent = gunOzeti(siraliGunler());
  el('not-satiri').hidden = !aktif.not.trim();
  el('ozet-not').textContent = aktif.not.trim();
  kartGoster('kontrol');
}

function bildirGonder() {
  if (el('panel').dataset.adim !== 'kontrol' || !aktif?.gunler.size) return;
  const {yil, ay, tur} = aktif;
  return gonder('mazeret_bildir', {
    token: oturum.token, yil, ay, gunler: siraliGunler(), tur, not: aktif.not.trim()
  }, el('btn-gonder'), 'Gönderiliyor…', makbuzGoster);
}

function makbuzGoster(sonuc) {
  if (!sonuc.referans) return uyari('Referans kodu alınamadı. Çizelge sorumlusuna başvurun.');
  el('basari-baslik').textContent = sonuc.tekrar ? 'Bu bildirim zaten kayıtlı' : 'Bildiriminiz alındı';
  el('basari-metni').textContent = `${TUR_ADLARI[aktif.tur]} · ${gunOzeti(siraliGunler())} ${ayAdi(aktif)} (${aktif.gunler.size} gün)`;
  el('referans-kod').textContent = sonuc.referans;
  el('kopya-durum').textContent = '';
  el('onay-bilgisi').textContent = sonuc.tekrar
    ? 'İlk bildiriminizin kodu gösteriliyor. Yeni kayıt açılmadı ve önceki notunuz değişmedi.'
    : 'Referans kodunuzu saklayın. Bildiriminiz yönetici onayından sonra çizelgeye işlenecek.';
  aktif.gunler.clear();
  aktif.not = notAlani.value = '';
  aktif.tur = oturum.varsayilan;
  const sonraki = oturum.aylar.find(taslakVar);
  el('btn-yeni').textContent = sonraki ? `${ayAdi(sonraki)} taslağına dön` : 'Yeni bildirim';
  kartGoster('basari');
}

el('kart-kimlik').onsubmit = girisYap;
el('btn-goster').onclick = () => tcGoster(tc.type === 'password');
tc.onpaste = event => {
  const rakamlar = event.clipboardData?.getData('text').replace(/\D/g, '');
  if (rakamlar?.length > 6) {
    event.preventDefault();
    tc.value = '';
    uyari('Yalnızca son 6 rakamı girin.', tc);
  }
};
for (const alan of [telefon, tc]) {
  alan.oninput = () => {
    const yeni = alan === telefon ? telefonBicimle(alan.value) : alan.value.replace(/\D/g, '').slice(0, 6);
    if (alan.value !== yeni) alan.value = yeni;
    alanHatasiniTemizle(alan);
    uyari();
  };
}
el('btn-aralik').onclick = () => aralikGoster(el('aralik').hidden);
el('inp-bas').onchange = () => {
  if (+el('inp-bit').value < +el('inp-bas').value) el('inp-bit').value = el('inp-bas').value;
};
el('btn-ekle').onclick = aralikSec;
el('btn-temizle').onclick = () => {
  aktif.gunler.clear();
  secimiGuncelle();
};
turler.forEach(r => { r.onchange = () => { if (r.checked) aktif.tur = r.value; }; });
notAlani.oninput = () => {
  aktif.not = notAlani.value;
  notSayaci();
};
el('btn-incele').onclick = incele;
el('btn-duzenle').onclick = () => kartGoster('gun');
el('btn-gonder').onclick = bildirGonder;
el('btn-kopyala').onclick = async () => {
  try {
    await navigator.clipboard.writeText(el('referans-kod').textContent);
    el('kopya-durum').textContent = 'Referans kodu kopyalandı.';
  } catch {
    el('kopya-durum').textContent = 'Kopyalamak için kodu seçin.';
  }
};
el('btn-yeni').onclick = () => {
  aySec(oturum.aylar.find(taslakVar) || aktif);
  kartGoster('gun');
};
el('btn-cikis').onclick = el('btn-bitir').onclick = cikis;
el('btn-yardim').onclick = () => el('yardim-penceresi').showModal();
window.addEventListener('pagehide', oturumuKapat);
