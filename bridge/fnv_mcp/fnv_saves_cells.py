"""Saves, scripts and cells (TOOL-BUILD-PLAN task 4): new actions on existing tools, built from the engine's own rules.

  fnv_script_instances action=why   read  the first gate of TES::RunScripts that stops a quest's or ref's script
  fnv_test_save action=gate         read  which condition of TESSaveLoadGame::GetSavingAllowed refuses a save now
  fnv_cell_grid action=reset        read  will this cell reset on its next load (HandleExpiredReferences); force=true
                                    act   marks it for reset with the console's ResetInterior (journaled, undoable)
  fnv_cell_grid action=stream       read  cell-load tasks still alive, labelled the way their GetDescription does
  fnv_form action=pending           read  the change flags the running game holds for a form, by name
  fnv_form_live_diff plugin=        read  every record of a plugin against memory, worst first

Every address, offset and rule is in fnv_facts.FACTS with its proof status; all are live: pending until the check
list docs/history/livecheck-nt-saves-cells.md has been run.
"""
import struct

from .fnv_conv import ConvError, page, resolve_ref, verdict
from .fnv_facts import FACTS
from .fnv_live import LiveError, undo_op

QUEST_TYPE, SCRIPT_TYPE, CELL_TYPE = 0x47, 0x11, 0x39
ACTOR_BASE_TYPES = {0x2A: 'NPC_', 0x2B: 'CREA'}
REF_TYPES = {0x3A: 'REFR', 0x3B: 'ACHR', 0x3C: 'ACRE', 0x3D: 'PMIS', 0x3E: 'PGRE', 0x3F: 'PBEA', 0x40: 'PFLA'}
FORM_SIGNATURES = {0x06: 'GLOB', 0x07: 'CLAS', 0x08: 'FACT', 0x11: 'SCPT', 0x39: 'CELL', 0x45: 'INFO', 0x47: 'QUST',
                   0x49: 'PACK', 0x55: 'FLST', **REF_TYPES}
FORM_DELETED, FORM_DISABLED, FORM_TEMPORARY = 0x20, 0x800, 0x4000
RECORD_PERSISTENT = 0x400                   # a REFR record flag: the ref is always in memory, whatever cell is loaded
RECORD_INITIALLY_DISABLED = 0x800           # a REFR record flag: the ref starts disabled (same bit as the form's)
PLUGIN_DIFF_MAX = 2000                      # records compared per plugin= call (each costs companion round trips)
ACTOR_REF_TYPES = ('ACHR', 'ACRE')
PLACED_TYPES = ('REFR', 'ACHR', 'ACRE', 'PGRE', 'PMIS')
EXTRA_SCRIPT, EXTRA_DETACH_TIME, EXTRA_ZONE = 0x0D, 0x0B, 0x74
LIFE_STATES = {0: 'alive', 1: 'dying', 2: 'dead', 3: 'unconscious', 4: 'reanimate', 5: 'restrained',
               6: 'essential unconscious'}
STREAM_SCAN_CAP = 300                       # ObjectTools.find's object cap
TASK_LABEL = 'ExteriorCellLoaderTask for cell ( %i, %i )'      # the format string of GetDescription 0x00527DF0
CELL_TASK_CLASSES = ('ExteriorCellLoaderTask', 'BGSTerrainChunkLoadTask', 'BGSDistantObjectBlockLoadTask',
                     'BGSDistantTreeBlockLoadTask')

_A = {name: FACTS[name].get('address') for name in FACTS}
_O = {name: FACTS[name].get('offset') for name in FACTS}


def _u32(raw, at):
    return struct.unpack_from('<I', raw, at)[0] if raw is not None and len(raw) >= at + 4 else None


def _f32(raw, at):
    return struct.unpack_from('<f', raw, at)[0] if raw is not None and len(raw) >= at + 4 else None


def read_extras(live, list_base, limit=120):
    """{extra type: (node, field u32 at +0x0C, u32 at +0x10)} of a BaseExtraList at list_base."""
    node = live.u32s([list_base + 4])[0]
    out, seen = {}, set()
    while node and node not in seen and len(seen) < limit:
        seen.add(node)
        raw = live.reads([(node, 0x14)])[0]
        if raw is None:
            break
        out.setdefault(raw[4], (node, _u32(raw, 0x0C), _u32(raw, 0x10)))
        node = _u32(raw, 8)
    return out


DETACH_FORCED = 0xFFFFFFFF


@undo_op('cell_detach', repeatable=True)
def _undo_cell_detach(live, entry, undo):
    """Write a cell's old detach time back over the -1 ResetInterior set, only into the same live object: the cell
    must still resolve to the pointer it had, and the ExtraDetachTime node is found again in its extra list now (the
    node read at reset time may be freed once the cell resets, reloads or a save loads)."""
    cell = undo['cell']
    try:
        r = live.resolve(cell)
    except LiveError as e:
        if e.code not in ('REF_NOT_FOUND', 'FORM_NOT_FOUND', 'NOT_FOUND'):
            raise
        return {'undone': False, 'reason': 'cell %s is not in memory now: nothing written' % cell}
    if r['ptr'] != int(undo['cellPtr'], 16):
        return {'undone': False, 'reason': 'cell %s is another object now (0x%08X, was %s): nothing written'
                % (cell, r['ptr'], undo['cellPtr'])}
    if (live.form_ids([r['ptr']])[0] or {}).get('formType') != CELL_TYPE:
        return {'undone': False, 'reason': '%s is no longer a cell at that address: nothing written' % cell}
    found = read_extras(live, r['ptr'] + _O['TESObjectCELL.extraList']).get(EXTRA_DETACH_TIME)
    if not found:
        return {'undone': False, 'reason': 'cell %s has no detach time now (it is loaded, or it has already reset): '
                'nothing to undo, nothing written' % cell}
    node, value, _ = found
    if value != DETACH_FORCED:
        return {'undone': False, 'reason': 'the detach time of %s is %s, not the -1 ResetInterior set: the cell has '
                'already reset or detached again; nothing to undo' % (cell, value)}
    live.link.write(node + 0x0C, struct.pack('<I', int(undo['old'])))
    return {'changeSeen': True}


def _gate(name, passed, value=None, note=None):
    return {'gate': name, 'passed': passed, 'value': value, 'note': note}


def first_failing(gates):
    return next((g for g in gates if g['passed'] is False), None)


# ===================================================================================== pure rules (tested alone)
def saving_allowed(life_state, ai_bytes, start_menu_flags, key, stack):
    """GetSavingAllowed 0x008616F0, condition by condition. stack: the 10 enter-stack ids (InterfaceManager +0x114).
    Returns (allowed or None, [condition rows]); a condition that could not be read is passed None."""
    rows = []
    rows.append(_gate('player not dying or dead (life state 1, 2)',
                      None if life_state is None else life_state not in (1, 2),
                      {'lifeState': life_state, 'name': LIFE_STATES.get(life_state)}))
    rows.append(_gate('player not under AI control',
                      None if ai_bytes is None else not any(ai_bytes), list(ai_bytes) if ai_bytes is not None else None))
    pause = None if start_menu_flags is None else bool(start_menu_flags & 1)
    top = entry0 = None
    if key is not None and stack is not None:
        if not key:
            top = entry0 = 0
        else:
            n = next((i for i, s in enumerate(stack) if not s), len(stack))
            top = stack[9] if n >= 10 else (0 if n == 0 else stack[n - 1])
            entry0 = stack[0]
    rows.append(_gate('start menu flag 1 (pause menu) lets the save through at once', None if pause is None else True,
                      {'flag1': pause}, 'not a refusal: when set, the two menu tests below are skipped'))
    skipped = 'skipped: the pause menu flag lets the save through' if pause else None
    rows.append(_gate('top menu id is 0 or 3', None if top is None else (pause or top in (0, 3)), top, skipped))
    rows.append(_gate('menu mode type (menu stack entry 0) is 0 or 3', None if entry0 is None else
                      (pause or entry0 in (0, 3)), entry0, skipped))
    refusals = [r for r in rows if r['passed'] is False]
    if refusals:
        return False, rows
    if any(r['passed'] is None for i, r in enumerate(rows) if i < 2) or (not pause and any(
            r['passed'] is None for r in rows[3:])):
        return None, rows
    return True, rows


def reset_rule(detach, now, hours, zone):
    """TESObjectCELL::HandleExpiredReferences 0x0054DF30 for the refs that use the cell's own encounter zone.
    zone: None (no zone) or {'isDefault', 'level', 'neverResets', 'detach', 'resetStamp'}. Returns
    {'resets', 'why', 'respawnTimerPassed'}."""
    if detach is None or now is None or hours is None:
        return {'resets': None, 'why': 'the detach time, the game hours or iHoursToRespawnCell could not be read',
                'respawnTimerPassed': None}
    if detach == 0:
        return {'resets': False, 'why': 'detach time 0: the cell was never left since it was loaded or reset',
                'respawnTimerPassed': False}
    if detach == 0xFFFFFFFF:
        return {'resets': True, 'why': 'detach time -1: marked for reset (ResetInterior)', 'respawnTimerPassed': True}
    elapsed = (now - detach) & 0xFFFFFFFF
    passed = elapsed > hours
    if zone is None:
        return {'resets': passed, 'why': '%d game hours since the cell was left, %s iHoursToRespawnCell %d (no '
                'encounter zone)' % (elapsed, 'more than' if passed else 'not more than', hours),
                'respawnTimerPassed': passed}
    should = zone_should_reset(zone, now, hours)
    if not should['resets']:
        return {'resets': False, 'why': 'its encounter zone does not reset: %s' % should['why'],
                'respawnTimerPassed': passed}
    stamp = zone.get('resetStamp') or 0
    resets = bool(stamp) and detach < stamp
    return {'resets': resets, 'why': ('the zone reset at hour %d, after the cell was left at hour %d' % (stamp, detach))
            if resets else ('the zone has no reset stamp after the cell was left (stamp %d, cell left at hour %d)'
                            % (stamp, detach)), 'respawnTimerPassed': passed}


def zone_should_reset(zone, now, hours):
    """BGSEncounterZone::ShouldReset 0x005262A0."""
    if zone.get('isDefault') or not zone.get('level'):
        return {'resets': True, 'why': 'the default zone or a zone of level 0 always resets'}
    if zone.get('neverResets'):
        return {'resets': False, 'why': 'the zone has the never-resets flag'}
    since = zone.get('detach') or 0
    if not since:
        return {'resets': False, 'why': 'the zone was never detached (+0x20 is 0)'}
    elapsed = (now - since) & 0xFFFFFFFF
    if elapsed <= hours:
        return {'resets': False, 'why': 'only %d game hours since the zone was left (needs more than %d)'
                % (elapsed, hours)}
    return {'resets': True, 'why': '%d game hours since the zone was left (more than %d)' % (elapsed, hours)}


class SavesCellsTools:
    def __init__(self, agent, data=None, social=None, object_finder=None):
        self.agent = agent
        self.data = data
        self.social = social
        self.object_finder = object_finder      # class name -> [pointers] (fnv_object find); set by the registration

    @property
    def live(self):
        return self.agent.live

    # ------------------------------------------------------------------ helpers
    def _extras(self, list_base, limit=120):
        return read_extras(self.live, list_base, limit)

    def _quests(self):
        dh = self.live.u32s([self.agent.DATA_HANDLER])[0]
        return self.live.walk_list(dh + 0x118, 4000) if dh else []

    def _script_gates(self, script_ptr, quest):
        raw = self.live.reads([(script_ptr, 0x40)])[0]
        size = _u32(raw, 0x20)
        gates = [_gate('the script has compiled code (header dataSize > 4)', None if size is None else size > 4, size,
                       'Script::Run returns at once for an empty or uncompiled script')]
        left = _f32(raw, 0x38)
        if quest and raw is not None and raw[0x28]:
            gates.append(_gate('quest script delay has run out', True, round(left, 3) if left is not None else None,
                               'not a refusal: while above 0 the script waits; it runs when this reaches 0'
                               if left and left > 0 else None))
        return gates

    def _target(self, of):
        r = resolve_ref(self.live, of)
        head = self.live.form_ids([r['ptr']])[0] or {}
        return r, head

    # ================================================================== fnv_script_instances why
    def script_why(self, of):
        if not of:
            raise ConvError('BAD_ARGUMENTS', 'why needs of: a quest, a reference or a script')
        self.live.in_game()
        flag = self.live.reads([(_A['Script::GetProcessScripts.flag'], 1)])[0]
        running = bool(flag[0]) if flag else None
        global_gate = _gate('scripts are on (Script::GetProcessScripts)', running, running,
                            'off after ToggleScripts or fnv_script_debug freeze; then no script runs at all')
        r, head = self._target(of)
        kind = head.get('formType')
        if kind == SCRIPT_TYPE:
            return self._why_script(r, global_gate)
        if kind == QUEST_TYPE:
            target, gates = self._why_quest(r['ptr'])
        else:
            target, gates = self._why_ref(r['ptr'], head)
        return self._why_answer(r, target, [global_gate] + gates)

    def _why_answer(self, r, target, gates):
        fail = first_failing(gates)
        unknown = [g['gate'] for g in gates if g['passed'] is None]
        if fail:
            text = '%s does not run: %s fails' % (r['formId'], fail['gate'])
            reason = fail.get('note') or 'The first gate of TES::RunScripts that fails, in the order the engine tests them.'
        else:
            text = '%s passes every gate the tool reads: the engine runs it each frame' % r['formId']
            reason = ('Then the cause is inside the script: a begin block that never matches (fnv_script_trace), a '
                      'return before the line, or a condition. ' + ('Not read: %s.' % '; '.join(unknown)
                                                                    if unknown else ''))
        return verdict(text, reason, target=target, gates=gates, firstFailing=fail['gate'] if fail else None,
                       uses=['TES::RunScripts 0x00455490', 'TESObjectCELL::RunScripts 0x0054C740',
                             'TESObjectREFR::RunScript 0x00565870', 'Script::Run 0x005AC1E0 (fnv_facts)'])

    def _why_quest(self, ptr):
        raw = self.live.reads([(ptr, 0x64)])[0]
        listed = ptr in set(self._quests())
        flags, script, locals_ = (raw[0x3C] if raw else None), _u32(raw, 0x1C), _u32(raw, 0x5C)
        gates = [_gate('the quest is in the data handler quest list', listed, None,
                       'TES::RunScripts runs only quests on that list'),
                 _gate('the quest is running (enabled flag, StartQuest)', None if flags is None else bool(flags & 1),
                       flags, 'start it with StartQuest or the Start Game Enabled flag'),
                 _gate('the quest has a script', None if script is None else bool(script),
                       (self.live.form_ids([script])[0] or {}).get('formId') if script else None)]
        if script:
            gates += self._script_gates(script, True)
        target = {'kind': 'quest', 'formId': (self.live.form_ids([ptr])[0] or {}).get('formId'),
                  'hasLocals': bool(locals_) if locals_ is not None else None}
        return target, gates

    def _why_ref(self, ptr, head):
        raw = self.live.reads([(ptr, 0x70)])[0]
        flags = _u32(raw, 0x08)
        base = _u32(raw, 0x20)
        cell = _u32(raw, _O['TESObjectREFR.parentCell'])
        render = _u32(raw, FACTS['TESObjectCELL.RunScripts.3dOrDisabled']['renderState'])
        node = self.live.u32s([render + 0x14])[0] if render else 0
        base_head = (self.live.form_ids([base])[0] or {}) if base else {}
        extras = self._extras(ptr + FACTS['TESObjectREFR.extraList']['offset'])
        script = (extras.get(EXTRA_SCRIPT) or (None, None, None))[1]
        player = self.live.u32s([0x011DEA3C])[0]
        gates = [_gate('the reference is not deleted', None if flags is None else not flags & FORM_DELETED,
                       '0x%08X' % flags if flags is not None else None),
                 _gate('the reference has a base form', None if base is None else bool(base), base_head.get('formId')),
                 _gate('the reference carries a script (ExtraScript)', bool(script),
                       (self.live.form_ids([script])[0] or {}).get('formId') if script else None,
                       'an object script runs on a reference only through its ExtraScript (the base\'s script is '
                       'copied there when the reference loads)')]
        if script:
            gates += self._script_gates(script, False)
        if ptr == player:
            gates.append(_gate('the player runs last in TES::RunScripts on its own', True))
        else:
            gates += self._cell_gates(ptr, cell)
            gates.append(_gate('the reference has 3D or is disabled (the cell walk skips the rest)',
                               bool(node) or bool((flags or 0) & FORM_DISABLED),
                               {'has3D': bool(node), 'disabled': bool((flags or 0) & FORM_DISABLED)},
                               'TESObjectCELL::RunScripts runs a reference only when Get3D or GetDisabled is true'))
        if base_head.get('formType') in ACTOR_BASE_TYPES:
            gates.append(_gate('actor gate: not (log date set, process level 0 and no 3D)', None,
                               {'has3D': bool(node)}, 'not read: the log date has no known layout; an actor with 3D '
                               'always passes'))
        target = {'kind': 'ref', 'formId': head.get('formId'), 'base': base_head.get('formId'),
                  'cell': (self.live.form_ids([cell])[0] or {}).get('formId') if cell else None}
        return target, gates

    def _cell_gates(self, ref, cell):
        if not cell:
            return [_gate('the reference is in a cell', False, None, 'no parent cell: nothing runs its script')]
        tes = self.live.u32s([self.agent.TES])[0]
        interior = self.live.u32s([tes + 0x34])[0] if tes else None
        loaded = self.agent.loaded_cells()
        state = self.live.reads([(cell + _O['TESObjectCELL.IsAttached'], 1)])[0]
        state = state[0] if state else None
        if interior:
            in_place = cell == interior
            names = self.live.form_ids([cell, interior])
            where = _gate('the reference is in the current interior (only it runs while inside)', in_place,
                          {'cell': (names[0] or {}).get('formId'), 'currentInterior': (names[1] or {}).get('formId')},
                          'the player is in another interior: refs elsewhere run only once their cell is loaded '
                          'again')
        else:
            in_place = cell in loaded and state == 6
            where = _gate('the reference is in an attached cell of the loaded grid', in_place,
                          {'inGrid': cell in loaded, 'state': state},
                          'TES::RunScripts runs only grid cells whose state is 6 (attached)')
        data = self.live.u32s([cell + FACTS['TESObjectCELL.loadedData.scriptedRefs']['offset']])[0]
        items = self.live.walk_list(data + 0x4C, 4000) if data else []
        listed = ref in set(items)
        return [where, _gate("the reference is on its cell's scripted-reference list", listed if data else
                             (False if in_place else None),
                             {'listLength': len(items)} if data else {'loadedData': None},
                             'the list at loaded data +0x4C is the one the cell walk reads; a cell with no loaded '
                             'data runs nothing')]

    def _why_script(self, r, global_gate):
        ptr = r['ptr']
        quests = self._quests()
        raws = self.live.reads([(q + 0x1C, 4) for q in quests]) if quests else []
        users = [q for q, raw in zip(quests, raws) if _u32(raw, 0) == ptr]
        if users:
            target, gates = self._why_quest(users[0])
            target['carriers'] = len(users)
            return self._why_answer(r, target, [global_gate] + gates)
        refs = []
        for c in self.agent.loaded_cells():
            data = self.live.u32s([c + 0xC4])[0]
            for p in (self.live.walk_list(data + 0x4C, 2000) if data else []):
                if (self._extras(p + FACTS['TESObjectREFR.extraList']['offset']).get(EXTRA_SCRIPT) or (0, 0, 0))[1] == ptr:
                    refs.append(p)
        if refs:
            head = self.live.form_ids([refs[0]])[0] or {}
            target, gates = self._why_ref(refs[0], head)
            target['carriers'] = len(refs)
            return self._why_answer(r, target, [global_gate] + gates)
        return verdict('%s does not run: no quest and no reference in the loaded cells carries it' % r['formId'],
                       'A script runs only through a quest (its SCRI) or a reference\'s ExtraScript. Next: check the '
                       'record\'s SCRI with fnv_record, or ask about the quest or reference itself.',
                       target={'kind': 'script', 'formId': r['formId'], 'carriers': 0},
                       gates=[global_gate, _gate('a quest or a loaded reference carries the script', False)],
                       firstFailing='a quest or a loaded reference carries the script')

    # ================================================================== fnv_test_save gate
    def save_gate(self):
        self.live.in_game()
        live = self.live
        player, im, start = live.u32s([0x011DEA3C, _A['InterfaceManager.enterStack'], _A['StartMenu.flags']])
        praw = live.reads([(player + 0x108, 4), (player + 0x798, 4)]) if player else [None, None]
        life = _u32(praw[0], 0)
        ai = praw[1]
        flags = live.u32s([start + 0x1A8])[0] if start else 0
        key = stack = None
        if im:
            raw = live.reads([(im, 1), (im + 0x114, 40)])
            key = raw[0][0] if raw[0] else None
            stack = list(struct.unpack('<10I', raw[1])) if raw[1] else None
        else:
            key, stack = 0, [0] * 10
        allowed, rows = saving_allowed(life, ai, flags, key, stack)
        fail = first_failing(rows)
        if allowed is False:
            text, reason = 'The game refuses to save now: %s fails' % fail['gate'], (
                'TESSaveLoadGame::GetSavingAllowed tests these in order; SaveGame (and fnv_test_save save) does '
                'nothing while one fails. Next: close the menu, leave dialogue or VATS, or wait until the player '
                'is controllable.')
        elif allowed is None:
            text, reason = 'Saving is probably allowed; one condition could not be read', 'See conditions.'
        else:
            text, reason = 'Saving is allowed now', 'Every condition of GetSavingAllowed passes.'
        return verdict(text, reason, allowed=allowed, conditions=rows, firstFailing=fail['gate'] if fail else None,
                       uses=['TESSaveLoadGame::GetSavingAllowed 0x008616F0 (proven)', 'life state +0x108',
                             'AI control +0x798', 'StartMenu 0x011DAAC0 flags +0x1A8',
                             'InterfaceManager 0x011D8A80 enter stack +0x114'])

    # ================================================================== fnv_cell_grid reset
    def _cell(self, spec):
        if spec in (None, '', 'here', 'current'):
            spec = None
            cell = self.live.u32s([0x011DEA3C])[0]
            cell = self.live.u32s([cell + _O['TESObjectREFR.parentCell']])[0] if cell else None
            if not cell:
                raise LiveError('NO_CELL', 'The player has no parent cell')
            head = self.live.form_ids([cell])[0] or {}
            return {'ptr': cell, 'formId': head.get('formId')}, head
        r, head = self._target(spec)
        if head.get('formType') != CELL_TYPE:
            raise ConvError('NOT_A_CELL', '%s is not a cell (form type %s). Next: give the cell EditorID or form id, '
                            'or leave cell out for the player\'s cell.' % (spec, head.get('formType')))
        return r, head

    def cell_reset(self, cell=None, force=False):
        self.live.in_game()
        live = self.live
        r, head = self._cell(cell)
        ptr = r['ptr']
        extras = self._extras(ptr + _O['TESObjectCELL.extraList'])
        detach_node, detach, _ = extras.get(EXTRA_DETACH_TIME) or (None, 0, None)
        days = live.values(['GameDaysPassed'])[0]
        now = int(days * 24) if isinstance(days, (int, float)) else None
        hours = live.u32s([_A['iHoursToRespawnCell'] + 4])[0]
        zone_ptr = (extras.get(EXTRA_ZONE) or (None, None, None))[1]
        source = 'cell' if zone_ptr else None
        if not zone_ptr:
            world = live.u32s([ptr + _O['TESObjectCELL.worldspace']])[0]
            zone_ptr = live.u32s([world + 0xD0])[0] if world else None
            source = 'worldspace' if zone_ptr else None
        zone = None
        if zone_ptr:
            default = live.u32s([_A['BGSEncounterZone']])[0]
            zraw = live.reads([(zone_ptr, 0x30)])[0]
            zone = {'formId': (live.form_ids([zone_ptr])[0] or {}).get('formId'), 'from': source,
                    'isDefault': zone_ptr == default, 'level': struct.unpack_from('<H', zraw, 0x2C)[0] if zraw else None,
                    'neverResets': bool(zraw[0x1E] & 1) if zraw else None, 'detach': _u32(zraw, 0x20),
                    'attach': _u32(zraw, 0x24), 'resetStamp': _u32(zraw, 0x28)}
        rule = reset_rule(detach if detach_node else 0, now, hours, zone)
        out = {'cell': head.get('formId'), 'detachTime': detach if detach_node else 0, 'gameHoursNow': now,
               'hoursSinceDetach': ((now - detach) & 0xFFFFFFFF) if detach_node and now is not None and detach not in
               (0, 0xFFFFFFFF) else None, 'iHoursToRespawnCell': hours, 'encounterZone': zone, 'rule': rule,
               'uses': ['TESObjectCELL::HandleExpiredReferences 0x0054DF30', 'GetDetachTime 0x00546AF0',
                        'GetEncounterZone 0x00546C20', 'BGSEncounterZone::ShouldReset 0x005262A0',
                        'GetHoursToRespawnCell 0x00526100']}
        if force:
            return self._force_reset(r, head, detach_node, detach, out)
        state = {True: 'resets', False: 'does not reset', None: 'may reset'}[rule['resets']]
        return verdict('%s %s on its next load' % (head.get('formId'), state), rule['why'] + '. A loaded cell resets '
                       'only when it is loaded again after the player leaves.', **out)

    def _force_reset(self, r, head, node, old, out):
        live = self.live
        name = None
        if self.data is not None:
            try:
                name = self.data.record_show(head['formId'], all_versions=False, max_bytes=8).get('editorId')
            except Exception:  # noqa: BLE001 - a cell made at run time has no record
                name = None
        name = name or head.get('formId')
        live.changing('cell reset')
        undo = ({'op': 'cell_detach', 'cell': head.get('formId'), 'cellPtr': '0x%08X' % r['ptr'], 'old': old}
                if node and old != DETACH_FORCED else None)
        entry = live.journal.add({'kind': 'cell_reset', 'state': 'pending', 'cell': head.get('formId'), 'undo': undo})
        result = live.console('ResetInterior %s' % name)
        if not result.get('accepted'):
            live.journal.mark_undone([entry['id']])
            raise LiveError('CALL_REJECTED', 'The game rejected ResetInterior %s: %s. Next: give the cell by its '
                            'EditorID (ResetInterior takes interiors), or check fnv_cell_grid action=reset without force.'
                            % (name, result.get('output')), result)
        live.journal.confirm(entry['id'], {'accepted': True})
        after = self._extras(r['ptr'] + _O['TESObjectCELL.extraList']).get(EXTRA_DETACH_TIME)
        out.update(forced=True, detachTimeAfter=after[1] if after else None, journalId=entry['id'],
                   undoable=bool(undo))
        return verdict('%s is marked to reset on its next load' % head.get('formId'),
                       'ResetInterior (Cmd_ResetInterior_Execute, proven) set its detach time to -1. Leave the cell and '
                       'come back (or load it again): HandleExpiredReferences then resets it (actors, doors, the '
                       'containers that respawn); items moved by hand are not put back. %s' % (
                           'fnv_undo writes the old detach time back while the cell is the same object and still '
                           'marked; after the reset there is nothing to undo.' if undo else
                           'Not undoable: the cell had no detach time before, or was already marked.'), **out)

    # ================================================================== fnv_cell_grid stream
    def cell_stream(self, limit=500, offset=0):
        self.live.in_game()
        if self.object_finder is None:
            raise ConvError('NO_FINDER', 'stream needs the pool scanner (fnv_object find)')
        rows, counts, truncated = [], {}, []
        for cls in CELL_TASK_CLASSES:
            try:
                found = self.object_finder(cls)
            except ConvError:
                counts[cls] = None           # not in the RTTI, or not scannable: unknown, not 0
                continue
            counts[cls] = len(found)
            if len(found) >= STREAM_SCAN_CAP:
                truncated.append(cls)
            if cls != 'ExteriorCellLoaderTask':
                rows += [{'task': '0x%08X' % p, 'class': cls, 'label': cls, 'state': None, 'pending': None}
                         for p in found]
                continue
            raws = self.live.reads([(p, 0x20) for p in found]) if found else []
            datas = [_u32(raw, 0x1C) for raw in raws]
            loads = self.live.reads([(d, 0x14) for d in datas if d]) if any(datas) else []
            loads = iter(loads)
            for p, raw, d in zip(found, raws, datas):
                load = next(loads) if d else None
                x, y = (struct.unpack_from('<ii', load, 0) if load else (None, None))
                cell = _u32(load, 0x0C)
                rows.append({'task': '0x%08X' % p, 'class': cls,
                             'label': TASK_LABEL % (x, y) if load else None, 'cellXY': [x, y] if load else None,
                             'state': _u32(raw, 0x0C), 'cell': (self.live.form_ids([cell])[0] or {}).get('formId')
                             if cell else None, 'loaded': bool(load[0x10]) if load else None,
                             'pending': (not load[0x10]) if load else None})
        rows.sort(key=lambda row: (row['pending'] is not True, row['class']))
        pending = sum(1 for row in rows if row['pending'])
        return verdict('%d cell-load task%s alive, %d not loaded yet' % (len(rows), '' if len(rows) == 1 else 's',
                                                                          pending),
                       'Live task objects found in the pools by class (fnv_object find). ExteriorCellLoaderTask rows '
                       'carry the label its GetDescription prints and the loaded byte of its load data; the other '
                       'classes are counted only (no known layout). state is the raw task state (+0x0C). The scan '
                       'reads pool blocks only (tasks in the general heap are missed) and stops at %d objects per '
                       'class, so an empty list is not proof that nothing is pending.' % STREAM_SCAN_CAP,
                       countsByClass=counts, truncatedClasses=truncated, **page(rows, limit, offset))

    # ================================================================== fnv_form pending
    def form_pending(self, form):
        from .fnv_save import flag_names
        self.live.in_game()
        live = self.live
        r, head = self._target(form)
        fid = int(head['formId'], 16)
        sig = FORM_SIGNATURES.get(head.get('formType'))
        if sig is None and self.data is not None and fid < 0xFF000000:
            try:
                sig = self.data.record_show(head['formId'], all_versions=False, max_bytes=8).get('type')
            except Exception:  # noqa: BLE001
                sig = None
        game = live.u32s([_A['BGSSaveLoadGame.formChanges']])[0]
        changes = live.u32s([game])[0] if game else None
        record, flags = None, None
        if changes:
            raw = live.reads([(changes + 4, 12)])[0]
            size, buckets = _u32(raw, 0), _u32(raw, 4)
            if size and buckets:
                item = live.u32s([buckets + 4 * (fid % size)])[0]
                seen = set()
                while item and item not in seen and len(seen) < 1000:
                    seen.add(item)
                    nxt, key, value = struct.unpack('<III', live.reads([(item, 12)])[0] or b'\0' * 12)
                    if key == fid:
                        record = value
                        break
                    item = nxt
        if record:
            flags = live.u32s([record])[0]
        temporary = bool(head.get('flags', 0) & FORM_TEMPORARY)
        deleted = bool(head.get('flags', 0) & FORM_DELETED)
        writes = None if flags is None and changes is None else bool(flags) and not temporary and not (
            deleted and fid < 0xFF000000)
        names = flag_names(sig or 'MISC', flags) if flags else []
        if changes is None:
            text = 'The change map could not be read'
        elif not flags:
            text = '%s has no change flags: the next save writes nothing for it' % head['formId']
        else:
            text = '%s has change flags %s: %s' % (head['formId'], ', '.join(names) or '0x%X' % flags,
                                                     'the next save writes it' if writes else 'not written')
        return verdict(text, 'The flags in BGSSaveLoadGame\'s change map, the set the next save writes for this form '
                       '(ShouldSaveForm also skips temporary forms and deleted plugin forms). Names as fnv_save_inspect '
                       'shows them in a save.', form=head['formId'], type=sig,
                       flags='0x%08X' % flags if flags is not None else None, changed=names, temporary=temporary,
                       deleted=deleted, writtenAtNextSave=writes, changeRecord='0x%08X' % record if record else None,
                       uses=['g_BGSSaveLoadGame 0x011DDF38 m_pFormChangesMap +0', 'NiTPointerMap buckets (formID % size)',
                             'GetChangeFlagName 0x0083FEF0 names (fnv_save)'])

    # ================================================================== fnv_form_live_diff plugin=
    def plugin_live_diff(self, plugin, limit=50, offset=0):
        self.live.in_game()
        if self.data is None or self.social is None:
            raise LiveError('NO_DATA', 'Plugin records are not available. Next: fnv_record index builds the record '
                            'index, then call again.')
        records, start = [], 0
        while len(records) <= PLUGIN_DIFF_MAX:      # one record past the cap says the plugin has more
            found = self.data.record_find(plugin=plugin, limit=1000, offset=start)['results']
            records += found
            if len(found) < 1000:
                break
            start += 1000
        truncated = len(records) > PLUGIN_DIFF_MAX
        records = records[:PLUGIN_DIFF_MAX]
        self._attached = self._attached_cells()
        rows = [self._plugin_row(plugin, rec) for rec in records]
        order = {'missing': 0, 'changed': 1, 'overridden': 2, 'not loaded': 3, 'not compared': 4, 'same': 5}
        rows.sort(key=lambda row: (order.get(row['status'], 6), row['formId'] or ''))
        counts = {}
        for row in rows:
            counts[row['status']] = counts.get(row['status'], 0) + 1
        bad = counts.get('missing', 0) + counts.get('changed', 0)
        reason = ('Each record against memory now, worst first: missing (not in the game), changed (fields or a placed '
                  'reference moved, disabled or deleted), overridden (a later plugin wins), not loaded (a reference '
                  'of a cell that is not attached: not in memory, or in memory and as the file), not compared (no '
                  'field the tool reads), same. Actors move by themselves: their position is shown, never counted '
                  'as a change.')
        if truncated:
            reason += (' Only the first %d records were compared (the plugin has more). Next: fnv_form_live_diff '
                       'form=<id> for one record, or fnv_crawl for a whole plugin.' % PLUGIN_DIFF_MAX)
        return verdict('%d of %d records of %s%s differ from the file or are missing' % (
                           bad, len(rows), plugin, ' compared' if truncated else ''), reason,
                       plugin=plugin, counts=counts, truncated=truncated, recordsCompared=len(rows),
                       **page(rows, limit, offset))

    def _attached_cells(self):
        """The cells whose references run now: the current interior, else the grid cells in state 6 (attached).
        None when they cannot be read."""
        try:
            tes = self.live.u32s([self.agent.TES])[0]
            interior = self.live.u32s([tes + 0x34])[0] if tes else None
            if interior:
                return {interior}
            cells = list(self.agent.loaded_cells())
            states = self.live.reads([(c + _O['TESObjectCELL.IsAttached'], 1) for c in cells]) if cells else []
            return {c for c, st in zip(cells, states) if st and st[0] == 6}
        except Exception:  # noqa: BLE001 - unknown: rows say nothing about their cell
            return None

    def _record_flags(self, form_id):
        """The winning record's flags from the record index, or None when they cannot be read."""
        try:
            entries = self.data._active()[0]
            owner, local = self.data._resolve(entries, form_id)
            row = self.data._winner_row(entries, 'flags', owner, local)
        except Exception:  # noqa: BLE001 - an index without the row: unknown
            return None
        return row[0] if row and row[0] is not None else None

    def _persistent(self, form_id):
        """The REFR record's persistent flag from the record index, or None when it cannot be read."""
        flags = self._record_flags(form_id)
        return None if flags is None else bool(flags & RECORD_PERSISTENT)

    def _plugin_row(self, plugin, rec):
        row = {'formId': rec.get('formId'), 'type': rec.get('type'), 'editorId': rec.get('editorId'),
               'winner': rec.get('winner')}
        overridden = rec.get('winner') and rec['winner'].lower() != plugin.lower()
        if rec.get('type') in PLACED_TYPES:
            return self._ref_row(row, overridden)
        try:
            diff = self.social.form_live_diff(rec['formId'])
        except LiveError as e:
            if e.code in ('REF_NOT_FOUND', 'FORM_NOT_FOUND', 'NOT_FOUND'):
                if rec.get('type') == 'GMST':
                    # live 2026-11-30: some master settings have no form in the running game
                    return {**row, 'status': 'not compared', 'why': 'no form for this game setting in the running '
                            'game; fnv_setting_info reads settings by name'}
                if rec.get('type') == 'CELL':
                    # live 2026-11-30: exterior cells of a worldspace area that is not loaded have no form
                    return {**row, 'status': 'not loaded', 'why': 'an exterior cell is in memory only while its '
                            'part of the worldspace is loaded: %s' % e}
                return {**row, 'status': 'missing', 'why': str(e)}
            return {**row, 'status': 'not compared', 'why': str(e)}
        except Exception as e:  # noqa: BLE001 - one bad record does not stop the plugin
            return {**row, 'status': 'not compared', 'why': str(e)}
        changed = diff.get('changed') or []
        status = 'changed' if changed else 'overridden' if overridden else 'same' if diff.get('same') else 'not compared'
        return {**row, 'status': status, 'changed': changed or None}

    def _ref_row(self, row, overridden):
        try:
            r = resolve_ref(self.live, row['formId'])
        except Exception as e:  # noqa: BLE001
            if self._persistent(row['formId']):
                return {**row, 'status': 'missing', 'why': 'a persistent reference, which is always in memory, is '
                        'not: %s' % e}
            return {**row, 'status': 'not loaded', 'why': 'not in memory: its cell is not loaded (or the reference '
                    'is gone). Load its cell to compare it.'}
        head = self.live.form_ids([r['ptr']])[0] or {}
        flags = head.get('flags') or 0
        pos = self.live.values(['GetPos X', 'GetPos Y', 'GetPos Z'], r['ptr'])
        built = self._built_position(row['formId'])
        changed = []
        if flags & FORM_DELETED:
            changed.append({'field': 'deleted', 'plugin': False, 'live': True})
        record_flags = self._record_flags(row['formId'])
        file_disabled = None if record_flags is None else bool(record_flags & RECORD_INITIALLY_DISABLED)
        if bool(flags & FORM_DISABLED) != bool(file_disabled) and (file_disabled is not None or flags & FORM_DISABLED):
            # live 2026-11-30: refs the plugin marks initially disabled are disabled in memory: not a change
            changed.append({'field': 'disabled', 'plugin': file_disabled, 'live': bool(flags & FORM_DISABLED)})
        moved = None
        if built and all(isinstance(v, (int, float)) for v in pos):
            far = max(abs(a - b) for a, b in zip(built, pos))
            if far > 1.0:
                moved = {'field': 'position', 'plugin': [round(v, 2) for v in built],
                         'live': [round(v, 2) for v in pos], 'moved': round(far, 2)}
        if moved and row['type'] not in ACTOR_REF_TYPES:
            changed.append(moved)
        status = 'changed' if changed else 'overridden' if overridden else 'same' if built else 'not compared'
        out = {**row, 'status': status, 'changed': changed or None}
        attached = getattr(self, '_attached', None)
        if attached is not None:
            cell = self.live.u32s([r['ptr'] + _O['TESObjectREFR.parentCell']])[0]
            out['cellLoaded'] = bool(cell) and cell in attached
            if status == 'same' and not out['cellLoaded']:
                # live 2026-11-30: refs of unloaded cells can stay in memory (a plugin's refs, persistent refs)
                out.update(status='not loaded', why='in memory and as the file, but its cell is not attached: '
                           'nothing runs on it now')
        if moved and row['type'] in ACTOR_REF_TYPES:
            out['walked'] = moved            # informational: an actor's position is its AI's, not a change
        return out

    def _built_position(self, form_id):
        try:
            rec = self.data.record_show(form_id, all_versions=False, max_bytes=32)
        except Exception:  # noqa: BLE001
            return None
        field = next((f for f in rec.get('fields', []) if f.get('tag') == 'DATA'), None)
        if not field or not field.get('hex'):
            return None
        raw = bytes.fromhex(field['hex'].replace(' ', '').replace('...', ''))
        return list(struct.unpack_from('<3f', raw, 0)) if len(raw) >= 12 else None
