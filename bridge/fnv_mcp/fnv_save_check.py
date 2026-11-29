"""fnv_save_inspect action=check: is this save safe with the plugins and compiled scripts on disk now?

ScriptLocals::LoadGame (0x005A9950, proven) restores script variables by index (bit 31 marks a reference variable),
never by name. So a script whose variables were inserted, removed or reordered after the save gives its values to
other variables on load. The save itself holds no names: the names a save was made with come from a baseline, the
variable tables of its quest scripts recorded right after the save was written: by fnv_test_save save (origin "at
save"), or by fnv_save_inspect action=baseline (origin "baseline action"), which refuses when an active plugin is newer
than the save, since its tables may postdate it (state folder fnv/save-baselines). check never records one: a table
recorded after a mod update would hide the very shift it is looking for. Without a baseline only dropped indices and
reference/number changes can be seen, and check says so.

Also checked: changed forms whose plugin left the load order or whose record is gone, created references whose base is
gone, and per plugin how many forms the save holds and with which change flags.
"""
import json
import struct
from pathlib import Path

from . import fnv_save


def baseline_path(state_dir, save_path):
    return Path(state_dir) / 'fnv' / 'save-baselines' / (Path(save_path).name + '.json')


def _stamp(path):
    st = Path(path).stat()
    return {'size': st.st_size, 'mtime': int(st.st_mtime)}


def _winner_record(data, entries, owner, local):
    """(record, plugin entry) of the load-order winner of owner:local, or (None, None)."""
    from .fnv_data import read_record
    order = {e['fileId']: e for e in entries if 'fileId' in e}
    rows = data.index.db.execute('select file, offset from records where owner = ? and local = ?',
                                 (owner.lower(), local)).fetchall()
    rows = [r for r in rows if r[0] in order]
    if not rows:
        return None, None
    file_id, offset = max(rows, key=lambda r: order[r[0]]['index'])
    entry = order[file_id]
    return read_record(entry['path'], offset), entry


def script_table(record):
    """{index: {'name', 'type': 'ref' | 'int' | 'float'}} of a compiled SCPT record (SLSD, SCVR, SCRV)."""
    table, refs, current = {}, set(), None
    for sub in record.subrecords:
        if sub.tag == 'SLSD' and len(sub.data) >= 17:
            current = struct.unpack_from('<I', sub.data, 0)[0]
            table[current] = {'name': None, 'type': 'int' if sub.data[16] & 1 else 'float'}
        elif sub.tag == 'SCVR' and current is not None:
            table[current]['name'] = sub.data.rstrip(b'\0').decode('cp1252', 'replace')
            current = None
        elif sub.tag == 'SCRV' and len(sub.data) == 4:
            refs.add(struct.unpack('<I', sub.data)[0])
    for index in refs:
        if index in table:
            table[index]['type'] = 'ref'
    return table


class Tables:
    """Quest -> its script's variable table, from the active load order (the record index of fnv_data)."""

    def __init__(self, data):
        self.data = data
        self.entries = data._active()[0]
        self.by_name = {e['name'].lower(): e for e in self.entries}

    def active(self, plugin):
        return (plugin or '').lower() in self.by_name

    def newer_than(self, mtime):
        """Names of active plugin files written after mtime (their script tables may postdate a save of then)."""
        out = []
        for e in self.entries:
            try:
                if e.get('path') and Path(e['path']).stat().st_mtime > mtime:
                    out.append(e['name'])
            except OSError:
                continue
        return out

    def record_exists(self, plugin, local):
        return self.data._winner_row(self.entries, 'type', plugin.lower(), local) is not None

    def quest_script(self, plugin, local):
        """(script key 'Plugin.esp:LOCAL', table) of a quest's script now, or (None, None)."""
        quest, entry = _winner_record(self.data, self.entries, plugin, local)
        if quest is None:
            return None, None
        scri = next((s.data for s in quest.subrecords if s.tag == 'SCRI' and len(s.data) == 4), None)
        if scri is None:
            return None, None
        raw = struct.unpack('<I', scri)[0]
        own = entry.get('masters', []) + [entry['name']]
        owner = own[min(raw >> 24, len(own) - 1)]
        script, _ = _winner_record(self.data, self.entries, owner, raw & 0xFFFFFF)
        if script is None:
            return '%s:%06X' % (owner, raw & 0xFFFFFF), None
        return '%s:%06X' % (owner, raw & 0xFFFFFF), script_table(script)


def _quest_vars(save, change):
    try:
        body = save.decode(change)
    except fnv_save.SaveFormatError:
        return None
    return (body.get('quest') or {}).get('scriptVariables')


def _key(save, form):
    high = form >> 24
    plugin = save.plugins[high] if high < len(save.plugins) else None
    return plugin, form & 0xFFFFFF


class BaselineRefused(Exception):
    """An active plugin is newer than the save: tables recorded now may not be the ones the save was made with."""

    def __init__(self, newer):
        super().__init__('%d active plugin%s newer than the save (%s)' % (
            len(newer), ' is' if len(newer) == 1 else 's are', ', '.join(newer[:5])))
        self.newer = newer


def record_baseline(path, data, state_dir, tables=None, origin='at save'):
    """Write the variable tables of the save's quest scripts as they are on disk now. Returns the baseline. Refuses
    (BaselineRefused) when an active plugin file is newer than the save."""
    save = fnv_save.Save(path)
    tables = tables or Tables(data)
    newer = tables.newer_than(_stamp(path)['mtime'] + 1)
    if newer:
        raise BaselineRefused(newer)
    quests = {}
    for c in save.changes:
        if c['type'] != 'QUST' or c['form'] is None or c['form'] >= 0xFF000000:
            continue
        plugin, local = _key(save, c['form'])
        if not plugin:
            continue
        script, table = tables.quest_script(plugin, local)
        if table is not None:
            quests['%s:%06X' % (plugin, local)] = {'script': script,
                                                   'variables': {str(i): v for i, v in sorted(table.items())}}
    baseline = {'save': Path(path).name, **_stamp(path), 'origin': origin, 'quests': quests}
    out = baseline_path(state_dir, path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(baseline, indent=1), encoding='utf-8')
    return baseline


SUMMARY_QUESTS = 25
HARDCODED_END = 0x800        # form ids below this in the first master are made by the engine, not read from a record


def baseline_summary(baseline, path=None):
    """The short form of a baseline for a save result: the stored file, the quest count, and the variable names
    (index: name) of the quests of plugin files (.esp; master quests are only counted), at most SUMMARY_QUESTS."""
    quests = baseline.get('quests') or {}
    own = sorted(k for k in quests if not k.split(':', 1)[0].lower().endswith('.esm'))
    shown = {k: {i: v['name'] for i, v in quests[k]['variables'].items()} for k in own[:SUMMARY_QUESTS]}
    return {'origin': baseline.get('origin'), 'file': str(path) if path else None, 'questCount': len(quests),
            'quests': shown, 'questsNotShown': len(quests) - len(shown),
            'note': 'variable names of plugin (.esp) quests only; the file holds every quest'}


def compare_variables(saved, now, before=None):
    """Rows for one quest script. saved: {index: float | {'ref': id}} from the save; now: the current table;
    before: the table at save time (baseline) or None."""
    rows = []
    for index in sorted(saved):
        value = saved[index]
        was_ref = isinstance(value, dict)
        cur = now.get(index)
        old = (before or {}).get(index)
        if cur is None:
            rows.append({'problem': 'dropped', 'severity': 'error', 'index': index,
                         'name': old['name'] if old else None, 'saved': value,
                         'what': 'the save holds a value for variable %d, which the script no longer has: it is '
                                 'dropped on load ("Variable ID not found")' % index})
            continue
        if was_ref != (cur['type'] == 'ref'):
            rows.append({'problem': 'type changed', 'severity': 'error', 'index': index, 'name': cur['name'],
                         'saved': value, 'nowType': cur['type'],
                         'what': 'saved as a %s, the variable at this index is now a %s' % (
                             'reference' if was_ref else 'number', cur['type'])})
        if old and old.get('name') and cur.get('name') and old['name'].lower() != cur['name'].lower():
            moved_to = next((i for i, v in now.items() if (v.get('name') or '').lower() == old['name'].lower()), None)
            rows.append({'problem': 'shifted', 'severity': 'error', 'index': index, 'savedAs': old['name'],
                         'loadsInto': cur['name'], 'nowAtIndex': moved_to, 'saved': value,
                         'what': 'the value saved for %s loads into %s (variables are restored by index)%s' % (
                             old['name'], cur['name'], '; %s is now variable %d' % (old['name'], moved_to)
                             if moved_to is not None else '; %s no longer exists' % old['name'])})
        elif (old and old.get('type') and old['type'] != cur['type']
              and not any(r.get('index') == index and r['problem'] == 'type changed' for r in rows)):
            rows.append({'problem': 'type changed', 'severity': 'warning', 'index': index, 'name': cur['name'],
                         'was': old['type'], 'now': cur['type'],
                         'what': 'declared %s when saved, %s now' % (old['type'], cur['type'])})
    if before:
        gone = [v['name'] for i, v in before.items() if i not in now and i not in saved and v.get('name')]
        for name in gone:
            rows.append({'problem': 'removed', 'severity': 'warning', 'name': name,
                         'what': '%s was removed from the script (it had no value in the save)' % name})
    return rows


def check(path, data, state_dir, plugin=None, tables=None):
    save = fnv_save.Save(path)
    tables = tables or Tables(data)
    stored = baseline_path(state_dir, path)
    baseline = None
    if stored.exists():
        try:
            baseline = json.loads(stored.read_text(encoding='utf-8'))
        except ValueError:
            baseline = None
        if baseline and (baseline.get('size'), baseline.get('mtime')) != (_stamp(path)['size'], _stamp(path)['mtime']):
            baseline = None             # the save was written again since: its tables are not the ones recorded
    want = (plugin or '').lower() or None
    problems, per_plugin, quests_checked = [], {}, 0
    for c in save.changes:
        form = c['form']
        if form is None:
            continue
        created = form >= 0xFF000000
        owner, local = (None, None) if created else _key(save, form)
        if want and (owner or '').lower() != want:
            continue
        label = '(created in game)' if created else owner or '(no plugin %02X)' % (form >> 24)
        row = per_plugin.setdefault(label, {'plugin': label, 'forms': 0, 'types': {}, 'changed': set()})
        row['forms'] += 1
        row['types'][c['type']] = row['types'].get(c['type'], 0) + 1
        row['changed'].update(fnv_save.flag_names(c['type'], c['flags']))
        fid = fnv_save.fid(form)
        if created:
            try:
                body = save.decode(c)
            except fnv_save.SaveFormatError:
                body = {}
            base = (body.get('initial') or {}).get('base')
            if base:
                bp, bl = _key(save, int(base, 16))
                if not bp or not tables.active(bp):
                    problems.append({'form': fid, 'type': c['type'], 'problem': 'base plugin missing',
                                     'severity': 'error', 'base': base, 'plugin': bp,
                                     'what': 'a created reference whose base comes from %s, not in the load order'
                                             % (bp or 'a plugin the save does not list')})
                elif not tables.record_exists(bp, bl):
                    problems.append({'form': fid, 'type': c['type'], 'problem': 'base missing', 'severity': 'error',
                                     'base': base, 'plugin': bp, 'what': 'its base record is gone from %s' % bp})
            continue
        if not owner or not tables.active(owner):
            problems.append({'form': fid, 'type': c['type'], 'problem': 'plugin missing', 'severity': 'warning',
                             'plugin': owner, 'what': 'changed form of a plugin not in the load order now: the game '
                                                      'skips it on load'})
            continue
        if form < HARDCODED_END:
            continue            # live 2026-11-30: the player (00000014) and other engine forms have no record
        if not tables.record_exists(owner, local):
            problems.append({'form': fid, 'type': c['type'], 'problem': 'record missing', 'severity': 'error',
                             'plugin': owner, 'what': 'the save changed this form, and %s no longer has it' % owner})
            continue
        if c['type'] == 'QUST':
            saved = _quest_vars(save, c)
            if not saved:
                continue
            script, now = tables.quest_script(owner, local)
            if now is None:
                continue
            quests_checked += 1
            key = '%s:%06X' % (owner, local)
            before = None
            if baseline and key in (baseline.get('quests') or {}):
                before = {int(i): v for i, v in baseline['quests'][key]['variables'].items()}
            for r in compare_variables(saved, now, before):
                problems.append({'form': fid, 'type': 'QUST', 'quest': key, 'script': script, **r})
    order = {'error': 0, 'warning': 1}
    problems.sort(key=lambda p: (order.get(p.get('severity'), 2), p.get('form') or ''))
    plugins = [{**v, 'changed': sorted(v['changed'])} for v in per_plugin.values()]
    plugins.sort(key=lambda p: -p['forms'])
    errors = sum(1 for p in problems if p.get('severity') == 'error')
    return {'save': str(save.path), 'plugin': plugin, 'errors': errors, 'warnings': len(problems) - errors,
            'problems': problems, 'questScriptsChecked': quests_checked, 'perPlugin': plugins,
            'baseline': 'used (%s, %s)' % (baseline.get('origin') or 'unknown origin', stored.name) if baseline else
                        'none: shifted and renamed variables cannot be seen (the save holds indices only). Next: '
                        'fnv_test_save save records one with each test save; for another save run fnv_save_inspect '
                        'action=baseline right after saving, before the scripts change',
            'baselineOrigin': baseline.get('origin') if baseline else None,
            'notChecked': 'object-script variables in reference bodies (not decoded); renamed or reordered variables '
                          'without a baseline (the save holds indices only)'}
