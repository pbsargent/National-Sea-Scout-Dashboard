import hashlib
import json
from datetime import date
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from expire_navigation_tags import clean_local_sources, remove_expired_tags, verify_cleaned_links
from pages_recovery import RecoveryError


class NavigationCleanupTests(unittest.TestCase):
    def test_only_expired_anchor_parameters_are_removed(self):
        source = (
            b'<script src="app.js?release=20261111"></script>\r\n'
            b'<!-- <a href="help.html?release=20261111"> -->'
            b"""<a title='href="ignore?release=20261111"'"""
            b""" HREF = 'help.html?cst=7&amp;%72elease=20261111-old&amp;view=1#links'>Help</a>"""
            b'<a href=monthly.html?release=20261111>Monthly</a>'
            b'<a href="index.html?release=20261112-current">Home</a>'
        )
        assets = {'src/index.html': source}
        self.assertEqual(remove_expired_tags(assets, date(2026, 11, 11)), ({}, []))
        changed, links = remove_expired_tags(assets, date(2026, 11, 12))
        expected = source.replace(b'&amp;%72elease=20261111-old', b'').replace(
            b'href=monthly.html?release=20261111', b'href="monthly.html"'
        )
        self.assertEqual(changed, {'src/index.html': expected})
        self.assertEqual(links, [('src/index.html', 'help.html?cst=7&view=1#links'),
                                 ('src/index.html', 'monthly.html')])

    def test_local_cleanup_rolls_back_if_preflight_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            page = root/'index.html'
            original = b'<a href="src/index.html?release=20261111">Home</a>'
            page.write_bytes(original)
            contract = root/'config/refresh-contract.json'
            contract.parent.mkdir()
            saved_contract = json.dumps({'sha256': {'index.html': hashlib.sha256(original).hexdigest()}})
            contract.write_text(saved_contract)

            def fail_preflight():
                self.assertEqual(page.read_bytes(), b'<a href="src/index.html">Home</a>')
                raise ValueError('preflight failed')

            with self.assertRaisesRegex(ValueError, 'preflight failed'):
                clean_local_sources(root, date(2026, 11, 12), fail_preflight)
            self.assertEqual(page.read_bytes(), original)
            self.assertEqual(contract.read_text(), saved_contract)

    def test_live_fragment_is_checked_at_clean_url_with_query(self):
        links = [('src/index.html', 'help.html?cst=7#cstLinks')]

        def fetch(path):
            self.assertEqual(path, 'src/help.html?cst=7')
            return b'<section id="cstLinks"></section>'

        self.assertEqual(verify_cleaned_links(links, fetch), 1)
        with self.assertRaisesRegex(RecoveryError, 'fragment is missing'):
            verify_cleaned_links(links, lambda path: b'<section></section>')
