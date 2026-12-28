"""Readable function names for coverlet (C#) and JaCoCo (Java) reports.

Compilers write methods that do not exist in the source code: the ``MoveNext`` of an
``async`` or iterator method's state machine (``<ComputeAsync>d__2``), lambdas
(``<Run>b__1_0``, ``lambda$total$0``), local functions (``<Run>g__Priced|4_1``). Each one
is attached to the source method it comes from, and their lines are merged.

A method keeps its report name when it is unique in its class (``compute`` in C#,
``Pricing.compute`` in Java; ``Pricing.compute`` in C# too when another class of the
file has a ``compute``); overloads are shown ``Class.method(TypeA, TypeB)`` with
the simple types of their signature. Constructors are named after their class in both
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
_JAVA_LAMBDA = re.compile(r"^lambda\$(?P<method>[^$]+)\$\d+$")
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
    """Name in the report, or of the source method for a generated member."""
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


def csharp_parameters(signature: str | None) -> tuple[str, ...]:
    """Simple parameter types of a coverlet ``signature`` (``(System.Int32,System.String)``)."""
    if not signature:
        return ()
    inner = signature.strip()
    if inner.startswith("(") and inner.endswith(")"):
        inner = inner[1:-1]
    return tuple(_csharp_type(part) for part in _split_top_level(inner) if part)


def java_parameters(descriptor: str | None) -> tuple[str, ...]:
    """Simple parameter types of a JVM method descriptor (``(ILjava/lang/String;)V``)."""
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
            simple = body[position + 1 : end].rsplit("/", 1)[-1].replace("$", ".")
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
    two nested classes of the same name in one file keep their methods apart.
    """
    segments = class_name.replace("+", "/").split("/")
    real = [segment for segment in segments if not segment.startswith("<")]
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


def csharp_qualified_owner(class_name: str) -> str:
    """Full name of a coverlet class, generated segments dropped:
    ``Acme.A/Item/<>c`` → ``Acme.A.Item``."""
    segments = class_name.replace("+", "/").split("/")
    real = [segment for segment in segments if not segment.startswith("<")]
    return ".".join(real) if real else class_name


def java_source_method(method: str) -> tuple[str, bool]:
    """Return ``(source method, generated)``: ``lambda$total$0`` → ``("total", True)``."""
    found = _JAVA_LAMBDA.match(method)
    if found is None:
        return method, False
    enclosing = found.group("method")
    return _JAVA_LAMBDA_OWNERS.get(enclosing, enclosing), True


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
    for method in methods:
        if not method.generated:
            sources.setdefault((method.key, method.name), []).append(method)

    members: dict[int, list[ReportedMethod]] = {}
    heads: list[ReportedMethod] = []
    for method in methods:
        head = method
        if method.generated:
            head = _attach(method, sources.get((method.key, method.name), [])) or method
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

    named: dict[str, list[ReportedMethod]] = {}
    for head in heads:
        overloads = {m.parameters for m in sources.get((head.key, head.name), [])}
        owner = head.key if len(keys_by_owner[head.owner]) > 1 else head.owner
        if head.name in constructors:
            display, always_qualified = head.owner.rsplit(".", 1)[-1], True
        elif head.name in _STATIC_INITIALIZERS:
            display, always_qualified = _STATIC_NAME, True
        else:
            display = head.name
            always_qualified = qualified or len(owners_by_name[head.name]) > 1
        if len(overloads) > 1:
            name = f"{owner}.{display}({', '.join(head.parameters)})"
        else:
            name = f"{owner}.{display}" if always_qualified else display
        named.setdefault(name, []).extend(members[id(head)])

    results: list[FunctionCoverage] = []
    for name, group in named.items():
        line_rate, covered, total = _merged_coverage(group)
        results.append(FunctionCoverage(filename, name, line_rate, covered, total))
    return results


CSHARP_CONSTRUCTORS = frozenset(_CS_CONSTRUCTORS)
JAVA_CONSTRUCTORS = frozenset(_JAVA_CONSTRUCTORS)
