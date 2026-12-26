"""Remove expired anchor query parameters while preserving other HTML and URLs."""
import hashlib
import html
import json
import os
import re
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote_plus, unquote, urljoin, urlsplit

from pages_recovery import SITE, RecoveryError, fetch_live, navigation_release_date


ATTR = re.compile(r"""([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?""")


class ExpiredLinks(HTMLParser):
    def __init__(self, path, source, today):
        super().__init__()
        self.path = path
        self.today = today
        self.links = []
        self.edits = []
        self.line_offsets = [0, *(match.end() for match in re.finditer('\n', source))]
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag != 'a':
            return
        raw = self.get_starttag_text()
        for attr in ATTR.finditer(raw, 2):
            if attr[1].lower() != 'href' or attr.lastindex == 1:
                continue
            start, end = attr.span(attr.lastindex)
            href = html.unescape(raw[start:end])
            base, fragment_marker, fragment = href.partition('#')
            path, query_marker, query = base.partition('?')
            if not query_marker:
                return
            fields = query.split('&')
            remaining = []
            for field in fields:
                key, _, value = field.partition('=')
                if (unquote_plus(key) == 'release'
                        and navigation_release_date(self.path, unquote_plus(value)) < self.today):
                    continue
                remaining.append(field)
            if remaining == fields:
                return
            cleaned = path + ('?' + '&'.join(remaining) if any(remaining) else '') + fragment_marker + fragment
            line, column = self.getpos()
            offset = self.line_offsets[line - 1] + column
            replacement = html.escape(cleaned, quote=True)
            if attr.lastindex == 4:
                replacement = '"' + replacement + '"'
            self.edits.append((offset + start, offset + end, replacement))
            self.links.append(cleaned)
            return


def remove_expired_tags(assets, today):
    changed = {}
    links = []
    for path, content in assets.items():
        if not path.endswith('.html'):
            continue
        source = content.decode('utf-8')
        parser = ExpiredLinks(path, source, today)
        if parser.edits:
            for start, end, replacement in reversed(parser.edits):
                source = source[:start] + replacement + source[end:]
            changed[path] = source.encode('utf-8')
            links.extend((path, href) for href in parser.links)
    return changed, links


def clean_local_sources(repo, today, preflight):
    pages = [repo/'index.html', *(repo/'src').rglob('*.html')]
    assets = {path.relative_to(repo).as_posix(): path.read_bytes() for path in pages}
    changed, _ = remove_expired_tags(assets, today)
    if not changed:
        return False
    contract_path = 'config/refresh-contract.json'
    assets[contract_path] = (repo/contract_path).read_bytes()
    contract = json.loads(assets[contract_path])
    for path, digest in contract['sha256'].items():
        original = assets[path] if path in assets else (repo/path).read_bytes()
        if hashlib.sha256(original).hexdigest() != digest:
            raise RecoveryError(f'Refresh source drift: {path}. Review it before removing expired tags.')
    for path, content in changed.items():
        if path in contract['sha256']:
            contract['sha256'][path] = hashlib.sha256(content).hexdigest()
    changed[contract_path] = (json.dumps(contract, indent=2) + '\n').encode()
    written = []
    try:
        for path, content in changed.items():
            if (repo/path).read_bytes() != assets[path]:
                raise RecoveryError(f'Local file changed during navigation cleanup: {path}')
            replace_file(repo/path, content)
            written.append(path)
        preflight()
    except BaseException:
        for path in reversed(written):
            if (repo/path).read_bytes() == changed[path]:
                replace_file(repo/path, assets[path])
        raise
    return True


def replace_file(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f'.{path.name}.', delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content)
            handle.flush()
            os.chmod(temporary, path.stat().st_mode & 0o777)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


class FragmentTargets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.targets = set()

    def handle_starttag(self, tag, attrs):
        self.targets.update(value for key, value in attrs if key == 'id' or (tag == 'a' and key == 'name'))


def verify_cleaned_links(links, fetch=fetch_live):
    targets = {}
    for page, href in links:
        url = urljoin(SITE + page, href)
        if not url.startswith(SITE):
            continue
        path, _, fragment = url.removeprefix(SITE).partition('#')
        if path not in targets:
            targets[path] = fetch(path)
        if fragment and not fragment.startswith(':~:text='):
            parser = FragmentTargets()
            parser.feed(targets[path].decode('utf-8'))
            if unquote(fragment) not in parser.targets:
                raise RecoveryError(f'Live navigation fragment is missing: {url}')
    return len(targets)
