"""Training script for the MFAN forensic model.

Usage
-----
Train on a real labelled corpus (authentic/ and manipulated/ subfolders)::

    python -m app.ml.mfan.train --data-dir data/certificates --epochs 40

Train on authentic certificates only, synthesising the forgeries::

    python -m app.ml.mfan.train --synthetic-dir data/authentic --epochs 40

The best checkpoint by validation ROC-AUC is written to
`app/ml/weights/mfan.pt` — the path `app/ml/registry.py` loads from. Restart
the server (or call `reset_predictor()`) and the forensic stage picks it up.

Metrics reported per epoch: accuracy, precision, recall, F1 and ROC-AUC.
Accuracy alone is misleading on this task, and the base paper reports the
others, so comparison against it requires them.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s  %(levelname)-7s  %(message)s"
)
logger = logging.getLogger("mfan.train")


@dataclass
class TrainConfig:
    """Everything that defines a training run, saved into the checkpoint."""

    data_dir: str | None = None
    synthetic_dir: str | None = None
    output: str = "app/ml/weights/mfan.pt"
    epochs: int = 40
    batch_size: int = 16
    learning_rate: float = 3e-4
    weight_decay: float = 1e-4
    input_size: int = 256
    base_channels: int = 32
    dropout: float = 0.4
    use_srm: bool = True
    val_fraction: float = 0.2
    num_workers: int = 0
    seed: int = 42
    device: str = "auto"
    patience: int = 8
    label_smoothing: float = 0.05
    num_classes: int = 2


@dataclass
class EpochMetrics:
    epoch: int
    train_loss: float
    val_loss: float
    accuracy: float
    precision: float
    recall: float
    f1: float
    roc_auc: float
    seconds: float


def set_seed(seed: int) -> None:
    import random

    import numpy as np
    import torch

    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def resolve_device(requested: str) -> str:
    import torch

    if requested != "auto":
        return requested
    return "cuda" if torch.cuda.is_available() else "cpu"


def build_loaders(config: TrainConfig) -> tuple[Any, Any, dict[str, int]]:
    """Construct train/validation loaders from whichever source was given."""
    from torch.utils.data import DataLoader

    from app.ml.mfan.dataset import (
        CertificateForgeryDataset,
        SyntheticForgeryDataset,
        split_dataset,
    )

    if config.data_dir:
        dataset = CertificateForgeryDataset(
            config.data_dir, input_size=config.input_size, training=True
        )
    elif config.synthetic_dir:
        dataset = SyntheticForgeryDataset(
            config.synthetic_dir,
            input_size=config.input_size,
            training=True,
            seed=config.seed,
        )
    else:
        raise SystemExit("Provide either --data-dir or --synthetic-dir.")

    counts = dataset.class_counts
    train_set, val_set = split_dataset(dataset, config.val_fraction, config.seed)

    common: dict[str, Any] = {
        "batch_size": config.batch_size,
        "num_workers": config.num_workers,
        # pin_memory only helps when transferring to a GPU.
        "pin_memory": resolve_device(config.device) == "cuda",
    }

    return (
        DataLoader(train_set, shuffle=True, drop_last=len(train_set) > config.batch_size, **common),
        DataLoader(val_set, shuffle=False, **common),
        counts,
    )


def evaluate(model: Any, loader: Any, criterion: Any, device: str) -> dict[str, float]:
    """Run validation and compute the full metric set."""
    import numpy as np
    import torch
    import torch.nn.functional as F

    model.eval()
    total_loss = 0.0
    batches = 0
    all_probabilities: list[float] = []
    all_labels: list[int] = []

    with torch.no_grad():
        for images, labels in loader:
            images, labels = images.to(device), labels.to(device)
            logits = model(images)
            total_loss += float(criterion(logits, labels).item())
            batches += 1

            probabilities = F.softmax(logits, dim=1)[:, 1]
            all_probabilities.extend(probabilities.cpu().tolist())
            all_labels.extend(labels.cpu().tolist())

    if not all_labels:
        return {
            "loss": 0.0, "accuracy": 0.0, "precision": 0.0,
            "recall": 0.0, "f1": 0.0, "roc_auc": 0.5,
        }

    probabilities_array = np.array(all_probabilities)
    labels_array = np.array(all_labels)
    predictions = (probabilities_array >= 0.5).astype(int)

    try:
        from sklearn.metrics import (
            accuracy_score,
            f1_score,
            precision_score,
            recall_score,
            roc_auc_score,
        )

        metrics = {
            "loss": total_loss / max(1, batches),
            "accuracy": float(accuracy_score(labels_array, predictions)),
            "precision": float(
                precision_score(labels_array, predictions, zero_division=0)
            ),
            "recall": float(recall_score(labels_array, predictions, zero_division=0)),
            "f1": float(f1_score(labels_array, predictions, zero_division=0)),
        }
        # ROC-AUC is undefined when validation happens to contain one class.
        metrics["roc_auc"] = (
            float(roc_auc_score(labels_array, probabilities_array))
            if len(set(all_labels)) > 1
            else 0.5
        )
        return metrics

    except ImportError:
        # scikit-learn missing: compute the basics by hand rather than failing.
        true_positive = int(((predictions == 1) & (labels_array == 1)).sum())
        false_positive = int(((predictions == 1) & (labels_array == 0)).sum())
        false_negative = int(((predictions == 0) & (labels_array == 1)).sum())
        precision = true_positive / max(1, true_positive + false_positive)
        recall = true_positive / max(1, true_positive + false_negative)
        return {
            "loss": total_loss / max(1, batches),
            "accuracy": float((predictions == labels_array).mean()),
            "precision": precision,
            "recall": recall,
            "f1": 2 * precision * recall / max(1e-9, precision + recall),
            "roc_auc": 0.5,
        }


def train(config: TrainConfig) -> Path:
    """Run training and return the path of the best checkpoint."""
    try:
        import torch
        import torch.nn as nn
    except ImportError:
        raise SystemExit(
            "PyTorch is required to train MFAN. "
            "Install it with: pip install -r requirements-ml.txt"
        ) from None

    from app.ml.mfan.model import build_mfan, count_parameters

    set_seed(config.seed)
    device = resolve_device(config.device)
    logger.info("Training on %s", device)

    train_loader, val_loader, counts = build_loaders(config)
    logger.info(
        "Dataset: %d authentic, %d manipulated | %d training batches, %d validation batches",
        counts["authentic"], counts["manipulated"],
        len(train_loader), len(val_loader),
    )

    model = build_mfan(
        num_classes=config.num_classes,
        base_channels=config.base_channels,
        dropout=config.dropout,
        use_srm=config.use_srm,
    ).to(device)
    logger.info("MFAN parameters: %s", f"{count_parameters(model):,}")

    criterion = nn.CrossEntropyLoss(label_smoothing=config.label_smoothing)
    optimiser = torch.optim.AdamW(
        model.parameters(), lr=config.learning_rate, weight_decay=config.weight_decay
    )
    # Cosine annealing with warm restarts: forgery datasets are small and the
    # loss surface is bumpy, so periodic restarts help escape sharp minima.
    scheduler = torch.optim.lr_scheduler.CosineAnnealingWarmRestarts(
        optimiser, T_0=max(5, config.epochs // 4), T_mult=1, eta_min=1e-6
    )

    output_path = Path(config.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    best_auc = -1.0
    epochs_without_improvement = 0
    history: list[EpochMetrics] = []

    for epoch in range(1, config.epochs + 1):
        started = time.perf_counter()
        model.train()
        running_loss = 0.0
        batches = 0

        for images, labels in train_loader:
            images, labels = images.to(device), labels.to(device)

            optimiser.zero_grad(set_to_none=True)
            loss = criterion(model(images), labels)
            loss.backward()
            # Clip: the SRM front end produces large activations early in
            # training and gradients occasionally spike.
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=5.0)
            optimiser.step()

            running_loss += float(loss.item())
            batches += 1

        scheduler.step()
        metrics = evaluate(model, val_loader, criterion, device)

        record = EpochMetrics(
            epoch=epoch,
            train_loss=running_loss / max(1, batches),
            val_loss=metrics["loss"],
            accuracy=metrics["accuracy"],
            precision=metrics["precision"],
            recall=metrics["recall"],
            f1=metrics["f1"],
            roc_auc=metrics["roc_auc"],
            seconds=time.perf_counter() - started,
        )
        history.append(record)

        logger.info(
            "epoch %3d/%d  train_loss %.4f  val_loss %.4f  acc %.4f  "
            "P %.4f  R %.4f  F1 %.4f  AUC %.4f  (%.1fs)",
            epoch, config.epochs, record.train_loss, record.val_loss,
            record.accuracy, record.precision, record.recall, record.f1,
            record.roc_auc, record.seconds,
        )

        # Select on ROC-AUC, not accuracy: it is threshold-independent and the
        # deployed decision threshold is configurable at inference time.
        if record.roc_auc > best_auc:
            best_auc = record.roc_auc
            epochs_without_improvement = 0
            torch.save(
                {
                    "model_state_dict": model.state_dict(),
                    "config": {
                        "num_classes": config.num_classes,
                        "base_channels": config.base_channels,
                        "dropout": config.dropout,
                        "use_srm": config.use_srm,
                        "input_size": config.input_size,
                    },
                    "metrics": asdict(record),
                    "trained_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "synthetic": bool(config.synthetic_dir),
                },
                output_path,
            )
            logger.info("  -> new best (AUC %.4f), saved to %s", best_auc, output_path)
        else:
            epochs_without_improvement += 1
            if epochs_without_improvement >= config.patience:
                logger.info(
                    "Early stopping: no improvement for %d epochs.", config.patience
                )
                break

    history_path = output_path.with_suffix(".history.json")
    history_path.write_text(
        json.dumps(
            {
                "config": asdict(config),
                "class_counts": counts,
                "best_roc_auc": best_auc,
                "history": [asdict(record) for record in history],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    logger.info("Training complete. Best validation ROC-AUC: %.4f", best_auc)
    logger.info("Weights:  %s", output_path)
    logger.info("History:  %s", history_path)

    if config.synthetic_dir:
        logger.warning(
            "This model was trained on SYNTHETIC manipulations. It detects "
            "synthetic forgery; evaluate it against real forged certificates "
            "before quoting its accuracy as a real-world figure."
        )

    return output_path


def parse_args(argv: list[str] | None = None) -> TrainConfig:
    parser = argparse.ArgumentParser(
        description="Train the MFAN forensic model for Credifyer.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--data-dir",
        help="Labelled corpus with authentic/ and manipulated/ subdirectories.",
    )
    source.add_argument(
        "--synthetic-dir",
        help="Folder of authentic certificates; forgeries are synthesised.",
    )

    parser.add_argument("--output", default="app/ml/weights/mfan.pt")
    parser.add_argument("--epochs", type=int, default=40)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--learning-rate", type=float, default=3e-4)
    parser.add_argument("--weight-decay", type=float, default=1e-4)
    parser.add_argument("--input-size", type=int, default=256)
    parser.add_argument("--base-channels", type=int, default=32)
    parser.add_argument("--dropout", type=float, default=0.4)
    parser.add_argument("--no-srm", action="store_true", help="Disable the SRM front end.")
    parser.add_argument("--val-fraction", type=float, default=0.2)
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    parser.add_argument("--patience", type=int, default=8)

    args = parser.parse_args(argv)
    return TrainConfig(
        data_dir=args.data_dir,
        synthetic_dir=args.synthetic_dir,
        output=args.output,
        epochs=args.epochs,
        batch_size=args.batch_size,
        learning_rate=args.learning_rate,
        weight_decay=args.weight_decay,
        input_size=args.input_size,
        base_channels=args.base_channels,
        dropout=args.dropout,
        use_srm=not args.no_srm,
        val_fraction=args.val_fraction,
        num_workers=args.num_workers,
        seed=args.seed,
        device=args.device,
        patience=args.patience,
    )


if __name__ == "__main__":
    # Allow `python -m app.ml.mfan.train` from the backend/ directory.
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    train(parse_args())
