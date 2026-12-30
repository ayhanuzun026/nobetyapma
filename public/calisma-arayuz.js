// Çalışma planı yalnızca açık penceredeki taslağı kullanır. Dosya ve
// kişi bazındaki değişiklikler bu pencereyle birlikte bırakılır.
(() => {
  'use strict';
  const gunAdlari = ['Pazar','Pazartesi','Salı','Çarşamba','Perşembe','Cuma','Cumartesi'];
  const kisaGunler = ['Paz','Pzt','Sal','Çar','Per','Cum','Cmt'];
  const kilitli = 'Liste veya dönem değişti. Güncel listeyi yeniden açın.';

  function ac(model, duzenlenen, guncel, bitti, bicimDegisti) {
    const {ay,yil,gunSayisi,satirlar,tatiller} = model;
    const esc = escapeHtml;
    const ayAdi = AY_ISIMLERI[ay] + ' ' + yil;
    const takvim = Array.from({length:gunSayisi}, (_,i) => new Date(yil,ay-1,i+1).getDay());
    const isGunu = i => !CalismaPlan.tatilMi(takvim[i], i+1, tatiller);
    const aylik = takvim.filter((_,i) => isGunu(i)).length * 8;
    // Komşu aylarda nöbet olmadığı varsayımıyla bitişik hafta sonunu dahil et.
    const oncekiBos = takvim[0] === 1 ? 2 : takvim[0] === 0 ? 1 : 0;
    const sonrakiBos = takvim.at(-1) === 5 ? 2 : takvim.at(-1) === 6 ? 1 : 0;
    const varsayilan = {...CalismaPlan.varsayilan, ...duzenlenen, mesai:'07:45-16:15'};
    const alanAdlari = {mesai:'Mesai',ertesi:'Nöbet ertesi'};
    const dlg = document.createElement('dialog');
    dlg.id = 'calisma-plan';
    dlg.setAttribute('aria-labelledby','cp-baslik');
    const al = id => dlg.querySelector('#cp-' + id);
    const tumu = sec => [...dlg.querySelectorAll(sec)];
    const hazir = () => dlg.open && guncel();
    let sablon = null, sonuc = null, satirAyar = [], okuma = 0;
    const secimler = new Map(), elleMesai = new Set();
    dlg.innerHTML = `
      <header><div><small>${esc(ayAdi)} · ${satirlar.length} personel</small>
        <h2 id="cp-baslik">7. Çalışma planı</h2></div>
        <button type="button" id="cp-geri">Geri dön</button></header>
      <div id="cp-icerik">
        <fieldset id="cp-ayar">
          <section>
            <h3>Excel dosyası</h3>
            <div class="cp-sira">
              <label>Kendi şablonunuzu seçin (isteğe bağlı)
                <input type="file" id="cp-dosya" accept=".xlsm,.xlsx">
              </label>
              <button id="cp-kaldir" type="button" hidden>Şablonu kaldır</button>
              <label id="cp-yontem" hidden>Şablona aktarım
                <select id="cp-mod">
                  <option value="tam">Eşleşen satırlarda ayı yeniden doldur</option>
                  <option value="koru">Diğer dolu vardiyaları koru</option>
                </select>
              </label>
            </div>
            <p id="cp-bilgi" role="status"></p>
            <p>Şablon cihazınızda işlenir. Yalnızca güvendiğiniz dosyaları kullanın. İndirdiğiniz kopyada makrolar korunur.</p>
          </section>
          <details open>
            <summary>Vardiyalar, Excel metinleri ve hücre biçimleri</summary>
            <div id="cp-alanlar" class="calisma-bicim"></div>
            <div class="cp-grid">${Object.entries(alanAdlari).map(([k,ad]) => `
              <label>${ad}
                <input data-tur="${k}" id="cp-${k}" maxlength="40" value="${esc(varsayilan[k])}">
              </label>`).join('')}
              <label>Aylık saat<input type="number" id="cp-saat" min="0" max="744" step="0.5" value="${aylik}"></label>
            </div>
            <p>Hafta sonu ve resmî tatillerde otomatik mesai yok. Mazeretli iş gününde mesai, seçtiğiniz mazeret rengiyle gösterilir. İki nöbet izni türü aynı Excel metnini kullanır.</p>
          </details>
          <details open>
            <summary>Sabah mevcudu · günlük alt sınır</summary>
            <div class="cp-grid">${[44,46,44,44,44].map((n,i) => `<label>${gunAdlari[i+1]}
              <input type="number" min="0" max="9999" id="cp-taban-${i+1}" value="${n}"></label>`).join('')}</div>
            <p>12.00’den önce başlayan her vardiya bir kişi sayılır. Personelin bildirdiği tarihli nöbet izni, mevcut alt sınırın altına düşse de plana yazılır. Eksik kişi sayısı önizlemede görünür.</p>
            <p>Otomatik dağıtımda mazeretli günlere öncelik verilir. Diğer günlerde alt sınır korunur.</p>
            <details><summary>Belirli günlerin sınırını değiştir</summary>
              <div class="cp-grid">${takvim.map((w,i) => !isGunu(i) ? '' : `<label>${i+1} ${gunAdlari[w]}
                <input type="number" min="0" max="9999" id="cp-gun-${i+1}" placeholder="Haftalık"></label>`).join('')}</div>
            </details>
          </details>
          <details id="cp-kadro" open>
            <summary>Personel, izin tercihleri ve fazla mesai</summary>
            <div class="cp-sira"><p role="status" id="cp-tercih"></p><button type="button" id="cp-yenile">Tercihleri yenile</button></div>
            <p id="cp-eslesme"></p>
            <p>Yalnızca ana ekip sayılır. Otomatik dağıtımda işaretli kişilere 8’er saat izin verilir. Tarihli nöbet izinleri için kutuyu işaretlemeniz gerekmez. Fazla saati boş bırakırsanız tahmin edilir.</p>
            <p>Ay sınırında yalnızca bitişik hafta sonları boş varsayılır. Önceki ve sonraki boş günleri ve önceki ayın son durumunu kontrol edin. Otomatik izinle en çok 4 gün boşluk bırakılır. İzin ve rapor dönüşünde ilk iş günü mesaiye ayrılır.</p>
            <div class="cp-tablo"><table aria-label="Personel ayarları" id="cp-kisiler"></table></div>
          </details>
        </fieldset>
        <div id="cp-onizleme" hidden>
          <h3 tabindex="-1" id="cp-ozet"></h3>
          <div id="cp-uyari" role="status"></div>
          <p>Otomatik izne tıklayıp mesaiye çevirebilirsiniz. Tekrar tıklarsanız dağıtım yeniden hesaplanır.</p>
          <div id="cp-sonuc" class="cp-tablo" tabindex="0"></div>
        </div>
      </div>
      <footer><div id="cp-hata" role="alert"></div><div class="cp-sira">
        <button type="button" id="cp-hesapla">Planı önizle</button>
        <button type="button" id="cp-indir" disabled>Planı indir</button>
      </div></footer>`;

    function eskiyiKaldir() {
      sonuc = null;
      al('indir').disabled = true;
      al('onizleme').hidden = true;
      al('hata').textContent = '';
    }
    function kisiBul(veri) {
      return personelListesi.indexOf(portalPersonelBul(veri).personel);
    }
    function izinDoldur(s) {
      const n = s.esleme ? s.esleme.value : String(s.i);
      s.izin.checked = secimler.get(Number(n)) === 'izin';
      s.izin.disabled = n === 'atla' || n === 'say';
      s.izin.title = secimler.get(Number(n)) === 'mesai' ? 'Portalda fazla mesai istiyor' : 'Nöbet izni istiyor';
    }
    function kadroCiz() {
      const kaynak = sablon?.satirlar || satirlar;
      const eslesenler = kaynak.map((r,i) => sablon ? kisiBul(r) : i);
      const secenekler = satirlar.map((r,i) => `<option value="${i}">${esc(r.ad)}</option>`).join('');
      al('kisiler').innerHTML = `<thead><tr><th>Personel</th>${sablon ? '<th>Listedeki karşılığı</th>' : ''}
          <th>Ana ekip</th><th>İzin istiyor</th><th>Fazla saat</th><th>Mesai</th>
          <th>Önceki boş</th><th>Önceki durum</th><th>Sonraki boş</th></tr></thead>
        <tbody>${kaynak.map((r,i) => {
          const ad = esc(r.ad);
          const ana = !sablon?.toplam || r.no < sablon.toplam;
          return `<tr data-kisi="${i}"><th>${sablon ? r.no + ' · ' : ''}${ad}</th>
            ${sablon ? `<td><select class="cp-esle" aria-label="${ad} eşleştirme">
              <option value="atla">Dokunma, sayma</option>
              <option value="say">Mevcut vardiyaları say</option>
              <option value="mesai">Yalnız mesai planla</option>${secenekler}</select></td>` : ''}
            <td><input type="checkbox" class="cp-ana" aria-label="${ad} ana ekip" ${ana ? 'checked' : ''}></td>
            <td><input type="checkbox" class="cp-izin" aria-label="${ad} izin istiyor"></td>
            <td><input type="number" step="0.01" class="cp-bakiye" placeholder="Oto" aria-label="${ad} fazla saat"></td>
            <td><input class="cp-mesai" maxlength="40" placeholder="Genel" aria-label="${ad} mesai"></td>
            <td><input type="number" class="cp-once" min="0" max="31" value="${oncekiBos}" aria-label="${ad} önceki boş gün"></td>
            <td><select class="cp-durum" aria-label="${ad} önceki durum">
              <option value="">Normal</option><option value="nobet">Nöbet</option><option value="izin">İzin / rapor</option>
            </select></td>
            <td><input type="number" class="cp-sonra" min="0" max="31" value="${sonrakiBos}" aria-label="${ad} sonraki boş gün"></td></tr>`;
        }).join('')}</tbody>`;
      satirAyar = tumu('#cp-kisiler tbody tr').map((tr,i) => {
        const bul = sinif => tr.querySelector('.cp-' + sinif);
        const s = {i,tr,r:kaynak[i],esleme:bul('esle'),izin:bul('izin'),bul};
        if (s.esleme) {
          const k = eslesenler[i];
          s.esleme.value = k < 0 || eslesenler.indexOf(k) !== eslesenler.lastIndexOf(k) ? 'atla' : String(k);
          s.esleme.onchange = () => {
            izinDoldur(s);
            for (const alan of ['bakiye','mesai','durum']) bul(alan).value = '';
            bul('once').value = oncekiBos;
            bul('sonra').value = sonrakiBos;
            elleMesai.clear();
            eslesmeGoster();
          };
        }
        bul('durum').onchange = () => {
          if (bul('durum').value === 'nobet') bul('once').value = 0;
        };
        izinDoldur(s);
        return s;
      });
      eslesmeGoster();
    }
    function eslesmeGoster() {
      const alinan = new Set();
      let atla = 0;
      for (const s of satirAyar) {
        const k = s.esleme ? s.esleme.value : String(s.i);
        s.tr.classList.toggle('cp-atla',k === 'atla');
        if (k === 'atla') atla++;
        if (satirlar[k]) alinan.add(+k);
      }
      al('eslesme').textContent = sablon ? alinan.size + ' kişi eşleşti. ' + atla +
        ' satır olduğu gibi bırakılacak ve sayılmayacak. Eşleşmeyenleri listeden seçebilirsiniz.' : '';
    }
    async function tercihler() {
      const bilgi = al('tercih');
      eskiyiKaldir();
      secimler.clear();
      satirAyar.forEach(izinDoldur);
      if (!isCloudSyncEligible()) {
        bilgi.textContent = 'Portal bağlantısı yok. İzin isteyenleri işaretleyin.';
        al('yenile').hidden = true;
        return;
      }
      const no = ++okuma;
      bilgi.textContent = 'Aylık tercihler kontrol ediliyor…';
      al('yenile').disabled = true;
      al('hesapla').disabled = true;
      al('kisiler').inert = true;
      try {
        const snap = await db.collection('mesai_tercihleri').where('yil','==',yil).where('ay','==',ay).get({source:'server'});
        if (no !== okuma || !dlg.open) return;
        if (!hazir()) throw new Error(kilitli);
        if (snap.metadata?.fromCache || snap.metadata?.hasPendingWrites) throw new Error();
        const yeni = new Map();
        let sorun = 0;
        for (const doc of snap.docs) {
          const v = doc.data();
          if (v.yil !== yil || v.ay !== ay || !['mesai','izin'].includes(v.tercih)) continue;
          const k = kisiBul(v);
          if (k < 0) { sorun++; continue; }
          if (yeni.has(k)) { yeni.set(k,null); sorun++; }
          else yeni.set(k,v.tercih);
        }
        yeni.forEach((v,k) => secimler.set(k,v));
        satirAyar.forEach(izinDoldur);
        bilgi.textContent = 'Portalda ' + [...yeni.values()].filter(v => v === 'izin').length +
          ' kişi izin istiyor.' + (sorun ? ' ' + sorun + ' tercih eşleşmedi. Elle kontrol edin.' : '');
      } catch {
        bilgi.textContent = 'Portal tercihleri doğrulanamadı. İzin kutuları temizlendi. İzin isteyenleri elle işaretleyin.';
      } finally {
        if (no === okuma) {
          al('yenile').disabled = false;
          al('hesapla').disabled = false;
          al('kisiler').inert = false;
        }
      }
    }

    let dosyaNo = 0;
    async function dosyaOku(file) {
      eskiyiKaldir();
      const no = ++dosyaNo;
      al('kaldir').hidden = !file;
      al('yontem').hidden = true;
      al('mod').value = 'tam';
      sablon = null;
      elleMesai.clear();
      if (!file) {
        al('bilgi').textContent = 'Dosya seçmezseniz listedeki sıralamayla yeni bir XLSX hazırlanır.';
        kadroCiz();
        return;
      }
      al('bilgi').textContent = 'Şablon okunuyor…';
      al('kisiler').replaceChildren();
      al('eslesme').textContent = '';
      try {
        const veri = await CalismaSablon.oku(file);
        if (no !== dosyaNo || !dlg.open) return;
        if (!hazir()) throw new Error(kilitli);
        if (veri.gunSayisi < gunSayisi) throw new Error('Seçtiğiniz ay için ' + gunSayisi + ' gün sütunu gerekiyor.');
        sablon = veri;
        al('bilgi').textContent = [veri.sayfaAdi,veri.donem,veri.satirlar.length + ' kişi',
          veri.toplam ? 'Ana ekip ' + veri.toplam + '. satırın üstünde' : 'Ana ekibi tablodan seçin',
          veri.saat != null ? 'AL5 değeri ' + veri.saat + ' saat, kopyaya seçtiğiniz aylık saat yazılacak' : ''
        ].filter(Boolean).join(' · ') + '. Excel formülleri korunur. Sabah sayısı farklı olabilir.';
        al('yontem').hidden = false;
        kadroCiz();
      } catch (e) {
        if (no !== dosyaNo) return;
        al('bilgi').textContent = 'Yeni bir dosya seçin veya şablonu kaldırın.';
        al('hata').textContent = 'Şablon okunamadı. ' + e.message;
      }
    }

    function sayi(girdi, ad) {
      if (!girdi.value || !girdi.validity.valid) throw new Error(ad + ' için geçerli bir sayı girin.');
      return girdi.valueAsNumber;
    }
    function planla() {
      if (!hazir()) throw new Error(kilitli);
      if (al('dosya').files.length && !sablon) throw new Error('Şablon okunamadı veya hâlâ yükleniyor.');
      const metinler = {};
      for (const g of tumu('[data-tur]')) {
        const k = g.dataset.tur;
        metinler[k] = g.value.trim();
        if (!metinler[k] && k !== 'mazeretler') throw new Error((alanAdlari[k] || CALISMA_TURLERI[k].ad) + ' alanını doldurun.');
      }
      for (const tur of ['mesai','nobet']) {
        if (!CalismaPlan.vardiya(metinler[tur])) throw new Error('Mesai ve nöbeti 08:00-08:00 gibi saat aralığıyla girin.');
      }
      const saat = sayi(al('saat'),'Aylık saat');
      const hedefler = takvim.map((w,i) => {
        if (!isGunu(i)) return 0;
        const girdi = al('gun-' + (i+1));
        return sayi(girdi.value || girdi.validity.badInput ? girdi : al('taban-' + w), (i+1) + '. gün');
      });
      const kisiler = [], secilen = new Set(), uyarilar = [], atlanan = [], koru = al('mod').value === 'koru';
      if (sablon && koru) uyarilar.push('Korunan vardiyalar izne çevrilmez. Eski nöbetleri ve ertesi günlerini kontrol edin. Çizelgedeki kayıtlar önceliklidir.');
      for (const {i, r, esleme, izin, bul} of satirAyar) {
        const k = esleme ? esleme.value : String(i);
        if (k === 'atla') { atlanan.push(r.no); continue; }
        const kaynak = satirlar[k];
        if (kaynak) {
          if (secilen.has(+k)) throw new Error(kaynak.ad + ' birden fazla satırda seçildi.');
          secilen.add(+k);
        }
        const ad = r.ad, saltOku = k === 'say';
        const mesai = bul('mesai').value.trim() || metinler.mesai;
        if (!CalismaPlan.vardiya(mesai)) throw new Error(ad + ' için mesai saatlerini kontrol edin.');
        const gunler = kaynak?.gunler || takvim.map(() => []);
        const durum = saltOku ? '' : bul('durum').value;
        const sabit = sablon ? r.gunler.map((v,j) => saltOku || (koru && v) || r.formuller.includes(j+1) ? v : null) : [];
        if (sablon && r.formuller.length) {
          uyarilar.push(ad + ' · Formüllü veya birleşik gün hücreleri korunuyor. Kaydedilmiş değerler güncel olmayabilir.');
          for (const d of r.formuller) {
            if (d <= gunSayisi && (gunler[d-1].length || (d === 1 ? durum === 'nobet' : gunler[d-2].includes('nobet')))) {
              throw new Error(ad + ' · ' + d + '. gün formüllü veya birleşik. Bu kayıt aktarılamaz.');
            }
          }
        }
        kisiler.push({id:String(i),ad,ana:bul('ana').checked,mesai,izin:!saltOku && izin.checked,
          bakiye:bul('bakiye').value || bul('bakiye').validity.badInput ? sayi(bul('bakiye'),ad) : null,
          gunler,sabit,saltOku,oncekiBos:durum === 'nobet' ? 0 : sayi(bul('once'),ad),sonrakiBos:sayi(bul('sonra'),ad),
          oncekiNobet:durum === 'nobet',oncekiIzin:durum === 'izin'});
      }
      if (!kisiler.some(k=>!k.saltOku)) throw new Error('Aktarılacak personeli tablodan eşleştirin.');
      if (atlanan.length) uyarilar.push('Sayılmayan ve eski verileri korunacak Excel satırları · ' + atlanan.join(', '));
      const eksik = satirlar.filter((_,i) => !secilen.has(i));
      if (eksik.length) uyarilar.push('Şablona aktarılmayacak kişiler · ' + eksik.map(r => r.ad).join(', '));
      const plan = CalismaPlan.hesapla({ay,yil,gunSayisi,tatiller,hedefler,metinler,saat,kisiler,elleMesai,
        bicimler:model.bicimler});
      plan.uyarilar.unshift(...uyarilar);
      const aktarim = [];
      if (sablon) {
        plan.satirlar.forEach((s,i) => {
          const k = kisiler[i], {r} = satirAyar[s.id];
          if (k.saltOku) return;
          const gunler = s.gunler.map((h,j) => {
            const ayni = k.sabit[j] != null && h.metin === k.sabit[j] && !k.gunler[j].length;
            return ayni || r.formuller.includes(j+1) ? null : h;
          });
          aktarim.push({no:r.no,gunler});
        });
      }
      return {plan,metinler,aktarim,saat};
    }

    function goster(konum = false) {
      const kutu = al('sonuc');
      const {scrollLeft, scrollTop} = kutu;
      eskiyiKaldir();
      try {
        sonuc = planla();
      } catch (e) {
        al('hata').textContent = e.message;
        return;
      }
      const {plan} = sonuc;
      const izin = plan.gunler.reduce((n,g)=>n+g.izin,0);
      const eksik = plan.gunler.filter(g=>g.eksik).length;
      al('ozet').textContent = izin + ' otomatik izin · ' + (eksik ? eksik + ' gün alt sınırın altında' : 'Sabah sayıları yeterli');
      const uyari = al('uyari');
      uyari.hidden = !plan.uyarilar.length;
      uyari.innerHTML = plan.uyarilar.length ? `<details open><summary>${plan.uyarilar.length} uyarı</summary>
        <ul>${plan.uyarilar.map(u=>`<li>${esc(u)}</li>`).join('')}</ul></details>` : '';
      const ozet = [['İlk mevcut','ilk'],['Alt sınır','hedef'],['Öncelikli izin','ozel'],['Toplam yeni izin','izin'],['Sabah mevcudu','sabah']];
      kutu.innerHTML = `<table aria-label="Günlük sayılar ve çalışma planı">
        <thead><tr><th>Personel · Saat</th>${takvim.map((w,i) => `<th>${i+1} ${kisaGunler[w]}</th>`).join('')}</tr></thead>
        <tbody>${ozet.map(([ad,k])=>`<tr class="cp-toplam"><th>${ad}</th>${plan.gunler.map(g=>
          `<td class="${g.eksik && k === 'sabah' ? 'cp-eksi' : ''}">${g[k]}${g.eksik && k === 'sabah' ? ' (−' + g.eksik + ')' : ''}</td>`).join('')}</tr>`).join('')}
        ${plan.satirlar.map(s => `<tr><th>${esc(s.ad)}<small>${s.baslangic} → ${s.kalan} saat</small></th>${s.gunler.map((h,j) => {
          const id = s.id + ':' + (j+1);
          const kilit = elleMesai.has(id);
          const renk = h.renk ? '#' + h.renk : '';
          const metin = esc(h.metin);
          const cevir = h.otomatik || kilit ? `<button type="button" data-cevir="${id}">${metin}<small>${kilit ? 'Geri al' : 'Mesaiye çevir'}</small></button>` : metin;
          const yazi = h.yaziRengi ? '#' + h.yaziRengi : '#173548';
          return `<td style="background:${renk};color:${yazi};font-weight:${h.kalin ? 700 : 400}">${cevir}</td>`;
        }).join('')}</tr>`).join('')}</tbody></table>`;
      al('onizleme').hidden = false;
      al('indir').disabled = false;
      if (konum) {
        kutu.scrollLeft = scrollLeft;
        kutu.scrollTop = scrollTop;
      } else {
        al('ozet').focus({preventScroll:true});
        al('onizleme').scrollIntoView({block:'start'});
      }
    }

    async function indir() {
      if (!sonuc || al('indir').disabled) return;
      if (!hazir()) { al('hata').textContent = kilitli; return; }
      const {plan,metinler,aktarim,saat} = sonuc;
      const dikkat = [];
      if (plan.uyarilar.length) dikkat.push(plan.uyarilar.length + ' uyarı var. Eksik günleri ve kişi eşleşmelerini kontrol edin.');
      if (sablon) dikkat.push('Seçilen satırlar kopyada güncellenecek. Şablondaki diğer sayfalar ve eşleşmeyen satırlardaki eski bilgiler kopyada kalır.');
      if (dikkat.length && !confirm([...dikkat,'Bu haliyle indirilsin mi?'].join('\n\n'))) return;
      al('ayar').disabled = al('hesapla').disabled = al('indir').disabled = al('sonuc').inert = true;
      al('indir').textContent = 'Hazırlanıyor…';
      al('hata').textContent = '';
      try {
        const sayilar = {...model.sayilar};
        sayilar.otomatikNobetIzinleri = plan.gunler.reduce((n,g) => n+g.izin,0);
        const buffer = sablon
          ? await CalismaSablon.yaz(sablon,{ay,yil,gunSayisi,satirlar:aktarim,saat})
          : await calismaExcelOlustur({...model,satirlar:plan.satirlar,sayilar,plan},metinler).xlsx.writeBuffer();
        if (!dlg.open) return;
        if (!hazir() || sonuc?.plan !== plan) throw new Error(kilitli);
        const uzanti = /\.xlsm$/i.test(sablon?.dosyaAdi) ? '.xlsm' : '.xlsx';
        excelDosyasiIndir(buffer,`Calisma_Plani_${yil}_${String(ay).padStart(2,'0')}${uzanti}`);
        dlg.close();
        bitti();
      } catch (e) {
        al('hata').textContent = 'Excel hazırlanamadı. ' + e.message;
      } finally {
        al('ayar').disabled = al('hesapla').disabled = al('indir').disabled = al('sonuc').inert = false;
        al('indir').textContent = 'Planı indir';
      }
    }

    calismaAlanlariniKur(al('alanlar'), 'cp', model, varsayilan, () => {
      eskiyiKaldir();
      bicimDegisti();
    });
    al('ayar').oninput = eskiyiKaldir;
    al('ayar').onchange = eskiyiKaldir;
    al('dosya').onchange = () => dosyaOku(al('dosya').files[0]);
    al('kaldir').onclick = () => { al('dosya').value = ''; dosyaOku(null); };
    al('hesapla').onclick = () => goster();
    al('sonuc').onclick = event => {
      const id = event.target.closest('[data-cevir]')?.dataset.cevir;
      if (!id) return;
      if (elleMesai.has(id)) elleMesai.delete(id);
      else elleMesai.add(id);
      goster(true);
      al('sonuc').querySelector(`[data-cevir="${id}"]`)?.focus({preventScroll:true});
    };
    al('indir').onclick = indir;
    al('yenile').onclick = tercihler;
    al('geri').onclick = () => dlg.close();
    dlg.onclose = () => dlg.remove();
    document.body.append(dlg);
    dlg.showModal();
    dosyaOku(null);
    tercihler();
  }
  window.CalismaArayuz = Object.freeze({ac});
})();
