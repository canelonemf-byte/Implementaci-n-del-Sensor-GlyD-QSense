"""Pruebas estructurales del visor 3D PBR adaptable (móvil, tableta y escritorio).

Autoría: Lázaro López Paz (ORCID 0000-0001-8601-1963), con asistencia de IA. Licencia MIT.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
VISOR = (HERE.parent if HERE.name == "tests" else HERE) / "web" / "visor_3d.html"
PRESETS = {"multiescala", "agentes", "presupuesto", "hybrix", "gemelo_e1"}
TERMINOS_PROHIBIDOS = []


def _html() -> str:
    return VISOR.read_text(encoding="utf-8")


def _config() -> dict:
    m = re.search(r'<script type="application/json" id="visor-config">(.*?)</script>', _html(), re.S)
    assert m, "falta el bloque visor-config"
    return json.loads(m.group(1))


def test_viewport_y_css_responsivo():
    html = _html()
    assert '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">' in html
    for token in ("100dvw", "100dvh", "touch-action:none", "@media (max-width: 640px)", "safe-area-inset", "ResizeObserver"):
        assert token in html, token


def test_motor_pbr_y_controles_tactiles():
    html = _html()
    for token in ("MeshPhysicalMaterial", "clearcoat", "transmission", "ior:", "PMREMGenerator", "RoomEnvironment",
                  "PCFSoftShadowMap", "ACESFilmicToneMapping", "UnrealBloomPass", "OrbitControls",
                  "enableDamping", "TOUCH.ROTATE", "TOUCH.DOLLY_PAN", "webgl2"):
        assert token in html, token


def test_dpr_adaptativo_y_respaldo_2d():
    html = _html()
    assert "tactil ? 1.5 : 2" in html
    assert "bajarCalidad" in html and "fps < 45" in html
    assert "respaldo2D" in html and "<svg" in html


def test_autoria_y_licencia():
    html = _html()
    assert "Lázaro López Paz" in html and "0000-0001-8601-1963" in html and "MIT" in html


def _claves(obj, ruta=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield ruta + k, k, v
            yield from _claves(v, ruta + k + ".")
    elif isinstance(obj, list):
        for v in obj:
            yield from _claves(v, ruta)


def test_config_snake_case_sin_null():
    cfg = _config()
    assert cfg["preset"] in PRESETS
    for ruta, k, v in _claves(cfg):
        assert re.fullmatch(r"[a-z][a-z0-9_]*", k), ruta
        assert v is not None, ruta


def test_sin_terminos_prohibidos():
    texto = _html().lower()
    for t in TERMINOS_PROHIBIDOS:
        assert t not in texto, t
