"""
Módulo: src/chem_bio_meta/coupled_models.py
Proyecto: GlyD-QSense + Marco Consorcio Multiescala (P202630001)
Agentes: CHEMBIO-03 (SUB-CHEM-KIN, SUB-BIO-SENS) + QMETA-02 (SUB-META-WAVE)

Descripción:
Implementa ecuaciones acopladas de transporte/reacción química, transducción
en escala logarítmica y respuesta electromagnética compleja en unidades SI.
Todas las variables no medidas directamente en las fuentes se marcan como
[NO_CONFIRMADO] y aceptan valores simbólicos ilustrativos para simulación.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple
import numpy as np


# Constantes físicas y espectrales de referencia [HECHO en fuentes GlyD-QSense]
FONONES_BAJA_FREQ_CM1: Tuple[float, ...] = (62.0, 98.0, 152.0, 210.0)  # [HECHO]
BANDAS_CD_SILENTE_CM1: Tuple[float, ...] = (2120.0, 2185.0, 2230.0)  # [HECHO]
TAMANO_CRISTAL_M: float = 220e-9  # 220 nm [HECHO]
T_MIN_K: float = 288.15  # 15.0 °C [HECHO]
T_MAX_K: float = 318.15  # 45.0 °C [HECHO]


@dataclass(frozen=True)
class ParametrosTransporteSI:
    """Parámetros en unidades SI estrictas para transporte/reacción [MODELO]."""

    longitud_m: float = 1.0e-5  # Dominio celular/interfaz 10 um [MODELO]
    n_nodos: int = 51  # Discretización espacial [MODELO]
    difusividad_m2_s: float = 1.0e-11  # D_i [MODELO / NO_CONFIRMADO en tejido]
    constante_cinetica_s: float = 0.0  # k_r [NO_CONFIRMADO]
    temperatura_local_k: float = 310.05  # T_loc (~36.9 °C inicial HeLa) [NO_CONFIRMADO en interfaz]
    fuente_campo_mol_m3_s: float = 0.0  # S_i(E_loc) [NO_CONFIRMADO]
    estado_evidencia: Dict[str, str] = None  # Trazabilidad

    def __post_init__(self) -> None:
        if self.longitud_m <= 0 or self.n_nodos < 5:
            raise ValueError("longitud_m debe ser > 0 y n_nodos >= 5")
        if self.difusividad_m2_s < 0 or self.constante_cinetica_s < 0:
            raise ValueError("D_i y k_r deben ser no negativos")
        if self.temperatura_local_k <= 0:
            raise ValueError("temperatura_local_k debe ser > 0 K")
        if self.estado_evidencia is None:
            object.__setattr__(
                self,
                "estado_evidencia",
                {
                    "D_i": "MODELO",
                    "k_r": "NO_CONFIRMADO",
                    "T_loc": "NO_CONFIRMADO",
                    "S_i": "NO_CONFIRMADO",
                },
            )


def simular_transporte_reaccion_1d(
    c_inicial_mol_m3: np.ndarray,
    params: ParametrosTransporteSI,
    tiempo_total_s: float,
    dt_s: float | None = None,
) -> Dict[str, object]:
    """
    Resuelve dc_i/dt = D_i * d^2(c_i)/dx^2 - k_r * c_i + S_i [MODELO]
    con condiciones de contorno de flujo nulo (Neumann homogéneas) en los extremos.
    """
    if c_inicial_mol_m3.shape != (params.n_nodos,):
        raise ValueError(f"Se esperaba vector de forma ({params.n_nodos},)")
    if np.any(c_inicial_mol_m3 < 0):
        raise ValueError("La concentración inicial no puede ser negativa")

    dx = params.longitud_m / (params.n_nodos - 1)
    # Paso temporal estable CFL para esquema explícito: dt <= 0.4 * dx^2 / (2 * D)
    if dt_s is None:
        if params.difusividad_m2_s > 0:
            dt_s = min(0.4 * (dx**2) / (2.0 * params.difusividad_m2_s), tiempo_total_s / 10.0)
        else:
            dt_s = tiempo_total_s / 100.0

    n_pasos = max(1, int(np.ceil(tiempo_total_s / dt_s)))
    dt = tiempo_total_s / n_pasos
    r_cfl = params.difusividad_m2_s * dt / (dx**2)
    if r_cfl > 0.5:
        raise ValueError(f"Inestabilidad numérica CFL: r={r_cfl:.3f} > 0.5")

    c = c_inicial_mol_m3.astype(float).copy()
    masa_inicial = float(np.trapezoid(c, dx=dx))

    for _ in range(n_pasos):
        lap = np.zeros_like(c)
        lap[1:-1] = (c[2:] - 2.0 * c[1:-1] + c[:-2]) / (dx**2)
        # Condiciones de Neumann homogéneas (flujo nulo en fronteras)
        lap[0] = 2.0 * (c[1] - c[0]) / (dx**2)
        lap[-1] = 2.0 * (c[-2] - c[-1]) / (dx**2)

        c = c + dt * (
            params.difusividad_m2_s * lap
            - params.constante_cinetica_s * c
            + params.fuente_campo_mol_m3_s
        )
        c = np.maximum(c, 0.0)

    masa_final = float(np.trapezoid(c, dx=dx))
    return {
        "estado_evidencia": "MODELO",
        "no_confirmado": ["k_r", "T_loc", "S_i"],
        "n_pasos": n_pasos,
        "dt_s": dt,
        "cfl": r_cfl,
        "masa_inicial_mol_m2": masa_inicial,
        "masa_final_mol_m2": masa_final,
        "error_conservacion_rel": abs(masa_final - masa_inicial) / max(masa_inicial, 1e-15),
        "c_final_mol_m3": c,
    }


def transduccion_logaritmica(
    senal: np.ndarray,
    senal_ref: float = 1.0,
    eps: float = 1e-12,
) -> np.ndarray:
    """
    Calcula S_log = log10(max(senal, eps) / senal_ref) [MODELO].
    Evita singularidades en cero y comprime órdenes de magnitud en biosensado.
    """
    if senal_ref <= 0:
        raise ValueError("senal_ref debe ser > 0")
    arr = np.asarray(senal, dtype=float)
    return np.log10(np.maximum(arr, eps) / senal_ref)


def permitividad_compleja_lorentz(
    nu_cm1: np.ndarray,
    eps_inf: float = 2.2,
    osciladores_cm1: Tuple[float, ...] = FONONES_BAJA_FREQ_CM1,
    fuerzas: Tuple[float, ...] = (0.15, 0.12, 0.10, 0.08),
    amortiguamientos_cm1: Tuple[float, ...] = (8.0, 10.0, 12.0, 14.0),
) -> Dict[str, object]:
    """
    Modelo de respuesta dieléctrica compleja epsilon(omega) = eps' + i*eps'' [MODELO]
    centrado en los modos fonónicos de GlyD-QSense [HECHO en frecuencias].
    Nota: eps_inf, fuerzas y amortiguamientos son simbólicos ilustrativos [NO_CONFIRMADO].
    """
    if not (len(osciladores_cm1) == len(fuerzas) == len(amortiguamientos_cm1)):
        raise ValueError("Los vectores de osciladores deben tener la misma longitud")

    nu = np.asarray(nu_cm1, dtype=float)
    eps = np.full_like(nu, fill_value=eps_inf, dtype=np.complex128)
    for nu0, f_j, gamma_j in zip(osciladores_cm1, fuerzas, amortiguamientos_cm1):
        eps += (f_j * (nu0**2)) / ((nu0**2 - nu**2) - 1j * gamma_j * nu)

    return {
        "estado_evidencia": "MODELO",
        "no_confirmado": ["eps_inf", "fuerzas_oscilador", "amortiguamientos"],
        "nu_cm1": nu,
        "epsilon_compleja": eps,
        "eps_real": eps.real,
        "eps_imag": eps.imag,
    }


if __name__ == "__main__":
    # 1. Prueba de conservación de masa pura (k_r=0, S_i=0)
    p_cons = ParametrosTransporteSI(constante_cinetica_s=0.0, fuente_campo_mol_m3_s=0.0)
    x = np.linspace(0.0, p_cons.longitud_m, p_cons.n_nodos)
    c0 = np.exp(-((x - 0.5 * p_cons.longitud_m) / 1.5e-6) ** 2)
    res_cons = simular_transporte_reaccion_1d(c0, p_cons, tiempo_total_s=0.5)
    assert res_cons["error_conservacion_rel"] < 1e-6, "Fallo en conservación de masa"

    # 2. Prueba con reacción cinética simbólica (k_r > 0)
    p_reac = ParametrosTransporteSI(constante_cinetica_s=0.2)
    res_reac = simular_transporte_reaccion_1d(c0, p_reac, tiempo_total_s=0.5)
    assert res_reac["masa_final_mol_m2"] < res_reac["masa_inicial_mol_m2"]

    # 3. Prueba de escala logarítmica
    s_log = transduccion_logaritmica(np.array([1e-3, 1.0, 1e3]))
    assert np.allclose(s_log, [-3.0, 0.0, 3.0])

    # 4. Prueba de permitividad compleja en fonones y ventana silente
    nu_grid = np.linspace(50.0, 2300.0, 1024)
    res_eps = permitividad_compleja_lorentz(nu_grid)
    assert np.all(res_eps["eps_imag"] >= 0.0), "eps'' debe ser >= 0 en medio pasivo"

    print(
        {
            "modulo": "coupled_models.py",
            "conservacion_error_rel": round(res_cons["error_conservacion_rel"], 10),
            "decaimiento_masa_pct": round(
                100.0 * (1.0 - res_reac["masa_final_mol_m2"] / res_reac["masa_inicial_mol_m2"]), 2
            ),
            "eps_imag_max": round(float(np.max(res_eps["eps_imag"])), 4),
            "status": "OK",
        }
    )
