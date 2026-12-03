# ÜniAK Yönetim Merkezi

## Başlatma

1. Bilgisayarda Python 3 kurulu olsun.
2. ÜniAK klasöründeki `Baslat.bat` dosyasına çift tıklayın.
3. Tarayıcıda `http://127.0.0.1:8765` açılır. İlk kullanımda Genel Başkan hesabını oluşturun.
4. Sunucuyu kapatmak için açılan siyah pencereyi kapatın.

Windows hesabı açıldığında sunucunun arka planda otomatik çalışması için `OtomatikBaslatKur.bat` dosyasını bir kez çalıştırın. Kaldırmak için `OtomatikBaslatKaldir.bat` dosyasını çalıştırın. Otomatik başlatma yalnızca Windows hesabı açıldığında çalışır; bilgisayar kapalı veya uykudaysa panel erişilemez.

Paneli `index.html` dosyasına çift tıklayarak ya da başlatıcıdan açabilirsiniz. Dosyadan açınca da çalışan yerel sunucuya otomatik yönlendirilir; giriş, oturum ve veriler aynı veritabanını kullanır.

Yönetim ekranı ana menüde gösterilmez. Genel Başkan hesabıyla giriş yaptıktan sonra `http://127.0.0.1:8765/admin.html` adresinden açılır. Oturum açılmamışsa kullanıcı adı ve şifreyle giriş istenir; Genel Başkan yetkisi olmayan hesaplar bu ekrana alınmaz.

## Kullanım

- Giriş sayfasındaki **Hesap aç** bağlantısından başvuru gönderilebilir. Başvurular yalnızca gizli yönetim ekranında görünür. Onaylanan başvuru için 7 gün geçerli davet bağlantısı oluşturulur; e-posta servisi bağlı olmadığı için bağlantıyı Genel Merkez başvuru sahibine iletir.
- Genel Başkan, Teşkilat & Hesaplar sayfasından il başkanı, komisyon başkanı ve ekip hesap davetleri oluşturur.
- Hesap eklerken oluşan davet bağlantısını ilgili kişiye güvenli biçimde iletin. Davet yedi gün geçerlidir ve kullanıcı kendi şifresini belirler. Bu kurulum e-posta göndermez.
- Etkinlik, katılım yanıtları, duyuru, bildirim, puan talebi ve destek yazışmaları veritabanına kaydedilir.
- Destek merkezinde kullanıcı kendi kayıtlarını görür; Genel Başkan ve Destek Sorumlusu tüm talepleri yanıtlayabilir.

## Veriler ve SQL

- `db/schema.sql`: SQLite tabloları ve dizinleri.
- `supabase/schema.sql`: Supabase SQL Editor için PostgreSQL tabloları, RLS ayarları ve 81 il / 16 komisyon başlangıç kayıtları.
- `data/uniak.sqlite3`: İlk çalıştırmada oluşturulan kalıcı çalışma veritabanı. Klasör gizli dosyalara açık değildir.
- `data.js`: Başlangıç il, bölge, komisyon ve Kampüse Hoş Geldin sıralama verileri.

Yedek için sunucuyu kapatıp `data/uniak.sqlite3` dosyasının bir kopyasını alın. Bu klasör dışına da bir yedek koyun.

## Erişim sınırı

Bu kurulum yalnızca aynı bilgisayarda kullanım içindir. 81 il başkanının farklı bilgisayarlardan erişmesi için bir HTTPS sunucusuna dağıtım, güvenli yedekleme, alan adı ve e-posta davet servisi ayrıca yapılandırılmalıdır. Bu bilgisayardaki sunucuyu doğrudan internete açmayın.
