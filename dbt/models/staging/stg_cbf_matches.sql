-- CBF's detailed tables in the internal shape (ADR-005). Only renaming, typing and translating
-- this provider's words happen here; matching teams and local dates come in the next layer.
-- A table is an object with one entry per phase, each with its list of matches.
with responses as (
    select
        competition_id,
        fetched_at,
        json_extract_string(params, '$.year') as season,
        payload
    from {{ source('raw', 'provider_responses') }}
    where provider = 'cbf'
      and resource = 'tabela-detalhada'
),

phases as (
    select
        competition_id,
        fetched_at,
        season,
        unnest(map_entries(cast(payload as map(varchar, json)))) as phase
    from responses
),

matches as (
    select
        competition_id,
        fetched_at,
        season,
        phase.key as phase_name,
        json_extract_string(phase.value, '$.tipo') as phase_type,
        unnest(from_json(phase.value -> 'jogos', '["json"]')) as m
    from phases
),

typed as (
    select
        competition_id,
        fetched_at,
        season,
        phase_type,
        {{ name_key('phase_name') }} as phase_key,
        json_extract_string(m, '$.ref_jogo') as provider_match_id,
        json_extract_string(m, '$.rodada') as matchday,
        trim(json_extract_string(m, '$.data')) as day,
        trim(json_extract_string(m, '$.hora')) as hour,
        trim(json_extract_string(m, '$.transmissao')) as transmission,
        trim(json_extract_string(m, '$.mandante.nome')) as home_name,
        trim(json_extract_string(m, '$.mandante.uf')) as home_state,
        trim(json_extract_string(m, '$.visitante.nome')) as away_name,
        trim(json_extract_string(m, '$.visitante.uf')) as away_state
    from matches
),

latest as (
    select *
    from typed
    qualify row_number() over (partition by provider_match_id order by fetched_at desc) = 1
),

dated as (
    -- A match with no day or no time yet waits until it has both: a made-up one would mislead.
    select
        *,
        timezone('America/Sao_Paulo', try_strptime(day || ' ' || hour, '%d/%m/%Y %H:%M')) as kickoff_utc
    from latest
),

named as (
    -- A side not decided yet has no name. Company suffixes ("SAF") are not part of a club's name,
    -- and neither is the dash CBF sometimes leaves at the end.
    select
        *,
        case
            when regexp_matches(lower(home_name), '^(a definir|vencedor|perdedor|classificado)') then null
            else nullif(trim(regexp_replace(
                regexp_replace(home_name, '(?i)\s+(ec\s+)?s\.?a\.?f\.?$', ''), '[\s-]+$', ''
            )), '')
        end as home_team_name,
        case
            when regexp_matches(lower(away_name), '^(a definir|vencedor|perdedor|classificado)') then null
            else nullif(trim(regexp_replace(
                regexp_replace(away_name, '(?i)\s+(ec\s+)?s\.?a\.?f\.?$', ''), '[\s-]+$', ''
            )), '')
        end as away_team_name
    from dated
)

select
    'cbf-' || provider_match_id as match_id,
    competition_id,
    season,
    -- A league's round is the matchday ("34"); a cup's is its phase ("fase-1", "final").
    case
        when phase_type <> 'eliminacao' then matchday
        when phase_key = 'oitavas de final' then 'last-16'
        when phase_key = 'quartas de final' then 'quarter-finals'
        when phase_key in ('semi finais', 'semifinais', 'semifinal') then 'semi-finals'
        when phase_key = 'final' then 'final'
        when regexp_matches(phase_key, '^[0-9]+a? fase$')
            then 'fase-' || regexp_extract(phase_key, '^([0-9]+)', 1)
        else replace(phase_key, ' ', '-')
    end as round,
    kickoff_utc,
    -- The table has no status. A match is over three hours after it starts; the site's own clock
    -- shows it live in between.
    case
        when kickoff_utc + interval 3 hour < cast('{{ var("run_at") }}' as timestamptz) then 'finished'
        else 'scheduled'
    end as status,
    cast(null as varchar) as provider_status,
    home_team_name,
    cast(null as varchar) as home_team_short_name,
    away_team_name,
    cast(null as varchar) as away_team_short_name,
    cast(null as timestamptz) as provider_updated_at,
    home_state,
    away_state,
    transmission
from named
where kickoff_utc is not null
