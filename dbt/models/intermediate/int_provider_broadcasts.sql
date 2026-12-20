-- The broadcasters a provider names for a match. Only CBF does (ADR-005), as words separated by
-- commas. Its row of a match may be the one published, or a second copy of a match another
-- provider also knows: the same teams in the same competition, less than a day apart.
-- A word that is not in the list below is reported by the unmapped_broadcasters test.
with names (provider_word, broadcaster_id) as (
    values
        ('globo', 'globo'),
        ('tv globo', 'globo'),
        ('sportv', 'sportv'),
        ('premiere', 'premiere'),
        ('ge tv', 'ge-tv'),
        ('geglobo', 'ge-tv'),
        ('amazon', 'prime-video'),
        ('amazon prime', 'prime-video'),
        ('espn', 'espn'),
        ('disney', 'disney-plus'),
        ('cbf tv', 'cbf-tv'),
        ('cbftv', 'cbf-tv'),
        ('record', 'record'),
        ('youtube caze tv', 'cazetv'),
        ('caze tv', 'cazetv'),
        ('sbt', 'sbt')
),

listed as (
    select
        match_id,
        competition_id,
        home_team_id,
        away_team_id,
        kickoff_utc,
        unnest(string_split(transmission, ',')) as word
    from {{ ref('int_matches') }}
    where transmission is not null and transmission <> ''
),

translated as (
    select
        l.*,
        trim(l.word) as provider_word,
        n.broadcaster_id
    from listed as l
    left join names as n
        on {{ name_key('l.word') }} = n.provider_word
)

select distinct
    m.match_id,
    t.broadcaster_id,
    t.provider_word
from {{ ref('int_matches_merged') }} as m
inner join translated as t
    on m.match_id = t.match_id
    or (
        m.competition_id = t.competition_id
        and m.home_team_id = t.home_team_id
        and m.away_team_id = t.away_team_id
        and abs(date_diff('second', m.kickoff_utc, t.kickoff_utc)) < 86400
    )
where t.provider_word <> ''
