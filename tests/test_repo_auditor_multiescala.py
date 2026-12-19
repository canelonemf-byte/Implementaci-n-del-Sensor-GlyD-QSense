"""Pruebas del auditor pre-commit multiescala canónico.

Autoría: Lázaro López Paz (ORCID 0000-0001-8601-1963), con asistencia de IA. Licencia MIT.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AUDITOR = ROOT / "src" / "bots" / "repo_auditor.py"


def _auditor():
    spec = importlib.util.spec_from_file_location("repo_auditor_multiescala", AUDITOR)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_auditor_repo_pasa():
    report = _auditor().run_audit_detallado(ROOT)
    assert report["verdict"] == "PASS", report["issues"]


def test_csv_parametros_simbolicos_valido():
    mod = _auditor()
    cfg = mod.load_config(ROOT)
    assert mod.check_parameters_csv(ROOT / cfg["csv_parametros"]) == []


def test_csv_invalido_se_bloquea(tmp_path):
    mod = _auditor()
    bad = tmp_path / "p.csv"
    bad.write_text(
        "variable,simbolo_latex,unidad_si_o_adim,estado_evidencia,valor_o_rango_simbolico,notas\n"
        "a,a,,INVENTADO,1,x\n"
        "b,b,s,MODELO,null,x\n"
        "c,c,s,MODELO,NO_CONFIRMADO,x\n"
        "c,c,s,HECHO,2,x\n",
        encoding="utf-8",
    )
    issues = " | ".join(mod.check_parameters_csv(bad))
    for esperado in ("sin unidad", "Etiqueta invalida", "Valor nulo", "NO_CONFIRMADO pero", "duplicada"):
        assert esperado in issues


def test_bak_sin_rastrear_no_se_marca_y_rastreado_si(tmp_path):
    mod = _auditor()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run(git + ["init", "-q", str(tmp_path)], check=True)
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "a.py.bak_20261217_2300").write_text("x = 0\n", encoding="utf-8")
    subprocess.run(git + ["-C", str(tmp_path), "add", "a.py"], check=True)
    files = mod.iter_repo_files(tmp_path, dict(mod.DEFAULT_CONFIG))
    assert [p.name for p in files] == ["a.py"]
    assert mod.check_forbidden_files(files, tmp_path) == []
    assert (tmp_path / "a.py.bak_20261217_2300").exists()  # el auditor nunca borra
    subprocess.run(git + ["-C", str(tmp_path), "add", "-f", "a.py.bak_20261217_2300"], check=True)
    files = mod.iter_repo_files(tmp_path, dict(mod.DEFAULT_CONFIG))
    assert mod.check_forbidden_files(files, tmp_path)


def test_duplicados_sha256(tmp_path):
    mod = _auditor()
    (tmp_path / "x.txt").write_text("igual", encoding="utf-8")
    (tmp_path / "y.txt").write_text("igual", encoding="utf-8")
    issues = mod.check_exact_duplicates([tmp_path / "x.txt", tmp_path / "y.txt"], tmp_path)
    assert issues and "Duplicado exacto" in issues[0]


def test_cli_codigo_salida_cero():
    r = subprocess.run([sys.executable, str(AUDITOR)], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "VEREDICTO_PRECOMMIT: PASS" in r.stdout
