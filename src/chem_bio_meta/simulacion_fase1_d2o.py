"""
Módulo: src/chem_bio_meta/simulacion_fase1_d2o.py
Proyecto: GlyD-QSense + Consorcio Multiescala (P202630001)
Autoría: Lázaro López Paz (El Prat de Llobregat, Barcelona, España) e Inteligencia Artificial

Descripción:
Generador de datos espectrales sintéticos (1024 puntos) y pipeline de preprocesamiento
(ALS + normalización min-max) para la Fase 1 comparativa en células HeLa:
Grupo Control (15% D2O) vs Grupo Experimental (0% D2O) en 0h, 2h, 6h, 12h, 24h y 48h.
Los parámetros cinéticos de intercambio isotópico sin D2O se modelan como [HIPÓTESIS].
"""

from __future__ import annotations

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import spsolve

# [HECHO] Especificaciones espectrales del sistema GlyD-QSense
N_PUNTOS_ESPECTRO = 1024
RANGO_CM1 = (50.0, 3200.0)
FONONES_CM1 = (62.0, 98.0, 152.0, 210.0)
ESTIRAMIENTOS_CD_CM1 = (2120.0, 2185.0, 2230.0)
BANDA_CH_CM1 = (2880.0, 2935.0, 3060.0)  # Ruido biológico C-H (2800-3100 cm^-1)
TIEMPOS_H = (0.0, 2.0, 6.0, 12.0, 24.0, 48.0)


def als_baseline(y: np.ndarray, lam: float = 1e5, p: float = 0.01, niter: int = 10) -> np.ndarray:
    """[MODELO] Corrección de línea base por Mínimos Cuadrados Asimétricos (ALS)."""
    L = len(y)
    D = sparse.diags([1.0, -2.0, 1.0], [0, -1, -2], shape=(L, L - 2))
    D_term = lam * D.dot(D.transpose())
    w = np.ones(L)
    z = y.copy()
    for _ in range(niter):
        W = sparse.spdiags(w, 0, L, L)
        Z = W + D_term
        z = spsolve(Z.tocsc(), w * y)
        w = p * (y > z) + (1.0 - p) * (y < z)
    return z


def minmax_norm(y: np.ndarray) -> np.ndarray:
    """[MODELO] Normalización min-max en [0, 1]."""
    y_min, y_max = float(np.min(y)), float(np.max(y))
    if y_max - y_min < 1e-12:
        return np.zeros_like(y)
    return (y - y_min) / (y_max - y_min)


def _lorentziana(x: np.ndarray, x0: float, gamma: float, amp: float) -> np.ndarray:
    return amp * (gamma ** 2) / ((x - x0) ** 2 + gamma ** 2)


def generar_espectro_fase1(
    tiempo_h: float,
    d2o_pct: float,
    temperatura_c: float = 36.9,
    seed: int = 7,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Genera un espectro Raman sintético de 1024 puntos para un punto horario de Fase 1.
    - En 15% D2O: retiene 50% de intensidad C-D a las 48h ([HECHO] en dossier).
    - En 0% D2O: simula decaimiento acelerado e intrusión C-H ([HIPÓTESIS] / [NO_CONFIRMADO]).
    """
    rng = np.random.default_rng(seed + int(tiempo_h * 10) + int(d2o_pct))
    x = np.linspace(RANGO_CM1[0], RANGO_CM1[1], N_PUNTOS_ESPECTRO)

    # Factor de retención de señal C-D
    if d2o_pct >= 15.0:
        # Calibrado para caer al 50% en 48h: exp(-k * 48) = 0.5 -> k = ln(2)/48
        k_cd = np.log(2.0) / 48.0
        amp_ch = 0.01  # Mínimo residual protegido
    else:
        # [HIPÓTESIS] Intercambio protónico acelerado en 0% D2O (t_1/2 simulado ~ 18h)
        k_cd = np.log(2.0) / 18.0
        amp_ch = 0.25 * (1.0 - np.exp(-tiempo_h / 18.0)) + 0.02

    factor_cd = float(np.exp(-k_cd * tiempo_h))
    delta_t = temperatura_c - 36.9

    y = np.zeros_like(x)
    # Fonones de baja frecuencia con desplazamiento anarmónico térmico (~0.35 cm^-1 / °C)
    for f0 in FONONES_CM1:
        y += _lorentziana(x, f0 - 0.35 * delta_t, gamma=7.0, amp=0.85 * factor_cd)

    # Estiramientos C-D en la ventana silente (2100-2300 cm^-1)
    for idx, cd0 in enumerate(ESTIRAMIENTOS_CD_CM1):
        peso = 1.0 if idx == 1 else 0.72
        y += _lorentziana(x, cd0 - 0.15 * delta_t, gamma=9.0, amp=peso * factor_cd)

    # Ruido biológico C-H (2800-3100 cm^-1)
    for ch0 in BANDA_CH_CM1:
        y += _lorentziana(x, ch0, gamma=28.0, amp=amp_ch)

    # Línea base fluorescente + ruido instrumental
    baseline = 0.18 + 0.08 * np.sin(x / 900.0) + 0.03 * (x / 3200.0)
    ruido = rng.normal(0.0, 0.008, size=N_PUNTOS_ESPECTRO)
    y_bruto = y + baseline + ruido

    y_corr = y_bruto - als_baseline(y_bruto)
    y_norm = minmax_norm(np.clip(y_corr, 0.0, None))
    return x, y_bruto, y_norm


def ejecutar_simulacion_comparativa() -> list[dict]:
    """Ejecuta la matriz completa de tiempos para 15% D2O vs 0% D2O."""
    resumen = []
    for d2o in (15.0, 0.0):
        for t in TIEMPOS_H:
            x, _, y_norm = generar_espectro_fase1(t, d2o_pct=d2o)
            mask_cd = (x >= 2100.0) & (x <= 2300.0)
            mask_ch = (x >= 2800.0) & (x <= 3100.0)
            pico_cd = float(np.max(y_norm[mask_cd]))
            pico_ch = float(np.max(y_norm[mask_ch]))
            snr_cd_ch = pico_cd / max(pico_ch, 1e-6)
            resumen.append({
                "grupo_d2o_pct": d2o,
                "tiempo_h": t,
                "puntos": len(x),
                "pico_cd_norm": round(pico_cd, 4),
                "pico_ch_norm": round(pico_ch, 4),
                "ratio_cd_ch": round(snr_cd_ch, 2),
            })
    return resumen


if __name__ == "__main__":
    filas = ejecutar_simulacion_comparativa()
    assert len(filas) == 12, "Deben generarse 12 puntos (2 grupos x 6 tiempos)"
    assert all(f["puntos"] == 1024 for f in filas), "Cada espectro debe tener 1024 puntos"
    for f in filas:
        print(f)
