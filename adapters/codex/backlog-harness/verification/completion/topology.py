"""Finite-state reachability and universal termination for a guarded work-item model."""
import csv
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

ENDPOINTS = {"Completed", "UserAction"}
MANUAL = {"human", "control", "operator"}
POLICIES = {"normal": {"operator"}, "automatic": MANUAL, "assisted": set()}
PASSES = 4
REPLACEMENTS = 2
ACTIONS = {"keep", "spend", "empty", "retry", "noretry", "clearworker", "reset", "rearm"}


class State(NamedTuple):
    phase: str
    passes: int = PASSES
    replacements: int = REPLACEMENTS

    def label(self):
        if self.phase in ENDPOINTS:
            return self.phase
        return f"{self.phase}[{self.passes},{self.replacements}]"


@dataclass(frozen=True)
class Rule:
    source: str
    target: str
    mode: str
    actor: str
    counter: str
    guard: str
    implementation: str
    test: str

    def apply(self, state):
        p, r = state.passes, state.replacements
        if self.counter == "spend":
            if not p:
                return None
            p -= 1
        elif self.counter == "empty" and p:
            return None
        elif self.counter == "retry":
            if not r:
                return None
            r -= 1
        elif self.counter == "noretry" and r:
            return None
        elif self.counter == "reset":
            p, r = PASSES, REPLACEMENTS
        elif self.counter == "clearworker":
            r = REPLACEMENTS
        elif self.counter == "rearm":
            p = PASSES
        if self.target in ENDPOINTS:
            return State(self.target)
        return State(self.target, p, r)


def read_rules(path):
    with Path(path).open() as stream:
        rules = [Rule(**row) for row in csv.DictReader(stream, delimiter="\t")]
    if len(rules) != len(set(rules)):
        raise ValueError("Duplicate transition")
    for rule in rules:
        if (not all(vars(rule).values()) or rule.source in ENDPOINTS or rule.counter not in ACTIONS
                or rule.mode not in {"both", "count", "observer"}
                or rule.actor not in MANUAL | {"harness", "provider", "worker", "watchdog", "integrator"}):
            raise ValueError(f"Invalid transition: {rule}")
    return rules


def expand(rules, mode, policy):
    """Only reachable product states. Guard text denotes observable possible outcomes."""
    by_phase = defaultdict(list)
    for index, rule in enumerate(rules, start=1):
        if rule.mode in {"both", mode} and rule.actor not in POLICIES[policy]:
            by_phase[rule.source].append((index, rule))
    start = State("Intake")
    queue = deque([start])
    graph = {start: {}}
    while queue:
        here = queue.popleft()
        for index, rule in by_phase[here.phase]:
            target = rule.apply(here)
            if target is None:
                continue
            graph[here].setdefault(target, []).append(index)
            if target not in graph:
                graph[target] = {}
                queue.append(target)
    return graph


def paths(graph, starts):
    """Shortest discovery tree. A predecessor of None identifies a root."""
    parents = dict.fromkeys(starts)
    queue = deque(parents)
    while queue:
        here = queue.popleft()
        for nxt in sorted(graph[here]):
            if nxt not in parents:
                parents[nxt] = here
                queue.append(nxt)
    return parents


def trace(parents, node):
    result = [node]
    while parents[node] is not None:
        node = parents[node]
        result.append(node)
    return result[::-1]


def components(graph):
    """Kosaraju's algorithm. Iterative traversal also handles deep wait chains."""
    order, seen = [], set()
    for root in sorted(graph):
        if root in seen:
            continue
        seen.add(root)
        stack = [(root, iter(graph[root]))]
        while stack:
            node, edges = stack[-1]
            successor = next(edges, None)
            if successor is None:
                order.append(node)
                stack.pop()
            elif successor not in seen:
                seen.add(successor)
                stack.append((successor, iter(graph[successor])))
    reverse = {node: [] for node in graph}
    for node, successors in graph.items():
        for nxt in successors:
            reverse[nxt].append(node)
    seen.clear()
    for node in reversed(order):
        if node in seen:
            continue
        group = set()
        stack = [node]
        seen.add(node)
        while stack:
            here = stack.pop()
            group.add(here)
            for pred in reverse[here]:
                if pred not in seen:
                    seen.add(pred)
                    stack.append(pred)
        yield group


def analyze(graph, terminals):
    """May = predecessors of endpoints. Must = least all-successors fixed point."""
    reverse = {node: [] for node in graph}
    remaining = {}
    for node, edges in graph.items():
        remaining[node] = len(edges)
        for nxt in edges:
            reverse[nxt].append(node)
    may = set(paths(reverse, terminals))
    must = set(terminals)
    queue = deque(terminals)
    while queue:
        for pred in reverse[queue.popleft()]:
            remaining[pred] -= 1
            if remaining[pred] == 0 and pred not in must:
                must.add(pred)
                queue.append(pred)
    sinks = {node for node, edges in graph.items() if not edges and node not in terminals}
    cycles = [c for c in components(graph) if len(c) > 1 or next(iter(c)) in graph[next(iter(c))]]
    return may, must, sinks, cycles


def cycle_through(graph, group, node):
    """One actual closed walk, including a returning edge in the same component."""
    inside = {n: sorted(set(graph[n]) & group) for n in group}
    for successor in inside[node]:
        if successor == node:
            return [node, node]
    successor = inside[node][0]
    return [node, *trace(paths(inside, [successor]), node)]
