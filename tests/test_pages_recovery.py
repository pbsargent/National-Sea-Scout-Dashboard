import json
from datetime import datetime, timezone
from pathlib import Path
from subprocess import CompletedProcess
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from pages_recovery import (
    DASHBOARD_PAGES, NAVIGATION_RELEASE_DOCUMENT, VERIFY_PATHS, GitHub, RecoveryError,
    assert_installed_script, check_navigation, committed_files, verify_and_recover,
)

SHA='a'*40
EXPECTED={p:p.encode() for p in VERIFY_PATHS}
EXPECTED.update({'src/app.js':b'Scouts without a unit', 'data/dashboard-data.json':b'{"meta":{"sourceCaptureName":"SeaScoutShips-2026-11-06.xlsx"}}', 'data/ships.csv':b'UnitID\n1\n'})

class Clock:
    def __init__(self):self.now=0
    def __call__(self):return self.now
    def sleep(self,seconds):self.now+=seconds

class Client:
    def __init__(self):
        self.current=SHA;self.posts=0;self.cancels=0;self.active=False;self.settles=True
        self.run_state='completed';self.conclusion='failure';self.build_type='legacy'
        self.source={'branch':'main','path':'/'};self.unknown=False;self.pending=[]
        self.root=None;self.advance=False;self.on_post=None
    def head(self):return self.current
    def run(self,commit):return {'id':10,'name':'pages build and deployment','status':self.run_state,'conclusion':self.conclusion}
    def settings(self):return {'build_type':self.build_type,'source':self.source}
    def jobs(self,run_id):return [{'id':20,'name':'deploy','status':'in_progress' if self.active else 'completed','conclusion':None}]
    def pending_deployments(self,run_id):return self.pending
    def cancel(self,run_id):
        self.cancels+=1
        if self.settles:self.active=False
    def native_build(self):
        self.posts+=1
        assert json.loads((self.root/(SHA+'.json')).read_text())['native_request']['status']=='pending'
        if self.on_post:self.on_post()
        if self.advance:self.current='b'*40
        if self.unknown:raise TimeoutError('Lost POST response')
        return {'status':'queued','url':'https://api.github.com/repos/pbsargent/National-Sea-Scout-Dashboard/pages/builds/latest'}
    def latest_build(self):return {'url':'https://api.github.com/repos/pbsargent/National-Sea-Scout-Dashboard/pages/builds/123','status':'building','commit':SHA}

class PagesRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.clock=Clock();self.client=Client();self.client.root=self.root
    def go(self,fetch=None,**kw):
        opts=dict(navigation_check=lambda *a, **kw: {'status':'verified navigation clicks','clicks':36},expected=EXPECTED,client=self.client,fetch=fetch or (lambda p:EXPECTED[p] if self.client.posts else b'old'),clock=self.clock,sleep=self.clock.sleep,poll=1,normal_timeout=2,recovery_timeout=2,log=lambda _:None)
        opts.update(kw)
        return verify_and_recover(self.root,SHA,'test-token',self.root,**opts)
    def test_already_live_is_read_back_without_new_build(self):
        result=self.go(fetch=lambda p:EXPECTED[p])
        self.assertEqual(result['status'],'verified live');self.assertEqual(self.client.posts,0)
    def test_navigation_failure_blocks_success_without_native_rebuild(self):
        def navigation(*args, **kwargs):
            raise RecoveryError('JavaScript added an expired navigation tag')
        with self.assertRaisesRegex(RecoveryError, 'expired navigation tag'):
            self.go(fetch=lambda path:EXPECTED[path], navigation_check=navigation)
        self.assertEqual(self.client.posts,0)
        saved=json.loads((self.root/(SHA+'.json')).read_text())
        self.assertEqual(saved['status'],'needs attention')

    def test_navigation_failure_blocks_live_success_without_native_rebuild(self):
        def fail_navigation(*args, **kwargs):
            self.assertEqual(kwargs['base_url'], 'https://pbsargent.github.io/National-Sea-Scout-Dashboard/')
            raise RecoveryError('JavaScript added an expired navigation release tag')

        with self.assertRaisesRegex(RecoveryError, 'expired navigation release tag'):
            self.go(fetch=lambda path: EXPECTED[path], navigation_check=fail_navigation)
        state=json.loads((self.root/(SHA+'.json')).read_text())
        self.assertEqual(state['status'], 'needs attention')
        self.assertEqual(self.client.posts, 0)

    def test_failed_run_uses_native_pages_once_and_verifies_assets(self):
        result=self.go()
        self.assertEqual(self.client.posts,1);self.assertEqual(result['status'],'verified live')
        self.assertIn('src/app.js',result['sha256']);self.assertIn('123',result['pages_build']['url'])
    def test_stale_queue_recovers_after_bounded_normal_wait(self):
        self.client.run_state='queued';self.client.conclusion=None
        self.go();self.assertGreaterEqual(self.clock.now,2);self.assertEqual(self.client.posts,1)
    def test_active_writer_settles_before_native_request(self):
        self.client.active=True;self.go();self.assertEqual(self.client.cancels,1)
    def test_active_writer_that_does_not_stop_blocks_new_build(self):
        self.client.active=True;self.client.settles=False
        with self.assertRaisesRegex(RecoveryError,'still active'):self.go()
        self.assertEqual(self.client.posts,0)
    def test_temporary_waiting_polls_through_to_live(self):
        self.client.run_state = 'waiting'
        self.client.conclusion = None
        self.client.pending = [{'wait_timer': 1, 'reviewers': []}]

        def fetch(path):
            if self.clock.now == 0:
                return b'old'
            if self.clock.now == 1:
                self.client.pending = []
                return b'old'
            self.client.run_state = 'in_progress'
            return EXPECTED[path]

        with mock.patch.object(self.client, 'pending_deployments',
                               wraps=self.client.pending_deployments) as pending:
            self.assertEqual(self.go(fetch)['status'], 'verified live')
        self.assertEqual(pending.call_args_list, [mock.call(10), mock.call(10)])
        self.assertEqual(self.client.posts, 0)
        self.assertEqual(self.client.cancels, 0)

    def test_required_review_blocks_during_wait_and_before_recovery(self):
        self.client.pending = [{'reviewers': [{'type': 'Team'}]}]
        for status, conclusion in [('waiting', None), ('completed', 'failure')]:
            with self.subTest(status=status):
                self.client.run_state = status
                self.client.conclusion = conclusion
                with self.assertRaisesRegex(RecoveryError, 'manual approval'):
                    self.go()
        self.assertEqual(self.clock.now, 0)
        self.assertEqual(self.client.posts, 0)
        self.assertEqual(self.client.cancels, 0)

    def test_action_required_run_or_job_stops_verification(self):
        self.client.conclusion = 'action_required'
        with self.assertRaisesRegex(RecoveryError, 'action required'):
            self.go()
        self.client.conclusion = 'failure'
        with mock.patch.object(self.client, 'jobs', return_value=[
            {'status': 'completed', 'conclusion': 'action_required'}
        ]):
            with self.assertRaisesRegex(RecoveryError, 'action required'):
                self.go()
        self.assertEqual(self.client.posts, 0)
        self.assertEqual(self.client.cancels, 0)

    def test_pending_timer_at_deadline_does_not_trigger_recovery(self):
        self.client.run_state = 'waiting'
        self.client.pending = [{'wait_timer': 10, 'reviewers': []}]
        with self.assertRaisesRegex(RecoveryError, 'deadline.*protection is still pending'):
            self.go()
        self.assertEqual(self.clock.now, 2)
        self.assertEqual(self.client.posts, 0)
        self.assertEqual(self.client.cancels, 0)

    def test_unavailable_protection_status_polls_but_blocks_recovery(self):
        self.client.run_state = 'waiting'
        with mock.patch.object(self.client, 'pending_deployments',
                               side_effect=RecoveryError('HTTP 403')):
            with self.assertRaisesRegex(RecoveryError, 'deadline.*Could not confirm'):
                self.go()
        self.assertEqual(self.clock.now, 2)
        self.assertEqual(self.client.posts, 0)
        self.assertEqual(self.client.cancels, 0)

    def test_review_appearing_during_cancellation_blocks_recovery(self):
        self.client.active = True
        with mock.patch.object(self.client, 'pending_deployments',
                               side_effect=[[], [{'reviewers': [{'type': 'User'}]}]]):
            with self.assertRaisesRegex(RecoveryError, 'manual approval'):
                self.go()
        self.assertEqual(self.client.cancels, 1)
        self.assertEqual(self.client.posts, 0)
    def test_wrong_pages_configuration_is_not_changed(self):
        self.client.build_type='workflow'
        with self.assertRaisesRegex(RecoveryError,'configuration'):self.go()
        self.assertEqual(self.client.posts,0)
    def test_newer_main_blocks_old_commit_recovery(self):
        self.client.current='b'*40
        with self.assertRaisesRegex(RecoveryError,'superseded'):self.go()
        self.assertEqual(self.client.posts,0)
    def test_main_advancing_during_request_cannot_report_success(self):
        self.client.advance=True
        with self.assertRaisesRegex(RecoveryError,'superseded'):self.go()
    def test_unknown_post_response_is_not_repeated_on_resume(self):
        self.client.unknown=True
        for _ in range(2):
            with self.assertRaisesRegex(RecoveryError,'deadline'):self.go(fetch=lambda p:b'old')
        self.assertEqual(self.client.posts,1)
        state=json.loads((self.root/(SHA+'.json')).read_text());self.assertEqual(state['native_request']['status'],'unknown')
    def test_crash_after_durable_intent_does_not_duplicate_post(self):
        self.client.on_post=lambda:(_ for _ in ()).throw(KeyboardInterrupt())
        with self.assertRaises(KeyboardInterrupt):self.go()
        self.client.on_post=None
        with self.assertRaisesRegex(RecoveryError,'deadline'):self.go(fetch=lambda p:b'old')
        self.assertEqual(self.client.posts,1)
    def test_native_build_acceptance_is_not_success(self):
        with self.assertRaisesRegex(RecoveryError,'deadline'):self.go(fetch=lambda p:b'old')
        self.assertEqual(json.loads((self.root/(SHA+'.json')).read_text())['status'],'needs attention')
    def test_ui_mismatch_blocks_even_if_data_matches(self):
        with self.assertRaisesRegex(RecoveryError,'src/app.js'):self.go(fetch=lambda p:b'old' if p=='src/app.js' else EXPECTED[p])
    def test_success_marker_requires_fresh_live_readback(self):
        self.go()
        with self.assertRaisesRegex(RecoveryError,'deadline'):self.go(fetch=lambda p:b'old')
        self.assertEqual(self.client.posts,1)
    def test_stale_capture_cannot_trigger_recovery(self):
        with self.assertRaisesRegex(RecoveryError,'capture date'):self.go(capture_date='2026-11-07')
        self.assertEqual(self.client.posts,0)
    def test_selected_local_files_must_match_accepted_commit(self):
        (self.root/'src').mkdir();(self.root/'src/app.js').write_bytes(b'unpublished')
        with self.assertRaisesRegex(RecoveryError,'changed since publication'):self.go(selected_paths=['src/app.js'])
    def test_missing_asset_in_commit_is_rejected(self):
        with mock.patch('pages_recovery.subprocess.run',return_value=mock.Mock(returncode=1)):
            with self.assertRaisesRegex(RecoveryError,'lacks required asset'):committed_files(self.root,SHA)
    def test_installed_automation_parity_is_required(self):
        p=self.root/'publisher.py';p.write_text('installed')
        with self.assertRaisesRegex(RecoveryError,'differs'):assert_installed_script(p,self.root)
        (self.root/'automation').mkdir();(self.root/'automation/publisher.py').write_text('installed')
        assert_installed_script(p,self.root)
    def test_api_error_does_not_disclose_credential(self):
        client=GitHub('secret-token')
        client.opener=mock.Mock();client.opener.open.side_effect=urllib.error.HTTPError('url',403,'secret-token',{},None)
        with self.assertRaises(RecoveryError) as exc:client.native_build()
        self.assertNotIn('secret-token',str(exc.exception))

    def test_incomplete_verification_scope_is_rejected(self):
        with self.assertRaisesRegex(RecoveryError,'Incomplete'):self.go(expected={'src/app.js':b'only one file'})
    def test_concurrent_recovery_owner_blocks_duplicate(self):
        import fcntl
        with (self.root/'pages.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaisesRegex(RecoveryError,'owns the lock'):self.go()
        self.assertEqual(self.client.posts,0)

class DashboardNavigationTests(unittest.TestCase):
    def setUp(self):
        self.bar = '<nav aria-label="Dashboard pages">' + ''.join(
            f'<a href="{page}?view=1">{page}</a>' for page in DASHBOARD_PAGES
        ) + '</nav>'
        self.assets = {'src/' + page: self.bar.encode() for page in DASHBOARD_PAGES}
        self.tag = '20261111-dashboard'
        self.release_night = datetime(2026, 11, 12, 5, 59, 59, tzinfo=timezone.utc)
        self.document = json.dumps({self.tag: 'Refresh cached dashboard links'}).encode()

    def tagged(self, tag):
        return {
            **self.assets,
            'src/index.html': self.bar.replace(
                'monthly.html?view=1', f'monthly.html?view=1&amp;release={tag}#chart'
            ).encode(),
        }

    def test_expired_release_tag_rejected_in_menu_and_other_page_links(self):
        check_navigation(self.assets)
        for path, html in (
            ('src/index.html', self.bar.replace('monthly.html?view=1',
                                                'monthly.html?release=20261029-yoy-default')),
            ('src/help.html', self.bar +
             '<a href="index.html?view=1&amp;release=20261029-yoy-default#cstLinks">CST</a>'),
        ):
            with self.subTest(path=path):
                assets = {**self.assets, path: html.encode()}
                with self.assertRaisesRegex(RecoveryError, f'{path}.*expired'):
                    check_navigation(assets, now=self.release_night)

    def test_documented_tag_expires_at_midnight_central(self):
        for tag, last_second, midnight in (
            (self.tag, self.release_night, datetime(2026, 11, 12, 6, tzinfo=timezone.utc)),
            ('20260711-dashboard', datetime(2026, 7, 12, 4, 59, 59, tzinfo=timezone.utc),
             datetime(2026, 7, 12, 5, tzinfo=timezone.utc)),
        ):
            with self.subTest(tag=tag):
                assets = self.tagged(tag)
                document = json.dumps({tag: 'Refresh cached dashboard links'}).encode()
                check_navigation(assets, document, now=last_second)
                with self.assertRaisesRegex(RecoveryError, 'expired'):
                    check_navigation(assets, document, now=midnight)
                check_navigation(assets, publishing=False, now=midnight)

    def test_exact_tag_needs_nonempty_reason(self):
        for document in (None, b'{}', b'{"20261111-other":"A reason"}',
                         b'{"20261111-dashboard":"  "}', b'{"20261111-dashboard":true}'):
            with self.subTest(document=document):
                with self.assertRaisesRegex(RecoveryError, 'undocumented'):
                    check_navigation(self.tagged(self.tag), document, now=self.release_night)
        with self.assertRaisesRegex(RecoveryError, 'Invalid docs/navigation-release-tags'):
            check_navigation(self.tagged(self.tag), b'{', now=self.release_night)

    def test_invalid_and_future_tags_fail(self):
        for tag in ('', '20260230-dashboard', 'dashboard', '20261112-dashboard'):
            with self.subTest(tag=tag):
                document = json.dumps({tag: 'A reason'}).encode()
                with self.assertRaisesRegex(RecoveryError, 'invalid navigation release tag|not yet valid'):
                    check_navigation(self.tagged(tag), document, now=self.release_night)

    def test_publish_reads_document_from_exact_commit(self):
        assets = {**EXPECTED, **self.tagged(self.tag)}
        commit_document = {}

        def git(command, **kwargs):
            if command[1] == 'ls-tree':
                return CompletedProcess(command, 0, stdout=b'')
            commit, path = command[2].split(':', 1)
            self.assertEqual(commit, SHA)
            content = {**assets, **commit_document}.get(path)
            return CompletedProcess(command, int(content is None), stdout=content)

        with mock.patch('pages_recovery.verify_navigation_browser'), mock.patch('pages_recovery.subprocess.run', side_effect=git), \
                mock.patch('pages_recovery.datetime', wraps=datetime) as clock:
            clock.now.side_effect = self.release_night.astimezone
            with self.assertRaisesRegex(RecoveryError, 'undocumented'):
                committed_files(Path('.'), SHA, publishing=True)
            commit_document[NAVIGATION_RELEASE_DOCUMENT] = self.document
            self.assertEqual(committed_files(Path('.'), SHA, publishing=True), assets)

    def test_missing_bar_or_link_fails_even_when_destinations_exist(self):
        check_navigation(self.assets)
        for html in ('<nav aria-label="CST navigation"></nav>',
                     self.bar.replace('href="monthly.html?view=1"', 'href="#monthly"')):
            with self.subTest(html=html):
                self.assets['src/index.html'] = html.encode()
                with self.assertRaisesRegex(RecoveryError, 'src/index.html.*monthly.html'):
                    check_navigation(self.assets)
