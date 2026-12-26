"""Bounded read-only queries. Only assets.graph_snapshot may supply graph data."""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
import json
import sqlite3

import asset_graph
import assets
from i18n_orchestrator import _

KINDS = ("container", "document", "memory", "sop", "topic")
LINEAGE = {"supported_by", "supersedes", "conflicts_with"}
RELATIONS = LINEAGE | set(asset_graph.RELATIONS.values()) | {"contains", "tagged_as"}
DIRECTIONS = ("in", "out", "both")
MAX_NODES, MAX_EDGES = 10000, 50000
MAX_VISITS, MAX_STEPS = 4096, 20000
MAX_RESULTS, MAX_EVIDENCE = 100, 200
MAX_BYTES = 128 * 1024


def _require(condition):
    if not condition:
        raise assets.AssetError(_("图查询参数无效，请查看 --help"), "invalid-request")


def _text(value, size=1024):
    return isinstance(value, str) and 0 < len(value) <= size and value.strip() and value.isprintable()


def matching_lines(text, terms, *, references=None):
    """Select complete numbered lines from caller-authorized text, without touching the index or files.

    Terms are literal alternatives. An explicit reference list requires a second
    literal match on the same line. An empty allowlist cannot expand the search.
    """
    def literals(values):
        _require(isinstance(values, (list, tuple)) and all(_text(x, 4096) for x in values))
        return tuple(dict.fromkeys(values))

    _require(isinstance(text, str))
    words = literals(terms)
    _require(words)
    anchors = None if references is None else literals(references)
    for number, line in enumerate(text.splitlines(), 1):
        if any(word in line for word in words) and (anchors is None or any(ref in line for ref in anchors)):
            yield number, line


def _snapshot(project, include_private, refresh, **options):
    _require(type(include_private) is bool and type(refresh) is bool)
    try:
        graph = assets.graph_snapshot(project, include_private=include_private, refresh=refresh,
                                      max_nodes=MAX_NODES, max_edges=MAX_EDGES, **options)
    except assets.AssetError as exc:
        if exc.code == "invalid-request":
            _require(False)
        raise assets.AssetError(_("图索引不可用，请检查配置和台账状态"), exc.code) from exc
    except (OSError, ValueError, TypeError, KeyError, OverflowError, sqlite3.Error) as exc:
        raise assets.AssetError(_("图索引不可用，请检查配置和台账状态"), "index-error") from exc
    return graph


def _result(graph, operation):
    result = {key: graph[key] for key in ("visibility", "private_mode", "cache_key", "search_backend")}
    result.update(operation=operation, truncated=graph["truncated"], outcome="ok")
    if graph["truncated"]:
        # A partial adjacency list cannot certify a shortest path, a miss, or a count.
        result["outcome"] = "graph_limit"
    return result


def _size(data):
    return len(json.dumps(data, ensure_ascii=False, indent=2).encode())


def _entry_size(item):
    # Six extra spaces per line inside the CLI envelope's data.nodes or data.edges.
    encoded = json.dumps(item, ensure_ascii=False, indent=2).encode()
    return len(encoded) + 6 * (1 + encoded.count(b"\n")) + 2


def _node(row):
    if "title" not in row:
        return dict(row, title="[redacted:private]", summary="[redacted:private]")
    return {k: v for k, v in row.items() if v and k != "meta"} | {
        k: v for k, v in row["meta"].items() if v and k in ("confidence", "review_status")
    }


def overview(project, *, include_private=False, refresh=True):
    graph = _snapshot(project, include_private, refresh, count_broken=True)
    result = _result(graph, "overview")
    if result["truncated"]:
        return result
    rows = graph["nodes"]
    degrees = defaultdict(set)
    conflicts = set()
    for edge in graph["edges"]:
        a, b = edge["src"], edge["dst"]
        degrees[a].add(b)
        degrees[b].add(a)
        if edge["relation"] == "conflicts_with":
            conflicts.update((a, b))
    now = datetime.now(timezone.utc)
    due, conflicting, states = [], [], Counter()
    for node in rows:
        key = node["node_id"]
        if node.get("subtype") == "case" and node["kind"] == "container":
            state = node["status"]
            states[state if state in assets.STATUS_ORDER else "other"] += 1
        if node["kind"] == "memory":
            if node.get("review_after") and asset_graph._instant(node["review_after"]) <= now:
                due.append(key)
            if key in conflicts or node.get("subtype") == "conflict":
                conflicting.append(key)
    result.update(counts=dict(Counter(n["kind"] for n in rows)), edge_count=len(graph["edges"]),
                  redacted_count=sum("title" not in n for n in rows), case_status=dict(states),
                  broken_count=graph["broken_count"], due_count=len(due), conflict_count=len(conflicting),
                  hubs=[], due=[], conflicts=[])
    hubs = [{"node_id": k, "degree": len(degrees[k])}
            for k in sorted(degrees, key=lambda k: (-len(degrees[k]), k))]
    for name, items in (("hubs", hubs), ("due", due), ("conflicts", conflicting)):
        for item in items[:5]:
            result[name].append(item)
            if _size(result) > 3500:
                result[name].pop()
        if len(items) > len(result[name]):
            result["truncated"] = True
    return result


def _limit(limit):
    _require(type(limit) is int and 1 <= limit <= MAX_RESULTS)


def search(project, query="", *, kind=None, status=None, sensitivity=None, updated_after=None,
           limit=10, include_private=False, refresh=True):
    _limit(limit)
    _require(kind is None or kind in KINDS)
    _require(sensitivity in (None, "shared", "private"))
    _require(status is None or _text(status, 128))
    _require(updated_after is None or _text(updated_after, 64))
    _require(query == "" or _text(query, 256))
    _require(query or kind or status or sensitivity or updated_after)
    graph = _snapshot(project, include_private, refresh, terms=(query,) if query else (), synonyms=True,
                      kind=kind, status=status, sensitivity=sensitivity, since=updated_after, with_edges=False)
    result = _result(graph, "search")
    result["nodes"] = []
    if result["truncated"]:
        return result

    def score(node):
        value = assets.ROLE_SCORE.get(node.get("subtype"), 0) if node["kind"] == "document" else 0
        value += {"active": 2, "waiting": 1}.get(node["status"], 0)
        if query:
            word = query.casefold()
            title = node["title"].casefold()
            if word in (title, node["node_id"].casefold()):
                value += 10
            elif word in title:
                value += 5
            elif word in node["node_id"].casefold():
                value += 3
        return value

    ranked = sorted(graph["nodes"], key=lambda n: (-score(n), n["node_id"]))
    result["total"] = len(ranked)
    remaining = MAX_BYTES - 1024  # reserve the CLI envelope and result metadata
    for row in ranked[:limit]:
        item = dict(_node(row), score=score(row))
        remaining -= _entry_size(item)
        if remaining < 0:
            break
        result["nodes"].append(item)
    result["truncated"] = len(result["nodes"]) < len(ranked)
    if not ranked:
        result["outcome"] = "empty"
    return result


def _adjacency(edges, relations, direction):
    adjacent = defaultdict(list)
    for index, edge in enumerate(edges):
        if relations and edge["relation"] not in relations:
            continue
        a, b = edge["src"], edge["dst"]
        if direction != "in":
            adjacent[a].append((b, index))
        if direction != "out":
            adjacent[b].append((a, index))
    return adjacent


def _walk(project, operation, seeds, *, depth, relations, direction, limit, include_private, refresh, dst=None):
    _limit(limit)
    _require(isinstance(seeds, (list, tuple)) and 1 <= len(seeds) <= 16 and all(_text(k, 4096) for k in seeds))
    seeds = list(dict.fromkeys(seeds))
    _require(len(seeds) <= limit and direction in DIRECTIONS)
    _require(isinstance(relations, (list, tuple, set)) and len(relations) <= len(RELATIONS)
             and all(isinstance(r, str) and r in RELATIONS for r in relations))
    graph = _snapshot(project, include_private, refresh)
    result = _result(graph, operation)
    result.update(nodes=[], edges=[])
    if result["truncated"]:
        return result
    nodes = {n["node_id"]: n for n in graph["nodes"]}
    if include_private:
        # A caller may have obtained the opaque ID before receiving one-time consent.
        aliases = {asset_graph.private_id(k): k for k, n in nodes.items() if n["sensitivity"] == "private"}
        seeds = list(dict.fromkeys(aliases.get(k, k) for k in seeds))
        dst = aliases.get(dst, dst)
    if any(key not in nodes for key in seeds) or (dst is not None and dst not in nodes):
        raise assets.AssetError(_("当前图中找不到指定节点"), "not-found")
    adjacent = _adjacency(graph["edges"], relations, direction)
    # One queue for all seeds. Parent edges retain their original orientation.
    queue = deque(seeds)
    distance = dict.fromkeys(seeds, 0)
    parent, evidence = {}, {}
    steps = 0
    while queue and dst not in distance:
        key = queue.popleft()
        if distance[key] >= depth:
            continue
        for other, index in adjacent[key]:
            steps += 1
            if steps > MAX_STEPS or (dst is None and index not in evidence and len(evidence) >= MAX_EVIDENCE):
                result["truncated"] = True
                break
            if other not in distance:
                if len(distance) >= (limit if dst is None else MAX_VISITS):
                    result["truncated"] = True
                    break
                distance[other] = distance[key] + 1
                parent[other] = (key, index)
                queue.append(other)
            if dst is None:
                evidence[index] = None
            elif other == dst:
                break
        if result["truncated"]:
            break
    if dst is not None:
        if dst not in distance:
            result["outcome"] = "traversal_limit" if result["truncated"] else "no_path"
            return result
        result["hops"] = distance[dst]
        keys, indices = [dst], []
        while keys[-1] in parent:
            key, index = parent[keys[-1]]
            keys.append(key)
            indices.append(index)
        keys.reverse()
        indices.reverse()
        result["truncated"] = len(keys) > limit
        keys, indices = keys[:limit], indices[:limit-1]
    else:
        keys, indices = list(distance), list(evidence)

    remaining = MAX_BYTES - 1024  # reserve the CLI envelope and result metadata
    returned, reserved = set(), set()
    for key in keys:
        item = dict(_node(nodes[key]), depth=distance[key])
        cost = _entry_size(item)
        # A long title or summary must not crowd out the edge that led to this node.
        if key in parent:
            index = parent[key][1]
            cost += _entry_size(graph["edges"][index])
        if remaining < cost:
            result["truncated"] = True
            break
        remaining -= cost
        if key in parent:
            reserved.add(index)
        result["nodes"].append(item)
        returned.add(key)
    for index in indices:
        edge = graph["edges"][index]
        if edge["src"] not in returned or edge["dst"] not in returned:
            continue
        if index not in reserved:
            cost = _entry_size(edge)
            if remaining < cost:
                result["truncated"] = True
                continue
            remaining -= cost
        result["edges"].append(edge)
    return result


def neighbors(project, seeds, *, depth=1, relations=(), direction="both", limit=30,
              include_private=False, refresh=True):
    _require(type(depth) is int and 1 <= depth <= 3)
    return _walk(project, "neighbors", [seeds] if isinstance(seeds, str) else seeds, depth=depth,
                 relations=relations, direction=direction, limit=limit, include_private=include_private, refresh=refresh)


def lineage(project, node_id, *, limit=MAX_RESULTS, include_private=False, refresh=True):
    return _walk(project, "lineage", [node_id], depth=MAX_RESULTS, relations=LINEAGE, direction="out",
                 limit=limit, include_private=include_private, refresh=refresh)


def path(project, src, dst, *, direction="both", relations=(), limit=MAX_RESULTS,
         include_private=False, refresh=True):
    _require(_text(dst, 4096))
    return _walk(project, "path", [src], dst=dst, depth=MAX_VISITS, relations=relations, direction=direction,
                 limit=limit, include_private=include_private, refresh=refresh)
