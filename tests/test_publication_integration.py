import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock
from datetime import datetime, timezone
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from pages_recovery import save_json
ROOT=Path(__file__).resolve().parents[1]
SHA='a'*40

def module(name,file):
    spec=importlib.util.spec_from_file_location(name,file);result=importlib.util.module_from_spec(spec);spec.loader.exec_module(result);return result

class PublicationIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.pub=module('publisher_test',ROOT/'automation/force_publish_dashboard_historyless.py')
        self.pub.REPO=self.root;self.pub.PROJECT_ROOT=self.root
        self.args=types.SimpleNamespace(result_json=self.root/'accepted.json',capture_date='2026-11-06')
        self.result={'status':'pushed','commit':SHA,'paths':['data/dashboard-data.json']}
    def test_accepted_commit_saved_before_live_verifier(self):
        def verifier(*a,**kw):
            self.assertEqual(json.loads(self.args.result_json.read_text())['commit'],SHA)
            self.assertEqual(kw['capture_date'],'2026-11-06');return {'status':'verified live','commit':SHA}
        with mock.patch.object(self.pub,'load_token',return_value='fake'),mock.patch('pages_recovery.verify_and_recover',side_effect=verifier):
            self.pub.finish_publication(self.result,self.args)
        self.assertEqual(self.result['live_verification']['status'],'verified live')
    def test_failed_verification_preserves_pushed_commit_and_failure(self):
        with mock.patch.object(self.pub,'load_token',return_value='fake'),mock.patch('pages_recovery.verify_and_recover',side_effect=RuntimeError('stalled')):
            with self.assertRaisesRegex(RuntimeError,'stalled'):self.pub.finish_publication(self.result,self.args)
        receipt=json.loads(self.args.result_json.read_text())
        self.assertEqual(receipt['commit'],SHA);self.assertEqual(receipt['status'],'pushed')
        self.assertEqual(receipt['pages_status'],'needs attention')
    def controller(self,verified,returncode=0):
        delivery=types.ModuleType('delivery_safety')
        delivery.atomic_json=save_json;delivery.exclusive_run=mock.Mock();delivery.verify_live=mock.Mock()
        delivery.guarded_delivery=lambda root,date,send:send()
        with mock.patch.dict(sys.modules,{'delivery_safety':delivery}):
            controller=module('controller_test',ROOT/'automation/run_nssc_dashboard_production.py')
        controller.PROJECT_ROOT=self.root;controller.DASHBOARD_ROOT=self.root/'repo';controller.DASHBOARD_ROOT.mkdir(exist_ok=True)
        controller.load_token=lambda:'fake';controller.enforce_start_gate=lambda _:datetime(2026,11,6,12,tzinfo=timezone.utc)
        controller.now_chicago=lambda:datetime(2026,11,6,12,tzinfo=timezone.utc);controller.log=lambda _:None
        controller.write_report=lambda date,report:self.root/'report.json'
        sent=[];groups=[]
        controller.mail_status=lambda subject,body,success=False:(sent.append(success) or {'returncode':0})
        controller.guarded_delivery=lambda root,date,send:(groups.append(date) or send())
        def run(args,**kw):
            output=Path(args[args.index('--result-json')+1])
            if 'build_nssc_dashboard.py' in str(args[1]):
                save_json(output,{'capture_path':'fixture.xlsx','capture_size':1024,'dashboard_source_capture':'SeaScoutShips-2026-11-06.xlsx','row_count':1});return {'returncode':0}
            self.assertEqual(kw['timeout'],1800);self.assertIn('--capture-date',args)
            save_json(output,{'status':'pushed','commit':SHA,'pages_status':'needs attention' if not verified else 'verified live','live_verification':{'status':'verified live' if verified else 'pending','commit':SHA},'verification_error':'deployment pending'})
            return {'returncode':returncode}
        controller.run=run
        return controller,sent,groups
    def test_success_notification_is_gated_on_live_receipt(self):
        controller,sent,groups=self.controller(False)
        self.assertEqual(controller.run_refresh(),1);self.assertEqual(groups,[]);self.assertNotIn(True,sent)
    def test_failed_publisher_retains_accepted_commit_in_report(self):
        controller,sent,groups=self.controller(False,1);self.assertEqual(controller.run_refresh(),1)
        self.assertEqual(json.loads((self.root/'report.json').read_text())['published_commit'],SHA)
        self.assertEqual(groups,[])
    def test_verified_receipt_uses_existing_delivery_guard_once(self):
        controller,sent,groups=self.controller(True);self.assertEqual(controller.run_refresh(),0)
        self.assertEqual(groups,['2026-11-06']);self.assertEqual(sent,[True])

    def test_publisher_rejects_wrong_or_pending_receipt(self):
        for receipt in [{'status':'pending','commit':SHA},{'status':'verified live','commit':'b'*40}]:
            with mock.patch.object(self.pub,'load_token',return_value='fake'),mock.patch('pages_recovery.verify_and_recover',return_value=receipt):
                with self.assertRaisesRegex(RuntimeError,'did not certify'):self.pub.finish_publication(self.result,self.args)
