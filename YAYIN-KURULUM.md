# ÜniAK — Static arayüz + Supabase veritabanı

Bu uygulama iki çevrimiçi parçayla çalışır: Render Static Site arayüz dosyalarını sunar; aynı GitHub deposundan açılan Render Web Service yönetim API'sini çalıştırır. Yönetim API'si Supabase Postgres'e bağlanır. Bilgisayardaki `Baslat.bat` bu yayın için gerekmez.

## 1. Supabase veritabanı

`supabase/hosted_postgres.sql` şeması doğru proje olan `yfxrnzlqpanauytzqeax` üzerinde uygulandı. Doğrulamada 81 il, 16 komisyon, 24 rol yetkisi ve RLS koruması görüldü; kullanıcı tablosu henüz boş. Yeniden çalıştırma. SQL dosyasını yalnızca yeni bir Supabase projesine geçersen kullan. Önceki `supabase/schema.sql` dosyasını kullanma.

Render API'si için Supabase Dashboard'daki **Connect** bölümünden **Session pooler** bağlantı adresini al. Parolayı GitHub'a, `config.js` içine veya sohbete koyma; yalnızca Render Web Service'in gizli Environment Variables alanında `UNIAK_DATABASE_URL` olarak sakla.

## 2. Render API servisi

Render'da **New → Web Service** oluştur, aynı özel GitHub deposunu ve `main` dalını seç:

- Build Command: `pip install -r requirements.txt`
- Start Command: `python server.py`

Environment Variables:

- `UNIAK_HOST` = `0.0.0.0`
- `UNIAK_DATABASE_URL` = Supabase Session pooler bağlantı adresi
- `UNIAK_ALLOWED_ORIGINS` = Static Site'ın tam HTTPS adresi (ör. `https://uniak.onrender.com`)
- `UNIAK_SETUP_TOKEN` = ilk yönetici hesabını açmak için uzun ve rastgele bir anahtar

Render `PORT` değişkenini otomatik sağlar. İlk yönetici oluşturulduktan sonra `UNIAK_SETUP_TOKEN` değerini kaldır.

## 3. Render Static Site

Mevcut Static Site ayarlarında:

- Build Command: `python build_static.py`
- Publish Directory: `public`
- Environment Variable: `UNIAK_API_URL` = API Web Service'in HTTPS adresi

Kaydet ve son commit'i yeniden yayınla. Build sırasında yalnızca herkese açık HTML/CSS/JS ve görseller `public/` içine kopyalanır; Python API kodu ve SQL dosyaları Static Site'a yayınlanmaz.

## Güvenlik

`sb_secret_...` anahtarı bu projede kullanılmaz ve tarayıcıya eklenmez. Bu anahtar daha önce sohbette paylaşıldığı için Supabase'ten iptal edip yenile. Kullanıcı parolaları `users.password_hash` içinde düz metin değil bcrypt veya PBKDF2 olarak tutulmalıdır.
