#!/usr/bin/env python3
"""Compares an SDK's public methods, params and error codes with the contract, both ways, and
whether each param and thumbnail option is required. Types are not compared. Every public member
of the client types must be accounted for too.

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
FORMAT_VERSION = 6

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
# Parameter nodes a caller may leave out, default or not: TypeScript's `a?`, splats, variadics and
# C#'s `params` list.
OPTIONAL_PARAMS = {
    'optional_parameter', 'list_splat_pattern', 'dictionary_splat_pattern', 'splat_parameter',
    'hash_splat_parameter', 'variadic_parameter', 'variadic_parameter_declaration',
    'spread_parameter', 'parameter_list',
}
# Splats that sit inside a parameter node: Python's typed `*a: T`, TypeScript's `...a: T[]`.
SPLATS = {'list_splat_pattern', 'dictionary_splat_pattern', 'rest_pattern'}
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
STANDARD_BASES = {
    'ABC', 'Generic', 'Protocol', 'TypedDict', 'object',
    # A client closes: the class declares the method itself.
    'AutoCloseable', 'Closeable', 'IAsyncDisposable', 'IDisposable',
}


def fold(name, sdk):
    """One spelling of a name across languages: `pdf_stream`, `pdfStream`, `async_pdf_stream`."""
    folded = re.sub(r'[^a-z0-9]', '', name.removeprefix('async_').lower())
    return folded.removesuffix('async') if sdk == 'csharp' else folded


def short_name(text):
    """`*models.Base[T]` is declared as `Base`."""
    return re.split(r'\.|::|\\', re.split(r'[<\[(]', text)[0])[-1].strip(' *')


def nullable(node):
    """Whether a Java declaration has a `@Nullable`, of any package."""
    return any(
        annotation.child_by_field_name('name').text.split(b'.')[-1] == b'Nullable'
        for child in node.children if child.type == 'modifiers'
        for annotation in child.named_children if annotation.child_by_field_name('name')
    )


def rust_option(node):
    """Whether the type of a Rust param or field is an `Option`, borrowed or not."""
    kind = node.child_by_field_name('type')
    while kind.type == 'reference_type':
        kind = kind.child_by_field_name('type')
    if kind.type != 'generic_type':
        return False
    return short_name(kind.child_by_field_name('type').text.decode()) == 'Option'


def param_required(sdk, node):
    """Whether a caller must pass what the parameter `node` declares."""
    if sdk == 'rust':
        return not rust_option(node)
    if node.type in OPTIONAL_PARAMS or any(child.type in SPLATS for child in node.named_children):
        return False
    if sdk == 'java':
        return not nullable(node)
    default = node.child_by_field_name('value') or node.child_by_field_name('default_value')
    # C#'s default has no field, only its `=`.
    return not (default or any(child.type == '=' for child in node.children))


def field_required(sdk, name, member):
    """Whether whoever builds a type must give the field `name` (a node) declares."""
    node = name.parent
    if sdk == 'node':
        return all(child.type != '?' for child in node.children)
    if sdk == 'python':
        wrapper = short_name(node.child_by_field_name('type').text.decode())
        if wrapper in ('Required', 'NotRequired'):
            return wrapper == 'Required'
        if node.child_by_field_name('right'):
            return False
        # A field of a `TypedDict` that is `total=False` may be left out.
        bases = node.parent.parent.parent.child_by_field_name('superclasses')
        return not (bases and b'total=False' in bases.text.replace(b' ', b''))
    if sdk == 'go':
        tag = node.child_by_field_name('tag')
        return not (tag and re.search(rb'json:"[^"]*,omit(empty|zero)\b', tag.text))
    if sdk == 'csharp' and member:
        return b'required' in modifiers(member)
    # Elsewhere a field is left out as a param is: a default, a `@Nullable`, an `Option`.
    if sdk == 'php':
        return param_required(sdk, node.parent)
    return param_required(sdk, member or node)


def parameters(node, sdk):
    """(name, annotation, required) of each parameter but the receiver, in any grammar.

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
                declared = annotation.text.decode() if annotation else ''
                yield text, declared, param_required(sdk, child)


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


def ruby_hidden(node, name=None):
    """Ruby has no visibility syntax: `private` is a call made while the class body runs.

    `node` is a method, a constant's assignment, or an `attr_*` call that defines `name`.
    """
    name = name or (node.child_by_field_name('name') or node.child_by_field_name('left')).text
    statement = node.parent.parent if node.parent.type == 'argument_list' else node
    # No section hides `def self.x` or a constant.
    hider = {'singleton_method': b'private_class_method', 'assignment': b'private_constant'}
    if keyword := hider.get(node.type):
        return any(
            call.text == keyword and (each == statement or name in ruby_names(each))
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


def enclosing_class(node):
    """The name of the Python class around `node`, or ''."""
    while node and node.type != 'class_definition':
        node = node.parent
    return node.child_by_field_name('name').text.decode() if node else ''


class Source:
    """What the query of the language captures in the SDK's files."""

    def __init__(self, sdk, paths):
        self.sdk = sdk
        query_name, grammar = SDKS[sdk]
        language = Language(grammar())
        query = language.query((HERE / 'queries' / f'{query_name}.scm').read_text(encoding='utf-8'))
        self.declared = Counter()
        self.methods = defaultdict(lambda: defaultdict(list))  # type: {method: its signatures}
        self.fields = defaultdict(dict)  # type: {field: whether it is required}
        self.attributes = defaultdict(set)  # type: its public members that are no method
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
        elif 'field' in text or 'attribute' in text:
            if 'field' in text and not words & {b'static', b'const'}:
                self.fields[owner][text['field']] = field_required(
                    self.sdk, nodes['field'], nodes.get('member'))
            node = nodes.get('field') or nodes['attribute']
            name = node.text.decode()
            hidden = words & HIDING or (self.sdk == 'ruby' and ruby_hidden(node.parent))
            if not (hidden or name.startswith('_')):
                # Python's `self.x = ...` may sit at any depth: the query names no owner.
                self.attributes[owner or enclosing_class(node)].add(name)
        elif 'accessors' in text:
            call = nodes['accessors'].parent
            self.attributes[owner] |= {
                name.decode() for name in ruby_names(nodes['accessors'])
                if not (name.startswith(b'_') or ruby_hidden(call, name))
            }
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
            signature = tuple(parameters(params, self.sdk)) if params else ()
            self.methods[owner][name].append(signature)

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
            for method, signatures in self.methods.get(each, {}).items():
                # Java and C# inherit the overloads a type does not override.
                inherited = methods.get(method, []) if self.sdk in ('java', 'csharp') else []
                own = [param_types(signature) for signature in signatures]
                methods[method] = signatures + [
                    signature for signature in inherited if param_types(signature) not in own
                ]
        return methods

    def members_of(self, name):
        """The public members of a type: {name: whether it is a method that takes params}."""
        members = {
            member: False
            for each in self.lineage(name) for member in self.attributes.get(each, ())
        }
        for method, signatures in self.methods_of(name).items():
            members[method] = any(signatures)
        return members

    def fields_of(self, name):
        fields = {}
        for each in reversed(self.lineage(name)):
            fields.update(self.fields.get(each, {}))
        return fields

    def is_declared(self, name):
        """Whether a listed file declares the type a `surface.map` entry names."""
        if not self.declared[name]:
            self.problems.append(f'{name}: not declared in the surface.map files')
        return bool(self.declared[name])


def param_types(signature):
    """What tells the overloads of a method apart."""
    return [annotation for _, annotation, _ in signature]


def folded(names, sdk):
    return {fold(name, sdk): name for name in names}


def state(required):
    return 'required' if required else 'optional'


def type_named(annotation, sdk):
    """The one type an annotation names, or ''."""
    # Without its namespaces, and in Rust its lifetimes (`'a`).
    lifetime = r"'\w+|" if sdk == 'rust' else ''
    bare = re.sub(lifetime + r'\w+(?:\.|::|\\)', '', annotation)
    types = set(re.findall(r'[A-Za-z_]\w*', bare)) - TYPE_WRAPPERS
    return types.pop() if len(types) == 1 else ''


def compared_options(contract, sdk, type_name, options, source):
    """Compares the fields of a type with the options of the param it is mapped to.

    Returns the local params among its fields: the method takes them too.
    """
    if not source.is_declared(type_name):
        return {}
    fields = source.fields_of(type_name)
    names = folded(fields, sdk)
    local = folded(contract['localParams'], sdk)
    expected = folded([option['name'] for option in options], sdk)
    problems = []
    for option in options:
        name = names.get(fold(option['name'], sdk))
        if not name:
            problems.append(f"missing option {option['name']}")
        elif fields[name] != option['required']:
            problems.append(f"option {option['name']} must be {state(option['required'])}")
    problems += [
        f'extra option {name}'
        for key, name in names.items() if key not in expected and key not in local
    ]
    source.problems += [f'{type_name}: {problem}' for problem in problems]
    return {name: fields[name] for key, name in names.items() if key in local}


def listed_params(contract, sdk, type_name, listed, method, source):
    """The params a `surface.map` list gives. Its type has those public fields, and no other."""
    if not type_name:  # A param with no type, as Ruby's `**options`, declares no field.
        fields = dict.fromkeys(listed, False)
    elif source.is_declared(type_name):
        fields = source.fields_of(type_name)
    else:
        return {}
    names, listed = folded(fields, sdk), folded(listed, sdk)
    source.problems += [
        f'{type_name}: field {name} is not in its surface.map list'
        for key, name in names.items() if key not in listed
    ]
    source.problems += [
        f'{type_name}: {name} in its surface.map list is not a field of it'
        for key, name in listed.items() if key not in names
    ]
    params = folded(
        [*(param['name'] for param in method['params']), *contract['localParams']], sdk)
    return {
        name: fields[names[key]]
        for key, name in listed.items() if key in params and key in names
    }


def signature_takes(contract, surface, method, signature, source):
    """What a signature takes, by folded name: (name, required). An options type gives fields."""
    sdk = surface['sdk']
    with_options = {
        fold(param['name'], sdk): param['options']
        for param in method['params'] if 'options' in param
    }
    takes = {}
    for name, annotation, required in signature:
        type_name = type_named(annotation, sdk)
        # A param with no annotation is mapped by its own name: Ruby's `**options`.
        mapped = surface.get('params', {}).get(type_name or name)
        fields = source.fields_of(type_name)
        # Go leaves a struct out by its zero value when no field of it must be set.
        if sdk == 'go' and fields and not any(fields.values()):
            required = False
        if isinstance(mapped, list):
            if annotation and not type_name:
                source.problems.append(
                    f'param {name}: give it a named type, surface.map lists the fields of one')
                gives = {}
            else:  # A param with no annotation has no type to check.
                gives = listed_params(contract, sdk, type_name, mapped, method, source)
        elif mapped:
            gives = {mapped: True}
            options = with_options.get(fold(mapped, sdk))
            if options and type_name:
                gives.update(compared_options(contract, sdk, type_name, options, source))
        else:
            gives = fields or {name: True}
        # Only a type mapped to the param itself has its options compared, not one mapped to a list.
        if annotation and not (type_name and isinstance(mapped, str)):
            target = next((each for each in gives if fold(each, sdk) in with_options), None)
            if target:
                # A type with fields holds the target as one: mapped to it, it would not match.
                fix = (f'take {target} out of its type, into a param of its own with a named type, '
                       'and map that type' if fields else 'map a named type of it')
                source.problems.append(
                    f'param {name}: {fix} to {target} in surface.map params, '
                    'its options are not compared')
        for each, needed in gives.items():
            key = fold(each, sdk)
            takes[key] = (each, takes.get(key, (each, False))[1] or (required and needed))
    return takes


def taken_params(contract, surface, method, signatures, source):
    """The params a method takes: required ones are those every signature of it requires."""
    takes = [signature_takes(contract, surface, method, each, source) for each in signatures]
    names = {key: name for each in takes for key, (name, _) in each.items()}
    return {
        key: (name, all(each.get(key, (name, False))[1] for each in takes))
        for key, name in names.items()
    }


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
    problems = [f'missing param {name}' for name in required if fold(name, sdk) not in taken]
    problems += [f'extra param {name}' for key, (name, _) in taken.items() if key not in allowed]
    for param in method['params']:
        key = fold(param['name'], sdk)
        if key in taken and taken[key][1] != param['required']:
            problems.append(f"param {param['name']} must be {state(param['required'])}")
    return problems


def scoped(sdk, type_name, source):
    """`file:Type` is read from that file only: Rust has a `Render` and a `blocking::Render`."""
    path, _, name = type_name.rpartition(':')
    return (Source(sdk, [path]) if path else source), name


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
            scope, name = scoped(sdk, type_name, source)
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
                    route = routes[expected[key]]
                    taken = taken_params(contract, surface, route, methods[name], source)
                    problems += [
                        f'{type_name}: {expected[key]}: {problem}'
                        for problem in param_problems(contract, surface, route, taken)
                    ]
    return problems


def client_problems(contract, surface, source):
    """Each public member of a client type is a namespace, a local helper or has a reason."""
    sdk = surface['sdk']
    names = [method['method'] for method in contract['sdkMethods']] + contract['localHelpers']
    namespaces = {name.split('.')[0].lower() for name in names}
    helpers = [entry.partition(':')[::2] for entry in surface.get('members', {}).values()]
    reasons = surface.get('clientMembers', {})
    problems = [
        f'surface.map: clientMembers: {name} needs a reason'
        for name, reason in reasons.items() if not (isinstance(reason, str) and reason.strip())
    ]
    found = set()
    for type_name in surface['client']:
        scope, name = scoped(sdk, type_name, source)
        if scope.is_declared(name):
            members = scope.members_of(name)
            # A client the queries read nothing in would pass whatever it gains.
            if not members:
                problems.append(f'{type_name}: no member found in the surface.map files')
            found |= set(members)
            # A helper is this member only when the file its entry names declares it on the client.
            local = {
                symbol for path, symbol in helpers
                if symbol in members and symbol in Source(sdk, [path]).members_of(name)
            }
            # Not `fold`: a `renderAsync` method is not the `render` namespace.
            problems += [
                f'{type_name}: extra client member {member}'
                for member, takes_params in members.items()
                if member not in local and member not in reasons
                and (takes_params or member.replace('_', '').lower() not in namespaces)
            ]
        problems += scope.problems
    return problems + [
        f'surface.map: clientMembers: {name} is not a public member of the client'
        for name in reasons if name not in found
    ]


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
    problems += client_problems(contract, surface, source)
    problems += code_problems(contract, surface, source)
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
    if not (isinstance(surface.get('client'), list) and surface['client']):
        parser.error(f'{args.surface}: add "client", the list of the client types, '
                     'such as ["PoliPage"]')
    if not isinstance(surface.get('clientMembers', {}), dict):
        parser.error(f'{args.surface}: "clientMembers" maps each name to its reason, '
                     'such as {"close": "releases the connections"}')

    problems = census(contract, surface)
    for problem in problems:
        print(problem)
    sys.exit(1 if problems else 0)


def canary_map(canary):
    return json.loads((HERE / 'canary' / canary / 'surface.map').read_text(encoding='utf-8'))


class SelfTest(unittest.TestCase):
    """`--self-test`: the census on the SDKs of canary/, as they are and with one thing changed."""

    # Each canary is a conforming SDK but for these: every line holding one says "fake".
    PLANTED = {
        'typescript': [
            'RenderNamespace: extra method render.fakeMethod',
            'RenderNamespace: render.pdf: extra param fakeField',
            'RenderNamespace: render.pdfStream: extra param fakeField',
            'PoliPage: extra client member fakeNamespace',
            'PoliPage: extra client member fakeRaw',
            'codes: extra FAKE_CODE',
        ],
        'python': [
            'RenderSync: extra method render.fake_method',
            'RenderSync: render.pdf: extra param fake_field',
            'RenderSync: render.pdfStream: extra param fake_field',
            'RenderAsync: extra method render.fake_method',
            'RenderAsync: render.pdf: extra param fake_field',
            'RenderAsync: render.pdfStream: extra param fake_field',
            'PoliPage: extra client member fake_namespace',
            'PoliPage: extra client member fake_raw',
            'codes: extra FAKE_CODE',
        ],
        'go': [
            'Render: extra method render.FakeMethod',
            'Render: render.pdf: extra param FakeField',
            'Render: render.pdfStream: extra param FakeField',
            'PoliPage: extra client member FakeNamespace',
            'PoliPage: extra client member FakeRaw',
            'codes: extra FAKE_CODE',
        ],
        'java': [
            'Render: extra method render.fakeMethod',
            'Render: render.pdf: extra param fakeField',
            'Render: render.pdfStream: extra param fakeField',
            'RenderAsync: render.pdf: extra param fakeField',
            'RenderAsync: render.pdfStream: extra param fakeField',
            'PoliPage: extra client member fakeNamespace',
            'PoliPage: extra client member fakeRaw',
            'codes: extra FAKE_CODE',
        ],
        'csharp': [
            'Render: extra method render.FakeMethod',
            'Render: render.pdf: extra param FakeField',
            'Render: render.pdfStream: extra param FakeField',
            'PoliPage: extra client member FakeNamespace',
            'PoliPage: extra client member FakeRaw',
            'codes: extra FAKE_CODE',
        ],
        'php': [
            'Render: extra method render.fakeMethod',
            'Render: render.pdf: extra param fakeField',
            'Render: render.pdfStream: extra param fakeField',
            'PoliPage: extra client member fakeNamespace',
            'PoliPage: extra client member fakeRaw',
            'codes: extra FAKE_CODE',
        ],
        'ruby': [
            'Render: extra method render.fake_method',
            'Render: render.pdf: extra param fake_field',
            'Render: render.pdfStream: extra param fake_field',
            'PoliPage: extra client member fake_namespace',
            'PoliPage: extra client member fake_raw',
            'codes: extra FAKE_CODE',
        ],
        'rust': [
            'src/client.rs:Render: extra method render.fake_method',
            'src/client.rs:Render: render.pdf: extra param fake_field',
            'src/client.rs:Render: render.pdfStream: extra param fake_field',
            'src/blocking.rs:Render: extra method render.fake_method',
            'src/blocking.rs:Render: render.pdf: extra param fake_field',
            'src/blocking.rs:Render: render.pdfStream: extra param fake_field',
            'PoliPage: extra client member fake_namespace',
            'PoliPage: extra client member fake_raw',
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
        deprecated = {'deprecated': {'documents.thumbnails.width': {'removeIn': '9.0'}}}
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
            'a deprecated option the SDK still has': ({'contract': deprecated}, []),
            'a deprecated option the SDK dropped before the contract': (
                {'contract': deprecated, 'edits': [('src/types.ts', '\twidth?: number;\n', '')]},
                ['ThumbnailOptions: missing option width'],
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
            params = canary_map(canary)['params']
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

    def test_required_state_and_options(self):
        def state(word, *owners, method=('pdf', 'pdfStream'), params=('template',)):
            return [
                f'{owner}: render.{each}: param {param} must be {word}'
                for owner in owners for each in method for param in params
            ]

        def thumbnails(owner, word='optional'):
            return f'{owner}: documents.thumbnails: param thumbnails must be {word}'

        def renamed_option(canary, file, old, new, extra='dpi'):
            return (
                canary, 'another option in place of width', [(file, old, new)], {},
                ['ThumbnailOptions: missing option width', f'ThumbnailOptions: extra option {extra}'],
            )

        def hidden_field(canary, *owners, field='width'):
            """A list in `params` names every field the type may have."""
            return (
                canary, 'a field outside the list of its type', [],
                {'ThumbnailOptions': ['thumbnails']},
                [
                    f'ThumbnailOptions: field {field} is not in its surface.map list',
                    'ThumbnailOptions: thumbnails in its surface.map list is not a field of it',
                    *(
                        f'{owner}: documents.thumbnails: missing param thumbnails'
                        for owner in owners or ['Documents']
                    ),
                ],
            )

        def passes(canary, name, *edits, **params):
            return canary, name, list(edits), params, []

        ts, python, go = 'src/types.ts', 'canary/client.py', 'client.go'
        models, overload = 'canary/models.py', 'default List<Thumbnail> thumbnails(String id) {'
        by_id = overload + '\n    return List.of();\n  }\n\n  '
        request_options = (
            'Models.cs', 'public const int MaxWidth = 2000;',
            'public const int MaxWidth = 2000;\n}\n\npublic sealed record RequestOptions\n{\n'
            '    public string? IdempotencyKey { get; init; }\n'
            '    public object? Headers { get; init; }',
        )
        cases = [
            (
                'typescript', 'a required param made optional',
                [(ts, 'template: string;', 'template?: string;')], {},
                state('required', 'RenderNamespace'),
            ),
            (
                'typescript', 'an optional param made required',
                [(ts, 'options?: ThumbnailOptions', 'options: ThumbnailOptions')], {},
                [thumbnails('DocumentsNamespace')],
            ),
            passes('typescript', 'a default', (
                ts, 'options?: ThumbnailOptions', 'options: ThumbnailOptions = {}')),
            passes('typescript', 'a rest param', (
                ts, 'options?: ThumbnailOptions', '...options: ThumbnailOptions[]')),
            passes('typescript', 'a param two params give, one of them optional', (
                ts, 'pdf(input: RenderInput)', 'pdf(input: RenderInput, more?: RenderInput)')),
            passes('typescript', 'a field the type declares again over its base', (
                ts, 'signal?: Signal;', 'signal?: Signal;\n\tproject?: string;')),
            passes(
                'typescript', 'a list naming every field',
                RenderInput=['project', 'template', 'signal', 'idempotencyKey']),
            renamed_option('typescript', ts, 'width?:', 'dpi?:'),
            (
                'typescript', 'a required option', [(ts, 'width?:', 'width:')], {},
                ['ThumbnailOptions: option width must be optional'],
            ),
            (
                'typescript', 'an options type no listed file declares',
                [(ts, 'interface ThumbnailOptions', 'interface Sizes')], {},
                ['ThumbnailOptions: not declared in the surface.map files'],
            ),
            hidden_field('typescript', 'DocumentsNamespace'),
            (
                'python', 'a required param made optional',
                [(models, 'template: Required[str]', 'template: NotRequired[str]')], {},
                state('required', 'RenderSync', 'RenderAsync'),
            ),
            (
                'python', 'an optional param made required',
                [(python, '*, options: ThumbnailOptions | None = None', '*, options: ThumbnailOptions')],
                {}, [thumbnails('DocumentsSync')],
            ),
            passes('python', 'a default without a type', (
                python, '*, options: ThumbnailOptions | None = None', '*, thumbnails=None')),
            passes('python', 'splats', (
                python, '*, options: ThumbnailOptions | None = None', '*thumbnails'), (
                python, '/, options: Optional[ThumbnailOptions] = None',
                '**thumbnails: ThumbnailOptions')),
            passes('python', 'a field not required of a total class', (
                models, 'class ThumbnailOptions(TypedDict, total=False):',
                'class ThumbnailOptions(TypedDict):')),
            passes('python', 'a field of a class that is not total', (
                models, 'width: NotRequired[int]', 'width: int')),
            passes('python', 'a field with a default', (
                models, 'class ThumbnailOptions(TypedDict, total=False):\n    width: NotRequired[int]',
                'class ThumbnailOptions:\n    width: int = 0')),
            renamed_option('python', models, 'width:', 'dpi:'),
            hidden_field('python', 'DocumentsSync', 'DocumentsAsync'),
            (
                'go', 'required fields made optional',
                [('client.go', 'Project, Template string', 'Project, Template string `json:",omitempty"`')],
                {}, state('required', 'Render', params=('project', 'template')),
            ),
            (
                'go', 'a required option',
                [(go, '`json:"width,omitempty"`', '`json:"width"`')], {},
                ['ThumbnailOptions: option width must be optional', thumbnails('Documents')],
            ),
            passes('go', 'an omitzero field', (go, 'width,omitempty', 'width,omitzero')),
            passes('go', 'a variadic param', (
                go, 'options ThumbnailOptions, opts ...option.RequestOption',
                'thumbnails ...ThumbnailOptions')),
            renamed_option('go', go, 'Width int', 'Dpi int', 'Dpi'),
            hidden_field('go', field='Width'),
            (
                'java', 'a required param made optional',
                [('Models.java', 'String template,', '@Nullable String template,')], {},
                state('required', 'Render', 'RenderAsync'),
            ),
            (
                'java', 'an optional param made required',
                [('Client.java', by_id, ''), ('Client.java', '@Nullable ThumbnailOptions', 'ThumbnailOptions')],
                {}, [thumbnails('Documents')],
            ),
            passes('java', 'an overload without the param', (
                'Client.java', '@Nullable ThumbnailOptions', 'ThumbnailOptions')),
            passes('java', 'varargs', ('Client.java', by_id, ''), (
                'Client.java', '@Nullable ThumbnailOptions options', 'ThumbnailOptions... options')),
            (
                'java', 'a required option',
                [('Models.java', '@Nullable public Integer width;', 'public Integer width;')], {},
                ['ThumbnailOptions: option width must be optional'],
            ),
            (
                'java', 'local params among the options',
                [(
                    'Models.java', 'private Integer retries;',
                    '@Nullable public String idempotencyKey;\n  @Nullable public Long timeout;',
                )], {},
                ['Documents: documents.thumbnails: extra param idempotencyKey'],
            ),
            renamed_option('java', 'Models.java', 'Integer width;', 'Integer dpi;'),
            hidden_field('java'),
            (
                'csharp', 'a required param made optional',
                [('Models.cs', 'required string Template', 'string Template')], {},
                state('required', 'Render'),
            ),
            (
                'csharp', 'a required option',
                [('Models.cs', 'int? Width = null', 'int? Width')], {},
                ['ThumbnailOptions: option width must be optional'],
            ),
            passes('csharp', 'a params array', (
                'Client.cs',
                'ThumbnailOptions? options = null, CancellationToken cancellationToken = default);',
                'CancellationToken cancellationToken, params ThumbnailOptions[] options);')),
            renamed_option('csharp', 'Models.cs', 'int? Width', 'int? Dpi', 'Dpi'),
            (
                'csharp', 'an options type that hides fields',
                [request_options],
                {'RequestOptions': ['timeout']},
                [
                    'RequestOptions: field IdempotencyKey is not in its surface.map list',
                    'RequestOptions: field Headers is not in its surface.map list',
                    'RequestOptions: timeout in its surface.map list is not a field of it',
                ],
            ),
            (
                'csharp', 'a list naming a local param the method does not take',
                [request_options],
                {'RequestOptions': ['idempotencyKey', 'headers']},
                ['Auth: auth.whoami: extra param idempotencyKey'],
            ),
            (
                'csharp', 'a list for a type no listed file declares', [],
                {'RequestOptions': ['timeout']},
                ['RequestOptions: not declared in the surface.map files'],
            ),
            (
                'php', 'a required param made optional',
                [('Models.php', 'public string $template,', "public string $template = '',")], {},
                state('required', 'Render'),
            ),
            (
                'php', 'an optional param made required',
                [('Client.php', '$options = null', '$options')], {}, [thumbnails('Documents')],
            ),
            passes('php', 'a variadic param', (
                'Client.php', '?\\Canary\\ThumbnailOptions $options = null',
                '\\Canary\\ThumbnailOptions ...$options')),
            (
                'php', 'a required option',
                [('Models.php', 'public ?int $width = null;', 'public ?int $width;')], {},
                ['ThumbnailOptions: option width must be optional'],
            ),
            renamed_option('php', 'Models.php', '$width', '$dpi'),
            hidden_field('php'),
            (
                'ruby', 'a required param made optional',
                [('client.rb', 'def pdf(project:, template:,', 'def pdf(project:, template: nil,')],
                {}, state('required', 'Render', method=('pdf',)),
            ),
            (
                'ruby', 'an optional param made required',
                [('client.rb', '*, **options', 'thumbnails:')], {}, [thumbnails('Documents')],
            ),
            passes('ruby', 'a splat', ('client.rb', '*, **options', '*options')),
            passes('ruby', 'a positional default', ('client.rb', '*, **options', 'options = {}')),
            (
                'rust', 'a required param made optional',
                [('src/client.rs', 'pub template: String,', 'pub template: Option<String>,')], {},
                state('required', 'src/client.rs:Render', 'src/blocking.rs:Render'),
            ),
            (
                'rust', 'an optional param made required',
                [('src/client.rs', 'Option<ThumbnailOptions>', 'ThumbnailOptions')], {},
                [thumbnails('src/client.rs:Documents')],
            ),
            passes('rust', 'a borrowed option by its path', (
                'src/client.rs', 'options: Option<ThumbnailOptions>',
                "options: &'a std::option::Option<ThumbnailOptions>")),
            (
                'rust', 'a required option',
                [('src/client.rs', 'pub width: Option<u32>,', 'pub width: u32,')], {},
                ['ThumbnailOptions: option width must be optional'],
            ),
            renamed_option('rust', 'src/client.rs', 'pub width:', 'pub dpi:'),
            hidden_field('rust', 'src/client.rs:Documents'),
        ]
        for canary, name, edits, params, problems in cases:
            with self.subTest(f'{canary}: {name}'):
                mapped = {**canary_map(canary)['params'], **params}
                self.assert_problems(
                    self.check(canary, edits=edits, surface={'params': mapped}), *problems)

    def test_client(self):
        ts, ruby, python = 'src/types.ts', 'client.rb', 'canary/client.py'
        client = 'export class PoliPage {'
        in_ruby = '    attr_reader :render, :documents, :auth\n'
        in_python = '        self.auth = AuthSync()\n'

        def member(file, after, line, *names, owner='PoliPage', **surface):
            """`line` added to a client, which then has the extra members `names`."""
            return (
                [(file, after, f'{after}{line}')], surface,
                [f'{owner}: extra client member {name}' for name in names],
            )

        def in_ts(line, *names, **surface):
            return 'typescript', *member(ts, client, f'\n\t{line}', *names, **surface)

        def in_rb(lines, *names):
            return 'ruby', *member(ruby, in_ruby, lines, *names)

        cases = {
            'a namespace name on a method that takes params': in_ts(
                'auth2() {} render(input: RenderInput) {}', 'auth2', 'render'),
            'a namespace getter': in_ts('get render(): RenderNamespace { return null; }'),
            'a namespace with the Async suffix': (
                'csharp', *member(
                    'Client.cs', 'public Auth Auth { get; }\n',
                    '    public Render RenderAsync { get; }\n', 'RenderAsync'),
            ),
            'hidden members': in_ts(
                "private a = 1; protected b() {} #c = 2; _d = 3; constructor(private e: number) {}"),
            'constructor properties': in_ts(
                'constructor(public one: number, readonly two?: number, three?: number) {}',
                'one', 'two'),
            'a static field': in_ts("static VERSION = '1';", 'VERSION'),
            'a listed member': in_ts(
                'close() {}', clientMembers={'close': 'releases the connections'}),
            'a member listed without a reason': (
                'typescript', [(ts, client, f'{client}\n\tclose() {{}}')],
                {'clientMembers': {'close': ' '}},
                ['surface.map: clientMembers: close needs a reason'],
            ),
            'a listed member that is gone': (
                'typescript', [], {'clientMembers': {'close': 'releases the connections'}},
                ['surface.map: clientMembers: close is not a public member of the client'],
            ),
            'a client no listed file declares': (
                'typescript', [], {'client': ['Nothing']},
                ['Nothing: not declared in the surface.map files'],
            ),
            'a client its one file does not declare': (
                'rust', [], {'client': ['src/client.rs:Nothing'], 'clientMembers': {}},
                ['Nothing: not declared in the surface.map files'],
            ),
            'Java: Closeable': (
                'java', [('Client.java', 'AutoCloseable', 'Closeable')], {}, []),
            'C#: IAsyncDisposable': (
                'csharp', [('Client.cs', ': IDisposable', ': IAsyncDisposable')], {}, []),
            'a second client, with an inherited member': (
                'typescript',
                [(ts, client, f'class Base {{ batch() {{}} }}\nclass Async extends Base {{}}\n{client}')],
                {'client': ['PoliPage', 'Async']}, ['Async: extra client member batch'],
            ),
            'a client read from one file': (
                'rust', *member(
                    'src/client.rs', 'impl PoliPage {\n',
                    '    pub const LIMIT: u32 = 1;\n    const SECRET: u32 = 2;\n',
                    'LIMIT', owner='src/client.rs:PoliPage', client=['src/client.rs:PoliPage']),
            ),
            'a helper that is a client method': (
                'java',
                [(
                    'Client.java', 'public void close() {}',
                    'public void close() {}\n  public static void verifyFile() {}',
                )],
                {'members': {
                    'documents.verifyBytes': 'Integrity.java:verifyBytes',
                    'documents.verifyFile': 'Client.java:verifyFile',
                }},
                [],
            ),
            'a client method named as a helper elsewhere': in_ts(
                'verifyFile(path: string) {}', 'verifyFile'),
            'Python: a class attribute': (
                'python', *member(python, 'class PoliPage:\n', '    retries = 3\n', 'retries'),
            ),
            'Python: attributes set in nested statements and at once': (
                'python', *member(
                    python, in_python,
                    '        if client:\n            self.one, self.two = client\n'
                    '        self.three: int = 3\n        self._four = 4\n'
                    '        client.five = 5\n',
                    'one', 'two', 'three'),
            ),
            'Ruby: accessors, constants and singleton methods': in_rb(
                '    attr_accessor "one", :two\n    attr_writer(*%i[three])\n    LIMIT = 1\n'
                '    def self.build = new\n    class << self\n      def open = new\n    end\n'
                '    public attr_reader :four\n',
                'one', 'two', 'three', 'LIMIT', 'build', 'open', 'four'),
            'Ruby: hidden members': in_rb(
                '    private attr_reader :one\n    attr_reader :two\n    private :two\n'
                '    SECRET = 1\n    private_constant :SECRET\n    attr_reader :_three\n'
                '    private\n    attr_reader :four\n    public\n'),
            'Java: an interface constant': (
                'java',
                [('Client.java', 'class Calls {', 'interface Limits { int LIMIT = 1; }\nclass Calls {')],
                {'client': ['PoliPage', 'Limits']}, ['Limits: extra client member LIMIT'],
            ),
            'C#: events and interface properties': (
                'csharp',
                [
                    ('Client.cs', 'public Auth Auth { get; }\n',
                     'public Auth Auth { get; }\n    public event Action Sent;\n'
                     '    public event Action Read { add { } remove { } }\n'
                     '    private event Action Hidden;\n'
                     '    private event Action Quiet { add { } remove { } }\n'),
                    ('Client.cs', 'public interface IThumbnails\n{\n',
                     'public interface IThumbnails\n{\n    int Limit { get; }\n'),
                ],
                {'client': ['PoliPage', 'IThumbnails']},
                [
                    'PoliPage: extra client member Sent', 'PoliPage: extra client member Read',
                    'IThumbnails: extra client member Limit',
                    'IThumbnails: extra client member ThumbnailsAsync',
                ],
            ),
            'PHP: constants and properties without a visibility': (
                'php', *member(
                    'Client.php', 'final class PoliPage\n{\n',
                    "    const LIMIT = 1;\n    static $one;\n    private $two;\n"
                    '    private const THREE = 3;\n',
                    'LIMIT', 'one'),
            ),
        }
        for name, (canary, edits, surface, problems) in cases.items():
            with self.subTest(name):
                self.assert_problems(
                    self.check(canary, edits=edits, surface=surface), *problems)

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
            ('no client', {'edits': [('surface.map', '"client"', '"other"')]}, 2, 'add "client"'),
            ('a client that is no list', {'surface': {'client': 'PoliPage'}}, 2, 'add "client"'),
            ('no client type', {'surface': {'client': []}}, 2, 'add "client"'),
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
