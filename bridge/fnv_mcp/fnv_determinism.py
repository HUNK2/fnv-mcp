"""Determinism and recording (tool build task 3, 2026-11-30): fnv_wait_for settled, fnv_events timeline, fnv_rng draws
and the run fingerprint that fnv_replay verify compares.

settled    a quiescence test polled from the bridge: the IO queue idle and the loading flag clear for every one of k
           frames in a row (one predicate the companion checks each frame), every cell of the loaded grid attached,
           and no loaded reference gaining 3D across the window (TESObjectREFR::Get3D, vtable slot 116, proven). The
           queued-reference count of the model loader is reported but not waited on (its offset is a guess), and
           Havok islands are not tested (no known offset).
timeline   an always-on flight recorder: observe-only record hooks on engine choke points. On by default (6 hooks,
           so the companion's 32 slots stay free for other tools): stage set (with its script command), quest start/
           stop, activation, death, cell attach. Opt-in through timeline_start kinds=[...]: quest complete/fail,
           package change, combat start/stop/target, cell detach, dialogue, parent cell. Each hook keeps the companion's 4096-record ring; read decodes them into rows ordered by frame and
           time. The script and line are exact for stage changes a script command issued (Cmd_SetStage_Execute's own
           arguments); for the other kinds the calling engine function is named. Off switch: timeline_stop, or
           fnv.timeline = false in the project so fnv_session start does not turn it on.
draws      a record and table hook on MersenneTwister::GetRandomUInt 0x00AA5230 (decomp name; observed, never called)
           for N frames or seconds: draws by the function that asked (the first caller outside the generator's own
           helpers, from the stack), by direct caller, by generator instance, per frame.
fingerprint  per frame (the companion sampler, every frame, no frame missed): RNG draws and index, game days and hour,
           player position, high-process actor count; every `every` frames (the replay is played under the frame gate):
           each high-process actor's form id, position, health and current package. compare() names the first frame,
           field and entity that differ, with the draws of that frame by caller on both sides.

Every address and offset used here, with its proof and live status, is in fnv_facts.DETERMINISM_FACTS.
"""
import struct
import time
from collections import Counter

from .fnv_conv import ConvError, page, verdict
from .fnv_deep import HF_EXIT, HF_RECORD, HF_TABLE, RING, HookError, decode_prologue, statement_offsets
from .fnv_facts import DETERMINISM_FACTS
from .fnv_link import hexs, word

HF_STACK = 8
SEL_ECX, SEL_CALLER = 1, 10
SEL_ARG = {i: 2 + i for i in range(8)}
EXE_TEXT = (0x00401000, 0x01100000)

# ------------------------------------------------------------------------------------------ random numbers
RNG_CORE = 0x00AA5230
RNG_INSTANCE_FN = 0x00476C00
RNG_MTI = 0x9C8
RNG_SECOND = 0x011C57F8
RNG_LABEL = 'fnvmcp_rng'
# The generator's own wrappers: a draw is charged to the first caller outside them.
RNG_HELPERS = {
    0x00AA5230: 'MersenneTwister::GetRandomUInt(bound)', 0x00476BE0: 'MersenneTwister::GetRandomUInt()',
    0x00476B90: 'MersenneTwister::Float', 0x004DFF60: 'MersenneTwister::Float0To1', 0x004DFF20: 'MersenneTwister::Bool',
    0x00476B70: 'RandomFloat', 0x005C5420: 'RandomFloat0To1', 0x004DFF00: 'RandomBoolean',
    0x00944480: 'BSRandom::Int', 0x00944460: 'GetRandomNumberInRange',
    # Found in live stack walks 2026-11-30: thin wrappers whose own name says nothing about who drew. 0x00487F50
    # (decomp 'DialogueRandom', tesleveledlist.cpp) is a plain GetRandomUInt() wrapper that leveled lists, weather,
    # doors, lights and Load3D call; charged to it, leveled-list rolls looked like dialogue.
    0x00487F50: 'GetRandomUInt wrapper (tesleveledlist.cpp)', 0x004DFEC0: 'RandomSignedUnitFloat',
    0x0062E910: 'RandomSignedFloat'}
# Direct callers of 0x00AA5230 in the engine map's call graph (2026-11-30); a draw from any other caller is one the
# map does not know (an indirect call), reported as such.
RNG_DIRECT_CALLERS = (0x00476BE0, 0x005A00A0, 0x0075E0B0, 0x00790330, 0x007908F0, 0x00944480, 0x00ADF080, 0x00AE9DE0,
                      0x00AF7400, 0x00BA6E00)
CRT_RAND_NOTE = ('Not covered: the C runtime rand() (a separate generator, one per thread) picks dialogue responses '
                 '(0x0061B440, testopic.cpp), interface, particle and audio randomness; fnv_rng seed does not reset '
                 'it.')

# ------------------------------------------------------------------------------------------ game state
PLAYER = 0x011DEA3C
CALENDAR = 0x011DE7B8
PROCESS_LISTS = 0x011E0E80
IO_MANAGER = 0x01202D98
MODEL_LOADER = 0x011C3B3C
LOADING_FLAG = 0x011DA0C0
G_TES = 0x011DEA10
GET3D_SLOT = 116
ACTOR_CLASSES = ('Actor', 'Character', 'Creature', 'PlayerCharacter')
MAX_ACTORS = 32


def _hex(value):
    return '0x%08X' % value if value else None


def _f(bits):
    return struct.unpack('<f', struct.pack('<I', bits & 0xFFFFFFFF))[0]


def _deep(live):
    from .fnv_deep import DeepTools
    deep = getattr(live, 'deep', None) or DeepTools(live)
    live.deep = deep
    return deep


def install(live, deep, address, label, flags, nargs, key_sel=0, deref=(0, 0), snap=(0, 0)):
    """Install an observe-only hook, or return the one this label already put there: (hook, installed_now). A hook
    of another tool on the same function is not replaced."""
    for h in deep.hooks():
        if int(h['target'], 16) != address:
            continue
        if h['label'] == label:
            return h, False
        raise HookError('ALREADY_HOOKED', '0x%08X already carries the "%s" hook of another tool. Next: stop that '
                        'tool, or remove it with fnv_hooks remove hook_id=%s.' % (address, h['label'], h['id']),
                        {'hook': h['label']})
    raw = live.reads([(address, 24)])[0]
    if raw is None:
        raise HookError('UNREADABLE', 'Cannot read 0x%08X. Next: call fnv_status.' % address)
    clean = deep._clean_bytes(address, 24)
    if clean is not None and raw[:8] != clean[:8] and raw[0] != 0xE9:
        raise HookError('PATCHED_ELSEWHERE', 'Another module changed the start of 0x%08X in a way a hook cannot '
                        'chain onto. Next: fnv_patch_map shows who.' % address,
                        {'live': raw[:16].hex(' '), 'clean': clean[:16].hex(' ')})
    stolen, relocs = decode_prologue(raw)
    result = live.link.one('hook', word(address), word(stolen), ','.join('%x' % r for r in relocs) or '-',
                           word(flags), '0', '0', word(key_sel), word(nargs), word(deref[0]), word(deref[1]),
                           word(snap[0]), word(snap[1]), hexs(label))
    if not result.get('ok'):
        raise HookError('HOOK_REFUSED', 'The companion refused the hook on 0x%08X (%s). Next: fnv_hooks list.'
                        % (address, result.get('error')), result)
    return result['hook'], True


class CallSites:
    """Return addresses among stack words: kept when the bytes before them are a call instruction (the same test as
    fnv_trace stacks). Cached per address: a run sees the same few hundred sites over and over."""

    def __init__(self, live, deep):
        self.live, self.deep, self.cache = live, deep, {}

    def filter(self, words):
        want = [w for w in words if w and EXE_TEXT[0] <= w < EXE_TEXT[1] and w not in self.cache]
        if want:
            image = self.deep._image(required=False)
            blobs = {}
            for w in want:
                try:
                    blobs[w] = image.read(w - 7, 7) if image else None
                except Exception:  # noqa: BLE001 - outside the image's sections
                    blobs[w] = None
            missing = [w for w in want if blobs.get(w) is None]
            if missing:
                for w, raw in zip(missing, self.live.reads([(w - 7, 7) for w in missing])):
                    blobs[w] = raw
            for w in want:
                b = blobs.get(w)
                self.cache[w] = bool(b and len(b) >= 7 and (b[2] == 0xE8 or any(
                    b[k] == 0xFF and (b[k + 1] >> 3) & 7 == 2 for k in (0, 1, 3, 4, 5))))
        return [w for w in words if self.cache.get(w)]


def rng_caller(engine, direct, stack_sites):
    """(function address or None, how) of the code that asked for a draw: the direct caller unless it is one of the
    generator's helpers, else the first return site on the stack outside them."""
    for k, site in enumerate([direct] + list(stack_sites)):
        hit = engine.containing(site - 1) if site else None
        if not hit:
            continue
        if hit[0] not in RNG_HELPERS:
            return hit[0], 'direct' if k == 0 else 'stack'
    return None, 'only helpers on the stack'


class RngDraws:
    """fnv_rng draws, and the draw recorder fnv_replay's fingerprint uses."""

    def __init__(self, live, agent=None):
        self.live, self.agent = live, agent

    def instance(self):
        result = self.live.link.one('call', word(RNG_INSTANCE_FN), 'i', '0', '0')
        if not result.get('ok'):
            raise ConvError('CALL_REJECTED', 'BSRandom::QInstance failed (%s). Next: call fnv_status.'
                            % result.get('error'), result)
        return int(result['eax'], 16)

    def hook(self, stack=True):
        deep = _deep(self.live)
        flags = HF_RECORD | HF_EXIT | HF_TABLE | (HF_STACK if stack else 0)
        return install(self.live, deep, RNG_CORE, RNG_LABEL, flags, 1, key_sel=SEL_CALLER)

    def remove(self, h):
        try:
            _deep(self.live).remove(h['id'])
            return True
        except Exception:  # noqa: BLE001 - the hook may be gone already (fnv_hooks remove)
            return False

    def calls(self, h):
        return self.live.u32s([int(h['callsAddress'], 16)])[0]

    def drain(self, h, since):
        """(new since, [(frame, caller function or None, instance, bound)], lost) of the records after since."""
        deep = _deep(self.live)
        seq, recs, lost = deep.records(h, since, RING)
        if seq - since > RING:
            lost += seq - since - RING
        engine = self.live.engine()
        sites = getattr(self, '_sites', None) or CallSites(self.live, deep)
        self._sites = sites
        rows = []
        for r in recs:
            caller, _ = rng_caller(engine, r[5], sites.filter(r[24:48]))
            rows.append((r[22], caller, r[3], r[12]))
        return seq, rows, lost

    def draws(self, frames=None, seconds=None, timeout=120):
        self.live.in_game()
        if frames is not None and seconds is not None:
            raise ConvError('BAD_ARGUMENTS', 'draws takes frames or seconds, not both. Next: give one.')
        if frames is None and seconds is None:
            frames = 60
        main = self.instance()
        second = self.live.u32s([RNG_SECOND])[0]
        h, fresh = self.hook()
        if not fresh:
            raise ConvError('BUSY', 'The draw hook is in use (another fnv_rng draws or a replay fingerprint). Next: '
                            'wait for it to end, or fnv_hooks remove hook_id=%s.' % h['id'], {'hook': h['id']})
        try:
            calls0 = self.calls(h) or 0
            frame0 = int(self.live.link.ping().get('frame') or 0)
            stalled = False
            if frames is not None:
                from .fnv_inject import shared_time
                _, waiter = shared_time(self.live)
                waiter.run(frames=int(frames), timeout_seconds=timeout)
            else:
                time.sleep(float(seconds))
            frame1 = int(self.live.link.ping().get('frame') or 0)
            calls1 = self.calls(h) or 0
            _, rows, lost = self.drain(h, 0)
            table = _deep(self.live).table(h)
        finally:
            self.remove(h)
        ran = max(0, frame1 - frame0)
        if ran == 0:
            stalled = True
        total = (calls1 - calls0) & 0xFFFFFFFF
        return self._summary(rows, lost, table, total, ran, main, second, stalled)

    def _summary(self, rows, lost, table, total, ran, main, second, stalled):
        engine = self.live.engine()

        def name(address):
            if address is None:
                return {'function': None, 'note': 'only generator helpers on the stack'}
            summary = engine.summary(address) if address in engine.functions else {'address': _hex(address)}
            return {'function': summary.get('name'), 'address': summary.get('address'), 'status': summary.get('status')}

        by_caller = Counter(c for _, c, _, _ in rows)
        recorded = len(rows)
        callers = []
        for address, n in by_caller.most_common():
            callers.append(dict(name(address), draws=n, share=round(n / recorded, 3) if recorded else None))
        direct = []
        for entry in sorted(table, key=lambda e: -e['count']):
            hit = engine.containing(entry['key'] - 1)
            fn = hit[0] if hit else None
            direct.append({'returnTo': _hex(entry['key']), 'function': (engine.summary(fn).get('name') if fn in
                           engine.functions else None), 'draws': entry['count'],
                           'knownCaller': fn in RNG_DIRECT_CALLERS if fn else False})
        instances = Counter(inst for _, _, inst, _ in rows)
        inst_rows = [{'instance': _hex(i), 'draws': n,
                      'which': 'BSRandom (QInstance, the one fnv_rng seeds)' if i == main else
                      'second generator (0x011C57F8)' if i and i == second else 'other'}
                     for i, n in instances.most_common()]
        per_frame = Counter(f for f, _, _, _ in rows)
        unknown = [d for d in direct if not d['knownCaller']]
        per = round(total / ran, 2) if ran else None
        text = ('%d draws in %d frames (%s per frame)' % (total, ran, per) if ran else
                '%d draws while no frame ran' % total)
        return verdict(text, 'A hook on MersenneTwister::GetRandomUInt 0x00AA5230 (observed, never called) counted '
                       'every draw; each draw is charged to the first caller outside the generator\'s helpers.%s'
                       % (' The frame gate held the game, so no frame ran.' if stalled else ''),
                       draws=total, frames=ran, perFrame=per, recorded=recorded, lost=lost or 0,
                       boundZero=sum(1 for *_, b in rows if b == 0),
                       byCaller=callers[:50], byDirectCaller=direct[:30], instances=inst_rows,
                       busiestFrames=[{'frame': f, 'draws': n} for f, n in per_frame.most_common(5)],
                       unknownDirectCallers=unknown or None,
                       coverage={'core': 'MersenneTwister::GetRandomUInt 0x00AA5230 (decomp name; live checked '
                                         '2026-11-30: under the frame gate the index moved by exactly the counted '
                                         'draws)',
                                 'helpersFromDecomp': sorted(RNG_HELPERS.values()),
                                 'directCallersInMap': [_hex(a) for a in RNG_DIRECT_CALLERS],
                                 'live': 'checked 2026-11-30: every helper was seen on the stack of a counted '
                                         'draw; over hundreds of frames the index can fall a few draws short of the '
                                         'count (about 1 in 20,000: threads drawing at once, the generator has no '
                                         'lock)',
                                 'notCovered': CRT_RAND_NOTE},
                       notes=['lost counts draws the 4096-record ring overwrote before the read; byDirectCaller (a '
                              'table in the game) still counts them.',
                              'boundZero: calls with bound 0, which return 0 without a draw.'])


# ================================================================================== settled
SETTLE_DEFAULT_FRAMES = 30
IO_IDLE_TEXT = '[[0x%08X]+0x18]:u32 == 0 and [0x%08X]:u8 == 0' % (IO_MANAGER, LOADING_FLAG)


class Settled:
    """fnv_wait_for settled."""

    def __init__(self, live, waiter):
        self.live, self.waiter = live, waiter

    def cells(self):
        """[(cell pointer, state byte)] of the loaded grid and the current interior."""
        tes = self.live.u32s([G_TES])[0]
        raw = self.live.reads([(tes, 0x40)])[0] if tes else None
        if not raw:
            return []
        grid, interior = struct.unpack_from('<I', raw, 0x08)[0], struct.unpack_from('<I', raw, 0x34)[0]
        cells = []
        # Inside, only the interior counts: the exterior grid keeps the cells it had, detached (live check
        # 2026-11-30: settled after a coc from Goodsprings into a store waited 60 s on "cells not attached").
        if grid and not interior:
            g = self.live.reads([(grid, 0x14)])[0]
            if g:
                dim, arr = struct.unpack_from('<II', g, 0x0C)
                if arr and 0 < dim <= 15:
                    cells = [c for c in self.live.u32s([arr + 4 * i for i in range(dim * dim)]) if c]
        if interior:
            cells.append(interior)
        states = self.live.reads([(c + 0x26, 1) for c in cells]) if cells else []
        return [(c, s[0] if s else None) for c, s in zip(cells, states)]

    def refs3d(self, limit=600):
        """{reference pointer: has 3D} of the enabled references around the player (xNVSE GetRefs, depth 1), the 3D
        from each reference's own Get3D (vtable slot 116, proven)."""
        p = self.live.resolve('player')
        result = self.live.link.eval('GetRefs 0 1 0', p['ptr'])
        element = result.get('result') or {}
        if not result.get('ok') or element.get('type') != 'array':
            return None
        ptrs = [int(i['ptr'], 16) for i in element.get('items', []) if i.get('type') == 'form' and i.get('ptr')][:limit]
        if not ptrs:
            return {}
        disabled = self.live.link.batch([('eval', hexs('GetDisabled'), word(q)) for q in ptrs])
        from .fnv_link import value_of
        ptrs = [q for q, d in zip(ptrs, disabled) if not value_of(d)]
        ids = self._ids(ptrs)
        vtables = self.live.u32s(ptrs)
        slots = self.live.u32s([(v or 0) + 4 * GET3D_SLOT for v in vtables])
        # only a slot that points into the exe's code is called, and guarded ('ig': a fault comes back as an answer,
        # not a crash): a reference freed between the requests is then 'unknown', not 'no 3D'
        pairs = [(q, fn) for q, fn in zip(ptrs, slots) if fn and EXE_TEXT[0] <= fn < EXE_TEXT[1]]
        ops = [('call', word(fn), 'ig', word(q), '0') for q, fn in pairs]
        results = self.live.link.batch(ops) if ops else []
        # re-validated after the calls: the same vtable and form id, else the answer is about another object
        still = dict(zip(ptrs, zip(self.live.u32s(ptrs), self._ids(ptrs))))
        before = dict(zip(ptrs, zip(vtables, ids)))
        out = {}
        for (q, fn), r in zip(pairs, results):
            if r.get('ok') and still.get(q) == before.get(q):
                out[q] = int(r.get('eax', '0'), 16) != 0
        return out

    def _ids(self, ptrs):
        return self.live.u32s([q + 0x0C for q in ptrs]) if ptrs else []

    def queued_refs(self):
        ml = self.live.u32s([MODEL_LOADER])[0]
        m = self.live.u32s([ml + 0x08])[0] if ml else None
        return self.live.u32s([m + 0x3C])[0] if m else None

    def snapshot(self):
        io = self.live.u32s([IO_MANAGER])[0]
        in_flight = self.live.u32s([io + 0x18])[0] if io else None
        cells = self.cells()
        return {'ioInFlight': in_flight, 'loading': self.live.u32s([LOADING_FLAG])[0],
                'cellsNotAttached': [_hex(c) for c, s in cells if s != 6], 'cells': len(cells),
                'refs3d': self.refs3d(), 'queuedReferences': self.queued_refs()}

    def run(self, frames=None, timeout=60):
        from .fnv_time import GATE_LOCK, STEP_MAX
        k = int(frames or SETTLE_DEFAULT_FRAMES)
        if not 1 <= k <= STEP_MAX:
            raise ValueError('frames must be from 1 to %d' % STEP_MAX)
        with GATE_LOCK:
            self.live.in_game()
            self.waiter.control.require_game()
            self.waiter.control.ensure_gate()
            return self._run(k, timeout)

    def _run(self, k, timeout):
        control = self.waiter.control
        clock = control.clock
        deadline = clock() + float(timeout)
        rounds, before, broke = 0, None, None
        started = clock()
        while True:
            rounds += 1
            before = self.snapshot()
            snap = control.snapshot()
            # Every one of k frames: IO idle and no loading flag. The wait ends early when that breaks.
            res = self.waiter.until_long('not (%s)' % IO_IDLE_TEXT, k, snap, max(1.0, deadline - clock()))
            after = self.snapshot()
            why = self.unsettled(before, after, res, k)
            if not why:
                return verdict('Settled: nothing loaded for %d frames in a row (round %d)' % (k, rounds),
                               'The IO queue was idle and the loading flag clear in each of the %d frames, every cell '
                               'of the loaded grid is attached and no reference around the player gained 3D in that '
                               'time. Physics (Havok islands) is not tested.' % k,
                               met=True, frames=k, rounds=rounds, seconds=round(clock() - started, 2),
                               frame=res.get('frame'), cells=after['cells'],
                               referencesChecked=(None if after.get('refs3d') is None else len(after['refs3d'])),
                               referencesWithout3D=self._no3d(after), queuedReferences=after['queuedReferences'],
                               notTested=['physics: the Havok island active flag has no known offset'] + (
                                   ['references: the list around the player could not be read (GetRefs)']
                                   if after.get('refs3d') is None else []),
                               uses=['IOManager 0x01202D98 +0x18', 'loading flag 0x011DA0C0',
                                     'cell state +0x26 (6 attached)', 'TESObjectREFR::Get3D slot 116 (proven)',
                                     'ModelLoader queued reference count (reported only, live pending)'])
            broke = why
            if clock() >= deadline:
                short = (' (the window of %d frames alone takes about %.0f s at 60 fps, so it ran out of time)'
                         % (k, k / 60.0)) if k / 60.0 > float(timeout) else ''
                raise ConvError('WAIT_TIMEOUT', 'Not settled after %g s (%d rounds)%s: last %s. Next: call '
                                'fnv_wait_for settled again with a longer timeout, or look at the objects named.'
                                % (timeout, rounds, short, broke['condition']),
                                {'notSettled': broke, 'rounds': rounds, 'frames': k})

    @staticmethod
    def _no3d(snap):
        refs = snap.get('refs3d')
        if refs is None:
            return None
        return {'count': sum(1 for v in refs.values() if not v),
                'first': [_hex(q) for q, v in refs.items() if not v][:20],
                'note': 'markers and references whose model failed never get 3D; settled waits only until none '
                        'gains it'}

    @staticmethod
    def unsettled(before, after, res, k):
        """None when settled, else {condition, objects}: the first condition that failed in this window."""
        if res.get('met'):
            return {'condition': 'the IO queue or the loading flag was busy during the window',
                    'frame': res.get('frame'), 'ioInFlight': after.get('ioInFlight')}
        if (res.get('frames') or 0) < k:
            return {'condition': 'the window ran out of time before %d frames' % k, 'frames': res.get('frames')}
        if after.get('ioInFlight'):
            return {'condition': 'the IO queue is busy', 'ioInFlight': after['ioInFlight']}
        if after.get('cellsNotAttached'):
            return {'condition': 'cells not attached yet', 'cells': after['cellsNotAttached'][:20]}
        b, a = before.get('refs3d'), after.get('refs3d')
        if a is None or b is None:   # both unreadable: settled, with the reference check listed under notTested
            return None if a is None and b is None else {'condition': 'the reference list could not be read'}
        gained = [q for q, v in a.items() if v and not b.get(q, False)]
        if gained:
            return {'condition': '%d reference(s) gained 3D during the window' % len(gained),
                    'references': [_hex(q) for q in gained[:20]]}
        return None


# ================================================================================== timeline
TL_PREFIX = 'tl.'
COST_US_BOUND = 2.0         # per recorded hooked call; measured 0.13-0.16 us live 2026-11-30 (fnv_facts)
NOISY_CALLS_PER_FRAME = 50
PER_HOOK_READ = 1024
# kind: (address, function, proof, nargs, flags, deref, what this / arg0 / arg1 are)
KINDS = {
    'stage_command': (0x005C7140, 'Cmd_SetStage_Execute', 'proven', 8, HF_RECORD | HF_EXIT, (SEL_ARG[7], 0)),
    'stage': (0x0060D510, 'TESQuest::SetStage', 'probable', 1, HF_RECORD, (0, 0)),
    'quest_enabled': (0x0060C9C0, 'TESQuest::SetEnabled', 'proven', 1, HF_RECORD, (0, 0)),
    'quest_completed': (0x0060CA30, 'TESQuest::SetCompleted', 'proven', 1, HF_RECORD, (0, 0)),
    'quest_failed': (0x0060CAF0, 'TESQuest::SetFailed', 'proven', 1, HF_RECORD, (0, 0)),
    'activate': (0x00573170, 'TESObjectREFR::Activate', 'proven', 2, HF_RECORD, (0, 0)),
    'package': (0x008D08B0, 'BaseProcess::SetCurrentPackageAndTarget', 'class proven', 2, HF_RECORD, (0, 0)),
    'combat_start': (0x0097D3A0, 'CombatController::CombatController', 'proven', 3, HF_RECORD, (0, 0)),
    'combat_stop': (0x0097F4D0, 'CombatController::StopCombat', 'proven', 1, HF_RECORD, (0, 0)),
    'combat_target': (0x00980830, 'CombatController::SetTarget', 'proven', 1, HF_RECORD, (0, 0)),
    'death': (0x0089D900, 'Actor::Kill', 'probable', 1, HF_RECORD, (0, 0)),
    'cell_attach': (0x00552970, 'TESObjectCELL::AttachToWorld', 'proven', 1, HF_RECORD, (0, 0)),
    'cell_detach': (0x00552BD0, 'TESObjectCELL::Detach', 'proven', 1, HF_RECORD, (0, 0)),
    'dialogue': (0x008B2170, 'Actor::InitiateDialogue', 'proven', 1, HF_RECORD, (0, 0)),
    'ref_cell': (0x00575BB0, 'TESObjectREFR::SetParentCell', 'proven', 1, HF_RECORD, (0, 0)),
}
# On by default (fnv_session start): at most 6 hooks, the most useful and cheapest; the rest are opt-in.
DEFAULT_KINDS = ('stage_command', 'stage', 'quest_enabled', 'activate', 'death', 'cell_attach')
COMPANION_HOOKS = 32        # fnvmcp_engine.c HOOKS


def _timeline_kind_at(address):
    return next((k for k, v in KINDS.items() if v[0] == address), None)


def timeline_hint(live, text):
    """The Next line for a hook error (ALREADY_HOOKED, HOOK_REFUSED, too_many_hooks) when the timeline holds the
    address or the slots: names the kind(s) and the exact call that frees them, else None. Reads no game memory."""
    import re
    text = str(text or '')
    kinds = [k for k in dict.fromkeys(re.findall(r'\btl\.([a-z_]+)', text)) if k in KINDS]
    state = getattr(live, 'timeline_state', None) or {}
    if not kinds and state:
        for a in re.findall(r'0x([0-9A-Fa-f]{6,8})\b', text):
            kind = _timeline_kind_at(int(a, 16))
            if kind and kind in (state.get('kinds') or ()):
                kinds.append(kind)
    if kinds:
        return ('Next: the event timeline holds it (kind %s): fnv_events action=timeline_stop kinds=[%s], then call '
                'again; fnv_events action=timeline_start kinds=[%s] turns it on afterwards.'
                % (', '.join(kinds), ', '.join(kinds), ', '.join(kinds)))
    if state.get('kinds') and re.search(r'too_many_hooks|no free (hook )?slot', text):
        on = list(state['kinds'])
        return ('Next: the event timeline holds %d of the companion\'s %d hook slots: fnv_events action=timeline_stop '
                'kinds=[%s] frees them (timeline_start turns it on again).'
                % (len(on), COMPANION_HOOKS, ', '.join(on)))
    return None


def own_hook_at(live, address):
    """The label of this companion's hook on address, or None (a jump there is then another module's)."""
    try:
        return next((h['label'] for h in _deep(live).hooks() if int(h['target'], 16) == address), None)
    except Exception:  # noqa: BLE001 - no hook support: not ours
        return None


class TimelineYield:
    """Pause the timeline's hooks while a measurement needs `need` free hook slots (fnv_profile frame), and put them
    back afterwards; the gap is kept in timeline_state['gaps'] and every timeline read reports it. Does nothing when
    the slots are free or the timeline is off."""

    def __init__(self, live, deep, need, by):
        self.live, self.deep, self.need, self.by = live, deep, need, by
        self.paused = None

    def __enter__(self):
        hooks = self.deep.hooks()
        mine = [h for h in hooks if h['label'].startswith(TL_PREFIX)]
        if not mine or COMPANION_HOOKS - len(hooks) >= self.need:
            return None
        frame = self._frame()
        # Set before the loop and grown per removed hook: a remove that fails partway still leaves the kinds already
        # removed in `paused`, so __exit__ puts them back and records the gap (review N1).
        self.paused = {'kinds': [], 'fromFrame': frame, 'by': self.by}
        try:
            for h in mine:
                self.deep.remove(h['id'])
                self.paused['kinds'].append(h['label'][len(TL_PREFIX):])
        except Exception:
            if self.paused['kinds']:
                self.__exit__()
            else:
                self.paused = None
            raise
        return self.paused

    def __exit__(self, *exc):
        if not self.paused or self.paused.get('restored') is not None:     # nothing paused, or already put back
            return False
        state = getattr(self.live, 'timeline_state', None) or {}
        gap = dict(self.paused, toFrame=self._frame())
        try:
            out = Timeline(self.live).start(self.paused['kinds'], by=state.get('by', 'call'))
            if out.get('skipped'):
                gap['notRestored'] = [s['kind'] for s in out['skipped']]
        except Exception as e:  # noqa: BLE001 - the measurement's answer must still come back
            gap['notRestored'] = list(self.paused['kinds'])
            gap['why'] = str(e)[:200]
        state = getattr(self.live, 'timeline_state', None) or state
        state.setdefault('gaps', []).append(gap)
        self.live.timeline_state = state
        self.paused['restored'] = not gap.get('notRestored')
        return False

    def _frame(self):
        try:
            return int(self.live.link.ping().get('frame') or 0)
        except Exception:  # noqa: BLE001
            return None


def _rec_time(r):
    return (r[7] << 32) | r[6]


def _names_form(form, spec):
    """Whether a decoded form ({formId, editorId}) is the one spec names (a form id or an EditorID)."""
    if not form or spec is None:
        return False
    text = str(spec).strip()
    try:
        if text.lower().startswith('0x') or (len(text) == 8 and all(c in '0123456789abcdefABCDEF' for c in text)):
            return form.get('formId') == '%08X' % int(text, 16)
    except ValueError:
        pass
    return str(form.get('editorId') or '').lower() == text.lower()


class Timeline:
    """fnv_events timeline, timeline_start, timeline_stop."""

    def __init__(self, live):
        self.live = live

    @property
    def deep(self):
        return _deep(self.live)

    def _hooks(self):
        return {h['label'][len(TL_PREFIX):]: h for h in self.deep.hooks() if h['label'].startswith(TL_PREFIX)}

    @staticmethod
    def _kinds(kinds, default=DEFAULT_KINDS):
        if not kinds:
            return list(default)
        bad = [k for k in kinds if k not in KINDS]
        if bad:
            raise ConvError('BAD_ARGUMENTS', 'Unknown timeline kind(s) %s. Next: use %s.'
                            % (', '.join(bad), ', '.join(KINDS)))
        return list(dict.fromkeys(kinds))

    def start(self, kinds=None, by='call'):
        self.live.in_game()
        state = getattr(self.live, 'timeline_state', None) or {}
        frame = int(self.live.link.ping().get('frame') or 0)
        on, skipped = [], []
        for kind in self._kinds(kinds):
            address, function, proof, nargs, flags, deref = KINDS[kind]
            try:
                h, fresh = install(self.live, self.deep, address, TL_PREFIX + kind, flags, nargs, deref=deref)
                on.append(kind)
                if fresh:
                    state.setdefault('since', {})[kind] = frame
            except HookError as e:
                skipped.append({'kind': kind, 'function': function, 'code': e.code, 'why': str(e)[:200]})
        state.update(startFrame=state.get('startFrame', frame), startedAt=state.get('startedAt', time.time()),
                     by=state.get('by', by))
        state['kinds'] = sorted(set(state.get('kinds') or ()) | set(on))
        self.live.timeline_state = state
        return verdict('Timeline on: %d kinds recorded' % len(on),
                       'Observe-only record hooks; read with fnv_events action=timeline, turn off with '
                       'timeline_stop. %s' % ('Skipped %d kinds (see skipped).' % len(skipped) if skipped else ''),
                       changed=True, kinds=on, skipped=skipped or None, startFrame=state['startFrame'])

    def stop(self, kinds=None):
        hooks = self._hooks()
        removed = []
        for kind in (self._kinds(kinds, default=list(hooks)) if kinds else list(hooks)):
            h = hooks.get(kind)
            if h:
                self.deep.remove(h['id'])
                removed.append(kind)
        if not self._hooks():
            self.live.timeline_state = None
        elif getattr(self.live, 'timeline_state', None):
            self.live.timeline_state['kinds'] = [k for k in self.live.timeline_state.get('kinds') or ()
                                                 if k not in removed]
        return verdict('Timeline off' if removed else 'The timeline was not on',
                       'Removed %d hooks.' % len(removed), changed=bool(removed), removed=removed)

    def overhead(self, hooks=None):
        """Measured calls per frame of each hook since it went on, and the bound on the time they cost."""
        hooks = self._hooks() if hooks is None else hooks
        state = getattr(self.live, 'timeline_state', None) or {}
        frame = int(self.live.link.ping().get('frame') or 0)
        calls = dict(zip(hooks, self.live.u32s([int(h['callsAddress'], 16) for h in hooks.values()]))) if hooks else {}
        rows, total = [], 0.0
        unknown = []
        for kind, h in hooks.items():
            since = (state.get('since') or {}).get(kind, state.get('startFrame'))
            if since is None:
                # The hook was put on by another server process (a restart or --reload): its start frame is not
                # known here, so calls per frame cannot be measured (the counter would be read as one frame's).
                unknown.append(kind)
                rows.append({'kind': kind, 'calls': calls.get(kind), 'frames': None, 'callsPerFrame': None,
                             'noisy': None})
                continue
            frames = max(1, frame - since)
            per = (calls.get(kind) or h.get('calls') or 0) / frames
            total += per
            rows.append({'kind': kind, 'calls': calls.get(kind), 'frames': frames, 'callsPerFrame': round(per, 2),
                         'noisy': per > NOISY_CALLS_PER_FRAME})
        bound_us = round(total * COST_US_BOUND, 1)
        return {'callsPerFrame': round(total, 2), 'boundMicrosecondsPerFrame': bound_us,
                'boundShareAt60fps': round(bound_us / 16667.0, 4), 'perKind': rows,
                'notMeasured': ({'kinds': unknown, 'why': 'put on by another server process: start frame unknown; '
                                 'timeline_stop then timeline_start measures them again'} if unknown else None),
                'noisy': [r['kind'] for r in rows if r['noisy']] or None,
                'how': 'calls counted by the companion since each hook went on (measured); cost bound %g us per '
                       'recorded call (measured about 0.15 us live, so a safe upper bound). '
                       'A noisy kind can be turned off alone: timeline_stop kinds=[...].' % COST_US_BOUND}

    def read(self, since=0, ref=None, quest=None, kinds=None, limit=100, offset=0):
        self.live.in_game()
        hooks = self._hooks()
        if not hooks:
            raise ConvError('TIMELINE_OFF', 'The timeline is not on. Next: fnv_events action=timeline_start (or '
                            'fnv_session start, which turns it on unless fnv.timeline is false).')
        want = set(self._kinds(kinds)) if kinds else None
        if want:
            want |= {'stage_command'} if 'stage' in want else set()
        raw, lost = {}, {}
        for kind, h in hooks.items():
            if want and kind not in want:
                continue
            _, recs, n = self.deep.records(h, max(0, int(h['seq']) - PER_HOOK_READ), PER_HOOK_READ)
            raw[kind] = [r for r in recs if r[22] >= int(since or 0)]
            lost[kind] = n
        rows = self.decode(raw)
        if want:
            rows = [r for r in rows if r['kind'] in want or (r['kind'] == 'stage_command' and 'stage' in want)]
        # An EditorID is looked up first: the game keeps no EditorID for most forms (a plugin's quest decodes with
        # its form id only), so matching the decoded name alone found nothing (live check 2026-11-30).
        ref, quest = self._form_spec(ref), self._form_spec(quest)
        if ref:
            rows = [r for r in rows if _names_form(r.get('subject'), ref) or _names_form(r.get('object'), ref)
                    or _names_form(r.get('target'), ref)]
        if quest:
            rows = [r for r in rows if r['kind'] in ('stage', 'stage_command', 'quest_enabled', 'quest_completed',
                                                     'quest_failed') and _names_form(r.get('subject'), quest)]
        listed = page(rows, limit, offset)
        state = getattr(self.live, 'timeline_state', None) or {}
        gaps = [g for g in state.get('gaps') or () if (g.get('toFrame') or 0) >= int(since or 0)]
        return verdict('%d timeline events%s' % (len(rows), ' since frame %d' % since if since else ''),
                       'Rows in frame order from the observe-only hooks; script and line are exact for a stage a '
                       'script command set, other rows name the calling engine function.',
                       **listed, lost={k: v for k, v in lost.items() if v} or None, kinds=sorted(hooks),
                       gaps=gaps or None, overhead=self.overhead(hooks))

    # ------------------------------------------------------------------ decoding
    def _form_spec(self, spec):
        """spec as a form id when it names a form the game knows (an EditorID, Plugin.esp:LOCALID...), else as given."""
        if not spec:
            return spec
        text = str(spec).strip()
        if text.lower().startswith('0x') or (len(text) == 8 and all(c in '0123456789abcdefABCDEF' for c in text)):
            return spec
        if not hasattr(self.live, 'resolve'):
            return spec
        try:
            return self.live.resolve(text).get('formId') or spec
        except Exception:  # noqa: BLE001 - not found: match the decoded EditorID as before
            return spec

    def decode(self, raw):
        """Rows from {kind: records}: forms named, stage changes joined to the script command that issued them."""
        engine = self.live.engine()
        commands = sorted(raw.get('stage_command', []), key=_rec_time)
        pointers = set()
        for kind, recs in raw.items():
            for r in recs:
                pointers |= {r[3], r[12], r[13], r[14], r[16]}
        pointers.discard(0)
        pointers = {p for p in pointers if 0x00400000 <= p < 0xFFFF0000}
        forms = self._forms(sorted(pointers))
        process_actor = self._process_actors() if raw.get('package') else {}
        controllers = self._controller_actors({r[3] for k in ('combat_stop', 'combat_target') for r in raw.get(k, [])})
        scripts = {}
        used_commands = set()
        rows = []
        for kind, recs in raw.items():
            if kind == 'stage_command':
                continue
            for r in recs:
                row = self._row(kind, r, forms, process_actor, controllers)
                row['caller'] = engine.symbolize(r[5], return_address=True, source=False).get('name')
                if kind == 'stage':
                    cmd = self._issuing(commands, r)
                    if cmd is not None:
                        used_commands.add(cmd[0])
                        row['script'] = self._script(cmd, forms, scripts)
                        row['issuedBy'] = 'script command SetStage'
                rows.append((r[22], _rec_time(r), row))
        for r in commands:
            if r[0] in used_commands:
                continue
            row = {'frame': r[22], 'kind': 'stage_command', 'event': 'SetStage command (no stage change seen)',
                   'subject': forms.get(r[14]), 'script': self._script(r, forms, scripts)}
            rows.append((r[22], _rec_time(r), row))
        rows.sort(key=lambda x: (x[0], x[1]))
        return [row for _, _, row in rows]

    @staticmethod
    def _issuing(commands, r):
        """The command record (same thread) whose run [start, start + elapsed] holds this record's time."""
        t = _rec_time(r)
        for c in commands:
            start = _rec_time(c)
            if c[2] != r[2] or start > t:
                continue
            elapsed = (c[11] << 32) | c[10] if c[1] == 2 else None
            if elapsed is None or t <= start + elapsed:
                return c
        return None

    def _script(self, cmd, forms, cache):
        script, offset = cmd[16], cmd[20]
        out = {'script': forms.get(script), 'ref': forms.get(cmd[14]), 'offset': offset}
        if script not in cache:
            try:
                data_ptr, size = self.live.u32s([script + 0x30, script + 0x20])
                data = self.live.reads([(data_ptr, min(size, 0xFF00))])[0] if data_ptr and size else None
                cache[script] = statement_offsets(data) if data else []
            except Exception:  # noqa: BLE001 - the script may be gone
                cache[script] = []
        starts = cache[script]
        out['statement'] = (sum(1 for s in starts if s <= offset) or None) if starts else None
        out['note'] = 'statement: the compiled statement number (fnv_script_decompile shows the lines)'
        return out

    def _row(self, kind, r, forms, process_actor, controllers):
        this, a0, a1 = r[3], r[12], r[13]
        row = {'frame': r[22], 'kind': kind}
        if kind == 'stage':
            row.update(event='stage set', subject=forms.get(this), value=a0 & 0xFF)
        elif kind == 'quest_enabled':
            row.update(event='quest started' if a0 & 0xFF else 'quest stopped', subject=forms.get(this))
        elif kind in ('quest_completed', 'quest_failed'):
            word_ = 'completed' if kind == 'quest_completed' else 'failed'
            row.update(event='quest %s' % word_ if a0 & 0xFF else 'quest %s cleared' % word_, subject=forms.get(this))
        elif kind == 'activate':
            row.update(event='activate', subject=forms.get(a0), object=forms.get(this))
        elif kind == 'package':
            actor = process_actor.get(this)
            row.update(event='package set', subject=forms.get(actor) if actor else None, object=forms.get(a0),
                       target=forms.get(a1), process=_hex(this))
        elif kind == 'combat_start':
            row.update(event='combat controller made', subject=forms.get(a0), object=forms.get(r[14]))
        elif kind in ('combat_stop', 'combat_target'):
            attacker = controllers.get(this)
            row.update(event='combat stop' if kind == 'combat_stop' else 'combat target set',
                       subject=forms.get(attacker) if attacker else None, object=forms.get(a0), controller=_hex(this))
        elif kind == 'death':
            row.update(event='death', subject=forms.get(this), object=forms.get(a0))
        elif kind in ('cell_attach', 'cell_detach'):
            row.update(event='cell attached' if kind == 'cell_attach' else 'cell detached', subject=forms.get(this))
        elif kind == 'dialogue':
            row.update(event='dialogue started', subject=forms.get(this), object=forms.get(a0))
        elif kind == 'ref_cell':
            row.update(event='parent cell set', subject=forms.get(this), object=forms.get(a0))
        return row

    def _forms(self, pointers):
        if not pointers:
            return {}
        out = {}
        for p, info in zip(pointers, self.live.form_ids(pointers)):
            if info and info.get('formId') and info.get('formType') is not None and 0 < info['formType'] < 0x80:
                out[p] = {'formId': info['formId'], 'type': info['formType']}
        try:
            named = self.deep.describe_forms([v['formId'] for v in out.values()], names=False)
            for v in out.values():
                if (named.get(v['formId']) or {}).get('editorId'):
                    v['editorId'] = named[v['formId']]['editorId']
        except Exception:  # noqa: BLE001 - names are a convenience
            pass
        return out

    def _process_actors(self):
        """{process pointer: actor} for the actors loaded now (MobileObject +0x68)."""
        actors = loaded_actors(self.live, levels=4)
        procs = self.live.u32s([a + 0x68 for a in actors]) if actors else []
        return {p: a for a, p in zip(actors, procs) if p}

    def _controller_actors(self, controllers):
        controllers = sorted(c for c in controllers if c)
        if not controllers:
            return {}
        attackers = self.live.u32s([c + 0xBC for c in controllers])
        return {c: a for c, a in zip(controllers, attackers) if a}


def loaded_actors(live, levels=1, limit=MAX_ACTORS):
    """Actor pointers of the first `levels` process levels (0 = high), from ProcessLists' object array."""
    raw = live.reads([(PROCESS_LISTS, 0x34)])[0]
    if not raw or len(raw) < 0x34:
        return []
    array = struct.unpack_from('<I', raw, 0x08)[0]
    heads, tails = struct.unpack_from('<4I', raw, 0x14), struct.unpack_from('<4I', raw, 0x24)
    out = []
    for level in range(levels):
        h, t = heads[level], tails[level]
        if not array or t < h or t - h > 4096:
            continue
        out += [p for p in live.u32s([array + 4 * i for i in range(h, t)]) if p]
    classes = live.rtti(out) if out else {}
    return [p for p in out if (classes.get(p) or {}).get('class') in ACTOR_CLASSES][:limit]


# ================================================================================== fingerprint
GLOBAL_NAMES = ('frame', 'rngDraws', 'rngIndex', 'daysPassed', 'hour', 'playerX', 'playerY', 'playerZ', 'highActors')


def fingerprint_program(rng_instance, calls_address=None):
    """The sampler items of the per-frame fingerprint (predicate text, one value each)."""
    items = ['frame', '[0x%08X]:u32' % calls_address if calls_address else '0',
             '[0x%08X]:u32' % (rng_instance + RNG_MTI),
             '[[0x%08X]+0x24]:f32' % (CALENDAR + 16), '[[0x%08X]+0x24]:f32' % (CALENDAR + 12),
             '[[0x%08X]+0x30]:f32' % PLAYER, '[[0x%08X]+0x34]:f32' % PLAYER, '[[0x%08X]+0x38]:f32' % PLAYER,
             '[0x%08X]:u32 - [0x%08X]:u32' % (PROCESS_LISTS + 0x24, PROCESS_LISTS + 0x14)]
    return items


def actor_snapshot(live):
    """[{formId, position, health, package}] of the high-process actors, sorted by form id."""
    actors = loaded_actors(live, levels=1)
    if not actors:
        return []
    from .fnv_link import value_of
    infos = live.form_ids(actors)
    pos = live.reads([(a + 0x30, 12) for a in actors])
    ops = [op for a in actors for op in (('eval', hexs('GetAV Health'), word(a)),
                                         ('eval', hexs('GetCurrentPackage'), word(a)))]
    values = [value_of(r) for r in live.link.batch(ops)]
    out = []
    for k, (a, info, p) in enumerate(zip(actors, infos, pos)):
        xyz = list(struct.unpack('<3f', p)) if p and len(p) == 12 else None
        out.append({'formId': (info or {}).get('formId'), 'position': [round(v, 3) for v in xyz] if xyz else None,
                    'health': values[2 * k], 'package': values[2 * k + 1]})
    return sorted(out, key=lambda e: str(e['formId']))


def _differs(a, b):
    if isinstance(a, float) and isinstance(b, float):
        return a != b and not (a != a and b != b)
    return a != b


def compare(run_a, run_b):
    """The first divergence between two fingerprint runs, or none."""
    ga, gb = run_a.get('globals') or {}, run_b.get('globals') or {}
    names = run_a.get('names') or list(GLOBAL_NAMES)
    common = sorted(set(map(int, ga)) & set(map(int, gb)))
    first = None
    for off in common:
        va, vb = ga[str(off)] if str(off) in ga else ga[off], gb[str(off)] if str(off) in gb else gb[off]
        fields = [{'field': names[i] if i < len(names) else 'value%d' % i, 'a': x, 'b': y}
                  for i, (x, y) in enumerate(zip(va, vb)) if i > 0 and _differs(x, y)]
        if fields:
            first = {'offset': off, 'fields': fields}
            break
    actor = None
    sa, sb = run_a.get('actors') or {}, run_b.get('actors') or {}
    snaps = sorted(set(map(int, sa)) & set(map(int, sb)))
    prev = None
    for off in snaps:
        la = {e['formId']: e for e in sa.get(str(off), sa.get(off)) or []}
        lb = {e['formId']: e for e in sb.get(str(off), sb.get(off)) or []}
        diffs = []
        for fid in sorted(set(la) | set(lb), key=str):
            ea, eb = la.get(fid), lb.get(fid)
            if ea is None or eb is None:
                diffs.append({'entity': fid, 'field': 'present', 'a': ea is not None, 'b': eb is not None})
                continue
            for field in ('position', 'health', 'package'):
                if _differs(ea.get(field), eb.get(field)):
                    diffs.append({'entity': fid, 'field': field, 'a': ea.get(field), 'b': eb.get(field)})
        if diffs:
            actor = {'offset': off, 'after': prev, 'differences': diffs[:20]}
            break
        prev = off
    out = {'framesCompared': len(common), 'snapshotsCompared': len(snaps), 'firstFrame': first, 'firstEntity': actor}
    off = first['offset'] if first else (actor['offset'] if actor else None)
    if off is not None:
        da = (run_a.get('draws') or {}).get(str(off)) or {}
        db = (run_b.get('draws') or {}).get(str(off)) or {}
        callers = sorted(set(da) | set(db))
        out['drawsAtFrame'] = {'offset': off, 'a': da or None, 'b': db or None,
                               'differ': [{'caller': c, 'a': da.get(c, 0), 'b': db.get(c, 0)} for c in callers
                                          if da.get(c, 0) != db.get(c, 0)],
                               'complete': not (run_a.get('drawsLost') or run_b.get('drawsLost'))}
    out['same'] = first is None and actor is None
    return out


class Fingerprint:
    """Per-run recorder: a sampler for the per-frame values, the draw hook, actor snapshots taken by the caller."""

    SLOT_PREFERENCE = 15

    def __init__(self, live):
        self.live = live
        self.rng = RngDraws(live)
        self.h = None
        self.own_hook = False
        self.slot = None
        self.start = None
        self.since = 0
        self.draws = {}
        self.lost = 0
        self.actors = {}
        self.notes = []
        self.h_used = False

    def begin(self, frames):
        from .fnv_sampling import FrameSampler, RING_MAX, _SLOT_LOCK
        instance = self.rng.instance()
        try:
            self.h, self.own_hook = self.rng.hook()
        except HookError as e:
            self.h = None
            self.notes.append('no draw hook (%s): draws per frame and callers are null' % e.code)
        self.h_used = self.h is not None
        sampler = FrameSampler(self.live)
        code, _ = sampler._program(fingerprint_program(instance, self.h and int(self.h['callsAddress'], 16)))
        ring = min(RING_MAX, int(frames) + 64)
        with _SLOT_LOCK:
            self.slot = sampler._free_slot()
            out = self.live.link.one('samp', 'set', word(self.slot), word(1), code, 'ff', word(ring))
        if not out.get('ok'):
            self.slot = None
            self.end_hook()
            raise ConvError('SAMPLER_REFUSED', 'The companion refused the fingerprint sampler (%s). Next: fnv_status.'
                            % out.get('error'), out)
        if self.h:
            self.since = int(self.live.u32s([int(self.h['seqAddress'], 16)])[0] or 0)
        if int(frames) + 64 > RING_MAX:
            self.notes.append('the run is longer than the sampler ring (%d frames): early frames are lost' % RING_MAX)

    def set_start(self, frame):
        self.start = int(frame)

    def drain(self):
        if not self.h or self.start is None:
            return
        try:
            self.since, rows, lost = self.rng.drain(self.h, self.since)
        except Exception as e:  # noqa: BLE001 - a lost drain only makes the callers incomplete
            self.lost += 1
            self.notes.append('a draw read failed: %s' % str(e)[:80])
            return
        self.lost += lost
        engine = self.live.engine()
        for frame, caller, _, _ in rows:
            off = str(frame - self.start)
            name = (engine.summary(caller).get('name') if caller in engine.functions else _hex(caller)) \
                if caller else 'helpers only'
            bucket = self.draws.setdefault(off, {})
            bucket[name] = bucket.get(name, 0) + 1

    def snapshot(self, offset):
        try:
            self.actors[str(int(offset))] = actor_snapshot(self.live)
        except Exception as e:  # noqa: BLE001 - a snapshot that fails leaves a gap, said in the notes
            self.notes.append('actor snapshot at %d failed: %s' % (offset, str(e)[:80]))

    def end_hook(self):
        if self.h and self.own_hook:
            self.rng.remove(self.h)
        self.h = None

    def finish(self):
        samples = []
        try:
            if self.slot is not None:
                since = 0
                # Read up to the frame finish was called at. While the game runs (fnv_replay record's stop) the
                # sampler adds one sample a frame and the companion answers once a frame, so "read until a page
                # comes back empty" never ended (live check 2026-11-30: record's stop hung).
                try:
                    end = int(self.live.link.ping().get('frame') or 0)
                except Exception:  # noqa: BLE001 - no end frame: the page count below still ends the loop
                    end = None
                for _ in range(64):
                    page_ = self.live.link.one('samp', 'read', word(self.slot), word(since), word(2000))
                    got = page_.get('samples') or []
                    samples += got
                    if page_.get('dropped'):
                        self.notes.append('the sampler dropped %s samples' % page_['dropped'])
                    if not got or page_.get('next', since) == since:
                        break
                    if end is not None and int(got[-1].get('frame') or 0) >= end:
                        break
                    since = page_['next']
        finally:
            if self.slot is not None:
                try:
                    self.live.link.one('samp', 'clear', word(self.slot))
                except Exception:  # noqa: BLE001
                    pass
            self.drain()
            self.end_hook()
        start = self.start or 0
        glob = {}
        for s in samples:
            values = s.get('values') or []
            if not self.h_used and len(values) > 1:
                values = [values[0], None] + values[2:]
            glob[str(int(s['frame']) - start)] = values
        return {'names': list(GLOBAL_NAMES), 'globals': glob, 'draws': self.draws if self.h_used else None,
                'drawsLost': self.lost, 'actors': self.actors, 'notes': self.notes, 'startFrame': start}


FACT_KEYS = tuple(DETERMINISM_FACTS)
