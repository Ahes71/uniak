# Teknik doğrulama raporu

Tarih: 03.12.2026

## Başarılı kontroller

- `server.py` ve `build_static.py`: Python `py_compile` syntax kontrolü geçti.
- Projedeki JavaScript dosyaları: `node --check` kontrolleri geçti.
- 7 HTML sayfasındaki yerel script, stylesheet ve görsel referansları: eksik yerel dosya bulunmadı.
- 3 CSS dosyası: `tinycss2` ayrıştırmasında sözdizimi hatası bulunmadı.
- Kaynak SQLite veritabanı: `PRAGMA integrity_check` sonucu `ok`; 19 tablo ve 1 kullanıcı kaydı bulundu. Teslim kopyasında WAL verisi SQLite backup API ile tek veritabanı dosyasına birleştirildi.
- İzole test veritabanında ilk yönetici kurulumu, profil güncelleme, geçersiz sosyal bağlantının reddi, ekip daveti oluşturma, davetin kabulü, ekip üyesinin listede görünmesi, organizasyon birimi kapsamı, yetkisiz kullanıcı dizini erişiminin reddi ve güvenli çıkış/oturum iptali API seviyesinde test edildi.

## Yapılamayan / canlı ortam gerektiren kontroller

- Supabase SQL dosyaları canlı veya yerel PostgreSQL sunucusunda çalıştırılmadı; bu ortamda PostgreSQL istemcisi/sunucusu bulunmadığından SQL yürütme testi yapılamadı.
- Gerçek tarayıcıda masaüstü/tablet/telefon görsel regresyon testi yapılmadı.
- Canlı Supabase Auth, RLS, RPC, davet e-postası ve gerçek kullanıcı verisiyle entegrasyon testi yapılmadı.

Canlı Supabase'e hiçbir bağlantı veya değişiklik yapılmadı. SQL dosyaları `supabase/README-SUPABASE.md` içindeki sıraya göre, yedek alındıktan sonra yetkili kişi tarafından uygulanmalıdır.

## 03.12.2026 — Arayüz ve rol görünürlüğü güncellemesi

- `index.html` ve `admin.html`: Sistem ayarları ile Başvurular & Yönetim alanları yönetim-only olarak işaretlendi; yönetim bölümünün başlığı da yetkisiz hesaplarda gizlenir.
- `app.js`: Yönetim alanları yalnızca sistem yöneticisine gösterilir; sistem ayarları hash/URL ile doğrudan açılmaya çalışıldığında geçerli sayfa olarak eşleştirilmez. İl/ekip hesapları için yönetim paneli ve başvuru kuyruğu erişimi kapalıdır.
- `giris.html` ile `features.css`: Giriş ekranı tam ekran marka yeşiline alındı; giriş/hesap başvurusu kartı ortalandı, kampanya görselleri kartın altına taşındı ve mobil kırılımlar yeniden düzenlendi.
- `style.css` ve `features.css`: Arayüz sembollerinde emoji sunumu yerine metin sembolü tercih edildi; mobil işletim sistemlerinin bazı ikonları renkli emojiye çevirmesi azaltıldı.
- Son güncelleme sonrası Python, JavaScript ve CSS syntax/parse kontrolleri yeniden çalıştırıldı. Gerçek cihaz/tarayıcı görsel testi yapılmadı.
