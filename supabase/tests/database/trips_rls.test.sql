begin;
create extension if not exists pgtap with schema extensions;
select plan(13);

insert into auth.users (id, email) values
('11111111-1111-4111-8111-111111111111', 'rls-owner@example.test'),
('22222222-2222-4222-8222-222222222222', 'rls-other@example.test');

insert into public.trips (id, owner_id, draft) values
('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', '11111111-1111-4111-8111-111111111111', '{"title":"owner"}'),
('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', '22222222-2222-4222-8222-222222222222', '{"title":"other"}');

select has_extension('postgis');
select ok((select relrowsecurity from pg_class where oid = 'public.trips'::regclass), 'RLS enabled');

set local role authenticated;
set local request.jwt.claims = '{"sub":"11111111-1111-4111-8111-111111111111","role":"authenticated","is_anonymous":false}';
select results_eq(
    $$select draft->>'title' from public.trips order by id$$,
    array['owner'::text], 'owner sees only own trip'
);
select lives_ok(
    $$insert into public.trips (draft) values ('{"title":"new"}')$$,
    'owner can create a draft with server-assigned owner'
);
select results_eq(
    $$select owner_id from public.trips where draft->>'title' = 'new'$$,
    array['11111111-1111-4111-8111-111111111111'::uuid], 'owner defaults to auth.uid'
);
select throws_ok(
    $$insert into public.trips (owner_id, draft) values ('22222222-2222-4222-8222-222222222222', '{}')$$,
    '42501', null, 'cannot assign another owner'
);
select results_eq(
    $$update public.trips set draft = '{"title":"updated"}' where id='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa' and revision=1 returning revision$$,
    array[2::bigint], 'owner update increments revision'
);
select results_eq(
    $$update public.trips set draft = '{}' where id='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa' and revision=1 returning revision$$,
    array[]::bigint[], 'stale revision does not overwrite'
);
select results_eq(
    $$update public.trips set draft='{}' where id='bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb' returning id$$,
    array[]::uuid[], 'cannot update another trip'
);
select results_eq(
    $$delete from public.trips where id='bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb' returning id$$,
    array[]::uuid[], 'cannot delete another trip'
);
select results_eq(
    $$delete from public.trips where id='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa' and revision=2 returning id$$,
    array['aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'::uuid], 'owner can delete at matching revision'
);

set local request.jwt.claims = '{"sub":"11111111-1111-4111-8111-111111111111","role":"authenticated","is_anonymous":true}';
select results_eq(
    $$select count(*) from public.trips$$, array[0::bigint],
    'anonymous authenticated users cannot read trips'
);
set local role anon;
set local request.jwt.claims = '{"role":"anon"}';
select throws_ok(
    $$select * from public.trips$$, '42501', null, 'unauthenticated role cannot read trips'
);
reset role;
select * from finish();
rollback;
