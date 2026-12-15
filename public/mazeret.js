'use strict';

const el = id => document.getElementById(id);
const AY_ADLARI = ['Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran',
  'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık'];
const GUN_ADLARI = ['Pazartesi', 'Salı', 'Çarşamba', 'Perşembe', 'Cuma', 'Cumartesi', 'Pazar'];
const TUR_ADLARI = { mazeret: 'Mazeret', yillik: 'Yıllık izin' };
const TUR_KODLARI = { mazeret: 'MZ', yillik: 'Yİ' };
const DURUMLAR = {
  secili: 'Seçili', listede: 'Listede', bekliyor: 'Onay bekliyor',
  onaylandi: 'Onaylandı', reddedildi: 'Reddedildi', kayitli: 'Kayıtlı'
};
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
    'ay-secici', 'gun-izgara', 'diger-taslaklar', 'kontrol-aciklama', 'bildirim-listesi',
    'toplu-ozet', 'toplu-referans', 'duzenleme', 'liste-sayisi', 'takvim-satirlari',
    'takvim-cakisma', 'durum-anahtar', 'liste-sonuc']) el(id).textContent = '';
  el('takvim-kayitlar').querySelector('summary').textContent = '';
  kartGoster('kimlik');
}

function cikis() {
  if ((!oturum?.liste.length && !oturum?.aylar.some(taslakVar)) ||
      confirm('Gönderilmemiş seçimleriniz silinecek. Çıkış yapılsın mı?')) {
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
      method: 'POST', cache: 'no-store', headers: {'Content-Type': 'application/json'},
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
    liste: [], duzenlenen: null, onizleme: [], gonderilen: [],
    aylar: veri.aylar.map(({yil, ay}) => ({
      yil, ay, gunler: new Set(), tur: izinli[0], not: ''
    }))
  };
  el('takvim-uyari').hidden = !veri.takvimEksik;
  for (const k of veri.bildirimler || []) {
    if (k && Object.hasOwn(TUR_ADLARI, k.tur) && Array.isArray(k.gunler) &&
        ['bekliyor', 'onaylandi', 'reddedildi'].includes(k.durum)) {
      oturum.gonderilen.push(k);
    }
  }
  const donem = new URLSearchParams(location.search).get('donem');
  const istenen = oturum.aylar.find(a => `${a.yil}-${String(a.ay).padStart(2, '0')}` === donem);
  el('donem-uyari').hidden = !donem || !!istenen;
  el('donem-uyari').textContent = 'Bağlantıdaki dönem için bildirim alınmıyor. Lütfen açık aylardan birini seçin.';
  el('selam-metni').textContent = `${oturum.ad}, her mazereti ayrı bir notla listeye ekleyip hepsini birlikte gönderebilirsiniz.`;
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
  listeyiCiz();
  aySec(istenen || oturum.aylar[0]);
  kartGoster('gun');
}

function aySec(a) {
  aktif = a;
  uyari();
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
    b.dataset.tarih = `${gun} ${ayAdi(a)} ${GUN_ADLARI[hg]}`;
    b.append(String(gun), document.createElement('small'));
    if (new Date(yil, ay - 1, gun).toLocaleDateString('tr-TR') === bugun) b.setAttribute('aria-current', 'date');
    b.onclick = () => {
      uyari();
      if (a.gunler.has(gun)) a.gunler.delete(gun);
      else a.gunler.add(gun);
      secimiGuncelle();
    };
    kap.append(b);
    el('inp-bas').add(new Option(gun, gun));
    el('inp-bit').add(new Option(gun, gun));
  }
  gonderilenleriCiz();
  secimiGuncelle();
}

function aktifAyda(k) {
  return k.ay === aktif.ay && k.yil === aktif.yil;
}

function gonderilenleriCiz() {
  const detay = el('takvim-kayitlar');
  const kayitlar = oturum.gonderilen.filter(aktifAyda).sort((a,b) => a.gunler[0] - b.gunler[0]);
  detay.hidden = kayitlar.length === 0;
  detay.open = false;
  detay.querySelector('summary').textContent = `Gönderdiğim bildirimler (${kayitlar.length})`;
  el('takvim-satirlari').replaceChildren();
  for (const k of kayitlar) {
    const satir = document.createElement('div');
    const durum = document.createElement('span');
    durum.dataset.durum = k.durum;
    durum.textContent = DURUMLAR[k.durum];
    const kod = document.createElement('small');
    kod.textContent = `Referans ${k.referans}`;
    satir.append(bildirimMetni(k), durum, kod);
    el('takvim-satirlari').append(satir);
  }
}

function takvimIsaretleriniGuncelle() {
  const kayitlar = oturum.gonderilen.filter(aktifAyda);
  const liste = oturum.liste.filter(k => aktifAyda(k) && k !== oturum.duzenlenen);
  const durumlar = new Set();
  const cakisan = [];
  for (const b of el('gun-izgara').querySelectorAll('button')) {
    const gun = Number(b.dataset.gun);
    const secili = aktif.gunler.has(gun);
    const ekli = liste.find(k => k.gunler.includes(gun));
    const gecmis = kayitlar.filter(k => k.gunler.includes(gun));
    const onceki = gecmis.find(k => k.durum === 'onaylandi') ||
      gecmis.find(k => k.durum !== 'reddedildi') || gecmis[0];
    const durum = secili ? 'secili' : ekli ? 'listede' : onceki?.durum;
    const tur = secili ? aktif.tur : (ekli || onceki)?.tur;
    const aciklama = [b.dataset.tarih];
    if (secili || ekli) aciklama.push(TUR_ADLARI[tur] + ', ' + DURUMLAR[durum]);
    if (secili && onceki && onceki.durum !== 'reddedildi') cakisan.push(gun);
    for (const k of gecmis) aciklama.push(TUR_ADLARI[k.tur] + ', ' + DURUMLAR[k.durum]);
    if (durum) durumlar.add(durum);
    b.disabled = !!ekli;
    b.dataset.durum = durum || '';
    b.setAttribute('aria-pressed', String(secili));
    b.setAttribute('aria-label', aciklama.join(', '));
    b.title = aciklama.join(' · ');
    b.lastElementChild.textContent = tur ? TUR_KODLARI[tur] +
      (!secili && !ekli && gecmis.length > 1 ? '+' : '') : '';
  }
  el('takvim-anahtar').hidden = !durumlar.size;
  el('listede-ipucu').hidden = !liste.length;
  el('durum-anahtar').replaceChildren();
  for (const durum of Object.keys(DURUMLAR)) {
    if (!durumlar.has(durum)) continue;
    const etiket = document.createElement('span');
    etiket.dataset.durum = durum;
    etiket.textContent = DURUMLAR[durum];
    el('durum-anahtar').append(etiket);
  }
  el('takvim-cakisma').hidden = !cakisan.length;
  el('takvim-cakisma').textContent = cakisan.length
    ? `${gunOzeti(cakisan)} ${ayAdi(aktif)} için daha önce bildirim gönderdiniz. Yeni bildirim önceki kaydı değiştirmez.` : '';
}

function secimiGuncelle() {
  const gunler = siraliGunler();
  el('liste-sonuc').hidden = true;
  takvimIsaretleriniGuncelle();
  oturum.aylar.forEach((a, i) => {
    const b = el('ay-secici').children[i];
    const secili = a.ay === aktif.ay && a.yil === aktif.yil;
    const taslak = !secili && taslakVar(a);
    b.disabled = !!oturum.duzenlenen;
    b.setAttribute('aria-pressed', String(secili));
    b.setAttribute('aria-label', ayAdi(a) + (taslak ? ', taslak var' : ''));
    b.classList.toggle('taslak', taslak);
  });
  el('secim-sayisi').textContent = gunler.length ? `${gunler.length} gün seçildi` : 'Henüz gün seçilmedi';
  el('secim-gunler').textContent = gunOzeti(gunler);
  el('btn-listeye-ekle').disabled = el('btn-temizle').disabled = !gunler.length;
  el('btn-listeye-ekle').textContent = oturum.duzenlenen ? 'Değişiklikleri kaydet'
    : gunler.length ? `+ Listeye ekle (${gunler.length} gün)` : '+ Listeye ekle';
  incelemeDugmesi();
}

function incelemeDugmesi() {
  const adet = oturum.liste.length;
  const yeni = aktif.gunler.size > 0;
  el('btn-takvime-don').hidden = !adet || yeni;
  el('btn-incele').disabled = (!adet && !yeni) || (!yeni && !!aktif.not.trim());
  el('btn-incele').querySelector('span').textContent = adet
    ? `Listeyi incele (${adet + Number(yeni)})` : 'Bildirimi incele';
  el('liste-ipucu').textContent = !yeni && aktif.not.trim()
    ? 'Notunuz için gün seçin veya notu temizleyin.'
    : adet && yeni ? 'Son seçiminiz de inceleme ekranına eklenecek.'
    : adet ? 'Listeniz henüz gönderilmedi.'
    : 'Tek bildirim için doğrudan incelemeye geçebilirsiniz.';
  const diger = oturum.aylar.filter(a => a !== aktif && taslakVar(a));
  el('diger-taslaklar').hidden = !diger.length || !!oturum.duzenlenen;
  el('diger-taslaklar').textContent = `${diger.map(ayAdi).join(', ')} için eklenmemiş taslak var. Birlikte göndermek için o aya dönüp “Listeye ekle”ye dokunun.`;
}

function aralikGoster(acik) {
  el('aralik').hidden = !acik;
  el('btn-aralik').setAttribute('aria-expanded', String(acik));
}

function aralikSec() {
  const bas = Number(el('inp-bas').value);
  const bit = Number(el('inp-bit').value);
  const gunler = [];
  for (let g = Math.min(bas, bit); g <= Math.max(bas, bit); g++) gunler.push(g);
  const cakisan = gunler.filter(g => el('gun-izgara').querySelector(`[data-gun="${g}"]`).disabled);
  if (cakisan.length) return uyari(`${gunOzeti(cakisan)} ${ayAdi(aktif)} zaten listede. Aralığı değiştirin.`);
  uyari();
  gunler.forEach(g => aktif.gunler.add(g));
  aralikGoster(false);
  secimiGuncelle();
  el('btn-aralik').focus();
}

function notSayaci() {
  el('sayac').textContent = `${notAlani.value.length}/500`;
}

function bildirimMetni(kayit) {
  return `${TUR_ADLARI[kayit.tur]} · ${gunOzeti(kayit.gunler)} ${ayAdi(kayit)}`;
}

function taslagiOku() {
  const {yil, ay, tur} = aktif;
  return {yil, ay, tur, gunler: siraliGunler(), not: aktif.not.trim()};
}

function taslagiTemizle() {
  aktif.gunler.clear();
  aktif.not = notAlani.value = '';
  aktif.tur = oturum.varsayilan;
}

function kartEkle(kap, kayit, notGoster = true) {
  const kart = document.createElement('article');
  const baslik = document.createElement('strong');
  baslik.textContent = bildirimMetni(kayit);
  kart.append(baslik);
  if (notGoster && kayit.not) {
    const not = document.createElement('p');
    not.textContent = kayit.not;
    kart.append(not);
  }
  kap.append(kart);
  return kart;
}

function listeyiCiz() {
  const liste = el('bildirim-listesi');
  liste.replaceChildren();
  const adet = oturum.liste.length;
  el('liste-baslik').hidden = !adet;
  el('liste-sayisi').textContent = `${adet} kayıt · ${oturum.liste.reduce((n,k) => n + k.gunler.length, 0)} gün`;
  for (const k of oturum.liste) {
    const kart = kartEkle(liste, k);
    const islemler = document.createElement('div');
    for (const metin of ['Düzenle', 'Kaldır']) {
      const btn = document.createElement('button');
      btn.textContent = metin;
      btn.setAttribute('aria-label', `${metin}, ${bildirimMetni(k)}`);
      btn.onclick = () => {
        if (metin === 'Düzenle') return duzenle(k);
        oturum.liste = oturum.liste.filter(kayit => kayit !== k);
        listeyiCiz();
        aySec(aktif);
      };
      islemler.append(btn);
    }
    kart.append(islemler);
  }
}

function duzenle(kayit) {
  // Düzenleme sırasında formdaki diğer taslaklara dokunma.
  oturum.duzenlenen = kayit;
  el('liste-alani').hidden = !!kayit;
  el('duzenleme').hidden = el('btn-vazgec').hidden = !kayit;
  if (kayit) {
    el('duzenleme').textContent = `Düzenleniyor · ${bildirimMetni(kayit)}`;
    oturum.oncekiAy = aktif;
    aySec({...kayit, gunler: new Set(kayit.gunler)});
    el('duzenleme').scrollIntoView({block: 'start'});
  } else {
    aySec(oturum.oncekiAy);
    el('liste-alani').scrollIntoView({block: 'nearest'});
  }
}

function listeyeEkle() {
  if (!aktif.gunler.size) return;
  const kayit = taslagiOku();
  const duzenleme = !!oturum.duzenlenen;
  if (duzenleme) {
    const taslak = oturum.aylar.find(a => a.yil === aktif.yil && a.ay === aktif.ay);
    const cakisan = kayit.gunler.filter(g => taslak.gunler.has(g));
    if (cakisan.length) return uyari(`${gunOzeti(cakisan)} ${ayAdi(aktif)} henüz eklemediğiniz seçimlerinizde var.`);
    const i = oturum.liste.indexOf(oturum.duzenlenen);
    oturum.liste[i] = kayit;
    listeyiCiz();
    duzenle(null);
  } else {
    oturum.liste.push(kayit);
    taslagiTemizle();
    listeyiCiz();
    aySec(aktif);
  }
  const sonuc = el('liste-sonuc');
  sonuc.textContent = `✓ ${bildirimMetni(kayit)} ${duzenleme ? 'güncellendi' : 'listeye eklendi'}.`;
  sonuc.hidden = false;
  sonuc.scrollIntoView({block: 'center'});
}

function incele() {
  if (oturum.duzenlenen || el('btn-incele').disabled) return;
  const kayitlar = [...oturum.liste];
  if (aktif.gunler.size) kayitlar.push(taslagiOku());
  if (!kayitlar.length) return;
  oturum.onizleme = kayitlar;
  const tek = kayitlar.length === 1;
  el('tek-ozet').hidden = !tek;
  el('toplu-ozet').replaceChildren();
  el('kontrol-aciklama').textContent = tek
    ? 'Yalnızca aşağıdaki günler yöneticiye iletilecek.'
    : `${oturum.ad}, aşağıdaki ${kayitlar.length} kayıt birlikte iletilecek. Yönetici her kaydı ayrı değerlendirecek.`;
  if (tek) {
    const k = kayitlar[0];
    el('ozet-kisi').textContent = oturum.ad;
    el('ozet-ay').textContent = ayAdi(k);
    el('ozet-tur').textContent = TUR_ADLARI[k.tur];
    el('ozet-sayi').textContent = `${k.gunler.length} gün`;
    el('ozet-gun').textContent = gunOzeti(k.gunler);
    el('not-satiri').hidden = !k.not;
    el('ozet-not').textContent = k.not;
  } else {
    for (const k of kayitlar) kartEkle(el('toplu-ozet'), k);
  }
  el('btn-gonder').querySelector('span').textContent = tek ? 'Bildirimi gönder' : 'Tümünü gönder';
  kartGoster('kontrol');
}

function bildirGonder() {
  if (el('panel').dataset.adim !== 'kontrol' || !oturum.onizleme.length) return;
  const {token, onizleme} = oturum;
  const veri = onizleme.length === 1 ? {token, ...onizleme[0]} : {token, bildirimler: onizleme};
  return gonder('mazeret_bildir', veri, el('btn-gonder'), 'Gönderiliyor…', makbuzGoster);
}

function makbuzGoster(sonuc) {
  const kayitlar = oturum.onizleme;
  const tek = kayitlar.length === 1;
  const yanitlar = tek ? [sonuc] : sonuc.bildirimler;
  if (!Array.isArray(yanitlar) || yanitlar.length !== kayitlar.length ||
      yanitlar.some((y, i) => !y?.referans || (!tek && (y.yil !== kayitlar[i].yil ||
        y.ay !== kayitlar[i].ay || y.tur !== kayitlar[i].tur ||
        JSON.stringify(y.gunler) !== JSON.stringify(kayitlar[i].gunler))))) {
    return uyari('Tüm referans kodları doğrulanamadı. Listeniz korunuyor. Aynı listeyi tekrar gönderebilirsiniz.');
  }
  const tekrar = yanitlar.filter(y => y.tekrar).length;
  // Aynı gün ve türle tekrar gönderilen veya reddedildikten sonra yenilenen
  // bildirimler sunucudaki aynı belgenin yeni görünümüdür.
  kayitlar.forEach(({yil, ay, gunler, tur}, i) => {
    const y = yanitlar[i];
    const eski = oturum.gonderilen.find(k => k.yil === yil && k.ay === ay &&
      k.tur === tur && k.gunler.join(',') === gunler.join(','));
    const durum = y.durum || (y.tekrar ? eski?.durum || 'kayitli' : 'bekliyor');
    const yeni = {yil, ay, gunler, tur, durum, referans: y.referans};
    if (eski) Object.assign(eski, yeni);
    else oturum.gonderilen.push(yeni);
  });
  el('basari-baslik').textContent = tek
    ? (tekrar ? 'Bu bildirim zaten kayıtlı' : 'Bildiriminiz alındı')
    : (tekrar === kayitlar.length ? 'Bu bildirimler zaten kayıtlı' : 'Bildirimleriniz alındı');
  el('basari-metni').textContent = tek
    ? `${bildirimMetni(kayitlar[0])} (${kayitlar[0].gunler.length} gün)`
    : `${kayitlar.length - tekrar} yeni bildirim${tekrar ? ` · ${tekrar} önceden kayıtlı` : ''}`;
  el('referans-baslik').textContent = tek ? 'Referans kodunuz' : 'Referans kodlarınız';
  el('referans-kod').textContent = tek ? yanitlar[0].referans : '';
  el('toplu-referans').replaceChildren();
  if (!tek) {
    yanitlar.forEach((y, i) => {
      const kart = kartEkle(el('toplu-referans'), kayitlar[i], false);
      const kod = document.createElement('div');
      kod.textContent = y.referans;
      kart.append(kod);
      if (y.tekrar) kart.append('Önceden kayıtlı');
    });
  }
  oturum.kopya = tek ? yanitlar[0].referans :
    yanitlar.map((y, i) => `${bildirimMetni(kayitlar[i])} · ${y.referans}`).join('\n');
  el('btn-kopyala').querySelector('span').textContent = tek ? 'Kodu kopyala' : 'Kodları kopyala';
  el('kopya-durum').textContent = '';
  el('onay-bilgisi').textContent = (tekrar ? 'Daha önce iletilen kayıtların referansı ve notu değişmedi. ' : '') +
    (tekrar < kayitlar.length ? 'Yeni bildirimler yönetici onayından sonra çizelgeye işlenecek.' : '');
  taslagiTemizle();
  oturum.liste = [];
  oturum.onizleme = [];
  listeyiCiz();
  const sonraki = oturum.aylar.find(taslakVar);
  el('btn-yeni').textContent = sonraki ? `${ayAdi(sonraki)} taslağına dön` : 'Takvime dön';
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
turler.forEach(r => { r.onchange = () => {
  if (!r.checked) return;
  aktif.tur = r.value;
  takvimIsaretleriniGuncelle();
}; });
notAlani.oninput = () => {
  aktif.not = notAlani.value;
  notSayaci();
  incelemeDugmesi();
};
el('btn-listeye-ekle').onclick = listeyeEkle;
el('btn-takvime-don').onclick = () => {
  const ay = el('ay-secici').querySelector('[aria-pressed="true"]');
  ay.focus({preventScroll: true});
  el('ay-secici').scrollIntoView({block: 'start'});
};
el('btn-vazgec').onclick = () => duzenle(null);
el('btn-incele').onclick = incele;
el('btn-duzenle').onclick = () => kartGoster('gun');
el('btn-gonder').onclick = bildirGonder;
el('btn-kopyala').onclick = async () => {
  try {
    await navigator.clipboard.writeText(oturum.kopya);
    el('kopya-durum').textContent = 'Kopyalandı.';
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
