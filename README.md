# ÜniAK Yönetim Merkezi

ÜniAK yönetim merkezi. Yayın kurulumu için [YAYIN-KURULUM.md](YAYIN-KURULUM.md) dosyasını izleyin.

Yayın tek bir Render Static Site'tır. Tarayıcı Supabase Auth ve izin denetimli veritabanı RPC'leriyle çalışır; ayrı bir Render Web Service gerekmez. Render build sırasında `SUPABASE_URL` ve `SUPABASE_PUBLISHABLE_KEY` gerekir. Secret key hiçbir zaman tarayıcıya konmaz.

Teknik değişiklikler ve test kapsamı için [TEST-RAPORU.md](TEST-RAPORU.md), Supabase SQL geçişi için [supabase/README-SUPABASE.md](supabase/README-SUPABASE.md) dosyasını inceleyin.
