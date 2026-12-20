"""
Módulo: src/algorithms/hybrid_optimizer.py
Proyecto: GlyD-QSense + Marco Consorcio Multiescala (P202630001)
Agente: ALGMATH-04 (SUB-ALG-OPT, SUB-MATH-ANAL)

Descripción:
Implementa el bucle híbrido cuántico-clásico con regularización logarítmica y
criterio de parada estricto (||theta_k - theta_{k-1}|| < tol_x y |J_k - J_{k-1}| < tol_J)
según el ALGORITMO Maestro_Multiescala. Opera exclusivamente en modo simulador
hasta confirmar backend cuántico físico ([NO_CONFIRMADO]).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List
import numpy as np


QUANTUM_BACKEND_MODE = "simulator"  # [HECHO en .env.example]
QUANTUM_TARGET_BACKEND = "NO_CONFIRMADO"
MAX_QUBITS = "NO_CONFIRMADO"
SHOTS_PER_EVAL = "NO_CONFIRMADO"


@dataclass(frozen=True)
class ConfigOptimizadorHibrido:
    """Hiperparámetros simbólicos del optimizador híbrido [MODELO]."""

    lambda_log: float = 1e-3  # Peso de regularización logarítmica >= 0 [MODELO]
    tasa_aprendizaje: float = 0.15
    tol_x: float = 1e-5
    tol_j: float = 1e-7
    max_iter: int = 200
    backend_mode: str = QUANTUM_BACKEND_MODE

    def __post_init__(self) -> None:
        if self.lambda_log < 0:
            raise ValueError("lambda_log debe ser >= 0")
        if self.backend_mode != "simulator":
            raise RuntimeError(
                "Bloqueado: solo modo 'simulator' permitido mientras el hardware cuántico sea NO_CONFIRMADO"
            )


def funcional_objetivo(
    theta: np.ndarray,
    evaluador_base: Callable[[np.ndarray], float],
    lambda_log: float = 1e-3,
    eps: float = 1e-8,
) -> float:
    """
    J(theta) = J_base(theta) + lambda_log * sum(log(1 + theta^2 + eps)) [MODELO].
    La regularización logarítmica estabiliza parámetros multiescala.
    """
    j_base = float(evaluador_base(theta))
    reg_log = float(lambda_log * np.sum(np.log(1.0 + theta**2 + eps)))
    return j_base + reg_log


def gradiente_numerico(
    fn: Callable[[np.ndarray], float],
    theta: np.ndarray,
    h: float = 1e-6,
) -> np.ndarray:
    """Gradiente por diferencias finitas centradas [MODELO]."""
    grad = np.zeros_like(theta, dtype=float)
    for i in range(len(theta)):
        step = np.zeros_like(theta, dtype=float)
        step[i] = h
        grad[i] = (fn(theta + step) - fn(theta - step)) / (2.0 * h)
    return grad


def ejecutar_bucle_hibrido(
    theta_inicial: np.ndarray,
    evaluador_base: Callable[[np.ndarray], float],
    config: ConfigOptimizadorHibrido,
) -> Dict[str, object]:
    """
    Ejecuta optimización iterativa verificando convergencia en parámetros y coste.
    """
    theta = np.asarray(theta_inicial, dtype=float).copy()
    obj = lambda th: funcional_objetivo(th, evaluador_base, config.lambda_log)
    j_prev = obj(theta)
    historial_j: List[float] = [j_prev]
    convergencia = False

    for k in range(1, config.max_iter + 1):
        grad = gradiente_numerico(obj, theta)
        theta_nuevo = theta - config.tasa_aprendizaje * grad
        j_nuevo = obj(theta_nuevo)

        # Retroceso simple si el paso empeora el objetivo
        lr_local = config.tasa_aprendizaje
        while j_nuevo > j_prev and lr_local > 1e-6:
            lr_local *= 0.5
            theta_nuevo = theta - lr_local * grad
            j_nuevo = obj(theta_nuevo)

        delta_x = float(np.linalg.norm(theta_nuevo - theta))
        delta_j = abs(j_nuevo - j_prev)
        theta = theta_nuevo
        j_prev = j_nuevo
        historial_j.append(j_nuevo)

        if delta_x < config.tol_x and delta_j < config.tol_j:
            convergencia = True
            break

    return {
        "estado_evidencia": "MODELO",
        "backend_mode": config.backend_mode,
        "hardware_fisico": QUANTUM_TARGET_BACKEND,
        "convergencia": convergencia,
        "iteraciones": len(historial_j) - 1,
        "j_inicial": historial_j[0],
        "j_final": historial_j[-1],
        "theta_opt": theta,
    }


if __name__ == "__main__":
    # Ejemplo de prueba: ajuste de parámetros térmicos-cuánticos simbólicos
    objetivo_sim = np.array([0.4, -0.25, 0.15, 0.08])
    evaluador = lambda th: float(np.sum((th - objetivo_sim) ** 2))
    cfg = ConfigOptimizadorHibrido(lambda_log=1e-3, tasa_aprendizaje=0.2, max_iter=200)
    res = ejecutar_bucle_hibrido(np.zeros(4), evaluador, cfg)

    assert res["convergencia"] is True, "El optimizador híbrido no convergió"
    assert res["j_final"] < res["j_inicial"], "El coste no disminuyó"

    print(
        {
            "modulo": "hybrid_optimizer.py",
            "convergencia": res["convergencia"],
            "iteraciones": res["iteraciones"],
            "j_inicial": round(res["j_inicial"], 6),
            "j_final": round(res["j_final"], 8),
            "status": "OK",
        }
    )
