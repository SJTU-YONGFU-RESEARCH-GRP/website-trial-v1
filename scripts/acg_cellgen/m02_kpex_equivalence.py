"""Prove RC and MOS connectivity across extracted netlists with local instance names."""
from collections import Counter, defaultdict
import re


def graph(path):
    lines = []
    for line in path.read_text().splitlines():
        words = line.split()
        if words and words[0] == '+':
            lines[-1].extend(words[1:])
        elif words and not words[0].startswith('*'):
            lines.append(words)
    head, *body, end = lines
    if head[0] != '.SUBCKT' or end != ['.ENDS', head[1]] or len(set(head[2:])) != len(head[2:]):
        raise ValueError('Expected one flat subcircuit')
    colors = {}
    arcs = defaultdict(list)
    def link(a, b, label):
        arcs[a].append((label, b))
        arcs[b].append((label, a))
    def net(name):
        node = ('net', name)
        colors[node] = ('net', name if name in head[2:] or name == '0' else '')
        return node
    for port in head[2:]:
        net(port)
    for name, *fields in body:
        if re.fullmatch('[RC]ext_[0-9]+', name) and len(fields) == 3:
            a, b, value = fields
            link(net(a), net(b), (name[0], value))
        elif re.fullmatch(r'X\$[0-9]+', name) and len(fields) > 5:
            device = ('device', name)
            if device in colors:
                raise ValueError('Duplicate extracted MOS instance')
            colors[device] = ('device', fields[4], *sorted(fields[5:]))
            for terminal, name in enumerate(fields[:4]):
                link(device, net(name), ('pin', str(terminal)))
        else:
            raise ValueError('Unsupported extracted element: ' + name)
    return (head[1], sorted(head[2:])), colors, arcs


def equivalent(left, right):
    h1, c1, a1 = graph(left)
    h2, c2, a2 = graph(right)
    if h1 != h2:
        return False
    while Counter(c1.values()) == Counter(c2.values()):
        if len(set(c1.values())) == len(c1):
            # With an unambiguous node mapping, compare every edge, label and multiplicity.
            def edges(colors, adj):
                return Counter((colors[n], tag, colors[m]) for n in colors for tag, m in adj[n])
            return edges(c1, a1) == edges(c2, a2)
        palette = {}
        def refine(colors, adj):
            output = {}
            for n, old in colors.items():
                key = (old, tuple(sorted((label, colors[m]) for label, m in adj[n])))
                output[n] = palette.setdefault(key, len(palette))
            return output
        n1, n2 = refine(c1, a1), refine(c2, a2)
        if len(set(n1.values())) == len(set(c1.values())):
            if Counter(n1.values()) != Counter(n2.values()):
                return False
            raise ValueError('Ambiguous extracted node mapping')
        c1, c2 = n1, n2
    return False
