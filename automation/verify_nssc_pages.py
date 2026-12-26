"""Recovery-only command: no captures, analytics rebuild, new commit or email."""
from pathlib import Path
import argparse
import sys

PROJECT_ROOT = Path('/Users/petersargent/Automation/NationalSeaScoutDashboard')
REPO = PROJECT_ROOT/'dashboard-repo'

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commit',required=True,help='Exact already-published commit to verify/recover')
    parser.add_argument('--capture-date',help='Optional required captured workbook date')
    parser.add_argument('--result-json',type=Path,required=True)
    args=parser.parse_args()
    sys.path.insert(0,str(REPO/'scripts'))
    from pages_recovery import verify_and_recover,assert_installed_script,save_json
    from force_publish_dashboard_historyless import load_token
    assert_installed_script(__file__,REPO)
    try:
        result=verify_and_recover(REPO,args.commit,load_token(),
            PROJECT_ROOT/'production-runs'/'pages-recovery',capture_date=args.capture_date)
    except Exception as error:
        save_json(args.result_json,{'status':'needs attention','commit':args.commit,'error':str(error)})
        print(str(error));return 1
    save_json(args.result_json,result)
    print('Verified live dashboard for '+args.commit)
    return 0

if __name__=='__main__':
    raise SystemExit(main())
