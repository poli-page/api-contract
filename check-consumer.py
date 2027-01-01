#!/usr/bin/env python3
"""Checks an SDK or integration repo against the contract.

Run from the repo root, with POLI_CONTRACT naming contract.json (`pins` needs none):

    check-consumer.py manifest [--no-file-helper] <manifest.json>...
    check-consumer.py docs [--no-file-helper]
    check-consumer.py pins [--sdk <owner/repo>]
    check-consumer.py --self-test

All three read the remotes under POLI_GITHUB_URL (https://github.com), `manifest` only for the demo
kits the repo tracks; `docs` wants POLI_CONTRACT byte for byte as the pinned commit publishes it.

Exits 0 when all is well, 1 with one problem per line, 2 on a usage error.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from http import HTTPStatus
from pathlib import Path

# The contract format this script reads; it is published beside that contract.json.
FORMAT_VERSION = 6
PAGES = Path('docs/src/content/docs')
# The demo routes `implDemo` does not list (sdk-specification.md §11.2 and §11.3).
NEGATIVE = ('render.pdf', {
    'method': 'GET', 'path': '/errors/not-found', 'group': 'Errors', 'fields': [],
})
FILE_HELPER = ('renderToFile', {
    'method': 'POST', 'path': '/render/file', 'group': 'Render',
    'fields': ['project', 'template', 'name'],
})
# The repo whose tags `api-contract.pin` names.
MIRROR = 'poli-page/api-contract'
NO_PIN = 'api-contract.pin: missing or empty'
# A file name is no call: `render.py`, `documents.controller.ts`, `render.md`.
SOURCE_FILE = r'\.(?:py|rb|php|go|java|kt|cs|rs|ts|tsx|js|jsx|mjs|md|mdx|html)$'
# A set of ints: before Python 3.12, `120 in HTTPStatus` raises.
HTTP_STATUSES = frozenset(map(int, HTTPStatus))


def fold_name(name):
    """One spelling of a name across languages: `pdf_stream`, `PDFStreamAsync`, `pdfStream$`."""
    folded = re.sub(r'[^a-z0-9]', '', name.lower())
    return folded.removeprefix('async').removesuffix('async')


def fold_call(call, namespaces):
    """`client.render().pdf_stream(input)` as `render.pdfstream`; a free helper as its name."""
    found = 1
    while found:  # Innermost first, so that nested arguments go too.
        call, found = re.subn(r'\([^()]*\)', '', call)
    names = [fold_name(part) for part in re.sub(r'->|::', '.', call).split('.')]
    for namespace, method in zip(names, names[1:]):
        if namespace in namespaces:
            return f'{namespace}.{method}'
    return names[-1]


def namespaces_of(contract):
    return {fold_name(m['method'].split('.')[0]) for m in contract['sdkMethods']}


def names_in(text):
    """The dotted names and the words of `text`: `$client->render->pdf`, `Render::pdf`."""
    text = re.sub(r'->|::', '.', text.replace('()', ''))
    return re.findall(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', text)


def read(path):
    return path.read_text(encoding='utf-8') if path.is_file() else ''


def has_content(path):
    return path.is_file() and bool(path.read_bytes().strip())


def demo_calls(contract, file_helper):
    """`(call, route)` of every demo route, `renderToFile`'s only with a file helper."""
    return [*contract['implDemo'].items(), NEGATIVE] + ([FILE_HELPER] if file_helper else [])


def manifest_problems(contract, files, file_helper):
    namespaces = namespaces_of(contract)

    def by_key(rows):
        return {
            (fold_call(call, namespaces), method, route): (f'{call} {method} {route}', page)
            for call, method, route, page in rows
        }

    expected = by_key(
        (call, demo['method'], demo['path'], (demo['group'], demo['fields']))
        for call, demo in demo_calls(contract, file_helper)
    )
    problems = []
    for file in files:
        try:
            calls = json.loads(Path(file).read_text(encoding='utf-8'))['calls']
            actual = by_key(
                (c['call'], c['method'], c['route'], (c.get('group'), c.get('fields')))
                for c in calls
            )
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            problems.append(f'{file}: cannot read the manifest: {error!r}')
            continue
        problems += [
            f'{file}: not in the contract: {label}'
            for key, (label, _) in actual.items() if key not in expected
        ]
        problems += [
            f'{file}: missing: {label}'
            for key, (label, _) in expected.items() if key not in actual
        ]
        problems += [
            f'{file}: {label}: {name} is {json.dumps(ours)}, not {json.dumps(theirs)}'
            for key, (label, page) in actual.items() if key in expected
            for name, ours, theirs in zip(('group', 'fields'), page, expected[key][1])
            if ours != theirs
        ]
    return problems


def kit_problems():
    """Every demo kit the repo tracks is the one the pinned mirror commit publishes.

    Found through git, not through the arguments: a test may check a copy of its manifest, or run
    in a subdirectory, and a build leaves copies of the kit behind.
    """
    # A git hook sets GIT_DIR, which would make the current directory the root.
    env = {name: value for name, value in os.environ.items() if name != 'GIT_DIR'}
    root = Path(git('rev-parse', '--show-toplevel', env=env).rstrip('\n'))
    tracked = git('-C', str(root), 'ls-files', '-z', ':(glob)**/poli-demo/**', env=env)
    kits = sorted({name.rpartition('poli-demo/')[0] + 'poli-demo'
                   for name in tracked.split('\0') if name})
    if not kits:
        return []
    commit, problems = pinned_commit(root)
    if problems:
        return problems
    stamp = pinned_file(MIRROR, commit, 'demo-kit/STAMP.json')
    if stamp is None:
        return [f'{MIRROR} publishes no demo-kit at {commit}']
    # The stamp of a copy is not compared: its `source` may name a later commit with the same files.
    published = json.loads(stamp)['files']
    for kit in kits:
        copied = {
            path.relative_to(root / kit).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (root / kit).rglob('*') if path.is_file()
        }
        copied.pop('STAMP.json', None)
        names = sorted(
            name for name in {*copied, *published} if copied.get(name) != published.get(name)
        )
        if names:
            problems.append(
                f'{kit}: {", ".join(names)}: not the demo-kit of {MIRROR} at {commit}: '
                'copy that directory',
            )
    return problems


def integration_problems(contract, file_helper):
    """Every demo route is documented, in the README and on the docs site, with its own call."""
    namespaces = namespaces_of(contract)
    texts = {
        'README.md': read(Path('README.md')),
        str(PAGES): '\n'.join(read(page) for page in PAGES.rglob('*.md*')),
    }
    problems = []
    for name, text in texts.items():
        for call, demo in demo_calls(contract, file_helper):
            method, path = demo['method'], demo['path']
            route = re.escape(path).replace(re.escape('{id}'), r'(?:\{id\}|:id)')
            # `GET /path`, or two cells of a table; a longer route is another route.
            documented = rf'\b{method}[\s`|]+{route}(?![\w/{{-])'
            if not re.search(documented, text):
                problems.append(f'{name}: {method} {path} is not documented')
            wanted = fold_call(call, namespaces)
            for line in text.splitlines():
                if not re.search(documented, line):
                    continue
                calls = {
                    fold_call(word, namespaces)
                    for word in names_in(line) if not re.search(SOURCE_FILE, word)
                }
                # A namespaced call is an SDK method; `renderToFile` alone is a free helper.
                if wanted not in calls and any('.' in found for found in calls):
                    problems.append(
                        f'{name}: {method} {path} is documented without {call}: {line.strip()}',
                    )
    return problems


def sdk_problems(contract):
    """Every method has a reference page and an example; the README and error page name it all."""
    namespaces = namespaces_of(contract)
    named = {fold_call(name, namespaces) for name in names_in(read(Path('README.md')))}
    # An example is a file, or a directory with at least one file that has content.
    examples = {
        fold_name(path.stem) for path in Path('examples').glob('*')
        if any(map(has_content, [path, *path.rglob('*')]))
    }
    problems = []
    for method in (m['method'] for m in contract['sdkMethods']):
        slug = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', '-', method).replace('.', '-').lower()
        page = PAGES / 'reference/methods' / f'{slug}.mdx'
        if not has_content(page):
            problems.append(f'{page}: missing or empty ({method})')
        if fold_name(method) not in examples:
            problems.append(f'examples/: no example of {method}, or an empty one')
        if fold_call(method, namespaces) not in named:
            problems.append(f'README.md: {method} is not named')
    # A local helper may be a free function, so its own name is enough.
    words = {fold_name(word) for word in re.findall(r'\w+', read(Path('README.md')))}
    problems += [
        f'README.md: {helper} is not named'
        for helper in contract['localHelpers'] if fold_name(helper.split('.')[-1]) not in words
    ]
    errors = PAGES / 'reference/errors.mdx'
    listed = set(re.findall(r'\w+', read(errors)))
    problems += [
        f'{errors}: {code} is not listed'
        for code in contract['policy']['apiCodes'] if code not in listed
    ]
    problems += deprecated_problems(contract)
    return problems + status_problems(errors, contract['policy']['apiCodes'])


def arguments_of(text, method):
    """The text between the parentheses of each call of `method` in `text`."""
    namespace, name = method.split('.')
    for call in re.finditer(r'(\w+)\s*\(', text):
        # `client.documents().thumbnails(`, `$client->documents->thumbnails(`.
        chained = re.search(rf'(?i)\b{namespace}\W+$', text[max(0, call.start() - 80):call.start()])
        if not chained or fold_name(call[1]) != fold_name(name):
            continue
        depth, end = 1, call.end()
        while depth and end < len(text):
            depth += {'(': 1, ')': -1}.get(text[end], 0)
            end += 1
        yield text[call.end():end]


def options_in(arguments):
    """The names `arguments` sets: `width: 1`, `width=1`, `'width' => 1`, `.width(1)`, `{ width }`.

    Not a name it only reads: `shortSide: Math.min(width, 2000)`.
    """
    set_ = r"""(\w+)['"]?\s*(?::(?!:)|=(?!=))|\.\s*(\w+)\s*\(|[{,]\s*(\w+)\s*(?=[,}])"""
    return {fold_name(name) for found in re.findall(set_, arguments) for name in found if name}


def deprecated_problems(contract):
    """No call in the README, the examples or the demos passes a deprecated option."""
    files = [Path('README.md')] + [
        path for root in ('examples', 'demo') for path in sorted(Path(root).rglob('*'))
        if re.search(SOURCE_FILE, path.name) and not {'node_modules', 'vendor'} & set(path.parts)
    ]
    methods = {m['method'] for m in contract['sdkMethods']}
    problems = []
    for symbol, entry in contract['deprecated'].items():
        method, _, option = symbol.rpartition('.')
        if method not in methods:
            continue  # A method, a local helper or a code: not an option of a call.
        use = f": use {entry['use']}" if 'use' in entry else ''
        problems += [
            f'{path}: passes the deprecated {symbol}{use}'
            for path in files if any(
                fold_name(option) in options_in(arguments)
                for arguments in arguments_of(read(path), method)
            )
        ]
    return problems


def status_problems(page, statuses):
    """A line that names an API code and states statuses states one of its codes' own."""
    problems = []
    for line in read(page).splitlines():
        codes = [word for word in re.findall(r'\w+', line) if word in statuses]
        allowed = {str(statuses[code]) for code in codes}
        # Not the head or tail of 1,500 or 2.200, which are one quantity each.
        numbers = re.findall(r'(?<!\d[.,])\b\d{3}\b(?![.,]\d)', line)
        stated = [n for n in numbers if int(n) in HTTP_STATUSES]
        if codes and stated and allowed.isdisjoint(stated):
            names = ', '.join(dict.fromkeys(codes))
            problems.append(f'{page}: {", ".join(stated)} is not the status of {names}')
    return problems


def git(*args, check=True, env=None):
    run = subprocess.run(['git', *args], check=check, capture_output=True, text=True, env=env)
    return run.stdout


def has_unreleased_entry(changelog, releases, minor):
    """An item naming `minor` in a `## ` section above the first released one."""
    named = rf'(?<![\d.]){re.escape(minor)}(?!\d)'  # Not inside 10.2, 1.0.2 or 0.20.
    for section in re.split(r'^## ', changelog, flags=re.M)[1:]:
        version = re.search(r'\d+\.\d+\.\d+', section.partition('\n')[0])
        if version and f'v{version[0]}' in releases:
            return False
        # An item runs on through its indented lines, blank lines between them included.
        items = re.findall(r'^[ \t]*[-*] .*(?:\n+[ \t]+.*)*', section, flags=re.M)
        if any(re.search(named, item) for item in items):
            return True
    return False


def changelog_problems():
    """A pin moved since the last release is announced in the CHANGELOG."""
    if git('rev-parse', '--is-shallow-repository').strip() == 'true':
        return ['git: shallow clone, the last release is unknown: fetch the history and the tags '
                '(actions/checkout: fetch-depth: 0)']
    pin = read(Path('api-contract.pin')).split()
    if not pin:
        return [NO_PIN]
    # No check: a repo without a commit has no HEAD, and no release.
    tags = git('tag', '--merged', 'HEAD', '--sort=-v:refname', check=False).split()
    releases = [tag for tag in tags if re.fullmatch(r'v\d+\.\d+\.\d+', tag)]
    if releases:
        # No check: a release older than the pin file prints nothing, so the pin has moved.
        released = git('show', f'{releases[0]}:api-contract.pin', check=False).split()
        if released[:1] == pin[:1]:
            return []
    # Without a versioned label there is nothing to name: `label_problems` refuses such a pin.
    version = re.search(r'\d+\.\d+', ' '.join(pin[1:2]))
    if not version or has_unreleased_entry(read(Path('CHANGELOG.md')), releases, version[0]):
        return []
    state = f'moved since {releases[0]}' if releases else 'was never released'
    return [f'CHANGELOG.md: api-contract.pin {state}: add an "Unreleased" entry naming {version[0]}']


def git_remote(*args):
    """git reaching a remote, three tries in all; the last failure carries git's own cause."""
    for delay in (1, 2):
        try:
            return git(*args)
        except subprocess.CalledProcessError:
            time.sleep(delay)
    return git(*args)


def remote(repo):
    return f"{os.environ.get('POLI_GITHUB_URL', 'https://github.com')}/{repo}"


def label_problems():
    """The pin's label is a tag of the mirror, on the pinned commit itself."""
    pin = read(Path('api-contract.pin')).split()
    if len(pin) < 2:
        return ['api-contract.pin: expected "<commit> <tag>"' if pin else NO_PIN]
    commit, label = pin[:2]
    lines = git_remote('ls-remote', '--tags', remote(MIRROR)).splitlines()
    tags = {ref: sha for sha, ref in (line.split('\t') for line in lines)}
    # An annotated tag's commit is its peeled `^{}` ref.
    tagged = tags.get(f'refs/tags/{label}^{{}}', tags.get(f'refs/tags/{label}'))
    if tagged == commit:
        return []
    if tagged:
        return [f'api-contract.pin: {label} tags {tagged}, not {commit}']
    return [f'api-contract.pin: {label} is not a tag of {MIRROR}']


def pinned_file(repo, commit, path):
    """The bytes of `path` at `commit` of `repo`, None when the commit has no such file."""
    with tempfile.TemporaryDirectory() as directory:
        git_dir = f'--git-dir={directory}'
        git(git_dir, 'init', '-q')
        git_remote(git_dir, 'fetch', '-q', '--depth=1', remote(repo), commit)
        show = subprocess.run(['git', git_dir, 'show', f'{commit}:{path}'], capture_output=True)
    return show.stdout if show.returncode == 0 else None


def is_commit(word):
    """A full commit id, safe to hand to git."""
    return re.fullmatch(r'[0-9a-f]{40}', word) is not None


def pinned_commit(root=Path()):
    """`(commit, problems)` of the `api-contract.pin` in `root`."""
    pin = read(root / 'api-contract.pin').split()
    if not pin:
        return None, [NO_PIN]
    if not is_commit(pin[0]):
        return None, [f'api-contract.pin: {pin[0]} is not a 40-hex commit']
    return pin[0], []


def contract_problems(path):
    """The contract `docs` read is the one the pinned mirror commit publishes, byte for byte."""
    commit, problems = pinned_commit()
    if problems or Path(path).read_bytes() == pinned_file(MIRROR, commit, 'contract.json'):
        return problems
    return [f'{path} is not the contract.json of {MIRROR} at {commit}']


def sdk_pin_problems(repo):
    """The SDK commit in `sdk.pin` tests the same contract as this repo."""
    # A release installs a published SDK and has no `sdk.pin`.
    if not Path('sdk.pin').is_file():
        return []
    pin = read(Path('sdk.pin')).split()
    if not pin or not is_commit(pin[0]):
        return [f'sdk.pin: expected a 40-hex commit of {repo}']
    theirs = (pinned_file(repo, pin[0], 'api-contract.pin') or b'').decode().split()[:1]
    if not theirs:
        return [f'sdk.pin: {repo} has no api-contract.pin at {pin[0]}']
    ours = read(Path('api-contract.pin')).split()[:1]
    # Without a pin of our own there is nothing to compare: `label_problems` reports it.
    if not ours or theirs == ours:
        return []
    return [f'sdk.pin: {repo} at {pin[0]} tests contract {theirs[0]}, '
            f'api-contract.pin names {ours[0]}']


def load_contract(parser):
    path = os.environ.get('POLI_CONTRACT')
    if not path:
        parser.error('POLI_CONTRACT must name contract.json')
    contract = json.loads(Path(path).read_text(encoding='utf-8'))
    if contract['formatVersion'] != FORMAT_VERSION:
        sys.exit(f"{path}: unknown formatVersion {contract['formatVersion']}, "
                 f'this script reads {FORMAT_VERSION}')
    return contract


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest='command', required=True)
    file_helper = argparse.ArgumentParser(add_help=False)
    file_helper.add_argument(
        '--no-file-helper', action='store_true',
        help='for a runtime without a filesystem, which has no renderToFile',
    )
    manifest = commands.add_parser(
        'manifest', parents=[file_helper],
        help='check demo manifests against implDemo, and the demo kits of the repo',
    )
    manifest.add_argument('files', nargs='+')
    commands.add_parser(
        'docs', parents=[file_helper], help='check docs, changelog, pin label and contract file',
    )
    pins = commands.add_parser('pins', help='check the pin label and, with --sdk, the SDK pin')
    pins.add_argument('--sdk', metavar='owner/repo', help='the repo whose commit sdk.pin names')
    args = parser.parse_args()
    # An unset variable in a workflow must not pass for no `--sdk` at all.
    if args.command == 'pins' and args.sdk == '':
        parser.error('--sdk needs an <owner/repo>')

    # `pins` compares pin files with their remotes only: it reads no contract.
    contract = None if args.command == 'pins' else load_contract(parser)
    # One check at a time, so that a remote that cannot be read keeps what was already found.
    problems, failure = [], None
    try:
        if args.command == 'pins':
            problems += label_problems()
            if args.sdk:
                problems += sdk_pin_problems(args.sdk)
        elif args.command == 'manifest':
            problems += manifest_problems(contract, args.files, not args.no_file_helper)
            problems += kit_problems()
        else:
            if Path('example-app').is_dir():
                problems += integration_problems(contract, not args.no_file_helper)
            else:
                problems += sdk_problems(contract)
            problems += changelog_problems()
            problems += label_problems()
            problems += contract_problems(os.environ['POLI_CONTRACT'])
    except subprocess.CalledProcessError as error:
        # A killed git may say nothing, and `sys.exit('')` would pass: name the command instead.
        failure = error.stderr.strip() or str(error)
    # `docs` reports a missing pin once, though two of its checks find it.
    for problem in dict.fromkeys(problems):
        print(problem)
    sys.exit(failure or (1 if problems else 0))


class SelfTest(unittest.TestCase):
    """`--self-test`: the script run on throwaway repos against a small contract."""

    RENDER = {'group': 'Render', 'fields': ['project', 'template', 'name']}
    CONTRACT = {
        'formatVersion': FORMAT_VERSION,
        'sdkMethods': [{'method': m} for m in ('render.pdf', 'render.pdfStream', 'auth.whoami')],
        'implDemo': {
            'render.pdf': {'method': 'GET', 'path': '/render/pdf', **RENDER},
            'render.pdfStream': {'method': 'GET', 'path': '/render/stream', **RENDER},
            'auth.whoami': {'method': 'GET', 'path': '/me', 'group': 'Identity', 'fields': []},
        },
        'deprecated': {},
        'localHelpers': ['documents.verifyBytes', 'documents.verifyFile'],
        'policy': {'apiCodes': {
            'NOT_FOUND': 404, 'PROJECT_NOT_FOUND': 404, 'RATE_LIMIT_EXCEEDED': 429,
        }},
    }
    PREVIEW = {
        **CONTRACT,
        'sdkMethods': [*CONTRACT['sdkMethods'], {'method': 'documents.preview'}],
        'implDemo': {'documents.preview': {
            'method': 'GET', 'path': '/documents/{id}/preview', 'group': 'Documents', 'fields': [],
        }},
    }
    CALLS = [
        ('render.pdf(input)', 'GET', '/render/pdf'),
        ('render.pdfStream(input)', 'GET', '/render/stream'),
        ('auth.whoami()', 'GET', '/me'),
        ('renderToFile(client, input, path)', 'POST', '/render/file'),
        ('render.pdf(input)', 'GET', '/errors/not-found'),
    ]
    PAGE = {'/me': ('Identity', []), '/errors/not-found': ('Errors', [])}
    ROUTES = (
        'GET /render/pdf\n| `GET` | `/render/stream` |\n- `GET /me`\n'
        'GET /errors/not-found\nPOST /render/file\n'
    )
    KIT = {'demo.js': 'demo();', 'fonts/plex.woff2': 'font'}
    PAGES = 'docs/src/content/docs/'
    SDK = {
        'README.md': '`Render::pdf(input)`, `client.render().pdf_stream()`, '
        '`$client->auth->whoami()`, `client.documents.verify_bytes(pdf)`, `VerifyFile(path)`',
        PAGES + 'reference/errors.mdx': '"NOT_FOUND" PROJECT_NOT_FOUND RATE_LIMIT_EXCEEDED',
        PAGES + 'reference/methods/render-pdf.mdx': '# render.pdf',
        PAGES + 'reference/methods/render-pdf-stream.mdx': '# render.pdfStream',
        PAGES + 'reference/methods/auth-whoami.mdx': '# auth.whoami',
        'examples/render-pdf.ts': 'render.pdf()',
        'examples/render_pdf_stream.py': 'render.pdf_stream()',
        'examples/auth-whoami/main.go': 'Whoami()',
        'examples/auth-whoami/go.sum': '',
        'CHANGELOG.md': '## [Unreleased]\n\n## [0.1.0]\n\n- First.\n',
    }
    INTEGRATION = {
        'README.md': ROUTES,
        PAGES + 'reference/api.mdx': ROUTES,
        'example-app/app.py': '',
        'CHANGELOG.md': SDK['CHANGELOG.md'],
    }
    # Run from a git hook, GIT_DIR names the caller's repo; its config may sign or run hooks.
    ENV = {
        **{k: v for k, v in os.environ.items() if not k.startswith('GIT_')},
        'GIT_CONFIG_GLOBAL': os.devnull,
        'GIT_CONFIG_NOSYSTEM': '1',
    }

    @classmethod
    def setUpClass(cls):
        """The local stand-in for GitHub, holding the mirror: two tagged commits."""
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.remotes = Path(directory.name)
        mirror = cls.remotes / MIRROR
        mirror.mkdir(parents=True)
        published = mirror / 'contract.json'
        published.write_text(json.dumps(cls.CONTRACT), encoding='utf-8')
        kit = mirror / 'demo-kit'
        (kit / 'fonts').mkdir(parents=True)
        for name, content in cls.KIT.items():
            (kit / name).write_text(content, encoding='utf-8')
        hashes = {n: hashlib.sha256(c.encode()).hexdigest() for n, c in cls.KIT.items()}
        (kit / 'STAMP.json').write_text(json.dumps({'source': 'a', 'files': hashes}))
        cls.first = cls.commit(mirror)
        # Annotated, as the publish makes them, and one lightweight.
        cls.git_in(mirror, 'tag', '-a', '-m', 'release', 'v0.1.0')
        cls.git_in(mirror, 'tag', 'v0.1.0-dev.9')
        cls.second = cls.commit(mirror)
        cls.git_in(mirror, 'tag', '-a', '-m', 'dev', 'v0.2.0-dev.1')
        published.write_text(json.dumps(cls.PREVIEW), encoding='utf-8')
        cls.preview = cls.commit(mirror)
        cls.git_in(mirror, 'tag', 'v0.3.0-dev.1')

    @classmethod
    def git_in(cls, directory, *args):
        command = ['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *args]
        run = subprocess.run(
            command, cwd=directory, env=cls.ENV, check=True, capture_output=True, text=True,
        )
        return run.stdout.strip()

    @classmethod
    def commit(cls, directory):
        """A commit of everything in `directory`, made a repo if it is none."""
        directory.mkdir(parents=True, exist_ok=True)
        cls.git_in(directory, 'init', '-q')
        cls.git_in(directory, 'add', '-A')
        cls.git_in(directory, 'commit', '-q', '--allow-empty', '-m', 'commit')
        return cls.git_in(directory, 'rev-parse', 'HEAD')

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.write({
            'contract.json': json.dumps(self.CONTRACT),
            'api-contract.pin': f'{self.first} v0.1.0\n',
        })

    def write(self, files):
        for name, content in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding='utf-8')

    def git(self, *args):
        return self.git_in(self.root, *args)

    def release(self, files):
        """A repo holding `files`, released as v0.1.0."""
        self.write(files)
        self.commit(self.root)
        self.git('tag', 'v0.1.0')

    def check(self, *args, contract='contract.json', directory='.', **variables):
        env = {
            **self.ENV,
            'POLI_CONTRACT': str(self.root / contract) if contract else '',
            'POLI_GITHUB_URL': str(self.remotes),
            # A directory without its own repo must not find one above it.
            'GIT_CEILING_DIRECTORIES': str(self.root.resolve().parent),
            **variables,
        }
        run = subprocess.run(
            [sys.executable, os.path.abspath(__file__), *args],
            cwd=self.root / directory, env=env, capture_output=True, text=True,
        )
        return run.returncode, run.stdout + run.stderr

    def manifest(self, calls, *options):
        rows = [
            dict(zip(
                ('call', 'method', 'route', 'group', 'fields'),
                call if len(call) == 5 else
                (*call, *self.PAGE.get(call[2], self.RENDER.values())),
            )) for call in calls
        ]
        self.write({'manifest.json': json.dumps({'calls': rows})})
        if not (self.root / '.git').exists():
            self.git('init', '-q')
        return self.check('manifest', *options, 'manifest.json')

    def assert_problems(self, result, *problems):
        status, output = result
        self.assertEqual(status, 1 if problems else 0, output)
        self.assertEqual(sorted(output.splitlines()), sorted(problems), output)

    def test_manifest(self):
        stream = ('GET', '/render/stream')
        cases = {
            'the demo routes': (self.CALLS, []),
            'an extra route': (
                self.CALLS + [('render.pdf(input)', 'GET', '/extra')],
                ['manifest.json: not in the contract: render.pdf(input) GET /extra'],
            ),
            'a missing method': (
                self.CALLS[:2] + self.CALLS[3:],
                ['manifest.json: missing: auth.whoami GET /me'],
            ),
            'another call on a demo route': (
                [self.CALLS[0], ('render.preview(input)', *stream), *self.CALLS[2:]],
                [
                    'manifest.json: not in the contract: render.preview(input) GET /render/stream',
                    'manifest.json: missing: render.pdfStream GET /render/stream',
                ],
            ),
            'another group and other fields': (
                [
                    (*self.CALLS[0], 'Render', ['project', 'width']), self.CALLS[1],
                    (*self.CALLS[2], 'Documents', []), *self.CALLS[3:],
                ],
                [
                    'manifest.json: render.pdf(input) GET /render/pdf: fields is '
                    '["project", "width"], not ["project", "template", "name"]',
                    'manifest.json: auth.whoami() GET /me: group is "Documents", not "Identity"',
                ],
            ),
            'no file helper': (
                self.CALLS[:3] + self.CALLS[4:],
                ['manifest.json: missing: renderToFile POST /render/file'],
            ),
        }
        for name, (calls, problems) in cases.items():
            with self.subTest(name):
                self.assert_problems(self.manifest(calls), *problems)

    def test_manifest_call_spellings(self):
        spellings = {
            '/render/stream': (
                'render().pdfStream()', 'renderAsync().pdfStream()', 'Render.PdfStreamAsync',
                'Render.PDFStream', 'render->pdfStream()', 'async_client.render.pdf_stream(input)',
                'Render::pdfStream', 'render.pdfStream(build(input.data), options)',
            ),
            '/render/file': (
                'render_to_file(client, input, path)', 'polipage.RenderToFile(ctx, input, path)',
                'async_render_to_file(client, input, path)',
            ),
        }
        for route, calls in spellings.items():
            for spelling in calls:
                with self.subTest(spelling):
                    self.assert_problems(self.manifest([
                        (spelling if row[2] == route else row[0], *row[1:]) for row in self.CALLS
                    ]))

    def test_manifest_without_a_filesystem(self):
        edge = self.CALLS[:3] + self.CALLS[4:]
        self.assert_problems(self.manifest(edge, '--no-file-helper'))
        self.assert_problems(
            self.manifest(self.CALLS, '--no-file-helper'),
            'manifest.json: not in the contract: renderToFile(client, input, path) '
            'POST /render/file',
        )

    def test_every_manifest_is_checked(self):
        broken = {'keyless.json': '{"calls": [{}]}', 'text.json': '{', 'list.json': '[]'}
        self.write(broken)
        self.manifest(self.CALLS[:-1])
        status, output = self.check('manifest', *broken, 'manifest.json', 'absent.json')
        self.assertEqual(status, 1, output)
        for name in (*broken, 'absent.json'):
            self.assertIn(f'{name}: cannot read the manifest', output)
        self.assertIn('manifest.json: missing: render.pdf GET /errors/not-found', output)

    def test_kits_of_the_repo(self):
        self.manifest(self.CALLS)
        self.assert_problems(self.check('manifest', 'manifest.json', POLI_GITHUB_URL='/none'))
        kits = ('app/mvc/poli-demo', 'app/webflux/poli-demo')
        for kit in kits:
            self.write({f'{kit}/{name}': content for name, content in self.KIT.items()})
            # The `source` of a copy's stamp is its own.
            self.write({f'{kit}/STAMP.json': '{}'})
        self.commit(self.root)
        # A build's copy is not the repo's.
        self.write({'target/poli-demo/demo.js': 'stale();'})
        manifest = str(self.root / 'manifest.json')
        self.assert_problems(self.check('manifest', manifest))
        self.write({'app/mvc/poli-demo/demo.js': 'width();', 'app/mvc/poli-demo/old.js': ''})
        (self.root / 'app/mvc/poli-demo/fonts/plex.woff2').unlink()
        changed = (f'app/mvc/poli-demo: demo.js, fonts/plex.woff2, old.js: not the demo-kit of '
                   f'{MIRROR} at {self.first}: copy that directory')
        # From the root, from the app, and from a hook, which names the repo in GIT_DIR.
        for run in ({}, {'directory': 'app/mvc'},
                    {'directory': 'app', 'GIT_DIR': str(self.root / '.git')}):
            with self.subTest(run):
                self.assert_problems(self.check('manifest', manifest, **run), changed)
        with self.subTest('no pin'):
            self.write({'api-contract.pin': ''})
            self.assert_problems(
                self.check('manifest', manifest), 'api-contract.pin: missing or empty',
            )

    def test_deprecated_options(self):
        contract = {
            **self.CONTRACT,
            'sdkMethods': [*self.CONTRACT['sdkMethods'], {'method': 'documents.thumbnails'}],
            'deprecated': {
                'documents.thumbnails.max_width': {
                    'removeIn': '1.0', 'use': 'documents.thumbnails.shortSide',
                },
                'NOT_FOUND': {'removeIn': '1.0'},
                'render.pdf': {'removeIn': '1.0', 'use': 'render.document'},
            },
        }
        self.release(self.SDK)
        self.write({'other/contract.json': json.dumps(contract)})
        passed = {
            'README.md': 'client.documents.thumbnails(id, max_width=300)',
            'examples/demo.ts': 'await client.documents.thumbnails(id(1), { maxWidth: 300 });',
            'examples/Demo.java': 'client\n  .documents()\n  .thumbnails(id,\n'
                                  '    Options.builder().maxWidth(300).build());',
            'demo/demo.cs': 'client.Documents.ThumbnailsAsync(id, new Options { MaxWidth = 3 });',
            'demo/demo.php': '$client->documents->thumbnails($id, new Options(maxWidth: 300));',
            'demo/array.php': "$client->documents->thumbnails($id, ['max_width' => 300]);",
            'demo/short.ts': 'client.documents.thumbnails(id, { format, maxWidth });',
        }
        self.write({
            **passed,
            # A value, a result's own field, another call's argument, a dependency.
            'examples/fine.ts': 'client.documents.thumbnails(id, { shortSide: min(maxWidth, 9) });',
            'examples/fine.go': 'client.Documents.Thumbnails(ctx, id, nil)\nPrint(t.MaxWidth)',
            'examples/fine.py': 'image.thumbnails(max_width=300)',
            'demo/node_modules/sdk/x.js': passed['examples/demo.ts'],
        })
        status, output = self.check('docs', contract='other/contract.json')
        self.assertEqual(status, 1, output)
        found = [line for line in output.splitlines() if 'deprecated' in line]
        self.assertEqual(sorted(found), sorted(
            f'{Path(name)}: passes the deprecated documents.thumbnails.max_width: '
            'use documents.thumbnails.shortSide' for name in passed
        ))

    def test_sdk_docs(self):
        self.release(self.SDK)
        self.assert_problems(self.check('docs'))
        (self.root / self.PAGES / 'reference/methods/render-pdf.mdx').unlink()
        (self.root / 'examples/render_pdf_stream.py').unlink()
        self.write({
            # render.pdfStream alone does not name render.pdf, nor PROJECT_NOT_FOUND NOT_FOUND.
            'README.md': 'render.pdfStream(input) auth.whoami()',
            self.PAGES + 'reference/errors.mdx': 'PROJECT_NOT_FOUND RATE_LIMIT_EXCEEDED',
        })
        self.assert_problems(
            self.check('docs'),
            self.PAGES + 'reference/methods/render-pdf.mdx: missing or empty (render.pdf)',
            'examples/: no example of render.pdfStream, or an empty one',
            'README.md: render.pdf is not named',
            'README.md: documents.verifyBytes is not named',
            'README.md: documents.verifyFile is not named',
            self.PAGES + 'reference/errors.mdx: NOT_FOUND is not listed',
        )

    def test_empty_pages_and_examples(self):
        page = self.PAGES + 'reference/methods/render-pdf.mdx'
        self.release({**self.SDK, page: '\n', 'examples/auth-whoami/main.go': ''})
        self.assert_problems(
            self.check('docs'),
            f'{page}: missing or empty (render.pdf)',
            'examples/: no example of auth.whoami, or an empty one',
        )

    def test_integration_docs(self):
        self.release(self.INTEGRATION)
        self.assert_problems(self.check('docs'))
        happy = self.ROUTES.split('GET /errors')[0]
        self.write({'README.md': happy, self.PAGES + 'reference/api.mdx': happy})
        documents = ('README.md', 'docs/src/content/docs')
        negative = [f'{name}: GET /errors/not-found is not documented' for name in documents]
        self.assert_problems(
            self.check('docs'),
            *negative,
            *(f'{name}: POST /render/file is not documented' for name in documents),
        )
        self.assert_problems(self.check('docs', '--no-file-helper'), *negative)
        self.write({
            # A longer route does not document a shorter one, nor another method the route.
            'README.md': 'GET /render/pdf/raw\nGET /render/stream\nPOST /me\n',
            self.PAGES + 'reference/api.mdx': 'GET /render/pdf?name=Ada\nGET /me\n',
        })
        self.assert_problems(
            self.check('docs', '--no-file-helper'),
            *negative,
            'README.md: GET /render/pdf is not documented',
            'README.md: GET /me is not documented',
            'docs/src/content/docs: GET /render/stream is not documented',
        )

    def test_path_params(self):
        self.write({
            'contract.json': json.dumps(self.PREVIEW),
            'api-contract.pin': f'{self.preview} v0.3.0-dev.1\n',
        })
        self.release(self.INTEGRATION)
        # `:id`, the Express and Rails spelling, is the contract's `{id}`.
        for spelling in ('{id}', ':id'):
            with self.subTest(spelling):
                route = f'GET /documents/{spelling}/preview\n{self.ROUTES}'
                self.write({'README.md': route, self.PAGES + 'reference/api.mdx': route})
                self.assert_problems(self.check('docs'))

    def test_integration_calls(self):
        self.release(self.INTEGRATION)
        right = {
            'GET /render/stream': (
                '`Render.PdfStreamAsync`', '`render().pdfStream()`', '`$client->render->pdfStream`',
                '`Render::pdf_stream(input)`', '(`client.render.pdf_stream(input)`)',
                '`render.pdf`, then `render.pdfStream`',
            ),
            'POST /render/file': (
                '`render_to_file`', '`polipage.RenderToFile(ctx, path)`',
                '`client.renderToFile` streams `render.pdfStream`',
            ),
            'GET /me': (
                'the key\'s identity', 'not the `render_to_file` helper', '[render](render.md)',
                '`render.html`', '`render.mdx`', '`render.kt`', '`render.jsx`',
            ),
            'GET /render/pdf': ('in `app/routes/render.py`', '[source](documents.controller.ts)'),
        }
        wrong = [
            ('GET', '/me', 'auth.whoami', '| `GET /me` | `Render.NoSuchMethodAsync` |'),
            ('GET', '/render/pdf', 'render.pdf', 'GET /render/pdf  Auth.WhoAmIAsync'),
            ('POST', '/render/file', 'renderToFile', 'POST /render/file `render.pdf`'),
        ]
        documents = ('README.md', self.PAGES + 'reference/api.mdx')
        for route, calls in right.items():
            for call in calls:
                with self.subTest(call):
                    text = f'{self.ROUTES}{route} {call}\n'
                    self.write(dict.fromkeys(documents, text))
                    self.assert_problems(self.check('docs'))
        for method, path, call, line in wrong:
            for document, name in zip(documents, ('README.md', 'docs/src/content/docs')):
                with self.subTest(line, document=document):
                    self.write({**dict.fromkeys(documents, self.ROUTES),
                                document: f'{self.ROUTES}{line}\n'})
                    self.assert_problems(
                        self.check('docs'),
                        f'{name}: {method} {path} is documented without {call}: {line}',
                    )

    def test_error_statuses(self):
        self.release(self.SDK)
        page = self.PAGES + 'reference/errors.mdx'
        row = '<tr id="error-not-found"><td><code>NOT_FOUND</code></td><td>{}</td></tr>'
        cases = {
            'the status of the code': (row.format('404: a removed route.'), []),
            'no status': (row.format('A removed route, after 1000 ms.'), []),
            'numbers that are no status': (
                '| RATE_LIMIT_EXCEEDED | Over 120 requests per 60 s |', [],
            ),
            'parts of a longer number': (row.format('1,500 ms, 2.200 s or 200,000 calls.'), []),
            'statuses in a list': (row.format('404, 410.'), []),
            'a status without a code': ('## 200', []),
            'a wrong status': (row.format('410: gone.'), ['410 is not the status of NOT_FOUND']),
            'two codes of one status': ('| 404 | NOT_FOUND, PROJECT_NOT_FOUND |', []),
            'a server error on a client one': (
                '| NOT_FOUND | 500 |', ['500 is not the status of NOT_FOUND'],
            ),
            'a success on an error': ('| NOT_FOUND | 200 |', ['200 is not the status of NOT_FOUND']),
            'the right status beside another number': (row.format('404, after 500 ms.'), []),
            'the second code\'s status': ('| NOT_FOUND, RATE_LIMIT_EXCEEDED | 429 |', []),
            'a status of neither code': (
                '| NOT_FOUND, RATE_LIMIT_EXCEEDED | 410 |',
                ['410 is not the status of NOT_FOUND, RATE_LIMIT_EXCEEDED'],
            ),
        }
        for name, (line, problems) in cases.items():
            with self.subTest(name):
                self.write({page: f'NOT_FOUND PROJECT_NOT_FOUND RATE_LIMIT_EXCEEDED\n{line}\n'})
                self.assert_problems(
                    self.check('docs'), *(f'{page}: {problem}' for problem in problems),
                )

    def test_contract_is_the_pinned_one(self):
        self.release(self.INTEGRATION)
        text = json.dumps(self.CONTRACT)
        other = [f'contract.json is not the contract.json of {MIRROR} at {self.first}']
        cases = {
            'the pinned bytes': (text, []),
            'the same JSON, other bytes': (text + '\n', other),
            'another contract': (json.dumps({**self.CONTRACT, 'localHelpers': []}), other),
        }
        for name, (contract, problems) in cases.items():
            with self.subTest(name):
                self.write({'other/contract.json': contract})
                status, output = self.check('docs', contract='other/contract.json')
                self.assertEqual(status, 1 if problems else 0, output)
                expected = [f'{self.root / "other"}{os.sep}{problem}' for problem in problems]
                self.assertEqual(output.splitlines(), expected, output)
        with self.subTest('a pin that is no commit'):
            self.write({'api-contract.pin': '--upload-pack=false v0.1.0\n'})
            status, output = self.check('docs')
            self.assertEqual(status, 1, output)
            self.assertIn('api-contract.pin: --upload-pack=false is not a 40-hex commit', output)

    def test_moved_pin_needs_a_changelog_entry(self):
        self.release(self.INTEGRATION)
        moved = f'{self.second} v0.2.0-dev.1\n'
        # Neither a pre-release nor a release of another branch is the last release.
        self.write({'api-contract.pin': moved})
        self.git('commit', '-q', '-a', '-m', 'moved')
        self.git('tag', 'v0.2.0-rc.1')
        self.git('checkout', '-q', '-b', 'other')
        self.git('commit', '-q', '--allow-empty', '-m', 'other')
        self.git('tag', 'v9.0.0')
        self.git('checkout', '-q', '-')
        no_entry = ('CHANGELOG.md: api-contract.pin moved since v0.1.0: '
                    'add an "Unreleased" entry naming 0.2')
        released = '## [0.1.0]\n\n- First, ahead of 0.2.\n'
        unreleased = '## [Unreleased]\n\n{}\n\n' + released
        empty = '## [Unreleased]\n\n' + released
        relabelled = f'{self.first} v0.1.0-dev.9\n'
        cases = {
            'no entry': (moved, empty, [no_entry]),
            'an entry naming the label': (
                moved, unreleased.format('- Realigned on v0.2.0-dev.1.'), [],
            ),
            'an entry naming the major.minor, wrapped': (
                moved, unreleased.format('* Realigned on the contract\n  of 0.2.'), [],
            ),
            'an entry naming the major.minor in a second paragraph': (
                moved, unreleased.format('- Realigned.\n\n  It is now 0.2.'), [],
            ),
            'an entry naming no version': (moved, unreleased.format('- Realigned.'), [no_entry]),
            'an entry naming other versions': (
                moved, unreleased.format('- Realigned on 0.20, 10.2 and 1.0.2.'), [no_entry],
            ),
            'the version outside an item': (
                moved, unreleased.format('Contract 0.2.\n\n- Realigned.'), [no_entry],
            ),
            'a version not tagged yet': (
                moved, '## [Unreleased]\n\n## [0.2.0]\n\n- Contract 0.2.\n\n' + released, [],
            ),
            'the released commit under another label': (relabelled, empty, []),
            'no pin': ('', empty, ['api-contract.pin: missing or empty']),
        }
        for name, (pin, changelog, problems) in cases.items():
            with self.subTest(name):
                self.write({'api-contract.pin': pin, 'CHANGELOG.md': changelog})
                self.assert_problems(self.check('docs'), *problems)

    def test_pin_added_since_the_last_release(self):
        pin = (self.root / 'api-contract.pin').read_text(encoding='utf-8')
        (self.root / 'api-contract.pin').unlink()
        self.release(self.INTEGRATION)
        self.write({'api-contract.pin': pin, 'CHANGELOG.md': '## [0.1.0]\n\n- First.\n'})
        self.assert_problems(
            self.check('docs'),
            'CHANGELOG.md: api-contract.pin moved since v0.1.0: add an "Unreleased" entry '
            'naming 0.1',
        )

    def test_pin_never_released(self):
        self.write({**self.INTEGRATION, 'CHANGELOG.md': '## [Unreleased]\n'})
        self.git('init', '-q')
        self.assert_problems(
            self.check('docs'),
            'CHANGELOG.md: api-contract.pin was never released: add an "Unreleased" entry '
            'naming 0.1',
        )

    def test_shallow_clone_is_refused(self):
        self.release(self.INTEGRATION)
        self.git('commit', '-q', '--allow-empty', '-m', 'next')
        self.git('clone', '-q', '--depth', '1', self.root.as_uri(), 'shallow')
        self.root, outer = self.root / 'shallow', self.root
        self.write({'contract.json': (outer / 'contract.json').read_text(encoding='utf-8')})
        status, output = self.check('docs')
        self.assertEqual(status, 1, output)
        self.assertIn('shallow clone', output)

    def test_docs_outside_a_repository(self):
        self.write(self.INTEGRATION)
        status, output = self.check('docs')
        self.assertEqual(status, 1, output)
        self.assertRegex(output, '^fatal: not a git repository')

    def test_pin_label(self):
        first, second = self.first, self.second
        cases = {
            'an annotated tag of the commit': (f'{first} v0.1.0\n', []),
            'a lightweight tag of the commit': (f'{first} v0.1.0-dev.9\n', []),
            'a label that is no tag': (
                f'{first} v0.99.0\n', [f'api-contract.pin: v0.99.0 is not a tag of {MIRROR}'],
            ),
            'a tag of another commit': (
                f'{first} v0.2.0-dev.1\n',
                [f'api-contract.pin: v0.2.0-dev.1 tags {second}, not {first}'],
            ),
            'no label': (first, ['api-contract.pin: expected "<commit> <tag>"']),
            'no pin': ('', ['api-contract.pin: missing or empty']),
        }
        for name, (pin, problems) in cases.items():
            with self.subTest(name):
                self.write({'api-contract.pin': pin})
                # No contract: `pins` reads none.
                self.assert_problems(self.check('pins', contract=None), *problems)

    def test_docs_checks_the_label(self):
        self.release(self.INTEGRATION)
        self.write({'api-contract.pin': f'{self.first} v0.99.0\n'})
        self.assert_problems(
            self.check('docs'), f'api-contract.pin: v0.99.0 is not a tag of {MIRROR}',
        )

    def test_sdk_pin(self):
        sdk = self.remotes / 'poli-page/sdk-test'
        commits = {}
        for name, contract in (('same', self.first), ('other', self.second), ('none', None)):
            pin = sdk / 'api-contract.pin'
            sdk.mkdir(parents=True, exist_ok=True)
            if contract:
                pin.write_text(f'{contract} v0.1.0\n', encoding='utf-8')
            else:
                pin.unlink()
            commits[name] = self.commit(sdk)
        repo = 'poli-page/sdk-test'
        no_commit = f'sdk.pin: expected a 40-hex commit of {repo}'
        cases = {
            'the same contract': (commits['same'], []),
            'another contract': (commits['other'], [
                f'sdk.pin: {repo} at {commits["other"]} tests contract {self.second}, '
                f'api-contract.pin names {self.first}',
            ]),
            'an SDK without a pin': (
                commits['none'], [f'sdk.pin: {repo} has no api-contract.pin at {commits["none"]}'],
            ),
            'an empty SDK pin': ('', [no_commit]),
            'not a commit': ('--upload-pack=false', [no_commit]),
        }
        with self.subTest('a release, without sdk.pin'):
            self.assert_problems(self.check('pins', '--sdk', repo))
        for name, (commit, problems) in cases.items():
            with self.subTest(name):
                self.write({'sdk.pin': commit})
                self.assert_problems(self.check('pins', '--sdk', repo), *problems)
        with self.subTest('a false label too'):
            self.write({'api-contract.pin': f'{self.first} v0.99.0\n', 'sdk.pin': commits['same']})
            self.assert_problems(
                self.check('pins', '--sdk', repo),
                f'api-contract.pin: v0.99.0 is not a tag of {MIRROR}',
            )
        with self.subTest('no pin of our own'):
            self.write({'api-contract.pin': ''})
            self.assert_problems(
                self.check('pins', '--sdk', repo), 'api-contract.pin: missing or empty',
            )

    def test_a_failed_read_is_retried(self):
        # A `git` whose first call fails, as a dropped connection does.
        self.write({'bin/git': '#!/bin/sh\n'
                    f'[ -e "{self.root}/failed" ] && exec "{shutil.which("git")}" "$@"\n'
                    f': > "{self.root}/failed"\n'
                    'echo "fatal: the connection dropped" >&2\nexit 128\n'})
        (self.root / 'bin/git').chmod(0o755)
        path = f'{self.root / "bin"}{os.pathsep}{os.environ["PATH"]}'
        self.assert_problems(self.check('pins', PATH=path))
        self.assertTrue((self.root / 'failed').exists())

    def test_an_unreachable_remote_is_an_error(self):
        self.release(self.INTEGRATION)
        self.write({'README.md': 'GET /render/pdf\nGET /render/stream\n'})
        status, output = self.check('docs', POLI_GITHUB_URL=str(self.root / 'absent'))
        self.assertEqual(status, 1, output)
        self.assertIn('README.md: GET /me is not documented', output)
        self.assertIn('does not appear to be a git repository', output)

    def test_contract_is_required(self):
        status, output = self.check('docs', contract=None)
        self.assertEqual(status, 2, output)
        self.assertIn('POLI_CONTRACT must name contract.json', output)

    def test_unknown_contract_format(self):
        newer = FORMAT_VERSION + 1
        self.write({'contract.json': json.dumps({**self.CONTRACT, 'formatVersion': newer})})
        status, output = self.manifest(self.CALLS)
        self.assertEqual(status, 1, output)
        self.assertIn(f'formatVersion {newer}', output)


if __name__ == '__main__':
    if sys.argv[1:] == ['--self-test']:
        unittest.main(argv=sys.argv[:1])
    main()
