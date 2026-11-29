"""fnv_replay (Plan 2, D-time.md section 6): record the input the bridge sends, frame by frame, and play it again.

record name      save the game (the replay's start), seed the random number generator (fnv_rng) and the frame
                 counter's start; from then on every input job (fnv_input, fnv_play, fnv_test steps: they all go through the
                 injector) is kept with its frame offset
stop             write state/fnv/replays/<name>.json: save, seed, jobs with frame offsets
play name        load the save, seed the generator again, hold the frame gate and step to each job's frame, queue the
                 job, and step on to the end; the game is left held at the last frame (release with fnv_time)
list             the saved replays
verify name      play the replay twice (or once, against=<run> such as record) with a run fingerprint and name the
                 first frame, field and entity that differ, with the random draws of that frame by caller on both sides
                 (fnv_determinism: per-frame values from the companion sampler, actor snapshots every FP_EVERY frames)

record and verify keep a fingerprint run in state/fnv/replays/<name>.runs/<run>.json: record's run is named record
(per-frame values; the draw callers are those still in the hook's ring at stop), verify's runs play1, play2...

Only input sent through the bridge is recorded; a person's own key presses are not (the injector's own format, as the
plan says). Timing is exact to the frame under the gate; what the game does with the same input in the same frames
depends on everything else being equal (deterministic mode, fnv_time).
"""
import json
import time
from pathlib import Path

from .fnv_conv import ConvError, verdict
from .fnv_determinism import Fingerprint, compare
from .fnv_inject import Injector, shared_time
from .fnv_time import STEP_MAX, _frame, frame_ops

DEFAULT_SEED = 20261111
FP_EVERY = 10              # frames between actor snapshots while a fingerprinted replay plays
# A fingerprinted play (verify) steps with this fixed frame step: with frames of real length, game time and every
# timer drifted from the first frame between two plays of the same replay (live check 2026-11-30).
VERIFY_FPS = 60
RECORD_FRAMES = 0xFFC0     # the longest record the fingerprint sampler keeps (its ring)


def _valid_name(name):
    return isinstance(name, str) and bool(name) and name.replace('_', '').replace('-', '').isalnum() and name.isascii()


class ReplayTools:
    def __init__(self, live, agent=None):
        self.live = live
        self.agent = agent
        self.recording = None

    @property
    def folder(self):
        path = Path(self.live.project.state_dir) / 'fnv' / 'replays'
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _frame(self):
        return _frame(self.live.link.batch(frame_ops())[1])

    def record(self, name, seed=None):
        self.live.in_game()
        if self.recording:
            raise ConvError('ALREADY_RECORDING', 'A replay (%s) is being recorded. Next: stop.' % self.recording['name'])
        if not _valid_name(name):
            raise ConvError('BAD_ARGUMENTS', 'name uses letters, digits, _ and - only.')
        save = 'replay_%s' % name
        self.live.game.guard_direct('write a save into your real game')
        out = self.live.console('save %s' % save)
        time.sleep(1.0)
        seed = DEFAULT_SEED if seed is None else int(seed)
        if self.agent is not None:
            self.agent.rng(seed)
        fingerprint, fp_error = Fingerprint(self.live), None
        try:
            fingerprint.begin(RECORD_FRAMES)
        except Exception as e:  # noqa: BLE001 - the recording works without it; verify against=record says so
            fingerprint, fp_error = None, str(e)[:200]
        start = self._frame()
        if fingerprint is not None:
            fingerprint.set_start(start)
            fingerprint.snapshot(0)
        self.recording = {'name': name, 'save': save, 'seed': seed, 'startFrame': start, 'jobs': [],
                          'started': time.time()}
        self._fingerprint = fingerprint

        def keep(op, frame):
            if self.recording is not None:
                self.recording['jobs'].append({'offset': int(frame or self._frame()) - start, 'op': list(op)})
        self.live.replay_recorder = keep
        return verdict('Recording replay %s from frame %d' % (name, start),
                       'The game was saved as %s and the random number generator seeded with %d. Input sent through '
                       'the bridge (fnv_input, fnv_play, fnv_test steps) is kept with its frame. stop writes the replay.'
                       % (save, seed), save=save, seed=seed, saveOutput=out.get('output'),
                       fingerprint='on' if fingerprint is not None else 'off: %s' % fp_error)

    def stop(self):
        if not self.recording:
            raise ConvError('NOT_RECORDING', 'No replay is being recorded.')
        rec = self.recording
        self.recording = None
        self.live.replay_recorder = None
        try:
            rec['endOffset'] = self._frame() - rec['startFrame']
        except Exception:  # noqa: BLE001 - the last job's frame is the end
            rec['endOffset'] = max([j['offset'] for j in rec['jobs']] or [0])
        path = self.folder / ('%s.json' % rec['name'])
        path.write_text(json.dumps(rec, indent=1), encoding='utf-8')
        fingerprint, self._fingerprint = getattr(self, '_fingerprint', None), None
        run = None
        if fingerprint is not None:
            try:
                fingerprint.snapshot(rec['endOffset'])
                run = self._save_run(rec['name'], 'record', fingerprint.finish())
            except Exception as e:  # noqa: BLE001 - the replay itself is written
                run = 'not kept: %s' % str(e)[:200]
        return verdict('Replay %s: %d input jobs over %d frames' % (rec['name'], len(rec['jobs']), rec['endOffset']),
                       'Written to %s.' % path, path=str(path), jobs=len(rec['jobs']), frames=rec['endOffset'],
                       fingerprintRun=run)

    # ------------------------------------------------------------------ fingerprint runs
    def _runs_folder(self, name):
        path = self.folder / ('%s.runs' % name)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _save_run(self, name, run_id, data):
        data = dict(data, replay=name, run=run_id, written=time.time())
        (self._runs_folder(name) / ('%s.json' % run_id)).write_text(json.dumps(data), encoding='utf-8')
        return run_id

    def _load_run(self, name, run_id):
        if not _valid_name(run_id):
            raise ConvError('BAD_ARGUMENTS', 'against names a run: letters, digits, _ and - only (record, play1...).')
        path = self._runs_folder(name) / ('%s.json' % run_id)
        if not path.is_file():
            known = sorted(p.stem for p in self._runs_folder(name).glob('*.json'))
            raise ConvError('NO_RUN', 'Replay %s has no run %s. Next: use one of %s, or leave against out.'
                            % (name, run_id, ', '.join(known) or '(none yet)'))
        return json.loads(path.read_text(encoding='utf-8'))

    def verify(self, name, against=None, load=True):
        """Play with a fingerprint (twice, or once against a stored run) and compare the two runs."""
        if not _valid_name(name):
            raise ConvError('BAD_ARGUMENTS', 'name uses letters, digits, _ and - only.')
        base = self._load_run(name, against) if against else None
        runs = []
        for k in range(1 if base else 2):
            if k:      # play leaves the gate held; the next load needs frames to run
                shared_time(self.live)[0].release()
            runs.append(self.play(name, load, fingerprint=True)['fingerprintRun'])
        a = base if base else self._load_run(name, runs[0])
        b = self._load_run(name, runs[-1])
        result = compare(a, b)
        labels = (against or runs[0], runs[-1])
        if result['same']:
            text = 'The runs match over %d frames (%d actor snapshots)' % (result['framesCompared'],
                                                                         result['snapshotsCompared'])
            why = ('Every per-frame value (random draws and index, game time, player position, high-process actor '
                   'count) and every actor snapshot (form id, position, health, package) was equal in %s and %s.'
                   % labels)
        else:
            first, entity = result['firstFrame'], result['firstEntity']
            if first:
                text = 'The runs first differ at frame %d: %s' % (first['offset'], ', '.join(
                    '%s %s vs %s' % (f['field'], f['a'], f['b']) for f in first['fields'][:3]))
            else:
                diff = entity['differences'][0]
                text = 'The runs first differ in the actor snapshot at frame %d (equal at %s): %s %s' % (
                    entity['offset'], entity['after'], diff['entity'], diff['field'])
            why = ('Frames count from the start of each run (%s against %s). drawsAtFrame lists the random draws of '
                   'that frame by caller on both sides.' % labels)
        if not result['framesCompared']:
            text, why = 'No frames to compare', 'The runs have no per-frame values in common (see notes).'
        return verdict(text, why, runs=list(labels), compared=result,
                       notes=sorted(set((a.get('notes') or []) + (b.get('notes') or []))) or None)

    def play(self, name, load=True, timeout=180, fingerprint=False):
        if not _valid_name(name):      # bug hunt 2026-11-18: "..\x" read a file outside the replays folder
            raise ConvError('BAD_ARGUMENTS', 'name uses letters, digits, _ and - only.')
        path = self.folder / ('%s.json' % name)
        if not path.is_file():
            raise ConvError('NO_REPLAY', 'No replay %s (see list).' % name)
        rec = json.loads(path.read_text(encoding='utf-8'))
        if load:
            self.live.game.guard_direct('load a save of your real game')
            self.live.link.schedule(0, 'load "%s"' % rec['save'])
            time.sleep(1.0)
            self.live.game.wait_in_game(time.monotonic() + timeout, start='replay:%s' % name)
        # Hold first, then seed: frames that ran between the seed and the hold drew a different number of times in
        # each play (live check 2026-11-30: the index differed at frame 1).
        control, _ = shared_time(self.live)
        control.hold()
        if self.agent is not None:
            self.agent.rng(int(rec['seed']))
        done, at = [], 0
        fp = None
        if fingerprint:
            fp = Fingerprint(self.live)
            try:
                fp.begin(int(rec.get('endOffset') or 0))
                fp.set_start(self._frame())
                fp.snapshot(0)
            except Exception:
                try:
                    fp.finish()
                    control.release()
                except Exception:  # noqa: BLE001 - the fingerprint's own error is what the caller needs
                    pass
                raise

        def step(frames):
            if fp is None:
                return self._step(control, frames)
            done_frames = 0
            while done_frames < frames:   # pieces ending on FP_EVERY: an actor snapshot and a draw read after each
                piece = min(frames - done_frames, FP_EVERY - (at + done_frames) % FP_EVERY)
                self._step(control, piece, VERIFY_FPS)
                done_frames += piece
                fp.drain()
                fp.snapshot(at + done_frames)
            return frames
        try:
            # inside the try: a failed injector install used to leave the gate closed (bug hunt 2026-11-18)
            injector = Injector.of(self.live)
            injector.ensure()
            for job in sorted(rec['jobs'], key=lambda j: j['offset']):
                gap = int(job['offset']) - at
                if gap > 0:
                    at += step(gap)
                result = injector.batch([tuple(job['op'])])[0]
                done.append({'offset': job['offset'], 'op': ' '.join(job['op'][:2]), 'ok': bool(result.get('ok'))})
            rest = int(rec.get('endOffset') or at) - at
            if rest > 0:
                at += step(rest)
        except Exception:
            if fp is not None:
                try:
                    fp.finish()
                except Exception:  # noqa: BLE001 - the replay's own error is what the caller needs
                    pass
            try:
                control.release()
            except Exception:  # noqa: BLE001 - a dead pipe here must not replace the error of the replay
                pass
            raise
        return verdict('Replayed %s: %d jobs over %d frames; the game is held at the end' % (name, len(done), at),
                       'Loaded %s, seeded the generator with %s, then stepped the frame gate to each job. Inspect the '
                       'state now; fnv_time release lets the game run.' % (rec['save'], rec['seed']),
                       jobs=done, frames=at, fingerprintRun=self._finish_run(name, fp))

    def _finish_run(self, name, fp):
        if fp is None:
            return None
        numbers = [int(p.stem[4:]) for p in self._runs_folder(name).glob('play*.json') if p.stem[4:].isdigit()]
        return self._save_run(name, 'play%d' % (max(numbers or [0]) + 1), fp.finish())

    @staticmethod
    def _step(control, frames, fps=None):
        """Step `frames` frames in pieces the frame step accepts (it stops at STEP_MAX: a quiet stretch of a few
        minutes was refused), with a fixed frame step of fps when given. Returns the frames stepped."""
        left = frames
        while left > 0:
            piece = min(left, STEP_MAX)
            if fps:
                control.step(piece, fps)
            else:
                control.step(piece)
            left -= piece
        return frames

    def list(self):
        rows = []
        for p in sorted(self.folder.glob('*.json')):
            try:
                rec = json.loads(p.read_text(encoding='utf-8'))
            except ValueError:
                continue
            rows.append({'name': rec.get('name'), 'jobs': len(rec.get('jobs') or []), 'frames': rec.get('endOffset'),
                         'save': rec.get('save')})
        return verdict('%d replays' % len(rows), None, replays=rows)

    def run(self, action, **a):
        if action == 'record':
            return self.record(a.get('name'), a.get('seed'))
        if action == 'stop':
            return self.stop()
        if action == 'play':
            if not a.get('name'):
                raise ConvError('BAD_ARGUMENTS', 'play needs name.')
            return self.play(a['name'], a.get('load', True))
        if action == 'list':
            return self.list()
        if action == 'verify':
            if not a.get('name'):
                raise ConvError('BAD_ARGUMENTS', 'verify needs name.')
            return self.verify(a['name'], a.get('against'), a.get('load', True))
        raise ConvError('UNKNOWN_ACTION', 'Unknown action %r. Valid: record, stop, play, list, verify.' % action)
