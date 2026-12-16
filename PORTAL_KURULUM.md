# Personel portalı

## İlk giriş ve hesap kurtarma

Yönetici hesabıyla **4. Kısıtlar → Portal Bildirimleri → Personel hesapları** bölümünü açın. Ad veya sicille arama yapın. Bu liste bütün aylar için ortaktır.

1. Personelin kimliğini doğrulayın. **İlk giriş kodu** ile oluşan 8 haneli kodu yalnız o kişiye iletin. Kod 15 dakika geçerlidir ve bir kez kullanılabilir.
2. Personel ilk girişte cep telefonu, T.C. kimlik numarasının son 6 hanesi ve kodla kişisel şifresini oluşturur. Sonraki girişlerde telefon ve şifre kullanır. Eski giriş biçimi tek başına çalışmaz.
3. E-posta isteğe bağlıdır. İlk girişte veya sonradan eklenen adres, gelen kod girilince kurtarma için kullanılabilir.
4. **Şifremi unuttum** ile doğrulanmış adrese yenileme sayfasının bağlantısı ve ayrı bir kod gönderilir. Personel kodu ve telefonunu girerek yeni şifre oluşturur.
5. Posta kutusuna erişilemiyorsa kimliği doğrulayıp **Şifreyi sıfırla** ile yönetici kodu üretin. Önceki kod geçersiz olur. Yönetici koduyla şifre yenilendiğinde eski posta bağlantısı kaldırılır. Personel adresini yeniden doğrulayabilir. Her iki yöntem de eski oturumları geçersiz kılar.

## Hatırlanan cihazlar

Personel girişte veya ilk kurulumda **Bu cihazda beni 30 gün hatırla** seçeneğini işaretleyebilir. Bu seçeneği yalnız kişisel cihazlarda kullanın. Aynı tarayıcı ve aynı site adresinde, sonraki ayların bağlantıları da otomatik giriş yapar. WhatsApp gibi bir uygulamanın iç tarayıcısı farklı bir oturum kullanabilir.

**Bitir** mevcut ekranı kapatır ve cihaz tercihini korur. **Çıkış yap** o tarayıcının otomatik girişini kaldırır. Şifre yenilendiğinde önceki cihaz kayıtları geçersiz olur. Yerel denemelerde sayfayı Firebase Hosting emülatöründen açın. Portal ve işlevleri aynı site üzerinden çağrılmalıdır.

## Mesai tercihleri

Personel mazeret girmeden de açık ay için **Nöbet izinlerimi kullanmak istiyorum** veya **Fazla mesai almak istiyorum** seçeneklerinden birini kaydedebilir. **Tercihim yok** ile kaydını kaldırabilir. Defter kapandıktan sonra seçim yalnız görüntülenir.

Yönetici **4. Kısıtlar → Portal Bildirimleri** bölümünde defter ayını seçip **Nöbet izni ve fazla mesai tercihleri** listesini açabilir. Talep, nöbet dağılımını, izin günlerini veya saat hesabını otomatik değiştirmez. Mazeret ve yıllık izin paylaşım dosyası bu tercihleri içermez.

## E-posta gönderimi

Sunucudaki `kadro_dogrula` işlevi mevcut `KADRO_TUZ` ayarına ek olarak `PORTAL_SMTP` adlı Firebase sırrını kullanır. Mevcut kadro ve hesaplar için `KADRO_TUZ` değerini koruyun. E-postayı daha sonra açacaksanız ilk yayından önce `PORTAL_SMTP` için `{}` değerini tanımlayın. Bu durumda yönetici kodları kullanılabilir.

Gönderici hesabı için SMTP erişimi ve sağlayıcının desteklediği bir uygulama parolası gerekir. Port 465 TLS, 587 STARTTLS kullanır. Alıcının e-posta sağlayıcısı göndericininkinden farklı olabilir.

Proje dizininde aşağıdaki komutun güvenli giriş istemine tek satırlık JSON değerini girin. Parolayı komut satırına, kaynak dosyaya veya sohbet mesajına yazmayın.

```powershell
firebase functions:secrets:set PORTAL_SMTP --format json --project nobetyap-29acf
```

Örnek değer

```json
{"host":"smtp.example.org","port":587,"username":"portal@example.org","password":"UYGULAMA_PAROLASI","from":"portal@example.org"}
```

Yeni bir sır sürümü tanımlandığında `kadro_dogrula` işlevi yeniden yayımlanmalıdır. İlk geçişte `kadro_dogrula`, `mazeret_bildir`, `mazeret_excel`, `mesai_tercihi`, Firestore kuralları, dizin ayarları ve Hosting sürümünü birlikte güncelleyin. Geçişten önce personele ilk giriş için yönetici kodu gerekeceğini duyurun. Yönetici ekranındaki yapılandırma bilgisi yalnızca ayarın biçimini denetler. Teslimatı yetkili bir test posta kutusunda kontrol edin.

## Kapanış ve paylaşım

**Portal Bildirimleri** içinde **Defter ayı** alanını kontrol edin. Bu ay açık çizelge ayından farklı olabilir. Kapanış saati geçince veya **Defteri kapat** işleminden sonra **Excel indir** ile dosyayı alın. Dosya o andaki geçerli portal bildirimlerinden üretilir. Yönetici bir kaydı değiştirirse güncel çıktı için tekrar indirin.

- Excel'de ad soyad, günler, MZ ve Yİ işaretleri ve toplamlar bulunur. Notlar ve iletişim bilgileri eklenmez.
- Desteklenen cihazlarda **Dosyayı paylaş** ile WhatsApp seçilebilir. Diğer cihazlarda WhatsApp’tan **Belge** olarak ekleyin. Alıcıları kontrol edin.
- **WhatsApp özeti hazırla** yalnız toplamları ve personel bağlantısını içeren ayrı bir metin hazırlar.
