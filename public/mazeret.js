'use strict';

const el = id => document.getElementById(id);
const AY_ADLARI = ['Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran',
  'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık'];
const GUN_ADLARI = ['Pazartesi', 'Salı', 'Çarşamba', 'Perşembe', 'Cuma', 'Cumartesi', 'Pazar'];
const TUR_ADLARI = { mazeret: 'Mazeret', yillik: 'Yıllık izin', nobetizni: 'Nöbet izni' };
const TUR_KODLARI = { mazeret: 'MZ', yillik: 'Yİ', nobetizni: 'Nİ' };
const DURUMLAR = {
  secili: 'Seçili', listede: 'Listede', bekliyor: 'Onay bekliyor',
  onaylandi: 'Kabul edildi', reddedildi: 'Reddedildi', kayitli: 'Kayıtlı', yonetici: 'Yönetici tarafından eklendi'
};
const IZIN_BILGISI = 'Kurumunuzun resmî izin işlemlerini ayrıca tamamlayın.';
const IZIN_IPTALI = 'İzin türünü değiştirmek için yöneticinize başvurun.';
const ADIMLAR = ['kimlik', 'gun', 'kontrol', 'basari'];
// Cihaz çerezi için yerel emülatörde de Hosting yönlendirmeleri kullanılır.

const telefon = el('inp-telefon');
const GIRIS_ETIKETI = el('sifre-etiket').textContent;
let kurulum = null;
const sifre = el('inp-sifre');
const kimlik = el('kart-kimlik');
const epostaPanel = el('eposta-panel');
const HATIRLA_ISARETI = 'mazeret.portal.hatirla';
const CIHAZ_BASLIKLARI = {'Content-Type': 'application/json', 'X-Portal-Istek': '1'};
const HESAP_ADIMLARI = {
  giris: ['Giriş yapın', el('kimlik-aciklama').textContent, 'Giriş yap'],
  aktivasyon: ['Şifrenizi oluşturun', 'Bilgileriniz doğrulandı. Devam etmek için 5 dakika içinde kişisel şifrenizi oluşturun.', 'Şifremi oluştur ve giriş yap'],
  unuttum: ['Şifremi unuttum', 'Doğrulanmış e-postanıza yenileme kodu isteyin. E-postaya erişiminiz yoksa yöneticinizden kurtarma kodu alıp “Kodum var”ı seçin.', 'E-postama kod gönder'],
  sifirla: ['Şifrenizi yenileyin', 'E-postanızdaki kodu veya yöneticinizden aldığınız kurtarma kodunu girin.', 'Şifremi yenile']
};
const notAlani = el('inp-not');
const YONLENDIRME = el('defter-yonlendirme').textContent;
const turler = Array.from(document.querySelectorAll('input[name="tur"]'));
let oturum = null;
let aktif = null;
let istek = null;
const takvimSecim = {
  anchor: null,
  value: false,
  pointerId: null,
  moved: false,
  suppressClickDay: null,
  removePointerId: null,
  removeDay: null,
  removeMoved: false,
  touchPointerId: null,
  touchDay: null,
  touchStartX: 0,
  touchStartY: 0,
  touchMoved: false
};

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

function gecerliGunler(gunler, ay) {
  const son = new Date(ay.yil, ay.ay, 0).getDate();
  return Array.isArray(gunler) && gunler.length > 0 &&
    gunler.every((g, i) => Number.isInteger(g) && g >= 1 && g <= son && (!i || g > gunler[i - 1]));
}

function gecerliYoneticiEki(k) {
  return gecerliAy(k) && typeof k.tur === 'string' && Object.hasOwn(TUR_ADLARI, k.tur)
    && gecerliGunler(k.gunler, k);
}

function gecerliKayit(k, ay) {
  if (typeof k?.tur !== 'string' || !Object.hasOwn(TUR_ADLARI, k.tur) || typeof k.referans !== 'string' ||
      !/^[A-Z0-9]{6}$/.test(k.referans) || !Array.isArray(k.gunler)) return false;
  if (!k.gunler.length) return k.tur === 'mazeret' && typeof k.not === 'string' && !!k.not.trim();
  return gecerliGunler(k.gunler, ay);
}

function gecerliBildirim(k) {
  return gecerliAy(k) && gecerliKayit(k, k) && ['bekliyor', 'onaylandi', 'reddedildi'].includes(k.durum) &&
    (k.otomatik === undefined || k.otomatik === false ||
      (k.otomatik === true && k.durum === 'onaylandi')) &&
    (k.oncekiOnay == null || (k.durum !== 'onaylandi' && gecerliKayit(k.oncekiOnay, k)));
}

function ayniBildirim(a, b) {
  return a.yil === b.yil && a.ay === b.ay && a.tur === b.tur && a.gunler.join() === b.gunler.join() &&
    (a.gunler.length > 0 || a.not === b.not);
}

function izinMi(tur) {
  return tur === 'yillik' || tur === 'nobetizni';
}

function gecerliIzinTuru(k) {
  const tur = k?.durum === 'onaylandi' ? k.tur : k?.oncekiOnay?.tur;
  return izinMi(tur) ? tur : null;
}

function onayBilgisi(tur, eski) {
  if (izinMi(tur)) {
    return TUR_ADLARI[tur] + ' bildiriminiz nöbet planı için otomatik kabul edilir. ' +
      (tur === 'nobetizni' ? 'Aylık mesai tercihiniz değişmez. ' : '') +
      IZIN_BILGISI + (gecerliIzinTuru(eski) ? ' ' + IZIN_IPTALI : '');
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
  el('selam-metni').textContent = `Merhaba ${oturum.ad}. ` + (acik
    ? 'Önce bildirim türünü, sonra günleri seçin. Sadece not göndermek için günleri boş bırakın.'
    : 'Bu ayın geçmiş bildirimlerini takvimde görebilirsiniz.');
  tercihGoster(a);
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
    tarihler.textContent = a.degisti ? 'Dönem değişti. Güncel tarihler için bildirimlerinizi yenileyin.'
      : 'Bu ay için başvuru tarihi belirlenmedi.';
  }
  el('yeni-bildirim').hidden = !acik;
  const notDuzenleniyor = oturum.duzeltme?.gunler.length === 0;
  el('takvim-tur-secici').hidden = el('takvim-secim-ipucu').hidden = !acik || notDuzenleniyor;
  el('btn-aralik').hidden = el('secimler').hidden = !acik || notDuzenleniyor;
  el('btn-takvim-yenile').hidden = !!oturum.duzenlenen;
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

function tercihGoster(a) {
  const kapali = !acikMi(a);
  const eksik = oturum.tercihlerEksik;
  if (kapali) a.secim = a.tercih;
  const degisti = a.tercih !== a.secim;
  el('mesai-form').hidden = !!oturum.duzenlenen;
  el('mesai-baslik').textContent = ayAdi(a) + ' · Mesai tercihi';
  el('mesai-tercih').disabled = kapali || eksik;
  for (const radio of el('mesai-tercih').querySelectorAll('input')) {
    radio.checked = !eksik && radio.value === a.secim;
  }
  el('btn-mesai').hidden = kapali || eksik;
  el('btn-mesai').disabled = kapali || eksik || !degisti || !!istek;
  el('mesai-sonuc').textContent = eksik ? 'Tercihler yüklenemedi. Tekrar giriş yapın.'
    : kapali ? 'Defter kapalıyken tercih değiştirilemez.'
    : degisti ? 'Tercih değişikliği henüz kaydedilmedi.'
    : a.mesaiMesaji || (a.tercih ? 'Tercihiniz kayıtlı.' : 'Kayıtlı tercih yok.');
}

async function tercihKaydet(event) {
  event.preventDefault();
  if (!oturum || istek || oturum.duzenlenen || oturum.tercihlerEksik) return;
  const a = donem(aktif);
  if (!acikMi(a)) return donemleriYenile();
  const {yil, ay, secim: tercih} = a;
  if (tercih === a.tercih || !['', 'izin', 'mesai'].includes(tercih)) return;
  el('kart-gun').inert = true;
  try {
    await gonder('mesai_tercihi', {token: oturum.token, yil, ay, tercih}, el('btn-mesai'), 'Kaydediliyor…', sonuc => {
      if (sonuc.yil !== yil || sonuc.ay !== ay || sonuc.tercih !== tercih) {
        return uyari('Tercihiniz doğrulanamadı. Kontrol etmek için tekrar giriş yapın.', null, el('btn-mesai'));
      }
      a.tercih = a.secim = tercih;
      a.mesaiMesaji = tercih ? 'Tercihiniz kaydedildi.' : 'Tercihiniz kaldırıldı.';
    });
  } finally {
    el('kart-gun').inert = false;
    if (oturum) tercihGoster(donem(aktif));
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
  for (const k of [...oturum.gonderilen, ...oturum.yoneticiEklemeleri]) {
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
  el('gecmis-alani').hidden = oturum.aylar.length === 1 && !adetler.size;
  if (aktif) {
    listeyiCiz();
    tarihiGoster();
    gonderilenleriCiz(true);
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

function uyari(mesaj = '', alan, kaynak = alan) {
  const kutu = el('uyari');
  // Sayfanın sonundaki işlemler için hata mesajı ilgili alanın yanında kalsın.
  const panel = kaynak?.closest('#mesai-form, #eposta-panel');
  const hedef = panel === epostaPanel && epostaPanel.open ? el('eposta-sonuc')
    : panel === el('mesai-form') ? el('mesai-tercih') : el('adimlar');
  if (kutu.previousElementSibling !== hedef) hedef.after(kutu);
  kutu.textContent = mesaj;
  kutu.hidden = !mesaj;
  if (alan) {
    alan.setAttribute('aria-invalid', 'true');
    alan.setAttribute('aria-describedby', alan === telefon ? 'telefon-ipucu uyari' : 'uyari');
    alan.focus();
  }
  if (mesaj) kutu.scrollIntoView({block: 'nearest'});
}

function kartGoster(adim) {
  uyari();
  if (adim !== 'gun') epostaAlanlariniTemizle();
  el('panel').dataset.adim = adim;
  el('btn-cikis').hidden = adim === 'kimlik' && !cihazHatirlandi();
  el('btn-hatirla').hidden = adim !== 'kimlik' || kimlik.dataset.islem !== 'giris' || !cihazHatirlandi();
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

function sifreGoster(acik) {
  sifre.type = acik ? 'text' : 'password';
  el('btn-goster').setAttribute('aria-pressed', String(acik));
  el('btn-goster').setAttribute('aria-label', acik ? 'Şifreyi gizle' : 'Şifreyi göster');
}

function alanHatasiniTemizle(alan) {
  alan.removeAttribute('aria-invalid');
  if (alan === telefon) alan.setAttribute('aria-describedby', 'telefon-ipucu');
  else alan.removeAttribute('aria-describedby');
}

function kimligiTemizle() {
  clearTimeout(kurulum?.zamanlayici);
  kurulum = null;
  for (const alan of kimlik.querySelectorAll('input')) {
    if (alan.type === 'checkbox') alan.checked = false;
    else alan.value = '';
    alanHatasiniTemizle(alan);
  }
  sifreGoster(false);
  el('kimlik-sonuc').hidden = true;
  el('kimlik-sonuc').textContent = '';
}

function hesapAdimi(islem, mesaj = '', telefonuKoru = true) {
  if (istek || oturum) return;
  const numara = telefonuKoru ? telefon.value : '';
  kimligiTemizle();
  telefon.value = numara;
  kimlik.dataset.islem = islem;
  for (const alan of kimlik.querySelectorAll('[data-islemler]')) {
    alan.hidden = !alan.dataset.islemler.split(' ').includes(islem);
  }
  const [baslik, aciklama, eylem] = HESAP_ADIMLARI[islem];
  kimlik.querySelector('h2').textContent = baslik;
  el('kimlik-aciklama').textContent = aciklama;
  el('btn-giris').querySelector('span').textContent = eylem;
  el('sifre-etiket').textContent = islem === 'giris' ? GIRIS_ETIKETI : 'Yeni şifre';
  sifre.autocomplete = islem === 'giris' ? 'current-password' : 'new-password';
  el('kimlik-sonuc').hidden = !mesaj;
  el('kimlik-sonuc').textContent = mesaj;
  kartGoster('kimlik');
}

function taslakVar(a) {
  return a.gunler.size > 0 || a.not.trim() !== '';
}

function oturumuKapat() {
  istek?.abort();
  istek = null;
  clearTimeout(oturum?.zamanlayici);
  clearTimeout(oturum?.kapanis);
  clearInterval(oturum?.yenilemeSaati);
  oturum?.yenileme?.abort();
  oturum = aktif = null;
  epostaPanel.open = false;
  delete epostaPanel.dataset.durum;
  el('eposta-durum').textContent = el('eposta-sonuc').textContent = '';
  el('mesai-form').reset();
  el('mesai-baslik').textContent = el('mesai-sonuc').textContent = '';
  el('bitir-ipucu').hidden = true;
  notAlani.value = '';
  turler.forEach(radio => { radio.checked = radio.defaultChecked; });
  for (const id of ['selam-metni', 'ozet-kisi', 'ozet-ay', 'ozet-tur', 'ozet-sayi', 'ozet-gun',
    'ozet-not', 'basari-metni', 'referans-kod', 'kopya-durum', 'secim-gunler', 'secim-sayisi',
    'ay-secici', 'gun-izgara', 'diger-taslaklar', 'kontrol-aciklama', 'bildirim-listesi',
    'toplu-ozet', 'toplu-referans', 'duzenleme', 'liste-sayisi', 'takvim-satirlari',
    'takvim-cakisma', 'durum-anahtar', 'yonetici-satirlari', 'liste-sonuc', 'gecmis-ay', 'ay-adi',
    'kontrol-sure', 'defter-durum', 'defter-tarihler', 'btn-yeni', 'silme-sonucu',
    'tur-bilgisi', 'onay-bilgisi', 'basari-baslik', 'takvim-sonuc']) el(id).textContent = '';
  el('takvim-kayitlar').querySelector('summary').textContent = '';
  el('yonetici-gunleri').hidden = true;
  hesapAdimi('giris', '', false);
}

// Yalnız otomatik giriş deneme izni saklanır. Kimlik doğrulama sunucunun
// HttpOnly çereziyle yapılır. Engellenmiş depolama normal girişi etkilemez.
function cihazHatirlandi() {
  try { return localStorage.getItem(HATIRLA_ISARETI) === '1'; }
  catch { return false; }
}

function cihazIsareti(aktif) {
  try {
    if (aktif) localStorage.setItem(HATIRLA_ISARETI, '1');
    else localStorage.removeItem(HATIRLA_ISARETI);
  } catch { /* Tarayıcı depolamayı kapatmış olabilir. */ }
}

function otomatikGiris() {
  if (oturum || istek || !cihazHatirlandi()) return;
  return gonder('kadro_dogrula', {islem:'hatirla'}, el('btn-hatirla'), 'Giriş yapılıyor…', oturumuAc);
}

async function cikis(unut) {
  if (istek) return;
  if (oturum && (oturum.duzenlenen || oturum.liste.length ||
      oturum.aylar.some(a => taslakVar(a) || a.tercih !== a.secim)) &&
      !confirm('Gönderilmemiş seçimleriniz silinecek. Devam edilsin mi?')) return;
  if (unut) cihazIsareti(false);
  oturumuKapat();
  if (!unut) return;
  kimlik.inert = true;
  try {
    const yanit = await fetch('/kadro_dogrula', {
      method:'POST', cache:'no-store', credentials:'same-origin', headers:CIHAZ_BASLIKLARI,
      keepalive:true, body:JSON.stringify({islem:'cikis'}), signal:AbortSignal.timeout(15000)
    });
    if (!yanit.ok || !(await yanit.json()).ok) throw Error();
  } catch {
    el('btn-cikis').hidden = false;
    uyari('Bu sayfadaki oturum kapandı. Cihaz kaydının silindiğini doğrulayamadık. Bağlantınızı kontrol edip “Çıkış yap”ı tekrar seçin.');
  } finally {
    kimlik.inert = false;
  }
}

async function gonder(hedef, veri, buton, bekleme, basarili) {
  if (istek) return;
  oturum?.yenileme?.abort();
  uyari();
  const denetleyici = new AbortController();
  istek = denetleyici;
  const zamanlayici = setTimeout(() => denetleyici.abort(), 40000);
  const metin = buton.querySelector('span');
  const eski = metin.textContent;
  metin.textContent = bekleme;
  buton.setAttribute('aria-busy', 'true');
  const kilit = [buton, el('btn-duzenle'), el('btn-cikis')];
  const form = buton.form;
  if (form) form.inert = true;
  kilit.forEach(b => { b.disabled = true; });
  let yanit, sonuc;
  try {
    yanit = await fetch('/' + hedef, {
      method: 'POST', cache: 'no-store', credentials: 'same-origin',
      headers: veri.islem === 'hatirla' ? CIHAZ_BASLIKLARI : {'Content-Type': 'application/json'},
      body: JSON.stringify(veri), signal: denetleyici.signal
    });
    sonuc = await yanit.json().catch(() => null);
  } catch {
    if (istek === denetleyici) uyari(veri.sil ? 'Silme doğrulanamadı. Bağlantınızı kontrol edip “Bildirimlerimi yenile”ye dokunun.'
      : hedef === 'mazeret_bildir'
      ? 'Gönderim doğrulanamadı. Bağlantınızı kontrol edin. Aynı gün ve türle tekrar denerseniz ikinci bir kayıt açılmaz.'
      : ['aktivasyon','sifirla'].includes(veri.islem)
      ? 'İşlem doğrulanamadı. Önce yeni şifrenizle giriş yapmayı deneyin.'
      : 'Bağlantı kurulamadı. İnternet bağlantınızı kontrol edip tekrar deneyin.', null, buton);
    return;
  } finally {
    clearTimeout(zamanlayici);
    if (istek === denetleyici) istek = null;
    if (form) form.inert = false;
    kilit.forEach(b => { b.disabled = false; });
    buton.removeAttribute('aria-busy');
    metin.textContent = eski;
    if (oturum && hedef === 'mazeret_bildir') tarihiGoster();
  }
  if (denetleyici.signal.aborted) return;
  if (veri.islem === 'aktivasyon' && [401,403].includes(yanit.status)) {
    return kurulumBitti();
  }
  if (veri.islem === 'hatirla' && [401,403].includes(yanit.status)) {
    cihazIsareti(false);
    return hesapAdimi('giris', 'Bu cihazda otomatik giriş sona erdi. Şifrenizle giriş yapın.');
  }
  if (oturum && sonuc?.kod === 'DONEM_KAPALI') {
    const a = oturum.donemler.get(sonuc.donem) || (gecerliAy(veri) && donem(veri));
    if (a) Object.assign(a, {baslangic: null, bitis: null, degisti: true});
    donemleriYenile();
    return uyari('Bu ayın mazeret defteri kapalı. ' + YONLENDIRME);
  }
  if (oturum && yanit.status === 409 && sonuc?.kod === 'YONETICI_GUNU') {
    // Yönetici, son kontrolden sonra bu günlerden birini eklemiş olabilir.
    oturum.onizleme = [];
    kartGoster('gun');
    uyari('Bir gün yönetici tarafından eklendi. Gönderim yapılmadı. Günleri kontrol edin.');
    return takvimiYenile(true);
  }
  if (oturum && (yanit.status === 401 || (hedef !== 'kadro_dogrula' && yanit.status === 403))) {
    oturumuKapat();
    return uyari(sonuc?.error || 'Oturumunuz sona erdi. Tekrar giriş yapın.');
  }
  if (!yanit.ok || sonuc?.ok !== true) {
    return uyari(sonuc?.error || 'İşlem doğrulanamadı. Lütfen tekrar deneyin.', null, buton);
  }
  if (veri.islem === 'sifirla') cihazIsareti(false);
  basarili(sonuc);
}

function sifreGecerli(alan) {
  const uzunluk = [...alan.value].length;
  if (alan.value.trim() && uzunluk >= 8 && uzunluk <= 128) return true;
  uyari('Şifreniz 8 ile 128 karakter arasında olmalı.', alan);
  return false;
}

function epostaGecerli(alan) {
  if (alan.validity.valid && /^[a-zA-Z0-9._%+'-]{1,64}@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,63}$/.test(alan.value)) return true;
  uyari('Geçerli bir e-posta adresi girin.', alan);
  return false;
}

function kurulumBitti() {
  hesapAdimi('giris', 'İlk giriş doğrulaması sona erdi. Bilgilerinizi yeniden girin.', false);
}

function ilkGiris(telefon) {
  const hatirla = el('inp-hatirla').checked;
  const veri = {islem:'ilkGiris', telefon, tcSon6:sifre.value};
  sifre.value = '';
  sifreGoster(false);
  return gonder('kadro_dogrula', veri, el('btn-giris'), 'Doğrulanıyor…', sonuc => {
    if (typeof sonuc.kurulumToken !== 'string' || !sonuc.kurulumToken) {
      return uyari('İlk giriş doğrulanamadı. Tekrar deneyin.');
    }
    hesapAdimi('aktivasyon', '', false);
    el('kurulum-eposta').hidden = sonuc.postaHazir === false;
    el('inp-hatirla').checked = hatirla;
    kurulum = {token:sonuc.kurulumToken, bitis:Date.now()+300000, zamanlayici:setTimeout(kurulumBitti,300000)};
  });
}

function girisYap(event) {
  event.preventDefault();
  if (istek || oturum) return;
  const islem = kimlik.dataset.islem;
  const veri = {islem};
  if (islem === 'aktivasyon') {
    if (!kurulum || kurulum.bitis <= Date.now()) return kurulumBitti();
    veri.kurulumToken = kurulum.token;
    const adres = el('inp-eposta');
    if (!el('kurulum-eposta').hidden && adres.value) {
      if (!epostaGecerli(adres)) return;
      veri.eposta = adres.value;
    }
  } else {
    veri.telefon = telefonRakamlar(telefon.value);
    if (!/^5\d{9}$/.test(veri.telefon)) return uyari('Geçerli bir cep telefonu numarası girin.', telefon);
  }
  if ((islem === 'aktivasyon' || islem === 'giris') && el('inp-hatirla').checked) veri.hatirla = true;
  if (islem === 'unuttum') {
    return gonder('kadro_dogrula', veri, el('btn-giris'), 'İsteniyor…', () => {
      hesapAdimi('sifirla', 'Doğrulanmış bir e-postanız varsa gelen kutunuzu ve spam klasörünü kontrol edin. Kod gelmezse yöneticinizden şifre yenileme kodu alın.');
    });
  }
  if (islem === 'giris') {
    if (/^\d{6}$/.test(sifre.value)) return ilkGiris(veri.telefon);
    if (!sifreGecerli(sifre)) return;
    veri.sifre = sifre.value;
  } else {
    if (islem === 'sifirla') {
      const kod = el('inp-kod');
      if (!/^\d{8}$/.test(kod.value)) return uyari('8 rakamlı kodunuzu girin.', kod);
      veri.kod = kod.value;
    }
    if (!sifreGecerli(sifre)) return;
    if (el('inp-sifre-tekrar').value !== sifre.value) return uyari('Şifreler eşleşmiyor.', el('inp-sifre-tekrar'));
    veri.yeniSifre = sifre.value;
  }
  sifreGoster(false);
  sifre.value = el('inp-kod').value = el('inp-sifre-tekrar').value = '';
  const basarili = islem === 'sifirla'
    ? () => hesapAdimi('giris', 'Şifreniz yenilendi. Yeni şifrenizle giriş yapın.', false)
    : oturumuAc;
  return gonder('kadro_dogrula', veri, el('btn-giris'), 'Doğrulanıyor…', basarili);
}

function epostaAlanlariniTemizle() {
  for (const alan of epostaPanel.querySelectorAll('input')) {
    alan.value = '';
    alanHatasiniTemizle(alan);
  }
}

function epostaGoster(durum, gonderildi) {
  epostaAlanlariniTemizle();
  const kapali = oturum.postaHazir === false;
  el('eposta-ipucu').textContent = kapali ? 'Şifre yenileme kodunu yöneticinizden alın' : 'Şifrenizi unutursanız kod almak için';
  if (kapali) {
    epostaPanel.dataset.durum = 'kapali';
    epostaPanel.open = false;
    el('eposta-durum').textContent = 'Kapalı';
    el('eposta-sonuc').textContent = 'E-posta gönderimi kapalı. Şu anda doğrulama kodu gönderilemiyor. Bu durum mazeret ve izin bildirmenizi engellemez.';
    el('eposta-form').hidden = el('eposta-dogrula').hidden = el('btn-eposta-koda-don').hidden = true;
    return;
  }
  epostaPanel.dataset.durum = durum;
  const bekliyor = durum === 'bekliyor';
  const dogrulandi = durum === 'dogrulandi';
  const basarisiz = bekliyor && gonderildi === false;
  el('eposta-durum').textContent = dogrulandi ? 'Doğrulandı' : basarisiz ? 'Kod gönderilemedi' : bekliyor ? 'Doğrulama bekliyor' : 'Ekle';
  el('eposta-sonuc').textContent = dogrulandi ? 'Şifrenizi yenilerken doğruladığınız e-postayı kullanabilirsiniz.'
    : basarisiz ? 'Doğrulama kodu gönderilemedi. Adresinizi kontrol edip tekrar deneyin. Şifre yenilemek için yöneticinizden de kod alabilirsiniz.'
    : bekliyor ? 'Adresinizi doğrulamak için e-postanızdaki kodu girin. Kod ulaşmadıysa yeni kod isteyin.'
    : 'Şifrenizi unutursanız bu adrese yenileme kodu isteyebilirsiniz. E-posta eklemek isteğe bağlıdır.';
  el('eposta-form').hidden = dogrulandi || (bekliyor && !basarisiz);
  el('eposta-dogrula').hidden = !bekliyor || basarisiz;
  el('btn-eposta-koda-don').hidden = true;
  if (bekliyor) epostaPanel.open = true;
}

function epostaIslemi(event) {
  event.preventDefault();
  if (!oturum || !oturum.postaHazir || istek) return;
  const form = event.currentTarget;
  const yeni = form === el('eposta-form');
  const veri = {islem: yeni ? 'eposta' : 'epostaDogrula', token: oturum.token};
  if (yeni) {
    const adres = el('hesap-eposta'), mevcut = el('hesap-sifre');
    if (!epostaGecerli(adres) || !sifreGecerli(mevcut)) return;
    veri.eposta = adres.value;
    veri.sifre = mevcut.value;
    mevcut.value = '';
  } else {
    const kod = el('eposta-kod');
    if (!/^\d{8}$/.test(kod.value)) return uyari('8 rakamlı doğrulama kodunu girin.', kod);
    veri.kod = kod.value;
    kod.value = '';
  }
  return gonder('kadro_dogrula', veri, form.querySelector('[type=submit]'), 'Bekleyin…', sonuc => {
    if (sonuc.epostaDurumu !== (yeni ? 'bekliyor' : 'dogrulandi')) {
      return uyari('E-posta durumu alınamadı. Kontrol etmek için tekrar giriş yapın.', null, form);
    }
    epostaGoster(sonuc.epostaDurumu, sonuc.epostaGonderildi);
  });
}

function oturumSuresiDoldu() {
  if (!oturum) return;
  oturumuKapat();
  uyari('Oturumunuz sona erdi. Tekrar giriş yapın.');
}

function ayEkle({yil, ay}) {
  const yeni = {yil, ay, gunler: new Set(), tur: oturum.varsayilan, not: '', tercih:'', secim:''};
  oturum.donemler.set(ayKodu(yeni), yeni);
  return yeni;
}

function donemGecerli(a) {
  return gecerliAy(a) && Number.isSafeInteger(a.baslangic) && Number.isSafeInteger(a.bitis) &&
    a.baslangic > 0 && a.baslangic < a.bitis && a.bitis < 8640000000000000;
}

async function takvimiYenile(otomatik = false) {
  const hesap = oturum;
  const uygun = () => hesap && oturum === hesap && !istek && !hesap.duzenlenen &&
    el('panel').dataset.adim === 'gun' && !document.hidden;
  if (!uygun() || hesap.yenileme) return;
  if (Date.now() >= hesap.son) return oturumSuresiDoldu();
  const denetleyici = hesap.yenileme = new AbortController();
  const sure = setTimeout(() => denetleyici.abort(), 30000);
  const buton = el('btn-takvim-yenile'), mesaj = el('takvim-sonuc');
  buton.disabled = true;
  if (!otomatik) mesaj.textContent = 'Bildirimleriniz yenileniyor…';
  try {
    const yanit = await fetch('/kadro_dogrula', {
      method:'POST', cache:'no-store', credentials:'same-origin', headers:CIHAZ_BASLIKLARI,
      body:JSON.stringify({islem:'takvim', token:hesap.token}), signal:denetleyici.signal
    });
    const veri = await yanit.json();
    if (!uygun() || denetleyici.signal.aborted) return;
    if (yanit.status === 401) return oturumSuresiDoldu();
    const ekler = veri?.yoneticiEklemeleri ?? [];
    if (!yanit.ok || veri?.ok !== true || !Number.isSafeInteger(veri.sunucuZamani) ||
        !Array.isArray(veri.aylar) || !veri.aylar.every(donemGecerli) ||
        !Array.isArray(ekler) || !ekler.every(gecerliYoneticiEki) ||
        !Array.isArray(veri.bildirimler) || !veri.bildirimler.every(gecerliBildirim)) {
      throw new Error('Eksik takvim');
    }
    // Ay nesnelerindeki taslak, seçili tür ve mesai tercihi korunur.
    const degisti = JSON.stringify(hesap.gonderilen) !== JSON.stringify(veri.bildirimler)
      || JSON.stringify(hesap.yoneticiEklemeleri) !== JSON.stringify(ekler);
    hesap.sunucuZamani = veri.sunucuZamani;
    hesap.baslamaAni = performance.now();
    for (const a of hesap.aylar) Object.assign(a, {baslangic:null, bitis:null, degisti:false});
    for (const a of veri.aylar) {
      Object.assign(donem(a) || ayEkle(a), {baslangic:a.baslangic, bitis:a.bitis});
    }
    for (const k of [...veri.bildirimler, ...ekler]) if (!donem(k)) ayEkle(k);
    hesap.gonderilen = veri.bildirimler;
    hesap.yoneticiEklemeleri = ekler;
    hesap.aylar = [...hesap.donemler.values()].sort((a,b) => a.yil - b.yil || a.ay - b.ay);
    el('takvim-uyari').hidden = true;
    if (!otomatik) uyari();
    donemleriYenile();
    mesaj.textContent = !otomatik || degisti ? 'Bildirimleriniz güncellendi.' : '';
  } catch {
    if (uygun()) mesaj.textContent = 'Takvim yenilenemedi. Önceki kayıtlarınız ve taslaklarınız korunuyor.';
  } finally {
    clearTimeout(sure);
    hesap.yenileme = null;
    if (!oturum || oturum === hesap) {
      buton.disabled = false;
      if (mesaj.textContent === 'Bildirimleriniz yenileniyor…') mesaj.textContent = '';
    }
  }
}

function oturumuAc(veri) {
  kimligiTemizle();
  const izinli = turler.map(r => r.value).filter(t => Array.isArray(veri.turlar) && veri.turlar.includes(t));
  if (typeof veri.token !== 'string' || !veri.token || !izinli.length) {
    return uyari('Bildirim dönemi alınamadı. Lütfen çizelge sorumlusuna başvurun.');
  }
  cihazIsareti(veri.hatirlandi === true);
  el('bitir-ipucu').hidden = !cihazHatirlandi();
  turler.forEach(r => { r.parentElement.hidden = !izinli.includes(r.value); });
  oturum = {
    token: veri.token, ad: veri.ad || 'Personel', izinli, varsayilan: izinli[0], postaHazir:veri.postaHazir !== false,
    liste: [], duzenlenen: null, duzeltme: null, onizleme: [], gonderilen: [], yoneticiEklemeleri: [], donemler: new Map(),
    sunucuZamani: Number.isSafeInteger(veri.sunucuZamani) ? veri.sunucuZamani : null,
    baslamaAni: performance.now()
  };
  const sure = Number.isSafeInteger(veri.oturumBitis) && oturum.sunucuZamani
    ? Math.min(veri.oturumBitis - oturum.sunucuZamani, 1800000) : 1800000;
  if (sure <= 0) return oturumSuresiDoldu();
  oturum.son = Date.now() + sure;
  oturum.kapanis = setTimeout(oturumSuresiDoldu, sure);
  epostaGoster(veri.epostaDurumu || 'yok', veri.epostaGonderildi);
  oturum.yenilemeSaati = setInterval(() => takvimiYenile(true), 120000);
  el('btn-takvim-yenile').disabled = false;
  el('takvim-uyari').hidden = !veri.takvimEksik && !!oturum.sunucuZamani && Array.isArray(veri.aylar);
  for (const a of Array.isArray(veri.aylar) ? veri.aylar : []) {
    if (!gecerliAy(a)) continue;
    const {baslangic, bitis} = a;
    const kayit = ayEkle(a);
    if (donemGecerli(a)) {
      Object.assign(kayit, {baslangic, bitis});
    }
  }
  for (const k of Array.isArray(veri.bildirimler) ? veri.bildirimler : []) {
    if (gecerliBildirim(k)) {
      oturum.gonderilen.push(k);
      if (!donem(k)) ayEkle(k);
    } else el('takvim-uyari').hidden = false;
  }
  const ekler = veri.yoneticiEklemeleri ?? [];
  if (Array.isArray(ekler) && ekler.every(gecerliYoneticiEki)) {
    oturum.yoneticiEklemeleri = ekler;
    for (const k of ekler) if (!donem(k)) ayEkle(k);
  } else el('takvim-uyari').hidden = false;
  oturum.tercihlerEksik = !!veri.tercihlerEksik || !Array.isArray(veri.tercihler);
  if (!oturum.tercihlerEksik) {
    for (const t of veri.tercihler) {
      if (!gecerliAy(t) || !['', 'izin', 'mesai'].includes(t.tercih)) {
        oturum.tercihlerEksik = true;
        break;
      }
      const a = donem(t) || ayEkle(t);
      a.tercih = a.secim = t.tercih;
    }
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
  duzenlemeFormu(null);
  donemleriYenile();
  listeyiCiz();
  aySec(istenen || oturum.aylar.find(acikMi) ||
    oturum.aylar.find(a => donemDurumu(a) === 'Yakında') || oturum.aylar.at(-1));
  kartGoster('gun');
  if (veri.hatirlandi && !cihazHatirlandi()) uyari('Bu tarayıcı cihazı hatırlama ayarını kaydedemedi. Bir sonraki girişte şifrenizi kullanın.');
}

function gunDugmesi(gun) {
  return el('gun-izgara').querySelector(`[data-gun="${gun}"]`);
}

function gunSecilebilir(gun) {
  const b = gunDugmesi(gun);
  return !!b && !b.disabled && !!aktif && acikMi(aktif);
}

function taslakKaydiBul(gun) {
  return oturum?.liste.find(k => aktifAyda(k) && k !== oturum.duzenlenen && k.gunler.includes(gun));
}

function taslakGununuKaldir(gun) {
  const kayit = taslakKaydiBul(gun);
  if (!kayit || !aktif || !acikMi(aktif)) return false;
  kayit.gunler = kayit.gunler.filter(g => g !== gun);
  if (!kayit.gunler.length) oturum.liste = oturum.liste.filter(k => k !== kayit);
  listeyiCiz();
  secimiGuncelle();
  const sonuc = el('liste-sonuc');
  sonuc.textContent = `${gun} ${ayAdi(aktif)} listeden kaldırıldı.`;
  sonuc.hidden = false;
  return true;
}

function gunAraliginiUygula(hedef) {
  if (!Number.isInteger(takvimSecim.anchor) || !Number.isInteger(hedef) || !aktif || !acikMi(aktif)) return;
  const bas = Math.min(takvimSecim.anchor, hedef);
  const bit = Math.max(takvimSecim.anchor, hedef);
  let degisti = false;
  for (let gun = bas; gun <= bit; gun++) {
    const b = gunDugmesi(gun);
    if (!b || b.disabled || b.dataset.durum === 'yonetici') continue;
    const onceki = aktif.gunler.has(gun);
    if (takvimSecim.value) aktif.gunler.add(gun);
    else aktif.gunler.delete(gun);
    degisti ||= onceki !== aktif.gunler.has(gun);
  }
  if (degisti) secimiGuncelle();
}

async function mazeretiIzneCevir(kayit, gun) {
  const {yil, ay, tur, gunler, referans, durum} = kayit;
  const hedef = aktif.tur;
  const tarih = `${gun} ${ayAdi(kayit)}`;
  const kalan = gunler.filter(g => g !== gun);
  if (kayit.oncekiOnay || (kalan.length && durum !== 'onaylandi')) {
    return uyari('Bu kayıtta bekleyen bir değişiklik var. “Gönderdiğim bildirimler” bölümünden “Düzelt”i seçin.');
  }
  if (!confirm(`${tarih} için Mazeret kaydınız var. Bu günü ${TUR_ADLARI[hedef]} olarak değiştirmek istiyor musunuz?` +
      (kalan.length ? '\nDiğer mazeret günleriniz korunacak.' : '') + '\n' + IZIN_BILGISI)) return;
  if (!acikMi(kayit)) return donemleriYenile();
  const veri = {token:oturum.token, yil, ay, tur:hedef, gunler:[gun], duzeltme:{tur, gunler, referans, durum}};
  if (kalan.length) veri.tekGun = true;
  const kart = el('kart-gun');
  kart.inert = true;
  try {
    await gonder('mazeret_bildir', veri, el('btn-takvim-yenile'), 'Güncelleniyor…', sonuc => {
      const diger = sonuc.kalan;
      if (!gecerliBildirim(sonuc) || !ayniBildirim(sonuc, veri) || sonuc.durum !== 'onaylandi' || sonuc.silindi ||
          (kalan.length && (!gecerliBildirim(diger) || diger.durum !== 'onaylandi' ||
            !ayniBildirim(diger, {yil, ay, tur, gunler:kalan})))) {
        return uyari('Değişiklik doğrulanamadı. “Bildirimlerimi yenile” ile kaydınızı kontrol edin.');
      }
      const yeni = {yil, ay, tur:hedef, gunler:[gun], durum:sonuc.durum, referans:sonuc.referans, otomatik:sonuc.otomatik};
      if (kalan.length) {
        Object.assign(kayit, diger);
        oturum.gonderilen.push(yeni);
      } else Object.assign(kayit, yeni);
      donemleriYenile();
      const mesaj = el('silme-sonucu');
      mesaj.textContent = `${tarih} için ${TUR_ADLARI[hedef]} kaydedildi. Referans ${yeni.referans}`;
      mesaj.hidden = false;
      mesaj.scrollIntoView({block:'nearest'});
    });
  } finally {
    kart.inert = false;
  }
}

function gunuDegistir(gun) {
  if (!gunSecilebilir(gun)) return donemleriYenile();
  uyari();
  if (!oturum.duzenlenen && !aktif.gunler.has(gun)) {
    const kayit = oturum.gonderilen.find(k => aktifAyda(k) && k.durum !== 'reddedildi' && k.gunler.includes(gun));
    if (kayit && kayit.tur !== aktif.tur) {
      if (gecerliIzinTuru(kayit)) return uyari(IZIN_IPTALI);
      if (kayit.tur === 'mazeret' && izinMi(aktif.tur)) return mazeretiIzneCevir(kayit, gun);
    }
  }
  if (aktif.gunler.has(gun)) aktif.gunler.delete(gun);
  else aktif.gunler.add(gun);
  takvimSecim.anchor = gun;
  secimiGuncelle();
}

function takvimHedefiBul(x, y) {
  const hedef = document.elementFromPoint(x, y)?.closest?.('#gun-izgara .gun');
  return hedef && hedef.parentElement === el('gun-izgara') ? hedef : null;
}

function takvimPointerDown(e) {
  if (oturum?.duzeltme?.gunler.length === 0) return;
  if (e.pointerType === 'mouse' && e.button !== 0) return;
  const b = e.target.closest?.('#gun-izgara .gun');
  if (!b || b.parentElement !== e.currentTarget || !aktif || !acikMi(aktif)) return;
  if (b.disabled) {
    if (!taslakKaydiBul(Number(b.dataset.gun))) return;
    takvimSecim.removePointerId = e.pointerId;
    takvimSecim.removeDay = Number(b.dataset.gun);
    takvimSecim.removeMoved = false;
    return;
  }
  takvimSecim.suppressClickDay = null;
  if (e.pointerType !== 'mouse') {
    takvimSecim.touchPointerId = e.pointerId;
    takvimSecim.touchDay = Number(b.dataset.gun);
    takvimSecim.touchStartX = e.clientX;
    takvimSecim.touchStartY = e.clientY;
    takvimSecim.touchMoved = false;
    return;
  }
  takvimSecim.anchor = Number(b.dataset.gun);
  takvimSecim.value = !aktif.gunler.has(takvimSecim.anchor);
  takvimSecim.pointerId = e.pointerId;
  takvimSecim.moved = false;
  e.currentTarget.classList.add('is-surukleme');
}

function takvimPointerMove(e) {
  if (takvimSecim.removePointerId === e.pointerId) {
    const b = takvimHedefiBul(e.clientX, e.clientY);
    if (!b || Number(b.dataset.gun) !== takvimSecim.removeDay) takvimSecim.removeMoved = true;
    return;
  }
  if (takvimSecim.touchPointerId === e.pointerId) {
    if (Math.hypot(e.clientX - takvimSecim.touchStartX, e.clientY - takvimSecim.touchStartY) > 8) {
      takvimSecim.touchMoved = true;
    }
    return;
  }
  if (takvimSecim.pointerId !== e.pointerId || e.pointerType !== 'mouse') return;
  const b = takvimHedefiBul(e.clientX, e.clientY);
  if (!b || b.disabled) return;
  const gun = Number(b.dataset.gun);
  if (gun === takvimSecim.anchor) return;
  takvimSecim.moved = true;
  gunAraliginiUygula(gun);
  e.preventDefault();
}

function takvimPointerUp(e) {
  const tamamlandi = e.type === 'pointerup';
  if (takvimSecim.removePointerId === e.pointerId) {
    const b = e.target.closest?.('#gun-izgara .gun');
    const gun = b ? Number(b.dataset.gun) : null;
    const kaldir = tamamlandi && !takvimSecim.removeMoved && gun === takvimSecim.removeDay;
    takvimSecim.removePointerId = null;
    takvimSecim.removeDay = null;
    takvimSecim.removeMoved = false;
    if (kaldir) {
      takvimSecim.suppressClickDay = gun;
      taslakGununuKaldir(gun);
    }
    return;
  }
  if (takvimSecim.touchPointerId === e.pointerId) {
    const b = e.target.closest?.('#gun-izgara .gun');
    const gun = b ? Number(b.dataset.gun) : null;
    const degistir = tamamlandi && !takvimSecim.touchMoved && gun === takvimSecim.touchDay;
    takvimSecim.touchPointerId = null;
    takvimSecim.touchDay = null;
    takvimSecim.touchMoved = false;
    if (degistir) {
      takvimSecim.suppressClickDay = gun;
      gunuDegistir(gun);
    }
    return;
  }
  if (takvimSecim.pointerId !== e.pointerId) return;
  const kap = el('gun-izgara');
  const b = e.target.closest?.('#gun-izgara .gun');
  const gun = b ? Number(b.dataset.gun) : null;
  if (takvimSecim.moved) takvimSecim.suppressClickDay = takvimSecim.anchor;
  else if (tamamlandi && gun === takvimSecim.anchor) {
    takvimSecim.suppressClickDay = gun;
    gunuDegistir(gun);
  }
  takvimSecim.pointerId = null;
  takvimSecim.moved = false;
  kap.classList.remove('is-surukleme');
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
  const izin = gecerliIzinTuru(oturum.duzeltme);
  turler.forEach(r => {
    r.disabled = !!izin && r.value !== izin;
    r.checked = r.value === a.tur;
  });
  aralikGoster(false);
  const kap = el('gun-izgara');
  takvimSecim.anchor = null;
  takvimSecim.suppressClickDay = null;
  takvimSecim.removePointerId = null;
  takvimSecim.removeDay = null;
  takvimSecim.removeMoved = false;
  takvimSecim.touchPointerId = null;
  takvimSecim.touchDay = null;
  takvimSecim.touchMoved = false;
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
    b.onclick = event => {
      if (event.detail && takvimSecim.suppressClickDay === gun) {
        takvimSecim.suppressClickDay = null;
        return;
      }
      gunuDegistir(gun);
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
  // Personel açık dönemde kendi doğrudan izin kayıtlarını geri alabilir.
  // Önceki onay içeren düzeltmeler yöneticiye bırakılır.
  return ['yillik', 'nobetizni'].includes(k.tur)
    ? k.durum === 'onaylandi' && acikMi(k) && !k.oncekiOnay
    : k.tur === 'mazeret' && (k.durum === 'reddedildi' || (acikMi(k) && !gecerliIzinTuru(k)));
}

function korunanOnayGecerli(sonuc, beklenen) {
  if (!beklenen) return !Object.hasOwn(sonuc, 'korunanOnay');
  const onay = sonuc.korunanOnay;
  return gecerliKayit(onay, sonuc) && onay.tur === beklenen.tur &&
    onay.gunler.join() === beklenen.gunler.join() && onay.referans === beklenen.referans &&
    (onay.otomatik === true) === (beklenen.otomatik === true) &&
    (onay.otomatik === undefined || typeof onay.otomatik === 'boolean');
}

async function mazeretSil(k, buton) {
  if (!oturum || istek || oturum.duzenlenen || el('panel').dataset.adim !== 'gun' ||
      !oturum.gonderilen.includes(k) || !aktifAyda(k) || !gecerliBildirim(k) ||
      !oturum.izinli.includes(k.tur)) return;
  if (!silinebilir(k)) return donemleriYenile();
  const {yil, ay, tur, gunler, referans, durum} = k;
  const ret = tur === 'mazeret' && durum === 'reddedildi';
  const korunan = ret && k.oncekiOnay;
  let aciklama = !gunler.length ? 'Bu not silinecek.' :
    ret ? 'Yalnızca reddedilen mazeret kaydı silinecek.' : 'Bu kayıttaki tüm günler silinecek.';
  if (korunan) aciklama += '\nÖnceki onayınız korunacak. ' +
    bildirimMetni({yil, ay, ...korunan}) + ' · Referans ' + korunan.referans;
  else if (k.oncekiOnay) aciklama += ' Önceki onayınız da kaldırılacak (' +
    gunOzeti(k.oncekiOnay.gunler) + ' ' + ayAdi(k) + ').';
  if (!confirm(bildirimMetni(k) + ' · Referans ' + referans + '\n' + aciklama + '\nSilmek istiyor musunuz?')) return;
  if (!silinebilir(k)) return donemleriYenile();
  const veri = {token: oturum.token, yil, ay, tur, gunler, sil: true,
    duzeltme: {tur, gunler, referans, durum}};
  const sonucMetni = el('silme-sonucu');
  sonucMetni.hidden = true;
  el('kart-gun').inert = true;
  try {
    await gonder('mazeret_bildir', veri, buton, 'Siliniyor…', sonuc => {
      const kayit = {...sonuc, not:k.not};
      if (sonuc.silindi !== true || !gecerliAy(sonuc) || !gecerliKayit(kayit, sonuc) ||
          sonuc.referans !== referans || !ayniBildirim(kayit, k) || !korunanOnayGecerli(sonuc, korunan)) {
        return uyari('Silme doğrulanamadı. Kaydınızı kontrol etmek için “Bildirimlerimi yenile”ye dokunun.');
      }
      oturum.gonderilen = oturum.gonderilen.filter(kayit => kayit !== k);
      if (korunan) oturum.gonderilen.push({
        yil, ay, durum: 'onaylandi', tur: korunan.tur, gunler: korunan.gunler,
        referans: korunan.referans, otomatik: korunan.otomatik
      });
      donemleriYenile();
      sonucMetni.textContent = (ret ? 'Reddedilen kayıt · ' : '') + bildirimMetni(k) + ' silindi.' +
        (korunan ? ' Önceki onayınız korundu.' : '');
      sonucMetni.hidden = false;
      sonucMetni.scrollIntoView({block: 'nearest'});
    });
  } finally {
    el('kart-gun').inert = false;
  }
}

function gonderilenleriCiz(acikligiKoru = false) {
  const yonetici = oturum.yoneticiEklemeleri.filter(aktifAyda);
  el('yonetici-gunleri').hidden = !yonetici.length;
  el('yonetici-satirlari').replaceChildren();
  for (const k of yonetici) {
    const satir = document.createElement('div');
    satir.dataset.tur = k.tur;
    satir.textContent = bildirimMetni(k);
    el('yonetici-satirlari').append(satir);
  }
  const detay = el('takvim-kayitlar');
  const kapali = acikligiKoru && !oturum.duzenlenen && !detay.hidden && !detay.open;
  const kayitlar = oturum.gonderilen.filter(aktifAyda).sort((a,b) =>
    (a.gunler[0] || 0) - (b.gunler[0] || 0));
  detay.hidden = kayitlar.length === 0;
  detay.open = !kapali && (!oturum.duzenlenen || !acikMi(aktif));
  el('gecmis-bos').hidden = !!kayitlar.length || !!yonetici.length || acikMi(aktif);
  detay.querySelector('summary').textContent = `Gönderdiğim bildirimler (${kayitlar.length})`;
  el('takvim-satirlari').replaceChildren();
  for (const k of kayitlar) {
    const satir = document.createElement('div');
    satir.dataset.tur = k.tur;
    const durum = document.createElement('span');
    durum.dataset.durum = k.durum;
    durum.textContent = !k.gunler.length && k.durum === 'onaylandi' ? 'İletildi' : DURUMLAR[k.durum];
    const kod = document.createElement('small');
    kod.textContent = `Referans ${k.referans}`;
    satir.append(bildirimMetni(k), durum, kod);
    if (k.not) {
      const not = document.createElement('small');
      not.className = 'portal-not';
      not.textContent = `Not: ${k.not}`;
      satir.append(not);
    }
    const duzeltilebilir = acikMi(k) && oturum.izinli.includes(gecerliIzinTuru(k) || k.tur);
    if (!oturum.duzenlenen && oturum.izinli.includes(k.tur) && (duzeltilebilir || silinebilir(k))) {
      const islemler = document.createElement('div');
      islemler.className = 'kayit-islemleri';
      if (duzeltilebilir) {
        const duzelt = document.createElement('button');
        duzelt.textContent = 'Düzelt';
        duzelt.setAttribute('aria-label', `Düzelt, ${bildirimMetni(k)}`);
        duzelt.onclick = () => duzenle(k, true);
        islemler.append(duzelt);
      }
      if (silinebilir(k)) {
        const ret = k.durum === 'reddedildi';
        const sil = document.createElement('button');
        sil.className = ret ? 'ret-sil' : 'mazeret-sil';
        const etiket = document.createElement('span');
        etiket.textContent = ret ? 'Ret kaydını sil' : 'Sil';
        sil.append(etiket);
        sil.setAttribute('aria-label', etiket.textContent + ', ' + bildirimMetni(k));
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

function yoneticiCakismasi(kayit) {
  const gunler = oturum.yoneticiEklemeleri.filter(k => k.yil === kayit.yil && k.ay === kayit.ay)
    .flatMap(k => k.gunler).filter(g => kayit.gunler.includes(g)).sort((a, b) => a - b);
  if (!gunler.length) return '';
  return `${gunOzeti(gunler)} ${ayAdi(kayit)} yönetici tarafından eklendi. Bu günleri seçiminizden veya listenizden çıkarın.`;
}

function takvimIsaretleriniGuncelle() {
  const acik = acikMi(aktif);
  const yonetici = oturum.yoneticiEklemeleri.filter(aktifAyda);
  const kayitlar = oturum.gonderilen.filter(k => aktifAyda(k) && (!acik || k !== oturum.duzeltme))
    .flatMap(k => k.oncekiOnay ? [k, {...k.oncekiOnay, durum: 'onaylandi'}] : [k]);
  const liste = oturum.liste.filter(k => aktifAyda(k) && k !== oturum.duzenlenen);
  const durumlar = new Set();
  const cakisan = [];
  for (const b of el('gun-izgara').querySelectorAll('button')) {
    const gun = Number(b.dataset.gun);
    const secili = acik && aktif.gunler.has(gun);
    const ekli = liste.find(k => k.gunler.includes(gun));
    const sabit = yonetici.find(k => k.gunler.includes(gun));
    const gecmis = kayitlar.filter(k => k.gunler.includes(gun));
    const onceki = gecmis.find(k => k.durum === 'onaylandi') ||
      gecmis.find(k => k.durum !== 'reddedildi') || gecmis[0];
    const durum = sabit ? 'yonetici' : secili ? 'secili' : ekli ? 'listede' : onceki?.durum;
    const tur = sabit?.tur || (secili ? aktif.tur : (ekli || onceki)?.tur);
    const aciklama = [b.dataset.tarih];
    if (sabit) aciklama.push(TUR_ADLARI[tur] + ', ' + DURUMLAR.yonetici);
    if (secili || ekli) aciklama.push(TUR_ADLARI[secili ? aktif.tur : ekli.tur] + ', ' + (secili ? DURUMLAR.secili : DURUMLAR.listede));
    if (secili && onceki && onceki.durum !== 'reddedildi') cakisan.push(gun);
    for (const k of gecmis) aciklama.push(TUR_ADLARI[k.tur] + ', ' + DURUMLAR[k.durum]);
    if (durum) durumlar.add(durum);
    // Yenileme esnasında çakışan eski bir seçimi kaldırmak mümkün kalsın.
    b.disabled = !acik || oturum.duzeltme?.gunler.length === 0 || (!!ekli || !!sabit) && !secili;
    b.dataset.durum = durum || '';
    if (tur) b.dataset.tur = tur;
    else delete b.dataset.tur;
    b.setAttribute('aria-pressed', String(secili));
    b.setAttribute('aria-label', aciklama.join(', '));
    b.title = aciklama.join(' · ');
    b.lastElementChild.textContent = tur ? TUR_KODLARI[tur] +
      (!secili && !ekli && gecmis.length > 1 ? '+' : '') : '';
  }
  for (const e of el('takvim-anahtar').children) {
    e.hidden = !oturum.izinli.includes(e.dataset.tur) && ![...kayitlar, ...yonetici].some(k => k.tur === e.dataset.tur);
  }
  el('listede-ipucu').hidden = !liste.length;
  el('durum-anahtar').replaceChildren();
  for (const durum of Object.keys(DURUMLAR)) {
    if (!durumlar.has(durum)) continue;
    const etiket = document.createElement('span');
    etiket.dataset.durum = durum;
    etiket.textContent = durum === 'listede' ? 'Listede, henüz gönderilmedi'
      : durum === 'yonetici' ? 'Yönetici kaydı' : DURUMLAR[durum];
    el('durum-anahtar').append(etiket);
  }
  const yoneticiUyarisi = yoneticiCakismasi({...aktif, gunler:[...aktif.gunler, ...liste.flatMap(k => k.gunler)]});
  el('takvim-cakisma').hidden = !cakisan.length && !yoneticiUyarisi;
  el('takvim-cakisma').textContent = yoneticiUyarisi || (cakisan.length
    ? `${gunOzeti(cakisan)} ${ayAdi(aktif)} için zaten bildiriminiz var. Değişiklik için “Gönderdiğim bildirimler” bölümündeki “Düzelt”i kullanın.` : '');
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
  el('btn-temizle').disabled = !gunler.length || !acikMi(aktif);
  incelemeDugmesi();
}

function incelemeDugmesi() {
  const gunSayisi = aktif.gunler.size;
  el('btn-listeye-ekle').disabled = !acikMi(aktif) || (!gunSayisi &&
    (!aktif.not.trim() || !!oturum.duzeltme?.gunler.length));
  el('btn-listeye-ekle').textContent = oturum.duzeltme ? 'Düzeltmeyi incele'
    : oturum.duzenlenen ? 'Değişiklikleri kaydet'
    : gunSayisi ? `+ Listeye ekle (${gunSayisi} gün)` : aktif.not.trim() ? '+ Notu listeye ekle' : '+ Listeye ekle';
  const adet = oturum.liste.length;
  const kapali = oturum.liste.find(k => !acikMi(k));
  const notSadece = !gunSayisi && !!aktif.not.trim();
  const yeni = acikMi(aktif) && (gunSayisi > 0 || notSadece);
  el('btn-takvime-don').hidden = !adet || yeni || !acikMi(aktif);
  el('btn-incele').disabled = !!kapali || !acikMi(aktif) || (!adet && !yeni);
  el('btn-incele').querySelector('span').textContent = adet
    ? `Listeyi incele (${adet + Number(yeni)})` : notSadece ? 'Notu incele' : 'Bildirimi incele';
  el('liste-ipucu').textContent = kapali ? `${ayAdi(kapali)} defteri kapalı. Devam etmek için bu ayın kayıtlarını listeden kaldırın.`
    : !acikMi(aktif) ? 'Listenizi göndermek için açık bir ay seçin.'
    : notSadece
    ? 'Bu not gün seçmeden yöneticiye iletilecek.'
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
  const engel = yoneticiCakismasi({...aktif, gunler});
  if (engel) return uyari(engel);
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
  if (!kayit.gunler?.length) return `Personel notu - ${ayAdi(kayit)}`;
  return `${TUR_ADLARI[kayit.tur]} · ${gunOzeti(kayit.gunler)} ${ayAdi(kayit)}`;
}

function taslagiOku() {
  const {yil, ay, tur} = aktif;
  return {yil, ay, tur:aktif.gunler.size ? tur : 'mazeret', gunler:siraliGunler(), not:aktif.not.trim()};
}

function taslagiTemizle() {
  aktif.gunler.clear();
  aktif.not = notAlani.value = '';
  aktif.tur = oturum.varsayilan;
}

function kartEkle(kap, kayit, notGoster = true) {
  const kart = document.createElement('article');
  kart.dataset.tur = kayit.tur;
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
  const gun = oturum.liste.reduce((n,k) => n + k.gunler.length, 0);
  el('liste-sayisi').textContent = `${adet} kayıt` + (gun ? ` · ${gun} gün` : '');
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
  el('not-duzeltme').hidden = !gonderilmis || !kayit.gunler.length;
  el('duzenleme').hidden = el('btn-vazgec').hidden = !kayit;
}

function duzenle(kayit, gonderilmis = false) {
  if (kayit && !acikMi(kayit)) return donemleriYenile();
  duzenlemeFormu(kayit, gonderilmis);
  if (kayit) {
    // Eski bir mazeret talebinin altında hâlâ geçerli bir izin olabilir.
    // Formda iznin günlerini göster, istek için asıl kaydı koru.
    const izin = gonderilmis && gecerliIzinTuru(kayit);
    const form = izin && kayit.tur !== izin
      ? {...kayit, tur: izin, gunler: kayit.oncekiOnay.gunler} : kayit;
    el('duzenleme').textContent = gonderilmis
      ? `${bildirimMetni(form)} için düzeltme yapıyorsunuz. Düzeltme ayrı gönderilir.`
      : `Düzenleniyor · ${bildirimMetni(kayit)}`;
    oturum.oncekiAy = aktif;
    aySec({...form, gunler: new Set(form.gunler), not: gonderilmis && form.gunler.length ? '' : form.not || ''});
    el('duzenleme').scrollIntoView({block: 'start'});
  } else {
    aySec(oturum.oncekiAy);
    el('liste-alani').scrollIntoView({block: 'nearest'});
  }
}

function listeyeEkle() {
  if (!acikMi(aktif)) return donemleriYenile();
  if (!taslakVar(aktif)) return;
  if (oturum.duzeltme) return incele();
  const kayit = taslagiOku();
  const engel = yoneticiCakismasi(kayit);
  if (engel) return uyari(engel);
  if (!kayit.gunler.length && oturum.liste.some(k => k !== oturum.duzenlenen && ayniBildirim(k, kayit))) {
    return uyari('Bu not zaten listede.');
  }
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
  if (aktif.gunler.size || aktif.not.trim()) kayitlar.push(taslagiOku());
  if (!kayitlar.length) return;
  if (kayitlar.some((k,i) => !k.gunler.length && kayitlar.slice(0,i).some(b => ayniBildirim(k,b)))) {
    return uyari('Bu not zaten listede. Göndermek için not alanını temizleyin.');
  }
  if (kayitlar.some(k => !acikMi(k))) return donemleriYenile();
  for (const k of kayitlar) {
    const engel = yoneticiCakismasi(k);
    if (engel) return uyari(engel);
    const izin = gecerliIzinTuru(eski || oturum.gonderilen.find(g => g.durum === 'reddedildi' && ayniBildirim(g, k)));
    if (izin && k.tur !== izin) return uyari(IZIN_IPTALI);
  }
  if (eski) {
    const yeni = kayitlar[0];
    if (!!eski.gunler.length !== !!yeni.gunler.length) return uyari('Günlü bir bildirim için en az bir gün seçin.');
    if (!eski.gunler.length && yeni.not === eski.not) return uyari('Düzeltme için notu değiştirin.');
    if (el('not-sil').checked) yeni.not = '';
    else if (!yeni.not) delete yeni.not;
    if (yeni.tur === eski.tur && yeni.gunler.join() === eski.gunler.join() && yeni.not === undefined) {
      return uyari(gecerliIzinTuru(eski) ? 'Düzeltme göndermek için gün veya notu değiştirin.'
        : 'Düzeltme göndermek için gün, tür veya notu değiştirin.');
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
    if (!k.gunler.length) return 'Notunuz gün seçmeden yöneticiye iletilecek. Takvime işaret eklenmez.';
    return onayBilgisi(k.tur, eski || mevcut);
  }));
  el('kontrol-aciklama').textContent = (eski ? `Önceki kayıt · ${bildirimMetni(eski)}. `
    : tek ? '' : `Aşağıdaki ${kayitlar.length} kayıt birlikte gönderilecek. `) + [...bilgi].join(' ');
  if (tek) {
    const k = kayitlar[0];
    el('ozet-kisi').textContent = oturum.ad;
    el('ozet-ay').textContent = ayAdi(k);
    el('ozet-tur').textContent = k.gunler.length ? TUR_ADLARI[k.tur] : 'Personel notu';
    el('ozet-tarih').hidden = !k.gunler.length;
    el('ozet-tur').dataset.tur = k.tur;
    el('ozet-sayi').textContent = `${k.gunler.length} gün`;
    el('ozet-gun').textContent = gunOzeti(k.gunler);
    el('not-satiri').hidden = !k.not && !eski;
    el('ozet-not').textContent = k.not || (eski ? k.not === '' ? 'Önceki not silinecek' : 'Önceki not korunacak' : '');
  } else {
    for (const k of kayitlar) kartEkle(el('toplu-ozet'), k);
  }
  el('btn-gonder').querySelector('span').textContent = eski ? 'Düzeltmeyi gönder' : !tek ? 'Tümünü gönder'
    : kayitlar[0].gunler.length ? 'Bildirimi gönder' : 'Notu gönder';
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
  if (y.durum === 'onaylandi') {
    if (!y.gunler.length) return 'Notunuz yöneticiye iletildi.';
    if (izinMi(y.tur)) return y.otomatik ? 'Nöbet planı için otomatik kabul edildi.' : 'Nöbet planı için kabul edildi.';
    return y.otomatik ? 'Otomatik kabul edildi.' : 'Onaylandı.';
  }
  const durum = y.durum === 'bekliyor' ? 'Yönetici onayı bekliyor.' : 'Reddedildi.';
  return durum + (y.oncekiOnay ? ' Bu durumda önceki onay geçerlidir.' : '');
}

function makbuzGoster(sonuc) {
  const kayitlar = oturum.onizleme;
  const duzeltme = oturum.duzeltme;
  const tek = kayitlar.length === 1;
  const yanitlar = tek ? [sonuc] : sonuc.bildirimler;
  if (!Array.isArray(yanitlar) || yanitlar.length !== kayitlar.length ||
      yanitlar.some((y, i) => {
        const kayit = {...y, not:kayitlar[i].not};
        return !gecerliBildirim(kayit) || y.silindi || !ayniBildirim(kayit, kayitlar[i]);
      })) {
    return uyari('Tüm referans kodları doğrulanamadı. Listeniz korunuyor. Aynı listeyi tekrar gönderebilirsiniz.');
  }
  const tekrar = yanitlar.filter(y => y.tekrar).length;
  // Aynı gün ve türle tekrar gönderilen veya reddedildikten sonra yenilenen
  // bildirimler sunucudaki aynı belgenin yeni görünümüdür.
  kayitlar.forEach((kayit, i) => {
    const {yil, ay, gunler, tur} = kayit;
    const y = yanitlar[i];
    const eski = duzeltme || oturum.gonderilen.find(k => ayniBildirim(k, kayit));
    const yeni = {yil, ay, gunler, tur, durum: y.durum, referans: y.referans, oncekiOnay: y.oncekiOnay, otomatik: y.otomatik};
    if (y.tekrar && !duzeltme && gunler.length) yeni.not = eski?.not || '';
    else if (kayit.not !== undefined) yeni.not = kayit.not;
    if (eski) Object.assign(eski, yeni);
    else oturum.gonderilen.push(yeni);
  });
  el('basari-baslik').textContent = duzeltme ? 'Düzeltmeniz kaydedildi' : tek
    ? (tekrar ? 'Bu bildirim zaten kayıtlı' : 'Bildiriminiz alındı')
    : (tekrar === kayitlar.length ? 'Bu bildirimler zaten kayıtlı' : 'Bildirimleriniz alındı');
  el('basari-metni').textContent = tek
    ? bildirimMetni(kayitlar[0]) + (kayitlar[0].gunler.length ? ` (${kayitlar[0].gunler.length} gün)` : '')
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
    (tek ? makbuzDurumu(sonuc) : 'Her kaydın durumunu takvimden takip edebilirsiniz.') +
    (yanitlar.some(y => izinMi(y.tur) && y.durum === 'onaylandi') ? ' ' + IZIN_BILGISI : '');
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

kimlik.onsubmit = girisYap;
el('mesai-form').onsubmit = tercihKaydet;
el('mesai-tercih').onchange = e => {
  if (!oturum || oturum.tercihlerEksik || !acikMi(aktif)) return;
  const a = donem(aktif);
  a.secim = e.target.value;
  a.mesaiMesaji = '';
  tercihGoster(a);
};
el('btn-goster').onclick = () => sifreGoster(sifre.type === 'password');
el('btn-unuttum').onclick = el('btn-kod-iste').onclick = () => hesapAdimi('unuttum');
el('btn-kodum-var').onclick = () => hesapAdimi('sifirla');
el('btn-girise-don').onclick = () => hesapAdimi('giris');
el('eposta-form').onsubmit = el('eposta-dogrula').onsubmit = epostaIslemi;
el('btn-eposta-tekrar').onclick = () => {
  uyari();
  epostaAlanlariniTemizle();
  el('eposta-dogrula').hidden = true;
  el('eposta-form').hidden = el('btn-eposta-koda-don').hidden = false;
  el('eposta-sonuc').textContent = 'Yeni kod gönderildiğinde önceki kod geçerliliğini kaybeder.';
  el('hesap-eposta').focus();
};
el('btn-eposta-koda-don').onclick = () => epostaGoster('bekliyor');
epostaPanel.ontoggle = () => {
  if (!epostaPanel.open) {
    epostaAlanlariniTemizle();
    if (epostaPanel.contains(el('uyari'))) uyari();
  }
};
for (const alan of document.querySelectorAll('#kart-kimlik input, #eposta-panel input')) {
  alan.oninput = () => {
    if (alan === telefon) {
      const yeni = telefonBicimle(alan.value);
      if (alan.value !== yeni) alan.value = yeni;
    }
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
  el('liste-sonuc').hidden = true;
  incelemeDugmesi();
};
el('btn-takvim-yenile').onclick = () => takvimiYenile();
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
el('btn-cikis').onclick = () => cikis(true);
el('btn-bitir').onclick = () => cikis(false);
el('btn-hatirla').onclick = otomatikGiris;
el('btn-yardim').onclick = () => el('yardim-penceresi').showModal();
el('gun-izgara').addEventListener('pointerdown', takvimPointerDown);
el('gun-izgara').addEventListener('pointermove', takvimPointerMove);
el('gun-izgara').addEventListener('pointerup', takvimPointerUp);
el('gun-izgara').addEventListener('pointercancel', takvimPointerUp);
document.addEventListener('pointermove', takvimPointerMove);
document.addEventListener('pointerup', takvimPointerUp);
document.addEventListener('pointercancel', takvimPointerUp);
window.addEventListener('pagehide', oturumuKapat);
document.addEventListener('visibilitychange', () => {
  if (document.hidden || !oturum) return;
  if (Date.now() >= oturum.son) oturumSuresiDoldu();
  else {
    donemleriYenile();
    void takvimiYenile(true);
  }
});
if (new URLSearchParams(location.search).get('hesap') === 'sifirla') hesapAdimi('sifirla');
else if (cihazHatirlandi()) {
  hesapAdimi('giris');
  otomatikGiris();
}
