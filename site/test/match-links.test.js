// Run with: node --test site/test/   (no dependencies)
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { channelLiveLinks, searchUrl } from '../js/match-links.js';

const query = (url) => new URL(url).searchParams.get('q');

test('the search is for both teams and the day in Brazil', () => {
  // 01:00 UTC on the 4th is still the 3rd in Brazil.
  const url = searchUrl('Palmeiras', 'São Paulo', '2026-11-04T01:00:00Z');
  assert.equal(new URL(url).origin, 'https://www.google.com');
  assert.equal(query(url), 'Palmeiras x São Paulo 03/11/2026');
});

test('a name cannot add to the address, only to what is searched', () => {
  const url = searchUrl('A&q=x#', 'B', '2026-11-04T12:00:00Z');
  assert.equal(query(url), 'A&q=x# x B 04/11/2026');
});

test('no search while a team is still to be decided', () => {
  assert.equal(searchUrl('Brasil', undefined, '2026-11-04T12:00:00Z'), null);
});

test('only a YouTube channel with a YouTube address gets a live link', () => {
  const broadcastersById = new Map([
    ['caze', { url: 'https://www.youtube.com/@CazeTV' }],
    ['cbf-tv', { url: null }],
    ['sbt', { url: 'https://www.sbt.com.br' }],
    ['odd', { url: 'javascript:alert(1)' }],
  ]);
  const badges = [
    { id: 'caze', name: 'CazéTV', kind: 'youtube' },
    { id: 'cbf-tv', name: 'CBF TV', kind: 'youtube' },
    { id: 'sbt', name: 'SBT', kind: 'free_tv' },
    { id: 'odd', name: 'Odd', kind: 'youtube' },
    { id: 'ghost', name: 'ghost', kind: null },
  ];
  assert.deepEqual(channelLiveLinks(badges, broadcastersById), [
    { id: 'caze', name: 'CazéTV', url: 'https://www.youtube.com/@CazeTV/streams' },
  ]);
});
