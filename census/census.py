#!/usr/bin/env python3
"""Compares an SDK's public methods, params and error codes with the contract, both ways.

Run from the SDK repo root, with POLI_CONTRACT naming contract.json:

    pip install -r <the directory of this script>/requirements.txt
    census.py [surface.map]
    census.py --self-test

Exits 0 when all is well, 1 with one problem per line, 2 on a usage error or a missing grammar.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The contract format this script reads; it is published beside that contract.json.
FORMAT_VERSION = 4

try:
    import tree_sitter_python
    import tree_sitter_typescript
    from tree_sitter import Language, Parser
except ImportError as error:
    print(f'census.py: {error}; run: pip install -r {HERE / "requirements.txt"}', file=sys.stderr)
    sys.exit(2)

# The `sdk` of a surface.map: the query of its language and the grammar that reads it.
SDKS = {
    'node': ('typescript', tree_sitter_typescript.language_typescript),
    'python': ('python', tree_sitter_python.language),
}
SKIPPED_PARAMS = {'comment', 'keyword_separator', 'positional_separator'}
# Bases of the standard library: they hold no member of an SDK.
STANDARD_BASES = {'ABC', 'Generic', 'Protocol', 'TypedDict', 'object'}


def fold(name, sdk):
    """One spelling of a name across languages: `pdf_stream`, `pdfStream`, `async_pdf_stream`."""
    folded = re.sub(r'[^a-z0-9]', '', name.removeprefix('async_').lower())
    return folded.removesuffix('async') if sdk == 'csharp' else folded


def parameters(node):
    """(name, annotation) of each parameter but the receiver, in either grammar.

    `node` is a parameter list, or the lone `identifier` of an arrow written `x => …`.
    """
    for child in [node] if node.type == 'identifier' else node.named_children:
        if child.type in SKIPPED_PARAMS:
            continue
        name = child.child_by_field_name('pattern') or child.child_by_field_name('name')
        if name is None:
            name = child if child.type == 'identifier' else child.named_children[0]
        annotation = child.child_by_field_name('type')
        text = name.text.decode()
        if text not in ('self', 'cls', 'this'):
            yield text, annotation.text.decode() if annotation else ''


def literals(node):
    if node.type == 'string':
        yield node.text.decode()[1:-1]
    for child in node.named_children:
        yield from literals(child)


class Source:
    """What the query of the language captures in the SDK's files."""

    def __init__(self, sdk, paths):
        query_name, grammar = SDKS[sdk]
        language = Language(grammar())
        query = language.query((HERE / 'queries' / f'{query_name}.scm').read_text(encoding='utf-8'))
        self.declared = Counter()
        self.methods = defaultdict(lambda: defaultdict(list))  # type: {method: its parameters}
        self.fields = defaultdict(set)
        self.bases = defaultdict(set)
        self.codes = defaultdict(set)  # (file, type alias, or '' for a module): the codes
        self.symbols = set()  # (file, exported name)
        self.problems = []
        for path in sorted(paths):
            if not Path(path).is_file():
                self.problems.append(f'surface.map: no file {path}')
                continue
            root = Parser(language).parse(Path(path).read_bytes()).root_node
            # Error recovery drops what it cannot read, an extra method among it.
            if root.has_error:
                self.problems.append(f'{path}: syntax the census cannot parse')
            for _, captures in query.matches(root):
                self.add(path, {name: nodes[0] for name, nodes in captures.items()})

    def add(self, path, nodes):
        text = {name: node.text.decode() for name, node in nodes.items()}
        if 'declared' in text:
            self.declared[text['declared']] += 1
        elif 'method' in text:
            name = text['method']
            member = nodes['method'].parent
            # An arrow given to a field typed as a function repeats the type's params, bare.
            annotation = member.child_by_field_name('type')
            if nodes['params'].parent.type == 'arrow_function' and annotation:
                if any(child.type == 'function_type' for child in annotation.named_children):
                    return
            private = any(
                child.type == 'accessibility_modifier' and child.text != b'public'
                for child in member.children
            )
            if not (private or name.startswith('_') or name == 'constructor'):
                self.methods[text['owner']][name] += parameters(nodes['params'])
        elif 'field' in text:
            self.fields[text['owner']].add(text['field'])
        elif 'base' in text:
            # `models.Base[T]` is declared as `Base`.
            base = re.split(r'[<\[(]', text['base'])[0].split('.')[-1].strip()
            self.bases[text['owner']].add(base)
        elif 'union' in text:
            self.codes[path, text['alias']].update(literals(nodes['union']))
        elif 'code' in text:
            if text['code'].isupper():
                self.codes[path, ''].add(text['value'])
        else:
            self.symbols.add((path, text['symbol']))

    def lineage(self, name):
        """A type and its bases, the nearest first."""
        names = [name]
        for each in names:  # Grows while it is read.
            if self.declared[each] > 1:
                self.problems.append(f'{each}: declared twice, the census would merge the two')
            bases = self.bases.get(each, set())
            # What an unread base holds would pass unseen. A base of the type's own name is another.
            self.problems += [
                f'{each}: base {base} is not declared in the surface.map files'
                for base in sorted(bases - STANDARD_BASES)
                if base == each or not self.declared[base]
            ]
            names += sorted(bases - set(names))
        return names

    def methods_of(self, name):
        methods = {}
        for each in reversed(self.lineage(name)):
            methods.update(self.methods.get(each, {}))
        return methods

    def fields_of(self, name):
        return sorted(set().union(*(self.fields.get(each, ()) for each in self.lineage(name))))


def taken_params(signature, surface, source):
    """The contract params a signature takes, by folded name: an options type gives its fields."""
    taken = {}
    for name, annotation in signature:
        words = re.findall(r'[A-Za-z_]\w*', re.sub(r'\w+\.', '', annotation))
        types = set(words) - {'None', 'Optional', 'null', 'undefined'}
        type_name = types.pop() if len(types) == 1 else ''
        mapped = surface.get('params', {}).get(type_name)
        names = [mapped] if mapped else source.fields_of(type_name) or [name]
        taken.update((fold(each, surface['sdk']), each) for each in names)
    return taken


def param_problems(contract, surface, method, taken):
    sdk = surface['sdk']
    required = [param['name'] for param in method['params']]
    if method['method'].startswith('render.'):
        required.append('idempotencyKey')
    if sdk in contract['policy']['cancellationSdks']:
        required.append('signal')
    # Only a render method takes idempotencyKey: it is required there, extra elsewhere.
    optional = [name for name in surface.get('localParams', []) if name != 'idempotencyKey']
    allowed = {fold(name, sdk) for name in required + optional}
    return [f'missing param {name}' for name in required if fold(name, sdk) not in taken] + [
        f'extra param {name}' for key, name in taken.items() if key not in allowed
    ]


def method_problems(contract, surface, source):
    sdk = surface['sdk']
    routes = {method['method']: method for method in contract['sdkMethods']}
    helpers = contract['localHelpers']
    members = surface.get('members', {})
    problems = [
        f'surface.map: localParams: {name} is not a local param of the contract'
        for name in surface.get('localParams', []) if name not in contract['localParams']
    ]
    for method, entry in members.items():
        path, _, symbol = entry.partition(':')
        if method not in helpers:
            problems.append(f'surface.map: members: {method} is not a local helper of the contract')
        elif (path, symbol) not in source.symbols:
            problems.append(f'surface.map: members: {method}: {entry} does not exist')
    problems += [
        f'surface.map: types: no type for {namespace}'
        for namespace in dict.fromkeys(name.split('.')[0] for name in [*routes, *helpers])
        if not surface['types'].get(namespace)
    ]

    def of_namespace(names, namespace):
        return {
            fold(name.split('.')[1], sdk): name
            for name in names if name.startswith(f'{namespace}.')
        }

    for namespace, type_names in surface['types'].items():
        expected = of_namespace([*routes, *helpers], namespace)
        listed = of_namespace(members, namespace)
        # Each type on its own: a sync class never makes up for its async one.
        for type_name in type_names:
            methods = source.methods_of(type_name)
            if not methods:
                problems.append(f'{type_name}: no method found in the surface.map files')
                continue
            actual = {fold(name, sdk) for name in methods}
            problems += [
                f'{type_name}: missing method {name}'
                for key, name in expected.items() if key not in actual and key not in listed
            ]
            # Every spelling: `pdf` and `async_pdf` share a name, not a signature.
            for name in methods:
                key = fold(name, sdk)
                if key not in expected:
                    problems.append(f'{type_name}: extra method {namespace}.{name}')
                elif expected[key] in routes:
                    taken = taken_params(methods[name], surface, source)
                    problems += [
                        f'{type_name}: {expected[key]}: {problem}'
                        for problem in param_problems(
                            contract, surface, routes[expected[key]], taken)
                    ]
    return problems


def code_problems(contract, surface, source):
    problems, found = [], set()
    for entry in surface['codes']:
        path, _, alias = entry.partition(':')
        codes = source.codes.get((path, alias))
        if codes:
            found |= codes
        else:
            problems.append(f'codes: no code found in {entry}')
    policy = contract['policy']
    sdk_codes = set(policy['sdkErrors'])
    if surface['sdk'] not in policy['cancellationSdks']:
        sdk_codes.discard('aborted')  # Only the SDKs with cancellation raise it.
    expected = {*policy['apiCodes'], *sdk_codes, *contract['reservedCodes']}
    problems += [f'codes: missing {code}' for code in sorted(expected - found)]
    return problems + [f'codes: extra {code}' for code in sorted(found - expected)]


def census(contract, surface):
    named = [*surface['codes'], *surface.get('members', {}).values()]
    source = Source(surface['sdk'], {*surface['files'], *(e.partition(':')[0] for e in named)})
    problems = method_problems(contract, surface, source)
    problems += code_problems(contract, surface, source)
    if contract['deprecated']:
        problems.append('contract: deprecated is not empty: the census cannot check it yet')
    return list(dict.fromkeys(source.problems + problems))


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('surface', nargs='?', default='surface.map')
    args = parser.parse_args()

    def read_json(file):
        try:
            return json.loads(Path(file).read_text(encoding='utf-8'))
        except (OSError, ValueError) as error:
            parser.error(f'{file}: {error}')

    path = os.environ.get('POLI_CONTRACT')
    if not path:
        parser.error('POLI_CONTRACT must name contract.json')
    contract = read_json(path)
    if contract['formatVersion'] != FORMAT_VERSION:
        sys.exit(f"{path}: unknown formatVersion {contract['formatVersion']}, "
                 f'this script reads {FORMAT_VERSION}')
    surface = read_json(args.surface)
    absent = {'sdk', 'files', 'types', 'codes'} - set(surface)
    if absent or surface['sdk'] not in SDKS:
        parser.error(f'{args.surface}: needs files, types, codes and sdk ({" or ".join(SDKS)})')

    problems = census(contract, surface)
    for problem in problems:
        print(problem)
    sys.exit(1 if problems else 0)


class SelfTest(unittest.TestCase):
    """`--self-test`: the census on the SDKs of canary/, as they are and with one thing changed."""

    # Each canary is a conforming SDK but for these: every line holding one says "fake".
    PLANTED = {
        'typescript': [
            'RenderNamespace: extra method render.fakeMethod',
            'RenderNamespace: render.pdf: extra param fakeField',
            'RenderNamespace: render.pdfStream: extra param fakeField',
            'codes: extra FAKE_CODE',
        ],
        'python': [
            'RenderSync: extra method render.fake_method',
            'RenderSync: render.pdf: extra param fake_field',
            'RenderSync: render.pdfStream: extra param fake_field',
            'RenderAsync: extra method render.fake_method',
            'RenderAsync: render.pdf: extra param fake_field',
            'RenderAsync: render.pdfStream: extra param fake_field',
            'codes: extra FAKE_CODE',
        ],
    }

    def check(self, canary, edits=(), surface=None, contract=None, planted=False, env=()):
        """Runs the census on a copy of a canary; `edits` are (file, old, new) replacements."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(HERE / 'canary' / canary, root, dirs_exist_ok=True)
            shutil.copy(HERE / 'canary/contract.json', root)
            if not planted:
                for file in (path for path in root.rglob('*') if path.is_file()):
                    lines = file.read_text(encoding='utf-8').splitlines(keepends=True)
                    kept = [line for line in lines if 'fake' not in line.lower()]
                    file.write_text(''.join(kept), encoding='utf-8')
            for file, old, new in edits:
                text = (root / file).read_text(encoding='utf-8')
                self.assertIn(old, text)
                (root / file).write_text(text.replace(old, new), encoding='utf-8')
            for name, changes in (('surface.map', surface), ('contract.json', contract)):
                if changes:
                    merged = {**json.loads((root / name).read_text(encoding='utf-8')), **changes}
                    (root / name).write_text(json.dumps(merged), encoding='utf-8')
            run = subprocess.run(
                [sys.executable, os.path.abspath(__file__)],
                cwd=root,
                env={**os.environ, 'POLI_CONTRACT': str(root / 'contract.json'), **dict(env)},
                capture_output=True, text=True,
            )
        return run.returncode, run.stdout, run.stderr

    def assert_problems(self, result, *problems):
        status, output, errors = result
        self.assertEqual(sorted(output.splitlines()), sorted(problems), errors)
        self.assertEqual(status, 1 if problems else 0, errors)

    def test_canaries_are_caught(self):
        for canary, problems in self.PLANTED.items():
            with self.subTest(canary):
                self.assert_problems(self.check(canary, planted=True), *problems)

    def test_conforming_sdks_pass(self):
        for canary in self.PLANTED:
            with self.subTest(canary):
                self.assert_problems(self.check(canary))

    def test_typescript(self):
        types = {'render': ['RenderNamespace'], 'documents': ['DocumentsNamespace']}
        members = {
            f'documents.{name}': f'src/node.ts:{name}' for name in ('verifyBytes', 'verifyFile')}
        cases = {
            'a missing method': (
                {'edits': [('src/types.ts', '\tpdfStream(input: RenderInput): unknown;\n', '')]},
                ['RenderNamespace: missing method render.pdfStream'],
            ),
            'extra methods written as properties': (
                {'edits': [
                    (
                        'src/types.ts', 'interface RenderNamespace {',
                        'interface RenderNamespace {\n\tbatch: (id: string) => unknown;',
                    ),
                    ('src/types.ts', "\t#key = '';\n", "\t#key = '';\n\tlist = () => null;\n"),
                ]},
                [
                    'RenderNamespace: extra method render.batch',
                    'AuthNamespace: extra method auth.list',
                ],
            ),
            'a missing param and a missing signal': (
                {'edits': [
                    ('src/types.ts', '\ttemplate: string;\n', ''),
                    ('src/types.ts', '\tsignal?: Signal;\n', ''),
                ]},
                [
                    f'RenderNamespace: render.{method}: missing param {param}'
                    for method in ('pdf', 'pdfStream') for param in ('template', 'signal')
                ],
            ),
            'an idempotency key on a method that renders nothing': (
                {'edits': [(
                    'src/types.ts', 'interface DocumentsRequestOptions {',
                    'interface DocumentsRequestOptions {\n\tidempotencyKey?: string;',
                )]},
                ['DocumentsNamespace: documents.thumbnails: extra param idempotencyKey'],
            ),
            'a missing code': (
                {'edits': [('src/error.ts', "\t| 'NOT_FOUND'\n", '')]},
                ['codes: missing NOT_FOUND'],
            ),
            'a type without a code': (
                {'surface': {'codes': ['src/error.ts:ErrorCode', 'src/error.ts:Nothing']}},
                ['codes: no code found in src/error.ts:Nothing'],
            ),
            'a type without a method': (
                {'surface': {'types': {**types, 'auth': ['Nothing']}}},
                ['Nothing: no method found in the surface.map files'],
            ),
            'a namespace without a type': (
                {'surface': {'types': types}},
                ['surface.map: types: no type for auth'],
            ),
            'an input type declared twice': (
                {'edits': [(
                    'src/node.ts', 'export async', 'interface RenderInput {}\nexport async',
                )]},
                ['RenderInput: declared twice, the census would merge the two'],
            ),
            'a hand-listed member that is gone': (
                {'edits': [('src/node.ts', 'verifyFile', 'checkFile')]},
                [
                    'surface.map: members: documents.verifyFile: src/node.ts:verifyFile '
                    'does not exist',
                ],
            ),
            'a hand-listed member that is no local helper': (
                {'surface': {'members': {**members, 'render.pdf': 'src/node.ts:verifyFile'}}},
                ['surface.map: members: render.pdf is not a local helper of the contract'],
            ),
            'an unknown local param': (
                {'surface': {'localParams': ['signal', 'retries']}},
                ['surface.map: localParams: retries is not a local param of the contract'],
            ),
            'a file that is gone': (
                {'surface': {'files': ['src/types.ts', 'src/gone.ts']}},
                ['surface.map: no file src/gone.ts'],
            ),
            'a file that does not parse': (
                {'edits': [('src/node.ts', 'export async', ')\nexport async')]},
                ['src/node.ts: syntax the census cannot parse'],
            ),
            'a deprecation': (
                {'contract': {'deprecated': {'render.pdf': {'removeIn': '9.0'}}}},
                ['contract: deprecated is not empty: the census cannot check it yet'],
            ),
        }
        for name, (change, problems) in cases.items():
            with self.subTest(name):
                self.assert_problems(self.check('typescript', **change), *problems)

    def test_python(self):
        renders = [(sdk_type, method) for sdk_type in ('RenderSync', 'RenderAsync')
                   for method in ('pdf', 'pdfStream')]
        cases = {
            'a method the async class lost': (
                {'edits': [(
                    'canary/client.py',
                    '    def pdf_stream(self, input: "RenderInput") -> object: ...\n\n\nclass Doc',
                    '\n\nclass Doc',
                )]},
                ['RenderAsync: missing method render.pdfStream'],
            ),
            'a missing field': (
                {'edits': [(
                    'canary/models.py', '    idempotency_key: NotRequired[str]\n', '',
                )]},
                [
                    f'{sdk_type}: render.{method}: missing param idempotencyKey'
                    for sdk_type, method in renders
                ],
            ),
            'no timeout': (
                {'edits': [('canary/models.py', '    timeout: NotRequired[float]\n', '')]},
                [],
            ),
            'an options type without its param mapping': (
                {'surface': {'params': {}}},
                [
                    f'{sdk_type}: documents.thumbnails: {problem}'
                    for sdk_type in ('DocumentsSync', 'DocumentsAsync')
                    for problem in ('missing param thumbnails', 'extra param width')
                ],
            ),
            'a missing code': (
                {'edits': [('canary/error_codes.py', 'NOT_FOUND = "NOT_FOUND"\n', '')]},
                ['codes: missing NOT_FOUND'],
            ),
        }
        for name, (change, problems) in cases.items():
            with self.subTest(name):
                self.assert_problems(self.check('python', **change), *problems)

    def test_fold(self):
        for name, sdk in (
            ('pdf_stream', 'python'), ('async_pdf_stream', 'python'),
            ('pdfStream', 'node'), ('PdfStreamAsync', 'csharp'),
        ):
            with self.subTest(name):
                self.assertEqual(fold(name, sdk), 'pdfstream')
        self.assertEqual(fold('pdfStreamAsync', 'node'), 'pdfstreamasync')

    def test_usage_errors(self):
        needs = 'sdk (node or python)'
        newer = FORMAT_VERSION + 1
        for name, change, status, message in (
            ('an unknown sdk', {'surface': {'sdk': 'cobol'}}, 2, needs),
            ('a key left out', {'edits': [('surface.map', '"codes"', '"code"')]}, 2, needs),
            ('a broken map', {'edits': [('surface.map', '{', '')]}, 2, 'surface.map: '),
            ('no contract', {'env': {'POLI_CONTRACT': ''}}, 2, 'POLI_CONTRACT must name'),
            ('another format', {'contract': {'formatVersion': newer}}, 1, f'formatVersion {newer}'),
        ):
            with self.subTest(name):
                code, output, errors = self.check('typescript', **change)
                self.assertEqual((code, output), (status, ''), errors)
                self.assertIn(message, errors)


if __name__ == '__main__':
    if sys.argv[1:] == ['--self-test']:
        unittest.main(argv=sys.argv[:1])
    main()
