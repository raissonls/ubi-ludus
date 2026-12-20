-- A broadcaster CBF names that we cannot read: the match shows the others only. Add the word to
-- the list in int_provider_broadcasts.sql.
{{ config(severity='warn') }}

select provider_word, count(*) as match_count
from {{ ref('int_provider_broadcasts') }}
where broadcaster_id is null
group by provider_word
