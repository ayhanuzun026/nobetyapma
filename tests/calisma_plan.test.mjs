import {test} from 'node:test';
import assert from 'node:assert/strict';
import '../public/calisma-plan.js';

const {hesapla, sabahMi, saatHesapla} = globalThis.CalismaPlan;
// 1 Şubat 2027 Pazartesi. Kısa diziler ayın ilk günlerini temsil eder.
const kisi = (id, ek = {}) => ({id:String(id), ad:'Kişi ' + id, gunler:[], ana:true,
  mesai:'07:45-16:15', bakiye:40, izin:false, ...ek});
const plan = (kisiler, hedefler, ek = {}) =>
  hesapla({yil:2027, ay:2, gunSayisi:hedefler.length, hedefler, kisiler, ...ek});

test('Çalışma planı seçilen biçimleri nöbete, izin ve raporlara uygular, saatleri değiştirmez', () => {
  const ekip = [kisi(1,{gunler:[['nobet'],[],['yillikIzinler'],['raporlar'],['nobetIzinleri']]}),
    kisi(2,{izin:true,bakiye:8})];
  const temel = plan(ekip,[0,0,0,0,0]);
  const stil = h => [h.renk,h.kalin,h.yaziRengi];
  const ilk = temel.satirlar[0].gunler;
  assert.deepEqual(stil(ilk[0]),['FFFFFF',true,'000000']);
  assert.deepEqual(stil(ilk[2]),['FFFF00',true,'000000']);
  assert.equal(ilk[3].kalin,true);
  assert.deepEqual(stil(ilk[4]),['00B0F0',true,'000000']);
  assert.deepEqual(stil(temel.satirlar[1].gunler[0]),['B7DEE8',true,'000000']);
  const bicimler = {nobet:{renk:'#112233',kalin:false}, raporlar:{renk:'ffcc00',kalin:false},
    nobetIzinleri:{renk:'220011',kalin:false}, otomatikNobetIzinleri:{renk:'#ccffee',kalin:true},
    yillikIzinler:{renk:'red',kalin:'false'}};
  const yeni = plan(ekip,[0,0,0,0,0],{bicimler});
  const hucreler = yeni.satirlar[0].gunler;
  assert.deepEqual(stil(hucreler[0]),['112233',false,'FFFFFF']);
  assert.deepEqual(stil(hucreler[2]),stil(ilk[2]));
  assert.deepEqual(stil(hucreler[3]),['FFCC00',false,'000000']);
  assert.deepEqual(stil(hucreler[4]),['220011',false,'FFFFFF']);
  const otomatik = yeni.satirlar[1].gunler[0];
  assert.ok(otomatik.otomatik);
  assert.deepEqual(stil(otomatik),['CCFFEE',true,'000000']);
  assert.deepEqual(yeni.gunler,temel.gunler);
  assert.deepEqual(yeni.satirlar.map(s=>s.kalan),temel.satirlar.map(s=>s.kalan));
});

test('Tarihli nöbet izni aylık tercih ve bakiye olmadan da korunur, eksik mevcut uyarılır', () => {
  const ekip = Array.from({length:44},(_,i) => kisi(i));
  const gunler = Array.from({length:5},()=>['nobetIzinleri']);
  gunler[0].unshift('mazeretler');
  Object.assign(ekip[0],{bakiye:0,gunler});
  ekip[1].izin = true;
  const r = plan(ekip,Array(5).fill(44));
  for (const h of r.satirlar[0].gunler) {
    assert.deepEqual([h.metin,h.renk,h.otomatik,h.sabah],['Nöbet İzni','00B0F0',false,false]);
  }
  assert.equal(r.satirlar[0].kalan,0);
  for (const g of r.gunler) {
    assert.deepEqual([g.ilk,g.sabah,g.izin,g.eksik],[43,43,0,1]);
    assert.ok(r.uyarilar.some(u => u.startsWith(g.gun + '. gün · 1 kişi eksik')));
  }
});

test('Resmî tatil ve hafta sonu nöbet, nöbet ertesi ve boş hücreler gri, özel kayıtlar kendi rengindedir', () => {
  const ekip = [
    kisi(1,{gunler:[['nobet'],[],[],[],['nobet']]}),
    kisi(2,{gunler:[[],[],[],[],[],['nobet']]}),
    kisi(3,{gunler:[[],[],[],[],['nobetIzinleri'],['yillikIzinler'],['raporlar']]})
  ];
  const hedefler = Array(7).fill(1), tatiller = ['5'];
  const r = plan(ekip,hedefler,{tatiller});
  const [a,b,c] = r.satirlar.map(s => s.gunler);
  assert.deepEqual(a.slice(4).map(h => [h.metin,h.renk]),
    [['08:00-08:00','BFBFBF'],['__','BFBFBF'],['','BFBFBF']]);
  assert.deepEqual(b.slice(4).map(h => [h.metin,h.renk]),
    [['','BFBFBF'],['08:00-08:00','BFBFBF'],['__','BFBFBF']]);
  assert.deepEqual(c.slice(4).map(h => h.renk),['00B0F0','FFFF00','FF0000']);
  const bicimler = {tatil:{renk:'#123456'},nobet:{renk:'#ffdd99',kalin:false}};
  const ozel = plan(ekip,hedefler,{tatiller,bicimler});
  const h = ozel.satirlar[0].gunler;
  assert.equal(h[0].renk,'FFDD99');
  assert.equal(h[4].kalin,false);
  assert.ok(h.slice(4).every(g => g.renk === '123456' && g.yaziRengi === 'FFFFFF'));
  assert.deepEqual(ozel.gunler,r.gunler);
});

test('Tatil izni İ, raporu R olur ve tahmini fazla mesai ya da otomatik izin üretmez', () => {
  // 4 Şubat iş günü, 5 Şubat resmî tatil, 6 ve 7 Şubat hafta sonu.
  const ekip = ['yillikIzinler','raporlar'].map(tur => kisi(tur,{
    izin:true, bakiye:null, gunler:[[],[],[],[tur],[tur],[tur],[tur]]
  }));
  for (const metinler of [undefined, {yillikIzinler:'Yıllık izin',raporlar:'Sağlık raporu'}]) {
    const r = plan(ekip,Array(8).fill(0),{tatiller:['5'],metinler});
    const [izin,rapor] = r.satirlar;
    assert.deepEqual(izin.gunler.slice(3,7).map(h=>h.metin),[metinler?.yillikIzinler ?? 'İzin- Rapor','İ','İ','İ']);
    assert.deepEqual(rapor.gunler.slice(3,7).map(h=>h.metin),[metinler?.raporlar ?? 'Rapor','R','R','R']);
    for (const s of r.satirlar) {
      assert.deepEqual([s.baslangic,s.kalan],[0,0]);
      assert.ok(s.gunler.slice(4,7).every(h=>h.kalin && !h.sabah && h.renk===s.gunler[3].renk));
      assert.equal(s.gunler[7].metin,'07:45-16:15');
    }
    assert.ok(r.gunler.every(g=>g.izin===0));
  }
});

test('Tatilde nöbet, eğitim ve nöbet izninin kendi metin ve saatleri korunur', () => {
  const ekip = ['nobet','egitimler','nobetIzinleri'].map(tur => kisi(tur,{bakiye:null,gunler:[[tur]]}));
  const r = plan(ekip,[0],{tatiller:[1]});
  assert.deepEqual(r.satirlar.map(s=>[s.gunler[0].metin,s.baslangic]),
    [['08:00-08:00',24],['Eğitim',8],['Nöbet İzni',0]]);
});

test('Şablondaki tatil izni ve raporu saat eklemez, dönüşte ilk iş günü mesaiye ayrılır', () => {
  for (const etiket of ['İzin- Rapor','İzin-Rapor','İzin – Rapor','Rapor','İ','R']) {
    const sabit = [etiket];
    const r = plan([kisi(1,{sabit,bakiye:null}),kisi(2,{sabit,bakiye:8,izin:true})],[0,0,0],{tatiller:[1]});
    assert.equal(r.satirlar[0].baslangic,0,etiket);
    assert.equal(r.satirlar[0].gunler[0].metin,etiket);
    assert.deepEqual(r.satirlar[1].gunler.slice(1).map(h=>h.metin),['07:45-16:15','Nöbet İzni'],etiket);
  }
});

test('Sabah mevcuduna yalnız ana ekibin öğleden önce başlayan vardiyaları bir kez girer', () => {
  for (const v of ['07:45-16:15','08:00-08:00','9.00–17.00','11:59 - 19:00']) assert.ok(sabahMi(v),v);
  for (const v of ['12:00-16:15','16:00-08:00','20:00-08:00','08:75-18:00','__','Nöbet İzni']) {
    assert.ok(!sabahMi(v),v);
  }
  const r = plan([kisi(1,{gunler:[['nobet']]}), kisi(2,{mesai:'09:00-17:00'}),
    kisi(3,{mesai:'12:00-16:15'}), kisi(4,{ana:false,izin:true}), kisi(5,{sabit:['16:00-08:00']})],[2]);
  assert.equal(r.gunler[0].sabah,2);
  assert.equal(r.satirlar[3].gunler[0].metin,'07:45-16:15');
  assert.equal(r.satirlar[4].gunler[0].metin,'16:00-08:00');
  const korunan = plan([kisi(1,{sabit:['16:00-08:00',null]}),
    kisi(2,{sabit:['08:00-08:00','09:00-17:00'],saltOku:true})],[0,0]);
  assert.equal(korunan.satirlar[0].gunler[1].metin,'__');
  assert.equal(korunan.satirlar[1].gunler[1].metin,'09:00-17:00');
});

test('44 kişi varken mazeret ve izin talebi birlikteyse 43 kişiye inilir, elle mesai renk ve bakiyeyi geri getirir', () => {
  const ekip = Array.from({length:44},(_,i) => kisi(i));
  Object.assign(ekip[0],{izin:true,gunler:[['mazeretler']]});
  ekip[1].izin = true;
  ekip[2].gunler = [['mazeretler']];
  const once = JSON.stringify(ekip);
  const r = plan(ekip,[44]);
  const [a,b,c] = r.satirlar.map(s => s.gunler[0]);
  assert.deepEqual([a.metin,a.renk,a.kalin,a.ozel,a.sabah],['Nöbet İzni','B7DEE8',true,true,false]);
  assert.equal(b.otomatik,false);
  assert.deepEqual([c.metin,c.renk,c.sabah],['07:45-16:15','FFC000',true]);
  assert.deepEqual(r.gunler[0],{gun:1,tatil:false,hedef:44,ilk:44,sabah:43,izin:1,ozel:1,eksik:1});
  assert.equal(r.satirlar[0].kalan,32);
  assert.match(r.uyarilar.join(' '),/1 kişi eksik.*öncelikli/);
  const duzeldi = plan(ekip,[44],{elleMesai:['0:1']});
  assert.equal(duzeldi.gunler[0].sabah,44);
  assert.equal(duzeldi.gunler[0].eksik,0);
  assert.equal(duzeldi.satirlar[0].kalan,40);
  assert.equal(duzeldi.satirlar[0].gunler[0].renk,'FFC000');
  assert.equal(JSON.stringify(ekip),once);
});

test('Ay sonundaki öncelikli talep için saat ayrılır, yalnız olağan izinlerde sıra ve alt sınır korunur', () => {
  const ekip = [kisi(1,{izin:true,bakiye:8,gunler:[[],[],[],['mazeretler']]}),
    kisi(2,{izin:true}),kisi(3,{izin:true})];
  const r = plan(ekip,[2,2,2,4]);
  assert.deepEqual(r.satirlar.map(s => s.gunler.map(g=>g.otomatik)),
    [[false,false,false,true],[true,false,true,false],[false,true,false,false]]);
  assert.equal(r.satirlar[0].kalan,0);
  assert.deepEqual(r.gunler.map(g => g.eksik),[0,0,0,2]);
});

test('Nöbet ertesi, resmî tatil ve hafta sonu boşluk hesabına katılır. Beşinci gün çalışılır', () => {
  // Perşembe nöbeti, cuma ertesi, hafta sonu boş, pazartesi izin, salı mesai.
  const kisi1 = kisi(1,{izin:true,gunler:[[],[],[],['nobet']]});
  const hedefler = [1,1,1,1,1,1,1,0,0];
  const r = plan([kisi1],hedefler);
  assert.deepEqual(r.satirlar[0].gunler.slice(3).map(g=>g.metin),
    ['08:00-08:00','__','','','Nöbet İzni','07:45-16:15']);
  const tatil = plan([kisi1],hedefler,{tatiller:[9]});
  assert.deepEqual(tatil.satirlar[0].gunler.slice(-2).map(g=>g.metin),['07:45-16:15','']);
  const devir = plan([kisi(1,{izin:true,oncekiBos:2})],[0,0,0]);
  assert.deepEqual(devir.satirlar[0].gunler.map(g=>g.otomatik),[true,true,false]);
  assert.equal(plan([kisi(1,{oncekiNobet:true})],[1]).satirlar[0].gunler[0].metin,'__');
  assert.equal(plan([kisi(1,{izin:true,sonrakiBos:4})],[0]).gunler[0].izin,0);
});

test('İzin ve rapor dönüşünde ilk iş günü zorunlu mesaidir, sabit kayıtlar korunur', () => {
  const r = plan([kisi(1,{izin:true,oncekiIzin:true,
    gunler:[[],['nobetIzinleri'],['yillikIzinler'],[],['raporlar'],[],[],[],['mazeretler']]}),
    kisi(2,{izin:true,sabit:['07:45-16:15','',null]})],Array(9).fill(0),{tatiller:[8]});
  const a = r.satirlar[0].gunler;
  assert.deepEqual(a.map(g=>g.metin),['07:45-16:15','Nöbet İzni','İzin- Rapor','07:45-16:15','Rapor','','','','07:45-16:15']);
  assert.equal(a[1].otomatik,false);
  assert.equal(a[8].renk,'FFC000');
  assert.deepEqual(r.satirlar[1].gunler.slice(0,3).map(g=>g.metin),['07:45-16:15','','Nöbet İzni']);
  const cakisma = plan([kisi(1,{oncekiIzin:true,gunler:[['nobet','mazeretler']]})],[1]);
  assert.equal(cakisma.satirlar[0].gunler[0].metin,'08:00-08:00');
  assert.match(cakisma.uyarilar.join(' '),/dönüşünde/);
  const sabitIzin = plan([kisi(1,{izin:true,sabit:['İzin- Rapor']})],[0,0,0]);
  assert.deepEqual(sabitIzin.satirlar[0].gunler.map(g=>g.metin),['İzin- Rapor','07:45-16:15','Nöbet İzni']);
});

test('Saat bakiyesi aylık yükten türetilir, 8 saatin altına otomatik izin yazılmaz', () => {
  assert.deepEqual(['08:00-08:00','07:45-16:15','16:00-08:00','07:45-13:00','__'].map(saatHesapla),[24,8,16,5,0]);
  const r = plan([kisi(1,{izin:true,bakiye:null,gunler:[['nobet']]}),
    kisi(2,{izin:true,bakiye:7,gunler:[['mazeretler']]})],[0,0,0,0],{saat:32});
  assert.deepEqual(r.satirlar.map(s=>[s.baslangic,s.kalan]),[[8,0],[7,7]]);
  assert.deepEqual(r.gunler.map(g=>g.izin),[0,0,1,0]);
  assert.match(r.uyarilar.join(' '),/8 saatin altında/);
  assert.throws(()=>plan([kisi(1),kisi(1)],[1]),/kimlik/);
  assert.throws(()=>plan([kisi(1)],[-1]),/minimum/);
});
