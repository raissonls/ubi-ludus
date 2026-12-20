// The match card (FR-24): the teams, the competition and round, the kickoff in Brazil's time, where
// to watch and how sure we are of it. What it says comes from match-model.js; this only draws it,
// with safe DOM calls (text is always text).
//
// A state is never told by colour alone: every one has a word ("Ao vivo", "Adiado"), and a
// broadcaster we are sure of has a tick next to it. FR-13: when nothing is known no broadcaster is
// named, only "Transmissão ainda não confirmada".

import { el, setAccent } from './dom.js';
import { formatDateTime } from './format.js';
import { shirtOf } from './onboarding-model.js';
import { createShirt } from './shirt.js';

/** Past this many badges the rest wait behind a "+N" button, so a card stays short. */
export const BADGES_SHOWN = 4;

const STATE_KEY = {
  live: 'card.states.live',
  finished: 'card.states.finished',
  postponed: 'card.states.postponed',
  cancelled: 'card.states.cancelled',
  rescheduled: 'card.states.rescheduled',
};
// What a screen reader adds after a broadcaster's name; short, because it repeats on every badge.
const BADGE_KEY = { confirmed: 'card.badge.confirmed', rule: 'card.badge.rule' };
// Whether the visitor can watch: on a badge for a screen reader, and as a line on the card.
const ACCESS_BADGE_KEY = { true: 'card.access.badgeYes', false: 'card.access.badgeNo' };
const ACCESS_LINE_KEY = { yes: 'card.access.yes', no: 'card.access.no' };
const CONFIDENCE_KEY = {
  confirmed: 'card.confidence.confirmed',
  rule: 'card.confidence.rule',
  unknown: 'card.confidence.unknown',
};

/** "Ao vivo", "Adiado" and so on, as a word (never colour alone), or null for a match to come. */
export function stateBadge(model, translator) {
  if (!STATE_KEY[model.state]) return null;
  const live = model.state === 'live';
  return el('span', { class: `state state--${model.state}` }, [
    live ? el('span', { class: 'live-dot', 'aria-hidden': 'true', text: '● ' }) : '',
    el('span', { text: translator.t(STATE_KEY[model.state]) }),
  ]);
}

export function roundText(round, translator) {
  if (!round) return null;
  if (round.kind === 'matchday') return translator.t('card.round', { number: round.number });
  const key = ['card.stages', round.slug].join('.');
  if (translator.has(key)) return translator.t(key);
  // A stage we have no word for yet: "last-8" reads as "Last 8" rather than not at all.
  const words = round.slug.replace(/-/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function team(side, translator) {
  // A shirt in the team's colours (never a crest); a team that is still to be decided has none.
  const name = side.name ?? translator.t('matches.tbd');
  if (!side.team) return [name];
  const shirt = createShirt(shirtOf(side.team), 24);
  shirt.classList.add('match-card__shirt');
  // One element for the shirt and the name, with the gap in CSS: no stray spaces in the text.
  return [el('span', { class: 'match-card__team' }, [shirt, name])];
}

/** One broadcaster, as a badge: a tick when we are sure, words for a screen reader. */
export function renderBadge(item, translator) {
  const sure = item.confidence === 'confirmed';
  // `accessible` is only there when the services are known. Yours: a solid outline; not yours: a
  // dashed one, and the words for a screen reader.
  const known = typeof item.accessible === 'boolean';
  const attributes = { class: `badge badge--${item.confidence}` };
  if (known) attributes['data-access'] = item.accessible ? 'yours' : 'other';
  return el('li', attributes, [
    sure ? el('span', { 'aria-hidden': 'true', text: '✓ ' }) : '',
    el('span', { text: item.name }),
    el('span', {
      class: 'visually-hidden',
      text: ` (${translator.t(BADGE_KEY[item.confidence])})`,
    }),
    known ? el('span', { class: 'visually-hidden', text: ` ${translator.t(ACCESS_BADGE_KEY[item.accessible])}` }) : '',
  ]);
}

/** Where to watch: the broadcasters, whether the visitor can, and how sure we are. */
export function renderWatch(model, translator, cardId) {
  if (model.confidence === 'unknown') {
    return el('p', { class: 'confidence confidence--unknown', text: translator.t(CONFIDENCE_KEY.unknown) });
  }
  const badges = model.badges.map((item) => renderBadge(item, translator));
  const list = el('ul', { class: 'badges', id: `${cardId}-badges`, 'aria-labelledby': `${cardId}-watch` }, badges);
  const children = [el('p', { class: 'match-card__label', id: `${cardId}-watch`, text: translator.t('card.watch') }), list];

  const hidden = badges.slice(BADGES_SHOWN);
  if (hidden.length > 0) {
    for (const item of hidden) item.hidden = true;
    const more = el('button', { type: 'button', class: 'badges__more', 'aria-expanded': 'false', 'aria-controls': list.id });
    const label = (open) => {
      more.textContent = open ? translator.t('card.less') : translator.t('card.more', { count: hidden.length });
      more.setAttribute('aria-label', open ? translator.t('card.lessLabel') : translator.plural('card.moreLabel', hidden.length));
    };
    label(false);
    more.addEventListener('click', () => {
      const open = more.getAttribute('aria-expanded') !== 'true';
      more.setAttribute('aria-expanded', String(open));
      for (const item of hidden) item.hidden = !open;
      label(open);
    });
    children.push(more);
  }
  if (ACCESS_LINE_KEY[model.access]) {
    children.push(
      el('p', {
        class: `match-card__access match-card__access--${model.access}`,
        text: translator.t(ACCESS_LINE_KEY[model.access]),
      }),
    );
  }
  children.push(el('p', { class: `confidence confidence--${model.confidence}`, text: translator.t(CONFIDENCE_KEY[model.confidence]) }));
  return el('div', { class: 'match-card__watch' }, children);
}

/** A link out of the site, with what a screen reader needs to tell it from the next card's. */
function actionLink(href, className, label, context) {
  return el('a', { class: className, href, rel: 'noopener noreferrer' }, [
    label,
    el('span', { class: 'visually-hidden', text: ` ${context}` }),
  ]);
}

/**
 * The row under a card: the channels' live streams and the calendar while there is still something
 * to watch, the search for the match in every state (that is where the score is), and the report.
 */
function renderActions(model, teams, { translator, reportHref, onCalendar }) {
  const actions = model.liveLinks.map((link) =>
    actionLink(
      link.url,
      'match-card__link match-card__link--live',
      translator.t('card.links.live', { name: link.name }),
      translator.t('card.links.forMatch', { teams }),
    ),
  );
  if (model.searchUrl) {
    const played = model.state === 'live' || model.state === 'finished';
    actions.push(
      actionLink(
        model.searchUrl,
        'match-card__link match-card__link--search',
        translator.t(played ? 'card.links.score' : 'card.links.search'),
        translator.t('card.links.forMatch', { teams }),
      ),
    );
  }
  if (!model.showBroadcasts) return actions;
  if (onCalendar) {
    const add = el('button', { type: 'button', class: 'match-card__calendar' }, [
      translator.t('calendar.add'),
      el('span', { class: 'visually-hidden', text: ` ${translator.t('calendar.addFor', { teams })}` }),
    ]);
    add.addEventListener('click', onCalendar);
    actions.push(add);
  }
  if (reportHref) {
    actions.push(
      actionLink(reportHref, 'match-card__report', translator.t('report.link'), translator.t('report.linkFor', { teams })),
    );
  }
  return actions;
}

/**
 * One card, as a list item.
 *
 * @param model     from describeMatch()
 * @param translator  from i18n.js
 * @param accentTeam a team whose colours become the card's accent bar (the followed team), or null
 * @param reportHref where "report a wrong broadcast" goes, or null for no link (see report.js)
 * @param onCalendar called when "add to calendar" is pressed, or null for no button (calendar.js)
 */
export function renderMatchCard(
  model,
  { translator, accentTeam = null, reportHref = null, onCalendar = null },
) {
  const cardId = `card-${model.id}`;
  const when = el('p', { class: 'match-card__when' }, [
    el('time', { datetime: model.kickoff, text: formatDateTime(model.kickoff) }),
  ]);
  const state = stateBadge(model, translator);
  if (state) when.append(state);

  const title = el('h3', { class: 'match-card__teams', id: `${cardId}-title` }, [
    ...team(model.home, translator),
    ` ${translator.t('card.versus')} `,
    ...team(model.away, translator),
  ]);
  const round = roundText(model.round, translator);
  const competition = el('p', {
    class: 'match-card__competition',
    text: round ? `${model.competition} · ${round}` : model.competition,
  });

  const attributes = {
    class: 'match-card',
    id: cardId,
    'data-state': model.state,
    'data-confidence': model.confidence,
    'data-kickoff': model.kickoff, // for live-clock.js, which keeps the card in step with the time
  };
  if (model.access) attributes['data-access'] = model.access;
  const card = el('li', attributes, [when, title, competition]);
  if (model.shortHorizon) {
    card.dataset.horizon = 'short';
    card.append(el('p', { class: 'match-card__horizon', text: translator.t('horizon.card') }));
  }
  if (model.showBroadcasts) card.append(renderWatch(model, translator, cardId));
  const teams = title.textContent.replace(/\s+/g, ' ').trim();
  const actions = renderActions(model, teams, { translator, reportHref, onCalendar });
  if (actions.length > 0) card.append(el('div', { class: 'match-card__actions' }, actions));
  if (accentTeam) setAccent(card, accentTeam);
  return card;
}
