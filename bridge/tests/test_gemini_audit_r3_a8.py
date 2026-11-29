"""Round 3 audit, group a8 (record index, ESP/ESM, assets, plugins): regression tests for the fixed claims."""
import json
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

from fnv_mcp.esp import codec, formids, index as esp_index, layouts, validate, worlds
from fnv_mcp.esp.codec import Group, Plugin, Record, Subrecord
from fnv_mcp.esp.records import SpecError


def header(masters=(), count=0, next_id=0x800):
    subs = [Subrecord('HEDR', struct.pack('<fII', 1.34, count, next_id))]
    subs += [Subrecord('MAST', m.encode() + b'\0') for m in masters]
    return Record('TES4', 0, _subrecords=subs)


class Codec(unittest.TestCase):
    def test_in_place_edit_of_compressed_record_is_written(self):
        rec = Record('MISC', 0x800, flags=codec.COMPRESSED, _subrecords=[Subrecord('EDID', b'A\0')])
        rec2 = codec.parse(codec.write(Plugin(header(), [Group(b'MISC', 0, children=[rec])])), lazy=True)
        got = rec2.groups[0].children[0]
        self.assertTrue(got.compressed)
        got.subrecords.append(Subrecord('FULL', b'New\0'))          # in place, not through the setter
        again = codec.parse(codec.write(rec2), lazy=False).groups[0].children[0]
        self.assertEqual([s.tag for s in again.subrecords], ['EDID', 'FULL'])

    def test_untouched_compressed_record_keeps_its_bytes(self):
        rec = Record('MISC', 0x800, flags=codec.COMPRESSED, _subrecords=[Subrecord('EDID', b'A\0')])
        data = codec.write(Plugin(header(), [Group(b'MISC', 0, children=[rec])]))
        plugin = codec.parse(data)
        plugin.groups[0].children[0].subrecords      # decoded, not changed
        self.assertEqual(codec.write(plugin), data)

    def test_new_compressed_record_with_nothing_in_it(self):
        rec = Record('MISC', 0x800, flags=codec.COMPRESSED)
        self.assertTrue(codec.encode_record(rec))


class Index(unittest.TestCase):
    def test_index_records_the_masters_and_own_byte(self):
        rec = Record('MISC', 0x01000800, _subrecords=[Subrecord('EDID', b'Thing\0')])
        plugin = Plugin(header(['FalloutNV.esm']), [Group(b'MISC', 0, children=[rec])])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'Dlc.esm'
            path.write_bytes(codec.write(plugin))
            index = esp_index.build_index(path)
        self.assertEqual(index['masters'], ['FalloutNV.esm'])

    def test_override_only_master_keeps_no_overrides(self):
        data = {'master': 'Patch.esm', 'masters': ['FalloutNV.esm'],
                'entries': {'Thing': ['MISC', '00000800', None, None]}}
        with tempfile.TemporaryDirectory() as tmp:
            import gzip
            path = Path(tmp) / 'Patch.esm.json.gz'
            with gzip.open(path, 'wt', encoding='utf-8') as f:
                json.dump(data, f)
            idx = formids.MasterIndex([path])
        self.assertEqual(idx.lookup('Thing'), [])        # an override of a FalloutNV record, not its own


class Worlds(unittest.TestCase):
    def test_zero_size_group_is_an_error_not_a_hang(self):
        head = codec.encode_record(header())
        data = head + struct.pack('<4sI4si8s', b'GRUP', 0, b'WRLD', 0, bytes(8))
        with self.assertRaises(worlds.WorldError):
            worlds._scan(data, 0x3C)


class Layouts(unittest.TestCase):
    def test_recipe_condition_after_list_stays_before_data(self):
        subs = [Subrecord(t, b'') for t in 'EDID FULL RCIL RCQY CTDA DATA'.split()]
        order = [s.tag for s in layouts.canonical_order('RCPE', subs)]
        self.assertLess(order.index('CTDA'), order.index('DATA'))
        self.assertLess(order.index('DATA'), order.index('RCIL'))

    def test_float_field_out_of_range_is_a_spec_error(self):
        with self.assertRaises(SpecError):
            layouts._value('f', None, 1e300, lambda v, w: 0, 'x')
        with self.assertRaises(SpecError):
            layouts._value('f', None, float('nan'), lambda v, w: 0, 'x')

    def test_perk_leveled_entry_value_reads_as_form(self):
        subs = [Subrecord('PRKE', bytes([2, 0, 0])), Subrecord('DATA', bytes([1, 8, 0])),
                Subrecord('EPFT', b'\x03'), Subrecord('EPFD', struct.pack('<I', 0x00012345))]
        value = layouts.read_lists('PERK', subs)['effects'][0]['value']
        self.assertEqual(value, '00012345')


class Resolver(unittest.TestCase):
    def _index(self, tmp, name, form):
        import gzip
        path = Path(tmp) / (name + '.json.gz')
        with gzip.open(path, 'wt', encoding='utf-8') as f:
            json.dump({'master': name, 'masters': [], 'entries': {'Thing': ['MISC', form, None, None]}}, f)
        return path

    def test_bool_is_not_a_formid(self):
        r = formids.Resolver(['A.esm'], {})
        with self.assertRaises(formids.FormIdError):
            r.resolve(True)

    def test_winner_follows_the_plugins_master_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            # indexes added in the opposite order of the plugin's MAST list
            idx = formids.MasterIndex([self._index(tmp, 'B.esm', '00000801'), self._index(tmp, 'A.esm', '00000802')])
            r = formids.Resolver(['A.esm', 'B.esm'], {}, idx)
            self.assertEqual(r.resolve('@Thing') >> 24, 1)           # B is later in the plugin's list


class Validate(unittest.TestCase):
    def test_top_level_cell_children_group_does_not_raise(self):
        plugin = Plugin(header(['FalloutNV.esm']), [Group(struct.pack('<I', 5), 6), Group(struct.pack('<I', 5), 7)])
        result = validate.validate(codec.write(plugin))
        self.assertFalse(result['ok'])

    def test_bad_name_size_does_not_raise(self):
        refr = Record('REFR', 0x01000801, _subrecords=[Subrecord('NAME', b'\1\2'), Subrecord('DATA', bytes(24))])
        plugin = Plugin(header(['FalloutNV.esm']), [Group(b'REFR', 0, children=[refr])])
        result = validate.validate(codec.write(plugin))
        self.assertTrue(any('NAME must be 4 bytes' in e for e in result['errors']))

    def test_master_names_compare_without_case(self):
        plugin = Plugin(header(['falloutnv.esm']), [])
        result = validate.validate(codec.write(plugin), masters_expected=['FalloutNV.esm'])
        self.assertFalse(any('masters' in e for e in result['errors']))


class Dialogue(unittest.TestCase):
    def test_condition_errors_are_spec_errors(self):
        from fnv_mcp.esp.dialogue import condition
        resolve = lambda v, w: 0  # noqa: E731
        for bad in ({'function': 'GetStage', 'param2': 'x'}, {'function': True}, {'function': 70000},
                    {'function': 'GetStage', 'param2': 2 ** 40}, {'function': 'GetStage', 'value': 1e300}, 'text'):
            with self.assertRaises(SpecError, msg=repr(bad)):
                condition(bad, resolve, 'w')
        self.assertEqual(len(condition({'function': 'GetStage', 'param2': -1}, resolve, 'w')), 28)


class Gltf(unittest.TestCase):
    def _glb(self, doc, binary=b''):
        text = json.dumps(doc).encode()
        text += b' ' * (-len(text) % 4)
        chunks = struct.pack('<II', len(text), 0x4E4F534A) + text
        if binary:
            chunks += struct.pack('<II', len(binary), 0x004E4942) + binary
        return struct.pack('<4sII', b'glTF', 2, 12 + len(chunks)) + chunks

    def _load(self, data):
        from fnv_mcp.assets import gltf
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'a.glb'
            path.write_bytes(data)
            return gltf.Glb(path)

    def test_node_cycle_is_a_value_error(self):
        with self.assertRaises(ValueError):
            self._load(self._glb({'nodes': [{'children': [1]}, {'children': [0]}], 'scenes': [{'nodes': [0]}]}))

    def test_truncated_chunk_is_refused(self):
        data = self._glb({'nodes': [{}], 'scenes': [{'nodes': [0]}]}, b'1234')
        with self.assertRaises(ValueError):
            self._load(data[:-2])

    def test_signed_normalized_is_clamped_and_empty_strided_accessor_works(self):
        doc = {'nodes': [{}], 'scenes': [{'nodes': [0]}],
               'bufferViews': [{'byteLength': 8, 'byteStride': 4}],
               'accessors': [{'bufferView': 0, 'componentType': 5120, 'type': 'SCALAR', 'count': 2, 'normalized': True},
                             {'bufferView': 0, 'componentType': 5120, 'type': 'SCALAR', 'count': 0}]}
        g = self._load(self._glb(doc, bytes([0x80, 0, 0, 0, 127, 0, 0, 0])))
        self.assertGreaterEqual(float(g.accessor(0).min()), -1.0)
        self.assertEqual(len(g.accessor(1)), 0)


class Assets(unittest.TestCase):
    def test_kf_length_underflow_is_refused(self):
        from fnv_mcp.assets import kf
        from fnv_mcp.assets.errors import AssetMakeError
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'a.json'
            src.write_text(json.dumps({'length': 1e-60, 'nodes': {'Bip01': {'scale': [[0, 1.0]]}}}))
            with self.assertRaises(AssetMakeError):
                kf.make(src, Path(tmp) / 'a.kf', {})
            src.write_text(json.dumps({'length': 1.0, 'nodes': {'Bip01': {'scale': [[0, 1.0]]}}}))
            with self.assertRaises(AssetMakeError):
                kf.make(src, Path(tmp) / 'a.kf', {'priority': 'high'})
            with self.assertRaises(AssetMakeError):
                kf.make(src, Path(tmp) / 'a.kf', {'text_keys': [5]})

    def test_nif_header_problems_are_nif_errors(self):
        from fnv_mcp.assets import nif
        with self.assertRaises(nif.NifError):
            nif.read(b'Gamebryo File Format, Version 20.2.0.7\n' + b'\x07\x00\x02\x14\x01')
        data = b'Gamebryo File Format, Version 20.2.0.7\n' + struct.pack('<IBII', 0x14020007, 0, 11, 0)
        with self.assertRaises(nif.NifError):
            nif.read(data)                                       # big endian

    def test_nif_block_types_truncated_is_an_asset_error(self):
        from fnv_mcp.esp.assets import AssetError, nif_block_types
        with self.assertRaises(AssetError):
            nif_block_types(b'Gamebryo File Format, Version 20.2.0.7\n' + b'\x07\x00')

    def test_texture_names_are_made_safe(self):
        from fnv_mcp.assets.mesh import _file_stem
        self.assertEqual(_file_stem('a:b*c?', 'x'), 'b_c_')
        self.assertEqual(_file_stem('..', 'x'), 'x')
        self.assertEqual(_file_stem('dir/inner.png', 'x'), 'inner')

    def test_materials_with_same_diffuse_keep_their_own_normal_maps(self):
        from fnv_mcp.assets.mesh import Materials
        written = []
        import fnv_mcp.assets.mesh as mesh
        original = mesh.dds.write
        mesh.dds.write = lambda path, rgba, fmt, warnings: written.append(Path(path).name)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                m = Materials(None, 'a.glb', Path(tmp), 'textures\\a', {}, {'warnings': [], 'textures': []})
                a = m._write('wood_n', np.zeros((4, 4, 4), np.uint8), 'DXT5', ('normal', 1))
                b = m._write('wood_n', np.zeros((4, 4, 4), np.uint8), 'DXT5', ('normal', 2))
                c = m._write('wood_n', np.zeros((4, 4, 4), np.uint8), 'DXT5', ('normal', 1))
        finally:
            mesh.dds.write = original
        self.assertNotEqual(a, b)
        self.assertEqual(a, c)
        self.assertEqual(len(written), 2)

    def test_render_refuses_nan_vertices(self):
        from fnv_mcp.assets import nif, render
        from fnv_mcp.assets.errors import AssetMakeError
        f = nif.new_file()
        root = f.add('BSFadeNode', Name='r', Flags=0)
        data = f.add('NiTriShapeData', **{'Vertices': [(float('nan'), 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)],
                                          'Num Triangles': 1, 'Triangles': [(0, 1, 2)]})
        shape = f.add('NiTriShape', Name='s', Flags=0, Properties=[], Data=data)
        f.blocks[root]['Children'].append(shape)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(AssetMakeError):
                render.preview('x.nif', Path(tmp) / 'o.png', f.write())


class DataBits(unittest.TestCase):
    def test_slsd_types_name_string_and_array_variables(self):
        from fnv_mcp.fnv_data import decode_subrecord
        for kind, name in ((0, 'float'), (1, 'int'), (2, 'string'), (3, 'array')):
            data = struct.pack('<I12sB7s', 1, bytes(12), kind, bytes(7))
            self.assertEqual(decode_subrecord('SCPT', 'SLSD', data)['type'], name)

    def test_verify_script_odd_scro_is_a_value_error(self):
        from fnv_mcp.esp import scripts
        got = {'formId': '00000800', 'type': 0, 'text': b'x', 'compiledSize': 1,
               'compiled': [('SCHR', bytes(20).hex()), ('SCDA', b'\0'.hex()), ('SCTX', b'x'.hex()),
                            ('SCRO', b'\0\0'.hex())]}
        with self.assertRaises(ValueError):
            scripts.verify_script(got, b'x', 0, '00000800')

    def test_truncated_plugin_header_is_refused(self):
        from fnv_mcp import fnv_data
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'a.esp'
            path.write_bytes(codec.write(Plugin(header(['FalloutNV.esm']), []))[:-6])
            with self.assertRaises(codec.FormatError):
                fnv_data.plugin_masters(path)
            with self.assertRaises(codec.FormatError):
                fnv_data.scan_plugin(path)


class Misc(unittest.TestCase):
    def test_save_global_key_helper(self):
        from fnv_mcp.fnv_save import _form_of
        self.assertEqual(_form_of('0000000F'), 15)
        self.assertIsNone(_form_of('UNRESOLVED-0'))
        self.assertIsNone(_form_of(None))

    def test_asset_tools_need_path_and_models_takes_limit(self):
        from fnv_mcp.fnv_create import AssetTools, AuthorTools, FormTools
        tools = AssetTools.__new__(AssetTools)
        for action in ('reload', 'watch', 'where'):
            with self.assertRaises(ValueError):
                tools.run(action, path=None)
        seen = []
        tools.models = lambda limit=200: seen.append(limit)
        tools.run('models', limit=7)
        self.assertEqual(seen, [7])
        with self.assertRaises(ValueError):
            FormTools.__new__(FormTools).run('reload', plugin=None)
        with self.assertRaises(ValueError):
            AuthorTools.__new__(AuthorTools).run('check', plugin=None)

    def test_form_heap_free_uses_a_call_mode_the_companion_accepts(self):
        source = (Path(__file__).resolve().parent.parent / 'fnv_mcp' / 'fnv_create.py').read_text(encoding='utf-8')
        line = next(l for l in source.splitlines() if 'word(FORM_HEAP_FREE)' in l)
        self.assertIn("'v'", line)


if __name__ == '__main__':
    unittest.main()
