"""A tiny stand-in for Overpass output, around Bengaluru: a direct trunk road from Peenya to
Hosur that has a 3.5 m underpass, and a longer detour that has none."""

P = (13.0285, 77.5197)  # Peenya
Q = (12.9170, 77.6230)  # Silk Board
M = (12.8300, 77.7200)  # beyond the underpass
R = (12.9500, 77.8000)  # the detour
H = (12.7409, 77.8253)  # Hosur


def way(wid, nodes, coords, **tags):
    return {
        "type": "way", "id": wid, "nodes": nodes,
        "geometry": [{"lat": c[0], "lon": c[1]} for c in coords], "tags": tags,
    }


def mid(a, b, f=0.5):
    return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)


def elements(extra=()):
    els = [
        way(1, [1, 2], [P, Q], highway="trunk", ref="NH 44", name="Tumkur Road"),
        way(2, [2, 3], [Q, M], highway="trunk", ref="NH 44", maxheight="3.5", bridge="yes"),
        way(3, [3, 5], [M, H], highway="trunk", ref="NH 44"),
        way(4, [2, 4], [Q, R], highway="primary", name="Detour Road", toll="yes"),
        way(5, [4, 5], [R, H], highway="primary", name="Detour Road"),
        # A one-way service-style link that must not be driven backwards.
        way(6, [3, 6], [M, mid(M, R)], highway="secondary", name="Slip road", oneway="yes"),
        {"type": "node", "id": 900, "lat": 12.96, "lon": 77.58, "tags": {"barrier": "height_restrictor", "maxheight": "3.0"}},
    ]
    els.extend(extra)
    return els
