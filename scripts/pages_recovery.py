"""Commit-bound Pages verification and one durable native-build recovery attempt."""
from __future__ import annotations
import base64
import fcntl
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlsplit
from zoneinfo import ZoneInfo

REPOSITORY = 'pbsargent/National-Sea-Scout-Dashboard'
API = 'https://api.github.com/repos/' + REPOSITORY + '/'
SITE = 'https://pbsargent.github.io/National-Sea-Scout-Dashboard/'
VERIFY_PATHS = ('index.html', 'src/index.html', 'src/app.js', 'src/cst.html',
                'src/cst.js', 'src/ship-board.js', 'src/help.html', 'src/help.js', 'src/help.css',
                'src/ui.js', 'src/styles.css', 'src/history.html', 'src/information.js',
                'src/information.css', 'src/monthly.html', 'src/monthly.js',
                'src/monthly-model.js', 'src/numbers.html', 'src/status.html',
                'data/dashboard-data.json', 'data/ships.csv')

class RecoveryError(RuntimeError):
    pass


DASHBOARD_PAGES = (
    'index.html', 'status.html', 'history.html', 'monthly.html', 'numbers.html', 'help.html',
)
NAVIGATION_RELEASE_DOCUMENT = 'docs/navigation-release-tags.json'
CENTRAL_TIME = ZoneInfo('America/Chicago')


class DashboardNavigation(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_navigation = False
        self.links = []
        self.release_tags = []

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == 'nav':
            self.in_navigation = (
                attrs.get('aria-label') == 'Dashboard pages'
                and 'hidden' not in attrs
                and attrs.get('aria-hidden') != 'true'
            )
        elif tag == 'a' and (href := attrs.get('href')):
            query = parse_qsl(urlsplit(href).query, keep_blank_values=True)
            self.release_tags.extend(value for key, value in query if key == 'release')
            if self.in_navigation and 'hidden' not in attrs:
                self.links.append(href)

    def handle_endtag(self, tag):
        if tag == 'nav':
            self.in_navigation = False


def _check_navigation_release_tags(tags, document, today):
    reasons = {}
    if document is not None:
        try:
            reasons = json.loads(document)
        except ValueError as error:
            raise RecoveryError(f'Invalid {NAVIGATION_RELEASE_DOCUMENT}: {error}') from error
        if not isinstance(reasons, dict):
            raise RecoveryError(f'{NAVIGATION_RELEASE_DOCUMENT} must map release tags to reasons')

    for path, tag in tags:
        release_day = navigation_release_date(path, tag)
        if release_day != today:
            status = 'expired' if release_day < today else 'not yet valid'
            raise RecoveryError(
                f'{path} has a navigation release tag {tag!r} that is {status} '
                f'on {today} Central Time; remove it from the link before publishing'
            )
        reason = reasons.get(tag)
        if not isinstance(reason, str) or not reason.strip():
            raise RecoveryError(
                f'{path} has an undocumented navigation release tag {tag!r}; '
                f'include its reason in {NAVIGATION_RELEASE_DOCUMENT} before publishing'
            )


def navigation_release_date(path, tag):
    match = re.fullmatch(r'([0-9]{8})(?:-[A-Za-z0-9][A-Za-z0-9._-]*)?', tag)
    try:
        return datetime.strptime(match[1] if match else '', '%Y%m%d').date()
    except ValueError:
        raise RecoveryError(f'{path} has invalid navigation release tag {tag!r}; use YYYYMMDD or YYYYMMDD-description') from None


def check_navigation(assets, release_document=None, *, publishing=True, now=None):
    menus = {}
    tags = []
    for path, content in assets.items():
        if not path.endswith('.html'):
            continue
        parser = DashboardNavigation()
        parser.feed(content.decode('utf-8'))
        tags.extend((path, tag) for tag in parser.release_tags)
        menus[path] = parser.links

    if publishing and tags:
        central_now = datetime.now(CENTRAL_TIME) if now is None else now.astimezone(CENTRAL_TIME)
        _check_navigation_release_tags(tags, release_document, central_now.date())

    for page in DASHBOARD_PAGES:
        path = 'src/' + page
        if path not in menus:
            raise RecoveryError('Dashboard navigation page missing: ' + path)
        destinations = set()
        for href in menus[path]:
            target = urlsplit(href)
            if not target.scheme and not target.netloc:
                destinations.add(target.path.removeprefix('./'))
        missing = set(DASHBOARD_PAGES) - destinations
        if missing:
            raise RecoveryError(f'{path} is missing dashboard navigation links: {", ".join(sorted(missing))}')


def verify_navigation_browser(assets, release_document=None, *, base_url=None, now=None):
    menus = {}
    for path, content in assets.items():
        if path.endswith('.html'):
            parser = DashboardNavigation()
            parser.feed(content.decode('utf-8'))
            if parser.links:
                menus[path] = parser.links
    reasons = json.loads(release_document) if release_document is not None else {}
    if not isinstance(reasons, dict):
        raise RecoveryError('Navigation release documentation must map tags to reasons')
    configuration = {
        'baseUrl': base_url or SITE, 'menus': menus, 'releaseReasons': reasons,
        'now': now.isoformat() if now else None,
    }
    if base_url is None:
        configuration['assets'] = {
            path: base64.b64encode(content).decode() for path, content in assets.items()
        }
    node = Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node'
    result = subprocess.run(
        [str(node), str(Path(__file__).with_name('browser_navigation.cjs'))],
        input=json.dumps(configuration), capture_output=True, text=True, timeout=180,
    )
    if result.returncode:
        raise RecoveryError('Dashboard navigation click check failed: ' + result.stderr.strip())
    receipt = json.loads(result.stdout)
    if receipt.get('status') != 'verified navigation clicks' or receipt.get('clicks') != sum(map(len, menus.values())):
        raise RecoveryError('Dashboard navigation click check returned incomplete evidence')
    return receipt


def commit_release_document(repo, commit):
    result = subprocess.run(
        ['git', 'show', f'{commit}:{NAVIGATION_RELEASE_DOCUMENT}'], cwd=repo, capture_output=True,
    )
    return result.stdout if result.returncode == 0 else None


def save_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name+'.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHub:
    def __init__(self, token):
        self.token = token
        self.opener = urllib.request.build_opener(NoRedirect())

    def request(self, path, method='GET'):
        # Never forward repository credentials to redirects or arbitrary hosts.
        headers = {'Accept':'application/vnd.github+json', 'User-Agent':'Scout-Pages-recovery'}
        if self.token:
            headers['Authorization'] = 'Bearer '+self.token
        req = urllib.request.Request(API+path, headers=headers, method=method,
                                     data=b'{}' if method=='POST' else None)
        try:
            with self.opener.open(req, timeout=15) as response:
                raw = response.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as error:
            raise RecoveryError(f'GitHub {method} {path}: HTTP {error.code}') from None

    def head(self):
        return self.request('git/ref/heads/main')['object']['sha']

    def run(self, commit):
        rows = self.request('actions/runs?head_sha='+commit+'&per_page=20')['workflow_runs']
        rows = [r for r in rows if r.get('name')=='pages build and deployment']
        return max(rows, key=lambda r:r['id']) if rows else None

    def jobs(self, run_id):
        return self.request(f'actions/runs/{run_id}/jobs?filter=latest')['jobs']

    def pending_deployments(self, run_id):
        return self.request(f'actions/runs/{run_id}/pending_deployments')

    def settings(self):
        return self.request('pages')

    def native_build(self):
        return self.request('pages/builds', 'POST')

    def latest_build(self):
        return self.request('pages/builds/latest')

    def cancel(self, run_id):
        return self.request(f'actions/runs/{run_id}/cancel', 'POST')


def fetch_live(path):
    separator = '&' if '?' in path else '?'
    req = urllib.request.Request(SITE+path+separator+'verify='+str(time.time_ns()),
        headers={'Cache-Control':'no-cache','User-Agent':'Scout-Pages-verifier'})
    with urllib.request.urlopen(req, timeout=10) as response:
        return response.read()


def assert_installed_script(installed, repo):
    installed = Path(installed)
    maintained = Path(repo)/'automation'/installed.name
    if not maintained.is_file() or installed.read_bytes()!=maintained.read_bytes():
        raise RecoveryError('Installed automation differs from reviewed source: '+installed.name)


def committed_files(repo, commit, *, publishing=False):
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise RecoveryError('Expected an exact Git commit SHA')
    result = {}
    for path in VERIFY_PATHS:
        p = subprocess.run(['git','show',commit+':'+path], cwd=repo, capture_output=True)
        if p.returncode:
            raise RecoveryError('Published commit lacks required asset: '+path)
        result[path] = p.stdout
    listing = subprocess.run(['git','ls-tree','-r','--name-only',commit,'src'], cwd=repo, capture_output=True)
    if listing.returncode:
        raise RecoveryError('Cannot inspect published dashboard assets')
    for path in listing.stdout.decode().splitlines():
        if path not in result and Path(path).suffix in ('.html','.js','.css'):
            asset = subprocess.run(['git','show',commit+':'+path], cwd=repo, capture_output=True)
            if asset.returncode:
                raise RecoveryError('Published commit lacks required asset: '+path)
            result[path] = asset.stdout
    release_document = None
    if publishing:
        release_document = commit_release_document(repo, commit)
    check_navigation(result, release_document, publishing=publishing)
    if publishing:
        verify_navigation_browser(result, release_document)
    return result


def _verify(expected, fetch):
    for path, content in expected.items():
        if fetch(path) != content:
            raise RecoveryError('Live asset differs from published commit: '+path)


def _utc():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _check_action_required(*records):
    if any('action_required' in (r.get('status'), r.get('conclusion')) for r in records):
        raise RecoveryError('GitHub reports action required; recovery stopped')


def _pending_protection(client, run_id):
    try:
        pending = client.pending_deployments(run_id)
    except (OSError, RecoveryError, ValueError) as error:
        return f'Could not confirm deployment protection status: {error}'
    if not isinstance(pending, list) or any(
        not isinstance(item, dict) or not isinstance(item.get('reviewers', []), list)
        for item in pending
    ):
        return 'GitHub returned an invalid pending deployment response'
    if any(item.get('reviewers') for item in pending):
        raise RecoveryError('Deployment requires manual approval from a GitHub reviewer')
    if pending:
        return 'GitHub deployment protection is still pending'
    return None


def verify_and_recover(repo, commit, token, ledger_root, *, capture_date=None,
                       selected_paths=(), normal_timeout=600, recovery_timeout=600,
                       poll=15, client=None, fetch=fetch_live, expected=None,
                       clock=time.monotonic, sleep=time.sleep, log=print,
                       navigation_check=verify_navigation_browser):
    """No data acquisition, commit changes, emails, Actions reruns or settings changes.

    A saved POST intent is never automatically repeated, even after timeout/crash.
    Current live bytes, not a success marker or accepted request, establish success.
    """
    inspect_commit = expected is None
    expected = committed_files(repo, commit) if inspect_commit else expected
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise RecoveryError('Expected an exact Git commit SHA')
    if not set(VERIFY_PATHS).issubset(expected):
        raise RecoveryError('Incomplete live verification asset set')
    if capture_date:
        data = json.loads(expected['data/dashboard-data.json'])
        if data.get('meta',{}).get('sourceCaptureName') != f'SeaScoutShips-{capture_date}.xlsx':
            raise RecoveryError('Published capture date does not match this production run')
    for path in set(selected_paths).intersection(expected):
        if (Path(repo)/path).read_bytes()!=expected[path]:
            raise RecoveryError('Selected local file changed since publication: '+path)
    root = Path(ledger_root)
    root.mkdir(parents=True, exist_ok=True)
    with (root/'pages.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RecoveryError('Another Pages verification/recovery owns the lock') from None
        client = client or GitHub(token)
        path = root/(commit+'.json')
        state = json.loads(path.read_text()) if path.exists() else {'commit':commit}
        if state.get('commit')!=commit:
            raise RecoveryError('Saved recovery commit identity does not match')
        hashes = {p:hashlib.sha256(b).hexdigest() for p,b in expected.items()}
        if state.get('sha256',hashes)!=hashes:
            raise RecoveryError('Saved recovery evidence belongs to different asset bytes')
        state.update(sha256=hashes, last_started_at=_utc())
        save_json(path,state)
        def head_check():
            if client.head()!=commit:
                raise RecoveryError('Publication superseded; refusing recovery of an older commit')
        def observed_run():
            run=client.run(commit)
            if run:
                state['workflow_run']={k:run.get(k) for k in ('id','status','conclusion','html_url')}
                save_json(path,state)
            return run
        def success():
            head_check()
            state.update(status='verified live', verified_at=_utc())
            save_json(path,state)
            return dict(state)
        try:
            head_check()
            deadline=clock()+(recovery_timeout if state.get('native_request') else normal_timeout)
            recovering=bool(state.get('native_request'))
            last_error='Live deployment has not matched'
            while True:
                head_check()
                try:
                    _verify(expected,fetch)
                except Exception as error:
                    last_error=str(error)
                else:
                    state['navigation'] = navigation_check(
                        expected, commit_release_document(repo, commit), base_url=SITE,
                    )
                    return success()
                run=observed_run()
                if run:
                    _check_action_required(run)
                failed=run and run.get('status')=='completed' and run.get('conclusion') in ('failure','timed_out','cancelled')
                should_recover = not recovering and (failed or clock() >= deadline)
                protection = (
                    _pending_protection(client, run['id'])
                    if run and (run.get('status') == 'waiting' or should_recover)
                    else None
                )
                if protection and clock() >= deadline:
                    raise RecoveryError('Live verification deadline reached: ' + protection)
                if should_recover and not protection:
                    settings=client.settings()
                    if settings.get('build_type')!='legacy' or settings.get('source')!={'branch':'main','path':'/'}:
                        raise RecoveryError('Native recovery requires the existing legacy main/root Pages configuration')
                    if not token:
                        raise RecoveryError('Configured GitHub credential required for native recovery')
                    jobs=client.jobs(run['id']) if run else []
                    _check_action_required(*jobs)
                    active=[j for j in jobs if j.get('status')=='in_progress']
                    if active:
                        if inspect_commit:
                            committed_files(repo, commit, publishing=True)
                        state['cancellation']={'run_id':run['id'],'attempted_at':_utc()}
                        save_json(path,state)
                        head_check()
                        try:
                            client.cancel(run['id'])
                        except Exception as error:
                            state['cancellation']['error']=str(error)
                        settle=clock()+60
                        while any(j.get('status')=='in_progress' for j in client.jobs(run['id'])):
                            if clock()>=settle:
                                raise RecoveryError('Prior deployment still active; no competing recovery requested')
                            sleep(min(5,max(0,settle-clock())))
                        state['cancellation']['settled_at']=_utc()
                        jobs=client.jobs(run['id'])
                        _check_action_required(*jobs)
                        protection = _pending_protection(client, run['id'])
                        if protection:
                            raise RecoveryError(protection + '; recovery stopped')
                    # Disclose queued records explicitly; no running writer is replaced.
                    state['prior_jobs']=[{k:j.get(k) for k in ('id','name','status','conclusion')} for j in jobs]
                    head_check()
                    if inspect_commit:
                        committed_files(repo, commit, publishing=True)
                    state['native_request']={'status':'pending','attempted_at':_utc()}
                    save_json(path,state)  # Write before POST; a lost response cannot cause duplicate requests.
                    try:
                        response=client.native_build()
                    except Exception as error:
                        state['native_request'].update(status='unknown',error=str(error))
                    else:
                        state['native_request'].update(status='accepted',response=response)
                    save_json(path,state)
                    log('Native Pages recovery requested; waiting for exact live asset matches')
                    recovering=True
                    deadline=clock()+recovery_timeout
                if recovering:
                    build=client.latest_build()
                    if build.get('commit')==commit:
                        state['pages_build']={k:build.get(k) for k in ('url','status','commit','created_at','updated_at','error')}
                        save_json(path,state)  # Persist returned IDs/URLs immediately.
                if clock()>=deadline:
                    raise RecoveryError('Live verification deadline reached: '+last_error)
                sleep(min(poll,max(0,deadline-clock())))
        except Exception as error:
            state.update(status='needs attention',error=str(error),stopped_at=_utc())
            save_json(path,state)
            raise
