import { after, before, test } from 'node:test';
import { readFileSync } from 'node:fs';

import {
  assertFails,
  assertSucceeds,
  initializeTestEnvironment,
} from '@firebase/rules-unit-testing';
import {
  collection, deleteDoc, deleteField, doc, getDoc, getDocs, runTransaction,
  serverTimestamp, setDoc, Timestamp, updateDoc,
} from 'firebase/firestore';
import { getBytes, ref, uploadString } from 'firebase/storage';

const projectId = 'demo-nobetyap';
const adminUid = 'TJg6pfV9NdU4exBfRrqeaYRWigC3';
let testEnv;

before(async () => {
  testEnv = await initializeTestEnvironment({
    projectId,
    firestore: { rules: readFileSync('firestore.rules', 'utf8') },
    storage: { rules: readFileSync('storage.rules', 'utf8') },
  });

  await testEnv.withSecurityRulesDisabled(async (context) => {
    await setDoc(doc(context.firestore(), 'debug_sessions/session-1'), { endpoint: 'nobet_coz' });
    await uploadString(ref(context.storage(), 'sonuclar/private.xlsx'), 'private');
  });
});

after(async () => {
  await testEnv.clearFirestore();
  await testEnv.clearStorage();
  await testEnv.cleanup();
});

test('kullanici yalniz kendi ay belgesini okuyup yazabilir', async () => {
  const alice = testEnv.authenticatedContext('alice').firestore();
  const bob = testEnv.authenticatedContext('bob').firestore();

  await assertSucceeds(setDoc(doc(alice, 'users/alice/months/2026_7'), { value: 1 }));
  await assertSucceeds(getDoc(doc(alice, 'users/alice/months/2026_7')));
  await assertFails(getDoc(doc(bob, 'users/alice/months/2026_7')));
});

test('debug session yalniz allowlist admin tarafindan okunabilir', async () => {
  const admin = testEnv.authenticatedContext(adminUid).firestore();
  const user = testEnv.authenticatedContext('user-1').firestore();

  await assertSucceeds(getDoc(doc(admin, 'debug_sessions/session-1')));
  await assertFails(getDoc(doc(user, 'debug_sessions/session-1')));
  await assertFails(setDoc(doc(user, 'debug_frontend_logs/log-1'), { logs: ['x'] }));
});

test('hesap ve kod geçmişini yönetici dahil hiçbir istemci doğrudan okuyamaz veya değiştiremez', async () => {
  for (const context of [testEnv.unauthenticatedContext(), testEnv.authenticatedContext(adminUid)]) {
    const db = context.firestore();
    for (const ad of ['portal_hesaplari', 'portal_hesap_hareketleri', 'portal_cihazlari']) {
      const kayit = doc(db, ad, 'test');
      await assertFails(getDoc(kayit));
      await assertFails(getDocs(collection(db, ad)));
      await assertFails(setDoc(kayit, {aktif: true}));
    }
  }
});

test('mesai tercihini yalnız yönetici okuyabilir, doğrudan güncelleme kapalıdır', async () => {
  const yol = 'mesai_tercihleri/kisi_2027-01';
  const admin = testEnv.authenticatedContext(adminUid).firestore();
  await assertSucceeds(getDoc(doc(admin, yol)));
  await assertSucceeds(getDocs(collection(admin, 'mesai_tercihleri')));
  await assertFails(setDoc(doc(admin, yol), {tercih: 'izin'}));
  for (const context of [testEnv.unauthenticatedContext(), testEnv.authenticatedContext('user-1')]) {
    const ref = doc(context.firestore(), yol);
    await assertFails(getDoc(ref));
    await assertFails(setDoc(ref, {tercih: 'mesai'}));
    await assertFails(deleteDoc(ref));
  }
});

test('storage istemci okuma ve yazmaya tamamen kapalidir', async () => {
  const anonymousStorage = testEnv.unauthenticatedContext().storage();
  const authenticatedStorage = testEnv.authenticatedContext('alice').storage();

  await assertFails(getBytes(ref(anonymousStorage, 'sonuclar/private.xlsx')));
  await assertFails(uploadString(ref(anonymousStorage, 'sonuclar/new.xlsx'), 'x'));
  await assertFails(getBytes(ref(authenticatedStorage, 'sonuclar/private.xlsx')));
  await assertFails(uploadString(ref(authenticatedStorage, 'sonuclar/new.xlsx'), 'x'));
});

function donem(yil = 2027, ay = 1) {
  return {
    yil, ay,
    baslangic: Timestamp.fromMillis(Date.UTC(yil, ay - 2, 15, 8)),
    bitis: Timestamp.fromMillis(Date.UTC(yil, ay - 2, 25, 16)),
    guncelleme: serverTimestamp(),
    guncelleyen: adminUid,
  };
}

test('mazeret dönemlerini yalnız yönetici oluşturabilir, okuyabilir, değiştirebilir ve silebilir', async () => {
  const admin = testEnv.authenticatedContext(adminUid).firestore();
  const path = 'mazeret_donemleri/2027-01';
  const period = doc(admin, path);
  const contexts = [
    testEnv.unauthenticatedContext().firestore(),
    testEnv.authenticatedContext('user-1').firestore(),
  ];
  for (const db of contexts) {
    await assertFails(setDoc(doc(db, path), { ...donem(), guncelleyen: 'user-1' }));
  }
  await assertSucceeds(setDoc(period, donem()));
  await assertSucceeds(getDoc(period));
  await assertSucceeds(getDocs(collection(admin, 'mazeret_donemleri')));
  for (const db of contexts) {
    await assertFails(getDoc(doc(db, path)));
    await assertFails(getDocs(collection(db, 'mazeret_donemleri')));
    await assertFails(updateDoc(doc(db, path), { ...donem(), guncelleyen: 'user-1' }));
    await assertFails(deleteDoc(doc(db, path)));
  }
  await assertSucceeds(updateDoc(period, {
    bitis: Timestamp.fromMillis(Date.UTC(2026, 11, 28, 16)),
    guncelleme: serverTimestamp(),
  }));
  await assertSucceeds(deleteDoc(period));
});

test('mazeret dönemi kimliği geçerli YYYY-MM biçiminde olmalı ve kayıtla eşleşmeli', async () => {
  const admin = testEnv.authenticatedContext(adminUid).firestore();
  const ref = id => doc(admin, 'mazeret_donemleri', id);
  for (const [id, yil, ay] of [['2000-01', 2000, 1], ['2200-12', 2200, 12], ['2026-09', 2026, 9]]) {
    await assertSucceeds(setDoc(ref(id), donem(yil, ay)));
  }
  for (const [id, yil, ay] of [
    ['2027-1', 2027, 1], ['2027_01', 2027, 1], ['2027-010', 2027, 10],
    ['2027-01', 2027, 2], ['2027-01', 2026, 1],
    ['1999-12', 1999, 12], ['2201-01', 2201, 1], ['2027-00', 2027, 0], ['2027-13', 2027, 13],
    ['2027-01', '2027', 1], ['2027-01', 2027, '1'],
  ]) {
    await assertFails(setDoc(ref(id), donem(yil, ay)));
  }
  await assertFails(updateDoc(ref('2000-01'), { ay: 2, guncelleme: serverTimestamp() }));
});

test('yönetici de mazeret dönemi alanlarını, zaman sırasını ve işlem bilgilerini korur', async () => {
  const admin = testEnv.authenticatedContext(adminUid).firestore();
  const period = doc(admin, 'mazeret_donemleri/2027-02');
  const data = donem(2027, 2);
  for (const field of Object.keys(data)) {
    const partial = { ...data };
    delete partial[field];
    await assertFails(setDoc(period, partial));
  }
  for (const invalid of [
    { ekstra: true }, { guncelleyen: 'other' }, { guncelleme: data.baslangic },
    { baslangic: data.bitis }, { baslangic: data.bitis, bitis: data.baslangic },
    { baslangic: data.baslangic.toMillis() }, { bitis: '2027-01-26' },
  ]) {
    await assertFails(setDoc(period, { ...data, ...invalid }));
  }
  await assertSucceeds(setDoc(period, data));
  await assertFails(updateDoc(period, { bitis: deleteField(), guncelleme: serverTimestamp() }));
  await assertFails(updateDoc(period, { bitis: data.baslangic, guncelleme: serverTimestamp() }));
  await assertFails(updateDoc(period, { guncelleyen: 'other', guncelleme: serverTimestamp() }));
  await assertFails(updateDoc(period, { ekstra: false, guncelleme: serverTimestamp() }));
});

test('mazeret hareketlerini yalnız yönetici okur, hiçbir istemci değiştiremez', async () => {
  const yol = 'mazeret_hareketleri/hareket-1';
  await testEnv.withSecurityRulesDisabled(async context => {
    await setDoc(doc(context.firestore(), yol), { islem: 'silindi' });
  });
  const admin = testEnv.authenticatedContext(adminUid).firestore();
  await assertSucceeds(getDoc(doc(admin, yol)));
  await assertSucceeds(getDocs(collection(admin, 'mazeret_hareketleri')));
  const user = testEnv.authenticatedContext('user-1').firestore();
  const guest = testEnv.unauthenticatedContext().firestore();
  for (const db of [user, guest]) {
    await assertFails(getDoc(doc(db, yol)));
    await assertFails(getDocs(collection(db, 'mazeret_hareketleri')));
  }
  for (const db of [admin, user, guest]) {
    await assertFails(setDoc(doc(db, 'mazeret_hareketleri/yeni'), { islem: 'eklendi' }));
    await assertFails(updateDoc(doc(db, yol), { islem: 'duzeltildi' }));
    await assertFails(deleteDoc(doc(db, yol)));
  }
});

test('bekleyen portal bildirimi dönemle birlikte yalnız bir kez karara bağlanır', async () => {
  const path = 'mazeret_bildirimleri/test-1';
  await testEnv.withSecurityRulesDisabled(async context => {
    await setDoc(doc(context.firestore(), path), { durum: 'bekliyor', gunler: [7] });
  });
  const admin = testEnv.authenticatedContext(adminUid).firestore();
  const user = testEnv.authenticatedContext('user-1').firestore();
  const request = doc(admin, path);
  const month = doc(admin, `users/${adminUid}/months/2026_12`);
  const decision = { durum: 'onaylandi', islemYapan: adminUid, islemZamani: serverTimestamp() };
  await assertFails(updateDoc(doc(user, path), decision));
  await assertFails(updateDoc(request, { ...decision, islemYapan: 'other' }));
  await assertFails(updateDoc(request, { ...decision, gunler: [4] }));
  await assertSucceeds(runTransaction(admin, async tx => {
    await tx.get(month);
    await tx.get(request);
    tx.update(request, decision);
    tx.set(month, { raporlar: [7] });
  }));
  await assertFails(updateDoc(request, { ...decision, durum: 'reddedildi' }));
});
