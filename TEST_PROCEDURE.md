# NobetYap Test Proseduru

## Canlı sürümde geçmiş ay doğrulaması

Nöbet planlama değişikliklerini yayımladıktan sonra bu kontrolü yapın.

1. Ayrı bir tarayıcı oturumunda [canlı test modunu](https://nobetyap-29acf.web.app/?canliTest=1)
   açın. Sayfanın üstünde "Canlı test modu" bandını gördükten sonra
   yetkilendirilmiş gerçek hesapla giriş yapın.
   Kayıtlı bir geçmiş ayı sunucudan okuyun. Ayın ve çalışma alanının kayıt
   sürümlerini karşılaştırmak için saklayın. Bekleyen kayıt olmamalı.
2. Test modu otomatik kaydı, dönem kaydını ve geçmişe yazmayı kapatır,
   yerel taslakları yüklemez. Adreste `?canliTest=1` bulunduğunu ve
   bandın görünür kaldığını doğrulayın. Ayarları ve kuralları koruyun.
   Hedefleri yeniden hesaplayın, kapasiteyi kontrol edin,
   ardından arayüzden liste oluşturun.
3. Hedef, kapasite ve çözüm çağrılarının durumlarını ayrı ayrı doğrulayın.
   Kişi hedefleri, görev kotaları, izinler, ara günler, birlikte ve ayrı
   çalışma kuralları ile boş ya da tekrarlanan görevleri kontrol edin.
   Kısmi sonuçları ve karşılanamayan tercihleri ayrıca bildirin.
4. Ay ve çalışma alanı kayıtlarının sunucuda değişmediğini doğrulayın.
   Test oturumunu kapatın. Personel ve giriş bilgilerini depoya eklemeyin.
   Hata bulunduğunda kişisel veri içermeyen bir regresyon testi ekleyin.

Bağımsız doğrulama için `python scripts/verify_schedule.py` komutuna
`nobet_coz` isteğinin ve yanıtının gövdelerini `{"request": ..., "result": ...}`
biçiminde UTF-8 JSON olarak standart girdiden iletin. HTTP başlıklarını ve
giriş bilgilerini dahil etmeyin. Depo dışındaki anonim bir deneme dosyasını
da `python scripts/verify_schedule.py C:\temp\nobet-dogrulama.json` ile
okutabilirsiniz. Araç doluluğu, kural ihlallerini, nöbet ve saat dağılımını,
geçmiş aylara göre değişimi ve her grup için ayrı bir üst sınırı hesaplar.
Çıkış kodu 0 tam ve geçerli çizelgeyi, 1 eksik veya ihlal içeren sonucu,
2 geçersiz girdiyi belirtir. Rapor farklılıklarını ayrıca inceleyin.

Bu prosedur Faz 5 refaktor ve Faz 6A unsat-core teshisi sonrasi sistemi kontrol etmek
icin kullanilir.

## 1. Tek Komut Kontrol

PowerShell:

```powershell
.\scripts\run_checks.ps1
```

Beklenen:
- Python derleme kontrolu hatasiz biter.
- `functions\_smoke_test.py` tum senaryolari gecer.
- `git diff --check` whitespace hatasi vermez.

## 2. Smoke Test Senaryolari

`functions\_smoke_test.py` su kritik kontrolleri yapar:

- Temel cozum: 4 personel, 1 gorev, 7 gun feasible olmali.
- Eksik hedef: hedefi olmayan kisiye nobet yazilmamali.
- Unsat-core: ara gun + plan hard hedef cakismasinda core icinde
  `H4_ARA_GUN` ve `S3_TOPLAM_HEDEF_PLAN` gorunmeli.

Manuel calistirma:

```powershell
python functions\_smoke_test.py
```

## 3. Gercek Uygulama Uzerinden Kisa Test

Web arayuzunde kucuk bir veri seti ile deneyin:

- 4 personel
- 1 gorev
- 7 gun
- mazeret yok
- ara gun 2

Beklenen:
- Hedef hesaplama basarili.
- Nobet cozumu `OPTIMAL` veya `FEASIBLE`.
- Aynı kisi ara gun kuralini bozacak sekilde atanmaz.
- Bos slot sayisi beklenen sinirda kalir.

## 4. Bilerek Kilitleme Testi

Sistemin hata yolunu test etmek icin:

- Personel sayisini azaltin.
- Ara gunu sert tutun.
- Kilitli hedefleri veya gorev kisitlarini artirin.

Beklenen:
- Sistem cokmeden `INFEASIBLE` veya gevsetilmis cozum dondurur.
- Response icinde `teshis`, `teshis.unsat_core`, `tani_mesajlari` ve
  `hazirlikAnalizi` alanlari gorunur.

## 5. Faz 6B Notu

Faz 6B beklemede tutulmali. Unsat-core su anda sadece teshis/rapor olarak kullanilir;
otomatik gevsetme sirasi henuz unsat-core sonucuna baglanmamistir.
