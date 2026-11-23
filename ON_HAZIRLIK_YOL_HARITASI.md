# Nöbet programı ön hazırlık ve otomatik liste yol haritası

Bu belge, 70 kişilik anestezi birimi için ön hazırlığın gerçek nöbet listesine
geçmeden önce mümkün olan yükün çoğunu hesaplamasını tanımlar. Amaç, kullanıcı
verisini sessizce değiştirmeden, her eksik slotun nedenini ve düzeltme yolunu
göstermektir.

## 1. Mevcut modelin doğru kabul ettiği temel sözleşme

Bir ayın fiziksel talebi aşağıdaki şekilde hesaplanır:

```text
fiziksel talep = gün sayısı × günlük görev slotu
```

Örneğin 30 gün ve 8 görev için fiziksel talep 240'tır. Gün tipi haritası 30
günün tamamını içermiyorsa hedef modeli yalnız tanımlı gün tiplerini görür.
Bu durumda 28 gün tanımlıysa hedef modeli 224 slot görür ve 16 slot farkı
oluşur. Arayüzdeki görev kapasitesi ayarı 220 ise ayrıca fiziksel taleple
ayar arasında 20 slot farkı oluşur. Bu iki fark birbirine karıştırılmaz.

Ön hazırlık her çalıştırmada şu dört sayıyı birlikte göstermelidir:

- fiziksel görev talebi
- görev kapasitesi ayarının toplamı
- hedef modelinin gördüğü talep
- atanan ve boş kalan slot sayısı

Eksik, fazla veya tanımsız gün tipi bulunduğunda ay numarası ve gün listesi
gösterilir. Kullanıcı düzeltmeden hazırlık çıktısı geçerli kabul edilmez.

## 2. Kural katmanları

### Sert kurallar

- mazeret, izin ve açıkça kilitlenmiş manuel atama
- kişinin aynı gün en fazla bir görevi
- kritik görev yetkisi ve açık görev havuzu
- hard veya `aslaGevsetme` ayrı kuralı
- açıkça hard seçilmiş birlikte kuralı
- ara gün kuralı ve açık istisnalar
- bina çakışması

### Kullanıcı onaylı istisnalar

Sert kuralı otomatik kaldırmaz. Sistem yalnız doğrulanmış alternatifleri ve
etkisini gösterir. Kullanıcı onayladığında istisna kişi-gün-görev düzeyinde
kaydedilir ve yeniden çözüm başlatılır.

### Yumuşak kurallar ve tercihler

- birlikte çalışma tercihi
- geçmiş aylara göre toplam, saat, hafta içi/hafta sonu ve gün tipi adaleti
- görev ailesi dengesi
- aynı gün veya eşdeğer gün tipi yer değiştirme tercihi
- manuel çeteleye yakınlık

Birlikte tercihi önce aynı gün ve aynı/eşdeğer görev ailesinde denenir. Bu
mümkün değilse ayrıştırma raporlanır ve kişi başka uygun görev veya güne taşınır.
Açık hard seçimi yoksa birlikte tercihi nedeniyle tüm plan kilitlenmez.

## 3. Ön hazırlık sırası

1. **Veri sözleşmesi**
   - gün sayısı ve gün tipi haritasını birebir doğrula
   - günlük görev sayısını ve görev kimliklerini doğrula
   - görev kapasitesi ayarlarını fiziksel taleple karşılaştır
   - personel, görev, mazeret ve manuel kayıtlarında kimlik hatalarını bildir

2. **Görev modeli**
   Her görevde ad, görev ailesi, bina, günlük slot sayısı, kritik/exclusive,
   görev havuzu, dış görev durumu ve adalet hesabına dahil olup olmadığı bulunur.
   Ameliyathane, Mavi Kod ve KVC aynı/eşdeğer ailede birlikte tercihi alabilir.
   AMATEM ve İki Eylül-Hiperbarik ayrı bina ve kendi görev havuzlarıyla tanımlanır.

3. **Uygunluk matrisi**
   Her kişi-gün-görev için mazeret, izin türü, yetki, havuz, bina ve aynı gün
   çakışması hesaplanır. Sıfır adaylı hücreler ve bir göreve sıkışmış kişiler
   listelenir.

4. **Kapasite ve matching**
   Günlük görevler ile personel adayları bipartite matching ile kontrol edilir.
   Ara gün pencereleri dinamik programlama ile hesaplanır. Birlikte grupları
   ortak tarih kesişimiyle kontrol edilir. Görev havuzu ve görev yetkisi hedef
   hesabına final solver ile aynı şekilde uygulanır.

5. **Hedef dağıtımı**
   Önce toplam fiziksel slotların tamamı için uygulanabilir hedef aranır. Daha
   sonra tarihsel borç, iş yükü katsayısı, saat, hafta içi/hafta sonu, gün tipi
   ve görev ailesi dengelenir. Hesaplanan hedefler kullanıcı kilidi sayılmaz.

6. **Gün iskeleti**
   Mümkün olan birlikte grupları ve kısıtlı görevleri günlere yerleştir. En çok
   mazeretli günleri ve en dar aday kümelerini önce ele al. Bu aşama final
   solver'a bırakılan belirsizliği azaltır.

7. **Final çözüm ve onarım**
   Önce doluluk, sonra güvenlik, sonra adalet ve tercihler optimize edilir.
   Boş slot kalırsa her slot için tek birincil neden, aday sayısı, etkilenen
   kişi/görev/gün tipi ve uygulanabilir takaslar gösterilir. Aynı gün ve aynı
   görev ailesindeki yer değiştirmeler gerçek solver ile doğrulanır.

## 4. 240 yerine 220 görülürse gösterilecek nedenler

Sistem aşağıdaki nedenleri ayrı raporlar:

- kapasite ayarı fiziksel talebin altında
- gün tipi haritasında eksik veya tanımsız günler
- günlük görev listesinin eksik olması
- görev yetkisi veya görev havuzu
- mazeret ve izin
- ara gün kapasitesi
- aynı kişinin aynı gün başka göreve atanması
- ayrı bina veya ayrı kişi kuralı
- birlikte grubunun ortak tarih kapasitesi
- kişi/görev hedefinin dolması
- manuel atama çakışması
- solver süresi veya doğrulanamayan sonuç

Bu nedenlerden hiçbiri yokken fiziksel talep ile hedef talebi farklıysa bu bir
uygulama hatasıdır ve plan üretimi durdurulmalıdır.

## 5. Excel'den alınacak davranışlar

Excel'deki manuel çetele ve sonradan yapılan aynı gün/görev tipi değişimleri
ayrı bir görev sayısı modeli olarak alınmaz. Yeni sistemde bunlar şu şekilde
temsil edilir:

- geçmiş toplam ve gün tipi yükü adalet borcuna girer
- aynı gün içi değişim doğrulanmış takas adayı olur
- eşdeğer gün tipi değişimi maliyetli ama mümkün alternatif olur
- KVC ve İki Eylül bağımsız görev ailesi ve bina olarak raporlanır
- kullanıcı tarafından yapılan atama açık manuel kilit olarak saklanır

## 6. Kabul testleri

- 30 gün × 8 görev, tam gün tipi haritası ile 240 fiziksel ve 240 hedef slotu
  raporlanır.
- 30 gün × 8 görev, yalnız 28 gün gün tipiyle çalıştırıldığında 240 fiziksel,
  224 hedef ve eksik günler 29-30 olarak raporlanır.
- 240 fiziksel talep ve 220 kapasite ayarı birlikte gösterilir, 20 farkın
  nedeni açıkça yazılır.
- Yetkisiz kişi kritik göreve atanmaz.
- Mazeretli kişi normal atamada aday görünmez.
- Birlikte tercihi mümkünse korunur, mümkün değilse plan tamamen kilitlenmez.
- Hard ayrı kuralı ve aynı bina çakışması otomatik kaldırılmaz.
- KVC/İki Eylül görevleri görev ailesi ve bina raporlarında ayrı görünür.
- Her boş slot için neden, aday sayısı ve uygulanabilir onarım önerisi bulunur.

## 7. Uygulama sırası

1. Gün tipi ve kapasite sözleşmesini endpoint girişinde doğrula.
2. Hazırlık ekranında talep raporunu ve kritik uyarıları göster.
3. Görev tanım ekranına bina, aile, havuz ve dış görev alanlarını ekle.
4. Ön hazırlık çıktısını final solver kontratına tek kaynak olarak bağla.
5. Aynı gün/eşdeğer görev tipi takaslarını doğrulanmış onarım akışına al.
6. Excel içe aktarma ve kesinleşmiş listenin geçmişe idempotent yazımını ekle.
7. Gerçek 8 görevli bir aylık veriyle 98% doluluk ve adalet kabul testini çalıştır.


## Bu sürümde tamamlananlar

- Gün tipi haritası ayın her günü için plan başlamadan önce doğrulanıyor.
- Gün sayısı gönderilmezse yıl ve ay takviminden üretiliyor. Takvimle uyuşmayan açık değer hata olarak dönüyor.
- 30 gün × 8 görev kabul testi fiziksel ve hedef talebini 240 olarak doğruluyor.
- 220 kapasite ayarı fiziksel 240 talepten ayrı raporlanıyor.
- Eksik kapasite ayarı olan roller sıfır kabul edilmiyor, eksik ayar olarak ayrı gösteriliyor.
- Tekrarlanan `AMELİYATHANE #1/#2` ve `MAVİ KOD #1/#2` slotları arayüz kapasite hesabında aile bazında sayılıyor.
- KVC ve İki Eylül-Hiperbarik için bina, görev ailesi, fiziksel kapasite kapsamı ve adalet kapsamı alanları veri sözleşmesine eklendi.
- Birlikte kuralları açıkça hard değilse soft tercih olarak işleniyor.
- Boş slot nedenleri, aday profilleri, what-if ve takas bilgileri hazırlık raporuna taşınıyor.
- Açık görev ailesi, birlikte kuralının görev ailesi eşleşmesinde solver ve gün iskeleti tarafından kullanılıyor; alan boşsa eski AMELİYATHANE/MAVİ KOD/KVC eşdeğerliği korunuyor.
