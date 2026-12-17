"""Auditor pre-commit multiescala canónico (BOT-GITHUB-05 / SUB-ORQ-AUDIT).

Autoría: Lázaro López Paz, El Prat de Llobregat, Barcelona, España
(ORCID 0000-0001-8601-1963), con asistencia de IA. Licencia del código: MIT.

Versión unificada y completa del auditor descrito en el documento técnico del
proyecto cuántico-multiescala (el fragmento original del documento estaba
truncado en `FORBIDDEN_NAMES`). Comprueba, en 4 bloques
(UNIDADES_SI, EVIDENCIA, ECUACIONES/DATOS, LIMPIEZA_REPO):

* Archivos prohibidos, secretos y temporales SOLO entre los archivos rastreados
  por git (`git ls-files`). Las copias locales `.bak` sin rastrear (política
  de conservar las 2 más recientes) nunca se marcan ni se borran.
* Duplicados exactos por SHA-256.
* `data/parametros_simbolicos.csv`: unidad SI/adimensional, etiqueta de evidencia
  (HECHO, MODELO, HIPOTESIS, NO_CONFIRMADO), sin valores `null` y sin variables duplicadas.
* `data/fuentes_abiertas_verificadas.csv` (si existe): sin texto completo y con estado.

El auditor nunca modifica ni borra archivos. Código de salida 0 = PASS, 1 = BLOCK.
Configuración opcional en data/auditor_config.json o multiescala/auditor_config.json.
"""

from __future__ import annotations

import csv
import fnmatch
import hashlib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AUDITOR_VERSION = "1.0.0"

FORBIDDEN_SUFFIXES = {".tmp", ".temp", ".bak", ".swp", ".swo", ".log", ".orig", ".pem", ".key"}
FORBIDDEN_NAMES = {".env", "Thumbs.db", ".DS_Store"}
FORBIDDEN_NAME_PATTERNS = ("*.bak_*", "*.bak.*", "*~")
IGNORE_DIRS = {
    ".git", ".venv", "venv", "env", "__pycache__", "node_modules",
    ".pytest_cache", ".ruff_cache", ".mypy_cache",
}
VALID_EVIDENCE_TAGS = ("HECHO", "MODELO", "HIPOTESIS", "NO_CONFIRMADO")
VALID_OPEN_SCIENCE_STATES = (
    "VERIFICADO_LICENCIA_ABIERTA", "VERIFICADO_ABIERTA", "PENDIENTE_REVISION_LICENCIA",
)
FORBIDDEN_FULLTEXT_COLS = {"full_text", "texto_completo", "pdf_bytes", "body_text"}
NULL_VALUES = {"null", "none", "nan"}
CSV_HEADER = ["variable", "simbolo_latex", "unidad_si_o_adim", "estado_evidencia",
              "valor_o_rango_simbolico", "notas"]

# Patrones de secretos con formato real (no se imprime nunca el valor encontrado).
SECRET_PATTERNS = {
    "clave_privada": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    "token_github": re.compile(r"\b(?:ghp|gho|ghs|ghu|github_pat)_[A-Za-z0-9_]{30,}\b"),
    "clave_openai": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}\b"),
    "clave_xai": re.compile(r"\bxai" r"-[A-Za-z0-9]{32,}\b"),  # partido para no autodetectarse
    "clave_google": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "clave_aws": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
}
MAX_SECRET_SCAN_BYTES = 2_000_000

CONFIG_DIRS = ("data", "multiescala")

DEFAULT_CONFIG: dict = {
    "archivos_requeridos": [],
    "modo_duplicados": "bloquear",          # "bloquear" | "avisar"
    "duplicados_permitidos": [],            # patrones glob de rutas permitidas
    "rutas_excluidas": [],                  # patrones glob excluidos de toda la auditoría
    "prohibidos_heredados": [],             # rutas ya rastreadas antes del auditor: avisan, no bloquean
    "exigir_etiquetas_docs": False,         # docs/*.md deben llevar [HECHO]/[MODELO]/...
    "exigir_csv_parametros": True,
    "csv_parametros": "data/parametros_simbolicos.csv",
    "csv_fuentes_abiertas": "data/fuentes_abiertas_verificadas.csv",
}


def load_config(base: Path = ROOT) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    # data/ puede estar ignorado por git en apps con base de datos propia: entonces se usa multiescala/
    candidatos = [base / d / "auditor_config.json" for d in CONFIG_DIRS]
    path = next((c for c in candidatos if c.exists()), candidatos[0])
    if path.exists():
        try:
            cfg.update(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            cfg["_error_config"] = f"No se pudo leer {path.name}"
    return cfg


def _excluded(rel: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(rel, p) for p in patterns)


def git_tracked_files(base: Path) -> list[Path] | None:
    """Archivos rastreados por git bajo `base` (None si no es un repositorio git)."""
    try:
        out = subprocess.run(
            ["git", "-C", str(base), "ls-files", "-z", "--full-name", "."],
            capture_output=True, check=True, timeout=60,
        ).stdout
        top = subprocess.run(
            ["git", "-C", str(base), "rev-parse", "--show-toplevel"],
            capture_output=True, check=True, text=True, timeout=30,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    top_path = Path(top).resolve()
    files = []
    for raw in out.split(b"\0"):
        if not raw:
            continue
        path = top_path / raw.decode("utf-8", errors="replace")
        if path.is_file() and not path.is_symlink():
            files.append(path)
    return sorted(files)


def iter_repo_files(base: Path = ROOT, cfg: dict | None = None) -> list[Path]:
    """Archivos auditables: los rastreados por git o, fuera de git, un recorrido filtrado."""
    base = Path(base).resolve()
    cfg = cfg or load_config(base)
    tracked = git_tracked_files(base)
    if tracked is None:
        tracked = [
            p for p in base.rglob("*")
            if p.is_file() and not any(part in IGNORE_DIRS for part in p.relative_to(base).parts)
        ]
    result = []
    for p in tracked:
        rel = p.relative_to(base).as_posix()
        if any(part in IGNORE_DIRS for part in p.relative_to(base).parts):
            continue
        if _excluded(rel, cfg.get("rutas_excluidas", [])):
            continue
        result.append(p)
    return sorted(result)


def check_required_files(base: Path = ROOT, required: list[str] | None = None) -> list[str]:
    required = required if required is not None else load_config(base).get("archivos_requeridos", [])
    return [f"[LIMPIEZA_REPO] Falta archivo requerido: {rel}" for rel in required if not (base / rel).exists()]


def check_forbidden_files(files: list[Path], base: Path = ROOT) -> list[str]:
    issues: list[str] = []
    for path in files:
        rel = path.relative_to(base).as_posix()
        name = path.name
        is_env = name in FORBIDDEN_NAMES or (name.startswith(".env.") and name != ".env.example")
        by_pattern = any(fnmatch.fnmatch(name, p) for p in FORBIDDEN_NAME_PATTERNS)
        if is_env or by_pattern or path.suffix.lower() in FORBIDDEN_SUFFIXES:
            issues.append(f"[LIMPIEZA_REPO] Archivo prohibido rastreado por git: {rel}")
    return issues


def check_secrets(files: list[Path], base: Path = ROOT) -> list[str]:
    issues: list[str] = []
    for path in files:
        try:
            if path.stat().st_size > MAX_SECRET_SCAN_BYTES:
                continue
            text = path.read_bytes().decode("utf-8", errors="ignore")
        except OSError:
            continue
        for kind, pattern in SECRET_PATTERNS.items():
            if pattern.search(text):
                rel = path.relative_to(base).as_posix()
                issues.append(f"[LIMPIEZA_REPO] Posible secreto ({kind}) en {rel} (valor no mostrado)")
    return issues


def check_exact_duplicates(files: list[Path], base: Path = ROOT, allowed: list[str] | None = None) -> list[str]:
    allowed = allowed or []
    seen: dict[str, str] = {}
    issues: list[str] = []
    for path in files:
        if path.name == "__init__.py" or path.stat().st_size == 0:
            continue
        rel = path.relative_to(base).as_posix()
        if _excluded(rel, allowed):
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest in seen:
            issues.append(f"[LIMPIEZA_REPO] Duplicado exacto: {rel} == {seen[digest]}")
        else:
            seen[digest] = rel
    return issues


def _normalize_tag(evidence: str) -> str:
    tag = evidence.strip().strip("[]").strip()
    tag = tag.replace("HIPÓTESIS", "HIPOTESIS")
    return tag.split(":", 1)[0].strip()


def check_parameters_csv(csv_path: Path) -> list[str]:
    issues: list[str] = []
    if not csv_path.exists():
        return [f"[UNIDADES_SI] Falta {csv_path.name}"]
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.reader(fh))
    if len(rows) < 2:
        return [f"[UNIDADES_SI] {csv_path.name} sin filas de parametros"]
    header = [c.strip() for c in rows[0]]
    if [h.replace("unidad_si_o_adim", "unidad_si") for h in header[:6]] != [h.replace("unidad_si_o_adim", "unidad_si") for h in CSV_HEADER]:
        issues.append(f"[UNIDADES_SI] Cabecera inesperada en {csv_path.name}: {header[:6]}")
    seen_vars: set[str] = set()
    for idx, cols in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in cols):
            continue
        if len(cols) < 6:
            issues.append(f"[UNIDADES_SI] Fila incompleta en {csv_path.name}:{idx}")
            continue
        var_name, _, unit, evidence, val, _ = [c.strip() for c in cols[:6]]
        if not var_name:
            issues.append(f"[UNIDADES_SI] Variable sin nombre en {csv_path.name}:{idx}")
        if var_name in seen_vars:
            issues.append(f"[LIMPIEZA_REPO] Variable duplicada '{var_name}' en {csv_path.name}:{idx}")
        seen_vars.add(var_name)
        if any(c.strip().lower() in NULL_VALUES for c in cols[:6]):
            issues.append(f"[UNIDADES_SI] Valor nulo (null/None/NaN) en '{var_name}' ({csv_path.name}:{idx})")
        if not unit:
            issues.append(f"[UNIDADES_SI] Variable '{var_name}' sin unidad SI/adim (linea {idx})")
        tag = _normalize_tag(evidence)
        if tag not in VALID_EVIDENCE_TAGS:
            issues.append(f"[EVIDENCIA] Etiqueta invalida '{evidence}' en '{var_name}' (linea {idx})")
        elif "NO_CONFIRMADO" in val and tag != "NO_CONFIRMADO":
            issues.append(f"[EVIDENCIA] '{var_name}' tiene valor NO_CONFIRMADO pero etiqueta '{evidence}'")
    return issues


def check_open_science_csv(csv_path: Path) -> list[str]:
    """Valida el CSV de fuentes abiertas si existe (sin texto completo y con estado)."""
    if not csv_path.exists():
        return []
    issues: list[str] = []
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames:
            return [f"[EVIDENCIA] {csv_path.name} sin cabecera"]
        forbidden = FORBIDDEN_FULLTEXT_COLS.intersection(set(reader.fieldnames))
        if forbidden:
            issues.append(f"[LIMPIEZA_REPO] Columnas de texto completo prohibidas en {csv_path.name}: {sorted(forbidden)}")
        for idx, row in enumerate(reader, start=2):
            estado = (row.get("estado_verificacion") or "").strip()
            etiqueta = _normalize_tag(row.get("etiqueta_evidencia") or "")
            if estado and estado not in VALID_OPEN_SCIENCE_STATES:
                issues.append(f"[EVIDENCIA] estado_verificacion invalido '{estado}' en {csv_path.name}:{idx}")
            if "etiqueta_evidencia" in reader.fieldnames and etiqueta not in VALID_EVIDENCE_TAGS:
                issues.append(f"[EVIDENCIA] etiqueta_evidencia invalida en {csv_path.name}:{idx}")
    return issues


def check_markdown_tags(md_files: list[Path], base: Path = ROOT) -> list[str]:
    issues: list[str] = []
    pattern = re.compile(r"\[(HECHO|MODELO|HIPÓTESIS|HIPOTESIS|NO_CONFIRMADO(?::[^\]]+)?)\]")
    for path in md_files:
        rel = path.relative_to(base).as_posix()
        if rel.startswith("docs/") and not pattern.search(path.read_text(encoding="utf-8", errors="ignore")):
            issues.append(f"[EVIDENCIA] Documento sin etiquetas de evidencia reconocidas: {rel}")
    return issues


def run_audit_detallado(base_dir: str | Path = ROOT) -> dict:
    base = Path(base_dir).resolve()
    cfg = load_config(base)
    files = iter_repo_files(base, cfg)
    issues: list[str] = []
    avisos: list[str] = []
    if cfg.get("_error_config"):
        issues.append(f"[LIMPIEZA_REPO] {cfg['_error_config']}")
    issues.extend(check_required_files(base, cfg.get("archivos_requeridos", [])))
    heredados = set(cfg.get("prohibidos_heredados", []))
    for item in check_forbidden_files(files, base):
        (avisos if item.rsplit(": ", 1)[-1] in heredados else issues).append(item)
    issues.extend(check_secrets(files, base))
    dups = check_exact_duplicates(files, base, cfg.get("duplicados_permitidos", []))
    (avisos if cfg.get("modo_duplicados") == "avisar" else issues).extend(dups)
    csv_par = base / cfg.get("csv_parametros", DEFAULT_CONFIG["csv_parametros"])
    if cfg.get("exigir_csv_parametros", True) or csv_par.exists():
        issues.extend(check_parameters_csv(csv_par))
    issues.extend(check_open_science_csv(base / cfg.get("csv_fuentes_abiertas", DEFAULT_CONFIG["csv_fuentes_abiertas"])))
    if cfg.get("exigir_etiquetas_docs"):
        issues.extend(check_markdown_tags([f for f in files if f.suffix.lower() == ".md"], base))
    verdict = "PASS" if not issues else "BLOCK"
    return {"verdict": verdict, "issues": issues, "avisos": avisos,
            "archivos_auditados": len(files), "version_auditor": AUDITOR_VERSION}


def run_audit(base_dir: str | Path = ROOT) -> tuple[str, list[str]]:
    report = run_audit_detallado(base_dir)
    return report["verdict"], report["issues"]


def audit_repository(root_dir: str | Path = ROOT) -> dict:
    """Interfaz compatible con versiones anteriores."""
    report = run_audit_detallado(root_dir)
    report["passed"] = report["verdict"] == "PASS"
    return report


def main() -> int:
    report = run_audit_detallado(ROOT)
    print(f"VEREDICTO_PRECOMMIT: {report['verdict']} ({report['archivos_auditados']} archivos rastreados auditados)")
    for item in report["issues"]:
        print(f" - {item}")
    if report["avisos"]:
        print(f"AVISOS ({len(report['avisos'])}, no bloquean):")
        for item in report["avisos"][:50]:
            print(f" - {item}")
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
