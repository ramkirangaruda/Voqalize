"""tools/osm_from_pbf.py must give the same road graph as the Overpass path (fetch_osm.py).

Runs only where the osmium command and pyosmium are installed (the road-data workflow has both)."""

from __future__ import annotations

import gzip
import json
import os
import shutil
import subprocess
import sys
from xml.sax.saxutils import quoteattr

import pytest

from app import roadnet

from .osm_fixture import elements

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

pytestmark = pytest.mark.skipif(shutil.which("osmium") is None, reason="osmium-tool not installed")


def to_osm_xml(els: list[dict]) -> str:
    """Overpass-style elements -> an .osm XML file, with every way node written out."""
    nodes: dict[int, tuple[float, float, dict]] = {}
    for el in els:
        if el["type"] == "way":
            for nid, g in zip(el["nodes"], el["geometry"]):
                nodes.setdefault(nid, (g["lat"], g["lon"], {}))
        else:
            nodes[el["id"]] = (el["lat"], el["lon"], el.get("tags", {}))
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<osm version="0.6" generator="test">']
    for nid in sorted(nodes):
        lat, lon, tags = nodes[nid]
        attrs = f'id="{nid}" version="1" lat="{lat:.7f}" lon="{lon:.7f}"'
        if tags:
            out.append(f"<node {attrs}>")
            out += [f"<tag k={quoteattr(k)} v={quoteattr(str(v))}/>" for k, v in tags.items()]
            out.append("</node>")
        else:
            out.append(f"<node {attrs}/>")
    for el in els:
        if el["type"] != "way":
            continue
        out.append(f'<way id="{el["id"]}" version="1">')
        out += [f'<nd ref="{n}"/>' for n in el["nodes"]]
        out += [f"<tag k={quoteattr(k)} v={quoteattr(str(v))}/>" for k, v in el.get("tags", {}).items()]
        out.append("</way>")
    out.append("</osm>")
    return "\n".join(out)


def test_pbf_path_matches_overpass_path(tmp_path):
    pytest.importorskip("osmium")
    base = elements()
    # Things the PBF path must leave out: a road class we don't route on, and a road outside every box.
    noise = [
        {"type": "way", "id": 50, "nodes": [501, 502], "geometry": [{"lat": 12.95, "lon": 77.60}, {"lat": 12.96, "lon": 77.61}],
         "tags": {"highway": "residential"}},
        {"type": "way", "id": 51, "nodes": [511, 512], "geometry": [{"lat": 20.0, "lon": 80.0}, {"lat": 20.1, "lon": 80.1}],
         "tags": {"highway": "trunk"}},
    ]
    src = tmp_path / "fixture.osm"
    src.write_text(to_osm_xml(base + noise), encoding="utf-8")
    out = tmp_path / "roads.json.gz"
    subprocess.run(
        [sys.executable, os.path.join(ROOT, "tools", "osm_from_pbf.py"), "--regions", "blr", "--pbf", str(src),
         "--cache", str(tmp_path / "cache"), "--out", str(out)],
        check=True,
    )
    got = json.load(gzip.open(out, "rt", encoding="utf-8"))
    want = roadnet.build_graph(base, {})

    def key(g):
        return sorted((e["a"], e["b"], e.get("hw"), e.get("mh"), e.get("toll"), e.get("ow", 0)) for e in g["edges"])

    assert key(got) == key(want)
    assert len(got["points"]) == len(want["points"]) == 1
    assert got["meta"]["regions"] == ["blr"]
