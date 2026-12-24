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
    import tree_sitter_c_sharp
    import tree_sitter_go
    import tree_sitter_java
    import tree_sitter_php
    import tree_sitter_python
    import tree_sitter_ruby
    import tree_sitter_rust
    import tree_sitter_typescript
    from tree_sitter import Language, Parser
except ImportError as error:
    print(f'census.py: {error}; run: pip install -r {HERE / "requirements.txt"}', file=sys.stderr)
    sys.exit(2)

# The `sdk` of a surface.map: the query of its language and the grammar that reads it.
SDKS = {
    'node': ('typescript', tree_sitter_typescript.language_typescript),
    'python': ('python', tree_sitter_python.language),
    'go': ('go', tree_sitter_go.language),
    'java': ('java', tree_sitter_java.language),
    'csharp': ('csharp', tree_sitter_c_sharp.language),
    'php': ('php', tree_sitter_php.language_php),
    'ruby': ('ruby', tree_sitter_ruby.language),
    'rust': ('rust', tree_sitter_rust.language),
}
# Per SDK, the methods a namespace type may have besides the contract's: neither extra when there
# nor missing when not. Java's `downloadPdf` cannot be on its descriptor, a record with no client.
ALLOWED_METHODS = {'java': {'documents.downloadPdf'}}
# What a parameter list holds that the caller does not pass as a param.
SKIPPED_PARAMS = {
    'comment', 'keyword_separator', 'positional_separator', 'self_parameter', 'block_parameter',
    'attribute_item',
}
# Words of an annotation that wrap the type, and name none.
TYPE_WRAPPERS = {'None', 'Optional', 'null', 'undefined', 'Option', 'mut'}
# The nodes that hold `public`, `private`, `static`... in one grammar or another.
MODIFIERS = {
    'accessibility_modifier', 'visibility_modifier', 'static_modifier', 'modifier', 'modifiers',
}
HIDING = {b'private', b'protected', b'internal'}
RUBY_VISIBILITIES = {b'private', b'protected', b'public'}
# Where a method's name is a constructor's; elsewhere such a method is an ordinary one.
CONSTRUCTORS = {'node': 'constructor', 'ruby': 'initialize'}
# Bases of the standard library: they hold no member of an SDK.
STANDARD_BASES = {'ABC', 'Generic', 'Protocol', 'TypedDict', 'object'}


def fold(name, sdk):
    """One spelling of a name across languages: `pdf_stream`, `pdfStream`, `async_pdf_stream`."""
    folded = re.sub(r'[^a-z0-9]', '', name.removeprefix('async_').lower())
    return folded.removesuffix('async') if sdk == 'csharp' else folded


def short_name(text):
    """`*models.Base[T]` is declared as `Base`."""
    return re.split(r'\.|::|\\', re.split(r'[<\[(]', text)[0])[-1].strip(' *')


def parameters(node):
    """(name, annotation) of each parameter but the receiver, in any grammar.

    `node` is a parameter list, or the lone `identifier` of an arrow written `x => …`.
    """
    children = [node] if node.type == 'identifier' else node.named_children
    # C# writes a `params` array straight in the list, with no `parameter` node of its own.
    if node.child_by_field_name('name'):
        children = [child for child in children if child.type == 'parameter'] + [node]
    for child in children:
        if child.type in SKIPPED_PARAMS:
            continue
        annotation = child.child_by_field_name('type')
        # Go declares several names at once: `a, b string`.
        names = child.children_by_field_name('pattern') or child.children_by_field_name('name')
        if child.type == 'spread_parameter':  # Java's `T... name` has no field at all.
            annotation, declarator = child.named_children[-2:]
            names = [declarator.child_by_field_name('name')]
        elif not names:  # A bare `*` or `**` of Ruby names nothing.
            names = [child] if child.type == 'identifier' else child.named_children[:1]
        for name in names:
            text = name.text.decode().lstrip('$')
            if text not in ('self', 'cls', 'this'):
                yield text, annotation.text.decode() if annotation else ''


def modifiers(node):
    words = set()
    for child in node.children:
        if child.type == 'modifiers':  # Java's holds its annotations too: they are named nodes.
            words.update(word.type.encode() for word in child.children if not word.is_named)
        elif child.type in MODIFIERS:
            words.update(child.text.split())
    return words


def ruby_names(node):
    """The names a call lists, `:a`, `"a"`, `%i[a]` or `[:a]`, not those in a method's body."""
    if node.type in ('simple_symbol', 'string_content'):
        yield node.text.lstrip(b':')
    elif node.type not in ('method', 'singleton_method'):
        children = node.named_children
        # `private alias_method :new, :old` lists the new name alone.
        if (call := node.child_by_field_name('method')) and call.text == b'alias_method':
            children = node.child_by_field_name('arguments').named_children[:1]
        for child in children:
            yield from ruby_names(child)


def ruby_hidden(method):
    """Ruby has no visibility syntax: `private` is a call made while the class body runs."""
    name = method.child_by_field_name('name').text
    statement = method.parent.parent if method.parent.type == 'argument_list' else method
    if method.type == 'singleton_method':  # No section hides `def self.x`.
        return any(
            call.text == b'private_class_method' and (each == statement or name in ruby_names(each))
            for each in statement.parent.named_children
            if (call := each.child_by_field_name('method'))
        )
    section = visibility = b'public'
    for each in statement.parent.named_children:
        call = each.child_by_field_name('method')  # None but in a call.
        word = call.text if call else each.text
        if each == statement:  # `private def x`, or else what the section says.
            visibility = word if word in RUBY_VISIBILITIES else section
        elif word in RUBY_VISIBILITIES:
            if not each.child_by_field_name('arguments'):  # A bare `private` opens a section.
                section = word
            elif name in ruby_names(each):
                visibility = word
    return visibility != b'public'


def literals(node):
    if node.type == 'string':
        yield node.text.decode()[1:-1]
    for child in node.named_children:
        yield from literals(child)


class Source:
    """What the query of the language captures in the SDK's files."""

    def __init__(self, sdk, paths):
        self.sdk = sdk
        query_name, grammar = SDKS[sdk]
        language = Language(grammar())
        query = language.query((HERE / 'queries' / f'{query_name}.scm').read_text(encoding='utf-8'))
        self.declared = Counter()
        self.methods = defaultdict(lambda: defaultdict(list))  # type: {method: its parameters}
        self.fields = defaultdict(set)
        self.bases = defaultdict(set)
        self.aliases = defaultdict(set)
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
        owner = short_name(text.get('owner', ''))
        # The declaration of a field or a constant, where its modifiers can rule it out.
        words = modifiers(nodes['member']) if 'member' in nodes else set()
        if 'declared' in text:
            self.declared[short_name(text['declared'])] += 1
        elif 'method' in text:
            self.add_method(owner, nodes['method'], nodes.get('params'))
        elif 'field' in text:
            if not words & {b'static', b'const'}:
                self.fields[owner].add(text['field'])
        elif 'base' in text:
            self.bases[owner].add(short_name(text['base']))
        elif 'renamed' in text:
            name = text['renamed'].strip(':"\'')
            if not name.startswith('_'):
                self.aliases[owner].add(name)
        elif 'union' in text:
            self.codes[path, text['alias']].update(literals(nodes['union']))
        elif 'code' in text:
            if not words & HIDING:
                # C#'s `@"..."` has no content node to capture.
                self.codes[path, ''].add(text['value'].strip('@"'))
        elif not (self.sdk == 'ruby' and ruby_hidden(nodes['symbol'].parent)):
            self.symbols.add((path, text['symbol']))

    def add_method(self, owner, node, params):
        name = node.text.decode()
        member = node.parent
        # An arrow given to a field typed as a function repeats the type's params, bare.
        annotation = member.child_by_field_name('type')
        if params and params.parent.type == 'arrow_function' and annotation:
            if any(child.type == 'function_type' for child in annotation.named_children):
                return
        hidden = modifiers(member) & HIDING or (self.sdk == 'ruby' and ruby_hidden(member))
        if not (hidden or name.startswith('_') or name == CONSTRUCTORS.get(self.sdk)):
            self.methods[owner][name] += parameters(params) if params else ()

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
            self.problems += [
                f'{each}: alias {name}: the census cannot check it'
                for name in sorted(self.aliases.get(each, ()))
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
        # Without its namespaces, and in Rust its lifetimes (`'a`).
        lifetime = r"'\w+|" if surface['sdk'] == 'rust' else ''
        bare = re.sub(lifetime + r'\w+(?:\.|::|\\)', '', annotation)
        types = set(re.findall(r'[A-Za-z_]\w*', bare)) - TYPE_WRAPPERS
        type_name = types.pop() if len(types) == 1 else ''
        # A param with no annotation is mapped by its own name: Ruby's `**options`.
        mapped = surface.get('params', {}).get(type_name or name)
        names = [mapped] if mapped else source.fields_of(type_name) or [name]
        taken.update((fold(each, surface['sdk']), each) for each in names)
    return taken


def param_problems(contract, surface, method, taken):
    sdk = surface['sdk']
    required = [param['name'] for param in method['params']]
    if method['method'].startswith('render.'):
        required.append('idempotencyKey')
    # Java cancels by interrupting the thread or cancelling the future: no param carries it.
    if sdk != 'java' and sdk in contract['policy']['cancellationSdks']:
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
            # `file:Type` is read from that file only: Rust has a `Render` and a `blocking::Render`.
            path, _, name = type_name.rpartition(':')
            scope = Source(sdk, [path]) if path else source
            methods = scope.methods_of(name)
            problems += scope.problems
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
                    if f'{namespace}.{name}' not in ALLOWED_METHODS.get(sdk, ()):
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
        parser.error(f'{args.surface}: needs files, types, codes and sdk (one of {", ".join(SDKS)})')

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
        'go': [
            'Render: extra method render.FakeMethod',
            'Render: render.pdf: extra param FakeField',
            'Render: render.pdfStream: extra param FakeField',
            'codes: extra FAKE_CODE',
        ],
        'java': [
            'Render: extra method render.fakeMethod',
            'Render: render.pdf: extra param fakeField',
            'Render: render.pdfStream: extra param fakeField',
            'RenderAsync: render.pdf: extra param fakeField',
            'RenderAsync: render.pdfStream: extra param fakeField',
            'codes: extra FAKE_CODE',
        ],
        'csharp': [
            'Render: extra method render.FakeMethod',
            'Render: render.pdf: extra param FakeField',
            'Render: render.pdfStream: extra param FakeField',
            'codes: extra FAKE_CODE',
        ],
        'php': [
            'Render: extra method render.fakeMethod',
            'Render: render.pdf: extra param fakeField',
            'Render: render.pdfStream: extra param fakeField',
            'codes: extra FAKE_CODE',
        ],
        'ruby': [
            'Render: extra method render.fake_method',
            'Render: render.pdf: extra param fake_field',
            'Render: render.pdfStream: extra param fake_field',
            'codes: extra FAKE_CODE',
        ],
        'rust': [
            'src/client.rs:Render: extra method render.fake_method',
            'src/client.rs:Render: render.pdf: extra param fake_field',
            'src/client.rs:Render: render.pdfStream: extra param fake_field',
            'src/blocking.rs:Render: extra method render.fake_method',
            'src/blocking.rs:Render: render.pdf: extra param fake_field',
            'src/blocking.rs:Render: render.pdfStream: extra param fake_field',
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
            'single-quoted forward references': (
                {'edits': [('canary/client.py', '"RenderInput"', "'RenderInput'")]},
                [],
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

    def test_other_languages(self):
        def edits(file, old, new):
            return {'edits': [(file, old, new)]}

        def undeclared(owner):
            return [f'{owner}: base Missing is not declared in the surface.map files']

        def gone(helper):
            return [f'surface.map: members: documents.{helper} does not exist']

        def unmapped(canary, owner, field, *more):
            """Without its `params` mapping, an options type gives its public instance fields."""
            path = HERE / 'canary' / canary / 'surface.map'
            params = json.loads(path.read_text(encoding='utf-8'))['params']
            del params['ThumbnailOptions']
            problems = ['missing param thumbnails', *(f'extra param {f}' for f in (field, *more))]
            return (
                canary, 'an options type without its param mapping',
                {'surface': {'params': params}},
                [f'{owner}: documents.thumbnails: {problem}' for problem in problems],
            )

        go_identified = (
            'type identified struct{}\n\nfunc (identified) Whoami('
            'ctx context.Context, opts ...option.RequestOption) error { return nil }\n'
        )
        go_interfaces = (
            'type identified interface{ whoer }\n\ntype whoer interface {\n'
            '\tWhoami(context.Context, ...option.RequestOption) error\n\tforget()\n}\n'
        )
        go_members = {
            'documents.verifyBytes': 'fs.go:verifyBytes',
            'documents.verifyFile': 'fs.go:VerifyFile',
        }
        cases = [
            unmapped('go', 'Documents', 'Width'),
            unmapped('java', 'Documents', 'width'),
            unmapped('csharp', 'Documents', 'Width'),
            unmapped('php', 'Documents', 'width'),
            unmapped('rust', 'src/client.rs:Documents', 'width'),
            (
                'csharp', 'a public field',
                {**unmapped('csharp', '', '')[2], 'edits': [
                    ('Models.cs', 'internal int Retries;', 'public int Height;'),
                ]},
                unmapped('csharp', 'Documents', 'Width', 'Height')[3],
            ),
            (
                'go', 'several names in one declaration',
                edits('client.go', 'id string, options', 'id, retries string, options'),
                ['Documents: documents.thumbnails: extra param retries'],
            ),
            (
                'go', 'embedded interfaces, with unnamed and unexported members',
                edits('client.go', go_identified, go_interfaces),
                [],
            ),
            (
                'go', 'an embedded type in no listed file',
                edits('client.go', '{ *identified }', '{\n\t*identified\n\tother.Missing\n}'),
                undeclared('Auth'),
            ),
            (
                'go', 'an unexported helper',
                {
                    **edits('fs.go', 'func VerifyBytes', 'func verifyBytes'),
                    'surface': {'members': go_members},
                },
                gone('verifyBytes: fs.go:verifyBytes'),
            ),
            (
                'java', 'a public method of the superclass',
                edits('Client.java', 'protected void retry', 'public void retry'),
                ['Render: extra method render.retry'],
            ),
            (
                'java', 'an interface in no listed file',
                edits('Client.java', 'implements Thumbnails', 'implements Thumbnails, Missing'),
                undeclared('Documents'),
            ),
            (
                'java', 'a parent interface in no listed file',
                edits('Client.java', 'interface Thumbnails', 'interface Thumbnails extends Missing'),
                undeclared('Thumbnails'),
            ),
            (
                'java', 'constants of an interface',
                {'edits': [
                    ('PoliPageErrorCode.java', 'final class', 'interface'),
                    (
                        'PoliPageErrorCode.java', 'public static final String NOT_FOUND',
                        'String NOT_FOUND',
                    ),
                    (
                        'PoliPageErrorCode.java',
                        '  private static final String PREFIX = "poli";\n', '',
                    ),
                ]},
                [],
            ),
            (
                'java', 'a helper that is not public',
                edits('Integrity.java', 'public static VerifyResult verifyB', 'static VerifyResult verifyB'),
                gone('verifyBytes: Integrity.java:verifyBytes'),
            ),
            (
                'csharp', 'a public method of the superclass',
                edits('Client.cs', 'protected void Count', 'public void Count'),
                ['Render: extra method render.Count'],
            ),
            (
                'csharp', 'a helper that is not public',
                edits('Integrity.cs', 'public static Task<VerifyResult> VerifyB',
                      'internal static Task<VerifyResult> VerifyB'),
                gone('verifyBytes: Integrity.cs:VerifyBytesAsync'),
            ),
            (
                'php', 'a public method of the superclass',
                edits('Client.php', 'protected function retry', 'public function retry'),
                ['Render: extra method render.retry'],
            ),
            (
                'php', 'an interface in no listed file',
                edits('Client.php', 'class Documents', 'class Documents implements \\Sdk\\Missing'),
                undeclared('Documents'),
            ),
            (
                'ruby', 'a public method of the superclass',
                edits('client.rb', '    private\n\n    def sleep_for', '    def sleep_for'),
                ['Render: extra method render.sleep_for'],
            ),
            ('ruby', 'a prepended module', edits('client.rb', 'include ', 'prepend '), []),
            (
                'ruby', 'a compact class name',
                edits('client.rb', 'class Calls\n', 'class Canary::Calls\n'),
                [],
            ),
            (
                'ruby', 'a method given to another call than a visibility',
                edits('client.rb', 'def whoami', 'memoize def whoami'),
                [],
            ),
            (
                'ruby', 'a setter',
                edits('client.rb', 'def whoami', 'def key=(key) = key\n\n    def whoami'),
                ['Auth: extra method auth.key='],
            ),
            (
                'rust', 'a generic impl and an attribute on a param',
                {'edits': [
                    ('src/client.rs', 'impl Documents {', "impl<'a> Documents<'a> {"),
                    ('src/client.rs', 'id: &str', '#[allow(unused)] id: &str'),
                ]},
                [],
            ),
            (
                'rust', 'a helper that is not public',
                edits('src/fs.rs', 'pub async fn verify_bytes', 'pub(crate) async fn verify_bytes'),
                gone('verifyBytes: src/fs.rs:verify_bytes'),
            ),
            (
                'rust', 'a type file that is gone',
                {'surface': {'types': {
                    'render': ['src/gone.rs:Render'],
                    'documents': ['src/client.rs:Documents'],
                    'auth': ['src/client.rs:Auth'],
                }}},
                [
                    'surface.map: no file src/gone.rs',
                    'src/gone.rs:Render: no method found in the surface.map files',
                ],
            ),
        ]
        for canary, name, change, problems in cases:
            with self.subTest(f'{canary}: {name}'):
                self.assert_problems(self.check(canary, **change), *problems)

    def test_fold(self):
        for name, sdk in (
            ('pdf_stream', 'python'), ('async_pdf_stream', 'python'),
            ('pdfStream', 'node'), ('PdfStreamAsync', 'csharp'),
        ):
            with self.subTest(name):
                self.assertEqual(fold(name, sdk), 'pdfstream')
        self.assertEqual(fold('pdfStreamAsync', 'node'), 'pdfstreamasync')

    def test_usage_errors(self):
        needs = 'sdk (one of node, python, go, java, csharp, php, ruby, rust)'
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
