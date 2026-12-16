"""style.line_arrows draws direction arrows along lines, in a real browser.

Drives the map page in headless Chromium while posting events over HTTP and
checks the symbol layer MapLibre actually has: added with the asset, tinted
with stroke_color, following visibility and opacity, removed with the style
key or the asset, and restored after a reload (session snapshot).
Skips when Playwright or its Chromium is not installed.
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


ARROWS_JS = """(assetId) => {
  const map = window.__esipInternals.map, reg = window.__esipInternals.registry[assetId];
  const id = 'arrows-' + assetId, L = map.getLayer(id);
  if (!L) return { exists: false, inRegistry: !!(reg && reg.layerIds.includes(id)) };
  const lay = (k) => map.getLayoutProperty(id, k), pnt = (k) => map.getPaintProperty(id, k);
  return {
    exists: true,
    inRegistry: reg.layerIds.includes(id),
    type: L.type,
    image: lay('icon-image'),
    hasImage: map.hasImage(lay('icon-image')),
    placement: lay('symbol-placement'),
    spacing: lay('symbol-spacing'),
    size: lay('icon-size'),
    rotation: lay('icon-rotation-alignment'),
    keepUpright: lay('icon-keep-upright'),
    visibility: lay('visibility') || 'visible',
    color: pnt('icon-color'),
    opacity: pnt('icon-opacity'),
    lineWidth: map.getPaintProperty('line-' + assetId, 'line-width'),
    filter: L.filter,
  };
}"""


def test_line_arrows_follow_the_asset(tmp_path):
    PORT = _free_port()
    BASE = f"http://127.0.0.1:{PORT}"
    env = dict(os.environ, MAPCONTROL_DB_PATH=str(tmp_path / "t.db"), MAPCONTROL_FILE_DIR=str(tmp_path / "f"))
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "mapcontrol_server.main:app", "--port", str(PORT)],
                           env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    def req(method, path, body=None):
        r = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                   headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(r) as resp:
            t = resp.read()
            return json.loads(t) if t else None

    def ev(mid, t, d):
        out = req("POST", f"/api/maps/{mid}/events", {"type": t, "data": d})
        assert not out.get("error"), out
        return out

    LINE = json.dumps({"type": "Feature", "properties": {}, "geometry": {"type": "LineString",
            "coordinates": [[-98.0, 30.0], [-97.5, 30.5], [-97.0, 31.0]]}})
    POLY = json.dumps({"type": "Feature", "properties": {}, "geometry": {"type": "Polygon",
            "coordinates": [[[-97.7, 30.2], [-97.7, 30.3], [-97.6, 30.3], [-97.6, 30.2], [-97.7, 30.2]]]}})
    fails = []
    def check(name, cond, detail=""):
        print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if not cond else ""))
        if not cond: fails.append(name)

    try:
        for _ in range(50):
            try: req("GET", "/api/maps"); break
            except Exception: time.sleep(0.2)
        mid = req("POST", "/api/maps")["map_id"]
        with sync_playwright() as pw:
            try:
                b = pw.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
            except Exception as exc:  # browsers not installed
                pytest.skip(f"Chromium unavailable: {exc}")
            page = b.new_page()
            def load():
                page.goto(f"{BASE}/map/{mid}?ui=controls")
                page.wait_for_function("window.__esipInternals && window.__esipInternals.map && window.__esipInternals.map.loaded()", timeout=30000)
                page.wait_for_timeout(1500)
            def arrows(aid, until=lambda a: True):
                # Broadcasts land asynchronously: poll for the expected state
                # (up to 5 s) instead of trusting a fixed sleep.
                for _ in range(25):
                    page.wait_for_timeout(200)
                    a = page.evaluate(ARROWS_JS, aid)
                    if until(a): break
                return a
            load()

            A = ev(mid, "add_path", {"geojson": LINE, "name": "track arrows",
                   "style": {"stroke_color": "#c41fd6", "stroke_width": 0, "line_arrows": True}})["asset_id"]
            a = arrows(A, lambda a: a["exists"])
            check("arrow layer added with the asset", a["exists"] and a["inRegistry"], a)
            check("arrow layer is a line-placed symbol", a.get("type") == "symbol" and a.get("placement") == "line", a)
            check("arrow image registered", a.get("hasImage") is True, a)
            check("arrows turn with the line and never flip",
                  a.get("rotation") == "map" and a.get("keepUpright") is False, a)
            check("arrows tinted with stroke_color", a.get("color") == "#c41fd6", a)
            check("default spacing 120 px", a.get("spacing") == 120, a)
            check("stroke_width 0 hides the line itself", a.get("lineWidth") == 0, a)

            ev(mid, "update_style", {"asset_id": A, "style": {"line_arrows": {"spacing": 60, "size": 24}}})
            a = arrows(A, lambda a: a.get("spacing") == 60)
            check("spacing and size update", a.get("spacing") == 60 and a.get("size") == 1, a)

            ev(mid, "update_style", {"asset_id": A, "style": {"stroke_color": "#1b9e77"}})
            ev(mid, "set_opacity", {"asset_id": A, "opacity": 0.5})
            a = arrows(A, lambda a: a.get("color") == "#1b9e77" and a.get("opacity") == 0.5)
            check("colour change re-tints the arrows", a.get("color") == "#1b9e77", a)
            check("opacity applies to the arrows", a.get("opacity") == 0.5, a)

            ev(mid, "set_visibility", {"asset_id": A, "visible": False})
            a = arrows(A, lambda a: a.get("visibility") == "none")
            check("hiding the asset hides the arrows", a.get("visibility") == "none", a)
            ev(mid, "set_visibility", {"asset_id": A, "visible": True})
            arrows(A, lambda a: a.get("visibility") == "visible")

            load()   # ── reload: session snapshot ──
            a = arrows(A, lambda a: a["exists"])
            check("after reload: arrows restored with their style",
                  a["exists"] and a.get("spacing") == 60 and a.get("color") == "#1b9e77", a)

            ev(mid, "update_style", {"asset_id": A, "style": {"line_arrows": None}})
            a = arrows(A, lambda a: not a["exists"])
            check("clearing line_arrows removes the layer", not a["exists"] and not a["inRegistry"], a)

            P = ev(mid, "add_polygon", {"geojson": POLY, "style": {"line_arrows": True}})["asset_id"]
            p = arrows(P, lambda a: a["exists"])
            check("arrows draw on LineStrings only, never polygon outlines",
                  p.get("filter") == ["==", "$type", "LineString"], p)

            ev(mid, "update_style", {"asset_id": A, "style": {"line_arrows": True}})
            check("arrows can be turned back on", arrows(A, lambda a: a["exists"])["exists"])
            ev(mid, "delete_asset", {"asset_id": A})
            check("deleting the asset removes its arrows", not arrows(A, lambda a: not a["exists"])["exists"])
            b.close()
    finally:
        srv.terminate()
    assert not fails, fails
