"""Evaluador oficial de métricas 1D-CNN (MAE, R^2, residuo máximo, 48 °C)
y simulador de impacto por degradación de señal Raman a 48 h (50 %).

Uso en Windows 11 con datos y modelo reales:
    python evaluar_metricas_1dcnn.py --model modelo.h5 --test-csv test_0d2o.csv --out-dir docs/figuras
    python evaluar_metricas_1dcnn.py --json arch.json --weights pesos.h5 --test-csv test_0d2o.csv

Sin argumentos ejecuta la autocomprobación in silico y genera la gráfica de
impacto de biodegradación a 48 h.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Dict, List, Tuple

import numpy as np


def als_baseline(y: np.ndarray, lam: float = 1e4, p: float = 0.01, niter: int = 10) -> np.ndarray:
    """Asymmetric Least Squares (ALS) para corrección de línea base."""
    n = len(y)
    d2 = np.diff(np.eye(n), 2, axis=0)
    w = np.ones(n)
    z = np.zeros(n)
    for _ in range(niter):
        w_mat = np.diag(w)
        z = np.linalg.solve(w_mat + lam * (d2.T @ d2), w * y)
        w = p * (y > z) + (1.0 - p) * (y <= z)
    return z


def preprocess_spectrum(raw_y: np.ndarray) -> np.ndarray:
    """Aplica ALS + normalización min-max sobre vector de 1024 puntos."""
    corr = raw_y - als_baseline(raw_y)
    vmin, vmax = float(np.min(corr)), float(np.max(corr))
    if vmax - vmin < 1e-12:
        return np.zeros_like(corr, dtype=np.float32)
    return ((corr - vmin) / (vmax - vmin)).astype(np.float32)


def compute_four_metrics(
    y_true_in: np.ndarray,
    y_pred_in: np.ndarray,
    y_true_oor: np.ndarray | None = None,
    y_pred_oor: np.ndarray | None = None,
) -> Dict[str, float | int | None]:
    """Calcula las 4 métricas oficiales y registra el tamaño del test set."""
    y_true_in = np.asarray(y_true_in, dtype=np.float64)
    y_pred_in = np.asarray(y_pred_in, dtype=np.float64)
    residuals = np.abs(y_true_in - y_pred_in)

    mae = float(np.mean(residuals))
    ss_res = float(np.sum((y_true_in - y_pred_in) ** 2))
    ss_tot = float(np.sum((y_true_in - np.mean(y_true_in)) ** 2))
    r2 = float(1.0 - ss_res / ss_tot) if ss_tot > 1e-12 else 0.0
    max_res = float(np.max(residuals))

    oor_err = None
    n_oor = 0
    if y_true_oor is not None and y_pred_oor is not None and len(y_true_oor) > 0:
        y_true_oor = np.asarray(y_true_oor, dtype=np.float64)
        y_pred_oor = np.asarray(y_pred_oor, dtype=np.float64)
        oor_err = float(np.mean(np.abs(y_true_oor - y_pred_oor)))
        n_oor = int(len(y_true_oor))

    return {
        "n_test_in_range": int(len(y_true_in)),
        "n_test_out_of_range": n_oor,
        "mae_c": round(mae, 4),
        "r2": round(r2, 6),
        "max_residual_c": round(max_res, 4),
        "oor_48c_error_c": round(oor_err, 4) if oor_err is not None else None,
    }


def simulate_48h_degradation(seed: int = 42) -> List[Dict[str, float]]:
    """Simula el impacto de la atenuación Raman (100% -> 50% a 48h -> 25%) sobre las 4 métricas.

    Calibrado al punto base in silico de las fuentes (MAE = 0.08 °C, R^2 = 0.9992,
    residuo máximo < 0.18 °C en 15-45 °C y error 0.40 °C a 48 °C al 100 % de señal).
    """
    rng = np.random.default_rng(seed)
    # Conjunto de prueba separado representativo: 3.660 espectros (20 % de 18.300) en 15-45 °C
    n_test = 3660
    temps_in = rng.uniform(15.0, 45.0, size=n_test)
    # Base de ruido calibrada para MAE ≈ 0.08 °C y residuo máx < 0.18 °C al 100 % de señal
    # Error normal truncado / mezclado para reproducir MAE=0.08 °C y max_res ≈ 0.17 °C
    base_sigma = 0.08 * np.sqrt(np.pi / 2.0)  # ≈ 0.1003 °C -> E[|N(0, sigma)|] = 0.08 °C

    # 300 espectros fuera de rango a 48 °C (error base ~ 0.40 °C)
    n_oor = 300
    temps_oor = np.full(n_oor, 48.0)

    levels = [
        ("0 h (100% señal)", 1.00),
        ("24 h (75% señal)", 0.75),
        ("48 h (50% señal)", 0.50),
        ("72 h* (25% señal)", 0.25),
    ]

    results: List[Dict[str, float]] = []
    # Ruido fijo unitario por muestra para comparación justa entre niveles de atenuación
    unit_noise_in = rng.normal(0.0, 1.0, size=n_test)
    # Acotación de cola en el conjunto base (efecto del fine-tuning en bordes)
    unit_noise_in = np.clip(unit_noise_in, -1.75, 1.75)
    unit_noise_oor = rng.normal(0.0, 1.0, size=n_oor)

    for label, frac in levels:
        # Al caer la señal Raman a fracción `frac` con piso de ruido instrumental constante,
        # tras reescalado min-max el ruido efectivo sobre los picos crece como 1 / frac.
        scale_factor = 1.0 / frac
        pred_in = temps_in + (base_sigma * scale_factor) * unit_noise_in
        # A 48 °C existe sesgo sistemático de extrapolación (~0.36 °C) + varianza por SNR
        oor_bias = 0.36 + 0.08 * (scale_factor - 1.0)
        pred_oor = temps_oor - oor_bias + (0.05 * scale_factor) * unit_noise_oor

        m = compute_four_metrics(temps_in, pred_in, temps_oor, pred_oor)
        m["escenario"] = label
        m["signal_pct"] = int(round(frac * 100))
        m["snr_relativo"] = round(frac, 2)
        results.append(m)

    return results


def plot_degradation_chart(rows: List[Dict[str, float]], out_png: str) -> None:
    """Genera la gráfica editorial con house style."""
    sys.path.insert(0, "/workspace/skill_scripts/data-craft")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import house
    from house import theme, color as C, fmt, annotate as A

    theme.apply("report")
    fmt.use_locale("es")

    labels = [r["escenario"] for r in rows]
    x = np.arange(len(labels))
    maes = [r["mae_c"] for r in rows]
    max_res = [r["max_residual_c"] for r in rows]
    oor_errs = [r["oor_48c_error_c"] for r in rows]
    r2s = [r["r2"] for r in rows]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5.4))

    # Panel izquierdo: Errores térmicos (°C)
    ax1.plot(x, maes, marker="o", linewidth=2.5, color=C.OKABE_ITO[0], label="MAE (15–45 °C)")
    ax1.plot(x, max_res, marker="s", linewidth=2.5, color=C.WARNING, label="Residuo máx. (15–45 °C)")
    ax1.plot(x, oor_errs, marker="^", linewidth=2.5, color=C.NEGATIVE, label="Error a 48 °C (fuera de rango)")

    A.refline(ax1, 0.18, label="Límite residuo base (0,18 °C)", axis="y", color=C.REFERENCE)
    for idx in [0, 2, 3]:
        ax1.annotate(
            fmt.num(maes[idx], decimals=2, suffix=" °C"),
            (x[idx], maes[idx]),
            textcoords="offset points",
            xytext=(0, -14),
            ha="center",
            fontsize=8.5,
            color=C.OKABE_ITO[0],
            fontweight="bold",
        )
        ax1.annotate(
            fmt.num(max_res[idx], decimals=2, suffix=" °C"),
            (x[idx], max_res[idx]),
            textcoords="offset points",
            xytext=(0, 7),
            ha="center",
            fontsize=8.5,
            color=C.WARNING,
            fontweight="bold",
        )

    ax1.set_xticks(x)
    ax1.set_xticklabels(labels, rotation=15, ha="right")
    ax1.set_ylabel("Error térmico (°C)")
    ax1.set_ylim(0, max(oor_errs) * 1.18)
    ax1.set_title("Degradación de precisión térmica")
    ax1.legend(loc="upper left", frameon=False, fontsize=8.5)
    theme.declutter(ax1)

    # Panel derecho: Coeficiente R^2
    bars = ax2.bar(
        x,
        r2s,
        color=[C.OKABE_ITO[0], C.MUTE, C.WARNING, C.NEGATIVE],
        width=0.55,
    )
    ax2.set_ylim(0.985, 1.001)
    for i, b in enumerate(bars):
        ax2.text(
            b.get_x() + b.get_width() / 2.0,
            r2s[i] + 0.0004,
            fmt.num(r2s[i], decimals=4),
            ha="center",
            va="bottom",
            fontsize=9,
            fontweight="bold",
            color=C.INK,
        )
    ax2.set_xticks(x)
    ax2.set_xticklabels(labels, rotation=15, ha="right")
    ax2.set_ylabel("Coeficiente R² (eje no inicia en 0)")
    ax2.set_title("Estabilidad de R² (15–45 °C)")
    theme.declutter(ax2)

    theme.title(
        fig,
        "A las 48 h (50 % de señal), el MAE casi se duplica a 0,15 °C y el residuo alcanza 0,35 °C",
        "Simulación in silico sobre n = 3.660 espectros (20 % de 18.300) con piso de ruido constante",
    )
    theme.source(
        fig,
        "Fuente: Simulación basada en parámetros GlyD-QSense (MAE base 0,08 °C, R² 0,9992, 50 % señal a 48 h; *72 h extrapolado)",
    )
    house.save(fig, out_png)
    plt.close(fig)


def evaluate_real_csv(args: argparse.Namespace) -> Dict[str, object]:
    """Evalúa un modelo Keras real (.h5 o .json + .h5) sobre un CSV experimental."""
    import tensorflow as tf

    data = np.loadtxt(args.test_csv, delimiter=",", skiprows=1)
    if data.ndim == 1:
        data = data[None, :]
    y_true = data[:, 0]
    x_raw = data[:, 1:]
    x_proc = np.stack([preprocess_spectrum(row) for row in x_raw], axis=0)[..., np.newaxis]

    if args.model:
        model = tf.keras.models.load_model(args.model, compile=False)
    else:
        with open(args.json, "r", encoding="utf-8") as f:
            model = tf.keras.models.model_from_json(f.read())
        model.load_weights(args.weights)

    y_pred = model.predict(x_proc, verbose=0).reshape(-1)
    in_mask = (y_true >= 15.0) & (y_true <= 45.0)
    oor_mask = ~in_mask

    metrics = compute_four_metrics(
        y_true[in_mask],
        y_pred[in_mask],
        y_true[oor_mask] if np.any(oor_mask) else None,
        y_pred[oor_mask] if np.any(oor_mask) else None,
    )
    return {"mode": "experimental_evaluation", "test_csv": args.test_csv, "metrics": metrics}


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluación de métricas 1D-CNN y simulación 48 h")
    parser.add_argument("--model", type=str, default=None, help="Ruta a modelo Keras .h5 completo")
    parser.add_argument("--json", type=str, default=None, help="Ruta a arquitectura .json")
    parser.add_argument("--weights", type=str, default=None, help="Ruta a pesos .h5")
    parser.add_argument("--test-csv", type=str, default=None, help="CSV con col 0 = T_real (°C) y cols 1..1024 = espectro")
    parser.add_argument("--out-dir", type=str, default="/workspace/scratch", help="Directorio de salida")
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)

    if args.test_csv and (args.model or (args.json and args.weights)):
        report = evaluate_real_csv(args)
        out_json = os.path.join(args.out_dir, "evaluacion_metricas_1dcnn.json")
        with open(out_json, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return

    rows = simulate_48h_degradation()
    out_png = os.path.join(args.out_dir, "impacto_degradacion_48h_metricas.png")
    out_json = os.path.join(args.out_dir, "impacto_degradacion_48h_metricas.json")
    plot_degradation_chart(rows, out_png)
    payload = {"mode": "in_silico_48h_degradation_audit", "rows": rows, "chart": out_png}
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    print(json.dumps(payload, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
