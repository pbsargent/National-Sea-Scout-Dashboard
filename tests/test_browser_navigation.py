from datetime import datetime, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from pages_recovery import DASHBOARD_PAGES, RecoveryError, verify_navigation_browser


class BrowserNavigationTests(unittest.TestCase):
    def assets(self, script=''):
        menu='<nav aria-label="Dashboard pages">'+''.join(
            f'<a href="{name}">{name}</a>' for name in DASHBOARD_PAGES
        )+'</nav>'
        page=('<!doctype html><html><body>'+menu+
              '<script src="ui.js"></script></body></html>').encode()
        return {**{'src/'+name:page for name in DASHBOARD_PAGES},'src/ui.js':script.encode()}

    def check(self, script='', *, document=None, now=None):
        return verify_navigation_browser(self.assets(script),document,now=now)

    def test_all_source_destination_pairs_are_clicked(self):
        receipt=self.check()
        self.assertEqual(receipt['pages'],6)
        self.assertEqual(receipt['clicks'],36)
        self.assertTrue(all('release=' not in row['url'] for row in receipt['urls']))

    def test_computed_tag_added_only_inside_click_handler_is_rejected(self):
        script="""
        document.querySelector('nav').addEventListener('click',event=>{
          event.preventDefault();
          const url=new URL(event.target.href);
          url.searchParams.set(['re','lease'].join(''),['2026','1029','-yoy-default'].join(''));
          window.location.assign(url.href);
        });
        """
        with self.assertRaisesRegex(RecoveryError,'expired.*release tag'):
            self.check(script)

    def test_script_mutation_of_href_is_rejected_before_click(self):
        script="""
        for (const link of document.querySelectorAll('nav a')) {
          const url=new URL(link.href);
          url.searchParams.set('release','20261029-yoy-default');
          link.href=url.href;
        }
        """
        with self.assertRaisesRegex(RecoveryError,'expired.*release tag'):
            self.check(script)

    def test_clean_looking_link_that_redirects_to_wrong_page_is_rejected(self):
        script="""
        document.querySelector('nav').addEventListener('click',event=>{
          event.preventDefault();
          window.location.assign('help.html');
        });
        """
        with self.assertRaisesRegex(RecoveryError,'expected'):
            self.check(script)

    def test_documented_javascript_tag_expires_at_midnight_central(self):
        script="""
        document.querySelector('nav').addEventListener('click',event=>{
          event.preventDefault();
          const url=new URL(event.target.href);
          url.searchParams.set('release','20261201-test');
          window.location.assign(url.href);
        });
        """
        document=b'{"20261201-test":"Same-day cache recovery"}'
        midnight=datetime(2026,12,2,6,tzinfo=timezone.utc)
        # An expired documented tag fails on the first click.
        with self.assertRaisesRegex(RecoveryError,'expired.*release tag'):
            self.check(script,document=document,now=midnight)
        receipt=self.check(script,document=document,
                           now=datetime(2026,12,2,5,59,59,tzinfo=timezone.utc))
        self.assertEqual(receipt['clicks'],36)
