-- One row per team slot of a match, with the team it resolves to.
--   undecided : the provider has no team yet (for example a final between two semi-final winners)
--   mapped    : exactly one of our teams carries that name (and is from that state, when both say)
--   new       : no team of ours does, in a competition only CBF serves: the club is added by
--               itself, or a cup of 128 clubs would be a list to keep by hand (ADR-005)
--   unmapped  : no team of ours carries that name
--   ambiguous : more than one team does
with sides as (
    select
        match_id,
        'home' as side,
        competition_id,
        home_team_name as team_name,
        home_team_short_name as team_short_name,
        home_state as state
    from {{ ref('int_matches_normalised') }}
    union all
    select
        match_id,
        'away' as side,
        competition_id,
        away_team_name as team_name,
        away_team_short_name as team_short_name,
        away_state as state
    from {{ ref('int_matches_normalised') }}
),

keyed as (
    select
        *,
        {{ name_key('team_name') }} as full_key,
        {{ name_key('team_short_name') }} as short_key
    from sides
),

candidates as (
    select
        k.match_id,
        k.side,
        n.team_id
    from keyed as k
    inner join {{ ref('int_team_name_keys') }} as n
        on n.name_key in (k.full_key, k.short_key)
    inner join {{ ref('stg_teams') }} as t
        on n.team_id = t.team_id
    -- CBF says each club's state: the Fluminense of Piauí is not the one of Rio.
    where k.state is null or t.state is null or k.state = t.state
    group by k.match_id, k.side, n.team_id
),

resolved as (
    select
        match_id,
        side,
        count(*) as team_count,
        min(team_id) as team_id
    from candidates
    group by match_id, side
),

only_cbf as (
    select competition_id
    from (select competition_id, unnest(sources) as s from {{ ref('stg_competitions') }})
    group by competition_id
    having bool_and(s.provider = 'cbf')
),

judged as (
    select
        k.match_id,
        k.side,
        k.team_name,
        k.team_short_name,
        k.state,
        case
            when k.full_key is null and k.short_key is null then 'undecided'
            when r.team_count = 1 then 'mapped'
            when r.team_count > 1 then 'ambiguous'
            when o.competition_id is not null and k.state is not null then 'new'
            else 'unmapped'
        end as resolution,
        case when r.team_count = 1 then r.team_id end as catalogue_id
    from keyed as k
    left join resolved as r
        on k.match_id = r.match_id and k.side = r.side
    left join only_cbf as o
        on k.competition_id = o.competition_id
)

select
    match_id,
    side,
    team_name,
    team_short_name,
    state,
    resolution,
    case
        when resolution = 'new'
            then 'cbf-' || replace({{ name_key('team_name') }}, ' ', '-') || '-' || lower(state)
        else catalogue_id
    end as team_id
from judged
