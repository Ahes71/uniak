/* ÜniAK hosted data layer. Only the Supabase publishable key is used in the browser. */
(() => {
  const cfg = window.UNIAK_CONFIG || {};
  if (cfg.mode !== 'supabase') return;
  if (!window.supabase?.createClient) throw new Error('Supabase istemcisi yüklenemedi.');
  if (!cfg.supabaseUrl || !cfg.supabasePublishableKey) throw new Error('Supabase bağlantı ayarları eksik.');

  const client = window.supabase.createClient(cfg.supabaseUrl, cfg.supabasePublishableKey, {
    auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true },
  });
  const json = value => typeof value === 'string' ? JSON.parse(value || '{}') : (value || {});
  const fail = error => { throw new Error(error?.message || 'Supabase isteği tamamlanamadı.'); };
  const cleanPath = path => decodeURIComponent(String(path || '').replace(/^\/api\/?/, '/').replace(/^\/?/, '/'));

  async function rpc(path, method='GET', payload={}) {
    const { data, error } = await client.rpc('uniak_api', {
      p_method: method,
      p_path: cleanPath(path),
      p_payload: payload,
    });
    if (error) fail(error);
    return data || {};
  }

  async function request(path, options={}) {
    const method = String(options.method || 'GET').toUpperCase();
    const payload = json(options.body);
    const route = cleanPath(path);

    if (method === 'GET' && route === '/setup-status') {
      const { data, error } = await client.rpc('uniak_setup_status');
      if (error) fail(error);
      return data || {};
    }
    if (method === 'GET' && route === '/session') {
      const { data, error } = await client.auth.getSession();
      if (error) fail(error);
      if (!data.session) { const err = new Error('Oturum açman gerekiyor.'); err.status = 401; throw err; }
      return rpc('/session');
    }
    if (method === 'POST' && route === '/login') {
      const { data: email, error: lookupError } = await client.rpc('uniak_login_email', {
        p_identity: String(payload.email || '').trim(),
      });
      if (lookupError) fail(lookupError);
      if (!email) throw new Error('Kullanıcı adı veya şifre hatalı.');
      const { error } = await client.auth.signInWithPassword({ email, password: String(payload.password || '') });
      if (error) throw new Error('Kullanıcı adı veya şifre hatalı.');
      return rpc('/session');
    }
    if (method === 'POST' && route === '/access-requests') {
      const bytes = new Uint8Array(32);
      crypto.getRandomValues(bytes);
      const requestToken = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
      const application = await rpc('/access-requests', 'POST', { ...payload, requestToken });
      if (application.ignored) return application;
      const email = String(payload.email || '').trim().toLowerCase();
      const { data, error } = await client.auth.signUp({
        email,
        password: String(payload.password || ''),
        options: { data: { access_request_token: requestToken } },
      });
      if (error) {
        await rpc('/access-requests/cancel', 'POST', { requestToken }).catch(() => {});
        fail(error);
      }
      if (data.session) {
        await client.auth.signOut();
      }
      return { ok: true, signupPending: !data.session, message: data.session
        ? 'Başvurun alındı. Sistem yöneticisi onaylayınca belirlediğin şifreyle giriş yapabilirsin.'
        : 'Başvurun alındı. E-posta onayı hâlâ açıksa giriş için önce Supabase e-posta onayını kapatmak gerekir.' };
    }
    if (method === 'POST' && route === '/setup') {
      const { data, error } = await client.auth.signUp({
        email: String(payload.email || '').trim().toLowerCase(),
        password: String(payload.password || ''),
        options: { data: {
          setup_token: String(payload.setupToken || ''), full_name: String(payload.name || ''),
          username: String(payload.username || ''), phone: String(payload.phone || ''),
        } },
      });
      if (error) fail(error);
      return data.session ? rpc('/session') : { signupPending: true, email: data.user?.email || payload.email };
    }
    if (method === 'POST' && route === '/invites/accept') {
      const token = String(payload.token || '');
      const { data: invite, error: inviteError } = await client.rpc('uniak_invite_details', { p_token: token });
      if (inviteError) fail(inviteError);
      if (!invite?.email) throw new Error('Davet bağlantısı geçersiz veya süresi dolmuş.');
      const { data, error } = await client.auth.signUp({
        email: invite.email,
        password: String(payload.password || ''),
        options: { data: { invite_token: token } },
      });
      if (error) fail(error);
      return data.session ? rpc('/session') : { signupPending: true, email: invite.email };
    }
    if (method === 'POST' && route === '/logout') {
      const { error } = await client.auth.signOut();
      if (error) fail(error);
      return { ok: true };
    }
    return rpc(route, method, payload);
  }

  window.UNIAK_SUPABASE = client;
  window.UNIAK_SUPABASE_API = { request };
})();
