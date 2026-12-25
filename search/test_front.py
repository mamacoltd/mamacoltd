"""Run without any network access: python3 -B search/test_front.py"""
import base64
import gzip
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import front


def product(number=123):
    return dict(product_no=number, product_code=f'P{number:07d}',
                product_name='테스트 &amp; 샘플', display='T', selling='T',
                exposure_limit_type='A', sold_out='F',
                list_image='https://example.org/web/product/medium/demo.jpg',
                options={'has_option': 'F'}, price='private-price')


class PublicSearchTests(unittest.TestCase):
    def test_only_four_public_fields(self):
        self.assertEqual(front.to_row(product()),
                         [123, 'P0000123', '테스트 & 샘플', 'medium/demo.jpg'])

    def test_excludes_unavailable_and_ambiguous_items(self):
        for change in [{'display': 'F'}, {'exposure_limit_type': 'M'},
                       {'selling': 'F'}, {'sold_out': 'T'},
                       {'options': {'has_option': 'T'}},
                       {'options': {'has_option': 'F', 'product_no': 456}},
                       {'product_name': '&lt;tag&gt;'},
                       {'list_image': '/web/product/medium/../other.jpg'}]:
            with self.subTest(change=change):
                self.assertIsNone(front.to_row({**product(), **change}))
        for key in ('display', 'exposure_limit_type', 'selling', 'sold_out', 'options'):
            missing = product()
            del missing[key]
            self.assertIsNone(front.to_row(missing))

    def test_no_redirects(self):
        with self.assertRaisesRegex(ValueError, 'redirect refused'):
            front.NoRedirect().redirect_request(None, None, 302, '', {},
                                                'https://example.org/other')

    def test_invalid_refresh_keeps_previous_files(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(front, 'FOLDER', Path(temp)):
            rows = [front.to_row(product(n)) for n in range(1, 5120)]
            front.publish(rows)
            before = {p.name: p.read_bytes() for p in Path(temp).iterdir()}
            data = json.loads(gzip.decompress(base64.b64decode(before['products.txt'])))
            self.assertEqual(data, {'schema': 2, 'items': rows})
            self.assertNotIn('private-price', str(data))
            for invalid in ([], rows[:4400], rows + [rows[0]], rows + [[42]*5]):
                with self.assertRaises(ValueError):
                    front.publish(invalid)
            self.assertEqual(before, {p.name: p.read_bytes() for p in Path(temp).iterdir()})


if __name__ == '__main__':
    unittest.main()
