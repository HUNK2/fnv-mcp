"""Round-3 audit, group a1native: the native companion fixes (BUG-150 to BUG-166).

The C code only runs inside the game or the fake host, so these tests pin each fix in the source (the engine tests that
build and drive the companion run in the neighbouring test files, and the build itself is proved by the coordinator's
zig build). Each check names the bug it guards."""
import re
import unittest
from pathlib import Path

NATIVE = Path(__file__).resolve().parent.parent / 'native'


def src(name):
    return (NATIVE / name).read_text(encoding='utf-8')


class NativeR3(unittest.TestCase):
    def test_150_hook_stop_pops_only_for_hold_and_skip(self):
        text = src('engine/w2_stop.c')
        self.assertRegex(text, r'pop_bytes = \(mode_now == ACT_HOLD \|\| mode_now == ACT_SKIP \|\| mode_now == ACT_SKIP_FLOAT\)')
        self.assertNotIn('(uint32_t)(uintptr_t)fr, 0, 0, h->act_aux, true', text)

    def test_151_probe_build_refuses_foreign_patches(self):
        text = src('engine/fnvmcp_engine.c')
        body = text[text.index('static bool probe_build('):text.index('p->stub = probe_code')]
        for needle in ('isite_in(', 'hook_range(', 'code_patch_range(', 'cov_in_flight(', 'cov_release_range('):
            self.assertIn(needle, body)
        arm = text[text.index('static void probe_arm('):text.index('static void probe_disarm(')]
        self.assertGreaterEqual(arm.count('cov_in_flight('), 2)

    def test_152_guard_depth_read_once_and_unwind_pops(self):
        text = src('engine/w1_guard.c')
        self.assertIn('static volatile unsigned guard_depth;', text)
        self.assertEqual(text.count('unsigned depth = guard_depth;'), 2)
        unwind = text[text.index('if (record->ExceptionFlags & 0x6)'):text.index('for (unsigned k = guard_depth; k-- > 0;) {', text.index('0x6') + 400)]
        self.assertIn('guard_depth = k;', unwind)

    def test_153_input_job_released_one_poll_after_its_last_frame(self):
        text = src('engine/w1_input.c')
        self.assertNotIn('if (--j->frames_left == 0) inp_release_job(j, globals);', text)
        self.assertIn('j->frames_left--;', text)
        self.assertRegex(text, r'if \(!j->frames_left\) \{[^}]*inp_release_job\(j, globals\);[^}]*continue;')

    def test_154_stale_disconnect_cannot_end_the_next_clients_step(self):
        text = src('engine/fnvmcp_engine.c')
        self.assertIn('(client_left && !exiting)', text)
        main = text[text.index('static void main_loop(void)'):]
        self.assertLess(main.index('gate_let_go();'), main.index('gate_frame_tick();'))

    def test_155_dead_man_idle_time_never_wraps(self):
        text = src('engine/w1_gate.c')
        self.assertNotIn('GetTickCount64() - TICK_GET(last_contact)', text)
        self.assertNotIn('now - TICK_GET(last_contact)', text)
        self.assertEqual(text.count('now > contact ? now - contact : 0'), 2)

    def test_159_code_free_refuses_a_block_with_patches(self):
        text = src('engine/w5_code.c')
        free = text[text.index('"free"'):text.index('"patch"')]
        for needle in ('isite_in(', 'hook_range(', 'probe_range(', 'fail("in_use")', 'cov_release_range('):
            self.assertIn(needle, free)
        self.assertLess(free.index('fail("in_use")'), free.index('VirtualFree('))

    def test_161_probe_with_an_armed_site_stays_armed(self):
        text = src('engine/fnvmcp_engine.c')
        any_armed = text[text.index('static bool probe_any_armed('):text.index('static void probe_config(')]
        self.assertIn('probe_sites[k].state == PROBE_ARMED', any_armed)
        disarm = text[text.index('static void probe_disarm('):text.index('static bool probe_any_armed(')]
        self.assertIn('probes[probe_sites[k].probe].state = PROBE_ARMED;', disarm)

    def test_162_failed_probe_init_leaves_add_refused(self):
        text = src('engine/fnvmcp_engine.c')
        self.assertIn('if (!probes || !probe_code) return fail("not_initialized");', text)
        init = text[text.index('probe_code = probe_alloc('):]
        self.assertLess(text.index('probe_used = probe_site_used = 0; /* (BUG-162)'), text.index('probe_code = probe_alloc('))
        self.assertIn('out_of_memory', init[:200])

    def test_163_sink_slot_filled_before_it_is_published(self):
        text = src('engine/w1_sink.c')
        add = text[text.index('static void op_sink_add('):text.index('static void op_sink_remove(')]
        nvse = add[add.index('"nvse"'):]
        self.assertLess(nvse.index('snprintf(sink_slots[slot].name'), nvse.index('.used = true'))
        self.assertLess(nvse.index('.used = true'), nvse.index('SetNativeEventHandler(name, sink_fns[slot])'))
        self.assertLess(add.index('.name[0] = 0;'), add.index('.used = true'))

    def test_164_flow_call_pops_a_float_return(self):
        text = src('modules/fnvmcp_flowcall.c')
        self.assertIn('fnstsw', text)
        self.assertIn('fstp %%st(0)', text)

    def test_165_cov_add_moves_rows_with_threads_suspended(self):
        text = src('engine/w6_cov.c')
        add = text[text.index('"add"'):text.index('"arm"')]
        self.assertLess(add.index('HeapAlloc('), add.index('probe_suspend();'))
        self.assertLess(add.index('probe_suspend();'), add.index('qsort('))
        self.assertLess(add.index('qsort('), add.index('probe_resume();'))
        suspended = add[add.index('probe_suspend();'):add.index('probe_resume();')]
        self.assertNotIn('HeapAlloc', suspended)
        self.assertNotIn('emit(', suspended)
        self.assertNotIn('fail(', suspended)

    def test_166_crash_context_sites_table_rotates(self):
        text = src('engine/fnvmcp_engine.c')
        self.assertNotIn('bool seen = site_count >= CONTEXT_SITES;', text)
        self.assertIn('sites[site_count++ % CONTEXT_SITES] = site;', text)


if __name__ == '__main__':
    unittest.main()
