(() => {
  const sidebar = document.getElementById('sidebar');
  const menuButton = document.getElementById('mobileMenu');
  const page = document.body.dataset.page || 'support';
  const labels = { announcements: 'Duyurular', events: 'Etkinlikler', support: 'Destek Merkezi' };

  document.querySelectorAll('[data-shell-page]').forEach((link) => {
    if (link.dataset.shellPage === page) link.classList.add('active');
  });
  const crumb = document.getElementById('shellCrumb');
  if (crumb) crumb.textContent = labels[page] || 'Yönetim Merkezi';

  if (sidebar && menuButton) {
    const setNavOpen = (open) => {
      sidebar.classList.toggle('open', open);
      document.body.classList.toggle('nav-open', open);
      menuButton.setAttribute('aria-expanded', String(open));
    };
    menuButton.addEventListener('click', () => setNavOpen(!sidebar.classList.contains('open')));
    sidebar.querySelectorAll('a').forEach((link) => link.addEventListener('click', () => setNavOpen(false)));
    document.addEventListener('click', (event) => {
      if (!sidebar.classList.contains('open') || sidebar.contains(event.target) || menuButton.contains(event.target)) return;
      setNavOpen(false);
    });
  }

  // The same self-service profile editor is available on every subpage.
  const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[char]));
  const request = async (path, options = {}) => {
    if (window.UNIAK_CONFIG?.mode === 'supabase') return window.UNIAK_SUPABASE_API.request(path, options);
    const headers = { 'Content-Type': 'application/json', ...(options.method ? { 'X-CSRF-Token': csrf } : {}) };
    const response = await fetch(`/api${path}`, { ...options, credentials: 'include', headers });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.error || 'İstek tamamlanamadı.');
    return body;
  };
  let csrf = '';
  const openProfile = async () => {
    try {
      const session = await request('/session');
      const user = session.user;
      csrf = session.csrf || '';
      const root = document.getElementById('subpageProfileModal') || document.createElement('div');
      root.id = 'subpageProfileModal';
      root.innerHTML = `<div class="modal-backdrop"><form class="modal" id="subpageProfileForm">
        <div class="modal-head"><div><h2>Profil bilgilerim</h2><p>${escapeHtml(user.role)} · ${escapeHtml(user.unit)} · Rol ve birim yönetim tarafından belirlenir</p></div><button type="button" class="modal-close" data-profile-close aria-label="Kapat">×</button></div>
        <label class="field"><span>Ad soyad</span><input name="name" maxlength="100" required value="${escapeHtml(user.name)}"></label>
        <label class="field"><span>Telefon</span><input name="phone" type="tel" maxlength="32" value="${escapeHtml(user.phone || '')}" placeholder="+90 5xx xxx xx xx"></label>
        <label class="field"><span>Instagram</span><input name="instagram" type="url" maxlength="500" value="${escapeHtml(user.instagram || '')}" placeholder="https://www.instagram.com/..."></label>
        <label class="field"><span>X</span><input name="x" type="url" maxlength="500" value="${escapeHtml(user.x || '')}" placeholder="https://x.com/..."></label>
        <label class="field"><span>LinkedIn</span><input name="linkedin" type="url" maxlength="500" value="${escapeHtml(user.linkedin || '')}" placeholder="https://www.linkedin.com/in/..."></label>
        <p class="modal-note">Yalnızca kişisel bilgilerini değiştirebilirsin. Rolün, yetkilerin ve organizasyon birimin değiştirilemez.</p>
        <div class="modal-actions"><button type="button" class="button" data-profile-logout>Güvenli çıkış yap</button><button type="button" class="button" data-profile-close>Vazgeç</button><button type="submit" class="button primary">Profili kaydet</button></div>
      </form></div>`;
      if (!root.isConnected) document.body.append(root);
      root.querySelectorAll('[data-profile-close]').forEach((button) => button.addEventListener('click', () => { root.innerHTML = ''; }));
      root.querySelector('.modal-backdrop').addEventListener('click', (event) => { if (event.target.classList.contains('modal-backdrop')) root.innerHTML = ''; });
      root.querySelector('[data-profile-logout]').addEventListener('click', async () => {
        try { await request('/logout', { method: 'POST', body: '{}' }); location.href = './giris.html'; }
        catch (error) { alert(error.message); }
      });
      root.querySelector('#subpageProfileForm').addEventListener('submit', async (event) => {
        event.preventDefault();
        const button = root.querySelector('button[type="submit"]');
        button.disabled = true;
        try {
          const payload = Object.fromEntries(new FormData(event.currentTarget));
          await request('/profile', { method: 'PATCH', body: JSON.stringify(payload) });
          root.innerHTML = '';
          const name = document.querySelector('.profile-text b');
          if (name) name.textContent = payload.name;
          const siteUser = document.getElementById('siteUser');
          if (siteUser) siteUser.textContent = payload.name;
          alert('Profil bilgilerin güncellendi.');
        } catch (error) { alert(error.message); }
        finally { if (button.isConnected) button.disabled = false; }
      });
    } catch (error) {
      if (error.message?.includes('Oturum') || error.status === 401) location.href = './giris.html';
      else alert(error.message || 'Profil bilgileri yüklenemedi.');
    }
  };
  const profile = sidebar?.querySelector('.profile');
  if (profile) {
    profile.setAttribute('role', 'button');
    profile.setAttribute('tabindex', '0');
    profile.setAttribute('aria-label', 'Profil bilgilerini düzenle');
    profile.addEventListener('click', openProfile);
    profile.addEventListener('keydown', (event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); openProfile(); } });
  }
  const topAvatar = document.querySelector('.top-avatar');
  if (topAvatar) {
    topAvatar.setAttribute('role', 'button');
    topAvatar.setAttribute('tabindex', '0');
    topAvatar.setAttribute('aria-label', 'Profil bilgilerini düzenle');
    topAvatar.addEventListener('click', openProfile);
    topAvatar.addEventListener('keydown', (event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); openProfile(); } });
  }
  request('/session').then((session) => {
    csrf = session.csrf || '';
    const user = session.user || {};
    const initials = String(user.name || 'ÜA').split(' ').map((part) => part[0]).join('').slice(0, 2);
    const profileName = sidebar?.querySelector('.profile-text b');
    const profileRole = sidebar?.querySelector('.profile-text small');
    if (profileName) profileName.textContent = user.name || 'ÜniAK hesabı';
    if (profileRole) profileRole.textContent = `${user.role || ''} · ${user.unit || 'Genel Merkez'}`;
    const avatar = sidebar?.querySelector('.profile .avatar');
    if (avatar) avatar.textContent = initials;
    if (topAvatar) topAvatar.textContent = initials;
    const siteUser = document.getElementById('siteUser');
    if (siteUser) siteUser.textContent = user.name || '';
  }).catch(() => { location.href = './giris.html'; });
})();
