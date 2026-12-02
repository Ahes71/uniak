# ÜniAK yayını: Render Static Site + Supabase

Bu yapı tek bir Render **Static Site** ile açılır; yönetim servisini uyandırmak gerekmez. Arayüz Supabase Auth ve veritabanına doğrudan bağlanır. Eski `server.py` yalnızca bilgisayarda yerel çalıştırma içindir.

## Render ayarları

Mevcut Static Site hizmetinde:

- Build Command: `python build_static.py`
- Publish Directory: `public`
- Environment Variables bölümüne yalnızca `SUPABASE_URL` ve `SUPABASE_PUBLISHABLE_KEY` ekle.

`SUPABASE_URL`, Supabase proje URL'sidir (`https://….supabase.co`). `SUPABASE_PUBLISHABLE_KEY`, `sb_publishable_` ile başlayan açık anahtardır. `SUPABASE_SECRET_KEY` buraya yazılmaz. Kaydedip **Manual Deploy → Deploy latest commit** ile yeniden yayınla. `render.yaml` bu Static Site ayarlarını da tanımlar.

## Supabase ilk kurulum

`supabase/hosted_postgres.sql` ana tabloları ve başlangıç verilerini kurar. Bu dosya daha önce aynı Supabase projesinde çalıştırıldıysa tekrar çalıştırma. Ardından Supabase Dashboard → **SQL Editor** ekranında `supabase/static_client_migration.sql` dosyasının tamamını çalıştır.

SQL tamamlandıktan sonra, yine SQL Editor'de `select public.uniak_issue_setup_token();` komutunu çalıştır. Dönen tek seferlik anahtarı ilk yönetici hesabını oluştururken kullan. Bu anahtarın yer aldığı sonucu kimseyle paylaşma. İlk kayıt tamamlanınca anahtar veritabanından silinir.

Supabase Auth e-posta doğrulaması açıksa, ilk yönetici/davet hesabı için gelen doğrulama bağlantısını aç. Sonrasında giriş ekranından e-posta veya kullanıcı adı ve Supabase Auth şifresiyle giriş yapılır.

## Güvenlik

Tarayıcıya yalnızca proje URL'si ve publishable key gider. Secret key'i hiçbir zaman Render Static Site değişkenine, GitHub'a veya HTML/JS dosyalarına koyma. Daha önce sohbette paylaşılan secret key'i Supabase ayarlarından iptal edip yenile. Veritabanı tablolarına doğrudan tarayıcı erişimi kapalıdır; işlemler izin denetimli RPC üzerinden yapılır.

`file://` ile açılan sayfa çevrimiçi oturum açmaz. Yayındaki paneli Render Static Site HTTPS adresinden aç.
