"""
gradcam_1dcnn.py — Auditoría física mediante Grad-CAM 1D para la red 1D-CNN de GlyD-QSense.

Funcionalidad:
1. Preprocesa espectros Raman de 1024 puntos (50–3200 cm^-1) con corrección ALS
   (Asymmetric Least Squares) y normalización min-max.
2. Carga un modelo Keras entrenado (.h5 o .json + .h5) con la arquitectura 1D-CNN
   de GlyD-QSense (bloques Conv1D de 128, 256 y 512 filtros, BatchNorm,
   GlobalAveragePooling1D y capas densas 256/128 con Dropout).
3. Calcula Grad-CAM sobre la última capa convolucional 1D mediante tf.GradientTape,
   interpolando el mapa de activación a los 1024 puntos espectrales.
4. Audita si la atención de la red se concentra en los fonones de baja frecuencia
   (< 100 cm^-1: modos 62 y 98 cm^-1) y permanece insensible al ruido C-H (2800–3100 cm^-1).
5. Genera una figura comparativa (.png) y un reporte diagnóstico (.json).

Uso en Windows 11:
  python gradcam_1dcnn.py --model ruta/modelo.h5 --spectrum ruta/espectro.csv
  python gradcam_1dcnn.py --json ruta/arq.json --weights ruta/pesos.h5 --spectrum ruta/espectro.csv
  python gradcam_1dcnn.py   (ejecuta autocomprobación sintética en modo simulación)
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy import sparse
from scipy.sparse.linalg import spsolve
import tensorflow as tf


def als_baseline(y: np.ndarray, lam: float = 1e5, p: float = 0.01, niter: int = 10) -> np.ndarray:
    """Corrección de línea base mediante Asymmetric Least Squares (ALS)."""
    L = len(y)
    D = sparse.diags([1.0, -2.0, 1.0], [0, -1, -2], shape=(L, L - 2), format="csc")
    w = np.ones(L)
    Z_base = lam * D.dot(D.transpose())
    for _ in range(niter):
        W = sparse.spdiags(w, 0, L, L, format="csc")
        Z = W + Z_base
        z = spsolve(Z, w * y)
        w = p * (y > z) + (1.0 - p) * (y < z)
    return z


def preprocess_spectrum(y_raw: np.ndarray) -> np.ndarray:
    """Aplica corrección ALS y normalización min-max sobre un espectro de 1024 puntos."""
    y = np.asarray(y_raw, dtype=np.float64).ravel()
    if y.size != 1024:
        raise ValueError(f"Se esperaban 1024 puntos espectrales, recibidos: {y.size}")
    baseline = als_baseline(y)
    corrected = np.maximum(y - baseline, 0.0)
    vmin, vmax = float(corrected.min()), float(corrected.max())
    if vmax - vmin < 1e-12:
        return np.zeros_like(corrected, dtype=np.float32)
    return ((corrected - vmin) / (vmax - vmin)).astype(np.float32)


def build_glyd_1dcnn(input_length: int = 1024) -> tf.keras.Model:
    """Construye la arquitectura 1D-CNN especificada en las fuentes de GlyD-QSense."""
    inputs = tf.keras.Input(shape=(input_length, 1), name="raman_spectrum")
    x = inputs
    for idx, filters in enumerate((128, 256, 512), start=1):
        x = tf.keras.layers.Conv1D(
            filters=filters,
            kernel_size=5,
            padding="same",
            activation="relu",
            name=f"conv1d_block_{idx}",
        )(x)
        x = tf.keras.layers.BatchNormalization(name=f"bn_block_{idx}")(x)
        if idx < 3:
            x = tf.keras.layers.MaxPooling1D(pool_size=2, name=f"pool_{idx}")(x)

    x = tf.keras.layers.GlobalAveragePooling1D(name="global_avg_pool")(x)
    x = tf.keras.layers.Dense(256, activation="relu", name="dense_256")(x)
    x = tf.keras.layers.Dropout(0.2, name="dropout_1")(x)
    x = tf.keras.layers.Dense(128, activation="relu", name="dense_128")(x)
    x = tf.keras.layers.Dropout(0.2, name="dropout_2")(x)
    outputs = tf.keras.layers.Dense(1, activation="linear", name="temperature_c")(x)
    return tf.keras.Model(inputs=inputs, outputs=outputs, name="GlyD_QSense_1DCNN")


def find_last_conv1d_layer(model: tf.keras.Model) -> str:
    """Localiza automáticamente la última capa Conv1D del modelo."""
    for layer in reversed(model.layers):
        if isinstance(layer, tf.keras.layers.Conv1D):
            return layer.name
    raise ValueError("El modelo no contiene ninguna capa Conv1D.")


def compute_gradcam_1d(
    model: tf.keras.Model,
    spectrum_norm: np.ndarray,
    layer_name: Optional[str] = None,
) -> Tuple[float, np.ndarray, str]:
    """Calcula la predicción de temperatura y el mapa Grad-CAM 1D normalizado [0, 1]."""
    target_layer = layer_name or find_last_conv1d_layer(model)
    grad_model = tf.keras.Model(
        inputs=model.inputs,
        outputs=[model.get_layer(target_layer).output, model.output],
    )
    x_in = tf.convert_to_tensor(spectrum_norm[None, :, None], dtype=tf.float32)

    with tf.GradientTape() as tape:
        conv_outputs, predictions = grad_model(x_in, training=False)
        pred_temp = predictions[:, 0]

    grads = tape.gradient(pred_temp, conv_outputs)
    pooled_grads = tf.reduce_mean(grads, axis=(0, 1))
    conv_map = conv_outputs[0]
    heatmap = tf.reduce_sum(conv_map * pooled_grads, axis=-1)
    heatmap = tf.abs(heatmap).numpy()  # En regresión térmica importan contribuciones positivas y negativas

    if heatmap.max() > 1e-12:
        heatmap = heatmap / heatmap.max()
    else:
        heatmap = np.zeros_like(heatmap)

    x_src = np.linspace(0.0, 1.0, len(heatmap))
    x_dst = np.linspace(0.0, 1.0, len(spectrum_norm))
    heatmap_1024 = np.interp(x_dst, x_src, heatmap)
    return float(pred_temp.numpy()[0]), heatmap_1024, target_layer


def audit_gradcam_regions(wavenumbers: np.ndarray, heatmap: np.ndarray) -> dict:
    """Evalúa la distribución de atención Grad-CAM por regiones físicas del espectro."""
    total = float(np.sum(heatmap)) + 1e-12
    mask_phonon_low = wavenumbers < 100.0
    mask_silent = (wavenumbers >= 2100.0) & (wavenumbers <= 2300.0)
    mask_ch = (wavenumbers >= 2800.0) & (wavenumbers <= 3100.0)

    return {
        "mean_activation_phonon_lt_100": round(float(np.mean(heatmap[mask_phonon_low])), 4),
        "mean_activation_silent_2100_2300": round(float(np.mean(heatmap[mask_silent])), 4),
        "mean_activation_ch_2800_3100": round(float(np.mean(heatmap[mask_ch])), 4),
        "share_phonon_lt_100_pct": round(100.0 * float(np.sum(heatmap[mask_phonon_low])) / total, 2),
        "share_ch_2800_3100_pct": round(100.0 * float(np.sum(heatmap[mask_ch])) / total, 2),
    }


def save_gradcam_plot(
    wavenumbers: np.ndarray,
    spectrum_norm: np.ndarray,
    heatmap: np.ndarray,
    pred_temp: float,
    layer_name: str,
    out_png: Path,
    subtitle_note: str,
) -> None:
    """Genera y guarda la figura del espectro Raman con el mapa Grad-CAM superpuesto."""
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 6.2), sharex=True, gridspec_kw={"height_ratios": [2.2, 1.0]})

    ax1.axvspan(50, 100, color="#009e73", alpha=0.12, label="Fonones < 100 cm^-1 (62, 98 cm^-1)")
    ax1.axvspan(2100, 2300, color="#0072b2", alpha=0.10, label="Ventana silente C-D (2100–2300 cm^-1)")
    ax1.axvspan(2800, 3100, color="#d55e00", alpha=0.10, label="Ruido biológico C-H (2800–3100 cm^-1)")
    ax1.plot(wavenumbers, spectrum_norm, color="#222222", linewidth=1.3, label="Espectro preprocesado (ALS + min-max)")
    ax1.set_ylabel("Intensidad normalizada")
    ax1.set_title(
        f"Auditoría Grad-CAM 1D-CNN — Predicción: {pred_temp:.2f} °C (capa: {layer_name})\n{subtitle_note}",
        loc="left",
        fontsize=11,
        fontweight="bold",
    )
    ax1.legend(loc="upper right", fontsize=8, frameon=True)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)

    ax2.fill_between(wavenumbers, 0.0, heatmap, color="#0072b2", alpha=0.35)
    ax2.plot(wavenumbers, heatmap, color="#0072b2", linewidth=1.5)
    ax2.set_ylabel("Atención Grad-CAM")
    ax2.set_xlabel("Desplazamiento Raman (cm^-1)")
    ax2.set_ylim(0.0, 1.08)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)

    fig.tight_layout()
    fig.savefig(out_png, dpi=200, bbox_inches="tight")
    plt.close(fig)


def generate_synthetic_0d2o_spectrum(wavenumbers: np.ndarray) -> np.ndarray:
    """Genera un espectro sintético de prueba (0 % D2O, 24 h) para autocomprobación."""
    y = 0.08 + 0.00004 * wavenumbers
    for pos, amp, width in (
        (62.0, 0.90, 8.0),
        (98.0, 0.72, 9.0),
        (152.0, 0.55, 10.0),
        (210.0, 0.45, 10.0),
        (2120.0, 0.65, 12.0),
        (2185.0, 0.85, 12.0),
        (2230.0, 0.60, 12.0),
        (2920.0, 0.48, 35.0),
    ):
        y += amp * np.exp(-0.5 * ((wavenumbers - pos) / width) ** 2)
    return y


def main() -> None:
    parser = argparse.ArgumentParser(description="Auditoría Grad-CAM 1D para GlyD-QSense")
    parser.add_argument("--model", type=str, default=None, help="Ruta al modelo completo Keras (.h5)")
    parser.add_argument("--json", type=str, default=None, help="Ruta a la arquitectura del modelo (.json)")
    parser.add_argument("--weights", type=str, default=None, help="Ruta a los pesos del modelo (.h5)")
    parser.add_argument("--spectrum", type=str, default=None, help="Ruta al espectro (.csv o .npy) de 1024 puntos")
    parser.add_argument("--layer", type=str, default=None, help="Nombre opcional de la capa Conv1D objetivo")
    parser.add_argument("--out-dir", type=str, default=".", help="Directorio de salida para PNG y JSON")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    wavenumbers = np.linspace(50.0, 3200.0, 1024)

    if args.model:
        model = tf.keras.models.load_model(args.model)
        model_mode = "loaded_h5_model"
    elif args.json and args.weights:
        with open(args.json, "r", encoding="utf-8") as f:
            model = tf.keras.models.model_from_json(f.read())
        model.load_weights(args.weights)
        model_mode = "loaded_json_weights"
    else:
        model = build_glyd_1dcnn(1024)
        model_mode = "synthetic_architecture_selftest"

    if args.spectrum:
        spec_path = Path(args.spectrum)
        if spec_path.suffix.lower() == ".npy":
            raw_spec = np.load(spec_path)
        else:
            raw_spec = np.loadtxt(spec_path, delimiter=",")
            if raw_spec.ndim == 2:
                if raw_spec.shape[1] >= 2:
                    wavenumbers = raw_spec[:, 0]
                    raw_spec = raw_spec[:, 1]
                else:
                    raw_spec = raw_spec.ravel()
        spec_mode = "experimental_input"
        subtitle = "Espectro experimental cargado por el usuario"
    else:
        raw_spec = generate_synthetic_0d2o_spectrum(wavenumbers)
        spec_mode = "synthetic_0d2o_selftest"
        subtitle = "Autocomprobación sintética (modelo sin pesos entrenados reales)"

    spec_norm = preprocess_spectrum(raw_spec)
    pred_temp, heatmap, used_layer = compute_gradcam_1d(model, spec_norm, layer_name=args.layer)
    metrics = audit_gradcam_regions(wavenumbers, heatmap)

    out_png = out_dir / "gradcam_auditoria_1dcnn.png"
    out_json = out_dir / "gradcam_auditoria_1dcnn.json"
    save_gradcam_plot(wavenumbers, spec_norm, heatmap, pred_temp, used_layer, out_png, subtitle)

    report = {
        "model_mode": model_mode,
        "spectrum_mode": spec_mode,
        "target_conv_layer": used_layer,
        "predicted_temperature_c": round(pred_temp, 4),
        "region_audit": metrics,
        "output_png": str(out_png),
    }
    out_json.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
    main()
