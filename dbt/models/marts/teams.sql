-- Shaped like one record of teams.json (schemas/team.schema.json).
-- Plus the clubs CBF names in its own competitions that are not in data/teams.yml (ADR-005). They
-- have no colours of their own: a neutral shirt, until someone adds them to the catalogue.
with new_clubs as (
    select
        side.team_id,
        min(side.team_name) as team_name,
        min(side.state) as state,
        {{ name_key('min(side.team_name)') }} as name_key
    from {{ ref('int_match_sides') }} as side
    inner join {{ ref('int_matches') }} as m
        on side.match_id = m.match_id
    -- Only clubs with a match from yesterday on: not every club of an edition already played.
    where side.resolution = 'new'
        and m.kickoff_local_date >= cast('{{ var("today") }}' as date) - 1
    group by side.team_id
),

named as (
    -- A club that shares its name with one of the catalogue says where it is from.
    select
        n.team_id,
        case
            when exists (select 1 from {{ ref('int_team_name_keys') }} as k where k.name_key = n.name_key)
                then n.team_name || ' (' || n.state || ')'
            else n.team_name
        end as name
    from new_clubs as n
)

select
    team_id as id,
    name,
    short_name,
    aliases,
    country,
    {'primary': color_primary, 'secondary': color_secondary} as colors,
    kind,
    {'primary': shirt_primary, 'secondary': shirt_secondary} as shirt
from {{ ref('stg_teams') }}
union all
select
    team_id as id,
    name,
    name as short_name,
    cast([] as varchar[]) as aliases,
    'BR' as country,
    {'primary': '#6B7280', 'secondary': '#FFFFFF'} as colors,
    'club' as kind,
    {'primary': '#6B7280', 'secondary': '#FFFFFF'} as shirt
from named
order by id
