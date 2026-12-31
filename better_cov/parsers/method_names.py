"""Readable function names for coverlet (C#) and JaCoCo (Java) reports.

Compilers write methods that do not exist in the source code: the ``MoveNext`` of an
``async`` or iterator method's state machine (``<ComputeAsync>d__2``), lambdas
(``<Run>b__1_0``, ``lambda$total$0``), local functions (``<Run>g__Priced|4_1``). Each one
is attached to the source method it comes from, and their lines are merged. A member
whose name does not tell its enclosing method (``lambda$null$0`` of javac 8 for a lambda
nested in a lambda, ``lambda$0`` of ecj) is attached by line to the last source method
of its class starting before it. Coverlet lists an ``async`` or iterator method only
through its state machine: each machine is one function, two overloads never merge
(their parameters are read in the source, else they are numbered ``GetAsync#2``).

A method keeps its report name when it is unique in its class (``compute`` in C#,
``Pricing.compute`` in Java; ``Pricing.compute`` in C# too when another class of the
file has a ``compute``); overloads are shown ``Class.method(TypeA, TypeB)`` with
the simple types of their signature, or fuller ones (generic arguments, ``ref``, the
namespace or package) when two overloads would otherwise read the same: overloads are
told apart by their full signature, never by the shortened types. Constructors are named after their class in both
languages (``Cart.Cart``, ``Cart.Cart(int)``), static initializers ``Cart.static``
(``static`` is a keyword: no method has that name). Line numbers are never part of a
name: they change with every edit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from better_cov.models import FunctionCoverage

_CS_CONSTRUCTORS = {".ctor"}
_JAVA_CONSTRUCTORS = {"<init>"}
_STATIC_INITIALIZERS = {".cctor", "<clinit>"}
_STATIC_NAME = "static"
#: ``<Name>`` written by the C# compiler around the source method of a generated member.
_CS_SOURCE = re.compile(r"<([^<>]+)>")
#: State machine of an ``async`` or iterator method itself (not of a lambda's); the
#: compiler adds an arity suffix to the one of a generic method (``<GetAsync>d__1`1``).
_CS_STATE_MACHINE = re.compile(r"^<[^<>]+>d__\d+(?:`\d+)?$")
#: Arity suffix the compiler adds to a generic class name (``Repo`1``).
_CS_ARITY = re.compile(r"`\d+")
_JAVA_LAMBDA = re.compile(r"^lambda\$(?:(?P<method>[^$]+)\$)?\d+$")
#: Enclosing names that do not name a source method (javac 8 nested lambdas).
_JAVA_UNKNOWN_ENCLOSING = {None, "null"}
#: Name shown for a generated member attached to no source method.
_UNKNOWN_NAME = "lambda"
_JAVA_LAMBDA_OWNERS = {"new": "<init>", "static": "<clinit>"}
_CS_KEYWORDS = {
    "Boolean": "bool",
    "Byte": "byte",
    "SByte": "sbyte",
    "Char": "char",
    "Decimal": "decimal",
    "Double": "double",
    "Single": "float",
    "Int16": "short",
    "Int32": "int",
    "Int64": "long",
    "UInt16": "ushort",
    "UInt32": "uint",
    "UInt64": "ulong",
    "Object": "object",
    "String": "string",
    "Void": "void",
}
_JVM_PRIMITIVES = {
    "B": "byte",
    "C": "char",
    "D": "double",
    "F": "float",
    "I": "int",
    "J": "long",
    "S": "short",
    "Z": "boolean",
    "V": "void",
}


@dataclass
class ReportedMethod:
    """One ``<method>`` of a report, with the source method it belongs to."""

    owner: str
    """Displayed class name: ``Pricing``, ``Outer.Inner``."""
    name: str
    """Name in the report, or of the source method for a generated member; empty when
    the generated member's name does not tell its source method."""
    parameters: tuple[str, ...]
    """Simple parameter types (``int``, ``String``)."""
    generated: bool
    first_line: int | None
    line_rate: float
    covered: int
    total: int
    line_hits: dict[int, int] = field(default_factory=dict)
    """Hits per line when the report lists them (Cobertura), empty otherwise."""
    qualified_owner: str = ""
    """Full class name, namespace included (``Acme.A.Job``), when ``owner`` may not
    tell two classes of a file apart (C#); empty: ``owner`` is enough."""
    detailed_parameters: tuple[tuple[str, ...], ...] = ()
    """Finer forms of the parameter types, coarse to fine; the last one is the full
    signature (``(List<int>)``, then ``(System.Collections.Generic.List<System.Int32>)``)."""
    machine: str = ""
    """State machine class of an ``async`` or iterator method (``<GetAsync>d__1``), which
    coverlet lists instead of the method: two overloads have two machines."""

    @property
    def parameter_forms(self) -> tuple[tuple[str, ...], ...]:
        """Every form of the parameter types, from the simple one to the full one."""
        return (self.parameters, *self.detailed_parameters)

    @property
    def signature(self) -> tuple[str, ...]:
        """The full parameter types: what tells two overloads apart."""
        return self.parameter_forms[-1]

    @property
    def key(self) -> str:
        """The class this method belongs to, as precisely as the report tells it."""
        return self.qualified_owner or self.owner


def _split_top_level(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current = ""
    for char in text:
        if char in "<[(":
            depth += 1
        elif char in ">])":
            depth -= 1
        if char == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += char
    if current.strip():
        parts.append(current)
    return [part.strip() for part in parts]


def _csharp_type(name: str) -> str:
    """``System.Int32`` → ``int``; ``System.Collections.Generic.List`1<X>`` → ``List``."""
    name = name.rstrip("&")
    suffix = ""
    while name.endswith("[]"):
        suffix += "[]"
        name = name[:-2]
    simple = name.split("<", 1)[0].split("`", 1)[0].rsplit(".", 1)[-1].rsplit("/", 1)[-1]
    return _CS_KEYWORDS.get(simple, simple) + suffix


def _csharp_full_type(name: str, *, qualified: bool) -> str:
    """``System.Int32&`` → ``ref int``; ``System.Collections.Generic.List`1<System.Int32>``
    → ``List<int>`` (``qualified``: the namespaces are kept, ``System.Int32`` included)."""
    name = name.strip()
    prefix = ""
    if name.endswith("&"):
        prefix, name = "ref ", name[:-1]
    suffix = ""
    while name.endswith("[]"):
        suffix += "[]"
        name = name[:-2]
    arguments = ""
    if "<" in name and name.endswith(">"):
        base, inner = name.split("<", 1)
        parts = _split_top_level(inner[:-1])
        arguments = "<" + ", ".join(_csharp_full_type(part, qualified=qualified) for part in parts) + ">"
        name = base
    name = name.split("`", 1)[0].replace("/", ".")
    if not qualified:
        simple = name.rsplit(".", 1)[-1]
        name = _CS_KEYWORDS.get(simple, simple)
    return prefix + name + arguments + suffix


def _csharp_signature_parts(signature: str | None) -> list[str]:
    if not signature:
        return []
    inner = signature.strip()
    if inner.startswith("(") and inner.endswith(")"):
        inner = inner[1:-1]
    return [part for part in _split_top_level(inner) if part]


def csharp_parameters(signature: str | None) -> tuple[str, ...]:
    """Simple parameter types of a coverlet ``signature`` (``(System.Int32,System.String)``)."""
    return tuple(_csharp_type(part) for part in _csharp_signature_parts(signature))


def csharp_detailed_parameters(signature: str | None) -> tuple[tuple[str, ...], ...]:
    """Finer forms of a coverlet ``signature``: generic arguments and ``ref`` with simple
    names, then the same with namespaces (the full signature)."""
    parts = _csharp_signature_parts(signature)
    return (
        tuple(_csharp_full_type(part, qualified=False) for part in parts),
        tuple(_csharp_full_type(part, qualified=True) for part in parts),
    )


def java_parameters(descriptor: str | None, *, qualified: bool = False) -> tuple[str, ...]:
    """Simple parameter types of a JVM method descriptor (``(ILjava/lang/String;)V``);
    ``qualified``: classes keep their package (``java.lang.String``)."""
    if not descriptor or not descriptor.startswith("("):
        return ()
    body = descriptor[1 : descriptor.find(")")] if ")" in descriptor else descriptor[1:]
    types: list[str] = []
    position = 0
    while position < len(body):
        dimensions = 0
        while position < len(body) and body[position] == "[":
            dimensions += 1
            position += 1
        if position >= len(body):
            break
        code = body[position]
        if code == "L":
            end = body.find(";", position)
            end = len(body) if end < 0 else end
            internal = body[position + 1 : end]
            if not qualified:
                internal = internal.rsplit("/", 1)[-1]
            simple = internal.replace("/", ".").replace("$", ".")
            position = end + 1
        else:
            simple = _JVM_PRIMITIVES.get(code, code)
            position += 1
        types.append(simple + "[]" * dimensions)
    return tuple(types)


def csharp_source_method(class_name: str, method: str) -> tuple[str, str, bool]:
    """Return ``(owner, source method, generated)`` for a coverlet class and method.

    ``Acme.Batch/<RunAsync>d__5`` + ``MoveNext`` → ``("Batch", "RunAsync", True)``. A
    nested class is owned by every enclosing class (``Acme.A/Item`` → ``A.Item``), so that
    two nested classes of the same name in one file keep their methods apart. The arity
    suffix of a generic class is dropped (``Acme.Repo`1`` → ``Repo``): the key
    (``csharp_qualified_owner``) keeps it, so ``Repo<T>`` and ``Repo<T, U>`` stay apart.
    """
    segments = class_name.replace("+", "/").split("/")
    real = [_without_arity(segment) for segment in segments if not segment.startswith("<")]
    if real:
        owner = ".".join((real[0].rsplit(".", 1)[-1], *real[1:]))
    else:
        owner = class_name
    if method.startswith("<"):
        found = _CS_SOURCE.search(method)
        if found:
            return owner, found.group(1), True
    for segment in reversed(segments):
        if segment.startswith("<"):
            found = _CS_SOURCE.search(segment)
            if found:
                return owner, found.group(1), True
    return owner, method, False


def _without_arity(name: str) -> str:
    """``Repo`1`` → ``Repo``; ``Acme.Outer`1.Inner`` keeps no suffix either."""
    return _CS_ARITY.sub("", name)


def csharp_state_machine(class_name: str) -> str:
    """The state machine segment of a coverlet class (``Acme.P/<GetAsync>d__1`` →
    ``<GetAsync>d__1``), empty for any other class (a lambda's machine included)."""
    segments = class_name.replace("+", "/").split("/")
    return next((segment for segment in reversed(segments) if _CS_STATE_MACHINE.match(segment)), "")


def csharp_qualified_owner(class_name: str) -> str:
    """Full name of a coverlet class, generated segments dropped:
    ``Acme.A/Item/<>c`` → ``Acme.A.Item``."""
    segments = class_name.replace("+", "/").split("/")
    real = [segment for segment in segments if not segment.startswith("<")]
    return ".".join(real) if real else class_name


def java_class_name(qualified: str) -> str:
    """The displayed name of a JVM class: ``com/acme/Outer$Inner`` (JaCoCo) or
    ``com.acme.Outer$Inner`` (Cobertura) → ``Outer.Inner``."""
    return qualified.replace(".", "/").rsplit("/", 1)[-1].replace("$", ".")


def java_source_method(method: str) -> tuple[str, bool]:
    """Return ``(source method, generated)``: ``lambda$total$0`` → ``("total", True)``.

    ``lambda$null$0`` (javac 8, lambda nested in a lambda) and ``lambda$0`` (ecj) do not
    name their enclosing method: ``("", True)``, attached by line in ``merge_methods``.
    """
    found = _JAVA_LAMBDA.match(method)
    if found is None:
        return method, False
    enclosing = found.group("method")
    if enclosing in _JAVA_UNKNOWN_ENCLOSING:
        return "", True
    return _JAVA_LAMBDA_OWNERS.get(enclosing, enclosing), True


def _displayed_key(key: str, keys: set[str]) -> str:
    """A class key as displayed: without the arity suffix of C# generic classes
    (``Acme.A.Repo`1`` → ``Acme.A.Repo``), unless another key of ``keys`` would then read
    the same (``Repo<T>`` and ``Repo<T, U>`` of one namespace keep their suffix)."""
    displayed = _without_arity(key)
    if sum(1 for other in keys if _without_arity(other) == displayed) > 1:
        return key
    return displayed


def _attach(member: ReportedMethod, sources: list[ReportedMethod]) -> ReportedMethod | None:
    """The source method a generated member belongs to: among same-named overloads, the
    last one starting before the member, else the first."""
    if not sources:
        return None
    line = member.first_line
    before = [
        source
        for source in sources
        if line is not None and source.first_line is not None and source.first_line <= line
    ]
    if before:
        return max(before, key=lambda source: source.first_line or 0)
    return sources[0]


def _overload_parameters(
    head: ReportedMethod, overloads: list[ReportedMethod]
) -> tuple[str, ...]:
    """The coarsest form of ``head``'s parameter types that no other overload shares:
    ``(List)`` alone, ``(List<int>)`` next to a ``(List<string>)``."""
    signatures = {m.signature for m in overloads}
    for level in range(len(head.parameter_forms)):
        forms = {
            m.parameter_forms[min(level, len(m.parameter_forms) - 1)]
            for m in {m.signature: m for m in overloads}.values()
        }
        if len(forms) == len(signatures):
            return head.parameter_forms[level]
    return head.signature


def _merged_coverage(members: list[ReportedMethod]) -> tuple[float, int, int]:
    if len(members) == 1:
        only = members[0]
        return only.line_rate, only.covered, only.total
    # Lines listed by several members (a line shared by two lambdas) count once; a
    # member reported with counters only adds them.
    hits: dict[int, int] = {}
    covered = total = 0
    for member in members:
        if member.line_hits:
            for number, count in member.line_hits.items():
                hits[number] = max(count, hits.get(number, 0))
        else:
            covered += member.covered
            total += member.total
    covered += sum(1 for count in hits.values() if count > 0)
    total += len(hits)
    return (covered / total if total else 0.0), covered, total


def merge_methods(
    filename: str,
    methods: list[ReportedMethod],
    *,
    qualified: bool,
    constructors: frozenset[str] | set[str],
) -> list[FunctionCoverage]:
    """One function per source method of a file, generated members merged into it.

    ``qualified``: a unique method is named ``Class.method`` (JaCoCo) rather than
    ``method`` (coverlet). Functions come in the order of their first report method.
    """
    sources: dict[tuple[str, str], list[ReportedMethod]] = {}
    by_class: dict[str, list[ReportedMethod]] = {}
    # One representative per state machine: an ``async`` method coverlet lists only
    # through its machine, each overload with its own.
    machines: dict[tuple[str, str], dict[str, ReportedMethod]] = {}
    for method in methods:
        if not method.generated:
            sources.setdefault((method.key, method.name), []).append(method)
            by_class.setdefault(method.key, []).append(method)
        elif method.machine and method.name:
            machines.setdefault((method.key, method.name), {}).setdefault(method.machine, method)

    members: dict[int, list[ReportedMethod]] = {}
    heads: list[ReportedMethod] = []
    for method in methods:
        head = method
        if method.generated:
            # A member whose name does not tell its source method (``lambda$null$0``)
            # belongs to the last method of its class starting before it. A named one
            # without a source method (an ``async`` method coverlet lists only through
            # its state machine) is a function of that name, one per machine, never
            # attached to a same-named source method; its lambdas go to the overload,
            # ordinary or listed through its machine, that starts last before them.
            own_machines = machines.get((method.key, method.name), {})
            if method.machine and method.machine in own_machines:
                head = own_machines[method.machine]
            elif method.name:
                candidates = [*sources.get((method.key, method.name), []), *own_machines.values()]
                head = _attach(method, candidates) or method
            else:
                head = _attach(method, by_class.get(method.key, [])) or method
        if id(head) not in members:
            members[id(head)] = []
            heads.append(head)
        members[id(head)].append(method)

    # A bare name (coverlet) shared by two classes of the file is qualified with its
    # class: ``A.Run`` and ``B.Run`` stay two functions.
    owners_by_name: dict[str, set[str]] = {}
    # Two classes of one short name (``A.Job`` and ``B.Job`` in two namespaces of a
    # file) are displayed with their full name; any other keeps its short name.
    keys_by_owner: dict[str, set[str]] = {}
    for head in heads:
        owners_by_name.setdefault(head.name, set()).add(head.key)
        keys_by_owner.setdefault(head.owner, set()).add(head.key)

    # Java allows a method named after its class: ``Cart.Cart`` is then two functions.
    named: dict[tuple[str, bool], list[ReportedMethod]] = {}
    # Machine heads under each name: two of them are two functions, never merged.
    machine_heads: dict[str, list[ReportedMethod]] = {}
    for head in heads:
        own_machines = list(machines.get((head.key, head.name), {}).values())
        overloads = sources.get((head.key, head.name), [])
        if len(own_machines) > 1 or (own_machines and overloads):
            overloads = overloads + own_machines
        owner = _displayed_key(head.key, keys_by_owner[head.owner]) if len(keys_by_owner[head.owner]) > 1 else head.owner
        if head.name in constructors:
            display, always_qualified = head.owner.rsplit(".", 1)[-1], True
        elif head.name in _STATIC_INITIALIZERS:
            display, always_qualified = _STATIC_NAME, True
        else:
            display = head.name or _UNKNOWN_NAME
            always_qualified = qualified or len(owners_by_name[head.name]) > 1
        if len({m.signature for m in overloads}) > 1:
            name = f"{owner}.{display}({', '.join(_overload_parameters(head, overloads))})"
        else:
            name = f"{owner}.{display}" if always_qualified else display
        if head.machine and any(other.machine != head.machine for other in machine_heads.get(name, [])):
            # Overloads whose parameters could not be read in the source: numbered in
            # report order rather than merged.
            name = f"{name}#{len(machine_heads[name]) + 1}"
        if head.machine:
            machine_heads.setdefault(name.split("#", 1)[0], []).append(head)
        named.setdefault((name, head.name in constructors), []).extend(members[id(head)])

    results: list[FunctionCoverage] = []
    for (name, _), group in named.items():
        line_rate, covered, total = _merged_coverage(group)
        results.append(FunctionCoverage(filename, name, line_rate, covered, total))
    return results


CSHARP_CONSTRUCTORS = frozenset(_CS_CONSTRUCTORS)
JAVA_CONSTRUCTORS = frozenset(_JAVA_CONSTRUCTORS)
