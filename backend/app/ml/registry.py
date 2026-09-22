"""Model registry — lazy, fail-soft loading of the MFAN forensic model.

The contract this module exists to enforce: **an unavailable model must never
fail a verification.** Torch missing, weights absent, CUDA broken, checkpoint
corrupt — every one of those degrades the forensic stage to its classical
methods and is reported in the evidence record as a note. None of them raises.

Loading is lazy and cached: the first verification pays the model load, every
subsequent one reuses it. Import-time loading would add seconds to server
startup for a model that may never be used.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from app.core.config import settings

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_predictor: MFANPredictor | None = None


@dataclass
class MFANPredictor:
    """Wraps a loaded MFAN model, or records why one is not available."""

    model: Any | None = None
    device: str | None = None
    available: bool = False
    unavailable_reason: str | None = None
    weights_path: str | None = None
    parameter_count: int = 0
    input_size: int = 256

    def predict(self, image: Image.Image) -> float:
        """Probability in 0.0-1.0 that the image was manipulated."""
        if not self.available or self.model is None:
            raise RuntimeError(
                self.unavailable_reason or "The MFAN model is not available."
            )

        import torch

        tensor = self._to_tensor(image)
        with torch.no_grad():
            probability = self.model.predict_proba(tensor)
        return float(probability[0].item())

    def predict_with_attention(
        self, image: Image.Image
    ) -> tuple[float, list[list[float]]]:
        """Probability plus a coarse attention map, for explainability."""
        if not self.available or self.model is None:
            raise RuntimeError(
                self.unavailable_reason or "The MFAN model is not available."
            )

        import torch
        import torch.nn.functional as F

        tensor = self._to_tensor(image)
        with torch.no_grad():
            probability = float(self.model.predict_proba(tensor)[0].item())
            attention = self.model.attention_map(tensor)
            # Downsample to a 16x16 grid: enough to point a reviewer at a
            # region, small enough to ship in a JSON response.
            grid = F.adaptive_avg_pool2d(attention, 16)[0, 0]
            return probability, grid.cpu().tolist()

    def _to_tensor(self, image: Image.Image) -> Any:
        import numpy as np
        import torch

        size = self.input_size
        resized = image.convert("RGB").resize(
            (size, size), Image.Resampling.BILINEAR
        )
        array = np.asarray(resized, dtype="float32") / 255.0
        # HWC -> NCHW
        tensor = torch.from_numpy(array).permute(2, 0, 1).unsqueeze(0)

        # ImageNet normalisation — matches the training transform in
        # app/ml/mfan/dataset.py. A mismatch here silently degrades accuracy
        # rather than erroring, so the two must be changed together.
        mean = torch.tensor([0.485, 0.456, 0.406]).view(1, 3, 1, 1)
        std = torch.tensor([0.229, 0.224, 0.225]).view(1, 3, 1, 1)
        tensor = (tensor - mean) / std

        if self.device and self.device != "cpu":
            tensor = tensor.to(self.device)
        return tensor

    def info(self) -> dict[str, Any]:
        """Status summary, surfaced on the /health endpoint."""
        return {
            "available": self.available,
            "device": self.device,
            "weights_path": self.weights_path,
            "parameter_count": self.parameter_count,
            "input_size": self.input_size,
            "reason": self.unavailable_reason,
        }


def _resolve_device(requested: str) -> str:
    """Pick a device, falling back to CPU when CUDA is unusable."""
    import torch

    if requested == "cpu":
        return "cpu"

    if requested == "cuda":
        if torch.cuda.is_available():
            return "cuda"
        logger.warning("MFAN_DEVICE=cuda was requested but CUDA is unavailable; using CPU.")
        return "cpu"

    return "cuda" if torch.cuda.is_available() else "cpu"


def _load_predictor() -> MFANPredictor:
    """Attempt to construct a predictor, recording the reason on failure."""
    if not settings.MFAN_ENABLED:
        return MFANPredictor(
            unavailable_reason="MFAN is disabled by configuration (MFAN_ENABLED=false)."
        )

    try:
        import torch
    except ImportError:
        return MFANPredictor(
            unavailable_reason=(
                "PyTorch is not installed, so the MFAN model cannot run. "
                "Forensic analysis is using the classical methods only. "
                "Install with: pip install -r requirements-ml.txt"
            )
        )

    weights_path: Path = settings.MFAN_WEIGHTS_PATH
    if not weights_path.exists():
        return MFANPredictor(
            unavailable_reason=(
                f"No MFAN weights were found at {weights_path}. Forensic "
                "analysis is using the classical methods only. Train the model "
                "with: python -m app.ml.mfan.train --data-dir <dataset>"
            ),
            weights_path=str(weights_path),
        )

    try:
        from app.ml.mfan.model import build_mfan, count_parameters

        device = _resolve_device(settings.MFAN_DEVICE)

        # weights_only=True refuses to unpickle arbitrary objects from the
        # checkpoint. A .pt file is executable code by default; this is a
        # verification tool, so loading one must not be.
        checkpoint = torch.load(weights_path, map_location=device, weights_only=True)

        # Accept both a bare state_dict and a full training checkpoint.
        state_dict = checkpoint.get("model_state_dict", checkpoint)
        config = checkpoint.get("config", {}) if isinstance(checkpoint, dict) else {}

        model = build_mfan(
            num_classes=config.get("num_classes", 2),
            base_channels=config.get("base_channels", 32),
            dropout=config.get("dropout", 0.4),
            use_srm=config.get("use_srm", True),
        )
        model.load_state_dict(state_dict)
        model.eval()
        model.to(device)

        logger.info("MFAN model loaded from %s on %s", weights_path, device)

        return MFANPredictor(
            model=model,
            device=device,
            available=True,
            weights_path=str(weights_path),
            parameter_count=count_parameters(model),
            input_size=config.get("input_size", settings.MFAN_INPUT_SIZE),
        )

    except Exception as exc:
        logger.exception("MFAN weights could not be loaded")
        return MFANPredictor(
            unavailable_reason=(
                f"The MFAN weights at {weights_path} could not be loaded "
                f"({type(exc).__name__}: {exc}). Forensic analysis is using "
                "the classical methods only."
            ),
            weights_path=str(weights_path),
        )


def get_mfan_predictor() -> MFANPredictor:
    """Return the process-wide predictor, loading it on first use.

    Double-checked locking: the fast path after warm-up is a single read with
    no lock, while concurrent first requests still load the model only once.
    """
    global _predictor

    if _predictor is not None:
        return _predictor

    with _lock:
        if _predictor is None:
            _predictor = _load_predictor()
            if not _predictor.available:
                logger.info("MFAN unavailable: %s", _predictor.unavailable_reason)
    return _predictor


def reset_predictor() -> None:
    """Drop the cached predictor so the next call reloads it.

    Used by tests, and after dropping freshly trained weights into place
    without restarting the server.
    """
    global _predictor
    with _lock:
        _predictor = None


def registry_status() -> dict[str, Any]:
    """Model availability summary for the health endpoint."""
    predictor = get_mfan_predictor()
    status = predictor.info()
    status["classical_forensics"] = settings.CLASSICAL_FORENSICS_ENABLED
    status["degraded"] = not predictor.available
    return status
