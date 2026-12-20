// Where a match card sends the visitor (FR-35): a Google search for the match, which shows the
// score, and the live streams of each YouTube channel that may carry it. They are plain links: the
// site asks nobody for anything, and nothing is sent until the visitor clicks. No DOM here.

import { formatNumericDate } from './format.js';

const SEARCH = 'https://www.google.com/search';
const YOUTUBE = 'https://www.youtube.com/';

/**
 * A search for one match, or null while a team is still to be decided. It holds the two teams and
 * the day in Brazil, nothing about the visitor.
 */
export function searchUrl(home, away, kickoff) {
  if (!home || !away) return null;
  const query = `${home} x ${away} ${formatNumericDate(kickoff)}`;
  return `${SEARCH}?${new URLSearchParams({ q: query })}`;
}

/**
 * The "live" tab of every YouTube channel among the badges that we have an address for. The
 * channel's list, not one video: we do not know which stream is this match's.
 */
export function channelLiveLinks(badges, broadcastersById) {
  return badges.flatMap((badge) => {
    const url = broadcastersById.get(badge.id)?.url;
    if (badge.kind !== 'youtube' || !url?.startsWith(YOUTUBE)) return [];
    return [{ id: badge.id, name: badge.name, url: `${url.replace(/\/$/, '')}/streams` }];
  });
}
