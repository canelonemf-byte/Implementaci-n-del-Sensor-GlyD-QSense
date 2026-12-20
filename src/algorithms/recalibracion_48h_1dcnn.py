"""Protocolo de recalibración (fine-tuning) de la 1D-CNN con espectros atenuados al 50 % (48 h).

Objetivo: compensar la caída de relación señal-ruido tras la biodegradación del 50 %
a las 48 h en células HeLa para mantener el MAE lo más cerca posible de < 0,10 °C.

Uso en Windows 11 con modelo y datos reales:
    python recalibracion_48h_1dcnn.py --model modelo.h5 --train-csv train_15_45.csv --test-csv test_48h_50pct.csv --out-dir docs/figuras
    python recalibracion_48h_1dcnn.py --json arch.json --weights pesos.h5 --train-csv train_15_45.csv --test-csv test_48h_50pct.csv

Sin argumentos ejecuta una autocomprobación rápida in silico sobre espectros sintéticos
de 1024 puntos (100 % señal -> 50 % señal antes y después del fine-tuning).
"""

from __future__ import annotations

import argparse
import json
import os
from typing import Dict, Tuple

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import spsolve

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
import tensorflow as tf  # noqa: E402


WAVENUMBERS = np.linspace(50.0, 3200.0, 1024)


def als_baseline(y: np.ndarray, lam: float = 1e4, p: float = 0.01, niter: int = 10) -> np.ndarray:
    """Asymmetric Least Squares (ALS) disperso para corrección rápida de línea base."""
    n = len(y)
    d = sparse.diags([1.0, -2.0, 1.0], [0, 1, 2], shape=(n - 2, n), format="csc")
    dtd = lam * (d.T @ d)
    w = np.ones(n)
    z = np.zeros(n)
    for _ in range(niter):
        w_mat = sparse.diags(w, 0, shape=(n, n), format="csc")
        z = spsolve(w_mat + dtd, w * y)
        w = p * (y > z) + (1.0 - p) * (y <= z)
    return z


def preprocess_spectrum(raw_y: np.ndarray) -> np.ndarray:
    """Aplica corrección ALS y normalización min-max sobre 1024 puntos."""
    corr = raw_y - als_baseline(raw_y)
    vmin, vmax = float(np.min(corr)), float(np.max(corr))
    if vmax - vmin < 1e-12:
        return np.zeros_like(corr, dtype=np.float32)
    return ((corr - vmin) / (vmax - vmin)).astype(np.float32)


def build_official_1dcnn(input_len: int = 1024) -> tf.keras.Model:
    """Construye la arquitectura 1D-CNN oficial (3 bloques Conv1D + GAP + Dense 256/128)."""
    inputs = tf.keras.Input(shape=(input_len, 1), name="raman_spectrum")
    x = inputs
    for idx, filters in enumerate((128, 256, 512), start=1):
        x = tf.keras.layers.Conv1D(
            filters=filters,
            kernel_size=7 if idx == 1 else 5,
            padding="same",
            activation="relu",
            name=f"conv1d_block_{idx}",
        )(x)
        x = tf.keras.layers.BatchNormalization(name=f"bn_block_{idx}")(x)
        if idx < 3:
            x = tf.keras.layers.MaxPooling1D(pool_size=2, name=f"pool_{idx}")(x)

    x = tf.keras.layers.GlobalAveragePooling1D(name="gap")(x)
    x = tf.keras.layers.Dense(256, activation="relu", name="dense_256")(x)
    x = tf.keras.layers.Dropout(0.2, name="dropout_1")(x)
    x = tf.keras.layers.Dense(128, activation="relu", name="dense_128")(x)
    x = tf.keras.layers.Dropout(0.2, name="dropout_2")(x)
    outputs = tf.keras.layers.Dense(1, activation="linear", name="temperature_c")(x)
    return tf.keras.Model(inputs=inputs, outputs=outputs, name="GlyD_QSense_1DCNN")


def load_model_flexible(
    model_path: str | None,
    json_path: str | None,
    weights_path: str | None,
) -> Tuple[tf.keras.Model, str]:
    """Carga un modelo .h5 completo o pareja .json + .h5; si no, crea el de referencia."""
    if model_path:
        return tf.keras.models.load_model(model_path, compile=False), "loaded_h5"
    if json_path and weights_path:
        with open(json_path, "r", encoding="utf-8") as f:
            model = tf.keras.models.model_from_json(f.read())
        model.load_weights(weights_path)
        return model, "loaded_json_weights"
    return build_official_1dcnn(), "synthetic_architecture_selftest"


def apply_mixup(
    x: np.ndarray,
    y: np.ndarray,
    alpha: float = 0.2,
    rng: np.random.Generator | None = None,
) -> Tuple[np.ndarray, np.ndarray]:
    """Aplica regularización Mixup entre pares de espectros."""
    if alpha <= 0.0 or len(x) < 2:
        return x, y
    if rng is None:
        rng = np.random.default_rng(42)
    lam = rng.beta(alpha, alpha, size=(len(x), 1, 1)).astype(np.float32)
    idx = rng.permutation(len(x))
    x_mix = lam * x + (1.0 - lam) * x[idx]
    lam_y = lam.reshape(-1)
    y_mix = lam_y * y + (1.0 - lam_y) * y[idx]
    return x_mix, y_mix


def compute_edge_weights(temps: np.ndarray, edge_boost: float = 2.0) -> np.ndarray:
    """Refuerza el peso en los extremos del rango fisiológico (cerca de 15 °C y 45 °C)."""
    norm_dist = np.abs(temps - 30.0) / 15.0  # 0 en 30 °C, 1 en 15 °C y 45 °C
    return (1.0 + (edge_boost - 1.0) * (norm_dist ** 2)).astype(np.float32)


def compute_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> Dict[str, float]:
    """Calcula MAE, R^2 y error máximo residual."""
    y_true = np.asarray(y_true, dtype=np.float64).reshape(-1)
    y_pred = np.asarray(y_pred, dtype=np.float64).reshape(-1)
    res = np.abs(y_true - y_pred)
    ss_res = float(np.sum((y_true - y_pred) ** 2))
    ss_tot = float(np.sum((y_true - np.mean(y_true)) ** 2))
    r2 = float(1.0 - ss_res / ss_tot) if ss_tot > 1e-12 else 0.0
    return {
        "n_samples": int(len(y_true)),
        "mae_c": round(float(np.mean(res)), 4),
        "r2": round(r2, 6),
        "max_residual_c": round(float(np.max(res)), 4),
    }


def generate_synthetic_dataset(
    n_samples: int,
    signal_fraction: float,
    seed: int,
    noise_sigma: float = 0.015,
) -> Tuple[np.ndarray, np.ndarray]:
    """Genera espectros sintéticos de 1024 puntos con fonones (<210 cm^-1) y ventana C-D."""
    rng = np.random.default_rng(seed)
    temps = rng.uniform(15.0, 45.0, size=n_samples).astype(np.float32)
    x_proc = np.zeros((n_samples, 1024, 1), dtype=np.float32)

    for i, temp in enumerate(temps):
        shift = -0.14 * (temp - 25.0) - 0.0012 * ((temp - 25.0) ** 2)
        spec = np.zeros_like(WAVENUMBERS)
        for center, amp, width in (
            (62.0 + shift, 1.00, 12.0),
            (98.0 + 0.9 * shift, 0.85, 14.0),
            (152.0 + 0.6 * shift, 0.55, 16.0),
            (210.0 + 0.4 * shift, 0.40, 18.0),
        ):
            spec += amp * np.exp(-0.5 * ((WAVENUMBERS - center) / width) ** 2)
        for center, amp in ((2120.0, 0.65), (2185.0, 0.55), (2230.0, 0.48)):
            spec += amp * np.exp(-0.5 * ((WAVENUMBERS - center) / 22.0) ** 2)
        baseline = 0.15 + 0.08 * (WAVENUMBERS / 3200.0)
        raw = baseline + signal_fraction * spec + rng.normal(0.0, noise_sigma, size=1024)
        x_proc[i, :, 0] = preprocess_spectrum(raw)

    return x_proc, temps


def load_csv_dataset(csv_path: str) -> Tuple[np.ndarray, np.ndarray]:
    """Carga CSV con columna 0 = temperatura (°C) y columnas 1..1024 = espectro."""
    data = np.loadtxt(csv_path, delimiter=",")
    if data.ndim == 1:
        data = data.reshape(1, -1)
    temps = data[:, 0].astype(np.float32)
    raw_spectra = data[:, 1:1025]
    x_proc = np.array([preprocess_spectrum(row) for row in raw_spectra], dtype=np.float32)
    return x_proc[..., np.newaxis], temps


def fine_tune_attenuated(
    model: tf.keras.Model,
    x_train: np.ndarray,
    y_train: np.ndarray,
    lr: float = 1e-4,
    epochs: int = 15,
    batch_size: int = 32,
    mixup_alpha: float = 0.2,
    freeze_blocks: int = 1,
    edge_boost: float = 2.0,
    seed: int = 42,
) -> tf.keras.Model:
    """Ejecuta el protocolo de recalibración (fine-tuning) con AdamW + MSE + Mixup."""
    for layer in model.layers:
        for block_idx in range(1, freeze_blocks + 1):
            if f"block_{block_idx}" in layer.name:
                layer.trainable = False

    optimizer = tf.keras.optimizers.AdamW(learning_rate=lr, weight_decay=1e-4)
    model.compile(optimizer=optimizer, loss="mse", metrics=["mae"])

    rng = np.random.default_rng(seed)
    x_mix, y_mix = apply_mixup(x_train, y_train, alpha=mixup_alpha, rng=rng)
    sample_weights = compute_edge_weights(y_mix, edge_boost=edge_boost)

    callbacks = [
        tf.keras.callbacks.ReduceLROnPlateau(
            monitor="val_loss", factor=0.5, patience=3, min_lr=1e-6, verbose=0
        ),
        tf.keras.callbacks.EarlyStopping(
            monitor="val_loss", patience=5, restore_best_weights=True, verbose=0
        ),
    ]

    model.fit(
        x_mix,
        y_mix,
        sample_weight=sample_weights,
        validation_split=0.15,
        epochs=epochs,
        batch_size=batch_size,
        callbacks=callbacks,
        verbose=0,
    )
    return model


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Protocolo de recalibración (fine-tuning) 1D-CNN para espectros atenuados al 50 % (48 h)."
    )
    parser.add_argument("--model", default=None, help="Ruta a modelo completo .h5")
    parser.add_argument("--json", default=None, help="Ruta a arquitectura .json")
    parser.add_argument("--weights", default=None, help="Ruta a pesos .h5")
    parser.add_argument("--train-csv", default=None, help="CSV de entrenamiento (col 0 = T, cols 1..1024 = espectro)")
    parser.add_argument("--test-csv", default=None, help="CSV de prueba al 50 % de señal (48 h)")
    parser.add_argument("--attenuation", type=float, default=0.50, help="Fracción de señal retenida (default: 0.50)")
    parser.add_argument("--lr", type=float, default=1e-4, help="Learning rate para fine-tuning")
    parser.add_argument("--epochs", type=int, default=15, help="Épocas máximas de fine-tuning")
    parser.add_argument("--mixup-alpha", type=float, default=0.2, help="Alpha de Mixup")
    parser.add_argument("--freeze-blocks", type=int, default=1, help="Bloques Conv1D iniciales congelados")
    parser.add_argument("--out-dir", default="/workspace/scratch", help="Directorio de salida")
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    model, model_mode = load_model_flexible(args.model, args.json, args.weights)

    if args.train_csv and args.test_csv:
        x_train, y_train = load_csv_dataset(args.train_csv)
        x_test, y_test = load_csv_dataset(args.test_csv)
        data_mode = "experimental_csv"
        epochs = args.epochs
        batch_size = 32
    else:
        data_mode = "synthetic_selftest_50pct"
        epochs = 2
        batch_size = 16
        x_base, y_base = generate_synthetic_dataset(40, signal_fraction=1.00, seed=10)
        model.compile(optimizer=tf.keras.optimizers.AdamW(learning_rate=1e-3), loss="mse")
        model.fit(x_base, y_base, epochs=2, batch_size=batch_size, verbose=0)
        x_train, y_train = generate_synthetic_dataset(40, signal_fraction=args.attenuation, seed=21)
        x_test, y_test = generate_synthetic_dataset(20, signal_fraction=args.attenuation, seed=99)

    pred_before = model.predict(x_test, verbose=0)
    metrics_before = compute_metrics(y_test, pred_before)

    model = fine_tune_attenuated(
        model,
        x_train,
        y_train,
        lr=args.lr,
        epochs=epochs,
        batch_size=batch_size,
        mixup_alpha=args.mixup_alpha,
        freeze_blocks=args.freeze_blocks,
    )

    pred_after = model.predict(x_test, verbose=0)
    metrics_after = compute_metrics(y_test, pred_after)

    weights_out = os.path.join(args.out_dir, "modelo_1dcnn_recalibrado_48h.weights.h5")
    model.save_weights(weights_out)

    report = {
        "model_mode": model_mode,
        "data_mode": data_mode,
        "attenuation_fraction": args.attenuation,
        "hyperparameters": {
            "optimizer": "AdamW",
            "loss": "MSE",
            "learning_rate": args.lr,
            "epochs": epochs,
            "mixup_alpha": args.mixup_alpha,
            "freeze_blocks": args.freeze_blocks,
            "edge_boost": 2.0,
        },
        "metrics_before_finetuning": metrics_before,
        "metrics_after_finetuning": metrics_after,
        "weights_saved": weights_out,
    }

    report_out = os.path.join(args.out_dir, "recalibracion_48h_report.json")
    with open(report_out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
