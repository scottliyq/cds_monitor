create table if not exists public.cloud_cds_history (
    id bigint generated always as identity primary key,
    valuation_date date not null,
    fetched_at timestamptz not null,
    symbol text not null,
    company text not null,
    cloud_label text not null,
    lch_name text not null,
    lch_ticker text not null,
    tier text not null,
    doc_clause text not null,
    contractual_definitions text not null,
    fixed_rate_bps double precision not null check (fixed_rate_bps >= 0),
    maturity date not null,
    maturity_years double precision not null check (maturity_years > 0),
    settlement_price double precision not null check (settlement_price > 0),
    risk_free_rate double precision not null,
    risk_free_rate_status text not null,
    recovery_rate double precision not null check (recovery_rate >= 0 and recovery_rate < 1),
    implied_hazard_rate double precision not null check (implied_hazard_rate >= 0),
    implied_pd_to_maturity double precision not null check (
        implied_pd_to_maturity >= 0 and implied_pd_to_maturity <= 1
    ),
    implied_spread_bps double precision not null check (implied_spread_bps >= 0),
    cdx_ig_implied_spread_bps double precision not null check (cdx_ig_implied_spread_bps >= 0),
    source_url text not null,
    model_name text not null,
    unique (valuation_date, symbol)
);

create index if not exists cloud_cds_history_symbol_date_idx
    on public.cloud_cds_history (symbol, valuation_date desc);

create table if not exists public.cloud_stock_history (
    id bigint generated always as identity primary key,
    date date not null,
    symbol text not null,
    company text not null,
    close double precision not null check (close > 0),
    volume bigint not null check (volume >= 0),
    fetched_at timestamptz not null,
    source_url text not null,
    unique (date, symbol)
);

create index if not exists cloud_stock_history_symbol_date_idx
    on public.cloud_stock_history (symbol, date desc);

create table if not exists public.cloud_monitor_snapshots (
    snapshot_key text primary key,
    generated_at timestamptz not null,
    cds_valuation_date date not null,
    price_date date not null,
    payload jsonb not null,
    check (snapshot_key = 'latest')
);

alter table public.cloud_cds_history enable row level security;
alter table public.cloud_stock_history enable row level security;
alter table public.cloud_monitor_snapshots enable row level security;

grant usage on schema public to anon, authenticated, service_role;

revoke all on table public.cloud_cds_history from anon, authenticated;
revoke all on table public.cloud_stock_history from anon, authenticated;
revoke all on table public.cloud_monitor_snapshots from anon, authenticated;

grant select on table public.cloud_cds_history to anon, authenticated;
grant select on table public.cloud_stock_history to anon, authenticated;
grant select on table public.cloud_monitor_snapshots to anon, authenticated;

grant select, insert, update on table public.cloud_cds_history to service_role;
grant select, insert, update on table public.cloud_stock_history to service_role;
grant select, insert, update on table public.cloud_monitor_snapshots to service_role;
grant usage, select on sequence public.cloud_cds_history_id_seq to service_role;
grant usage, select on sequence public.cloud_stock_history_id_seq to service_role;

do $$
begin
    if not exists (
        select 1 from pg_policies
        where schemaname = 'public'
          and tablename = 'cloud_cds_history'
          and policyname = 'cloud_cds_history_public_read'
    ) then
        create policy cloud_cds_history_public_read
            on public.cloud_cds_history
            for select
            to anon, authenticated
            using (true);
    end if;

    if not exists (
        select 1 from pg_policies
        where schemaname = 'public'
          and tablename = 'cloud_stock_history'
          and policyname = 'cloud_stock_history_public_read'
    ) then
        create policy cloud_stock_history_public_read
            on public.cloud_stock_history
            for select
            to anon, authenticated
            using (true);
    end if;

    if not exists (
        select 1 from pg_policies
        where schemaname = 'public'
          and tablename = 'cloud_monitor_snapshots'
          and policyname = 'cloud_monitor_snapshots_public_read'
    ) then
        create policy cloud_monitor_snapshots_public_read
            on public.cloud_monitor_snapshots
            for select
            to anon, authenticated
            using (true);
    end if;
end
$$;
