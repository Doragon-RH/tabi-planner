-- Review-only schema draft. Exercise in a fresh disposable local database; not a migration.
create extension if not exists postgis with schema extensions;

create role tabi_catalog_reader nologin noinherit nosuperuser nobypassrls;
create role tabi_catalog_importer nologin noinherit nosuperuser nobypassrls;
create schema tabi_catalog;
revoke all on schema tabi_catalog from public, anon, authenticated, service_role;
grant usage on schema tabi_catalog, extensions to tabi_catalog_reader, tabi_catalog_importer;

create table tabi_catalog.snapshots (
    digest text primary key check (digest ~ '^[0-9a-f]{64}$'),
    source text not null check (source in ('osm', 'overture')),
    dataset_version text not null check (length(dataset_version) between 1 and 100),
    license text not null check (length(license) between 1 and 200),
    record_count integer not null check (record_count between 1 and 20000),
    synthetic boolean not null,
    unique (digest, source, dataset_version, license)
);

create table tabi_catalog.places (
    digest text not null,
    catalog_id text not null,
    source text not null,
    dataset_version text not null,
    license text not null,
    record jsonb not null,
    name_norm text not null,
    region_norm text not null,
    category text not null check (category in (
        'museum', 'park', 'restaurant', 'shopping', 'sightseeing', 'other'
    )),
    lodging boolean not null,
    point extensions.geography(point, 4326) not null,
    primary key (digest, catalog_id),
    foreign key (digest, source, dataset_version, license)
        references tabi_catalog.snapshots (digest, source, dataset_version, license),
    check (jsonb_typeof(record) = 'object'),
    check (record->>'source' is not null and record->>'source' = source),
    check (record->>'source_id' is not null and catalog_id = source || ':' || (record->>'source_id')),
    check (record->>'dataset_version' is not null and record->>'dataset_version' = dataset_version),
    check (record->>'license' is not null and record->>'license' = license),
    check (record->>'category' is not null and record->>'category' = category),
    check (record->>'is_lodging' is not null and (record->>'is_lodging')::boolean = lodging),
    check (record->>'latitude' is not null and
        extensions.st_y(point::extensions.geometry) = (record->>'latitude')::double precision),
    check (record->>'longitude' is not null and
        extensions.st_x(point::extensions.geometry) = (record->>'longitude')::double precision)
);

create index places_scope_idx on tabi_catalog.places (digest, lodging, category, catalog_id);
create index places_geography_idx on tabi_catalog.places using gist (point);
alter table tabi_catalog.snapshots enable row level security;
alter table tabi_catalog.places enable row level security;
revoke all on all tables in schema tabi_catalog from public, anon, authenticated, service_role;
grant select on all tables in schema tabi_catalog to tabi_catalog_reader, tabi_catalog_importer;
grant insert on all tables in schema tabi_catalog to tabi_catalog_importer;

create policy snapshot_read on tabi_catalog.snapshots for select
    to tabi_catalog_reader, tabi_catalog_importer using (true);
create policy snapshot_insert on tabi_catalog.snapshots for insert
    to tabi_catalog_importer with check (true);
create policy place_read on tabi_catalog.places for select
    to tabi_catalog_reader, tabi_catalog_importer using (true);
create policy place_insert on tabi_catalog.places for insert
    to tabi_catalog_importer with check (true);
