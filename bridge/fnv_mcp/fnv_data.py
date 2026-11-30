"""Plugin data and authoring (fnv-mcp milestone 8): load order, records across it, script lint, in-game
compile and script hot-swap.

Offline (no game needed):
  fnv_loadorder     the MO2 dev profile's plugins in order, with the real file behind MO2's virtual folder
  fnv_record action=find   records in the whole load order by EditorID, form id, type or name
  fnv_record   one record decoded, with every plugin that edits it and what each changed
  fnv_script_lint   script source checked against the game's command tables (vanilla, xNVSE, JIP LN)
Live (engine companion):
  fnv_compile_ingame  compile script source with the running game's compiler: errors, variables, bytecode
  fnv_script_hot_swap replace a running script's code with a new compile, keeping its variables (undoable)

The record index is a SQLite cache in state/fnv/records.sqlite, rebuilt per plugin file when its size or
time changes (or its bytes, for a plugin indexed right after it was written: see RecordIndex.ensure). Plugins are read with geck-mcp-nv's codec (esp/codec.py) for decoding single records; the index
scan reads record headers and the first subrecords only.
"""
import copy
import json
import os
import re
import sqlite3
import struct
import threading
import time
import zlib
from pathlib import Path

from .esp import codec
from .fnv_args import form_id, is_form_id
from .fnv_facts import ACTOR_VALUES, SCRIPT_BLOCKS
from .fnv_state import sqlite_connect, write_txn

KNOWN_NAMES = {v.lower() for v in ACTOR_VALUES} | {'x', 'y', 'z', 'player', 'playerref'}  # AVs, axes, the player
VARIADIC_COMMANDS = {'showmessage'}   # the message's %g values follow it (ShowMessage Msg rank; P8)
BLOCK_ALIASES = {'onpackageend'}  # short names in g_scriptBlocks (OnPackageDone = OnPackageEnd)

INDEX_VERSION = 3   # 2: EditorIDs of PGRE, PMIS and NAVM are indexed (P7); 3: one copy per plugin name (X3)
# A file written less than this before it was read may be rewritten in the same tick of the file clock (about 16 ms on
# Windows) and keep its size and time: its bytes are checked too, until a check finds it older than this.
RACY_SECONDS = 2.0


def _crc(path):
    """CRC-32 of a file's bytes; None when it cannot be read."""
    crc = 0
    try:
        with open(path, 'rb') as f:
            while chunk := f.read(1 << 20):
                crc = zlib.crc32(chunk, crc)
    except OSError:
        return None
    return crc
SKIP_EDID = {b'LAND', b'NAVI'}  # no EditorIDs, many of them (PGRE/PMIS/NAVM can be named and scripts use them; P7)
# Forms the engine makes itself, with no record in any plugin (P7: lint warned on PlayerREF).
HARDCODED_EDIDS = {'playerref': 'ACHR'}
FORM_TYPES_FOR_PARAM = {
    # command parameter type -> record types an EditorID argument may name
    'Quest': {'QUST'}, 'Faction': {'FACT'}, 'Cell': {'CELL'}, 'Global': {'GLOB'}, 'Topic': {'DIAL'},
    'Perk': {'PERK'}, 'Race': {'RACE'}, 'Class': {'CLAS'}, 'Message': {'MESG'}, 'AIPackage': {'PACK'},
    'MagicEffect': {'MGEF'}, 'SpellItem': {'SPEL'}, 'FormList': {'FLST'}, 'Reputation': {'REPU'},
    'Challenge': {'CHAL'}, 'Casino': {'CSNO'}, 'Container': {'CONT', 'REFR'}, 'NPC': {'NPC_'},
    'ActorBase': {'NPC_', 'CREA'}, 'Actor': {'ACHR', 'ACRE'}, 'ObjectRef': {'REFR', 'ACHR', 'ACRE', 'PGRE', 'PMIS'},
    'MapMarker': {'REFR'}, 'Sound': {'SOUN'}, 'ImageSpaceModifier': {'IMAD'}, 'WorldSpace': {'WRLD'},
    'Note': {'NOTE'}, 'Weather': {'WTHR'}, 'Idle': {'IDLE'}, 'EncounterZone': {'ECZN'},
}
DECLARATIONS = ('short', 'int', 'long', 'float', 'ref', 'reference', 'array_var', 'string_var')
FLOW_WORDS = {'if', 'elseif', 'else', 'endif', 'set', 'let', 'begin', 'end', 'return', 'scn', 'scriptname',
              'while', 'loop', 'foreach', 'continue', 'break', 'call', 'to'}


class DataError(Exception):
    def __init__(self, code, message, evidence=None):
        super().__init__(message)
        self.code = code
        self.evidence = evidence


# ===================================================================================== load order
# Working the load order out looks for each plugin in every enabled mod folder and reads its header: about 160 file
# checks and 11 ms. Record lookups need it each time (fnv_save_inspect makes 200 for one save), so the answer is kept
# until something it was made from changes: a profile file (by content), the plugin names in an enabled mod folder or
# the Data folder, or the header record of a plugin found (its masters). Not by size and time: a rewrite in the same
# tick of the file clock keeps both.
_LOAD_ORDERS = {}
PROFILE_FILES = ('modlist.txt', 'plugins.txt', 'loadorder.txt')


def _content(path):
    try:
        return Path(path).read_bytes()
    except OSError:
        return None


def _plugin_names(folder):
    """The plugin files a folder holds. Not its time: a file added in the same tick of the file clock (about 16 ms
    on Windows) leaves the folder's time as it was."""
    try:
        return frozenset(e.name.lower() for e in os.scandir(folder)
                         if e.name.lower().endswith(('.esm', '.esp', '.esl')))
    except OSError:
        return None


def _header(path):
    """A plugin's header record (TES4), where its masters are. Not its size and time: a plugin rewritten at the same
    size in the same tick of the file clock keeps both. Some hundred bytes, one open and two reads."""
    try:
        with open(path, 'rb') as f:
            head = f.read(24)
            if len(head) < 24 or head[:4] != b'TES4':
                return head
            return head + f.read(struct.unpack_from('<I', head, 4)[0])
    except OSError:
        return None


def load_order(project, live_plugins=None):
    """[{index, name, path, mod, active, masters}] from the MO2 dev profile, or the direct install's plugins.txt and
    Data folder (or the running game's list). The caller owns the list it gets: it may change it."""
    from . import fnv_layout
    layout = fnv_layout.current(project)
    if layout.kind == fnv_layout.DIRECT:
        return _direct_load_order(layout, live_plugins)
    if not layout.configured:
        raise DataError('NO_MO2_PROFILE', 'Set fnv.mo2_root and fnv.mo2_profile in the project file')
    root, profile = layout.mo2_root, layout.profile_dir
    data_dir = Path(project.game_root) / 'Data'
    key = (str(root), str(profile), str(data_dir), tuple(sorted(live_plugins.items())) if live_plugins else None)
    # The profile files by what they say: a mod turned off ('+' to '-') keeps the size, and a write in the same tick of
    # the file clock keeps the time. They are a few KB, read on every call.
    profile_stamps = [_content(profile / name) for name in PROFILE_FILES]
    kept = _LOAD_ORDERS.get(key)
    if kept and kept[0] == profile_stamps and all(look(path) == seen for look, path, seen in kept[1]):
        return copy.deepcopy(kept[2])
    stamps = []         # taken before each thing is read, so a change while it is read shows up next time
    entries = _load_order(root, profile, data_dir, live_plugins, stamps)
    _LOAD_ORDERS[key] = (profile_stamps, stamps, copy.deepcopy(entries))
    return entries


def _load_order(root, profile, data_dir, live_plugins, stamps):
    def lines(name):
        path = profile / name
        if not path.exists():
            return []
        return [l.strip() for l in path.read_text(encoding='utf-8', errors='replace').splitlines()
                if l.strip() and not l.startswith('#')]

    mods = lines('modlist.txt')
    enabled = [m[1:] for m in mods if m[:1] == '+']  # top = highest priority
    dlc = {m[1:].split(':', 1)[1].strip().lower() for m in mods if m[:1] == '*' and ':' in m}
    active = {p.lstrip('*').lower() for p in lines('plugins.txt')}
    order = lines('loadorder.txt') or [p.lstrip('*') for p in lines('plugins.txt')]
    # An active plugin that loadorder.txt does not list still loads: MO2 rewrites loadorder.txt at launch and can
    # leave out a plugin fnv_install just added, while plugins.txt keeps it (live run 2026-11-23). It goes after
    # the listed ones, as plugins.txt orders it.
    listed = {name.lower() for name in order}
    order = order + [p.lstrip('*') for p in lines('plugins.txt') if p.lstrip('*').lower() not in listed]
    for folder in [root / 'mods' / mod for mod in enabled] + [data_dir]:
        stamps.append((_plugin_names, folder, _plugin_names(folder)))

    def locate(name):
        for mod in enabled:
            candidate = root / 'mods' / mod / name
            if candidate.exists():
                return candidate, mod
        candidate = data_dir / name
        return (candidate, None) if candidate.exists() else (None, None)

    out, index = [], 0
    live = {p.lower(): i for p, i in (live_plugins or {}).items()} if live_plugins else None
    for name in order:
        stem = name.rsplit('.', 1)[0].lower()
        is_active = (name.lower() in active or stem in dlc or name.lower() == 'falloutnv.esm') if live is None \
            else name.lower() in live
        path, mod = locate(name)
        entry = {'name': name, 'active': is_active, 'path': str(path) if path else None, 'mod': mod}
        if is_active:
            entry['index'] = live[name.lower()] if live is not None else index
            entry['prefix'] = '%02X' % entry['index']
            index += 1
        if path:
            stamps.append((_header, path, _header(path)))
            try:
                entry['masters'] = plugin_masters(path)
            except (OSError, codec.FormatError) as e:
                entry['error'] = str(e)
        else:
            entry['error'] = 'file not found in the MO2 mods or the game Data folder'
        out.append(entry)
    names = {e['name'].lower() for e in out if e['active']}
    for e in out:
        missing = [m for m in e.get('masters', []) if m.lower() not in names]
        if e['active'] and missing:
            e['missingMasters'] = missing
    return out


def _direct_load_order(layout, live_plugins):
    """The direct install, as the game itself orders it without a mod manager: every plugin in Data, master files
    (ESM flag) first, each group by file time; active = listed in plugins.txt (FalloutNV.esm always), or in the running
    game's list when given."""
    data_dir = layout.data_dir
    listed = set()
    if layout.plugins_txt.exists():
        listed = {l.strip().lstrip('*').lower() for l in
                  layout.plugins_txt.read_text(encoding='utf-8', errors='replace').splitlines()
                  if l.strip() and not l.strip().startswith('#')}
    files = []
    try:
        candidates = [e for e in os.scandir(data_dir) if e.is_file() and e.name.lower().endswith(('.esm', '.esp'))]
    except OSError:
        candidates = []
    for e in candidates:
        head = _header(e.path) or b''
        master = (struct.unpack_from('<I', head, 8)[0] & 1) if len(head) >= 12 and head[:4] == b'TES4' \
            else e.name.lower().endswith('.esm')
        files.append((0 if master else 1, e.stat().st_mtime, e.name.lower(), e.name, Path(e.path)))
    files.sort()
    live = {p.lower(): i for p, i in (live_plugins or {}).items()} if live_plugins else None
    out, index = [], 0
    for _, _, low, name, path in files:
        active = (low in listed or low == 'falloutnv.esm') if live is None else low in live
        entry = {'name': name, 'active': active, 'path': str(path), 'mod': None}
        if active:
            entry['index'] = live[low] if live is not None else index
            entry['prefix'] = '%02X' % entry['index']
            index += 1
        try:
            entry['masters'] = plugin_masters(path)
        except (OSError, codec.FormatError) as e:
            entry['error'] = str(e)
        out.append(entry)
    names = {e['name'].lower() for e in out if e['active']}
    for e in out:
        missing = [m for m in e.get('masters', []) if m.lower() not in names]
        if e['active'] and missing:
            e['missingMasters'] = missing
    return out


def plugin_masters(path):
    with open(path, 'rb') as f:
        head = f.read(24)
        if head[:4] != b'TES4' or len(head) < 24:     # a header cut short raised a raw struct.error (Z4)
            raise codec.FormatError('not a TES4 plugin', 0)
        size = struct.unpack_from('<I', head, 4)[0]
        data = f.read(size)
        if len(data) != size:
            raise codec.FormatError('the TES4 header is truncated (%d of %d bytes)' % (len(data), size), 24)
    return [codec.cstring(s.data) for s in codec.parse_subrecords(data) if s.tag == 'MAST']


# ===================================================================================== record index
_ENSURE_LOCKS = {}
_ENSURE_LOCKS_GUARD = threading.Lock()


def _ensure_lock(path):
    """One lock per plugin path, shared by every RecordIndex in this process: two parallel first uses of a plugin
    index it once (the second waits, then finds the fresh row)."""
    key = str(path).lower()
    with _ENSURE_LOCKS_GUARD:
        return _ENSURE_LOCKS.setdefault(key, threading.Lock())


class RecordIndex:
    def __init__(self, state_dir):
        path = Path(state_dir) / 'fnv' / 'records.sqlite'
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path = path
        self._local = threading.local()
        self.db.executescript('''
            create table if not exists files(id integer primary key, path text unique, name text, size integer,
                mtime real, version integer, masters text, records integer, built real);
            create table if not exists records(file integer, owner text, local integer, type text, edid text,
                full text, offset integer, flags integer);
            create index if not exists records_owner on records(owner, local);
            create index if not exists records_edid on records(edid collate nocase);
            create index if not exists records_file on records(file);
        ''')
        # digest: the CRC-32 of a plugin indexed less than RACY_SECONDS after it was written, else null (column added
        # after INDEX_VERSION 3; an index without it is kept)
        if 'digest' not in [c[1] for c in self.db.execute('pragma table_info(files)')]:
            try:
                self.db.execute('alter table files add column digest integer')
                self.db.commit()
            except sqlite3.OperationalError as e:     # another server process added it first
                if 'duplicate column' not in str(e):
                    raise

    @property
    def db(self):
        """This thread's connection. The MCP server runs tools on worker threads, and a SQLite connection may
        only be used by the thread that opened it, so each thread opens its own on the same file."""
        db = getattr(self._local, 'db', None)
        if db is None:
            # WAL, a busy timeout and explicit write transactions: several server processes share this file (S2.5)
            db = self._local.db = sqlite_connect(self._path, timeout=30)
        return db

    def _fresh(self, path, st):
        db = self.db
        row = db.execute('select id, size, mtime, version, digest from files where path = ?', (str(path),)).fetchone()
        if not (row and row[1] == st.st_size and abs(row[2] - st.st_mtime) < 1e-3 and row[3] >= INDEX_VERSION):
            return None, row
        if row[4] is None:
            return row[0], row
        checked = time.time()                        # before the read: a rewrite after it is what the check may miss
        if _crc(path) != row[4]:
            return None, row
        if row[2] < checked - RACY_SECONDS and not db.in_transaction:
            # its bytes are the indexed ones and any rewrite from now on gets a new time: trust its size and time
            with write_txn(db):
                db.execute('update files set digest = null where id = ? and digest = ?', (row[0], row[4]))
        return row[0], row

    def ensure(self, path):
        """Index a plugin file unless the cached index matches its size and time. Returns its file id.

        Serialized per path; the plugin is scanned before any write, and the delete + insert run in one
        transaction that rolls back on any error, so a failed rebuild never leaves this thread's connection
        holding the write lock. A rebuilt plugin gets a new file id (never a reused one) and the old id's
        reference rows go with it: the refs index is keyed by file id."""
        path = Path(path)
        st = path.stat()
        file_id, row = self._fresh(path, st)
        if file_id is not None:
            return file_id
        with _ensure_lock(path):
            started = time.time()
            st = path.stat()
            file_id, row = self._fresh(path, st)
            if file_id is not None:
                return file_id
            # Written less than RACY_SECONDS before this read: a rewrite in the same tick of the file clock would keep
            # its size and time, so its bytes are kept too (read before the scan: a change during the scan is caught).
            digest = _crc(path) if st.st_mtime >= started - RACY_SECONDS else None
            masters, rows = scan_plugin(path)
            db = self.db
            if db.in_transaction:  # never build on top of a transaction an earlier failure left open
                db.rollback()
            with write_txn(db):
                # Another server process may have rebuilt it while this one scanned (R15): use that build.
                done, row = self._fresh(path, path.stat())   # the insert keeps the stat taken before the scan
                if done is not None:
                    return done
                # This path's old build, and any other copy of the same plugin (the Data copy and the mod copy of
                # one name): only one is loaded, and lookups by name must not see the other one's records (X3).
                # Compared in Python: SQLite's lower() folds A-Z only, so 'Ärger.esp' never matched (Z1).
                stale = [r[0] for r in db.execute('select id, name from files where path != ?', (str(path),))
                         if (r[1] or '').lower() == path.name.lower()]
                for old in ([row[0]] if row else []) + stale:
                    db.execute('delete from records where file = ?', (old,))
                    db.execute('delete from files where id = ?', (old,))
                    self._drop_refs(db, old)
                next_id = max(db.execute('select coalesce(max(id), 0) from files').fetchone()[0],
                              self._last_id(db)) + 1
                db.execute('insert into files(id, path, name, size, mtime, version, masters, records, built, digest) '
                           'values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', (next_id, str(path), path.name, st.st_size,
                                                                     st.st_mtime, INDEX_VERSION, json.dumps(masters),
                                                                     len(rows), time.time(), digest))
                self._set_last_id(db, next_id)
                own = masters + [path.name]
                db.executemany('insert into records values (?, ?, ?, ?, ?, ?, ?, ?)',
                               ((next_id, own[min(fid >> 24, len(own) - 1)].lower(), fid & 0xFFFFFF, rtype, edid,
                                 full, off, flags) for fid, rtype, edid, full, off, flags in rows))
            return next_id

    @staticmethod
    def _drop_refs(db, file_id):
        for table in ('refs', 'ref_files', 'asset_paths', 'path_files'):    # the per-file tables of fnv_records
            if db.execute("select 1 from sqlite_master where type = 'table' and name = ?", (table,)).fetchone():
                db.execute('delete from %s where file = ?' % table, (file_id,))

    @staticmethod
    def _last_id(db):
        db.execute('create table if not exists meta(key text primary key, value integer)')
        row = db.execute("select value from meta where key = 'last_file_id'").fetchone()
        return row[0] if row else 0

    @staticmethod
    def _set_last_id(db, value):
        db.execute("insert or replace into meta values ('last_file_id', ?)", (value,))

    def file(self, file_id):
        row = self.db.execute('select path, name, masters from files where id = ?', (file_id,)).fetchone()
        return {'path': row[0], 'name': row[1], 'masters': json.loads(row[2])}


def forget_plugin(state_dir, path):
    """Drop the record index's rows of one plugin file, so the next lookup reads it again. For a writer that knows
    it changed the file: MO2 gives plugins a fixed file time by load-order slot, so a rebuilt plugin of the same
    size can keep both size and time. Returns how many file rows were dropped."""
    index = RecordIndex(state_dir)
    db = index.db
    try:
        with write_txn(db):
            ids = [r[0] for r in db.execute('select id, path from files')
                   if (r[1] or '').lower() == str(path).lower()]       # Python lower(): SQLite's folds A-Z only
            for old in ids:
                db.execute('delete from records where file = ?', (old,))
                db.execute('delete from files where id = ?', (old,))
                RecordIndex._drop_refs(db, old)
        return len(ids)
    finally:
        db.close()
        index._local.db = None


def scan_plugin(path):
    """(masters, [(raw form id, type, EditorID, FULL, offset, flags)]) from a flat walk over record headers."""
    data = Path(path).read_bytes()
    if data[:4] != b'TES4' or len(data) < 24:     # Z4
        raise codec.FormatError('not a TES4 plugin', 0)
    header_size = struct.unpack_from('<I', data, 4)[0]
    if 24 + header_size > len(data):
        raise codec.FormatError('the TES4 header is truncated', 24)
    masters = [codec.cstring(s.data) for s in codec.parse_subrecords(data[24:24 + header_size]) if s.tag == 'MAST']
    rows, pos, end = [], 24 + header_size, len(data)
    unpack = struct.Struct('<4sIII').unpack_from
    while pos + 24 <= end:
        tag, size, flags, form_id = unpack(data, pos)
        if tag == b'GRUP':
            pos += 24  # a group's contents follow its header: keep walking inside it
            continue
        if pos + 24 + size > end:
            raise codec.FormatError('record %r overruns the end of the file' % tag, pos)
        body = pos + 24
        edid = full = None
        if tag not in SKIP_EDID and size:
            if flags & codec.COMPRESSED:
                try:
                    head = zlib.decompressobj().decompress(data[body + 4:body + size], 2048)
                except zlib.error:
                    head = b''
            else:
                head = data[body:body + min(size, 2048)]
            edid, full = _first_strings(head)
        rows.append((form_id, tag.decode('latin-1'), edid, full, pos, flags))
        pos = body + size
    return masters, rows


def _first_strings(head):
    edid = full = None
    pos = 0
    while pos + 6 <= len(head) and (edid is None or full is None):
        tag, size = head[pos:pos + 4], struct.unpack_from('<H', head, pos + 4)[0]
        value = head[pos + 6:pos + 6 + size]
        if tag == b'EDID':
            edid = value.rstrip(b'\0').decode('cp1252', 'replace')
        elif tag == b'FULL' and size and len(value) == size:
            full = value.rstrip(b'\0').decode('cp1252', 'replace')
        elif tag == b'XXXX':
            break
        pos += 6 + size
    return edid, full


# ===================================================================================== the service
class DataTools:
    def __init__(self, project, live=None):
        self.project = project
        self.live = live
        self._index = None

    @property
    def index(self):
        if self._index is None:
            self._index = RecordIndex(self.project.state_dir)
        return self._index

    def _live_plugins(self):
        """{plugin: load-order index} of the running game, or None. A game's plugins are fixed once it has loaded
        them, so the list is asked once per game process (it was a ping and two requests on every record lookup)."""
        if not self.live:
            return None
        try:
            game = self.live.game
            proc = game.process()
            if not proc:
                return None
            kept = getattr(self, '_live_list', None)
            if kept and kept[0] == proc:
                return dict(kept[1])
            if game.ping().get('error'):
                return None
            plugins = game.loaded_plugins() or []
            found = {p['name']: int(p['index'], 16) for p in plugins if p.get('name') and p.get('index')} or None
            if found:
                self._live_list = (proc, dict(found))
            return found
        except Exception:
            return None

    # ------------------------------------------------------------------ fnv_loadorder
    def loadorder(self):
        live = self._live_plugins()
        entries = load_order(self.project, live)
        return {'source': 'running game' if live else 'MO2 dev profile (loadorder.txt, plugins.txt)',
                'plugins': entries, 'active': sum(1 for e in entries if e['active']),
                'problems': [e for e in entries if e.get('missingMasters') or (e['active'] and e.get('error'))]}

    def _active(self):
        entries = [e for e in load_order(self.project, self._live_plugins()) if e['active'] and e.get('path')]
        started = time.monotonic()
        built, skipped, usable = [], [], []
        for e in entries:
            # One unreadable plugin (0 bytes, a header cut short) is left out and named, not an error for every
            # lookup (Z4); fnv_loadorder lists it under problems.
            if e.get('error'):
                skipped.append({'plugin': e['name'], 'error': e['error']})
                continue
            before = self.index.db.total_changes
            try:
                e['fileId'] = self.index.ensure(e['path'])
            except (OSError, codec.FormatError, struct.error) as err:
                skipped.append({'plugin': e['name'], 'error': str(err)})
                continue
            usable.append(e)
            if self.index.db.total_changes != before:
                built.append(e['name'])
        if not (built or skipped):
            return usable, None
        info = {'indexed': built, 'seconds': round(time.monotonic() - started, 1)}
        if skipped:
            info['skipped'] = skipped
        return usable, info

    @staticmethod
    def _global(entries, owner, local):
        for e in entries:
            if e['name'].lower() == owner:
                return '%02X%06X' % (e['index'], local)
        return None

    # ------------------------------------------------------------------ fnv_record action=find
    def record_find(self, query=None, record_type=None, plugin=None, limit=25, offset=0):
        limit = max(1, min(int(limit), 1000))           # P7: -1 was unlimited, a huge number overflowed SQLite
        offset = max(0, min(int(offset), 2 ** 31 - 1))
        entries, built = self._active()
        by_file = {e['fileId']: e for e in entries}
        clauses, args = ['file in (%s)' % (','.join(str(i) for i in by_file) or '0')], []
        q = (query or '').strip()
        m = re.match(r'^(?:0x)?([0-9A-Fa-f]{8})$', q)
        local = re.match(r'^(.+\.es[mp]):(?:0x)?([0-9A-Fa-f]{1,6})$', q, re.I)
        if m:
            value = int(m.group(1), 16)
            owner = next((e['name'].lower() for e in entries if e['index'] == value >> 24), None)
            clauses.append('owner = ? and local = ?')
            args += [owner, value & 0xFFFFFF]
        elif local:
            clauses.append('owner = ? and local = ?')
            args += [local.group(1).lower(), int(local.group(2), 16)]
        elif q:
            clauses.append("(edid like ? escape '\\' or full like ? escape '\\')")
            pattern = q.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
            args += ['%' + pattern + '%'] * 2
        if record_type:
            clauses.append('type = ?')
            args.append(record_type.upper())
        if plugin:
            target = next((e for e in entries if e['name'].lower() == plugin.lower()), None)
            if not target:
                raise DataError('PLUGIN_NOT_ACTIVE', '%s is not in the active load order' % plugin)
            clauses.append('file = ?')
            args.append(target['fileId'])
        sql = ('select owner, local, type, edid, full, count(*) as versions, max(file) from records where %s '
               'group by owner, local order by edid is null, length(edid), edid limit ? offset ?' % ' and '.join(clauses))
        rows = self.index.db.execute(sql, args + [int(limit), int(offset)]).fetchall()
        order = {e['fileId']: e['index'] for e in entries}
        out = []
        for owner, local, rtype, edid, full, versions, _ in rows:
            versions_of = [row for row in self.index.db.execute(
                'select file, type, edid, full from records where owner = ? and local = ?', (owner, local))
                if row[0] in by_file]
            versions_of.sort(key=lambda row: order[row[0]])
            files = [row[0] for row in versions_of]
            if versions_of:     # the load-order winner's type, EditorID and name, not the highest file id's (P5)
                _, rtype, edid, full = versions_of[-1]
            out.append({'formId': self._global(entries, owner, local), 'type': rtype, 'editorId': edid, 'name': full,
                        'definedIn': by_file[files[0]]['name'] if files else owner,
                        'winner': by_file[files[-1]]['name'] if files else None, 'overrides': max(0, len(files) - 1)})
        return {'results': out, 'count': len(out), 'indexBuilt': built,
                'note': 'Searches EditorIDs and names in every active plugin of the load order.'}

    # ------------------------------------------------------------------ fnv_record
    def _resolve(self, entries, ref):
        ref = ref.strip()
        local = re.match(r'^(.+\.es[mp]):(?:0x)?([0-9A-Fa-f]{1,6})$', ref, re.I)
        if is_form_id(ref):           # 0x14, 14, 00000014: the same forms fnv_live.resolve takes (T6)
            value = form_id(ref)
            if value >> 24 == 0xFF:
                raise DataError('RUNTIME_FORM', '%s is a runtime form id (0xFF...): the game made it while running, so '
                                'no plugin has a record for it. Next: inspect it live with fnv_ref.' % ref)
            owner = next((e['name'].lower() for e in entries if e['index'] == value >> 24), None)
            if owner is None:
                raise DataError('RECORD_NOT_FOUND', 'No plugin at load-order index %02X, so no record %s'
                                % (value >> 24, ref))
            return owner, value & 0xFFFFFF
        if local:
            return local.group(1).lower(), int(local.group(2), 16)
        if ref.startswith('@') and re.match(r'^@[A-Za-z0-9_]+$', ref):   # fnv_spec's "@EditorID", as fnv_form takes it
            ref = ref[1:]
        files = [e['fileId'] for e in entries]
        rows = self.index.db.execute('select owner, local, file from records where edid = ? collate nocase and file in (%s)'
                                     % ','.join(map(str, files)), (ref,)).fetchall()
        position = {e['fileId']: e['index'] for e in entries}
        row = max(rows, key=lambda r: position.get(r[2], -1))[:2] if rows else None   # the later plugin wins
        if not row:
            raise DataError('RECORD_NOT_FOUND', 'No record %r in the active load order' % ref)
        return row

    def record_show(self, ref, all_versions=True, max_bytes=256):
        entries, built = self._active()
        owner, local = self._resolve(entries, ref)
        by_file = {e['fileId']: e for e in entries}
        rows = self.index.db.execute('select file, offset from records where owner = ? and local = ?',
                                     (owner, local)).fetchall()
        rows = sorted([r for r in rows if r[0] in by_file], key=lambda r: by_file[r[0]]['index'])
        if not rows:
            raise DataError('RECORD_NOT_FOUND', 'No record %s:%06X in the active load order' % (owner, local))
        versions = []
        for file_id, off in rows:
            e = by_file[file_id]
            record = read_record(e['path'], off)
            versions.append({'plugin': e['name'], 'record': record,
                             'subrecords': self._decode(record, e, entries, max_bytes)})
        winner = versions[-1]
        changes = []
        for older, newer in zip(versions, versions[1:]):
            changes.append({'plugin': newer['plugin'], 'over': older['plugin'],
                            'changed': _changed_tags(older['record'], newer['record'])})
        from .esp import layouts
        lists = layouts.read_lists(winner['record'].type, winner['record'].subrecords,
                                   lambda raw: self._form_label(entries, by_file[rows[-1][0]], raw))
        result = {'formId': self._global(entries, owner, local), 'type': winner['record'].type,
                  'editorId': winner['record'].editor_id, 'winner': winner['plugin'],
                  'definedIn': versions[0]['plugin'], 'versions': [v['plugin'] for v in versions],
                  'fields': winner['subrecords'], 'overrideChanges': changes, 'indexBuilt': built}
        if lists:
            result['lists'] = lists
        if all_versions and len(versions) > 1:
            result['earlierVersions'] = [{'plugin': v['plugin'], 'fields': v['subrecords']} for v in versions[:-1]]
        return result

    def _winner_row(self, entries, columns, owner, local, where=''):
        """The selected columns of the load-order winner's version of one record, among the active plugins only, or
        None. A plugin that left the load order keeps its index rows, and they labelled lookups by owner (Z2)."""
        order = {e['fileId']: e['index'] for e in entries if 'fileId' in e}
        rows = self.index.db.execute('select file, %s from records where owner = ? and local = ?%s'
                                     % (columns, where), (owner, local)).fetchall()
        rows = [r for r in rows if r[0] in order]
        if not rows:
            return None
        return max(rows, key=lambda r: order[r[0]])[1:]

    def _form(self, entries, plugin_entry, raw):
        """A raw form id inside a plugin -> its load-order form id and EditorID (when indexed)."""
        own = plugin_entry.get('masters', []) + [plugin_entry['name']]
        high = raw >> 24
        if raw == 0:
            return None
        # a top byte at or past the master count names the plugin itself: the same rule the record index uses when
        # it stores the records (S6 review B M7; P6 was not a bug)
        owner = own[min(high, len(own) - 1)].lower()
        row = self._winner_row(entries, 'type, edid', owner, raw & 0xFFFFFF)
        if not row:
            return None
        return {'formId': self._global(entries, owner, raw & 0xFFFFFF), 'type': row[0], 'editorId': row[1]}

    def _form_label(self, entries, plugin_entry, raw):
        form = self._form(entries, plugin_entry, raw)
        if not form:
            return None
        return '%s (%s)' % (form['formId'], form['editorId']) if form.get('editorId') else form['formId']

    def _decode(self, record, plugin_entry, entries, max_bytes):
        out = []
        for sub in record.subrecords:
            item = {'tag': sub.tag, 'size': len(sub.data)}
            decoded = decode_subrecord(record.type, sub.tag, sub.data,
                                       is_form=lambda raw: self._form(entries, plugin_entry, raw) is not None,
                                       form_name=lambda raw: self._form_label(entries, plugin_entry, raw))
            if decoded is not None:
                item['value'] = decoded
            elif len(sub.data) == 4 and sub.tag not in NOT_FORMS:
                form = self._form(entries, plugin_entry, struct.unpack('<I', sub.data)[0])
                if form:
                    item['form'] = form
            if sub.tag == 'CNTO' and len(sub.data) == 8:
                raw, count = struct.unpack('<Ii', sub.data)
                item['value'] = {'item': self._form(entries, plugin_entry, raw) or '%08X' % raw, 'count': count}
            if sub.tag == 'SCRO' and len(sub.data) == 4:
                item['form'] = self._form(entries, plugin_entry, struct.unpack('<I', sub.data)[0])
            if 'value' not in item and 'form' not in item:
                item['hex'] = sub.data[:max_bytes].hex(' ') + (' ...' if len(sub.data) > max_bytes else '')
            out.append(item)
        return out

    def script_text(self, form_id):
        """A script's source text (SCTX) from the winning plugin record, or None."""
        try:
            record = self.record_show(form_id, all_versions=False)
        except DataError:
            return None
        return next((f['value'] for f in record['fields'] if f['tag'] == 'SCTX' and isinstance(f.get('value'), str)), None)

    # ------------------------------------------------------------------ fnv_scripts_compile
    def compile_spec_scripts(self, only=None, accept_layout_change=False):
        """Compile the project spec's scripts with the running game and store them in geck-mcp-nv's compiled-script
        cache (state/scripts/<project>.json), so its builder emits compiled scripts without GECK.

        Needs the last build of the plugin loaded in the game (its own forms must exist to be referenced). Each
        script's bytecode, variables and references come from the in-game compile: the scriptname statement xNVSE
        writes before compiling is dropped and the loop exits shifted to match (drop_partial_scriptname); runtime form ids are
        mapped back to the plugin's master-relative ids. Each entry is checked with the builder's own
        verify_script and carries an in-game provenance; the builder reuses it only while the sources, spec and
        build inputs stay the same (its compile context).

        A script whose variables were inserted, removed or reordered since its cached compile is not cached (saves
        restore variables by index): the result names the old and new order with a Next line, and
        accept_layout_change=True caches the new order anyway."""
        from .authoring import Authoring, atomic_write
        from .esp import generic, scripts as esp_scripts
        live = self.live
        live.in_game()
        authoring = Authoring(self.project)
        spec = authoring.load_spec()
        receipt = authoring.receipt()
        plugin, masters = spec['plugin'], spec['masters']
        loaded = {p['name'].lower(): int(p['index'], 16) for p in (live.game.loaded_plugins() or []) if p.get('name')}
        if plugin.lower() not in loaded:
            raise DataError('PLUGIN_NOT_LOADED', '%s is not loaded in the game: install the build (fnv_install) and '
                            'restart, so the scripts can reference its forms' % plugin)
        by_index = {index: name for name, index in loaded.items()}
        own = [m.lower() for m in masters] + [plugin.lower()]

        def relative(form_id):
            value = int(form_id, 16)
            name = by_index.get(value >> 24)
            if name not in own:
                raise DataError('FOREIGN_FORM', 'The script references %s from %s, which is not a master of %s'
                                % (form_id, name, plugin))
            return (own.index(name) << 24) | (value & 0xFFFFFF)

        context = authoring.compile_context(spec)
        cache = esp_scripts.load_cache(self.project.state_dir, spec['project_id'])
        results, changed = {}, False
        for edid, rec in spec.get('records', {}).items():
            if rec.get('type') != 'SCPT' or (only and edid not in only):
                continue
            stype = generic.SCRIPT_TYPES[rec.get('script_type', 'object')]
            text = generic.script_text(authoring.spec_path.parent, rec, edid, 'records.%s' % edid)
            form_id = receipt['formIds'].get(edid)
            if form_id is None:
                results[edid] = {'compiled': False, 'reason': 'no FormID yet: the last build does not hold this script; '
                                 'build the plugin once (fnv_spec build), then compile'}
                continue
            compiled = self.compile_ingame(text.decode('cp1252', 'cp1252-bytes').replace('\r\n', '\n'), include_bytecode=True)
            if not compiled['compiled']:
                results[edid] = {'compiled': False, 'errors': compiled['errors'], 'hint': compiled.get('hint'),
                                 'lint': compiled.get('lint')}
                continue
            data = bytes.fromhex(compiled['bytecode'])
            if data[:8] != b'\x1d\0\0\0\x1d\0\0\0':
                results[edid] = {'compiled': False, 'errors': ['unexpected bytecode start %s' % data[:8].hex()]}
                continue
            try:
                scda = drop_partial_scriptname(data)
            except ValueError as e:
                results[edid] = {'compiled': False, 'errors': [str(e)]}
                continue
            variables = compiled['variables']
            references = compiled['references']
            subs = [('SCHR', struct.pack('<4sIIIHH', b'\0' * 4, len(references), len(scda), len(variables), stype, 1)),
                    ('SCDA', scda), ('SCTX', text)]
            kinds = {'float': 0, 'int': 1, 'string': 2, 'array': 3, 'ref': 0}
            # The in-game compile reports string_var/array_var as float; the stored type must say string/array
            # because xNVSE reads VariableInfo.type at run time when the script text is not loaded.
            declared = esp_scripts.declared_kinds(text)
            for v in variables:
                kind = kinds.get(v['type'], 0)
                if declared.get(v['name'].casefold()) in (2, 3):
                    kind = declared[v['name'].casefold()]
                subs.append(('SLSD', struct.pack('<I12sB7s', v['index'], b'\0' * 12, kind, b'\0' * 7)))
                subs.append(('SCVR', v['name'].encode('cp1252', 'cp1252-bytes') + b'\0'))
            for ref in references:
                if ref.get('kind') == 'variable':
                    subs.append(('SCRV', struct.pack('<I', ref['index'])))
                else:
                    subs.append(('SCRO', struct.pack('<I', relative(ref['formId']))))
            entry_compiled = [(tag, value.hex()) for tag, value in subs]
            candidate = {'formId': form_id, 'type': stype, 'text': text, 'compiledSize': len(scda), 'compiled': entry_compiled}
            try:
                try:
                    proof = esp_scripts.verify_script(candidate, text, stype, form_id, prior=cache.get(edid))
                except esp_scripts.LayoutChanged as e:
                    if not accept_layout_change:
                        results[edid] = {
                            'compiled': True, 'cached': False,
                            'reason': 'the variable layout changed since the cached compile',
                            'layout': {'cached': e.order(e.old), 'now': e.order(e.new)},
                            'next': 'Saves restore script variables by index, so a save made with the cached order '
                                    'gives its values to other variables (fnv_save_inspect check shows which). Keep '
                                    'the cached order and add new variables at the end, or, when no save matters, '
                                    'run fnv_scripts_compile only=["%s"] accept_layout_change=true. Until then '
                                    'fnv_spec build emits this script uncompiled.' % edid}
                        continue
                    proof = esp_scripts.verify_script(candidate, text, stype, form_id)
            except ValueError as e:
                results[edid] = {'compiled': True, 'cached': False, 'reason': 'builder verification failed: %s' % e}
                continue
            cache[edid] = {'sourceSha256': generic.source_sha(text, stype), 'formId': form_id,
                           'compiledSize': len(scda), 'compiled': entry_compiled, 'verification': proof,
                           'provenance': {'context': context, 'kind': 'fnv_ingame_compile',
                                          'compiler': 'FalloutNV.exe 1.4.0.525 script compiler through xNVSE '
                                                      'CompileScript (fnvmcp engine companion)',
                                          'pid': (live.link.hello or {}).get('pid'), 'compiledAt': time.time(),
                                          'loadOrderIndex': '%02X' % loaded[plugin.lower()],
                                          'adjustments': ['string_var/array_var SLSD types taken from the source declarations',
                                                          'dropped the scriptname statement xNVSE writes first; while/foreach exits shifted by 4',
                                                          'runtime form ids mapped to master-relative ids']}}
            changed = True
            results[edid] = {'compiled': True, 'cached': True, 'bytes': len(scda), 'variables': len(variables),
                             'references': len(references)}
        for key, result in self._compile_result_scripts(spec, receipt, relative, context, only).items():
            entry = result.pop('entry', None)
            if entry:
                cache[key] = entry
                changed = True
            results[key] = result
        if changed:
            path = esp_scripts.cache_path(self.project.state_dir, spec['project_id'])
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(path, (json.dumps(cache, indent=1, sort_keys=True) + '\n').encode())
        held = [k for k, r in results.items() if r.get('layout')]
        steps = []
        if changed:
            steps.append('Rebuild (fnv_spec build) to include the compiled scripts, then fnv_install and restart.')
        if held:
            steps.append('Not cached, the variable layout changed: %s (see that script\'s next).' % ', '.join(held))
        return {'scripts': results, 'cache': str(esp_scripts.cache_path(self.project.state_dir, spec['project_id'])),
                'next': ' '.join(steps) or None}

    def _compile_result_scripts(self, spec, receipt, relative, context, only=None):
        """Dialogue result scripts (a line's "result"): compiled by the game inside a one-block wrapper
        (scn, begin GameMode, the lines, end), then the block's statements are cut out, which is the layout of a
        result script in FalloutNV.esm (statements only, no scn or begin). Result scripts have no variables."""
        from .esp import dialogue
        out = {}
        for topic, rec in spec.get('records', {}).items():
            for line in rec.get('infos', []) if rec.get('type') == 'DIAL' else []:
                if not line.get('result'):
                    continue
                key = dialogue.info_key(topic, line)
                if only and key not in only and topic not in only:
                    continue
                text = dialogue.normalized_result(line['result'])
                wrapper = 'scn FnvmcpResultScript\nbegin GameMode\n%s\nend\n' % text.replace('\r\n', '\n')
                compiled = self.compile_ingame(wrapper, include_bytecode=True)
                if not compiled['compiled']:
                    out[key] = {'compiled': False, 'errors': compiled['errors'], 'hint': compiled.get('hint')}
                    continue
                data = bytes.fromhex(compiled['bytecode'])
                scda = data[4:]
                begin = struct.unpack_from('<HHHI', scda, 4) if len(scda) >= 14 else None
                # scn (4 bytes), begin: opcode 0x10, length 6, mode 0 (GameMode), block length; then the block
                # (the statements and the end opcode 0x11), which is all that follows.
                if data[:8] != b'\x1d\0\0\0\x1d\0\0\0' or not begin or begin[:3] != (0x10, 6, 0) \
                        or len(scda) != 14 + begin[3] or scda[-4:] != b'\x11\0\0\0':
                    out[key] = {'compiled': False, 'errors': ['unexpected wrapper bytecode %s' % data[:24].hex()]}
                    continue
                body = scda[14:14 + begin[3] - 4]
                if compiled['variables']:
                    out[key] = {'compiled': False, 'errors': ['a result script cannot declare variables']}
                    continue
                refs = compiled['references']
                subs = [('SCHR', struct.pack('<4sIIIHH', b'\0' * 4, len(refs), len(body), 0, 0, 1)), ('SCDA', body),
                        ('SCTX', text.encode('cp1252', 'cp1252-bytes'))]
                for ref in refs:
                    if ref.get('kind') == 'variable':
                        subs.append(('SCRV', struct.pack('<I', ref['index'])))
                    else:
                        subs.append(('SCRO', struct.pack('<I', relative(ref['formId']))))
                entry = {'sourceSha256': dialogue.result_sha(text), 'formId': receipt['formIds'].get(key),
                         'compiledSize': len(body), 'compiled': [(t, v.hex()) for t, v in subs], 'kind': 'result',
                         'provenance': {'context': context, 'kind': 'fnv_ingame_compile',
                                        'compiler': 'FalloutNV.exe 1.4.0.525 script compiler through xNVSE '
                                                    'CompileScript (fnvmcp engine companion)',
                                        'pid': (self.live.link.hello or {}).get('pid'), 'compiledAt': time.time(),
                                        'adjustments': ['compiled inside a one-block wrapper; the block\'s '
                                                        'statements kept (the result-script layout)',
                                                        'runtime form ids mapped to master-relative ids']}}
                if not entry['formId']:
                    out[key] = {'compiled': True, 'cached': False, 'reason': 'the line is not in the last build'}
                    continue
                out[key] = {'compiled': True, 'cached': True, 'bytes': len(body), 'references': len(refs),
                            'entry': entry}
        return out

    # ------------------------------------------------------------------ fnv_script_lint
    def script_lint(self, source, plugin=None, check_forms=True):
        lookup = None
        if check_forms:
            entries = []  # the load order and file ids of this call (they change when a plugin is rebuilt)

            def lookup(edid):
                if not entries:
                    entries.extend(self._active()[0])
                return self._edid_lookup(edid, entries)
        return lint_script(source, self.live.engine() if self.live else None, lookup)

    def _edid_lookup(self, edid, entries=None):
        entries = entries if entries is not None else self._active()[0]
        files = ','.join(str(e['fileId']) for e in entries) or '-1'
        rows = self.index.db.execute('select type from records where edid = ? collate nocase and file in (%s)' % files,
                                     (edid,)).fetchall()
        found = {r[0] for r in rows}
        if (edid or '').lower() in HARDCODED_EDIDS:
            found.add(HARDCODED_EDIDS[edid.lower()])
        return found

    # ------------------------------------------------------------------ fnv_compile_ingame / hot swap
    def compile_ingame(self, source, include_bytecode=True):
        live = self.live
        live.ready()
        # The compiler prints its errors only while the console is visible or "verbose" is on (fnv_facts): set
        # both for the frame of the compile, as fnv_console does.
        from .fnv_facts import FACTS
        verbose, visible = FACTS['verbose_print_flag']['address'], FACTS['console_visible_flag']['address']

        def compile_once(text):
            old = live.link.batch([('rd', '%x' % verbose, '1'), ('rd', '%x' % visible, '1')])
            results = live.link.batch([('wr', '%x' % verbose, '01'), ('wr', '%x' % visible, '01'),
                                       ('compile', _hexs(text)), ('wr', '%x' % visible, old[1].get('hex', '00')),
                                       ('wr', '%x' % verbose, old[0].get('hex', '00'))])
            return results[2]

        # As written first (the game knows the EditorIDs of quests and persistent references); then with the
        # EditorIDs it does not keep (most base forms) replaced by their form ids.
        result, substituted = compile_once(source), {}
        if not result.get('ok'):
            text, substituted = live.substitute_editor_ids(source)
            if substituted:
                result = compile_once(text)
        output = [l for l in (result.get('output') or '').replace('\r', '').split('\n') if l.strip()]
        info = {'compiled': bool(result.get('ok')), 'errors': output if not result.get('ok') else [],
                'messages': output, 'substitutedEditorIds': substituted or None}
        if not result.get('ok') and not output:
            info['errors'] = [result.get('error') or 'the compiler rejected the script without printing why']
        if not result.get('ok') and re.search(r'\b[A-Za-z_]\w*\.[A-Za-z_]\w*', source) and \
                any('Unknown variable' in e for e in info['errors']):
            info['hint'] = ('The running game keeps no quest EditorIDs, so its compiler cannot resolve Quest.variable '
                            'references (the GECK compiler can). Compile in game only scripts without them, '
                            'or read such variables through a reference variable set at runtime.')
        if not result.get('ok'):
            info['lint'] = self.script_lint(source, check_forms=False)
            return info
        script = int(result['script'], 16)
        info.update(read_script(live, script, include_bytecode))
        info['script'] = '0x%08X' % script
        info['note'] = ('Compiled by the running game (xNVSE CompileScript). The bytecode starts with a 4-byte '
                        'scriptname header xNVSE writes before compiling.')
        return info

    def hot_swap(self, script, source, force=False):
        from .fnv_deep import DeepTools
        live = self.live
        live.in_game()
        deep = getattr(live, 'deep', None) or DeepTools(live)
        target, target_info, owner = deep.script_form(script)
        compiled = self.compile_ingame(source, include_bytecode=False)
        if not compiled['compiled']:
            raise DataError('COMPILE_FAILED', 'The new source does not compile', compiled)
        fresh = int(compiled['script'], 16)
        old = read_script(live, target, False)
        new_vars = {v['name'].lower(): v['index'] for v in compiled['variables']}
        old_vars = {v['name'].lower(): v['index'] for v in old['variables']}
        moved = {n: (old_vars[n], new_vars[n]) for n in old_vars if n in new_vars and old_vars[n] != new_vars[n]}
        dropped = sorted(set(old_vars) - set(new_vars))
        added = sorted(set(new_vars) - set(old_vars))
        if (moved or dropped) and not force:
            raise DataError('VARIABLES_CHANGED', 'Running instances keep their variables by index: keep the old '
                            'variables in the same order (append new ones at the end) or pass force=true',
                            {'moved': moved, 'dropped': dropped, 'added': added})
        live.changing('script hot swap')
        # both scripts' fields before the swap: the undo writes them back (U3, S7 review I3), so it is safe to repeat
        # and also repairs a half-done earlier undo
        spans = [(SCRIPT_HEADER, 0x10), (SCRIPT_DATA, 4), (SCRIPT_REFS, 8), (SCRIPT_VARS, 8)]
        saved = {name: live.reads([(base + off, n) for off, n in spans]) for name, base in (('target', target),
                                                                                           ('holder', fresh))}
        if any(v is None for vs in saved.values() for v in vs):
            raise DataError('UNREADABLE', 'A script object is unreadable')     # before the entry and any write
        old_data = struct.unpack('<I', saved['target'][1])[0]
        # The intent first (round 4 M3, N10): a lost reply or SWAP_FAILED after some writes landed still leaves an
        # entry, and its undo writes the saved fields back (harmless when no write landed).
        entry = live.journal.add({'kind': 'script_hot_swap', 'state': 'pending', 'script': target_info.get('formId'),
                                  'target': '0x%08X' % target, 'holder': '0x%08X' % fresh,
                                  'undo': {'op': 'swap_script', 'target': '0x%08X' % target, 'holder': '0x%08X' % fresh,
                                           'data': '0x%08X' % old_data,
                                           'spans': {k: [v.hex() for v in vs] for k, vs in saved.items()}}})
        swapped = swap_script_code(live, target, fresh)
        live.journal.confirm(entry['id'])
        return {'script': target_info, 'owner': owner, 'swapped': swapped, 'variablesAdded': added,
                'variablesMoved': moved or None, 'variablesDropped': dropped or None,
                'statements': len(compiled.get('statements') or []), 'journalId': entry['id'],
                'note': 'Running instances use the new code from their next run and keep their variable values. Variables '
                        'added by the new code do not exist in instances that were already running (reads give 0 and '
                        'the game logs "Variable ID not found"); instances created later have them. fnv_undo swaps the '
                        'old code back.'}


# ===================================================================================== helpers
# xNVSE loop starts (While, ForEach; xNVSE CommandTable opcodes, read from an in-game compile) and Loop. A loop
# start's data begins with a u32 absolute offset (from the first bytecode byte) of the statement after its Loop.
_LOOP_STARTS = (0x153B, 0x153D)
_LOOP_END = 0x153C


def _statements(data):
    """(offset, opcode, data offset, data length) for each statement; ReferenceFunction (0x1C) carries
    its reference index before the real opcode (xNVSE ScriptIterator::ReadLine)."""
    out, o = [], 0
    while o < len(data):
        if len(data) - o < 4:
            raise ValueError('bytecode ends inside a statement header at %d' % o)
        op, length = struct.unpack_from('<HH', data, o)
        head = 4
        if op == 0x1C:
            op, length = struct.unpack_from('<HH', data, o + 4)
            head = 8
        out.append((o, op, o + head, length))
        o += head + length
    if o != len(data):
        raise ValueError('bytecode statements overrun the data (%d of %d)' % (o, len(data)))
    return out


def drop_partial_scriptname(data):
    """The in-game compile (xNVSE CompileScriptEx) runs as a partial script: it writes a scriptname statement into
    the buffer before compiling, and the source's own `scn` writes a second one. GECK bytecode has one, and xNVSE
    reads the begin block at a fixed offset after it (a Function block is found at byte 8), so drop the first 4
    bytes. While/ForEach store absolute offsets into the buffer, so each is moved back by 4 too."""
    if data[:8] != b'\x1d\0\0\0\x1d\0\0\0':
        raise ValueError('unexpected bytecode start %s' % data[:8].hex())
    statements = _statements(data)
    ends = {o for (o, op, _, n), nxt in zip(statements, statements[1:] + [(len(data), 0, 0, 0)])
            for o in [nxt[0]] if op == _LOOP_END}
    out = bytearray(data[4:])
    for o, op, at, length in statements:
        if length < 4:
            continue
        target = struct.unpack_from('<I', data, at)[0]
        if op in _LOOP_STARTS:
            if target not in ends:
                raise ValueError('loop at %d jumps to %d, which does not follow a Loop' % (o, target))
            struct.pack_into('<I', out, at - 4, target - 4)
        elif target in ends and op >= 0x1000 and op != _LOOP_END:
            raise ValueError('statement %04X at %d looks like a loop start this builder does not know: '
                             'its offsets cannot be moved' % (op, o))
    return bytes(out)


def _hexs(text):
    from .fnv_link import hexs
    return hexs(text)


def read_record(path, offset):
    with open(path, 'rb') as f:
        f.seek(offset)
        head = f.read(24)
        if len(head) != 24:
            raise codec.FormatError('truncated record header', offset)
        tag, size, flags, form_id, vc1, version, vc2 = codec.RECORD_HEADER.unpack(head)
        data = f.read(size)
        if len(data) != size:
            raise codec.FormatError('record %r overruns the end of the file' % tag, offset)
    record = codec.Record(tag.decode('latin-1'), form_id, flags, vc1, version, vc2)
    if flags & codec.COMPRESSED:
        record._compressed = data
    else:
        record._subrecords = codec.parse_subrecords(data, offset + 24)
    return record


def _changed_tags(old, new):
    def by_tag(record):
        out = {}
        for s in record.subrecords:
            out.setdefault(s.tag, []).append(s.data)
        return out
    a, b = by_tag(old), by_tag(new)
    return sorted(t for t in set(a) | set(b) if a.get(t) != b.get(t))


# 4-byte subrecords that hold numbers, never a form id
NOT_FORMS = {'DATA', 'XSCL', 'ETYP', 'XCNT', 'XLCM', 'QOBJ', 'INDX', 'FLTV', 'FNAM', 'XHLP', 'XRDS', 'XACT', 'XPRD',
             'ANAM', 'DNAM', 'BNAM', 'ENIT', 'VNAM', 'NNAM', 'RCLR', 'XCLW', 'XCLC', 'XAMC', 'XHLT', 'XLKR_COUNT'}

STRING_TAGS = {'EDID', 'FULL', 'DESC', 'MODL', 'ICON', 'MICO', 'SCTX', 'NNAM', 'TNAM', 'XATO', 'ITXT', 'CNAM_TEXT',
               'NAM1', 'RNAM', 'ONAM', 'BMCT', 'MOD2', 'MOD3', 'MOD4', 'SCVR'}


def decode_subrecord(rtype, tag, data, is_form=None, form_name=None):
    """A readable value for common subrecords, or None (shown as hex or as a form reference). is_form(raw id): a 4-byte
    field that names a record is a form id even when its bytes read as text (R9). Subrecords with a layout in
    esp/layouts.py come back by the field names fnv_spec "set" takes; form_name(raw id) names their FormIDs."""
    from .esp import layouts
    named = layouts.decode(rtype, tag, data, form_name)
    if named is not None:
        return named
    if tag in STRING_TAGS or (tag == 'NAM1' and rtype == 'INFO'):
        if len(data) == 4 and tag != 'SCTX' and is_form is not None and is_form(struct.unpack('<I', data)[0]):
            return None
        if not data or (data.endswith(b'\0') and all(c >= 0x20 or c in (9, 10, 13) for c in data[:-1])) or tag == 'SCTX':
            return data.rstrip(b'\0').decode('cp1252', 'replace')
    if tag == 'SCHR' and len(data) >= 20:
        unused, refs, size, variables, stype, flags = struct.unpack_from('<IIIIHH', data)
        return {'references': refs, 'dataSize': size, 'variables': variables,
                'type': {0: 'object', 1: 'quest', 0x100: 'effect'}.get(stype, stype), 'flags': flags}
    if tag == 'SLSD' and len(data) >= 24:
        return {'index': struct.unpack_from('<I', data)[0], 'type': {0: 'float', 1: 'int', 2: 'string', 3: 'array'}.get(data[16], 'float')}
    if tag == 'SCDA':
        return {'bytecode': len(data), 'statements': len(_statement_offsets(data))}
    if rtype == 'WEAP' and tag == 'DATA' and len(data) >= 15:
        value, health, weight, damage, clip = struct.unpack_from('<iifhB', data)
        return {'value': value, 'health': health, 'weight': round(weight, 3), 'damage': damage, 'clipSize': clip}
    if rtype in ('MISC', 'KEYM') and tag == 'DATA' and len(data) >= 8:
        value, weight = struct.unpack_from('<if', data)
        return {'value': value, 'weight': round(weight, 3)}
    if rtype == 'AMMO' and tag == 'DATA' and len(data) >= 13:
        # speed, flags (+3 unused), value, clip rounds: the weight is in DAT2
        speed, flags, value, clip = struct.unpack_from('<fB3xiB', data)
        return {'speed': round(speed, 3), 'flags': flags, 'value': value, 'clipRounds': clip}
    if rtype == 'AMMO' and tag == 'DAT2' and len(data) >= 12:
        per_shot, projectile, weight = struct.unpack_from('<IIf', data)
        return {'projectilesPerShot': per_shot, 'projectile': '%08X' % projectile, 'weight': round(weight, 3)}
    if rtype == 'ARMO' and tag == 'DATA' and len(data) >= 12:
        value, health, weight = struct.unpack_from('<iif', data)
        return {'value': value, 'health': health, 'weight': round(weight, 3)}
    if rtype == 'GLOB' and tag == 'FNAM' and data:
        return {'type': {ord('s'): 'short', ord('l'): 'long', ord('f'): 'float'}.get(data[0], data[0])}
    if rtype == 'GLOB' and tag == 'FLTV' and len(data) == 4:
        return round(struct.unpack('<f', data)[0], 6)
    if rtype == 'QUST' and tag == 'DATA' and len(data) >= 2:
        return {'flags': data[0], 'priority': data[1], 'scriptDelay': round(struct.unpack_from('<f', data, 4)[0], 3)
                if len(data) >= 8 else None}
    if rtype == 'QUST' and tag == 'INDX' and len(data) >= 2:
        return {'stage': struct.unpack_from('<h', data)[0]}
    if tag in ('OBND',) and len(data) == 12:
        return list(struct.unpack('<6h', data))
    return None


def _statement_offsets(data):
    from .fnv_deep import statement_offsets
    return statement_offsets(data)


# ------------------------------------------------------------------ live script reading and swapping
SCRIPT_HEADER = 0x18     # ScriptHeaderData (0x14 bytes): unused, refCount, dataSize, varCount, type, flags
SCRIPT_DATA = 0x30
SCRIPT_REFS = 0x44       # BSSimpleList<ScriptReferencedObject*>
SCRIPT_VARS = 0x4C       # BSSimpleList<ScriptVariableInfo*>


def read_script(live, script, include_bytecode=True):
    header, data_ptr = live.reads([(script + SCRIPT_HEADER, 0x14)])[0], live.u32s([script + SCRIPT_DATA])[0]
    _, refs, size, variables, stype, flags = struct.unpack('<IIIIHH', header)
    var_ptrs = live.walk_list(script + SCRIPT_VARS, 512)
    raws = live.reads([(p, 0x20) for p in var_ptrs]) if var_ptrs else []
    names = live.link.batch([('rs', '%x' % struct.unpack_from('<I', r, 0x18)[0], '80') for r in raws if r]) if raws else []
    out_vars = []
    for raw, name in zip([r for r in raws if r], names):
        index, = struct.unpack_from('<I', raw, 0)
        out_vars.append({'index': index, 'name': name.get('text') if name.get('ok') else None,
                         'type': {0: 'float', 1: 'int', 2: 'string', 3: 'array', 4: 'ref'}.get(raw[0x10], raw[0x10])})
    ref_ptrs = live.walk_list(script + SCRIPT_REFS, 512)
    ref_raw = [r for r in (live.reads([(p, 0x10) for p in ref_ptrs]) if ref_ptrs else []) if r]
    # ScriptReferencedObject: name String (8), form (4), variable index (4): a form, or a local ref variable
    ref_forms = live.form_ids([struct.unpack_from('<I', r, 8)[0] for r in ref_raw]) if ref_raw else []
    references = []
    for raw, form in zip(ref_raw, ref_forms):
        if form:
            references.append(dict(form, kind='form'))
        else:
            references.append({'kind': 'variable', 'index': struct.unpack_from('<I', raw, 12)[0]})
    data = live.reads([(data_ptr, min(size, 0xFF00))])[0] if data_ptr and size else b''
    out = {'type': {0: 'object', 1: 'quest', 0x100: 'effect'}.get(stype, stype), 'dataSize': size,
           'variables': sorted(out_vars, key=lambda v: v['index']),
           'references': references, 'statements': _statement_offsets(data) if data else []}
    if include_bytecode:
        out['bytecode'] = data.hex()
    return out


def swap_script_code(live, a, b):
    """Exchange two Script objects' compiled code: header counts (not the type and flags), data, reference
    and variable lists. Both objects stay alive, so swapping again restores the first."""
    spans = [(SCRIPT_HEADER, 0x10), (SCRIPT_DATA, 4), (SCRIPT_REFS, 8), (SCRIPT_VARS, 8)]
    ra = live.reads([(a + off, n) for off, n in spans])
    rb = live.reads([(b + off, n) for off, n in spans])
    if None in ra or None in rb:
        raise DataError('UNREADABLE', 'A script object is unreadable')
    ops = []
    for (off, _), va, vb in zip(spans, ra, rb):
        ops += [('wr', '%x' % (a + off), vb.hex()), ('wr', '%x' % (b + off), va.hex())]
    results = live.link.batch(ops)  # one request: the swap happens within one frame
    if not all(r.get('ok') for r in results):
        raise DataError('SWAP_FAILED', 'Writing the script fields failed', results)
    return {'fields': ['header counts', 'data', 'references', 'variables'], 'target': '0x%08X' % a, 'holder': '0x%08X' % b}


# ------------------------------------------------------------------ lint
TOKEN = re.compile(r'"[^"]*"|[A-Za-z_][\w.]*|0x[0-9A-Fa-f]+|\d+\.?\d*|==|!=|<=|>=|&&|\|\||[-+*/()<>,{}:=!]')


def lint_script(source, engine, edid_lookup=None):
    """Static checks against the game's command tables: structure (scn, begin/end, if/endif), block types,
    variables, unknown commands, argument counts, and EditorIDs that no active plugin defines."""
    problems = []

    def add(line, severity, code, message):
        problems.append({'line': line, 'severity': severity, 'code': code, 'message': message})

    commands = {}
    if engine is not None:
        for c in engine.commands:
            for key in (c['name'], c.get('short')):
                if key:
                    commands.setdefault(key.lower(), c)
    blocks = {b.lower() for b in SCRIPT_BLOCKS} | BLOCK_ALIASES | {'function'}
    variables, stack, in_block, seen_scn = {}, [], None, False
    lines = source.replace('\r', '').split('\n')
    for n, raw in enumerate(lines, 1):
        text = raw.split(';', 1)[0].strip()
        if not text:
            continue
        if not re.search(r'\w', text):
            # a line of ====, ---- or `` (vanilla scripts have them; the compiler skips them) (P8)
            add(n, 'warning', 'NOT_A_STATEMENT', 'This line has no statement (the compiler skips it)')
            continue
        text = re.sub(r'^([A-Za-z_]\w*)\.\s+(?=[A-Za-z_])', r'\1.', text)    # `Ref. Cmd` compiles as Ref.Cmd (P8)
        head = re.match(r'([A-Za-z_][\w.]*)(.*)', text)
        words = ([head.group(1)] + head.group(2).split()) if head else text.split()
        first = words[0].lower()
        if not seen_scn:
            if first not in ('scn', 'scriptname'):
                add(n, 'error', 'NO_SCRIPTNAME', 'The first statement must be "scn <ScriptName>"')
            seen_scn = True
            if first in ('scn', 'scriptname'):
                if len(words) < 2:
                    add(n, 'error', 'BAD_SCRIPTNAME', 'scn takes one name')
                elif len(words) > 2:     # the compiler takes the first word (188TradingPostBehavior "... Script") (P8)
                    add(n, 'warning', 'BAD_SCRIPTNAME', 'scn takes one name; the words after %s are ignored' % words[1])
                continue
        if first in DECLARATIONS:
            if in_block:
                add(n, 'warning', 'DECLARATION_IN_BLOCK', 'Declare variables before the first begin block')
            for name in words[1:]:
                key = name.lower().rstrip(',')
                if key in variables:  # vanilla scripts do this and compile
                    add(n, 'warning', 'DUPLICATE_VARIABLE', 'Variable %s declared twice' % name)
                if key in commands:
                    add(n, 'warning', 'VARIABLE_SHADOWS_COMMAND', '%s is also a command name' % name)
                variables[key] = first
            continue
        if first == 'begin':
            if in_block:
                add(n, 'error', 'NESTED_BEGIN', 'begin inside a block: close the previous one with end')
            block = words[1] if len(words) > 1 else ''
            if block.lower().rstrip('{') not in blocks:
                add(n, 'error', 'UNKNOWN_BLOCK', 'Unknown block type %r (known: %s...)' % (block, ', '.join(SCRIPT_BLOCKS[:6])))
            in_block = (block, n)
            continue
        if first == 'end':
            if stack:
                add(stack[-1][1], 'error', 'UNCLOSED_IF', 'if without endif before the end of the block')
                stack.clear()
            if not in_block:
                add(n, 'error', 'END_WITHOUT_BEGIN', 'end without begin')
            in_block = None
            continue
        if not in_block:
            add(n, 'error', 'OUTSIDE_BLOCK', 'Statement outside a begin/end block')
        if first == 'if':
            stack.append(('if', n))
        elif first in ('elseif', 'else'):
            if not stack:  # after a stray endif; the compiler accepts it
                add(n, 'warning', 'ELSE_WITHOUT_IF', '%s without if' % first)
        elif first == 'endif':
            if not stack:  # the game's compiler accepts a stray endif (GoodspringsRadioScript has one)
                add(n, 'warning', 'ENDIF_WITHOUT_IF', 'endif without if (accepted by the compiler, but a mistake)')
            else:
                stack.pop()
        elif first == 'while':
            stack.append(('while', n))
        elif first == 'loop':
            if stack and stack[-1][0] == 'while':
                stack.pop()
        elif first in ('set', 'let'):
            target = words[1] if len(words) > 1 else ''
            if first == 'set' and (len(words) < 4 or words[2].lower() != 'to'):
                add(n, 'error', 'BAD_SET', 'set <variable> to <expression>')
            name = target.split('.')[-1].lower() if '.' not in target else None
            if name is not None and name not in variables and not edid_lookup_hit(edid_lookup, target, {'GLOB'}):
                add(n, 'error', 'UNDECLARED_VARIABLE', 'Variable %s is not declared' % target)
        if first in ('if', 'elseif', 'set', 'let', 'return', 'else', 'endif', 'while', 'loop'):
            expression = words[1:] if first not in ('set', 'let') else words[3:]
            _check_tokens(n, ' '.join(expression), commands, variables, edid_lookup, add)
            continue
        _check_call(n, text, commands, variables, edid_lookup, add, statement=True)
    if in_block:
        add(in_block[1], 'error', 'UNCLOSED_BLOCK', 'begin %s without end' % in_block[0])
    if stack:
        add(stack[-1][1], 'error', 'UNCLOSED_IF', '%s without its end' % stack[-1][0])
    errors = [p for p in problems if p['severity'] == 'error']
    return {'ok': not errors, 'errors': len(errors), 'warnings': len(problems) - len(errors), 'problems': problems,
            'variables': variables, 'checkedCommands': len(commands),
            'note': 'Static checks only; fnv_compile_ingame runs the game\'s own compiler.' +
                    ('' if engine is not None else ' (no engine map: commands not checked)')}


def edid_lookup_hit(lookup, name, types=None):
    if not lookup:
        return True  # cannot tell: do not report
    found = lookup(name)
    return bool(found and (types is None or found & types))


def _split_args(text):
    out, depth, current, quote = [], 0, '', False
    for ch in text:
        if ch == '"':
            quote = not quote
        if not quote and ch in '([{':
            depth += 1
        elif not quote and ch in ')]}':
            depth -= 1
        if not quote and depth == 0 and ch in ' ,\t':
            if current:
                out.append(current)
            current = ''
            continue
        current += ch
    if current:
        out.append(current)
    return out


def _check_call(n, text, commands, variables, lookup, add, statement=False):
    words = _split_args(text)
    if not words:
        return
    head = words[0]
    ref, _, name = head.rpartition('.')
    command = commands.get(name.lower())
    if not command:
        if statement and commands:
            add(n, 'error', 'UNKNOWN_COMMAND', 'Unknown command %r (not in the vanilla, xNVSE or JIP LN tables)' % name)
        return
    if ref and ref.lower() not in variables and ref.lower() not in KNOWN_NAMES and lookup and not lookup(ref):
        add(n, 'warning', 'UNKNOWN_REFERENCE', '%s is not a variable or an EditorID in the active plugins' % ref)
    params = command.get('params') or []
    args = words[1:]
    required = sum(1 for p in params if not p.get('optional'))
    if not command.get('paramsUnresolved') and params is not None and command.get('source') == 'vanilla':
        if len(args) < required:
            add(n, 'error', 'TOO_FEW_ARGUMENTS', '%s needs %d argument(s), got %d' % (command['name'], required, len(args)))
        elif len(args) > len(params) and not params and command['name'].lower() not in VARIADIC_COMMANDS:
            # the engine ignores tokens after a command with no parameters (RemoveScriptPackage, StopCombat...): an
            # info, since `StopCombat MyNPC` may mean MyNPC.StopCombat (P8, S6 review B M4)
            add(n, 'info', 'EXTRA_TOKENS_IGNORED', '%s takes no arguments: %s is ignored (did you mean %s.%s?)'
                % (command['name'], ' '.join(args), args[0], command['name']))
        elif len(args) > len(params) and command['name'].lower() not in VARIADIC_COMMANDS:
            add(n, 'warning', 'TOO_MANY_ARGUMENTS', '%s takes %d argument(s), got %d' % (command['name'], len(params), len(args)))
    for arg, param in zip(args, params):
        types = FORM_TYPES_FOR_PARAM.get(param.get('type'))
        if not types or not re.match(r'^[A-Za-z_]\w*$', arg) or arg.lower() in variables or arg.lower() in KNOWN_NAMES:
            continue
        if lookup:
            found = lookup(arg)
            if not found:
                add(n, 'warning', 'UNKNOWN_EDITOR_ID', '%s (%s argument of %s) is not an EditorID in the active plugins'
                    % (arg, param.get('type'), command['name']))
            elif not found & types and not ({'REFR', 'ACHR', 'ACRE'} & types and found & {'REFR', 'ACHR', 'ACRE'}):
                add(n, 'warning', 'WRONG_FORM_TYPE', '%s is a %s, %s expects %s' % (arg, '/'.join(sorted(found)),
                                                                                    command['name'], param.get('type')))


def _check_tokens(n, expression, commands, variables, lookup, add):
    skip_until = -1
    for match in re.finditer(r'(?<![\w."])([A-Za-z_][\w]*\.)?([A-Za-z_]\w*)\s*', expression):
        if match.start() < skip_until:
            continue  # an argument of the command call checked just before
        ref, name = match.group(1), match.group(2)
        key = name.lower()
        if key in commands:
            # the call's arguments end at the first operator or closing parenthesis
            call = re.split(r'==|!=|<=|>=|<|>|&&|\|\||\)|\+|(?<=\s)-|\*|/', expression[match.start():])[0]
            _check_call(n, call.strip(' ('), commands, variables, lookup, add)
            skip_until = match.start() + len(call)
            continue
        if key in variables or key in FLOW_WORDS or key in KNOWN_NAMES or ref:
            continue  # quest.variable references are not checked offline
        if lookup and not lookup(name):
            add(n, 'warning', 'UNKNOWN_NAME', '%s is not a declared variable, a command or an EditorID' % name)
