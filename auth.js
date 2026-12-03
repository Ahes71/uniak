(() => {
  const $=selector=>document.querySelector(selector);
  const form=$('#authForm'), notice=$('#authNotice'), foot=$('#authFoot'), footText=$('#authFootText'), footLink=$('#authFootLink');
  const params=new URLSearchParams(location.search), invite=params.get('invite');
  const safeNext=()=>['index.html','admin.html','destek.html','etkinlikler.html','duyurular.html'].includes(params.get('next'))?params.get('next'):'index.html';
  const apiBase=String(window.UNIAK_CONFIG?.apiBase||'').replace(/\/$/,'');
  let accessOptions=null, showingRequest=false;
  const show=(message,good=false)=>{notice.textContent=message||'';notice.className=`form-message ${good?'success':''}`;};
  async function request(path,payload){
    const submit=form?.querySelector('button[type="submit"],button:not([type])');
    const originalLabel=submit?.textContent;
    if(submit){submit.disabled=true;submit.setAttribute('aria-busy','true');submit.setAttribute('aria-live','polite');}
    try{
      if(window.UNIAK_CONFIG?.mode==='supabase')
        return await window.UNIAK_SUPABASE_API.request(`/${path}`,{method:'POST',body:JSON.stringify(payload)});
      const response=await fetch(`${apiBase}/api/${path}`,{method:'POST',credentials:'include',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
      const body=await response.json().catch(()=>({}));
      if(!response.ok)throw new Error(body.error||'İstek tamamlanamadı.');
      return body;
    } finally {
      if(submit?.isConnected){submit.disabled=false;submit.removeAttribute('aria-busy');submit.removeAttribute('aria-live');if(originalLabel)submit.textContent=originalLabel;}
    }
  }
  async function get(path){if(window.UNIAK_CONFIG?.mode==='supabase')return window.UNIAK_SUPABASE_API.request(`/${path}`);const response=await fetch(`${apiBase}/api/${path}`);const body=await response.json().catch(()=>({}));if(!response.ok)throw new Error(body.error||'İstek tamamlanamadı.');return body;}
  function setFoot(mode){
    if(!foot)return;
    if(mode==='hidden'){foot.hidden=true;return;}
    foot.hidden=false;
    if(mode==='request'){footText.textContent='Hesap başvurusundan vazgeçtin mi?';footLink.textContent='Giriş yap';}
    else {footText.textContent='ÜniAK hesabın yok mu?';footLink.textContent='Hesap aç';}
  }
  function showLogin(){
    showingRequest=false;setFoot('login');show('');
    $('#authMode').textContent='GÜVENLİ GİRİŞ';$('#authTitle').textContent='Yönetim paneline giriş yap';$('#authDescription').textContent='ÜniAK hesabınla devam et.';
    form.innerHTML=`<label class="field"><span>Kullanıcı adı veya e-posta</span><input name="email" type="text" autocomplete="username" required></label><label class="field"><span>Şifre</span><input name="password" type="password" autocomplete="current-password" required></label><button class="button primary full-button">Giriş yap</button>`;
    form.onsubmit=async e=>{e.preventDefault();const d=new FormData(form);try{await request('login',{email:d.get('email'),password:d.get('password')});location.href=safeNext();}catch(err){show(err.message);}};
  }
  async function showRequest(){
    showingRequest=true;setFoot('request');show('');
    $('#authMode').textContent='GENEL MERKEZ ONAYI';$('#authTitle').textContent='Hesap başvurusu';$('#authDescription').textContent='Başvurun Genel Merkeze iletilir. Yetki ve birim onaylanınca davet bağlantısı oluşturulur; hesabın bağlantıyı etkinleştirince açılır.';
    try{
      if(!accessOptions)accessOptions=(await get('access-options')).units||[];
      const roles=[['province_president','İl Başkanı','province'],['commission_president','Komisyon Başkanı','commission'],['team_member','Ekip Üyesi','any'],['read_only','Salt Okunur','any']];
      const options=role=>accessOptions.filter(unit=>role==='any'||unit.kind===role);
      const unitOptions=role=>options(role).map(unit=>`<option value="${unit.name.replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}">${unit.kind==='province'?'İl':unit.kind==='commission'?'Komisyon':'Genel Merkez'} · ${unit.name.replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}</option>`).join('');
      form.innerHTML=`<label class="field"><span>Ad soyad</span><input name="name" autocomplete="name" maxlength="100" required></label><div class="form-row"><label class="field"><span>Kullanıcı adı</span><input name="username" autocomplete="username" minlength="3" maxlength="40" pattern="[A-Za-z0-9_.-]+" required></label><label class="field"><span>E-posta</span><input name="email" type="email" autocomplete="email" maxlength="254" required></label></div><label class="field"><span>Telefon numarası · zorunlu</span><input name="phone" type="tel" inputmode="tel" autocomplete="tel" maxlength="32" placeholder="+90 5xx xxx xx xx" required><small>Başvuruyu incelemek için Genel Merkez görür; rehberde yalnızca izinli hesaplara açılır.</small></label><label class="field"><span>Şifre</span><input name="password" type="password" minlength="12" autocomplete="new-password" required><small>En az 12 karakter kullan.</small></label><label class="field"><span>Şifre tekrar</span><input name="passwordConfirm" type="password" minlength="12" autocomplete="new-password" required></label><label class="field"><span>Talep edilen yetki</span><select name="role">${roles.map(([value,label])=>`<option value="${value}">${label}</option>`).join('')}</select></label><label class="field"><span>Görev alanı</span><select name="unit">${unitOptions('province')}</select></label><label class="field"><span>Genel Merkez'e not</span><textarea name="message" rows="3" maxlength="500" placeholder="Görevini veya başvuru nedenini kısaca yaz (isteğe bağlı)"></textarea></label><label class="request-trap" aria-hidden="true">Web sitesi<input name="website" tabindex="-1" autocomplete="off"></label><p class="request-policy">Yönetici başvurunu onaylayınca hesabın açılır. Şifren güvenli oturum sistemi tarafından saklanır; başvuru formunda düz metin olarak tutulmaz.</p><button class="button primary full-button">Başvuruyu Genel Merkeze gönder</button>`;
      const roleSelect=form.elements.role,unitSelect=form.elements.unit;
      roleSelect.addEventListener('change',()=>{unitSelect.innerHTML=unitOptions(roleSelect.value==='province_president'?'province':roleSelect.value==='commission_president'?'commission':'any');});
      form.onsubmit=async e=>{e.preventDefault();const data=Object.fromEntries(new FormData(form));if(data.password!==data.passwordConfirm){show('Şifreler eşleşmiyor.');return;}delete data.passwordConfirm;try{const result=await request('access-requests',data);show(result.message||'Başvurun Genel Merkeze iletildi.',true);form.innerHTML='<a class="button primary full-button" href="./giris.html">Giriş ekranına dön</a>';}catch(err){show(err.message);}};
    }catch(error){show(error.message);form.innerHTML='<button type="button" class="button full-button" id="retryRequest">Tekrar dene</button>';$('#retryRequest').onclick=showRequest;}
  }
  async function init(){
    if(invite){setFoot('hidden');$('#authMode').textContent='HESAP DAVETİ';$('#authTitle').textContent='Hesabını etkinleştir';$('#authDescription').textContent='Güçlü bir şifre belirle. Şifren yalnızca güvenli biçimde saklanır.';form.innerHTML=`<label class="field"><span>Yeni şifre</span><input name="password" type="password" minlength="12" autocomplete="new-password" required></label><label class="field"><span>Yeni şifre tekrar</span><input name="confirm" type="password" minlength="12" autocomplete="new-password" required></label><button class="button primary full-button">Hesabı etkinleştir</button>`;form.onsubmit=async e=>{e.preventDefault();const d=new FormData(form);if(d.get('password')!==d.get('confirm'))return show('Şifreler eşleşmiyor.');try{const result=await request('invites/accept',{token:invite,password:d.get('password')});if(result.signupPending){show('Hesabını tamamlamak için e-postandaki doğrulama bağlantısını aç.',true);form.innerHTML='<a class="button primary full-button" href="./giris.html">Giriş ekranına dön</a>';return;}location.href=safeNext();}catch(err){show(err.message);}};return;}
    const setup=await get('setup-status').catch(()=>null);
    // Hosted users should always land on sign-in. First-admin setup remains
    // available explicitly for the one-time database bootstrap.
    if(window.UNIAK_CONFIG?.mode==='supabase'&&params.get('setup')!=='1'){
      showLogin();footLink.addEventListener('click',e=>{e.preventDefault();showingRequest?showLogin():showRequest();});return;
    }
    if(!setup){setFoot('hidden');show('Yönetim servisine ulaşılamıyor. Biraz sonra tekrar dene.');form.innerHTML='<a class="button primary full-button" href="./index.html">Paneli yeniden dene</a>';return;}
    if(setup.setupRequired){setFoot('hidden');$('#authMode').textContent='İLK KURULUM';$('#authTitle').textContent='Genel Başkan hesabını oluştur';$('#authDescription').textContent='İlk hesap tüm yönetim yetkilerine sahip olur.';form.innerHTML=`<label class="field"><span>Ad soyad</span><input name="name" autocomplete="name" maxlength="100" required></label><label class="field"><span>Kullanıcı adı</span><input name="username" autocomplete="username" minlength="3" maxlength="40" pattern="[A-Za-z0-9_.-]+" required></label><label class="field"><span>E-posta</span><input name="email" type="email" autocomplete="email" maxlength="254" required></label><label class="field"><span>Telefon numarası · zorunlu</span><input name="phone" type="tel" autocomplete="tel" maxlength="32" required></label><label class="field"><span>Şifre</span><input name="password" type="password" minlength="12" autocomplete="new-password" required><small>En az 12 karakter, harf ve rakam içermeli.</small></label>${setup.setupTokenRequired?'<label class="field"><span>İlk kurulum anahtarı</span><input name="setupToken" type="password" autocomplete="off" required></label>':''}<button class="button primary full-button">Yönetici hesabını oluştur</button>`;form.onsubmit=async e=>{e.preventDefault();const d=new FormData(form);try{const result=await request('setup',{name:d.get('name'),username:d.get('username'),email:d.get('email'),phone:d.get('phone'),password:d.get('password'),setupToken:d.get('setupToken')||''});if(result.signupPending){show('Hesabını tamamlamak için e-postandaki doğrulama bağlantısını aç.',true);form.innerHTML='<a class="button primary full-button" href="./giris.html">Giriş ekranına dön</a>';return;}location.href=safeNext();}catch(err){show(err.message);}};return;}
    showLogin();footLink.addEventListener('click',e=>{e.preventDefault();showingRequest?showLogin():showRequest();});
  }
  init();
})();
