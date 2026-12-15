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
const YONLENDIRME = el('defter-yonlendirme').textContent;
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

const tarihSaat = new Intl.DateTimeFormat('tr-TR', {
  timeZone: 'Europe/Istanbul', day: 'numeric', month: 'long', year: 'numeric',
  hour: '2-digit', minute: '2-digit'
});

function ayKodu({yil, ay}) {
  return `${yil}-${String(ay).padStart(2, '0')}`;
}

function gecerliAy(a) {
  return Number.isInteger(a?.yil) && a.yil >= 2000 && a.yil <= 2200 &&
    Number.isInteger(a.ay) && a.ay >= 1 && a.ay <= 12;
}

function gecerliKayit(k, ay) {
  if (typeof k?.tur !== 'string' || !Object.hasOwn(TUR_ADLARI, k.tur) || typeof k.referans !== 'string' ||
      !/^[A-Z0-9]{6}$/.test(k.referans) || !Array.isArray(k.gunler) || !k.gunler.length) return false;
  const son = new Date(ay.yil, ay.ay, 0).getDate();
  return k.gunler.every((g, i) => Number.isInteger(g) && g >= 1 && g <= son && (!i || g > k.gunler[i - 1]));
}

function gecerliBildirim(k) {
  return gecerliAy(k) && gecerliKayit(k, k) && ['bekliyor', 'onaylandi', 'reddedildi'].includes(k.durum) &&
    (k.otomatik === undefined || k.otomatik === false ||
      (k.otomatik === true && k.tur === 'mazeret' && k.durum === 'onaylandi')) &&
    (k.oncekiOnay == null || (k.durum !== 'onaylandi' && gecerliKayit(k.oncekiOnay, k)));
}

function ayniBildirim(a, b) {
  return a.yil === b.yil && a.ay === b.ay && a.tur === b.tur && a.gunler.join() === b.gunler.join();
}

function onayBilgisi(tur, eski) {
  if (tur === 'yillik') return 'Yıllık izin için yönetici onayı gerekir.';
  if (eski?.oncekiOnay?.tur === 'yillik' || (eski?.tur === 'yillik' && eski.durum === 'onaylandi')) {
    return 'Onaylı yıllık izni mazerete çevirmek için yönetici onayı gerekir.';
  }
  return eski ? 'Mazeret düzeltmeniz otomatik kabul edilir.' : 'Mazeretiniz otomatik kabul edilir.';
}

function donem(k) {
  return oturum.donemler.get(ayKodu(k));
}

function simdi() {
  // Cihazın saat dilimi ve saat ayarı başvuru aralığını değiştirmesin.
  return oturum.sunucuZamani + (performance.now() - oturum.baslamaAni);
}

function donemDurumu(k) {
  const a = donem(k);
  if (!a?.bitis || !oturum.sunucuZamani) return 'Kapalı';
  const an = simdi();
  return an < a.baslangic ? 'Yakında' : an < a.bitis ? 'Açık' : 'Sona erdi';
}

function acikMi(k) {
  return donemDurumu(k) === 'Açık';
}

function tarihiGoster() {
  const a = donem(aktif);
  const durum = donemDurumu(a);
  const acik = acikMi(a);
  el('defter-yonlendirme').hidden = durum !== 'Sona erdi' && durum !== 'Kapalı';
  el('defter').dataset.acik = String(acik);
  el('defter-durum').textContent = ayAdi(a) + ' · ' + (acik ? 'Giriş ve düzeltme açık'
    : durum === 'Yakında' ? 'Henüz açılmadı' : durum === 'Sona erdi' ? 'Süre sona erdi' : 'Defter kapalı');
  const tarihler = el('defter-tarihler');
  if (a.bitis) {
    const acilis = document.createElement('span');
    const kapanis = document.createElement('span');
    acilis.textContent = `Açılış ${tarihSaat.format(a.baslangic)}`;
    kapanis.textContent = `Kapanış ${tarihSaat.format(a.bitis)}`;
    tarihler.replaceChildren(acilis, ' ', kapanis, ' (Türkiye saati)');
  } else {
    tarihler.textContent = a.degisti ? 'Dönem değişti. Güncel tarihler için tekrar giriş yapın.'
      : 'Bu ay için başvuru tarihi belirlenmedi.';
  }
  el('yeni-bildirim').hidden = el('secimler').hidden = el('btn-aralik').hidden = !acik;
  for (const id of ['tur-secici', 'btn-aralik', 'inp-bas', 'inp-bit', 'btn-ekle', 'not-sil']) {
    el(id).disabled = !acik;
  }
  notAlani.disabled = !acik || el('not-sil').checked;
  if (!acik) aralikGoster(false);
  el('liste-alani').hidden = !!oturum.duzenlenen || (!acik && !oturum.liste.length);
  if (oturum.onizleme.length) {
    const kapali = oturum.onizleme.find(k => !acikMi(k));
    const son = Math.min(...oturum.onizleme.map(k => donem(k).bitis));
    el('btn-gonder').disabled = !!kapali || !!istek;
    el('kontrol-sure').textContent = kapali
      ? `${ayAdi(kapali)} defteri kapalı. ${YONLENDIRME}`
      : `Gönderim süresi ${tarihSaat.format(son)} itibarıyla sona erer (Türkiye saati).`;
  }
}

// Herhangi bir ayın açılışında veya kapanışında, bekleyen listeyi de yeniden kontrol et.
function donemleriYenile() {
  if (!oturum) return;
  clearTimeout(oturum.zamanlayici);
  const an = simdi();
  const sonraki = Math.min(...oturum.aylar.flatMap(a => [a.baslangic, a.bitis]).filter(t => t > an));
  if (Number.isFinite(sonraki)) {
    oturum.zamanlayici = setTimeout(donemleriYenile, Math.min(sonraki - an + 1, 2147483647));
  }
  const aylar = el('ay-secici');
  const secici = el('gecmis-ay');
  aylar.replaceChildren();
  secici.replaceChildren();
  const adetler = new Map();
  for (const k of oturum.gonderilen) {
    const a = donem(k);
    adetler.set(a, (adetler.get(a) || 0) + 1);
  }
  for (const a of oturum.aylar) {
    const adet = adetler.get(a);
    const etiket = `${ayAdi(a)} · ${donemDurumu(a)}` + (adet ? ` · ${adet} kayıt` : '');
    secici.add(new Option(etiket, ayKodu(a)), 0);
    if (!acikMi(a)) continue;
    const b = document.createElement('button');
    b.textContent = ayAdi(a);
    b.dataset.ay = ayKodu(a);
    b.onclick = () => { if (aktif !== a) aySec(a); };
    aylar.append(b);
  }
  aylar.hidden = !aylar.childElementCount;
  el('gecmis-alani').hidden = oturum.aylar.length === 1 && !oturum.gonderilen.length;
  if (aktif) {
    listeyiCiz();
    tarihiGoster();
    gonderilenleriCiz();
    secimiGuncelle();
  }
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
  clearTimeout(oturum?.zamanlayici);
  oturum = aktif = null;
  kimligiTemizle();
  notAlani.value = '';
  turler.forEach(radio => { radio.checked = radio.defaultChecked; });
  for (const id of ['selam-metni', 'ozet-kisi', 'ozet-ay', 'ozet-tur', 'ozet-sayi', 'ozet-gun',
    'ozet-not', 'basari-metni', 'referans-kod', 'kopya-durum', 'secim-gunler', 'secim-sayisi',
    'ay-secici', 'gun-izgara', 'diger-taslaklar', 'kontrol-aciklama', 'bildirim-listesi',
    'toplu-ozet', 'toplu-referans', 'duzenleme', 'liste-sayisi', 'takvim-satirlari',
    'takvim-cakisma', 'durum-anahtar', 'liste-sonuc', 'gecmis-ay', 'ay-adi',
    'kontrol-sure', 'defter-durum', 'defter-tarihler', 'btn-yeni', 'silme-sonucu',
    'tur-bilgisi', 'onay-bilgisi', 'basari-baslik']) el(id).textContent = '';
  el('takvim-kayitlar').querySelector('summary').textContent = '';
  kartGoster('kimlik');
}

function cikis() {
  if ((!oturum?.duzenlenen && !oturum?.liste.length && !oturum?.aylar.some(taslakVar)) ||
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
    if (istek === denetleyici) uyari(veri.sil ? 'Silme doğrulanamadı. Bağlantınızı kontrol edip tekrar giriş yapın.'
      : hedef === 'mazeret_bildir'
      ? 'Gönderim doğrulanamadı. Bağlantınızı kontrol edin. Aynı gün ve türle tekrar denerseniz ikinci bir kayıt açılmaz.'
      : 'Bağlantı kurulamadı. İnternet bağlantınızı kontrol edip tekrar deneyin.');
    return;
  } finally {
    clearTimeout(zamanlayici);
    if (istek === denetleyici) istek = null;
    kilit.forEach(b => { b.disabled = false; });
    buton.removeAttribute('aria-busy');
    metin.textContent = eski;
    if (oturum && hedef === 'mazeret_bildir') tarihiGoster();
  }
  if (denetleyici.signal.aborted) return;
  if (oturum && sonuc?.kod === 'DONEM_KAPALI') {
    const a = oturum.donemler.get(sonuc.donem) || (gecerliAy(veri) && donem(veri));
    if (a) Object.assign(a, {baslangic: null, bitis: null, degisti: true});
    donemleriYenile();
    return uyari('Bu ayın mazeret defteri kapalı. ' + YONLENDIRME);
  }
  if (yanit.status === 401 || (hedef === 'mazeret_bildir' && yanit.status === 403)) {
    oturumuKapat();
    return uyari(sonuc?.error || 'Oturumunuz sona erdi. Tekrar giriş yapın.');
  }
  if (!yanit.ok || sonuc?.ok !== true) {
    return uyari(sonuc?.error || 'İşlem doğrulanamadı. Lütfen tekrar deneyin.');
  }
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
  const izinli = turler.map(r => r.value).filter(t => Array.isArray(veri.turlar) && veri.turlar.includes(t));
  if (typeof veri.token !== 'string' || !veri.token || !izinli.length) {
    return uyari('Bildirim dönemi alınamadı. Lütfen çizelge sorumlusuna başvurun.');
  }
  turler.forEach(r => { r.parentElement.hidden = !izinli.includes(r.value); });
  oturum = {
    token: veri.token, ad: veri.ad || 'Personel', izinli, varsayilan: izinli[0],
    liste: [], duzenlenen: null, duzeltme: null, onizleme: [], gonderilen: [], donemler: new Map(),
    sunucuZamani: Number.isSafeInteger(veri.sunucuZamani) ? veri.sunucuZamani : null,
    baslamaAni: performance.now()
  };
  function ayEkle({yil, ay}) {
    const yeni = {yil, ay, gunler: new Set(), tur: izinli[0], not: ''};
    oturum.donemler.set(ayKodu(yeni), yeni);
    return yeni;
  }
  el('takvim-uyari').hidden = !veri.takvimEksik && !!oturum.sunucuZamani && Array.isArray(veri.aylar);
  for (const a of Array.isArray(veri.aylar) ? veri.aylar : []) {
    if (!gecerliAy(a)) continue;
    const {baslangic, bitis} = a;
    const kayit = ayEkle(a);
    if (Number.isSafeInteger(baslangic) && Number.isSafeInteger(bitis) &&
        baslangic > 0 && baslangic < bitis && bitis < 8640000000000000) {
      Object.assign(kayit, {baslangic, bitis});
    }
  }
  for (const k of Array.isArray(veri.bildirimler) ? veri.bildirimler : []) {
    if (gecerliBildirim(k)) {
      oturum.gonderilen.push(k);
      if (!donem(k)) ayEkle(k);
    } else el('takvim-uyari').hidden = false;
  }
  const kod = new URLSearchParams(location.search).get('donem');
  const istekAyi = {yil: Number(kod?.slice(0, 4)), ay: Number(kod?.slice(5))};
  const istenen = gecerliAy(istekAyi) && ayKodu(istekAyi) === kod
    ? donem(istekAyi) || ayEkle(istekAyi) : null;
  if (!oturum.donemler.size) {
    const bugun = new Date((oturum.sunucuZamani || Date.now()) + 3 * 3600000);
    ayEkle({yil: bugun.getUTCFullYear(), ay: bugun.getUTCMonth() + 1});
  }
  oturum.aylar = [...oturum.donemler.values()].sort((a, b) => a.yil - b.yil || a.ay - b.ay);
  el('donem-uyari').hidden = !kod || !!istenen;
  el('donem-uyari').textContent = 'Bağlantıdaki ay geçersiz. Lütfen seçili ayı kontrol edin.';
  el('selam-metni').textContent = `${oturum.ad}, defter kapalıyken de geçmiş bildirimlerinizi görebilirsiniz.`;
  duzenlemeFormu(null);
  donemleriYenile();
  listeyiCiz();
  aySec(istenen || oturum.aylar.find(acikMi) ||
    oturum.aylar.find(a => donemDurumu(a) === 'Yakında') || oturum.aylar.at(-1));
  kartGoster('gun');
}

function aySec(a) {
  aktif = a;
  el('silme-sonucu').hidden = true;
  el('tur-bilgisi').textContent = onayBilgisi(a.tur, oturum.duzeltme);
  uyari();
  const {yil, ay} = a;
  el('ay-adi').textContent = ayAdi(a);
  tarihiGoster();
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
  const bugun = new Date(simdi()).toLocaleDateString('tr-TR', {timeZone: 'Europe/Istanbul'});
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
      if (!acikMi(a)) return donemleriYenile();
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

function silinebilir(k) {
  return k.tur === 'mazeret' && k.oncekiOnay?.tur !== 'yillik';
}

async function mazeretSil(k, buton) {
  if (!oturum || istek || oturum.duzenlenen || el('panel').dataset.adim !== 'gun' ||
      !oturum.gonderilen.includes(k) || !aktifAyda(k) || !gecerliBildirim(k) ||
      !oturum.izinli.includes(k.tur) || !silinebilir(k)) return;
  if (!acikMi(k)) return donemleriYenile();
  const {yil, ay, tur, gunler, referans, durum} = k;
  const onceki = k.oncekiOnay ? ' Önceki onayınız da kaldırılacak (' +
    gunOzeti(k.oncekiOnay.gunler) + ' ' + ayAdi(k) + ').' : '';
  if (!confirm(bildirimMetni(k) + ' · Referans ' + referans + '\nBu kayıttaki tüm günler silinecek.' +
      onceki + ' Silmek istiyor musunuz?')) return;
  if (!acikMi(k)) return donemleriYenile();
  const veri = {token: oturum.token, yil, ay, tur, gunler, sil: true,
    duzeltme: {tur, gunler, referans, durum}};
  const sonucMetni = el('silme-sonucu');
  sonucMetni.hidden = true;
  el('kart-gun').inert = true;
  try {
    await gonder('mazeret_bildir', veri, buton, 'Siliniyor…', sonuc => {
      if (sonuc.silindi !== true || !gecerliAy(sonuc) || !gecerliKayit(sonuc, sonuc) ||
          sonuc.referans !== referans || !ayniBildirim(sonuc, k)) {
        return uyari('Silme doğrulanamadı. Kaydınızı kontrol etmek için tekrar giriş yapın.');
      }
      oturum.gonderilen = oturum.gonderilen.filter(kayit => kayit !== k);
      donemleriYenile();
      sonucMetni.textContent = bildirimMetni(k) + ' silindi.';
      sonucMetni.hidden = false;
      sonucMetni.scrollIntoView({block: 'nearest'});
    });
  } finally {
    el('kart-gun').inert = false;
  }
}

function gonderilenleriCiz() {
  const detay = el('takvim-kayitlar');
  const kayitlar = oturum.gonderilen.filter(aktifAyda).sort((a,b) => a.gunler[0] - b.gunler[0]);
  detay.hidden = kayitlar.length === 0;
  detay.open = !oturum.duzenlenen || !acikMi(aktif);
  el('gecmis-bos').hidden = !!kayitlar.length || acikMi(aktif);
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
    if (acikMi(k) && !oturum.duzenlenen && oturum.izinli.includes(k.tur)) {
      const islemler = document.createElement('div');
      islemler.className = 'kayit-islemleri';
      const duzelt = document.createElement('button');
      duzelt.textContent = 'Düzelt';
      duzelt.setAttribute('aria-label', `Düzelt, ${bildirimMetni(k)}`);
      duzelt.onclick = () => duzenle(k, true);
      islemler.append(duzelt);
      if (silinebilir(k)) {
        const sil = document.createElement('button');
        sil.className = 'mazeret-sil';
        const etiket = document.createElement('span');
        etiket.textContent = 'Sil';
        sil.append(etiket);
        sil.setAttribute('aria-label', 'Sil, ' + bildirimMetni(k));
        sil.onclick = () => mazeretSil(k, sil);
        islemler.append(sil);
      }
      satir.append(islemler);
    }
    if (k.oncekiOnay) {
      const onay = document.createElement('small');
      onay.className = 'onceki-onay';
      onay.textContent = `Geçerli onay · ${bildirimMetni({...k, ...k.oncekiOnay})}`;
      satir.append(onay);
    }
    el('takvim-satirlari').append(satir);
  }
}

function takvimIsaretleriniGuncelle() {
  const acik = acikMi(aktif);
  const kayitlar = oturum.gonderilen.filter(k => aktifAyda(k) && (!acik || k !== oturum.duzeltme))
    .flatMap(k => k.oncekiOnay ? [k, {...k.oncekiOnay, durum: 'onaylandi'}] : [k]);
  const liste = oturum.liste.filter(k => aktifAyda(k) && k !== oturum.duzenlenen);
  const durumlar = new Set();
  const cakisan = [];
  for (const b of el('gun-izgara').querySelectorAll('button')) {
    const gun = Number(b.dataset.gun);
    const secili = acik && aktif.gunler.has(gun);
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
    b.disabled = !acik || !!ekli && !secili;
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
    ? `${gunOzeti(cakisan)} ${ayAdi(aktif)} için zaten bildiriminiz var. Değişiklik için “Gönderdiğim bildirimler” bölümündeki “Düzelt”i kullanın.` : '';
}

function secimiGuncelle() {
  const gunler = siraliGunler();
  el('liste-sonuc').hidden = true;
  takvimIsaretleriniGuncelle();
  el('gecmis-ay').value = ayKodu(aktif);
  el('gecmis-ay').disabled = !!oturum.duzenlenen;
  for (const b of el('ay-secici').children) {
    const a = oturum.donemler.get(b.dataset.ay);
    const secili = aktifAyda(a);
    const taslak = !secili && taslakVar(a);
    b.disabled = !!oturum.duzenlenen;
    b.setAttribute('aria-pressed', String(secili));
    b.setAttribute('aria-label', ayAdi(a) + (taslak ? ', taslak var' : ''));
    b.classList.toggle('taslak', taslak);
  }
  el('secim-sayisi').textContent = gunler.length ? `${gunler.length} gün seçildi` : 'Henüz gün seçilmedi';
  el('secim-gunler').textContent = gunOzeti(gunler);
  el('btn-listeye-ekle').disabled = el('btn-temizle').disabled = !gunler.length || !acikMi(aktif);
  el('btn-listeye-ekle').textContent = oturum.duzeltme ? 'Düzeltmeyi incele'
    : oturum.duzenlenen ? 'Değişiklikleri kaydet'
    : gunler.length ? `+ Listeye ekle (${gunler.length} gün)` : '+ Listeye ekle';
  incelemeDugmesi();
}

function incelemeDugmesi() {
  const adet = oturum.liste.length;
  const kapali = oturum.liste.find(k => !acikMi(k));
  const yeni = acikMi(aktif) && aktif.gunler.size > 0;
  el('btn-takvime-don').hidden = !adet || yeni || !acikMi(aktif);
  el('btn-incele').disabled = !!kapali || !acikMi(aktif) || (!adet && !yeni) || (!yeni && !!aktif.not.trim());
  el('btn-incele').querySelector('span').textContent = adet
    ? `Listeyi incele (${adet + Number(yeni)})` : 'Bildirimi incele';
  el('liste-ipucu').textContent = kapali ? `${ayAdi(kapali)} defteri kapalı. Devam etmek için bu ayın kayıtlarını listeden kaldırın.`
    : !acikMi(aktif) ? 'Listenizi göndermek için açık bir ay seçin.'
    : !yeni && aktif.not.trim()
    ? 'Notunuz için gün seçin veya notu temizleyin.'
    : adet && yeni ? 'Son seçiminiz de inceleme ekranına eklenecek.'
    : adet ? 'Listeniz henüz gönderilmedi.'
    : 'Tek bildirim için doğrudan incelemeye geçebilirsiniz.';
  const diger = oturum.aylar.filter(a => a !== aktif && acikMi(a) && taslakVar(a));
  el('diger-taslaklar').hidden = !diger.length || !!oturum.duzenlenen;
  el('diger-taslaklar').textContent = `${diger.map(ayAdi).join(', ')} için eklenmemiş taslak var. Birlikte göndermek için o aya dönüp “Listeye ekle”ye dokunun.`;
}

function aralikGoster(acik) {
  el('aralik').hidden = !acik;
  el('btn-aralik').setAttribute('aria-expanded', String(acik));
}

function aralikSec() {
  if (!acikMi(aktif)) return donemleriYenile();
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
      btn.disabled = metin === 'Düzenle' && !acikMi(k);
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

function duzenlemeFormu(kayit, gonderilmis = false) {
  oturum.duzenlenen = kayit;
  oturum.duzeltme = gonderilmis ? kayit : null;
  el('not-sil').checked = false;
  el('not-duzeltme').hidden = !gonderilmis;
  el('duzenleme').hidden = el('btn-vazgec').hidden = !kayit;
}

function duzenle(kayit, gonderilmis = false) {
  if (kayit && !acikMi(kayit)) return donemleriYenile();
  duzenlemeFormu(kayit, gonderilmis);
  if (kayit) {
    el('duzenleme').textContent = gonderilmis
      ? `${bildirimMetni(kayit)} için düzeltme yapıyorsunuz. Düzeltme ayrı gönderilir.`
      : `Düzenleniyor · ${bildirimMetni(kayit)}`;
    oturum.oncekiAy = aktif;
    aySec({...kayit, gunler: new Set(kayit.gunler), not: gonderilmis ? '' : kayit.not});
    el('duzenleme').scrollIntoView({block: 'start'});
  } else {
    aySec(oturum.oncekiAy);
    el('liste-alani').scrollIntoView({block: 'nearest'});
  }
}

function listeyeEkle() {
  if (!acikMi(aktif)) return donemleriYenile();
  if (!aktif.gunler.size) return;
  if (oturum.duzeltme) return incele();
  const kayit = taslagiOku();
  const duzenleme = !!oturum.duzenlenen;
  if (duzenleme) {
    const taslak = donem(aktif);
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
  const eski = oturum.duzeltme;
  if (!eski && (oturum.duzenlenen || el('btn-incele').disabled)) return;
  const kayitlar = eski ? [] : [...oturum.liste];
  if (aktif.gunler.size) kayitlar.push(taslagiOku());
  if (!kayitlar.length) return;
  if (kayitlar.some(k => !acikMi(k))) return donemleriYenile();
  if (eski) {
    const yeni = kayitlar[0];
    if (el('not-sil').checked) yeni.not = '';
    else if (!yeni.not) delete yeni.not;
    if (yeni.tur === eski.tur && yeni.gunler.join() === eski.gunler.join() && yeni.not === undefined) {
      return uyari('Düzeltme göndermek için gün, tür veya notu değiştirin.');
    }
    const {tur, gunler, referans, durum} = eski;
    yeni.duzeltme = {tur, gunler, referans, durum};
  }
  oturum.onizleme = kayitlar;
  tarihiGoster();
  const tek = kayitlar.length === 1;
  el('tek-ozet').hidden = !tek;
  el('toplu-ozet').replaceChildren();
  el('kontrol-ipucu').hidden = !!eski;
  const bilgi = new Set(kayitlar.map(k => {
    const mevcut = !eski && oturum.gonderilen.find(g => ayniBildirim(g, k));
    if (mevcut && mevcut.durum !== 'reddedildi') return 'Aynı bildirim tekrar gönderildiğinde durumu ve notu değişmez.';
    return onayBilgisi(k.tur, eski || mevcut);
  }));
  el('kontrol-aciklama').textContent = (eski ? `Önceki kayıt · ${bildirimMetni(eski)}. `
    : tek ? '' : `Aşağıdaki ${kayitlar.length} kayıt birlikte gönderilecek. `) + [...bilgi].join(' ');
  if (tek) {
    const k = kayitlar[0];
    el('ozet-kisi').textContent = oturum.ad;
    el('ozet-ay').textContent = ayAdi(k);
    el('ozet-tur').textContent = TUR_ADLARI[k.tur];
    el('ozet-sayi').textContent = `${k.gunler.length} gün`;
    el('ozet-gun').textContent = gunOzeti(k.gunler);
    el('not-satiri').hidden = !k.not && !eski;
    el('ozet-not').textContent = k.not || (eski ? k.not === '' ? 'Önceki not silinecek' : 'Önceki not korunacak' : '');
  } else {
    for (const k of kayitlar) kartEkle(el('toplu-ozet'), k);
  }
  el('btn-gonder').querySelector('span').textContent = eski ? 'Düzeltmeyi gönder' : tek ? 'Bildirimi gönder' : 'Tümünü gönder';
  kartGoster('kontrol');
}

function bildirGonder() {
  if (el('panel').dataset.adim !== 'kontrol' || !oturum.onizleme.length) return;
  const {token, onizleme} = oturum;
  if (!onizleme.every(acikMi)) return donemleriYenile();
  const veri = onizleme.length === 1 ? {token, ...onizleme[0]} : {token, bildirimler: onizleme};
  return gonder('mazeret_bildir', veri, el('btn-gonder'), 'Gönderiliyor…', makbuzGoster);
}

function makbuzDurumu(y) {
  if (y.durum === 'onaylandi') return y.otomatik === true ? 'Otomatik kabul edildi.' : 'Onaylandı.';
  const durum = y.durum === 'bekliyor' ? 'Yönetici onayı bekliyor.' : 'Reddedildi.';
  return durum + (y.oncekiOnay ? ' Bu durumda önceki onay geçerlidir.' : '');
}

function makbuzGoster(sonuc) {
  const kayitlar = oturum.onizleme;
  const duzeltme = oturum.duzeltme;
  const tek = kayitlar.length === 1;
  const yanitlar = tek ? [sonuc] : sonuc.bildirimler;
  if (!Array.isArray(yanitlar) || yanitlar.length !== kayitlar.length ||
      yanitlar.some((y, i) => !gecerliBildirim(y) || y.silindi || !ayniBildirim(y, kayitlar[i]))) {
    return uyari('Tüm referans kodları doğrulanamadı. Listeniz korunuyor. Aynı listeyi tekrar gönderebilirsiniz.');
  }
  const tekrar = yanitlar.filter(y => y.tekrar).length;
  // Aynı gün ve türle tekrar gönderilen veya reddedildikten sonra yenilenen
  // bildirimler sunucudaki aynı belgenin yeni görünümüdür.
  kayitlar.forEach((kayit, i) => {
    const {yil, ay, gunler, tur} = kayit;
    const y = yanitlar[i];
    const eski = duzeltme || oturum.gonderilen.find(k => ayniBildirim(k, kayit));
    const yeni = {yil, ay, gunler, tur, durum: y.durum, referans: y.referans, oncekiOnay: y.oncekiOnay};
    if (eski) Object.assign(eski, yeni);
    else oturum.gonderilen.push(yeni);
  });
  el('basari-baslik').textContent = duzeltme ? 'Düzeltmeniz kaydedildi' : tek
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
      kart.append((y.tekrar ? 'Önceden kayıtlı · ' : '') + makbuzDurumu(y));
    });
  }
  oturum.kopya = tek ? yanitlar[0].referans :
    yanitlar.map((y, i) => `${bildirimMetni(kayitlar[i])} · ${y.referans}`).join('\n');
  el('btn-kopyala').querySelector('span').textContent = tek ? 'Kodu kopyala' : 'Kodları kopyala';
  el('kopya-durum').textContent = '';
  el('onay-bilgisi').textContent = (tekrar ? 'Daha önce iletilen kayıtların referansı ve notu değişmedi. ' : '') +
    (tek ? makbuzDurumu(sonuc) : 'Her kaydın durumunu takvimden takip edebilirsiniz.');
  if (duzeltme) {
    aktif = oturum.oncekiAy;
    duzenlemeFormu(null);
  } else {
    taslagiTemizle();
    oturum.liste = [];
  }
  oturum.onizleme = [];
  donemleriYenile();
  const sonraki = oturum.aylar.find(a => acikMi(a) && taslakVar(a));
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
el('gecmis-ay').onchange = e => {
  const secim = oturum.donemler.get(e.target.value);
  if (secim && !oturum.duzenlenen) aySec(secim);
};
el('not-sil').onchange = tarihiGoster;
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
  el('tur-bilgisi').textContent = onayBilgisi(r.value, oturum.duzeltme);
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
el('btn-duzenle').onclick = () => {
  oturum.onizleme = [];
  kartGoster('gun');
};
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
  aySec(oturum.aylar.find(a => acikMi(a) && taslakVar(a)) || aktif);
  kartGoster('gun');
};
el('btn-cikis').onclick = el('btn-bitir').onclick = cikis;
el('btn-yardim').onclick = () => el('yardim-penceresi').showModal();
window.addEventListener('pagehide', oturumuKapat);
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && oturum) donemleriYenile();
});
