"""drop_partial_scriptname: in-game compiled bytecode made GECK-shaped (one scriptname, loop exits moved)."""
import struct
import unittest

from fnv_mcp.fnv_data import _statements, drop_partial_scriptname

# xNVSE in-game compile of: scn CCLoopProbe / array_var a / array_var e / int i / begin GameMode /
# let a := Ar_List 1, 2 / foreach e <- a / let i += 1 / loop / while i < 5 / let i += 1 / loop / end
PROBE = bytes.fromhex(
    '1d0000001d0000001000060000007600000039151a0001190056030000010058000067150b00020400420104004202003d15'
    '14005c000000010f005603000002005603000001001a39150c00010b0056010000030042011c3c1500003b15100084000000'
    '010b0056010000030042050739150c00010b0056010000030042011c3c15000011000000')


class DropPartialScriptname(unittest.TestCase):
    def test_probe_statements_and_loop_offsets_in_game(self):
        offsets = [o for o, *_ in _statements(PROBE)]
        self.assertEqual(offsets, [0, 4, 8, 18, 48, 72, 88, 92, 112, 128, 132])
        self.assertEqual(struct.unpack_from('<I', PROBE, 52)[0], 92)     # foreach (48) exits after its loop (88)
        self.assertEqual(struct.unpack_from('<I', PROBE, 96)[0], 132)    # while (92) exits after its loop (128)

    def test_one_scriptname_and_exits_moved_back(self):
        out = drop_partial_scriptname(PROBE)
        self.assertEqual(len(out), len(PROBE) - 4)
        self.assertEqual(out[:6], b'\x1d\0\0\0\x10\0')                   # scn, then begin: block type at byte 8
        self.assertEqual(out[8:10], PROBE[12:14])
        self.assertEqual(struct.unpack_from('<I', out, 48)[0], 88)
        self.assertEqual(struct.unpack_from('<I', out, 92)[0], 128)
        self.assertEqual([o for o, *_ in _statements(out)], [0, 4, 14, 44, 68, 84, 88, 108, 124, 128])
        self.assertEqual(out[:48] + out[52:92] + out[96:], PROBE[4:52] + PROBE[56:96] + PROBE[100:])

    def test_refuses_bytecode_without_the_two_scriptnames(self):
        with self.assertRaises(ValueError):
            drop_partial_scriptname(PROBE[4:])

    def test_refuses_a_loop_that_does_not_end_after_loop(self):
        bad = bytearray(PROBE)
        struct.pack_into('<I', bad, 52, 96)
        with self.assertRaises(ValueError):
            drop_partial_scriptname(bytes(bad))


if __name__ == '__main__':
    unittest.main()
