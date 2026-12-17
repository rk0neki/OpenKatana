"""Studio's effect inspector reads its controls from effect_schema; these tests hold that schema to the validator."""
import copy
import unittest

from openkatana import effect_schema, local_fx
from openkatana.contracts import ContractError

# values an effect needs before one of its fields can be checked alone
BASE = {'local_scramble_text': {'text': 'Hi', 'family': 'Display'}, 'local_displacement_map': {'clip': 'map'},
        'local_lut': {'lut': 'looks/a.cube'}, 'local_curves': {'master': [[0, 0], [1, 1]]}}


def companions(name, k, v):
    """Fields the validator wants alongside k = v (a map clip and where it plays, the blur map a centre shapes)."""
    if name in ('local_time_displacement', 'local_camera_lens_blur'):
        if k in ('src', 'speed', 'loop') or (k == 'map' and v == 'clip'):
            return {'clip': 'map'}
        if name == 'local_camera_lens_blur' and k in ('focal_distance', 'invert', 'center'):
            return {'map': 'radial'}
    return {}


def samples(spec, name, k):
    """(values the validator must take, one value it must refuse) for a field's control type."""
    t = spec['type']
    if t in ('number', 'keyed', 'point', 'keyed_point'):
        lo, hi = spec['min'], spec['max']
        mid = round((lo + hi) / 2) if spec.get('integer') else (lo + hi) / 2
        over = hi + max(1, (hi - lo) * .01)
        if t == 'number':
            return [lo, hi, mid], over
        if t == 'keyed':
            return [lo, hi, [[0, lo], [1, hi, 'inout'], [2.5, mid, 'hold']]], over
        flat = [[lo, lo], [hi, hi]]
        good = flat + ([[[0, [lo, lo]], [1, [hi, hi], 'ease']]] if t == 'keyed_point' else [])
        return good, [over, lo]
    if t == 'choice':
        return list(spec['choices']), 'not-a-choice'
    if t == 'bool':
        return [True, False], 1
    if t == 'color':
        return ['#ff0000'] + (['none'] if spec.get('none') else []), 'not a colour'
    if t == 'text':
        return ['looks/a.cube' if k == 'lut' else 'map'], ''
    return [], None   # json: free form, checked by the validator when written


class EffectSchemaTests(unittest.TestCase):
    def test_every_field_of_every_effect_has_a_control(self):
        s = effect_schema.schema()
        for name, fields in local_fx.SPECS.items():
            if name in effect_schema.SKIPPED:
                self.assertNotIn(name, s['effects']); continue
            self.assertEqual(sorted(s['effects'][name]['fields']), sorted(fields.split()), name)
        kinds = {spec['type'] for e in s['effects'].values() for spec in e['fields'].values()}
        self.assertLessEqual(kinds, {'number', 'keyed', 'point', 'keyed_point', 'choice', 'bool', 'color', 'text', 'json'})
        self.assertEqual(s['max_keys'], local_fx.MAX_KEYS)

    def test_values_built_from_the_schema_pass_the_validator_and_out_of_range_ones_do_not(self):
        checked = refused = 0
        for name, effect in effect_schema.schema()['effects'].items():
            for k, spec in effect['fields'].items():
                good, bad = samples(spec, name, k)
                for v in good:
                    p = {**BASE.get(name, {}), **companions(name, k, v), k: copy.deepcopy(v)}
                    with self.subTest(effect=name, field=k, value=v):
                        local_fx.local_effect(name, p, 'fx')
                    checked += 1
                if bad is not None and not (spec['type'] == 'text' and k == 'family'):
                    p = {**BASE.get(name, {}), **companions(name, k, good[0] if good else None), k: bad}
                    with self.subTest(effect=name, field=k, refused=bad), self.assertRaises(ContractError):
                        local_fx.local_effect(name, p, 'fx')
                    refused += 1
                if spec.get('integer'):
                    p = {**BASE.get(name, {}), k: spec['min'] + .5}
                    with self.subTest(effect=name, field=k, fraction=True), self.assertRaises(ContractError):
                        local_fx.local_effect(name, p, 'fx')
        self.assertGreater(checked, 900); self.assertGreater(refused, 300)

    def test_required_fields_are_the_ones_the_validator_asks_for(self):
        for name, effect in effect_schema.schema()['effects'].items():
            for k in effect['required']:
                p = {kk: vv for kk, vv in BASE[name].items() if kk != k}
                with self.subTest(effect=name, missing=k), self.assertRaisesRegex(ContractError, k):
                    local_fx.local_effect(name, p, 'fx')

    def test_a_new_effect_starts_valid_once_its_required_fields_are_given(self):
        """Add effect writes `start` plus the required fields the user supplies; without them it is refused."""
        for name, effect in effect_schema.schema()['effects'].items():
            given = {k: BASE[name][k] for k in effect['required']}
            with self.subTest(effect=name):
                local_fx.local_effect(name, {**copy.deepcopy(effect['start']), **given}, 'fx')
                if effect['required']:
                    with self.assertRaises(ContractError):
                        local_fx.local_effect(name, copy.deepcopy(effect['start']), 'fx')
        fields = effect_schema.schema()['effects']
        self.assertEqual(fields['local_displacement_map']['fields']['clip']['from'], 'clips')
        self.assertEqual(fields['local_scramble_text']['fields']['family']['from'], 'fonts')

    def test_keyframe_rules_match(self):
        """The editor keeps keys strictly increasing and at most max_keys; the validator refuses anything else."""
        s = effect_schema.schema()
        with self.assertRaisesRegex(ContractError, 'increase'):
            local_fx.local_effect('local_wave_warp', {'wave_height': [[1, 2], [1, 3]]}, 'fx')
        many = [[i / 10, 1] for i in range(s['max_keys'] + 1)]
        with self.assertRaisesRegex(ContractError, 'at most'):
            local_fx.local_effect('local_wave_warp', {'wave_height': many}, 'fx')
        for ease in s['eases']:
            local_fx.local_effect('local_wave_warp', {'wave_height': [[0, 1, ease], [1, 2]]}, 'fx')


if __name__ == '__main__':
    unittest.main()
