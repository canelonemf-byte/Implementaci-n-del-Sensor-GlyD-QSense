"""
Módulo: src/quantum_core/ansatz_hamiltonian.py
Proyecto: GlyD-QSense + Consorcio Multiescala (P202630001)
Autoría: Lázaro López Paz (El Prat de Llobregat, Barcelona, España) e Inteligencia Artificial

Descripción:
Simulador clásico de circuito cuántico variacional (VQE) para modos vibracionales
de γ-glicina-d5. Opera exclusivamente en modo simulador clásico; los parámetros de
hardware cuántico físico permanecen marcados como [NO_CONFIRMADO].
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import numpy as np
from scipy.optimize import minimize

# [HECHO] Modos de fonones de baja frecuencia en γ-glicina deuterada (cm^-1)
FONONES_GLYD_CM1 = (62.0, 98.0, 152.0, 210.0)

# Conversión física exacta [HECHO]: E = h * c * nu_tilde (en Joules)
PLANCK_H_JS = 6.62607015e-34
LUZ_C_MS = 299792458.0


@dataclass(frozen=True)
class HardwareConfig:
    """Configuración de backend cuántico con bloqueo estricto a simulador."""
    mode: str = "simulator"
    target_backend: str = "NO_CONFIRMADO"
    max_qubits: str = "NO_CONFIRMADO"
    shots_per_eval: str = "NO_CONFIRMADO"

    def validar(self) -> None:
        if self.mode != "simulator":
            raise RuntimeError(
                "Hardware físico [NO_CONFIRMADO]: solo se permite mode='simulator'."
            )


@dataclass
class VibrationalHamiltonian:
    """
    [MODELO] Hamiltoniano vibracional reducido sobre N=4 qubits (uno por modo fonónico).
    Los niveles base toman las frecuencias [HECHO] (62, 98, 152, 210 cm^-1) normalizadas
    a unidades adimensionales; los acoplamientos anarmónicos son [NO_CONFIRMADO].
    """
    frecuencias_cm1: tuple[float, ...] = FONONES_GLYD_CM1
    acoplamiento_anarmonico: float = 0.05  # [MODELO] parámetro simbólico ajustable
    hw: HardwareConfig = field(default_factory=HardwareConfig)

    def __post_init__(self) -> None:
        self.hw.validar()
        self.n_qubits = len(self.frecuencias_cm1)
        self.dim = 1 << self.n_qubits

    def matriz_hamiltoniana(self) -> np.ndarray:
        """Construye la matriz hermítica H (2^N x 2^N) en base computacional."""
        f_max = max(self.frecuencias_cm1)
        pesos = [f / f_max for f in self.frecuencias_cm1]

        # Operadores Z de Pauli en cada qubit: H_0 = sum_i (w_i / 2) * (I - Z_i)
        diag = np.zeros(self.dim, dtype=np.float64)
        for state in range(self.dim):
            energia = 0.0
            for q in range(self.n_qubits):
                bit = (state >> (self.n_qubits - 1 - q)) & 1
                energia += pesos[q] * bit
            diag[state] = energia

        H = np.diag(diag).astype(np.complex128)

        # Término de acoplamiento transversal XX entre modos adyacentes [MODELO]
        g = self.acoplamiento_anarmonico
        for q in range(self.n_qubits - 1):
            mask = (1 << (self.n_qubits - 1 - q)) | (1 << (self.n_qubits - 2 - q))
            for state in range(self.dim):
                H[state, state ^ mask] += g
        return H


def _ry(theta: float) -> np.ndarray:
    c = math.cos(theta / 2.0)
    s = math.sin(theta / 2.0)
    return np.array([[c, -s], [s, c]], dtype=np.complex128)


def _aplicar_puerta_1q(estado: np.ndarray, u: np.ndarray, q: int, n_qubits: int) -> np.ndarray:
    psi = estado.reshape([2] * n_qubits)
    axes = [q] + [i for i in range(n_qubits) if i != q]
    inv_axes = np.argsort(axes)
    psi_t = np.transpose(psi, axes).reshape(2, -1)
    psi_t = u @ psi_t
    return np.transpose(psi_t.reshape([2] * n_qubits), inv_axes).reshape(-1)


def _aplicar_cnot(estado: np.ndarray, ctrl: int, tgt: int, n_qubits: int) -> np.ndarray:
    out = estado.copy()
    dim = 1 << n_qubits
    c_shift = n_qubits - 1 - ctrl
    t_shift = n_qubits - 1 - tgt
    for s in range(dim):
        if ((s >> c_shift) & 1) == 1 and ((s >> t_shift) & 1) == 0:
            s_flip = s | (1 << t_shift)
            out[s], out[s_flip] = estado[s_flip], estado[s]
    return out


def preparar_ansatz(theta: np.ndarray, n_qubits: int = 4, capas: int = 2) -> np.ndarray:
    """
    [MODELO] Circuito variacional Hardware-Efficient (RY + CNOT en cadena).
    """
    expected = n_qubits * capas
    if len(theta) != expected:
        raise ValueError(f"Se esperaban {expected} parámetros, recibidos {len(theta)}.")

    estado = np.zeros(1 << n_qubits, dtype=np.complex128)
    estado[0] = 1.0  # |0000>

    idx = 0
    for _ in range(capas):
        for q in range(n_qubits):
            estado = _aplicar_puerta_1q(estado, _ry(float(theta[idx])), q, n_qubits)
            idx += 1
        for q in range(n_qubits - 1):
            estado = _aplicar_cnot(estado, q, q + 1, n_qubits)
    return estado


def ejecutar_vqe_simulador(capas: int = 4, seed: int = 42) -> dict:
    """Ejecuta optimización variacional en simulador clásico y valida contra diagonalización exacta."""
    ham = VibrationalHamiltonian()
    H = ham.matriz_hamiltoniana()
    autovalores = np.linalg.eigvalsh(H)
    energia_exacta = float(np.min(autovalores))

    rng = np.random.default_rng(seed)
    theta0 = rng.uniform(-0.5, 0.5, size=ham.n_qubits * capas)

    def coste(theta: np.ndarray) -> float:
        psi = preparar_ansatz(theta, ham.n_qubits, capas)
        return float(np.real(np.vdot(psi, H @ psi)))

    res = minimize(coste, theta0, method="BFGS", options={"gtol": 1e-6, "maxiter": 150})
    psi_opt = preparar_ansatz(res.x, ham.n_qubits, capas)
    norma = float(np.linalg.norm(psi_opt))

    return {
        "modo": ham.hw.mode,
        "hardware_fisico": ham.hw.target_backend,
        "n_qubits_simulados": ham.n_qubits,
        "energia_vqe": float(res.fun),
        "energia_exacta": energia_exacta,
        "error_abs": abs(float(res.fun) - energia_exacta),
        "norma_estado": norma,
        "convergencia": bool(res.success),
        "iteraciones": int(res.nit),
    }


if __name__ == "__main__":
    resultado = ejecutar_vqe_simulador()
    assert abs(resultado["norma_estado"] - 1.0) < 1e-9, "Estado cuántico no normalizado"
    assert resultado["error_abs"] < 1e-3, f"Error VQE elevado: {resultado['error_abs']}"
    print("VQE_SIMULADOR_OK:", resultado)
