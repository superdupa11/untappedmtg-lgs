"""What an event page shows ("Events" in the UI): the hero, the podium or what's on the tables, each
group's standings and rounds (round robin or Swiss), and the playoff bracket if there is one. macros/event.html renders it.

UntappedMTG LGS and UntappedMTG Central keep identical copies of this file, macros/event.html and
static/events.css (docs/lgs_parity.md). Each app reads its own tables into the plain dicts below,
with its own URLs and public names, and this turns them into the page. Pure: no database, no app
imports.

event:    name, status ('Draft', 'Live' or 'Complete'), startDate (a date or None), startTime
          (a time or None), formatName, hasTeams, bestOf, groupCount, playoffSize (0 for no playoff), pairing ('RoundRobin' or
          'Swiss'), roundCount (Swiss only; None until the event starts), capacity (the most
          entrants it takes; None or left out for no limit), rsvp (rsvp_summary()'s, or None or left
          out while the event takes no RSVPs)
entrants: key, name, entryOrder, groupNumber, seed, placement, dropped,
          players [{name, colors (a color code such as 'WU'), url or None}],
          standing {place, points, wins, draws, losses, played, margin, tied,
          opponentWinPct (Swiss only)} or None
matches:  key, stage ('Group' or 'Playoff'), groupNumber, roundNumber, bracketSlot,
          entrant1, entrant2 (entrant keys, or None until known), entrant1Wins, entrant2Wins,
          winner (an entrant key, or None), status ('Pending', 'Open', 'Complete' or 'Bye'),
          timeCalled, games [{url or None, at (a datetime or None), life1, life2,
          winner (1, 2 or None)}] in the order played
"""
from collections import defaultdict

DRAFT, LIVE, COMPLETE = 'Draft', 'Live', 'Complete'
GROUP, PLAYOFF = 'Group', 'Playoff'
SWISS = 'Swiss'
PENDING, OPEN, BYE = 'Pending', 'Open', 'Bye'
WAITLIST, SOLD_OUT = 'Waitlist', 'SoldOut'  # what an event's RSVPs do once it's full

_COLOR_ORDER = 'WUBRGC'


def color_chars(code) -> list:
    """A color code's letters in WUBRG order, then C, as the identity rings take them."""
    return sorted({c for c in str(code or '').upper() if c in _COLOR_ORDER}, key=_COLOR_ORDER.index)


def bracket_seed_order(size: int) -> list[int]:
    """Seeds in bracket order, so the top seeds meet as late as possible: [1, 4, 2, 3] for 4.
    Each adjacent pair is a first-round match. The LGS engine pairs its playoff the same way."""
    order = [1]
    while len(order) < size:
        total = len(order) * 2 + 1
        order = [s for seed in order for s in (seed, total - seed)]
    return order


def playoff_round_name(round_number: int, round_count: int) -> str:
    return {0: 'Final', 1: 'Semifinals', 2: 'Quarterfinals'}.get(round_count - round_number, f'Playoff round {round_number}')


def group_letter(group_number) -> str:
    return chr(ord('A') + (group_number or 1) - 1)


def match_label(stage: str, round_number: int, slot: int, group_count: int = 1, group_number=None,
                playoff_rounds: int = 1) -> str:
    """A match's place in its event: "Round 2" (with its group when there are several),
    "Semifinal 1", "Final"."""
    if stage == GROUP:
        return f"Round {round_number}" + (f" · Group {group_letter(group_number)}" if group_count > 1 else '')
    name = playoff_round_name(round_number, playoff_rounds)
    return {'Semifinals': f"Semifinal {slot}", 'Quarterfinals': f"Quarterfinal {slot}"}.get(name, name)


def clock(at) -> str:
    return f"{at.hour % 12 or 12}:{at.minute:02d} {'PM' if at.hour >= 12 else 'AM'}" if at else ''


def date_label(d, at=None) -> str:
    """'Fri, Jan 8, 2027', with ' · 6:30 PM' if the time is known."""
    return f"{d:%a}, {d:%b} {d.day}, {d.year}" + (f" · {clock(at)}" if at else '') if d else ''


def entrant_count(n: int, noun: str, capacity=None) -> str:
    """'5 players', or '5 of 16 players' for an event with a limit that hasn't started."""
    if capacity:
        return f"{n} of {capacity} {noun}s" + (', full' if n >= capacity else '')
    return f"{n} {noun}{'' if n == 1 else 's'}"


def rsvps_open(mode, status: str, start_date, today) -> bool:
    """Whether an event is taking RSVPs: turned on, not started, and its day hasn't gone by."""
    return bool(mode) and status == DRAFT and (not start_date or start_date >= today)


def rsvp_line(rsvps: list[dict], entered: set, capacity, entrants: int, team_size: int) -> tuple[list, list]:
    """An event's RSVPs in line order, split into the ones with a spot and the ones waiting. rsvps:
    player, playerUuid, going, at (when they joined). entered: the players who are already entrants.
    A team takes team_size spots."""
    line = sorted((r for r in rsvps if r['going'] and r['player'] not in entered), key=lambda r: (r['at'], r['playerUuid']))
    spots = max(0, capacity - entrants) * team_size if capacity else len(line)
    return line[:spots], line[spots:]


def rsvp_summary(mode: str, in_line: int, entered: int, entrants: int, capacity, team_size: int) -> dict:
    """An event's RSVPs in numbers, for its page and the lists. in_line: how many players RSVP'd and
    aren't entered yet. entered: how many players are, in that many entrants. 'going' counts both, and
    everything here counts players, not teams."""
    seats = capacity * team_size if capacity else None
    spots = max(0, capacity - entrants) * team_size if capacity else None
    with_spot = in_line if spots is None else min(in_line, spots)
    going, waiting = entered + with_spot, in_line - with_spot
    left = None if spots is None else spots - with_spot
    full = left == 0
    label = f"{going} of {seats} going" if seats else f"{going} going" if going else 'RSVPs open'
    if full:
        label += ', sold out' if mode == SOLD_OUT else f", {waiting} on the waitlist" if waiting else ', waitlist open'
    return {'going': going, 'waiting': waiting, 'seats': seats, 'left': left, 'full': full,
            'soldOut': full and mode == SOLD_OUT, 'label': label}


def rsvp_answer(line: dict, player, no_player: str) -> dict:
    """What an event's page tells one player about their RSVP. line: entered, going and waiting (from
    rsvp_line) and summary (None while the event takes no RSVPs). player: their key in it, or None,
    and then no_player says why they can't RSVP. The page's button sends 'going' back."""
    def said(state, text='', button=None, going=None, confirm=None):
        return {'state': state, 'text': text, 'button': button, 'going': going, 'confirm': confirm,
                'label': (line['summary'] or {}).get('label', '')}
    if player is not None and player in line['entered']:
        return said('entered', "You're entered in this event.")
    if not line['summary']:
        return said('closed', "This event isn't taking RSVPs.")
    if player is None:
        return said('noPlayer', no_player)
    if player in [r['player'] for r in line['going']]:
        gone = ' The next player on the waitlist gets your spot.' if line['waiting'] else ''
        return said('going', "You're going.", 'Cancel RSVP', False, f"Cancel your RSVP?{gone}")
    waiting = [r['player'] for r in line['waiting']]
    if player in waiting:
        return said('waiting', f"You're number {waiting.index(player) + 1} on the waitlist. You move up when someone cancels.",
                    'Leave the waitlist', False, 'Leave the waitlist? You lose your place in it.')
    if line['summary']['soldOut']:
        return said('soldOut', 'Every spot is taken. Check back in case someone cancels.')
    if line['summary']['full']:
        return said('none', 'This event is full.', 'Join the waitlist', True)
    return said('none', '', 'RSVP', True)


def group_series(items: list[dict], today) -> list[dict]:
    """Folds a weekly event's later dates under its next one, as that item's 'more'. items are in date
    order, with status, startDate and series (what a weekly event's dates share, or None)."""
    out, first = [], {}
    for item in items:
        key = item.get('series')
        if key and item['status'] == DRAFT and item['startDate'] and item['startDate'] >= today:
            if key in first:
                first[key]['more'].append(item)
                continue
            item = first[key] = {**item, 'more': []}
        out.append(item)
    return out


def signed(n) -> str:
    n = n or 0
    return f"+{n}" if n > 0 else f"−{-n}" if n < 0 else '0'


def ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _names(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ', '.join(items[:-1]) + ' and ' + items[-1]


def _entrant_view(e: dict, has_teams: bool) -> dict:
    players = [{'name': p['name'], 'url': p.get('url'), 'colors': color_chars(p.get('colors'))} for p in e['players']]
    return {
        'key': e['key'],
        'name': e['name'] or ' · '.join(p['name'] for p in players) or 'Entrant',
        # A team's players go under its name. A duel entrant is its one player, already its name.
        'players': players if has_teams else [],
        'pips': [p['colors'] for p in players] or [[]],
        'url': players[0]['url'] if not has_teams and players else None,
        'seed': e.get('seed'),
        'placement': e.get('placement'),
        'groupNumber': e.get('groupNumber') or 1,
        'standing': e.get('standing'),
        'dropped': bool(e.get('dropped')),
    }


def build_event(event: dict, entrants: list[dict], matches: list[dict]) -> dict:
    has_teams = bool(event.get('hasTeams'))
    status = event['status']
    best_of = event.get('bestOf') or 1
    group_count = event.get('groupCount') or 1
    noun = 'team' if has_teams else 'player'
    swiss = event.get('pairing') == SWISS
    round_count = event.get('roundCount') if swiss else None
    capacity = event.get('capacity') if status == DRAFT else None  # entrants can't change after the start
    rsvp = event.get('rsvp') if status == DRAFT else None
    stage_name = 'Swiss' if swiss else 'groups'
    entrants = sorted(entrants, key=lambda e: e.get('entryOrder') or 0)
    views = {e['key']: _entrant_view(e, has_teams) for e in entrants}
    entry = {e['key']: i for i, e in enumerate(entrants)}
    name = lambda key: views[key]['name'] if key in views else 'TBD'

    group_stage = [m for m in matches if m['stage'] == GROUP]
    playoff = sorted((m for m in matches if m['stage'] == PLAYOFF), key=lambda m: (m['roundNumber'], m['bracketSlot']))
    playoff_rounds = playoff[-1]['roundNumber'] if playoff else 0
    playoff_size = 2 * sum(1 for m in playoff if m['roundNumber'] == 1) if playoff else event.get('playoffSize')
    playoff_size = 2 if playoff_size is None else playoff_size
    has_playoff = playoff_size > 0
    any_draws = any((e.get('standing') or {}).get('draws') for e in entrants)
    live = status == LIVE

    # The round each group is on: its earliest round with a match still open.
    current_round = {}
    for m in group_stage:
        if m['status'] == OPEN:
            g = m['groupNumber'] or 1
            current_round[g] = min(current_round.get(g, m['roundNumber']), m['roundNumber'])

    def label(m) -> str:
        return match_label(m['stage'], m['roundNumber'], m['bracketSlot'], group_count, m['groupNumber'], playoff_rounds)

    def state(m) -> str:
        if m['status'] == BYE:
            return 'bye'
        if m['status'] == COMPLETE:
            return 'done'
        if m['status'] == PENDING or m['entrant1'] is None or m['entrant2'] is None:
            return 'pending'
        if live and (m['stage'] == PLAYOFF or m['games'] or current_round.get(m['groupNumber'] or 1) == m['roundNumber']):
            return 'live'
        return 'sched'

    states = {m['key']: state(m) for m in matches}

    def feeder_placeholder(m, side) -> str:
        feeder_slot = 2 * m['bracketSlot'] - (1 if side == 1 else 0)
        feeder_label = match_label(PLAYOFF, m['roundNumber'] - 1, feeder_slot, playoff_rounds=playoff_rounds)
        return f"Winner of {feeder_label[0].lower() + feeder_label[1:]}"

    def match_view(m, seeded=False) -> dict:
        st = states[m['key']]
        games = m['games']
        decided = [g for g in games if g.get('winner')]
        last = (decided or games or [None])[-1]
        rows = []
        for side in (1, 2):
            key = m[f'entrant{side}']
            if key is None:
                placeholder = feeder_placeholder(m, side) if m['stage'] == PLAYOFF and m['roundNumber'] > 1 else 'To be decided'
                rows.append({'entrant': None, 'placeholder': placeholder, 'seed': None, 'result': '', 'score': '—'})
                continue
            if st == 'done':
                result = 'win' if m['winner'] == key else 'draw' if m['winner'] is None else 'loss'
            else:
                result = ''
            if best_of == 1:
                score = last[f'life{side}'] if last and last.get(f'life{side}') is not None else '—'
            else:
                score = m[f'entrant{side}Wins'] if games or st == 'done' else '—'
            rows.append({'entrant': views.get(key), 'placeholder': None,
                         'seed': views[key]['seed'] if seeded and key in views else None,
                         'result': result, 'score': score})
        times = [g['at'] for g in games if g.get('at')]
        links = [{'url': g['url'], 'label': 'Game details' if len(games) == 1 else f"Game {i}"}
                 for i, g in enumerate(games, start=1) if g.get('url')]
        return {
            'key': m['key'], 'label': label(m), 'state': st, 'seeded': seeded, 'rows': rows,
            'time': clock(max(times)) if times else '', 'links': links,
            'drawn': st == 'done' and m['winner'] is None,
            'byDrop': (m['stage'] == GROUP and st == 'done' and m['winner'] is not None and not games
                       and views[m['entrant1'] if m['winner'] == m['entrant2'] else m['entrant2']]['dropped']),
            'timeCalled': bool(m.get('timeCalled')),
            'scoreTitle': 'Life at the end' + (' (the team\'s shared total)' if has_teams else '')
                          if best_of == 1 else 'Games won',
            'live': st == 'live', 'bestOf': best_of,
            'progress': f"{m['entrant1Wins']}–{m['entrant2Wins']}" if best_of > 1 and games and st != 'done' else '',
        }

    # ── Groups: standings and rounds ──
    groups = []
    group_numbers = sorted({v['groupNumber'] for v in views.values()} | {m['groupNumber'] or 1 for m in group_stage}) or [1]
    for g in group_numbers:
        ms = [m for m in group_stage if (m['groupNumber'] or 1) == g]
        round_numbers = sorted({m['roundNumber'] for m in ms})
        members = [v for v in views.values() if v['groupNumber'] == g]
        members.sort(key=lambda v: ((v['standing'] or {}).get('place') or 999, entry[v['key']]))
        played_any = any(states[m['key']] == 'done' for m in ms)
        done = (bool(ms) and all(states[m['key']] in ('done', 'bye') for m in ms)
                and (not swiss or round_numbers[-1] >= (round_count or 1)))
        rows = []
        for v in members:
            s = v['standing'] or {}
            form = []
            for r in round_numbers:
                mine = next((m for m in ms if m['roundNumber'] == r and v['key'] in (m['entrant1'], m['entrant2'])), None)
                st = states[mine['key']] if mine else None
                if mine is None:
                    form.append({'mark': '', 'kind': ''})
                elif st == 'bye':
                    form.append({'mark': 'B', 'kind': 'bye', 'title': 'Bye: counts as a win' if swiss else 'Bye'})
                elif st == 'done':
                    kind = 'w' if mine['winner'] == v['key'] else 'd' if mine['winner'] is None else 'l'
                    form.append({'mark': kind.upper(), 'kind': kind, 'title': {'w': 'Won', 'l': 'Lost', 'd': 'Drew'}[kind]})
                elif st == 'live':
                    form.append({'mark': '•', 'kind': 'p', 'title': 'Playing now'})
                else:
                    form.append({'mark': '–', 'kind': '', 'title': 'Not played yet'})
            record = f"{s.get('wins', 0)}–{s.get('losses', 0)}" + (f"–{s.get('draws', 0)}" if any_draws else '')
            rows.append({'entrant': v, 'place': s.get('place') if played_any else None, 'tied': bool(s.get('tied')) and played_any,
                         'form': form, 'margin': signed(s.get('margin')), 'points': s.get('points', 0), 'record': record,
                         'opponentWinPct': f"{s['opponentWinPct']:.1f}%" if s.get('opponentWinPct') is not None else '–',
                         'advanced': v['seed'] is not None})
        rounds = []
        for r in round_numbers:
            in_round = [m for m in ms if m['roundNumber'] == r]
            cards = [match_view(m) for m in in_round if m['status'] != BYE]
            byes = [views[m['entrant1']] for m in in_round if m['status'] == BYE and m['entrant1'] in views]
            round_states = [states[m['key']] for m in in_round if m['status'] != BYE]
            times = [g['at'] for m in in_round for g in m['games'] if g.get('at')]
            if round_states and all(s == 'done' for s in round_states):
                first, last = (clock(min(times)), clock(max(times))) if times else ('', '')
                when = f"{first} – {last}" if first != last else first or 'Done'
                round_state = {'text': when, 'live': False}
            elif 'live' in round_states:
                round_state = {'text': 'In play', 'live': True}
            else:
                round_state = {'text': 'Up next' if live else 'Not played', 'live': False}
            rounds.append({'name': f"Round {r}", 'state': round_state, 'matches': cards, 'byes': byes,
                           'live': 'live' in round_states,
                           'done': all(s == 'done' for s in round_states)})
        # Rounds scroll sideways: open on the round being played, else (while Live) the next one to play.
        round_start = next((i for i, rd in enumerate(rounds) if rd['live']),
                           next((i for i, rd in enumerate(rounds) if not rd['done']), 0) if live else 0)
        groups.append({
            'number': g, 'title': f"Group {group_letter(g)}" if len(group_numbers) > 1 else 'Standings',
            'rows': rows, 'roundNumbers': round_numbers, 'rounds': rounds, 'roundStart': round_start,
            'tag': ('Final · sets playoff seeds' if has_playoff else 'Final') if done else 'Provisional' if played_any
                   else 'In play' if any(states[m['key']] == 'live' for m in ms) else 'Not started' if ms else '',
        })
    groups_started = bool(group_stage)

    # ── Playoff: the real bracket, or the one the field is heading for ──
    if playoff:
        bracket = [{'name': playoff_round_name(r, playoff_rounds),
                    'matches': [match_view(m, seeded=True) for m in playoff if m['roundNumber'] == r]}
                   for r in range(1, playoff_rounds + 1)]
    elif not has_playoff:
        bracket = []
    else:
        size = playoff_size
        rounds_needed, n = 0, size
        while n > 1:
            rounds_needed, n = rounds_needed + 1, n // 2
        order = bracket_seed_order(size)
        bracket = []
        for r in range(1, rounds_needed + 1):
            cards = []
            for slot in range(1, (size >> r) + 1):
                if r == 1:
                    seeds = order[2 * slot - 2:2 * slot]
                    rows = [{'entrant': None, 'placeholder': f"Seed {s}", 'seed': s, 'result': '', 'score': '—'} for s in seeds]
                else:
                    feeders = [match_label(PLAYOFF, r - 1, 2 * slot - i, playoff_rounds=rounds_needed) for i in (1, 0)]
                    rows = [{'entrant': None, 'placeholder': f"Winner of {f[0].lower() + f[1:]}", 'seed': None,
                             'result': '', 'score': '—'} for f in feeders]
                cards.append({'key': f'p{r}-{slot}', 'label': match_label(PLAYOFF, r, slot, playoff_rounds=rounds_needed),
                              'state': 'pending', 'seeded': True, 'rows': rows, 'time': '', 'links': [], 'drawn': False,
                              'timeCalled': False, 'scoreTitle': '', 'live': False, 'bestOf': best_of, 'progress': ''})
            bracket.append({'name': playoff_round_name(r, rounds_needed), 'matches': cards})

    final = playoff[-1] if playoff else None
    champion_key = final['winner'] if final and final['status'] == COMPLETE else None
    if champion_key is None:
        champion_key = next((v['key'] for v in views.values() if v['placement'] == 1), None)
    champion = views.get(champion_key)
    champion_note = ''
    if champion:
        s = champion['standing'] or {}
        wins = sum(1 for m in playoff if m['winner'] == champion_key)
        losses = sum(1 for m in playoff if m['status'] == COMPLETE and m['winner'] not in (None, champion_key)
                     and champion_key in (m['entrant1'], m['entrant2']))
        parts = [f"{champion['seed']} seed"] if champion['seed'] else []
        if s:
            parts.append(f"{stage_name} {s.get('wins', 0)}–{s.get('losses', 0)}" + (f"–{s.get('draws', 0)}" if s.get('draws') else ''))
        if playoff:
            parts.append(f"playoff {wins}–{losses}")
        champion_note = ' · '.join(parts)

    # Bracket lines: each card's line out toward the next round and, after round 1, its line in from
    # where its two feeders join. A line is 'done' once a winner has moved along it and 'champ' along
    # the champion's road. The engine creates every playoff match up front, so slot n is index n - 1.
    by_round = defaultdict(list)
    for m in playoff:
        by_round[m['roundNumber']].append(m)

    def line(feeders) -> str:
        won = [m for m in feeders if m['status'] == COMPLETE and m['winner']]
        if champion_key and any(m['winner'] == champion_key for m in won):
            return 'champ'
        return 'done' if won else ''

    for r, rnd in enumerate(bracket, start=1):
        rnd['live'] = any(c['state'] == 'live' for c in rnd['matches'])
        for slot, card in enumerate(rnd['matches'], start=1):
            card['lineOut'] = line(by_round[r][slot - 1:slot])
            card['lineIn'] = line(by_round[r - 1][2 * slot - 2:2 * slot]) if r > 1 else ''
    # Phones show one round at a time: open on the round being played.
    bracket_start = next((i for i, rnd in enumerate(bracket) if rnd['live']), 0)

    pairs = [f"{order_pair[0]} v {order_pair[1]}" for order_pair in
             zip(bracket_seed_order(playoff_size)[0::2], bracket_seed_order(playoff_size)[1::2])] if has_playoff else []
    playoff_note = (f"The top {playoff_size} advance, "
                    + ("seeded by the Swiss standings" if swiss
                       else "seeded across groups by group place, then record, then margin" if group_count > 1
                       else "seeded by the group stage")
                    + f": {_names(pairs)}."
                    + (" There's no third-place game: both semifinal losers place 3rd" if playoff_size >= 4 else '')
                    + (", and quarterfinal losers 5th" if playoff_size >= 8 else '')
                    + ('.' if playoff_size >= 4 else '')) if has_playoff else ''

    # ── Hero ──
    live_matches = [m for m in matches if states[m['key']] == 'live']
    if any(m['stage'] == PLAYOFF for m in live_matches):
        r = min(m['roundNumber'] for m in live_matches if m['stage'] == PLAYOFF)
        phase = f"{playoff_round_name(r, playoff_rounds)} in play"
    elif current_round:
        phase = f"Round {min(current_round.values())}{f' of {round_count}' if round_count else ''} in play"
    elif swiss and groups_started and not playoff:
        paired = max(m['roundNumber'] for m in group_stage)
        phase = f"Round {paired} of {round_count} done" if paired < (round_count or 0) else 'Swiss rounds done'
    elif groups_started and not playoff:
        phase = 'Group stage done'
    else:
        phase = 'Starting' if live else ''
    if status == DRAFT:
        pill = {'text': 'Upcoming', 'kind': 'upcoming'}
    elif status == LIVE:
        pill = {'text': f"Live · {phase}" if phase else 'Live', 'kind': 'live'}
    else:
        pill = {'text': 'Final' if champion else 'Ended', 'kind': 'final'}

    finished = sorted(((g['at'], g, m) for m in matches for g in m['games'] if g.get('at') and g.get('winner')), key=lambda x: x[0])
    if status == COMPLETE and champion:
        sub = f"Champion {champion['name']}" + (f", from the {champion['seed']} seed" if champion['seed'] else '')
    elif status == COMPLETE:
        sub = 'Staff ended the event before a final.' if has_playoff else 'Staff ended the event early.'
    elif status == LIVE and finished:
        at, g, m = finished[-1]
        winner, loser = (m['entrant1'], m['entrant2']) if g['winner'] == 1 else (m['entrant2'], m['entrant1'])
        sub = f"Last result {clock(at)}: {name(winner)} beat {name(loser)}"
    elif status == LIVE:
        sub = ('Round 1 pairings are up' if swiss else 'Pairings are set for every round') if groups_started else ''
    elif rsvp:
        left = rsvp['left']
        sub = (f"Sold out: all {rsvp['seats']} spots are taken" if rsvp['soldOut'] else
               'Full, with a waitlist' if rsvp['full'] else
               f"{left} spot{'' if left == 1 else 's'} left" if left else 'RSVPs are open')
    else:
        left = capacity - len(entrants) if capacity else None
        if left is not None and left <= 0:
            sub = f"Full: all {capacity} spots are taken"
        elif entrants:
            sub = f"{entrant_count(len(entrants), noun)} entered so far" + (f", {left} spot{'' if left == 1 else 's'} left" if left else '')
        else:
            sub = 'Entries open' + (f", with room for {capacity} {noun}s" if capacity else '')

    if swiss:
        stage_chip = f"Swiss, {round_count} round{'' if round_count == 1 else 's'}" if round_count else 'Swiss'
    else:
        stage_chip = 'Round robin' if group_count == 1 else f"{group_count} groups"
    chips = [c for c in (
        date_label(event.get('startDate'), event.get('startTime')),
        event.get('formatName'),
        rsvp['label'] if rsvp else entrant_count(len(entrants), noun, capacity) if entrants or capacity else '',
        stage_chip + (', then playoff' if has_playoff else ''),
        f"Best of {best_of}",
        f"Top {playoff_size} advance" if has_playoff else 'No playoff',
    ) if c]

    podium = []
    if status == COMPLETE:
        placed = sorted((v for v in views.values() if v['placement']), key=lambda v: (v['placement'], v['seed'] or 99))
        for v in placed[:4]:
            s = v['standing'] or {}
            parts = ([f"{v['seed']} seed"] if v['seed'] else []) + \
                    ([f"{stage_name} {s.get('wins', 0)}–{s.get('losses', 0)}" + (f"–{s['draws']}" if s.get('draws') else '')] if s else [])
            podium.append({'entrant': v, 'label': ordinal(v['placement']), 'medal': min(v['placement'], 4),
                           'sub': ' · '.join(parts)})

    now_playing = [{'text': f"{name(m['entrant1'])} v {name(m['entrant2'])}", 'where': label(m)}
                   for m in sorted(live_matches, key=lambda m: (m['stage'] != PLAYOFF, m['groupNumber'] or 0, m['roundNumber'], m['bracketSlot']))]

    numbers_note = ("The numbers on a finished game are each team's shared life when it ended. " if has_teams and best_of == 1 else
                    "The numbers on a finished game are each player's life when it ended. " if best_of == 1 else
                    "The numbers on a match are games won. ")
    margin_note = "margin: the winner's life minus the loser's, added for wins and subtracted for losses."
    if swiss:
        group_note = (f"Each round pairs {noun}s on the same points who haven't met. A win or a bye is 3 points and a draw 1. "
                      + numbers_note + "Ties go to opponents' match win % (Opp %), then game win %, then opponents' game win %, then "
                      + margin_note)
    else:
        group_note = (f"Every {noun} plays every other {noun} in its group once"
                      + (", best of 3" if best_of > 1 else '') + ". A win is 3 points and a draw 1. " + numbers_note
                      + f"Ties go to points from the matches between the tied {noun}s, then " + margin_note)

    return {
        'name': event['name'], 'status': status, 'pill': pill, 'sub': sub, 'chips': chips, 'rsvp': rsvp,
        'noun': noun, 'hasTeams': has_teams, 'bestOf': best_of,
        'entrants': list(views.values()), 'groups': groups, 'groupsStarted': groups_started,
        'playoffStarted': bool(playoff), 'bracket': bracket, 'bracketStart': bracket_start, 'playoffNote': playoff_note,
        'champion': champion, 'championNote': champion_note,
        'podium': podium, 'nowPlaying': now_playing, 'showPoints': any_draws or swiss,
        'swiss': swiss, 'roundCount': round_count, 'hasPlayoff': has_playoff,
        'stageTitle': 'Swiss rounds' if swiss else 'Group stage', 'groupNote': group_note,
    }
