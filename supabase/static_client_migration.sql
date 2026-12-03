-- One-time migration for the AKYMUN-style Static Site + Supabase client.
-- Run after hosted_postgres.sql in the Supabase SQL Editor.
-- Browser users receive execute permission only on checked SECURITY DEFINER RPCs;
-- anon/authenticated still receive no direct table access.

CREATE EXTENSION IF NOT EXISTS pgcrypto;
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS auth_user_id uuid UNIQUE REFERENCES auth.users(id) ON DELETE SET NULL;
ALTER TABLE public.users ALTER COLUMN password_hash SET DEFAULT '';
ALTER TABLE public.account_requests ADD COLUMN IF NOT EXISTS auth_user_id uuid UNIQUE REFERENCES auth.users(id) ON DELETE SET NULL;
ALTER TABLE public.account_requests ADD COLUMN IF NOT EXISTS request_token_hash text UNIQUE;

CREATE OR REPLACE FUNCTION public.uniak_current_user_id()
RETURNS bigint LANGUAGE sql STABLE SECURITY DEFINER SET search_path=public,auth AS $$
  SELECT id FROM public.users WHERE auth_user_id=auth.uid() AND status='active' LIMIT 1
$$;

CREATE OR REPLACE FUNCTION public.uniak_is_root(p_user_id bigint DEFAULT public.uniak_current_user_id())
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=public,auth AS $$
  SELECT COALESCE((SELECT value::bigint=p_user_id FROM public.system_settings WHERE key='root_admin_user_id'),false)
$$;

CREATE OR REPLACE FUNCTION public.uniak_has_permission(p_permission text)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=public,auth AS $$
  SELECT public.uniak_current_user_id() IS NOT NULL AND (
    public.uniak_is_root() OR EXISTS (
      SELECT 1 FROM public.users u JOIN public.role_permissions rp ON rp.role=u.role
      WHERE u.id=public.uniak_current_user_id() AND rp.permission=p_permission
    )
  )
$$;

CREATE OR REPLACE FUNCTION public.uniak_setup_status()
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=public AS $$
  SELECT jsonb_build_object('setupRequired',NOT EXISTS(SELECT 1 FROM public.system_settings WHERE key='root_admin_user_id'),
                            'setupTokenRequired',EXISTS(SELECT 1 FROM public.system_settings WHERE key='admin_setup_token_hash'))
$$;

CREATE OR REPLACE FUNCTION public.uniak_issue_setup_token()
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path=public,extensions AS $$
DECLARE token text := encode(gen_random_bytes(32),'hex');
BEGIN
  IF EXISTS(SELECT 1 FROM public.system_settings WHERE key='root_admin_user_id') THEN
    RAISE EXCEPTION 'İlk yönetici hesabı zaten oluşturulmuş.';
  END IF;
  INSERT INTO public.system_settings(key,value) VALUES ('admin_setup_token_hash',crypt(token,gen_salt('bf',10)))
    ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=now();
  RETURN token;
END $$;

CREATE OR REPLACE FUNCTION public.uniak_login_email(p_identity text)
RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path=public AS $$
  SELECT email FROM public.users WHERE status='active' AND
    (lower(email)=lower(trim(p_identity)) OR lower(username)=lower(trim(p_identity))) LIMIT 1
$$;

CREATE OR REPLACE FUNCTION public.uniak_invite_details(p_token text)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=public,extensions AS $$
  SELECT jsonb_build_object('email',u.email,'name',u.full_name)
  FROM public.invite_tokens i JOIN public.users u ON u.id=i.user_id
  WHERE i.token_hash=encode(digest(p_token,'sha256'),'hex') AND i.used_at IS NULL
    AND i.expires_at>extract(epoch FROM now())::bigint AND u.status='invited' AND u.auth_user_id IS NULL
  LIMIT 1
$$;

CREATE OR REPLACE FUNCTION public.uniak_auth_user_created()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=public,auth,extensions AS $$
DECLARE meta jsonb:=COALESCE(NEW.raw_user_meta_data,'{}'::jsonb); token text; setup_hash text; invite public.invite_tokens%ROWTYPE; request_row public.account_requests%ROWTYPE;
        profile public.users%ROWTYPE; unit_id bigint;
BEGIN
  token:=COALESCE(meta->>'setup_token','');
  SELECT value INTO setup_hash FROM public.system_settings WHERE key='admin_setup_token_hash';
  IF token<>'' AND setup_hash IS NOT NULL AND crypt(token,setup_hash)=setup_hash
     AND NOT EXISTS(SELECT 1 FROM public.system_settings WHERE key='root_admin_user_id') THEN
    SELECT id INTO unit_id FROM public.org_units WHERE kind='general' AND name='Genel Merkez' LIMIT 1;
    INSERT INTO public.users(auth_user_id,full_name,username,email,password_hash,role,org_unit_id,status,phone)
    VALUES (NEW.id,COALESCE(meta->>'full_name','Genel Başkan'),COALESCE(meta->>'username','Ahes71'),lower(NEW.email),'','system_admin',unit_id,'active',COALESCE(meta->>'phone',''))
    RETURNING * INTO profile;
    INSERT INTO public.system_settings(key,value) VALUES ('root_admin_user_id',profile.id::text)
      ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=now();
    DELETE FROM public.system_settings WHERE key='admin_setup_token_hash';
    UPDATE public.org_units SET leader_user_id=profile.id WHERE id=unit_id;
    RETURN NEW;
  END IF;
  token:=COALESCE(meta->>'invite_token','');
  IF token<>'' THEN
    SELECT * INTO invite FROM public.invite_tokens
      WHERE token_hash=encode(digest(token,'sha256'),'hex') AND used_at IS NULL
        AND expires_at>extract(epoch FROM now())::bigint FOR UPDATE;
    IF invite.user_id IS NULL THEN RAISE EXCEPTION 'Davet bağlantısı geçersiz veya süresi dolmuş.'; END IF;
    UPDATE public.users SET auth_user_id=NEW.id,status='active',updated_at=now()
      WHERE id=invite.user_id AND lower(email)=lower(NEW.email) AND status='invited' AND auth_user_id IS NULL;
    IF NOT FOUND THEN RAISE EXCEPTION 'Davet bu e-posta adresiyle kullanılamaz.'; END IF;
    UPDATE public.invite_tokens SET used_at=extract(epoch FROM now())::bigint WHERE token_hash=invite.token_hash;
    RETURN NEW;
  END IF;
  token:=COALESCE(meta->>'access_request_token','');
  IF token<>'' THEN
    SELECT * INTO request_row FROM public.account_requests
      WHERE request_token_hash=encode(digest(token,'sha256'),'hex') AND status='pending'
        AND auth_user_id IS NULL AND lower(email)=lower(NEW.email)
        AND created_at>now()-interval '30 minutes' FOR UPDATE;
    IF request_row.id IS NULL THEN RAISE EXCEPTION 'Başvuru kaydı doğrulanamadı.'; END IF;
    UPDATE public.account_requests SET auth_user_id=NEW.id,request_token_hash=NULL WHERE id=request_row.id;
    RETURN NEW;
  END IF;
  RAISE EXCEPTION 'Bu e-posta için geçerli yönetici kurulumu veya hesap daveti bulunamadı.';
END $$;

DROP TRIGGER IF EXISTS uniak_auth_user_created ON auth.users;
CREATE TRIGGER uniak_auth_user_created AFTER INSERT ON auth.users
FOR EACH ROW EXECUTE FUNCTION public.uniak_auth_user_created();

CREATE OR REPLACE FUNCTION public.uniak_api(p_method text,p_path text,p_payload jsonb DEFAULT '{}'::jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=public,auth,extensions AS $$
DECLARE uid bigint:=public.uniak_current_user_id(); u public.users%ROWTYPE; unit_id bigint; target_id bigint;
        path text:=regexp_replace(p_path,'/$',''); payload jsonb:=COALESCE(p_payload,'{}'::jsonb);
        token text; out_json jsonb; item record; decision text; event_id text; status_value text;
BEGIN
  IF uid IS NOT NULL THEN SELECT * INTO u FROM public.users WHERE id=uid; END IF;
  IF p_method='GET' AND path='/session' THEN
    IF uid IS NULL THEN RAISE EXCEPTION 'Oturum açman gerekiyor.'; END IF;
    RETURN jsonb_build_object('csrf','', 'user',jsonb_build_object('id',u.id,'name',u.full_name,'username',u.username,'email',u.email,'role',u.role,
      'unit',COALESCE((SELECT name FROM public.org_units WHERE id=u.org_unit_id),'Genel Merkez'),
      'unitKind',(SELECT kind FROM public.org_units WHERE id=u.org_unit_id),'instagram',u.instagram,'x',u.x_profile,'linkedin',u.linkedin,'phone',u.phone,'isRootAdmin',public.uniak_is_root(uid)));
  END IF;
  IF p_method='GET' AND path='/access-options' THEN
    RETURN jsonb_build_object('units',COALESCE((SELECT jsonb_agg(jsonb_build_object('kind',kind,'name',name) ORDER BY kind,name) FROM public.org_units WHERE kind IN ('province','commission','general')),'[]'::jsonb));
  END IF;
  IF p_method='POST' AND path='/access-requests' THEN
    IF COALESCE(payload->>'website','')<>'' THEN RETURN jsonb_build_object('ok',true,'ignored',true,'message','Başvurun alındı.'); END IF;
    IF payload->>'role' NOT IN ('province_president','commission_president','team_member','read_only') THEN RAISE EXCEPTION 'Başvurulan görev geçersiz.'; END IF;
    IF length(COALESCE(payload->>'username','')) NOT BETWEEN 3 AND 40 OR COALESCE(payload->>'username','') !~ '^[A-Za-z0-9_.-]+$' THEN RAISE EXCEPTION 'Kullanıcı adı 3–40 karakter olmalı.'; END IF;
    IF COALESCE(payload->>'phone','')='' THEN RAISE EXCEPTION 'Başvuru için telefon numarası zorunludur.'; END IF;
    IF length(COALESCE(payload->>'requestToken',''))<32 THEN RAISE EXCEPTION 'Başvuru güvenlik anahtarı eksik.'; END IF;
    IF length(COALESCE(payload->>'password',''))<12 THEN RAISE EXCEPTION 'Şifre en az 12 karakter olmalı.'; END IF;
    IF EXISTS(SELECT 1 FROM auth.users WHERE lower(email)=lower(payload->>'email')) THEN RAISE EXCEPTION 'Bu e-posta ile bir hesap veya başvuru zaten var.'; END IF;
    IF EXISTS(SELECT 1 FROM public.users WHERE lower(username)=lower(payload->>'username') OR lower(email)=lower(payload->>'email')) THEN RAISE EXCEPTION 'Bu kullanıcı adı veya e-posta kullanılıyor.'; END IF;
    IF EXISTS(SELECT 1 FROM public.account_requests WHERE status='pending' AND (lower(username)=lower(payload->>'username') OR lower(email)=lower(payload->>'email'))) THEN RAISE EXCEPTION 'Bu kullanıcı adı veya e-posta için bekleyen başvuru var.'; END IF;
    INSERT INTO public.account_requests(id,full_name,username,email,phone,role,unit_name,message,request_token_hash)
    VALUES (encode(gen_random_bytes(18),'hex'),left(payload->>'name',100),left(payload->>'username',40),lower(payload->>'email'),left(payload->>'phone',32),payload->>'role',left(payload->>'unit',100),left(COALESCE(payload->>'message',''),500),encode(digest(payload->>'requestToken','sha256'),'hex'));
    RETURN jsonb_build_object('ok',true,'message','Başvurun alındı. Sistem yöneticisi onaylayınca belirlediğin şifreyle giriş yapabilirsin.');
  END IF;

  IF p_method='POST' AND path='/access-requests/cancel' THEN
    DELETE FROM public.account_requests WHERE request_token_hash=encode(digest(COALESCE(payload->>'requestToken',''),'sha256'),'hex') AND status='pending' AND auth_user_id IS NULL;
    RETURN jsonb_build_object('ok',true);
  END IF;

  IF uid IS NULL THEN RAISE EXCEPTION 'Oturum açman gerekiyor.'; END IF;

  IF p_method='POST' AND path LIKE '/access-requests/%/review' THEN
    IF NOT public.uniak_is_root(uid) THEN RAISE EXCEPTION 'Hesap başvurularını yalnızca sistem yöneticisi inceleyebilir.'; END IF;
    event_id:=split_part(path,'/',3);
    SELECT * INTO item FROM public.account_requests WHERE id=event_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Bekleyen hesap başvurusu bulunamadı.'; END IF;
    IF item.status<>'pending' THEN RAISE EXCEPTION 'Bu hesap başvurusu daha önce sonuçlandırılmış.'; END IF;
    IF item.auth_user_id IS NOT NULL THEN
      SELECT id INTO unit_id FROM public.org_units WHERE name=item.unit_name LIMIT 1;
      IF unit_id IS NULL THEN RAISE EXCEPTION 'Başvurudaki görev alanı bulunamadı.'; END IF;
      INSERT INTO public.users(auth_user_id,full_name,username,email,password_hash,role,org_unit_id,status,phone)
      VALUES(item.auth_user_id,item.full_name,item.username,lower(item.email),'',item.role,unit_id,'active',item.phone)
      RETURNING id INTO target_id;
      UPDATE public.account_requests SET status='approved',review_note='',reviewed_by=uid,user_id=target_id,reviewed_at=now() WHERE id=item.id;
      RETURN jsonb_build_object('ok',true,'decision','approved','accountActivated',true);
    ELSE
      -- Older requests were submitted before applicants could set a password.
      SELECT id INTO unit_id FROM public.org_units WHERE name=item.unit_name LIMIT 1;
      IF unit_id IS NULL THEN RAISE EXCEPTION 'Başvurudaki görev alanı bulunamadı.'; END IF;
      INSERT INTO public.users(full_name,username,email,password_hash,role,org_unit_id,status,phone)
      VALUES(item.full_name,item.username,lower(item.email),'',item.role,unit_id,'invited',item.phone)
      RETURNING id INTO target_id;
      token:=encode(gen_random_bytes(32),'hex');
      INSERT INTO public.invite_tokens(token_hash,user_id,expires_at) VALUES(encode(digest(token,'sha256'),'hex'),target_id,extract(epoch FROM now())::bigint+604800);
      UPDATE public.account_requests SET status='approved',review_note='',reviewed_by=uid,user_id=target_id,reviewed_at=now() WHERE id=item.id;
      RETURN jsonb_build_object('ok',true,'decision','approved','inviteUrl','/giris.html?invite='||token);
    END IF;
  END IF;

  IF p_method='GET' AND path='/permissions' THEN
    IF NOT public.uniak_is_root(uid) THEN RAISE EXCEPTION 'Bu yönetim alanı yalnızca sistem yöneticisine açıktır.'; END IF;
    RETURN jsonb_build_object('roles',jsonb_build_array('general_president','province_president','commission_president','team_member','read_only','support_agent'),
      'labels',jsonb_build_object('users.view','Tüm hesapları görüntüleme','users.invite','Üye hesabı davet etme','users.manage','Hesapları düzenleme ve kapatma','commissions.manage','Komisyonları yönetme','events.create','Etkinlik oluşturma','events.manage','Tüm etkinlikleri düzenleme','announcements.create','Duyuru paylaşma','activities.submit','Etkinlik/faaliyet bildirimi gönderme','activities.review','Etkinlik ve puan taleplerini inceleme','contacts.view','Teşkilat telefon rehberini görüntüleme','contacts.manage','Teşkilat telefon numaralarını düzenleme','support.manage','Destek kayıtlarını yanıtlama ve yönetme','collaborations.create','İl iş birliği çağrısı açma','collaborations.manage','İş birliği çağrılarını yönetme'),
      'matrix',(SELECT COALESCE(jsonb_object_agg(role,perms),'{}'::jsonb) FROM (SELECT role,jsonb_agg(permission ORDER BY permission) perms FROM public.role_permissions GROUP BY role) x),
      'commissions',(SELECT COALESCE(jsonb_agg(jsonb_build_object('id',id,'name',name) ORDER BY name),'[]'::jsonb) FROM public.org_units WHERE kind='commission'),
      'eventReviewCommissionId',(SELECT value FROM public.system_settings WHERE key='event_review_commission_id'));
  END IF;

  IF p_method='GET' AND path='/users' THEN
    IF NOT public.uniak_has_permission('users.view') THEN RAISE EXCEPTION 'Hesap listesini görüntüleme yetkin yok.'; END IF;
    RETURN jsonb_build_object('users',COALESCE((SELECT jsonb_agg(jsonb_build_object('id',x.id,'full_name',x.full_name,'username',x.username,'email',x.email,'role',x.role,'status',x.status,'instagram',x.instagram,'x_profile',x.x_profile,'linkedin',x.linkedin,'unit',x.unit_name) || CASE WHEN public.uniak_has_permission('contacts.view') THEN jsonb_build_object('phone',x.phone) ELSE '{}'::jsonb END ORDER BY x.unit_name,x.full_name) FROM (SELECT u.*,o.name unit_name FROM public.users u LEFT JOIN public.org_units o ON o.id=u.org_unit_id WHERE (public.uniak_is_root(uid) OR (public.uniak_has_permission('users.view') AND u.role NOT IN ('province_president','commission_president','team_member','read_only')) OR u.org_unit_id= (SELECT org_unit_id FROM public.users WHERE id=uid) OR u.id=uid)) x),'[]'::jsonb));
  END IF;

  -- Hosted account invitation route: previously /users POST fell through as unimplemented.
  IF p_method='POST' AND path='/users' THEN
    IF NOT public.uniak_has_permission('users.invite') THEN RAISE EXCEPTION 'Üye davet etme yetkin yok.'; END IF;
    IF length(COALESCE(payload->>'name','')) NOT BETWEEN 1 AND 100 THEN RAISE EXCEPTION 'Ad soyad zorunludur.'; END IF;
    IF length(COALESCE(payload->>'username','')) NOT BETWEEN 3 AND 40 OR COALESCE(payload->>'username','') !~ '^[A-Za-z0-9_.-]+$' THEN RAISE EXCEPTION 'Kullanıcı adı 3–40 karakter olmalı.'; END IF;
    IF COALESCE(payload->>'email','') !~* '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$' THEN RAISE EXCEPTION 'Geçerli bir e-posta adresi gir.'; END IF;
    IF payload->>'role' NOT IN ('general_president','province_president','commission_president','team_member','read_only','support_agent') THEN RAISE EXCEPTION 'Görev seçimi geçersiz.'; END IF;
    IF payload->>'role'='general_president' AND NOT public.uniak_is_root(uid) THEN RAISE EXCEPTION 'Genel Başkan hesabını yalnızca sistem yöneticisi oluşturabilir.'; END IF;
    IF NOT public.uniak_is_root(uid) AND EXISTS(SELECT 1 FROM public.role_permissions rp WHERE rp.role=payload->>'role' AND NOT EXISTS(SELECT 1 FROM public.role_permissions mine WHERE mine.role=u.role AND mine.permission=rp.permission)) THEN RAISE EXCEPTION 'Kendi yetki düzeyini aşan bir göreve hesap davet edemezsin.'; END IF;
    SELECT id INTO unit_id FROM public.org_units WHERE name=left(payload->>'unit',100)
      AND (CASE payload->>'role' WHEN 'province_president' THEN kind='province' WHEN 'commission_president' THEN kind='commission' WHEN 'general_president' THEN kind='general' ELSE kind IN ('general','province','commission') END)
      ORDER BY CASE kind WHEN 'general' THEN 0 WHEN 'province' THEN 1 ELSE 2 END LIMIT 1;
    IF unit_id IS NULL THEN RAISE EXCEPTION 'Görev birimi bulunamadı.'; END IF;
    IF NOT public.uniak_is_root(uid) AND u.role IN ('province_president','commission_president','team_member','read_only') AND unit_id<>u.org_unit_id THEN RAISE EXCEPTION 'Yalnızca kendi organizasyon birimine hesap davet edebilirsin.'; END IF;
    IF EXISTS(SELECT 1 FROM public.users WHERE lower(username)=lower(payload->>'username') OR lower(email)=lower(payload->>'email')) THEN RAISE EXCEPTION 'Bu kullanıcı adı veya e-posta zaten kullanılıyor.'; END IF;
    IF payload->>'role' IN ('general_president','province_president','commission_president') AND EXISTS(SELECT 1 FROM public.users WHERE org_unit_id=unit_id AND role=payload->>'role' AND status<>'disabled') THEN RAISE EXCEPTION 'Bu görev alanında zaten bir başkan hesabı var.'; END IF;
    token:=encode(gen_random_bytes(32),'hex');
    INSERT INTO public.users(full_name,username,email,password_hash,role,org_unit_id,status,instagram,x_profile,linkedin,phone)
    VALUES(left(payload->>'name',100),left(payload->>'username',40),lower(payload->>'email'),'',payload->>'role',unit_id,'invited',left(COALESCE(payload->>'instagram',''),500),left(COALESCE(payload->>'x',''),500),left(COALESCE(payload->>'linkedin',''),500),CASE WHEN public.uniak_has_permission('contacts.manage') THEN left(COALESCE(payload->>'phone',''),32) ELSE '' END)
    RETURNING id INTO target_id;
    INSERT INTO public.invite_tokens(token_hash,user_id,expires_at) VALUES(encode(digest(token,'sha256'),'hex'),target_id,extract(epoch FROM now())::bigint+604800);
    IF payload->>'role' IN ('general_president','province_president','commission_president') THEN UPDATE public.org_units SET leader_user_id=target_id WHERE id=unit_id; END IF;
    INSERT INTO public.audit_log(actor_id,action,entity_type,entity_id) VALUES(uid,'create_invite','user',target_id::text);
    RETURN jsonb_build_object('id',target_id,'inviteToken',token,'inviteUrl','/giris.html?invite='||token,'expiresInDays',7);
  END IF;

  -- Self-service profile update deliberately excludes role, status, permissions and org_unit_id.
  IF p_method='PATCH' AND path='/profile' THEN
    IF length(COALESCE(payload->>'name',u.full_name)) NOT BETWEEN 1 AND 100 THEN RAISE EXCEPTION 'Ad soyad zorunludur.'; END IF;
    IF COALESCE(payload->>'phone','')<>'' AND payload->>'phone' !~ '^[0-9+() .-]{7,32}$' THEN RAISE EXCEPTION 'Telefon numarasını kontrol et.'; END IF;
    IF COALESCE(payload->>'instagram','')<>'' AND payload->>'instagram' !~* '^https://(www\.)?instagram\.com/[^[:space:]]+$' THEN RAISE EXCEPTION 'Geçerli Instagram profil bağlantısı gir.'; END IF;
    IF COALESCE(payload->>'x','')<>'' AND payload->>'x' !~* '^https://(www\.)?(x\.com|twitter\.com)/[^[:space:]]+$' THEN RAISE EXCEPTION 'Geçerli X profil bağlantısı gir.'; END IF;
    IF COALESCE(payload->>'linkedin','')<>'' AND payload->>'linkedin' !~* '^https://(www\.)?linkedin\.com/[^[:space:]]+$' THEN RAISE EXCEPTION 'Geçerli LinkedIn profil bağlantısı gir.'; END IF;
    UPDATE public.users SET full_name=left(COALESCE(payload->>'name',u.full_name),100),phone=left(COALESCE(payload->>'phone',''),32),instagram=left(COALESCE(payload->>'instagram',''),500),x_profile=left(COALESCE(payload->>'x',''),500),linkedin=left(COALESCE(payload->>'linkedin',''),500),updated_at=now() WHERE id=uid;
    INSERT INTO public.audit_log(actor_id,action,entity_type,entity_id) VALUES(uid,'update','profile',uid::text);
    SELECT * INTO u FROM public.users WHERE id=uid;
    RETURN jsonb_build_object('ok',true,'user',jsonb_build_object('id',u.id,'name',u.full_name,'username',u.username,'email',u.email,'role',u.role,'unit',COALESCE((SELECT name FROM public.org_units WHERE id=u.org_unit_id),'Genel Merkez'),'unitKind',(SELECT kind FROM public.org_units WHERE id=u.org_unit_id),'instagram',u.instagram,'x',u.x_profile,'linkedin',u.linkedin,'phone',u.phone,'isRootAdmin',public.uniak_is_root(uid)));
  END IF;

  IF p_method='PATCH' AND path LIKE '/users/%' THEN
    IF NOT public.uniak_has_permission('users.manage') THEN RAISE EXCEPTION 'Hesap düzenleme yetkin yok.'; END IF;
    target_id:=split_part(path,'/',3)::bigint;
    SELECT * INTO item FROM public.users WHERE id=target_id FOR UPDATE;
    IF NOT FOUND OR (NOT public.uniak_is_root(uid) AND u.role IN ('province_president','commission_president','team_member','read_only') AND item.org_unit_id<>u.org_unit_id) THEN RAISE EXCEPTION 'Hesap bulunamadı.'; END IF;
    IF public.uniak_is_root(target_id) OR item.role='system_admin' THEN RAISE EXCEPTION 'Sistem yöneticisi hesabı değiştirilemez.'; END IF;
    IF item.role='general_president' AND NOT public.uniak_is_root(uid) THEN RAISE EXCEPTION 'Genel Başkan hesabını yalnızca sistem yöneticisi yönetebilir.'; END IF;
    IF payload->>'role' NOT IN ('general_president','province_president','commission_president','team_member','read_only','support_agent') OR payload->>'status' NOT IN ('active','invited','disabled') THEN RAISE EXCEPTION 'Görev veya hesap durumu geçersiz.'; END IF;
    IF target_id=uid AND (payload->>'role' IS DISTINCT FROM item.role OR payload->>'status'<>'active') THEN RAISE EXCEPTION 'Kendi rolünü veya hesap durumunu değiştiremezsin.'; END IF;
    IF payload->>'role'='general_president' AND NOT public.uniak_is_root(uid) THEN RAISE EXCEPTION 'Genel Başkan görevini yalnızca sistem yöneticisi atayabilir.'; END IF;
    IF NOT public.uniak_is_root(uid) AND EXISTS(SELECT 1 FROM public.role_permissions rp WHERE rp.role=payload->>'role' AND NOT EXISTS(SELECT 1 FROM public.role_permissions mine WHERE mine.role=u.role AND mine.permission=rp.permission)) THEN RAISE EXCEPTION 'Kendi yetki düzeyini aşan göreve hesap atayamazsın.'; END IF;
    SELECT id INTO unit_id FROM public.org_units WHERE name=left(payload->>'unit',100)
      AND (CASE payload->>'role' WHEN 'province_president' THEN kind='province' WHEN 'commission_president' THEN kind='commission' WHEN 'general_president' THEN kind='general' ELSE kind IN ('general','province','commission') END) LIMIT 1;
    IF unit_id IS NULL THEN RAISE EXCEPTION 'Görev birimi bu görev türüyle eşleşmiyor.'; END IF;
    IF NOT public.uniak_is_root(uid) AND u.role IN ('province_president','commission_president','team_member','read_only') AND unit_id<>u.org_unit_id THEN RAISE EXCEPTION 'Yalnızca kendi organizasyon birimin içindeki hesapları yönetebilirsin.'; END IF;
    IF payload->>'role' IN ('general_president','province_president','commission_president') AND EXISTS(SELECT 1 FROM public.users WHERE org_unit_id=unit_id AND role=payload->>'role' AND status<>'disabled' AND id<>target_id) THEN RAISE EXCEPTION 'Bu görev alanında zaten bir başkan hesabı var.'; END IF;
    IF EXISTS(SELECT 1 FROM public.users WHERE id<>target_id AND lower(username)=lower(payload->>'username')) THEN RAISE EXCEPTION 'Kullanıcı adı zaten kullanılıyor.'; END IF;
    IF EXISTS(SELECT 1 FROM public.users WHERE id<>target_id AND lower(email)=lower(payload->>'email')) THEN RAISE EXCEPTION 'E-posta zaten kullanılıyor.'; END IF;
    UPDATE public.users SET full_name=left(payload->>'name',100),username=left(payload->>'username',40),email=lower(payload->>'email'),role=payload->>'role',org_unit_id=unit_id,status=payload->>'status',
      instagram=left(COALESCE(payload->>'instagram',''),500),x_profile=left(COALESCE(payload->>'x',''),500),linkedin=left(COALESCE(payload->>'linkedin',''),500),
      phone=CASE WHEN public.uniak_has_permission('contacts.manage') THEN left(COALESCE(payload->>'phone',''),32) ELSE phone END,updated_at=now() WHERE id=target_id;
    IF payload->>'status' IN ('disabled','invited') THEN DELETE FROM public.sessions WHERE user_id=target_id; END IF;
    token:=NULL;
    IF payload->>'status'='invited' THEN
      UPDATE public.invite_tokens SET used_at=extract(epoch FROM now())::bigint WHERE user_id=target_id AND used_at IS NULL;
      token:=encode(gen_random_bytes(32),'hex');
      INSERT INTO public.invite_tokens(token_hash,user_id,expires_at) VALUES(encode(digest(token,'sha256'),'hex'),target_id,extract(epoch FROM now())::bigint+604800);
    END IF;
    INSERT INTO public.audit_log(actor_id,action,entity_type,entity_id) VALUES(uid,'update','user',target_id::text);
    RETURN jsonb_build_object('ok',true,'inviteUrl',CASE WHEN token IS NULL THEN NULL ELSE '/giris.html?invite='||token END);
  END IF;

  IF p_method='GET' AND path LIKE '/users/%' THEN
    IF NOT public.uniak_has_permission('users.view') THEN RAISE EXCEPTION 'Hesapları görüntüleme yetkin yok.'; END IF;
    SELECT x.*,o.name AS unit_name INTO item FROM public.users x LEFT JOIN public.org_units o ON o.id=x.org_unit_id WHERE x.id=split_part(path,'/',3)::bigint;
    IF NOT FOUND OR (NOT public.uniak_is_root(uid) AND u.role IN ('province_president','commission_president','team_member','read_only') AND item.org_unit_id<>u.org_unit_id AND item.id<>uid) THEN RAISE EXCEPTION 'Hesap bulunamadı.'; END IF;
    RETURN jsonb_build_object('user',jsonb_build_object('id',item.id,'full_name',item.full_name,'username',item.username,'email',item.email,'role',item.role,'status',item.status,'instagram',item.instagram,'x_profile',item.x_profile,'linkedin',item.linkedin,'unit',item.unit_name) || CASE WHEN public.uniak_has_permission('contacts.view') THEN jsonb_build_object('phone',item.phone) ELSE '{}'::jsonb END);
  END IF;

  IF p_method='GET' AND path='/access-requests' THEN
    IF NOT public.uniak_is_root(uid) THEN RAISE EXCEPTION 'Başvuruları yalnızca sistem yöneticisi inceleyebilir.'; END IF;
    RETURN jsonb_build_object('requests',COALESCE((SELECT jsonb_agg(to_jsonb(r) ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END,created_at DESC) FROM (SELECT id,full_name,username,email,phone,role,unit_name,message,status,review_note,created_at,reviewed_at,user_id FROM public.account_requests LIMIT 200) r),'[]'::jsonb));
  END IF;

  IF p_method='GET' AND path='/contacts' THEN
    IF NOT public.uniak_has_permission('contacts.view') THEN RAISE EXCEPTION 'Telefon rehberini görüntüleme yetkin yok.'; END IF;
    RETURN jsonb_build_object('contacts',COALESCE((SELECT jsonb_agg(jsonb_build_object('id',u.id,'full_name',u.full_name,'username',u.username,'role',u.role,'phone',u.phone,'unit',o.name) ORDER BY o.name,u.full_name) FROM public.users u LEFT JOIN public.org_units o ON o.id=u.org_unit_id WHERE u.status='active' AND u.role IN ('system_admin','general_president','province_president','commission_president')),'[]'::jsonb));
  END IF;

  IF p_method='GET' AND path='/bootstrap' THEN
    RETURN public.uniak_bootstrap(uid);
  END IF;

  IF p_method='GET' AND path='/province-collaborations' THEN
    RETURN jsonb_build_object('items',public.uniak_collaborations(uid));
  END IF;

  IF p_method='GET' AND path='/support/tickets' THEN
    RETURN jsonb_build_object('tickets',public.uniak_tickets(uid));
  END IF;

  IF p_method='POST' AND path='/logout' THEN RETURN jsonb_build_object('ok',true); END IF;
  IF p_method='POST' AND path='/events' THEN
    IF NOT public.uniak_has_permission('events.create') THEN RAISE EXCEPTION 'Etkinlik oluşturma yetkin yok.'; END IF;
    event_id:=encode(gen_random_bytes(18),'hex');
    INSERT INTO public.events(id,title,category,starts_at,venue,audience,description,capacity,organizer,organizer_unit_id,created_by)
    VALUES(event_id,left(payload->>'title',160),left(payload->>'category',60),payload->>'date',left(payload->>'venue',180),left(payload->>'audience',120),left(COALESCE(payload->>'description',''),3000),nullif(payload->>'capacity','')::bigint,COALESCE(payload->>'organizer',''),u.org_unit_id,uid);
    RETURN jsonb_build_object('id',event_id,'status','published');
  END IF;
  IF p_method='POST' AND path='/announcements' THEN
    IF NOT public.uniak_has_permission('announcements.create') THEN RAISE EXCEPTION 'Duyuru paylaşma yetkin yok.'; END IF;
    INSERT INTO public.announcements(id,title,category,body,audience,pinned,created_by)
    VALUES(encode(gen_random_bytes(18),'hex'),left(payload->>'title',160),left(payload->>'category',60),left(payload->>'body',6000),left(payload->>'audience',120),COALESCE((payload->>'pinned')::boolean,false),uid);
    RETURN jsonb_build_object('ok',true);
  END IF;
  IF p_method='POST' AND path='/activities' THEN
    IF NOT public.uniak_has_permission('activities.submit') THEN RAISE EXCEPTION 'Etkinlik bildirimi gönderme yetkin yok.'; END IF;
    SELECT id INTO unit_id FROM public.org_units WHERE kind='province' AND (id=u.org_unit_id OR name=payload->>'province') LIMIT 1;
    IF unit_id IS NULL THEN RAISE EXCEPTION 'İl birimi bulunamadı.'; END IF;
    INSERT INTO public.activities(id,province_unit_id,title,evidence_url,instagram_link,x_link,occurred_on,venue,description,submitted_by,assigned_commission_id)
    VALUES(encode(gen_random_bytes(18),'hex'),unit_id,left(payload->>'type',160),COALESCE(payload->>'instagram_link',''),COALESCE(payload->>'instagram_link',''),COALESCE(payload->>'x_link',''),payload->>'event_date',left(payload->>'venue',180),left(payload->>'description',2000),uid,(SELECT id FROM public.org_units WHERE kind='commission' AND id=(SELECT value::bigint FROM public.system_settings WHERE key='event_review_commission_id')));
    RETURN jsonb_build_object('status','pending');
  END IF;

  IF p_method='POST' AND path LIKE '/events/%/rsvp' THEN
    event_id:=split_part(path,'/',3);
    IF NOT EXISTS(SELECT 1 FROM public.events WHERE id=event_id AND status='published') THEN RAISE EXCEPTION 'Yayınlanmış etkinlik bulunamadı.'; END IF;
    IF payload->>'response' NOT IN ('yes','no') THEN RAISE EXCEPTION 'Katılım yanıtı geçersiz.'; END IF;
    INSERT INTO public.event_responses(event_id,user_id,response) VALUES(event_id,uid,payload->>'response')
      ON CONFLICT(event_id,user_id) DO UPDATE SET response=EXCLUDED.response,updated_at=now();
    RETURN jsonb_build_object('ok',true);
  END IF;

  IF p_method='PUT' AND path LIKE '/events/%' THEN
    event_id:=split_part(path,'/',3);
    IF NOT EXISTS(SELECT 1 FROM public.events WHERE id=event_id AND (created_by=uid OR public.uniak_has_permission('events.manage'))) THEN RAISE EXCEPTION 'Etkinliği düzenleme yetkin yok.'; END IF;
    UPDATE public.events SET title=left(payload->>'title',160),starts_at=payload->>'date',venue=left(payload->>'venue',180),description=left(COALESCE(payload->>'description',''),3000),updated_at=now() WHERE id=event_id;
    RETURN jsonb_build_object('ok',true);
  END IF;

  IF p_method='POST' AND path='/activities/review' THEN
    IF NOT public.uniak_has_permission('activities.review') THEN RAISE EXCEPTION 'Faaliyet inceleme yetkin yok.'; END IF;
    status_value:=payload->>'status';
    IF status_value NOT IN ('approved','rejected') THEN RAISE EXCEPTION 'İnceleme kararı geçersiz.'; END IF;
    IF NOT EXISTS(SELECT 1 FROM public.activities WHERE id=payload->>'id' AND status='pending') THEN RAISE EXCEPTION 'Bekleyen etkinlik başvurusu bulunamadı.'; END IF;
    UPDATE public.activities SET status=status_value,points_approved=CASE WHEN status_value='approved' THEN COALESCE((payload->>'points')::bigint,0) ELSE 0 END,reviewed_by=uid,review_note=left(COALESCE(payload->>'note',''),1000),reviewed_at=now() WHERE id=payload->>'id';
    INSERT INTO public.activity_reviews(activity_id,reviewer_id,decision,points_awarded,note) VALUES(payload->>'id',uid,status_value,CASE WHEN status_value='approved' THEN COALESCE((payload->>'points')::bigint,0) ELSE 0 END,left(COALESCE(payload->>'note',''),1000));
    RETURN jsonb_build_object('ok',true);
  END IF;

  IF p_method='POST' AND path='/notifications/read-all' THEN
    UPDATE public.notifications SET is_read=true WHERE user_id=uid;
    RETURN jsonb_build_object('ok',true);
  END IF;
  IF p_method='POST' AND path LIKE '/notifications/%/read' THEN
    UPDATE public.notifications SET is_read=true WHERE id=split_part(path,'/',3) AND user_id=uid;
    RETURN jsonb_build_object('ok',true);
  END IF;

  IF p_method='POST' AND path='/support/tickets' THEN
    event_id:=encode(gen_random_bytes(18),'hex');
    INSERT INTO public.support_tickets(id,user_id,subject,category,priority) VALUES(event_id,uid,left(payload->>'subject',160),left(payload->>'category',60),COALESCE(payload->>'priority','normal'));
    INSERT INTO public.support_messages(ticket_id,sender_id,message) VALUES(event_id,uid,left(payload->>'message',5000));
    RETURN jsonb_build_object('id',event_id,'status','open');
  END IF;
  IF p_method='POST' AND path LIKE '/support/tickets/%/messages' THEN
    event_id:=split_part(path,'/',3);
    SELECT user_id INTO target_id FROM public.support_tickets WHERE id=event_id;
    IF target_id IS NULL OR (target_id<>uid AND NOT public.uniak_has_permission('support.manage')) THEN RAISE EXCEPTION 'Bu destek kaydına erişim yetkin yok.'; END IF;
    INSERT INTO public.support_messages(ticket_id,sender_id,message) VALUES(event_id,uid,left(payload->>'message',5000));
    UPDATE public.support_tickets SET status=CASE WHEN public.uniak_has_permission('support.manage') THEN 'in_progress' ELSE 'open' END,updated_at=now() WHERE id=event_id;
    RETURN jsonb_build_object('ok',true);
  END IF;
  IF p_method='PATCH' AND path LIKE '/support/tickets/%' THEN
    IF NOT public.uniak_has_permission('support.manage') THEN RAISE EXCEPTION 'Destek kayıtlarını yönetme yetkin yok.'; END IF;
    IF payload->>'status' NOT IN ('open','in_progress','answered','closed') THEN RAISE EXCEPTION 'Destek durumu geçersiz.'; END IF;
    UPDATE public.support_tickets SET status=payload->>'status',updated_at=now() WHERE id=split_part(path,'/',3);
    RETURN jsonb_build_object('ok',true);
  END IF;

  IF p_method='POST' AND path='/province-collaborations' THEN
    IF NOT public.uniak_has_permission('collaborations.create') THEN RAISE EXCEPTION 'İş birliği çağrısı oluşturma yetkin yok.'; END IF;
    IF (SELECT kind FROM public.org_units WHERE id=u.org_unit_id)<>'province' THEN RAISE EXCEPTION 'Yalnızca il teşkilatları çağrı açabilir.'; END IF;
    INSERT INTO public.province_collaborations(id,province_unit_id,created_by,title,category,description)
    VALUES(encode(gen_random_bytes(18),'hex'),u.org_unit_id,uid,left(payload->>'title',160),left(payload->>'category',60),left(payload->>'description',1200));
    RETURN jsonb_build_object('ok',true);
  END IF;
  IF p_method='POST' AND path LIKE '/province-collaborations/%/replies' THEN
    IF (SELECT kind FROM public.org_units WHERE id=u.org_unit_id)<>'province' THEN RAISE EXCEPTION 'Bu işleme yalnızca il teşkilatı erişebilir.'; END IF;
    event_id:=split_part(path,'/',3);
    IF NOT EXISTS(SELECT 1 FROM public.province_collaborations WHERE id=event_id AND status='open') THEN RAISE EXCEPTION 'Bu iş birliği çağrısı kapalı.'; END IF;
    INSERT INTO public.province_collaboration_replies(id,collaboration_id,province_unit_id,created_by,message)
    VALUES(encode(gen_random_bytes(18),'hex'),event_id,u.org_unit_id,uid,left(payload->>'message',800))
    ON CONFLICT(collaboration_id,province_unit_id) DO UPDATE SET message=EXCLUDED.message,created_by=EXCLUDED.created_by,created_at=now();
    RETURN jsonb_build_object('ok',true);
  END IF;
  IF p_method='PATCH' AND path LIKE '/province-collaborations/%' THEN
    IF NOT public.uniak_has_permission('collaborations.manage') THEN RAISE EXCEPTION 'İş birliği yönetme yetkin yok.'; END IF;
    IF payload->>'status' NOT IN ('open','closed') THEN RAISE EXCEPTION 'İş birliği durumu geçersiz.'; END IF;
    UPDATE public.province_collaborations SET status=payload->>'status' WHERE id=split_part(path,'/',3) AND (created_by=uid OR public.uniak_is_root(uid));
    RETURN jsonb_build_object('ok',true);
  END IF;

  RAISE EXCEPTION 'Henüz taşınmamış işlem: % %',p_method,path;
END $$;

CREATE OR REPLACE FUNCTION public.uniak_bootstrap(p_uid bigint)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=public,auth AS $$
DECLARE u public.users%ROWTYPE; uname text; urole text; permissions jsonb;
BEGIN
  SELECT * INTO u FROM public.users WHERE id=p_uid AND status='active';
  IF u.id IS NULL THEN RAISE EXCEPTION 'Oturum geçersiz.'; END IF;
  SELECT name,kind INTO uname,urole FROM public.org_units WHERE id=u.org_unit_id;
  SELECT COALESCE(jsonb_agg(permission ORDER BY permission),'[]'::jsonb) INTO permissions FROM public.role_permissions WHERE role=u.role;
  RETURN jsonb_build_object(
    'user',jsonb_build_object('id',u.id,'name',u.full_name,'username',u.username,'email',u.email,'role',u.role,'unit',COALESCE(uname,'Genel Merkez'),'unitKind',urole,'instagram',u.instagram,'x',u.x_profile,'linkedin',u.linkedin,'phone',u.phone,'isRootAdmin',public.uniak_is_root(p_uid)),
    'permissions',permissions,
    'provinces',(SELECT COALESCE(jsonb_agg(jsonb_build_object('id',o.id,'name',o.name,'region',o.region,'unit_type',o.unit_type,'score',COALESCE(a.score,0),'weeklyScore',COALESCE(w.score,0),'monthlyScore',COALESCE(m.score,0)) ORDER BY o.name),'[]'::jsonb)
      FROM public.org_units o LEFT JOIN (SELECT province_unit_id,SUM(points_approved)::int score FROM public.activities WHERE status='approved' GROUP BY province_unit_id) a ON a.province_unit_id=o.id
      LEFT JOIN (SELECT province_unit_id,SUM(points_approved)::int score FROM public.activities WHERE status='approved' AND occurred_on BETWEEN to_char(date_trunc('week',current_date)::date,'YYYY-MM-DD') AND to_char(current_date,'YYYY-MM-DD') GROUP BY province_unit_id) w ON w.province_unit_id=o.id
      LEFT JOIN (SELECT province_unit_id,SUM(points_approved)::int score FROM public.activities WHERE status='approved' AND occurred_on BETWEEN to_char(date_trunc('month',current_date)::date,'YYYY-MM-DD') AND to_char(current_date,'YYYY-MM-DD') GROUP BY province_unit_id) m ON m.province_unit_id=o.id
      WHERE o.kind='province'),
    'commissions',(SELECT COALESCE(jsonb_agg(name ORDER BY name),'[]'::jsonb) FROM public.org_units WHERE kind='commission'),
    'members',(SELECT COALESCE(jsonb_agg(jsonb_build_object('id',x.id::text,'name',x.full_name,'role',CASE x.role WHEN 'system_admin' THEN 'Sistem Yöneticisi' WHEN 'general_president' THEN 'Genel Başkan' WHEN 'province_president' THEN 'İl Başkanı' WHEN 'commission_president' THEN 'Komisyon Başkanı' WHEN 'team_member' THEN 'Ekip Üyesi' WHEN 'read_only' THEN 'Salt Okunur' ELSE 'Destek Sorumlusu' END,'unit',COALESCE(x.unit_name,'Genel Merkez'),'accountStatus',CASE x.status WHEN 'active' THEN 'Hesap aktif' ELSE 'Davet bekliyor' END,'instagram',x.instagram,'x',x.x_profile,'linkedin',x.linkedin) || CASE WHEN public.uniak_has_permission('users.view') OR x.id=p_uid THEN jsonb_build_object('email',x.email) ELSE '{}'::jsonb END || CASE WHEN public.uniak_has_permission('contacts.view') OR x.id=p_uid THEN jsonb_build_object('phone',x.phone) ELSE '{}'::jsonb END ORDER BY x.unit_name,x.full_name),'[]'::jsonb)
      FROM (SELECT m.*,o.name unit_name FROM public.users m LEFT JOIN public.org_units o ON o.id=m.org_unit_id WHERE m.status IN ('active','invited') AND ((public.uniak_is_root(p_uid) OR (public.uniak_has_permission('users.view') AND u.role NOT IN ('province_president','commission_president','team_member','read_only'))) OR m.org_unit_id=u.org_unit_id OR m.id=p_uid)) x),
    'events',(SELECT COALESCE(jsonb_agg(jsonb_build_object('id',e.id,'title',e.title,'category',e.category,'date',e.starts_at,'venue',e.venue,'region',e.audience,'description',e.description,'capacity',COALESCE(e.capacity,0),'organizer',COALESCE(NULLIF(e.organizer,''),o.name,'ÜniAK'),'attendees',COALESCE(r.yes_count,0),'declines',COALESCE(r.no_count,0),'response',mine.response,'example',false,'status',e.status,'ownerId',e.created_by) ORDER BY e.starts_at),'[]'::jsonb)
      FROM public.events e LEFT JOIN public.org_units o ON o.id=e.organizer_unit_id
      LEFT JOIN (SELECT event_id,count(*) FILTER(WHERE response='yes') yes_count,count(*) FILTER(WHERE response='no') no_count FROM public.event_responses GROUP BY event_id) r ON r.event_id=e.id
      LEFT JOIN public.event_responses mine ON mine.event_id=e.id AND mine.user_id=p_uid
      WHERE e.status<>'cancelled' AND (public.uniak_has_permission('events.manage') OR e.audience IN ('Tüm iller','Tüm teşkilat','Genel Merkez') OR e.audience IN (uname,uname||' teşkilatı',uname||' Komisyonu') OR (e.audience='İl başkanları' AND u.role IN ('province_president','general_president')) OR (e.audience IN ('Komisyonlar','Komisyon başkanları') AND u.role='commission_president'))),
    'announcements',(SELECT COALESCE(jsonb_agg(jsonb_build_object('id',a.id,'title',a.title,'category',a.category,'body',a.body,'audience',a.audience,'pinned',a.pinned,'date',a.created_at,'author',author.full_name,'example',false) ORDER BY a.pinned DESC,a.created_at DESC),'[]'::jsonb)
      FROM public.announcements a LEFT JOIN public.users author ON author.id=a.created_by
      WHERE (public.uniak_has_permission('events.manage') OR a.audience IN ('Tüm iller','Tüm teşkilat','Genel Merkez') OR a.audience IN (uname,uname||' teşkilatı',uname||' Komisyonu') OR (a.audience='İl başkanları' AND u.role IN ('province_president','general_president')) OR (a.audience IN ('Komisyonlar','Komisyon başkanları') AND u.role='commission_president'))),
    'activities',(SELECT COALESCE(jsonb_agg(jsonb_build_object('id',a.id,'province',COALESCE(p.name,'Genel Merkez'),'type',a.title,'points',CASE WHEN a.status='approved' THEN a.points_approved ELSE NULL END,'status',CASE a.status WHEN 'pending' THEN 'İnceleniyor' WHEN 'approved' THEN 'Onaylandı' ELSE 'Reddedildi' END,'time',a.created_at,'reviewNote',a.review_note,'eventDate',a.occurred_on,'venue',a.venue,'description',a.description,'instagramLink',a.instagram_link,'xLink',a.x_link,'assignedCommission',COALESCE(c.name,'Etkinlik Birimi'),'submittedBy',a.submitted_by) ORDER BY a.created_at DESC),'[]'::jsonb)
      FROM (SELECT * FROM public.activities ORDER BY created_at DESC LIMIT 300) a LEFT JOIN public.org_units p ON p.id=a.province_unit_id LEFT JOIN public.org_units c ON c.id=a.assigned_commission_id
      WHERE public.uniak_has_permission('activities.review') OR a.submitted_by=p_uid),
    'notifications',(SELECT COALESCE(jsonb_agg(jsonb_build_object('id',id,'title',title,'body',body,'kind',kind,'target',target_id,'is_read',is_read,'read',is_read,'time',created_at) ORDER BY created_at DESC),'[]'::jsonb) FROM (SELECT * FROM public.notifications WHERE user_id=p_uid ORDER BY created_at DESC LIMIT 100) n),
    'supportOpenCount',(SELECT count(*) FROM public.support_tickets WHERE user_id=p_uid AND status IN ('open','in_progress')),
    'accessRequests',CASE WHEN public.uniak_is_root(p_uid) THEN COALESCE((SELECT jsonb_agg(to_jsonb(r) ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END,created_at DESC) FROM (SELECT id,full_name,username,email,phone,role,unit_name,message,status,review_note,created_at,reviewed_at,user_id FROM public.account_requests ORDER BY created_at DESC LIMIT 200) r),'[]'::jsonb) ELSE '[]'::jsonb END,
    'provinceCollaborations',public.uniak_collaborations(p_uid));
END $$;

CREATE OR REPLACE FUNCTION public.uniak_collaborations(p_uid bigint)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=public AS $$
 SELECT COALESCE(jsonb_agg(jsonb_build_object('id',c.id,'title',c.title,'category',c.category,'description',c.description,'status',c.status,'created_at',c.created_at,'created_by',c.created_by,'province_id',o.id,'province',o.name,'region',o.region,'author',u.full_name,
   'replies',COALESCE((SELECT jsonb_agg(jsonb_build_object('id',r.id,'message',r.message,'created_at',r.created_at,'province_unit_id',r.province_unit_id,'user_id',ru.id,'author',ru.full_name,'province',ro.name) ORDER BY r.created_at) FROM public.province_collaboration_replies r JOIN public.users ru ON ru.id=r.created_by JOIN public.org_units ro ON ro.id=r.province_unit_id WHERE r.collaboration_id=c.id),'[]'::jsonb),
   'myReply',(SELECT jsonb_build_object('id',r.id,'message',r.message,'created_at',r.created_at,'province_unit_id',r.province_unit_id,'user_id',ru.id,'author',ru.full_name,'province',ro.name) FROM public.province_collaboration_replies r JOIN public.users ru ON ru.id=r.created_by JOIN public.org_units ro ON ro.id=r.province_unit_id WHERE r.collaboration_id=c.id AND r.province_unit_id=(SELECT org_unit_id FROM public.users WHERE id=p_uid) LIMIT 1)) ORDER BY c.created_at DESC),'[]'::jsonb)
 FROM public.province_collaborations c JOIN public.org_units o ON o.id=c.province_unit_id JOIN public.users u ON u.id=c.created_by
 WHERE c.status='open' OR c.created_by=p_uid
$$;

CREATE OR REPLACE FUNCTION public.uniak_tickets(p_uid bigint)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=public AS $$
 SELECT COALESCE(jsonb_agg(to_jsonb(t) || jsonb_build_object('messages',COALESCE((SELECT jsonb_agg(jsonb_build_object('id',m.id,'sender_id',m.sender_id,'message',m.message,'created_at',m.created_at,'sender',u.full_name) ORDER BY m.id) FROM public.support_messages m JOIN public.users u ON u.id=m.sender_id WHERE m.ticket_id=t.id),'[]'::jsonb)) ORDER BY CASE t.status WHEN 'open' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END,t.updated_at DESC),'[]'::jsonb)
 FROM (SELECT st.*,u.full_name owner_name FROM public.support_tickets st JOIN public.users u ON u.id=st.user_id WHERE public.uniak_has_permission('support.manage') OR st.user_id=p_uid) t
$$;

REVOKE ALL ON FUNCTION public.uniak_current_user_id() FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.uniak_is_root(bigint) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.uniak_has_permission(text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.uniak_issue_setup_token() FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.uniak_auth_user_created() FROM PUBLIC,anon,authenticated;
-- These helpers accept a user id and must only be callable inside uniak_api.
REVOKE ALL ON FUNCTION public.uniak_bootstrap(bigint) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.uniak_collaborations(bigint) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.uniak_tickets(bigint) FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.uniak_setup_status() TO anon,authenticated;
GRANT EXECUTE ON FUNCTION public.uniak_login_email(text) TO anon,authenticated;
GRANT EXECUTE ON FUNCTION public.uniak_invite_details(text) TO anon,authenticated;
GRANT EXECUTE ON FUNCTION public.uniak_api(text,text,jsonb) TO anon,authenticated;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon,authenticated;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM anon,authenticated;
