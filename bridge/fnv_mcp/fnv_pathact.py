"""fnv_pathing act actions (TOOL-BUILD-PLAN task 2): goto, record, route, compare and queue.

- goto     makes an NPC walk to a point or a reference with the engine's own Actor::SetPathfindingGoal (proven), on
           the main thread through a guarded companion call. fnv_actor_control move_to teleports; this walks.
- record   hooks the path requests and builds for a few seconds (observe-only watch hooks, removed when the call
           ends): ActorMover::SetGoal / SetGoalAndAngle (who asked for which goal) and PathBuilder::BuildDetailedPath
           (how long each build took, did it work). allow_unproven adds Pathing::BuildPath (every request type) and
           ActorMover::HandlePathResult (the failure code the engine does not store).
- route    runs the engine's own CalcLowPathToPoint console command (proven Execute pointer): the door chain from the
           player to a reference and the first segment that has no navmesh path, parsed from what it prints.
- compare  goto plus record plus position samples: the path the engine built (or `expected`) against the one the
           actor walked: deviation, arrival, repaths.
- queue    v1 is a histogram of path build times taken from record (the PathManagerImpl queue layout is not read).

Every address and offset used here is in fnv_facts.PATH_ACT_FACTS with its proof status; none is checked in game
yet (live: pending, docs/history/livecheck-nt-path-act.md).
"""
import math
import re
import struct
import time

from .fnv_conv import ConvError, page, resolve_ref, verdict
from .fnv_link import word
from .fnv_live import LiveError

SET_PATHFINDING_GOAL = 0x008B3690       # Actor::SetPathfindingGoal(const NiPoint3&, cell, world, radius, avoid) (proven)
SET_PATHFINDING_GOAL_REF = 0x008B36F0   # Actor::SetPathfindingGoal(TESObjectREFR*, radius, avoid) (proven)
MOVER_SET_GOAL = 0x009DBA50             # ActorMover::SetGoal(pos*, cell, world, radius, avoid) (proven)
MOVER_SET_GOAL_ANGLE = 0x009DBB60       # ActorMover::SetGoalAndAngle(pos*, cell, world, angle, radius, avoid) (proven)
BUILD_DETAILED_PATH = 0x006CA0E0        # PathBuilder::BuildDetailedPath(Actor*, segment) (proven)
PATHING_BUILD_PATH = 0x006D0900         # Pathing::BuildPath(request, solution) (decomp-name-only)
HANDLE_PATH_RESULT = 0x009DC5E0         # ActorMover::HandlePathResult(int code) (decomp-name-only)
CALC_LOW_PATH = 0x005C25F0              # Cmd_CalcLowPathToPoint_Execute (proven; command record 0x0118EF48)

ACTOR_MOVER = 0x190        # Actor -> ActorMover*
MOVER_ACTOR = 0x28         # ActorMover -> Actor* (pushed as SetupPathingRequest's actor in 0x009DBA50)
REFR_POS = 0x30            # TESObjectREFR position x, y, z
REFR_CELL = 0x40           # TESObjectREFR parent cell
CELL_FLAGS = 0x24          # TESObjectCELL flags byte, bit 0 interior
CELL_WORLD = 0xC0          # TESObjectCELL world space (exteriors)
SAME_GOAL = 32.0           # a request destination this close (x, y) to the goal is the goal's request
GOAL_BUFFER = 0xC40        # agent scratch offset for the NiPoint3 goal, 12 bytes (integration: fnv_navmesh uses 0xC00..0xC0C)

SEL_ECX = 1
SEL_ARG = {i: 2 + i for i in range(8)}
PREFIX = 'fnvmcp_path_'
RESULT_CODES = {1: 'cannot move', 2: 'cannot reach height', 3: 'cannot use door', 4: 'fell off path',
                5: 'path ok', 6: 'path ok (incomplete, more to build)'}
# (kind, address, nargs, snapshot (selector, bytes), filter on: 'mover' | 'actor' | None, proven)
HOOKS = (
    ('goal', MOVER_SET_GOAL, 5, (SEL_ARG[0], 12), 'mover', True),
    ('goal_angle', MOVER_SET_GOAL_ANGLE, 6, (SEL_ARG[0], 12), 'mover', True),
    ('build', BUILD_DETAILED_PATH, 2, (0, 0), 'actor', True),
    ('request', PATHING_BUILD_PATH, 2, (SEL_ARG[0], 96), None, False),
    ('result', HANDLE_PATH_RESULT, 1, (0, 0), 'mover', False),
)
BUCKETS_MS = (0.1, 0.5, 1, 2, 5, 10, 20, 50, 100)
LOST_NOTE = (' %d records were lost (the 4096-entry hook ring was overwritten or a record was torn): the counts are '
             'lower bounds; read more often (record_read) or use a shorter window.')
PRINT_TO_CONSOLE = 0x00703C00           # PrintToConsole(fmt, ...) (proven), cdecl varargs
CALC_LOW_PATH_END = 0x005C341F          # the command body's last byte (its ret)
ROUTE_PRINT_LABEL = 'fnvmcp_route_print'
_RE_SPEC = re.compile(r'%([-+ #0]*)(\d*)(?:\.(\d+))?(?:ll|l|h)?([sdiuxXfgc%])')
USES = ['ActorMover::SetGoal 0x009DBA50 (proven)', 'ActorMover::SetGoalAndAngle 0x009DBB60 (proven)',
        'PathBuilder::BuildDetailedPath 0x006CA0E0 (proven)']
USES_UNPROVEN = ['Pathing::BuildPath 0x006D0900 (decomp-name-only)',
                 'ActorMover::HandlePathResult 0x009DC5E0 (decomp-name-only)']


def _f(bits):
    return struct.unpack('<f', struct.pack('<I', bits & 0xFFFFFFFF))[0]


def _fw(value):
    return struct.unpack('<I', struct.pack('<f', float(value)))[0]


def _r(x, n=1):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(x, n)


def _xyz(words):
    return [_r(_f(w)) for w in words]


def _point(p):
    """[x, y, z] or {x, y, z} -> (x, y, z) floats; ValueError otherwise."""
    if isinstance(p, dict):
        p = [p.get('x'), p.get('y'), p.get('z', 0.0)]
    try:
        x, y, z = (float(v) for v in p)
    except (TypeError, ValueError):
        raise ValueError('a point is [x, y, z]: three numbers (got %r)' % (p,)) from None
    return x, y, z


def _seg_distance(p, a, b):
    """Horizontal (x, y) distance from p to the segment a-b."""
    ax, ay, bx, by, px, py = a[0], a[1], b[0], b[1], p[0], p[1]
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def polyline_distance(p, line):
    if not line:
        return None
    if len(line) == 1:
        return math.hypot(p[0] - line[0][0], p[1] - line[0][1])
    return min(_seg_distance(p, a, b) for a, b in zip(line, line[1:]))


def histogram(values_ms):
    rows, lower = [], 0.0
    for upper in BUCKETS_MS + (None,):
        n = sum(1 for v in values_ms if v >= lower and (upper is None or v < upper))
        rows.append({'fromMs': lower, 'toMs': upper, 'count': n})
        lower = upper
    return rows


def _percentile(values, q):
    if not values:
        return None
    s = sorted(values)
    return round(s[min(len(s) - 1, int(math.ceil(q * len(s))) - 1)], 3)


# --------------------------------------------------------------------------------------------- route output
_RE_SPACE = re.compile(r'^(Worldspace|Interior cell) (.*) \(([0-9A-Fa-f]{8})\)$')
_RE_BREAK = re.compile(r'^Could not find navmesh path from (?:the Start|Door (.*?) \(0x([0-9A-Fa-f]{8})\)|Door.*?) to '
                       r'(?:Door (.*?) \(0x([0-9A-Fa-f]{8})\)|Goal)')
_RE_TRAVEL = re.compile(r'^Travel (-?[0-9.]+) units')
_RE_DOOR = re.compile(r'^Activate Door (.*?) \(([0-9A-Fa-f]{8})\) \((.*)\)$')
_RE_TOTAL = re.compile(r'^--Total distance: (-?[0-9.]+) units')
_RE_HOURS = re.compile(r'^--Estimated Travel Time: (-?[0-9.]+) game hours')
DOOR_FLAGS = {'Locked': 'locked', 'Disabled': 'disabled', 'MinUse': 'minUse'}


def parse_route(lines):
    """CalcLowPathToPoint's printed lines -> {'found', 'segments', 'totalDistance', 'travelHours', 'unparsed'}."""
    out = {'found': None, 'segments': [], 'totalDistance': None, 'travelHours': None, 'unparsed': []}
    seg = None
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if line == 'No Path found.':
            out['found'] = False
            continue
        m = _RE_SPACE.match(line)
        if m:
            seg = {'space': {'kind': 'worldspace' if m.group(1) == 'Worldspace' else 'interior',
                             'editorId': m.group(2) or None, 'formId': m.group(3).upper()},
                   'found': True, 'break': None, 'travel': None, 'door': None}
            out['segments'].append(seg)
            continue
        if line.startswith('Make sure that the navmeshes'):
            continue
        m = _RE_BREAK.match(line)
        if m:
            if seg is None:
                seg = {'space': None, 'found': True, 'break': None, 'travel': None, 'door': None}
                out['segments'].append(seg)
            seg['found'] = False
            seg['break'] = line
            continue
        m = _RE_TRAVEL.match(line)
        if m and seg is not None:
            seg['travel'] = _r(float(m.group(1)))
            continue
        m = _RE_DOOR.match(line)
        if m and seg is not None:
            flags = [f for f in m.group(3).split('-') if f]
            seg['door'] = {'editorId': m.group(1) or None, 'formId': m.group(2).upper(),
                           **{name: key in flags for key, name in DOOR_FLAGS.items()}}
            continue
        m = _RE_TOTAL.match(line)
        if m:
            out['totalDistance'] = _r(float(m.group(1)))
            continue
        m = _RE_HOURS.match(line)
        if m:
            out['travelHours'] = _r(float(m.group(1)), 2)
            continue
        out['unparsed'].append(line)
    if out['found'] is None and out['segments']:
        out['found'] = True
    return out


class PathActTools:
    def __init__(self, engine_ai, sleep=time.sleep, clock=time.monotonic):
        self.ai = engine_ai
        self.sleep = sleep
        self.clock = clock

    @property
    def agent(self):
        return self.ai.agent

    @property
    def live(self):
        return self.ai.live

    @property
    def link(self):
        return self.ai.link

    # ------------------------------------------------------------------ helpers
    def _npc(self, actor):
        if actor is None:
            raise ValueError('actor is required for this action')
        a = self.ai._actor(actor)
        if a.get('class') == 'PlayerCharacter':
            raise ConvError('NOT_AN_NPC', 'goto moves NPCs; the player has no package-driven mover. Next: use '
                            'fnv_play goto to walk the player.')
        mover = self.live.u32s([a['ptr'] + ACTOR_MOVER])[0]
        a['mover'] = mover or 0
        return a

    def _pos(self, ptr):
        raw = self.live.reads([(ptr + REFR_POS, 12)])[0]
        return struct.unpack('<3f', raw) if raw and len(raw) >= 12 else None

    def _mover_state(self, actor):
        try:
            p = self.ai.pathing(actor)
        except Exception:  # noqa: BLE001 - a state read must not end the act call
            return None
        return p

    # ================================================================== goto
    def goto(self, actor, to=None, position=None, radius=None):
        self.live.in_game()
        if (to is None) == (position is None):
            raise ValueError('goto needs exactly one goal: to (a reference) or position [x, y, z]')
        a = self._npc(actor)
        if not a['mover']:
            raise ConvError('NO_MOVER', '%s has no mover: it is not loaded in high or middle process. Next: go near '
                            'it (fnv_move) or pick a loaded actor (fnv_pathing action=actor shows the mover).'
                            % a['formId'])
        rad = float(radius) if radius is not None else 0.0
        if rad < 0:
            raise ValueError('radius is 0 (the package default) or more')
        goal_ref = None
        if to is not None:
            goal_ref = resolve_ref(self.live, to)
            gp = self._pos(goal_ref['ptr'])
            goal = {'ref': goal_ref.get('formId'), 'position': [_r(v) for v in gp] if gp else None}
            args = (goal_ref['ptr'], _fw(rad), 0)
            fn = SET_PATHFINDING_GOAL_REF
        else:
            x, y, z = _point(position)
            cell = self.live.u32s([a['ptr'] + REFR_CELL])[0]
            if not cell:
                raise ConvError('NO_CELL', '%s has no parent cell. Next: pick a loaded actor.' % a['formId'])
            flags = (self.live.reads([(cell + CELL_FLAGS, 1)])[0] or b'\0')[0]
            world = 0 if flags & 1 else (self.live.u32s([cell + CELL_WORLD])[0] or 0)
            buf = self.agent._buffer() + GOAL_BUFFER
            self.link.one('wr', word(buf), struct.pack('<3f', x, y, z).hex())
            goal = {'ref': None, 'position': [_r(x), _r(y), _r(z)], 'cell': '0x%08X' % cell,
                    'world': '0x%08X' % world if world else None}
            args = (buf, cell, world, _fw(rad), 0)
            fn = SET_PATHFINDING_GOAL
        self.live.changing('pathing goto')
        # Journaled before the call; undo re-evaluates the actor's package, which replaces the forced goal.
        entry = self.live.journal.add({'kind': 'pathing_goto', 'state': 'pending', 'ref': a['formId'], 'goal': goal,
                                       'radius': rad,
                                       'undo': {'op': 'console_ref', 'ref': a['formId'], 'lines': ['EvaluatePackage']}})
        result = self.link.one('call', word(fn), 'ig', word(a['ptr']), '0', *[word(v) for v in args])
        if not result.get('ok'):
            raise LiveError('CALL_FAILED', 'Actor::SetPathfindingGoal 0x%08X failed: %s. Next: check the actor with '
                            'fnv_pathing action=actor.' % (fn, result.get('error')), result)
        accepted = bool(int(result['eax'], 16) & 0xFF)
        self.live.journal.confirm(entry['id'], {'accepted': accepted})
        after = self._mover_state(actor)
        mover = (after or {}).get('mover')
        state = (mover or {}).get('state')
        dest = (((after or {}).get('request') or {}).get('destination') or {}).get('position')
        text = ('%s is pathing to the goal (mover: %s).' % (a['formId'], state) if accepted else
                'The engine did not accept the goal for %s.' % a['formId'])
        reason = ("Actor::SetPathfindingGoal (the engine's own call) set the mover's goal; the actor's package can "
                  'replace it at its next evaluation. Watch it with fnv_pathing action=actor, or use action=compare.'
                  if accepted else 'ActorMover::SetGoal returned false: the request was not queued.')
        return verdict(text, reason, actor=a['formId'], goal=goal, radius=rad, accepted=accepted,
                       mover=mover, requestDestination=dest, journalId=entry['id'], undoable=True,
                       uses=['Actor::SetPathfindingGoal 0x%08X (proven)' % fn,
                             'Actor+0x190 mover, REFR+0x40 cell, CELL+0x24 interior bit, CELL+0xC0 world (decomp)'])

    # ================================================================== record (hook plumbing)
    def _start(self, actor_ptr=None, mover=None, allow_unproven=False):
        hooks = {}
        try:
            for kind, address, nargs, snap, on, proven in HOOKS:
                if not proven and not allow_unproven:
                    continue
                filt = (0, 0)
                if on == 'mover' and mover:
                    filt = (SEL_ECX, mover)
                elif on == 'actor' and actor_ptr:
                    filt = (SEL_ARG[0], actor_ptr)
                h = self.ai._hook(address, PREFIX + kind, nargs, snap=snap, filt=filt)
                hooks[kind] = (h, self.ai._seq(h))
        except Exception:
            self._stop(hooks)       # no hook stays behind when a later one cannot be placed
            raise
        return hooks

    def _stop(self, hooks):
        failed = [kind for kind, (h, _) in hooks.items() if not self.ai._unhook(h)]
        return failed

    def _collect(self, hooks, t_origin=None):
        """Decode the records of every hook into events sorted by time; (events, lost)."""
        raw, lost, freq = [], 0, None
        for kind, (h, since) in hooks.items():
            seq, records, n_lost = self.agent.deep.records(h, since, limit=4096)
            # torn records, plus the ones the 4096-entry ring overwrote before this read (review I3)
            lost += n_lost + max(0, (seq - since) - len(records) - n_lost)
            freq = freq or h.get('qpcFrequency')
            raw.extend((kind, r) for r in records)
        freq = freq or 10_000_000
        if not raw:
            return [], lost
        t0 = t_origin if t_origin is not None else min(r[6] | (r[7] << 32) for _, r in raw)
        movers = sorted({r[3] for kind, r in raw if kind in ('goal', 'goal_angle', 'result') and r[3]})
        mover_actor = dict(zip(movers, self.live.u32s([m + MOVER_ACTOR for m in movers]))) if movers else {}
        actors = set(mover_actor.values()) | {r[12] for kind, r in raw if kind == 'build'}
        names = self.ai._names([p for p in actors if p])
        events = []
        for kind, r in raw:
            done = r[1] == 2
            ticks = r[10] | (r[11] << 32)
            ev = {'t': round(((r[6] | (r[7] << 32)) - t0) / freq, 4), 'kind': kind,
                  'ms': round(ticks * 1000 / freq, 3) if done else None, 'thread': r[2]}
            if kind in ('goal', 'goal_angle'):
                actor = mover_actor.get(r[3])
                ev.update(actor=names(actor) if actor else None, actorPtr=actor, goal=_xyz(r[24:27]),
                          cell='0x%08X' % r[13] if r[13] else None, world='0x%08X' % r[14] if r[14] else None,
                          radius=_r(_f(r[15 if kind == 'goal' else 16])),
                          accepted=bool(r[8] & 0xFF) if done else None)
                if kind == 'goal_angle':
                    ev['angle'] = _r(_f(r[15]), 3)
            elif kind == 'build':
                ev.update(actor=names(r[12]) if r[12] else None, actorPtr=r[12], segment=r[13],
                          ok=bool(r[8] & 0xFF) if done else None)
            elif kind == 'request':
                # snapshot of the request: vtable +0, origin position +0x10, destination position +0x38
                ev.update(request='0x%08X' % r[12], vtable='0x%08X' % r[24], origin=_xyz(r[28:31]),
                          destination=_xyz(r[38:41]), ok=bool(r[8] & 0xFF) if done else None)
            elif kind == 'result':
                actor = mover_actor.get(r[3])
                ev.update(actor=names(actor) if actor else None, actorPtr=actor, code=r[12],
                          meaning=RESULT_CODES.get(r[12]), failed=1 <= r[12] <= 4)
            events.append(ev)
        events.sort(key=lambda e: e['t'])
        return events, lost

    @staticmethod
    def _summary(events):
        by = {}
        for e in events:
            key = e.get('actorPtr')
            s = by.setdefault(key, {'actor': e.get('actor'), 'goals': 0, 'builds': 0, 'failedBuilds': 0,
                                    'buildMsTotal': 0.0, 'buildMsMax': None, 'failures': []})
            if e['kind'] in ('goal', 'goal_angle'):
                s['goals'] += 1
            elif e['kind'] == 'build':
                s['builds'] += 1
                if e.get('ok') is False:
                    s['failedBuilds'] += 1
                if e.get('ms') is not None:
                    s['buildMsTotal'] = round(s['buildMsTotal'] + e['ms'], 3)
                    s['buildMsMax'] = e['ms'] if s['buildMsMax'] is None else max(s['buildMsMax'], e['ms'])
            elif e['kind'] == 'result' and e.get('failed'):
                s['failures'].append(e.get('meaning'))
        return [s for k, s in by.items() if k is not None or s['goals'] or s['builds']]

    def _record_window(self, seconds, actor=None, allow_unproven=False):
        self.live.in_game()
        seconds = float(seconds if seconds is not None else 5)
        if not 0 < seconds <= 60:
            raise ValueError('seconds is more than 0 and at most 60')
        a = self.ai._actor(actor) if actor is not None else None
        mover = self.live.u32s([a['ptr'] + ACTOR_MOVER])[0] if a else None
        hooks = self._start(a['ptr'] if a else None, mover, allow_unproven)
        failed = []
        try:
            self.sleep(seconds)
            events, lost = self._collect(hooks)
        finally:
            failed = self._stop(hooks)
        return a, events, lost, failed, seconds

    # ------------------------------------------------------------------ record_start / record_read / record_stop
    def _running(self):
        """{kind: hook} of the path recording hooks in the game now (empty when no recording runs)."""
        return {h['label'][len(PREFIX):]: h for h in self.agent.deep.hooks()
                if (h.get('label') or '').startswith(PREFIX)}

    def record_start(self, actor=None, allow_unproven=False):
        self.live.in_game()
        if self._running():
            raise ConvError('BUSY', 'A path recording is already running. Next: fnv_pathing action=record_read to '
                            'read it, or action=record_stop to end it.')
        a = self.ai._actor(actor) if actor is not None else None
        mover = self.live.u32s([a['ptr'] + ACTOR_MOVER])[0] if a else None
        hooks = self._start(a['ptr'] if a else None, mover, allow_unproven)
        seqs = {kind: since for kind, (_, since) in hooks.items()}
        self._rec = {'start': dict(seqs), 'read': dict(seqs), 'actor': a['formId'] if a else None,
                     'unproven': bool(allow_unproven), 'started': self.clock()}
        return verdict('Recording path goals and builds%s.' % (' for %s' % a['formId'] if a else ''),
                       'The hooks stay until action=record_stop. Make NPCs move (goto, play), then call '
                       'action=record_read; action=queue without seconds reads the same recording.',
                       hooks=sorted(hooks), actor=a['formId'] if a else None,
                       uses=USES + (USES_UNPROVEN if allow_unproven else []))

    def _recording(self):
        hooks = self._running()
        if not hooks:
            raise ConvError('NOT_RECORDING', 'No path recording is running. Next: fnv_pathing action=record_start.')
        rec = getattr(self, '_rec', None) or {'start': {}, 'read': {}, 'actor': None,
                                               'unproven': 'request' in hooks, 'started': None}
        self._rec = rec
        return hooks, rec

    def _elapsed(self, rec):
        return None if rec.get('started') is None else round(self.clock() - rec['started'], 2)

    def record_read(self, limit=50, offset=0):
        self.live.in_game()
        hooks, rec = self._recording()
        events, lost = self._collect({k: (h, rec['read'].get(k, 0)) for k, h in hooks.items()})
        rec['read'] = {k: self.ai._seq(h) for k, h in hooks.items()}
        return self._record_out(rec['actor'], events, lost, self._elapsed(rec), rec['unproven'], [], limit, offset,
                                'since the last read')

    def record_stop(self, limit=50, offset=0):
        self.live.in_game()
        hooks, rec = self._recording()
        try:
            events, lost = self._collect({k: (h, rec['read'].get(k, 0)) for k, h in hooks.items()})
        finally:
            failed = [k for k, h in hooks.items() if not self.ai._unhook(h)]
            self._rec = None
        out = self._record_out(rec['actor'], events, lost, self._elapsed(rec), rec['unproven'], failed, limit,
                               offset, 'not read before the stop')
        out['stopped'] = len(hooks) - len(failed)
        return out

    def record(self, seconds=5, actor=None, limit=50, offset=0, allow_unproven=False):
        if self._running():
            raise ConvError('BUSY', 'A path recording is running (record_start). Next: action=record_read, or '
                            'action=record_stop first.')
        a, events, lost, failed, seconds = self._record_window(seconds, actor, allow_unproven)
        return self._record_out(a['formId'] if a else None, events, lost, seconds, allow_unproven, failed, limit,
                                offset, 'in %gs' % seconds)

    def _record_out(self, actor, events, lost, seconds, allow_unproven, failed, limit, offset, window):
        summary = self._summary(events)
        builds = [e for e in events if e['kind'] == 'build']
        fails = [e for e in events if (e['kind'] == 'build' and e.get('ok') is False) or e.get('failed')]
        text = ('%d path goals and %d path builds %s%s.' % (sum(1 for e in events if e['kind'].startswith('goal')),
                                                            len(builds), window, ' for %s' % actor if actor else ''))
        reason = ('%d failed.' % len(fails) if fails else 'None failed.') + (
            '' if allow_unproven else ' Failure codes and request types need allow_unproven=true '
                                      '(Pathing::BuildPath and ActorMover::HandlePathResult are decomp names only).')
        if lost:
            reason += LOST_NOTE % lost
        out = verdict(text, reason, seconds=seconds, actor=actor, summary=summary,
                      **page(events, limit, offset), lost=lost,
                      uses=USES + (USES_UNPROVEN if allow_unproven else []))
        if failed:
            out['hooksLeft'] = failed
            out['note'] = 'Some hooks could not be removed: fnv_hooks action=remove removes them (label fnvmcp_path_).'
        return out

    # ================================================================== queue (v1)
    def queue(self, seconds=None, limit=50, allow_unproven=False):
        if seconds is None and self._running():
            # the running recording (record_start), from its start; its read position is left as it is
            self.live.in_game()
            hooks, rec = self._recording()
            events, lost = self._collect({k: (h, rec['start'].get(k, 0)) for k, h in hooks.items()})
            failed, seconds, allow_unproven = [], self._elapsed(rec), rec['unproven']
        else:
            if self._running():
                raise ConvError('BUSY', 'A path recording is running (record_start). Next: call queue without '
                                'seconds to read it, or action=record_stop first.')
            _, events, lost, failed, seconds = self._record_window(seconds, None, allow_unproven)
        per_second = seconds if seconds else None
        builds = [e for e in events if e['kind'] == 'build' and e.get('ms') is not None]
        ms = [e['ms'] for e in builds]
        slow = sorted(builds, key=lambda e: -e['ms'])[:min(int(limit), 10)]
        requests = [e['ms'] for e in events if e['kind'] == 'request' and e.get('ms') is not None]
        span = 'in %gs' % seconds if seconds else 'so far'
        if not ms:
            text, reason = 'No path was built %s.' % span, 'Nothing asked for a path; nothing queued.'
        else:
            worst = slow[0]
            text = '%d path builds %s; the slowest took %.2f ms (%s).' % (
                len(ms), span, worst['ms'], (worst.get('actor') or {}).get('formId') if worst.get('actor') else '?')
            reason = ('A build over about 16 ms costs a frame; many short builds spread over frames mean the queue, '
                      'not one path, is slow.' if worst['ms'] >= 16 else
                      'Every build is short: a long wait before an NPC moves comes from the queue or its package, '
                      'not from building.')
        if lost:
            reason += LOST_NOTE % lost
        out = verdict(text, reason, seconds=seconds, builds=len(ms),
                      buildsPerSecond=round(len(ms) / per_second, 2) if per_second else None,
                      totalMs=round(sum(ms), 3) if ms else None, p50Ms=_percentile(ms, 0.5),
                      p95Ms=_percentile(ms, 0.95), maxMs=max(ms) if ms else None, histogram=histogram(ms),
                      requestHistogram=histogram(requests) if allow_unproven else None,
                      slowest=[{k: e.get(k) for k in ('t', 'actor', 'segment', 'ms', 'ok', 'thread')} for e in slow],
                      pathManager=None,
                      pathManagerNote='The PathManagerImpl queue (pending count, pause state) is not read: its layout is '
                                      'not checked. v1 is the build-time histogram from record.',
                      lost=lost, uses=USES + (USES_UNPROVEN if allow_unproven else []))
        if failed:
            out['hooksLeft'] = failed
        return out

    # ================================================================== route
    def route(self, to):
        self.live.in_game()
        if to is None:
            raise ValueError('route needs to: the goal reference (the route starts at the player)')
        goal = resolve_ref(self.live, to)
        line = 'CalcLowPathToPoint 0 0 0'
        self.live.changing('pathing route')
        printed = self._run_route_command(line, goal['ptr'])
        self.live.journal.add({'kind': 'pathing_route', 'line': line, 'ref': goal.get('formId'), 'undo': None,
                               'output': printed[:20]})
        parsed = parse_route(printed)
        segs = parsed['segments']
        doors = [s['door'] for s in segs if s.get('door')]
        first_break = next((s for s in segs if not s['found']), None)
        if parsed['found'] is False:
            text = 'No door path from the player to %s.' % goal.get('formId')
            reason = ("The engine's BuildPathWithDoors found no chain of doors and cells between the two places "
                      '(no navmesh, unconnected navmeshes, or no teleport door between the cells).')
        elif first_break is not None:
            text = 'The route to %s breaks: %s.' % (goal.get('formId'), first_break['break'])
            reason = ('A door chain exists, but one segment has no navmesh path. The engine says: make sure the '
                      'navmeshes on the way are finalized and connected.')
        elif parsed['found']:
            text = '%s is reachable from the player through %d door(s), about %s units.' % (
                goal.get('formId'), len(doors), parsed['totalDistance'])
            reason = 'Every segment has a navmesh path.'
            locked = [d['formId'] for d in doors if d['locked'] or d['disabled']]
            if locked:
                reason += ' Doors locked or disabled on the way: %s.' % ', '.join(locked)
        else:
            text, reason = 'Route unknown.', 'CalcLowPathToPoint printed nothing this tool reads.'
        return verdict(text, reason, start='player', goal=goal.get('formId'), found=parsed['found'],
                       segments=segs, doors=doors, totalDistance=parsed['totalDistance'],
                       travelHours=parsed['travelHours'], unparsed=parsed['unparsed'] or None,
                       output=printed[:60],
                       note='The route always starts at the player (the console command does). The command also '
                            'draws a short-lived debug line to the first door.',
                       uses=['Cmd_CalcLowPathToPoint_Execute 0x005C25F0 (proven)',
                             'BuildPathWithDoors 0x006D4F70 (decomp-name-only, called by the command)',
                             'PrintToConsole 0x00703C00 (proven; skipped by a hook, its arguments formatted here)'])

    def _run_route_command(self, line, goal_ptr):
        """Run the command with PrintToConsole skipped by a hook and format its lines here (review I1).

        The command prints "Could not find navmesh path from Door %s (0x%08x) to Goal" with no arguments, so the
        game's own formatter would read a stack word as a string pointer and can fault. With the hook the game
        never formats: each call is recorded (format pointer, 7 argument words, and 24 bytes of the 4th argument,
        the door flags string that is a stack buffer gone after the command), then skipped (cdecl: nothing to
        pop). Strings are read afterwards with the companion's checked reads. No hook, no run."""
        try:
            h = self.ai._hook(PRINT_TO_CONSOLE, ROUTE_PRINT_LABEL, 8, snap=(SEL_ARG[3], 24))
        except Exception as e:  # noqa: BLE001 - never run the command with the game's formatter live
            raise ConvError('ROUTE_UNSAFE', 'PrintToConsole could not be hooked (%s), and the command can crash the '
                            'game without it, so it was not run. Next: remove other hooks on 0x00703C00 '
                            '(fnv_hooks action=list) and call again.' % e) from e
        try:
            since = self.ai._seq(h)
            act = self.link.one('hookact', word(h['id']), word(1), word(0), word(0), word(0), '-')
            if not act.get('ok'):
                raise ConvError('ROUTE_UNSAFE', 'The companion refused to skip PrintToConsole (%s), so the command '
                                'was not run. Next: reinstall the companion (fnv_companion_install).'
                                % act.get('error'))
            self.live.console(line, goal_ptr)
            _, records, _ = self.agent.deep.records(h, since, limit=4096)
        finally:
            self.ai._unhook(h)
        mine = [r for r in records if CALC_LOW_PATH <= r[5] <= CALC_LOW_PATH_END]
        return [self._format(r) for r in mine]

    def _string(self, address, n=96):
        if not address or address < 0x10000:
            return '?'
        raw = self.live.reads([(address, n)])[0] or self.live.reads([(address, 16)])[0]
        return raw.split(b'\0')[0].decode('latin1') if raw else '?'

    def _format(self, r):
        """printf of one recorded PrintToConsole call: r[12] format, r[13..19] arguments, r[24..29] snapshot of
        the 4th argument (word r[15])."""
        fmt = self._string(r[12], 200)
        words, k = list(r[13:20]), 0
        snap = struct.pack('<6I', *r[24:30]).split(b'\0')[0].decode('latin1')

        def arg():
            nonlocal k
            v = words[k] if k < len(words) else 0
            k += 1
            return v

        def one(m):
            flags, width, prec, conv = m.group(1), m.group(2), m.group(3), m.group(4)
            if conv == '%':
                return '%'
            if conv in 'fg':
                lo, hi = arg(), arg()
                value = struct.unpack('<d', struct.pack('<II', lo, hi))[0]
                return ('%' + flags + width + ('.' + prec if prec is not None else '') + conv) % value
            index = k
            v = arg()
            if conv == 's':
                return snap if index == 2 else self._string(v)
            if conv == 'c':
                return chr(v & 0xFF)
            if conv in 'di':
                v = struct.unpack('<i', struct.pack('<I', v))[0]
            return ('%' + flags + width + conv) % v
        return _RE_SPEC.sub(one, fmt)

    # ================================================================== compare
    def compare(self, actor, to=None, position=None, radius=None, seconds=10, expected=None, tolerance=None,
                limit=60, allow_unproven=False):
        self.live.in_game()
        seconds = float(seconds if seconds is not None else 10)
        if not 0 < seconds <= 60:
            raise ValueError('seconds is more than 0 and at most 60')
        tol = float(tolerance) if tolerance is not None else 128.0
        a = self._npc(actor)
        if not a['mover']:
            raise ConvError('NO_MOVER', '%s has no mover: it is not loaded in high or middle process. Next: go near '
                            'it (fnv_move) or pick a loaded actor.' % a['formId'])
        exp_line = [_point(p) for p in expected] if expected else None
        route = None
        if to is not None:
            try:
                route = self.route(to)
            except Exception as e:  # noqa: BLE001 - the door route is context; the walk still runs
                route = {'verdict': 'Route unavailable.', 'reason': str(e)}
        hooks = self._start(a['ptr'], a['mover'], allow_unproven)
        failed = []
        samples, engine_points, state = [], None, None
        try:
            went = self.goto(actor, to=to, position=position, radius=radius)
            goal = went['goal']['position']
            arrive = float(radius) if radius else tol
            start = self.clock()
            interval = 0.25
            inside = 0
            while True:
                t = self.clock() - start
                p = self._pos(a['ptr'])
                if p is not None:
                    samples.append({'t': round(t, 2), 'position': [_r(v) for v in p]})
                    if goal and math.hypot(p[0] - goal[0], p[1] - goal[1]) <= arrive:
                        inside += 1
                if engine_points is None or state not in ('done', 'path failed'):
                    info = self._mover_state(actor) or {}
                    state = (info.get('mover') or {}).get('state')
                    pts = (info.get('solution') or {}).get('points')
                    dest = ((info.get('request') or {}).get('destination') or {}).get('position')
                    # only the solution of this goal (review I4): built (path received or moving) for a request
                    # whose destination is the goal, never the package path the actor walked before the goto
                    if (pts and engine_points is None and state in ('path received', 'moving') and goal and dest
                            and dest.get('x') is not None and dest.get('y') is not None
                            and math.hypot(dest['x'] - goal[0], dest['y'] - goal[1]) <= SAME_GOAL):
                        engine_points = pts
                if inside >= 2 or state == 'path failed' or t >= seconds or not went['accepted']:
                    break
                self.sleep(interval)
            events, lost = self._collect(hooks)
        finally:
            failed = self._stop(hooks)
        line = exp_line or ([tuple(p) for p in engine_points] if engine_points else None)
        walked = [s['position'] for s in samples]
        devs = [polyline_distance(p, line) for p in walked] if line else []
        devs = [d for d in devs if d is not None]
        final = walked[-1] if walked else None
        final_dist = math.hypot(final[0] - goal[0], final[1] - goal[1]) if final and goal else None
        arrived = final_dist is not None and final_dist <= (float(radius) if radius else tol)
        arrival_t = None
        if goal:
            for s in samples:
                if math.hypot(s['position'][0] - goal[0], s['position'][1] - goal[1]) <= (float(radius) if radius else tol):
                    arrival_t = s['t']
                    break
        moved = (math.hypot(walked[-1][0] - walked[0][0], walked[-1][1] - walked[0][1]) if len(walked) > 1 else None)
        goals = [e for e in events if e['kind'].startswith('goal')]
        builds = [e for e in events if e['kind'] == 'build']
        max_dev = round(max(devs), 1) if devs else None
        if not went['accepted']:
            text = 'The engine did not accept the goal for %s.' % a['formId']
            reason = 'ActorMover::SetGoal returned false, so nothing was walked or compared.'
        elif not arrived:
            text = '%s did not arrive within %gs (%s units from the goal).' % (
                a['formId'], seconds, None if final_dist is None else round(final_dist))
            reason = ('Mover state %s; it moved %s units. ' % (state, None if moved is None else round(moved)) +
                      ('The path failed.' if state == 'path failed' else
                       'It may still be walking, be blocked, or its package replaced the goal (repaths below).'))
        elif line is None:
            text = 'No expected path to compare with.'
            reason = ('No solution built for this goal was seen (a request with this destination, path received or '
                      'moving) and no expected path was given; the walk is still reported.')
        elif max_dev is not None and max_dev <= tol and arrived:
            text = '%s followed the expected path (max deviation %.0f <= %.0f) and arrived.' % (a['formId'], max_dev, tol)
            reason = 'Every sampled position stayed within the tolerance of the expected polyline.'
        else:
            text = '%s left the expected path: max deviation %.0f > %.0f.' % (a['formId'], max_dev, tol)
            reason = 'It arrived by another route than the expected one.'
        limit = max(int(limit), 2)
        thinned = walked if len(walked) <= limit else [walked[int(k * (len(walked) - 1) / (limit - 1))]
                                                         for k in range(limit)]
        out = verdict(text, reason, actor=a['formId'], goal=went['goal'], accepted=went['accepted'],
                      expectedSource='expected' if exp_line else ('engine solution' if engine_points else None),
                      expected=[list(p) for p in line] if line else None, walked=thinned,
                      samples=len(samples), maxDeviation=max_dev,
                      meanDeviation=round(sum(devs) / len(devs), 1) if devs else None, tolerance=tol,
                      arrived=arrived, arrivalSeconds=arrival_t,
                      finalDistance=None if final_dist is None else round(final_dist, 1),
                      moverState=state, goalsSet=len(goals), repaths=max(0, len(goals) - 1), builds=len(builds),
                      buildMs=round(sum(e['ms'] for e in builds if e.get('ms') is not None), 3) if builds else None,
                      failures=[e.get('meaning') for e in events if e.get('failed')] or None,
                      route=route, journalId=went.get('journalId'), lost=lost,
                      note='Deviation is horizontal (x, y). Pass walked back as expected to test the same route '
                           'again (a regression check); the path random source is not fixed, so small differences '
                           'can be the engine, not a change.',
                      uses=went['uses'] + USES + (USES_UNPROVEN if allow_unproven else []))
        if failed:
            out['hooksLeft'] = failed
        return out
