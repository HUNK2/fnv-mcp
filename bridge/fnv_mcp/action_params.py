"""The parameters each action of a tool uses (TOOL-MERGE, bug T8).

A merged tool takes the union of its old tools' parameters, and most of them mean nothing to most actions. A tool
listed here refuses a parameter the chosen action does not use, when the call gives it a value other than its
default, so an agent learns its argument had no effect instead of it being ignored. The server checks this before
the tool runs (BridgeServer._handle_call_tool); tests/test_action_params.py keeps the table exact.

Entry: {'by': the parameter that picks the action (default 'action'), 'common': parameters every action takes,
'actions': {action: parameters it takes}}."""

ACTION_PARAMS = {
    'fnv_physics': {'actions': {
        'controller': {'ref'},
        'body': {'ref'},
        'set': {'ref', 'velocity', 'angular_velocity', 'impulse'},
        'triggers': {'seconds', 'ref'},
        'projectiles': set(),
        'query': {'position', 'radius'},
        'layers': set(),
        'collide': {'ref', 'target', 'allow_unproven'},
        'world': {'ref'},
        'water': {'ref', 'position'},
        'ragdoll': {'ref'},
    }},
    'fnv_events': {'actions': {
        'read': {'since', 'subscribe', 'unsubscribe', 'sink_since', 'ref'},
        'timeline': {'since', 'ref', 'quest', 'kinds', 'limit'},
        'timeline_start': {'kinds'},
        'timeline_stop': {'kinds'},
    }},
    'fnv_rng': {'actions': {'state': {'seed'}, 'seed': {'seed'}, 'draws': {'frames', 'seconds'}}},
    'fnv_replay': {'actions': {
        'record': {'name', 'seed'},
        'stop': set(),
        'play': {'name', 'load'},
        'list': set(),
        'verify': {'name', 'load', 'against'},
    }},
    'fnv_shader': {'actions': {
        'compile': {'source', 'profile'},
        'engine_list': {'filter'},
        'engine_show': {'name', 'disasm'},
        'template': {'name'},
        'effect_add': {'name', 'source', 'order', 'params', 'photo'},
        'effect_set': {'name', 'params', 'order', 'enabled', 'photo'},
        'effect_list': set(),
        'effect_remove': {'name', 'photo'},
        'replace': {'name', 'source', 'photo'},
        'restore': {'name'},
        'status': set(),
        'export': {'set', 'install'},
    }},
    'fnv_spec': {'actions': {
        'validate': {'spec'},
        'build': set(),
        'inspect': {'which'},
        'lookup': {'query', 'record_type', 'limit'},
        'fields': {'record_type'},
    }},
    'fnv_place': {'actions': {
        'at': {'base', 'position', 'near', 'offset', 'rotation', 'scale', 'snap', 'rest', 'export', 'count',
               'distance', 'direction'},
        'array': {'base', 'position', 'shape', 'count', 'spacing', 'columns', 'radius', 'rotation', 'snap', 'rest'},
        'nudge': {'ref', 'offset', 'local'},
        'rotate': {'ref', 'rotation'},
        'scale': {'ref', 'scale'},
        'snap': {'ref', 'align', 'rest'},
        'check': {'ref'},
        'list': set(),
        'remove': {'ref'},
    }},
    'fnv_ui_do': {'actions': {
        'click': {'target', 'label', 'menu'},
        'button': {'label', 'target', 'menu'},
        'wait': {'hours'},
        'sleep': {'hours'},
        'fast_travel': {'marker', 'target'},
        'message': {'button', 'label'},
        'close': {'menu'},
        'back': {'menu'},
        'type': {'label', 'target'},
        'close_all': set(),
    }},
    # TOOL-MERGE tier 1
    'fnv_crash': {'actions': {
        'explain': {'path', 'max_frames'},
        'latest': {'path', 'max_frames'},
        'history': {'limit', 'include_shutdown'},
        'context': {'limit'},
        'capture_on': set(),
        'capture_off': set(),
        'capture_status': set(),
    }},
    'fnv_trace': {'actions': {
        'start': {'function', 'when', 'filter', 'stack', 'allow_unproven'},
        'read': {'function', 'limit', 'include_calls', 'allow_unproven'},
        'stop': {'function', 'limit', 'include_calls', 'allow_unproven'},
        'list': set(),
    }},
    'fnv_func': {'common': {'query'}, 'actions': {
        'find': {'mode', 'status', 'limit', 'offset'},
        'code': {'max_lines', 'offset'},
        'callers': {'depth', 'limit'},
        'callees': {'depth', 'limit'},
        'strings': {'limit', 'offset'},
    }},
    'fnv_class': {'common': {'class_name'}, 'actions': {
        'layout': {'include_virtuals', 'compiler'},
        'tree': {'limit'},
        'vtable': {'limit', 'offset'},
    }},
    'fnv_record': {'actions': {
        'show': {'record', 'all_versions', 'max_bytes'},
        'find': {'query', 'record_type', 'plugin', 'limit', 'offset'},
        'users': {'record', 'types', 'limit', 'offset'},
    }},
    'fnv_quest': {'common': {'quest'}, 'actions': {'state': set(), 'targets': set()}},
    'fnv_dialogue': {'actions': {
        'now': set(),
        'tree': {'speaker', 'topic', 'scope', 'include_text', 'limit'},
    }},
    'fnv_threads': {'actions': {'list': {'brief'}, 'hang': {'samples', 'interval_ms', 'all_threads', 'brief'}}},
    'fnv_journal': {'actions': {'list': {'limit', 'include_undone'}, 'calls': {'limit', 'since_seconds', 'tool'}}},
    'fnv_memory': {'actions': {
        'address_space': {'seconds'},
        'pools': set(),
        'alloc_trace': {'seconds', 'top'},
        'refcount': {'seconds', 'pointer'},
    }},
    'fnv_profile': {'actions': {
        'sample': {'seconds', 'rate', 'threads', 'name', 'top'},
        'diff': {'before', 'after', 'top'},
        'frame': {'seconds'},
    }},
    'fnv_time': {'actions': {
        'calendar': {'set_hour', 'advance_hours', 'timescale', 'mode', 'evaluate_packages', 'allow_unproven'},
        'pause': set(), 'resume': set(), 'force_resume': set(), 'release': set(), 'status': set(),
        'hold': {'timeout_seconds'},
        'step': {'frames', 'fps'},
        'fixed': {'fps'},
        'speed': {'x'},
    }},
    'fnv_snapshot': {'actions': {
        'capture': {'name', 'items'},
        'diff': {'before', 'after'},
    }},
    'fnv_game': {'actions': {
        'launch': {'start', 'timeout_seconds', 'via'},
        'restart': {'start', 'timeout_seconds', 'via'},
        'quit': {'force', 'timeout_seconds'},
    }},
    'fnv_companion_install': {'actions': {
        'install': {'target'},
        'uninstall': {'target'},
    }},
    'fnv_menu': {'actions': {
        'state': set(),
        'tiles': {'menu', 'path', 'depth', 'max_tiles', 'traits'},
        'bindings': {'menu', 'path', 'traits'},          # task 5 (nt-render)
    }},
    # task 5 (nt-render): fnv_render state reads and fnv_visibility fade / draw
    'fnv_render': {'actions': {
        'toggle': {'name', 'arg', 'allow_unproven'},     # allow_unproven: task 1 obstacles toggle
        'imagespace': {'name', 'remove'},
        'shaders': set(),
        'lights': {'ref'},
        'sky': set(),
        'imagespace_state': set(),
        'lighting': {'ref', 'allow_unproven', 'offset'},
    }},
    'fnv_visibility': {'common': {'ref'}, 'actions': {
        'check': set(),
        'fade': set(),
        'draw': {'frames', 'allow_unproven'},
    }},
    'fnv_test': {'actions': {
        'run': {'path', 'yaml', 'name', 'relaunch_on_crash'},
        'run_all': {'folder'},
        'steps': {'steps', 'name', 'start', 'plugins', 'setup', 'teardown', 'deterministic', 'repeat',
                  'timeout_seconds', 'relaunch_on_crash'},
    }},
    # tool build task 6 (gameplay AI): the older action of each tool is its default
    'fnv_effects': {'actions': {
        'list': {'ref'},
        'log': {'mode', 'ref', 'limit'},
    }},
    'fnv_actor_ai': {'actions': {
        'state': {'ref'},
        'barks': set(),
        'census': {'ref', 'limit'},
    }},
    'fnv_reaction': {'actions': {
        'relation': {'actor', 'other'},
        'crimes': {'actor', 'limit'},
    }},
    'fnv_combat': {'actions': {
        'state': {'actor'},
        'plan': {'mode', 'actor', 'limit'},
        'threat': {'actor', 'limit'},
    }},
    'fnv_vats_odds': {'actions': {
        'odds': {'target', 'limb', 'include_terms'},
        'queue': set(),
    }},
    'fnv_systems': {'actions': {
        'formulas': set(),
        'formula': {'name', 'args'},
        'sweep': {'name', 'args', 'index', 'start', 'stop', 'steps'},
        'progression': set(),
        'needs': set(),
        'perk': {'name'},
        'barter': {'args', 'name'},
        'zone': {'name'},
        'crime': set(),
        'reputation': {'name', 'limit'},
        'challenges': {'name', 'limit'},
        'stats': {'name', 'limit'},
    }},
    # fnv_pathing: task 1 read actions (navmesh .. obstacles) and task 2 act actions (goto .. queue)
    'fnv_pathing': {'actions': {
        'actor': {'actor'},
        # ---- task 1 (nt-path-read) ----
        'navmesh': {'position', 'ref', 'radius', 'limit', 'offset'},
        'scan': {'radius', 'wait', 'limit', 'offset'},
        'door': {'ref'},
        'virtual': {'actor'},
        'obstacles': {'ref', 'allow_unproven', 'limit', 'offset'},
        # ---- end task 1 ----
        # ---- task 2 (nt-path-act) ----
        'goto': {'actor', 'to', 'position', 'radius', 'seconds'},
        'record': {'actor', 'seconds', 'limit', 'offset', 'allow_unproven'},
        'record_start': {'actor', 'allow_unproven'},
        'record_read': {'limit', 'offset'},
        'record_stop': {'limit', 'offset'},
        'route': {'to'},
        'compare': {'actor', 'to', 'position', 'radius', 'seconds', 'expected', 'tolerance', 'limit',
                    'allow_unproven'},
        'queue': {'seconds', 'limit', 'allow_unproven'},
        # ---- end task 2 ----
    }},
    # TOOL-BUILD-PLAN task 4 (saves, scripts, cells)
    'fnv_script_instances': {'actions': {'list': {'of', 'script', 'include_variables', 'limit'}, 'why': {'of'}}},
    'fnv_test_save': {'actions': {'save': {'name'}, 'load': {'name', 'timeout_seconds'}, 'list': set(),
                                  'delete': {'name'}, 'gate': set()}},
    'fnv_cell_grid': {'actions': {'grid': set(), 'reset': {'cell', 'force'}, 'stream': {'limit', 'offset'}}},
    'fnv_save_inspect': {'common': {'save'}, 'actions': {
        'inspect': {'types', 'forms', 'limit', 'offset', 'screenshot'},
        'check': {'plugin'},
        'baseline': set(),
    }},
}


def unused_arguments(tool, arguments, schema, table=None):
    """(action, [parameters the call sets that this action does not use]); (None, []) for a tool not in the table.
    A parameter counts only when its value differs from its default, so a client that sends defaults is fine."""
    entry = (ACTION_PARAMS if table is None else table).get(tool)
    if not entry:
        return None, []
    props = (schema or {}).get('properties', {})
    by = entry.get('by', 'action')
    action = (arguments or {}).get(by, (props.get(by) or {}).get('default'))
    allowed = set(entry.get('common', ())) | {by} | set(entry['actions'].get(action, ()))
    if action not in entry['actions']:
        return action, []                       # an unknown action is the schema's error to give
    unused = []
    for name, value in (arguments or {}).items():
        if name in allowed or name not in props:
            continue
        if value != (props[name] or {}).get('default'):
            unused.append(name)
    return action, sorted(unused)


def refusal(tool, action, unused, table=None):
    """The INVALID_ARGUMENT sentence for unused parameters."""
    entry = (ACTION_PARAMS if table is None else table)[tool]
    takes = sorted(set(entry.get('common', ())) | set(entry['actions'].get(action, ())))
    return '%s action=%s does not use %s; it takes %s.' % (
        tool, action, ', '.join(unused), ', '.join(takes) if takes else 'no other parameters')
