"""Deterministic, read-only graph projection of an already authorized asset inventory."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import PurePosixPath
import re
import sqlite3

from asset_policy import AssetError
from i18n_orchestrator import _

TIMES = ("observed_at", "recorded_at", "verified_at", "review_after", "updated_at")
RELATIONS = {"declared:deliverables": "declares_deliverable", "declared:evidence": "declares_evidence",
             "case-id": "mentions_case", "legacy-id": "mentions_case", "link": "links_to",
             "wikilink": "links_to", "mention": "relates_to"}
SCHEMA = """
CREATE TABLE graph_nodes(
 node_id TEXT PRIMARY KEY, kind TEXT, subtype TEXT, title TEXT, summary TEXT, status TEXT, sensitivity TEXT,
 source_path TEXT, provider TEXT, observed_at TEXT, recorded_at TEXT, verified_at TEXT, review_after TEXT,
 updated_at TEXT, meta_json TEXT);
CREATE INDEX graph_filter ON graph_nodes(kind,status,sensitivity);
CREATE TABLE graph_edges(
 src TEXT, dst TEXT, relation TEXT, origin TEXT, evidence_raw TEXT, evidence_kind TEXT, inferred INTEGER,
 created_at TEXT, invalidated_at TEXT, PRIMARY KEY(src,dst,relation,evidence_kind,evidence_raw));
CREATE INDEX graph_inbound ON graph_edges(dst,relation);
"""
CJK = re.compile(r"[\u3400-\u9fff]+")
PRIVATE_FIELDS = ("node_id", "kind", "status", "sensitivity")


def _search_table(db):
    try:
        db.execute("CREATE VIRTUAL TABLE fts_nodes USING fts5(node_id,title,summary,tags,aliases,grams)")
        return "fts5"
    except sqlite3.OperationalError as exc:
        if "no such module" not in str(exc).lower():
            raise
        db.execute("CREATE TABLE fts_nodes(node_id TEXT PRIMARY KEY,title TEXT,summary TEXT,tags TEXT,aliases TEXT,grams TEXT)")
        return "scan"


def _grams(text):
    return " ".join(word[i:i+2] for word in CJK.findall(text) for i in range(len(word) - 1))


def _strings(value):
    if isinstance(value, str):
        return [value] if value else []
    return [s for s in value if isinstance(s, str) and s] if isinstance(value, list) else []


def _date(value):
    if not isinstance(value, str):
        return ""
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value
    except ValueError:
        return ""


def mask_record(boundary, path, kind, front):
    """Redact both references by file name and references by declared ID."""
    entry = PurePosixPath(path)
    boundary.mask(entry.stem if kind == "memory" else entry.parent.name)
    identity = front.get("id")
    if isinstance(identity, str):
        boundary.mask(identity)


def public_boundary(inv):
    """Use only already classified records, including for labels outside the graph."""
    public = inv.boundary.copy()
    for path, level in inv.levels.items():
        if level != "shared":
            public.deny(path)
            if path in inv.records:
                mask_record(public, path, inv.records[path], inv.fronts.get(path, {}))
    for path, level in inv.case_levels.items():
        if level != "shared":
            public.deny(path)
            public.mask(PurePosixPath(path).name)
    return public


def sensitive_identity(boundary, kind, key, path):
    # Document IDs are constructed solely from the registered source. Other
    # nodes can have independently declared identifiers, including record IDs.
    if kind == "document" and key == "doc:" + path:
        return boundary.sensitive_source(path)
    return boundary.sensitive_text(path) or boundary.sensitive_text(key)


def build(db, registry):
    inv = registry["inventory"]
    project = inv.project
    files = registry["files"]
    db.executescript(SCHEMA)
    backend = _search_table(db)
    db.execute("INSERT INTO meta VALUES ('search_backend', ?)", (backend,))
    nodes, paths, ids, edges = {}, {}, {}, set()
    public = public_boundary(inv)

    def edge(src, dst, relation, evidence, raw="", origin="declared", inferred=False):
        if src in nodes and dst in nodes and src != dst:
            # Even a shared-to-shared link can quote a restricted path in its fragment.
            if nodes[src][6] == nodes[dst][6] == "shared" and ("#" in raw or public.sensitive_text(raw)):
                raw = ""
            edges.add((src, dst, relation, origin, raw, evidence, int(inferred), "", ""))

    def node(key, kind, subtype, path, level, title, *, provider="assets", front=None, status="", updated=""):
        if key in nodes:
            raise AssetError(_("图索引中存在重复编号，请检查项目记录"), "duplicate-id")
        front = front or {}
        # A shared node’s ID and source path are themselves public fields.
        if level == "shared" and sensitive_identity(public, kind, key, path):
            if inv.mode == "exclude":
                return
            level = "private"
        boundary = public if level == "shared" else inv.boundary

        def clean(text):
            return text if isinstance(text, str) and not boundary.sensitive_text(text) else ""

        # The registered fallback filename has already passed the source check.
        own_name = kind == "document" and level == "shared" and title == files[path]["name"]
        title = clean(front.get("title")) or (title if own_name else clean(title))
        summary = clean(front.get("summary")) or clean(front.get("description")) or clean(front.get("goal"))
        metadata = {name: [v[:128] for v in _strings(front.get(name))[:64] if clean(v)]
                    for name in ("tags", "aliases")}
        metadata["classification"] = level
        for name in ("confidence", "review_status"):
            if clean(front.get(name)):
                metadata[name] = front[name][:64]
        dates = {name: _date(front.get(name)) for name in TIMES}
        dates["recorded_at"] = dates["recorded_at"] or _date(front.get("created"))
        dates["updated_at"] = dates["updated_at"] or _date(updated)
        sensitivity = "shared" if level == "shared" else "private"
        state = clean(front.get("status")) or clean(status)
        nodes[key] = (key, kind, clean(subtype), title[:200], summary[:320], "" if public.sensitive_text(state) else state,
                      sensitivity, path, "builtin:" + provider, *dates.values(), json.dumps(metadata, ensure_ascii=False))
        if path:
            paths[path] = key
        for tag in metadata["tags"]:
            topic = "topic:" + tag.casefold()
            if topic not in nodes or (nodes[topic][6] == "private" and sensitivity == "shared"):
                nodes.pop(topic, None)
                node(topic, "topic", "tag", "", sensitivity, tag)
            edge(key, topic, "tagged_as", "tags", tag)

    owners = {}
    for cid, item in sorted(registry["containers"].items()):
        if item["kind"] == "case":
            path = f"{project.case_root}/{cid}/CASE.md"
            identity = item["graph_id"]
            key = "case:" + identity
            node(key, "container", "case", path, item["sensitivity"], item["title"], front=inv.fronts[path])
            ids[identity] = key
        else:
            key = "container:" + cid
            level = "shared" if any(row["container"] == cid and row["sensitivity"] == "shared"
                                    for row in files.values()) else "private"
            node(key, "container", "project", cid, level, item["title"])
        owners[cid] = key

    for path, kind in sorted(inv.records.items()):
        front = inv.fronts.get(path, {})
        identity = front.get("id")
        if not isinstance(identity, str) or not identity or "/" in identity or inv.sensitive_text(identity):
            continue
        key = ("mem:" if kind == "memory" else "sop:") + identity
        node(key, kind, front.get("type", ""), path, inv.levels[path], front.get("description", identity),
             front=front, provider=kind)
        ids[identity] = key

    for path, item in sorted(files.items()):
        if path in paths:
            continue
        key = "doc:" + path
        updated = datetime.fromtimestamp(item["mtime_ns"] / 1e9, timezone.utc).isoformat()
        node(key, "document", item["role"], path, item["sensitivity"], item["title"] or item["name"],
             front=inv.fronts.get(path), updated=updated)
        edge(owners.get(item["container"]), key, "contains", "directory", origin="deterministic")

    for src, dst, kind, raw, guessed in inv.evidence:
        inferred = guessed or kind == "mention" or (kind == "case-id" and ids.get(raw) != paths.get(dst))
        edge(paths.get(src), paths.get(dst.rstrip("/")), RELATIONS[kind], kind, raw,
             "declared" if kind.startswith("declared") else "deterministic", inferred)
    for path, front in sorted(inv.fronts.items()):
        src = paths.get(path)
        if not src:
            continue
        for field in ("sources", "supported_by", "conflicts_with", "supersedes", "relates_to", "sop"):
            for value in _strings(front.get(field)):
                target = value.split("#", 1)[0].removeprefix("./")
                if field == "sop":
                    target = "sop:" + target.split("@", 1)[0]
                relative = (PurePosixPath(path).parent / target).as_posix()
                if inv.sensitive_text(value):
                    if field == "sop":
                        continue
                    dst = paths.get(inv.shared_target(value, (target, relative), paths))
                else:
                    dst = target if target in nodes else paths.get(target) or ids.get(target) or paths.get(relative)
                relation = {"sources": "supported_by", "sop": "relates_to"}.get(field, field)
                edge(src, dst, relation, field, value)

    db.executemany("INSERT INTO graph_nodes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", nodes.values())
    db.executemany("INSERT INTO graph_edges VALUES (?,?,?,?,?,?,?,?,?)", sorted(edges))
    for row in nodes.values():
        meta = json.loads(row[-1])
        fields = (row[3], row[4], " ".join(meta["tags"]), " ".join(meta["aliases"]))
        db.execute("INSERT INTO fts_nodes VALUES (?,?,?,?,?,?)", (row[0], *fields, _grams(" ".join(fields))))


def private_id(key):
    return "private:" + hashlib.sha256(key.encode()).hexdigest()[:24]


def _candidates(db, backend, terms, include_private, alternatives):
    """AND across terms, OR within a synonym group. Never match a masked field."""
    if isinstance(terms, str):
        terms = [terms]
    groups = alternatives or [[word] for term in terms for word in term.split()]
    if not groups:
        yield from db.execute("SELECT * FROM graph_nodes ORDER BY node_id")
        return
    sql = "SELECT * FROM graph_nodes WHERE "
    sql += "1" if include_private else "sensitivity='shared'"
    groups = [[phrase.casefold().split() for phrase in group if phrase.strip()] for group in groups]
    if backend == "fts5" and all(group for group in groups) and all(
            w.isalnum() and (not CJK.search(w) or (len(w) >= 2 and CJK.fullmatch(w)))
            for group in groups for phrase in group for w in phrase):
        def match(w):
            return 'grams:"' + _grams(w) + '"' if CJK.fullmatch(w) else '"' + w + '"'

        query = " AND ".join("(" + " OR ".join(" AND ".join(map(match, phrase)) for phrase in group)
                             + ")" for group in groups)
        yield from db.execute(sql + " AND node_id IN (SELECT node_id FROM fts_nodes WHERE fts_nodes MATCH ?)"
                              " ORDER BY node_id", (query,))
        return
    for row in db.execute(sql + " ORDER BY node_id"):
        meta = json.loads(row["meta_json"])
        text = " ".join([row["node_id"], row["title"], row["summary"], *meta["tags"], *meta["aliases"]]).casefold()
        if all(any(all(word in text for word in phrase) for phrase in group) for group in groups):
            yield row


def _instant(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def snapshot(db, meta, include_private, terms, *, kind=None, status=None, sensitivity=None,
             time_field="updated_at", since=None, until=None, alternatives=None,
             max_nodes=None, max_edges=None, with_edges=True, count_broken=False):
    if time_field not in TIMES or any(d is not None and not _date(d) for d in (since, until)):
        raise AssetError(_("图索引时间字段或日期无效"), "invalid-request")
    start = _instant(since) if since else None
    end = _instant(until) if until else None
    if end and len(until) == 10:
        end = end.replace(hour=23, minute=59, second=59, microsecond=999999)
    authorized = include_private is True
    backend = meta["search_backend"]
    truncated = False
    output, ids, restricted = [], {}, set()
    for row in _candidates(db, backend, terms, authorized, alternatives):
        key = row["node_id"]
        if any(value is not None and row[name] != value
               for name, value in (("kind", kind), ("status", status), ("sensitivity", sensitivity))):
            continue
        hidden = not authorized and row["sensitivity"] != "shared"
        if since or until:
            value = row[time_field]
            if hidden or not value or (start and _instant(value) < start) or (end and _instant(value) > end):
                continue
        if max_nodes is not None and len(output) >= max_nodes:
            truncated = True
            break
        if hidden:
            restricted.add(key)
            item = {field: row[field] for field in PRIVATE_FIELDS}
            item["node_id"] = private_id(key)
        else:
            item = dict(row)
            item["meta"] = json.loads(item.pop("meta_json"))
        ids[key] = item["node_id"]
        output.append(item)
    edges = []
    sql = "SELECT * FROM graph_edges ORDER BY src,dst,relation,evidence_kind,evidence_raw"
    for row in db.execute(sql) if with_edges and not truncated else ():
        src, dst = row["src"], row["dst"]
        if src not in ids or dst not in ids:
            continue
        if max_edges is not None and len(edges) >= max_edges:
            truncated = True
            break
        item = dict(row, src=ids[src], dst=ids[dst])
        if src in restricted or dst in restricted:
            item.pop("evidence_raw")
        edges.append(item)
    visibility = "private" if authorized else "default"
    # Do not disclose private path ordering via otherwise opaque identifiers.
    output.sort(key=lambda n: n["node_id"])
    edges.sort(key=lambda e: (e["src"], e["dst"], e["relation"], e["evidence_kind"]))
    result = {"nodes": output, "edges": edges, "visibility": visibility, "private_mode": meta["private_mode"],
              "fingerprint": meta["fingerprint"], "cache_key": meta["fingerprint"] + ":" + visibility,
              "search_backend": backend}
    if max_nodes is not None or max_edges is not None:
        result["truncated"] = truncated
    if count_broken:
        # Only an aggregate, never broken.raw or paths from the human ledger.
        result["broken_count"] = db.execute(
            "SELECT count(*) FROM broken b JOIN graph_nodes n ON b.src=n.source_path "
            "WHERE n.sensitivity='shared' OR ?", (authorized,)).fetchone()[0]
    return result
