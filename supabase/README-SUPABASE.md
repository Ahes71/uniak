# ÜniAK Yönetim Merkezi — Supabase geçiş ve güncelleme notları

Bu paketteki SQL dosyaları **hazırdır ancak canlı veritabanına uygulanmamıştır**. Uygulamadan önce mutlaka veritabanı yedeği alın ve mümkünse önce ayrı bir test Supabase projesinde deneyin.

## Dosyalar ve uygulama sırası

1. `hosted_postgres.sql` — Python sunucusunun kullandığı PostgreSQL tablolarını, ilişkileri, indeksleri ve temel başlangıç birimlerini oluşturur. Mevcut tablolar için `IF NOT EXISTS` ve kontrollü `ALTER` kullanır.
2. `static_client_migration.sql` — Statik tarayıcı istemcisinin kullandığı Supabase Auth tetikleyicilerini, güvenli `SECURITY DEFINER` RPC işlevlerini, hesap daveti ve oturum akışını tanımlar. Bu sürüm ekip üyesi davet endpoint'ini (`POST /users`) ve kişisel profil güncellemesini (`PATCH /profile`) içerir. Bootstrap üye listesini `users.view` yetkisi olan hesaplarla veya kullanıcının kendi organizasyon birimiyle sınırlar.
3. `migrations/20261203_01_profile_team_visibility.sql` — Profil kolonlarının varlığını güvenli biçimde garanti eder, ekip listesi sorguları için indeks ekler ve tarayıcı rollerinin doğrudan `users` tablosuna erişimini kapalı tutar.
4. `migrations/20261203_02_profile_team_rpcs.sql` — Önceki statik istemci kurulumlarında eksik olan ekip daveti/profil RPC rotalarını ve birim kapsamlı üye listesini günceller. Yeni kurulumda da tekrar çalıştırılabilir.

## SQL Editor üzerinden uygulama

1. Supabase Dashboard → **SQL Editor** → **New query** alanını açın.
2. Önce `hosted_postgres.sql` dosyasının tamamını çalıştırın.
3. Sonra `static_client_migration.sql` dosyasının tamamını çalıştırın.
4. `migrations/20261203_01_profile_team_visibility.sql` dosyasını çalıştırın.
5. `migrations/20261203_02_profile_team_rpcs.sql` dosyasını çalıştırın.
6. Dashboard → Authentication → Users bölümünde Auth kullanıcı oluşturma tetikleyicisinin etkin olduğunu, SQL Editor'da fonksiyonların oluşturulduğunu kontrol edin.
7. Test hesabıyla giriş, ekip üyesi daveti, davet kabulü, profil düzenleme ve çıkış akışlarını deneyin.

`static_client_migration.sql` dosyası tam `uniak_api` ve `uniak_bootstrap` fonksiyonlarını içerir. `migrations/20261203_02_profile_team_rpcs.sql` ise bu iki fonksiyonun güncel sürümünü tekrar tanımlar; yalnızca eski statik istemci migration'ını çalıştırmış mevcut projeler için de kullanılabilir.

## Ön koşullar

- Supabase projesi ve `auth` şeması etkin olmalı.
- `pgcrypto` eklentisi kullanılabilir olmalı.
- `config.js` içinde yalnızca proje URL'si ve publishable/anon anahtarı bulunmalı. `service_role` anahtarı hiçbir zaman tarayıcıya konmamalı.
- Python ile barındırılan kurulumda `UNIAK_DATABASE_URL` ve `psycopg` yapılandırması ayrıca yapılmalıdır. Statik istemci kurulumu Supabase Auth + RPC kullanır.

## Yedekleme ve geri alma uyarısı

- SQL çalıştırmadan önce Supabase Dashboard → Database → Backups bölümünden kullanılabilir yedeği doğrulayın; ayrıca kritik tabloları dışa aktarın.
- Bu migration'lar mevcut kullanıcıları veya kayıtları silmez. Yine de RLS, fonksiyon ve tetikleyici değişiklikleri erişimi etkileyebilir.
- Otomatik ve risksiz bir genel geri alma betiği yoktur. Geri alma gerekiyorsa önceki SQL sürümünü ve yedeği kullanarak kontrollü geri yükleme yapın. Fonksiyonları eski sürüme döndürmeden önce Auth kullanıcılarıyla `public.users.auth_user_id` eşleşmelerini kontrol edin.
- Bu dosyalar canlı veritabanına kendiliğinden bağlanmaz; kullanıcı tarafından SQL Editor'da çalıştırılmadıkça hiçbir uzak değişiklik oluşmaz.

## Değişiklik özeti

- Ekip hesabı oluşturma işleminin statik Supabase RPC rotasına eklenmesi.
- Kişisel profil alanlarının (ad soyad, telefon, Instagram, X, LinkedIn) güncellenmesi; rol, durum, yetki ve `org_unit_id` alanlarının bu endpoint'te kabul edilmemesi.
- Üye görünürlüğünün `users.view` iznine veya aynı organizasyon birimine göre sınırlandırılması.
- `users` tablosuna doğrudan tarayıcı erişiminin kapalı tutulması.
